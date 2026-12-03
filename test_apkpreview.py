#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Unit tests for APK Preview utilities."""

import os
import tempfile
import unittest
import zipfile
from io import BytesIO

# Add the current directory to the path so we can import utils
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from utils import (
    human_size,
    safe_join,
    fallback_icon,
    temp_dir,
    temp_file,
    _api_display,
    _entry_mtime,
    ANDROID_VERSIONS,
    PERMISSION_DESCRIPTIONS,
    SENSITIVE_PERMISSIONS,
    Config,
    ApkPreviewError,
    ApkParseError,
    ExtractionError,
    OperationTimeoutError,
    ExtractSummary,
    action_sensitivity,
    read_member_bounded,
    scan_device_changes,
    switcher_layout,
    extract_member_atomic,
    extract_members,
    extract_summary_message,
)


class TestHumanSize(unittest.TestCase):
    """Test the human_size function."""
    
    def test_bytes(self):
        self.assertEqual(human_size(0), "0 B")
        self.assertEqual(human_size(1), "1 B")
        self.assertEqual(human_size(1023), "1023 B")
        
    def test_kilobytes(self):
        self.assertEqual(human_size(1024), "1.0 KiB")
        self.assertEqual(human_size(1536), "1.5 KiB")
        
    def test_megabytes(self):
        self.assertEqual(human_size(1024 * 1024), "1.0 MiB")
        self.assertEqual(human_size(1024 * 1024 * 2.5), "2.5 MiB")
        
    def test_gigabytes(self):
        self.assertEqual(human_size(1024 * 1024 * 1024), "1.0 GiB")
        
    def test_terabytes(self):
        self.assertEqual(human_size(1024 * 1024 * 1024 * 1024), "1.0 TiB")


class TestApiDisplay(unittest.TestCase):
    """Test the _api_display function."""
    
    def test_none(self):
        self.assertEqual(_api_display(None), "—")
        
    def test_empty(self):
        self.assertEqual(_api_display(""), "—")
        
    def test_known_api_levels(self):
        self.assertEqual(_api_display("21"), "API 21 · Android 5.0 Lollipop")
        self.assertEqual(_api_display("23"), "API 23 · Android 6.0 Marshmallow")
        self.assertEqual(_api_display("28"), "API 28 · Android 9 Pie")
        self.assertEqual(_api_display("30"), "API 30 · Android 11")
        
    def test_unknown_api_level(self):
        self.assertEqual(_api_display("99"), "API 99")
        
    def test_invalid_api_level(self):
        self.assertEqual(_api_display("invalid"), "invalid")


class TestSafeJoin(unittest.TestCase):
    """Test the safe_join function for zip-slip protection."""
    
    def test_normal_join(self):
        self.assertEqual(safe_join("/tmp/base", "file.txt"), "/tmp/base/file.txt")
        self.assertEqual(safe_join("/tmp/base", "subdir/file.txt"), "/tmp/base/subdir/file.txt")
        
    def test_absolute_path_rejection(self):
        with self.assertRaises(ValueError):
            safe_join("/tmp/base", "/etc/passwd")
            
    def test_parent_directory_rejection(self):
        with self.assertRaises(ValueError):
            safe_join("/tmp/base", "../../etc/passwd")
            
    def test_relative_path_rejection(self):
        with self.assertRaises(ValueError):
            safe_join("/tmp/base", "../etc/passwd")


class TestTempDir(unittest.TestCase):
    """Test the temp_dir context manager."""
    
    def test_temp_dir_creation(self):
        with temp_dir(prefix="test-") as tmpdir:
            self.assertTrue(os.path.isdir(tmpdir))
            self.assertTrue(tmpdir.startswith("/tmp/test-"))
            
            # Create a file in the temp dir
            test_file = os.path.join(tmpdir, "test.txt")
            with open(test_file, "w") as f:
                f.write("test content")
            self.assertTrue(os.path.exists(test_file))
        
        # After exiting the context, the dir should be cleaned up
        self.assertFalse(os.path.exists(tmpdir))
        
    def test_temp_dir_cleanup_on_exception(self):
        tmpdir = None
        try:
            with temp_dir(prefix="test-exc-") as tmpdir:
                self.assertTrue(os.path.isdir(tmpdir))
                raise ValueError("Test exception")
        except ValueError:
            pass
        
        # Should still be cleaned up even with exception
        self.assertFalse(os.path.exists(tmpdir))


class TestTempFile(unittest.TestCase):
    """Test the temp_file context manager."""
    
    def test_temp_file_creation(self):
        with temp_file(prefix="testfile-", suffix=".txt") as tmpfile:
            self.assertTrue(os.path.isfile(tmpfile))
            self.assertTrue(tmpfile.startswith("/tmp/testfile-"))
            self.assertTrue(tmpfile.endswith(".txt"))
            
            # Write to the file
            with open(tmpfile, "w") as f:
                f.write("test content")
            
            # Read back
            with open(tmpfile, "r") as f:
                content = f.read()
            self.assertEqual(content, "test content")
        
        # After exiting the context, the file should be cleaned up
        self.assertFalse(os.path.exists(tmpfile))


class TestFallbackIcon(unittest.TestCase):
    """Test the fallback_icon function."""
    
    def test_with_valid_apk(self):
        # Create a test APK with an icon
        with tempfile.NamedTemporaryFile(suffix=".apk", delete=False) as tmp:
            apk_path = tmp.name
        
        try:
            # Create a simple zip file with an icon
            with zipfile.ZipFile(apk_path, "w") as zf:
                # Add a simple PNG (1x1 transparent)
                png_data = b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82'
                zf.writestr("res/drawable/icon.png", png_data)
            
            # Test fallback icon extraction
            icon_data = fallback_icon(apk_path, None)
            self.assertIsNotNone(icon_data)
            self.assertEqual(icon_data, png_data)
        finally:
            os.unlink(apk_path)
    
    def test_with_no_icon(self):
        # Create a test APK without icons
        with tempfile.NamedTemporaryFile(suffix=".apk", delete=False) as tmp:
            apk_path = tmp.name

        try:
            with zipfile.ZipFile(apk_path, "w") as zf:
                zf.writestr("AndroidManifest.xml", b"<manifest></manifest>")

            icon_data = fallback_icon(apk_path, None)
            self.assertIsNone(icon_data)
        finally:
            os.unlink(apk_path)

    def test_prefers_plain_launcher_icon_over_adaptive_layers(self):
        # Adaptive-icon layers are sparse glyphs or gradients; the plain
        # launcher icon must win even when the layer file is much larger.
        with tempfile.NamedTemporaryFile(suffix=".apk", delete=False) as tmp:
            apk_path = tmp.name

        try:
            with zipfile.ZipFile(apk_path, "w") as zf:
                zf.writestr("res/mipmap/ic_launcher.png", b"plain-icon-bytes")
                zf.writestr(
                    "res/mipmap-xxxhdpi/ic_launcher_foreground.png",
                    b"layer-bytes" * 400,
                )

            icon_data = fallback_icon(apk_path, None)
            self.assertEqual(icon_data, b"plain-icon-bytes")
        finally:
            os.unlink(apk_path)

    def test_falls_back_to_layer_when_no_plain_icon(self):
        with tempfile.NamedTemporaryFile(suffix=".apk", delete=False) as tmp:
            apk_path = tmp.name

        try:
            with zipfile.ZipFile(apk_path, "w") as zf:
                zf.writestr("res/drawable/splash_logo.png", b"not-an-icon")
                zf.writestr(
                    "res/mipmap-xxxhdpi/ic_launcher_foreground.png",
                    b"layer-icon-bytes",
                )

            icon_data = fallback_icon(apk_path, None)
            self.assertEqual(icon_data, b"layer-icon-bytes")
        finally:
            os.unlink(apk_path)


class TestReferenceData(unittest.TestCase):
    """Test that reference data is properly defined."""
    
    def test_android_versions(self):
        self.assertIn(21, ANDROID_VERSIONS)
        self.assertIn(34, ANDROID_VERSIONS)
        self.assertEqual(ANDROID_VERSIONS[21], "Android 5.0 Lollipop")
        
    def test_permission_descriptions(self):
        self.assertIn("android.permission.CAMERA", PERMISSION_DESCRIPTIONS)
        self.assertIn("android.permission.INTERNET", PERMISSION_DESCRIPTIONS)
        
    def test_sensitive_permissions(self):
        self.assertIn("android.permission.CAMERA", SENSITIVE_PERMISSIONS)
        self.assertIn("android.permission.READ_CONTACTS", SENSITIVE_PERMISSIONS)


class TestConfig(unittest.TestCase):
    """Test configuration constants."""
    
    def test_adb_poll_seconds(self):
        self.assertEqual(Config.ADB_POLL_SECONDS, 5)
        
    def test_max_parse_seconds(self):
        self.assertEqual(Config.MAX_PARSE_SECONDS, 20)


class TestCustomExceptions(unittest.TestCase):
    """Test custom exception classes."""
    
    def test_exception_hierarchy(self):
        self.assertTrue(issubclass(ApkParseError, ApkPreviewError))
        self.assertTrue(issubclass(ExtractionError, ApkPreviewError))
        self.assertTrue(issubclass(OperationTimeoutError, ApkPreviewError))
    
    def test_exception_messages(self):
        error = ApkParseError("Test parse error")
        self.assertEqual(str(error), "Test parse error")
        
        error = ExtractionError("Test extraction error")
        self.assertEqual(str(error), "Test extraction error")


class TestEntryMtime(unittest.TestCase):
    """Test the _entry_mtime function."""
    
    def test_valid_date_time(self):
        # Create a mock zip info object
        class MockZipInfo:
            date_time = (2023, 11, 15, 14, 30, 0)
        
        result = _entry_mtime(MockZipInfo())
        self.assertEqual(result, "2023-11-15 14:30")
    
    def test_invalid_date_time(self):
        class MockZipInfo:
            date_time = None
        
        result = _entry_mtime(MockZipInfo())
        self.assertEqual(result, "—")
    
    def test_exception_handling(self):
        class MockZipInfo:
            def __getattr__(self, name):
                raise AttributeError("No date_time")
        
        result = _entry_mtime(MockZipInfo())
        self.assertEqual(result, "—")


def _make_zip(path, entries):
    """Write *entries* (name -> bytes) to a zip, preserving order and
    allowing names zipfile.writestr would normally sanitise."""
    with zipfile.ZipFile(path, "w") as zf:
        for name, data in entries:
            zf.writestr(zipfile.ZipInfo(name), data)


class TestExtractMemberAtomic(unittest.TestCase):
    """Atomic single-entry extraction (no fixed '.part' sibling)."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = self._tmp.name
        self.apk = os.path.join(self.dir, "a.apk")
        _make_zip(self.apk, [("x", b"payload")])

    def tearDown(self):
        self._tmp.cleanup()

    def test_writes_dest_and_leaves_no_temp_files(self):
        out = os.path.join(self.dir, "out")
        os.mkdir(out)
        dest = os.path.join(out, "x")
        with zipfile.ZipFile(self.apk) as zf:
            extract_member_atomic(zf, "x", dest)
        with open(dest, "rb") as fh:
            self.assertEqual(fh.read(), b"payload")
        self.assertEqual(os.listdir(out), ["x"])

    def test_existing_part_file_is_untouched(self):
        dest = os.path.join(self.dir, "x")
        user_part = dest + ".part"
        with open(user_part, "wb") as fh:
            fh.write(b"user data")
        with zipfile.ZipFile(self.apk) as zf:
            extract_member_atomic(zf, "x", dest)
        with open(user_part, "rb") as fh:
            self.assertEqual(fh.read(), b"user data")

    def test_result_uses_umask_permissions_not_0600(self):
        # mkstemp creates 0600; the result must follow the umask that
        # utils cached at import instead.
        import utils
        dest = os.path.join(self.dir, "x")
        with zipfile.ZipFile(self.apk) as zf:
            extract_member_atomic(zf, "x", dest)
        expected = 0o666 & ~utils._UMASK
        self.assertEqual(os.stat(dest).st_mode & 0o777, expected)

    def test_failure_leaves_no_dest_and_no_temp(self):
        out = os.path.join(self.dir, "out")
        os.mkdir(out)
        dest = os.path.join(out, "x")
        with zipfile.ZipFile(self.apk) as zf, self.assertRaises(KeyError):
            extract_member_atomic(zf, "missing", dest)
        self.assertEqual(os.listdir(out), [])

    def test_replace_onto_directory_raises_oserror_and_cleans_up(self):
        out = os.path.join(self.dir, "out")
        os.makedirs(os.path.join(out, "x"))
        with zipfile.ZipFile(self.apk) as zf, self.assertRaises(OSError):
            extract_member_atomic(zf, "x", os.path.join(out, "x"))
        self.assertEqual(os.listdir(out), ["x"])


class TestExtractMembers(unittest.TestCase):
    """Bulk extraction: skip-and-count instead of aborting."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = self._tmp.name
        self.apk = os.path.join(self.dir, "a.apk")
        self.out = os.path.join(self.dir, "out")

    def tearDown(self):
        self._tmp.cleanup()

    def _files(self):
        found = {}
        for root, _dirs, names in os.walk(self.out):
            for n in names:
                full = os.path.join(root, n)
                with open(full, "rb") as fh:
                    found[os.path.relpath(full, self.out)] = fh.read()
        return found

    def test_part_named_entry_survives_sibling(self):
        # Regression: "data.part" used to be reused as the temp file for
        # "data" and renamed away.
        _make_zip(self.apk, [("assets/data.part", b"P"), ("assets/data", b"D")])
        summary = extract_members(self.apk, lambda n: True, self.out)
        self.assertEqual(summary, ExtractSummary(2, 0, 0))
        self.assertEqual(self._files(),
                         {"assets/data.part": b"P", "assets/data": b"D"})

    def test_zip_slip_entries_are_skipped_and_counted(self):
        _make_zip(self.apk, [("../evil", b"E"), ("/abs/evil", b"E"), ("ok", b"K")])
        summary = extract_members(self.apk, lambda n: True, self.out)
        self.assertEqual(summary.extracted, 1)
        self.assertGreaterEqual(summary.unsafe, 1)
        self.assertFalse(os.path.exists(os.path.join(self.dir, "evil")))
        self.assertEqual(self._files().get("ok"), b"K")

    def test_file_dir_collision_is_counted_not_fatal(self):
        _make_zip(self.apk, [("lib", b"L"), ("lib/arm64/x.so", b"S"), ("z", b"Z")])
        summary = extract_members(self.apk, lambda n: True, self.out)
        self.assertEqual(summary, ExtractSummary(2, 0, 1))
        files = self._files()
        self.assertEqual(files["lib"], b"L")
        self.assertEqual(files["z"], b"Z")

    def test_dot_entry_does_not_replace_base_dir(self):
        _make_zip(self.apk, [(".", b"X"), ("a", b"A")])
        summary = extract_members(self.apk, lambda n: True, self.out)
        self.assertEqual(summary, ExtractSummary(1, 0, 1))
        self.assertTrue(os.path.isdir(self.out))
        self.assertEqual(self._files(), {"a": b"A"})

    def test_predicate_filters_entries(self):
        _make_zip(self.apk, [("res/a", b"1"), ("lib/b", b"2")])
        summary = extract_members(
            self.apk, lambda n: n.startswith("res/"), self.out)
        self.assertEqual(summary, ExtractSummary(1, 0, 0))
        self.assertEqual(self._files(), {"res/a": b"1"})

    def test_bad_archive_raises_extraction_error(self):
        with open(self.apk, "wb") as fh:
            fh.write(b"not a zip")
        with self.assertRaises(ExtractionError):
            extract_members(self.apk, lambda n: True, self.out)

    def test_summary_message(self):
        self.assertEqual(
            extract_summary_message(ExtractSummary(3, 0, 0), "app"),
            "Extracted 3 files to app")
        msg = extract_summary_message(ExtractSummary(3, 2, 1), "app")
        self.assertIn("2 unsafe entries skipped", msg)
        self.assertIn("1 entries could not be written", msg)


class TestActionSensitivity(unittest.TestCase):
    """Contents-tab buttons: busy wins over selection."""

    def test_busy_disables_everything(self):
        for has_sel, is_dir in ((False, False), (True, False), (True, True)):
            s = action_sensitivity(busy=True, has_selection=has_sel, is_dir=is_dir)
            self.assertFalse(s.open or s.extract or s.extract_all)

    def test_folder_selected_cannot_be_opened(self):
        s = action_sensitivity(busy=False, has_selection=True, is_dir=True)
        self.assertFalse(s.open)
        self.assertTrue(s.extract)
        self.assertTrue(s.extract_all)

    def test_file_selected(self):
        s = action_sensitivity(busy=False, has_selection=True, is_dir=False)
        self.assertTrue(s.open and s.extract and s.extract_all)

    def test_nothing_selected(self):
        s = action_sensitivity(busy=False, has_selection=False, is_dir=False)
        self.assertFalse(s.open or s.extract)
        self.assertTrue(s.extract_all)


class TestFallbackIconBounds(unittest.TestCase):
    """Zip-bomb guard and timeout propagation in fallback_icon."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.apk = os.path.join(self._tmp.name, "a.apk")

    def tearDown(self):
        self._tmp.cleanup()

    def _zip(self, entries):
        with zipfile.ZipFile(self.apk, "w", zipfile.ZIP_DEFLATED) as zf:
            for name, data in entries:
                zf.writestr(name, data)

    def test_oversized_candidate_is_skipped_for_smaller_one(self):
        # Highly compressible: tiny on disk, large when inflated.
        self._zip([("res/mipmap/ic_launcher.png", b"\0" * 4096),
                   ("res/drawable/icon.png", b"small")])
        self.assertEqual(fallback_icon(self.apk, None, limit=1024), b"small")

    def test_only_oversized_candidates_returns_none(self):
        self._zip([("res/mipmap/ic_launcher.png", b"\0" * 4096)])
        self.assertIsNone(fallback_icon(self.apk, None, limit=1024))

    def test_oversized_icon_path_falls_back_to_heuristic(self):
        self._zip([("res/big.png", b"\0" * 4096),
                   ("res/mipmap/ic_launcher.png", b"plain")])
        self.assertEqual(
            fallback_icon(self.apk, "res/big.png", limit=1024), b"plain")

    def test_default_limit_is_applied(self):
        self.assertEqual(Config.MAX_ICON_BYTES, 4 << 20)

    def test_timeout_propagates(self):
        from unittest import mock
        self._zip([("res/mipmap/ic_launcher.png", b"x")])

        def boom(*_a, **_k):
            raise OperationTimeoutError("alarm")

        with mock.patch("utils.read_member_bounded", boom), \
                self.assertRaises(OperationTimeoutError):
            fallback_icon(self.apk, None)


class TestReadMemberBounded(unittest.TestCase):

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.apk = os.path.join(self._tmp.name, "a.apk")
        with zipfile.ZipFile(self.apk, "w") as zf:
            zf.writestr("ten", b"0123456789")

    def tearDown(self):
        self._tmp.cleanup()

    def test_within_and_at_limit(self):
        with zipfile.ZipFile(self.apk) as zf:
            self.assertEqual(read_member_bounded(zf, "ten", 10), b"0123456789")
            self.assertEqual(read_member_bounded(zf, "ten", 100), b"0123456789")

    def test_over_limit_returns_none(self):
        with zipfile.ZipFile(self.apk) as zf:
            self.assertIsNone(read_member_bounded(zf, "ten", 9))

    def test_lying_header_is_capped_by_actual_read(self):
        from unittest import mock
        with zipfile.ZipFile(self.apk) as zf:
            # The size check sees a header claiming 1 byte; zf.open() then
            # gets the real 10-byte entry, which the read cap must catch.
            real = zf.getinfo("ten")
            fake = mock.Mock(file_size=1)
            with mock.patch.object(zf, "getinfo", side_effect=[fake, real]):
                self.assertIsNone(read_member_bounded(zf, "ten", 5))

    def test_missing_member_raises_keyerror(self):
        with zipfile.ZipFile(self.apk) as zf, self.assertRaises(KeyError):
            read_member_bounded(zf, "nope", 10)


class TestScanDeviceChanges(unittest.TestCase):
    """Hot-plug announcements across failed scans."""

    def test_first_scan_sets_baseline_silently(self):
        self.assertEqual(scan_device_changes(None, ["a", "b"]), ([], {"a", "b"}))

    def test_new_device_is_reported(self):
        self.assertEqual(scan_device_changes({"a"}, ["a", "b"]), (["b"], {"a", "b"}))

    def test_failed_scan_keeps_baseline(self):
        self.assertEqual(scan_device_changes({"a"}, None), ([], {"a"}))

    def test_recovery_after_failed_scan_is_silent(self):
        _new, known = scan_device_changes({"a", "b"}, None)
        new, known = scan_device_changes(known, ["a", "b"])
        self.assertEqual(new, [])
        self.assertEqual(known, {"a", "b"})

    def test_failure_before_first_scan_keeps_no_baseline(self):
        self.assertEqual(scan_device_changes(None, None), ([], None))

    def test_unplug_then_replug_is_reported(self):
        _new, known = scan_device_changes({"a"}, [])
        self.assertEqual(scan_device_changes(known, ["a"])[0], ["a"])


class TestSwitcherLayout(unittest.TestCase):

    def test_wide_main(self):
        self.assertEqual(switcher_layout("main", False), (True, False, False))

    def test_narrow_main(self):
        self.assertEqual(switcher_layout("main", True), (False, True, True))

    def test_non_main_pages_show_title_only(self):
        for narrow in (False, True):
            self.assertEqual(switcher_layout("empty", narrow), (False, False, True))


if __name__ == "__main__":
    # Set up logging for tests
    import logging
    logging.basicConfig(level=logging.DEBUG)
    
    # Run tests
    unittest.main()

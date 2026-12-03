#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Tests for apk_preview.py behaviour that needs GTK / the parser module.

Skipped when GTK4/libadwaita or a display is unavailable.
"""

import os
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

try:
    from gi.repository import Adw, Gtk

    import apk_preview

    _HAVE_GTK = Gtk.init_check()
    if _HAVE_GTK:
        Adw.init()
except (ImportError, ValueError) as exc:  # gi missing or wrong versions
    _HAVE_GTK = False
    _IMPORT_ERROR = exc


@unittest.skipUnless(_HAVE_GTK, "GTK4/libadwaita with a display required")
class TestPlainTextWidgets(unittest.TestCase):
    """Package-derived text must not be parsed as Pango markup."""

    def test_text_row_disables_markup_and_keeps_text(self):
        row = apk_preview._text_row("Tom & Jerry", "a <b> & c")
        self.assertFalse(row.get_use_markup())
        self.assertEqual(row.get_title(), "Tom & Jerry")
        self.assertEqual(row.get_subtitle(), "a <b> & c")

    def test_text_row_without_subtitle(self):
        row = apk_preview._text_row("Version")
        self.assertFalse(row.get_use_markup())

    def test_permission_row_is_plain_text(self):
        row = apk_preview.PermissionsTab._permission_row(
            "com.example.A&B<perm>", sensitive=False
        )
        self.assertFalse(row.get_use_markup())
        self.assertEqual(row.get_subtitle(), "com.example.A&B<perm>")


@unittest.skipUnless(_HAVE_GTK, "GTK4/libadwaita required")
class TestConcurrentParseKeepsStreams(unittest.TestCase):
    """Overlapping parse_apk calls must restore the real stdout/stderr."""

    def test_streams_restored_after_overlapping_parses(self):
        real_out, real_err = sys.stdout, sys.stderr
        entered = threading.Event()

        class SlowApk:
            # Fails after a delay; parse_apk only needs the redirect block
            # to run, so the error path is fine for this test.
            def __init__(self, _path):
                entered.set()
                time.sleep(0.05)
                raise RuntimeError("fake parser")

        with tempfile.TemporaryDirectory() as d:
            apk = os.path.join(d, "a.apk")
            with zipfile.ZipFile(apk, "w") as zf:
                zf.writestr("AndroidManifest.xml", b"")

            original = apk_preview._PyApk
            apk_preview._PyApk = SlowApk
            try:
                errors: list[BaseException] = []

                def run():
                    # SlowApk always fails, so parse_apk must raise
                    # ApkParseError; anything else is recorded as a failure.
                    try:
                        apk_preview.parse_apk(apk)
                    except apk_preview.ApkParseError as exc:
                        errors.append(exc)

                threads = [threading.Thread(target=run) for _ in range(4)]
                for t in threads:
                    t.start()
                    entered.wait(1)
                for t in threads:
                    t.join(5)
            finally:
                apk_preview._PyApk = original

        self.assertEqual(len(errors), 4)
        self.assertIs(sys.stdout, real_out)
        self.assertIs(sys.stderr, real_err)


def _sync_runner(job, on_done, on_error=None):
    """Synchronous stand-in for apk_preview._run_in_background."""
    try:
        result = job()
    except Exception as exc:
        if on_error is None:
            raise
        on_error(exc)
    else:
        on_done(result)


def _fake_window(**extra):
    """Just the window attributes the methods under test touch."""
    toasts: list[str] = []
    busy: list[bool] = []
    ns = SimpleNamespace(
        toasts=toasts,
        busy=busy,
        toast=toasts.append,
        _set_busy=busy.append,
        _open_temp_dirs=[],
        **extra,
    )
    return ns


def _load_thumbnailer():
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "apk-thumbnailer")
    loader = SourceFileLoader("apk_thumbnailer", path)
    module = module_from_spec(spec_from_loader("apk_thumbnailer", loader))
    loader.exec_module(module)
    return module


@unittest.skipUnless(_HAVE_GTK, "GTK4/libadwaita required")
class TestOpenEntryTempDir(unittest.TestCase):
    """Open must keep the extracted file alive until app shutdown."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.apk = os.path.join(self._tmp.name, "a.apk")
        with zipfile.ZipFile(self.apk, "w") as zf:
            zf.writestr("res/raw/song.ogg", b"OGG")
        self.info = SimpleNamespace(path=self.apk)
        patcher = mock.patch.object(apk_preview, "_run_in_background", _sync_runner)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self._tmp.cleanup)

    def _item(self, path):
        return SimpleNamespace(path=path, name=os.path.basename(path), is_dir=False)

    def test_file_survives_job_and_is_removed_on_cleanup(self):
        win = _fake_window()
        with mock.patch.object(
            apk_preview.Gio.AppInfo, "launch_default_for_uri"
        ) as launch:
            apk_preview.ApkPreviewWindow.open_entry(
                win, self.info, self._item("res/raw/song.ogg")
            )
        self.assertEqual(len(win._open_temp_dirs), 1)
        out_dir = win._open_temp_dirs[0]
        out_file = os.path.join(out_dir, "song.ogg")
        # Still there after the job returned; keeps the original basename.
        with open(out_file, "rb") as fh:
            self.assertEqual(fh.read(), b"OGG")
        launch.assert_called_once()
        self.assertTrue(launch.call_args[0][0].endswith("/song.ogg"))
        self.assertEqual(win.busy, [True, False])

        apk_preview.ApkPreviewWindow.cleanup_open_temp_dirs(win)
        self.assertFalse(os.path.exists(out_dir))
        self.assertEqual(win._open_temp_dirs, [])

    def test_failed_extract_removes_temp_dir(self):
        win = _fake_window()
        created: list[str] = []
        real_mkdtemp = tempfile.mkdtemp

        def tracking_mkdtemp(*a, **k):
            created.append(real_mkdtemp(*a, **k))
            return created[-1]

        with mock.patch.object(apk_preview.tempfile, "mkdtemp", tracking_mkdtemp):
            apk_preview.ApkPreviewWindow.open_entry(
                win, self.info, self._item("missing.bin")
            )
        self.assertEqual(len(created), 1)
        self.assertFalse(os.path.exists(created[0]))
        self.assertEqual(win._open_temp_dirs, [])
        self.assertTrue(win.toasts[-1].startswith("Could not open entry"))
        self.assertEqual(win.busy, [True, False])


@unittest.skipUnless(_HAVE_GTK, "GTK4/libadwaita required")
class TestParsePermissions(unittest.TestCase):
    """Requested permissions are de-duplicated; declared ones exclude them."""

    def test_dedup_keeps_order(self):
        class FakeApk:
            packagename = "com.example.app"
            icon_data = b"PNG"
            icon_info = None
            version_name = "1.0"
            version_code = 1

            def __init__(self, _path):
                pass

            def get_app_name(self):
                return "Example"

            def get_min_sdk_version(self):
                return "21"

            def get_effective_target_sdk_version(self):
                return "34"

            def get_permissions(self):
                return [
                    "android.permission.CAMERA",
                    "android.permission.INTERNET",
                    "android.permission.CAMERA",
                ]

            def get_declared_permissions(self):
                return [
                    "com.example.PERM",
                    "android.permission.INTERNET",
                    "com.example.PERM",
                ]

        with tempfile.TemporaryDirectory() as d:
            apk = os.path.join(d, "a.apk")
            with zipfile.ZipFile(apk, "w") as zf:
                zf.writestr("AndroidManifest.xml", b"")
            with mock.patch.object(apk_preview, "_PyApk", FakeApk):
                info = apk_preview.parse_apk(apk)
        self.assertEqual(
            info.permissions,
            ["android.permission.CAMERA", "android.permission.INTERNET"],
        )
        self.assertEqual(info.declared_permissions, ["com.example.PERM"])


@unittest.skipUnless(_HAVE_GTK, "GTK4/libadwaita required")
class TestDeviceScan(unittest.TestCase):
    """Refresh flag reset and hot-plug toasts across failed scans."""

    def test_failed_scan_resets_refresh_flag(self):
        win = _fake_window(
            _devices_refreshing=False, _on_devices_ready=lambda _devices: None
        )

        def failing_runner(_job, _on_done, on_error=None):
            on_error(RuntimeError("adb exploded"))

        with mock.patch.object(apk_preview, "_run_in_background", failing_runner):
            apk_preview.ApkPreviewWindow.refresh_devices(win)
        self.assertFalse(win._devices_refreshing)

    def test_refresh_is_skipped_while_one_is_running(self):
        win = _fake_window(_devices_refreshing=True)
        runner = mock.Mock()
        with mock.patch.object(apk_preview, "_run_in_background", runner):
            apk_preview.ApkPreviewWindow.refresh_devices(win)
        runner.assert_not_called()

    def test_no_toasts_after_failed_scan_recovers(self):
        dev = apk_preview.AdbDevice
        phones = [dev("s1", "device", "Pixel 8"), dev("s2", "unauthorized", "")]
        win = _fake_window(_known_serials=None)
        announce = apk_preview.ApkPreviewWindow._announce_new_devices

        announce(win, phones)  # baseline: silent
        announce(win, None)  # adb timed out
        announce(win, phones)  # recovered: still silent
        self.assertEqual(win.toasts, [])

        announce(win, phones + [dev("s3", "device", "Tab")])
        self.assertEqual(win.toasts, ["Tab connected"])

    def test_toast_text_per_state(self):
        dev = apk_preview.AdbDevice
        win = _fake_window(_known_serials=set())
        apk_preview.ApkPreviewWindow._announce_new_devices(
            win,
            [
                dev("a", "device", "Pixel"),
                dev("b", "unauthorized", ""),
                dev("c", "offline", "Old"),
            ],
        )
        self.assertEqual(
            win.toasts,
            [
                "Pixel connected",
                "b connected — check the phone screen for USB debugging",
                "Old connected (offline)",
            ],
        )


@unittest.skipUnless(_HAVE_GTK, "GTK4/GdkPixbuf required")
class TestThumbnailerTimeout(unittest.TestCase):
    """The SIGALRM watchdog must surface as a timeout, never be swallowed."""

    @classmethod
    def setUpClass(cls):
        cls.thumb = _load_thumbnailer()

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.apk = os.path.join(self._tmp.name, "a.apk")
        with zipfile.ZipFile(self.apk, "w") as zf:
            zf.writestr("res/mipmap/ic_launcher.png", b"x")
        self.out = os.path.join(self._tmp.name, "out.png")

    def _raise_timeout(self, *_a, **_k):
        raise self.thumb.OperationTimeoutError("alarm")

    def test_decode_reraises_timeout(self):
        from gi.repository import GdkPixbuf

        with (
            mock.patch.object(GdkPixbuf, "PixbufLoader", self._raise_timeout),
            self.assertRaises(self.thumb.OperationTimeoutError),
        ):
            self.thumb._decode(b"data", 128)

    def test_extract_icon_reraises_parser_timeout(self):
        import pyaxmlparser

        with (
            mock.patch.object(pyaxmlparser, "APK", self._raise_timeout),
            self.assertRaises(self.thumb.OperationTimeoutError),
        ):
            self.thumb._extract_icon(self.apk)

    def _run_main(self):
        argv = ["apk-thumbnailer", self.apk, self.out, "128"]
        with (
            mock.patch.object(sys, "argv", argv),
            self.assertLogs("apkpreview", level="ERROR") as logs,
        ):
            code = self.thumb.main()
        return code, "\n".join(logs.output)

    def test_main_reports_timeout_from_fallback_icon(self):
        with mock.patch.object(self.thumb, "fallback_icon", self._raise_timeout):
            code, log = self._run_main()
        self.assertEqual(code, 1)
        self.assertIn("timed out", log)
        self.assertNotIn("No icon found", log)

    def test_main_reports_timeout_from_decode(self):
        with mock.patch.object(self.thumb, "_decode", self._raise_timeout):
            code, log = self._run_main()
        self.assertEqual(code, 1)
        self.assertIn("timed out", log)
        self.assertNotIn("Failed to decode", log)


if __name__ == "__main__":
    unittest.main()


@unittest.skipUnless(_HAVE_GTK, "GTK4/libadwaita with a display required")
class TestApplicationShutdown(unittest.TestCase):
    """do_shutdown must chain up to Adw.Application without raising."""

    def test_shutdown_without_window(self):
        app = apk_preview.ApkPreviewApp()
        app.do_shutdown()

    def test_shutdown_cleans_open_temp_dirs(self):
        app = apk_preview.ApkPreviewApp()
        window = mock.Mock()
        app._window = window
        app.do_shutdown()
        window.cleanup_open_temp_dirs.assert_called_once_with()

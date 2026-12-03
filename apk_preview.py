#!/usr/bin/env -S python3 -I
# SPDX-License-Identifier: MIT
"""APK Preview — inspect Android packages on the Linux desktop.

A GTK4 / libadwaita application that opens ``.apk`` files and shows:

* **Overview** — app icon, name, package, versions, SDK levels, checksum
* **Permissions** — requested and custom permissions with human descriptions
* **Contents** — a browsable tree of everything inside the package, with
  *Open* and *Extract* actions for every entry

Manifest and resource parsing is done with
`pyaxmlparser <https://github.com/appknox/pyaxmlparser>`_; the package
itself (which is a plain zip archive) is read with :mod:`zipfile`.

Usage::

    python3 apk_preview.py [FILE.apk]
"""

from __future__ import annotations

import contextlib
import dataclasses
import hashlib
import io
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import zipfile
from collections.abc import Callable

import gi

# python3 -I (isolated mode) keeps the script directory off sys.path;
# restore it so the shared utils module next to this file is importable.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from utils import (
    PERMISSION_DESCRIPTIONS,
    SENSITIVE_PERMISSIONS,
    ApkParseError,
    Config,
    ExtractionError,
    ExtractSummary,
    _api_display,
    _entry_mtime,
    action_sensitivity,
    extract_member_atomic,
    extract_members,
    extract_summary_message,
    fallback_icon,
    human_size,
    logger,
    scan_device_changes,
    switcher_layout,
)

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gdk, GdkPixbuf, Gio, GLib, GObject, Gtk, Pango
from pyaxmlparser import APK as _PyApk

APP_ID = "io.github.apkpreview"
APP_NAME = "APK Preview"
APP_VERSION = "2.0.1"


# --------------------------------------------------------------------------
# Parsing
# --------------------------------------------------------------------------

#: Serialises the pyaxmlparser section of :func:`parse_apk`, which
#: temporarily redirects the process-wide stdout/stderr.
_PARSE_LOCK = threading.Lock()


@dataclasses.dataclass
class ApkEntry:
    """Metadata of a single entry inside the package."""

    path: str
    size: int
    mtime: str  # pre-formatted


@dataclasses.dataclass
class ApkInfo:
    """Everything the UI needs about one package."""

    path: str
    name: str
    package: str
    version_name: str
    version_code: str
    min_sdk: str | None
    target_sdk: str | None
    permissions: list[str]
    declared_permissions: list[str]
    icon_bytes: bytes | None
    sha256: str
    file_size: int
    entries: list[ApkEntry]
    n_files: int
    uncompressed_size: int


def parse_apk(
    path: str, progress: Callable[[float, str], None] | None = None
) -> ApkInfo:
    """Parse *path* off the main thread and return an :class:`ApkInfo`.

    pyaxmlparser is fairly chatty on stderr for packages with exotic
    resources, so all of its diagnostics are swallowed here.

    Args:
        path: Path to the APK file to parse
        progress: Optional ``callback(fraction, text)`` reporting parse
            phases; invoked from the worker thread, so it must marshal
            UI updates itself (e.g. via ``GLib.idle_add``).

    Returns:
        ApkInfo object containing all parsed information

    Raises:
        ApkParseError: If the APK cannot be parsed
    """
    logger.info(f"Parsing APK: {path}")

    def report(fraction: float, text: str) -> None:
        if progress is not None:
            progress(fraction, text)

    report(0.0, "Reading file…")

    # Calculate SHA-256 and file size
    sha = hashlib.sha256()
    file_size = 0
    try:
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                sha.update(chunk)
                file_size += len(chunk)
    except Exception as e:
        logger.error(f"Failed to read APK file {path}: {e}")
        raise ApkParseError(f"Cannot read file: {e}") from e

    report(0.4, "Parsing manifest…")

    # Parse APK with pyaxmlparser
    sink = io.StringIO()
    try:
        # redirect_std* swaps process-wide globals; without the lock two
        # overlapping parses can restore each other's sink and leave
        # sys.stderr pointing at a StringIO for good.
        with (
            _PARSE_LOCK,
            contextlib.redirect_stderr(sink),
            contextlib.redirect_stdout(sink),
        ):
            apk = _PyApk(path)

            name = ""
            with contextlib.suppress(Exception):
                name = apk.get_app_name() or ""
            if not name:
                with contextlib.suppress(Exception):
                    name = (apk.packagename or "").rsplit(".", 1)[-1]
            if not name:
                name = os.path.basename(path)

            package = "—"
            with contextlib.suppress(Exception):
                package = apk.packagename or "—"

            icon_bytes: bytes | None = None
            with contextlib.suppress(Exception):
                icon_bytes = apk.icon_data
            icon_path = None
            with contextlib.suppress(Exception):
                icon_path = apk.icon_info or None
            if not icon_bytes or icon_bytes.lstrip().startswith(b"<"):
                icon_bytes = fallback_icon(path, icon_path)

            version_name, version_code = "—", "—"
            min_sdk = target_sdk = None
            with contextlib.suppress(Exception):
                version_name = str(apk.version_name or "—")
            with contextlib.suppress(Exception):
                version_code = str(apk.version_code)
            with contextlib.suppress(Exception):
                min_sdk = apk.get_min_sdk_version()
            with contextlib.suppress(Exception):
                target_sdk = apk.get_effective_target_sdk_version()

            permissions: list[str] = []
            declared: list[str] = []
            with contextlib.suppress(Exception):
                # dict.fromkeys dedupes while keeping order; pyaxmlparser
                # can return the same permission twice.
                permissions = list(dict.fromkeys(apk.get_permissions() or []))
            with contextlib.suppress(Exception):
                declared = [
                    p
                    for p in dict.fromkeys(apk.get_declared_permissions() or [])
                    if p not in permissions
                ]

    except Exception as e:
        logger.error(f"Failed to parse APK {path} with pyaxmlparser: {e}")
        raise ApkParseError(f"Failed to parse APK: {e}") from e

    report(0.8, "Listing contents…")

    # Extract file entries
    entries: list[ApkEntry] = []
    n_files = 0
    uncompressed = 0
    try:
        with zipfile.ZipFile(path) as zf:
            for zi in zf.infolist():
                if zi.is_dir():
                    continue
                entries.append(ApkEntry(zi.filename, zi.file_size, _entry_mtime(zi)))
                n_files += 1
                uncompressed += zi.file_size
    except Exception as e:
        logger.error(f"Failed to read APK contents {path}: {e}")
        raise ApkParseError(f"Failed to read package contents: {e}") from e

    logger.info(f"Successfully parsed APK: {name} ({package})")

    return ApkInfo(
        path=os.path.abspath(path),
        name=name,
        package=package,
        version_name=str(version_name),
        version_code=str(version_code),
        min_sdk=str(min_sdk) if min_sdk else None,
        target_sdk=str(target_sdk) if target_sdk else None,
        permissions=permissions,
        declared_permissions=declared,
        icon_bytes=icon_bytes,
        sha256=sha.hexdigest(),
        file_size=file_size,
        entries=entries,
        n_files=n_files,
        uncompressed_size=uncompressed,
    )


def bytes_to_paintable(data: bytes | None):
    """Decode icon *data* into a :class:`Gdk.Paintable`, or ``None``."""
    if not data:
        return None
    try:
        return Gdk.Texture.new_from_bytes(GLib.Bytes.new(data))
    except GLib.Error:
        pass  # e.g. webp — fall back to the pixbuf loaders below
    loader = GdkPixbuf.PixbufLoader()
    try:
        loader.write(data)
        loader.close()
        return loader.get_pixbuf()
    except GLib.Error:
        with contextlib.suppress(GLib.Error):
            loader.close()
        return None


# --------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------


def _text_row(title: str, subtitle: str | None = None) -> Adw.ActionRow:
    """An action row whose title/subtitle are plain text, not Pango markup.

    Rows show package- and filesystem-derived strings (paths, version
    names, permission names, device models); with markup parsing on, a
    stray ``&`` or ``<`` makes GTK reject the text and show nothing.
    """
    row = Adw.ActionRow(title=title, use_markup=False)
    if subtitle is not None:
        row.set_subtitle(subtitle)
    return row


def _clear_box(box: Gtk.Widget) -> None:
    """Remove every child of a container."""
    child = box.get_first_child()
    while child is not None:
        nxt = child.get_next_sibling()
        box.remove(child)
        child = nxt


def _copy_button(text_getter, window: ApkPreviewWindow) -> Gtk.Button:
    """A flat circular button that copies the text returned by *text_getter*
    and raises a toast. The getter is evaluated on click, so the button can
    follow a row whose value changes when a new package is loaded."""
    btn = Gtk.Button(
        icon_name="edit-copy-symbolic",
        tooltip_text="Copy to clipboard",
        css_classes=["flat", "circular"],
        valign=Gtk.Align.CENTER,
    )
    btn.connect("clicked", lambda *_: window.clipboard_copy(text_getter()))
    return btn


# --------------------------------------------------------------------------
# Background jobs
# --------------------------------------------------------------------------


def _run_in_background(job, on_done, on_error=None) -> None:
    """Run *job* in a worker thread and deliver the result on the main loop.

    ``on_done(result)`` / ``on_error(exception)`` are invoked via
    ``GLib.idle_add`` so they can touch widgets safely. Jobs cannot be
    cancelled; callers discard stale results themselves (e.g. the
    ``_load_seq`` token in :meth:`ApkPreviewWindow.open_apk`).
    """

    def worker() -> None:
        try:
            result = job()
        except Exception as exc:  # noqa: BLE001 - surfaced to the user
            logger.error(f"Background job failed: {exc}")
            if on_error is not None:
                GLib.idle_add(on_error, exc)
        else:
            GLib.idle_add(on_done, result)

    threading.Thread(target=worker, daemon=True).start()


_ICON_CACHE: dict[str, Gio.Icon] = {}


def _mime_icon(filename: str) -> Gio.Icon | None:
    """A symbolic GIcon matching the file type of *filename*."""
    ext = os.path.splitext(filename)[1].lower()
    icon = _ICON_CACHE.get(ext)
    if icon is None:
        try:
            ctype, _uncertain = Gio.content_type_guess(filename=filename)
            icon = Gio.content_type_get_symbolic_icon(ctype)
        except Exception:
            icon = None
        _ICON_CACHE[ext] = icon
    return icon


# --------------------------------------------------------------------------
# ADB integration
# --------------------------------------------------------------------------


@dataclasses.dataclass
class AdbDevice:
    """One entry from ``adb devices -l``."""

    serial: str
    state: str  # 'device', 'unauthorized', 'offline', …
    model: str  # best-effort human-readable name, may be empty

    @property
    def label(self) -> str:
        return self.model or self.serial

    @property
    def ready(self) -> bool:
        return self.state == "device"


def list_adb_devices() -> list[AdbDevice] | None:
    """Return the connected devices, or ``None`` if adb is unavailable."""
    logger.debug("Listing ADB devices")
    try:
        proc = subprocess.run(
            ["adb", "devices", "-l"],
            capture_output=True,
            text=True,
            timeout=15,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError) as e:
        logger.warning(f"ADB not available: {e}")
        return None

    devices: list[AdbDevice] = []
    for line in proc.stdout.splitlines()[1:]:  # skip the header line
        parts = line.split()
        if len(parts) < 2:
            continue
        model = ""
        for part in parts[2:]:
            if part.startswith("model:"):
                model = part[len("model:") :].replace("_", " ")
        devices.append(AdbDevice(serial=parts[0], state=parts[1], model=model))

    logger.debug(f"Found {len(devices)} ADB devices")
    return devices


def adb_install(serial: str, apk_path: str) -> tuple[bool, str]:
    """Install *apk_path* on *serial*, keeping existing data on update.

    Returns ``(success, tail of adb output)`` for error reporting.
    """
    logger.info(f"Installing {apk_path} on device {serial}")
    try:
        proc = subprocess.run(
            ["adb", "-s", serial, "install", "-r", "-t", apk_path],
            capture_output=True,
            text=True,
            timeout=900,
        )
    except (subprocess.TimeoutExpired, OSError) as exc:
        logger.error(f"ADB install failed: {exc}")
        return False, str(exc)

    output = ((proc.stdout or "") + (proc.stderr or "")).strip()
    ok = proc.returncode == 0 and "Success" in output

    if ok:
        logger.info(f"Successfully installed on {serial}")
    else:
        logger.error(f"ADB install failed with output: {output}")

    return ok, output[-400:] or f"adb exited with code {proc.returncode}"


# --------------------------------------------------------------------------
# Overview tab
# --------------------------------------------------------------------------


class OverviewTab(Gtk.ScrolledWindow):
    """App icon, human-readable details and file information."""

    def __init__(self, window: ApkPreviewWindow):
        super().__init__(propagate_natural_width=True, propagate_natural_height=True)
        self.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)

        self._window = window

        page = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=18,
            margin_top=24,
            margin_bottom=24,
            margin_start=12,
            margin_end=12,
        )
        clamp = Adw.Clamp(maximum_size=650, tightening_threshold=550, child=page)
        self.set_child(clamp)

        # Hero — icon, app name and package name.
        hero = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=8,
            halign=Gtk.Align.CENTER,
            margin_top=18,
        )
        self._icon = Gtk.Image(pixel_size=128, css_classes=["icon-dropshadow"])
        self._title = Gtk.Label(
            css_classes=["title-2"], wrap=True, justify=Gtk.Justification.CENTER
        )
        self._package = Gtk.Label(
            css_classes=["dim-label", "monospace"],
            wrap=True,
            justify=Gtk.Justification.CENTER,
        )
        self._subtitle = Gtk.Label(
            css_classes=["dim-label"], wrap=True, justify=Gtk.Justification.CENTER
        )
        hero.append(self._icon)
        hero.append(self._title)
        hero.append(self._package)
        hero.append(self._subtitle)
        page.append(hero)

        # Details group.
        self._group_details = Adw.PreferencesGroup(title="Details")
        self._row_version = self._plain_row("Version")
        self._row_min_sdk = self._plain_row("Minimum SDK")
        self._row_target_sdk = self._plain_row("Target SDK")
        self._row_size = self._plain_row("APK size")
        self._group_details.add(self._row_version)
        self._group_details.add(self._row_min_sdk)
        self._group_details.add(self._row_target_sdk)
        self._group_details.add(self._row_size)
        page.append(self._group_details)

        # Integrity group.
        self._sha_text = ""
        self._path_text = ""
        self._group_file = Adw.PreferencesGroup(title="Integrity")
        self._row_sha = _text_row("SHA-256 checksum")
        self._row_sha.add_suffix(_copy_button(lambda: self._sha_text, self._window))
        self._group_file.add(self._row_sha)
        self._row_path = _text_row("File path")
        self._row_path.add_suffix(_copy_button(lambda: self._path_text, self._window))
        reveal = Gtk.Button(
            icon_name="folder-open-symbolic",
            tooltip_text="Reveal in file manager",
            css_classes=["flat", "circular"],
            valign=Gtk.Align.CENTER,
        )
        reveal.connect("clicked", self._on_reveal)
        self._row_path.add_suffix(reveal)
        self._group_file.add(self._row_path)
        page.append(self._group_file)

    # -- building blocks ---------------------------------------------------

    @staticmethod
    def _plain_row(title: str) -> Adw.ActionRow:
        return _text_row(title)

    @staticmethod
    def _set_subtitle(row: Adw.ActionRow, text: str) -> None:
        row.set_subtitle(text if text else "—")

    # -- actions -------------------------------------------------------------

    def _on_reveal(self, *_args) -> None:
        if self._window.info is None:
            return
        folder = Gio.File.new_for_path(os.path.dirname(self._window.info.path))
        try:
            launcher = folder.query_default_handler()
            launcher.launch([folder])
        except GLib.Error as e:
            logger.error(f"Failed to reveal {folder.get_path()}: {e}")
            self._window.toast("Could not open the file manager")

    # -- public API -----------------------------------------------------------

    def set_info(self, info: ApkInfo) -> None:
        paintable = bytes_to_paintable(info.icon_bytes)
        if paintable is not None:
            self._icon.set_from_paintable(paintable)
        else:
            self._icon.set_from_icon_name("application-x-executable-symbolic")

        self._title.set_text(info.name)
        self._package.set_text(info.package)
        self._subtitle.set_text(
            f"{os.path.basename(info.path)}  ·  {human_size(info.file_size)}"
        )

        self._set_subtitle(
            self._row_version, f"{info.version_name} ({info.version_code})"
        )
        self._set_subtitle(self._row_min_sdk, _api_display(info.min_sdk))
        self._set_subtitle(self._row_target_sdk, _api_display(info.target_sdk))
        self._set_subtitle(
            self._row_size, f"{human_size(info.file_size)}  ·  {info.n_files:,} entries"
        )

        self._set_subtitle(self._row_sha, info.sha256)
        self._set_subtitle(self._row_path, info.path)
        self._sha_text = info.sha256
        self._path_text = info.path


# --------------------------------------------------------------------------
# Permissions tab
# --------------------------------------------------------------------------


class PermissionsTab(Gtk.ScrolledWindow):
    """Requested permissions, grouped by sensitivity, with live search."""

    def __init__(self, window: ApkPreviewWindow):
        super().__init__(propagate_natural_width=True, propagate_natural_height=True)
        self.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)

        page = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=18,
            margin_top=24,
            margin_bottom=24,
            margin_start=12,
            margin_end=12,
        )
        clamp = Adw.Clamp(maximum_size=650, tightening_threshold=550, child=page)
        self.set_child(clamp)

        self._search = Gtk.SearchEntry(
            placeholder_text="Search permissions…",
            hexpand=True,
        )
        self._search.connect("search-changed", self._on_search_changed)
        page.append(self._search)

        self._content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        page.append(self._content)

        self._no_results = Gtk.Label(
            label="No matching permissions",
            css_classes=["dim-label"],
            halign=Gtk.Align.CENTER,
            margin_top=24,
        )
        page.append(self._no_results)

        self._empty = Adw.StatusPage(
            icon_name="security-high-symbolic",
            title="No permissions",
            description="This application does not request any special permissions.",
            hexpand=True,
        )
        page.append(self._empty)

        self._groups: list[tuple[Adw.PreferencesGroup, list[Adw.ActionRow]]] = []

    # -- building ------------------------------------------------------------

    def _build_group(self, title: str) -> Adw.PreferencesGroup:
        group = Adw.PreferencesGroup(title=title)
        self._content.append(group)
        return group

    @staticmethod
    def _permission_row(perm: str, sensitive: bool) -> Adw.ActionRow:
        short = perm.rsplit(".", 1)[-1].replace("_", " ").title()
        title = PERMISSION_DESCRIPTIONS.get(perm, short)
        row = _text_row(title, perm)
        if sensitive:
            warn = Gtk.Image(
                icon_name="dialog-warning-symbolic",
                css_classes=["error"],
                tooltip_text="Sensitive permission — requires explicit user consent",
            )
            row.add_prefix(warn)
        return row

    # -- public API ----------------------------------------------------------

    def set_info(self, info: ApkInfo) -> None:
        _clear_box(self._content)
        self._groups.clear()

        has_any = bool(info.permissions or info.declared_permissions)
        self._search.set_visible(has_any)
        self._empty.set_visible(not has_any)
        self._no_results.set_visible(False)
        if not has_any:
            return

        sensitive = [p for p in info.permissions if p in SENSITIVE_PERMISSIONS]
        other = [p for p in info.permissions if p not in SENSITIVE_PERMISSIONS]

        spec = (
            ("Sensitive permissions", sensitive, True),
            ("Other permissions", other, False),
            ("Custom permissions", info.declared_permissions, False),
        )
        for title, perms, sensitive_flag in spec:
            if not perms:
                continue
            group = self._build_group(f"{title} ({len(perms)})")
            rows = []
            for perm in perms:
                row = self._permission_row(perm, sensitive_flag)
                group.add(row)
                rows.append(row)
            self._groups.append((group, rows))

        self._on_search_changed()

    # -- filtering -----------------------------------------------------------

    def _on_search_changed(self, *_args) -> None:
        query = self._search.get_text().strip().lower()
        visible_rows = 0
        for group, rows in self._groups:
            group_visible = False
            for row in rows:
                match = query in self._row_text(row)
                row.set_visible(match)
                group_visible = group_visible or match
            group.set_visible(group_visible)
            if group_visible:
                visible_rows += len([r for r in rows if r.get_visible()])
        self._no_results.set_visible(query != "" and visible_rows == 0)

    @staticmethod
    def _row_text(row: Adw.ActionRow) -> str:
        return f"{row.get_title()} {row.get_subtitle()}".lower()


# --------------------------------------------------------------------------
# Contents tab
# --------------------------------------------------------------------------


class EntryItem(GObject.Object):
    """One row (file or folder) in the contents tree."""

    __gtype_name__ = "ApkEntryItem"

    def __init__(
        self,
        name: str,
        path: str,
        is_dir: bool,
        size_text: str,
        mtime_text: str,
        icon: Gio.Icon | None,
    ):
        super().__init__()
        self.name = name
        self.path = path
        self.is_dir = is_dir
        self.size_text = size_text
        self.mtime_text = mtime_text
        self.icon = icon
        self.children: Gio.ListStore | None = (
            Gio.ListStore.new(EntryItem) if is_dir else None
        )


class _DirNode:
    """Intermediate tree structure used while building the store."""

    def __init__(self) -> None:
        self.dirs: dict[str, _DirNode] = {}
        self.files: list[ApkEntry] = []

    def total_size(self) -> int:
        total = sum(f.size for f in self.files)
        return total + sum(child.total_size() for child in self.dirs.values())


class ContentsTab(Gtk.Box):
    """Tree view of the package with open / extract actions."""

    def __init__(self, window: ApkPreviewWindow):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)

        self._window = window
        self._info: ApkInfo | None = None
        self._busy = False

        # -- toolbar ----------------------------------------------------------
        toolbar = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=6,
            css_classes=["toolbar"],
        )
        self._count_label = Gtk.Label(css_classes=["dim-label"], hexpand=True, xalign=0)
        toolbar.append(self._count_label)

        self._open_btn = Gtk.Button(
            icon_name="document-open-symbolic",
            tooltip_text="Open the selected file with the default application",
            css_classes=["flat"],
        )
        self._open_btn.connect("clicked", self._on_open)
        toolbar.append(self._open_btn)

        self._extract_btn = Gtk.Button(
            icon_name="document-save-symbolic",
            tooltip_text="Save the selected entry outside the package",
            css_classes=["flat"],
        )
        self._extract_btn.connect("clicked", self._on_extract)
        toolbar.append(self._extract_btn)

        self._extract_all_btn = Gtk.Button(label="Extract All…", css_classes=["flat"])
        self._extract_all_btn.connect("clicked", self._on_extract_all)
        toolbar.append(self._extract_all_btn)

        self.append(toolbar)

        # -- tree ---------------------------------------------------------------
        self._store = Gio.ListStore(item_type=EntryItem)
        tree_model = Gtk.TreeListModel.new(self._store, False, False, self._traverse)
        self._selection = Gtk.SingleSelection.new(tree_model)
        self._selection.set_autoselect(False)
        self._selection.connect("selection-changed", self._on_selection_changed)

        view = Gtk.ColumnView(model=self._selection, css_classes=["rich-list"])
        view.set_show_row_separators(True)
        view.connect("activate", self._on_row_activated)
        view.append_column(self._name_column())
        view.append_column(self._text_column("Size", "size_text", 110))
        view.append_column(self._text_column("Modified", "mtime_text", 150))

        scroller = Gtk.ScrolledWindow(
            child=view,
            vexpand=True,
        )
        scroller.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        self.append(scroller)

        self._on_selection_changed()

    # -- model ---------------------------------------------------------------

    def _traverse(self, item, _user_data=None):
        """TreeListModel expansion callback: children of a directory row."""
        if isinstance(item, EntryItem) and item.is_dir:
            return item.children
        return None

    def _name_column(self) -> Gtk.ColumnViewColumn:
        factory = Gtk.SignalListItemFactory()

        def setup(_factory, list_item):
            expander = Gtk.TreeExpander()
            icon = Gtk.Image(pixel_size=16)
            label = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END)
            box = Gtk.Box(spacing=8)
            box.append(expander)
            box.append(icon)
            box.append(label)
            list_item.set_child(box)

        def bind(_factory, list_item):
            row = list_item.get_item()  # Gtk.TreeListRow (passthrough=False)
            item = row.get_item()
            box = list_item.get_child()
            expander = box.get_first_child()
            icon = expander.get_next_sibling()
            label = icon.get_next_sibling()
            expander.set_list_row(row)
            label.set_text(item.name)
            if item.is_dir:
                icon.set_from_icon_name("folder-symbolic")
            elif item.icon is not None:
                icon.set_from_gicon(item.icon)
            else:
                icon.set_from_icon_name("text-x-generic-symbolic")

        factory.connect("setup", setup)
        factory.connect("bind", bind)

        column = Gtk.ColumnViewColumn(title="Name", factory=factory, expand=True)
        column.set_resizable(True)
        return column

    def _text_column(self, title: str, attr: str, width: int) -> Gtk.ColumnViewColumn:
        factory = Gtk.SignalListItemFactory()

        def setup(_factory, list_item):
            label = Gtk.Label(xalign=1.0, css_classes=["dim-label"])
            list_item.set_child(label)

        def bind(_factory, list_item):
            row = list_item.get_item()
            item = row.get_item()
            label = list_item.get_child()
            label.set_text(getattr(item, attr))

        factory.connect("setup", setup)
        factory.connect("bind", bind)

        column = Gtk.ColumnViewColumn(title=title, factory=factory, fixed_width=width)
        column.set_resizable(True)
        return column

    # -- public API ----------------------------------------------------------

    def set_info(self, info: ApkInfo) -> None:
        self._info = info
        self._store.remove_all()

        root = _DirNode()
        for entry in info.entries:
            parts = [p for p in entry.path.split("/") if p]
            if not parts:
                continue
            node = root
            for part in parts[:-1]:
                node = node.dirs.setdefault(part, _DirNode())
            if entry.path.endswith("/"):
                node.dirs.setdefault(parts[-1], _DirNode())
            else:
                node.files.append(entry)

        self._fill_store(self._store, root, "")

        self._count_label.set_text(
            f"{info.n_files:,} files · {human_size(info.uncompressed_size)}"
        )

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        self._update_actions()

    def _update_actions(self) -> None:
        """Single source of truth for the action buttons' sensitivity."""
        item = self.selected_item()
        state = action_sensitivity(
            busy=self._busy,
            has_selection=item is not None,
            is_dir=item is not None and item.is_dir,
        )
        self._open_btn.set_sensitive(state.open)
        self._extract_btn.set_sensitive(state.extract)
        self._extract_all_btn.set_sensitive(state.extract_all)

    # -- helpers ---------------------------------------------------------------

    def _fill_store(self, store: Gio.ListStore, node: _DirNode, prefix: str) -> None:
        for name in sorted(node.dirs):
            child = node.dirs[name]
            item = EntryItem(
                name=name,
                path=prefix + name + "/",
                is_dir=True,
                size_text=human_size(child.total_size()),
                mtime_text="—",
                icon=None,
            )
            self._fill_store(item.children, child, item.path)
            store.append(item)

        for entry in sorted(node.files, key=lambda e: e.path):
            item = EntryItem(
                name=os.path.basename(entry.path),
                path=entry.path,
                is_dir=False,
                size_text=human_size(entry.size),
                mtime_text=entry.mtime,
                icon=_mime_icon(entry.path),
            )
            store.append(item)

    def selected_item(self) -> EntryItem | None:
        """The currently selected row, or ``None``."""
        row = self._selection.get_selected_item()
        return row.get_item() if row is not None else None

    # -- callbacks ------------------------------------------------------------

    def _on_selection_changed(self, *_args) -> None:
        self._update_actions()

    def _on_row_activated(self, _view, position) -> None:
        row = self._selection.get_item(position)
        if row is None:
            return
        item = row.get_item()
        if not item.is_dir and self._info is not None:
            self._window.open_entry(self._info, item)

    def _on_open(self, *_args) -> None:
        item = self.selected_item()
        if item is not None and not item.is_dir and self._info is not None:
            self._window.open_entry(self._info, item)

    def _on_extract(self, *_args) -> None:
        item = self.selected_item()
        if item is None or self._info is None:
            return
        if item.is_dir:
            self._window.extract_dir(self._info, item)
        else:
            self._window.extract_entry(self._info, item)

    def _on_extract_all(self, *_args) -> None:
        if self._info is not None:
            self._window.extract_all(self._info)


# --------------------------------------------------------------------------
# Window
# --------------------------------------------------------------------------


class ApkPreviewWindow(Adw.ApplicationWindow):
    # Below this window width the tab switcher moves from the header bar
    # into a bottom bar, the standard libadwaita responsive pattern.
    NARROW_THRESHOLD = 620

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.set_title(APP_NAME)
        self.set_default_size(980, 700)
        self.set_icon_name(APP_ID)

        self.info: ApkInfo | None = None
        self._busy = 0
        self._load_seq = 0  # token that invalidates stale loads
        # Temp dirs created for Open; cleaned up on app shutdown because the
        # launched application may still be reading the files.
        self._open_temp_dirs: list[str] = []

        # -- layout ------------------------------------------------------------
        self._overlay = Adw.ToastOverlay(vexpand=True)
        self.set_content(self._overlay)

        self._toolbar = Adw.ToolbarView()
        self._overlay.set_child(self._toolbar)

        # Header: title label (idle state) / view switcher (loaded state).
        self._switcher = Adw.ViewSwitcher(policy=Adw.ViewSwitcherPolicy.WIDE)
        self._title_label = Gtk.Label(label=APP_NAME, css_classes=["title"])
        self._switcher.set_visible(False)
        self._header = Adw.HeaderBar(title_widget=Gtk.Box())
        self._header.get_title_widget().append(self._title_label)
        self._header.get_title_widget().append(self._switcher)
        # The real width, not get_default_size(): GTK does not update the
        # default size while maximized, fullscreen or tiled.
        self._narrow = False
        breakpoint_ = Adw.Breakpoint.new(
            Adw.BreakpointCondition.parse(f"max-width: {self.NARROW_THRESHOLD - 1}px")
        )
        breakpoint_.connect("apply", self._on_narrow_changed, True)
        breakpoint_.connect("unapply", self._on_narrow_changed, False)
        self.add_breakpoint(breakpoint_)
        # Breakpoints need a minimum size to evaluate against.
        self.set_size_request(360, 294)

        open_btn = Gtk.Button(
            icon_name="document-open-symbolic",
            tooltip_text="Open an APK (Ctrl+O)",
        )
        open_btn.set_action_name("win.open-apk")
        self._header.pack_start(open_btn)

        menu = Gio.Menu()
        menu.append("About APK Preview", "win.about")
        menu_btn = Gtk.MenuButton(
            icon_name="open-menu-symbolic",
            menu_model=menu,
            primary=True,
            tooltip_text="Main Menu",
        )
        self._header.pack_end(menu_btn)

        # -- install to phone (ADB) --------------------------------------------
        self._devices: list[AdbDevice] | None = None
        self._adb_missing = False
        self._devices_refreshing = False
        self._installing = False
        self._target_serial: str | None = None
        self._devices_sig: list | None = None
        self._known_serials: set[str] | None = None

        self._devices_list = Gtk.ListBox(
            css_classes=["boxed-list"],
            selection_mode=Gtk.SelectionMode.NONE,
        )
        self._devices_list.connect("row-activated", self._on_device_activated)
        self._devices_empty = Gtk.Label(
            label="Searching for devices…",
            css_classes=["dim-label"],
            margin_top=6,
            margin_bottom=6,
        )
        devices_box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=12,
            margin_top=12,
            margin_bottom=12,
            margin_start=12,
            margin_end=12,
        )
        devices_box.set_size_request(280, -1)
        devices_box.append(
            Gtk.Label(
                label="Connected devices",
                xalign=0,
                css_classes=["heading"],
            )
        )
        devices_box.append(self._devices_list)
        devices_box.append(self._devices_empty)
        self._devices_popover = Gtk.Popover(child=devices_box, autohide=True)
        self._devices_popover.connect("map", lambda *_: self.refresh_devices())

        install_content = Gtk.Box(spacing=6)
        install_content.append(Gtk.Image(icon_name="phone-symbolic"))
        self._install_label = Gtk.Label(label="Install")
        install_content.append(self._install_label)
        self._install_btn = Adw.SplitButton(
            child=install_content,
            popover=self._devices_popover,
            dropdown_tooltip="Choose which phone to install to",
        )
        self._install_btn.connect("clicked", self._on_install_clicked)
        self._header.pack_end(self._install_btn)

        self._toolbar.add_top_bar(self._header)

        # Main stack: empty page, loading spinner, then the view stack.
        self._main_stack = Gtk.Stack(
            transition_type=Gtk.StackTransitionType.CROSSFADE,
            transition_duration=200,
            vexpand=True,
        )
        self._toolbar.set_content(self._main_stack)

        empty_page = Adw.StatusPage(
            icon_name="package-x-generic-symbolic",
            title="No APK loaded",
            description="Open an Android application package to inspect its "
            "details, permissions and contents.\nYou can also drag "
            "and drop an .apk file here.",
            child=Gtk.Button(
                label="Open APK…",
                css_classes=["pill", "suggested-action"],
                halign=Gtk.Align.CENTER,
            ),
        )
        empty_page.get_child().connect("clicked", lambda *_: self.choose_apk())
        self._main_stack.add_named(empty_page, "empty")

        # Loading page with progress bar
        self._loading_progress = Gtk.ProgressBar(halign=Gtk.Align.CENTER)
        self._loading_progress.set_show_text(True)
        loading_page = Adw.StatusPage(
            icon_name="package-x-generic-symbolic",
            title="Parsing package…",
            child=self._loading_progress,
        )
        self._main_stack.add_named(loading_page, "loading")

        # The three tabs.
        self._viewstack = Adw.ViewStack()
        self._overview = OverviewTab(self)
        self._permissions = PermissionsTab(self)
        self._contents = ContentsTab(self)
        self._viewstack.add_titled_with_icon(
            self._overview, "overview", "Overview", "dialog-information-symbolic"
        )
        self._viewstack.add_titled_with_icon(
            self._permissions, "permissions", "Permissions", "security-high-symbolic"
        )
        self._viewstack.add_titled_with_icon(
            self._contents, "contents", "Contents", "folder-symbolic"
        )

        page = self._viewstack.get_page(self._permissions)
        if hasattr(page, "set_badge_number"):
            self._perm_page = page

        self._switcher.set_stack(self._viewstack)

        # Since libadwaita 1.7 the bar tracks the stack itself and reveals
        # automatically when the window is too narrow for the header switcher.
        self._switcher_bar = Adw.ViewSwitcherBar(stack=self._viewstack)
        self._toolbar.add_bottom_bar(self._switcher_bar)

        self._main_stack.add_named(self._viewstack, "main")

        # Drag & drop support.
        target = Gtk.DropTarget.new(Gdk.FileList.__gtype__, Gdk.DragAction.COPY)
        target.connect("drop", self._on_drop)
        self._overlay.add_controller(target)

        self._show_page("empty")
        self._start_device_watch()

    # -- page management ---------------------------------------------------

    def _show_page(self, mode: str) -> None:
        self._main_stack.set_visible_child_name(mode)
        self._update_switcher_layout()

    def _on_narrow_changed(self, _breakpoint, narrow: bool) -> None:
        self._narrow = narrow
        self._update_switcher_layout()

    def _update_switcher_layout(self, *_args) -> None:
        """Responsive tab switcher: in the header bar on wide windows, in a
        bottom bar on narrow ones (with the window title restored)."""
        mode = self._main_stack.get_visible_child_name()
        header, bar, title = switcher_layout(mode, self._narrow)
        self._switcher.set_visible(header)
        self._switcher_bar.set_reveal(bar)
        self._title_label.set_visible(title)

    # -- toasts / clipboard --------------------------------------------------

    def toast(self, title: str) -> None:
        self._overlay.add_toast(Adw.Toast(title=title, timeout=4, use_markup=False))

    def clipboard_copy(self, text: str) -> None:
        display = self.get_display() or Gdk.Display.get_default()
        display.get_clipboard().set(text)
        self.toast("Copied to clipboard")

    # -- file loading ---------------------------------------------------------

    def choose_apk(self) -> None:
        filters = Gio.ListStore(item_type=Gtk.FileFilter)
        apk_filter = Gtk.FileFilter(
            name="Android packages (*.apk)",
            patterns=["*.apk", "*.APK"],
            mime_types=["application/vnd.android.package-archive"],
        )
        filters.append(apk_filter)
        dialog = Gtk.FileDialog(modal=True, title="Open APK", filters=filters)
        dialog.open(self, None, self._on_open_response)

    def _on_open_response(self, dialog: Gtk.FileDialog, task) -> None:
        try:
            file = dialog.open_finish(task)
        except GLib.Error:
            return  # user cancelled
        path = file.get_path()
        if path:
            self.open_apk(path)

    def open_apk(self, path: str) -> None:
        self._load_seq += 1
        seq = self._load_seq
        had_info = self.info is not None
        self._show_page("loading")
        self._loading_progress.set_text("Reading file…")
        self._loading_progress.set_fraction(0.0)

        def on_done(info: ApkInfo) -> None:
            if seq != self._load_seq:
                return
            self._apply_info(info, seq)

        def on_error(exc: Exception) -> None:
            if seq != self._load_seq:
                return
            logger.error(f"Failed to open APK {path}: {exc}")
            self._show_page("main" if had_info else "empty")
            dialog = Adw.AlertDialog(
                heading="Could not open package",
                body=f"{os.path.basename(path)}\n\n{exc}",
            )
            dialog.add_response("ok", "OK")
            dialog.set_response_appearance("ok", Adw.ResponseAppearance.SUGGESTED)
            dialog.present(self)

        def on_progress(fraction: float, text: str) -> None:
            # parse_apk reports from the worker thread; marshal to the UI.
            GLib.idle_add(self._set_load_progress, seq, fraction, text)

        _run_in_background(lambda: parse_apk(path, on_progress), on_done, on_error)

    def _set_load_progress(self, seq: int, fraction: float, text: str) -> None:
        if seq == self._load_seq:
            self._loading_progress.set_text(text)
            self._loading_progress.set_fraction(fraction)

    def _apply_info(self, info: ApkInfo, seq: int) -> None:
        if seq != self._load_seq:
            return
        self.info = info
        self._overview.set_info(info)
        self._permissions.set_info(info)
        self._contents.set_info(info)
        if hasattr(self, "_perm_page"):
            self._perm_page.set_badge_number(len(info.permissions))
        self.set_title(f"{info.name} — {os.path.basename(info.path)}")
        self._show_page("main")
        self._viewstack.set_visible_child_name("overview")
        self.refresh_devices()

    # -- drag & drop ----------------------------------------------------------

    def _on_drop(self, _target, value, _x, _y) -> bool:
        files = value.get_files()
        if files is None or files.get_n_items() == 0:
            return False
        path = files.get_item(0).get_path()
        if path:
            self.open_apk(path)
            return True
        return False

    # -- busy tracking ----------------------------------------------------------

    def _set_busy(self, busy: bool) -> None:
        self._busy += 1 if busy else -1
        self._contents.set_busy(self._busy > 0)

    # -- install to phone ---------------------------------------------------------

    def refresh_devices(self) -> None:
        """Query ``adb devices`` in the background."""
        if self._devices_refreshing:
            return
        self._devices_refreshing = True

        def on_error(exc: Exception) -> None:
            # Without this a failed scan would leave the flag set and the
            # poll loop would never refresh again.
            self._devices_refreshing = False
            logger.error(f"Device scan failed: {exc}")

        _run_in_background(list_adb_devices, self._on_devices_ready, on_error)

    def _start_device_watch(self) -> None:
        """Initial scan plus periodic polling, so phones plugged in while
        the app is open show up on their own (and a toast announces them)."""
        self.refresh_devices()
        GLib.timeout_add_seconds(Config.ADB_POLL_SECONDS, self._poll_devices)

    def _poll_devices(self) -> bool:
        if not self._installing:
            self.refresh_devices()
        return GLib.SOURCE_CONTINUE

    def _on_devices_ready(self, devices) -> None:
        self._devices_refreshing = False
        self._adb_missing = devices is None
        self._devices = devices or []
        ready = [d for d in self._devices if d.ready]
        if self._target_serial not in {d.serial for d in ready}:
            self._target_serial = ready[0].serial if ready else None
        self._populate_devices_popover()
        self._update_install_button()
        self._announce_new_devices(devices)

    def _announce_new_devices(self, devices: list[AdbDevice] | None) -> None:
        """Toast phones that appeared since the previous scan. The first
        scan only establishes the baseline, so startup is silent, and a
        failed scan (``None``) keeps it, so recovery is silent too."""
        serials = None if devices is None else [d.serial for d in devices]
        new, self._known_serials = scan_device_changes(self._known_serials, serials)
        by_serial = {d.serial: d for d in devices or []}
        for serial in new:
            device = by_serial[serial]
            if device.ready:
                self.toast(f"{device.label} connected")
            elif device.state == "unauthorized":
                self.toast(
                    f"{device.label} connected — check the phone screen "
                    "for USB debugging"
                )
            else:
                self.toast(f"{device.label} connected ({device.state})")

    def _populate_devices_popover(self) -> None:
        devices = self._devices or []
        sig = [(d.serial, d.state) for d in devices]
        if sig != self._devices_sig:
            # Rebuild only when the device list actually changed, so an open
            # popover is never churned by a redundant refresh.
            self._devices_sig = sig
            while (row := self._devices_list.get_row_at_index(0)) is not None:
                self._devices_list.remove(row)
            for device in devices:
                row = _text_row(device.label, device.serial)
                if device.ready:
                    if device.serial == self._target_serial:
                        row.add_suffix(
                            Gtk.Image(
                                icon_name="object-select-symbolic",
                                tooltip_text="Default target for the Install button",
                                css_classes=["success"],
                            )
                        )
                else:
                    row.add_prefix(
                        Gtk.Image(
                            icon_name="dialog-warning-symbolic",
                            tooltip_text="Not installable right now",
                            css_classes=["warning"],
                        )
                    )
                    row.set_subtitle(f"{device.state} — {device.serial}")
                    row.set_sensitive(False)
                row.device = device  # type: ignore[attr-defined] - read on activation
                self._devices_list.append(row)

        self._devices_list.set_visible(bool(devices))
        self._devices_empty.set_visible(self._adb_missing or not devices)
        if self._adb_missing:
            self._devices_empty.set_text("adb not found — install android-tools")
        elif not devices:
            self._devices_empty.set_text("No devices connected")
        else:
            self._devices_empty.set_text("")

    def _on_device_activated(self, _list, row) -> None:
        device = getattr(row, "device", None)
        if device is not None and device.ready:
            self._devices_popover.popdown()
            self.install_to(device)

    def _set_install_sensitive(self, sensitive: bool) -> None:
        """Only write sensitivity when it actually changes — setting a
        button insensitive while its popover is open would dismiss it."""
        if self._install_btn.get_sensitive() != sensitive:
            self._install_btn.set_sensitive(sensitive)

    def _update_install_button(self, *_args) -> None:
        if self._installing:
            self._set_install_sensitive(False)
            return
        if self._adb_missing:
            self._set_install_sensitive(False)
            self._install_btn.set_tooltip_text(
                "adb not found — install android-tools for device installs"
            )
            return
        if self.info is None:
            self._set_install_sensitive(False)
            self._install_btn.set_tooltip_text(
                "Open an APK first to install it on a phone"
            )
            return
        ready = [d for d in self._devices or [] if d.ready]
        waiting = [d for d in self._devices or [] if not d.ready]
        if not ready:
            self._set_install_sensitive(False)
            if waiting:
                self._install_btn.set_tooltip_text(
                    "Device connected but not authorized — check the phone screen"
                )
            else:
                self._install_btn.set_tooltip_text("No connected phones")
            return
        target = next((d for d in ready if d.serial == self._target_serial), ready[0])
        self._target_serial = target.serial
        self._set_install_sensitive(True)
        tooltip = f"Install to {target.label}"
        if len(ready) > 1:
            tooltip += f" — {len(ready)} phones connected, use the arrow to choose"
        self._install_btn.set_tooltip_text(tooltip)

    def _on_install_clicked(self, *_args) -> None:
        if self.info is None or not self._target_serial:
            return
        device = next(
            (d for d in self._devices or [] if d.serial == self._target_serial),
            None,
        )
        if device is not None:
            self.install_to(device)

    def install_to(self, device: AdbDevice) -> None:
        """Install the loaded package on *device* (runs in the background)."""
        if self.info is None:
            return
        if self._installing:
            self.toast("An install is already in progress")
            return
        self._installing = True
        self._install_label.set_text("Installing…")
        self._update_install_button()
        # Capture the path now: the worker must not read self.info, which may
        # point at a different package if another APK is loaded meanwhile.
        apk_path = self.info.path

        def on_done(result: tuple[bool, str]) -> None:
            self._finish_install()
            ok, output = result
            if ok:
                self.toast(f"Installed on {device.label}")
            else:
                logger.error(f"Install failed: {output}")
                self.toast(f"Install failed: {output}")

        def on_error(exc: Exception) -> None:
            self._finish_install()
            logger.error(f"Install error: {exc}")
            self.toast(f"Install failed: {exc}")

        _run_in_background(
            lambda: adb_install(device.serial, apk_path),
            on_done,
            on_error,
        )

    def _finish_install(self) -> None:
        self._installing = False
        self._install_label.set_text("Install")
        self.refresh_devices()

    # -- entry actions: open / extract ----------------------------------------

    def open_entry(self, info: ApkInfo, item: EntryItem) -> None:
        """Extract one entry to a temporary directory and launch it."""
        logger.info(f"Opening entry: {item.path}")

        def job():
            # The file must outlive this function: the launched application
            # reads it long after the job has finished. Keep the original
            # basename so content-type detection has the extension, and
            # clean the directory up on app shutdown instead of here.
            out_dir = tempfile.mkdtemp(prefix="apk-preview-open-")
            out_path = os.path.join(out_dir, os.path.basename(item.path) or "entry")
            try:
                with (
                    zipfile.ZipFile(info.path) as zf,
                    zf.open(item.path) as src,
                    open(out_path, "wb") as out,
                ):
                    shutil.copyfileobj(src, out)
            except Exception as e:
                shutil.rmtree(out_dir, ignore_errors=True)
                logger.error(f"Failed to extract entry {item.path}: {e}")
                raise ExtractionError(f"Failed to extract entry: {e}") from e
            return out_dir, out_path

        def on_done(paths: tuple[str, str]) -> None:
            out_dir, out_path = paths
            self._open_temp_dirs.append(out_dir)
            self._set_busy(False)
            gfile = Gio.File.new_for_path(out_path)
            try:
                Gio.AppInfo.launch_default_for_uri(gfile.get_uri(), None)
                self.toast(f"Opening {os.path.basename(item.path)}…")
            except GLib.Error as e:
                logger.error(f"Failed to open file {out_path}: {e}")
                self.toast("No installed application can open this file")

        def on_error(exc: Exception) -> None:
            self._set_busy(False)
            logger.error(f"Failed to open entry {item.path}: {exc}")
            self.toast(f"Could not open entry: {exc}")

        self._set_busy(True)
        _run_in_background(job, on_done, on_error)

    def cleanup_open_temp_dirs(self) -> None:
        """Remove the temp dirs behind *Open* (runs at app shutdown)."""
        for path in self._open_temp_dirs:
            shutil.rmtree(path, ignore_errors=True)
        self._open_temp_dirs.clear()

    def extract_entry(self, info: ApkInfo, item: EntryItem) -> None:
        dialog = Gtk.FileDialog(
            modal=True,
            initial_name=os.path.basename(item.path),
        )

        def on_response(d: Gtk.FileDialog, task) -> None:
            try:
                file = d.save_finish(task)
            except GLib.Error:
                return  # cancelled
            dest = file.get_path()
            if dest:
                self._extract_entry_to(info, item, dest)

        dialog.save(self, None, on_response)

    def _extract_entry_to(self, info: ApkInfo, item: EntryItem, dest: str) -> None:
        logger.info(f"Extracting {item.path} to {dest}")

        def job():
            # Atomic write via a unique temp file next to dest, so a failure
            # can neither truncate dest nor clobber an existing "*.part".
            try:
                with zipfile.ZipFile(info.path) as zf:
                    extract_member_atomic(zf, item.path, dest)
                return dest
            except Exception as e:
                logger.error(f"Failed to extract entry {item.path} to {dest}: {e}")
                raise ExtractionError(f"Extraction failed: {e}") from e

        def on_done(_dest: str) -> None:
            self._set_busy(False)
            logger.info(f"Extracted {item.path} to {dest}")
            self.toast(f"Extracted {os.path.basename(item.path)}")

        def on_error(exc: Exception) -> None:
            self._set_busy(False)
            logger.error(f"Extraction failed: {exc}")
            self.toast(f"Extraction failed: {exc}")

        self._set_busy(True)
        _run_in_background(job, on_done, on_error)

    def extract_dir(self, info: ApkInfo, item: EntryItem) -> None:
        dialog = Gtk.FileDialog(
            modal=True,
            title=f"Choose a folder to extract „{item.name}“ into",
        )

        def on_response(d: Gtk.FileDialog, task) -> None:
            try:
                file = d.select_folder_finish(task)
            except GLib.Error:
                return
            base = file.get_path()
            if base:
                self._extract_members(
                    info, lambda name: name.startswith(item.path), base
                )

        dialog.select_folder(self, None, on_response)

    def extract_all(self, info: ApkInfo) -> None:
        dialog = Gtk.FileDialog(
            modal=True,
            title="Choose a folder to extract the package into",
        )
        stem = os.path.splitext(os.path.basename(info.path))[0]

        def on_response(d: Gtk.FileDialog, task) -> None:
            try:
                file = d.select_folder_finish(task)
            except GLib.Error:
                return
            base = file.get_path()
            if base:
                self._extract_members(
                    info, lambda name: not name.endswith("/"), os.path.join(base, stem)
                )

        dialog.select_folder(self, None, on_response)

    def _extract_members(self, info: ApkInfo, predicate, base_dir: str) -> None:
        """Extract matching members into *base_dir*, in a worker thread."""
        logger.info(f"Extracting members to {base_dir}")

        def job() -> ExtractSummary:
            return extract_members(info.path, predicate, base_dir)

        def on_done(summary: ExtractSummary) -> None:
            self._set_busy(False)
            self.toast(extract_summary_message(summary, os.path.basename(base_dir)))

        def on_error(exc: Exception) -> None:
            self._set_busy(False)
            logger.error(f"Extraction failed: {exc}")
            self.toast(f"Extraction failed: {exc}")

        self._set_busy(True)
        _run_in_background(job, on_done, on_error)


# --------------------------------------------------------------------------
# Application
# --------------------------------------------------------------------------


class ApkPreviewApp(Adw.Application):
    def __init__(self):
        super().__init__(
            application_id=APP_ID,
            flags=Gio.ApplicationFlags.HANDLES_OPEN,
        )
        self._window: ApkPreviewWindow | None = None

    def do_activate(self) -> None:
        self._ensure_window().present()

    def do_open(self, files, _n_files, _hint) -> None:
        win = self._ensure_window()
        win.present()
        for file in files:
            path = file.get_path()
            if path:
                win.open_apk(path)

    def do_shutdown(self) -> None:
        win = self._window
        if win is not None:
            win.cleanup_open_temp_dirs()
        Adw.Application.do_shutdown(self)

    def _ensure_window(self) -> ApkPreviewWindow:
        if self._window is None:
            self._window = ApkPreviewWindow(application=self)
            # Window actions.
            open_action = Gio.SimpleAction.new("open-apk", None)
            open_action.connect("activate", lambda *_: self._window.choose_apk())
            self._window.add_action(open_action)

            about_action = Gio.SimpleAction.new("about", None)
            about_action.connect("activate", lambda *_: self._show_about())
            self._window.add_action(about_action)

            self.set_accels_for_action("win.open-apk", ["<Control>o"])
        return self._window

    def _show_about(self) -> None:
        dialog = Adw.AboutDialog(
            application_name=APP_NAME,
            application_icon=APP_ID,
            version=APP_VERSION,
            comments="Inspect Android packages: overview, permissions and contents.",
            developer_name="The APK Preview developers",
            license_type=Gtk.License.MIT_X11,
            copyright="© 2026 The APK Preview developers",
        )
        dialog.present(self._window)


def main() -> None:
    app = ApkPreviewApp()
    app.run(sys.argv)


if __name__ == "__main__":
    main()

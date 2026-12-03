# SPDX-License-Identifier: MIT
"""Shared utilities for APK Preview and apk-thumbnailer."""

from __future__ import annotations

import contextlib
import dataclasses
import logging
import os
import shutil
import tempfile
import zipfile
from typing import Callable, TypeVar

T = TypeVar('T')

# --------------------------------------------------------------------------
# Reference data
# --------------------------------------------------------------------------

#: Human-readable Android release for a given API level.
ANDROID_VERSIONS: dict[int, str] = {
    21: "Android 5.0 Lollipop",
    22: "Android 5.1 Lollipop",
    23: "Android 6.0 Marshmallow",
    24: "Android 7.0 Nougat",
    25: "Android 7.1 Nougat",
    26: "Android 8.0 Oreo",
    27: "Android 8.1 Oreo",
    28: "Android 9 Pie",
    29: "Android 10",
    30: "Android 11",
    31: "Android 12",
    32: "Android 12L",
    33: "Android 13",
    34: "Android 14",
    35: "Android 15",
    36: "Android 16",
}

#: Descriptions for the permission names the average package requests.
PERMISSION_DESCRIPTIONS: dict[str, str] = {
    "android.permission.CAMERA": "Take pictures and videos",
    "android.permission.RECORD_AUDIO": "Record audio with the microphone",
    "android.permission.ACCESS_FINE_LOCATION": "Access precise device location",
    "android.permission.ACCESS_COARSE_LOCATION": "Access approximate device location",
    "android.permission.ACCESS_BACKGROUND_LOCATION": "Access location while running in the background",
    "android.permission.READ_CONTACTS": "Read the address book",
    "android.permission.WRITE_CONTACTS": "Modify the address book",
    "android.permission.GET_ACCOUNTS": "List the accounts on the device",
    "android.permission.READ_CALENDAR": "Read calendar events",
    "android.permission.WRITE_CALENDAR": "Modify calendar events",
    "android.permission.CALL_PHONE": "Call phone numbers directly",
    "android.permission.READ_PHONE_STATE": "Read phone state and identity",
    "android.permission.READ_PHONE_NUMBERS": "Read the phone numbers",
    "android.permission.READ_CALL_LOG": "Read the call log",
    "android.permission.WRITE_CALL_LOG": "Modify the call log",
    "android.permission.ANSWER_PHONE_CALLS": "Answer incoming phone calls",
    "android.permission.SEND_SMS": "Send SMS messages",
    "android.permission.RECEIVE_SMS": "Receive SMS messages",
    "android.permission.READ_SMS": "Read SMS messages",
    "android.permission.RECEIVE_MMS": "Receive MMS messages",
    "android.permission.RECEIVE_WAP_PUSH": "Receive WAP push messages",
    "android.permission.READ_EXTERNAL_STORAGE": "Read shared storage (photos, media, files)",
    "android.permission.WRITE_EXTERNAL_STORAGE": "Modify shared storage (photos, media, files)",
    "android.permission.READ_MEDIA_IMAGES": "Read images from shared storage",
    "android.permission.READ_MEDIA_VIDEO": "Read videos from shared storage",
    "android.permission.READ_MEDIA_AUDIO": "Read music and audio from shared storage",
    "android.permission.READ_MEDIA_VISUAL_USER_SELECTED": "Read the images and videos the user picked",
    "android.permission.POST_NOTIFICATIONS": "Show notifications",
    "android.permission.BODY_SENSORS": "Access body sensors (heart rate and similar)",
    "android.permission.ACTIVITY_RECOGNITION": "Recognize physical activity",
    "android.permission.BLUETOOTH_SCAN": "Discover and pair nearby Bluetooth devices",
    "android.permission.BLUETOOTH_CONNECT": "Connect to already paired Bluetooth devices",
    "android.permission.BLUETOOTH_ADVERTISE": "Advertise this device over Bluetooth",
    "android.permission.UWB_RANGING_DEVICES": "Interact with nearby ultra-wideband devices",
    "android.permission.SYSTEM_ALERT_WINDOW": "Draw overlay windows over other apps",
    "android.permission.REQUEST_INSTALL_PACKAGES": "Install other application packages",
    "android.permission.MANAGE_EXTERNAL_STORAGE": "Manage all files on the device",
    "android.permission.QUERY_ALL_PACKAGES": "List all installed applications",
    "android.permission.USE_BIOMETRIC": "Access biometric sensors (fingerprint, face)",
    "android.permission.USE_FINGERPRINT": "Access fingerprint hardware",
    "android.permission.WRITE_SETTINGS": "Modify system settings",
    "android.permission.REQUEST_IGNORE_BATTERY_OPTIMIZATIONS": "Exempt itself from battery optimizations",
    "android.permission.INTERNET": "Access the network",
    "android.permission.ACCESS_NETWORK_STATE": "Check network connectivity",
    "android.permission.ACCESS_WIFI_STATE": "Check Wi-Fi state",
    "android.permission.CHANGE_WIFI_STATE": "Change Wi-Fi state",
    "android.permission.CHANGE_NETWORK_STATE": "Change network state",
    "android.permission.VIBRATE": "Control vibration",
    "android.permission.WAKE_LOCK": "Keep the device awake",
    "android.permission.NFC": "Interact with NFC tags",
    "android.permission.RECEIVE_BOOT_COMPLETED": "Start automatically at device boot",
    "android.permission.SCHEDULE_EXACT_ALARM": "Schedule exact alarms",
    "android.permission.USE_FULL_SCREEN_INTENT": "Show full-screen notifications",
    "android.permission.SET_WALLPAPER": "Change the wallpaper",
    "android.permission.MODIFY_AUDIO_SETTINGS": "Modify audio settings",
    "android.permission.INSTALL_SHORTCUT": "Create home screen shortcuts",
    "android.permission.ACCESS_NOTIFICATION_POLICY": "Change the Do Not Disturb policy",
    "android.permission.BLUETOOTH": "Interact with Bluetooth devices (legacy)",
    "android.permission.FOREGROUND_SERVICE": "Run foreground services",
}

#: Permissions worth calling out to the user (red warning icon).
SENSITIVE_PERMISSIONS: set[str] = {
    "android.permission.CAMERA",
    "android.permission.RECORD_AUDIO",
    "android.permission.ACCESS_FINE_LOCATION",
    "android.permission.ACCESS_COARSE_LOCATION",
    "android.permission.ACCESS_BACKGROUND_LOCATION",
    "android.permission.READ_CONTACTS",
    "android.permission.WRITE_CONTACTS",
    "android.permission.GET_ACCOUNTS",
    "android.permission.READ_CALENDAR",
    "android.permission.WRITE_CALENDAR",
    "android.permission.CALL_PHONE",
    "android.permission.READ_PHONE_STATE",
    "android.permission.READ_PHONE_NUMBERS",
    "android.permission.READ_CALL_LOG",
    "android.permission.WRITE_CALL_LOG",
    "android.permission.ANSWER_PHONE_CALLS",
    "android.permission.SEND_SMS",
    "android.permission.RECEIVE_SMS",
    "android.permission.READ_SMS",
    "android.permission.RECEIVE_MMS",
    "android.permission.RECEIVE_WAP_PUSH",
    "android.permission.READ_EXTERNAL_STORAGE",
    "android.permission.WRITE_EXTERNAL_STORAGE",
    "android.permission.READ_MEDIA_IMAGES",
    "android.permission.READ_MEDIA_VIDEO",
    "android.permission.READ_MEDIA_AUDIO",
    "android.permission.READ_MEDIA_VISUAL_USER_SELECTED",
    "android.permission.POST_NOTIFICATIONS",
    "android.permission.BODY_SENSORS",
    "android.permission.ACTIVITY_RECOGNITION",
    "android.permission.BLUETOOTH_SCAN",
    "android.permission.BLUETOOTH_CONNECT",
    "android.permission.BLUETOOTH_ADVERTISE",
    "android.permission.UWB_RANGING_DEVICES",
    "android.permission.SYSTEM_ALERT_WINDOW",
    "android.permission.REQUEST_INSTALL_PACKAGES",
    "android.permission.MANAGE_EXTERNAL_STORAGE",
    "android.permission.QUERY_ALL_PACKAGES",
    "android.permission.USE_BIOMETRIC",
    "android.permission.USE_FINGERPRINT",
    "android.permission.WRITE_SETTINGS",
    "android.permission.REQUEST_IGNORE_BATTERY_OPTIMIZATIONS",
}

# --------------------------------------------------------------------------
# Configuration
# --------------------------------------------------------------------------

class Config:
    """Application configuration constants."""
    ADB_POLL_SECONDS = 5  # How often adb devices is re-queried for hotplug
    MAX_PARSE_SECONDS = 20  # Maximum time for thumbnailing/parsing
    # Upper bound for a fallback icon read: real launcher icons are tens of
    # KiB, and an unbounded zf.read() lets a zip bomb exhaust memory.
    MAX_ICON_BYTES = 4 << 20
    TEMP_DIR_PREFIX = "apk-preview-"
    LOG_LEVEL = logging.INFO
    LOG_FORMAT = "%(asctime)s - %(name)s - %(levelname)s - %(message)s"


# --------------------------------------------------------------------------
# Logging setup
# --------------------------------------------------------------------------

def setup_logging(name: str = "apkpreview") -> logging.Logger:
    """Set up and return a logger with standard configuration."""
    logger = logging.getLogger(name)
    logger.setLevel(Config.LOG_LEVEL)
    
    # Avoid duplicate handlers
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter(Config.LOG_FORMAT))
        logger.addHandler(handler)
    
    return logger


logger = setup_logging()


# --------------------------------------------------------------------------
# Utility functions
# --------------------------------------------------------------------------

def human_size(n: float) -> str:
    """Format *n* bytes as a short human-readable string."""
    n = float(n)
    if n < 1024:
        return f"{int(n)} B"
    for unit in ("KiB", "MiB", "GiB", "TiB"):
        n /= 1024
        if n < 1024:
            return f"{n:.1f} {unit}"
    return f"{n:.1f} PiB"


def _api_display(value: str | None) -> str:
    """``'24'`` → ``'API 24 · Android 7.0 Nougat'``."""
    if not value:
        return "—"
    try:
        level = int(value)
    except ValueError:
        return value
    release = ANDROID_VERSIONS.get(level)
    return f"API {level} · {release}" if release else f"API {level}"


def _entry_mtime(infolist_entry) -> str:
    """Format zip file entry modification time."""
    try:
        t = infolist_entry.date_time
        return f"{t[0]:04d}-{t[1]:02d}-{t[2]:02d} {t[3]:02d}:{t[4]:02d}"
    except Exception:
        return "—"


def safe_join(base: str, name: str) -> str:
    """Join *name* onto *base*, refusing paths that escape it (zip-slip).
    
    Args:
        base: The base directory path
        name: The path component to join
        
    Returns:
        The safely joined path
        
    Raises:
        ValueError: If the resulting path would escape the base directory
    """
    joined = os.path.normpath(os.path.join(base, name))
    base = os.path.normpath(base)
    if joined != base and not joined.startswith(base + os.sep):
        raise ValueError(f"unsafe path in package: {name!r}")
    return joined


def read_member_bounded(zf: zipfile.ZipFile, name: str,
                        limit: int) -> bytes | None:
    """Read member *name*, or return ``None`` if it exceeds *limit* bytes.

    Checks the declared size first and then caps the actual read, so a
    member whose header lies about its size still can not be inflated
    beyond *limit* (+1 byte used to detect the overflow).

    Raises:
        KeyError: if *name* is not in the archive.
    """
    if zf.getinfo(name).file_size > limit:
        logger.warning(f"Skipping oversized member {name!r}")
        return None
    with zf.open(name) as fh:
        data = fh.read(limit + 1)
    if len(data) > limit:
        logger.warning(f"Member {name!r} exceeds {limit} bytes; skipped")
        return None
    return data


def fallback_icon(path: str, icon_path: str | None,
                  limit: int = Config.MAX_ICON_BYTES) -> bytes | None:
    """Best-effort icon hunt for packages pyaxmlparser can not resolve.
    
    Adaptive launcher icons are plain XML in the archive, so in that case we
    scan for the largest image that smells like a launcher icon.
    
    Args:
        path: Path to the APK file
        icon_path: Optional path to the icon within the APK (from pyaxmlparser)
        limit: Maximum decompressed size of an icon; larger members are
            skipped (zip-bomb guard).

    Returns:
        Icon data as bytes, or None if no icon found

    Raises:
        OperationTimeoutError: propagated so the thumbnailer's SIGALRM
            watchdog is reported as a timeout, not a parse failure.
    """
    try:
        with zipfile.ZipFile(path) as zf:
            if icon_path:
                with contextlib.suppress(KeyError):
                    data = read_member_bounded(zf, icon_path, limit)
                    if data and not data.lstrip().startswith(b"<"):
                        return data
            candidates: list[tuple[int, int, str]] = []
            for zi in zf.infolist():
                if zi.is_dir():
                    continue
                low = zi.filename.lower()
                if not low.endswith((".png", ".webp")):
                    continue
                if zi.file_size > limit:
                    continue
                base = os.path.basename(low)
                # Adaptive-icon layers are sparse glyphs or gradients; the
                # plain launcher icon must beat them regardless of size.
                layer = ("foreground" in base or "background" in base
                         or "round" in base)
                if "ic_launcher" in base:
                    rank = 0 if not layer else 2
                elif "icon" in base:
                    rank = 1 if not layer else 2
                else:
                    continue
                # Negative size: the ascending sort below prefers the largest
                # file within the best-ranked group.
                candidates.append((rank, -zi.file_size, zi.filename))
            candidates.sort()
            for _rank, _size, name in candidates:
                data = read_member_bounded(zf, name, limit)
                if data:
                    return data
    except OperationTimeoutError:
        raise
    except Exception as e:
        logger.warning(f"Failed to extract fallback icon from {path}: {e}")
        return None
    return None


# --------------------------------------------------------------------------
# Extraction
# --------------------------------------------------------------------------

# Read once at import (single-threaded): os.umask() can only be queried by
# setting it, which is not safe to do from worker threads later on.
_UMASK = os.umask(0)
os.umask(_UMASK)


@dataclasses.dataclass(frozen=True)
class ExtractSummary:
    """Outcome of :func:`extract_members`."""
    extracted: int
    unsafe: int  # zip-slip entries refused by safe_join
    failed: int  # entries whose write raised OSError


def extract_member_atomic(zf: zipfile.ZipFile, member: zipfile.ZipInfo | str,
                          dest: str) -> None:
    """Write one zip *member* to *dest* atomically.

    The data goes to a uniquely named hidden temp file in the destination
    directory, which is then renamed over *dest*. A failure therefore never
    leaves a truncated *dest*, and never touches any other existing file
    (unlike a fixed ``dest + '.part'`` name, which can collide with a real
    file or another archive entry).

    Raises:
        OSError: if the temp file can not be created, written or renamed.
        zipfile.BadZipFile / KeyError: if the member can not be read.
    """
    directory = os.path.dirname(dest) or "."
    fd, part = tempfile.mkstemp(
        dir=directory, prefix="." + os.path.basename(dest) + ".", suffix=".part")
    try:
        with os.fdopen(fd, "wb") as out, zf.open(member) as src:
            shutil.copyfileobj(src, out)
        # mkstemp creates 0600; give the result normal file permissions.
        os.chmod(part, 0o666 & ~_UMASK)
        os.replace(part, dest)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(part)
        raise


def extract_members(zip_path: str, predicate: Callable[[str], bool],
                    base_dir: str) -> ExtractSummary:
    """Extract every file member matching *predicate* into *base_dir*.

    Unsafe (zip-slip) entries and entries that fail to write (for example a
    file entry that collides with a directory) are skipped and counted, so
    one bad entry does not abort the whole extraction.

    Raises:
        ExtractionError: if the archive itself can not be opened or read.
    """
    extracted = unsafe = failed = 0
    try:
        with zipfile.ZipFile(zip_path) as zf:
            for zi in zf.infolist():
                if zi.is_dir() or not predicate(zi.filename):
                    continue
                try:
                    dest = safe_join(base_dir, zi.filename)
                except ValueError:
                    unsafe += 1
                    logger.warning(f"Skipping unsafe entry {zi.filename!r}")
                    continue
                if dest == os.path.normpath(base_dir):
                    # e.g. an entry named "." — it would replace base_dir.
                    failed += 1
                    logger.warning(f"Skipping entry {zi.filename!r}: "
                                   "resolves to the target directory")
                    continue
                try:
                    os.makedirs(os.path.dirname(dest), exist_ok=True)
                    extract_member_atomic(zf, zi, dest)
                except OSError as e:
                    failed += 1
                    logger.warning(f"Failed to extract {zi.filename!r}: {e}")
                    continue
                extracted += 1
    except (OSError, zipfile.BadZipFile, zipfile.LargeZipFile) as e:
        logger.error(f"Failed to extract members of {zip_path}: {e}")
        raise ExtractionError(f"Extraction failed: {e}") from e

    summary = ExtractSummary(extracted, unsafe, failed)
    logger.info(f"Extracted to {base_dir}: {summary}")
    return summary


@dataclasses.dataclass(frozen=True)
class ActionSensitivity:
    """Which Contents-tab actions are enabled."""
    open: bool
    extract: bool
    extract_all: bool


def action_sensitivity(*, busy: bool, has_selection: bool,
                       is_dir: bool) -> ActionSensitivity:
    """Contents-tab button state; a running job disables everything."""
    return ActionSensitivity(
        open=not busy and has_selection and not is_dir,
        extract=not busy and has_selection,
        extract_all=not busy,
    )


def scan_device_changes(
    known: set[str] | None, serials: list[str] | None,
) -> tuple[list[str], set[str] | None]:
    """Diff an ADB scan against the previous one.

    Returns ``(newly_connected, next_known)``. A failed scan (*serials* is
    ``None``) reports nothing and keeps *known*, so the next successful
    scan does not announce every phone that was already plugged in. The
    first successful scan (*known* is ``None``) only sets the baseline.
    """
    if serials is None:
        return [], known
    if known is None:
        return [], set(serials)
    return [s for s in serials if s not in known], set(serials)


def switcher_layout(mode: str, narrow: bool) -> tuple[bool, bool, bool]:
    """``(header_switcher_visible, bottom_bar_revealed, title_visible)``."""
    main = mode == "main"
    return main and not narrow, main and narrow, not main or narrow


def extract_summary_message(summary: ExtractSummary, target_name: str) -> str:
    """Toast text for an :class:`ExtractSummary`."""
    msg = f"Extracted {summary.extracted:,} files to {target_name}"
    if summary.unsafe:
        msg += f" — {summary.unsafe:,} unsafe entries skipped"
    if summary.failed:
        msg += f" — {summary.failed:,} entries could not be written"
    return msg


@contextlib.contextmanager
def temp_dir(prefix: str = Config.TEMP_DIR_PREFIX):
    """Context manager for creating and cleaning up temporary directories.
    
    Args:
        prefix: Prefix for the temporary directory name
        
    Yields:
        The path to the temporary directory
    """
    path = tempfile.mkdtemp(prefix=prefix)
    try:
        yield path
    finally:
        try:
            shutil.rmtree(path, ignore_errors=True)
        except Exception as e:
            logger.warning(f"Failed to clean up temporary directory {path}: {e}")


@contextlib.contextmanager
def temp_file(prefix: str = Config.TEMP_DIR_PREFIX, suffix: str = ""):
    """Context manager for creating and cleaning up temporary files.
    
    Args:
        prefix: Prefix for the temporary file name
        suffix: Suffix for the temporary file name
        
    Yields:
        The path to the temporary file
    """
    fd, path = tempfile.mkstemp(prefix=prefix, suffix=suffix)
    os.close(fd)
    try:
        yield path
    finally:
        try:
            os.unlink(path)
        except Exception as e:
            logger.warning(f"Failed to clean up temporary file {path}: {e}")


# --------------------------------------------------------------------------
# Custom Exceptions
# --------------------------------------------------------------------------

class ApkPreviewError(Exception):
    """Base exception for APK Preview errors."""
    pass


class ApkParseError(ApkPreviewError):
    """Exception raised when APK parsing fails."""
    pass


class ExtractionError(ApkPreviewError):
    """Exception raised when file extraction fails."""
    pass


class OperationTimeoutError(ApkPreviewError):
    """Exception raised when an operation times out.

    Named so it does not shadow the builtin :class:`TimeoutError` for
    code that imports this module.
    """
    pass

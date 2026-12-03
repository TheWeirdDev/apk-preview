# Changelog

## 2.0.1 — 2026-12-03

* **Fixed**: quitting the application raised `TypeError` from
  `ApkPreviewApp.do_shutdown` because the base-class call was missing its
  argument. It now calls `Adw.Application.do_shutdown(self)`. Covered by
  new `TestApplicationShutdown` tests in `test_app.py`.
* Added an Overview screenshot to the README.

## 2.0 — 2026-12-03

Correctness and robustness fixes from a full code review:

* **Fixed**: the *Open* action in the Contents tab always failed — the
  temporary file was deleted when the background job returned, before the
  launched application could read it. Entries are now extracted into a
  temp directory that keeps the original file name (so content-type
  detection has the extension) and is cleaned up on app shutdown.
* **Fixed**: the thumbnailer's SIGALRM watchdog could be swallowed by its
  own broad `except Exception`; the timeout exception is now re-raised, so
  thumbnailing a hostile package cannot run past `MAX_PARSE_SECONDS`.
* **Fixed**: stale PKGBUILD checksums (local `makepkg -f` failed integrity
  checks after `utils.py` changed).
* Removed the background-job registry, which grew forever because device
  polling runs every 5 seconds and no code ever cleaned it up.
* `adb install` captures the APK path at click time, so loading another
  package while an install starts can no longer retarget it.
* Multi-file extraction skips unsafe (zip-slip) entries *and* entries
  that fail to write (e.g. a file colliding with a directory, or an entry
  named `.`), reporting both counts in the toast instead of aborting the
  whole job. Every extracted file is written to a uniquely named hidden
  temp file and renamed atomically, so an entry called `x.part` or an
  existing user file is never overwritten or deleted.
* **Fixed**: package- and filesystem-derived text (file paths, version
  names, permission names, device models, toasts) containing `&` or `<`
  rendered blank, because rows and toasts parsed it as Pango markup.
* **Fixed**: overlapping parses could leave `sys.stderr`/`sys.stdout`
  redirected to a discarded buffer for the rest of the session; the
  pyaxmlparser section is now serialised.
* **Fixed**: Contents-tab buttons ignored the busy state on selection
  change (allowing a second extraction mid-job) and re-enabled *Open* for
  folders after a job finished.
* **Fixed**: the fallback icon search read the chosen image with no size
  limit, so a zip-bomb entry could exhaust memory when opening a package
  in the app. Icons over `Config.MAX_ICON_BYTES` (4 MiB) are skipped, and
  the read itself is capped in case the size header lies.
* **Fixed**: the thumbnailer's timeout was still swallowed by the broad
  handlers in `fallback_icon` and `_decode`, and logged as "No icon
  found" or a decode failure; it is now reported as a timeout.
* **Fixed**: after a failed ADB scan (e.g. a timeout while the adb server
  restarts), the next scan announced every phone already plugged in as
  newly connected.
* **Fixed**: the tab switcher used the window's default width, which GTK
  does not update while maximized, fullscreen or tiled; it now follows an
  `Adw.Breakpoint` on the real width.
* Regression tests for the Unreleased fixes (Open temp-dir lifetime,
  thumbnailer timeouts, extraction, permission de-duplication, device
  scans) in `test_apkpreview.py` and the new `test_app.py`.
* A failed ADB device scan resets the refresh flag instead of wedging the
  poll loop permanently.
* The parsing progress bar is live (phases: read → manifest → contents)
  instead of being pinned at 0%.
* Minor: requested permissions are de-duplicated, *Reveal in file manager*
  handles `GLib.Error`, the pixbuf loader is closed on decode failures,
  the fallback icon search no longer prefers adaptive-icon layers over the
  plain launcher icon, `utils.TimeoutError` was renamed to
  `OperationTimeoutError` (it used to shadow the builtin), the Fedora RPM
  ships the bundled pyaxmlparser's Apache-2.0 license, the file chooser
  also matches `*.APK`, and assorted unused imports and dead code were
  removed.

## 1.2 — 2026-11-19

* Phones plugged in while the app is open are detected automatically
  and announced with a toast; tightened the device picker spacing.

## 1.1 — 2026-11-18

* Added "Install to phone" via ADB (device picker, hotplug detection)
  and the freedesktop APK thumbnailer.

## 1.0 — 2026-11-18

* Initial release: Overview, Permissions and Contents tabs, drag & drop,
  background parsing and extraction.

## Earlier internal pass (November 2026)

Consolidated shared code into `utils.py` (reference data, `safe_join`
zip-slip protection, `fallback_icon`, temp-file helpers, exceptions,
logging) with a small unittest suite (`test_apkpreview.py`, run with
`python3 -I test_apkpreview.py`). `run.sh` launches the app with
`python3 -I`; the scripts re-add their own directory to `sys.path` so
the shared `utils` module stays importable in isolated mode.

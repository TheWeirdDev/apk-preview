# APK Preview

A simple GTK4 / libadwaita desktop app for inspecting Android `.apk`
packages, written in Python with [pyaxmlparser](https://github.com/appknox/pyaxmlparser).

![APK Preview showing the Overview tab of the F-Droid package](docs/screenshot.png)

## Features

* **Overview** — the app's icon, name, package name, version, minimum and
  target SDK levels (with Android release names), APK size and SHA-256
  checksum, each with copy-to-clipboard buttons.
* **Permissions** — every requested permission with a human-readable
  description, grouped into *sensitive* (marked with a warning icon),
  *other* and *custom* permissions, with live search.
* **Contents** — a browsable tree of every file inside the package with
  sizes and modification dates. Entries can be opened with the default
  desktop application or extracted anywhere (single entries, whole folders
  or the entire package). Path traversal (zip-slip) is blocked.
* **Install to phone** — connected phones are detected via ADB and
  re-checked every few seconds while the app is open: plug a phone in
  after launching and it shows up on its own, announced with a toast.
  One phone: the *Install* button installs straight onto it; several
  phones: the arrow next to the button opens a picker. Unauthorized or
  missing devices are explained in the button tooltip and the picker,
  and `adb install` runs in the background with a toast reporting the
  result.
* **APK thumbnails** — a freedesktop thumbnailer (`apk-thumbnailer`) so
  file managers show the launcher icon of every APK.

Extras: drag & drop of `.apk` files onto the window, background parsing
and extraction (the UI never blocks), toasts, an about dialog and the
standard libadwaita responsive layout (the tab switcher moves from the
header bar to a bottom bar on narrow windows).

## Dependencies

* Python 3.10+ with PyGObject
* GTK 4.8+ and libadwaita 1.7+
* pyaxmlparser (PyPI)
* `android-tools` (optional) for the install-to-phone feature

On Arch / CachyOS:

```sh
sudo pacman -S --needed python-gobject gtk4 libadwaita python-pyaxmlparser android-tools
```

pyaxmlparser comes from PyPI:

```sh
pip install --user pyaxmlparser
```

(On externally-managed environments such as Arch, use
`pip install --user --break-system-packages pyaxmlparser` or a venv.)

## Run (from a checkout)

```sh
./run.sh path/to/app.apk       # open a package directly
./run.sh                        # or just start the app
```

`python3 apk_preview.py file.apk` works the same way. `Ctrl+O` opens the
file chooser; you can also drag & drop an APK onto the window.

## Install (Arch / CachyOS package)

A PKGBUILD is included; it installs the app, the thumbnailer and all
desktop integration files:

```sh
makepkg -f
sudo pacman -U apk-preview-2.0-1-any.pkg.tar.zst
```

This provides:

* `apk-preview` — the application (registered for `.apk` files)
* `apk-thumbnailer` + `share/thumbnailers/apk.thumbnailer` — launcher-icon
  thumbnails in file managers (nautilus, dolphin, …)
* desktop file, hicolor app icon and AppStream metainfo

After installing, thumbnails are generated on demand; clear an existing
thumbnail cache (`~/.cache/thumbnails`) to refresh APKs that were shown
before installation.

## Install (Debian 13 / Ubuntu 26.04)

Two equivalent routes, both installing the same layout
(`/usr/bin` wrappers, `/usr/share/apk-preview/` modules, desktop file,
man pages, thumbnailer registration):

**Quick .deb** — needs only `dpkg`, which both distros ship:

```sh
./build-deb.sh
sudo apt install ./apk-preview_2.0-1_all.deb
```

**Canonical source package** — PPA/sbuild-ready, needs debhelper:

```sh
sudo apt install --yes build-essential debhelper
dpkg-buildpackage -us -uc -b
sudo apt install ../apk-preview_2.0-1_all.deb
```

The dependencies resolve from the standard repositories on both Debian
13 (trixie) and Ubuntu 26.04: `python3-gi`, the GIR bindings
(`gir1.2-gtk-4.0`, `gir1.2-adw-1`, `gir1.2-gdkpixbuf-2.0`), GTK4 and
libadwaita, `python3-pyaxmlparser` (0.3.31) — and `adb` as a
recommendation for the install-to-phone feature.

The same files land regardless of route:

* `apk-preview` — the application (registered for `.apk` files)
* `apk-thumbnailer` + `share/thumbnailers/apk.thumbnailer` — launcher-icon
  thumbnails in file managers (nautilus, dolphin, …)
* desktop file, hicolor app icon, AppStream metainfo and man pages

## Registering as the APK handler (uninstalled checkouts, optional)

Without the package, put a desktop file like this in
`~/.local/share/applications/io.github.apkpreview.desktop`:

```ini
[Desktop Entry]
Type=Application
Name=APK Preview
Exec=/absolute/path/to/run.sh %f
MimeType=application/vnd.android.package-archive;
NoDisplay=true
```

Then: `update-desktop-database ~/.local/share/applications`

## CI / releases

`.github/workflows/release.yml` builds all three packages on every
`v*` tag push and publishes a GitHub Release with them attached:

* `apk-preview-<ver>-1-any.pkg.tar.zst` — Arch, built in an
  `archlinux:base-devel` container
* `apk-preview_<ver>-1~trixie_all.deb` — Debian 13, built in a
  `debian:trixie` container
* `apk-preview_<ver>-1~resolute_all.deb` — Ubuntu 26.04, built in an
  `ubuntu:26.04` container

The tag drives the version: pushing `v1.3` stamps `APP_VERSION`, the
PKGBUILD `pkgver` (checksums refreshed via `updpkgsums`) and a `dch`
entry before building, so no committed files need a pre-release bump.
The .deb jobs run the unittest suite during the build and lint with
`lintian --fail-on error,warning`; the release job attaches all
artifacts with auto-generated release notes.

To cut a release:

```sh
git tag v1.3 && git push origin v1.3
```

## Project layout

```
apk_preview.py    # the application (stdlib + PyGObject + pyaxmlparser)
utils.py          # shared code for the app and the thumbnailer (data, helpers, Config)
apk-thumbnailer   # freedesktop thumbnailer executable (pure Python + gdk-pixbuf)
test_apkpreview.py# unittest suite for the shared utilities
test_app.py       # app/thumbnailer tests (need GTK4, libadwaita and a display)
data/             # desktop file, thumbnailer entry, app icon, AppStream metainfo
vendor/           # vendored pyaxmlparser — bundled only into the Fedora RPM
                  # (Arch and Debian use the distro's python-pyaxmlparser)
PKGBUILD          # Arch package build
debian/           # Debian/Ubuntu source package (control, rules, man pages, tests)
build-deb.sh      # build the .deb with dpkg-deb alone (no debhelper needed)
.github/workflows/release.yml  # tag-push CI: builds + GitHub Release
run.sh            # convenience launcher for running from a checkout
samples/          # drop APKs here for manual testing (git-ignored)
CHANGES.md        # notes on past improvement passes
```

## Tests

The shared utilities have a small unittest suite:

```sh
python3 -I test_apkpreview.py
```

Tests that exercise `apk_preview.py` and `apk-thumbnailer` directly need
GTK4, libadwaita, pyaxmlparser and a display, and skip themselves
otherwise:

```sh
python3 -I test_app.py
```

## Known notes

* pyaxmlparser prints noisy diagnostics to stderr for some packages; the
  app and the thumbnailer swallow them on purpose.
* Adaptive launcher icons (XML drawables) can't be rendered directly; the
  app and the thumbnailer fall back to the largest PNG icon found in the
  package, and to a generic symbol if the package has no raster icon at
  all.
* Installing with `adb` requires the phone to be authorized for USB
  debugging; the UI says so when a device shows up as `unauthorized`.

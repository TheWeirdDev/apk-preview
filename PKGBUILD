# Maintainer: The APK Preview developers
pkgname=apk-preview
pkgver=2.0.1
pkgrel=1
pkgdesc="GTK4/libadwaita inspector for Android APK packages — overview, permissions and contents"
arch=('any')
url='https://github.com/TheWeirdDev/apk-preview'
license=('MIT')
depends=(
  'gtk4'
  'libadwaita'
  'python'
  'python-gobject'
  'python-pyaxmlparser'
)
optdepends=(
  'android-tools: install packages on connected phones (ADB)'
)
# makepkg does not accept subdirectories in local sources, so the data/
# files are installed straight from $startdir below.
source=(
  'apk_preview.py'
  'utils.py'
  'apk-thumbnailer'
  'LICENSE'
)
sha256sums=(
  'e8d44d3fa4967be66c303c77d53b15b993dfef3319c1aaf165bd31d4bf27ee28'
  'c1c4e451f6072d823efe692f779d615ef5bfb3a3aa52deba6cb6921cdb66c65b'
  '8e713296972e5da3ef58a7ff4fdc711b54f0fbc5f98bb4b47ff42b8ea1ff3aad'
  '6cc5728969fcb484ca9cce4177f80a347743a12acee36340dedbe54a026fda0b'
)

package() {
  local datadir="$startdir/data"

  # Both executables import the shared utils module from their own
  # directory, so the Python files live in a private module dir and
  # /usr/bin only gets thin wrappers.
  local libdir="$pkgdir/usr/share/apk-preview"
  install -Dm644 apk_preview.py  "$libdir/apk_preview.py"
  install -Dm644 utils.py        "$libdir/utils.py"
  install -Dm755 apk-thumbnailer "$libdir/apk-thumbnailer"

  install -d "$pkgdir/usr/bin"
  cat > "$pkgdir/usr/bin/apk-preview" <<'EOF'
#!/bin/sh
exec python3 -I /usr/share/apk-preview/apk_preview.py "$@"
EOF
  cat > "$pkgdir/usr/bin/apk-thumbnailer" <<'EOF'
#!/bin/sh
exec python3 -I /usr/share/apk-preview/apk-thumbnailer "$@"
EOF
  chmod 755 "$pkgdir/usr/bin/apk-preview" "$pkgdir/usr/bin/apk-thumbnailer"

  # Desktop integration.
  install -Dm644 "$datadir/io.github.apkpreview.desktop" \
    "$pkgdir/usr/share/applications/io.github.apkpreview.desktop"
  install -Dm644 "$datadir/io.github.apkpreview.metainfo.xml" \
    "$pkgdir/usr/share/metainfo/io.github.apkpreview.metainfo.xml"
  install -Dm644 "$datadir/io.github.apkpreview.svg" \
    "$pkgdir/usr/share/icons/hicolor/scalable/apps/io.github.apkpreview.svg"
  install -Dm644 "$datadir/apk.thumbnailer" \
    "$pkgdir/usr/share/thumbnailers/apk.thumbnailer"

  # Man pages (makepkg compresses them).
  install -Dm644 "$datadir/man/apk-preview.1" \
    "$pkgdir/usr/share/man/man1/apk-preview.1"
  install -Dm644 "$datadir/man/apk-thumbnailer.1" \
    "$pkgdir/usr/share/man/man1/apk-thumbnailer.1"

  install -Dm644 LICENSE \
    "$pkgdir/usr/share/licenses/$pkgname/LICENSE"
}

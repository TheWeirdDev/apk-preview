#!/bin/sh
# Build a Debian package for apk-preview without debhelper, using
# dpkg-deb directly. Works on Debian 13, Ubuntu 26.04 and any host with
# dpkg installed (e.g. an Arch build box). The file list mirrors
# debian/apk-preview.install; the canonical source package also builds
# with `dpkg-buildpackage -us -uc -b` when debhelper is available.
set -eu
cd "$(dirname "$0")"

VERSION="$(dpkg-parsechangelog -S Version -l debian/changelog)"
STAGE="$(mktemp -d)/apk-preview-$VERSION"
trap 'rm -rf "$(dirname "$STAGE")"' EXIT
mkdir -p "$STAGE/DEBIAN"

# Binary stanza from debian/control, with Version injected from the
# changelog (dpkg-gencontrol does this for debhelper builds). The
# Depends field is folded onto one line because some dpkg builds
# (notably Arch's) reject multiline dependency lists; real Debian/Ubuntu
# dpkg handles both forms.
awk -v ver="$VERSION" '
	{ if (/^Maintainer:/) maint = $0 }
	!started && !/^Package:/ { next }
	{ started = 1 }
	/^Depends:/ { dep = $0; indep = 1; next }
	indep && /^[ \t]/ { s = $0; sub(/^[ \t]+/, " ", s); dep = dep s; next }
	indep { print dep; indep = 0 }
	{ print }
	/^Package:/ && !vdone {
		print "Version: " ver
		if (maint != "") print maint
		vdone = 1
	}
	END { if (indep) print dep }
' debian/control > "$STAGE/DEBIAN/control"

# Same mapping as debian/apk-preview.install.
install -Dm755 debian/wrappers/apk-preview     "$STAGE/usr/bin/apk-preview"
install -Dm755 debian/wrappers/apk-thumbnailer "$STAGE/usr/bin/apk-thumbnailer"
install -Dm644 apk_preview.py                  "$STAGE/usr/share/apk-preview/apk_preview.py"
install -Dm644 utils.py                        "$STAGE/usr/share/apk-preview/utils.py"
install -Dm755 apk-thumbnailer                 "$STAGE/usr/share/apk-preview/apk-thumbnailer"
install -Dm644 data/apk.thumbnailer            "$STAGE/usr/share/thumbnailers/apk.thumbnailer"
install -Dm644 data/io.github.apkpreview.desktop \
	"$STAGE/usr/share/applications/io.github.apkpreview.desktop"
install -Dm644 data/io.github.apkpreview.svg \
	"$STAGE/usr/share/icons/hicolor/scalable/apps/io.github.apkpreview.svg"
install -Dm644 data/io.github.apkpreview.metainfo.xml \
	"$STAGE/usr/share/metainfo/io.github.apkpreview.metainfo.xml"
install -Dm644 data/man/apk-preview.1     "$STAGE/usr/share/man/man1/apk-preview.1"
install -Dm644 data/man/apk-thumbnailer.1 "$STAGE/usr/share/man/man1/apk-thumbnailer.1"

# md5sums, the way debhelper generates them.
( cd "$STAGE" && find usr -type f -exec md5sum {} + ) > "$STAGE/DEBIAN/md5sums"

OUT="apk-preview_${VERSION}_all.deb"
dpkg-deb --root-owner-group --build "$STAGE" "$OUT"
echo "Built $OUT"

# Fedora/RHEL package for APK Preview.
# Built by .github/workflows/release.yml; the Source0 tarball is staged
# locally from the checkout, so the URL below only documents where the
# release tarball lives.
Name:           apk-preview
Version:        2.0.1
Release:        1%{?dist}
Summary:        GTK4/libadwaita inspector for Android APK packages
# The bundled pyaxmlparser module is Apache-2.0.
License:        MIT AND Apache-2.0
URL:            https://github.com/TheWeirdDev/apk-preview
Source0:        %{url}/releases/download/v%{version}/apk-preview-%{version}.tar.gz
BuildArch:      noarch
BuildRequires:  python3
BuildRequires:  appstream
Requires:       python3 >= 3.10
Requires:       python3-gobject
Requires:       gtk4
Requires:       libadwaita
Requires:       python3-lxml
Requires:       python3-click
Requires:       python3-asn1crypto
Recommends:     android-tools
Provides:       bundled(python3dist(pyaxmlparser)) = 0.3.31

%description
APK Preview shows a rich overview of Android .apk packages: the app icon,
name, package ID, version, minimum and target SDK levels, size and SHA-256
checksum, all with copy-to-clipboard buttons.

It also lists every requested permission with a human-readable explanation,
browses the package contents as a tree (entries can be opened or extracted),
installs packages on phones detected via ADB (including phones connected
after launch) and ships a freedesktop thumbnail generator so file
managers show APK launcher icons.


%prep
%setup -q -n %{name}-%{version}

%build
# Pure Python — nothing to compile.

%install
install -Dm755 apk_preview.py  %{buildroot}/usr/share/apk-preview/apk_preview.py
install -Dm644 utils.py        %{buildroot}/usr/share/apk-preview/utils.py
install -Dm755 apk-thumbnailer %{buildroot}/usr/share/apk-preview/apk-thumbnailer
# Fedora has no python3-pyaxmlparser package; the pure-Python module is
# bundled into the private module directory (pyaxmlparser resolves it
# through its own directory on sys.path).
cp -a vendor/pyaxmlparser %{buildroot}/usr/share/apk-preview/pyaxmlparser

install -d %{buildroot}/usr/bin
cat > %{buildroot}/usr/bin/apk-preview <<'EOF'
#!/bin/sh
exec python3 -I /usr/share/apk-preview/apk_preview.py "$@"
EOF
cat > %{buildroot}/usr/bin/apk-thumbnailer <<'EOF'
#!/bin/sh
exec python3 -I /usr/share/apk-preview/apk-thumbnailer "$@"
EOF
chmod 755 %{buildroot}/usr/bin/apk-preview %{buildroot}/usr/bin/apk-thumbnailer

install -Dm644 data/apk.thumbnailer              %{buildroot}/usr/share/thumbnailers/apk.thumbnailer
install -Dm644 data/io.github.apkpreview.desktop %{buildroot}/usr/share/applications/io.github.apkpreview.desktop
install -Dm644 data/io.github.apkpreview.svg     %{buildroot}/usr/share/icons/hicolor/scalable/apps/io.github.apkpreview.svg
install -Dm644 data/io.github.apkpreview.metainfo.xml %{buildroot}/usr/share/metainfo/io.github.apkpreview.metainfo.xml
install -Dm644 data/man/apk-preview.1      %{buildroot}/usr/share/man/man1/apk-preview.1
install -Dm644 data/man/apk-thumbnailer.1  %{buildroot}/usr/share/man/man1/apk-thumbnailer.1


%check
python3 -I test_apkpreview.py
appstreamcli validate-tree %{buildroot} --no-net


%files
%license LICENSE
%license vendor/pyaxmlparser/LICENSE
%doc README.md
/usr/bin/apk-preview
/usr/bin/apk-thumbnailer
/usr/share/apk-preview/
/usr/share/applications/io.github.apkpreview.desktop
/usr/share/metainfo/io.github.apkpreview.metainfo.xml
/usr/share/icons/hicolor/scalable/apps/io.github.apkpreview.svg
/usr/share/thumbnailers/apk.thumbnailer
/usr/share/man/man1/apk-preview.1*
/usr/share/man/man1/apk-thumbnailer.1*

%changelog
* Thu Dec 03 2026 The APK Preview developers <apk-preview@users.noreply.github.com> - 2.0.1-1
- Fix application shutdown TypeError (see CHANGES.md)

* Thu Dec 03 2026 The APK Preview developers <apk-preview@users.noreply.github.com> - 2.0-1
- New upstream release (see CHANGES.md)

* Thu Nov 19 2026 The APK Preview developers <apk-preview@users.noreply.github.com> - 1.2-1
- Initial Fedora packaging

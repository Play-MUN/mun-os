#!/bin/sh
# Install the compositor deploy/build.sh left in /usr/lib/mun/weston under
# DESTDIR, the image root in an image build (os/mkosi): the programs and modules
# a session loads and nothing else of Weston's, its licence, the configuration,
# the unit and the user. No packages or activation here.
#
#   deploy/stage.sh SRC_DIR BUILD_DIR DESTDIR
set -eu
SRC="${1:?usage: stage.sh SRC_DIR BUILD_DIR DESTDIR}"
BUILD_DIR="${2:?usage: stage.sh SRC_DIR BUILD_DIR DESTDIR}"
DESTDIR="${3:?usage: stage.sh SRC_DIR BUILD_DIR DESTDIR}"
PREFIX=/usr/lib/mun/weston
BUILT="${MUN_COMPOSITOR_BUILT:-$PREFIX}"
[ -x "$BUILT/bin/weston" ] || { echo "no compositor in $BUILT; run deploy/build.sh first" >&2; exit 1; }

install -d "$DESTDIR$PREFIX/bin" "$DESTDIR$PREFIX/lib/libweston-14" "$DESTDIR$PREFIX/lib/weston" \
    "$DESTDIR/etc/systemd/system" "$DESTDIR/usr/lib/sysusers.d" "$DESTDIR/usr/share/doc/mun-compositor"
install -m 0755 -s "$BUILT/bin/weston" "$DESTDIR$PREFIX/bin/weston"
# Under the names they are loaded by (their sonames; module file names).
for library in lib/libweston-14.so.0 lib/weston/libexec_weston.so.0 \
               lib/libweston-14/drm-backend.so lib/libweston-14/gl-renderer.so \
               lib/weston/kiosk-shell.so lib/weston/mun-session.so; do
    install -m 0644 -s "$BUILT/$library" "$DESTDIR$PREFIX/$library"
done
install -m 0644 "$SRC/weston.ini" "$DESTDIR$PREFIX/weston.ini"
install -m 0644 "$BUILD_DIR/weston/COPYING" "$DESTDIR/usr/share/doc/mun-compositor/weston-COPYING"
install -m 0644 "$SRC/README.md" "$DESTDIR/usr/share/doc/mun-compositor/README.md"
install -m 0644 "$SRC/deploy/mun-compositor@.service" "$DESTDIR/etc/systemd/system/mun-compositor@.service"
install -m 0644 "$SRC/deploy/sysusers.conf" "$DESTDIR/usr/lib/sysusers.d/mun-compositor.conf"
{
    echo "component=mun-compositor"
    echo "source_sha256=$(cd "$SRC" && find src deploy meson.build weston.ini -type f | LC_ALL=C sort | xargs sha256sum | sha256sum | cut -d' ' -f1)"
} > "$DESTDIR$PREFIX/BUILD-INFO"

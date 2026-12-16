#!/bin/sh
# Install mun-bluetooth's files under DESTDIR, the image root in an image
# build (os/mkosi): the helper, which the shell's sudoers rule names
# (services/mun-shell/deploy/mun-shell.sudoers), and mun-bluetooth-links with
# its unit. bluetoothd is BlueZ's own unit; both units are enabled by the
# image's preset.
#
#   deploy/stage.sh SRC_DIR DESTDIR
set -eu
SRC="${1:?usage: stage.sh SRC_DIR DESTDIR}"
DESTDIR="${2:?usage: stage.sh SRC_DIR DESTDIR}"
PREFIX=/opt/mun/bluetooth

[ -f "$SRC/bluetooth.py" ] || { echo "bluetooth.py not found in $SRC" >&2; exit 1; }
install -d "$DESTDIR$PREFIX" "$DESTDIR/usr/local/libexec" "$DESTDIR/etc/systemd/system"
install -m 0755 "$SRC/bluetooth.py" "$DESTDIR/usr/local/libexec/mun-bluetooth"
install -m 0755 "$SRC/links.py" "$DESTDIR/usr/local/libexec/mun-bluetooth-links"
install -m 0644 "$SRC/deploy/mun-bluetooth-links.service" "$DESTDIR/etc/systemd/system/mun-bluetooth-links.service"
install -m 0644 "$SRC/README.md" "$DESTDIR$PREFIX/README.md"
{
    echo "component=mun-bluetooth"
    echo "source_sha256=$(cd "$SRC" && cat bluetooth.py links.py deploy/* | sha256sum | cut -d' ' -f1)"
} > "$DESTDIR$PREFIX/BUILD-INFO"

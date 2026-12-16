#!/bin/sh
# Install mun-network's files under DESTDIR, the image root in an image build
# (os/mkosi): the helper, which the shell's sudoers rule names
# (services/mun-shell/deploy/mun-shell.sudoers) and the units run, the unit
# that runs wpa_supplicant on the radio, the one that turns Wi-Fi on or off,
# and wpa_supplicant's first configuration. Enabled by the image's preset.
#
#   deploy/stage.sh SRC_DIR DESTDIR
set -eu
SRC="${1:?usage: stage.sh SRC_DIR DESTDIR}"
DESTDIR="${2:?usage: stage.sh SRC_DIR DESTDIR}"
PREFIX=/opt/mun/network

[ -f "$SRC/network.py" ] || { echo "network.py not found in $SRC" >&2; exit 1; }
install -d "$DESTDIR$PREFIX" "$DESTDIR/usr/local/libexec" "$DESTDIR/usr/lib/mun" "$DESTDIR/etc/systemd/system"
install -m 0755 "$SRC/network.py" "$DESTDIR/usr/local/libexec/mun-network"
install -m 0644 "$SRC/deploy/wifi-default.conf" "$DESTDIR/usr/lib/mun/wifi-default.conf"
install -m 0644 "$SRC/README.md" "$DESTDIR$PREFIX/README.md"
for unit in mun-wifi.service mun-wifi-switch@.service mun-internet.service mun-internet-switch@.service; do
    install -m 0644 "$SRC/deploy/$unit" "$DESTDIR/etc/systemd/system/$unit"
done
{
    echo "component=mun-network"
    echo "source_sha256=$(cd "$SRC" && cat network.py deploy/* | sha256sum | cut -d' ' -f1)"
} > "$DESTDIR$PREFIX/BUILD-INFO"

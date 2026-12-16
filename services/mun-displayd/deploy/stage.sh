#!/bin/sh
# Install mun-displayd's files under DESTDIR, the image root in an image build
# (os/mkosi). No scenes: the front display's own are still to be designed.
#
#   deploy/stage.sh SRC_DIR DESTDIR
set -eu
SRC="${1:?usage: stage.sh SRC_DIR DESTDIR}"
DESTDIR="${2:?usage: stage.sh SRC_DIR DESTDIR}"
PREFIX=/opt/mun/displayd
MODULES="control.py games.py journal.py panel.py player.py policy.py preferences.py scenes.py"
[ -f "$SRC/displayd.py" ] || { echo "displayd.py not found in $SRC" >&2; exit 1; }

install -d "$DESTDIR$PREFIX" "$DESTDIR/etc/systemd/system" "$DESTDIR/usr/lib/sysusers.d" \
    "$DESTDIR/usr/lib/tmpfiles.d" "$DESTDIR/usr/lib/udev/rules.d"
install -m 0755 "$SRC/displayd.py" "$DESTDIR$PREFIX/displayd.py"
for module in $MODULES; do
    install -m 0644 "$SRC/$module" "$DESTDIR$PREFIX/$module"
done
install -m 0644 "$SRC/README.md" "$DESTDIR$PREFIX/README.md"
install -m 0644 "$SRC/deploy/mun-displayd.service" "$DESTDIR/etc/systemd/system/mun-displayd.service"
install -m 0644 "$SRC/deploy/sysusers.conf" "$DESTDIR/usr/lib/sysusers.d/mun-displayd.conf"
install -m 0644 "$SRC/deploy/tmpfiles.conf" "$DESTDIR/usr/lib/tmpfiles.d/mun-displayd.conf"
install -m 0644 "$SRC/deploy/70-mun-display.rules" "$DESTDIR/usr/lib/udev/rules.d/70-mun-display.rules"
# What was staged, independent of when and where: the same sources give the same record.
{
    echo "component=mun-displayd"
    echo "source_sha256=$(cd "$SRC" && cat displayd.py $MODULES deploy/* | sha256sum | cut -d' ' -f1)"
} > "$DESTDIR$PREFIX/BUILD-INFO"

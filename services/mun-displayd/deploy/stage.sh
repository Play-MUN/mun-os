#!/bin/sh
# Install mun-displayd's files under DESTDIR, the image root in an image build
# (os/mkosi), with the console's own scenes (scenes/*.bin) where the unit's
# --scenes looks for them.
#
#   deploy/stage.sh SRC_DIR DESTDIR
set -eu
SRC="${1:?usage: stage.sh SRC_DIR DESTDIR}"
DESTDIR="${2:?usage: stage.sh SRC_DIR DESTDIR}"
PREFIX=/opt/mun/displayd
MODULES="control.py games.py journal.py panel.py player.py policy.py preferences.py scenes.py"
[ -f "$SRC/displayd.py" ] || { echo "displayd.py not found in $SRC" >&2; exit 1; }

SCENES=/usr/share/mun/display/scenes
install -d "$DESTDIR$PREFIX" "$DESTDIR/etc/systemd/system" "$DESTDIR/usr/lib/sysusers.d" \
    "$DESTDIR/usr/lib/tmpfiles.d" "$DESTDIR/usr/lib/udev/rules.d" "$DESTDIR$SCENES"
install -m 0755 "$SRC/displayd.py" "$DESTDIR$PREFIX/displayd.py"
for module in $MODULES; do
    install -m 0644 "$SRC/$module" "$DESTDIR$PREFIX/$module"
done
install -m 0644 "$SRC/README.md" "$DESTDIR$PREFIX/README.md"
install -m 0644 "$SRC/deploy/mun-displayd.service" "$DESTDIR/etc/systemd/system/mun-displayd.service"
install -m 0644 "$SRC/deploy/sysusers.conf" "$DESTDIR/usr/lib/sysusers.d/mun-displayd.conf"
install -m 0644 "$SRC/deploy/tmpfiles.conf" "$DESTDIR/usr/lib/tmpfiles.d/mun-displayd.conf"
install -m 0644 "$SRC/deploy/70-mun-display.rules" "$DESTDIR/usr/lib/udev/rules.d/70-mun-display.rules"
for scene in "$SRC"/scenes/*.bin; do
    [ -f "$scene" ] || continue
    install -m 0644 "$scene" "$DESTDIR$SCENES/$(basename "$scene")"
done
# What was staged, independent of when and where: the same sources give the same record.
{
    echo "component=mun-displayd"
    echo "source_sha256=$(cd "$SRC" && cat displayd.py $MODULES deploy/* | sha256sum | cut -d' ' -f1)"
    # Each scene installed, by name, size and digest: the panel's pictures are part of what was staged.
    for scene in "$SRC"/scenes/*.bin; do
        [ -f "$scene" ] || continue
        echo "scene=$(basename "$scene" .bin) $(wc -c < "$scene" | tr -d ' ') $(sha256sum "$scene" | cut -d' ' -f1)"
    done
} > "$DESTDIR$PREFIX/BUILD-INFO"

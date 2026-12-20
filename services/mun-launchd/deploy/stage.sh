#!/bin/sh
# Install mun-launchd's files under DESTDIR, the image root in an image
# build (os/mkosi). The launcher,
# the cleanup helper, the exec tmpfs, the cleanup and restore units, the
# games' cache volume and its mount, the launcher unit, the users it needs and the content mount point with its
# earlier name (deploy/tmpfiles.conf). No packages or activation here.
#
#   deploy/stage.sh SRC_DIR DESTDIR
set -eu
SRC="${1:?usage: stage.sh SRC_DIR DESTDIR}"
DESTDIR="${2:?usage: stage.sh SRC_DIR DESTDIR}"
PREFIX=/opt/mun/launchd
[ -f "$SRC/launchd.py" ] || { echo "launchd.py not found in $SRC" >&2; exit 1; }

install -d "$DESTDIR$PREFIX" "$DESTDIR/usr/local/libexec" "$DESTDIR/etc/systemd/system" "$DESTDIR/usr/lib/sysusers.d" \
    "$DESTDIR/usr/lib/tmpfiles.d"
install -m 0755 "$SRC/launchd.py" "$DESTDIR$PREFIX/launchd.py"
install -m 0644 "$SRC/card_link.py" "$DESTDIR$PREFIX/card_link.py"
install -m 0644 "$SRC/display_hold.py" "$DESTDIR$PREFIX/display_hold.py"
install -m 0644 "$SRC/launch_frames.py" "$DESTDIR$PREFIX/launch_frames.py"
install -m 0644 "$SRC/launch_record.py" "$DESTDIR$PREFIX/launch_record.py"
install -m 0644 "$SRC/preflight.py" "$DESTDIR$PREFIX/preflight.py"
install -m 0644 "$SRC/front_display.py" "$DESTDIR$PREFIX/front_display.py"
install -m 0644 "$SRC/game_cache.py" "$DESTDIR$PREFIX/game_cache.py"
install -m 0644 "$SRC/system_button.py" "$DESTDIR$PREFIX/system_button.py"
install -m 0644 "$SRC/save_gate.py" "$DESTDIR$PREFIX/save_gate.py"
install -m 0644 "$SRC/save_units.py" "$DESTDIR$PREFIX/save_units.py"
install -m 0644 "$SRC/directory_saves.py" "$DESTDIR$PREFIX/directory_saves.py"
install -m 0755 "$SRC/performance.py" "$DESTDIR$PREFIX/performance.py"
install -m 0644 "$SRC/README.md" "$DESTDIR$PREFIX/README.md"
install -m 0755 "$SRC/deploy/mun-launch-cleanup" "$DESTDIR/usr/local/libexec/mun-launch-cleanup"
ln -sf "$PREFIX/performance.py" "$DESTDIR/usr/local/libexec/mun-performance"
for unit in run-mun-launch.mount mun-shell-restore.service mun-launch-cleanup@.service mun-launchd.service \
            mun-performance.service mun-game-cache.service var-lib-mun-cache.mount; do
    install -m 0644 "$SRC/deploy/$unit" "$DESTDIR/etc/systemd/system/$unit"
done
install -m 0644 "$SRC/deploy/sysusers.conf" "$DESTDIR/usr/lib/sysusers.d/mun-launchd.conf"
install -m 0644 "$SRC/deploy/tmpfiles.conf" "$DESTDIR/usr/lib/tmpfiles.d/mun-launchd.conf"
{
    echo "component=mun-launchd"
    echo "source_sha256=$(cd "$SRC" && cat launchd.py card_link.py directory_saves.py display_hold.py launch_frames.py launch_record.py front_display.py game_cache.py performance.py preflight.py save_gate.py save_units.py system_button.py deploy/* | sha256sum | cut -d' ' -f1)"
} > "$DESTDIR$PREFIX/BUILD-INFO"

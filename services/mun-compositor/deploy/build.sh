#!/bin/sh
# Build the console's compositor: the parts of Weston a kiosk on DRM needs, and
# the module in src/, with its tests against the Weston just built.
#
#   deploy/build.sh SRC_DIR WESTON_ARCHIVE BUILD_DIR
#
# WESTON_ARCHIVE is the upstream source, already checked against its pinned
# SHA-256 (os/mkosi/pinned-sources.json). Weston finds its modules by its
# prefix, so it is installed in /usr/lib/mun/weston of the machine that builds:
# run it as root in a disposable one, as the image build does. stage.sh then
# takes from there what the image carries.
set -eu
SRC="${1:?usage: build.sh SRC_DIR WESTON_ARCHIVE BUILD_DIR}"
ARCHIVE="${2:?usage: build.sh SRC_DIR WESTON_ARCHIVE BUILD_DIR}"
BUILD_DIR="${3:?usage: build.sh SRC_DIR WESTON_ARCHIVE BUILD_DIR}"
PREFIX=/usr/lib/mun/weston
# An image build sets it to the image's root, and `meson install` obeys it:
# here what is installed is for this machine, and stage.sh fills the image.
unset DESTDIR
[ -f "$SRC/src/mun-session.c" ] || { echo "source tree not found at $SRC" >&2; exit 1; }
[ -f "$ARCHIVE" ] || { echo "no Weston source at $ARCHIVE" >&2; exit 1; }

# The hardening the shell's build asks for too: what a game sends is untrusted.
export CFLAGS="-fstack-protector-strong -fstack-clash-protection -mbranch-protection=standard -D_FORTIFY_SOURCE=3"
# The run path: Weston's libraries are in its own prefix, where nothing else looks.
export LDFLAGS="-Wl,-z,relro -Wl,-z,now -Wl,-rpath,$PREFIX/lib"

# Runs a step with its output in a file, told only when it fails.
quiet() {
    log="$BUILD_DIR/$1.log"
    shift
    "$@" > "$log" 2>&1 || { tail -n 40 "$log" >&2; exit 1; }
}

rm -rf "$BUILD_DIR" "$PREFIX"
mkdir -p "$BUILD_DIR/weston"
tar -xf "$ARCHIVE" -C "$BUILD_DIR/weston" --strip-components=1

# The headless backend is for the tests and is not staged. Everything else that
# is off is a display, a protocol or a client the console does not have.
quiet weston-setup meson setup "$BUILD_DIR/weston-build" "$BUILD_DIR/weston" --prefix="$PREFIX" --libdir=lib \
    -Dbuildtype=release -Dbackend-default=drm -Dbackend-drm=true -Dbackend-headless=true \
    -Drenderer-gl=true -Dshell-kiosk=true \
    -Dbackend-drm-screencast-vaapi=false -Dbackend-pipewire=false -Dbackend-rdp=false -Dbackend-vnc=false \
    -Dbackend-wayland=false -Dbackend-x11=false -Dxwayland=false -Dremoting=false -Dpipewire=false \
    -Dsystemd=false -Dshell-desktop=false -Dshell-ivi=false -Dcolor-management-lcms=false \
    -Dimage-jpeg=false -Dimage-webp=false -Dtools= -Ddemo-clients=false -Dsimple-clients= \
    -Dwcap-decode=false -Dtests=false -Ddoc=false
quiet weston-build ninja -C "$BUILD_DIR/weston-build"
quiet weston-install meson install -C "$BUILD_DIR/weston-build"

export PKG_CONFIG_PATH="$PREFIX/lib/pkgconfig:$PREFIX/share/pkgconfig"
quiet module-setup meson setup "$BUILD_DIR/module" "$SRC" --prefix="$PREFIX" --libdir=lib
ninja -C "$BUILD_DIR/module"
meson test -C "$BUILD_DIR/module" --print-errorlogs
quiet module-install meson install -C "$BUILD_DIR/module"

# What was asked for reached every program and module: immediate binding and,
# on the console's architecture, both control-flow marks.
for file in $(find "$PREFIX" -type f \( -name '*.so*' -o -path '*/bin/weston' \)); do
    readelf -Wd "$file" | grep -Eq 'BIND_NOW|\(FLAGS_1\).*NOW' || { echo "$file: no immediate binding" >&2; exit 1; }
    [ "$(uname -m)" != aarch64 ] || readelf -Wn "$file" | grep -q 'AArch64 feature: BTI, PAC' \
        || { echo "$file: no BTI and PAC" >&2; exit 1; }
done

#!/bin/sh
# Build a MUN OS image inside a provisioned, disposable builder. Runs as root:
#
#   sudo os/builder/build.sh --profile qemu-dev --out OUT_DIR --source-info FILE [--recipes DIR]
#
# FILE is the host's description of the source tree it copied in (commit,
# clean status, archive hash). DIR holds game recipes the host copied in
# (os/builder/recipes.py): games this repository does not carry, compiled
# beside the image. The build works on a copy of os/mkosi and writes the
# image, the games built beside it, BUILD-INFO.json and SHA256SUMS to
# OUT_DIR. Nothing here reads the host or a previous build.
#
# The profile decides the image's format (os/builder/profiles.py): a qcow2
# for the QEMU laboratory, or a raw disk compressed with xz to write to a
# board's storage. It may also pin .deb packages from outside the Debian
# snapshot, which are fetched and verified here before mkosi sees them, as are
# the source archives the image's own components are built from
# (os/builder/source_archives.py).
set -eu

HERE="$(cd "$(dirname "$0")" && pwd)"
SRC="$(cd "$HERE/../.." && pwd)"
PROFILE=qemu-dev
OUT=
SOURCE_INFO=
RECIPES=
ASSETS=
while [ $# -gt 0 ]; do
    case "$1" in
        --profile) PROFILE="$2"; shift 2 ;;
        --out) OUT="$2"; shift 2 ;;
        --source-info) SOURCE_INFO="$2"; shift 2 ;;
        --recipes) RECIPES="$2"; shift 2 ;;
        --assets) ASSETS="$2"; shift 2 ;;
        *) echo "build.sh: unknown argument $1" >&2; exit 64 ;;
    esac
done
[ -n "$OUT" ] && [ -f "$SOURCE_INFO" ] || { echo "usage: build.sh --profile P --out DIR --source-info FILE [--recipes DIR] [--assets DIR]" >&2; exit 64; }
PROFILE_DIR="$SRC/os/mkosi/mkosi.profiles/$PROFILE"
[ -d "$PROFILE_DIR" ] || { echo "build.sh: no profile $PROFILE" >&2; exit 64; }
[ "$(id -u)" -eq 0 ] || { echo "build.sh must run as root" >&2; exit 1; }
# Checked before anything is fetched or built.
IMAGE_FORMAT="$(python3 "$HERE/profiles.py" format "$PROFILE_DIR")"

inputs() { python3 "$HERE/inputs.py" get "$1"; }
VERSION="$(inputs version)"
COMMIT="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["commit"])' "$SOURCE_INFO")"
COMMIT_TIME="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["commit_time"])' "$SOURCE_INFO")"
STARTED="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
BUILD_ID="$(date -u +%Y%m%dT%H%M%SZ)-$(printf %.12s "$COMMIT")"

WORK=/srv/mun/work
rm -rf "$WORK"
mkdir -p "$WORK/inputs" "$WORK/builddir" "$WORK/ws" "$WORK/pkgcache" "$WORK/image" "$OUT/logs" "$OUT/games"
cp -a "$SRC/os/mkosi" "$WORK/mkosi"
mkdir -p "$WORK/mkosi/mkosi.sandbox/etc/apt/sources.list.d" "$WORK/mkosi/mkosi.sandbox/etc/apt/apt.conf.d"
python3 "$HERE/inputs.py" sources > "$WORK/mkosi/mkosi.sandbox/etc/apt/sources.list.d/mkosi.sources"
printf 'Acquire::Retries "5";\n' > "$WORK/mkosi/mkosi.sandbox/etc/apt/apt.conf.d/80-mun"

# The profile's pinned packages, each checked against its SHA-256 and its own
# control fields; mkosi makes the directory a local repository the
# profile's Packages= install from (PackageDirectories=, mkosi 25).
python3 "$HERE/profiles.py" fetch "$PROFILE_DIR" "$WORK/packages" > "$WORK/pinned.json"
PINNED_DIR=
[ ! -f "$PROFILE_DIR/pinned-packages.json" ] || PINNED_DIR="$WORK/packages"

# The upstream sources this image builds, each checked against its SHA-256.
python3 "$HERE/source_archives.py" fetch "$PROFILE_DIR" "$WORK/sources" > "$WORK/sources.json"

SOURCES="$SRC:mun,$WORK/sources:sources"
# The same packages, read-only, for the build step: a pinned package that is
# a source to compile, never installed (mkosi.build.chroot, the board's
# radio), is taken from there.
[ -z "$PINNED_DIR" ] || SOURCES="$SOURCES,$PINNED_DIR:pinned"
WITH_RECIPES=0
if [ -n "$RECIPES" ]; then
    # Each recipe's sources at their pinned commits, its patches checked and
    # applied; the build step compiles them (mkosi.build.chroot).
    python3 "$HERE/recipes.py" fetch "$RECIPES" "$WORK/recipes"
    SOURCES="$SOURCES,$WORK/recipes:recipes"
    WITH_RECIPES=1
fi
# Files the host copied in to take the place of the repository's: a
# start-up sound (mkosi.build.chroot installs it instead of
# services/mun-shell/startup.wav).
[ -z "$ASSETS" ] || SOURCES="$SOURCES,$ASSETS:assets"

echo "== mkosi $(mkosi --version 2>/dev/null | awk '{print $2}') profile $PROFILE ($IMAGE_FORMAT), build $BUILD_ID"
cd "$WORK/mkosi"
# A pipeline loses the first command's status in sh: keep it in a file.
set +e
{ mkosi --profile "$PROFILE" \
    --image-version "$VERSION" \
    --output-directory "$WORK/image" \
    --build-directory "$WORK/builddir" \
    --workspace-directory "$WORK/ws" \
    --package-cache-directory "$WORK/pkgcache" \
    ${PINNED_DIR:+--package-directory="$PINNED_DIR"} \
    --build-sources "$SOURCES" \
    --source-date-epoch "$COMMIT_TIME" \
    --environment "MUN_PROFILE=$PROFILE" \
    --environment "MUN_BUILD_ID=$BUILD_ID" \
    --environment "MUN_SOURCE_COMMIT=$COMMIT" \
    --environment "MUN_SNAPSHOT=$(inputs debian.snapshot)" \
    --environment "MUN_WITH_RECIPES=$WITH_RECIPES" \
    --force build 2>&1; echo "$?" > "$WORK/mkosi.status"; } | tee "$OUT/logs/mkosi.log"
set -e
[ "$(cat "$WORK/mkosi.status")" = 0 ] || { echo "mkosi failed (exit $(cat "$WORK/mkosi.status")); see logs/mkosi.log" >&2; exit 1; }
[ -f "$WORK/image/mun-os.raw" ] || { echo "mkosi produced no image; see logs/mkosi.log" >&2; exit 1; }

echo "== artifacts"
ENVIRONMENT="$(sed -n 's/^ *MUN_ENVIRONMENT=//p' "$PROFILE_DIR/mkosi.conf")"
case "$IMAGE_FORMAT" in
    qcow2)
        IMAGE="mun-os-$VERSION-${ENVIRONMENT:-$PROFILE}.qcow2"
        qemu-img convert -O qcow2 -c -o compression_type=zstd "$WORK/image/mun-os.raw" "$OUT/$IMAGE"
        ;;
    raw)
        # xz is what flashing tools and `xz -dc IMAGE | dd` read directly.
        # Every core compresses; the stream is split into blocks, which can
        # be decompressed in parallel too, each with a CRC64 checked when it
        # is read back.
        IMAGE="mun-os-$VERSION-${ENVIRONMENT:-$PROFILE}.img.xz"
        xz --threads=0 --check=crc64 --stdout "$WORK/image/mun-os.raw" > "$OUT/$IMAGE"
        ;;
esac
cp "$WORK/image/mun-os.manifest" "$OUT/manifest.json"
cp "$WORK/image/initrd.manifest" "$OUT/initrd-manifest.json"
# mkosi gives each image its own subdirectory of the build directory.
ARTIFACTS="$(find "$WORK/builddir" -mindepth 1 -maxdepth 2 -type d -name artifacts | head -n 1)"
[ -n "$ARTIFACTS" ] || { echo "the build step left no artifacts" >&2; exit 1; }
cp -a "$ARTIFACTS/games/." "$OUT/games/"
# The shell's behaviour measurements (mkosi.build.chroot), with the logs.
[ ! -f "$ARTIFACTS/shell-behaviour.json" ] || cp "$ARTIFACTS/shell-behaviour.json" "$OUT/logs/shell-behaviour.json"
[ ! -f "$ARTIFACTS/recipes.json" ] || cp "$ARTIFACTS/recipes.json" "$OUT/recipes.json"
[ ! -f "$ARTIFACTS/startup-sound.json" ] || cp "$ARTIFACTS/startup-sound.json" "$OUT/startup-sound.json"
python3 "$HERE/build_info.py" \
    --inputs "$SRC/os/inputs.json" --source-info "$SOURCE_INFO" --profile "$PROFILE" \
    --build-id "$BUILD_ID" --started "$STARTED" --image "$OUT/$IMAGE" --raw "$WORK/image/mun-os.raw" \
    --image-format "$IMAGE_FORMAT" --pinned "$WORK/pinned.json" --sources "$WORK/sources.json" \
    --manifest "$OUT/manifest.json" --initrd-manifest "$OUT/initrd-manifest.json" \
    --initrd "$(readlink -f "$WORK/image/initrd")" --builder-packages "$OUT/builder-packages.tsv" \
    --toolchain "$ARTIFACTS/toolchain.tsv" --config "$WORK/mkosi" --out "$OUT" \
    > "$OUT/BUILD-INFO.json"
(cd "$OUT" && find . -type f ! -name SHA256SUMS ! -path './logs/*' | LC_ALL=C sort | sed 's|^\./||' | xargs sha256sum > SHA256SUMS)
echo "== done: $OUT/$IMAGE ($(du -h "$OUT/$IMAGE" | cut -f1)), build $BUILD_ID"

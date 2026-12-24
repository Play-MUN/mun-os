"""A game's cache on the console (docs/runtime.md, Cache).

Engines keep compiled shaders and pipelines between runs; on the console a cold
start of a large game took 55 s where a kept cache made it 3 s. Each game and
edition gets one directory that outlives its sessions:

    VOLUME (CACHE_ROOT)               its own file system, root, 0700: no game
                                      can list the others
        <card id>@<edition>/          root, 0700; its mtime is the last launch
            build                     the OS build the files were made under
            data/                     the game's user, 0700: the only part the
                                      session sees, bound at <session>/cache

The caches live on a file system of their own, an ext4 image of fixed size
whose blocks are all allocated (`ensure_volume`, run before the launcher by
mun-cache-volume.service; var-lib-mun-cache.mount mounts it). A
game writes into its cache while it runs, and only the kernel can bound that
growth: when the volume is full, a write into a cache fails (engines and
drivers then go on without caching) and the console's own storage, with
the system, the library and the saves on it, is untouched. A cache is
granted only when that volume is mounted (`volume_ready`); without it the
game starts without one.

Its blocks stay allocated only while nothing gives them back. A discard on the
loop device punches a hole in the image, and the volume would then take those
blocks a second time, from the space for saves. Three things keep them:
mkfs.ext4 is told not to discard what was just allocated; at each mount the
device is told to take no discard (`hold_volume`, mun-cache-hold.service), so
that the periodic trim of the console's file systems (fstrim.service) passes it
by; and at each boot an image with holes gets its blocks back, or goes.

A cache is an optimisation and is never a save. It is dropped whole when the
OS build changes (a new image may carry another graphics driver; Mesa tells
its own builds apart, the bound is what this protects), and emptied at launch
when it has grown past PER_GAME. While the volume has room for the game to
grow (`pressed`), the other games' caches are not even looked at; without it
the least recently launched ones are removed, one by one, until there is. When
anything here fails the game simply starts without one: prepare() returns
None and the launch goes on.

Only the games of a profile that keeps a cache get one (runtime_profiles.py).
Measuring and removing files can take long on slow storage, so the launcher
has it done on a thread of its own (`Preparer`) while the dashboard is still
on screen, and waits for it no longer than it chooses.

Everything under data/ was written by a game and is untrusted: sizes are read
without following links, and removal never follows them either.
"""
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
from typing import Callable, List, Optional

MIB = 1024 * 1024
# One large 3D game's cache, measured on the reference board (2026-12-20): 4.3 MB
# of the engine's shaders, 4.1 MB of its pipelines and 5.1 MB of the driver's.
# The first bound is far above it.
PER_GAME = 512 * MIB
TOTAL = 2048 * MIB

# The volume: its image and where it is mounted (var-lib-mun-cache.mount).
VOLUME_IMAGE = Path("/var/lib/mun/cache.img")
VOLUME_MOUNT = Path("/var/lib/mun/cache")
# The kernel's block devices, each under its MAJOR:MINOR.
BLOCK_DEVICES = Path("/sys/dev/block")
# The volume takes at most a quarter of the file system it is made on (the
# console's root is 6 GiB, so 1.5 GiB there), and is made only when RESERVE
# stays free beside it for the system's journal, the library and the saves.
VOLUME_SHARE = 4
RESERVE = 1024 * MIB
# Smaller than this is not worth a file system.
VOLUME_MIN = 64 * MIB
# At launch, the caches together may hold this part of the volume (3/4), in
# blocks and in files, so the game about to run has a quarter of it to grow into.
BUDGET_NUM, BUDGET_DEN = 3, 4

# The card service validated the id; this is the console's own guard for a
# path component: no separator, no "..", no leading dot, bounded.
_CARD_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
_EDITION = re.compile(r"[0-9a-f]{16,64}")
# What a cache directory is called; anything else on the volume (its
# lost+found) is not a cache and is never measured or removed as one.
_KEY = re.compile(_CARD_ID.pattern + "@" + _EDITION.pattern)


def cache_key(card_id: object, edition: object) -> Optional[str]:
    """The directory name of a game's cache, or None when there is none to keep:
    no edition known yet, or an id that cannot be a single path component."""
    if not (isinstance(card_id, str) and _CARD_ID.fullmatch(card_id) and ".." not in card_id):
        return None
    if not (isinstance(edition, str) and _EDITION.fullmatch(edition)):
        return None
    return f"{card_id}@{edition}"


# The image writes its identity file itself, one `key = "value"` a line
# (os/mkosi/mkosi.postinst.chroot); only that line is read, not TOML at large
# (the host's Python 3.9 has no tomllib).
_BUILD_LINE = re.compile(r'build_id = "([^"\\]+)"')


def build_id(release: Path) -> Optional[str]:
    """The OS build named in the image's identity file (/usr/lib/mun/release), or None."""
    try:
        text = release.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return None
    for line in text.splitlines():
        found = _BUILD_LINE.fullmatch(line.strip())
        if found:
            return found.group(1)
    return None


def tree_size(path: Path) -> int:
    """Bytes the tree under `path` takes on disk, links not followed; 0 when absent."""
    total = 0
    for top, dirs, files in os.walk(path, followlinks=False):
        for name in dirs + files:
            try:
                total += os.lstat(os.path.join(top, name)).st_blocks * 512
            except OSError:
                pass
    return total


def volume_ready(root: Path) -> bool:
    """Whether the caches' own file system is mounted at `root`: the only place a cache is granted."""
    return os.path.ismount(root)


def pressed(root: Path) -> bool:
    """Whether the volume is fuller than a launch should find it, in blocks or
    in files: what the file system itself says, no cache is read for it."""
    st = os.statvfs(root)
    return ((st.f_blocks - st.f_bfree) * BUDGET_DEN > st.f_blocks * BUDGET_NUM
            or (st.f_files - st.f_ffree) * BUDGET_DEN > st.f_files * BUDGET_NUM)


def _fresh(entry: Path, build: str, uid: int, gid: int) -> Path:
    """An empty cache for one game: entry recreated, its build written, data/ for the game."""
    if entry.is_symlink() or entry.is_file():
        entry.unlink()
    elif entry.exists():
        shutil.rmtree(entry)
    entry.mkdir(mode=0o700)
    (entry / "build").write_text(build + "\n", encoding="utf-8")
    data = entry / "data"
    data.mkdir(mode=0o700)
    os.chown(data, uid, gid)
    return data


def _make_room(root: Path, keep: str, log: Callable[[str], None]) -> None:
    """While the volume is pressed, remove the least recently launched game's cache; `keep` stays."""
    if not pressed(root):
        return
    others = [entry for entry in root.iterdir()
              if entry.name != keep and _KEY.fullmatch(entry.name) and entry.is_dir() and not entry.is_symlink()]
    for entry in sorted(others, key=lambda other: other.stat().st_mtime):
        shutil.rmtree(entry)
        log(f"game cache: {entry.name} removed, least recently launched")
        if not pressed(root):
            return


def prepare(root: Path, key: Optional[str], build: Optional[str], uid: int, gid: int,
            per_game: int = PER_GAME,
            log: Callable[[str], None] = lambda message: None) -> Optional[Path]:
    """The data directory to bind into a session for the game `key`, or None (no cache this time)."""
    if key is None or build is None:
        return None
    if not volume_ready(root):
        # Never on the console's own storage: there nothing would bound a game's writes.
        log(f"game cache: no cache volume at {root}; this session has none")
        return None
    try:
        os.chmod(root, 0o700)
        entry = root / key
        data = entry / "data"
        try:
            kept = (entry / "build").read_text(encoding="utf-8").strip()
        except (OSError, UnicodeError):
            kept = None
        if kept != build or data.is_symlink() or not data.is_dir():
            if kept is not None and kept != build:
                log(f"game cache: {key} made under another OS build, dropped")
            data = _fresh(entry, build, uid, gid)
        elif tree_size(data) > per_game:
            log(f"game cache: {key} over {per_game // MIB} MiB, emptied")
            data = _fresh(entry, build, uid, gid)
        os.utime(entry)                     # the last launch, for _make_room()
        _make_room(root, key, log)
        return data
    except (OSError, RecursionError) as exc:       # a game may leave a tree deeper than rmtree can descend into
        log(f"game cache: {key}: {exc}; this session has none")
        return None


class Preparer:
    """prepare() away from the launcher's loop, one cache at a time: a request
    waits for the one before it, so no two of them touch the volume at once
    even when the launcher has stopped waiting for the first."""

    def __init__(self, prepare_one: Callable[[str], Optional[Path]]):
        self._prepare_one = prepare_one
        self._turn = threading.Lock()

    def ask(self, key: str, done: Callable[[Optional[Path]], None]) -> None:
        """`done` is called once, from the request's own thread, with the data directory or None."""
        threading.Thread(target=self._run, args=(key, done), name="game-cache", daemon=True).start()

    def _run(self, key: str, done: Callable[[Optional[Path]], None]) -> None:
        found = None
        try:
            with self._turn:
                found = self._prepare_one(key)
        finally:
            done(found)


# --- the volume (mun-cache-volume.service before its mount, mun-cache-hold.service after) ---

def volume_size(fs_bytes: int, total: int = TOTAL) -> int:
    """The volume's size on a file system of `fs_bytes`: TOTAL or a quarter of it, in whole MiB."""
    return min(total, fs_bytes // VOLUME_SHARE) // MIB * MIB


Run = Callable[[List[str]], "subprocess.CompletedProcess[str]"]


def _run(cmd: List[str]) -> "subprocess.CompletedProcess[str]":
    return subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=300)


def ensure_volume(image: Path = VOLUME_IMAGE, mount: Path = VOLUME_MOUNT, total: int = TOTAL,
                  reserve: int = RESERVE, minimum: int = VOLUME_MIN, run: Run = _run,
                  log: Callable[[str], None] = print) -> bool:
    """Leave `image` an ext4 file system of its planned size with every block allocated, or no image at all.

    A sound image of the right size is kept with what it holds, and the blocks
    it lacks are allocated in place. Any other one (damaged, of another size, a
    link) is replaced by an empty one: a cache is regenerable. Neither takes
    blocks that would leave less than `reserve` free: the image then goes, and
    what it held is free for the console. One with every block is kept however
    little is free, since it takes none. An image already mounted is in use and
    left alone. True when a usable image is there for the mount."""
    if os.path.ismount(mount):
        return True
    part = image.with_name(image.name + ".part")
    _remove(part)           # one that a power cut left half made: its blocks count as free again
    st = os.statvfs(image.parent)
    size = volume_size(st.f_blocks * st.f_frsize, total)
    free = st.f_bavail * st.f_frsize
    held = image.stat().st_blocks * 512 if image.is_file() and not image.is_symlink() else 0
    if size < minimum:
        log(f"cache volume: the file system is too small for one ({size // MIB} MiB); games run without caches")
        _remove(image)
        return False
    kept = _sound(image, size, run, log)
    if not kept:
        _remove(image)
    lacking = size - held
    if (lacking > 0 or not kept) and free - lacking < reserve:
        log(f"cache volume: {(free + held) // MIB} MiB free without it, and its {size // MIB} MiB would leave less "
            f"than {reserve // MIB} MiB; games run without caches")
        _remove(image)
        return False
    try:
        if not kept:
            return _make(part, image, size, run, log)
        _reallocate(image, size)
    except OSError as exc:
        log(f"cache volume: {exc}; games run without caches")
        _remove(image)
        return False
    if lacking > 0:
        log(f"cache volume: {lacking // MIB} MiB of {image} had no block of their own; allocated again")
    return True


def _sound(image: Path, size: int, run: Run, log: Callable[[str], None]) -> bool:
    """Whether `image` is a file system of `size` bytes that can be kept; says why one that is there is not."""
    if image.is_symlink() or (image.exists() and not image.is_file()):
        log(f"cache volume: {image} is not a plain file; replaced")
        return False
    if not image.exists():
        return False
    if image.stat().st_size != size:
        log(f"cache volume: {image.stat().st_size // MIB} MiB where {size // MIB} MiB is planned; made again")
        return False
    check = run(["e2fsck", "-p", str(image)])
    # e2fsck: 0 clean, 1 errors corrected, 2 corrected with a reboot asked for (meant for a mounted root).
    if check.returncode not in (0, 1, 2):
        log(f"cache volume: e2fsck exit {check.returncode}; made again empty")
        return False
    return True


def _make(part: Path, image: Path, size: int, run: Run, log: Callable[[str], None]) -> bool:
    """An empty file system of `size` bytes, made at `part` and at `image` only once it is whole."""
    try:
        os.close(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
        _reallocate(part, size)
        # nodiscard: by default it first discards the whole image, which gives back every block just allocated.
        made = run(["mkfs.ext4", "-q", "-F", "-m", "0", "-E", "nodiscard", "-L", "mun-cache", str(part)])
        if made.returncode != 0:
            log(f"cache volume: mkfs.ext4 failed: {(made.stderr or made.stdout).strip()}")
            return False
        os.replace(part, image)
    finally:
        _remove(part)
    log(f"cache volume: {image} made, {size // MIB} MiB")
    return True


def _reallocate(image: Path, size: int) -> None:
    """Allocate the blocks that `image` lacks up to `size`; what it holds stays."""
    fd = os.open(image, os.O_RDWR | os.O_NOFOLLOW)
    try:
        _allocate(fd, size)
    finally:
        os.close(fd)


def _allocate(fd: int, size: int) -> None:
    """Every block of the image now, so that a full volume can never become a full system later.
    The console's Linux has posix_fallocate; a host without it (macOS, where the tests also run)
    writes back what is there instead, zeros in a hole, which allocates the same blocks."""
    if hasattr(os, "posix_fallocate"):
        os.posix_fallocate(fd, 0, size)
        return
    done = 0
    while done < size:
        chunk = min(MIB, size - done)
        done += os.pwrite(fd, os.pread(fd, chunk, done).ljust(chunk, b"\0"), done)


def _remove(path: Path) -> None:
    try:
        path.unlink()
    except FileNotFoundError:
        pass


def hold_volume(image: Path = VOLUME_IMAGE, mount: Path = VOLUME_MOUNT, devices: Path = BLOCK_DEVICES,
                log: Callable[[str], None] = print) -> bool:
    """Have the loop device mounted at `mount` take no discard, so that no trim gives back the image's blocks.

    The setting is the device's, and a mount takes any free one: it is made at
    every mount. The device is known by the file behind it, never by its number:
    one with something else behind is left alone.
    True once the device says that it takes none."""
    try:
        number = os.stat(mount).st_dev
        device = devices / f"{os.major(number)}:{os.minor(number)}"
        behind = (device / "loop" / "backing_file").read_text(encoding="utf-8").rstrip("\n")
        if behind != str(image):
            log(f"cache volume: what is mounted at {mount} is kept in {behind}, not in {image}; left as it is")
            return False
        discard = device / "queue" / "discard_max_bytes"
        discard.write_text("0", encoding="ascii")
        if discard.read_text(encoding="ascii").strip() != "0":
            log(f"cache volume: {discard} did not take 0; a trim can give the volume's blocks back")
            return False
    except (OSError, UnicodeError) as exc:
        log(f"cache volume: {exc}; a trim can give the volume's blocks back")
        return False
    return True


if __name__ == "__main__":
    if sys.argv[1:] == ["volume"]:
        # A missing volume is not a failure of the console: the unit succeeds, and the
        # mount, which needs the image, is simply not there.
        ensure_volume()
    elif sys.argv[1:] == ["hold"]:
        sys.exit(0 if hold_volume() else 1)
    else:
        sys.exit("usage: game_cache.py volume | hold")

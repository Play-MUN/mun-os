"""Disposable graphics snapshots. Runs unprivileged while the game is stopped.

The parent controls the key, the isolated store, the driver and the outcome.
One writer per store. A damaged or incompatible entry is a cold start.
"""

import argparse
import hashlib
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import struct
import tempfile
from typing import BinaryIO, Optional, Protocol

MAX_BLOB = 64 << 20
SLOTS = 4
MAX_ENTRIES = 16384
MAX_FILES = 8192
MAX_NAME = 640
RESERVE = 128 << 20
MAGIC = b"MUN-GPU-1\n"
ENTRY = struct.Struct(">HI")


class Sink(Protocol):
    def write(self, chunk: bytes, /) -> int: ...
    def tell(self) -> int: ...


class Digest(Protocol):
    def update(self, data: bytes, /) -> None: ...


def require(ok: object, why: str) -> None:
    if not ok:
        raise ValueError(why)


def key_for(identity: bytes) -> bytes:
    """The identity is produced by the trusted session, never the package."""
    lines = identity.splitlines()
    require(len(lines) == 6 and lines[0] == b"lab-vulkan-mobile-v1", "identity")
    for pin in lines[1:4]:
        require(re.fullmatch(rb"[0-9a-f]{64}", pin), "package, engine or driver")
    require(re.fullmatch(rb"device=[ -~]{1,220} driver=[0-9]+", lines[4]), "device")
    require(
        re.fullmatch(rb"cache_uuid=[0-9a-f]{32}", lines[5]) and lines[5] != b"cache_uuid=" + b"0" * 32,
        "pipeline UUID",
    )
    return hashlib.sha256(b"\n".join(lines)).digest()


def category(name: str) -> Optional[str]:
    p = PurePosixPath(name)
    parts = p.parts
    require(
        not p.is_absolute()
        and ".." not in parts
        and str(p) == name
        and "\\" not in name
        and name.isprintable(),
        "unsafe path",
    )
    if parts[:2] == ("mesa", "mesa_shader_cache_db"):
        if len(parts) == 3 and parts[2] == "index":
            return "mesa"
        if (
            len(parts) == 4
            and re.fullmatch(r"part\d+", parts[2])
            and parts[3] in ("mesa_cache.db", "mesa_cache.idx")
        ):
            return "mesa"
    if parts[:2] == ("mesa", "mesa_shader_cache"):
        if len(parts) == 3 and parts[2] == "index":
            return "mesa"
        if len(parts) == 4 and re.fullmatch(r"[0-9a-f]{2}/[0-9a-f]{38}", "/".join(parts[2:])):
            return "mesa"
    if parts[:3] == ("data", "godot", "app_userdata"):
        if len(parts) == 8 and parts[4] == "shader_cache" and parts[7].endswith(".vulkan.cache"):
            return "shaders"
        if (
            len(parts) == 6
            and parts[4] == "vulkan"
            and re.fullmatch(r"pipelines\.[a-zA-Z0-9_.-]+\.cache", parts[5])
        ):
            return "pipelines"
    return None


def inventory(home: Path) -> list[str]:
    """Bound the walk as well as the bytes. Do not follow links or scan saves."""
    budget = MAX_ENTRIES
    todo = [home]
    found: list[str] = []
    while todo:
        directory = todo.pop()
        with os.scandir(directory) as entries:
            for entry in entries:
                budget -= 1
                require(budget >= 0, "inventory limit")
                path = Path(entry.path)
                rel = path.relative_to(home)
                parts = rel.parts
                if parts[0] not in ("mesa", "data"):
                    continue
                if parts[0] == "data" and parts[:3] != ("data", "godot", "app_userdata")[: len(parts)]:
                    continue
                if parts[0] == "data" and len(parts) >= 5 and parts[4] not in ("vulkan", "shader_cache"):
                    continue
                require(not entry.is_symlink(), "linked entry")
                if entry.is_dir(follow_symlinks=False):
                    require(len(parts) < 9, "tree depth")
                    todo.append(path)
                elif category(str(rel)):
                    require(len(found) < MAX_FILES, "file limit")
                    found.append(str(rel))
    return sorted(found)


def regular(path: Path) -> BinaryIO:
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    f = os.fdopen(fd, "rb")
    try:
        info = os.fstat(fd)
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, "not a private regular file")
        return f
    except BaseException:
        f.close()
        raise


def copy_exact(src: BinaryIO, dst: Sink, count: int, digest: Digest) -> None:
    while count:
        chunk = src.read(min(count, 128 << 10))
        require(chunk, "short read")
        require(dst.write(chunk) == len(chunk), "short write")
        digest.update(chunk)
        count -= len(chunk)


def pack(home: Path, stream: Sink, key: bytes) -> int:
    require(stat.S_ISDIR(home.lstat().st_mode), "home")
    names = inventory(home)
    require(names, "nothing to cache")
    digest = hashlib.sha256()

    def put(chunk: bytes) -> None:
        require(stream.write(chunk) == len(chunk), "short write")
        digest.update(chunk)

    put(MAGIC + key)
    for name in names:
        path = name.encode()
        require(len(path) <= MAX_NAME, "name")
        with regular(home / name) as f:
            size = os.fstat(f.fileno()).st_size
            require(
                stream.tell() + len(path) + size + ENTRY.size + 32 <= MAX_BLOB,
                "size limit",
            )
            put(ENTRY.pack(len(path), size) + path)
            copy_exact(f, stream, size, digest)
            require(not f.read(1), "changed cache file")
    require(stream.write(digest.digest()) == 32, "short trailer")
    return len(names)


def unpack(stream: BinaryIO, root: Path, key: bytes) -> dict[str, int]:
    size = os.fstat(stream.fileno()).st_size
    require(size <= MAX_BLOB, "size limit")
    header = stream.read(len(MAGIC) + 32)
    require(header == MAGIC + key, "wrong cache")
    digest = hashlib.sha256(header)
    counts = {"shaders": 0, "pipelines": 0, "mesa": 0}
    while stream.tell() < size - 32:
        record = stream.read(ENTRY.size)
        require(len(record) == ENTRY.size and sum(counts.values()) < MAX_FILES, "record")
        length, payload = ENTRY.unpack(record)
        require(
            0 < length <= MAX_NAME and stream.tell() + length + payload <= size - 32,
            "record length",
        )
        raw = stream.read(length)
        digest.update(record + raw)
        name = raw.decode()
        group = category(name)
        if group is None:
            raise ValueError("unrecognized cache")
        out = root / name
        out.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with out.open("xb") as f:
            copy_exact(stream, f, payload, digest)
        counts[group] += 1
    require(sum(counts.values()) and stream.read(33) == digest.digest(), "incomplete cache")
    return counts


def load(store: Path, home: Path, key: bytes) -> dict[str, int]:
    """The caller always supplies a fresh, separate game home."""
    target = home / "graphics"
    require(
        not os.path.lexists(target) and stat.S_ISDIR(home.lstat().st_mode),
        "fresh home required",
    )
    blob = store / (key.hex() + ".bin")
    with regular(blob) as stream:
        require(
            shutil.disk_usage(home).free >= os.fstat(stream.fileno()).st_size + RESERVE,
            "low staging space",
        )
        with tempfile.TemporaryDirectory(dir=home) as temp:
            fresh = Path(temp) / "graphics"
            fresh.mkdir(mode=0o700)
            counts = unpack(stream, fresh, key)
            fresh.rename(target)
    return counts


class PackedComparison:
    """Compare the normal serialization against an old snapshot with bounded reads."""

    class Different(Exception):
        pass

    def __init__(self, source: BinaryIO) -> None:
        self.source = source

    def tell(self) -> int:
        return self.source.tell()

    def write(self, chunk: bytes) -> int:
        if self.source.read(len(chunk)) != chunk:
            raise self.Different
        return len(chunk)


def same_snapshot(path: Path, graphics: Path, key: bytes) -> Optional[int]:
    """Compare all bytes including the digest. A corrupt entry must be replaceable."""
    with regular(path) as old:
        try:
            count = pack(graphics, PackedComparison(old), key)
        except PackedComparison.Different:
            return None
        return None if old.read(1) else count


def save(store: Path, home: Path, key: bytes) -> int:
    """Keep a previous snapshot readable until its replacement is fully written."""
    dest = store / (key.hex() + ".bin")
    tmp = store / ".pending"
    entries: list[Path] = []
    for path in store.iterdir():
        if re.fullmatch(r"[0-9a-f]{64}\.bin", path.name):
            require(
                stat.S_ISREG(path.lstat().st_mode) and len(entries) < SLOTS,
                "invalid cache store",
            )
            entries.append(path)
    require(shutil.disk_usage(store).free >= MAX_BLOB + RESERVE, "cache storage low")
    if dest in entries:
        unchanged = same_snapshot(dest, home / "graphics", key)
        if unchanged is not None:
            # Refresh eviction order only when a different entry was used later.
            if any(p.lstat().st_mtime_ns > dest.lstat().st_mtime_ns for p in entries):
                os.utime(dest, follow_symlinks=False)
            return unchanged

    try:
        # Under the exclusive store lock a leftover pending file can only
        # belong to an interrupted write. No reader ever uses this file.
        tmp.unlink(missing_ok=True)
        with tmp.open("xb") as f:
            count = pack(home / "graphics", f, key)
            f.flush()
            os.fsync(f.fileno())
        if dest not in entries and len(entries) >= SLOTS:
            oldest = min(entries, key=lambda p: p.lstat().st_mtime_ns)
            oldest.unlink()
        tmp.replace(dest)
        return count
    finally:
        tmp.unlink(missing_ok=True)


def arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("action", choices=("load", "save"))
    parser.add_argument("home", type=Path, help="absolute path of the stopped session's private home")
    parser.add_argument("identity", type=Path, help="identity file written by the supervisor")
    parser.add_argument(
        "--store",
        required=True,
        type=Path,
        help="private directory outside the game home",
    )
    parser.add_argument("--exit-code", type=int, help="required for save, from the game supervisor")
    parser.add_argument("--gpu-ok", action="store_true", help="supervisor verified a fault-free exit")
    args = parser.parse_args()
    if os.name != "posix" or not os.geteuid():
        parser.error("run the worker as an unprivileged POSIX user")
    if args.action == "save":
        require(args.exit_code == 0 and args.gpu_ok, "unconfirmed exit")
    else:
        require(args.exit_code is None and not args.gpu_ok, "unexpected result for load")
    return args


def directories(parent: Path, home: Path) -> tuple[Path, Path]:
    """Check paths before use. The supervisor isolates the store while the game runs."""
    for path in (parent, home):
        info = path.lstat()
        require(
            path.is_absolute()
            and stat.S_ISDIR(info.st_mode)
            and info.st_uid == os.geteuid()
            and not info.st_mode & 0o077,
            "private directory required",
        )
    parent, home = parent.resolve(), home.resolve()
    require(
        parent != home and parent not in home.parents and home not in parent.parents,
        "overlapping paths",
    )
    return parent / "vulkan-v1", home


def main() -> None:
    args = arguments()
    import fcntl

    os.umask(0o077)
    store, home = directories(args.store, args.home)
    with regular(args.identity) as f:
        identity = f.read(1025)
    require(len(identity) < 1025, "identity size")
    key = key_for(identity)
    # Lock the private store itself. Using an inherited working directory
    # here could otherwise evict unrelated files with digest-like names.
    store.mkdir(mode=0o700, exist_ok=True)
    fd = os.open(store, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        meta = os.fstat(fd)
        require(
            meta.st_uid == os.geteuid() and not meta.st_mode & 0o077,
            "private store required",
        )
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args.action == "save":
            print("GRAPHICS save", key.hex()[:12], save(store, home, key))
        else:
            print("GRAPHICS load", key.hex()[:12], load(store, home, key))
    finally:
        os.close(fd)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError) as exc:
        print("GRAPHICS skipped", type(exc).__name__)
        raise SystemExit(2)

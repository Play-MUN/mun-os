"""A card's edition: one name for one game content, wherever it is kept.

The same image is a game on a physical medium and a package file in a
console's library (docs/library.md). Its bytes as a whole do not name the
game: a medium that carries saves differs from the image it was made from,
and a file system's free space is nobody's content. The edition is a digest
of what the game is and nothing else:

    mun-edition/1
    manifest <sha256 of the manifest's bytes>
    d <path>                                   a directory under content.root
    f <path> <x|-> <size> <sha256>             a file; x when it is executable
    l <path> <sha256 of the link's target>     a symbolic link, never followed
    o <path>                                   anything else

with <path> written as its length in bytes, a colon and the path,
    entry <sha256>                             the executable, when outside content.root
    cover <sha256>                             the cover, when outside content.root

one line each, the entries sorted by path as bytes, `content.root` itself
first. The manifest may name its executable and its cover anywhere on the
card (docs/game-cards.md); wherever they are, they are the game, so each is
taken by the path the manifest gives when the walk of `content.root` has not
met it. The save directory, `lost+found` and whatever else the medium holds
outside the content are not part of it, so a card with progress has the
edition of the image it was written from.

It identifies bytes. It says nothing about who made them: two packages with
the same edition are the same content, and that is all it establishes.
"""

import hashlib
import os
import re
import stat
import subprocess
from pathlib import Path
from typing import Callable, Generator, Iterator, Optional, Tuple

from .errors import CardError

FORMAT = "mun-edition/1"
# A card is untrusted input. The walk is bounded in entries, in directory levels below content.root (the root is
# level 0: a directory at level 64 may hold files, a directory at level 65 is refused, even empty) and in the bytes
# of the paths it keeps to sort them (65,536 paths of 256 bytes each); its bytes are bounded by the medium. Every
# reader of a card holds it to the same bounds (of_mount, of_image, check_tree), so what one refuses, all refuse.
MAX_ENTRIES = 65536
MAX_DEPTH = 64
MAX_PATH_BYTES = 16 * 1024 * 1024
CHUNK = 256 * 1024

Entry = Tuple[str, str, bool, int, Callable[[], Iterator[bytes]], Optional[bytes]]


def _unreadable(detail: str) -> CardError:
    return CardError("source_unreadable", "No se pudo leer la tarjeta", detail)


def _too_large(message: str, detail: str) -> CardError:
    return CardError("edition_too_large", message, detail)


def _too_deep(path: str) -> CardError:
    return _too_large(f"El contenido tiene más de {MAX_DEPTH} niveles de carpetas", path[:240])


def _bounded(entries: Iterator[tuple], check: Callable[[], None]) -> Iterator[tuple]:
    """`entries` held to MAX_ENTRIES and MAX_PATH_BYTES (their paths' bytes together), `check` called before each.
    The walks hold MAX_DEPTH themselves, where a directory is met."""
    total = 0
    for count, entry in enumerate(entries):
        if count >= MAX_ENTRIES:
            raise _too_large("El contenido tiene demasiadas entradas", f"más de {MAX_ENTRIES}")
        check()
        total += len(entry[0].encode("utf-8", "surrogateescape"))
        if total > MAX_PATH_BYTES:
            raise _too_large("Las rutas del contenido son demasiado largas en conjunto", f"más de {MAX_PATH_BYTES} bytes")
        yield entry


def _digest(chunks: Iterator[bytes], check: Callable[[], None]) -> str:
    digest = hashlib.sha256()
    for chunk in chunks:
        check()
        digest.update(chunk)
    return digest.hexdigest()


def _outside(root: str, path: Optional[str]) -> bool:
    return bool(path and not (path == root or path.startswith(root + "/")))


def _compose(manifest: bytes, root: str, named: "list[tuple[str, Optional[str]]]", entries: Iterator[tuple],
             read: Callable[[str], Iterator[bytes]], check: Callable[[], None]) -> str:
    """`entries`: (path, kind, executable, size, chunks, link target) for
    everything under `root`, `root` itself included, in any order."""
    # Each entry is kept as its path's bytes and what its line holds before and after the path, the line put
    # together only when it is hashed: the path is kept once, not twice.
    lines = []      # (the path's bytes, the line's head, the line's tail)
    for path, kind, executable, size, chunks, target in _bounded(entries, check):
        raw = path.encode("utf-8", "surrogateescape")
        if kind == "dir":
            head, tail = b"d ", b""
        elif kind == "file":
            head, tail = b"f ", (b" x " if executable else b" - ") + str(size).encode() \
                + b" " + _digest(chunks(), check).encode()
        elif kind == "symlink":
            head, tail = b"l ", b" " + hashlib.sha256(target or b"").hexdigest().encode()
        else:
            head, tail = b"o ", b""
        lines.append((raw, head, tail))
    # Sorted on the whole path, as bytes: the order in which a reader meets
    # the entries (a directory's own order, a sorted listing) never shows.
    # Sorting on a part of it, up to a first space, left names that differ
    # only after a space in the reader's order.
    lines.sort(key=lambda entry: entry[0])
    if any(a[0] == b[0] for a, b in zip(lines, lines[1:])):
        raise CardError("source_unreadable", "No se pudo leer la tarjeta", "una ruta aparece dos veces")
    out = hashlib.sha256()
    out.update(FORMAT.encode() + b"\n")
    out.update(b"manifest " + hashlib.sha256(manifest).hexdigest().encode() + b"\n")
    for raw, head, tail in lines:
        # The path with its length before it: a name may hold spaces and
        # line ends, and no name can then be read as another line's fields.
        out.update(head + str(len(raw)).encode() + b":" + raw + tail + b"\n")
    # What the manifest names outside the content: `named` is ("entry", path)
    # then ("cover", path), in that order.
    for label, path in named:
        if path is not None and _outside(root, path):
            out.update(label.encode() + b" " + _digest(read(path), check).encode() + b"\n")
    return out.hexdigest()


# ------------------------------------------------------------- a mounted card

def _open_beneath(root_fd: int, relative: str, flags: int) -> int:
    """Open `relative` under `root_fd`, one component at a time, following
    no link on the way."""
    fd = os.dup(root_fd)
    try:
        parts = [part for part in relative.split("/") if part]
        for index, part in enumerate(parts):
            last = index == len(parts) - 1
            step = os.open(part, (flags if last else os.O_RDONLY | os.O_DIRECTORY) | os.O_NOFOLLOW | os.O_CLOEXEC,
                           dir_fd=fd)
            os.close(fd)
            fd = step
        return fd
    except OSError:
        os.close(fd)
        raise


def _file_chunks(dir_fd: int, name: str) -> Iterator[bytes]:
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=dir_fd)
    try:
        while True:
            chunk = os.read(fd, CHUNK)
            if not chunk:
                return
            yield chunk
    finally:
        os.close(fd)


def _walk_mount(top: int, root: str, named: Optional[str] = None) -> Generator[tuple, None, None]:
    """The entries under `root` beneath the directory `top`, `root` itself first, for _compose; their paths begin
    with `named` instead when it is given (a tree about to be copied in as `named`).

    Depth first, holding open only the directories on the way down from `root`: each is opened from its parent,
    following no link, listed once and closed when its last child is done. That is one opening per directory and
    at most MAX_DEPTH + 1 directories open, whatever the shape of the tree: a walk that reopened each directory
    from the top cost the square of its depth, and one that held every directory it had found open ran out of
    descriptors on a wide tree. A listing stops at MAX_ENTRIES names, before a directory of more is kept whole.
    A file is read while its directory is open: _compose reads it as it is met.
    """
    listed = 0

    def listing(fd: int) -> list:
        nonlocal listed
        names = []
        with os.scandir(fd) as found:
            for item in found:
                listed += 1
                if listed >= MAX_ENTRIES:
                    raise _too_large("El contenido tiene demasiadas entradas", f"más de {MAX_ENTRIES}")
                names.append(item.name)
        names.sort(reverse=True)    # taken from the end: in order
        return names

    name = root if named is None else named
    yield (name, "dir", False, 0, None, None)
    path_of: "list[tuple[int, str, list]]" = []     # the open directories, `root` first: (fd, path, names left)
    try:
        fd = _open_beneath(top, root, os.O_RDONLY | os.O_DIRECTORY)
        path_of.append((fd, name, []))
        path_of[-1] = (fd, name, listing(fd))
        while path_of:
            fd, base, names = path_of[-1]
            if not names:
                path_of.pop()
                os.close(fd)
                continue
            name = names.pop()
            info = os.lstat(name, dir_fd=fd)
            path = f"{base}/{name}"
            if stat.S_ISDIR(info.st_mode):
                # Its level is the number of directories open above it, `root` being level 0.
                if len(path_of) > MAX_DEPTH:
                    raise _too_deep(path)
                yield (path, "dir", False, 0, None, None)
                child = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=fd)
                path_of.append((child, path, []))
                path_of[-1] = (child, path, listing(child))
            elif stat.S_ISREG(info.st_mode):
                yield (path, "file", bool(info.st_mode & 0o111), info.st_size,
                       lambda fd=fd, name=name: _file_chunks(fd, name), None)
            elif stat.S_ISLNK(info.st_mode):
                yield (path, "symlink", False, 0, None, os.fsencode(os.readlink(name, dir_fd=fd)))
            else:
                yield (path, "other", False, 0, None, None)
    finally:
        for fd, _, _ in path_of:
            os.close(fd)


def of_mount(mount: Path, manifest_name: str, root: str, entry: Optional[str], cover: Optional[str],
             check: Callable[[], None] = lambda: None) -> str:
    """The edition of a card mounted at `mount`. `root`, `entry` and `cover`
    are the validated manifest's `content.root`, `content.entry` and
    `content.cover`; `check` raises to stop the walk (a card that left)."""
    try:
        top = os.open(mount, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    except OSError as exc:
        raise _unreadable(str(exc))
    entries: Optional[Generator[tuple, None, None]] = None
    try:
        with os.fdopen(_open_beneath(top, manifest_name, os.O_RDONLY), "rb") as handle:
            manifest = handle.read()

        def read_named(path: str) -> Iterator[bytes]:
            directory, _, name = path.rpartition("/")
            fd = _open_beneath(top, directory, os.O_RDONLY | os.O_DIRECTORY) if directory else os.dup(top)
            try:
                yield from _file_chunks(fd, name)
            finally:
                os.close(fd)

        entries = _walk_mount(top, root)
        return _compose(manifest, root, [("entry", entry), ("cover", cover)], entries, read_named, check)
    except OSError as exc:
        raise _unreadable(str(exc))
    finally:
        if entries is not None:
            entries.close()   # a walk stopped early (a card that left, a bound passed) closes its directories
        os.close(top)


def check_tree(mount: Path, root: str, check: Callable[[], None] = lambda: None, named: Optional[str] = None) -> None:
    """Hold the content under `root` of a mounted card, or of a tree about to become one, to the bounds every
    edition is read within (MAX_ENTRIES, MAX_DEPTH, MAX_PATH_BYTES), without reading its files: edition_too_large
    when an edition of it would be refused. For a card that plays before its edition is read (a whole medium),
    and for the tool, before it copies a tree in (as `named`) and before it makes an image the console would
    refuse."""
    try:
        top = os.open(mount, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    except OSError as exc:
        raise _unreadable(str(exc))
    entries = _walk_mount(top, root, named)
    try:
        for _ in _bounded(entries, check):
            pass
    except OSError as exc:
        raise _unreadable(str(exc))
    finally:
        entries.close()
        os.close(top)


# ---------------------------------------------------------- an unmounted image

# A line of `debugfs ls -l`: inode, mode, (type), uid, gid, size, date, time, then one space and the name.
# debugfs prints a name's printable ASCII as it is and every other byte, the backslash among them, as \xNN
# (debugfs/ls.c, print_filename), so a listing is ASCII and a name, spaces at its ends included, reads back byte
# for byte (_listed_name).
_LS = re.compile(r"^\s*(\d+)\s+(\d+)\s+\((\d+)\)\s+(\d+)\s+(\d+)\s+(\d+)\s+\S+\s+\S+ (.*)$")
_ESCAPED = re.compile(r"\\x([0-9a-fA-F]{2})")
# debugfs's own line on stderr, at every run; anything else there is what went wrong (with status 0 for a path it
# does not find).
_BANNER = re.compile(r"^debugfs \d+\.\d+")
_FAST_LINK = b'Fast link dest: "'


def _listed_name(text: str) -> Optional[bytes]:
    """A name as debugfs's listing prints it, back to its bytes; None for text debugfs would not have printed
    (a byte outside printable ASCII, a backslash that begins no \\xNN)."""
    parts = _ESCAPED.split(text)
    out = bytearray()
    for index, part in enumerate(parts):
        if index % 2:
            out.append(int(part, 16))
        elif "\\" in part or not all(32 <= ord(c) < 127 for c in part):
            return None
        else:
            out += part.encode("ascii")
    return bytes(out)


def of_image(image: Path, debugfs: str, manifest_name: str, root: str, entry: Optional[str],
             cover: Optional[str]) -> str:
    """The edition of an image file, read without mounting it (the host tool): of_mount's for the same image.

    Below `root`, every entry is reached by its inode (debugfs's <N>), so no name is ever written into a request,
    and names are read from the listing byte for byte. What debugfs says is taken whole or not at all: a listing
    line that is not an entry, a listing without its "." and "..", a name it would not have printed, a file of
    another size than listed or a link whose target is not as long as the link is an incomplete read, and is
    refused (source_unreadable), never turned into the edition of what was read. `root`, the manifest and the
    entry and cover named outside `root` are paths the validator has already held to plain names."""
    def run(request: str) -> subprocess.CompletedProcess:
        result = subprocess.run([debugfs, "-R", request, str(image)], capture_output=True, check=False)  # nosec B603
        said = [line for line in result.stderr.decode("utf-8", "replace").splitlines()
                if line.strip() and not _BANNER.match(line)]
        if result.returncode != 0 or said:
            raise _unreadable("; ".join(said) or f"debugfs: {result.returncode}")
        return result

    def cat(where: str, size: Optional[int], what: str) -> bytes:
        data = run(f"cat {where}").stdout
        if size is not None and len(data) != size:
            raise _unreadable(f"{what}: {len(data)} de {size} bytes")
        return data

    def named(path: str) -> Iterator[bytes]:
        yield cat(f'"/{path}"', None, path)

    def listing(where: str, base: str) -> "list[tuple[int, int, int, bytes]]":
        try:
            text = run(f"ls -l {where}").stdout.decode("ascii")
        except UnicodeDecodeError:
            raise _unreadable(f"{base}: el listado de debugfs no es el que escribe")
        rows, dots = [], set()
        for line in text.split("\n"):
            if not line:
                continue
            match = _LS.match(line)
            name = _listed_name(match.group(7)) if match else None
            if match is None or name is None:
                raise _unreadable(f"{base}: una línea del listado no es una entrada: {line[:80]!r}")
            if name in (b".", b".."):
                dots.add(name)
                continue
            rows.append((int(match.group(1)), int(match.group(2), 8), int(match.group(6)), name))
        if dots != {b".", b".."}:
            raise _unreadable(f"{base}: el listado está incompleto")
        return rows

    def link_target(inode: int, size: int, path: str) -> bytes:
        text = run(f"stat <{inode}>").stdout
        at = text.find(_FAST_LINK)
        if at < 0:
            return cat(f"<{inode}>", size, path)     # a target too long for the inode is kept in a block
        start = at + len(_FAST_LINK)
        # The target is printed as it is, quotes and line ends included: it is cut by the link's own length.
        if text[start + size:start + size + 1] != b'"':
            raise _unreadable(f"{path}: no se pudo leer el destino del enlace")
        return text[start:start + size]

    def walk() -> Iterator[tuple]:
        yield (root, "dir", False, 0, None, None)
        pending = [(f'"/{root}"', root, 0)]     # (debugfs's way to the directory, its path, its level)
        while pending:
            where, base, level = pending.pop()
            for inode, mode, size, name in listing(where, base):
                path = f"{base}/{name.decode('utf-8', 'surrogateescape')}"
                kind = mode & 0o170000
                if kind == 0o040000:
                    if level >= MAX_DEPTH:
                        raise _too_deep(path)
                    pending.append((f"<{inode}>", path, level + 1))
                    yield (path, "dir", False, 0, None, None)
                elif kind == 0o100000:
                    yield (path, "file", bool(mode & 0o111), size,
                           lambda inode=inode, size=size, path=path: iter((cat(f"<{inode}>", size, path),)), None)
                elif kind == 0o120000:
                    yield (path, "symlink", False, 0, None, link_target(inode, size, path))
                else:
                    yield (path, "other", False, 0, None, None)

    manifest = cat(f'"/{manifest_name}"', None, manifest_name)
    return _compose(manifest, root, [("entry", entry), ("cover", cover)], walk(), named, lambda: None)

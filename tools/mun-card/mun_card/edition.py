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
# A card is untrusted input: the walk is bounded in entries; its bytes are
# bounded by the medium.
MAX_ENTRIES = 65536
CHUNK = 256 * 1024

Entry = Tuple[str, str, bool, int, Callable[[], Iterator[bytes]], Optional[bytes]]


def _unreadable(detail: str) -> CardError:
    return CardError("source_unreadable", "No se pudo leer la tarjeta", detail)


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
    lines = []      # (the path's bytes, its line)
    for count, (path, kind, executable, size, chunks, target) in enumerate(entries):
        if count >= MAX_ENTRIES:
            raise CardError("edition_too_large", "El contenido tiene demasiadas entradas", f"más de {MAX_ENTRIES}")
        check()
        raw = path.encode("utf-8", "surrogateescape")
        # The path with its length before it: a name may hold spaces and
        # line ends, and no name can then be read as another line's fields.
        name = str(len(raw)).encode() + b":" + raw
        if kind == "dir":
            line = b"d " + name
        elif kind == "file":
            line = b"f " + name + (b" x " if executable else b" - ") + str(size).encode() \
                + b" " + _digest(chunks(), check).encode()
        elif kind == "symlink":
            line = b"l " + name + b" " + hashlib.sha256(target or b"").hexdigest().encode()
        else:
            line = b"o " + name
        lines.append((raw, line))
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
    for _, line in lines:
        out.update(line + b"\n")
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

        def walk() -> Generator[tuple, None, None]:
            # One directory open at a time, whatever the tree holds: a directory found is opened when its turn
            # comes, beneath the mount and following no link, and closed once listed. Holding every one until
            # the walk ended failed on a content of more directories than the process may open (the card
            # service's limit is the default 1,024). _compose reads each file as it is met, while its directory
            # is still open.
            yield (root, "dir", False, 0, None, None)
            pending = [root]
            while pending:
                base = pending.pop()
                fd = _open_beneath(top, base, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    for name in sorted(os.listdir(fd)):
                        info = os.lstat(name, dir_fd=fd)
                        path = f"{base}/{name}"
                        if stat.S_ISDIR(info.st_mode):
                            pending.append(path)
                            yield (path, "dir", False, 0, None, None)
                        elif stat.S_ISREG(info.st_mode):
                            yield (path, "file", bool(info.st_mode & 0o111), info.st_size,
                                   lambda fd=fd, name=name: _file_chunks(fd, name), None)
                        elif stat.S_ISLNK(info.st_mode):
                            yield (path, "symlink", False, 0, None, os.fsencode(os.readlink(name, dir_fd=fd)))
                        else:
                            yield (path, "other", False, 0, None, None)
                finally:
                    os.close(fd)

        def read_named(path: str) -> Iterator[bytes]:
            directory, _, name = path.rpartition("/")
            fd = _open_beneath(top, directory, os.O_RDONLY | os.O_DIRECTORY) if directory else os.dup(top)
            try:
                yield from _file_chunks(fd, name)
            finally:
                os.close(fd)

        entries = walk()
        return _compose(manifest, root, [("entry", entry), ("cover", cover)], entries, read_named, check)
    except OSError as exc:
        raise _unreadable(str(exc))
    finally:
        if entries is not None:
            entries.close()   # a walk stopped early (a card that left, too many entries) closes its directory
        os.close(top)


# ---------------------------------------------------------- an unmounted image

# A line of `debugfs ls -l`: inode, mode, (type), uid, gid, size, date, time, then one space and the name as it is,
# spaces at its start included.
_LS = re.compile(r"^\s*(\d+)\s+(\d+)\s+\((\d+)\)\s+(\d+)\s+(\d+)\s+(\d+)\s+\S+\s+\S+ (.*)$")
# debugfs's own line on stderr, at every run; anything else there is what went wrong (with status 0 for a path it
# does not find).
_BANNER = re.compile(r"^debugfs \d+\.\d+")
_LINK = re.compile(r'Fast link dest: "(.*)"\s*$', re.M)


def of_image(image: Path, debugfs: str, manifest_name: str, root: str, entry: Optional[str],
             cover: Optional[str]) -> str:
    """The edition of an image file, read without mounting it (the host tool)."""
    def run(request: str) -> subprocess.CompletedProcess:
        result = subprocess.run([debugfs, "-R", request, str(image)], capture_output=True, check=False)  # nosec B603
        said = [line for line in result.stderr.decode("utf-8", "replace").splitlines()
                if line.strip() and not _BANNER.match(line)]
        if result.returncode != 0 or said:
            raise _unreadable("; ".join(said) or f"debugfs: {result.returncode}")
        return result

    def chunks(path: str, size: Optional[int] = None) -> Iterator[bytes]:
        data = run(f'cat "/{path}"').stdout
        if size is not None and len(data) != size:
            raise _unreadable(f"{path}: {len(data)} de {size} bytes")
        yield data

    def walk() -> Iterator[tuple]:
        yield (root, "dir", False, 0, None, None)
        pending = [root]
        while pending:
            base = pending.pop()
            result = run(f'ls -l "/{base}"')
            for line in result.stdout.decode("utf-8", "surrogateescape").splitlines():
                match = _LS.match(line)
                if not match:
                    continue
                mode, size, name = int(match.group(2), 8), int(match.group(6)), match.group(7)
                if name in (".", ".."):
                    continue
                # What debugfs's listing and its quoted requests cannot carry
                # exactly: said, never guessed. The console reads any name.
                # A name it escapes (a byte it does not print as it is, "\\xc3") or a backslash it may stand for.
                if name != name.strip() or '"' in name or "\\" in name or any(ord(c) < 32 for c in name):
                    raise _unreadable(f"{base}/{name!r}: la herramienta no puede leer este nombre sin montar la imagen")
                path = f"{base}/{name}"
                kind = mode & 0o170000
                if kind == 0o040000:
                    pending.append(path)
                    yield (path, "dir", False, 0, None, None)
                elif kind == 0o100000:
                    yield (path, "file", bool(mode & 0o111), size, lambda path=path, size=size: chunks(path, size), None)
                elif kind == 0o120000:
                    text = run(f'stat "/{path}"').stdout.decode("utf-8", "surrogateescape")
                    target = _LINK.search(text)
                    if not target:
                        raise _unreadable(f"{path}: no se pudo leer el destino del enlace")
                    yield (path, "symlink", False, 0, None, target.group(1).encode("utf-8", "surrogateescape"))
                else:
                    yield (path, "other", False, 0, None, None)

    manifest = next(chunks(manifest_name))
    return _compose(manifest, root, [("entry", entry), ("cover", cover)], walk(), chunks, lambda: None)

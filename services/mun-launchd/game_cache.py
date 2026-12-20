"""A game's cache on the console (docs/runtime.md, Cache).

Engines keep compiled shaders and pipelines between runs; on the console a cold
start of a large game took 55 s where a kept cache made it 3 s. Each game and
edition gets one directory that outlives its sessions:

    CACHE_ROOT/                       root, 0700: no game can list the others
        <card id>@<edition>/          root, 0700; its mtime is the last launch
            build                     the OS build the files were made under
            data/                     the game's user, 0700: the only part the
                                      session sees, bound at <session>/cache

A cache is an optimisation and is never a save. It is dropped whole when the
OS build changes (a new image may carry another graphics driver; Mesa tells
its own builds apart, the bound is what this protects), emptied when it grows
past PER_GAME, and the least recently launched games' caches are removed while
all of them together exceed TOTAL. When anything here fails the game simply
starts without one: prepare() returns None and the launch goes on.

Everything under data/ was written by a game and is untrusted: sizes are read
without following links, and removal never follows them either.
"""
import os
from pathlib import Path
import re
import shutil
from typing import Callable, List, Optional, Tuple

MIB = 1024 * 1024
# Bounds proposed with the compositor-backed profile; one game's measured cache
# (Tower of Chaos with Turnip, 2026-12-20) fits well inside the first.
PER_GAME = 512 * MIB
TOTAL = 2048 * MIB

# The card service validated the id; this is the console's own guard for a
# path component: no separator, no "..", no leading dot, bounded.
_CARD_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
_EDITION = re.compile(r"[0-9a-f]{16,64}")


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


def _trim(root: Path, keep: str, total: int, log: Callable[[str], None]) -> None:
    """Remove the least recently launched games' caches until all fit in `total`; `keep` stays."""
    entries: List[Tuple[float, int, Path]] = []
    for entry in root.iterdir():
        if entry.is_symlink() or not entry.is_dir():
            continue
        entries.append((entry.stat().st_mtime, tree_size(entry), entry))
    used = sum(size for _, size, _ in entries)
    for _, size, entry in sorted(entries):
        if used <= total:
            break
        if entry.name == keep:
            continue
        shutil.rmtree(entry)
        used -= size
        log(f"game cache: {entry.name} removed, least recently launched ({size // MIB} MiB)")


def prepare(root: Path, key: Optional[str], build: Optional[str], uid: int, gid: int,
            per_game: int = PER_GAME, total: int = TOTAL,
            log: Callable[[str], None] = lambda message: None) -> Optional[Path]:
    """The data directory to bind into a session for the game `key`, or None (no cache this time)."""
    if key is None or build is None:
        return None
    try:
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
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
        os.utime(entry)                     # the last launch, for _trim()
        _trim(root, key, total, log)
        return data
    except OSError as exc:
        log(f"game cache: {key}: {exc}; this session has none")
        return None

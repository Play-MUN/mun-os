"""Create and hash lab card images on the host. Never touches a real disk.

Images are plain files holding one ext4 filesystem (no partition table), built
with e2fsprogs' `mke2fs -d` from a staging directory, so creation needs no
mount and no root. e2fsprogs on macOS is keg-only in Homebrew; the tools are
located explicitly rather than through PATH changes.
"""

import contextlib
import hashlib
import os
import re
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Tuple

from . import edition
from . import saves as save_files
from . import validate
from .errors import CardError
from .validate import MANIFEST_NAMES

CARD_LABEL_PREFIX = "MUNCARD"
MIN_SIZE_MIB = 8
# A size the tool computes (create_image with no size): the content, then room kept free for the game's saves,
# which a whole card keeps on itself (docs/saves.md): the save, the previous one and the one being written,
# each at most the envelope the card's saves allow (saves.save_bounds), and SAVES_SLACK for the directory that
# holds them and a damaged file the console moves aside. The image is made, its free blocks read back, and made
# again larger, FIT_GROWTH at a time, until that room is there: the rule is checked, not estimated.
SAVE_COPIES = 3
SAVES_SLACK = 1024 * 1024
# Inodes too, not only bytes: a save needs files and directories to exist, and a content of many small files can
# leave the bytes but no inode free. SAVES_DIRECTORIES for the save directory, the game's directory in it and the
# directories a directory save may name (8 components, launchd's bound), and SAVE_COPIES of each file a save may
# hold at once (one envelope, or FILES_PAYLOAD_MAX_FILES files of directory saves), and one damaged file set aside.
SAVES_DIRECTORIES = 10
FIT_GROWTH = 1.25
FIT_ATTEMPTS = 8
# The `full` laboratory variant (fill_to_capacity): blocks kept back from its first, large write for that file's
# extent blocks, and a bound on its writes, far above the few dozen a fill takes.
FILL_KEEP = 64
FILL_WRITES = 4096


def find_tool(name: str) -> str:
    """Locate an e2fsprogs binary: Homebrew keg first, then usual sbin dirs, then PATH."""
    candidates: List[Path] = []
    try:
        prefix = subprocess.run(["brew", "--prefix", "e2fsprogs"], capture_output=True, text=True,
                                check=False).stdout.strip()
        if prefix:
            candidates.append(Path(prefix) / "sbin" / name)
    except OSError:
        pass
    candidates += [Path("/opt/homebrew/opt/e2fsprogs/sbin") / name,
                   Path("/usr/local/opt/e2fsprogs/sbin") / name,
                   Path("/usr/sbin") / name, Path("/sbin") / name]
    for candidate in candidates:
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    found = shutil.which(name)
    if found:
        return found
    how = "brew install e2fsprogs" if sys.platform == "darwin" else "el paquete e2fsprogs de tu distribución"
    raise CardError("tool_missing", f"No se encontró {name}; instala e2fsprogs ({how})")


def tool_version(tool: str) -> str:
    result = subprocess.run([tool, "-V"], capture_output=True, text=True, check=False)
    text = (result.stderr or result.stdout).strip().splitlines()
    return text[0] if text else "unknown"


def saves_room(saves_max_bytes: Optional[int] = None) -> int:
    """The bytes a card keeps free for its saves: SAVE_COPIES envelopes of the size its saves allow (a
    single-object save's, or the directory saves' `max_bytes`), and SAVES_SLACK."""
    _, envelope = save_files.save_bounds({"saves_max_bytes": saves_max_bytes})
    return SAVE_COPIES * envelope + SAVES_SLACK


def _staged_bytes(staging: Path) -> int:
    """The staged tree's files rounded up to 4 KiB, and 4 KiB for each entry's inode and name."""
    total = 0
    for path in [staging, *staging.rglob("*")]:
        info = os.lstat(path)
        total += 4096
        if stat.S_ISREG(info.st_mode):
            total += -(-info.st_size // 4096) * 4096
    return total


def saves_inodes(directory_saves: bool = False) -> int:
    """The inodes a card keeps free for its saves (SAVES_DIRECTORIES, then SAVE_COPIES of every file a save may
    hold at once, and one damaged file)."""
    files = save_files.FILES_PAYLOAD_MAX_FILES if directory_saves else 1
    return SAVES_DIRECTORIES + SAVE_COPIES * files + 1


def _counts(image_file: Path) -> Dict[str, int]:
    """The superblock's free blocks, reserved blocks, block size and free inodes of an image, from `dumpe2fs -h`;
    CardError when the tool fails or does not say them all."""
    result = subprocess.run([find_tool("dumpe2fs"), "-h", str(image_file)], capture_output=True, text=True,
                            check=False)
    fields = dict(line.split(":", 1) for line in result.stdout.splitlines() if ":" in line)
    try:
        if result.returncode != 0:
            raise ValueError(result.returncode)
        return {name: int(fields[name].strip())
                for name in ("Free blocks", "Reserved block count", "Block size", "Free inodes")}
    except (KeyError, ValueError):
        raise CardError("mke2fs_failed", "No se pudo leer el espacio libre de la imagen",
                        (result.stderr or result.stdout).strip()[:200])


def _free(image_file: Path) -> Tuple[int, int]:
    """(bytes an unprivileged writer may use, free inodes) of an image (_counts)."""
    counts = _counts(image_file)
    return max(0, counts["Free blocks"] - counts["Reserved block count"]) * counts["Block size"], counts["Free inodes"]


def _out_of_room(error: CardError) -> bool:
    """Whether mke2fs failed because the tree did not fit (blocks or inodes), the one failure a larger size
    mends; any other is the tool's own and is said as it is."""
    return error.code == "mke2fs_failed" and any(
        sign in (error.detail or "") for sign in ("Could not allocate block", "Could not allocate inode",
                                                    "No space left on device"))


def _available_bytes(image_file: Path) -> int:
    return _free(image_file)[0]


@contextlib.contextmanager
def private_workspace(destination: Path) -> Iterator[Path]:
    """A directory of this invocation's own beside `destination`, on its file system, under a name no one else
    holds (mkdtemp), removed whole when done. Every trial and partial image lives in it: nothing beside the
    destination is created or removed under a name another file may have."""
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=f".{destination.name}.", suffix=".mun-card", dir=destination.parent))
    try:
        yield work
    finally:
        shutil.rmtree(work, ignore_errors=True)


def build_image(work: Path, staging: Path, size_mib: Optional[int] = None, label: str = CARD_LABEL_PREFIX,
                saves_room_bytes: Optional[int] = None, saves_inodes_needed: Optional[int] = None
                ) -> Tuple[Path, Dict[str, str]]:
    """An ext4 image populated from `staging`, built in the private directory `work` (private_workspace), and
    what create_image returns of it: `size_mib` MiB; with no size, the smallest of the sizes it tries (from the
    content, FIT_GROWTH larger each time) that keeps `saves_room_bytes` (saves_room()) and `saves_inodes_needed`
    inodes (saves_inodes()) free. Its digest is read back from the built file. Nothing is published."""
    if size_mib is not None:
        built = work / "image"
        return built, dict(_make_image(built, staging, size_mib, label), size_mib=str(size_mib))
    room = saves_room() if saves_room_bytes is None else saves_room_bytes
    inodes = saves_inodes() if saves_inodes_needed is None else saves_inodes_needed
    size = max(MIN_SIZE_MIB, -(-(_staged_bytes(staging) + room) * 9 // 8 // (1024 * 1024)))
    last, tried = "", size
    for attempt in range(FIT_ATTEMPTS):
        trial = work / f"trial-{attempt}"
        try:
            info = _make_image(trial, staging, size, label)
        except CardError as error:
            if not _out_of_room(error):
                raise
            last = f"; mke2fs: {error.detail}"
        else:
            free_bytes, free_inodes = _free(trial)
            if free_bytes >= room and free_inodes >= inodes:
                return trial, dict(info, size_mib=str(size))
            trial.unlink()
            last = f"; libres {free_bytes} bytes y {free_inodes} inodos de {room} y {inodes}"
        tried, size = size, int(size * FIT_GROWTH) + 1
    raise CardError("image_size", "No se encontró un tamaño de imagen con sitio para las partidas",
                    f"probado hasta {tried} MiB{last}")


def publish(built: Path, destination: Path, replace: bool) -> None:
    """Make the finished image `built` (in a private_workspace beside `destination`) the destination, in one
    operation of the file system. With `replace`, a rename over it: an earlier destination is replaced whole, or
    left as it was. Without, a hard link, which fails if anything has taken the name since it was looked at
    (image_exists): a second look would leave a race. A file system without hard links is refused, with --force
    as the way. A destination that is a link or not a regular file is never written through."""
    destination = Path(destination)
    if destination.is_symlink() or (destination.exists() and not destination.is_file()):
        raise CardError("image_path", "El destino existe y no es un archivo normal", str(destination))
    if replace:
        os.replace(built, destination)
        return
    try:
        os.link(built, destination)
    except FileExistsError:
        raise CardError("image_exists", f"{destination} ya existe; usa --force para sobrescribir")
    except OSError as error:
        raise CardError("image_path", "El sistema de archivos del destino no admite enlaces; usa --force",
                        f"{destination}: {error.strerror or error}")
    os.unlink(built)


def create_image(destination: Path, staging: Path, size_mib: Optional[int] = None,
                 label: str = CARD_LABEL_PREFIX, saves_room_bytes: Optional[int] = None,
                 saves_inodes_needed: Optional[int] = None, replace: bool = True) -> Dict[str, str]:
    """build_image in a private_workspace, then publish it as `destination` (`replace`: over an earlier one;
    without, never over a file that is there). Every fallible step comes before the image is published, so a
    failure leaves an earlier `destination` and whatever lies beside it as they were. The returned "size_mib"
    says which size it got."""
    destination = Path(destination)
    with private_workspace(destination) as work:
        built, info = build_image(work, staging, size_mib, label, saves_room_bytes, saves_inodes_needed)
        publish(built, destination, replace)
    return info


def _make_image(destination: Path, staging: Path, size_mib: int, label: str) -> Dict[str, str]:
    if size_mib < MIN_SIZE_MIB:
        raise CardError("image_size", f"El tamaño mínimo es {MIN_SIZE_MIB} MiB")
    destination = Path(destination)
    if destination.exists() and not destination.is_file():
        raise CardError("image_path", "El destino existe y no es un archivo normal", str(destination))
    mke2fs = find_tool("mke2fs")
    _normalise_modes(staging)
    _normalise_times(staging)
    destination.parent.mkdir(parents=True, exist_ok=True)
    partial = destination.with_suffix(destination.suffix + ".part")
    if partial.exists():
        partial.unlink()
    # A fixed uuid, hash seed and epoch, and the pinned times and modes of
    # the staging tree, make two builds of the same tree with the same
    # e2fsprogs byte-identical, whatever second each one runs in and whoever
    # runs it. root_owner covers the root directory only: `mke2fs -d` copies
    # every other entry's owner from the staging tree, and _pin_inodes sets it.
    env = dict(os.environ, E2FSPROGS_FAKE_TIME=str(FIXED_EPOCH), SOURCE_DATE_EPOCH=str(FIXED_EPOCH))
    cmd = [mke2fs, "-q", "-F", "-t", "ext4", "-L", label[:16], "-d", str(staging),
           "-E", "root_owner=0:0,hash_seed=6d756e63-6172-6430-8000-000000000001",
           "-U", "clear", str(partial), f"{size_mib}M"]
    result = subprocess.run(cmd, capture_output=True, text=True, check=False, env=env)
    if result.returncode != 0:
        if partial.exists():
            partial.unlink()
        raise CardError("mke2fs_failed", "mke2fs no pudo crear la imagen", (result.stderr or result.stdout).strip())
    try:
        _pin_inodes(partial, env)
    except CardError:
        partial.unlink()
        raise
    partial.replace(destination)
    try:
        digest = sha256_file(destination)
    except OSError as error:
        raise CardError("image_path", "No se pudo leer la imagen creada", f"{destination}: {error.strerror or error}")
    return {"tool": mke2fs, "version": tool_version(mke2fs), "sha256": digest}


FIXED_EPOCH = 1700000000


def _normalise_modes(staging: Path) -> None:
    """Give every staged directory 0755 and every file 0644, or 0755 when
    its owner may execute it. A staged file's mode is what the tool asked
    for less the packager's umask, and `mke2fs -d` copies it into the image:
    the same card would differ between a host with umask 022 and one with
    002, and under 077 the console's game user could not read it. Links
    and special files are left as they are."""
    for path in [staging, *staging.rglob("*")]:
        mode = os.lstat(path).st_mode
        if stat.S_ISDIR(mode):
            os.chmod(path, 0o755)
        elif stat.S_ISREG(mode):
            os.chmod(path, 0o755 if mode & stat.S_IXUSR else 0o644)


def _normalise_times(staging: Path) -> None:
    """Pin every mtime so two builds of the same tree hash identically."""
    for path in [staging, *staging.rglob("*")]:
        try:
            os.utime(path, (FIXED_EPOCH, FIXED_EPOCH), follow_symlinks=False)
        except (NotImplementedError, OSError):
            os.utime(path, (FIXED_EPOCH, FIXED_EPOCH))


_DEBUGFS_BANNER = re.compile(r"^debugfs \d+\.\d+")

# dumpe2fs prints the superblock summary in English whatever the language,
# but translates each group's rows ("  Free inodes:" becomes "  Nodos-i
# libres:" in Spanish). Its output is parsed only in the C locale.
UNTRANSLATED = {"LC_ALL": "C", "LANGUAGE": "C"}


def allocated_inodes(report: str) -> List[int]:
    """The allocated inodes from the first non-reserved one on, from what
    `dumpe2fs` prints in the C locale.

    The free inodes listed group by group must add up to the superblock's
    free inode count. A report that does not (rows in another language or
    format, a group missing) is refused: read as "none free", it would make
    every free inode a target.
    """
    summary: Dict[str, str] = {}
    free = set()
    try:
        for line in report.splitlines():
            key, _, value = line.partition(":")
            if not key.startswith(" "):
                summary.setdefault(key, value.strip())
            elif key.strip() == "Free inodes":
                # Per group: "21-2048", "12, 15-20" or nothing.
                for span in filter(None, (part.strip() for part in value.split(","))):
                    low, _, high = span.partition("-")
                    free.update(range(int(low), int(high or low) + 1))
        count, first = int(summary["Inode count"]), int(summary["First inode"])
        free_count = int(summary["Free inodes"])
    except (KeyError, ValueError) as exc:
        raise CardError("dumpe2fs_failed", "No se reconoció el mapa de inodos de la imagen nueva", repr(exc))
    if len(free) != free_count:
        raise CardError("dumpe2fs_failed", "No se reconoció el mapa de inodos de la imagen nueva",
                        f"los grupos listan {len(free)} inodos libres y el superbloque, {free_count}")
    return [inode for inode in range(first, count + 1) if inode not in free]


def _pin_inodes(image_path: Path, env: Dict[str, str]) -> None:
    """Give every inode `mke2fs -d` populated the owner 0:0 and the ctime
    FIXED_EPOCH.

    mke2fs copies each staged file's uid and gid into its inode: the
    packager's, another number on another machine, so the same source gave
    another image there. Nothing on a card belongs to a user of the host
    that made it; the console's card service is root and reads modes, not
    owners.

    mke2fs before 1.47.1 (Ubuntu 24.04 ships 1.47.0) copies each staged
    file's ctime into its inode as it is. _normalise_times pins atime and
    mtime, but a ctime is the moment the file last changed and no call sets
    it, so two builds staged in different seconds differed in those inodes
    and their checksums. Later versions clamp it to SOURCE_DATE_EPOCH; for
    them this writes the value already there and the image does not change.

    The inodes are the allocated ones from the first non-reserved inode on,
    read from the inode bitmap, so no file name is parsed. debugfs reports a
    failed request on stderr and still exits 0, so anything there besides
    its version line is a failure. Both tools run in the C locale.
    """
    env = dict(env, **UNTRANSLATED)
    report = subprocess.run([find_tool("dumpe2fs"), str(image_path)], capture_output=True, text=True,
                            check=False, env=env)
    if report.returncode != 0:
        raise CardError("dumpe2fs_failed", "dumpe2fs no pudo leer la imagen nueva", report.stderr.strip())
    requests = "".join(f"set_inode_field <{inode}> uid 0\nset_inode_field <{inode}> gid 0\n"
                       f"set_inode_field <{inode}> ctime @{FIXED_EPOCH}\n"
                       for inode in allocated_inodes(report.stdout))
    result = subprocess.run([find_tool("debugfs"), "-w", "-f", "-", str(image_path)], input=requests,
                            capture_output=True, text=True, check=False, env=env)
    problems = [line for line in result.stderr.splitlines() if line.strip() and not _DEBUGFS_BANNER.match(line)]
    if result.returncode != 0 or problems:
        raise CardError("debugfs_failed", "debugfs no pudo fijar el propietario y las fechas de la imagen",
                        "\n".join(problems) or result.stderr.strip())


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


# ------------------------------------------------------------- test card content

VALID_MANIFEST = """# MUN Test Card — manifest v0. See docs/game-cards.md in MUN OS.
[card]
schema = 1
id = "mun.testcard"
title = "MUN Test Card"

[content]
version = "0.1.0"
kind = "test"          # a test card: described by the console, never executed
arch = "aarch64"
profile = "linux-arm64-v0"
root = "content"
cover = "cover.png"

[saves]
location = "saves"     # reserved for future save data; empty in v0
"""


def _rewrite(manifest: str, pattern: str, replacement: str, what: str) -> str:
    """Replace the one match of `pattern` with `replacement`, taken literally.

    The variants are written by rewriting the template above. Its text is
    not a contract: if an edit to it (a comment, spacing, a removed line)
    left a variant's key unmatched, the template's own value would stay
    without a word, and a game variant would come out as a valid test card.
    So the key must be there exactly once, or nothing is written."""
    found = len(re.findall(pattern, manifest))
    if found != 1:
        raise CardError("template_drift",
                        "La plantilla del manifiesto no tiene, una sola vez, la línea que la variante reescribe",
                        f"{what}: {found}")
    return re.sub(pattern, lambda _match: replacement, manifest, count=1)


def _set_line(manifest: str, line: str, *lines: str) -> str:
    """Replace the template's line `line`, with whatever spacing and comment
    follow it, by `lines` (none deletes it). The comment is never part of
    the match, nor of what replaces it."""
    pattern = r"(?m)^" + re.escape(line) + r"[ \t]*(?:#[^\n]*)?\n"
    return _rewrite(manifest, pattern, "".join(text + "\n" for text in lines), line)

# Each variant is a deliberate defect for tests and demos. Keys are stable CLI names.
VARIANTS = {
    "valid": "Tarjeta válida: MUN Test Card con portada y contenido de ejemplo",
    "missing-manifest": "Sin manifiesto (ni mun.toml ni neptune.toml)",
    "ambiguous-manifest": "mun.toml y neptune.toml a la vez: la tarjeta no dice cuál manda",
    "bad-toml": "Manifiesto con sintaxis TOML rota",
    "missing-fields": "Manifiesto sin content.version ni content.root",
    "bad-schema": "card.schema = 99",
    "bad-arch": "content.arch = x86_64",
    "bad-profile": "content.profile desconocido",
    "unsafe-path": "content.root = ../../etc",
    "absolute-path": "content.cover = /etc/passwd",
    "missing-file": "content.cover apunta a un archivo inexistente",
    "symlink": "content/ es un enlace simbólico fuera de la tarjeta",
    "cover-too-big": "Portada PNG de 2048×2048",
    "cover-near-limit": "Portada PNG válida de ruido, unos 3 KiB por debajo del límite de 1 MiB",
    "full": "Tarjeta válida llena: un relleno en content/ y debugfs no dejan ningún bloque libre, para provocar falta de espacio al guardar",
    "cover-not-png": "cover.png no es un PNG",
    "game-without-entry": "kind = game sin content.entry",
    "game": "Juego: kind = game con content.entry apuntando a un ejecutable proporcionado (--game)",
    "game-bad-entry": "kind = game cuyo content.entry es un archivo de texto, no un ejecutable",
    "game-gl": "Juego con perfil linux-arm64-gl-v0 (DRM/OpenGL y audio): content.entry es el ejecutable proporcionado (--game), nombrado como el archivo; --content DIR añade sus datos con access = mount",
    "game-wayland": "Juego con perfil linux-arm64-wayland-v0 (Vulkan en una ventana de Wayland, y audio; en beta): lo demás, como game-gl",
}
# The variants for a game of one's own, with its data and its saves, and the
# runtime profile each asks for (docs/runtime.md).
PROFILE_VARIANTS = {"game-gl": "linux-arm64-gl-v0", "game-wayland": "linux-arm64-wayland-v0"}


def copy_content_tree(source: Path, content: Path) -> int:
    """Copy a game's data tree into content/ for a PROFILE_VARIANTS card: regular
    files and directories only, no symlinks, nothing above the tree. Returns
    the number of files copied. Lab packaging, not a card feature."""
    if not source.is_dir():
        raise CardError("content_dir_missing", "El directorio de contenido no existe", str(source))
    # What the console would refuse to read is refused before a file is copied: too deep, too many entries.
    edition.check_tree(source, ".", named="content")
    count = 0
    for path in sorted(source.rglob("*")):
        relative = path.relative_to(source)
        if path.is_symlink():
            raise CardError("content_symlink", "El contenido no puede contener enlaces simbólicos", str(relative))
        target = content / relative
        if path.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        elif path.is_file():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, target)
            count += 1
        else:
            raise CardError("content_special", "El contenido solo admite archivos y carpetas", str(relative))
    return count


@dataclass(frozen=True)
class CardSpec:
    variant: str = "valid"
    title: str = "MUN Test Card"
    naming: str = "mun"
    card_id: Optional[str] = None
    version: Optional[str] = None


@dataclass(frozen=True)
class GameFiles:
    binary: Optional[Path] = None
    directory: Optional[Path] = None
    access: Optional[str] = None


@dataclass(frozen=True)
class Presentation:
    cover: Optional[Path] = None
    accent: Optional[str] = None
    background: Optional[str] = None
    # The game's menu: (id, label, icon or None) for each [menu.ID] table, in order.
    menu: Tuple[Tuple[str, str, Optional[str]], ...] = ()
    # The front display's API the game declares ([front_display] api), or None.
    front_display: Optional[str] = None


def populate(staging: Path, variant: str = "valid", title: str = "MUN Test Card",
             game_binary: Optional[Path] = None, content_dir: Optional[Path] = None,
             access: Optional[str] = None, cover: Optional[Path] = None,
             accent: Optional[str] = None, background: Optional[str] = None,
             saves: Optional[Dict[str, object]] = None, naming: str = "mun",
             card_id: Optional[str] = None, version: Optional[str] = None,
             menu: Tuple[Tuple[str, str, Optional[str]], ...] = ()) -> None:
    """Write the staging tree for a variant. `staging` must be empty.

    `content_dir` (PROFILE_VARIANTS only) copies a data tree into content/ and
    `access` sets content.access; a content directory implies `mount`.
    `cover` replaces the generated cover with a PNG of the author's choosing
    (the validator still bounds it); `accent`/`background` write a
    [presentation] table the shell tints itself with. `saves` (the same
    only) adds directory saves to [saves]: directory, units, checks, max_bytes
    (docs/saves.md). `naming` picks the card's names (docs/game-cards.md): "mun" writes
    mun.toml, "earlier" writes neptune.toml, as cards made before it.
    `card_id` and `version` replace the variant's card.id and
    content.version; they are checked by the console's own rules first.
    `menu` writes the game's menu, a [menu.ID] table for each entry."""
    stage_card(staging, CardSpec(variant, title, naming, card_id, version),
               GameFiles(game_binary, content_dir, access), Presentation(cover, accent, background, tuple(menu)), saves)


def stage_card(staging: Path, spec: CardSpec, game: GameFiles = GameFiles(),
               presentation: Presentation = Presentation(), saves: Optional[Dict[str, object]] = None) -> None:
    """Populate an empty staging directory. Apply overrides after the variant's defaults."""
    variant, naming, title = spec.variant, spec.naming, spec.title
    if naming not in MANIFEST_NAMES:
        raise CardError("naming_unknown", f"Generación de nombres desconocida: {naming}", ", ".join(MANIFEST_NAMES))
    if variant not in VARIANTS:
        raise CardError("variant_unknown", f"Variante desconocida: {variant}", ", ".join(VARIANTS))
    staging = Path(staging)
    manifest = _set_line(VALID_MANIFEST, 'title = "MUN Test Card"', f'title = "{title}"')
    content = staging / "content"
    content.mkdir(parents=True)
    (staging / "saves").mkdir()
    (content / "README.txt").write_text(
        "MUN Test Card\n\nContenido de ejemplo para validar el reconocimiento de tarjetas.\n"
        "No es un juego ejecutable. Formato v0; ver docs/game-cards.md en MUN OS.\n", encoding="utf-8")
    (content / "hello.txt").write_text("hola desde la tarjeta\n", encoding="utf-8")
    (content / "assets").mkdir()
    (content / "assets" / "palette.txt").write_text("#F4F1E9 #161412 #B8623A\n", encoding="utf-8")
    write_cover(staging / "cover.png", 512, 512)

    if variant == "missing-manifest":
        return
    manifest = _apply_variant(staging, manifest, spec, game)
    cover = presentation.cover
    if cover is not None:
        data = Path(cover).read_bytes()
        if not data.startswith(b"\x89PNG\r\n\x1a\n"):
            raise CardError("cover_invalid", "La portada debe ser un PNG", str(cover))
        (staging / "cover.png").write_bytes(data)
    if saves:
        manifest = _with_saves(manifest, saves)
    manifest = _with_identity(manifest, spec)
    accent, background = presentation.accent, presentation.background
    if accent or background:
        lines = ["", "[presentation]"]
        if accent:
            lines.append(f'accent = "{accent}"')
        if background:
            lines.append(f'background = "{background}"')
        manifest = manifest.rstrip("\n") + "\n" + "\n".join(lines) + "\n"
    manifest = _with_menu(manifest, presentation.menu)
    if presentation.front_display:
        manifest = manifest.rstrip("\n") + f'\n\n[front_display]\napi = "{presentation.front_display}"\n'
    (staging / MANIFEST_NAMES[naming]).write_text(manifest, encoding="utf-8")
    if variant == "ambiguous-manifest":
        # The other generation's name too, with the same text: still refused.
        other = next(name for key, name in MANIFEST_NAMES.items() if key != naming)
        (staging / other).write_text(manifest, encoding="utf-8")


def _with_menu(manifest: str, menu: Tuple[Tuple[str, str, Optional[str]], ...]) -> str:
    """A [menu.ID] table for each entry, its label quoted as the manifest's reader unquotes it."""
    lines = []
    for entry_id, label, icon in menu:
        quoted = label.replace("\\", "\\\\").replace('"', '\\"')
        lines += ["", f"[menu.{entry_id}]", f'label = "{quoted}"'] + ([f'icon = "{icon}"'] if icon else [])
    return manifest.rstrip("\n") + "\n" + "\n".join(lines) + "\n" if lines else manifest


def _apply_variant(staging: Path, manifest: str, spec: CardSpec, game: GameFiles) -> str:
    content = staging / "content"
    variant, title, game_binary = spec.variant, spec.title, game.binary
    if variant == "bad-toml":
        manifest = _rewrite(manifest, r'(?m)^title = "', 'title = "MUN Test Card\n[broken', "title")
    elif variant == "missing-fields":
        manifest = _set_line(_set_line(manifest, 'version = "0.1.0"'), 'root = "content"')
    elif variant == "bad-schema":
        manifest = _set_line(manifest, "schema = 1", "schema = 99")
    elif variant == "bad-arch":
        manifest = _set_line(manifest, 'arch = "aarch64"', 'arch = "x86_64"')
    elif variant == "bad-profile":
        manifest = _set_line(manifest, 'profile = "linux-arm64-v0"', 'profile = "windows-v9"')
    elif variant == "unsafe-path":
        manifest = _set_line(manifest, 'root = "content"', 'root = "../../etc"')
    elif variant == "absolute-path":
        manifest = _set_line(manifest, 'cover = "cover.png"', 'cover = "/etc/passwd"')
    elif variant == "missing-file":
        manifest = _set_line(manifest, 'cover = "cover.png"', 'cover = "art/cover.png"')
    elif variant == "symlink":
        shutil.rmtree(content)
        os.symlink("/etc", content)
    elif variant == "cover-too-big":
        write_cover(staging / "cover.png", 2048, 2048)
    elif variant == "cover-near-limit":
        write_noise_cover(staging / "cover.png", 590)   # ~1,045,000 bytes: incompressible, under COVER_MAX_BYTES
    elif variant == "full":
        manifest = _full_card(content, manifest, game_binary, title)
    elif variant == "cover-not-png":
        (staging / "cover.png").write_bytes(b"GIF89a not a png")
    elif variant == "game-without-entry":
        # Only the value: the line keeps its comment, as this variant always wrote it.
        manifest = _rewrite(manifest, r'(?m)^kind = "test"(?=[ \t]*(?:#[^\n]*)?$)', 'kind = "game"', "kind")
    elif variant == "game":
        if game_binary is None or not Path(game_binary).is_file():
            raise CardError("game_binary_missing", "La variante game necesita --game <ejecutable>")
        shutil.copyfile(game_binary, content / "mun-collect")
        os.chmod(content / "mun-collect", 0o755)
        manifest = _as_game(manifest, "content/mun-collect", "mun.collect",
                            title, title if title != "MUN Test Card" else "MUN Collect")
    elif variant in PROFILE_VARIANTS:
        manifest = _profile_card(content, manifest, spec, game)
    elif variant == "game-bad-entry":
        (content / "not-a-binary").write_text("this is text, not an ELF executable\n", encoding="utf-8")
        manifest = _as_game(manifest, "content/not-a-binary", "mun.badentry", title, title)
    return manifest


def _as_game(manifest: str, entry: str, card_id: str, title: str, new_title: str, *more: str) -> str:
    """The test card's manifest made a game's: its kind, entry (and `more`
    lines after it), identifier and title."""
    manifest = _set_line(manifest, 'kind = "test"', 'kind = "game"', f'entry = "{entry}"', *more)
    manifest = _set_line(manifest, 'id = "mun.testcard"', f'id = "{card_id}"')
    return _set_line(manifest, f'title = "{title}"', f'title = "{new_title}"')


def _full_card(content: Path, manifest: str, game_binary: Optional[Path], title: str) -> str:
    remaining = FULL_FILLER_BYTES
    if game_binary is not None:
        # A full *game* card: the save path meets ENOSPC on the first write.
        shutil.copyfile(game_binary, content / "mun-collect")
        os.chmod(content / "mun-collect", 0o755)
        manifest = _as_game(manifest, "content/mun-collect", "mun.collect",
                            title, title if title != "MUN Test Card" else "MUN Collect")
        remaining -= (content / "mun-collect").stat().st_size
    # Non-zero data keeps mke2fs -d from creating holes. The 64 MiB
    # fixture must leave less than 16 KiB, even for the card service.
    with open(content / "filler.bin", "wb") as filler:
        chunk = b"MUN-FILLER-" * 93 + b"\n"
        while remaining > 0:
            filler.write(chunk[:remaining])
            remaining -= len(chunk)
    return manifest


def _profile_card(content: Path, manifest: str, spec: CardSpec, game: GameFiles) -> str:
    title = spec.title
    game_binary, content_dir, access = game.binary, game.directory, game.access
    if game_binary is None or not Path(game_binary).is_file():
        raise CardError("game_binary_missing", f"La variante {spec.variant} necesita --game <ejecutable>")
    name = Path(game_binary).name
    if content_dir is not None:
        # The entry is content/<name>. An installed game's directory often
        # holds its own engine under that very name: copying the tree over
        # the chosen executable would silently package the wrong program,
        # so a data tree that claims the entry's path is refused.
        clash = Path(content_dir) / name
        if clash.exists() or clash.is_symlink():
            kind = "una carpeta" if clash.is_dir() and not clash.is_symlink() else "un archivo"
            raise CardError("content_entry_conflict",
                            f"El contenido ya tiene {kind} llamado {name}, el nombre del ejecutable elegido",
                            f"{clash}: renómbralo o exclúyelo del directorio de contenido")
        copy_content_tree(Path(content_dir), content)
        access = access or "mount"
    shutil.copyfile(game_binary, content / name)
    os.chmod(content / name, 0o755)
    if sha256_file(content / name) != sha256_file(Path(game_binary)):
        raise CardError("entry_mismatch", "La entrada empaquetada no coincide con el ejecutable elegido", name)
    manifest = _as_game(manifest, f"content/{name}", f'mun.{name.replace("-", "").lower()}',
                        title, title if title != "MUN Test Card" else name, *([f'access = "{access}"'] if access else []))
    return _set_line(manifest, 'profile = "linux-arm64-v0"', f'profile = "{PROFILE_VARIANTS[spec.variant]}"')


def _with_saves(manifest: str, saves: Dict[str, object]) -> str:
    def toml_list(values):
        return "[" + ", ".join(f'"{value}"' for value in values) + "]"
    extra = (f'directory = "{saves["directory"]}"\n'
             f'units = {toml_list(saves["units"])}\n'
             f'checks = {toml_list(saves["checks"])}\n'
             f'max_bytes = {int(saves["max_bytes"])}\n')
    return _set_line(manifest, 'location = "saves"', 'location = "saves"', extra.rstrip("\n"))


def _with_identity(manifest: str, spec: CardSpec) -> str:
    card_id, version = spec.card_id, spec.version
    if card_id is not None:
        if not validate.ID_PATTERN.fullmatch(card_id):
            raise CardError("id_invalid", "El identificador de la tarjeta no es válido",
                            "3-64 caracteres: minúsculas, dígitos, punto, guion o guion bajo")
        manifest = _rewrite(manifest, r'(?m)^id = "[^"\n]*"$', f'id = "{card_id}"', "id")
    if version is not None:
        validate.check_version(version)
        manifest = _rewrite(manifest, r'(?m)^version = "[^"\n]*"$', f'version = "{version}"', "version")
    return manifest


FULL_FILLER_BYTES = 57290000   # what mke2fs -d still accepts on the 64 MiB image; fill_to_capacity() takes the rest


def fill_to_capacity(destination: Path) -> int:
    """Take every free block of the image, so the first save meets ENOSPC, and make sure of it: the blocks it
    added, or CardError (image_size) when it could not leave the file system without a free block.

    debugfs allocates as root, so it takes the blocks reserved for root too, as the card service, which writes
    the saves, would. It writes most of the free space as one large file, keeping back FILL_KEEP blocks for that
    file's own extent blocks, then halves its requests down to single blocks for what is left. Each write is
    judged by the free count dumpe2fs reads after it, never by debugfs's status, which is 0 also when it could
    not allocate. Used only by the `full` variant; a lab tool, not a card feature.
    """
    debugfs = find_tool("debugfs")
    added, want = 0, 0
    with tempfile.TemporaryDirectory(prefix="mun-fill-") as tmp:
        source = Path(tmp) / "fill.bin"
        for index in range(FILL_WRITES):
            counts = _counts(destination)
            free, block = counts["Free blocks"], counts["Block size"]
            if free == 0:
                return added
            if not want:
                want = free - FILL_KEEP if free > 2 * FILL_KEEP else max(1, free // 2)
            with open(source, "wb") as out:
                # Non-zero data: a file of zeros may be written with holes, which take no block.
                pattern = b"MUN-FILL" * (block // 8)
                for _ in range(want):
                    out.write(pattern)
            subprocess.run([debugfs, "-w", "-R", f"write {source} content/fill-{index:04d}.bin", str(destination)],
                           capture_output=True, check=False)
            taken = free - _counts(destination)["Free blocks"]
            if taken > 0:
                added, want = added + taken, 0
            elif want == 1:
                break
            else:
                want //= 2
    free = _counts(destination)["Free blocks"]
    if free:
        raise CardError("image_size", "La variante full no pudo dejar la imagen sin bloques libres",
                        f"{destination}: quedan {free} bloques libres tras añadir {added}")
    return added


def write_noise_cover(path: Path, side: int) -> None:
    """A valid but incompressible PNG (deterministic noise), to exercise size limits and transport."""
    import random
    noise = random.Random(20260919).randbytes(side * side * 3)
    rows = bytearray()
    for y in range(side):
        rows.append(0)
        rows += noise[y * side * 3:(y + 1) * side * 3]
    def chunk(tag: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + tag + body + struct.pack(">I", zlib.crc32(tag + body) & 0xFFFFFFFF)
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", side, side, 8, 2, 0, 0, 0))
    png += chunk(b"IDAT", zlib.compress(bytes(rows), 1)) + chunk(b"IEND", b"")
    Path(path).write_bytes(png)


def write_cover(path: Path, width: int, height: int) -> None:
    """A dependency-free PNG: MUN-like two-tone disc on the console's off-white."""
    background = (0xF4, 0xF1, 0xE9)
    left, right, ring = (0xF0, 0xE0, 0xCC), (0xB8, 0x62, 0x3A), (0x9A, 0x4E, 0x2C)
    cx, cy, radius = width / 2, height / 2, min(width, height) * 0.36
    rows = bytearray()
    for y in range(height):
        rows.append(0)  # filter: none
        for x in range(width):
            dx, dy = x + 0.5 - cx, y + 0.5 - cy
            d = (dx * dx + dy * dy) ** 0.5
            if d > radius:
                rows += bytes(background)
            elif d > radius - max(2, radius * 0.03):
                rows += bytes(ring)
            else:
                rows += bytes(left if dx < 0 else right)
    def chunk(tag: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + tag + body + struct.pack(">I", zlib.crc32(tag + body) & 0xFFFFFFFF)
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
    png += chunk(b"IDAT", zlib.compress(bytes(rows), 6)) + chunk(b"IEND", b"")
    Path(path).write_bytes(png)

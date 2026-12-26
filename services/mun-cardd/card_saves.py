"""The files of a save: written to a card or to the console's store, kept
as the previous copy, handed to the next launch, and the launcher's
payload file for a directory save (docs/saves.md).

`_write_save` is the write protocol and `_copy_save_out` its reader;
`_offered_units` is what that reader would hand out, unit by unit, which a
launcher is told when it asks and which a directory save is written over
only if it names it (`_request_base`, `_check_base`); `_read_payload_file`,
`_payload_home` and `_session_still_there` are what the card service asks
of a session's directory. Nothing here knows of
cards in a reader, of who asked or of what else is under way: the card
service's manager decides when each runs and is the only caller.

It imports nothing of the service that uses it. `log` is handed in to the
two functions that write a line. The mounter and the card are named by
two `Protocol`s for the type checker only.

It needs the card library (`mun_card`) to be importable: the bounds of a
save and the rules an envelope is read back by are that library's, the
same for the card tool. The card service puts it on the path before it
imports this module."""
import errno
import hashlib
import json
import os
import re
import stat as statmod
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, Optional, Protocol, Tuple

from mun_card.errors import CardError
from mun_card.saves import FILES_PAYLOAD_MAX_FILES, SAVE_FILE_MAX_BYTES, envelope_problem, parse_envelope, save_bounds
from mun_card.validate import SAVE_FORMATS, save_format

LAUNCH_ROOT_PREFIX = "/run/mun/launch/"   # the only place a staged copy or save may go
PAYLOAD_OWNER_UID = 0                          # a directory-save payload file is the launcher's (root)
# Directory saves (docs/saves.md): the card declares the bound on the raw files;
# the envelope carries them in base64 (4/3) plus names and hashes.
SAVE_ID = re.compile(r"[a-z0-9][a-z0-9._-]{2,63}")   # same alphabet as a card id: path-safe
SAVE_DELAY = float(os.environ.get("MUN_CARDD_SAVE_DELAY", "0") or 0)   # lab hook: seconds inside the write
SHA256_HEX = re.compile(r"[0-9a-f]{64}")


class SavedCard(Protocol):
    """The card as the write uses it."""
    slot: str
    mount: Optional[str]
    store: Optional[str]
    writable: bool


class Remounts(Protocol):
    """What the write asks of the mounter: the card read-write for one save,
    and read-only again."""

    def remount(self, card, rw: bool) -> None: ...


def _save_bytes(value: object, **options) -> bytes:
    """`value` as the UTF-8 JSON a save is measured and stored in.

    JSON can spell, as an escape in plain ASCII, a code point that UTF-8
    cannot carry (a lone surrogate). A save holding one is refused
    (CardError "save_invalid") rather than altered: the card would not keep
    what the game sent."""
    try:
        return json.dumps(value, ensure_ascii=False, **options).encode("utf-8")
    except UnicodeEncodeError as exc:
        raise CardError("save_invalid", "La partida contiene texto que no se puede guardar como UTF-8",
                        f"U+{ord(exc.object[exc.start]):04X}")


def save_path(mount: Path, info: dict) -> Path:
    """Where this card keeps this game's save: <saves.location>/<card id>/save.json (for messages)."""
    return mount / info.get("saves", "saves") / info["id"] / "save.json"


def _open_dir_component(dir_fd: int, name: str) -> int:
    """Open one directory component below `dir_fd` without following links."""
    try:
        fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=dir_fd)
    except OSError as exc:
        if exc.errno in (errno.ELOOP, errno.ENOTDIR):
            raise CardError("save_path_unsafe", "La ruta de partidas de la tarjeta contiene un enlace o no es una carpeta", name)
        raise
    if not statmod.S_ISDIR(os.fstat(fd).st_mode):
        os.close(fd)
        raise CardError("save_path_unsafe", "La ruta de partidas de la tarjeta no es una carpeta", name)
    return fd


def open_save_dir(mount: Path, info: dict, create: bool) -> int:
    """A file descriptor for <mount>/<saves.location>/<card id>, walked component by
    component with O_NOFOLLOW: a symbolic link anywhere on the way is refused,
    so a crafted card cannot point the writer at its own content. With
    `create`, each directory missing on the way is made, the saves location
    itself included: a card is valid without one (docs/game-cards.md), and
    it must still be possible to save to it. A directory is made by name in
    its parent's descriptor and then opened like any other, so never through
    a link. Returns the descriptor; the caller closes it. Raises
    CardError("save_path_unsafe"), or FileNotFoundError (without `create`)
    when a directory on the way is absent.
    """
    if not SAVE_ID.fullmatch(str(info.get("id", ""))):
        raise CardError("save_path_unsafe", "El identificador del juego no sirve como ruta")
    parts = [part for part in str(info.get("saves", "saves")).split("/") if part not in ("", ".")]
    if any(part == ".." for part in parts):
        raise CardError("save_path_unsafe", "La ruta de partidas sale de la tarjeta")
    fd = os.open(mount, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        for part in parts + [str(info["id"])]:
            try:
                nxt = _open_dir_component(fd, part)
            except FileNotFoundError:
                if not create:
                    raise
                os.mkdir(part, mode=0o755, dir_fd=fd)
                nxt = _open_dir_component(fd, part)
            os.close(fd)
            fd = nxt
        return fd
    except BaseException:
        os.close(fd)
        raise


def _read_regular(dir_fd: int, name: str, limit: int) -> Optional[bytes]:
    """Bytes of a regular, non-linked file in `dir_fd`, up to `limit` of
    them, or None if absent/not regular.

    Read to the end of the file or to `limit`, whichever comes first: a
    read may return fewer bytes than asked before the end, and the first
    bytes of a save are not a save (whether it is whole is what its
    envelope says, once it is read). A read that fails raises OSError: an
    error of the card, never taken for content.

    Never blocks on what a card author left under the name: the type is
    checked by name before opening (a FIFO opened for reading would wait for a
    writer that does not exist), the open itself is non-blocking so a
    replacement between the two checks cannot stall either, and the descriptor
    is checked again before reading. Anything that is not a regular file is
    reported as absent; callers treat it as damaged where a save should be.
    """
    try:
        st = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
    except FileNotFoundError:
        return None
    if not statmod.S_ISREG(st.st_mode):
        return None
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_NOCTTY | os.O_CLOEXEC, dir_fd=dir_fd)
    except FileNotFoundError:
        return None
    except OSError as exc:
        if exc.errno in (errno.ELOOP, errno.ENXIO):
            return None
        raise
    try:
        if not statmod.S_ISREG(os.fstat(fd).st_mode):
            return None
        chunks, size = [], 0
        while size < limit:
            chunk = os.read(fd, limit - size)
            if not chunk:
                break
            chunks.append(chunk)
            size += len(chunk)
        return b"".join(chunks)
    finally:
        os.close(fd)


def _document(data: Optional[bytes]) -> Optional[dict]:
    """The JSON object `data` spells, or None when it spells none."""
    if data is None:
        return None
    try:
        document = parse_envelope(data)
    except (ValueError, RecursionError):
        return None
    return document if isinstance(document, dict) else None


def _is_whole(document: Optional[dict], info: dict) -> bool:
    """Whether `document` is an envelope of this card's that can be handed
    out. The check of a directory save opens every unit: megabytes of work,
    done once for the same bytes."""
    if document is None or document.get("format") != save_format(info):
        return False
    if document.get("payload_kind") == "files" or info.get("saves_directory"):
        # What the launcher restores and nothing less (docs/saves.md): this
        # card's game, schema and declared units, each passing its check.
        return envelope_problem(document, info, save_format(info)) is None
    return True


def _is_envelope(data: Optional[bytes], limit: int = SAVE_FILE_MAX_BYTES, info: Optional[dict] = None) -> bool:
    return data is not None and len(data) <= limit and _is_whole(_document(data), info or {})


def _other_generation(document: Optional[dict], info: dict) -> Optional[str]:
    """The format of `document` when it is a console envelope of the other naming
    generation than the card's (docs/game-cards.md), else None. Anything that does not
    even parse is not this: it stays a damaged save, as before."""
    found = document.get("format") if document is not None else None
    if found in SAVE_FORMATS.values() and found != save_format(info):
        return found
    return None


def _marked_recovered(previous: Optional[bytes], limit: int, info: dict) -> Optional[Tuple[bytes, dict]]:
    """The previous envelope carrying the mark that tells the game it is the
    previous save, as bytes and as the document they spell, or None when
    `previous` is not an envelope the console wrote. That includes one
    holding text UTF-8 cannot carry (spelled as a JSON escape): the console
    refuses to store such text, so it did not write this file, and it could
    not write it back marked."""
    document = _document(previous)
    if previous is None or document is None or len(previous) > limit or not _is_whole(document, info):
        return None
    document["recovered_from"] = "save.json.prev"
    try:
        return _save_bytes(document) + b"\n", document
    except CardError:
        return None


def _copy_save_out(mount: Path, info: dict, target: Path, *, log: Callable[[str], None]) -> dict:
    """Give the session a copy of the current save, or nothing if there is none.

    Interrupted-state recovery (docs/saves.md): the write protocol never leaves the
    card without `save.json` once one existed, but if it is missing or is not a
    file while `save.json.prev` is a valid envelope (an older writer, a manual
    edit), the previous save is handed out and the fact is reported, so a
    player's progress never silently reads as an empty slot.
    """
    offered = _offered_save(mount, info)
    outcome, data = offered.outcome, offered.data
    if data is None:
        return outcome
    if offered.why:
        log(f"save.json {offered.why} under {mount}; handing out save.json.prev as the recovered save")
    # The session's work directory belongs to the game's user, so nothing in
    # it is taken on trust: the directory is opened without following a link,
    # a name already there is removed rather than opened, and the copy is
    # created exclusively. This service, which is root, never writes through
    # something left for it to find.
    work = os.open(target.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        owner = os.fstat(work)
        _unlink_quiet(work, target.name)
        out = os.open(target.name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600, dir_fd=work)
        try:
            view = memoryview(data)
            while view:          # a directory save's envelope can be megabytes
                view = view[os.write(out, view):]
            os.fchown(out, owner.st_uid, owner.st_gid)
        finally:
            os.close(out)
    finally:
        os.close(work)
    return outcome


def _offered_units(mount: Path, info: dict) -> Dict[str, str]:
    """The units the next launch of a directory-save game would be given,
    each by the SHA-256 its envelope names for it (and that the envelope's
    check has verified): `{}` when that launch would be given none, a save
    that is missing or damaged with no previous copy to fall back to.

    It is what a launcher is told when it asks what the card holds of its
    session (CardManager.save_state), and what a directory save is written
    over only if it names it as its base (`_check_base`): the same reading
    as `_copy_save_out`, so the answer is about the bytes the next game
    receives. Raises CardError when the save cannot be read for what it is
    (a path that is not a plain directory, an envelope of the other naming
    generation), and OSError when the card cannot be read at all."""
    return _units_of(_offered_save(mount, info))


def _units_of(offered: "_Offered") -> Dict[str, str]:
    """The units of what a launch would be given, as `_offered_units` says them."""
    if offered.document is None:
        error = offered.outcome.get("error")
        if error is not None and error.get("code") != "save_damaged":
            raise CardError(error["code"], error.get("message", ""), error.get("detail", ""))
        return {}
    return {entry["path"]: entry["sha256"] for entry in offered.document["payload"]["files"]}


def _check_base(card: "SavedCard", info: dict, base: Dict[str, str]) -> Optional[str]:
    """Refuse a directory save prepared over other units than the card
    would hand out now (`save_changed`): a write that ended after the
    launcher asked, one it had no answer for, or one of a launcher before
    it. Run in the save's own turn, before anything is written and before
    the card is made writable: no other write of the card is under way
    until it ends, so what is compared is what the save replaces. A card
    that cannot be read here is refused the same way: what it holds was
    not confirmed, and nothing is written.

    Returns the SHA-256 of the `save.json` it found intact, for the write
    that follows (`_write_save`, `intact`), or None when there was none."""
    root = card.store or card.mount
    if root is None:
        raise CardError("card_removed", "La tarjeta se retiró antes de guardar")
    try:
        offered = _offered_save(Path(root), info)
        units = _units_of(offered)
    except (CardError, OSError) as exc:
        raise CardError("save_changed", "No se pudo comprobar la partida de la tarjeta antes de guardar", str(exc))
    if units != base:
        raise CardError("save_changed", "La partida de la tarjeta cambió desde que se comprobó",
                        f"{len(units)} ranura(s) en la tarjeta; el guardado se preparó sobre {len(base)}")
    if offered.data is None or offered.why:      # nothing there, or the previous copy in its place
        return None
    return hashlib.sha256(offered.data).hexdigest()


def _request_base(request: dict) -> Optional[Dict[str, str]]:
    """The units a directory save says it was prepared over (`base`: each
    unit's name and SHA-256, as `_offered_units` gives them), or None when
    the request does not say them in that shape. Bounded as a payload's
    list of files is."""
    base = request.get("base")
    if not isinstance(base, dict) or len(base) > FILES_PAYLOAD_MAX_FILES:
        return None
    if not all(isinstance(name, str) and isinstance(digest, str) and SHA256_HEX.fullmatch(digest)
               for name, digest in base.items()):
        return None
    return base


@dataclass(frozen=True)
class _Offered:
    """What the next launch would be given (`_copy_save_out`): the outcome
    the launcher is told, the bytes of the envelope to hand out and the
    document they spell (None when there is none to hand out), and why the
    previous copy stands in for `save.json`, or None when it does not. A
    single-object save is handed out even when it spells no document."""
    outcome: dict
    data: Optional[bytes] = None
    document: Optional[dict] = None
    why: Optional[str] = None


def _offered_save(mount: Path, info: dict) -> _Offered:
    """What the next launch would be given, read and checked once."""
    try:
        dir_fd = open_save_dir(mount, info, create=False)
    except FileNotFoundError:
        return _Offered({"present": False})
    except CardError as exc:
        return _Offered({"present": True, "copied": False, "error": exc.to_dict()})
    _, limit = save_bounds(info)
    directory_saves = bool(info.get("saves_directory"))
    try:
        data = _read_regular(dir_fd, "save.json", limit + 1)   # one byte over the bound reads as damaged
        recovered = False
        # A MUN Collect style game is handed a damaged save.json and tells the
        # player itself. A directory-save game cannot: for it an envelope that
        # is not intact falls back to the previous copy (docs/saves.md). An envelope
        # of the other naming generation (docs/game-cards.md) is never handed out, on
        # either path: a game that reads both formats would take it.
        document = _document(data)
        other = _other_generation(document, info)
        unusable = data is None or other or (directory_saves and (len(data) > limit or not _is_whole(document, info)))
        why = None
        if unusable:
            # Marked so the game can tell the player it is the previous save.
            previous = _marked_recovered(_read_regular(dir_fd, "save.json.prev", limit + 1), limit, info)
            if previous is None:
                if other:
                    return _Offered({"present": True, "copied": False,
                                     "error": {"code": "save_other_generation",
                                               "message": "La partida de la tarjeta no corresponde a este juego",
                                               "detail": f"save.json es {other}; esta tarjeta guarda {save_format(info)}"}})
                if data is not None:
                    return _Offered({"present": True, "copied": False,
                                     "error": {"code": "save_damaged", "message": "La partida de la tarjeta está dañada",
                                               "detail": "save.json no es una partida íntegra y no hay copia anterior válida"}})
                return _Offered({"present": False})
            why = "missing" if data is None else (f"of the other generation ({other})" if other else "not intact")
            (data, document), recovered = previous, True
    finally:
        os.close(dir_fd)
    assert data is not None   # read above, or replaced by the previous save
    return _Offered({"present": True, "copied": True, "bytes": len(data), "recovered": recovered}, data, document, why)


def _unlink_quiet(dir_fd: int, name: str) -> None:
    try:
        os.unlink(name, dir_fd=dir_fd)
    except OSError:
        pass


@dataclass(frozen=True)
class KeptPayload:
    """A directory save's payload as read when its request was accepted to
    wait, and a descriptor of the directory it was read from, which is the
    session's (`_payload_home`). The descriptor is held until the save's
    turn and closed then (CardManager._saved)."""
    payload: object
    home: int


def _payload_home(request: dict) -> int:
    """A descriptor of the directory the request's payload file is in: a
    root-owned directory, not a link. The caller closes it. The path itself
    was checked by `_read_payload_file`."""
    home = os.path.dirname(str(request.get("payload_file")))
    try:
        fd = os.open(home, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError as exc:
        raise CardError("save_invalid", "La sesión de la partida ya terminó", str(exc))
    if os.fstat(fd).st_uid != PAYLOAD_OWNER_UID:
        os.close(fd)
        raise CardError("save_invalid", "La partida preparada no está en una carpeta del lanzador", home)
    return fd


def _session_still_there(request: dict, home: int) -> bool:
    """Whether the directory held as `home` is still the one the request's
    payload file names. The launcher removes a session's directory when the
    session ends and never uses its name again. While the descriptor is
    held the directory's inode cannot be given to another, so the same
    device and inode under that path, and a directory not yet removed, is
    that session's and no other: a directory made again under the name is
    not it. The descriptor alone says nothing: it outlives the session."""
    try:
        named = os.lstat(os.path.dirname(str(request.get("payload_file"))))
        held = os.fstat(home)
    except OSError:
        return False
    return (statmod.S_ISDIR(named.st_mode) and held.st_nlink > 0
            and (named.st_dev, named.st_ino) == (held.st_dev, held.st_ino))


def _read_payload_file(request: dict, limit: int) -> object:
    """The launcher's payload file for a directory save: under the launch root,
    a regular root-owned file, not a link, within the bound, matching the
    size and SHA-256 the request names. Parsed as JSON."""
    path = request.get("payload_file")
    if not isinstance(path, str) or not path.startswith(LAUNCH_ROOT_PREFIX) or "/." in path or "\0" in path:
        raise CardError("save_invalid", "Ruta de partida no permitida", str(path)[:120])
    size, digest = request.get("payload_size"), request.get("payload_sha256")
    if not isinstance(size, int) or isinstance(size, bool) or not 0 < size <= limit or not isinstance(digest, str):
        raise CardError("save_too_large" if isinstance(size, int) and size > limit else "save_invalid",
                        "La partida supera el tamaño permitido o no declara su huella", f"máximo {limit} bytes")
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError as exc:
        raise CardError("save_invalid", "No se pudo leer la partida preparada", str(exc))
    try:
        st = os.fstat(fd)
        if not statmod.S_ISREG(st.st_mode) or st.st_uid != PAYLOAD_OWNER_UID or st.st_size != size:
            raise CardError("save_invalid", "La partida preparada no es un archivo del lanzador", path)
        data = b""
        while len(data) < size:
            chunk = os.read(fd, size - len(data))
            if not chunk:
                break
            data += chunk
    finally:
        os.close(fd)
    if len(data) != size or hashlib.sha256(data).hexdigest() != digest:
        raise CardError("save_invalid", "La partida preparada no coincide con su huella", path)
    try:
        return json.loads(data)
    except ValueError:
        raise CardError("save_invalid", "La partida preparada no es JSON", path)


def _write_save(mounter: Remounts, card: SavedCard, info: dict, data: bytes, generation: int,
                current_generation: Callable[[], int], intact: Optional[str] = None, *, log: Callable[[str], None]) -> dict:
    """The save write protocol (docs/saves.md); every step that can fail reports why.

    Names are resolved through a directory descriptor obtained without following
    links (R1), the temporary file is created exclusively so no existing object
    is ever opened for writing, and the current save keeps its name until the
    new one replaces it in one rename (R2): the previous envelope is preserved
    as a hard link under save.json.prev first, so no failure at any boundary
    leaves the card without a loadable save.json.

    `intact` is the SHA-256 of the save.json that `_check_base` has just
    found intact. The current save is read again when it is to become the
    previous copy, and is checked again unless it is those very bytes.
    """
    if current_generation() != generation:
        raise CardError("card_removed", "La tarjeta se retiró antes de guardar")
    if card.store:
        # A package's saves are the console's (docs/library.md): the same
        # files, written the same way, under the console's save store. The
        # package is never written to, so nothing is remounted.
        store = Path(card.store)
        try:
            # A game's first save makes its directory: a full disk may refuse
            # it here, before there is a file to write.
            store.mkdir(mode=0o700, parents=True, exist_ok=True)
            return _write_save_files(store, info, data, generation, current_generation, lambda: None, lambda: None, intact)
        except OSError as exc:
            raise _not_written(exc, on_console=True) from exc
    # Read once: the manager's thread clears it when the card is pulled. The
    # path is this insertion's alone (a slot is never reused), so a card put
    # in meanwhile is not behind it; the remount below refuses a card that
    # has gone, and the write compares generations before it replaces a save.
    mounted = card.mount
    if mounted is None:
        raise CardError("card_removed", "La tarjeta se retiró antes de guardar")
    mount = Path(mounted)
    # Writable from before the remount to read-write until a remount to
    # read-only succeeds. Set first: a remount to read-write that does not
    # end in time fails the save but may still take effect afterwards, and
    # the card must then count as writable. If the remount that ends this
    # save is refused, the flag stays and the manager tries again
    # (CardManager._close_card): the card is never left writable.
    card.writable = True
    mounter.remount(card, rw=True)

    def read_only_again() -> None:
        mounter.remount(card, rw=False)
        card.writable = False

    def back_to_read_only() -> None:
        # Best effort on the failure path: the card may already be gone.
        try:
            read_only_again()
        except CardError as exc:
            log(f"could not remount {card.slot} read-only after a failed save: {exc.detail or exc.message}")

    try:
        return _write_save_files(mount, info, data, generation, current_generation, read_only_again, back_to_read_only, intact)
    except OSError as exc:
        raise _not_written(exc, on_console=False) from exc


def _not_written(exc: OSError, *, on_console: bool) -> CardError:
    """What the system refused while a save was being written, as the reason
    the game and the interface are told, naming where that save is kept."""
    if exc.errno == errno.ENOSPC:
        return CardError("no_space", f"No hay espacio en la {'consola' if on_console else 'tarjeta'} para guardar la partida",
                         str(exc))
    if exc.errno == errno.EIO:
        return CardError("sync_failed", f"La {'consola' if on_console else 'tarjeta'} devolvió un error al escribir", str(exc))
    return CardError("write_failed", "No se pudo escribir la partida", str(exc))


def _is_the_checked(current: Optional[bytes], intact: Optional[str]) -> bool:
    return current is not None and intact is not None and hashlib.sha256(current).hexdigest() == intact


def _write_save_files(mount: Path, info: dict, data: bytes, generation: int, current_generation: Callable[[], int],
                      read_only_again: Callable[[], None], back_to_read_only: Callable[[], None],
                      intact: Optional[str] = None) -> dict:
    """The files of one save under `mount`, a card's mount or a directory of
    the console's save store; the two callables end the card's write window
    and do nothing for the store. What the system refuses is raised as it is
    (OSError), once nothing is left half done; the caller says it."""
    target = save_path(mount, info)
    dir_fd = -1
    try:
        dir_fd = open_save_dir(mount, info, create=True)
        # A stale temporary (ours, or anything a card author left under that
        # name) is removed by name; unlink never follows links, and the new
        # temporary is created exclusively, so nothing existing is written to.
        _unlink_quiet(dir_fd, "save.json.tmp")
        fd = os.open("save.json.tmp", os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o644, dir_fd=dir_fd)
        try:
            written = 0
            while written < len(data):
                written += os.write(fd, data[written:])
            os.fsync(fd)
        finally:
            os.close(fd)
        if SAVE_DELAY:
            time.sleep(SAVE_DELAY)   # lab hook: the window where tmp exists and the current save is intact
        if current_generation() != generation:
            raise CardError("card_removed", "La tarjeta se retiró mientras se guardaba")
        # Preserve the current save under its backup name *without* removing it:
        # a hard link gives the old inode a second name, then the final rename
        # swaps the canonical name to the new file atomically.
        _, limit = save_bounds(info)
        current = _read_regular(dir_fd, "save.json", limit + 1)
        try:
            st = os.stat("save.json", dir_fd=dir_fd, follow_symlinks=False)
        except FileNotFoundError:
            st = None
        if st is not None:
            # Only an intact envelope may become the previous copy; a damaged one
            # is kept aside under its own name and never replaces save.json.prev.
            keep_as = "save.json.prev" if (statmod.S_ISREG(st.st_mode) and (
                _is_the_checked(current, intact) or _is_envelope(current, limit, info))) \
                else f"save.json.damaged-{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}"
            if statmod.S_ISREG(st.st_mode):
                _unlink_quiet(dir_fd, keep_as + ".tmp")
                os.link("save.json", keep_as + ".tmp", src_dir_fd=dir_fd, dst_dir_fd=dir_fd, follow_symlinks=False)
                os.replace(keep_as + ".tmp", keep_as, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
            else:
                # A link or other object under the canonical name: move the name aside,
                # never open it. Between here and the final rename the slot has no
                # save.json, but it never had a loadable one either.
                os.replace("save.json", keep_as, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
        os.replace("save.json.tmp", "save.json", src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
        os.fsync(dir_fd)
    except Exception:
        # Whatever failed, foreseen or not: no temporary is left behind and
        # the card does not stay writable.
        if dir_fd >= 0:
            _unlink_quiet(dir_fd, "save.json.tmp")
        back_to_read_only()
        raise
    finally:
        if dir_fd >= 0:
            os.close(dir_fd)
    # Read-only again: this flushes the journal and marks the filesystem clean,
    # which is what the next console will find. It is part of "saved"; if it
    # fails the player is told, even though the bytes are on the card: a card
    # pulled while writable is one the console would refuse to mount.
    try:
        read_only_again()
    except CardError as exc:
        if exc.code != "sync_failed":
            raise
        raise CardError("sync_failed", "La partida se escribió, pero la tarjeta no pudo cerrarse; no la retires todavía",
                        exc.detail or exc.message)
    return {"ok": True, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(), "path": str(target)}

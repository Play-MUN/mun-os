"""Manifest v0 validation. Treats every byte on the card as untrusted."""

import re
import struct
import unicodedata
import zlib
from dataclasses import dataclass, asdict, field
from typing import Any, Dict, List, Optional

from . import minitoml
from .errors import CardError
from .source import DirectorySource  # noqa: F401  (re-exported for callers)

# Two naming generations of card format v0 (docs/game-cards.md): the manifest's file
# name tells them apart and decides the save envelope's format. Same layout,
# fields and card.schema; only the names differ.
MANIFEST_NAMES = {"mun": "mun.toml", "earlier": "neptune.toml"}
SAVE_FORMATS = {"mun": "mun-save/1", "earlier": "neptune-save/1"}
SCHEMA_VERSIONS = (1,)
KINDS = ("test", "game")
ARCHITECTURES = ("aarch64",)
# linux-arm64-gl-v0 is provisional (docs/runtime.md): measured in QEMU guests
# only, not yet qualified on the official hardware.
# linux-arm64-wayland-v0 is in beta (docs/runtime.md, "Compositor"): a console
# image without the session compositor refuses it before anything starts.
PROFILES = ("linux-arm64-v0", "linux-arm64-gl-v0", "linux-arm64-wayland-v0")
# How a game reaches its content during play (docs/runtime.md): `copy` stages the
# entry alone into RAM (docs/runtime.md); `mount` additionally gives the unit a
# read-only view of content.root. Default copy, as before.
ACCESS_MODES = ("copy", "mount")

MANIFEST_MAX_BYTES = 64 * 1024
COVER_MAX_BYTES = 1024 * 1024
COVER_MAX_SIDE = 1024
TITLE_MAX_CHARS = 120
# The game's own row on its pre-screen (docs/game-cards.md#the-games-menu): the
# options a game offers besides Play, each a [menu.ID] table, in the file's
# order. One dotted level, so that the console's TOML reader of any version
# reads the manifest, and a console that predates the row ignores it.
MENU_MAX = 4
MENU_LABEL_MAX_CHARS = 24
MENU_ICONS = ("achievements", "gallery", "settings")
# The console's own actions in the row.
MENU_RESERVED = ("play", "eject")
_MENU_ID = re.compile(r"[a-z][a-z0-9_-]{0,31}")
# The front display (docs/front-display.md): a game names in a [front_display]
# table the API it speaks, and only then gets an endpoint of its session's
# own. A version this console does not know is not an error: the game is
# played as by a console without the panel, as every game must be playable.
FRONT_DISPLAY_APIS = ("mun-display/1",)

# What a PNG may carry besides its pixels, for every image the console opens
# (a cover, and each image of a Shape package: shape.png_header). A PNG
# reader keeps the text and the colour profile it finds while it reads the
# header, and inflates the compressed ones, before a pixel is decoded and
# outside any limit on the decoded image: a few KiB of compressed text
# become megabytes, hundreds of times over in one small file. So the
# ancillary chunks are bounded, in number and in bytes as stored, the text
# chunks (tEXt, zTXt, iTXt) more tightly, the profile (iCCP) to one, and what
# the text and the profile inflate to. The shell holds the bounds on what is
# stored again before it opens an image (services/mun-shell/src/pngchunks.h).
PNG_ANCILLARY_MAX_CHUNKS = 64
PNG_ANCILLARY_MAX_BYTES = 256 * 1024
PNG_TEXT_MAX_CHUNKS = 16
PNG_TEXT_MAX_BYTES = 32 * 1024
PNG_PROFILE_MAX_CHUNKS = 1
PNG_EXPANDED_MAX_BYTES = 1024 * 1024

_ID = re.compile(r"[a-z0-9][a-z0-9._-]{2,63}")
_VERSION = re.compile(r"[0-9]+(\.[0-9]+){0,3}([-+][0-9A-Za-z.-]{1,32})?")
# A version is carried whole wherever the game is named: the card's record,
# every row of the library, a launch, each save's envelope. Its pattern sets
# no length on the numbers, so the length is set here.
VERSION_MAX_CHARS = 64
# The same rules, for the tool that writes manifests (image.populate).
ID_PATTERN, VERSION_PATTERN = _ID, _VERSION


def valid_version(version: str) -> bool:
    return len(version) <= VERSION_MAX_CHARS and _VERSION.fullmatch(version) is not None


def check_version(version: str) -> None:
    """Refuse a version this format does not carry, saying which of the two
    it is. One that is well formed and only too long was accepted by the
    readers up to v0.1.0-dev.5, so a card may exist with it: it is refused
    whole, under its own code, with the two lengths. Nothing is ever played
    or saved under a shortened version: a save names the version it was
    written by."""
    if valid_version(version):
        return
    if _VERSION.fullmatch(version) is not None:
        raise CardError("version_too_long", "La versión del contenido es más larga de lo que admite la consola",
                        f"{len(version)} caracteres; el máximo es {VERSION_MAX_CHARS}")
    raise CardError("version_invalid", "La versión del contenido no tiene un formato válido",
                    version[:VERSION_MAX_CHARS] + ("…" if len(version) > VERSION_MAX_CHARS else ""))
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_SEGMENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
# [presentation] colours: the shell tints its accent and glow with them while
# the card is the active one, and reverts when it goes. sRGB hex only.
_COLOUR = re.compile(r"#[0-9A-Fa-f]{6}")
# [saves] for games that write their own files (docs/saves.md). The directory is
# relative to the game's HOME, so dot-directories such as ".mygame" are
# allowed; unit patterns name files of that one directory, with "*" as the
# only wildcard.
_HOME_SEGMENT = re.compile(r"[A-Za-z0-9._-]{1,128}")
_UNIT_PATTERN = re.compile(r"[A-Za-z0-9._*-]{1,64}")
SAVE_CHECKS = ("zlib-xml", "zlib", "xml", "any")
DIRECTORY_SAVES_MAX_BYTES = 8 * 1024 * 1024
MAX_SAVE_UNITS = 8
# The folders in saves.directory, at most: what the launcher takes (services/mun-launchd/save_units.py), so a
# package this validator accepts is never refused at launch for it.
MAX_SAVE_DIRECTORY_SEGMENTS = 8


@dataclass
class CardInfo:
    """What the console knows about a valid card. Serialisable as-is."""
    schema: int
    id: str
    title: str
    version: str
    kind: str
    arch: str
    profile: str
    root: str
    entry: Optional[str]
    cover: Optional[str]
    access: str
    accent: Optional[str]
    background: Optional[str]
    saves_directory: Optional[str]
    saves_units: Optional[List[str]]
    saves_checks: Optional[List[str]]
    saves_max_bytes: Optional[int]
    saves: str
    # True when the card declares an executable entry (kind = game). Whether the
    # console can actually launch it is the launcher's decision at launch time.
    runnable: bool = False
    # Which names the card uses (docs/game-cards.md): "mun" (mun.toml, mun-save/1) or
    # "earlier" (neptune.toml, neptune-save/1). Not the card service's
    # insertion counter, which it calls generation.
    naming: str = "earlier"
    # The game's menu (docs/game-cards.md#the-games-menu): [{"id", "label", "icon"}], icon None when not given.
    menu: List[Dict[str, Optional[str]]] = field(default_factory=list)
    # The front display's API the game speaks and this console knows, or None.
    front_display: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def validate_card(source) -> CardInfo:
    """Validate a card exposed through a source. Raises CardError on the first problem."""
    naming, manifest_name, entry = manifest_of(source)
    if entry.kind == "symlink":
        raise CardError("path_symlink", f"{manifest_name} es un enlace simbólico")
    if entry.kind != "file":
        raise CardError("path_type", f"{manifest_name} no es un archivo")
    if entry.size > MANIFEST_MAX_BYTES:
        raise CardError("manifest_too_large", "El manifiesto supera el tamaño permitido",
                        f"{entry.size} bytes > {MANIFEST_MAX_BYTES}")
    raw = source.read(manifest_name, MANIFEST_MAX_BYTES)
    if len(raw) > MANIFEST_MAX_BYTES:
        raise CardError("manifest_too_large", "El manifiesto supera el tamaño permitido")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise CardError("manifest_syntax", "El manifiesto no es UTF-8 válido", str(exc))
    try:
        data = minitoml.loads(text)
    except minitoml.TomlSyntaxError as exc:
        raise CardError("manifest_syntax", "El manifiesto no es TOML válido", str(exc))

    card = _table(data, "card")
    content = _table(data, "content")
    saves = data.get("saves", {})
    if not isinstance(saves, dict):
        raise CardError("manifest_field", "[saves] debe ser una tabla")

    schema = _field(card, "card", "schema", int)
    if schema not in SCHEMA_VERSIONS:
        raise CardError("schema_unsupported", "La versión de esquema del manifiesto no es compatible",
                        f"schema {schema}; admitidas: {', '.join(map(str, SCHEMA_VERSIONS))}")
    card_id = _field(card, "card", "id", str)
    if not _ID.fullmatch(card_id):
        raise CardError("id_invalid", "El identificador de la tarjeta no es válido",
                        "3-64 caracteres: minúsculas, dígitos, punto, guion o guion bajo")
    title = _field(card, "card", "title", str).strip()
    if not title or len(title) > TITLE_MAX_CHARS:
        raise CardError("manifest_field", "El título está vacío o es demasiado largo")
    steering = _steering_character(title)
    if steering is not None:
        raise CardError("manifest_field", "El título contiene un carácter de control o de dirección del texto",
                        steering)

    version = _field(content, "content", "version", str)
    check_version(version)
    kind = _field(content, "content", "kind", str)
    if kind not in KINDS:
        raise CardError("kind_unsupported", "El tipo de contenido no es compatible", kind)
    arch = _field(content, "content", "arch", str)
    if arch not in ARCHITECTURES:
        raise CardError("arch_unsupported", "La arquitectura del contenido no es compatible", arch)
    profile = _field(content, "content", "profile", str)
    if profile not in PROFILES:
        raise CardError("profile_unsupported", "El perfil de ejecución no es compatible", profile)

    root = _safe_path(_field(content, "content", "root", str), "content.root")
    _require(source, root, "dir", "content.root")

    entry_path = None
    if "entry" in content:
        entry_path = _safe_path(_field(content, "content", "entry", str), "content.entry")
        _require(source, entry_path, "file", "content.entry")
    elif kind == "game":
        raise CardError("manifest_field", "Un contenido de tipo game necesita content.entry")

    cover = None
    if "cover" in content:
        cover = _safe_path(_field(content, "content", "cover", str), "content.cover")
        _check_cover(source, cover)

    access = "copy"
    if "access" in content:
        access = _field(content, "content", "access", str)
        if access not in ACCESS_MODES:
            raise CardError("manifest_field", "content.access debe ser copy o mount", access)

    accent = background = None
    presentation = data.get("presentation")
    if presentation is not None:
        if not isinstance(presentation, dict):
            raise CardError("manifest_field", "[presentation] debe ser una tabla")
        accent = _colour(presentation, "accent")
        background = _colour(presentation, "background")

    menu = _menu(data, kind)
    front_display = _front_display(data, kind)

    saves_location = "saves"
    if "location" in saves:
        saves_location = _safe_path(_field(saves, "saves", "location", str), "saves.location")
    existing = source.stat(saves_location)
    if existing is not None and existing.kind != "dir":
        raise CardError("path_type", "saves.location existe pero no es una carpeta", saves_location)
    saves_directory, saves_units, saves_checks, saves_max_bytes = _directory_saves(saves, kind)

    return CardInfo(schema=schema, id=card_id, title=title, version=version, kind=kind,
                    arch=arch, profile=profile, root=root, entry=entry_path, cover=cover, access=access,
                    accent=accent, background=background,
                    saves_directory=saves_directory, saves_units=saves_units,
                    saves_checks=saves_checks, saves_max_bytes=saves_max_bytes,
                    saves=saves_location, runnable=(kind == "game" and entry_path is not None),
                    naming=naming, menu=menu, front_display=front_display)


def manifest_of(source):
    """(naming, manifest file name, its entry) for the card's generation.

    Both names at the root are refused whatever either file holds: which one
    would be authoritative cannot be decided from untrusted media."""
    found = {naming: entry for naming, name in MANIFEST_NAMES.items()
             if (entry := source.stat(name)) is not None}
    if len(found) > 1:
        raise CardError("manifest_ambiguous", "La tarjeta tiene mun.toml y neptune.toml a la vez",
                        "una tarjeta lleva un solo manifiesto")
    if not found:
        raise CardError("manifest_missing", "No se encontró mun.toml ni neptune.toml en la tarjeta")
    naming, entry = next(iter(found.items()))
    return naming, MANIFEST_NAMES[naming], entry


def save_format(info) -> str:
    """The save envelope format of a card's generation; a card described
    without one (an earlier record) is of the earlier one."""
    naming = info.get("naming") if isinstance(info, dict) else getattr(info, "naming", None)
    return SAVE_FORMATS.get(naming or "earlier", SAVE_FORMATS["earlier"])


def directory_saves(saves: Dict[str, Any], kind: str = "game"):
    """A [saves] table's directory saves as the console reads them (docs/saves.md), for a tool about to write one:
    (directory, units, checks, max_bytes), or CardError with the reason the console would give."""
    return _directory_saves(saves, kind)


def _directory_saves(saves: Dict[str, Any], kind: str):
    """[saves] directory/units/checks/max_bytes, all or nothing (docs/saves.md)."""
    keys = ("directory", "units", "checks", "max_bytes")
    present = [key for key in keys if key in saves]
    if not present:
        return None, None, None, None
    if len(present) != len(keys):
        missing = ", ".join(f"saves.{key}" for key in keys if key not in saves)
        raise CardError("manifest_field", "Una partida de directorio necesita saves.directory, units, checks y max_bytes",
                        f"falta {missing}")
    if kind != "game":
        raise CardError("manifest_field", "Solo un juego puede declarar partidas de directorio")
    directory = _field(saves, "saves", "directory", str)
    parts = directory.split("/")
    if not directory or len(directory) > 255 or directory.startswith("/") or any(
            part in ("", ".", "..") or not _HOME_SEGMENT.fullmatch(part) for part in parts):
        raise CardError("path_unsafe", "saves.directory debe ser una ruta relativa al directorio del juego", directory)
    if len(parts) > MAX_SAVE_DIRECTORY_SEGMENTS:
        raise CardError("path_unsafe", f"saves.directory tiene más de {MAX_SAVE_DIRECTORY_SEGMENTS} carpetas", directory)
    units = saves["units"]
    checks = saves["checks"]
    if not isinstance(units, list) or not units or len(units) > MAX_SAVE_UNITS \
            or not all(isinstance(u, str) and _UNIT_PATTERN.fullmatch(u) and u.strip("*") for u in units):
        raise CardError("manifest_field", f"saves.units debe ser una lista de 1 a {MAX_SAVE_UNITS} patrones de nombre de archivo",
                        str(units)[:80])
    if not isinstance(checks, list) or len(checks) != len(units) or not all(c in SAVE_CHECKS for c in checks):
        raise CardError("manifest_field", "saves.checks debe tener una comprobación por patrón: " + ", ".join(SAVE_CHECKS),
                        str(checks)[:80])
    max_bytes = _field(saves, "saves", "max_bytes", int)
    if not 1024 <= max_bytes <= DIRECTORY_SAVES_MAX_BYTES:
        raise CardError("manifest_field", f"saves.max_bytes debe estar entre 1024 y {DIRECTORY_SAVES_MAX_BYTES}", str(max_bytes))
    return directory, list(units), list(checks), max_bytes


# The characters that order text from right to left or back, by themselves
# (Unicode's Bidi_Control): marks, embeddings, overrides and isolates. Among
# other text they make it show in another order than it is written.
_BIDI_CONTROLS = frozenset("\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")


def _menu(data: Dict[str, Any], kind: str) -> List[Dict[str, Optional[str]]]:
    """[menu.ID] tables: the options a game offers on its pre-screen besides Play."""
    tables = data.get("menu")
    if tables is None:
        return []
    if not isinstance(tables, dict) or not all(isinstance(entry, dict) for entry in tables.values()):
        raise CardError("manifest_field", "Cada opción del menú es una tabla [menu.ID]")
    if kind != "game" and tables:
        raise CardError("manifest_field", "Solo un juego ofrece opciones de menú")
    if len(tables) > MENU_MAX:
        raise CardError("manifest_field", f"El menú admite como mucho {MENU_MAX} opciones además de Jugar", str(len(tables)))
    return [_menu_option(entry_id, entry) for entry_id, entry in tables.items()]


def _front_display(data: Dict[str, Any], kind: str) -> Optional[str]:
    """[front_display]: the API version a game speaks, when this console knows it."""
    table = data.get("front_display")
    if table is None:
        return None
    if not isinstance(table, dict):
        raise CardError("manifest_field", "[front_display] debe ser una tabla")
    if kind != "game":
        raise CardError("manifest_field", "Solo un juego usa la pantalla frontal")
    api = _field(table, "front_display", "api", str)
    return api if api in FRONT_DISPLAY_APIS else None


def _menu_option(entry_id: str, entry: Dict[str, Any]) -> Dict[str, Optional[str]]:
    """One [menu.ID] table: its id, its label as the row shows it, and its icon (None without one)."""
    if not _MENU_ID.fullmatch(entry_id) or entry_id in MENU_RESERVED:
        raise CardError("manifest_field", "El identificador de una opción del menú no es válido",
                        f"{entry_id}: minúscula inicial, hasta 32 minúsculas, dígitos, - o _; ni play ni eject")
    label = _field(entry, f"menu.{entry_id}", "label", str).strip()
    if not label or len(label) > MENU_LABEL_MAX_CHARS:
        raise CardError("manifest_field", "El nombre de una opción del menú está vacío o es demasiado largo",
                        f"menu.{entry_id}.label: 1-{MENU_LABEL_MAX_CHARS} caracteres")
    steering = _steering_character(label)
    if steering is not None:
        raise CardError("manifest_field", "El nombre de una opción del menú contiene un carácter de control o de dirección del texto",
                        steering)
    icon = None
    if "icon" in entry:
        icon = _field(entry, f"menu.{entry_id}", "icon", str)
        if icon not in MENU_ICONS:
            raise CardError("manifest_field", "El icono de una opción del menú no es uno de los de la consola",
                            f"{icon}; admitidos: {', '.join(MENU_ICONS)}")
    return {"id": entry_id, "label": label, "icon": icon}


def _steering_character(text: str) -> Optional[str]:
    """The first character of `text` that is not text to show but an
    instruction to whatever shows it, as U+XXXX, or None: a control
    character (an escape sequence's, a bell, a tab, a line break), a line or
    paragraph separator, a lone surrogate, or a bidirectional control. The
    console, the tools and the journal print a card's title as it is.
    Letters of any script, marks, symbols, emoji and their joiners are text."""
    for char in text:
        if unicodedata.category(char) in ("Cc", "Cs", "Zl", "Zp") or char in _BIDI_CONTROLS:
            return f"U+{ord(char):04X}"
    return None


def _colour(table: Dict[str, Any], key: str) -> Optional[str]:
    if key not in table:
        return None
    value = table[key]
    if not isinstance(value, str) or not _COLOUR.fullmatch(value):
        raise CardError("manifest_field", f"presentation.{key} debe ser un color #RRGGBB", str(value)[:32])
    return value.upper()


def _table(data: Dict[str, Any], name: str) -> Dict[str, Any]:
    table = data.get(name)
    if not isinstance(table, dict):
        raise CardError("manifest_field", f"Falta la tabla [{name}]")
    return table


def _field(table: Dict[str, Any], table_name: str, key: str, kind):
    if key not in table:
        raise CardError("manifest_field", f"Falta {table_name}.{key}")
    value = table[key]
    if kind is int and isinstance(value, bool) or not isinstance(value, kind):
        raise CardError("manifest_field", f"{table_name}.{key} debe ser {kind.__name__}")
    return value


def _safe_path(value: str, field: str) -> str:
    """Accept only plain relative POSIX paths that stay inside the card."""
    if not value or len(value) > 255:
        raise CardError("path_unsafe", f"{field} está vacío o es demasiado largo")
    if value.startswith("/") or "\\" in value or "\x00" in value:
        raise CardError("path_unsafe", f"{field} debe ser una ruta relativa", value)
    parts = value.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise CardError("path_unsafe", f"{field} contiene segmentos no permitidos", value)
    # A conservative alphabet: card paths are identifiers, not free text. This
    # also keeps them safe to hand to external tools such as debugfs.
    if not all(_SEGMENT.fullmatch(part) for part in parts):
        raise CardError("path_unsafe", f"{field} contiene caracteres no permitidos", value)
    return value


def _require(source, relative: str, kind: str, field: str) -> None:
    info = source.stat(relative)
    if info is None:
        raise CardError("path_missing", f"{field} no existe en la tarjeta", relative)
    if info.kind == "symlink":
        raise CardError("path_symlink", f"{field} es o atraviesa un enlace simbólico", relative)
    if info.kind != kind:
        expected = "una carpeta" if kind == "dir" else "un archivo"
        raise CardError("path_type", f"{field} debe ser {expected}", relative)


def _check_cover(source, relative: str) -> None:
    info = source.stat(relative)
    if info is None:
        raise CardError("path_missing", "content.cover no existe en la tarjeta", relative)
    if info.kind == "symlink":
        raise CardError("path_symlink", "content.cover es un enlace simbólico", relative)
    if info.kind != "file":
        raise CardError("path_type", "content.cover debe ser un archivo", relative)
    if info.size > COVER_MAX_BYTES:
        raise CardError("cover_too_large", "La portada supera el tamaño permitido",
                        f"{info.size} bytes > {COVER_MAX_BYTES}")
    # The header rejects oversized images before anything decodes them; the
    # chunks after it, what would make the cover's reader hold far more than
    # the cover (png_ancillary_excess).
    data = source.read(relative, COVER_MAX_BYTES)
    head = data[:32]
    if len(head) < 24 or not head.startswith(_PNG_SIGNATURE) or head[12:16] != b"IHDR":
        raise CardError("cover_invalid", "La portada no es un PNG válido", relative)
    width, height = struct.unpack(">II", head[16:24])
    if width == 0 or height == 0 or width > COVER_MAX_SIDE or height > COVER_MAX_SIDE:
        raise CardError("cover_too_large", "La portada supera las dimensiones permitidas",
                        f"{width}×{height} > {COVER_MAX_SIDE}")
    excess = png_ancillary_excess(data)
    if excess is not None:
        raise CardError("cover_invalid", "La portada lleva más datos auxiliares de los permitidos", excess)


def _inflated_size(stream: bytes, limit: int) -> int:
    """How many bytes the zlib `stream` inflates to, counted up to `limit`
    + 1 and never inflated further. Its two-byte header and its checksum
    are not judged, so that no reader counts more than this does; a stream
    that does not inflate counts for nothing (a PNG reader discards such a
    chunk)."""
    try:
        return len(zlib.decompressobj(-zlib.MAX_WBITS).decompress(stream[2:], limit + 1))
    except zlib.error:
        return 0


def png_ancillary_excess(data: bytes) -> Optional[str]:
    """Why a PNG carries more ancillary data than the console accepts, or
    None when it is within every bound (the PNG_* limits above).

    The chunks are walked as a reader walks them, by their lengths, from the
    signature to IEND or to where the file stops making sense; nothing here
    judges whether the file is a well-formed PNG. A chunk is counted with
    the length it declares. Compressed text and the profile are inflated
    only when everything stored is within its bounds, and never past the
    bound on what they inflate to."""
    chunks = stored = texts = text_bytes = profiles = 0
    expanding = []      # (compressed, bytes) of each text chunk and profile, in order
    offset = len(_PNG_SIGNATURE)
    while offset + 8 <= len(data):
        length, kind = struct.unpack(">I4s", data[offset:offset + 8])
        if length > 0x7FFFFFFF or kind == b"IEND":
            break
        if kind[0] & 0x20:      # ancillary: a lowercase first letter
            body = data[offset + 8:offset + 8 + length]
            chunks += 1
            stored += length
            if kind in (b"tEXt", b"zTXt", b"iTXt"):
                texts += 1
                text_bytes += length
                # keyword, NUL, then: zTXt a method byte and the stream; iTXt
                # a flag, a method, two more NUL-ended strings and the text
                end = body.find(b"\0")
                if kind == b"zTXt" and end >= 0:
                    expanding.append((True, body[end + 2:]))
                elif kind == b"iTXt" and end >= 0 and body[end + 1:end + 2] not in (b"", b"\0"):
                    text = body[end + 3:].split(b"\0", 2)
                    expanding.append((True, text[2] if len(text) == 3 else b""))
                else:
                    expanding.append((False, body))
            elif kind == b"iCCP":
                profiles += 1
                end = body.find(b"\0")
                expanding.append((True, body[end + 2:] if end >= 0 else b""))
        offset += 12 + length
    if chunks > PNG_ANCILLARY_MAX_CHUNKS:
        return f"{chunks} bloques auxiliares; máximo {PNG_ANCILLARY_MAX_CHUNKS} (guárdala sin metadatos)"
    if stored > PNG_ANCILLARY_MAX_BYTES:
        return f"{stored} bytes en bloques auxiliares; máximo {PNG_ANCILLARY_MAX_BYTES} (guárdala sin metadatos)"
    if texts > PNG_TEXT_MAX_CHUNKS:
        return f"{texts} bloques auxiliares de texto; máximo {PNG_TEXT_MAX_CHUNKS} (guárdala sin metadatos)"
    if text_bytes > PNG_TEXT_MAX_BYTES:
        return f"{text_bytes} bytes en bloques auxiliares de texto; máximo {PNG_TEXT_MAX_BYTES} (guárdala sin metadatos)"
    if profiles > PNG_PROFILE_MAX_CHUNKS:
        return f"{profiles} bloques auxiliares de perfil de color; máximo {PNG_PROFILE_MAX_CHUNKS}"
    expanded = 0
    for compressed, content in expanding:
        expanded += _inflated_size(content, PNG_EXPANDED_MAX_BYTES - expanded) if compressed else len(content)
        if expanded > PNG_EXPANDED_MAX_BYTES:
            return (f"el texto y el perfil de color de sus bloques auxiliares se expanden a más de "
                    f"{PNG_EXPANDED_MAX_BYTES} bytes (guárdala sin metadatos)")
    return None


# The same path rules for the files a Shape package names (shape.py).
safe_path = _safe_path

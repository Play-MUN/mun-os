"""What a unit of a directory save may be (docs/saves.md): the declaration
a card makes of its saves, checked again before any of it becomes a path;
the completeness check of each unit and how far one may inflate; and the
generation of a card, which names the format of its saves.

Nothing here keeps state, writes a line or touches a file: every function
answers from what it is given. The launcher asks, and what it does with
the answers (the capture, the payload, the session) is its own."""
import re
import zlib
from typing import Optional
from xml.parsers import expat

# Save envelope formats by the card's naming generation (docs/game-cards.md), as the
# card service validated it: "earlier" for cards with neptune.toml, "mun" for
# cards with mun.toml. A session record without it is from before and is earlier.
SAVE_FORMATS = {"earlier": "neptune-save/1", "mun": "mun-save/1"}


def card_naming(record: dict) -> str:
    """The generation a session or its record names; any other value is read
    as earlier, as a record from before the generations is. Never raises:
    a record is read to close what it describes."""
    naming = record.get("naming")
    return naming if isinstance(naming, str) and naming in SAVE_FORMATS else "earlier"


def launch_naming(info: dict) -> str:
    """The generation of a card about to be launched, as the card service
    described it. A description without one is from before the generations,
    so earlier. Any other value is refused (ValueError): the card service
    only ever says one of the two, and guessing would give the game's saves
    a format the card does not keep."""
    if "naming" not in info:
        return "earlier"
    naming = info["naming"]
    if isinstance(naming, str) and naming in SAVE_FORMATS:
        return naming
    raise ValueError(f"naming {str(naming)[:80]!r}")


UNIT_CHECKS = ("zlib-xml", "zlib", "xml", "any")
DIRECTORY_SAVES_MAX_BYTES = 8 * 1024 * 1024   # the card format's ceiling (validator)
MAX_UNIT_FILES = 64                           # the card service's ceiling per snapshot
SAVE_DIRECTORY_SEGMENTS = 8                   # folders in saves.directory; the validator refuses more
# How far a unit may inflate and still be a save. The launcher inflates every
# unit of every capture on its own loop, so the work is bounded twice: by a
# multiple of what the card declared for all its saves, and absolutely. XML
# is also read in full, so it has a bound of its own. The figures leave a
# wide margin over what was measured from an engine: saves of a few hundred
# KiB of XML, and a thumbnail of 4 MiB that inflates five times, or over a
# thousand times when the picture is black.
INFLATE_LIMIT = 64 * 1024 * 1024
INFLATE_FACTOR = 64
XML_INFLATE_LIMIT = 16 * 1024 * 1024
_SEGMENT = re.compile(r"[A-Za-z0-9._-]{1,128}")
_UNIT_PATTERN = re.compile(r"[A-Za-z0-9._*-]{1,64}")


def directory_saves_spec(info: dict) -> Optional[dict]:
    """The card's directory-save declaration, re-checked; None for a card without one.

    The card service validated the manifest already; the launcher checks the
    shape again before any of it becomes a path, like the content grant."""
    if not info.get("saves_directory"):
        return None
    directory, units, checks, max_bytes = (info.get("saves_directory"), info.get("saves_units"),
                                           info.get("saves_checks"), info.get("saves_max_bytes"))
    segments = directory.split("/") if isinstance(directory, str) else []
    if not segments or len(segments) > SAVE_DIRECTORY_SEGMENTS or any(not _SEGMENT.fullmatch(p) or p in (".", "..") for p in segments):
        raise ValueError(f"saves.directory {str(directory)[:80]!r}")
    if not isinstance(units, list) or not isinstance(checks, list) or not 1 <= len(units) <= 8 or len(units) != len(checks) \
            or any(not isinstance(u, str) or not _UNIT_PATTERN.fullmatch(u) for u in units) \
            or any(c not in UNIT_CHECKS for c in checks):
        raise ValueError("saves.units / saves.checks")
    if not isinstance(max_bytes, int) or isinstance(max_bytes, bool) or not 1024 <= max_bytes <= DIRECTORY_SAVES_MAX_BYTES:
        raise ValueError(f"saves.max_bytes {max_bytes!r}")
    return {"directory": directory, "units": list(units), "checks": list(checks), "max_bytes": max_bytes,
            "card_id": info.get("id"), "naming": card_naming(info)}


def inflate_limit(max_bytes: int) -> int:
    """How far a unit may inflate on a card that declares `max_bytes` for its saves."""
    return min(INFLATE_LIMIT, INFLATE_FACTOR * max_bytes)


_XML_SPACE = re.compile(rb"[ \t\n\r\x0b\x0c]*")


# Units checked together share a budget of a few units' limit: each one may
# still inflate to the whole limit, but a payload of many small zlib bombs
# costs a few limits, not one each (64 units of 64 MiB were 4 GiB to inflate).
INFLATE_TOTAL_FACTOR = 4


INFLATING_CHECKS = ("zlib", "zlib-xml")


def inflate_share(limit: int, units: int) -> int:
    """How far each of `units` units checked together by inflating them
    (INFLATING_CHECKS; the others take no share) may inflate."""
    return min(limit, INFLATE_TOTAL_FACTOR * limit // max(units, 1))


def unit_check(check: str, data: bytes, limit: int = INFLATE_LIMIT) -> Optional[str]:
    """Why `data` is not one complete unit under `check` (docs/saves.md), or
    None. `limit` is how far it may inflate (inflate_limit()). Never raises
    for what `data` holds, and its memory is bounded by the limits: the
    inflated bytes of an XML unit once, of any other unit a step at a time."""
    if check == "any":
        return None
    if check in ("zlib", "zlib-xml"):
        if check == "zlib-xml":
            limit = min(limit, XML_INFLATE_LIMIT)
        # Inflate in bounded steps and keep the output only when XML follows:
        # a thumbnail inflates to 4 MiB and is checked for its end marker only.
        inflater, pending, total, parts = zlib.decompressobj(), data, 0, []
        try:
            while True:
                chunk = inflater.decompress(pending, 1 << 20)
                total += len(chunk)
                if total > limit:
                    return "se descomprime más allá del límite"
                if check == "zlib-xml":
                    parts.append(chunk)
                pending = inflater.unconsumed_tail
                if inflater.eof or (not chunk and not pending):
                    break
        except zlib.error as exc:
            return f"no es un flujo zlib válido ({exc})"
        if not inflater.eof:
            return "el flujo zlib está incompleto (escritura a medias)"
        if inflater.unused_data:
            return "hay datos después del flujo zlib"
        if check == "zlib":
            return None
        data = b"".join(parts)
        del parts
    # The document is read where it lies, by position: no second copy of it.
    # Some engines write their XML with the C string terminator (measured on
    # one: a NUL at the very end); their own loaders stop there, so one final
    # NUL is not part of the document. A NUL anywhere else still fails the parse.
    end = len(data) - 1 if data.endswith(b"\0") else len(data)
    # Some games' files have several top-level elements: they are wrapped in
    # one root, after the XML declaration if there is one (it must stay first).
    start = 3 if data.startswith(b"\xef\xbb\xbf") else 0
    whitespace = _XML_SPACE.match(data, start, end)
    declared = whitespace.end() if whitespace else start
    body = start
    if data.startswith(b"<?xml", declared, end):
        body = data.find(b"?>", declared, end) + 2
        if body < 2:
            return "declaración XML incompleta"
    if data.find(b"<!DOCTYPE", body, end) >= 0 or data.find(b"<!ENTITY", body, end) >= 0:
        return "XML con declaraciones no admitidas"
    # Well-formedness only: the parser is given no handlers, so it builds
    # nothing (a document tree of a unit made of millions of empty elements
    # took gigabytes), and with the document inside a root element of ours
    # no document type can be declared, so there are no entities to expand.
    view, parser = memoryview(data), expat.ParserCreate(None, "}")
    try:
        for piece in (view[:start], view[declared:body] if body > start else b"", b"<mun-unit>", view[body:end]):
            parser.Parse(piece, False)
        parser.Parse(b"</mun-unit>", True)
    except expat.ExpatError as exc:
        return f"XML incompleto o dañado ({exc})"
    except (LookupError, ValueError) as exc:
        # The declaration names an encoding the parser cannot read: it knows
        # UTF-8, US-ASCII and ISO-8859-1 itself and takes any other
        # single-byte encoding from Python's codecs; a name they do not have
        # is a LookupError there and a multibyte encoding (Shift-JIS, EUC-JP)
        # a ValueError. Such a unit cannot be shown to be complete. (UTF-16,
        # which the parser also knows, never gets this far: the unit is
        # checked inside a root element written in ASCII, so it is malformed.)
        return f"codificación XML no admitida ({exc})"
    return None

"""The behaviour case `save_units`: what the launcher accepts as the
declaration of a card's directory saves and as one complete unit of them,
and what the generation of a card makes of a session.

Three things are observed. The declaration, with one field at a time put
wrong, and what comes back or is refused. Every completeness check over
documents that are whole, cut short, damaged, in encodings the parser has
and has not, and over streams that inflate up to a limit and one byte
beyond it: the verdict, each step of the inflation with the bound it was
given, and what the parser was handed. And the generation: the format of
its saves and the environment a game of each generation is started with.

`observe_save_units(service)` is given the tree's launcher module and
reads every function as the launcher's code holds it (the module itself
or, for what only another of its modules uses, that one), and every
figure from the module that defines the function that uses it."""
import sys
import zlib
from pathlib import Path
from typing import Callable, Dict, List, Optional


def _held(service, name: str):
    """What the service's code holds under `name`: the launcher module's
    own binding or, for a name only another module of the launcher uses,
    that module's. Every module of the service's directory that binds the
    name must hold the same thing, or there is no one answer."""
    if hasattr(service, name):
        return getattr(service, name)
    folder = Path(service.__file__).resolve().parent
    held = [getattr(module, name) for module in list(sys.modules.values())
            if hasattr(module, name) and getattr(module, "__file__", None) and Path(module.__file__).resolve().parent == folder]
    if not held or any(other is not held[0] for other in held):
        raise SystemExit(f"{name}: held by {len(held)} module(s) of the service, not as one thing")
    return held[0]


def _home_of(service, name: str):
    """The module that defines the function the service holds under `name`:
    where that function reads its figures and the libraries it calls."""
    return sys.modules[_held(service, name).__module__]


def _outcome(call: Callable) -> dict:
    try:
        return {"returned": call()}
    except Exception as exc:       # noqa: BLE001 - what is raised is what is observed
        return {"raised": type(exc).__name__, "message": str(exc)}


# ---------------------------------------------------------------- the declaration

def _declared() -> dict:
    """A card's record as the card service gives it, with directory saves."""
    return {"id": "mun.keeper", "naming": "mun", "version": "0.1.0", "saves_directory": "work/saves",
            "saves_units": ["slot-*.sav", "thumb.bin"], "saves_checks": ["zlib-xml", "any"], "saves_max_bytes": 1 << 20}


def _declarations(service) -> Dict[str, dict]:
    home = _home_of(service, "directory_saves_spec")
    ceiling = home.DIRECTORY_SAVES_MAX_BYTES
    wrong = {
        "as declared": {},
        "no directory": {"saves_directory": None},
        "an empty directory": {"saves_directory": ""},
        "a directory that is not text": {"saves_directory": ["work"]},
        "a directory of one segment": {"saves_directory": "saves"},
        "eight segments": {"saves_directory": "/".join("abcdefgh")},
        "nine segments": {"saves_directory": "/".join("abcdefghi")},
        "a segment of 128 characters": {"saves_directory": "a" * 128},
        "a segment of 129 characters": {"saves_directory": "a" * 129},
        "the directory above": {"saves_directory": "work/../saves"},
        "the directory itself": {"saves_directory": "work/./saves"},
        "a directory from the root": {"saves_directory": "/work/saves"},
        "a directory ended by a slash": {"saves_directory": "work/saves/"},
        "a directory with a space": {"saves_directory": "work/my saves"},
        "a directory with a pattern": {"saves_directory": "work/*"},
        "a directory with a NUL": {"saves_directory": "work/sa\0ves"},
        "a directory ended by a new line": {"saves_directory": "work/saves\n"},
        "units that are not a list": {"saves_units": "slot-*.sav", "saves_checks": ["zlib"]},
        "units as a tuple": {"saves_units": ("a.sav", "b.sav")},
        "no unit": {"saves_units": [], "saves_checks": []},
        "eight units": {"saves_units": [f"u{n}.sav" for n in range(8)], "saves_checks": ["any"] * 8},
        "nine units": {"saves_units": [f"u{n}.sav" for n in range(9)], "saves_checks": ["any"] * 9},
        "a unit that is not text": {"saves_units": ["a.sav", 7]},
        "a unit of 64 characters": {"saves_units": ["a" * 64, "b.sav"]},
        "a unit of 65 characters": {"saves_units": ["a" * 65, "b.sav"]},
        "a unit in a directory": {"saves_units": ["slots/a.sav", "b.sav"]},
        "a unit with a question mark": {"saves_units": ["slot-?.sav", "b.sav"]},
        "an empty unit": {"saves_units": ["", "b.sav"]},
        "a unit named as the directory above": {"saves_units": ["..", "b.sav"]},
        "one check too few": {"saves_checks": ["zlib-xml"]},
        "checks that are not a list": {"saves_checks": "zlib-xml"},
        "a check nobody knows": {"saves_checks": ["zlib-xml", "gzip"]},
        "a check that is not text": {"saves_checks": ["zlib-xml", None]},
        **{f"the check {check}": {"saves_units": ["a.sav"], "saves_checks": [check]} for check in home.UNIT_CHECKS},
        "1023 bytes": {"saves_max_bytes": 1023},
        "1024 bytes": {"saves_max_bytes": 1024},
        "the format's ceiling": {"saves_max_bytes": ceiling},
        "one byte over the ceiling": {"saves_max_bytes": ceiling + 1},
        "no size": {"saves_max_bytes": None},
        "a size that is true": {"saves_max_bytes": True},
        "a size with a fraction": {"saves_max_bytes": 4096.0},
        "a size as text": {"saves_max_bytes": "4096"},
        "a card of the earlier generation": {"naming": "earlier"},
        "a card that names no generation": {"naming": None},
        "a card of a generation nobody knows": {"naming": "later"},
        "a card without an id": {"id": None},
    }
    records = {}
    for told, change in wrong.items():
        info = {**_declared(), **change}
        record = _outcome(lambda info=info: _held(service, "directory_saves_spec")(info))
        if isinstance(record.get("returned"), dict):
            # The lists are the launcher's own afterwards, not the record's.
            record["its own lists"] = [record["returned"][key] is not info["saves_" + key] for key in ("units", "checks")]
        records[f"declaration: {told}"] = record
    records["declaration: a card with no directory saves"] = _outcome(lambda: _held(service, "directory_saves_spec")({"id": "mun.collect"}))
    return records


# ---------------------------------------------------------------- the checks

class _Inflater:
    """One inflation, each step of it recorded: what it was given, the
    bound on what it might return, and what it returned."""

    def __init__(self, steps: list):
        self._real, self._steps = zlib.decompressobj(), steps

    def decompress(self, data, max_length=0):
        out = self._real.decompress(data, max_length)
        self._steps.append(["inflate", len(data), max_length, len(out)])
        return out

    def __getattr__(self, name):
        return getattr(self._real, name)


class _Zlib:
    def __init__(self, steps: list):
        self._steps, self.error = steps, zlib.error

    def decompressobj(self, *arguments, **options):
        if arguments or options:
            self._steps.append(["inflater", [repr(value) for value in arguments], sorted(options)])
        return _Inflater(self._steps)


class _Parser:
    """The parser a unit is read by: how it was made, what was set on it
    and the pieces it was handed."""

    def __init__(self, real, steps: list):
        object.__setattr__(self, "_real", real)
        object.__setattr__(self, "_steps", steps)

    def Parse(self, data, final=False):
        self._steps.append(["parse", len(data), bool(final)])
        return self._real.Parse(data, final)

    def __setattr__(self, name, value):
        self._steps.append(["set", name])
        setattr(self._real, name, value)

    def __getattr__(self, name):
        return getattr(self._real, name)


class _Expat:
    def __init__(self, real, steps: list):
        self._real, self._steps, self.ExpatError = real, steps, real.ExpatError

    def ParserCreate(self, *arguments, **options):
        self._steps.append(["parser", [repr(value) for value in arguments], sorted(options)])
        return _Parser(self._real.ParserCreate(*arguments, **options), self._steps)


def _counted(steps: list) -> list:
    """The steps with a run of equal ones written once, and how many."""
    counted: List[list] = []
    for step in steps:
        if counted and counted[-1][0] == step:
            counted[-1][1] += 1
        else:
            counted.append([step, 1])
    return counted


def _verdict(service, check: str, data: bytes, *limit: int) -> dict:
    home, steps = _home_of(service, "unit_check"), []
    kept = home.zlib, home.expat
    home.zlib, home.expat = _Zlib(steps), _Expat(home.expat, steps)
    try:
        record = _outcome(lambda: _held(service, "unit_check")(check, data, *limit))
    finally:
        home.zlib, home.expat = kept
    return {**record, "steps": _counted(steps)}


def _documents() -> Dict[str, bytes]:
    return {
        "a document": b"<save><flag a='1'/><pos x='4' y='4'/></save>\n",
        "two elements side by side": b"<flag a='1'/><pos x='4' y='4'/>",
        "a declaration": b"<?xml version='1.0' encoding='UTF-8'?>\n<save/>",
        "a declaration and two elements": b"<?xml version='1.0'?><a/><b/>",
        "white space before the declaration": b" \n<?xml version='1.0'?><save/>",
        "a byte order mark": b"\xef\xbb\xbf<save/>",
        "a byte order mark and a declaration": b"\xef\xbb\xbf<?xml version='1.0'?><save/>",
        "ended by one NUL": b"<save/>\0",
        "ended by two NULs": b"<save/>\0\0",
        "a NUL inside": b"<save>\0</save>",
        "nothing": b"",
        "white space only": b" \n\t",
        "one NUL only": b"\0",
        "cut short inside a tag": b"<save><flag a='1'",
        "an element left open": b"<save><flag a='1'/>",
        "a closing tag with nothing open": b"</save>",
        "the wrapper's own tags": b"</mun-unit><mun-unit>",
        "a document type": b"<!DOCTYPE save><save/>",
        "a document type after an element": b"<save/><!DOCTYPE save>",
        "an entity declared": b"<save><!ENTITY x 'y'></save>",
        "an entity used that nobody declared": b"<save>&x;</save>",
        "a declaration never closed": b"<?xml version='1.0'",
        "a declaration after an element": b"<save/><?xml version='1.0'?>",
        "an encoding nobody knows": b"<?xml version='1.0' encoding='x-none'?><save/>",
        "Shift-JIS": b"<?xml version='1.0' encoding='Shift_JIS'?><save/>",
        "Latin-1 with its letters": b"<?xml version='1.0' encoding='ISO-8859-1'?><save n='\xf1'/>",
        "Windows-1252 with its letters": b"<?xml version='1.0' encoding='windows-1252'?><save n='\x80'/>",
        "bytes that are not UTF-8": b"<save n='\xff'/>",
        "UTF-16": "<save/>".encode("utf-16"),
        "text that is no document": b"saved at dawn",
        "every byte": bytes(range(256)),
        "a namespace nobody declared": b"<s:save/>",
        "many empty elements": b"<s>" + b"<e/>" * 50000 + b"</s>",
    }


def _spaced(size: int) -> bytes:
    """A document of exactly `size` bytes."""
    return b"<s>" + b" " * (size - 7) + b"</s>"


def _streams(document: bytes) -> Dict[str, bytes]:
    whole = zlib.compress(document)
    gzip = zlib.compressobj(wbits=31)
    raw = zlib.compressobj(wbits=-15)
    return {
        "the document as it is, not deflated": document,
        "a stream without its last three bytes": whole[:-3],
        "half a stream": whole[:len(whole) // 2],
        "the first two bytes of a stream": whole[:2],
        "a stream and one byte more": whole + b"x",
        "two streams": whole + whole,
        "an empty stream": zlib.compress(b""),
        "nothing": b"",
        "a gzip stream": gzip.compress(document) + gzip.flush(),
        "deflate without the zlib header": raw.compress(document) + raw.flush(),
        "a stream with a byte changed": whole[:len(whole) // 2] + bytes([whole[len(whole) // 2] ^ 0x55]) + whole[len(whole) // 2 + 1:],
    }


def _checks(service) -> Dict[str, dict]:
    home = _home_of(service, "unit_check")
    records, documents = {}, _documents()
    for told, document in documents.items():
        records[f"xml: {told}"] = _verdict(service, "xml", document)
        records[f"zlib-xml: {told}, deflated"] = _verdict(service, "zlib-xml", zlib.compress(document))
    for told in ("a document", "cut short inside a tag", "every byte", "nothing"):
        records[f"zlib: {told}, deflated"] = _verdict(service, "zlib", zlib.compress(documents[told]))
        records[f"any: {told}"] = _verdict(service, "any", documents[told])
        records[f"a check nobody knows: {told}"] = _verdict(service, "gzip", documents[told])
    for told, stream in _streams(documents["a document"]).items():
        for check in ("zlib", "zlib-xml"):
            records[f"{check}: {told}"] = _verdict(service, check, stream)
    # Up to a limit and one byte beyond it: the limit given, the one a
    # document has of its own, and the one a call that gives none has.
    step = 1 << 20
    for check in ("zlib", "zlib-xml"):
        for size in (999, 1000, 1001):
            records[f"{check}: {size} bytes within a limit of 1000"] = _verdict(service, check, zlib.compress(_spaced(size)), 1000)
        records[f"{check}: a document within a limit of nothing"] = _verdict(service, check, zlib.compress(documents["a document"]), 0)
        records[f"{check}: an empty stream within a limit of nothing"] = _verdict(service, check, zlib.compress(b""), 0)
        for size in (step - 1, step, step + 1, 3 * step + 5):
            records[f"{check}: {size} bytes, in steps"] = _verdict(service, check, zlib.compress(_spaced(size)), 4 * step)
    for size in (home.XML_INFLATE_LIMIT, home.XML_INFLATE_LIMIT + 1):
        for check in ("zlib", "zlib-xml"):
            records[f"{check}: {size} bytes within the widest limit"] = _verdict(service, check, zlib.compress(_spaced(size)), home.INFLATE_LIMIT)
    for size in (home.INFLATE_LIMIT, home.INFLATE_LIMIT + 1):
        records[f"zlib: {size} bytes and no limit given"] = _verdict(service, "zlib", zlib.compress(bytes(size)))
    records["zlib-xml: one byte over a document's limit and no limit given"] = _verdict(
        service, "zlib-xml", zlib.compress(_spaced(home.XML_INFLATE_LIMIT + 1)))
    return records


def _limits(service) -> Dict[str, dict]:
    homes = {name: _home_of(service, name) for name in ("directory_saves_spec", "inflate_limit", "inflate_share", "unit_check", "card_naming")}
    figures: Dict[str, Optional[str]] = {}
    for name, user in (("UNIT_CHECKS", "directory_saves_spec"), ("DIRECTORY_SAVES_MAX_BYTES", "directory_saves_spec"),
                       ("INFLATE_LIMIT", "inflate_limit"), ("INFLATE_FACTOR", "inflate_limit"),
                       ("INFLATE_TOTAL_FACTOR", "inflate_share"), ("XML_INFLATE_LIMIT", "unit_check"),
                       ("SAVE_FORMATS", "card_naming")):
        figures[name] = repr(getattr(homes[user], name))
    # Used by the launcher's capture, wherever they are written.
    for name in ("MAX_UNIT_FILES", "INFLATING_CHECKS"):
        figures[name] = repr(_held(service, name))
    sizes = (0, 1, 1024, 1 << 20, 1 << 20 | 1, 8 << 20, 1 << 40)
    limit = homes["inflate_limit"].INFLATE_LIMIT
    return {
        "limits: the figures": figures,
        "limits: how far a unit may inflate, by what the card declared": {
            str(size): _outcome(lambda size=size: _held(service, "inflate_limit")(size)) for size in sizes},
        "limits: the share of units checked together": {
            f"{given} among {units}": _outcome(lambda given=given, units=units: _held(service, "inflate_share")(given, units))
            for given in (0, 1000, 1 << 20, limit) for units in (0, 1, 3, 4, 5, 64)},
    }


# ---------------------------------------------------------------- the generation

def _generations(service) -> Dict[str, dict]:
    named = {"mun": {"naming": "mun"}, "earlier": {"naming": "earlier"}, "no generation named": {},
             "a generation nobody knows": {"naming": "later"}, "no generation at all": {"naming": None},
             "a generation that is a number": {"naming": 1}, "a generation that is a list": {"naming": ["mun"]}}
    records = {f"generation: {told}": _outcome(lambda record=record: _held(service, "card_naming")(record)) for told, record in named.items()}
    dest = Path("/run/mun/launch/s1")
    for profile in sorted(_held(service, "PROFILES")):
        for told in ("mun", "earlier", "no generation named", "a generation nobody knows"):
            for saved, saves in (("saved by its own request", None), ("saved by the console", {"directory": "work/saves"})):
                session = {**named[told], "card_id": "mun.keeper", "version": "0.1.0", "display": "1280x720",
                           "content": {"root": "content"}, "saves": saves}
                records[f"environment: {profile}, {told}, {saved}"] = _outcome(
                    lambda session=session, profile=profile: _held(service, "unit_environment")(profile, "s1", session, dest))
    return records


def observe_save_units(service) -> dict:
    records: dict = {}
    records.update(_declarations(service))
    records.update(_checks(service))
    records.update(_limits(service))
    records.update(_generations(service))
    return records

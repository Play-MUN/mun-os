"""Bound JSON before decoding input from the shell, a game or the card service."""

import json
from typing import Any

# Largest line accepted from cardd's feed, its newline included: the budget
# cardd holds to when it serializes (a 1 MiB cover as base64 plus metadata),
# and the shell on receipt (services/mun-shell/src/lineframes.h). A longer
# line means the peer is not speaking the protocol; the feed is reconnected.
MAX_FRAME_BYTES = 2 * 1024 * 1024
# Deepest nesting of arrays and objects accepted in JSON the launcher did not
# write (a game's request, the shell's, a card's save envelope). The parser
# recurses once per level, and so does everything that later walks the value,
# here and in the card service; nothing the console exchanges comes near this.
JSON_MAX_DEPTH = 64


class FrameTooLarge(Exception):
    """A line, finished or not, exceeded the reader's limit.

    `messages` holds the whole lines that came before it and were not yet
    handed out, in order. Whoever reads acts on them, once, and then drops
    the connection: what a peer said before it broke the protocol is the
    same whether it arrived in the read that held the long line or in the
    one before."""

    def __init__(self, text: str, messages: "list[dict[str, Any]] | None" = None):
        super().__init__(text)
        self.messages: list[dict[str, Any]] = messages or []


_JSON_BRACES = bytes.maketrans(b"{}", b"[]")
_JSON_NOT_STRUCTURE = bytes(byte for byte in range(256) if byte not in b'[]{}"')


def json_too_deep(raw: bytes, limit: int = JSON_MAX_DEPTH) -> bool:
    """Whether UTF-8 `raw` nests arrays and objects deeper than `limit`,
    decided without parsing it, in time and memory linear in its size. For
    text that is not JSON the answer covers the part a parser would read
    before refusing it."""
    if raw.count(b"[") + raw.count(b"{") <= limit:
        return False
    # Without escaped backslashes and then escaped quotes, every quote left
    # delimits a string; then only quotes and brackets (as one kind) are kept.
    marks = raw.replace(b"\\\\", b"").replace(b'\\"', b"").translate(_JSON_BRACES, _JSON_NOT_STRUCTURE)
    if b'"' in marks:
        # Drop what is inside strings, a bounded piece at a time: a line made
        # of quotes alone must not become a list as long as the line.
        outside, inside = [], False
        for start in range(0, len(marks), 1 << 20):
            pieces = marks[start : start + (1 << 20)].split(b'"')
            outside.append(b"".join(pieces[inside::2]))
            inside ^= not len(pieces) % 2
        marks = b"".join(outside)
    if b"[" * (limit + 1) in marks:
        return True
    # Each pass removes the innermost level of every group, so whatever is
    # left after `limit` passes is nested deeper, or never closes.
    for _ in range(limit):
        if not marks:
            return False
        marks = marks.replace(b"[]", b"")
    return bool(marks)


# A save envelope holds a few named fields and one entry of four per unit
# (docs/saves.md); everything big in it is a string. Commas and colons
# outside strings count its values: a few hundred in any envelope the console
# writes, millions in 16 MiB of tiny values that would parse into hundreds of
# megabytes of objects before anything could refuse them. The bound is the
# card tool's (mun_card.saves), which judges single-object envelopes too: as
# many values as that envelope's file bound (112 KiB) has room for.
ENVELOPE_MAX_SEPARATORS = 57344
_JSON_NOT_SEPARATOR = bytes(byte for byte in range(256) if byte not in b',:"')


def json_too_many_values(raw: bytes, limit: int = ENVELOPE_MAX_SEPARATORS) -> bool:
    """Whether `raw` holds more than `limit` commas and colons outside its
    strings, decided without parsing it, in time and memory linear in its size."""
    if raw.count(b",") + raw.count(b":") <= limit:
        return False
    marks = raw.replace(b"\\\\", b"").replace(b'\\"', b"").translate(None, _JSON_NOT_SEPARATOR)
    count, inside = 0, False
    for start in range(0, len(marks), 1 << 20):
        pieces = marks[start : start + (1 << 20)].split(b'"')
        count += sum(len(piece) for piece in pieces[inside::2])
        if count > limit:
            return True
        inside ^= not len(pieces) % 2
    return False


def parse_envelope(raw: bytes) -> Any:
    """parse_json for a save envelope from a card, refusing first, and
    cheaply, what holds far more values than an envelope can."""
    if json_too_many_values(raw):
        raise ValueError(f"more than {ENVELOPE_MAX_SEPARATORS} values")
    return parse_json(raw)


def parse_json(raw: bytes) -> Any:
    """json.loads for bytes the launcher did not write: UTF-8 only, and
    nesting beyond JSON_MAX_DEPTH is a ValueError like any other malformed
    text instead of a RecursionError somewhere inside the parser."""
    if json_too_deep(raw):
        raise ValueError(f"nested deeper than {JSON_MAX_DEPTH} levels")
    return json.loads(raw.decode("utf-8-sig"))


class LineReader:
    """Newline-delimited JSON from a stream, fed in whatever fragments arrive.
    A line that is not a JSON object within JSON_MAX_DEPTH is skipped; a line
    longer than `limit` bytes with its newline, finished or not, is a
    protocol break: FrameTooLarge, carrying the lines read before it. How
    the stream was cut into reads never decides which messages are acted on
    (the shell's reader, services/mun-shell/src/lineframes.h, does the same)."""

    def __init__(self, limit: int = MAX_FRAME_BYTES):
        self.buffer = bytearray()
        self.limit = limit

    def feed(self, data: bytes) -> list[dict[str, Any]]:
        self.buffer.extend(data)
        messages: list[dict[str, Any]] = []
        while True:
            newline = self.buffer.find(b"\n")
            if newline < 0:
                break
            if newline + 1 > self.limit:
                self.buffer.clear()
                raise FrameTooLarge(f"line over {self.limit} bytes", messages)
            line = bytes(self.buffer[:newline])
            del self.buffer[: newline + 1]
            try:
                message = parse_json(line)
            except ValueError:
                continue  # a malformed line is skipped, the stream stays in sync
            if isinstance(message, dict):
                messages.append(message)
        # With its newline still to come, a line already at the limit cannot
        # end within it.
        if len(self.buffer) >= self.limit:
            self.buffer.clear()
            raise FrameTooLarge(f"unfinished line over {self.limit} bytes", messages)
        return messages


def encode_line(message: dict[str, Any]) -> bytes:
    """One message as a line for the shell or a game. A title or a detail
    that came from a card or a game may hold half of a surrogate pair (JSON
    can spell one), which UTF-8 cannot carry: it is replaced, not raised.

    Nothing the launcher says comes near MAX_FRAME_BYTES, the longest line
    its readers take. One that did would make each of them drop the
    connection and ask again, to be told the same: it is not written
    (ValueError), and whoever sends says so."""
    line = (json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8", "replace")
    if len(line) > MAX_FRAME_BYTES:
        raise ValueError(f"a {message.get('type')} message of {len(line)} bytes exceeds {MAX_FRAME_BYTES}")
    return line

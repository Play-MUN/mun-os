"""The launcher as a client of the card service.

One request on the control socket and its one answer (`stage_via_cardd`:
staging an entry, a save, a release, a selection), and the two commands
that read a socket until they have what they came for (`release_card`,
which asks the running launcher; `card_records`, which reads the card
service's snapshot). What a silence means is decided here: a save that
was sent and not answered may still be written, and is said as
unanswered (`save_timeout`), never as failed (`save_failed`).

`PREPARE_TIMEOUT` and `SAVE_TIMEOUT` are how long an answer is waited
for. The session manager counts its own deadlines from the same two
values, so that it never gives up before the answer it waits for could
still arrive; they are defined here, once.

Nothing here keeps state between calls, raises to its caller for what
the other end does, or imports the launcher. `stage_via_cardd` answers
on a thread of its own, once, whatever happens; the commands print one
JSON line and return an exit status."""
import json
import os
import socket
import threading
from pathlib import Path
from typing import Callable, Iterator, List, Optional

from launch_frames import FrameTooLarge, LineReader

CARDD_SOCKET = Path(os.environ.get("MUN_CARDD_SOCKET", "/run/mun/cardd.sock"))
CARDD_CONTROL = Path(os.environ.get("MUN_CARDD_CONTROL_SOCKET", "/run/mun/cardd-control.sock"))
PREPARE_TIMEOUT = 20.0     # staging must finish within this
SAVE_TIMEOUT = 20.0                   # the card service must answer a save within this
# What a request that got no answer is said as, by its type: a save that
# reached the card service may still be written; a question about what the
# card holds left nothing known. Anything else is a preparation.
SILENCE = {"save": ("save_timeout", "El lector no respondió al guardado"),
           "save_state": ("save_state_failed", "El lector no dijo qué guarda la tarjeta")}


def stage_via_cardd(request: dict, reply: Callable[[dict], None]) -> None:
    """Ask cardd (root-only control socket) to copy the entry, write a save or
    release a card; the answer arrives on a thread."""
    # A save that reached the card service and was not answered may still
    # be written: that is said as unanswered (`save_timeout`), never as a
    # save that failed. One that could not be sent was not written.
    sent = False

    def work() -> None:
        nonlocal sent
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
                sock.settimeout(PREPARE_TIMEOUT if request.get("type") == "stage" else SAVE_TIMEOUT)
                sock.connect(str(CARDD_CONTROL))
                # Unescaped, as the card service measures a save and stores
                # it: escaped, every character outside ASCII became six bytes
                # and a save well inside its bound outgrew the service's line.
                sock.sendall((json.dumps(request, ensure_ascii=False) + "\n").encode("utf-8", "replace"))
                sent = True
                # One line, within the limit of any line of the card service
                # and of the depth every reader here holds to: an answer
                # that never ends is not gathered without bound.
                reader = LineReader()
                answers: List[dict] = []
                while not answers:
                    chunk = sock.recv(65536)
                    if not chunk:
                        break
                    answers = list(read_lines(reader, chunk))
            failure = SILENCE.get(str(request.get("type")), ("prepare_failed", "El lector no respondió a la preparación"))
            reply(answers[0] if answers else {"ok": False, "error": {"code": failure[0], "message": failure[1]}})
        except (OSError, ValueError, FrameTooLarge) as exc:
            code = "prepare_failed" if request.get("type") != "save" else "save_timeout" if sent else "save_failed"
            if request.get("type") == "save_state":
                code = SILENCE["save_state"][0]
            reply({"ok": False, "error": {"code": code, "message": "No se pudo hablar con el lector de tarjetas", "detail": str(exc)}})
    try:
        threading.Thread(target=work, name="stage", daemon=True).start()
    except RuntimeError as exc:
        # No thread to be had (a task or memory limit): the request is
        # answered as failed, as when the card service cannot be reached, so
        # that whoever asked clears its own state.
        code = "save_failed" if request.get("type") == "save" else "prepare_failed"
        reply({"ok": False, "error": {"code": code, "message": "No se pudo hablar con el lector de tarjetas", "detail": str(exc)}})


def read_lines(reader: LineReader, data: bytes) -> "Iterator[dict]":
    """The messages `data` completes, for a command that reads until it has
    its answer: those that came before a line over the limit are still
    handed out, and only then is the line's refusal raised."""
    try:
        messages, too_long = reader.feed(data), None
    except FrameTooLarge as exc:
        messages, too_long = exc.messages, exc
    yield from messages
    if too_long is not None:
        raise too_long


def release_for(request: dict) -> dict:
    """What the card service is asked for a client's release: the serial,
    and the insertion the client saw when it asked. The shell names it, so
    that a request delayed past a pull releases nothing put in since; a
    request without one (the command line's) is for whatever card of that
    serial is in the reader when the card service handles it."""
    asked = {"type": "release", "serial": request.get("serial")}
    insertion = request.get("insertion")
    if isinstance(insertion, str) and insertion:
        asked["insertion"] = insertion[:64]
    return asked


def release_card(serial: str, socket_path: Path, insertion: Optional[str] = None) -> int:
    """CLI for safe removal: ask the running launcher (which asks the card service)."""
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(SAVE_TIMEOUT + 5)
            sock.connect(str(socket_path))
            sock.sendall((json.dumps(release_for({"serial": serial, "insertion": insertion})) + "\n").encode("utf-8"))
            reader = LineReader()
            while True:
                data = sock.recv(65536)
                if not data:
                    print(json.dumps({"ok": False, "error": {"code": "no_reply", "message": "launcher closed the connection"}}))
                    return 1
                for message in read_lines(reader, data):
                    if message.get("type") == "released":
                        print(json.dumps(message))
                        return 0 if message.get("ok") else 1
    except (OSError, FrameTooLarge) as exc:
        print(json.dumps({"ok": False, "error": {"code": "launcher_unavailable", "message": str(exc)}}))
        return 1


CARD_RECORD_FIELDS = ("slot", "serial", "state", "insertion", "active", "device")


def card_records(cardd_socket: Path, timeout: float = 10.0) -> int:
    """CLI for the lab: print the card service's current records, one JSON line.

    It reads the snapshot cardd sends every client on connect and keeps only
    identity and state (no manifest, no cover). The lab's automatic unplugger
    uses it as the authority for "this insertion was released", instead of
    trusting a log line that may be old (the insertion token changes with
    every plug)."""
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(timeout)
            sock.connect(str(cardd_socket))
            reader = LineReader()
            while True:
                data = sock.recv(65536)
                if not data:
                    print(json.dumps({"ok": False, "error": {"code": "no_snapshot", "message": "card service closed the connection"}}))
                    return 1
                for message in read_lines(reader, data):
                    if message.get("type") == "snapshot":
                        cards = [{key: card.get(key) for key in CARD_RECORD_FIELDS}
                                 for card in message.get("cards", []) if isinstance(card, dict)]
                        print(json.dumps({"ok": True, "reader": message.get("reader"), "cards": cards}))
                        return 0
    except (OSError, FrameTooLarge) as exc:
        print(json.dumps({"ok": False, "error": {"code": "cardd_unavailable", "message": str(exc)}}))
        return 1

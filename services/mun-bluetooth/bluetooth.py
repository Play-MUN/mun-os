#!/usr/bin/env python3
"""mun-bluetooth: the console's Bluetooth controllers, for MUN Shell's
Settings › Controllers.

A fixed vocabulary, run by the shell through sudo under an exact sudoers
rule (services/mun-shell/deploy/mun-shell.sudoers), as the network's and the
clock's helpers are:

    mun-bluetooth state    the adapter and the devices paired with it (JSON)
    mun-bluetooth scan     look for devices for a few seconds; the controllers,
                           keyboards and mice found that are not paired yet
                           (JSON)
    mun-bluetooth pair     pair, trust and connect a device;
                           {"address": "AA:BB:CC:DD:EE:FF"} on standard input
    mun-bluetooth forget   forget a device; {"address": …} on standard input
    mun-bluetooth disconnect   disconnect a paired device and keep it away
                           until it is asked back; {"address": …}
    mun-bluetooth connect  let a device kept away come back, and call it;
                           {"address": …}
    mun-bluetooth release  let every device kept away come back (JSON: which)

Only what can drive the console is offered: a device that says it is a
controller, a keyboard or a mouse (`kind_of`). A computer, a phone, a
television or headphones in range are never listed.

A controller that is on connects again by itself the moment it is let: a
plain disconnection lasts a few seconds. `disconnect` therefore also sets
BlueZ's `Blocked` on the device, which refuses it until `connect` or
`release` clears it; the pairing is kept. The shell calls `release` when
nothing is left to drive the console, so a controller disconnected by hand
can never lock the player out.

BlueZ keeps the pairings (bluetoothd, /var/lib/bluetooth) and connects a
trusted controller again by itself when it wakes. This helper asks it over
D-Bus with busctl and reads busctl's typed answer, not its JSON: JSON has
no dictionary with integer keys, so busctl's JSON fails as a whole as soon
as one device in range advertises manufacturer data (`ManufacturerData`,
a{qv}), which phones and most other devices do. A scan is bluetoothctl's
(`--timeout N scan on`): BlueZ stops a discovery as soon as the client that
started it leaves, and busctl leaves at once. Devices found stay listed by
BlueZ for a while after it, so the one chosen can be paired; one that left
meanwhile is looked for again, briefly.

Pairing is Just Works, as controllers ask for. While it lasts, bluetoothctl
answers BlueZ's pairing questions, with no input and no output: BlueZ
refuses a pairing while nothing at all is registered to answer them, and
one it started of a device that asks no PIN or passkey it accepts by
itself, never asking. A device that wants a PIN or a passkey typed is
refused (66). Run by the shell it runs inside the shell's sandbox
and writes nothing itself: bluetoothd does. An address arrives on standard input, checked here before BlueZ sees
it.

Exit status: 0 done; 64 refused (a word or a value not accepted); 66 the
device refused to pair; 67 the device was not reached (not found, not in
pairing mode, or gone); 69 no Bluetooth adapter; 70 bluetoothd did not
answer. Standard library only.
"""

import contextlib
import itertools
import json
import os
import re
import subprocess
import sys
import threading
import time
from typing import Dict, Iterator, List, Tuple

BUSCTL = os.environ.get("MUN_BLUETOOTH_BUSCTL", "/usr/bin/busctl")
BLUETOOTHCTL = os.environ.get("MUN_BLUETOOTH_BLUETOOTHCTL", "/usr/bin/bluetoothctl")
SCAN_SECONDS = int(os.environ.get("MUN_BLUETOOTH_SCAN_SECONDS", "10"))
LOOK_AGAIN_SECONDS = int(os.environ.get("MUN_BLUETOOTH_LOOK_AGAIN_SECONDS", "6"))
PAIR_WAIT = int(os.environ.get("MUN_BLUETOOTH_PAIR_WAIT", "40"))
HANDLER_WAIT = float(os.environ.get("MUN_BLUETOOTH_HANDLER_WAIT", "5"))
INPUT_MAX = 1024

EXIT_USAGE = 64
EXIT_REFUSED = 66
EXIT_NOT_REACHED = 67
EXIT_NO_ADAPTER = 69
EXIT_NO_ANSWER = 70

ADDRESS = re.compile(r"[0-9A-F]{2}(?::[0-9A-F]{2}){5}")
NAME_MAX = 64


class Failure(Exception):
    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code


# ---------------------------------------------------------------- BlueZ

def busctl(*arguments: str, timeout: int = 10) -> str:
    done = subprocess.run([BUSCTL, "--system", f"--timeout={timeout}", *arguments],
                          stdin=subprocess.DEVNULL, capture_output=True, text=True)
    if done.returncode != 0:
        raise BusError(done.stderr.strip())
    return done.stdout


class BusError(Exception):
    """A D-Bus call that failed: BlueZ's own words (busctl prints them)."""


# busctl prints a call's answer as its signature, then its values, in the
# form its own command line takes (systemd's format_cmdline): an array as
# its count and then its elements; a variant as its signature and then its
# value; a struct or a dictionary entry as its fields; a string, an object
# path or a signature in double quotes, escaped as C does (\n, \t, \\,
# \", \' and the like; any other byte below 0x20 or from 0x7f in octal,
# \NNN); a boolean as true or false; a number in decimal. Every D-Bus type
# reads back, a dictionary with integer keys included.
NAMED_ESCAPES = {"a": 7, "b": 8, "f": 12, "n": 10, "r": 13, "t": 9, "v": 11, "\\": 92, '"': 34, "'": 39}
INTEGER_TYPES = set("ynqiuxth")


class Unreadable(Exception):
    """An answer not in busctl's form."""


def words_of(text: str) -> Iterator[Tuple[bool, str]]:
    """busctl's answer as words: (quoted, text), a quoted one unescaped."""
    i, end = 0, len(text)
    while i < end:
        if text[i].isspace():
            i += 1
        elif text[i] == '"':
            raw, i = bytearray(), i + 1
            while True:
                if i >= end:
                    raise Unreadable("a string with no end")
                char = text[i]
                if char == '"':
                    i += 1
                    break
                if char != "\\":
                    raw += char.encode("utf-8")
                    i += 1
                    continue
                escape = text[i + 1:i + 2]
                if escape in NAMED_ESCAPES:
                    raw.append(NAMED_ESCAPES[escape])
                    i += 2
                elif re.fullmatch(r"[0-7]{3}", text[i + 1:i + 4]) and int(text[i + 1:i + 4], 8) < 256:
                    raw.append(int(text[i + 1:i + 4], 8))
                    i += 4
                elif escape == "x" and re.fullmatch(r"[0-9a-fA-F]{2}", text[i + 2:i + 4]):
                    raw.append(int(text[i + 2:i + 4], 16))
                    i += 4
                else:
                    raise Unreadable(f"an unknown escape \\{escape}")
            yield True, raw.decode("utf-8", "replace")
        else:
            start = i
            while i < end and not text[i].isspace():
                i += 1
            yield False, text[start:i]


def types_of(signature: str) -> List[object]:
    """A signature as a list of types: a basic type is its letter, an array
    ("a", type), a struct ("(", [types]), a dictionary entry ("{", [key,
    value])."""
    def one(i: int) -> Tuple[object, int]:
        if i >= len(signature):
            raise Unreadable(f"the signature {signature!r} ends early")
        code = signature[i]
        if code == "a":
            inner, i = one(i + 1)
            return ("a", inner), i
        if code in "({":
            close, fields, i = ")" if code == "(" else "}", [], i + 1
            while i < len(signature) and signature[i] != close:
                field, i = one(i)
                fields.append(field)
            if i >= len(signature) or not fields or (code == "{" and len(fields) != 2):
                raise Unreadable(f"the signature {signature!r} is not well formed")
            return (code, fields), i + 1
        if code in INTEGER_TYPES or code in "bdsogv":
            return code, i + 1
        raise Unreadable(f"the signature {signature!r} has a type this helper does not read")
    out, i = [], 0
    while i < len(signature):
        kind, i = one(i)
        out.append(kind)
    return out


def value_of(kind: object, words: Iterator[Tuple[bool, str]]):
    """The next value of `kind` in busctl's words; a variant's value bare."""
    try:
        quoted, word = next(words)
    except StopIteration:
        raise Unreadable("the answer ends early")
    if isinstance(kind, tuple):
        code, inner = kind
        if code == "a":
            if quoted or not word.isdigit():
                raise Unreadable(f"an array's count is {word!r}")
            items = [value_of(inner, words) for _ in range(int(word))]
            entries = isinstance(inner, tuple) and inner[0] == "{"
            return dict(items) if entries else items
        # A struct or a dictionary entry has no word of its own: the word
        # read is its first field's, put back before the rest.
        fields = itertools.chain([(quoted, word)], words)
        return tuple(value_of(field, fields) for field in inner)
    if not isinstance(kind, str):
        raise Unreadable(f"a type this helper does not read: {kind!r}")
    if kind == "v":
        inner = types_of(word)
        if quoted or len(inner) != 1:
            raise Unreadable(f"a variant's signature is {word!r}")
        return value_of(inner[0], words)
    if kind in "sog":
        if not quoted:
            raise Unreadable(f"{word!r} is not a quoted string")
        return word
    if quoted:
        raise Unreadable(f"{word!r} is quoted where a {kind} was expected")
    if kind == "b":
        if word not in ("true", "false"):
            raise Unreadable(f"{word!r} is not a boolean")
        return word == "true"
    try:
        return float(word) if kind == "d" else int(word)
    except ValueError:
        raise Unreadable(f"{word!r} is not a number")


def answer_of(text: str) -> List[object]:
    """busctl's answer to a call: its values, in order."""
    words = words_of(text)
    try:
        quoted, signature = next(words)
    except StopIteration:
        return []
    if quoted:
        raise Unreadable("the answer does not start with its signature")
    values = [value_of(kind, words) for kind in types_of(signature)]
    if next(words, None) is not None:
        raise Unreadable("words after the answer's values")
    return values


def objects() -> Dict[str, dict]:
    """BlueZ's objects: {path: {interface: {property: value}}}, the values
    out of their variants."""
    try:
        text = busctl("call", "org.bluez", "/", "org.freedesktop.DBus.ObjectManager", "GetManagedObjects")
    except BusError as error:
        raise Failure(EXIT_NO_ANSWER, f"bluetoothd did not answer: {error}")
    try:
        answer = answer_of(text)
    except Unreadable as error:
        raise Failure(EXIT_NO_ANSWER, f"bluetoothd's answer could not be read: {error}")
    tree = answer[0] if answer and isinstance(answer[0], dict) else {}
    return {path: interfaces for path, interfaces in tree.items() if isinstance(interfaces, dict)}


def adapter(tree: Dict[str, dict]) -> Tuple[str, dict]:
    for path in sorted(tree):
        if "org.bluez.Adapter1" in tree[path]:
            return path, tree[path]["org.bluez.Adapter1"]
    raise Failure(EXIT_NO_ADAPTER, "no Bluetooth adapter")


def text_of(value) -> str:
    """A name as a person reads it: no control characters, not too long."""
    text = value if isinstance(value, str) else ""
    text = "".join(ch for ch in text if ch.isprintable())
    return text[:NAME_MAX]


def devices(tree: Dict[str, dict], under: str) -> List[dict]:
    found = []
    for path, interfaces in tree.items():
        props = interfaces.get("org.bluez.Device1")
        if props is None or not path.startswith(under + "/dev_"):
            continue
        address = props.get("Address", "")
        if not isinstance(address, str) or not ADDRESS.fullmatch(address):
            continue
        name = text_of(props.get("Name")) or text_of(props.get("Alias"))
        rssi = props.get("RSSI")
        found.append({"address": address, "name": name, "icon": text_of(props.get("Icon")), "kind": kind_of(props),
                      "paired": bool(props.get("Paired")), "connected": bool(props.get("Connected")),
                      "trusted": bool(props.get("Trusted")), "blocked": bool(props.get("Blocked")),
                      "signal": rssi if isinstance(rssi, int) else None})
    return found


# Bluetooth's class of device (Assigned Numbers, Baseband): the major class
# in bits 8-12, 5 a peripheral; in a peripheral's minor class, bit 6 a
# keyboard, bit 7 a pointing device, and bits 2-5 its kind, 1 a joystick
# and 2 a gamepad.
MAJOR_PERIPHERAL = 5
# Low Energy appearances (Assigned Numbers, Appearance Values): the HID
# category 0x03C0 and its keyboard, mouse, joystick and gamepad.
APPEARANCES = {0x03C1: "keyboard", 0x03C2: "mouse", 0x03C3: "controller", 0x03C4: "controller"}
ICONS = {"input-gaming": "controller", "input-keyboard": "keyboard", "input-mouse": "mouse"}


def kind_of(props: dict) -> str:
    """What a device says it is, of what can drive the console:
    "controller", "keyboard" or "mouse"; "" for anything else, and for a
    device that says nothing. BlueZ's icon is read first (it is made from
    the two values below), then the class of a classic device and the
    appearance of a Low Energy one."""
    icon = props.get("Icon")
    if isinstance(icon, str) and icon in ICONS:
        return ICONS[icon]
    cod = props.get("Class")
    if isinstance(cod, int) and not isinstance(cod, bool) and (cod >> 8) & 0x1F == MAJOR_PERIPHERAL:
        if (cod >> 2) & 0xF in (1, 2):
            return "controller"
        if cod & 0x40:
            return "keyboard"       # also a keyboard with a pointing device
        if cod & 0x80:
            return "mouse"
    appearance = props.get("Appearance")
    if isinstance(appearance, int) and not isinstance(appearance, bool):
        return APPEARANCES.get(appearance, "")
    return ""


def device_path(under: str, address: str) -> str:
    return f"{under}/dev_{address.replace(':', '_')}"


def look(seconds: int) -> None:
    """A discovery of `seconds`, bluetoothctl's own: it keeps BlueZ's
    discovery for as long as it runs."""
    done = subprocess.run([BLUETOOTHCTL, "--timeout", str(seconds), "scan", "on"], stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=seconds + 15)
    if done.returncode != 0:
        raise Failure(EXIT_NO_ANSWER, f"bluetoothctl scan: {done.stderr.strip() or done.returncode}")


@contextlib.contextmanager
def pairing_handler() -> Iterator[None]:
    """bluetoothctl as what answers BlueZ's pairing questions, by default
    and with no input and no output, for as long as a pairing lasts.

    BlueZ (5.82, measured on the Q6A) refuses a pairing while nothing is
    registered to answer its questions (bluetoothd logs that none is
    available for the request, and the pairing fails as Authentication
    Failed),
    even a Just Works one the console started, which it then accepts by
    itself without asking: something only has to be registered.
    NoInputNoOutput keeps pairing Just Works: a device that wants a PIN or
    a passkey typed still refuses. bluetoothctl registers once it reaches
    bluetoothd; `default-agent` makes it the one BlueZ turns to. Its output
    is read to the end on a thread, so it never stops on a full pipe while
    the pairing runs.
    """
    handler = subprocess.Popen([BLUETOOTHCTL, "--agent", "NoInputNoOutput"], stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    assert handler.stdin is not None and handler.stdout is not None
    heard = bytearray()
    lock = threading.Lock()

    def read(stream) -> None:
        while True:
            chunk = os.read(stream.fileno(), 4096)
            if not chunk:
                return
            with lock:
                heard.extend(chunk)

    reader = threading.Thread(target=read, args=(handler.stdout,), daemon=True)
    reader.start()

    def said(words: bytes) -> bool:
        deadline = time.monotonic() + HANDLER_WAIT
        while time.monotonic() < deadline:
            with lock:
                if words in heard:
                    return True
            if handler.poll() is not None and not reader.is_alive():
                break
            time.sleep(0.05)
        with lock:
            return words in heard

    try:
        if not said(b"Agent registered"):
            raise Failure(EXIT_NO_ANSWER, "bluetoothd did not register what answers pairing questions")
        handler.stdin.write(b"default-agent\n")
        handler.stdin.flush()
        if not said(b"Default agent request successful"):
            raise Failure(EXIT_NO_ANSWER, "bluetoothd did not take bluetoothctl as what answers pairing questions")
        yield
    finally:
        with contextlib.suppress(OSError):
            handler.stdin.write(b"quit\n")
            handler.stdin.close()
        try:
            handler.wait(timeout=5)
        except subprocess.TimeoutExpired:
            handler.kill()
            handler.wait()
        reader.join(timeout=1)


# -------------------------------------------------------------- requests

def read_address() -> str:
    raw = sys.stdin.buffer.read(INPUT_MAX + 1)
    if len(raw) > INPUT_MAX:
        raise Failure(EXIT_USAGE, "the request is too long")
    try:
        request = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise Failure(EXIT_USAGE, "the request is not JSON")
    if not isinstance(request, dict) or set(request) != {"address"} or not isinstance(request["address"], str) \
            or not ADDRESS.fullmatch(request["address"]):
        raise Failure(EXIT_USAGE, "the request is {\"address\": \"AA:BB:CC:DD:EE:FF\"}, in capitals")
    return request["address"]


def state() -> dict:
    try:
        tree = objects()
        path, props = adapter(tree)
    except Failure as failure:
        if failure.code in (EXIT_NO_ADAPTER, EXIT_NO_ANSWER):
            return {"adapter": False, "powered": False, "devices": []}
        raise
    paired = [d for d in devices(tree, path) if d["paired"]]
    paired.sort(key=lambda d: (not d["connected"], d["name"].lower(), d["address"]))
    return {"adapter": True, "powered": bool(props.get("Powered")), "devices": paired}


def powered_adapter() -> str:
    path, props = adapter(objects())
    if not props.get("Powered"):
        try:
            busctl("set-property", "org.bluez", path, "org.bluez.Adapter1", "Powered", "b", "true")
        except BusError as error:
            raise Failure(EXIT_NO_ANSWER, f"could not power the adapter on: {error}")
    return path


def scan() -> List[dict]:
    path = powered_adapter()
    look(SCAN_SECONDS)
    found = [d for d in devices(objects(), path) if not d["paired"] and d["name"] and d["kind"]]
    found.sort(key=lambda d: (d["signal"] is None, -(d["signal"] or 0), d["name"].lower()))
    return found


def outcome_of(error: BusError) -> int:
    words = str(error).lower()
    if any(w in words for w in ("authentication failed", "authentication rejected", "authentication canceled",
                                "authentication cancelled", "rejected")):
        return EXIT_REFUSED
    return EXIT_NOT_REACHED


def pair() -> dict:
    address = read_address()
    path = powered_adapter()
    device = device_path(path, address)
    tree = objects()
    if device not in tree:
        look(LOOK_AGAIN_SECONDS)
        tree = objects()
        if device not in tree:
            raise Failure(EXIT_NOT_REACHED, f"{address} was not found: is it in pairing mode?")
    props = tree[device].get("org.bluez.Device1", {})
    if not props.get("Paired"):
        with pairing_handler():
            try:
                busctl("call", "org.bluez", device, "org.bluez.Device1", "Pair", timeout=PAIR_WAIT)
            except BusError as error:
                if "already exists" not in str(error).lower():
                    raise Failure(outcome_of(error), f"{address} did not pair: {error}")
    # Trusted: BlueZ lets it connect again by itself, as a controller does
    # when it wakes.
    try:
        busctl("set-property", "org.bluez", device, "org.bluez.Device1", "Trusted", "b", "true")
    except BusError as error:
        raise Failure(EXIT_NO_ANSWER, f"could not trust {address}: {error}")
    connected = True
    try:
        busctl("call", "org.bluez", device, "org.bluez.Device1", "Connect", timeout=PAIR_WAIT)
    except BusError as error:
        if "already connected" not in str(error).lower():
            connected = False
    after = objects().get(device, {}).get("org.bluez.Device1") or props
    name = text_of(after.get("Name")) or text_of(after.get("Alias"))
    return {"address": address, "name": name, "paired": True, "connected": connected}


def forget() -> dict:
    address = read_address()
    tree = objects()
    path, _ = adapter(tree)
    device = device_path(path, address)
    if device not in tree:
        return {"address": address, "forgotten": False}
    try:
        busctl("call", "org.bluez", path, "org.bluez.Adapter1", "RemoveDevice", "o", device)
    except BusError as error:
        raise Failure(EXIT_NO_ANSWER, f"could not forget {address}: {error}")
    return {"address": address, "forgotten": True}


def set_blocked(device: str, address: str, blocked: bool) -> None:
    try:
        busctl("set-property", "org.bluez", device, "org.bluez.Device1", "Blocked", "b", "true" if blocked else "false")
    except BusError as error:
        raise Failure(EXIT_NO_ANSWER, f"could not {'keep' if blocked else 'let'} {address} "
                                      f"{'away' if blocked else 'back'}: {error}")


def paired_device(address: str) -> Tuple[str, dict]:
    """The object of a device paired with the console and its properties."""
    tree = objects()
    path, _ = adapter(tree)
    device = device_path(path, address)
    props = tree.get(device, {}).get("org.bluez.Device1")
    if props is None or not props.get("Paired"):
        raise Failure(EXIT_NOT_REACHED, f"{address} is not paired with the console")
    return device, props


def disconnect() -> dict:
    address = read_address()
    device, _ = paired_device(address)
    try:
        busctl("call", "org.bluez", device, "org.bluez.Device1", "Disconnect")
    except BusError as error:
        if "not connected" not in str(error).lower():
            raise Failure(EXIT_NO_ANSWER, f"could not disconnect {address}: {error}")
    # Without it a controller that is on is back within seconds.
    set_blocked(device, address, True)
    return {"address": address, "connected": False, "blocked": True}


def connect() -> dict:
    address = read_address()
    device, _ = paired_device(address)
    set_blocked(device, address, False)
    connected = True
    try:
        busctl("call", "org.bluez", device, "org.bluez.Device1", "Connect", timeout=PAIR_WAIT)
    except BusError as error:
        # Switched off or out of reach: it connects by itself when it wakes.
        if "already connected" not in str(error).lower():
            connected = False
    return {"address": address, "connected": connected, "blocked": False}


def release() -> dict:
    tree = objects()
    path, _ = adapter(tree)
    released = []
    for found in devices(tree, path):
        if found["paired"] and found["blocked"]:
            set_blocked(device_path(path, found["address"]), found["address"], False)
            released.append(found["address"])
    return {"released": sorted(released)}


USAGE = "usage: mun-bluetooth state | scan | pair | forget | disconnect | connect | release"


def main(argv: List[str]) -> int:
    words = argv[1:]
    try:
        if words == ["state"]:
            print(json.dumps(state()))
        elif words == ["scan"]:
            print(json.dumps(scan()))
        elif words == ["pair"]:
            print(json.dumps(pair()))
        elif words == ["forget"]:
            print(json.dumps(forget()))
        elif words == ["disconnect"]:
            print(json.dumps(disconnect()))
        elif words == ["connect"]:
            print(json.dumps(connect()))
        elif words == ["release"]:
            print(json.dumps(release()))
        else:
            print(f"mun-bluetooth: {USAGE}", file=sys.stderr)
            return EXIT_USAGE
    except Failure as failure:
        print(f"mun-bluetooth: {failure}", file=sys.stderr)
        return failure.code
    except subprocess.TimeoutExpired:
        print("mun-bluetooth: bluetoothctl did not end", file=sys.stderr)
        return EXIT_NO_ANSWER
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

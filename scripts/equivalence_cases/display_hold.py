"""The launcher's hold on the display: the code of a tree given a scripted
DRM device, and everything it asked of it.

`observe_display_hold(service)` is given the tree's launcher module and
returns what the comparison reads (scripts/equivalence.py)."""
import contextlib
import ctypes
import errno
import inspect
import io
import struct
from typing import Callable, Dict, List, Optional


# DRM as the kernel defines it (include/uapi/drm/drm.h, drm_mode.h): the
# request numbers and the layout of each argument. Written here from the
# kernel's headers, not read from either tree.
def _iowr(nr: int, size: int) -> int:
    return (3 << 30) | (size << 16) | (ord("d") << 8) | nr


MODEINFO = "<IHHHHHHHHHHIII32s"
DRM = {
    0x641E: ("SET_MASTER", None), 0x641F: ("DROP_MASTER", None),
    _iowr(0xA0, 64): ("GETRESOURCES", "<QQQQIIIIIIII"), _iowr(0xA1, 104): ("GETCRTC", "<QIIIIIII68s"),
    _iowr(0xA2, 104): ("SETCRTC", "<QIIIIIII68s"), _iowr(0xA6, 20): ("GETENCODER", "<IIIII"),
    _iowr(0xA7, 80): ("GETCONNECTOR", "<QQQQIIIIIIIIIIII"), _iowr(0xAE, 28): ("ADDFB", "<IIIIIII"),
    _iowr(0xAF, 4): ("RMFB", "<I"), _iowr(0xB2, 32): ("CREATE_DUMB", "<IIIIIIQ"), _iowr(0xB4, 4): ("DESTROY_DUMB", "<I"),
}


def modeinfo(width: int, height: int, refresh: int = 60) -> bytes:
    return struct.pack(MODEINFO, width * height // 16, width, width + 48, width + 80, width + 160, 0,
                       height, height + 3, height + 8, height + 41, 0, refresh, 0x9, 0x40, f"{width}x{height}".encode())


class Card:
    """A display card as its ioctls show it: connectors on one CRTC, a
    master by descriptor ("shell" while the shell holds it; whoever opens
    the card while nobody is master becomes it), and every call made, in
    order, with what went in and what came back. Pointers are recorded as
    what they point at: their value differs from run to run."""

    def __init__(self, mode: bytes, **state):
        self.mode, self.master, self.crtc_fb = mode, "shell", 40
        self.connectors = state.get("connectors", [(37, 1, 31)])      # (id, connection, encoder)
        self.crtc, self.active = state.get("crtc", 36), state.get("active", 1)
        self.calls: List[list] = []
        self.opened: List[int] = []
        self.closed: List[int] = []
        self.next_fd, self.next_fb = 9, 50
        self.fail_ioctl: Dict[int, int] = {}          # nth ioctl (from 0) -> errno
        self.fail_open: Dict[int, int] = {}           # nth open -> errno
        self.fail_close: Dict[int, int] = {}          # nth close -> errno
        self.ioctls = self.opens = self.closes = 0

    def open(self, path, flags):
        number, self.opens = self.opens, self.opens + 1
        if number in self.fail_open:
            self.calls.append(["open", str(path), flags, "errno", self.fail_open[number]])
            raise OSError(self.fail_open[number], "open refused")
        fd, self.next_fd = self.next_fd, self.next_fd + 1
        self.opened.append(fd)
        self.calls.append(["open", str(path), flags, fd])
        if self.master is None:
            self.master = fd
        return fd

    def close(self, fd):
        number, self.closes = self.closes, self.closes + 1
        self.calls.append(["close", fd])
        self.closed.append(fd)           # the kernel lets go of the descriptor whatever close() returns
        if self.master == fd:
            self.master = None
        if number in self.fail_close:
            raise OSError(self.fail_close[number], "close failed")

    def ioctl(self, fd, request, buffer=None, mutate=False):
        number, self.ioctls = self.ioctls, self.ioctls + 1
        name, fmt = DRM.get(request, (f"unknown {request:#x}", None))
        record: list = ["ioctl", fd, name]
        self.calls.append(record)
        values = list(struct.unpack(fmt, bytes(buffer))) if fmt else None
        if number in self.fail_ioctl:
            record.extend(["in", self._plain(name, values), "errno", self.fail_ioctl[number]])
            raise OSError(self.fail_ioctl[number], "ioctl refused")
        record.extend(["in", self._plain(name, values)])
        try:
            self._answer(fd, name, values)
        except OSError as exc:
            record.extend(["errno", exc.errno])
            raise
        if fmt:
            buffer[:] = struct.pack(fmt, *values)
        record.extend(["out", self._plain(name, values)])
        return 0

    def _plain(self, name: str, values: Optional[list]) -> Optional[list]:
        if values is None:
            return None
        plain = [v.hex() if isinstance(v, bytes) else v for v in values]
        if name == "GETRESOURCES" and values[2]:
            plain[2] = "pointer"
        if name == "SETCRTC" and values[0]:
            plain[0] = ["pointer to", [ctypes.c_uint32.from_address(values[0] + 4 * n).value for n in range(values[1])]]
        return plain

    def _answer(self, fd, name: str, values: Optional[list]) -> None:
        if name == "DROP_MASTER":
            if self.master != fd:
                raise OSError(22, "not the master")
            self.master = None
        elif name == "GETRESOURCES":
            if values[2]:
                for n, connector in enumerate(self.connectors[:values[6]]):
                    ctypes.c_uint32.from_address(values[2] + 4 * n).value = connector[0]
            values[6] = len(self.connectors)
        elif name == "GETCONNECTOR":
            known = {c[0]: c for c in self.connectors}.get(values[8])
            if known is None:
                raise OSError(2, "no such connector")
            values[11], values[7] = known[1], known[2]
        elif name == "GETENCODER":
            values[2] = self.crtc
        elif name == "GETCRTC":
            values[3], values[7], values[8] = self.crtc_fb, self.active, self.mode
        elif name == "SETCRTC":
            if self.master != fd:
                raise OSError(13, "only the master sets a mode")
            self.crtc_fb, self.mode = values[3], values[8]
        elif name == "CREATE_DUMB":
            values[4], values[5], values[6] = 7, values[1] * 4, values[1] * 4 * values[0]
        elif name == "ADDFB":
            values[0], self.next_fb = self.next_fb, self.next_fb + 1


# What a session does with the display, and more: read while the shell
# shows it, hold once the shell is gone, release; again; held twice;
# released twice.
ORDINARY = ["current", "shell stops", "kernel mode", "hold", "release", "current", "hold", "hold", "release", "release"]
SIZES = [(2560, 1440), (1920, 1080), (1280, 720), (3840, 2160)]


def play(service, steps: List[str], card: Card) -> dict:
    """Run `steps` on the tree's DisplayHold over `card`; everything it did."""
    hold_class = service.DisplayHold
    arguments: Dict[str, Callable] = {"ioctl": card.ioctl, "opener": card.open, "closer": card.close}
    if "log" in inspect.signature(hold_class).parameters:
        arguments["log"] = service.log      # what the service's own start-up gives it
    lines = io.StringIO()
    seen = []
    with contextlib.redirect_stdout(lines):
        display = hold_class(**arguments)
        shown = None
        for step in steps:
            try:
                if step == "current":
                    shown = result = display.current()
                elif step == "hold":
                    result = display.hold(shown) if shown is not None else "nothing to hold"
                elif step == "release":
                    result = display.release()
                elif step == "shell stops":
                    card.master, result = None, None
                elif step == "kernel mode":
                    card.mode, card.crtc_fb, result = modeinfo(1024, 768), 41, None
                elif step == "display changes":
                    card.mode, result = modeinfo(1280, 720, 50), None
                else:
                    raise ValueError(step)
            except Exception as exc:  # noqa: BLE001 - an exception that escapes is an observation too
                result = ["raised", type(exc).__name__, str(exc)]
            seen.append([step, _plain(result), [display.reader, display.holder, display.fb, display.handle],
                         card.master, card.mode.hex(), card.crtc_fb])
    return {"steps": seen, "calls": card.calls, "log": lines.getvalue().splitlines(),
            "left open": sorted(set(card.opened) - set(card.closed)), "device": display.device}


def _plain(value):
    if isinstance(value, bytes):
        return value.hex()
    if isinstance(value, (tuple, list)):
        return [_plain(item) for item in value]
    return value


def observe_display_hold(service) -> dict:
    seen: Dict[str, object] = {}
    seen["DEVICE"] = service.DisplayHold.DEVICE
    seen["size"] = {f"{w}x{h}": service.DisplayHold.size(modeinfo(w, h)) for w, h in SIZES}
    # Mode changes: every size, put back exactly after the kernel took the display.
    for width, height in SIZES:
        seen[f"ordinary {width}x{height}"] = play(service, ORDINARY, Card(modeinfo(width, height)))
    seen["the display changes between two reads"] = play(
        service, ["current", "display changes", "current", "shell stops", "hold", "release"], Card(modeinfo(1920, 1080)))
    seen["held with the mode read before a change"] = play(
        service, ["current", "shell stops", "display changes", "hold", "release"], Card(modeinfo(1920, 1080)))
    # What the card can look like.
    shapes = {"no connector": {"connectors": []}, "nothing connected": {"connectors": [(37, 2, 31)]},
              "connected, no encoder": {"connectors": [(37, 1, 0)]}, "no crtc": {"crtc": 0}, "crtc not active": {"active": 0},
              "second connector is the one": {"connectors": [(37, 2, 31), (38, 1, 32)]}}
    for name, state in shapes.items():
        seen[name] = play(service, ORDINARY, Card(modeinfo(1920, 1080), **state))
    seen["the shell never lets go"] = play(service, ["current", "hold", "release"], Card(modeinfo(1920, 1080)))
    seen["released with nothing held"] = play(service, ["release", "release"], Card(modeinfo(1920, 1080)))
    # No device: at the first open, at the second (the holder), at a later one.
    for nth in range(3):
        card = Card(modeinfo(1920, 1080))
        card.fail_open[nth] = 2
        seen[f"open {nth} fails"] = play(service, ORDINARY, card)
    # Every ioctl of the ordinary run refused in turn, two ways.
    total = Card(modeinfo(1920, 1080))
    play(service, ORDINARY, total)
    for refusal in (errno.EINVAL, errno.EACCES):
        for nth in range(total.ioctls):
            card = Card(modeinfo(1920, 1080))
            card.fail_ioctl[nth] = refusal
            seen[f"ioctl {nth} fails with {refusal}"] = play(service, ORDINARY, card)
    # Every close refused in turn: the descriptor is gone all the same.
    for nth in range(total.closes):
        card = Card(modeinfo(1920, 1080))
        card.fail_close[nth] = 5
        seen[f"close {nth} fails"] = play(service, ORDINARY, card)
    seen["scenarios"] = {"ioctls in the ordinary run": total.ioctls, "closes": total.closes}
    return seen

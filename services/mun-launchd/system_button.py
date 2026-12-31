"""The system button, read by the launcher while a game has the console.

From the moment a launch is accepted until the dashboard is back, the game's
own code is the only thing drawing, and a game that hangs or never shows a
picture would otherwise keep the console. The launcher therefore reads one
button itself: the controller's system button (`BTN_MODE`) or a keyboard's
Home page key (`KEY_HOMEPAGE`), held for `HOLD` seconds. A hold, not a
press, so that a game which gives the button a use of its own keeps it.

The devices are opened read-only and nothing is ever written or grabbed:
the game sees exactly the events it would see without this reader. Each
device is asked (`EVIOCSMASK`) to deliver only its keys and buttons to this
reader, so a controller's sticks and motion sensors neither wake the
launcher nor fill this reader's queue; a press is a rare event, read whole.
The events carry the kernel's own time, asked for on the launcher's clock
(`EVIOCSCLOCKID`): how long a button was held, and when the hold was complete,
do not depend on when the launcher looks. Any key going down also says the player is there (`last_press`): the
launcher passes it to the front display, whose idle clock nothing else
moves while a game has the console. A device that cannot take the mask
is not watched: reading everything it sends, at the launcher's pace, would
lose events and say a button is held that was let go.

An event device keeps nothing for a reader that is not there yet. watch() has
therefore opened every device that is present when it returns, and the launcher
calls it before it answers that a launch is accepted: a press made from then on
is read, however long the launcher takes to look. What was already down is not
a press of this game's: a hold counts only from a press this reader saw.

Thread contract: one thread, the launcher's loop. Nothing here raises for a
device that goes away or cannot be opened; it is dropped and looked for
again at the next `held()`.
"""

import array
import errno
import fcntl
import os
import struct
import time
from pathlib import Path
from typing import Callable, Dict, List, Optional, Set, Tuple

EV_SYN, EV_KEY = 0x00, 0x01
SYN_DROPPED = 3
BTN_MODE, KEY_HOMEPAGE = 0x13c, 172
BUTTONS = (BTN_MODE, KEY_HOMEPAGE)
# Seconds the button has to stay down. The launcher looks twice a second, so
# it acts between HOLD and HOLD plus half a second after the press.
HOLD = 1.0

# linux/input.h. struct input_event on a 64-bit kernel: two longs of time
# (seconds, microseconds), type, code, value.
EVENT = struct.Struct("@llHHi")
KEY_BYTES = 96                                   # KEY_MAX is 0x2ff: 768 bits
EV_MAX = 0x1f


def _ioc(direction: int, number: int, size: int) -> int:
    return (direction << 30) | (size << 16) | (ord("E") << 8) | number


def eviocgbit(event_type: int, size: int) -> int:
    return _ioc(2, 0x20 + event_type, size)


# struct input_mask: which codes of one event type this reader gets (the
# type, the size of the bitmap in bytes, the bitmap's address).
INPUT_MASK = struct.Struct("=IIQ")
EVIOCSMASK = _ioc(1, 0x93, INPUT_MASK.size)
CLOCK_ID = struct.Struct("=i")
EVIOCSCLOCKID = _ioc(1, 0xa0, CLOCK_ID.size)
CLOCK_MONOTONIC = 1                              # linux/time.h: time.monotonic()'s


def has_button(keys: bytes) -> bool:
    """Whether a device's key bitmap (EVIOCGBIT for EV_KEY) names a system button."""
    return any(code // 8 < len(keys) and keys[code // 8] >> (code % 8) & 1 for code in BUTTONS)


def narrow(fd: int) -> None:
    """Have the kernel deliver only keys and buttons to this reader.

    Every event type gets a mask: all of its codes off, except every key
    (EV_KEY). EV_SYN stays whole, so a dropped queue is still announced.
    Raises OSError when the kernel or the device refuses a mask.
    """
    for event_type in range(1, EV_MAX + 1):
        codes = array.array("B", bytes([0xFF if event_type == EV_KEY else 0]) * KEY_BYTES)
        # `codes` stays alive, at this address, until the call returns.
        fcntl.ioctl(fd, EVIOCSMASK, INPUT_MASK.pack(event_type, KEY_BYTES, codes.buffer_info()[0]))


def open_device(path: Path) -> Optional[int]:
    """A read-only, non-blocking, narrowed descriptor of `path`, its events on
    the monotonic clock, if it has a system button; None for any other device
    and for one that fails."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError:
        return None
    try:
        keys = fcntl.ioctl(fd, eviocgbit(EV_KEY, KEY_BYTES), bytes(KEY_BYTES))
        if not has_button(keys):
            raise OSError(errno.ENODEV, "no system button")
        fcntl.ioctl(fd, EVIOCSCLOCKID, CLOCK_ID.pack(CLOCK_MONOTONIC))
        narrow(fd)
    except OSError:
        os.close(fd)
        return None
    return fd


class SystemButton:
    """Says once, per hold, when a system button had stayed down for `hold` seconds."""

    def __init__(self, root: Path = Path("/dev/input"), hold: float = HOLD,
                 clock: Callable[[], float] = time.monotonic,
                 opener: Callable[[Path], Optional[int]] = open_device):
        self.root, self.hold, self.clock, self.opener = root, hold, clock, opener
        self.watching = False
        self.devices: Dict[str, int] = {}
        # Devices found without a system button or refused: not opened again
        # while their node stays the same one (device number and creation).
        self.passed: Dict[str, Tuple[int, int]] = {}
        # When each button seen going down did, and the holds already told.
        self.down: Dict[Tuple[str, int], float] = {}
        self.told: Set[Tuple[str, int]] = set()
        # Holds completed and let go within one read, by when they completed.
        self.past: List[float] = []
        # When a key or button last went down on a watched device: the player is there.
        self.last_press: Optional[float] = None

    def watch(self) -> None:
        """Listen from now on: the devices there are, are open on return."""
        self.watching = True
        self._look()

    def unwatch(self) -> None:
        self.watching = False
        for fd in self.devices.values():
            _close(fd)
        self.devices.clear()
        self.passed.clear()
        self.down.clear()
        self.told.clear()
        self.past.clear()
        self.last_press = None

    def held(self) -> Optional[float]:
        """Read what the devices sent; once for each hold, the instant it was
        complete, on the clock; None when there is none to tell."""
        if not self.watching:
            return None
        self._look()
        for name in list(self.devices):
            self._read(name)
        now = self.clock()
        complete = list(self.past)
        self.past.clear()
        for key, since in self.down.items():
            if key not in self.told and now - since >= self.hold:
                self.told.add(key)
                complete.append(since + self.hold)
        return min(complete) if complete else None

    def _look(self) -> None:
        """Open the event devices that appeared, forget those that left."""
        try:
            present = {entry.name: entry for entry in os.scandir(self.root) if entry.name.startswith("event")}
        except OSError:
            present = {}
        for name in [n for n in self.devices if n not in present]:
            self._drop(name)
        for name in [n for n in self.passed if n not in present]:
            del self.passed[name]
        for name, entry in present.items():
            if name in self.devices:
                continue
            try:
                status = entry.stat()
            except OSError:
                continue
            node = (status.st_rdev, status.st_ctime_ns)
            if self.passed.get(name) == node:
                continue
            fd = self.opener(Path(entry.path))
            if fd is None:
                self.passed[name] = node
            else:
                self.devices[name] = fd

    def _read(self, name: str) -> None:
        fd = self.devices[name]
        while True:
            try:
                data = os.read(fd, EVENT.size * 64)
            except BlockingIOError:
                return
            except OSError:
                self._drop(name)                # unplugged, or switched off
                return
            if not data:
                self._drop(name)
                return
            for offset in range(0, len(data) - EVENT.size + 1, EVENT.size):
                seconds, micros, kind, code, value = EVENT.unpack_from(data, offset)
                at = seconds + micros / 1e6
                if kind == EV_SYN and code == SYN_DROPPED:
                    # Events were lost: what is down is no longer known.
                    self._release(name)
                elif kind == EV_KEY and code not in BUTTONS:
                    if value == 1:
                        self.last_press = at
                elif kind == EV_KEY:
                    if value == 1:
                        self.last_press = at
                    key = (name, code)
                    if value == 0:
                        since = self.down.pop(key, None)
                        if since is not None and key not in self.told and at - since >= self.hold:
                            self.past.append(since + self.hold)
                        self.told.discard(key)
                    elif value == 1:             # 2 repeats a key that is down: no press of its own
                        self.down.setdefault(key, at)

    def _release(self, name: str) -> None:
        for key in [k for k in self.down if k[0] == name]:
            del self.down[key]
            self.told.discard(key)

    def _drop(self, name: str) -> None:
        _close(self.devices.pop(name))
        self._release(name)


def _close(fd: int) -> None:
    try:
        os.close(fd)
    except OSError:
        pass

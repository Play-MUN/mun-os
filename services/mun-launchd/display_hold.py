"""The console's display mode, kept from the shell to a game (docs/runtime.md,
"Display"): the DRM calls of the launcher and nothing else of it.

`DisplayHold` reads the mode the display shows, puts it back once the
shell has stopped, says when the game has put a picture of its own there
and frees what it used when the session is over. It knows nothing of
sessions, cards or saves: the launcher calls `current()`, `hold()`,
`replaced()` and `release()` and gives it `log`, its own journal line. The
card, its ioctls and the opening and closing of descriptors are arguments,
so that all of it runs against a stand-in.

Contract: no method raises for anything the card does (a failure is a
line in the journal and `None`); when `current()` or `hold()` returns,
whatever it returns, the launcher is not the card's master (a descriptor
that cannot give mastership up is closed); `release()` may be called at
any time, any number of times; one descriptor, the reader, stays open
from one launch to the next unless it had to be closed for that."""
import array
import errno
import fcntl
import os
import struct
from typing import Callable, Optional


# DRM ioctls (include/uapi/drm/drm.h, drm_mode.h) and their structs.
def _drm_iowr(nr: int, size: int) -> int:
    return (3 << 30) | (size << 16) | (ord("d") << 8) | nr


DRM_SET_MASTER, DRM_DROP_MASTER = 0x641E, 0x641F
DRM_MODEINFO = "68s"                                   # struct drm_mode_modeinfo, kept as the kernel gave it
DRM_RES, DRM_CONNECTOR, DRM_ENCODER = "<QQQQIIIIIIII", "<QQQQIIIIIIIIIIII", "<IIIII"
DRM_CRTC, DRM_DUMB, DRM_FB = "<QIIIIIII" + DRM_MODEINFO, "<IIIIIIQ", "<IIIIIII"
DRM_GETRESOURCES, DRM_GETCRTC, DRM_SETCRTC = _drm_iowr(0xA0, 64), _drm_iowr(0xA1, 104), _drm_iowr(0xA2, 104)
DRM_GETENCODER, DRM_GETCONNECTOR = _drm_iowr(0xA6, 20), _drm_iowr(0xA7, 80)
DRM_ADDFB, DRM_RMFB = _drm_iowr(0xAE, 28), _drm_iowr(0xAF, 4)
DRM_CREATE_DUMB, DRM_DESTROY_DUMB = _drm_iowr(0xB2, 32), _drm_iowr(0xB4, 4)
DRM_CONNECTED = 1


class DisplayHold:
    """The console's display mode, kept from the shell to a game.

    The player's resolution is the console's, not only the shell's
    (docs/runtime.md, "Display"). When the shell stops, the kernel's console
    takes the display back in its own mode, fixed at boot, and a game that
    asks for the current mode (SDL's desktop mode is the CRTC's, looked up in
    the connector's list) would find that one. So the launcher reads the
    exact mode the display shows while the shell still shows it, and, once
    the shell has stopped, puts that same mode back with a black buffer.

    No privilege is needed for that: the first process to open a card that
    nobody is master of becomes its master. The launcher opens the card a
    second time right after the shell has stopped, sets the mode as master
    and gives mastership up, so that the game, opening the card next,
    becomes master in turn and finds the mode current. The first descriptor,
    kept open, only reads.

    A framebuffer game (`linux-arm64-v0`) draws on the kernel console's own
    buffer, whose size is set at boot: it is left to it. Nothing here may
    keep a game from starting; a failure is a line in the journal and the
    display as the kernel leaves it."""

    DEVICE = "/dev/dri/card0"

    def __init__(self, device: str = DEVICE, ioctl: Callable = fcntl.ioctl, opener: Callable = os.open,
                 closer: Callable = os.close, *, log: Callable[[str], None]):
        self.device, self.ioctl, self.opener, self.closer = device, ioctl, opener, closer
        self.log = log
        self.reader: Optional[int] = None     # opened when first needed (the launcher starts before the display)
        self.holder: Optional[int] = None     # master for a moment, owns the black buffer until release()
        self.fb: Optional[int] = None
        self.handle: Optional[int] = None
        self.crtc: Optional[int] = None       # where the black buffer was put, for replaced()

    def _open(self) -> Optional[int]:
        try:
            return self.opener(self.device, os.O_RDWR | os.O_CLOEXEC)
        except OSError as exc:
            self.log(f"display: {self.device} unavailable ({exc}); the game finds the display as the kernel leaves it")
            return None

    def _call(self, fd: int, request: int, fmt: str, values: list) -> list:
        buffer = bytearray(struct.pack(fmt, *values))
        self.ioctl(fd, request, buffer, True)
        return list(struct.unpack(fmt, bytes(buffer)))

    def current(self) -> Optional[tuple]:
        """(connector, CRTC, mode) of what the display shows now, or None."""
        if self.reader is None:
            self.reader = self._open()
            if self.reader is None:
                return None
            try:
                self.ioctl(self.reader, DRM_DROP_MASTER)    # if nobody was master, this open made it one
            except OSError as exc:
                # The ordinary case: the shell is the master, this descriptor
                # is not. The kernel says so in two ways (drm_dropmaster_ioctl).
                # To a process with CAP_SYS_ADMIN, EINVAL. To one without, as
                # the launcher's unit is, EACCES, and before it looks at who
                # the master is: a descriptor may give mastership up without
                # that capability only if it has held it, so EACCES is the
                # kernel saying this one never has. Measured on Linux 6.12 in
                # a process with the unit's capabilities: EACCES while another
                # is master, success when the descriptor is. Refused for any
                # other reason, the reader may be master and unable to stop
                # being it: closing it is the one way left, and nothing is
                # held for this game.
                if exc.errno not in (errno.EINVAL, errno.EACCES):
                    self.log(f"display: {self.device} could not be opened without keeping it ({exc}); "
                             "the game finds the display as the kernel leaves it")
                    reader, self.reader = self.reader, None
                    try:
                        self.closer(reader)
                    except OSError:
                        pass
                    return None
        fd = self.reader
        try:
            counts = self._call(fd, DRM_GETRESOURCES, DRM_RES, [0] * 12)
            connectors = array.array("I", [0] * counts[6])
            self._call(fd, DRM_GETRESOURCES, DRM_RES, [0, 0, connectors.buffer_info()[0], 0, 0, 0, counts[6], 0,
                                                        0, 0, 0, 0])
            for connector in connectors:
                info = self._call(fd, DRM_GETCONNECTOR, DRM_CONNECTOR, [0] * 8 + [connector] + [0] * 7)
                if info[11] != DRM_CONNECTED or not info[7]:
                    continue
                crtc = self._call(fd, DRM_GETENCODER, DRM_ENCODER, [info[7], 0, 0, 0, 0])[2]
                state = self._call(fd, DRM_GETCRTC, DRM_CRTC, [0, 0, crtc, 0, 0, 0, 0, 0, bytes(68)])
                if crtc and state[7]:
                    return connector, crtc, state[8]
        except OSError as exc:
            self.log(f"display: cannot read the display's mode: {exc}")
        return None

    @staticmethod
    def size(mode: bytes) -> str:
        width, height = struct.unpack_from("<H", mode, 4)[0], struct.unpack_from("<H", mode, 14)[0]
        return f"{width}x{height}"

    def hold(self, shown: tuple) -> Optional[str]:
        """Put `shown` (from current()) back on the display, with nobody its
        master; its size, or None."""
        connector, crtc, mode = shown
        width, height = (int(n) for n in self.size(mode).split("x"))
        self.release()
        self.crtc = crtc
        self.holder = self._open()          # nobody is master now: this open makes the launcher master
        if self.holder is None:
            return None
        try:
            dumb = self._call(self.holder, DRM_CREATE_DUMB, DRM_DUMB, [height, width, 32, 0, 0, 0, 0])   # zeroed: black
            self.handle = dumb[4]
            self.fb = self._call(self.holder, DRM_ADDFB, DRM_FB, [0, width, height, dumb[5], 32, 24, dumb[4]])[0]
            targets = array.array("I", [connector])
            kept: Optional[OSError] = None
            try:
                self._call(self.holder, DRM_SETCRTC, DRM_CRTC, [targets.buffer_info()[0], 1, crtc, self.fb, 0, 0, 0, 1, mode])
            finally:
                try:
                    self.ioctl(self.holder, DRM_DROP_MASTER)
                except OSError as exc:
                    kept = exc
            if kept is not None:
                # The mode is set and the launcher is still master: the game
                # could not become it. Closing the holder is what gives the
                # display up for certain; the mode goes with its buffer.
                raise kept
        except OSError as exc:
            self.log(f"display: cannot keep {self.size(mode)} for the game: {exc}")
            self.release()
            return None
        return self.size(mode)

    def replaced(self) -> Optional[bool]:
        """Whether the display shows a picture other than the black one
        hold() put there: True from the game's first picture on. None when
        it cannot be told: nothing is held, or the card does not answer.

        The kernel names the buffer a CRTC shows (its primary plane's), to
        any descriptor of the card, master or not. The black buffer lives
        until release(), so no other buffer can bear its name meanwhile; a
        CRTC that shows none (0: turned off) shows no picture either. A
        game that drew only on another plane would not be seen here."""
        if self.fb is None or self.crtc is None or self.reader is None:
            return None
        try:
            state = self._call(self.reader, DRM_GETCRTC, DRM_CRTC, [0, 0, self.crtc, 0, 0, 0, 0, 0, bytes(68)])
        except OSError as exc:
            self.log(f"display: cannot read what the display shows: {exc}")
            return None
        return state[3] not in (0, self.fb)

    def release(self) -> None:
        """Free the black buffer and its descriptor, once a session is over
        (the game or the shell shows its own by then)."""
        if self.holder is None:
            return
        for request, value in ((DRM_RMFB, self.fb), (DRM_DESTROY_DUMB, self.handle)):
            if value is not None:
                try:
                    self._call(self.holder, request, "<I", [value])
                except OSError as exc:
                    self.log(f"display: cannot free the black buffer: {exc}")
        self.fb = self.handle = self.crtc = None
        try:
            self.closer(self.holder)
        except OSError:
            pass
        self.holder = None

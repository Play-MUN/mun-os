"""The front display's panel and its pictures, for mun-displayd.

The panel is a Winstar WEA025664ALAP3N00001: an SSD1362 controller driving
256 x 64 yellow pixels of 16 levels, reached through a spidev device. This
module holds what does not depend on the service's policy:

- `Panel`, the controller behind a device (`Spi`, or `Recorder` in tests and
  in machines without the panel), with the contrast ceiling enforced on every
  path that sets it;
- frames: 64 rows of 128 bytes, two pixels a byte, the left one in the high
  nibble, levels 0..15; and the operations panel care applies to them;
- `Care`, which watches the content's own frames for static images and for
  regions that stay bright.

Contract: `Panel` methods raise `DeviceError` when the device fails or takes
a write only in part, and then `Panel.state` is "unknown"; they raise
`ValueError` for a contrast outside 1..CONTRAST_CEILING before anything is
written. Nothing here keeps a thread or a timer: the service calls in from
its one loop."""
import fcntl
import math
import os
import struct
import time

W, H = 256, 64
FRAME = W * H // 2
PIXELS = W * H
FPS = 30

# The highest contrast code anything may send: the levels are night 6,
# normal 12 and high 20, and nothing goes past high. The module sheet's
# initialisation uses 47; the code sets segment current, not a measured
# brightness.
CONTRAST_CEILING = 20

SPEED = 10_000_000
SPI_IOC_WR_MODE, SPI_IOC_WR_BITS_PER_WORD, SPI_IOC_WR_MAX_SPEED_HZ = 0x40016B01, 0x40016B03, 0x40046B04
# spi-geni-qcom loses every second 9-bit word in transfers larger than its
# FIFO (measured on the Q6A, 2026-12-12): commands go as 9-bit words in writes
# of at most COMMAND_CHUNK words; frame data goes as 8-bit bytes, eight 9-bit
# words packed into 9 bytes, in writes of whole 9-byte groups that fit
# spidev's buffer.
COMMAND_CHUNK = 16
BUFSIZ = "/sys/module/spidev/parameters/bufsiz"

# The SSD1362 ignores every command but FDh 12h while its command interface
# is locked (FDh 16h). Every sequence that must reach a panel in an unknown
# state therefore begins with the unlock.
UNLOCK = [0xFD, 0x12]
DISPLAY_OFF, DISPLAY_ON, SET_CONTRAST = 0xAE, 0xAF, 0x81
WINDOW = [0x15, 0x00, 0x7F, 0x75, 0x00, 0x3F]


def data_chunk():
    """The largest write of whole 9-byte groups spidev takes in one transfer."""
    try:
        with open(BUFSIZ) as f:
            size = int(f.read())
    except (OSError, ValueError):
        size = 4096
    return size // 9 * 9


def check_contrast(value):
    """`value` if it is a whole number in 1..CONTRAST_CEILING; ValueError if not."""
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= CONTRAST_CEILING:
        raise ValueError("contrast must be a whole number 1..%d, not %r" % (CONTRAST_CEILING, value))
    return value


def init_words(contrast):
    """Winstar's initialisation (the module's sheet, 6.2) with `contrast`, ending with the display off."""
    check_contrast(contrast)
    return UNLOCK + [DISPLAY_OFF, 0x15, 0x00, 0x7F, 0x75, 0x00, 0x3F, SET_CONTRAST, contrast, 0xA0, 0xC3,
                     0xA1, 0x00, 0xA2, 0x00, 0xA4, 0xA8, 0x3F, 0xAB, 0x01, 0xAD, 0x8E, 0xB1, 0x22, 0xB3, 0xA0,
                     0xB6, 0x04, 0xB9, 0xBC, 0x10, 0xBD, 0x01, 0xBE, 0x05]


def pack(data):
    """Frame bytes as 9-bit data words (D/C# = 1), 8 words to 9 bytes, MSB first; len(data) % 8 == 0."""
    out = bytearray()
    for i in range(0, len(data), 8):
        value = 0
        for byte in data[i:i + 8]:
            value = (value << 9) | 0x100 | byte
        out += value.to_bytes(9, "big")
    return bytes(out)


# -- Frames ----------------------------------------------------------------------------------------------------

HIGH = bytes(b >> 4 for b in range(256))
LOW = bytes(b & 15 for b in range(256))
SHL4 = bytes((b & 15) << 4 for b in range(256))


def levels(frame):
    """One byte a pixel, row after row."""
    out = bytearray(PIXELS)
    out[0::2] = frame.translate(HIGH)
    out[1::2] = frame.translate(LOW)
    return out


def frame_of(pixels):
    """The frame of one byte a pixel (levels 0..15; higher bits are dropped)."""
    high = bytes(pixels[0::2]).translate(SHL4)
    low = bytes(pixels[1::2]).translate(LOW)
    return (int.from_bytes(high, "big") | int.from_bytes(low, "big")).to_bytes(FRAME, "big")


# Byte-wise operations on whole frames of one byte a pixel, done on Python
# integers so that they run in C: a frame is 16,384 pixels and care reads one
# every sample_every seconds inside the 33 ms of a frame.
EVERY = (1 << (8 * PIXELS)) - 1
AGE_MAX = 254  # a pixel's age is one byte (255 stands for "older than that")
INC = bytes(min(b + 1, AGE_MAX + 1) for b in range(256))


def as_int(data):
    return int.from_bytes(data, "big")


def as_pixels(value):
    return value.to_bytes(PIXELS, "big")


def pick(mask, a, b):
    """Pixel by pixel: a where mask is FFh, b where it is 00h (mask holds only those two values)."""
    m = as_int(mask)
    return as_pixels((as_int(a) & m) | (as_int(b) & ~m & EVERY))


ORBIT = ((0, 0), (1, 0), (1, 1), (0, 1))


def shifted(frame, dx, dy):
    """The frame moved dx (0 or 1) pixels right and dy (0 or 1) rows down, or None when the column or row it
    would push out is not dark: moving must never cut anything off."""
    if dy:
        if any(frame[-W // 2:]):
            return None
        frame = bytes(W // 2) + frame[:-W // 2]
    if dx:
        if any(b & 15 for b in frame[W // 2 - 1::W // 2]):  # the last pixel of every row
            return None
        # Each row's last pixel moves to the next row's first one: it was dark (checked), so nothing appears.
        frame = (int.from_bytes(frame, "big") >> 4).to_bytes(FRAME, "big")
    return frame


def dimmed(frame, mask, factor):
    """The frame with the pixels flagged in `mask` (one byte a pixel, FFh = flagged) at their level times
    factor, rounded down; every other pixel as it was, the other pixel of a flagged one's byte included."""
    src = bytes(levels(frame))
    table = bytes(int(v * factor) for v in range(16)) + bytes(240)
    return frame_of(pick(mask, src.translate(table), src))


RAIN = [(40 + (x * 7919) % 50, (x * 104729) % 64) for x in range(W)]


def sweep_length(duration):
    """Seconds from a sweep's start until its rain has left the panel (see sweep_done)."""
    return duration * (W + 60) / (W + 40)


def swept(frame, t, duration, restore):
    """`frame` with the sweep at time t of `duration`: a bright column crossing left to right with a short rain
    of dots in the 40 pixels behind it, the frame ahead of it. Behind the rain the frame comes back (restore)
    or darkness stays (the sleep transition): never every pixel lit at once."""
    x0 = t / duration * (W + 40) - 20
    src = levels(frame)
    out = bytearray(PIXELS)
    for x in range(W):
        behind = x0 - x
        if behind < 0 or (behind > 40 and restore):
            out[x::W] = src[x::W]
        elif behind <= 40:
            fade = 1 - behind / 40
            speed, phase = RAIN[x]
            for k in range(3):
                y = round((phase + speed * t + k * 21) % (H + 8)) - 4
                level = int(15 * fade * (1 - k * 0.3) + 0.5)
                for yy in range(max(0, y), min(H, y + 3)):
                    out[yy * W + x] = max(out[yy * W + x], level)
    if 0 <= x0 < W:
        for x in (int(x0), int(x0) + 1):
            if x < W:
                out[x::W] = bytes([15]) * H
    return frame_of(out)


def sweep_done(t, duration):
    """The rain has left the panel: its last drops are 40 pixels behind a column 20 pixels past the right
    edge, sweep_length(duration) after the start."""
    return t >= sweep_length(duration)


class Care:
    """Watches the content's frames (before any dimming, shift or sweep).

    A static image is a whole frame unchanged for `static_after` seconds. A
    static region is counted pixel by pixel: a pixel ages while it stays at
    `region_level` or above from one sample to the next, whatever level it
    takes in between and whatever its neighbours do. Asking only for "bright
    in both samples", not for the same level, is what catches an icon that
    alternates between two bright levels (14 and 15, say): it lights the
    panel just as a fixed one does. A moving sprite or a fading trail leaves
    its pixels, or falls below region_level, before it ages."""

    def __init__(self, policy):
        self.p = policy
        # Samples a pixel must stay bright: region_after seconds, at one sample every sample_every seconds.
        self.need = math.ceil(policy["region_after"] / policy["sample_every"] - 1e-9)
        self.bright = bytes(255 if v >= policy["region_level"] else 0 for v in range(256))
        self.aged = bytes(255 if a >= self.need else 0 for a in range(256))
        self.reset(0.0)

    def reset(self, now):
        self.last, self.same_since, self.lit = None, now, None
        self.age, self.mask, self.count = bytes(PIXELS), b"", 0

    def sample(self, frame, now):
        if frame != self.last:
            self.same_since = now
        lit = bytes(levels(frame)).translate(self.bright)
        steady = 0 if self.lit is None else as_int(lit) & as_int(self.lit)
        self.age = as_pixels(as_int(self.age.translate(INC)) & steady)
        self.last, self.lit = frame, lit
        aged = self.age.translate(self.aged)
        count = aged.count(255)
        self.mask, self.count = (aged, count) if count >= self.p["region_pixels"] else (b"", 0)

    def static_image(self, now):
        return self.last is not None and now - self.same_since >= self.p["static_after"]

    def region(self):
        """The static region as of the last sample: a mask of one byte a pixel (FFh = static), or b"" while
        fewer than region_pixels pixels have stayed bright for region_after seconds."""
        return self.mask


# -- Devices ---------------------------------------------------------------------------------------------------

class DeviceError(Exception):
    """The panel's device failed or took a write only in part: what the panel shows is no longer known."""


class Spi:
    """The panel's spidev device, mode 0 at SPEED."""

    def __init__(self, path):
        self.fd = os.open(path, os.O_RDWR | os.O_CLOEXEC)
        try:
            fcntl.ioctl(self.fd, SPI_IOC_WR_MODE, struct.pack("B", 0))
            fcntl.ioctl(self.fd, SPI_IOC_WR_MAX_SPEED_HZ, struct.pack("I", SPEED))
        except OSError:
            os.close(self.fd)
            raise
        self.chunk = data_chunk()

    def bits(self, n):
        fcntl.ioctl(self.fd, SPI_IOC_WR_BITS_PER_WORD, struct.pack("B", n))

    def write(self, data):
        return os.write(self.fd, data)

    def close(self):
        os.close(self.fd)


class Recorder:
    """Stands for the panel where there is none (tests, a virtual machine): one line per write to `path`,
    "<CLOCK_MONOTONIC> C <hex words>" for commands and "<time> D <bytes>" for frame data."""

    chunk = 4096 // 9 * 9

    def __init__(self, path):
        self.out = open(path, "a", buffering=1)
        self.width = 9

    def bits(self, n):
        self.width = n

    def write(self, data):
        now = time.clock_gettime(time.CLOCK_MONOTONIC)
        if self.width == 9:
            words = struct.unpack("<%dH" % (len(data) // 2), data[:len(data) // 2 * 2])
            self.out.write("%.6f C %s\n" % (now, " ".join("%02x" % w for w in words)))
        else:
            self.out.write("%.6f D %d\n" % (now, len(data)))
        return len(data)

    def close(self):
        self.out.close()


class Panel:
    """The SSD1362 behind a device. `state` is "on" or "off" only after the sequence that makes it so went
    through whole, the unlock included; any device failure makes it "unknown".

    "off" means the kernel took the unlock and AEh whole. It is what the
    software can know: whether the pixels went dark is seen, not read back."""

    def __init__(self, device, contrast):
        self.device, self.contrast, self.state = device, check_contrast(contrast), "unknown"

    def _write(self, data):
        try:
            taken = self.device.write(data)
        except OSError as error:
            self.state = "unknown"
            raise DeviceError(str(error)) from error
        if taken != len(data):
            self.state = "unknown"
            raise DeviceError("short write: %d of %d bytes" % (taken, len(data)))

    def _bits(self, n):
        try:
            self.device.bits(n)
        except OSError as error:
            self.state = "unknown"
            raise DeviceError(str(error)) from error

    def commands(self, codes):
        self._bits(9)
        for i in range(0, len(codes), COMMAND_CHUNK):
            part = codes[i:i + COMMAND_CHUNK]
            self._write(struct.pack("<%dH" % len(part), *part))

    def frame(self, frame):
        self.commands(WINDOW)
        self._bits(8)
        packed = pack(frame)
        chunk = self.device.chunk
        for i in range(0, len(packed), chunk):
            self._write(packed[i:i + chunk])

    def wake(self, first, contrast):
        """Initialise with the display off, write the first frame, then light it: never shows old memory."""
        words = init_words(contrast)  # refuses a contrast past the ceiling before anything is written
        self.state = "unknown"
        self.commands(words)
        self.contrast = contrast
        self.frame(first)
        self.commands([DISPLAY_ON])
        self.state = "on"

    def off(self):
        """Unlock, then AEh. Also the recovery after a device error: a panel left locked by an interrupted
        sequence ignores a bare AEh, so the unlock always goes first."""
        self.commands(UNLOCK + [DISPLAY_OFF])
        self.state = "off"

    def set_contrast(self, value):
        check_contrast(value)
        if self.state == "on" and value != self.contrast:
            self.commands([SET_CONTRAST, value])
        self.contrast = value

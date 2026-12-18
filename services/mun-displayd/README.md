# mun-displayd

The one writer of MUN's front display, 3MB1: a 256 × 64 yellow OLED with
16 grey levels per pixel (Winstar WEA025664ALAP3N00001, SSD1362 controller)
on a spidev device. In Python.

**State: in the image, without scenes.** `./mun dev build` installs the
service, its unit, user and group, the udev rule for the panel's SPI device
and the link to its control socket (`deploy/`). It starts only where that
device is, `/dev/spidev12.0` (the Q6A's SPI 12): a virtual console, or a
board without SPI 12 enabled, runs as without the panel. The Q6A image has
that device whether the panel is wired or not, since SPI cannot tell: on a
Q6A without the panel the service runs and what it sends reaches nothing.
The front display's own scenes are still to be designed, so none is
installed and the service runs with no saver; panel care still dims, moves
and puts the panel to sleep. The Q6A image enables SPI 12 on the 40-pin
header for it ([front-display.dts](../../os/mkosi/mkosi.profiles/q6a-dev/front-display.dts)).

## Files

| File | Responsibility |
| --- | --- |
| `displayd.py` | The contract (its docstring) and the start: arguments, checks before the panel is opened |
| `panel.py` | The SSD1362 behind a device (`Spi`, or `Recorder` without a panel), frames, and care's detector |
| `scenes.py` | Scene files, checked before they are used |
| `policy.py` | Care's values, the bounds that keep it on, the check of a whole policy |
| `preferences.py` | The player's Off and brightness, kept and read back truthfully |
| `player.py` | What is shown: scopes, Off, idle, dimming, care, the sweep, recovery |
| `control.py` | The control socket and the service's one loop |
| `games.py` | A game's session: the `mun-display/1` wire and the session's endpoint |
| `journal.py` | Where every module writes |
| `deploy/` | The image's files: the unit, user and group, the device rule, the socket's link, `stage.sh` |

## What it does

- Owns the panel: nothing else writes to it.
- Plays system scenes (`SCENE.bin`: whole frames of 8,192 bytes, 64 rows of
  128 bytes, two pixels a byte, the left one in the high nibble) at 30 frames
  a second, asked for over its control socket.
- Applies the player's preferences: Off, and a brightness level.
- Applies panel care whatever is shown.

## Brightness

The level is the controller's contrast code, which sets segment current; it
is not a measured luminance.

| Level | Code |
| --- | ---: |
| Night, and the level idle dims to | 6 |
| Normal (the default) | 12 |
| High | 20 |

20 is a ceiling: `panel.CONTRAST_CEILING`. The panel module refuses a higher
code before writing anything, on every path that sets one (initialisation,
a level change, dimming, recovery), and the service refuses a policy or a
request that asks for one. The module sheet's own initialisation uses 47.

## Control socket

`/run/mun/display.sock` (in the image a link to `/run/mun-display/display.sock`, the service's own runtime directory), mode 0660, group `mun-display`. One JSON object a
line, one reply a line, at most 1,024 bytes a line. The operations and
their fields are listed in `displayd.py`'s docstring. Replies are
`{"ok": true, ...}` or `{"ok": false, "error": {"code", "message"}}` with
the codes `bad_request`, `unknown_op`, `bad_value`, `device_error`,
`endpoint` and `not_allowed`.

This socket is for system components. Games never receive it: a game
reaches the panel through its session's endpoint (*Games*), which the
launcher asks for here with `session_open` and gives back with
`session_close`; a refused endpoint answers `endpoint`. Only the launcher
(root, by the connection's `SO_PEERCRED`) opens and closes sessions: any
other client of the socket is answered `not_allowed`. A scene's scope never
starts with `game:`, the name of a session's frames.

### `clear` is not `off`

A scene the system starts carries a scope (a launch's session, `boot`,
`dashboard`). It ends with `clear` and the same scope, and the next scene can
show. A `clear` with another scope leaves the scene alone, so a late cleanup
from an earlier launch cannot end a later one.

`off` is the player's choice. It turns the panel dark at once, outlasts
restarts and reboots, and wins over every scene. Only `enable` undoes it.

### Idle

A trusted player action (`activity`, `enable`) restarts the idle clock.
Scenes do not: a system that keeps sending pictures cannot keep the panel
lit. After `dim_after` (30 s) the panel dims over `dim_ramp` (10 s) to 6, or
to the player's level if that is lower; at `off_after` (120 s) it goes dark,
a deadline no scene moves. Scenes asked for after that wait for the next
trusted action (the reply says `"why": "asleep"`).

## Games

A game that declares `mun-display/1` puts finished frames on the panel
during its session, and nothing else: no brightness, no scenes, no device.
`games.py`'s docstring is the contract; in short:

- **The endpoint.** At the launcher's `session_open` the service makes an
  `AF_UNIX` `SOCK_SEQPACKET` socket for that session in its runtime
  directory (`sessions/SESSION.sock`), which the launcher puts in the
  game's unit. It takes one connection, from the game user's uid only
  (`SO_PEERCRED`); `session_close`, and a new session, remove it and drop
  what it received. One session at a time.
- **The wire.** A 16-byte header (`MUND`, version 1, kind, flags, expiry,
  spare) and a payload: `hello` (answered with the panel's 256 × 64, 4 bits,
  30 frames a second), `frame` (8,192 bytes, as a scene's frame) with an
  optional expiry, and `clear`. The newest frame wins; nothing queues; no
  frame is acknowledged, nor whether it was seen. A bad datagram is dropped
  and counted.
- **What is shown.** The game's newest frame while it sends them, under the
  player's Off, sleep and panel care, at the player's brightness. It takes
  the panel from nothing, from a held scene or from its own saver; a scene
  the system plays (the launch's loading picture) ends first, then the
  standing frame takes over. When the frame goes (the session ends, the
  game clears it, its expiry passes) the panel shows what the system has
  then: a held scene's last frame, without playing it again, or nothing.

## Preferences

`/var/lib/mun/display/preferences.json`, `{"v": 1, "off": bool, "contrast":
1..20}`, replaced whole (temporary file, fsync, rename, fsync of the
folder). An Off is also marked in `/run/mun-display/off`, which lasts until
the next boot. They are read before anything is lit.

| Situation | What happens | The reply says |
| --- | --- | --- |
| Both written | The change holds across reboots | `"kept": "kept"` |
| The disk refuses an Off, the boot marker takes it | Dark until the next boot, restarts included | `"kept": "this_boot"` |
| Neither can be written | This process honours it; a restart may not | `"kept": "not_kept"` |
| The file cannot be read, or holds a level past 20 | Dark until the player enables the display | `status`: `"preferences": "unknown"` |

The shell is expected to tell the player on the TV when a change was not
kept.

## Panel care

The policy (`POLICY` in `displayd.py`, bounds in `RANGES`; `--policy
KEY=VALUE,...` for a laboratory) is checked whole before the panel is
opened. The bounds keep care on: no idle deadline past ten minutes, no
static check slower than a minute.

- **Static image:** a whole frame unchanged for 10 s gives way to the saver
  scene (`stars`), under the same idle clock.
- **Static region:** a pixel at level 8 or above that stays at 8 or above for
  20 s ages, whatever level it takes in between; 64 such pixels are a region,
  and only they are dimmed by half. An icon that alternates between two
  bright levels is caught as a fixed one is; a moving sprite or a fading
  trail is not.
- **Shift:** a static picture moves by one pixel every 30 s around a 2 × 2
  square, only when nothing would be cut off.
- **Sweep:** decoration for transitions; it never wakes the panel or delays
  sleep.

## Device errors

The panel's state is `on`, `off` or `unknown`. `off` means the kernel took
the unlock (FDh 12h) and AEh whole; whether the pixels went dark is seen,
not read back. After a failed or short write, playback stops, the state is
`unknown`, and the service tries a bounded number of times (3, doubling from
50 ms, 5 s at most in all) to send the unlock and AEh again. A controller
left locked by an interrupted sequence ignores a bare AEh; the unlock always
goes first. If no attempt goes through, the service stops with status 1 and
the state stays `unknown`. The attempts wait in the service's loop, 0.35 s in all with
the defaults (5 s at most for any accepted policy), and nothing is answered
meanwhile.

## From the laboratory player

The laboratory player (`oledplay.py serve FIFO SCENES ...`) is not
compatible, on purpose. The service refuses its arguments.

| Laboratory player | mun-displayd |
| --- | --- |
| `play NAME [LOOPS]`, `hold NAME` on a FIFO | `play` / `hold` with a `scope` on the socket |
| `off` to end a loading scene | `clear` with the launch's scope |
| `off` as the player's choice | `off` |
| `wake` | `activity` (idle clock) or `enable` (undo Off) |
| `contrast 1..42` | `level` 1..20 |
| `dim_contrast` 3 | 6 |
| Off marker for the current boot only | Kept on disk, and for the boot when the disk refuses it |
| `--policy` with any laboratory value (`region_after=100000` disabled region care in practice) | Refused outside `RANGES` |
| `--idle` (exit after a dark period) | None: the service stays up |

## Tests

`tests/test_displayd.py`, with a recorder for the panel and a model of the
controller's lock; `make check-services` runs them. Not covered: the real
panel (brightness, the lowest grey levels at 6, heat, wear), the Q6A's
spidev timing, and a running system that sends scenes.

# mun-displayd

The one writer of MUN's front display, 3MB1: a 256 × 64 yellow OLED with
16 grey levels per pixel (Winstar WEA025664ALAP3N00001, SSD1362 controller)
on a spidev device. In Python.

**State: in the image, with the console's own scenes.** `./mun dev build`
installs the service, its unit, user and group, the udev rule for the
panel's SPI device, the link to its control socket (`deploy/`) and the
scenes (`scenes/`, in `/usr/share/mun/display/scenes`). It starts only
where that device is, `/dev/spidev12.0` (the Q6A's SPI 12): a virtual
console, or a board without SPI 12 enabled, runs as without the panel. The
Q6A image has that device whether the panel is wired or not, since SPI
cannot tell: on a Q6A without the panel the service runs and what it sends
reaches nothing. None of the scenes is a saver, so the service runs with
none; panel care still dims, moves, sweeps and puts the panel to sleep.
The Q6A image enables SPI 12 on the 40-pin header for it
([front-display.dts](../../os/mkosi/mkosi.profiles/q6a-dev/front-display.dts)).

## Files

| File | Responsibility |
| --- | --- |
| `displayd.py` | The contract (its docstring) and the start: arguments, checks before the panel is opened |
| `panel.py` | The SSD1362 behind a device (`Spi`, or `Recorder` without a panel), frames, and care's detector |
| `scenes.py` | Scene files and their languages, checked before they are used |
| `policy.py` | Care's values, the bounds that keep it on, the check of a whole policy |
| `preferences.py` | The player's Off and brightness, and the console's language, kept and read back truthfully |
| `player.py` | What is shown: scopes, Off, idle, dimming, care, the sweep, recovery |
| `control.py` | The control socket and the service's one loop |
| `games.py` | A game's session: the `mun-display/1` wire and the session's endpoint |
| `journal.py` | Where every module writes |
| `scenes/` | The console's own scenes (*The console's own scenes*), under their own terms (`NAME-AND-LOGO.txt`) |
| `deploy/` | The image's files: the unit, user and group, the device rule, the socket's link, `stage.sh` |

## What it does

- Owns the panel: nothing else writes to it.
- Plays system scenes (`SCENE.bin`: whole frames of 8,192 bytes, 64 rows of
  128 bytes, two pixels a byte, the left one in the high nibble) at 30 frames
  a second, asked for over its control socket.
- Applies the player's preferences: Off, and a brightness level.
- Applies panel care whatever is shown.
- Shows the console's own moments: its start-up, its greeting once the
  dashboard is on the TV, the sleep sweep at the idle deadline and care's
  sweep when nothing is played; each scene in the console's language where
  the console has it.

## The console's own scenes

`scenes/` holds the scenes the console shows on its own; the image installs
them where the unit's `--scenes` looks. The service and the launcher ask
for them by name:

| When | Scene | Asked by | How |
| --- | --- | --- | --- |
| The service is up, the console starting | `pleaseWait` (or `startingUp` if it is missing) | the service itself | repeated under scope `boot` until the dashboard, so it keeps moving |
| The dashboard is on the TV, first time in a boot | `mark`, then `welcome` | the shell (`dashboard`) | played in turn under scope `greeting`; the welcome stays `welcome_for` seconds (8) from its first frame, then the panel goes dark |
| A game is launched | `loading` | the launcher | under the session's scope: repeated until the game's first picture where the launcher sees it (`linux-arm64-gl-v0`), played once and ended by itself where it cannot (`linux-arm64-v0`) |
| A session ends, whatever its result | `goodGame` after a game that ended well (it exited, or the player closed it), `seeYou` after any other end | the launcher | played once under scope `farewell`; not while the console shuts down |
| The console shuts down | `powerOff` | the service itself, stopped (SIGTERM) while `systemctl is-system-running` says `stopping` | played once under scope `goodbye`, to its end, at most `GOODBYE_MAX` seconds (6); the panel is dark after it |

The start-up's scene is the first scene, so the idle clock starts with it
and a boot that never reaches the dashboard goes dark at `off_after`. The
first `dashboard` of a boot ends it, starts the idle clock again (the
player has just turned the console on) and plays the greeting. If a game
or another scene has already taken over, the first request ends only the
boot scene and leaves the idle clock alone. That request and later ones
answer `{"shown": false, "why": "done"}`. The welcome is not held until
the panel sleeps: after `welcome_for` (5 to 10 s; 8 by default) the panel
is dark, and at the idle deadline it is swept once (*Idle*). A file in the runtime directory
(`/run/mun-display/greeted`, gone at the next boot) keeps a restart of the
service from showing the start-up again. The player's Off keeps all of them
dark, and turning the display on later replays none.

A scene that is not there is not an error: `play` and `hold` answer
`{"shown": false, "why": "missing"}`, nothing is lit, and the journal says
so once a scene. A file that is there but is not whole frames is refused
(`bad_value`). The other files of `scenes/` (`intro`, `loadingLoop` and
its Spanish file, `sweep`, `powerOffFade`) are installed for what is still
to use them; nothing asks for them yet.

The goodbye is the player's own act, turning the console off: it restarts
the idle clock, so it is shown on a panel that had gone to sleep too, but
not when the player turned the display off. While it plays the service
answers no one. Any other stop (a restart of the service, SIGINT, SIGHUP,
or a shutdown systemd cannot be asked about) leaves the panel dark at once,
as before. The unit is ordered after D-Bus, so at a shutdown it is stopped
while systemd can still be asked, and `TimeoutStopSec=10` bounds the stop
above `GOODBYE_MAX`.

### Languages

A scene with words may be there in a language too: `NAME.LANG.bin`, `LANG`
two lower-case letters, beside `NAME.bin`, the same scene and length with
only its words in that language. `scenes/` carries Spanish files (`es`)
of `pleaseWait` ("Calentando motores"), `welcome` ("¡Hola!"), `loading`
("¡Allá vamos!"), `loadingLoop`, `goodGame` ("¡Buena partida!"), `seeYou`
("¡Hasta la próxima!") and `powerOff` ("¡Nos vemos pronto!"); the
English ones are the files without a language, and `mark` has no words.

The shell says the console's language (`language`, `{"language": "es"}`)
as it starts and whenever the player changes it. From then on every scene
asked for, by name as always, is `NAME.LANG.bin` when the console has it
and `NAME.bin` when it does not; what is up when it changes stays as it
is. A broken `NAME.LANG.bin` is refused as any broken file is, not passed
over. The service keeps the language in
`/var/lib/mun/display/language`, replaced whole, and reads it as it
starts, so the next boot's start-up scene is already in it; the reply
says whether it was kept (`"kept"` or `"not_kept"`), and `status` says the
language (`"language"`, `null` before any). Until a language is kept, or
when that file cannot be read, the scenes are `NAME.bin`: the language
never keeps the panel dark.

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
(root, by the connection's `SO_PEERCRED`) opens and closes sessions and
says whether a game is played (`game`): any other client of the socket is
answered `not_allowed`. A scene's scope never
starts with `game:`, the name of a session's frames.

### `clear` is not `off`

A scene the system starts carries a scope (a launch's session, `boot`,
`greeting`, `farewell`). It ends with `clear` and the same scope, and the
next scene can show. A `clear` with another scope leaves the scene alone,
so a late cleanup from an earlier launch cannot end a later one.

`off` is the player's choice. It turns the panel dark at once, outlasts
restarts and reboots, and wins over every scene. Only `enable` undoes it.

### Idle

A trusted player action (`activity`, `enable`, or the first `dashboard`
before a game or another scene takes over) restarts the idle clock.
Scenes do not: a system that keeps sending pictures cannot keep the panel
lit. After `dim_after` (30 s) the panel dims over `dim_ramp` (10 s) to 6, or
to the player's level if that is lower; at `off_after` (120 s) it goes dark,
a deadline no scene moves. Scenes asked for after that wait for the next
trusted action (the reply says `"why": "asleep"`).

The sleep sweep (`sleep_sweep`) ends at that deadline, on the same clock
whatever is shown: it wipes a picture to dark, and a panel that is already
dark (the welcome is over, a scene ended) is lit for that sweep alone, at
the dimmed level, and goes dark again. Once an idle period: a deadline the
service did not reach in time (it was down, or a game was played) is not
swept late. Not while a game is played (*A game played*) or a game's
session is open, and not under the player's Off.

### A game played

For every session, whether or not its game declares `mun-display/1`, the
launcher says its game is played (`game`, `"active": true`, as the launch
is accepted, before the loading scene) and over (`"active": false`, when
the session ends, whatever its reason, before the farewell). A launcher
that restarts says it again for the session it adopts, and over for every
session it finds ended. An end names its session: a late one from an
earlier launch leaves a later game played. While a game is played, care's
sweep waits, also once the loading scene is over; a game that starts ends
a sweep under way, and the panel shows what it should without it (the
loading scene comes next).

The service keeps the game played in `/run/mun-display/game`, replaced
whole (a temporary file, then a rename), and reads it as it starts, so a
restart of the service during a game still keeps the sweep away. A
restart of the console starts clean: `/run` is memory. An end the service
could not hear, because it was down, leaves the file: the sweep then waits
until the launcher's next game starts and ends, or the next boot, the safe
side for the panel. A file that cannot be read stands for a game whose
session is not known, which any end clears. `status` says the session
played (`"game"`), or `null`.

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
  optional expiry, and `clear`. The rate is the session's (`Session`): its
  first picture is up at once, each later one at most once a frame slot
  (1 / 30 s), the newest then, however fast the game sends and whatever it
  clears or lets expire between them. A clear or an expiry takes the
  picture off at once; a frame cleared or expired before its slot never
  appears, and one waiting for its slot on a dark panel wakes the loop
  then. Nothing queues; no frame is acknowledged, nor whether it was seen.
  A bad datagram is dropped and counted.
- **What is shown.** The game's newest frame while it sends them, under the
  player's Off, sleep and panel care, at the player's brightness. After
  sleep or the player's Off, the player's next action (`activity`) or
  `enable` puts the standing frame up again if its expiry has not passed. It takes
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
kept. *Reset console* deletes the preferences and the kept language
(`/var/lib/mun/display/language`) before the service starts: the display
is lit again at the normal level, its scenes in their own files until the
console's language is chosen ([mun-reset](../mun-reset/README.md)).

## Panel care

The policy (`POLICY` in `displayd.py`, bounds in `RANGES`; `--policy
KEY=VALUE,...` for a laboratory) is checked whole before the panel is
opened. The bounds keep care on: no idle deadline past ten minutes, no
static check slower than a minute.

- **Static image:** a whole frame unchanged for 10 s gives way to the saver
  scene the policy names (`stars` by default), under the same idle clock. The
  console's unit names none (`saver=`), so there it stays, shifted and
  dimmed as below.
- **Static region:** a pixel at level 8 or above that stays at 8 or above for
  20 s ages, whatever level it takes in between; 64 such pixels are a region,
  and only they are dimmed by half. An icon that alternates between two
  bright levels is caught as a fixed one is; a moving sprite or a fading
  trail is not.
- **Shift:** a static picture moves by one pixel every 30 s around a 2 × 2
  square, only when nothing would be cut off.
- **Sleep sweep:** at the idle deadline, also across a dark panel (*Idle*).
- **Sweep:** the sweep (a bright column crossing left to right with a short
  rain of dots behind it, `panel.swept`) crosses the panel every
  `sweep_every` seconds (30 minutes; 0 turns it off, at most an hour) when
  nothing is played: no game played (*A game played*), no game's session
  and no scene playing. Over a held
  scene's last frame or the saver the picture comes back behind it; a dark
  panel, asleep or with nothing to show, is lit for the sweep alone, at the
  dimmed level, and goes dark again, without starting the idle clock.
  While a game or a scene plays it waits, and sweeps once it is over. Not
  under the player's Off. The `sweep` request is decoration for
  transitions; it never wakes the panel or delays sleep. A sweep counts
  once it has crossed the whole panel. One cut short (the farewell scene
  as a long game ends, a game that starts, the player's Off) is still due:
  the scene is never delayed for it, and it crosses once nothing is
  played, once however many were missed.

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
controller's lock; `make check-services` runs them. The console's moments
and their languages are tested with scenes the tests make, and the scenes
of `scenes/` are checked whole and present, each language's file as long
as its English one. Not covered: the real panel (brightness, the
lowest grey levels at 6, heat, wear), the Q6A's spidev timing, and a
running console that boots, reaches the dashboard and plays a game.

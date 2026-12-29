# Running a game

What MUN™ OS does when the player chooses Play, and what a game on a
card may expect and must do. The card format is in
[game-cards.md](game-cards.md), saves in [saves.md](saves.md). The launcher's
internals (states, recovery, adoption after a restart) are in
[services/mun-launchd](../services/mun-launchd/README.md).

## Launch

1. The shell asks the launcher to start the active card, naming its slot,
   serial and content version, and the option of the game's menu when one
   was chosen. The launcher checks, at that moment, that the card is exactly
   that one, valid, of kind `game` with an entry, and that the option is one
   the card declares (`entry_unknown`). The card's naming generation, which
   decides its saves' format, must be one of the two the card service
   reports, or absent (a description from before the generations, read as
   the earlier one); any other value is refused (`not_runnable`), never
   guessed. Otherwise nothing changes.
2. The card service copies `content.entry` into a session directory on an
   executable RAM file system (`/run/mun/launch/<session>/game`, 256 MiB in
   all). The entry must be a regular file of at most 192 MiB whose header is a
   little-endian 64-bit ELF for AArch64; anything else is
   `entry_not_executable` and nothing is copied. The copy is made read-only
   and root-owned, and only a complete copy is ever run. Nothing is executed
   from the card.
3. The shell is stopped, and the game runs as a transient systemd unit,
   `mun-game-<session>`. The shell and the game never draw or read keys at
   the same time.
4. When the game ends, however it ends, the copy is removed, the result is
   recorded and the shell comes back. It acknowledges a normal result by
   itself; a problem is shown until the player answers
   ([what the player is told](saves.md#what-the-player-is-told)).

The game must fit in RAM twice (the copy and the process), and the card must
stay inserted during play: removing it ends the session.

## What the game gets

- **User.** An unprivileged user, `mun-game`, with no capabilities,
  `NoNewPrivileges`, its own cgroup and no network (`PrivateNetwork`).
- **Files.** A read-only system (`ProtectSystem=strict`, `ProtectHome`).
  The game can write to:
  - the session's `work/`, which is also the working directory and `HOME`,
    in RAM and gone with the session;
  - a private `/tmp` (in RAM) and `/var/tmp` (on the system disk), which
    systemd creates for the unit (`PrivateTmp`) and removes when it stops;
  - a `/dev/shm` of its own, in RAM: 128 MiB for `linux-arm64-v0` and
    512 MiB for the other profiles, counted against the session's memory
    and gone with the session, like its own `/dev/mqueue` and System V IPC
    (`PrivateIPC`). Nothing a game leaves there reaches the next session;
  - with `linux-arm64-wayland-v0`, its cache, `<session>/cache`, also
    `XDG_CACHE_HOME`, on the console's storage and kept between its sessions
    (*Cache*, below).

  None of them is on the card: only saves reach it ([saves.md](saves.md)).
- **Devices.** Only those of its runtime profile (below).
- **Controllers that come and go.** A controller can be switched off and on
  again, or connected for the first time, while a game runs. Its device
  appears in the game's `/dev/input`; udev's announcement over netlink does
  not reach the game, which has a network namespace of its own. So the
  console shows each game the file of systemd's container interface,
  `/run/host/container-manager`, with which SDL 2, SDL 3 and Godot watch
  `/dev/input` instead of waiting for udev. A game that looks for
  controllers its own way must watch that directory too, and not a udev
  monitor.
- **Command line.** Always the fixed path of the copy; nothing from the
  manifest becomes an argument or a command.
- **Speed.** The console's CPU and GPU frequency governors at
  `performance` from just before the game starts until its session is
  cleaned up, where the device offers it. The launcher requests the
  original governors on exit or on recovery without a surviving game (`mun-performance.service`,
  [services/mun-launchd](../services/mun-launchd/README.md)). A hot board is
  still held below its top frequencies by the kernel's thermal limits.

A game must exit 0 on its own quit action, end cleanly on SIGTERM (it gets
3 s before SIGKILL), need no network, and keep its files in its working
directory, using the temporary directories only for scratch data.

## Runtime profiles

The card's `content.profile` decides what the unit may touch; everything
else is common.

| | `linux-arm64-v0` | `linux-arm64-gl-v0` | `linux-arm64-wayland-v0` (beta) |
| --- | --- | --- | --- |
| For | a game that draws to the framebuffer and reads evdev | a game built on SDL2, OpenGL and OpenAL | a game that draws with Vulkan 1.3 in a Wayland window |
| Devices | `/dev/fb0`, input devices (read only) | DRM (card and render nodes), ALSA, input devices (read only) | the GPU's render nodes, ALSA, input devices (read only) |
| The display | the kernel console's framebuffer | the game's | the session's [compositor](#compositor)'s |
| Groups | `video`, `input` | `video`, `render`, `audio`, `input` | `render`, `audio`, `input` |
| Memory / tasks | 512 MiB / 32 | 2 GiB / 64 | 2 GiB / 128 |
| Cache between sessions | no | no | [yes](#cache) |
| Environment | — | `SDL_VIDEODRIVER=kmsdrm`, `SDL_AUDIODRIVER=alsa`, `ALSOFT_DRIVERS=alsa` | `WAYLAND_DISPLAY`, `XDG_RUNTIME_DIR`, `SDL_VIDEODRIVER=wayland`, `SDL_AUDIODRIVER=alsa`, `ALSOFT_DRIVERS=alsa`, `SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS=1` |

The game has the groups of its profile and no other. Input devices can be
read and grabbed, never written: a game gets no force feedback and cannot
set keyboard LEDs, and it must open them read-only.

**`linux-arm64-v0`.** An AArch64 Linux ELF, static or linked only against
the system's own libraries, that draws to `/dev/fb0` (32 bpp, queried, never
assumed) and finds keyboards by capability.

**`linux-arm64-gl-v0`.** The game becomes DRM master by opening the card
node; the console runs no display or sound server, which is why the
environment hints are set. For now a GL-profile game links dynamically
against system libraries the image provides, each a Debian package
([the list](../services/mun-launchd/deploy/runtime-linux-arm64-gl-v0.packages)):
SDL2 (`libsdl2-2.0-0`), OpenAL Soft (`libopenal1`), tinyxml2
(`libtinyxml2-11`), Mesa's OpenGL, EGL, OpenGL ES and GBM (`libgl1`,
`libegl1`, `libgles2`, `libgbm1`, `libgl1-mesa-dri`), udev's library
(`libudev1`), ALSA (`libasound2t64`) and libstdc++ (`libstdc++6`). SDL opens
some of them only at run time, so a game's own `NEEDED` list does not show
them: `libGLESv2.so.2` for an OpenGL ES context (the renderer of engines such
as Godot 3), `libudev.so.1` to find input devices.
Each image records their exact versions in its `BUILD-INFO.json`. The list is
a version record, not an ABI promise. In the QEMU development image, OpenGL
is software rendered; it costs CPU, and a game must pace itself.

**`linux-arm64-wayland-v0`.** Beta, from v0.1.0-dev.6.1 on: it may change
before it is final. `mun-card create --variant
game-wayland` makes a package for it. The game draws with Vulkan 1.3 in a window of the session's own
[compositor](#compositor), a Wayland one. It gets the GPU's render nodes and
never the display's card. Exactly one Vulkan device is there to be found: the
console's GPU, or, in the QEMU development image, Mesa's driver that draws on
the processor (llvmpipe), which that image alone carries. OpenGL is not
promised to this profile. Gamepads are read from their devices, as in the
others; a keyboard and a mouse also arrive through Wayland. A console with
no keyboard gives no window the keyboard focus, and SDL ignores gamepads
without it unless `SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS` is `1`, so the
console sets it; a game that reads gamepads another way must not wait for
that focus. The libraries the image promises, by package
([the list](../services/mun-launchd/deploy/runtime-linux-arm64-wayland-v0.packages)):
the C and C++ runtimes (`libc6`, `libgcc-s1`, `libstdc++6`), the Vulkan
loader (`libvulkan1`), Wayland's client and cursor libraries
(`libwayland-client0`, `libwayland-cursor0`), keyboard maps
(`libxkbcommon0`), udev's library (`libudev1`), ALSA (`libasound2t64`), SDL2
(`libsdl2-2.0-0`) and OpenAL Soft (`libopenal1`). What a game needs beyond
them it links in or carries in its content. The Vulkan driver is behind the
loader and is not a library to link: each image has the one its graphics
hardware needs and names it in its `BUILD-INFO.json`.

## Environment

| Variable | Value |
| --- | --- |
| `MUN_CARD_ID` | the card's `card.id` |
| `MUN_CONTENT_VERSION` | the card's `content.version` |
| `MUN_SESSION` | the session identifier |
| `MUN_RUNTIME_PROFILE` | the card's profile |
| `MUN_CONTENT_DIR` | with `content.access = "mount"`: the content directory, read-only |
| `MUN_SAVE_FILE`, `MUN_SAVE_SOCKET` | single-object saves ([saves.md](saves.md)); absent for a directory-save game |
| `MUN_DISPLAY_MODE` | with `linux-arm64-gl-v0` and `linux-arm64-wayland-v0`: the display's mode as the game starts, `WIDTHxHEIGHT` (*Display*) |
| `WAYLAND_DISPLAY` | with `linux-arm64-wayland-v0`: the absolute path of its compositor's socket |
| `XDG_RUNTIME_DIR` | with `linux-arm64-wayland-v0`: the session's `work/`, the game's own; never the compositor's directory |
| `MUN_MENU_ENTRY` | the `ID` of the option of the game's menu the player chose ([game-cards.md](game-cards.md#the-games-menu)); absent for Play |
| `MUN_DISPLAY_SOCKET` | its session's endpoint to the front display, for a game that declares `mun-display/1` ([front-display.md](front-display.md)); absent when the console gives none |
| `MUN_LANGUAGE` | the console's language as the player starts the game: `en` or `es`; absent when the shell did not say |
| `LANG`, `LANGUAGE` | the same language for engines and libraries that read these: `en_US.UTF-8` and `en`, or `es_ES.UTF-8` and `es`. The console carries no locale data, so `setlocale()` with it gives `C`, as without it |
| `HOME` | the session's `work/` |
| `XDG_CACHE_HOME` | with `linux-arm64-wayland-v0`: the game's cache (*Cache*); absent when it has none this time |
| `MESA_SHADER_CACHE_DISABLE` | `true` when a game of that profile has no cache this time: its driver would otherwise keep one in `HOME`, which is the session's memory |

For a card of the earlier naming generation (`neptune.toml`), every `MUN_`
variable is also published, with the same value, under its `NEPTUNE_` name,
which games on those cards were built against. A card with `mun.toml` gets
`MUN_*` only ([game-cards.md](game-cards.md#naming-generations)).

## Cache

An engine keeps compiled shaders and pipelines between runs. On the console
the first start of a large game has taken 55 s and the next one 3 s with them
kept. Each game of `linux-arm64-wayland-v0` therefore has one cache directory
per edition on the console's storage, outside its card, bound writable at
`<session>/cache` and named by `XDG_CACHE_HOME` (Mesa keeps its shader cache
there by itself). Games of the other profiles have none.

- **Only its own.** The caches live under `/var/lib/mun/cache`, which only
  root can open; a session sees its game's directory and no other.
- **On a volume of their own.** That directory is a file system of fixed
  size, `/var/lib/mun/cache.img`, with every block allocated: 2 GiB, or a
  quarter of the file system it is made on when that is less (1.5 GiB on the
  console's 6 GiB root), and only when 1 GiB stays free beside it. What a
  game writes into its cache while it runs can fill that volume, never the
  console's storage: there a write fails (`ENOSPC`), the engine or driver
  goes on without caching, and the system, the library and the saves keep
  their room. An image found damaged or of another size at boot is made
  again, empty.
- **Its blocks stay its own.** While it is mounted its device takes no
  discard, so the periodic trim of the console's file systems leaves it as
  it is. An image that lacks blocks at boot, as one from an earlier build
  can, gets them back and keeps what it holds, if 1 GiB still stays free
  then; if not, it is removed and games run without caches until there is
  room.
- **Granted only when that holds.** At every launch the launcher asks the
  kernel whether the mounted device is this volume's, takes no discard and has
  every block of its image allocated. If any of it fails or cannot be read, the
  game starts without a cache and the launcher's log says why. Blocks lost
  while the console runs come back at its next start.
- **Regenerable, never a save.** Nothing in it is backed up, copied with a
  game or kept by a reset. A game must start, more slowly, with it empty.
- **Bounded at each launch.** A game's cache past 512 MiB is emptied at its
  next launch. While the volume is more than three quarters full, in blocks or
  in files, the least recently launched games' caches are removed, so that the
  game being launched, which keeps its own, has room to grow. A volume with
  room is not walked: only the game's own cache is looked at.
- **Never in the way.** It is looked at while the dashboard is still on
  screen, for at most 5 s; past them the game starts without one. The player
  can cancel meanwhile.
- **Dropped with the system.** A cache made under another build of the OS
  (another image may carry another graphics driver) is emptied.
- **Not always there.** A game whose edition the console has not read yet,
  or a console without the volume (no room for it, or it could not be
  mounted or checked), starts without one: no `XDG_CACHE_HOME`, the driver
  told to keep nothing (`MESA_SHADER_CACHE_DISABLE`), and the launch goes on.

## Compositor

A game of `linux-arm64-wayland-v0` draws in a window; what puts that window
on the display is a compositor that lives as long as the session
([mun-compositor](../services/mun-compositor/README.md): Weston's kiosk
shell, with a small module of MUN OS's own).

- **One for each session, the launcher's.** Once the shell has stopped, the
  launcher starts `mun-compositor@SESSION.service`. The game is the only
  client that draws in it; the launcher has a connection of its own, which
  draws nothing, to know that the compositor answers and when it falls.
  Nothing the game does starts, stops or configures it.
- **First the compositor, then the game.** The game's unit starts only when
  three things hold: the compositor has reported a picture of its own on the
  display, plain black; systemd says that it is up; and it has answered a
  connection of the launcher's, as it will have to answer the game's. That
  answer is a whole one, to a `wl_display.sync` and within 0.25 s: a
  compositor that stalls or hangs up halfway has not answered, and is asked
  again. All three are looked for until 10 s after it was asked for. One that
  has not done so by then, or that ends before, ends the session as
  `display_lost` without the game having started.
- **One window, the whole display.** The game's window takes the display at
  the console's mode, whatever size it asks for. A second window of the game
  is shown over the first.
- **The game cannot reach further.** The socket is the only thing of the
  compositor's the game can open. The directory it is in cannot be written by
  the game, so what the launcher reads there is the compositor's own word.
- **Its end is the session's.** When the compositor ends while the game runs,
  the session ends as `display_lost`: the game is stopped as at any other end,
  and its saves are taken. The next launch gets a new one.
- **Last out.** At every end the game stops first, then the compositor. The
  shell comes back once systemd says that the compositor has ended, and with
  it its hold on the display. The launcher asks for that end once. Its unit
  gives the compositor 5 s (`TimeoutStopSec=`), and then systemd kills it. If
  it is still there the launcher orders it killed itself, 7 s after its first
  request and again 7 s later. Past those the shell is still not started over
  it: the launcher notes that the display is stuck (`display_stuck`, in the
  record and beside the result) and goes on looking, and the shell comes back
  as soon as it has gone.
- **The same rule whoever brings the shell back.** The display is free when
  systemd says of every compositor that it has ended, with nothing asked of
  it; no answer is not a yes. A launcher that starts ends the compositors an
  earlier one left, in the same way, and asks for the shell after them; until
  then it serves its clients and refuses a launch as `busy`. Without a
  launcher, the restore unit ends them and waits
  (`mun-shell-restore.service`), unless a game goes on or a launcher is back.
- **Three answers, not two.** Whether a game is left is asked of systemd too,
  and the answer is that one is, that none is, or none at all. A game that is
  starting or stopping is one that is there. Without an answer nothing
  changes hands: the shell stays down, the clocks stay as the game had them
  and the session goes on. Each question has a limit, 5 s at most, and is
  asked again; no limit that runs out lets the shell in. A launcher that finds
  a game it cannot take up, because the session's record is missing, cannot be
  read or does not say which game it is of, asks for its end and waits for it by
  the same rule, before the compositor's and the shell's return. The journal says
  what is waited for. When systemd answers again the shell comes back, once, and
  the next game can start.

## Display

The resolution the player chooses (Settings › Display › Resolution) is
the console's, not only the shell's: it applies at once, no
restart, and the display stays in it when a game starts.

- **`linux-arm64-gl-v0`.** The game starts with the display already in the
  console's mode, one of the display's own modes: a game that asks for the
  current mode (SDL's desktop mode, a fullscreen-desktop window) gets it,
  and `MUN_DISPLAY_MODE` says it too. The launcher reads the mode while
  the shell shows it and, once the shell has stopped, sets it again with a
  black picture, so the display is not left to the kernel's console mode in
  between; nobody is the display's master when the game opens the card, so
  the game is. Should the card refuse to let the launcher stop being its
  master, the launcher closes its descriptor, which ends it for certain:
  the game then starts with the display as the kernel leaves it, and the
  journal says so. A game may set another of the display's modes itself.
- **`linux-arm64-wayland-v0`.** The display is handed over in the same way,
  to the compositor, which keeps the mode it finds: the window the game is
  given is of that size, and `MUN_DISPLAY_MODE` says it too.
- **`linux-arm64-v0`.** The game draws on the kernel console's framebuffer,
  whose size the kernel sets at boot from the display's preferred mode: it
  gets that size (query it), not a resolution chosen afterwards.

### First picture

A game that runs and shows nothing would leave the console on a black
display with no word about it. Where the launcher can tell a game's first
picture it notes it (`first_image` in the [launch record](#launch-record),
with the seconds since the launch was accepted) and ends a session that has
shown none 120 s after its unit started, as `no_image`: the unit is stopped
as at any other end and the shell comes back and says so. The 120 s run from
the moment systemd says the unit started; a picture at exactly 120 s counts.

- **`linux-arm64-gl-v0`.** The first picture is the first buffer of its own
  the game puts on the display: the launcher asks the card which buffer the
  display shows, twice a second, until it is no longer the black one it put
  there. It only reads, as any descriptor of the card may. A game whose
  black picture could not be put up (above) is not bounded, nor is one
  whose card stops answering: what cannot be told ends no game. A game
  that drew only on a plane other than the display's primary one would not
  be seen, and one that shows a black buffer of its own counts as having
  shown a picture.
- **`linux-arm64-wayland-v0`.** The compositor says when it was: the instant
  the display's own clock gives for the refresh that first showed a picture of
  the game, on the console's monotonic clock (`CLOCK_MONOTONIC`), which is the
  launcher's too. What counts is a picture *presented*, whatever it shows, a
  transparent one included; a window without a picture, a picture the display
  never showed, the compositor's own and a cursor do not. The report also
  says how far off that time may be and when the compositor began to write
  it. When it cannot relate the display's clock to that one it says so
  (`null` for both the time and its error), and the picture counts all the
  same. A report with a field left out, or of another type, session or clock,
  is none: the journal says so once and the launcher waits for one that is as
  agreed. One that arrives up to 1 s past the limit is still read, and is
  judged by when the picture was presented, not by when the news of it came.
- **`linux-arm64-v0`.** Nothing changes hands when such a game draws: its
  first picture cannot be told and its session is not bounded.

It says that something was shown, not that it can be recognised, nor that the
game answers its player: those are other measurements, made on the game.

The 120 s are a choice, not a measurement of this profile: three times the
longest start to a first picture measured for any game on a Radxa Dragon
Q6A, 40 s. Checked with a stand-in for the card (`tests/test_first_image.py`)
and, in a QEMU guest (Linux 6.12, virtio-gpu) with [MUN GL Probe](../examples/mun-gl-probe/README.md):
its first picture was noted 1.27 s after the launch was accepted; stopped
with `SIGSTOP` before it had drawn, it was ended as `no_image` 120.7 s after
the launch and the shell came back saying so. Not yet seen on a board.

The launcher's unit has no `CAP_SYS_ADMIN`, and to such a process the kernel
answers "you are not the display's master" with `EACCES`, not `EINVAL`. The
launcher took that for a failure and held nothing: in an image, the mode was
not kept from the shell to a game until this was read as the kernel means
it. Measured in that guest, in a process with the unit's capabilities:
`EACCES` while another is master, success when the descriptor is.

## Content during play

With `content.access = "copy"` (the default) only the entry reaches the
session. With `"mount"`, the game also sees the card's file system read-only
at `/run/mun/card`, and `MUN_CONTENT_DIR` points at `content.root` there.

- The mount exists only inside the game unit's own mount namespace, with
  `ro,nosuid,nodev,noexec,errors=remount-ro`: writing fails, nothing there
  can be executed, and what happens when the kernel finds the card damaged
  is the console's decision, not the card's
  ([game-cards.md](game-cards.md#image)). It disappears with the unit.
- The raw card device stays unreadable to the game.
- The entry still runs from the copy, never from the card.
- `/run/neptune/card` leads to the same place, for engines of earlier-generation
  cards that have that path compiled in. A game on a MUN-generation card must
  not rely on it.

## Session results

The shell shows one result per session: the game `exited` (exit 0), `failed`
(non-zero exit), `crashed` (a signal or a core dump) or did not start
(`start_failed`, `prepare_failed`, or a staging code such as
`entry_not_executable`); or the session ended because the card was removed
(`card_removed`), the card reader was lost for more than 5 s (`reader_lost`),
the card in the slot could not be shown to be the session's edition when the
launcher took the session up again (`edition_unverified`; nothing is written
to it), the launcher found the session ended while it was not running
(`interrupted`), or the player held the system button (`cancelled` while the
game was still loading, `closed_by_player` once it ran),
or the game ran without showing a picture (`no_image`, [above](#first-picture)),
or its display did not open or went away (`display_lost`,
[above](#compositor)), or the GPU failed under it (`gpu_lost`,
[below](#when-the-gpu-fails)). A failure of the platform around a clean exit is shown
apart, never as the game's error. The result also carries the outcome of
saving ([saves.md](saves.md)).

Every result keeps how the game's process itself ended, its exit code or its
signal, whatever the reason the console gives.

### Which ended first

A game that loses its compositor usually ends too, and both are found ended at
the same look. The launcher goes by two instants. The game's is the end of its
process, as systemd recorded it. The compositor's is the moment the launcher's
own connection to it was cut, or the end of its process if that is earlier: a
compositor that dies closes its clients' connections first and may take longer
than the game to let go of the display, so the ends of the two processes alone
would give the wrong order.

A compositor that ended first makes the session `display_lost`; a game that
ended first ends it as its own end would. A compositor found down is not
enough: the launcher then asks systemd for the game, and one that has ended
meanwhile is judged by the two instants too. Only a game that still runs
without its display is stopped, as `display_lost`.

Both are the instants at which the end was learned of, by the launcher or by
systemd: a moment after it came and never before, so ends that are nearly
together can be told in the other order. Without both instants, or with equal
ones, the order is not known. Then the game's own end stands, and whenever it
does with a compositor that ended too, the result's detail says what is known
of the order. The launcher does not wait to know more.

### When the GPU fails

A game of `linux-arm64-wayland-v0` that ends badly by itself may have lost the
GPU. The launcher then reads what the kernel said since the game's unit
started. The result is `gpu_lost` only when the kernel recovered the GPU and
named this session's game as the one whose work hung it. A fault of the
display controller, of another process or of before is not evidence, and a game
whose compositor fell first is `display_lost`, with the fault in its detail.
Without evidence the game's own end stands, and so it does when the game got
over the fault, or hung and was ended by its player or by its time.

In all those cases the kernel's lines about it are kept on the console, for
the last 8 such sessions, in `/var/lib/mun/launchd/gpu-faults/`, readable by root alone;
nothing sends them anywhere and *Reset console* deletes them.

What the kernel says is read as Linux 7.0's driver for Adreno GPUs (`msm`)
prints it. No such failure has been seen under this launcher: it is checked
with lines written as that driver's source has them (`tests/test_game_end.py`).

## Before the dashboard stops

Once the launcher stops the shell, anything that goes wrong is told only
after the session has been taken down and the shell started again. So what
would keep a game from being seen, or should keep it from being started, is
read while the dashboard is still on screen, and a launch it refuses is
answered like any other refusal: nothing is copied and the shell is never
stopped.

- `no_display`: no display is plugged in. Every connector of the display's
  card says so in `/sys/class/drm`; the launch is refused when at least one
  reads `disconnected` and none reads `connected`. A connector whose state
  the kernel does not know refuses nothing.
- `too_hot`: a thermal zone is at its limit. The limits are the kernel's, the
  trip points of each zone in `/sys/class/thermal`: a zone's lowest `hot`
  trip, and 10 K below its lowest `critical` trip, at which the kernel powers
  the machine off; the lower of the two. `passive` and `active` trips are
  the kernel's ordinary throttling and refuse nothing. A zone without trip
  points is not read: nothing says what its figure means.

- `profile_unavailable`: the console lacks something the game's profile needs:
  for `linux-arm64-wayland-v0`, a render node, a Vulkan driver, the
  compositor, its module or its unit. The refusal's detail says which.

The launcher does not wait for the console to cool, and a console that is
merely warm starts its game. The 10 K are a choice, not a measurement.

On a Radxa Dragon Q6A, read at its dashboard, 30 of the 34 zones have trip
points: the limit comes to 90 °C for the zones with a `hot` trip, 100 °C for
the processor's and the graphics processor's, 105 °C and 115 °C for the power
management chips'. All read between 37 and 41 °C. `ufs-thermal`, which read
74 °C with no storage of that kind fitted, has no trip points and is not
read. Checked with trees that stand in for sysfs (`tests/test_preflight.py`);
neither refusal has been seen on a board or in a guest, and a running game
is not ended by either: that is the kernel's throttling and, at the critical
trip, its power-off.

## The system button

From the moment a launch is accepted until the shell is back, the launcher
reads one button itself, so that a game that hangs, or never shows a
picture, does not keep the console: a controller's system button
(`BTN_MODE`) or a keyboard's Home page key (`KEY_HOMEPAGE`), held for one
second. On a virtual console it is the Home key of the computer's keyboard
([below](#on-a-virtual-console)). The launcher looks twice a second, so the session ends between 1 and
1.5 s after the press. The hold is measured on the keys' own times, not on when
they are read. A press shorter than that is the game's.

It listens before it answers that the launch is accepted: a press made from
then on counts, however busy the launcher is with the launch. A key that was
already down is not a press of this launch: it has to be let go first. A
controller that appears later is read from when it is found, at the next look.

- While the game is being prepared or started, or its
  [first picture](#first-picture) is still waited for, the hold cancels the
  launch (`cancelled`). A launch cancelled before its copy ends never stops
  the shell.
- Once the game runs, the hold closes it (`closed_by_player`): its unit is
  stopped as at any other end, SIGTERM first, and its saves are taken as
  after an exit ([saves.md](saves.md)).
- With `linux-arm64-wayland-v0` the two are told apart by instants: the one
  the hold was completed at against the one the first picture was presented
  at, also when the news of the picture comes after the button.

A game that has not ended 3 s after SIGTERM is killed. The player is told
the same, that they closed the game; that it had to be killed is in the
[launch record](#launch-record) (`stopped`). When systemd refuses the request to
stop the game, or does not answer it, the request is made again every 5 s, unless
the unit is stopping already. The shell comes back only when systemd says that
the game is over.

On Home, a game the player closed counts as one that ended by itself: it is
the last game. A cancelled launch is not, and the last game stays as it was.

This is how it works from v0.1.0-dev.6.1 on ([what changed](after-dev6.md)). In v0.1.0-dev.6 a
hold closes the game (`closed_by_player`) from the moment its unit runs, its
first picture shown or not; the record has no `stopped`; and only a game that
ended by itself is the last one.

The devices are opened read-only and none is grabbed: the game receives
every event it would receive otherwise, the system button's included. The
launcher asks each device for those two keys only (`EVIOCSMASK`), so a
controller's sticks do not wake it; a device that cannot be asked so is not
read. Checked with stand-ins for the devices (`tests/test_system_button.py`)
and, in a QEMU guest, with a controller made through `uinput`: a short press
left MUN Collect running, a hold closed it and brought the shell back. On a
Radxa Dragon Q6A, with a DualShock 4-type controller over Bluetooth, a hold
closed a running game 22 s into its session and brought the shell back
(`closed_by_player`); cancelling a launch that is still loading has not been
seen on a board.

### On a virtual console

QEMU's USB keyboard has no Home page key. The development image (the
`qemu-dev` profile) makes that keyboard's Home key one, with a rule of
udev's keyboard database (`71-mun-lab-keyboard.hwdb`), so a game that hangs
can be left from the computer: hold **Home** for two seconds. On a Mac
laptop, and on any keyboard without a Home key, it is usually **Fn** + left
arrow.

- The rule is for QEMU's own keyboard alone. A real keyboard, and every
  other profile, a board's included, keep their keys; controllers are not
  affected.
- Games in a virtual console receive that key as `KEY_HOMEPAGE`, never as
  `KEY_HOME`.
- v0.1.0-dev.6 and earlier do not have it.

Checked in a QEMU guest on macOS with keys sent through QEMU: a press of
0.3 s left the game running; a hold of 2 s closed it, and also a game that
was stopped (`SIGSTOP`) and one in an endless loop that ignored `SIGTERM`;
in the menus it does nothing. It has not been tried with every keyboard.

## Launch record

The launcher also keeps, on the console's permanent storage, the stages
each launch reached: `/var/lib/mun/launchd/launches.jsonl`, one JSON line
per stage, written and synced before the launcher goes on. It is what
remains when the console loses power during a launch or a game, since the
session's own files are in memory.

| Stage | Written when |
|---|---|
| `accepted` | the launch request passed its checks; carries the game's id, title, version and profile, where its saves are kept (`where`: `console` for a game of the library, `card` for a whole card), what holds a game of the library (`storage`: `console`, or `removable` for any medium; from v0.1.0-dev.6.1 on) and its edition when it is known at the launch |
| `staged` | the entry was copied and verified; the shell is still on screen |
| `cache` | `linux-arm64-wayland-v0`: whether the game has its [cache](#cache) this time (`kept`) |
| `shell_stopped` | the shell released the display |
| `compositor_started` | `linux-arm64-wayland-v0`: the session's [compositor](#compositor) was asked for |
| `compositor_ready` | it has its own picture on the display and has answered the launcher's connection; carries the seconds since the launch was accepted |
| `unit_started` | the game's unit was asked to start |
| `running` | the unit is active |
| `first_image` | the game showed its first picture, where that can be told ([first picture](#first-picture)); carries the seconds since the launch was accepted (`seconds`) and since the game's unit started (`game_seconds`) and, where a compositor reports it, the instants on the console's monotonic clock: presented (`presented`, within `error` seconds), its report begun (`published`) and read by the launcher (`read`) |
| `result` | the session's result is known; carries its reason and, for the game's own ending, its exit code or signal |
| `stopped` | from v0.1.0-dev.6.1 on: the launcher ended the game (the system button, storage removed, no picture) and its unit is gone; carries the game's exit code or signal, systemd's result for the unit (`unit`) and whether the game had to be killed (`forced`) |
| `compositor_closed` | systemd says that the session's compositor has ended |
| `display_stuck` | it has not ended after the last attempt; `compositor_closed` follows if it ever does |
| `shell_restored` | the session was cleaned up and the shell started again |

A session ends with `shell_restored`. One whose last stage is anything
else was cut short. The next launcher to start closes it with
`not_finished`, naming that last stage and what restarted
(`console_restarted` or `launcher_restarted`), and when it was the console
the shell shows an `interrupted` result for that game, with the place,
storage and edition its `accepted` stage carries. A session taken up
again after a launcher restart is marked `adopted` and continues.

A launch refused before the dashboard stops (`no_display`, `too_hot`,
[above](#before-the-dashboard-stops)) leaves a line of its own, apart from
the sessions: `event` is `refused`, `attempt` names the game asked for as
an `accepted` stage would, and `refusal` holds its code and detail.
It names no session and no stage, so the next launcher closes nothing and
shows nothing for it, and a launcher that predates such lines skips them.

Every stage carries its session, and every line the boot's identity
(`boot`), the seconds since that boot started (`up`) and the calendar time
(`at`); a console without a battery-backed clock can only be trusted for
the first two. The record is bounded: past 256 KiB the file becomes
`launches.jsonl.1`, the one predecessor kept. Lines end at a line feed
alone. A line cut short by a loss of power is skipped when the record is
read, and the next one is written on a line of its own, so a session is
closed only once. A record that cannot be written is logged once, never
stops a launch and never changes how one is refused. *Reset console*
deletes both files, with the rest of the system's history
([mun-reset](../services/mun-reset/README.md)).

## Time played

The launcher counts how long each game has been played, for the player:
`/var/lib/mun/launchd/play-time.json`, one entry per game by its `card.id`,
so an update of a game goes on with its time.

| Field | Holds |
|---|---|
| `seconds` | the time the game has run, from its start to its end: neither its preparation nor the way back to the menus |
| `sessions` | the times it was started |
| `last` | when it was last seen running, in calendar time; a console without a battery-backed clock may have it wrong |
| `saves` | the saves of the game that a session's result has said were kept, the last one last, at most eight |

The time is the game's, whichever copy of it was played. A save is not: it
belongs to an edition and to where that copy saves
([library.md](library.md#saves)), and is named by both, as
`{"edition", "where": "console"}` for a game of the library, whatever holds its
file and under whatever name, or `{"edition", "where": "card", "serial"}` for a
whole card. A result that does not say them all names no save. Nor does a file
written before they were told apart, which had one `saved` for the game: it
keeps its time, and its saves are named as they are next kept. No save is
moved, read or changed for this. The official editions of a title share one
save, which this does not say: an update of one is told apart like any other
edition until a save of it is kept. No image ships a catalogue yet, so there
are none.

It is written when a game ends and every five minutes while one runs, so a
loss of power takes at most the last five. It holds the 1,000 games played
most recently. A file that cannot be written never stops a game; one that
cannot be read is put aside (`play-time.damaged`) and the count begins again.
The file stays on the console: nothing sends it anywhere and no game is given
it. *Reset console* deletes it. The interface shows it on Home and as the
player leaves a game: the snapshot it is sent when it connects has `played`,
the 200 games played last as `{"id", "seconds", "sessions", "last",
"saves"}`, the last one first, and a session's result has its own `played`,
the whole seconds its game ran, or none when it never did.

## Bounds and their reasons

The bounds a game meets on the console, what each protects, and what
happens when it is exceeded. A figure marked *provisional* is a laboratory
figure, not a console specification: it is set from measurement on the
console before a release says otherwise.

| What | Bound | Why | When exceeded | Set in |
| --- | --- | --- | --- | --- |
| The entry (the executable) | 192 MiB, a little-endian AArch64 ELF | It is copied into RAM before it runs, so nothing is executed from the medium and taking the medium out cannot pull code from under the game; the bound leaves the launch file system room for the rest of the session | Empty or larger: `entry_too_large`; not a regular file: `entry_not_file`; not an AArch64 ELF: `entry_not_executable`. Nothing is copied | `services/mun-cardd/cardd.py` (`STAGE_MAX_BYTES`) |
| The launch file system | 256 MiB in all, in RAM | It holds the entry's copy, the game's HOME, the session directory and the saves being written, for one session at a time, in the console's memory | A write that does not fit fails (`ENOSPC`) | `services/mun-launchd/deploy/run-mun-launch.mount` |
| The games' cache volume | 2 GiB, or a quarter of the file system it is made on when that is less; made only when 1 GiB stays free beside it | A game writes into its cache while it runs: a file system of its own keeps what it writes from filling the console's storage, where the system, the library and the saves are ([cache](#cache)) | A write into a cache fails (`ENOSPC`); the engine or driver goes on without caching. At the next launch of a game that keeps one the caches are trimmed (512 MiB a game, three quarters of the volume in all) | `services/mun-launchd/game_cache.py`, `services/mun-launchd/deploy/var-lib-mun-cache.mount` |
| Memory, `linux-arm64-v0` / `linux-arm64-gl-v0` / `linux-arm64-wayland-v0` | 512 MiB / 2 GiB / 2 GiB, the GPU's buffers included | *Provisional*: measured for a software-rendered 2D game; the console's own services and a margin must stay free while a game runs | The kernel's out-of-memory killer ends the game. The session is `crashed` when its main process is killed; a main process that still exits 0 is `exited`, with the unit's failure recorded beside it | `services/mun-launchd/runtime_profiles.py` (`PROFILES`) |
| Tasks | 32 / 64 / 128 | *Provisional*, as memory: it bounds what one game can start | A new thread or process fails (`EAGAIN`) | same |
| The session's `/dev/shm` | 128 MiB / 512 MiB / 512 MiB | *Provisional*, as memory: shared memory is RAM, bounded inside the memory ceiling | A write that does not fit fails (`ENOSPC`) | same |
| Entries in the content | 65,536, the content's root included | The content is untrusted input: this bounds how many entries the walk that names its edition meets, and how many names it takes from one directory | `edition_too_large` | `tools/mun-card/mun_card/edition.py` (`MAX_ENTRIES`) |
| Directory levels in the content | 64 below `content.root`, which is level 0: a directory at level 64 may hold files, a directory at level 65 is refused even when empty | The walk holds open the directories above the one it reads, one opening each, so its cost and the descriptors it holds stay bounded on any tree | `edition_too_large`: by `mun-card create` before it copies the content, by `inspect`, and by the console when it reads a package or a whole medium, before it can be chosen | same (`MAX_DEPTH`) |
| The content's paths, together | 16 MiB (65,536 paths of 256 bytes) | The walk keeps every path to sort them before it names the edition; this bounds the memory it takes in the card service | `edition_too_large` | same (`MAX_PATH_BYTES`) |
| The manifest / the cover | 64 KiB / 1 MiB, and 1,024 pixels a side for the cover | Untrusted input, read whole before it is parsed | `manifest_too_large` / `cover_too_large` | `tools/mun-card/mun_card/validate.py` |
| A save | 64 KiB of the game's JSON; 112 KiB as an envelope on the medium | [Saves](saves.md): one object, written whole, read back whole | `save_too_large` | `tools/mun-card/mun_card/saves.py` |
| Directory saves | Declared: 1 to 8 file name patterns, `max_bytes` from 1 KiB to 8 MiB, and a `saves.directory` of at most 8 folders and 255 characters. Saved: at most 64 files, within `max_bytes` | [Saves](saves.md): copied and checked unit by unit at each save | A declaration outside them is refused when the package is checked (`manifest_field`; a `saves.directory` too deep or not a relative path, `path_unsafe`); a save beyond them, when it is taken (`save_too_large`) | `tools/mun-card/mun_card/validate.py` (`MAX_SAVE_DIRECTORY_SEGMENTS`), `services/mun-launchd/save_units.py` (`SAVE_DIRECTORY_SEGMENTS`), `tools/mun-card/mun_card/saves.py` |
| A MUN Shape package | 32 MiB of named files, 4 MiB a PNG, 1 MiB a WAV; motion's new images have their own 32 MiB | It is copied to RAM before the shell reads it | The block that holds it is dropped: `shape_budget` for the package's total, `shape_file_too_large` for a file, `shape_motion_budget` for motion ([MUN Shape](shape.md)) | `tools/mun-card/mun_card/shape.py`, `motion.py` |
| A package file in the library | 64 GiB | A location is untrusted input: what is looked at is bounded | A larger file is not listed | `services/mun-cardd/library.py` (`PACKAGE_MAX_BYTES`) |
| Packages in the library | 256 a location (both suffixes, in name order), 1,024 in all | Bounds what the library costs each client of the card service | The rest are not listed, and the journal says so | same (`MAX_PACKAGES`, `MAX_LIBRARY_PACKAGES`) |

## Limits

- The game runs from a RAM copy; assets are not streamed from the card
  except through a `mount` card's read-only view, and direct execution from
  the medium is not supported.
- Games read the console's input devices, controllers among them, as they
  are (read-only evdev, `char-input`); MUN OS gives them no controller layer
  of its own yet. MUN Shell's menus take controllers through their own.
- The profiles are measured in QEMU guests only; the libraries, limits and
  performance of the official hardware are not qualified yet.

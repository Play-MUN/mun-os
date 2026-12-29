# mun-launchd

Starts the active game and gets the shell back, whatever
happens to the game. What a game may expect: [docs/runtime.md](../../docs/runtime.md);
saves: [docs/saves.md](../../docs/saves.md).

## Flow

1. The shell sends `launch {slot, serial, version}` over `/run/mun/launchd.sock`,
   with `entry` (an option of the game's menu) and `language` (the console's,
   `en` or `es`, passed to the game: [runtime.md](../../docs/runtime.md#environment)) when it has them.
2. launchd checks, at that moment, that mun-cardd is connected and that the
   active card is exactly that slot/serial/version, valid, `kind = game` with
   an entry. Otherwise it answers `busy`, `reader_unavailable`, `card_mismatch`
   or `not_runnable` and nothing changes. A launch that could be is then
   held against the console's own state (`preflight.py`): with no display
   plugged in it is refused as `no_display`, with a thermal zone at its limit
   as `too_hot`, as [runtime](../../docs/runtime.md#before-the-dashboard-stops)
   says. Nothing has been prepared and the shell has not been stopped;
   the refusal is written to the launch record as a refused attempt, with
   no session (`launch_record.py`).
   Once accepted, the launch tells the front display's service
   ([mun-displayd](../mun-displayd/README.md)) that a game is played
   (`game`, for every session, whether or not the game draws on the panel:
   panel care's sweep waits until the session ends), then asks for its
   loading scene, under the session's id as scope (`front_display.py`):
   repeated until the game's first picture for a profile whose picture the
   launcher can see, played once otherwise. The scene is cleared with that
   scope when the first picture is up, when that picture cannot be told,
   and when the session ends, whatever its reason; then the launcher says
   the game is over and a farewell plays once, unless the console is
   shutting down: `goodGame` after a game that ended well (it exited, or
   the player closed it with the system button), `seeYou` after any other
   end. A launcher that restarts says the game it
   adopts is played, and every session it finds ended is over. Each
   request is one line written to the display socket, never answered and
   never waited for; with no display service the launcher says so once in
   its journal and the launch goes on unchanged.
3. It creates `/run/mun/launch/<sid>/` (root:mun-game 0750, `work/`
   owned by the game user) and asks cardd, over the root-only control socket,
   to copy the entry there. cardd reads the file from its private mount
   (regular file only, ≤ 192 MiB, no symlinks, and it must start as a
   little-endian 64-bit ELF for AArch64; anything else is `entry_not_executable`
   and nothing is copied), writes `game.part`, and only when complete makes it
   `0555` and renames it to `game`. If the card goes away during the copy,
   cardd aborts and removes the partial file.
4. launchd stops the shell, starts `mun-performance.service` (the CPU
   and GPU governors at `performance` for the session, `performance.py`;
   stopped at the session's cleanup, which puts the governors back; the
   kernel's thermal limits still hold), then starts `mun-game-<sid>.service` with
   `systemd-run`: uid/gid `mun-game`, the groups of its runtime profile
   (`SupplementaryGroups=`) and no other, own cgroup,
   `DevicePolicy=closed` with only the profile's devices allowed, input
   devices to read and never to write,
   `PrivateNetwork`, `PrivateIPC`, a `/dev/shm` of its own, `ProtectSystem=strict`, `NoNewPrivileges`, an empty
   `CapabilityBoundingSet`, `MemoryMax`, `TasksMax`, `TimeoutStopSec=3`,
   `KillMode=control-group`, environment `MUN_CARD_ID`,
   `MUN_CONTENT_VERSION`, `MUN_SESSION` (see *Game environment* below). The unit is not `--collect`ed:
   a crashed unit keeps its `Result` and exit code until launchd has read them,
   then `systemctl reset-failed` removes it.
5. The unit ends (Esc → exit 0, crash, kill, timeout): systemd starts the
   session's cleanup unit (removes the copy), and within the next poll
   (0.5 s) launchd records the result from the game's own process, waits for
   a directory save's last write if there is one, removes the session
   directory and starts the shell. The shell reads `/run/mun/launch/last-result.json` at start
   or receives the result over the socket a moment later; either way it skips
   the splash. It acknowledges a normal result by itself; a problem stays in
   a dialog until the player answers. The
   acknowledgement is persisted by launchd; if launchd was down at that moment
   the shell repeats it on reconnection, so the same result is never shown twice.
   A failed staging (bad entry, card gone) never stops the shell: the result
   dialog simply opens over the card sheet.

A `linux-arm64-gl-v0` game's first picture is noted in the launch record
(`first_image`), and a session that has shown none 120 s after its unit
started ends as `no_image` ([runtime](../../docs/runtime.md#first-picture)).
So does a `linux-arm64-wayland-v0` game's, by the time its compositor reports.

For a `linux-arm64-wayland-v0` game there are two steps more. Its cache is
looked at while the dashboard is still on screen, on a thread of its own and
for at most 5 s. And between the shell's stop and the game's start the launcher
starts the session's compositor and waits for its picture and for its answer to
a connection of the launcher's own; at the end it stops
it after the game, and the shell comes back only once systemd says that it has
ended ([runtime](../../docs/runtime.md#compositor)). While the player waits for
one of these the launcher looks every 0.1 s instead of 0.5 s.

## The code

`launchd.py` has the socket, the session's states and their order. What each
step does is in a module of its own, which does not know the session's states:

| Module | Answers |
| --- | --- |
| `runtime_profiles.py` | what a profile grants, tells its games and needs of the console |
| `session_display.py` | the display of one session, the same steps for the three kinds: read, take, ready, first picture, lost, close |
| `display_hold.py` | the display's mode, kept from the shell to a game or a compositor |
| `session_compositor.py` | the session's compositor: its unit, its two reports, its opening and its certain end; and, at the launcher's start, the end of those an earlier one left |
| `lifeline.py` | that the compositor answers a client, and the instant it fell, by a connection of the launcher's own |
| `first_image.py` | whether the game has shown a picture, when, and whether its time is over |
| `game_end.py` | why a session whose game ended by itself ended |
| `gpu_fault.py` | whether the kernel says the GPU failed under this game |
| `lost_games.py` | the games an earlier launcher left running that this one cannot take up: their end, asked for until systemd confirms it |
| `shell_control.py` | stopping the shell, starting it and knowing that it is back |
| `game_cache.py` | the game's cache for this launch, and the volume of all of them |
| `card_link.py`, `save_gate.py`, `directory_saves.py`, `save_units.py`, `launch_frames.py` | the card service, a game's saves and the messages' bounds |
| `preflight.py`, `system_button.py`, `launch_record.py`, `play_time.py`, `front_display.py`, `performance.py` | what refuses a launch, the button that leaves a game, the record of launches, how long each game has been played, the front display, the processors' and the GPU's speed |

From the moment a launch is accepted until the shell is back, the launcher
reads the system button (`system_button.py`): held for a second, it cancels
a launch that is still loading (`cancelled`) or closes the game that runs
(`closed_by_player`), as [runtime](../../docs/runtime.md#the-system-button)
says. How a game the launcher ended went down, and whether it had to be
killed, is in the launch record (`stopped`), not in the result. The unit's `DeviceAllow=char-input r` is what lets it read the input
devices, and only read them.

Each of these steps leaves a line in the launch record
(`launch_record.py`, `/var/lib/mun/launchd/launches.jsonl`), synced to
permanent storage before the next step: after a loss of power it is the only
trace of how far a launch got ([runtime](../../docs/runtime.md#launch-record)).
Beside it, `play-time.json` holds how long each game has been played
([runtime](../../docs/runtime.md#time-played)).
The unit's `StateDirectory=` is the one place outside `/run/mun` the
launcher may write.

## Runtime profiles

The manifest's `content.profile`, accepted by the validator, decides what the
unit may touch; everything else about the unit is common (no capabilities,
no network, a read-only system with `work/` and the unit's private `/tmp`
and `/var/tmp` writable, the fixed command path). `linux-arm64-v0` grants `/dev/fb0` and evdev with the groups
`video` and `input`, 512 MiB and 32 tasks. `linux-arm64-gl-v0` (provisional) grants the
DRM class (card and render nodes), the ALSA class and evdev, groups `video`,
`render`, `audio`, `input`, 2 GiB and 64 tasks, and sets
`SDL_VIDEODRIVER=kmsdrm`, `SDL_AUDIODRIVER=alsa`, `ALSOFT_DRIVERS=alsa` so
SDL and OpenAL Soft do not probe display and sound servers the console does
not run. `linux-arm64-wayland-v0` (beta) grants the GPU's render nodes, never the
display's card, with ALSA and evdev, the groups `render`, `audio` and `input`,
2 GiB and 128 tasks, a cache between sessions and the socket of its
compositor. The table is `PROFILES` in `runtime_profiles.py`. Every game receives `MUN_RUNTIME_PROFILE`.

The game user is a member of no device group: systemd gives a unit every
group its user belongs to, so a membership would reach every game whatever
its profile. Each profile names its groups itself (`SupplementaryGroups=`),
and `deploy/sysusers.conf` only creates the user and makes sure the four
groups exist. The image installs the system libraries the GL and Wayland
profiles promise and records their versions in its BUILD-INFO.

Input devices are allowed for reading only (`char-input r`) in every
profile. An event written to an input device is delivered to the whole
console as if a key had been pressed, so a game with write access could type
on the console's keyboard. Reading, and grabbing a device, need no write
access; force feedback and keyboard LEDs do, and games do not get them.

Shared memory and IPC are the session's own: the unit has a tmpfs of its
own on `/dev/shm` (`TemporaryFileSystem=`, mode 1777, `nosuid,nodev`, 128 MiB
for `linux-arm64-v0` and 512 MiB for the others, charged to the
unit's memory) and an IPC namespace of its own (`PrivateIPC=yes`), which
also brings its own `/dev/mqueue`. In the system's `/dev/shm` a game's files
outlived it, counted against no session and readable by the next card's
game.

The unit also has a `/run/host` of its own with one file,
`container-manager` (systemd's container interface). SDL and Godot take it
to mean that udev cannot tell them of a controller that arrives, which is so
under `PrivateNetwork=yes`, and watch `/dev/input` themselves. Without it a
controller switched off and on again during a game was back for the console
and never for the game. The file is on a tmpfs of the unit's so that the
console's own `/run/host` stays empty: there it would tell the system itself
that it runs in a container.

## Game environment

Every variable a game receives is published under its `MUN_` name. For a card
of the earlier naming generation (`neptune.toml`) it is also published, with
the same value, under the `NEPTUNE_` name games were built against before the
MUN naming (`unit_environment`, one table;
[naming generations](../../docs/game-cards.md#naming-generations)): MUN Collect
binaries on those cards read `NEPTUNE_SAVE_FILE` and `NEPTUNE_SAVE_SOCKET`. A
card with `mun.toml` gets `MUN_*` only. The card's generation is kept in the
session record, so an adopted session keeps it. The names are
`CARD_ID`, `CONTENT_VERSION`, `SESSION`, `RUNTIME_PROFILE`, `CONTENT_DIR`
(mount access), `SAVE_FILE` and `SAVE_SOCKET` (single-object saves).

## Card content during play (`content.access = mount`)

For a card whose manifest declares `mount`, the card service's staging reply
names the card's block device and `content.root`. The launcher accepts only
a plain `/dev/<name>` node and a safe relative root (anything else cancels
the launch with `prepare_failed`), then adds to the unit
`MountImages=-<device>:/run/mun/card:root:ro,nosuid,nodev,noexec,errors=remount-ro` and
`DeviceAllow=<device> r`, and sets `MUN_CONTENT_DIR=/run/mun/card/<root>`.
The error policy is named for the same reason the card service names it
([its README](../mun-cardd/README.md#saves)): without one ext4 takes the
card's own, and a card may say `panic`.
`/run/neptune/card`, the path before the MUN naming, is a link to
`/run/mun/card` (`deploy/tmpfiles.conf`): engines built with it compiled in,
on earlier cards, still find their data.
PID 1 mounts the device inside the unit's own mount namespace; the mount
disappears with the unit and never appears in the console's namespace. The
device node stays `root:disk 0660`, so the game cannot read the raw card
even though the unit's device cgroup admits it for the mount set-up. The
leading `-` keeps the cleanup hook running when the device is already gone
(the launcher ends the session on removal anyway). Why the device and not
the service's mount: that mount lives in the service's private namespace
and cannot be bound from outside; the same superblock is what the
service validated, and its read-write window for a save never reaches the
game's own read-only mount.

## Ending a session early

- Card removed (event from cardd naming the session's insertion) or card
  missing when cardd reconnects: `systemctl stop` the unit (SIGTERM, 3 s,
  SIGKILL), result `card_removed`.
- cardd unreachable for more than 5 s: result `reader_lost`, same stop path,
  also for a game adopted after a launcher restart (the grace starts at
  adoption). The service never assumes a card is still present without cardd
  saying so.
- `systemctl stop --no-block` only asks for the end, here and with the system
  button. Until systemd says that the unit is inactive or failed, with no job
  waiting, the session keeps its directory, the clocks and the display, in the
  state `stopping`. A request that systemd refused or did not answer is made
  again every five seconds, unless the unit is stopping or has a job already.
  The session is closed once, for the reason it was stopped.
- Continuity on reconnection is proven by cardd's insertion token stored in
  the session, never by the slot (which restarts at `c1`). If the token
  differs because cardd itself restarted, the same serial, card id and content
  version are accepted as the same card and logged, with the same edition
  where the session knows its own (the edition cardd publishes for a card,
  at once or after it; the session learns it of its own insertion only).
  Another edition of the same version ends the session: it is not the same
  game, and a game of the library keeps its saves by edition. While the new
  insertion's edition is still to be read the session waits for it, within
  the same 5 s; a session that never learned its edition (cardd read none)
  is accepted by serial, card id and version as before, and takes the new
  insertion's edition from then on. Anything else in the reused slot ends
  the session. After staging, only the staged insertion may start. Every
  save and question the session sends names that edition when it knows it,
  and cardd refuses one whose edition is not the card's
  (`card_mismatch`).
- While a session is still `preparing`, that identity is frozen: a copy in
  flight was authorised against one insertion, so a token change cancels the
  preparation (`prepare_failed`) instead of adopting the new card. A staging
  reply that arrives afterwards finds no session and starts nothing. Only a
  reconnection carrying the same token keeps a preparing session alive.
- `MUN_LAUNCHD_READER_GRACE` overrides the 5 s grace for experiments
  (unset in the installed unit); it exists so a timing test can exercise the
  identity check instead of the clock.
- The card feed is read through a bounded line reader (2 MiB per line with
  its newline, the budget cardd enforces); a longer line, ended or not, means
  a protocol break and the feed is reconnected for a fresh snapshot. The
  whole messages that came before that line are acted on first, once, in
  whatever reads they arrived; the shell's requests, a game's save request
  and the two commands below are read by the same rule. An answer of the
  card service's control socket is read within the same limit, and a
  message of the launcher's own that would pass it is not written.
  The launcher's requests to the card service and those two commands
  are `card_link.py`: one request, one answer, and what a silence
  means.
- JSON the launcher did not write (the card service's feed, the shell's
  requests, a game's save request, a card's save envelope) is read as UTF-8
  and refused before parsing when it nests arrays and objects more than 64
  levels deep; such a line is skipped like any malformed one.
- Preparation or start taking too long: `prepare_failed` / `start_failed`.

## Recovery without the launcher

- Every game unit carries `OnSuccess=` and `OnFailure=`
  `mun-launch-cleanup@<sid>.service`: whenever the unit stops (exit 0,
  stop, crash, kill, non-zero exit), systemd itself starts that oneshot unit,
  which removes the staged copy and, if no launcher is active, no other
  game unit is left and the display is free, starts the shell. Anything else,
  a question systemd does not answer included, it leaves to the restore unit:
  its own time is 10 s for everything, and its questions add up to less. Should
  it fail or be killed all the same, its `OnFailure=` asks for that unit.
  No dependency on launchd being alive. It
  is a unit of its own, in the host's mount namespace, not an
  `ExecStopPost=` of the game unit: every process of the game unit gets its
  `MountImages=`, and while the card service holds the card read-write for
  a save the kernel refuses a new read-only mount of it ("Can't mount, would
  change RO state", `EBUSY`), so a hook in there never ran and the unit
  failed although the game had exited 0. The game unit's
  `Result` is now only the game's.
- `mun-launchd.service` has `Restart=always`, one second apart, no start
  limit (`StartLimitIntervalSec=0`) and `OnFailure=` the restore unit, which
  ends a compositor whose session is over, waits until the display is free
  (the launcher's own rule, [runtime](../../docs/runtime.md#compositor)) and
  starts the shell if no game unit is left. It asks once a second, 5 s at most
  for each question, for as long as systemd does not say who has the console;
  the journal says what it waits for, at once and every sixty looks
  (`journalctl -u mun-shell-restore`). It leaves the shell to a launcher that
  is back. With the default limit a
  launcher that failed quickly a few times stayed failed until the next
  boot. Each failed run still passes through the failed state before it
  restarts, which is what triggers `OnFailure=`.
- Inside the launcher, an exception nobody expected stays the failure of
  the step it happened in (a request, a message from the card service, a
  scheduled step, a tick): its traceback goes to the journal once and the
  launcher goes on supervising. The shell is answered `launcher_error` for
  a `launch` or a `release` that failed so (`launch_result {accepted:
  false}`, `released {ok: false}`), a game `save_failed`. A tick that
  systemd does not tell how the game is ends nothing: the next one asks again.
  Only a launcher that cannot wait for events at all ends, and is restarted;
  and one that at its start is not told which games there are, which then
  leaves everything as it found it for the next.
- On start, launchd reconciles: an active game unit with a `session.json` is
  adopted and supervised to its end; stale session directories are removed and
  reported as an `interrupted` result, so a player who pressed Play just
  before the launcher died is told instead of silently getting the shell back;
  if nothing is running the shell is started.
- A game that is still there and cannot be adopted, its record missing,
  unreadable or with neither the `serial` nor the `card_id` of a game, is ended
  (`lost_games.py`). `systemctl stop --no-block` only asks for it, so nothing
  is given back on the request: until systemd says that the unit is inactive or
  failed, with no job waiting, its directory, the clocks,
  its compositor and its place in the launch record stay as they were, the
  launcher's state is `stopping` and a `launch`, a `select` or a `release` is
  refused. The launcher serves its clients meanwhile and looks at every tick; a
  question without an answer is asked again a second later, the request to stop
  every five, and the journal says what is waited for. Then the session is
  closed as `interrupted`, or keeps the result it already had, with what that
  says of its saves; its compositor is ended after it, and the shell started.
- That record is the session as the launcher knows it, the card's identity
  included: written when the unit starts and written anew, whole or not
  at all, whenever the session learns its card's edition (from an
  `edition` event or a snapshot of its own insertion) or is re-verified on
  a new insertion. An adopting launcher thus knows the edition and
  insertion the one before it had verified. A record that cannot be
  written is removed: the game is then not adopted by a launcher that
  starts meanwhile, which ends it as `interrupted` rather than take it up
  under an identity it no longer holds; the launcher that is running goes
  on and writes it again at every tick until it can. A record of this
  format always names the edition, known or not; one that names none, if
  it could be neither written nor removed, may be older than what the
  launcher before had learned: a session adopted from it goes on with its
  own insertion (and learns its edition there), but is not taken up by a
  card on another insertion, whose edition nothing shows to be its own;
  it ends (`edition_unverified`, "No se pudo comprobar que la tarjeta
  fuera la misma edición de la sesión") and that card gets nothing of it. A record
  an earlier launcher wrote, with no edition field at all, is adopted and
  re-verified as before.
- The cleanup unit removes only the staged copy. The rest of the session
  directory is the session's record (`session.json`) and, for directory
  saves, what the last capture reads: launchd, running now or at its next
  start, records the result from it before removing it. With launchd active
  the shell is left to launchd, which starts it once the session's last save
  has been answered. A removal or shell start that fails leaves the cleanup
  unit `failed` (visible in `systemctl --failed` and the journal); launchd
  reports that apart from the game's ending and cleans up itself.
- If launchd cannot remove the finished session directory, it returns to
  the menu and reports `cleanup_pending` separately from the save result.
  Before staging another game it retries those directories. If removal
  still fails it declines the launch, so repeated Play requests cannot
  fill the staging area with more copies. After a launcher restart a
  leftover directory with a completed result keeps that result. The
  directory of an adopted running session is left alone.
- launchd owns the cleanup's outcome until it is known. The unit is
  `RemainAfterExit=yes` (success stays `active (exited)`, so a finished
  cleanup is never confused with one not started yet) and bounds itself
  with `TimeoutStartSec=10s`. When a session ends, launchd looks once: done
  → released (`systemctl stop`); failed or not installed → reported with the
  result, a failed unit then `reset-failed`; still pending → watched every
  tick, by session id, for up to `CLEANUP_TIMEOUT` (15 s). A late failure, or
  a timeout ("no terminó en 15 s"), is added to that session's stored result
  as a `platform` entry and the result is shown again (the shell re-shows an
  acknowledged result only when such a notice is new); if a later session's
  result has replaced it, the notice stays in the journal and goes to no other
  session. A session whose unit never started waits for no cleanup. At
  start, launchd sweeps cleanup units left while no launcher watched:
  finished ones are released, failures go with that session's `interrupted`
  record (or its stored result), running ones are watched.
- The game's ending is judged from its own process (`ExecMainCode`,
  `ExecMainStatus`): a signal or a core dump is `crashed`, a non-zero exit
  `failed`, exit 0 `exited`, a unit that never started its process
  `start_failed`. A unit `Result` other than `success` under a clean exit is
  shown as a separate `platform` line in the result, never as the game's
  error and never dropped.
- The installer starts the launch tmpfs but never remounts it: a redeploy
  during a session must not wipe the running copy.

## Saves

Right before the game unit starts, launchd opens `<session>/save.sock`
(root:mun-game 0660) and hands the game `MUN_SAVE_SOCKET` and
`MUN_SAVE_FILE` (`work/save.json`, the current save the card service
copied at staging). The game connects once per save and sends one line,
`{"type":"save","schema":N,"data":{…}}`. `data` is at most 64 KiB measured
as the card service stores it, compact and in UTF-8, however the line spells
it (`save_too_large`; text UTF-8 cannot carry is `save_invalid`); the line
may take 6 × 64 KiB + 4 KiB, since an escaped character takes up to six
times its bytes, and a longer one is answered `save_too_large`. The socket
takes one request per connection, gives a connection 10 s to send it and
holds eight at once, making room by closing the one silent longest:
connections that never ask would otherwise use up the descriptors the
launcher needs. launchd
accepts a save only while that session is `running` and the reader is connected,
one save at a time, and forwards it to the card service bound to the session's
id and insertion token; the card service refuses any other insertion. The
reply (`saved {ok, bytes}` or `saved {ok: false, error}`) reaches the game
only if the session still exists when it comes back: a late confirmation for a
session that ended is logged and dropped. The socket is closed with the
session; an adopted game gets a fresh one under the same name as it is
adopted, since the one it knew died with the previous launcher.

The launcher's own socket holds 16 clients (the shell and, for a moment, the
safe-removal command; one more is closed at once) and reads lines of at most
64 KiB.

## Directory saves

A card that declares `saves.directory` (for example `.mygame/save`) is saved by
the console; the game is unmodified and gets neither `MUN_SAVE_FILE` nor
`MUN_SAVE_SOCKET` (a socket save from it is refused, here and by the card
service). Per session:

- **Before the unit starts** launchd creates the directory in `work/` (owned
  by the game user), checks the envelope the card service staged (format,
  card id, `payload_kind = "files"`, every name a single segment matching a
  declared unit, sizes within `max_bytes`, every SHA-256, every unit check)
  and writes the units there, or refuses the whole envelope and says so.
  The directory is reached one component at a time from the session
  directory (root-owned), each step `O_NOFOLLOW|O_DIRECTORY` relative to the
  descriptor before it, so no component the game owns can be a link; the
  inotify watch is added on `/proc/self/fd/<descriptor>`, the directory held,
  not its path.
  `<session>/sync/` (root 0700) holds payload files and `synced.json`, the
  last snapshot the card confirmed.
- **During play** a unit closed after writing (`IN_CLOSE_WRITE`) or renamed
  into place triggers a capture at the next tick: `systemctl freeze` on the
  unit (confirmed by `FreezerState=frozen`), drain the events, then for each
  unit open read-only without following links, refuse anything that is not
  a regular file with one link, take a read lease (`F_SETLEASE F_RDLCK`,
  refused by the kernel while any process has the file open for writing or
  mapped shared and writable), read it within the bound, and `systemctl
  thaw`. A refused lease, a lease that cannot be taken or a failed freeze
  means no save point: nothing is taken and the next close tries again.
  When no lease can be taken at all, the session's result carries
  `save_unverified` until a capture succeeds.
  Measured in a QEMU guest with a GL-profile game: 24–36 ms from freeze to thaw.
- **Completeness** per unit: `zlib` (a whole stream with its end marker),
  `zlib-xml` / `xml` (well-formed once wrapped in one root; one final NUL,
  a C string terminator some engines write, is ignored), `any`. A unit may
  inflate to min(64 MiB, 64 × `saves.max_bytes`) and a `zlib-xml` unit to
  16 MiB; it is inflated in steps and its XML checked without building a
  tree, so one unit costs bounded time and memory. XML is read in UTF-8,
  US-ASCII, ISO-8859-1 or another single-byte encoding; any other fails the
  check and never raises. The checks, their limits and the card's
  declaration checked again are `save_units.py`, which keeps no state
  and touches no file; the session's side (the restore, the watch, the
  captures, the payloads and what is kept of them, the summary) is
  `directory_saves.py`, which is given the runner, the functions that
  send a payload and ask what the card holds, and the journal, and
  reaches neither the card service nor the session manager itself. A
  unit that fails, or vanished, keeps its version as the card holds it
  (carried); a new unit that fails is left out. Both are reported. A snapshot equal to what the
  card is known to hold is not written again; after a write of unknown
  outcome (unanswered, or failed in the writing) nothing is known and the
  next snapshot is written whatever it equals. The payload in doubt is
  kept in the session's directory, renamed `sync/unanswered.json` or
  `sync/failed.json` (or left as `sync/payload-N.json` if it cannot be
  renamed), so that a launcher adopting the session knows it too; it is
  never removed before a newer one or a confirmed record stands. One is
  kept, the newest, also when it is a confirmed write whose record could
  not replace `synced.json`. A second write left unanswered before the
  first is settled does not replace it: the card may hold either, so its
  payload stays under its own name beside the witness (unless it carries
  what one kept already does). `UNANSWERED_APART_MAX` such payloads are
  kept apart, each readable for what it carried; beyond that the older
  ones are set aside under one name, `sync/others.json` (a rename), and
  while it stands what the card may hold is not known: the session ends
  `save_unconfirmed` whatever a later attempt carried, for this launcher
  and for every one that adopts the session after it, until a write is
  confirmed. A launcher adopting the session that finds a
  payload under its own name beside a witness cannot tell which
  came last (a write sent after the witness and not answered, or an older
  payload that could not be removed): both stand as what the card may
  hold, neither replaces the other, and a later attempt refused is said to
  be other progress (`not_saved`, `earlier_unconfirmed`) only when its
  contents are in neither; when either cannot be read back, the session
  ends `save_unconfirmed`. That comparison belongs to one capture: each
  capture starts without it and makes it for what it held itself,
  whether the card service refused it or it never left (the bound on
  payloads that cannot be removed, a payload that could not be prepared,
  more than a save may be); a capture that could not read the units
  makes none. The adopting launcher lists the session's
  directory once and whole; a listing that cannot be opened or read to
  its end is not taken for an empty one: nothing is captured, numbered
  or called saved on it, it is tried again at each tick and before the
  last capture, and a session that ends before it could be listed ends
  `save_unconfirmed` with what it kept untouched. The same holds for
  the record itself, `sync/synced.json`, which the adopting launcher
  reads first: a unit that is missing from the game's directory, or not
  complete in it, is carried from that record, so a record that cannot
  be opened or is not whole is not taken for an empty one. No snapshot
  is taken without it, since it would be written as the whole save and
  leave out every unit the game did not have in place; the read is
  tried again at each tick and before the last capture, and until it
  succeeds nothing is sent and the card keeps what it had. A unit is
  carried as the card holds it. With nothing in doubt that is the
  record. With a write in doubt the launcher cannot tell from its files
  which version the card holds (to a launcher adopting the session, a
  write that was confirmed and whose record could not be kept looks the
  same as one never answered), so it asks the card service
  (`save_state`), which answers with the units the next launch would be
  given, each by its SHA-256, once no write of the card is under way or
  waiting. The capture is made at its save point and kept until the
  answer; each unit to carry comes from a copy with that digest: the
  record, an unanswered write kept in memory, or a payload kept in
  doubt, read back one at a time. A unit the card holds of which no
  such copy can be read is not carried from anything else: the snapshot
  is not sent (`save_failed`), the card keeps every unit it has, the
  session says `not_saved` (with `earlier_unconfirmed` while a write is
  in doubt, when the game's own units differ from what the card holds),
  and the next save point, or the last capture, asks again and reads
  the copies again; a read error that has gone costs nothing. Every
  payload names, as `base`, the units it was made over; the card service
  writes it only if the card still holds exactly those at its turn and
  refuses it otherwise (`save_changed`, nothing written), and the
  launcher then asks again and captures the same save point again, at
  once or as the last capture. A card service that does not say what
  the card holds (out of reach, a refusal, no answer before the deadline)
  leaves the card's save unwritten: the error is `card_unverified`, and a
  capture kept for the answer is compared with the writes in doubt as a
  refused one is. A snapshot in which the game has every such unit whole
  in its directory carries nothing; confirmed, it ends the doubt.
  The record of a confirmed write that could not replace `synced.json`
  is tried again at each tick and before the last capture, so the doubt
  it would leave an adopting launcher lasts as long as the fault and no
  longer. A payload is prepared as
  `sync/payload-N.json.tmp` and takes its own name only when whole: one
  that could not be finished was never sent, is removed at once and is
  never read as a write in doubt, by this launcher or by one adopting the
  session. Payloads that cannot be removed, whichever way they were left
  (replaced by a newer one, refused by the card service, unfinished), are
  counted and bounded (`STALE_PAYLOADS_MAX`): at the bound no further
  save is prepared (`save_failed`) until they can be, and each save point
  tries again to remove them. Payloads in doubt that could not be set
  aside under `sync/others.json` count against the same bound, together
  with those: they are never removed for it, and each save point tries
  the rename again. Whatever they are and however they came to stay, a
  session has at most `KEPT_PAYLOADS_MAX` (4) files beside its record,
  the payload being prepared or sent among them: a payload is prepared
  only below that number, and nothing else makes a file in the session's
  directory (a witness is a rename). With every witness there and two
  payloads apart, as a launcher adopting the session can find them
  once files that could not be removed can be, one of those joins the ones `sync/others.json`
  stands for before another payload is prepared, so the bound alone
  never keeps a session from saving; files that cannot be removed do,
  at `STALE_PAYLOADS_MAX` of them or at the bound, until they can be
  (`save_failed`, nothing sent, tried again at each save point). The
  bound is what the launch store has room for (*Where the executable
  crosses*): one tmpfs of 256 MiB holds the staged executable (at most
  192 MiB), the game's working directory and the session's directory,
  and a payload of the largest save a card may declare (8 MiB) is about
  10.7 MiB. The record and four payloads are 53.4 MiB; with the largest
  executable, 117.4 MiB, which leaves the game's directory 10.6 MiB,
  more than its save may be. One payload more would not fit
  (`tests/test_save_roundtrip.py` computes it from the constants and
  the mount unit). The game's working directory has no bound of its own
  below the store's: a game that fills it takes the room from its own
  saves, a payload that cannot be written whole is removed, and the
  save point ends `save_failed`.
- **What holds through every recovery.** The rules above come to
  these, whatever was lost, refused or restarted, and they are what
  `tests/test_save_invariants.py` walks through at random:
  1. *The card is written only with a whole save the launcher can
     account for.* Every unit of a payload is the game's own file,
     complete, or the version the card holds, from a copy with the
     digest the card service gave for it. Where that cannot be shown
     nothing is sent.
  2. *A unit is never taken back or dropped.* No write puts an earlier
     version of a unit over a later one the card holds, or leaves out a
     unit it holds: every payload names what it was made over, and the
     card service refuses it when the card holds anything else.
  3. *Not knowing is never read as nothing.* A record, a payload or a
     listing that cannot be read is not an empty one: no capture, no
     numbering and no "saved" rests on it, and it is tried again.
  4. *Doubt is only ever ended by a confirmed write.* Every witness
     stays, by rename and never by a new file, until then; a launcher
     adopting the session knows at least what the one before it knew
     to be in doubt.
  5. *"Saved" is said only of what was confirmed*, with nothing in
     doubt: otherwise the session says what it does know
     (`save_unconfirmed`, or `not_saved` with `earlier_unconfirmed`).
  6. *What is kept is bounded* (`KEPT_PAYLOADS_MAX`), and no fault adds
     to it.
  7. *The session recovers.* Once the faults stop, the first save in
     which the game has every unit whole in its directory is written,
     and once confirmed nothing is kept beside the record.

  What they do not cover: a unit the card holds that the launcher keeps
  no readable copy of, and that the game has removed, is not carried,
  and the save waits for the copy or for the game's own unit (rule 1);
  and a session that ends while a fault lasts ends without its last
  save, and says so.
- **To the card** the snapshot is a payload file handed to the card service
  by path, size and SHA-256 (`payload_kind = "files"`) with the units it
  was made over (`base`), one write at a time; no save is sent while a
  question about what the card holds is out.
- **After the unit stops** the session state becomes `saving`. Every event
  the game caused is queued by then and is accounted for first, and again
  once a write still in flight has been answered (a game can save and quit
  between a poll and the moment its stop is seen); then one last capture
  without freezing (nothing runs) of whatever the card does not hold yet,
  a failed write included, at most once. The shell comes back once the
  card has answered or after `SAVE_TIMEOUT + 5` s. A card that was removed
  or a lost reader gets no write; the unsynced changes are reported.
- **Adoption** after a launcher restart thaws the unit (a capture may have
  been cut short), walks to the directory again as above, reloads
  `synced.json`, rebuilds the watch and captures at the next tick, asking
  first what the card holds when a write is in doubt. A
  component the game replaced meanwhile (a link, a file) makes the walk
  fail: nothing is watched or read, and the result says the session's save
  could not be kept.
- **Startup** records a session that ended while no launcher ran as
  `interrupted`, with "No se pudo comprobar si la última partida llegó a la
  tarjeta" for directory saves, before its directory is removed: whether
  its unit is still listed (failed and kept for its result, or inactive) or
  gone. The card keeps its last written envelope.

The session result gains `saves {ok, message, notes, synced_at, carried,
omitted, error, restore, where}`. For a game that asks for its saves over
its socket it is `saves {ok, message, notes, asked, where}`, from the
answers of the card service: `asked` counts the game's requests, and a
game that ended with one unanswered keeps the session in `saving` until
the answer or `SAVE_TIMEOUT` + 5 s. A request the card service received
and did not answer within `SAVE_TIMEOUT` is answered `save_timeout` and
said as unconfirmed, never as not saved: it may still be written. `notes` is what happened, one `{code, …}`
a fact ([docs/saves.md](../../docs/saves.md#what-the-player-is-told)); the
shell words the notes under the result line, in the danger colour when
`ok` is false. `message` says the same in a sentence for the journal.

`launchd.py release <serial>` is the safe-removal CLI used by the laboratory tool: it
refuses with `in_use` while a session uses that card, or a game whose package
is on that medium, otherwise asks the card service to release it and prints
the JSON reply. It releases whatever card
of that serial is in the reader when the request is handled;
`--insertion <token>` (as `cards` prints it) limits it to that insertion, as
the shell's own requests are (`release {serial, insertion}`).

`launchd.py cards` prints the card service's current records (slot, serial,
state, insertion, active, device) as one JSON line, read from the snapshot
cardd sends every client; no manifest or cover. The laboratory uses it to
decide whether the current insertion of a card was released before
unplugging it.

## Where the executable crosses

cardd's mounts live in its private mount namespace; launchd never sees them.
The copy is the only thing that crosses, into `/run/mun/launch`, an
exec-capable tmpfs (`run-mun-launch.mount`, 256 MiB, `nosuid,nodev`)
shared by both services because plain directories under `/run/mun` are
the same tmpfs in every namespace. `/run` itself stays `noexec`.

## Privileges

launchd: root for `systemd-run --uid` and `systemctl`, with
`DevicePolicy=closed` and one device allowed, the display's card
(`/dev/dri/card0`, to keep the console's mode from the shell to a game;
`PrivateDevices` would hide it), `PrivateNetwork`, `ProtectSystem=strict`, writes only under
`/run/mun`, capabilities `CHOWN FOWNER DAC_OVERRIDE DAC_READ_SEARCH KILL
LEASE` (the lease proves no writer on a save file the game owns).
It ignores `SIGIO`, the signal a lease break would send it.
It differs from cardd on purpose: no `CAP_SYS_ADMIN`, no block devices, but
it may talk to PID 1. `mun-performance`, the unit it starts and stops around
a game, runs as root with no capability, no network, `ProtectSystem=strict`,
and writes only the governor files under `/sys` and its record in
`/run/mun-performance`. It records original values before changing any
governor. A GPU identified by its firmware node can request a modular
governor on first use, before the name appears in the list. The kernel
can decline that request. A surviving game retains its hold on restart.
Without a surviving game, recovery releases it before Home. Failed restores
are reported and their entries retained in RAM for the next on/off cycle.
A device whose governor was changed by someone else is left alone.
The game: unprivileged user, cannot modify services,
the copy (`0555`, root-owned) or anything outside its `work/` directory, its
private temporary directories and its own `/dev/shm`.

## Install

Two ways, the same files. A MUN OS image build (`os/`) runs
`deploy/stage.sh SRC DESTDIR` into the image: the launcher, the cleanup
helper, the exec tmpfs, the cleanup and restore units, the launcher unit and
`mun-performance` with its unit (started only by the launcher),
and `deploy/sysusers.conf` (the `mun-game` user and the groups the profiles name). Its
runtime packages and the libraries of the GL and Wayland profiles
(`deploy/packages`, `deploy/runtime-linux-arm64-gl-v0.packages`,
`deploy/runtime-linux-arm64-wayland-v0.packages`) are in `os/mkosi/mkosi.conf`
and in the image's BUILD-INFO.

## Operate

```sh
python3 tools/mun-card/mun-card create game --variant game --game .local/mun/builds/one/games/mun-collect/mun-collect
./mun vm launchd-log      # one line per accepted/rejected launch, staging, result and cleanup
./mun vm run -- tail -n 20 /var/lib/mun/launchd/launches.jsonl   # the stages of the last launches
./mun vm run -- systemctl list-units 'mun-game-*'
./mun vm run -- systemctl start mun-shell   # manual recovery if ever needed
```

Limits of this version: the game runs from a temporary copy and the card must
stay present during the session; assets are not streamed from the card and
execution directly from the medium has not been tried.

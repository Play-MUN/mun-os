# Settings, limits and where each one lives

A value in MUN OS belongs to one of six kinds. The kind decides where it is
written, who may change it and what checks it. Before adding a value, find
its kind here; before turning a number into a setting, check that someone
outside the component needs to choose it. Most numbers are product
decisions and stay named constants.

| Kind | What it is | Where it lives | Who changes it |
| --- | --- | --- | --- |
| User | A choice the player makes on the console | The shell's settings file | The player, through Settings |
| Board | What differs from one board or guest to another | The image profile's unit drop-ins | Whoever brings up a board |
| Product | A decision about how the console behaves | A named constant at the top of its component | A change to that component |
| Protocol | A value two processes must agree on | Its owner's module; every copy is checked | A change to the contract, on all sides at once |
| Safety | A bound that protects the console from bad input or a bad peer | A named constant beside the check it bounds | A reviewed change, with its negative test |
| Laboratory | A hook for experiments and tests | An environment variable, unset in every image | A developer, on a guest or a test |

`tests/test_settings_page.py` holds this page to the code: every `MUN_*`
variable a service reads is named below, and every name below is read
somewhere.

## User

The player's choices are in `/var/lib/mun-shell/settings.ini`, written only
by the shell (`services/mun-shell/src/shellsettings.cpp`), replaced whole on
each change. A value the file does not hold, or holds outside its allowed
set, reads as the default.

`interface/language`, `interface/clock`, `display/safe-area`,
`display/reduce-motion`, `audio/system-sounds`, `audio/game-sounds`,
`shape/mode`, `power/auto-off-hours`; and what Home remembers of the last
game played: `home/last-title`, `home/last-version`, `home/last-edition`,
`home/last-where`, `home/last-serial`, `home/last-storage`, `home/last-key`,
and `home/last-session`, the session that game was noted for.

Known Wi-Fi networks are the network service's
(`/var/lib/mun-wifi`), saved Bluetooth pairings BlueZ's. Console reset
(`services/mun-reset`) clears all three.

A new user choice goes through `ShellSettings`, with its allowed values and
default there. It is never an environment variable.

## Board

What a board decides is set in its image profile and nowhere else:
`os/mkosi/mkosi.profiles/<profile>/extra/usr/lib/systemd/system/<unit>.d/`.
A component reads the variable and knows nothing of the board; a board name
in a component's source is a defect.

| Variable | Read by | Meaning | Unset |
| --- | --- | --- | --- |
| `MUN_CARDD_SLOTS` | card service | sysfs paths of the readers' controllers, `:` between them | only the laboratory's virtual disks whose serial starts `NPT-` are cards |
| `MUN_CARDD_LIBRARY` | card service | library locations, `name=path`, `:` between them ([library](../library.md)) | no library |
| `MUN_DISPLAY_MAX` | shell | largest mode Automatic may choose, `WIDTHxHEIGHT@HZ` | no cap |
| `MUN_DISPLAY_MAX_BPC` | shell, standby | cap on the link's bits per channel | the driver's choice |
| `MUN_DISPLAY_OFFER` | shell | cap on the sizes Settings offers | the cap of `MUN_DISPLAY_MAX` |
| `MUN_DISPLAY_WAIT_SECONDS` | shell | how long to wait for a display at start | 30 s |
| `MUN_SHELL_SOUND_WAIT` | shell | seconds a late sound device is expected within, 0 to 60 | none |
| `MUN_SHELL_SOUND_READY` | shell | file whose presence says the board's audio route is set | not waited for |
| `MUN_SHELL_SOUND_BUFFER` | shell | milliseconds of sound kept ahead in the device, 20 to 500 ([after v0.1.0-dev.6](../after-dev6.md)) | 40 ms |
| `MUN_SHELL_SOUND_WARM` | shell | milliseconds the device plays well before the start-up's sound, 0 to 5000 (after v0.1.0-dev.6) | 2000 ms |
| `MUN_SHELL_SOUND_OUTPUT` | shell | what the output is called in Settings (`hdmi`, `virtual`) | not named |
| `MUN_SHELL_STARTUP_SOUND` | shell | the start-up's sound (16-bit 48 kHz stereo PCM, at most 4 MiB); none there, no intro | `/usr/share/mun-shell/startup.wav` |
| `MUN_COMPOSITOR_RENDERER` | the compositor of a game's session, in its unit | what it draws with: `gl`, or `pixman` on a machine without a GPU | `gl`, which the unit itself sets |

The Qt platform variables (`QT_QPA_PLATFORM` and the rest) are also the
profile's: the unit carries the framebuffer default, a board with a GPU
overrides it in a drop-in.

## Product

Timeouts, sizes and counts that say how the console behaves are constants
with a name, a unit and a reason, at the top of the component that owns
them: `services/mun-cardd/cardd.py`, `services/mun-launchd/launchd.py`,
`services/mun-launchd/save_gate.py`, the `k…` constants of each shell
source. They are not configurable. A few waits exist as variables, so that an image can tune
a privileged helper, and none is set today:

| Variable | Read by | Default |
| --- | --- | --- |
| `MUN_BLUETOOTH_SCAN_SECONDS`, `MUN_BLUETOOTH_LOOK_AGAIN_SECONDS`, `MUN_BLUETOOTH_PAIR_WAIT`, `MUN_BLUETOOTH_HANDLER_WAIT` | Bluetooth helper | 10, 6, 40, 5 s |
| `MUN_NETWORK_SCAN_WAIT`, `MUN_NETWORK_CONNECT_WAIT`, `MUN_NETWORK_RADIO_WAIT` | network helper | 10, 25, 60 s |
| `MUN_CARDD_SHAPE_RELEASE_WAIT` | card service | 3 s for a Shape copy to stop before a safe release is refused |

## Protocol

A value both ends of a socket, or the writer and the reader of a file, must
hold alike has one owner. Where a second process cannot import the owner
(the launcher does not ship the card tool; the shell is C++), it keeps a
copy, and `tests/test_frame_limits.py` fails when a copy differs or when a
name gains a copy the test does not list.

| Value | Owner | Copies |
| --- | --- | --- |
| Longest line on a service socket, newline included (2 MiB) | `cardd.py` `MAX_FRAME_BYTES` | `launch_frames.py`; shell `lineframes.h` `kServiceFrameMaxBytes` |
| Protocol number, socket group | `cardd.py` | `launchd.py` |
| Save formats, runtime profiles, directory-save ceiling | `mun_card/validate.py` | `launchd.py`, `save_units.py` |
| Save payload size, files per directory save, JSON depth, envelope separators, inflation limits | `mun_card/saves.py` | `launchd.py`, `save_units.py`, `launch_frames.py` |

Agreeing on the number is not agreeing on the behaviour. The readers are
also held to refusing the same lines: a line of the limit less one, the
limit and the limit plus one, whole and cut into reads, with a multi-byte
character split across two reads. Whole lines that came before a refused
one are acted on once, by every reader, whether they arrived in the same
read or in an earlier one; the reader then drops the connection. The card
service's control socket has a line limit of its own
(`CONTROL_LINE_MAX_BYTES`, the bound of a save's envelope), held the same
way. The Python readers in
`tests/test_frame_limits.py`, the shell's in
`services/mun-shell/tests/lineframes_test.cpp`, and the shell's executable
against a stand-in service in `services/mun-shell/tests/behaviour.py`
(`--only frames`).

What a game sees (`MUN_SAVE_SOCKET`, `MUN_CONTENT_DIR` and the others the
launcher sets for it) is the runtime contract of [runtime](../runtime.md),
not a setting. Nor is `MUN_SESSION`, the session's identifier, which the
compositor's unit gives to its module as the launcher gives it to the game.

## Safety

Bounds that exist so that a damaged card, a hostile save or a peer that
does not keep the protocol costs the console nothing: client counts, queue
sizes, inflation limits, mount and unit timeouts, how many packages the
library lists and how much of it goes in one line, the sandbox of each
unit, the sudoers entries. They sit beside the check they bound, are not read
from the environment, and a change to one comes with the test of the input
it refuses.

The privileged helpers (`network.py`, `bluetooth.py`, `mun-time`,
`reset.py`) are started through `sudo` with `env_reset`: no variable on
this page reaches them from the shell's environment. Their overrides below
can only be set by whoever already starts them as root.

## Laboratory

Hooks for experiments and tests. No image sets one; a behaviour that needs
one in production is in the wrong kind.

| Variable | Read by | Use |
| --- | --- | --- |
| `MUN_CARDD_SAVE_DELAY`, `MUN_CARDD_STAGE_DELAY`, `MUN_CARDD_VALIDATION_DELAY`, `MUN_CARDD_SHAPE_DELAY` | card service | seconds held inside a write, a game's preparation, a validation, a Shape copy, to place an event within it |
| `MUN_LAUNCHD_READER_GRACE` | launcher | seconds without the card service before a session ends (5) |
| `MUN_SHELL_DESIGN` | shell | `orbital` (the interface before the stage), or `previous` (its previous design), in place of the stage |
| `MUN_SHELL_QML_DIR` | shell | load QML from a directory in place of the compiled resources |
| `MUN_SHELL_MOTION_BACKEND`, `MUN_SHELL_MOTION_TRACE`, `MUN_SHELL_TIMING` | shell | renderer choice, trace and frame-time records for measurements |

Paths and tools a test replaces so that a service runs without root or
hardware. Their defaults are the product's layout:

| Variable | Default |
| --- | --- |
| `MUN_CARDD_SOCKET`, `MUN_CARDD_CONTROL_SOCKET`, `MUN_LAUNCHD_SOCKET`, `MUN_DISPLAYD_SOCKET` (the shell's, for the front display's service) | `/run/mun/cardd.sock`, `/run/mun/cardd-control.sock`, `/run/mun/launchd.sock`, `/run/mun/display.sock` |
| `MUN_CARDD_SOCKET_GROUP` | `mun-shell` |
| `MUN_CARDD_MOUNT_ROOT`, `MUN_CARDD_SHAPE_ROOT`, `MUN_CARDD_LIBRARY_EXPORT` | `/run/mun/cards`, `/run/mun/shape`, `/run/mun/library` |
| `MUN_CARDD_SAVE_STORE`, `MUN_CARDD_CATALOGUE` | `/var/lib/mun/saves`, `/usr/lib/mun/catalogue.json` |
| `MUN_LAUNCH_ROOT`, `MUN_CONTENT_MOUNT`, `MUN_SHAPE_ROOT` | `/run/mun/launch`, `/run/mun/card`, `/run/mun/shape` |
| `MUN_LAUNCH_RECORD` | `/var/lib/mun/launchd/launches.jsonl` |
| `MUN_PLAY_TIME` | `/var/lib/mun/launchd/play-time.json` |
| `MUN_GAME_CACHE`, `MUN_RELEASE_FILE` (the image's identity, whose build drops a game's cache) | `/var/lib/mun/cache`, `/usr/lib/mun/release` |
| `MUN_COMPOSITOR_PREFIX`, `MUN_COMPOSITOR_RUN` (where the compositor is installed and where each session's writes) | `/usr/lib/mun/weston`, `/run/mun-compositor` |
| `MUN_COMPOSITOR_BUILT` (where `services/mun-compositor/deploy/stage.sh` takes the built one from) | `/usr/lib/mun/weston` |
| `MUN_DRI_DIR` | `/dev/dri` |
| `MUN_GPU_FAULTS` | `/var/lib/mun/launchd/gpu-faults` |
| `MUN_NETWORK_CTRL_DIR`, `MUN_NETWORK_SYS_NET`, `MUN_NETWORK_STATE_DIR`, `MUN_NETWORK_DEFAULT_CONFIG` | `/run/wpa_supplicant`, `/sys/class/net`, `/var/lib/mun-wifi`, `/usr/lib/mun/wifi-default.conf` |
| `MUN_NETWORK_SYSTEMCTL`, `MUN_NETWORK_WPA_SUPPLICANT` | `/usr/bin/systemctl`, `/usr/sbin/wpa_supplicant` |
| `MUN_NETWORK_INTERNET_DIR`, `MUN_NETWORK_NETWORKD_RUN`, `MUN_NETWORK_NETWORKCTL` | `/var/lib/mun-internet`, `/run/systemd/network`, `/usr/bin/networkctl` |
| `MUN_BLUETOOTH_BUSCTL`, `MUN_BLUETOOTH_BLUETOOTHCTL` | `/usr/bin/busctl`, `/usr/bin/bluetoothctl` |
| `MUN_PERFORMANCE_SYSFS`, `MUN_PERFORMANCE_STATE` | `/sys`, `/run/mun-performance/governors.json` |
| `MUN_TIME_TIMEDATECTL`, `MUN_TIME_SYSTEMCTL`, `MUN_TIME_ZONEINFO`, `MUN_TIME_CLOCK` | `/usr/bin/timedatectl`, `/usr/bin/systemctl`, `/usr/share/zoneinfo`, `/var/lib/systemd/timesync/clock` |

The variables of the image build and of the QEMU laboratory
(`MUN_VM_*`, `MUN_BUILDER_*`) belong to the host tools:
[mun dev](../mun-dev.md).

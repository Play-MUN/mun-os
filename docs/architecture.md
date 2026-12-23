# Architecture

MUN™ OS as it is built today: the image, the console services, the host
tools and the boundaries between them. Contracts for card authors and games
are in [game-cards.md](game-cards.md), [saves.md](saves.md) and
[runtime.md](runtime.md).

## Product boundary

MUN will have one officially supported physical hardware configuration,
built on the Radxa Dragon Q6A, the board MUN OS's development profile runs
on ([MUN Dev](mun-dev.md)). The assembled console and a DIY installation on
that same configuration will use the same official MUN OS image. Ports to other
hardware are welcome as independently maintained forks; they do not extend
the official support.

The images that exist are development images: one for QEMU, which preview
releases carry, and one built from an experimental profile for our
development board, MUN Dev, a Radxa Dragon Q6A ([MUN Dev](mun-dev.md)).
QEMU and MUN Dev are development and test infrastructure, not product
platforms. `./mun build`, the official image, refuses until the hardware
configuration is settled, and never produces a development image labelled
as a release.

## Components

```
Card ───────► mun-cardd ── card states (cardd.sock) ──────────► mun-shell, mun-launchd
                  ▲
                  └── stage · save · release (cardd-control.sock, root only) ── mun-launchd

mun-shell ── launch · release · acknowledge (launchd.sock) ──► mun-launchd
mun-launchd ── systemd-run ──► mun-game-<session>   runs the copy in /run/mun/launch/<session>/
```

| Component | Language | Role |
| --- | --- | --- |
| [MUN Shell](../services/mun-shell/README.md) (`mun-shell`) | C++ and Qt 6 QML | The interface on tty1: home, card states and options, Play, session results, safe eject, settings and system information, power off; it draws a card's [MUN Shape](shape.md) while the card is in. Unprivileged; it reads the system, never changes it, except through root helpers with fixed vocabularies, each named word for word in its sudoers rule: power (`mun-power poweroff|reboot`), reset (`mun-reset request`), the clock (`mun-time`), the network (`mun-network`) and Bluetooth controllers (`mun-bluetooth`) |
| [Card service](../services/mun-cardd/README.md) (`mun-cardd`) | Python | Mounts cards for the console and is the only process that writes to one: detects eligible media, checks the file system and mounts it read-only in its private mount namespace, validates the manifest, publishes states, stages a game's entry, writes saves, and copies a valid card's MUN Shape package, checked, to RAM for the shell ([shape](shape.md)) |
| [Launcher](../services/mun-launchd/README.md) (`mun-launchd`) | Python | Authorises and supervises game sessions: re-checks the card, has the entry staged, stops the shell, runs the game as a sandboxed transient unit, coordinates saves, records the result and restores the shell whatever happened |
| [Game compositor](../services/mun-compositor/README.md) (`mun-compositor@<session>`) | C, on Weston | Puts the window of a `linux-arm64-wayland-v0` game on the display for one session, and tells the launcher when its first picture was shown |
| [Console reset](../services/mun-reset/README.md) (`mun-reset`) | Python | *Reset console*: refuses while a card is in the slot or a game runs; otherwise marks the reset and restarts, and at the next boot, before the journal and the console's services, deletes exactly its plan (settings, the system's history, the shell's caches) and nothing of a card |
| [Network](../services/mun-network/README.md) (`mun-network`) | Python | The console's Wi-Fi for Settings › Network: the radio's state, a scan, joining and forgetting a network the player chose, Wi-Fi on or off, through wpa_supplicant's control socket; run by the shell through sudo, as the clock's helper |
| [Bluetooth](../services/mun-bluetooth/README.md) (`mun-bluetooth`) | Python | The console's Bluetooth controllers for Settings › Controllers: the adapter, the controllers paired, a scan, pairing (Just Works, then trusted, so it connects again by itself) and forgetting, through BlueZ over D-Bus; run by the shell through sudo. Beside it `mun-bluetooth-links`, a root service that requests active mode on this adapter's classic ACL links and checks the resulting link policies |
| [`mun_card`](../tools/mun-card/README.md) | Python | The card format: strict TOML subset, validation, save bounds and the envelope rule. Shared by the card service and the host tool, so both apply the same rules |
| [`mun-card`](../tools/mun-card/README.md) | Python | Host tool: creates, inspects offline, hashes and converts card images; checks and packages MUN Shape |
| [Image build](../os/README.md) (`os/`) | shell, mkosi | Composes the image from pinned inputs in a disposable builder and records BUILD-INFO |
| [Laboratory](../vm/README.md) (`vm/`, `./mun dev`, `./mun vm`) | Python | Host side: builds, QEMU guests, virtual cards, input, evidence |

The services are systemd units with local UNIX sockets carrying
newline-delimited JSON. Each component's README documents its protocol,
units and privileges.

## Boundaries

- **The card is untrusted input, checked where the console relies on it.**
  Before mounting, the card service requires a whole-image ext4 with a clean
  superblock. It then validates the manifest; the paths the manifest declares,
  which must be relative, link-free and of the expected type, checked
  component by component; the cover's size and dimensions; and, at launch,
  the entry's size and ELF header. Saves are bounded in size and checked as
  [saves.md](saves.md) describes before they reach a game; a single-object
  game still parses its own save. The rest of the content is not inspected:
  the kernel still parses the card's file system, the shell decodes the
  cover, and the game reads its own data, so each of them handles untrusted
  bytes. Nothing establishes who made a card. Nothing on the card becomes a
  command line.
- **One writer for the medium.** The card service mounts a card for the
  console inside its own mount namespace, read-only except during a save's
  write window, and is the only process that writes to it. For a card with
  `content.access = "mount"`, systemd mounts the same device a second time,
  read-only, inside the game unit's own mount namespace; that view is the
  game's only access to the card ([runtime.md](runtime.md#content-during-play)).
  The shell and the launcher never see a mount.
- **Only a copy crosses.** A game's executable is copied to an executable
  RAM file system for its session and run from there; nothing runs from the
  card.
- **The game is sandboxed.** Unprivileged user, no capabilities, no network,
  a read-only system and only the devices of its runtime profile. It can
  write to its session's `work/` directory, to the private `/tmp` and
  `/var/tmp` systemd gives its unit, and to a shared-memory file system of
  its session's own ([runtime.md](runtime.md#what-the-game-gets)); nothing
  it writes outlives the session or reaches the card except through the
  console's saves.
- **The shell holds no privileges.** It requests; the launcher and the card
  service decide. The shell and a game never own the display or the keyboard
  at the same time.
- **Recovery does not depend on the launcher.** Each game unit has its own
  cleanup unit, the launcher restarts and adopts a running game, and a
  restore unit brings the shell back if nothing else does. All of them wait
  for a game's compositor to have ended first, by the same rule
  ([runtime.md](runtime.md#compositor)).
- **Offline.** Playing, saving and restoring need no account, no server
  and no network, and nothing waits for one. Nothing connects, cable or
  Wi-Fi, until the player allows the console online: the welcome asks at
  the first start and after a console reset, and Settings › Network
  changes the answer (`mun-network`). Then a cable is configured by itself
  when one is in (DHCP, `systemd-networkd`), and Wi-Fi joins only the
  networks the player chose in Settings › Network;
  names resolve through a local resolver that announces nothing and asks
  no server the network did not give. MUN OS's one network client is the
  clock's (`systemd-timesyncd`), which asks a time server only while a
  network is up and the player leaves the time to the internet (Settings ›
  Language and time). MUN Dev's profile adds SSH for the laboratory.

## Development and release

The development image and a future release compose the same services and the
same common root file system; the development profile adds explicit
development access (qemu-ga, QEMU's guest-side control daemon, on a
virtio-serial port that only the host developer can open) and nothing else. A release composition
will not include it. The image identifies itself in `/usr/lib/mun/release`
and BUILD-INFO (`environment = "qemu-arm64"`, `release = false`).

What is specific to the QEMU development environment today, and will belong
to the hardware integration once one is selected:

- card media discovery: virtio block devices with an `NPT-` serial, which the
  laboratory assigns; a physical reader will identify cards its own way, and
  must exclude the system disk explicitly;
- display: virtio-gpu, 1920×1080 by default and any mode the shell asks for
  (720p to 1440p), the shell on Qt's `linuxfb` with software rendering and
  a scale factor, games on Mesa's software renderer;
- boot, kernel and firmware: Debian's arm64 kernel with systemd-boot;
- sound: a virtio-sound device;
- input: USB keyboard and tablet.

The shell itself draws through whichever renderer it is started on: Qt
Quick's software renderer, as in the laboratory, or a graphics API (OpenGL
ES through Qt's `eglfs`) where the hardware integration provides one; it
finds out at run time and says which in its journal
([services/mun-shell/README.md](../services/mun-shell/README.md), *On a
graphics API*).

MUN Dev's profile is a first integration of that kind, for a board that is
not the console's: the vendor's kernel and firmware, the shell on the GPU,
sound through the board's DSP, cards in its microSD slot
([MUN Dev](mun-dev.md#what-the-profile-does-differently)).

The hardware integration will own boot, kernel and firmware, GPU and NPU
libraries, device permissions, display and audio configuration, reader
discovery and power and thermal policies. Common code requests a MUN
operation or a runtime profile rather than wrapping hardware generally.

## Not implemented

- A supported console: on the Radxa Dragon Q6A, the board MUN is built
  on, MUN OS runs as [MUN Dev](mun-dev.md), a development profile with no
  published image.
- Versioned content and updates on the card, and the object store they need.
- OS updates, rollback and recovery.
- A controller layer of the console's own for games: a game reads the
  console's input devices, controllers among them, as they are (read-only
  evdev); the shell's menus take controllers through their own
  ([MUN Shell, Controls](../services/mun-shell/README.md#controls)).
- Emulators and imported game collections.
- A published release image.

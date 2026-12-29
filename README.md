# MUN OS

**English** · [Español](README.es.md)

MUN OS is the open operating system of MUN, an independent video game console
in development: it plugs into your TV, and your games stay on it to play
offline. You can try it on your computer today, as a virtual console.

> **These pages describe v0.1.0-dev.6.1**, a development preview: an
> experimental ARM64 image for a virtual console, not the console itself.
> Until it is on the [releases page](https://github.com/Play-MUN/mun-os/releases), use
> [v0.1.0-dev.6 with its own instructions](https://github.com/Play-MUN/mun-os/blob/v0.1.0-dev.6/docs/getting-started.md).
> [What works and what does not yet](#what-works-today-and-what-does-not-yet).

![MUN OS v0.1.0-dev.6.1 in the virtual console: Reef, the example of MUN Shape's motion, a moving coral sea with its portal open, the time above it and Play at the foot](docs/images/opening.en.jpg)

- **[Try MUN OS](docs/getting-started.md).** Download the preview and start
  the virtual console, without compiling: you need Python and QEMU
  ([compatibility](docs/compatibility.md)). **It brings no games:** only
  MUN OS's own examples, such as Reef, in the picture above, and MUN
  Collect, a small test game.
- **[Make a game for MUN](docs/guides/create-game-card.md).** Package your
  game, [bring an existing one](docs/guides/port-a-game.md), and
  [dress the console in it](docs/guides/shape-your-game.md) with MUN Shape.
- **[Contribute](CONTRIBUTING.md#ways-to-help).** Try it on your computer,
  report what fails, translate, or take one of the
  [tasks we need today](CONTRIBUTING.md#first-tasks).

## Yours, and offline

MUN starts digital: a console that plays offline, that you can repair and
that is also a dev kit.

- **Your games stay on your console.** A game in its library starts with no
  account, no activation and no network, and keeps doing so.
- **Your progress stays with it.** A game's saves are kept on the console.
- **It only connects if you want it to.** The console starts offline; the
  internet is the player's choice, in Settings.
- **The physical format is where MUN is heading:** the idea it was born
  from, under study, with no date. Cards made for earlier previews still
  play, with their saves on the card.

## What works today, and what does not yet

MUN OS v0.1.0-dev.6.1 is a development preview
([what changed since v0.1.0-dev.6](docs/after-dev6.md)). In the virtual
console:

- **Home** opens after a short intro on the last game played: where it is,
  when it was played last and for how long in all, its own world or cover
  behind, and *Play* or *Continue*. A navigation arc goes to Games,
  Universe, Home, Settings, Power off and Restart. Settings covers the display,
  sound, network, controllers, language (English or Spanish), time,
  appearance and system options. Its *Storage* and *Privacy* sections are
  listed and say *Not available yet*.
- **Games** lists the library: games kept as files on the console, or in a
  folder named `MUN` on an ordinary microSD ([library](docs/library.md),
  experimental). The interface cannot copy a game to the console yet.
  Choosing one opens its **pre-screen**: the game has the
  screen, with its own row of options (Play, and the options it declares,
  such as Achievements or Gallery), and B goes back.
- **Keyboard and controllers.** The keyboard drives the virtual console,
  which has no Bluetooth. On [MUN Dev](docs/mun-dev.md) a controller drives
  every menu and is read by games; Settings pairs and forgets Bluetooth
  controllers, and the top bar shows them with their batteries.
- **Games run sandboxed**, validated before anything in them runs, and hand
  the console back however they end; the console's system button ends a game
  at any time. Games built on SDL or OpenGL start in the console's
  resolution. In beta, a game can draw with
  [Vulkan 1.3](docs/runtime.md#runtime-profiles) in a window of its own, and
  can find what it compiled the next time, if the console has room for it.
- **MUN Shape v1:** a declarative package of resources a game brings (a
  palette, a world behind its pre-screen, transitions and sounds) that the
  console draws with its own code; nothing in it runs. MUN keeps the layout,
  the words, Settings and legibility, and the player decides how much of it
  to show.
- **MUN Shape's motion, an experimental draft:** a scene that moves behind
  the pre-screen and answers it, declared as data and played by the
  console's own player. **Reef** is its example. The draft's names and limits
  may change in any version ([MUN Shape motion](docs/shape-motion.md)).
- **Examples:** MUN Collect, a small game; a graphics and audio probe; MUN
  Shape packages (`sea`, `paper` and Reef, with the studio that makes it).

| Home | Settings |
| --- | --- |
| ![Home in the virtual console: Reef, the last game played, with Play, its moving coral sea behind, and the arc at the foot with Games, Universe, Home, Settings and Power off](docs/images/home.en.jpg) | ![Settings in the virtual console, on Display: the sections on the left and the display's settings on the right](docs/images/settings.en.jpg) |

These are screenshots of the virtual console
([where each image comes from](docs/images/README.md)); the one at the top
is the pre-screen of Reef, the example of MUN Shape's motion.

**MUN Dev** is the experimental build for the Radxa Dragon Q6A. It supports
1080p at 60 Hz over HDMI, audio, Bluetooth controllers, a library on
microSD and games drawn by its GPU with Vulkan. You build it yourself. The
[MUN Dev guide](docs/mun-dev.md) lists the hardware checks and their results.

The image includes the service for **[3MB1](docs/front-display.md)**, the
optional front display, and the console's own scenes for it, in the
console's language (English or Spanish): a moment's wait while the
console starts, the MUN logo and a welcome when Home is ready, a loading
scene while a game starts and a farewell when it ends, a goodbye
when the console turns off, and a sweep across the panel every 30
minutes while nothing is shown.
Games draw their own through its API. The service starts only when the
SPI device is present; the Q6A image enables SPI 12 for it.
The virtual console runs without the panel.

**Still in development** are game and system updates, the assembled console
and Universe, which shows what it will have: a store, a catalog, a place to
create and a community. See
[Architecture](docs/architecture.md) for the roadmap.

## Open, and where it is going

MUN OS's own work is under the [Apache License 2.0](LICENSE): you may study
the code, change it, rebuild the image and distribute it under the terms of
its licenses. Each release publishes the corresponding source of every
package in its image; third-party components keep their own terms, and the
MUN and Play MUN names and logos, MUN's start-up, the interface sounds and
the front display's scenes are not under that licence: they have
[their own terms](NAME-AND-LOGO.txt) ([licensing](docs/licensing.md)).

Today a preview release carries one experimental image, ARM64 like the
console, that QEMU runs as a virtual console; the image says so itself
(`environment = "qemu-arm64"`, `release = false`). The source also has
MUN Dev's profile for the Radxa Dragon Q6A, the board MUN is built on: the
console has **one officially supported hardware configuration**, and the
assembled console and DIY builds on it will use the same official image.
Open and adaptable does not mean it runs on any board today: a physical port
needs its own integration (boot, display, sound, input, storage), as MUN
Dev's profile shows, and ports to other hardware are welcome as
independently maintained forks. The
[releases](https://github.com/Play-MUN/mun-os/releases), the
[pull requests](https://github.com/Play-MUN/mun-os/pulls) and
[playmun.com](https://playmun.com) show where it is going.

## Where it runs

Every computer below runs the same image with the same tools; only how QEMU
is installed differs ([getting started](docs/getting-started.md#1-what-you-need)).
QEMU runs the console with the processor's own virtualization on an ARM64
computer whose system offers it to QEMU (macOS on Apple Silicon, Linux with
KVM); otherwise, on x86_64 and on ARM64 alike, it emulates the processor:
the same console, slower.

| Your computer | The console's processor | Checked |
| --- | --- | --- |
| macOS, Apple Silicon | Virtualized (HVF) | v0.1.0-dev.6 on a Mac (macOS 27) and in CI on macOS 15, headless and emulated |
| Linux, x86_64 or ARM64 | Emulated; KVM on ARM64 not tried yet | v0.1.0-dev.6 in CI, headless |
| Windows, x86_64 or ARM64 | Emulated | v0.1.0-dev.6 in CI (Windows Server 2025; Windows 11 ARM64), headless |

"In CI" is the Hosts workflow: download a preview, start the console, play
its game, power off, in GitHub's virtual machines, without a window. It
checks each preview's own files before they are published, and that
preview's release notes give the result.

Outside QEMU, MUN OS runs on MUN Dev, from a profile of its own:
[what has been checked there](docs/mun-dev.md#what-has-been-checked).

## Principles

- A game you have starts offline, without an account or an activation
  server, and keeps doing so. Optional online features must be explicit,
  and the internet is the player's choice.
- The console can be opened and repaired, and it is also a dev kit.
- The console's storage holds the system, the player's library and its
  saves, recovery, and bounded caches and scratch space.
- Updates, once they exist, keep the original version of a game available.
- Common software depends on MUN and Linux contracts; boot, GPU, NPU, front
  display and thermal details belong to the hardware integration.
- Game data a player supplies is separate from MUN's software: MUN OS
  carries no game but its own examples.

## Documentation

- [Getting started](docs/getting-started.md) and [compatibility](docs/compatibility.md)
- [Build the image yourself](docs/getting-started.md#build-the-image-yourself)
  from pinned inputs, change it and run your own (checked on a Mac with Apple
  Silicon)
- [Make a game for MUN](docs/guides/create-game-card.md) and
  [bring a game to MUN](docs/guides/port-a-game.md)
- [Dress the console in your game](docs/guides/shape-your-game.md) with MUN
  Shape, and [see it in action](docs/guides/see-shape-in-action.md)
- For game authors: [the game's image](docs/game-cards.md),
  [the library](docs/library.md), [saves](docs/saves.md),
  [running a game](docs/runtime.md), [MUN Shape](docs/shape.md) and
  [its motion](docs/shape-motion.md) (draft)
- [Architecture](docs/architecture.md), [image build](os/README.md),
  [laboratory](vm/README.md), [MUN Dev](docs/mun-dev.md) and
  [every document](docs/README.md)
- [Licensing](docs/licensing.md), [security](SECURITY.md),
  [contributing](CONTRIBUTING.md)

## Repository map

| Location | Responsibility |
| --- | --- |
| `services/` | The console's interface (MUN Shell), the card and library service, the launcher, the front display's service, and the helpers for the network, Bluetooth controllers, the time and the console reset |
| `tools/` | `mun-card`, the shared card package and a Vulkan shader cache for development runs |
| `os/` | MUN OS image composition: pinned inputs, mkosi configuration, builder scripts, the profiles (the virtual console's and MUN Dev's) |
| `vm/` | The laboratory: builder VMs, image guests, virtual cards, downloads, and a fast loop for the interface |
| `mun` | The tools' entry point: `./mun get`, `./mun play`, `./mun card`, `./mun dev` |
| `examples/` | Example games and MUN Shape packages |
| `tests/`, `scripts/` | Host regressions and the documentation check |
| `docs/` | Guides, contracts, architecture and reference; Spanish translations in `docs/es/` |
| `.local/` | Ignored: builds, guests, card images, downloads |

`make check` (Python 3.9 or later, Make) runs the documentation check, the
Python syntax check, the host regressions and, with a C compiler, the example
game's save tests: no network, no VM.

## Who makes it, and the license

MUN is made by **Play MUN**, the studio of **Iván Moreno Mendoza**, who
founded the project and maintains MUN OS: he reviews the changes and decides
what goes into its official version. MUN OS's own work is Copyright 2026
Iván Moreno Mendoza, licensed under the [Apache License 2.0](LICENSE)
([NOTICE](NOTICE)); contributions stay their authors' and are licensed under
the same terms. Third-party components (typefaces, Debian packages) keep
their own terms. The Apache License grants no rights to the MUN and Play MUN
names and logos, nor to MUN's start-up (its intro's source and its sound),
the interface sounds or the front display's scenes: they are all rights
reserved except as [their own terms](NAME-AND-LOGO.txt) allow
([licensing](docs/licensing.md)). Earlier releases distributed the interface
sounds under the Apache License 2.0; those copies keep that licence. MUN™ is
a trademark of Iván Moreno Mendoza.

The project had another name before. Games packaged then carry
`neptune.toml`, save as `neptune-save/1` and receive `NEPTUNE_*` variables;
the console still reads and plays them, and `mun-card convert` makes a MUN
copy on request ([naming generations](docs/game-cards.md#naming-generations)).

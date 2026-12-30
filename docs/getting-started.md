# Getting started

**English** · [Español](es/getting-started.md)

Run MUN™ OS on your computer as a virtual console: look around its
interface, insert a card, play, save, eject the card safely and continue
later, then see a game dress the console with MUN Shape. No compiler is
needed: you download the tools and a ready-made image. Where each step has
been checked is in [compatibility](compatibility.md).

## 1. What you need

To play: Python 3.9 or later, QEMU 8.2 or later (its `qemu-system-aarch64`,
`qemu-img` and the ARM64 UEFI firmware) and about 1.5 GB of free disk.

- **macOS**: `brew install qemu` ([Homebrew](https://brew.sh)). The system
  `python3` works.
- **Debian or Ubuntu**: `sudo apt install qemu-system-arm qemu-utils
  qemu-efi-aarch64 python3`, and `qemu-system-gui` for the window. Other
  distributions package the same programs; the firmware is usually called
  AAVMF or edk2-aarch64.
- **Windows on an x86_64 computer**: [QEMU for Windows](https://www.qemu.org/download/#windows)
  (its installer puts the firmware next to `qemu-system-aarch64.exe`; the
  tools also look in `C:\Program Files\qemu`) and Python from
  [python.org](https://www.python.org/downloads/windows/). Run the tools as
  `py mun …`.
- **Windows on an ARM64 computer**: QEMU for Windows is built for x86_64 and
  cannot run the console there. Use [MSYS2](https://www.msys2.org)'s ARM64
  build: in its CLANGARM64 shell, `pacman -S mingw-w64-clang-aarch64-qemu
  mingw-w64-clang-aarch64-qemu-image-util` (the tools also look in
  `C:\msys64\clangarm64\bin`), and Python from python.org.

Sections 2 to 6 need nothing else. Section 7, MUN Shape, makes a card, and
the card tools also need e2fsprogs 1.47 or later: `brew install e2fsprogs`
on macOS, the `e2fsprogs` package on Linux; on Windows, WSL 2 (not tried).
Building the image needs more again ([below](#build-the-image-yourself)).

## 2. The tools

**First, check that the release is out.** This page is for v0.1.0-dev.6.1, and
its commands need it. If the
[releases page](https://github.com/Play-MUN/mun-os/releases) does not list it
yet, follow
[the v0.1.0-dev.6 guide](https://github.com/Play-MUN/mun-os/blob/v0.1.0-dev.6/docs/getting-started.md)
instead, for the tools and for the image.

The tools are this repository. Either clone it at the release:

```sh
git clone --branch v0.1.0-dev.6.1 https://github.com/Play-MUN/mun-os.git
cd mun-os
```

or download the *Source code* archive of a
[preview release](https://github.com/Play-MUN/mun-os/releases) and unpack it.
Use the tools of the same release as the image when you can.

## 3. The image

A preview release carries the image, its record (`BUILD-INFO.json`), four
cards (MUN Collect, MUN OS's small test game; MUN Collect dressed in the
`sea` MUN Shape sample; MUN Collect dressed in Reef, the example of MUN
Shape's motion; and the MUN Test Card), the licence texts and
`release.json`, which lists those files with their size and SHA-256. It
brings no games but these examples. An earlier preview has the pages of its
own tag. If you already have a preview, read
[Coming from an earlier preview](#coming-from-an-earlier-preview) first.
Give `./mun get` the address of its `release.json`:

```sh
./mun get https://github.com/Play-MUN/mun-os/releases/download/v0.1.0-dev.6.1/release.json
```

It downloads every file, checks each one against `release.json`, installs
the image under `.local/mun/builds/` and the cards under `.local/gamecards/`.
An interrupted download resumes when you run the same command again. A card
that already exists is never replaced (it may hold your saves). On Windows:
`py mun get …`.

Before it fetches anything it compares what is left to download and unpack
with the free space on the disk, and says so if there is not enough. It
refuses a download it cannot hold to its rules, naming the reason: an
address that redirects from https to plain http; a `release.json` whose
file names a computer would not keep apart or whose sizes no release has;
an image that does not hold all of itself (one that would read another file
of your computer as its disk). None of that happens with a release from the
releases page.

### Coming from an earlier preview

Your cards and the saves on them carry over: a game saved with v0.1.0-dev.5
or v0.1.0-dev.6 continues in v0.1.0-dev.6.1. Before you start, eject the
cards and shut down the virtual consoles. In the old folder, use `./mun dev list`
to note the guest name of the console you want to return to. It may be `play`
or a name you chose earlier.

1. **If you used Git**, update the tools in your existing clone.

   ```sh
   git fetch --tags
   git checkout v0.1.0-dev.6.1
   ```

   **If you downloaded a source archive**, skip the Git commands. Keep the
   old folder. Unpack the new archive into a separate folder and copy the
   card files (`*.img`) from the old `.local/gamecards/` to the new
   `.local/gamecards/`. Create the folder if needed. Do not overwrite any
   cards. The two copies now keep separate saves. Continue in the new folder.

2. From v0.1.0-dev.6, go to step 3: its Reef is this release's. From
   v0.1.0-dev.5, installing never replaces a card, so you would keep the
   earlier Reef. To get this release's, rename yours **before** installing.
   This changes nothing if there is a `reef-dev5.img` already:

   ```sh
   test -e .local/gamecards/reef-dev5.img || mv -n .local/gamecards/collect-reef.img .local/gamecards/reef-dev5.img
   ```

   On Windows, `ren .local\gamecards\collect-reef.img reef-dev5.img`, which
   refuses a name already taken.

3. Install the image with the `./mun get` command above.

4. Start the new image in a console of its own. The command printed by
   `./mun get` starts that image with MUN Collect. To follow this page from the
   beginning without a card, use the command below. If you have a console
   named `dev61` already, choose another name. `./mun dev list` shows the
   name the new image was installed under (`d<month><day>-<time>` of its
   build, unless you chose one with `./mun get … --name NAME`):

   ```sh
   ./mun play --build NAME --guest dev61
   ```

That is section 4's `./mun play`: go on from there. Use `--guest dev61` in the
commands below as well, and `dev61` where they say
`play` (`./mun dev vm dev61 card-attach collect`, `.local/mun/guests/dev61/`).
The earlier console stays as it was, with its own settings and anything saved
on the console itself. [What to expect of the upgrade, and how to go
back](after-dev6.md#coming-from-v010-dev6).

## 4. Start the console and look around

```sh
./mun play
```

The console opens in a window, with sound on the computer's own output
(checked on macOS so far: [compatibility](compatibility.md)). The window has
the keyboard while it is in front:

| Key | In the console |
| --- | --- |
| Arrows | Move |
| Enter (or A) | Choose, go in |
| Esc (or B) | Go back |
| Home, held for two seconds | Leave a game, also one that does not answer |

On a Mac laptop, Home is **Fn** + left arrow. What the game had not saved
is lost.

The first time, the console asks for its language and whether to use an
internet connection. *No* is in focus: MUN needs no connection to play, and
*Settings* › *Network* changes it later. A last screen says it is time to
play: Enter goes on.

![The first start: Do you want an internet connection? MUN needs no connection to play; Yes, and No in focus](images/internet.en.jpg)

Then Home, which shows the last game played, or a new one, with *Play* or
*Continue*; a new console with no card in it says that it is ready to play. At
the foot, an arc: **Games** (the library and the card in
the slot), **Universe** (what is to come, under construction), **Home**,
**Settings** and **Power off**, which
shuts the console down cleanly and closes the window; closing the window
yourself is pulling the plug. **Restart** is one step past *Power off* and
appears as you come near it. The line at the top says the network
(*Offline*: the console needs none), the moon's phase and the time.

![Home in the virtual console: Reef, the last game played, with Play, its moving coral sea behind, and the arc at the foot with Games, Universe, Home, Settings and Power off](images/home.en.jpg)

![Universe, under construction: four covers, a store, a catalog, a place to create and a community, with the store's in focus](images/universe.en.jpg)

*Settings* has *Display* (the resolution, which the window follows),
*Sound*, *Controllers*, *Storage*, *Network*, *Appearance*, *Privacy*,
*Language and time* (English or Spanish) and *System*. *Storage* and
*Privacy* say *Not available yet*, and the virtual console has no Bluetooth
or Wi-Fi adapter: those are for [MUN Dev](mun-dev.md). *System* ›
*Reset settings* keeps the language; *Reset console* returns the console to
its first day: nothing on a card is touched.

![Settings in the virtual console, on Display: the sections on the left and the display's settings on the right](images/settings.en.jpg)

## 5. Put in MUN Collect and play

With Home on screen, from a second terminal in the same folder:

```sh
./mun dev vm play card-attach collect
```

That puts `.local/gamecards/collect.img` in the console's slot, as a hand
would. The console reads the card and checks it, and **Games** lists MUN
Collect. Choose it: its **pre-screen** opens, laid out as Home lays out a
game: its title and the game's own row (*Play* and *Eject safely*) beside
its cover. **Enter** is Play.

In MUN Collect the arrows move the square, **S** saves on the card
("PARTIDA GUARDADA"; the game's own texts are Spanish) and **Esc**
ends the game. The console comes back to the pre-screen and asks for
nothing: *Play* is in focus, so **Enter** would start the game again. After a
minute of play or more, a notice says for how long you played and goes by
itself. Only a problem, with the game or with its save, opens a dialog:
**Enter** closes it.

## 6. Eject it safely, and continue later

On the pre-screen choose **Eject safely**: the console finishes with the
card and releases it, and the window takes it out of the slot at once.
**Esc** goes back to the arc; **Power off** closes the console.

Later, the card goes in as the console starts:

```sh
./mun play --card collect
```

Choose it in Games and play: MUN Collect says "PARTIDA RECUPERADA" and the
square is where you saved it. The save is on the card
(`.local/gamecards/collect.img`), not in the console: another console, or
another build, continues from it.

When you are done, **Esc** ends the game; eject the card as above and choose
**Power off**. The next section starts a console of its own.

## 7. See MUN Shape

A game can dress its pre-screen in its own identity: colours, a world behind
its row, transitions and sounds, from a package of resources that the
console draws with its own code. With e2fsprogs (section 1), one command
shows a sample:

```sh
./mun dev shape examples/shape/sea --window
```

A console of its own (the guest `shape`, made the first time from your
latest image) opens in a window with a disposable card: your MUN Collect
dressed in the `sea` sample. Choose it in Games and its pre-screen is under
water. Play it, come back, eject it; *Power off* ends the preview. Your own
cards are only read. The other sample is `examples/shape/paper`.

Without e2fsprogs, the release's own dressed card shows the same:
`./mun play --card collect-sea` (it is installed as
`.local/gamecards/collect-sea.img` beside MUN Collect, with saves of its own).

This release's image also plays MUN Shape's motion, an experimental draft
([MUN Shape motion](shape-motion.md#trying-it)), and brings its example:
`collect-reef`, MUN Collect dressed in Reef, a sea that moves behind the
pre-screen. *Reduce motion* holds the scene still. Installing a release
never replaces a card you already have.

```sh
./mun play --card collect-reef
```

![A pre-screen dressed in Reef: a coral sea with its portal open under the time, the title and Play](images/opening.en.jpg)

*Settings* › *Appearance* › *MUN Shape* (Full, Colors only, Off) and
*Reduce motion* change how much of it you see.

![Settings, on Appearance: MUN Shape set to Full and Reduce motion off](images/settings-appearance.en.jpg)

[See MUN Shape in action](guides/see-shape-in-action.md) shows how such a
package is made and what to look at; [dress the console in your
game](guides/shape-your-game.md) makes one of your own.

## Where things are

| Path | What |
| --- | --- |
| `.local/mun/builds/<name>/` | An installed image, its `BUILD-INFO.json`, its licences |
| `.local/mun/guests/<name>/` | A virtual console's own disk, logs and screenshots (`./mun play` uses `play`) |
| `.local/gamecards/*.img` | Cards, with their saves |

`./mun dev list` lists builds and consoles. `./mun play --build NAME
--guest NAME` starts another console over another image; a console stays
bound to the image it was created from.

## If something goes wrong

- *No ARM64 UEFI firmware found*: install the firmware package above, or
  name the file with `MUN_VM_FIRMWARE`.
- *QEMU … has no virtio-sound device*: QEMU is older than 8.2; upgrade it,
  or start with `--audio off`.
- On Windows ARM64, *QEMU's x86_64 build, which cannot run the console*: use
  MSYS2's ARM64 build, above.
- The console's own logs: `./mun dev vm play shell-log`, `launchd-log`,
  `cardd-log`; its serial console: `.local/mun/guests/play/console.log`.
- Something unclear or wrong in these steps: say so in an
  [issue](https://github.com/Play-MUN/mun-os/issues/new/choose); that helps
  too.

## Build the image yourself

Building is separate from playing and needs more: a Mac with Apple Silicon
(Xcode command line tools, Python, and `brew install qemu e2fsprogs`), or an
ARM64 Linux computer with KVM (Git, Make, OpenSSH, QEMU, e2fsprogs,
`xorriso`; not tried yet). Windows does not build (use WSL 2). A build runs in
a disposable builder VM, downloads its pinned inputs from a dated Debian
snapshot and takes about 10 GB of disk:

```sh
make check                        # the host checks
./mun dev build --name one        # → .local/mun/builds/one/, with the example games beside the image
./mun card create mycollect --variant game --game .local/mun/builds/one/games/mun-collect/mun-collect
./mun play --build one --guest mine --card mycollect
```

A build leaves its games beside the image, not on cards: the third line
makes a MUN Collect card from this build's copy
([create a card](guides/create-game-card.md) explains it).

How an image is composed and what a build records: [image build](../os/README.md).
Consoles in the background, keys and screenshots from a script, virtual card
insertion: [laboratory](../vm/README.md).

# The library (experimental)

The development images for QEMU and MUN Dev (Q6A) can play a game
from a file or a whole card. Both use the same game image. Where
you put it determines where progress is saved.

| How you use the image | Where the save lives |
| --- | --- |
| File in the console library | On the console |
| File in `MUN/` on a microSD | On the console, even after you remove the microSD |
| Whole card | On that card |

The library is experimental. v0.1.0-dev.6 is the first preview that
includes it; v0.1.0-dev.5 and earlier do not. An image with the library disabled follows the
[card](game-cards.md), [save](saves.md) and [runtime](runtime.md)
contracts.

## Try MUN Collect

The cards of a [release](getting-started.md#3-the-image) are packages
already: `.local/gamecards/collect.img` only needs a copy named
`collect.mun` in a folder named `MUN` on an exFAT microSD. The virtual
console takes a disk image in its place. On a Mac, this makes one named
`microsd`, mounted meanwhile in a folder of its own; if there is one with
that name already it says so and changes nothing:

```sh
(
  set -eu
  image=.local/gamecards/microsd
  for taken in "$image.img" "$image.dmg"; do
    if [ -e "$taken" ]; then echo "$taken exists already: nothing was changed" >&2; exit 1; fi
  done
  volume="$(mktemp -d)"
  hdiutil create -size 256m -fs ExFAT -volname GAMES -layout MBRSPUD "$image.dmg"
  hdiutil attach -nobrowse -mountpoint "$volume" "$image.dmg"
  mkdir "$volume/MUN"
  cp .local/gamecards/collect.img "$volume/MUN/collect.mun"
  hdiutil detach "$volume"
  mv -n "$image.dmg" "$image.img"
)
```

Then start the console with it in:

```sh
./mun play --card microsd
```

**Games** lists MUN Collect as *microSD*, and its saves stay on the
console. The interface has no way yet to copy a game to the console's own
library.

To make a package of your own build, start with the
[MUN Collect executable](../examples/mun-collect/README.md)
from an ARM64 Linux build. From the repository root, the example below
uses the output of a console build named `one`. Substitute your build
name if it differs. The card tools need e2fsprogs.

```sh
./mun card create ./collect.img --variant game --game .local/mun/builds/one/games/mun-collect/mun-collect
./mun card inspect ./collect.img --json
```

Check that `valid` and `unchanged` are true. Keep the `edition` value
to compare copies. On an exFAT microSD, create a folder named `MUN`
at the root and copy the file there as `collect.mun`. Eject it from
your computer, insert it in the console and open **Games**. Select
**MUN Collect**, then **Play**. If the game is missing, check the file
name and [location](#what-makes-a-game-appear).

## One game, one image

A package is a [card image](game-cards.md#image) named `NAME.mun`; the console
also reads `NAME.mundisk`, the name it had before, and always will.
Copying the file preserves its contents. Writing that image as a whole
card uses the same bytes but gives the game a separate save.

The console knows nothing about how a game was made. It reads a manifest, a
runtime profile, an executable, the save declarations and, when the game
brings one, a MUN Shape package. An engine never appears in that contract:
whatever a game needs from its engine is inside its content.

## Four names

| | What it is | Where it comes from |
| --- | --- | --- |
| **Title** | What the game says it is: `card.id` | The manifest. A claim: nothing proves it |
| **Edition** | The game's content itself, whatever holds it | A digest the console computes (below) |
| **Location** | Where this copy is: `console`, or a medium in the reader | Where the console found it |
| **Trust** | `official` when the console's catalogue lists the edition for that title and version; `local` otherwise | The console's catalogue, never the package |

They are independent. An official game can be in the console's storage or
on a removable medium; a local one too. The same edition can be in two
places, and two different editions can claim one title.

### The edition

The bytes of a medium do not name a game: a medium that carries saves
differs from the image it was written from. The edition is a SHA-256 over
what the game is and nothing else (`mun_card/edition.py`, format
`mun-edition/1`): the manifest's bytes, every entry under `content.root`
(its path, kind, whether it is executable, its size and its own SHA-256; a
symbolic link by its target, never followed), and the executable and the
cover the manifest names, wherever on the card they are: a manifest may
name either outside `content.root`, and they are the game all the same. The
save directory and anything else are not part of it. The entries are
taken in the order of their whole paths, as bytes, so the order in which a
reader meets them (a directory's own order on the host tool, a sorted
listing on the console) never shows; each path is written with its length,
so a name with spaces or line ends cannot pass for another entry.

So a package file, a medium written from it and that medium after months of
play have one edition, and the console recognises them as the same game.
`mun-card inspect --json` reports it as `edition`.

An edition identifies bytes. It does not say who made them: authenticity
needs signatures, which do not exist yet. The catalogue
(`/usr/lib/mun/catalogue.json`, `{"editions": {"<edition>": {"id": …,
"version": …}}}`) is part of the image; an image without one has no
official games, and every valid package still plays.

## What makes a game appear

A regular file named `NAME.mun` or `NAME.mundisk`, where `NAME` is 1 to 120
characters matching `[A-Za-z0-9][A-Za-z0-9 ._-]*` (ASCII letters, digits,
spaces, dots, dashes and underscores, beginning with a letter or a digit;
the ending in lowercase), directly inside a location:

- the console's own library directory (`/var/lib/mun/library` in the
  development images);
- the folder `MUN/` of a medium of packages in the reader. Two kinds of
  medium are read:
  - **an ordinary removable medium in exFAT**, as a computer formats a
    card: exFAT in the first partition of a partitioned medium, or on the
    whole medium. Copy the package into a folder named `MUN` with any
    computer and put the medium in. It is mounted read-only (nothing on it
    runs, is a device, or belongs to anyone but the console), is never
    written to, and can only ever be a medium of packages: without a
    folder `MUN` it is refused (`medium_without_games`), never read as a
    game. A volume left marked as in use by whatever wrote it last is read
    all the same, read-only, and the journal says so.
  - an ext4 medium with no manifest of its own and a directory named `MUN`.

  A medium with a manifest (ext4 on the whole medium) is a game, as before,
  whatever else it holds.

Links, directories and other names are ignored; at most 256 packages are
read per location and 1,024 in all, the console's own location first. The
journal says when a location or the library holds more. Each file is read once, as a card is: presented through
a read-only loop device, checked, mounted read-only inside the card
service, validated by the same validator, its edition taken, and let go.
The service reports invalid packages with a reason code. The experimental
grid shows only valid games. The service rereads a file when it changes
and drops it from the list when it disappears.

## Choosing a game

**Games** replaces **Card** when the library is enabled. The stage, the
interface the shell starts ([contributor map](contributor-map.md#experimental-interface)),
shows a grid of covers in Games; the interface before it
(`MUN_SHELL_DESIGN=orbital`) lists the available editions. Use **All**, **Console** or **microSD**
to choose where to look. When the same edition is in both places, **All**
prefers the console copy. **microSD** opens the copy on the medium.

Select a game to open its pre-screen. A game whose MUN Shape brings a world
has the screen: its world, the time and its title at the top and its row of
options at the foot. A game without one is laid out as Home lays out a game:
its title, where it is kept and its row on the left, its cover on the right.
The row is **Play**, the options the game declares
([the game's menu](game-cards.md#the-games-menu)) and, for a whole
card, **Eject safely**. **Play** starts the [game session](runtime.md).
When the session ends, you return to the pre-screen. Press **B** to return
to the same cover in the grid.

The console tells three things apart: what is in the reader, the game it
holds, and a session being played. One game is held at a time.

- A card in the reader does not close the library. Choosing a game of
  the library sets the card aside: the console finishes what it was doing
  with it, returns it to read-only and unmounts it, and only then opens the
  game. The card stays in the reader and is read again, as the same
  insertion, when the game is given back with **B**. Its save is not
  touched meanwhile.
- If the card cannot be let go safely (a save or a copy still in flight,
  or an unmount that fails), the choice is refused and the card stays as
  it was. A session is never ended for this: the launcher takes a choice
  only between sessions.
- A card released with **Eject safely** is safe to take out and stays so:
  it is not mounted again until it is put in again, whatever is chosen
  after.
- A medium of packages with one of its games chosen and nobody playing it
  can be ejected from that game's page: the game is given back first, then
  the medium is unmounted, and only then does the console say it is safe to
  take out. While the game is being played the request is refused.
- A medium put in while a game is held waits, as a second card does.
- A second game of the library is chosen after the first is given back.

Reading a package hashes every byte of its content, so its cost grows with
the game. Measured on the Q6A with the console on its SSD: about 0.3 s for
a package of 100 MiB of content and 2.6 s for one of 1 GiB, read cold. From a
microSD the read itself bounds it: the card read at 82 MiB/s, so a 1 GiB
game costs about 13 s each time it is read (a calculation from that speed,
not a measured read through the library).

The package is read again as it is opened, from the mount it will be
played from. If it is not the edition the player chose (the file was
replaced since the list showed it), nothing is opened: the console reads
the file again, so its row says what it is now, and asks. *Open it as it is
now* chooses that edition, with that edition's own saves; *Back to games*
leaves it. Either way the saves of the game the player had are not
touched: a save is only ever handed to, or written for, the edition that is
open.

### The game shown

Home stands on the game played last, and draws that game's own world
([MUN Shape](shape.md)) behind it without opening the game: it mounts
nothing that stays, holds no card and does not keep a microSD in use.

- A row of the library says in `shape` whether its package has a MUN Shape:
  null when it has none, or a record whose `state` is `available`,
  `preparing`, `ready`, `partial` or `unused`.
- The interface asks the launcher with `{"type": "world", "key": KEY}`, and
  the launcher passes it on, between sessions only. There is no answer: the
  row says what became of it.
- The card service mounts the file read-only for the copy alone, checks its
  MUN Shape and copies it into RAM as it does a card's, and lets the file
  go. The record then has the copy's `path`, `insertion` and size, as a
  card's has.
- One game is shown at a time. Its copy goes when another is asked for,
  when its package changes or leaves, when a game starts, and when the
  medium it is on is released, which waits until the file is closed.

A world that does not come leaves the game its cover. What Home draws was
checked, and says nothing of the edition: the package is read again, whole,
when it is opened.

## Saves

| The game is | Its saves live |
| --- | --- |
| a medium in the reader | on the medium, as [saves.md](saves.md) describes, and travel with it |
| a package chosen from the library | in the console's save store, `/var/lib/mun/saves/` |

A package is never written to: its file keeps its bytes and its edition, and
a medium of packages can be pulled at any time without a safe removal. The
save's envelope, its previous copy, its bounds and its single writer are
the same in both cases; a game cannot tell where its save is kept, and uses
the same save contract.

Where a package's saves are kept depends on its trust:

- `official/<title>/`: every official edition of a title shares its saves,
  so an update keeps the player's progress, under the save schema's own
  rules.
- `local/<title>/<edition>/`: a local package's saves are its edition's
  alone. Two different packages that declare the same title never read or
  replace each other's saves, and neither reaches an official title's.

A medium and a package of the same edition are the same game with two
separate saves: the medium's on the medium, the package's on the console.
The console does not merge or move them. Moving a save between a medium and
the console is not implemented.

## When a medium leaves

| What is pulled | When | What happens |
| --- | --- | --- |
| A medium of packages | no game of it chosen | its games leave the list |
| A medium of packages | one of its games chosen | that game is removed as a card pulled from a reader is: MUN Shape leaves, and a session in progress ends with `card_removed` ([runtime.md](runtime.md#session-results)) |
| A medium that is a game | any time | as before ([saves.md](saves.md#removal-and-failures)) |

A save in flight for a package is written to the console and is not
affected by its medium leaving; the last confirmed save stays intact.

A dialog about a problem with a save names the place: this console for a game
of the library, the card for a whole card. After a normal exit nothing is
said of the save: that is for the game to say
([what the player is told](saves.md#what-the-player-is-told)). With
nothing in the reader, the status line of a console with a library says how
many games it has, not that a slot is empty.

## Limits

- An earlier Q6A development build opened a game from a physical exFAT
  microSD and saved progress on the console. The experimental grid has
  been tested in QEMU. Its hardware checks are still pending.
- For exFAT the console checks the whole device or the first partition.
  It skips later partitions, FAT32 and NTFS. It ignores the companion
  files macOS creates (`._NAME`) and logs unsupported package names.
- A local package that is rebuilt is a new edition and starts without
  saves.
- No catalogue is shipped, so every package is `local`.
- The library does not yet support apps as a separate type, deleting
  a game or save, or moving saves.
- The host tool reads an image without mounting it, through debugfs: it
  reads every name byte for byte and gets the edition the console gets.
  When debugfs's answer is not whole (a line that is not an entry, a file
  shorter than listed), it refuses the image (`source_unreadable`) rather
  than compute an edition from part of it.
- *Reset console* does not know the library or the save store: it deletes
  neither, and still refuses while a medium is in the reader.

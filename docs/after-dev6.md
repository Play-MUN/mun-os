# What changed in v0.1.0-dev.6.1

**English** · [Español](es/after-dev6.md)

What is new since
[v0.1.0-dev.6](https://github.com/Play-MUN/mun-os/releases/tag/v0.1.0-dev.6),
and what it corrects. The download of v0.1.0-dev.6 and its tag stay as they
were published. While v0.1.0-dev.6.1 is not on the
[releases page](https://github.com/Play-MUN/mun-os/releases), only an image
built from this source has these changes
([building an image](../os/README.md)).

- [New](#new) and [corrected](#corrected).
- [Vulkan, in beta](#vulkan-in-beta): what it opens and what it does not yet.
- [Coming from v0.1.0-dev.6](#coming-from-v010-dev6): what carries over, and
  how to go back.
- [What was checked, and where](#what-was-checked-and-where).

| | v0.1.0-dev.6 | v0.1.0-dev.6.1 |
| --- | --- | --- |
| Games that draw to the framebuffer, or with SDL2 and OpenGL | Yes | Yes, the same two profiles |
| Games that draw with Vulkan 1.3 | No | [In beta](#vulkan-in-beta) |
| A game's executable | Up to 64 MiB | Up to 192 MiB |
| The memory a launch has for its files | 128 MiB | 256 MiB |
| A game is told the console's language | No | Yes |
| The library, saves, MUN Shape and its motion | Yes | Yes, in the same formats |

## New

- **The first start is told as a landing.** A console with nothing to drive it
  says "You've landed." and how to connect a controller, by cable or by
  Bluetooth; the virtual console has its keyboard, and begins at the next
  screen. Then come the language and whether to use an internet connection,
  with *No* in focus as before, and a last screen, the giant leap, that asks
  for nothing. If the console cannot keep the answer it says so, and it can
  still be played: when it cannot be sure that the internet is off, it asks
  again at its next start ([MUN Shell](../services/mun-shell/README.md#the-stage)).
- **Home is about the player's game.** It shows the last one played, where it
  is, when it was played last and for how long in all, with *Continue* when
  the console has a save of that copy on record and *Play* when it has none.
  Behind it, the game's own world, moving if it moves, or its cover
  ([MUN Shell](../services/mun-shell/README.md#the-stage)). While Home asks
  for a controller, that world holds still.
- **Universe** shows what it will have, a store, a catalog, a place to create
  and a community. None of it opens yet, and it says so.
- **Restart** is one step past *Power off* on the arc.
- **Notices** say what needs no answer, and go by themselves: how long a game
  was played, a microSD that is ready and how many games it brings, a
  connection that was lost, and a controller with 15 % of its battery or less.
  The last two are for [MUN Dev](mun-dev.md): the virtual console has no
  network and no Bluetooth.
- **A controller that went away is asked for without covering what was on the
  screen**, by its center button; before, that took the whole screen.
- **Vulkan 1.3, in beta**, with a profile of its own
  ([below](#vulkan-in-beta)).
- **A game of that profile can have a cache.** What its engine compiles in
  one session can be there in the next, if the console has room for it; a
  game must start without it too ([cache](runtime.md#cache)).
- **A game is told the console's language**, in `MUN_LANGUAGE`
  ([environment](runtime.md#environment)).
- **Coming back from a game** asks for nothing. A notice says how long it was
  played, from a minute on; a problem with the game or its save is told in a
  dialog, and that a game saved is for the game to say
  ([saves](saves.md#what-the-player-is-told)). *Play* no longer has a sound
  of its own either: what is heard next is the game.
- **Larger games.** A game's executable may have up to 192 MiB; it was 64
  ([bounds](runtime.md#bounds-and-their-reasons)).

## Corrected

| In v0.1.0-dev.6 | In v0.1.0-dev.6.1 |
| --- | --- |
| On a Mac, the virtual console's intro often plays without its sound | It keeps its sound ([MUN Shell](../services/mun-shell/README.md)) |
| A game that hangs in a virtual console cannot be left from the keyboard | Home, held for two seconds, leaves it ([the system button](runtime.md#on-a-virtual-console)) |
| A game closed with the system button is not Home's last game | It is, and a cancelled launch does not take its place ([runtime](runtime.md#the-system-button)) |
| The system button can go unheard when it is pressed right after Play | It is heard from the moment the launch is accepted ([the system button](runtime.md#the-system-button)) |
| How a game the launcher ended went down is not recorded | The launch record has the stage `stopped`; it also says what held a game of the library (`storage`) ([launch record](runtime.md#launch-record)) |
| Home says a game is not available when its storage is out | It says that the game is on a microSD that is not inserted |
| With the console on, Home goes on asking for the last game's card after it is put in | It offers the game |
| A medium the console cannot read, such as one not formatted, can use up the card service's memory | It is refused at once, as not being ext4 |
| On a light world the time, the game's name and MUN's mark can hardly be read | They stand on the game's own plate colour, and the row's words keep their contrast with every palette ([MUN Shape](shape.md#contrast)) |
| *Eject safely* is not on the page of a game whose package is on a microSD | It is; the console lets the game go first, then the microSD ([library](library.md)) |
| A game's first save with the console full fails without saying that the space is the reason, and the interface never says it | Both say that there is no space left, and where ([saves](saves.md)) |
| The front display's upkeep sweep can be spent on the moment a long game ends, and is not seen until the next | One cut short is still due and crosses later ([mun-displayd](../services/mun-displayd/README.md)) |
| The intro can miss a few frames while the console's services start | It keeps more of them drawn ahead ([MUN Shell](../services/mun-shell/README.md)) |
| *Reset settings?* opens on Reset | It opens on Cancel |
| `./mun get` ends with a command that opens the earlier preview | The command opens the one it installed |
| Some messages name the launcher, or say what no longer happens | They say what happens, in the player's words |
| On MUN Dev, a game that is running does not find a controller that goes away and comes back | It finds it, and is driven with it again ([runtime](runtime.md#what-the-game-gets)) |
| On MUN Dev, a world made of many planes, such as Reef's, is drawn whole, plane over plane, the empty parts included | Only what shows of each plane is drawn ([MUN Shell](../services/mun-shell/README.md)) |

## Vulkan, in beta

A game of the new profile `linux-arm64-wayland-v0` draws with Vulkan 1.3 in a
window. On MUN Dev it uses the board's GPU. In the virtual console it is drawn
on the processor, which is enough to try it and not to judge its speed.

- **It runs, and it is not settled.** Its name, its libraries and its limits
  may change before it is final, and a package made for it today may have to
  be made again ([runtime](runtime.md#runtime-profiles)).
- **It is there to be tried.** `mun-card create --variant game-wayland` makes
  a package of it with this release's tools. The other two profiles stay as
  they were.
- **v0.1.0-dev.6 does not take it.** Its tools say that the profile is not
  supported and its console does not list the game; the package stays as it
  is.

## Coming from v0.1.0-dev.6

The steps are in [getting started](getting-started.md#coming-from-an-earlier-preview).
What to expect of them:

- **Your cards and the saves on them carry over.** Installing never replaces
  a card you have, and a package made for v0.1.0-dev.6 plays as it is.
- **The new image starts in a console of its own**, from the first start: its
  language, its settings, and nothing saved in it. What the earlier console
  keeps in itself stays there: its settings, and the saves of the games of its
  library, those on a microSD included
  ([where saves live](library.md#saves)). Nothing moves them to the new one.
- **When you put in a whole card with a save**, Home may say *Play* until
  you save again. The game can still read the save on the card. A library
  package uses the saves of the console you open it on.
- **To go back**, eject the cards and shut down both virtual consoles.
  - **If you used Git**, return to the same clone and run `git checkout v0.1.0-dev.6`
    (or `git checkout v0.1.0-dev.5` for that release). Both versions use the
    same card files.
  - **Source archive.** Return to the old folder. If you want to take a
    newer save on a whole card back with you, copy that card's `.img` file
    from the new folder into the old folder's `.local/gamecards/` under an
    unused name, for example `collect-bis.img`. Keep the original.
  - In the old version use `./mun play --guest NAME` with the guest name
    you wrote down. Plain `./mun play` selects `play`. To insert the copy
    in the example, add `--card collect-bis`. A game of the Vulkan profile
    or one with an executable over 64 MiB needs v0.1.0-dev.6.1.
- **On MUN Dev there is no update in place.** An image is written over
  everything on its storage, the games and saves kept on the console included
  ([MUN Dev](mun-dev.md#build-and-install)).

## What was checked, and where

- **The changes above** were checked by the automated tests, and most of them
  in a virtual console on an Apple silicon Mac.
- **Upgrading from v0.1.0-dev.5 and from v0.1.0-dev.6, and going back**, was
  rehearsed on that Mac with an image built from this work: MUN Collect and
  its Reef kept their progress both ways.
- **On MUN Dev** we ran four builds on the way to this release, none of them
  the release itself. [Their results](mun-dev.md#builds-on-the-way-to-v010-dev61)
  say what each one showed, and what no board has shown yet.
- **Pending: the release's own files.** Nothing on this page counts as checked
  with them, nor on Windows, Linux or macOS 15, until the Hosts workflow has
  run on them; the release's notes give its result
  ([compatibility](compatibility.md)).

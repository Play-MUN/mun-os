# What changed in v0.1.0-dev.6.1

What is new since
[v0.1.0-dev.6](https://github.com/Play-MUN/mun-os/releases/tag/v0.1.0-dev.6),
and what it corrects. The download of v0.1.0-dev.6 and its tag stay as they
were published. While v0.1.0-dev.6.1 is not on the
[releases page](https://github.com/Play-MUN/mun-os/releases), only an image
built from this source has these changes
([building an image](../os/README.md)).

## New

- **Home is about the player's game.** It shows the last one played, where it
  is, when it was played last and for how long in all, with *Continue* when
  the console has a save of that copy on record and *Play* when it has none.
  A save made before the upgrade is not on that record: Home says *Play*
  until the next one, and the game finds its progress all the same. Behind
  it, the game's own world, moving if it moves, or its cover
  ([MUN Shell](../services/mun-shell/README.md#the-stage)). While Home asks
  for a controller, that world holds still.
- **Universe** shows what it will have, a store, a catalog, a place to create
  and a community. None of it opens yet, and it says so.
- **Restart** is one step past *Power off* on the arc.
- **Vulkan 1.3, in beta.** A game of the new profile
  `linux-arm64-wayland-v0` draws with Vulkan in a window: on MUN Dev, with the
  board's GPU; in the virtual console, on the processor, which is enough to
  try it and not to judge its speed ([runtime](runtime.md#runtime-profiles)).
- **A game of that profile can have a cache.** What its engine compiles in
  one session can be there in the next, if the console has room for it; a
  game must start without it too ([cache](runtime.md#cache)).
- **A game is told the console's language**, in `MUN_LANGUAGE`
  ([environment](runtime.md#environment)).
- **Coming back from a game** asks for nothing. A notice says how long it was
  played, from a minute on; a problem with the game or its save is told in a
  dialog, and that a game saved is for the game to say
  ([saves](saves.md#what-the-player-is-told)).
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

They were checked by the automated tests and most of them in a virtual
console on an Apple silicon Mac. On Windows and Linux they are pending until
the Hosts workflow has run on the release ([compatibility](compatibility.md)).

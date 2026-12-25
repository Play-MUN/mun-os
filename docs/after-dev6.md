# Corrections after v0.1.0-dev.6

The download of [v0.1.0-dev.6](https://github.com/Play-MUN/mun-os/releases/tag/v0.1.0-dev.6)
and its tag are as they were published. The corrections below came later:
they are in this repository's source, **not in that download**, and no
published image has them yet. An image built from this source does
([building an image](../os/README.md)).

| In v0.1.0-dev.6 | Corrected since |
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

Features still in development are not listed here.

They were checked by the automated tests and most of them, though not the
last ones, in a virtual console on an Apple silicon Mac. They have not been
tried on Windows or in a final image.

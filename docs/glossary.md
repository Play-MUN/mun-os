# Glossary

**English** · [Español](es/glossary.md)

Terms used across the MUN™ documentation and code.

| Term | Meaning |
| --- | --- |
| BOP | Buy. Own. Play. A legitimate copy of a game is enough to own and play it offline; accounts are optional |
| MUN | The console and the project |
| MUN Dev | MUN OS's experimental development profile for the Radxa Dragon Q6A, the board MUN is built on ([MUN Dev](mun-dev.md)). Not the assembled console |
| MUN OS | The console's operating system. So far only development images exist: one for QEMU, and one you build for MUN Dev |
| MUN Shell | The console's interface, `mun-shell` |
| Card | A medium holding a game image written whole: the game, its presentation and its saves ([game-cards.md](game-cards.md)). In the laboratory, a raw ext4 image hot-plugged into a QEMU guest |
| Game package | Experimental, from v0.1.0-dev.6 on: the file a studio distributes, `NAME.mun`, the game image the library reads on the console or in `MUN/` on a microSD; `NAME.mundisk` is still read ([library.md](library.md)) |
| Universe | In Home's arc, the section for what surrounds MUN beyond the console's own games, under construction: Store, Catalog, Create and Community; nothing in it can be opened yet. In v0.1.0-dev.5 and earlier, Home's entry for what the console had at hand: the game on the card in the slot |
| Games | In Home's arc, the section that lists the game on the card in the slot and the games of the library |
| Library | Experimental, from v0.1.0-dev.6 on: games kept as files, on the console or in `MUN/` on a microSD, each identified by its title and edition ([library.md](library.md)). Their saves live on the console, unlike a whole card's |
| Manifest | The card's descriptor at its root, `mun.toml` (or `neptune.toml` on an earlier card), validated as untrusted input |
| Naming generation | Earlier cards carry `neptune.toml` and save as `neptune-save/1`; current ones `mun.toml` and `mun-save/1`. The console reads both and writes each card's own ([game-cards.md](game-cards.md#naming-generations)) |
| Insertion | One insertion of a card, identified by a random token the card service mints; a session is bound to it |
| Active card | The one card the console uses at a time, the first inserted; a second one waits |
| Safe removal | Releasing a card before it is pulled: no session uses it, writes are finished, it is unmounted strictly (Eject safely in the shell) |
| Session | One run of a game from a card, supervised by the launcher, with one result |
| Runtime profile | What a game may use and must provide: `linux-arm64-v0` (framebuffer), `linux-arm64-gl-v0` (DRM, OpenGL, audio) or, in beta, `linux-arm64-wayland-v0` (Vulkan in a Wayland window, audio) ([runtime.md](runtime.md)) |
| Compositor | What puts the window of a `linux-arm64-wayland-v0` game on the display; one for each session ([runtime.md](runtime.md#compositor)) |
| Save envelope | The JSON file the console writes on the card around a game's save ([saves.md](saves.md)) |
| Directory save | A save the console makes of files the game writes itself, declared as units in the manifest |
| Save unit / save point | A unit is a file the card declares complete by itself, with a completeness check; a save point is an instant the console can verify (game frozen, no unit open for writing, every unit complete), the only moment it copies units to the card |
| Laboratory | The QEMU development, test and fault-injection environment under `vm/`; not a product platform |
| Builder | A disposable QEMU VM that builds one MUN OS image and is deleted afterwards |
| Image guest | A QEMU guest booted from a development build, with no network interface |
| BUILD-INFO | The machine-readable record of a build: sources, packages, toolchain, configuration and hashes ([os/README.md](../os/README.md)) |

# Documentation

**English** · [Español](es/README.md)

## Start here

- [README](../README.md): what MUN™ OS is, what works today.
- [Getting started](getting-started.md): download the tools and an image,
  start the console, play, save and continue.
- [Compatibility](compatibility.md): where playing, making cards and
  building images work, and how that was checked.
- [What changed in v0.1.0-dev.6.1](after-dev6.md): what is new since
  v0.1.0-dev.6, what it corrects and what to expect when upgrading.

## Guides

- [Create a card](guides/create-game-card.md): MUN Collect on a card of
  your own, from the executable to a save restored after a restart.
- [Bring a game to MUN](guides/port-a-game.md): runtime profiles, libraries,
  data and saves, recipes; why packaging a game is not porting it.
- [Dress the console in your game](guides/shape-your-game.md): a MUN Shape
  package from a sample to a card, checked, previewed in the console,
  played and ejected.
- [See MUN Shape in action](guides/see-shape-in-action.md): what a card
  with MUN Shape holds, whatever the game, and a console taking its
  identity from insertion to power-off.

## Contracts

- [Card format](game-cards.md): image, manifest, naming generations,
  conversion.
- [Saves](saves.md): storage on the card, single-object and directory saves,
  removal and failures.
- [The library](library.md) (experimental): games kept as files, title,
  edition, location and trust, and where their saves live.
- [Running a game](runtime.md): launch, sandbox, runtime profiles,
  environment, display, content during play, session results.
- [The front display](front-display.md) (experimental): 3MB1, and how a game
  puts its pictures on it during its session.
- [MUN Shape](shape.md): the package with which a card dresses the console
  in its game's identity; its format, limits, contrast rules and checker.
- [MUN Shape motion](shape-motion.md): an experimental draft; a scene that
  moves behind the menus and answers them, declared as data.

## Building and reference

- [Image build](../os/README.md): how a MUN OS image is composed, what a
  build records, game recipes, reproducibility.
- [Laboratory](../vm/README.md): builds and virtual consoles, cards,
  input, logs.
- [MUN Dev](mun-dev.md): the experimental profile for our development
  board, what it does differently and what has been checked on it.
- [Architecture](architecture.md): components, boundaries, what the hardware
  integration will own, what is not implemented.
- [Where to change what](contributor-map.md): a short map for a first
  change, and how to check it.
- [Languages and native boundaries](development/languages.md).
- [Settings, limits and where each one lives](development/settings.md).
- [Glossary](glossary.md).

## The project

- [Contributing](../CONTRIBUTING.md), [security](../SECURITY.md),
  [releasing](releasing.md).
- [Licensing](licensing.md): MUN OS's licence, third-party components,
  images and their source, the MUN and Play MUN names and logos.

Components document their own protocols, units and privileges:
[MUN Shell](../services/mun-shell/README.md),
[card service](../services/mun-cardd/README.md),
[launcher](../services/mun-launchd/README.md),
[console reset](../services/mun-reset/README.md),
[network](../services/mun-network/README.md),
[Bluetooth controllers](../services/mun-bluetooth/README.md),
[`mun-card`](../tools/mun-card/README.md),
[examples](../examples/README.md) and [tests](../tests/README.md).

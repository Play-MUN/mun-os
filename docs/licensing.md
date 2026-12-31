# Licensing

## MUN OS's own work

MUN™ OS's own work is Copyright 2026 Iván Moreno Mendoza, who develops MUN as
Play MUN, and is licensed under the [Apache License 2.0](../LICENSE): the
services, the card tools, the image build configuration, the laboratory, the
example games, the MUN Shape samples and the reef's studio, the tests and
the documentation; not the MUN and Play MUN logos, MUN's start-up, the
interface sounds nor the front display's scenes (below). The
licence lets anyone use, modify and redistribute it
under its conditions; it does not transfer its ownership. Whoever
redistributes it keeps its attribution notices, those in [NOTICE](../NOTICE)
among them, in one of the places section 4 of the licence allows. Every
image carries the licence, NOTICE and the terms of the names and logos in
`/usr/share/doc/mun-os/`, and every download beside the image.

Contributions stay their authors'. Whoever submits a contribution licenses it
under the same terms (section 5) and certifies with a sign-off that they may
([contributing](../CONTRIBUTING.md#rights-and-sign-off)).

## Third-party material

Each keeps its own copyright and terms:

- **Typefaces.** MUN Shell compiles in Archivo (Copyright 2020 The Archivo
  Project Authors), Michroma (Copyright 2011 The Michroma Project
  Authors) and Outfit (Copyright 2021 The Outfit Project Authors), all
  under the SIL Open Font License 1.1. The font files and
  their licence texts are in `services/mun-shell/fonts/`; the image carries
  the texts in `/usr/share/doc/mun-shell/`, and every download beside it.
- **The image's packages.** An image is composed of Debian packages, each
  under its own licence, stated in `/usr/share/doc/<package>/copyright` in
  the image; each build's `BUILD-INFO.json` lists them with their exact
  versions. Among them are the Linux kernel, the Qt libraries MUN Shell runs
  on, Mesa, SDL and the fallback typeface Inter (`fonts-inter`, SIL Open
  Font License 1.1).
- **The reef's studio.** `examples/shape/reef-studio/sea.js` seeds its
  randomness with mulberry32, by Tommy Ettinger, who dedicated it to the
  public domain. Baking the reef installs three.js (MIT) with npm into the
  studio's folder: it is not part of this repository, an image, a download
  or an export of the reef.
- **Games.** No third-party game and no game data is part of this
  repository, an image or a download. A game someone compiles from a recipe
  kept outside the repository keeps its own licence, which that build's
  `BUILD-INFO.json` records.

## Images and their corresponding source

Several of the image's packages are under licences (the GNU GPL and LGPL
among them) that oblige whoever distributes the binaries to make their
corresponding source available as well. The source of MUN OS's own
components is this repository at the commit each image names in its
`BUILD-INFO.json`. For the Debian packages, every published image comes with
their source: `./mun dev sources --build NAME` resolves each package of the
image, its initrd and its kernel, at its exact version, to its Debian source
package, adds the sources Debian records a package was built using (the
signed kernel's source holds only signatures; the kernel's own is `linux`),
and fetches those sources, checked against their digests, from
[snapshot.debian.org](https://snapshot.debian.org) into one directory with a
`SOURCES.json` index. That directory is published beside the release as one
archive with its SHA-256, never in Git
([releasing](releasing.md#4-the-corresponding-source)).

An image also carries software compiled from its author's own release and not
from Debian: Weston (MIT), in every image, and, in the Radxa Dragon Q6A's,
Mesa's Vulkan driver (MIT and others). Their terms are in the image
(`/usr/share/doc/mun-compositor/`, `/usr/share/doc/mun-turnip/`);
`BUILD-INFO.json` names each archive, with its SHA-256 (`pinned_sources`), and
`./mun dev sources` puts them with the rest, in `archives/`.

The cards of a release carry MUN Collect, and that program is linked
statically with the GNU C Library (LGPL-2.1-or-later), of the same Debian
version as the image's own `libc6`, so its source is in that same archive.
MUN Collect's own source is in this repository (`examples/mun-collect`,
Apache-2.0), which is what lets anyone build it again against another
version of the library. Debian's own
guidance on distributing derived images:
[Debian for vendors](https://www.debian.org/CD/vendors/legal).

## The MUN and Play MUN names and logos

The Apache License grants no rights to the MUN and Play MUN names or to the
MUN and Play MUN logos (section 6); they are Iván Moreno Mendoza's, and MUN™
is his trademark. The logos' drawings, the paths in
`services/mun-shell/qml/Logo.js`, are not covered by the licence. Their
terms are in [NAME-AND-LOGO.txt](../NAME-AND-LOGO.txt), which goes with
every image and every download: official images may be redistributed
unchanged, the logos go with MUN OS and its modified versions where their
interface shows them, and a fork distributed to others takes its own name
and logo; saying truthfully that a work is based on MUN OS is fine.

## MUN's start-up, sounds and front display scenes

These are not covered by the licence either. They are Copyright 2026 Iván
Moreno Mendoza, all rights reserved, except as
[NAME-AND-LOGO.txt](../NAME-AND-LOGO.txt) allows:

- MUN's start-up, the short intro MUN Shell plays as the console turns on:
  its source (`services/mun-shell/src/shortintro.*`, `shortintromark.h`,
  the logo it draws, and `shortintroitem.*`) and its sound,
  `services/mun-shell/startup.wav`, which an image carries as
  `/usr/share/mun-shell/startup.wav`;
- the interface sounds MUN Shell plays, `services/mun-shell/sounds/`;
- the scenes the console shows on its own on the front display,
  `services/mun-displayd/scenes/`, which an image carries in
  `/usr/share/mun/display/scenes/`.

They go with MUN OS and its modified versions, unmodified, where their
interface shows or plays them, so that whoever runs MUN OS sees and hears
its start-up and sees the front display's scenes; never on their own nor
in another product. A fork distributed to others as its own product
replaces them. Earlier releases distributed the interface sounds under the
Apache License 2.0; those copies keep that licence.

# The images in these pages

Every image here is a screenshot of MUN OS running, taken from the
console's own display, not a drawing or a mock-up. None of them is of MUN
Dev, the development profile, or of the console's hardware, and none shows a
game's cover: MUN OS brings no games, and the game in them, MUN Collect, is
its own small test game.

## Taken for MUN OS v0.1.0-dev.6

| Images | What they show |
| --- | --- |
| `welcome.jpg` | The first start: the welcome, choosing the language (in both languages, so one image) |
| `internet.en.jpg`, `internet.es.jpg` | The first start: whether to use an internet connection, *No* in focus |
| `home.en.jpg`, `home.es.jpg` | Home, with the arc at the foot |
| `settings.en.jpg`, `settings.es.jpg` | Settings, on *Display* |
| `settings-appearance.en.jpg`, `settings-appearance.es.jpg` | Settings, on *Appearance* |
| `opening.en.jpg`, `opening.es.jpg` | MUN Collect's pre-screen dressed in the `sea` sample (MUN Shape v1), *Play* in focus |

How they were taken:

- **System:** MUN OS 0.1.0-dev, the `qemu-dev` profile
  (`environment = "qemu-arm64"`, `release = false`), build
  `20261215T155725Z-740a43fa7165`, made from the work of v0.1.0-dev.6 before
  it was merged (its commit is not in the published history). The image's
  SHA-256 is
  `6a9e9bf6ef1e108b065ee039d1230046d0ea1281d97e0240acafb0e5ed44189b`.
- **Where:** the virtual console, a QEMU 11.1.1 guest on a Mac with Apple
  Silicon (hardware virtualization), a new guest of that build. MUN Collect,
  dressed in the `sea` sample, was inserted as a card with the tools of the
  same work (`./mun dev shape examples/shape/sea`).
- **Drawn by:** Qt Quick's software renderer, as the virtual console draws,
  at 1920×1080.
- **Language:** English, chosen at the welcome, in the `.en` images;
  Spanish in the `.es` ones, set in the shell's settings file and the shell
  started again (the welcome taken again for `internet.es.jpg`).
- **Taken with:** the guest's display dumped by QEMU (`./mun dev vm GUEST
  screenshot`) on 2026-12-15, every screen reached from the keyboard as a
  player would. Scaled to 1600×900 and saved as JPEG without metadata;
  nothing was drawn over them or retouched.

The time in the top bar is the guest's clock, minutes apart between the two
languages; the moving sea is not at the same instant in both.

Reef's pictures, and a recording, come later, with its scene's next version.

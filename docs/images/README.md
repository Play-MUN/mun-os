# The images in these pages

Every image here is a screenshot of MUN OS running, taken from the
console's own display, not a drawing or a mock-up. None of them is of MUN
Dev, the development profile, or of the console's hardware, and none shows a
game's cover: MUN OS brings no games, only its own examples.

## Taken for MUN OS v0.1.0-dev.6.1

| Images | What they show |
| --- | --- |
| `welcome.jpg` | The first start: the welcome, choosing the language (in both languages, so one image) |
| `internet.en.jpg`, `internet.es.jpg` | The first start: whether to use an internet connection, *No* in focus |
| `home.en.jpg`, `home.es.jpg` | Home, with Reef, the last game played, and its moving world behind; the arc at the foot |
| `universe.en.jpg`, `universe.es.jpg` | Universe, under construction: its four covers, the store's in focus |
| `settings.en.jpg`, `settings.es.jpg` | Settings, on *Display* |
| `settings-appearance.en.jpg`, `settings-appearance.es.jpg` | Settings, on *Appearance* |
| `opening.en.jpg`, `opening.es.jpg` | The pre-screen of Reef, the example of MUN Shape's motion, *Play* in focus and its portal open |

How they were taken:

- **System:** MUN OS 0.1.0-dev, the `qemu-dev` profile
  (`environment = "qemu-arm64"`, `release = false`), build
  `20261227T143922Z-2bbd9b5758e9`, made from the work of
  v0.1.0-dev.6.1 before it was merged (its commit is not in the published
  history). The image's SHA-256 is
  `ca097dd3413eba5979cfd16f9f375f00f98cc1c290ff49baa7348da0626aeb8b`.
- **Where:** the virtual console, a QEMU 11.1.1 guest on a Mac with Apple
  Silicon (hardware virtualization), a new guest of that build for each
  language.
- **The game in them:** Reef, a package in the console's own library, made
  from the example's own files (`./mun card create`,
  `--shape examples/shape/reef`, titled Reef; the game is MUN Collect).
- **Drawn by:** Qt Quick's software renderer, as the virtual console draws,
  at 1920×1080.
- **Language:** English or Spanish, chosen at the welcome.
- **Taken with:** the guest's display dumped by QEMU on 2026-12-27, every
  screen reached from the keyboard as a player would. Scaled to 1600×900 and
  saved as JPEG without metadata; nothing was drawn over them or retouched.

The time in the top bar is the guest's clock, minutes apart between the two
languages.

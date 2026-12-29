# mun-compositor

What puts a game's window on the display, for the length of one session: the
kiosk shell of [Weston](https://gitlab.freedesktop.org/wayland/weston)
14.0.2 and a module of MUN OS's own, in C. The contract a game meets is in
[runtime](../../docs/runtime.md#compositor); only games of the profile
`linux-arm64-wayland-v0` have one.

The launcher ([mun-launchd](../mun-launchd/README.md)) starts
`mun-compositor@SESSION.service` once the shell has stopped and stops it after
the game. Nothing enables it, and it never restarts.

## Files

| File | Responsibility |
| --- | --- |
| `src/mun-session.c` | The Weston module: which frame was the first with a picture of the game's, and that its loading picture is up. Its opening comment says how it tells |
| `src/clock.c` | The display's times on the console's monotonic clock, with how far off they may be |
| `src/report.c`, `src/report.h` | What it tells the launcher: two small files, each written whole |
| `weston.ini` | The kiosk's settings: plain black until the game draws, no dimming, every key for the game |
| `deploy/build.sh` | Compiles the parts of Weston the console needs, then the module, and runs the module's tests against them |
| `deploy/stage.sh` | Installs what a session loads, and only that, under an image's root |
| `deploy/mun-compositor@.service`, `deploy/sysusers.conf` | The unit, with its confinement, and its user |
| `deploy/packages`, `deploy/build-packages` | What it needs to run and to be compiled |
| `tests/` | The two files' format and the clock's arithmetic, and the module in a real Weston without a display, against what the compositor tells the game itself |

## The reports

`ready` and `first_image`, in `/run/mun-compositor/SESSION/`, each once:

```json
{"format": 1, "session": "s0123456789", "clock": "monotonic",
 "presented_ns": 93400000000, "error_ns": 0, "published_ns": 93400210000,
 "width": 1920, "height": 1080}
```

`presented_ns` is when the display showed that frame, by its own clock, on
`CLOCK_MONOTONIC`; `error_ns` is how far off it may be, 0 when the display
counts on that clock already; both are `null`, and never left out, when it
cannot be told. `published_ns` is when the module began to write the file, on
the same clock: the file has its name a moment after it. It comes one
refresh later than the picture: a frame is known to have been shown when the
next one is prepared. The launcher reads them with a bound and checks them
([`session_compositor.py`](../mun-launchd/session_compositor.py)).

## Weston

Built from its upstream release, pinned by its SHA-256
([`pinned-sources.json`](../../os/mkosi/pinned-sources.json)), with the DRM
backend, the kiosk shell and the OpenGL and pixman renderers. No X11, remote
displays, screen capture, desktop shell or demo clients. It lives in its own
prefix, `/usr/lib/mun/weston`, with its licence in
`/usr/share/doc/mun-compositor/weston-COPYING`.

The module is written against Weston 14's repaint loop, which is not a stable
interface: it refuses to compile against another major version, and
`src/mun-session.c` says what to read again before moving it.

The board's GPU composes the picture. A virtual machine has none: the
`qemu-dev` image says so in a drop-in (`MUN_COMPOSITOR_RENDERER=pixman`), and
there it is done on the processor. Without that drop-in a compositor that
cannot use the GPU does not start.

## Confinement

It runs as `mun-compositor`, a user of its own with no capability, and may
open the display's card and the input devices, nothing else. The game's group
reaches its socket and cannot write in its directory. What a game sends it is
untrusted: it is compiled with the stack protector, fortified calls, BTI and
PAC and immediate binding, and `build.sh` fails when one of them did not reach
a file. It is held to 512 MiB and 64 tasks.

## Try it

`deploy/build.sh` installs into `/usr/lib/mun/weston` of the machine that runs
it, as root, so it is for a disposable one: a container of Debian 13 arm64
with the packages of `deploy/build-packages` and `deploy/packages`.

```sh
sh deploy/build.sh "$PWD" weston_14.0.2.orig.tar.xz /tmp/mun-compositor
```

An image build does the same ([os](../../os/README.md)).

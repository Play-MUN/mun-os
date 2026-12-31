# Tests

`make test` runs the host-side regressions with Python's standard library;
`make check` runs them after the documentation check
(`scripts/check_foundation.py`: local links and anchors, and the translations
listed in `docs/translations.json`) and the Python syntax check, and adds MUN
Collect's C save tests (`examples/mun-collect/tests`) when a C compiler is
present. No network, QEMU installation, root or VM boot is needed: the tests
use temporary directories and fake process, protocol and device boundaries.

## One component at a time

While working on one component, run its modules alone.
[`components.json`](components.json) says which module checks what, and
`test_components.py` fails when a module is in no component or in two, so
the four together are `make test`:

| Target | Modules | Checks | About |
| --- | --- | --- | --- |
| `make check-card` | 14 | the card tool: manifests, images, editions, MUN Shape packages | 105 s |
| `make check-services` | 47 | the card service, the launcher, saves, the lines between services and the shell, network, Bluetooth, reset, time, the front display | 170 s |
| `make check-shell` | 4, and the shell's host tests in C++ and JavaScript | what the shell's checks rest on, its display rules and its interface logic | 3 s, its C++ tests once built |
| `make check-host` | 25, and the documentation check | the image composition, `./mun dev`, the laboratory tool, staging, this repository's own rules | 55 s |

The times are of one ARM64 laptop in December 2026, for comparison with
each other; the whole `make check` took 6 min there. These are the quick
loop, not the gate. A change is held to `make check`, which runs every
module. The shell's behaviour on its compiled binary
(`make shell-check`, or one group with `behaviour.py --only`) is run whole
by every image build.

## What each file covers

| File | Covers |
| --- | --- |
| `test_card.py` | Manifest validation, both naming generations, image creation and variants, offline inspection, conversion |
| `test_shape.py` | MUN Shape packages (and the shell's agreement with the checker: its contrast rule, read palette, materials and sound bounds; MUN's surfaces never reading the card's identity; the fixtures, measure, stand-ins and wiring of the shell's behaviour regressions, and the release's judged run of their durations): the strict JSON profile, schema, file headers, budgets, contrast proofs and transition plans, the cover palette, the template, every defective package, the two samples, a card image read like its folder |
| `test_shape_motion.py` | MUN Shape motion (`mun-shape/1.1`, draft): defaults, a 1.0 document keeping the blocks unknown, the look, sheets and frames, references, events, limits, the motion's own budget, states of actors, emitters and lights, the estimate; any defect drops the motion and keeps the v1 look |
| `test_shape_export.py` | Exporting a MUN Shape package with its sources at one commit: only what Git tracks, every file with its SHA-256, the same identity for the same commit whatever the checkout knows of remotes, refused while something is not committed or a new file is not tracked, a verification that takes nothing but a whole export (its structure, its files, its package, the identity pinned), and a hook's repository never touched |
| `test_cardd.py` | The card service: eligibility, states, framing, staging, single-object saves and their failures, safe release |
| `test_cardd_shape.py` | The card service's MUN Shape export: after `valid`, whole or nothing, links and FIFOs, Play and saves during a copy, safe release within a chunk or pending past a stuck read, a release meeting a save and a copy in either order, removal, replacement and late completions, a retry beside a deferred cleanup, failures on the way to publication, start/stop cleanup |
| `test_cardd_world.py` | The card service's copy of a library game's world for Home: on request, one at a time, given back before a game starts and before its medium leaves |
| `test_directory_saves.py` | Directory saves: checks, capture rule, carried units, restore, adoption, failure cases |
| `test_save_gate.py` | Delayed replies across sessions and cleanup after a socket registration failure |
| `test_launchd.py` | The launcher: launch flow, identity, runtime profiles, environment, results, cleanup, recovery |
| `test_launch_cleanup.py` | The cleanup helper and unit |
| `test_launch_record.py` | The durable record of launch stages: order, syncing, bounds, sessions cut short, launches refused before they start |
| `test_play_time.py` | How long each game has been played: what counts, when it is written, a loss of power, a damaged or unwritable file |
| `test_system_button.py` | The system button during a game: the hold, devices that come and go, what it ends in each state of a launch |
| `test_game_cache.py` | A game's cache between sessions: its key, the OS build that drops it, its bounds, links left by a game |
| `test_first_image.py` | A game's first picture: when the launcher can tell it, the stage it records, the end of a session that shows none |
| `test_session_compositor.py` | A session's compositor as the launcher sees it: its two reports, read bounded and checked, its opening, its loss, its certain end |
| `test_wayland_sessions.py` | Whole sessions of `linux-arm64-wayland-v0` with a compositor, a game and a shell that stand in for the real ones: the order of the steps, cancelling at each, what ends first, the return to the shell |
| `test_game_end.py` | Why a session ended, from what systemd and the kernel say, and what is kept of a GPU's fault |
| `test_game_stop.py` | A game that has to stop: the request that systemd refuses or does not answer, made again until the game is over, and the one close of its session |
| `test_source_archives.py` | The upstream archives an image compiles: their declarations, their download, their record |
| `test_preflight.py` | What refuses a launch before the dashboard stops: no display plugged in, a thermal zone at its limit; the limits read from the kernel's trip points |
| `test_deploy.py` | The services' staging scripts, run into temporary roots |
| `test_reset.py` | The console reset: its plan against its README, a reset run twice and cut short after each step, links not followed, a card's files untouched, the mark written whole, the refusals |
| `test_os.py` | The image composition, pinned inputs, a profile's image format and pinned packages, BUILD-INFO and the `./mun` entry point |
| `test_mundev.py` | Builds, profiles, the builder and image guests of `./mun dev`, which take only a qcow2 build |
| `test_vm.py` | The laboratory tool: QMP and qemu-ga framing, card attach/detach, the attach registry, lifecycle locks, release reconciliation, audio, downloads |
| `test_foundation.py` | The documentation check: GitHub's anchors (repeated and accented headings), links, the translation map and its pairs, links from a translation, an original changed after its review |

A few tests need Linux (inotify, file leases, `/proc`) or Python 3.11's
`tomllib` and are skipped where those are missing. The shell's own C++ and
QML need Qt, which the host checks do not have: its behaviour regressions
([services/mun-shell/tests/behaviour.py](../services/mun-shell/tests/behaviour.py))
run on the compiled binary in the image build, and `test_shape.py` checks
what they rest on. Behaviour that only a running guest shows (display, input, a real card
mount, a real game) is checked with the laboratory ([vm/README.md](../vm/README.md)).
A virtual interruption does not establish what a physical medium does on
power loss.

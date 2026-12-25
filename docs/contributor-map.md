# Where to change what

**English** · [Español](es/contributor-map.md)

A short map for a first change: where each part of MUN OS lives, and how to
check it. [CONTRIBUTING](../CONTRIBUTING.md) says how changes are proposed;
[architecture](architecture.md) says how the parts fit.

## The map

| To change | Look in | Check with |
| --- | --- | --- |
| What a panel or dialog says, its options, the menus | `services/mun-shell/qml/Panels.qml` (texts and options), `qml/Main.qml` (navigation, keys, dialogs), `qml/I18n.qml` (the two languages) | the image build, which runs the shell's behaviour regressions; screenshots in a laboratory console |
| A setting | `services/mun-shell/src/shellsettings.*` (values, file), `qml/Panels.qml` (its section), the settings table in the [shell's README](../services/mun-shell/README.md#settings) | the `settings` and `home` behaviour cases |
| What Home draws (the network of light, the objects, the start-up) | `services/mun-shell/src/` (`backdrop.*`, `heroicon.*`, `shortintro.*`) | behaviour regressions; frames and timings in a laboratory console |
| The experimental interface | `services/mun-shell/qml/stage/` and [its walkthrough](#experimental-interface) | `make shell-check` in the shell build environment, case `stage` |
| The card format, `mun-card` | `tools/mun-card/mun_card/`, [card format](game-cards.md) | `tests/test_card.py` |
| Reading cards and packages | `services/mun-cardd/` with `cardd.py` (mounts), `card_saves.py` (the files of a save), `card_wire.py` (its two sockets), `exfat.py` (detection) and `library.py` (editions) | `tests/test_cardd.py`, `tests/test_cardd_library.py`, `tests/test_frame_limits.py` |
| Starting and ending a game | `services/mun-launchd/launchd.py`, with `card_link.py` (its requests to the card service), `display_hold.py` (the display's mode from the shell to a game), `runtime_profiles.py` (what a profile grants), `session_display.py` and `session_compositor.py` (the display of a session), `lifeline.py` (when its compositor fell), `first_image.py` (its first picture), `game_end.py` and `gpu_fault.py` (how a game ended), `lost_games.py` (the end of a game that a restarted launcher cannot take up), `shell_control.py` (the shell's stop and return), `game_cache.py` (games' caches), `preflight.py` (what refuses a launch before the dashboard stops), `launch_record.py` (the stages of each launch, kept through a loss of power), `play_time.py` (how long each game has been played) and `system_button.py` (the button that cancels a launch or closes a game), [runtime](runtime.md) | `tests/test_launchd.py`, `tests/test_launch_record.py`, `tests/test_play_time.py`, `tests/test_first_image.py`, `tests/test_session_compositor.py`, `tests/test_lifeline.py`, `tests/test_wayland_sessions.py`, `tests/test_game_end.py`, `tests/test_game_cache.py`, `tests/test_preflight.py`, `tests/test_system_button.py`, `tests/test_launchd_loop.py`, `tests/test_lost_games.py`, `tests/test_launch_cleanup.py` |
| A game's compositor | `services/mun-compositor/`: `src/` (the Weston module) and `deploy/` (its build, unit and user), [its README](../services/mun-compositor/README.md) | `services/mun-compositor/tests/`, run by its build |
| Saving a game | `services/mun-launchd/` with `save_gate.py` (game connections), `directory_saves.py` (the save directory of a session), `save_units.py` (what a saved file may be) and `launch_frames.py` (message limits), [saves](saves.md) | `tests/test_save_gate.py`, `tests/test_directory_saves.py`, `tests/test_launchd_input.py` |
| MUN Shape | [MUN Shape](shape.md), `tools/mun-card/mun_card/shape*.py`, `services/mun-shell/src/shape*`, `examples/shape/` | `tests/test_shape.py`, `tests/test_cardd_shape.py`, the `world` and `memory` behaviour cases |
| Resetting the console | `services/mun-reset/` | `tests/test_reset.py` |
| Joining a network | `services/mun-network/network.py`, the shell's `src/networkcontrol.*` | `tests/test_network.py` |
| Pairing and connecting controllers | `services/mun-bluetooth/` with `bluetooth.py` (what Settings asks for) and `links.py` (the link policy at boot), the shell's `src/bluetoothcontrol.*` and `qml/stage/Pairing.qml` | `tests/test_bluetooth.py`, `tests/test_bluetooth_links.py`, the `stage-pairing` scenes of `services/mun-shell/tests/behaviour.py` |
| What the image contains | `os/mkosi/` (packages, files, profiles), `os/inputs.json` (pinned inputs) | `tests/test_os.py`, `tests/test_deploy.py`, then `./mun dev build` |
| The laboratory (`./mun dev`, `./mun vm`) | `vm/`, `mun` | `tests/test_vm.py`, `tests/test_mundev.py` |
| The example games | `examples/` | their own tests (`examples/mun-collect/tests`), a card made with `mun-card` |
| Documentation and its translations | `docs/`, `docs/es/`, the `*.es.md` beside an original, `docs/translations.json` | `make check` |

## Experimental interface

Since v0.1.0-dev.6 the shell starts the stage, the interface in
`services/mun-shell/qml/stage/`. `MUN_SHELL_DESIGN=orbital` brings back the
interface before it, the one of v0.1.0-dev.5 and earlier. In the shell build environment, `make shell-check` runs the `stage`
case with the compiled shell and simulated services. Use a guest with live
services to check the full journey.

For a first package, follow [Try MUN Collect](library.md#try-mun-collect).
A copy in `MUN/` on an exFAT microSD saves progress on the console.
A whole card keeps its own save. If the same edition is in the
console library and on the microSD, choose **Removable** to test the
microSD copy.

In Games, select the second cover. A opens the game's world and Play starts
a session. Leaving the game returns to that world. B should bring focus
back to the same cover. If changing the safe area moves the landscape,
check `Stage.qml`. If focus moves to another game, start with
`GamesScreen.qml`. See [the stage design](../services/mun-shell/README.md#the-stage).

## The checks

- **`make check`**, on Linux and macOS: the documentation (links, anchors,
  translations reviewed against their originals), Python syntax and the
  host tests in `tests/` ([what each covers](../tests/README.md)). It needs
  no QEMU, no root and no network.
- **`./mun dev build`**: builds an image in a disposable builder and runs the
  shell's behaviour regressions on the compiled binary (the shell needs Qt,
  which the host checks do not have).
- **A laboratory console**: `./mun dev run` boots a build, `./mun vm
  screenshot` takes what is on screen and `./mun dev smoke` plays a card from
  start to end ([laboratory](../vm/README.md)).

## Three sizes, not to be confused

| What | About | Where |
| --- | --- | --- |
| The repository | about 38 MiB of files, half of them the front display's scenes and the start-up's sound (`git ls-files -z \| xargs -0 cat \| wc -c` measures it); history adds more | what Git holds |
| The installed system | 700 MiB on the console's root file system; a download of about 450 MB | an image build's output |
| Local artefacts | about 450 MB per build, plus the builder's cached images, consoles, cards and sources | `.local/`, ignored by Git, never published from there |

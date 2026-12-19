#!/usr/bin/env python3
"""mun-displayd: the one writer of the front display (3MB1).

    displayd.py [--scenes DIR] [--socket PATH] [--group NAME] [--state DIR] [--run DIR]
                [--device PATH | --fake LOG] [--policy KEY=VALUE[,KEY=VALUE...]]

The service owns the panel (panel.py) and decides what it shows: system
scenes asked for over its control socket, under the player's preferences
and the panel-care policy. Nothing else writes to the panel. Games never
reach this socket: a game that declares `mun-display/1` gets an endpoint of
its session's own, which the launcher asks for here (games.py).

Control socket: one JSON object a line, one reply a line. Every request has
"op"; a reply is {"ok": true, ...} or {"ok": false, "error": {"code",
"message"}}.

    play   {"scene", "scope", "loops"?}  plays SCENE.bin `loops` times (1..100), then the panel goes dark
    hold   {"scene", "scope"}            plays it once and keeps its last frame up, under panel care
    clear  {"scope"}                     ends the scene of that scope, if it is the one shown
    sweep  {}                            the decorative sweep across what is shown
    activity {}                          a trusted player action: restarts the idle clock
    off    {}                            the player's Off: dark now, kept across restarts and reboots
    enable {}                            the player turns the display back on (Settings)
    level  {"contrast"}                  the player's brightness, 1..20 (night 6, normal 12, high 20)
    status {}                            what the service knows
    dashboard {}                         the shell: the dashboard is on the TV; the first in a boot ends the
                                         start-up's scene and plays the greeting, the others change nothing
    language {"language"}                the shell: the console's language, two lower-case letters ("en", "es"),
                                         at its start and on every change; the scenes asked for from then on
                                         are taken in it where the console has them, and the next start's too;
                                         {"language", "kept"}
    session_open {"session", "uid"}   the launcher (root): an endpoint for a game's session (games.py), {"socket"}
    session_close {"session"}          the launcher (root): that session's endpoint and frame go
    game {"session", "active"}         the launcher (root), for every session, whatever the game may draw: its game
                                       is played (true, from the launch's acceptance) or over (false, at its end;
                                       another session's end changes nothing); {"game": the session played or null}

As it starts, the service plays the console's start-up scene over and
over (scope "boot") until `dashboard`, which plays the greeting: the mark, then the
welcome, up for welcome_for seconds, then dark. Stopped by SIGTERM while
the console shuts down, it plays the goodbye before it stops (control.py).
`play` of a scene the console does not carry answers {"shown": false,
"why": "missing"}.
player.py says which scenes these are.

Scenes follow the console's language: asked for SCENE while the shell has
said LANG, the service plays SCENE.LANG.bin when the console has it and
SCENE.bin when it does not (scenes.py). The language is kept in
STATE/language, replaced whole, and read as the service starts, so the
start-up's scene is in the language of the boot before; until the shell
first says one, or when the file cannot be read, the scenes are SCENE.bin.

`clear` and `off` are different on purpose. A scene the system started
(a loading picture, a greeting) ends with `clear` and its own scope, and
the next scene can show; `off` is the player's choice and only `enable`
undoes it. A late `clear` from an earlier launch cannot end the scene of a
later one, because its scope differs.

Preferences (the player's Off and brightness) are read before anything is
lit. They live in STATE/preferences.json, written whole; an Off is also
marked in RUN, which lasts until the next boot. When the preferences cannot
be read the display stays dark until the player enables it again. A reply
says whether a change was kept ("kept"), kept until the next boot
("this_boot") or not kept ("not_kept"); the service never claims more.

Panel care: see POLICY. The panel dims after dim_after seconds without a
trusted action, reaching dim_contrast (never above the player's level),
and goes dark at off_after, a hard deadline no scene can move. The sleep
sweep ends at that deadline: it wipes a picture to dark, and crosses a dark
panel once, when no game is played and the player has not turned the
display off; the panel then stays dark until the next trusted action. A
frame unchanged for static_after seconds gives way to the saver scene; pixels
that stay bright for region_after seconds are dimmed; a static picture is
moved by one pixel every shift_every seconds when nothing would be cut off.
Every sweep_every seconds, when nothing is played, the sweep crosses the
panel once, also a dark one, which goes dark again. A game played (`game`)
keeps it away until its end, also across a restart of the service: the
game is kept in RUN/game until the launcher says it is over (player.py).

The modules: panel.py (the controller and its pictures), scenes.py (scene
files), policy.py (care's values and bounds), preferences.py, player.py (what
is shown) and control.py (the socket and the loop); this one starts them.

--fake LOG replaces the panel with a recorder (panel.Recorder). The old
laboratory player's arguments (`serve FIFO SCENES ...`) are refused: its
`off` meant "end this scene", which here is `clear`, and some of its
parameters disabled care (see README.md)."""

import argparse
import os
import sys
from typing import List

import journal
from control import listen, serve
from panel import Panel, Recorder, Spi
from player import Player
from policy import parse_policy
from preferences import Preferences
from scenes import load_scene

DEVICE = "/dev/spidev12.0"  # the Q6A's wiring (q6a-dev's front-display.dts); another board passes --device
SCENES = "/usr/share/mun/display/scenes"
SOCKET = "/run/mun/display.sock"
GROUP = "mun-display"
STATE = "/var/lib/mun/display"
RUN = "/run/mun-display"


def arguments(argv: List[str]) -> argparse.Namespace:
    if len(argv) > 1 and argv[1] == "serve":
        sys.exit("refused: these are the laboratory player's arguments; mun-displayd takes --scenes, "
                 "--socket and --policy (README.md, \"From the laboratory player\")")
    parser = argparse.ArgumentParser(prog="mun-displayd", description=__doc__.splitlines()[0])
    parser.add_argument("--scenes", default=SCENES)
    parser.add_argument("--socket", default=SOCKET)
    parser.add_argument("--group", default=GROUP)
    parser.add_argument("--state", default=STATE)
    parser.add_argument("--run", default=RUN)
    target = parser.add_mutually_exclusive_group()
    target.add_argument("--device", default=DEVICE)
    target.add_argument("--fake", metavar="LOG")
    parser.add_argument("--policy", default="")
    return parser.parse_args(argv[1:])


def main(argv: List[str]) -> int:
    args = arguments(argv)
    try:
        # Everything is checked before the panel's device is opened.
        policy = parse_policy(args.policy)
        if policy["saver"]:
            load_scene(os.path.realpath(args.scenes), policy["saver"])
    except ValueError as problem:
        sys.exit("refused before opening the panel: %s" % problem)
    preferences = Preferences(os.path.join(args.state, "preferences.json"), os.path.join(args.run, "off"),
                              policy["contrast"])
    try:
        device = Recorder(args.fake) if args.fake else Spi(args.device)
    except OSError as problem:
        journal.log("no front display: %s: %s" % (args.fake or args.device, problem.strerror))
        return 3
    try:
        # The player reads the preferences before anything can be lit: until serve() runs, the panel is only
        # opened, and serve() first turns it off.
        player = Player(Panel(device, policy["contrast"]), args.scenes, policy, preferences,
                        boot_marker=os.path.join(args.run, "greeted"), game_marker=os.path.join(args.run, "game"),
                        language_file=os.path.join(args.state, "language"))
        listener = listen(args.socket, args.group)
        try:
            return serve(player, listener, os.path.join(args.run, "sessions"))
        finally:
            listener.close()
            try:
                os.unlink(args.socket)
            except OSError:
                pass
    finally:
        device.close()


if __name__ == "__main__":
    sys.exit(main(sys.argv))

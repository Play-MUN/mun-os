"""The launcher's side of the front display (services/mun-displayd).

For every session, whatever its game may draw, the launcher tells the
service that a game is played (`game`, active) as the launch is accepted,
before the loading scene, and that it is over (`game`, not active) when the
session ends, whatever its reason, before the farewell; the service keeps
panel care's sweep away meanwhile. A launcher that restarts says it again
for the session it adopts, and over for every session it finds ended.

While a game starts, the front display shows the loading scene under the
session's scope; the launcher clears it when the game's first picture is
up, when it cannot tell that picture, and when the session ends, whatever
its reason. A clear names its session, so it never ends a later launch's
scene. When a session ends, whatever its result, a farewell plays once
under its own scope: GOOD_GAME after a game that ended well (it exited, or
the player closed it with the system button; GOOD_ENDS), FAREWELL after any
other end (a game that failed or crashed, a launch cancelled or refused);
unless the console is shutting down (systemd says "stopping"): a console
going down says nothing more on the panel.

A game that declares `mun-display/1` ([front_display] in its manifest)
gets an endpoint of its session's own: the launcher asks the service for
it before the game's unit starts (`open_session`, the one request whose
reply is read, within TIMEOUT), puts it in the unit, and gives it back when
the session ends (`close_session`). A service that does not answer in time
gives no endpoint, and the game plays as on a console without the panel.
The launcher runs as root and binds the endpoint into the game's unit: it
takes from the service, which runs as its own user, only the exact path of
that session's socket in the service's sessions directory (SESSIONS, which
only the service can write to), and only when a socket is there.

For a profile whose first picture the launcher can see (`first_image` in
launchd.PROFILES) the scene repeats until that picture; for another, it
plays once and ends by itself: nothing would tell when to end it, and the
start of a process is not a picture.

The front display is optional and never on a launch's path: a request is
one line written to the display service's socket, with no reply awaited,
within TIMEOUT; a service that is absent, slow or gone changes nothing for
the game. Nothing here raises."""
import json
import os
import socket
import stat
import subprocess
from typing import Callable, Optional

SOCKET = "/run/mun/display.sock"
SESSIONS = "/run/mun-display/sessions"   # the service's runtime directory (mun-displayd.service, --run)
LOADING = "loading"
LOOPS_UNTIL_PICTURE = 100  # the service's limit; its idle deadline bounds the scene anyway
FAREWELL, FAREWELL_SCOPE = "seeYou", "farewell"
GOOD_GAME = "goodGame"
GOOD_ENDS = ("exited", "closed_by_player")   # the session results after which the farewell is GOOD_GAME
TIMEOUT = 0.1
STATE_TIMEOUT = 1.0        # for systemd's answer on whether the system is shutting down


def system_stopping() -> bool:
    """systemd says the system is shutting down (`systemctl is-system-running`: "stopping"). False when it
    cannot be asked or does not answer in time: a farewell then plays."""
    try:
        state = subprocess.run(["systemctl", "is-system-running"], capture_output=True, text=True,
                               timeout=STATE_TIMEOUT, check=False).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return False
    return state == "stopping"


class FrontDisplay:
    def __init__(self, path: str = SOCKET, log: Callable[[str], None] = print, timeout: float = TIMEOUT,
                 sessions: str = SESSIONS, stopping: Callable[[], bool] = system_stopping):
        self.path, self.log, self.timeout, self.sessions, self.stopping = path, log, timeout, sessions, stopping
        self.absent = False  # said once, until the service is back

    def game(self, sid: str, *, active: bool) -> None:
        """Session `sid`'s game is played (`active`) or over: what the service needs to know whether its panel may
        be cared for, independent of the game's right to draw on it."""
        self._send({"op": "game", "session": sid, "active": active})

    def loading(self, sid: str, *, until_picture: bool) -> None:
        self._send({"op": "play", "scene": LOADING, "scope": sid,
                    "loops": LOOPS_UNTIL_PICTURE if until_picture else 1})

    def done(self, sid: str) -> None:
        self._send({"op": "clear", "scope": sid})

    def farewell(self, sid: str, reason: Optional[str] = None) -> None:
        """Session `sid` is over, with the result `reason` (launchd's): GOOD_GAME once when it is one of
        GOOD_ENDS, FAREWELL once otherwise, then the panel's own idle; nothing at a shutdown."""
        if self.stopping():
            self.log(f"front display: the console is shutting down; no farewell after {sid}")
            return
        scene = GOOD_GAME if reason in GOOD_ENDS else FAREWELL
        self._send({"op": "play", "scene": scene, "scope": FAREWELL_SCOPE, "loops": 1})

    def open_session(self, sid: str, uid: int) -> Optional[str]:
        """The path of an endpoint for the session's game (uid), or None when the service gives none."""
        request = {"op": "session_open", "session": sid, "uid": uid}
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
                conn.settimeout(self.timeout)
                conn.connect(self.path)
                conn.sendall(json.dumps(request).encode() + b"\n")
                reply = json.loads(conn.makefile("r").readline() or "null")
        except (OSError, ValueError) as error:
            self.log(f"front display: no endpoint for {sid} ({error}); the game plays without it")
            return None
        path = reply.get("socket") if isinstance(reply, dict) and reply.get("ok") else None
        if not isinstance(path, str):
            self.log(f"front display: no endpoint for {sid} ({reply}); the game plays without it")
            return None
        expected = os.path.join(self.sessions, sid + ".sock")
        try:
            # No ":" or blank either: either would change what BindPaths= reads.
            is_socket = (path == expected and not any(c in path for c in ": \t\n")
                         and stat.S_ISSOCK(os.lstat(path).st_mode))
        except OSError:
            is_socket = False
        if not is_socket:
            self.log(f"front display: endpoint {path!r} for {sid} refused (not the socket {expected}); "
                     "the game plays without it")
            return None
        return path

    def activity(self) -> None:
        """The player is there (a press while a game has the console): the panel's idle clock starts again."""
        self._send({"op": "activity"})

    def close_session(self, sid: str) -> None:
        self._send({"op": "session_close", "session": sid})

    def _send(self, request: dict) -> None:
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
                conn.settimeout(self.timeout)
                conn.connect(self.path)
                conn.sendall(json.dumps(request).encode() + b"\n")
        except (FileNotFoundError, ConnectionRefusedError):
            if not self.absent:
                self.log(f"front display: no service at {self.path}; nothing is shown on it")
                self.absent = True
            return
        except OSError as error:
            self.log(f"front display: {request['op']} for {request.get('scope', request.get('session'))} not delivered ({error})")
            return
        self.absent = False

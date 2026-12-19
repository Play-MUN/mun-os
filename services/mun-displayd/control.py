"""mun-displayd's control socket and loop.

One JSON object a line, one reply a line, at most LINE_MAX bytes a line;
CLIENTS_MAX connections. A reply is {"ok": true, ...} or {"ok": false,
"error": {"code", "message"}} with the codes bad_request, unknown_op,
bad_value and device_error (the operations: displayd.py's docstring). A
client that sends a line too long or does not read its replies is dropped:
the service never waits on one.

`serve` runs the one loop: the socket, the signals that stop it, and the
player's ticks. It turns the panel off first and last, and returns 0, or 1
when the panel's state is left unknown. Stopped by SIGTERM while systemd
says the console is shutting down, it first plays the goodbye (player.py)
to its end, within GOODBYE_MAX seconds and answering no one meanwhile."""
import json
import os
import selectors
import signal
import socket
import struct
import subprocess
import time
from typing import Any, Callable, Dict, List, Optional

import journal
from panel import CONTRAST_CEILING, DeviceError
from games import Games
from player import GOODBYE_SCOPE, Player

LINE_MAX = 1024
CLIENTS_MAX = 8
GOODBYE_MAX = 6.0          # seconds the goodbye may hold up the service's stop (the scene is shorter)
STATE_TIMEOUT = 1.0        # for systemd's answer on whether the console is shutting down

Handler = Callable[[Player, Dict[str, Any], float], Dict[str, Any]]
OPERATIONS: Dict[str, Handler] = {
    "play": lambda p, r, now: p.play(r.get("scene"), r.get("scope"), now, loops=r.get("loops", 1)),
    "hold": lambda p, r, now: p.hold(r.get("scene"), r.get("scope"), now),
    "clear": lambda p, r, now: p.clear(r.get("scope"), now),
    "sweep": lambda p, r, now: p.request_sweep(now),
    "activity": lambda p, r, now: p.note_activity(now),
    "off": lambda p, r, now: p.user_off(now),
    "enable": lambda p, r, now: p.enable(now),
    "level": lambda p, r, now: p.set_level(r.get("contrast"), now),
    "status": lambda p, r, now: p.status(now),
    "dashboard": lambda p, r, now: p.dashboard(now),
    "language": lambda p, r, now: p.set_language(r.get("language"), now),
    "game": lambda p, r, now: p.game(r.get("session"), r.get("active"), now),
}
# Requests only the launcher may make (may_manage_sessions): a session's endpoint, and whether a game is played.
# `game` is the player's (OPERATIONS); the session's are the endpoints' (Games).
LAUNCHER_ONLY = ("session_open", "session_close", "game")


def system_stopping() -> bool:
    """systemd says the system is shutting down (`systemctl is-system-running`: "stopping"), as the launcher
    asks it for its farewell. False when it cannot be asked or does not answer in time: the service then stops
    as at any other stop, dark, without the goodbye. The unit is ordered after D-Bus, so the bus is still
    there when the service is stopped at a shutdown."""
    try:
        state = subprocess.run(["systemctl", "is-system-running"], capture_output=True, text=True,
                               timeout=STATE_TIMEOUT, check=False).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return False
    return state == "stopping"


def error(code: str, message: str) -> Dict[str, Any]:
    return {"ok": False, "error": {"code": code, "message": message}}


def dispatch(player: Player, request: object, now: float) -> Dict[str, Any]:
    """One request's reply. ValueError from the player is the caller's mistake; DeviceError goes up."""
    if not isinstance(request, dict) or not isinstance(request.get("op"), str):
        return error("bad_request", "La petición no es un objeto con op")
    handler = OPERATIONS.get(request["op"])
    if handler is None:
        return error("unknown_op", "Operación desconocida")
    try:
        reply = handler(player, request, now)
    except ValueError as refused:
        return error("bad_value", "Petición rechazada: %s" % refused)
    return dict({"ok": True}, **reply)


def peer_uid(conn: socket.socket) -> int:
    """The uid of the process at the other end of a control connection (SO_PEERCRED), -1 when it cannot be read."""
    try:
        return struct.unpack("3i", conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")))[1]
    except OSError:
        return -1


def may_manage_sessions(uid: int) -> bool:
    """Sessions are the launcher's to open and close, and to say played (LAUNCHER_ONLY): root's, or the service's
    own user's (the service run by hand, as in its tests). The shell and every other member of the socket's group
    are answered `not_allowed`."""
    return uid in (0, os.getuid())


class Clients:
    """The control socket's connections: bounded lines in, one reply line out for each."""

    def __init__(self, selector: selectors.BaseSelector):
        self.selector, self.buffers = selector, {}  # type: selectors.BaseSelector, Dict[socket.socket, bytes]

    def add(self, conn: socket.socket) -> None:
        if len(self.buffers) >= CLIENTS_MAX:
            journal.log("control: refusing a connection, %d already open" % CLIENTS_MAX)
            conn.close()
            return
        conn.setblocking(False)
        self.buffers[conn] = b""
        self.selector.register(conn, selectors.EVENT_READ, "client")

    def drop(self, conn: socket.socket) -> None:
        self.buffers.pop(conn, None)
        try:
            self.selector.unregister(conn)
        except (KeyError, ValueError):
            pass
        conn.close()

    def lines(self, conn: socket.socket) -> Optional[List[bytes]]:
        """The complete lines `conn` sent, or None when it closed or overflowed (it is dropped)."""
        try:
            data = conn.recv(4096)
        except BlockingIOError:
            return []
        except OSError:
            data = b""
        if not data:
            self.drop(conn)
            return None
        *lines, rest = (self.buffers[conn] + data).split(b"\n")
        if len(rest) > LINE_MAX or any(len(line) > LINE_MAX for line in lines):
            journal.log("control: a line longer than %d bytes; connection dropped" % LINE_MAX)
            self.drop(conn)
            return None
        self.buffers[conn] = rest
        return lines

    def reply(self, conn: socket.socket, message: Dict[str, Any]) -> None:
        try:
            conn.sendall(json.dumps(message, ensure_ascii=False).encode() + b"\n")
        except OSError:
            self.drop(conn)

    def close(self) -> None:
        for conn in list(self.buffers):
            self.drop(conn)


def listen(path: str, group: str) -> socket.socket:
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    listener.bind(path)
    os.chmod(path, 0o660)
    try:
        import grp
        os.chown(path, -1, grp.getgrnam(group).gr_gid)
    except (KeyError, PermissionError):
        journal.log("control: warning: the socket could not be given to group %s" % group)
    listener.listen(CLIENTS_MAX)
    listener.setblocking(False)
    return listener


class Loop:
    """The service's one loop around a player and its listening socket."""

    def __init__(self, player: Player, listener: socket.socket, sessions: str,
                 stopping: Callable[[], bool] = system_stopping):
        self.player, self.listener, self.stopping = player, listener, stopping
        self.selector = selectors.DefaultSelector()
        self.clients = Clients(self.selector)
        self.games = Games(player, sessions, self.selector)
        self.stop: List[str] = []
        self.wake_r, self.wake_w = os.pipe()
        for fd in (self.wake_r, self.wake_w):
            os.set_blocking(fd, False)

    def run(self) -> int:
        previous = signal.set_wakeup_fd(self.wake_w)
        for number in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            signal.signal(number, lambda n, _: self.stop.append(signal.Signals(n).name))
        self.selector.register(self.listener, selectors.EVENT_READ, "listener")
        self.selector.register(self.wake_r, selectors.EVENT_READ, "signal")
        try:
            self._guard(self.player.panel.off)
            journal.log("ready: level %d (ceiling %d), %s, preferences %s" % (
                self.player.level, CONTRAST_CEILING, "off by the player" if self.player.off else "on",
                "known" if self.player.known else "unknown"))
            # The console is starting: its start-up scene until the dashboard says it is on the TV (player.py).
            self._guard(lambda: self.player.start_up(time.monotonic()))
            while not self.stop:
                for key, _ in self.selector.select(self.player.timeout(time.monotonic())):
                    self._event(key)
                if not self.stop:
                    self._guard(lambda: self.player.tick(time.monotonic()))
        finally:
            # Also when something unexpected ends the loop: the panel is left dark if it can be.
            status = self._finish()
            self.clients.close()
            signal.set_wakeup_fd(previous)
            for fd in (self.wake_r, self.wake_w):
                os.close(fd)
        return status

    def _guard(self, action: Callable[[], Any]) -> None:
        """Run a panel action; a device error goes to recovery, and stops the loop if that fails."""
        try:
            action()
        except DeviceError as problem:
            if not self.player.fail(problem):
                self.stop.append("device error")

    def _event(self, key: selectors.SelectorKey) -> None:
        if key.data == "signal":
            try:
                while os.read(self.wake_r, 64):
                    pass
            except BlockingIOError:
                pass
        elif key.data == "listener":
            try:
                conn, _ = self.listener.accept()
            except BlockingIOError:
                return
            self.clients.add(conn)
        elif key.data in ("game-listen", "game-conn"):
            self._guard(lambda: self.games.event(key, time.monotonic()))
        else:
            self._answer(key.fileobj)  # type: ignore[arg-type]

    def _answer(self, conn: socket.socket) -> None:
        for raw in self.clients.lines(conn) or []:
            if self.stop:
                return
            if not raw.strip():
                continue
            try:
                request = json.loads(raw.decode("utf-8"))
            except ValueError:
                self.clients.reply(conn, error("bad_request", "JSON inválido"))
                continue
            try:
                op = request.get("op") if isinstance(request, dict) else None
                if op in LAUNCHER_ONLY and not may_manage_sessions(peer_uid(conn)):
                    message = error("not_allowed", "Solo el lanzador abre y cierra las sesiones y dice si hay partida")
                elif op in ("session_open", "session_close"):
                    message = self._session(request)
                else:
                    message = dispatch(self.player, request, time.monotonic())
            except DeviceError as problem:
                if not self.player.fail(problem):
                    self.stop.append("device error")
                message = error("device_error", "La pantalla frontal no respondió")
            self.clients.reply(conn, message)

    def _session(self, request: Dict[str, Any]) -> Dict[str, Any]:
        """A session's endpoint, opened or closed for the launcher."""
        try:
            return dict({"ok": True}, **self.games.request(request, time.monotonic()))
        except ValueError as refused:
            return error("bad_value", "Petición rechazada: %s" % refused)
        except OSError as failed:
            journal.log("session: endpoint not made: %s" % failed)
            return error("endpoint", "No se pudo crear el punto de conexión de la sesión")

    def _finish(self) -> int:
        """Turn the panel off at a clean stop; the status the service exits with."""
        why = self.stop[0] if self.stop else "error"
        status = 1 if why == "device error" else 0
        player = self.player
        try:
            self.games.close_all(time.monotonic())
        except DeviceError as problem:
            if not player.fail(problem):
                status = 1
        if status == 0 and why == "SIGTERM" and self.stopping() and not self._goodbye():
            status = 1
        if status == 0 and (player.content is not None or player.panel.state != "off"):
            try:
                player.end(why)
            except DeviceError as problem:
                if not player.fail(problem):
                    status = 1
        journal.log("stopped (%s), panel %s" % (why, player.panel.state))
        return status

    def _goodbye(self) -> bool:
        """The console is shutting down: the goodbye played to its end, at most GOODBYE_MAX seconds, the loop
        answering no one meanwhile. False when the panel failed and did not recover."""
        player = self.player
        start = time.monotonic()
        try:
            if not player.goodbye(start)["shown"]:
                return True
            journal.log("the console is shutting down: goodbye")
            while player.content is not None and player.content.scope == GOODBYE_SCOPE:
                now = time.monotonic()
                if now - start >= GOODBYE_MAX:
                    break
                time.sleep(max(0.0, min(player.timeout(now), start + GOODBYE_MAX - now)))
                player.tick(time.monotonic())
        except DeviceError as problem:
            return player.fail(problem)
        return True


def serve(player: Player, listener: socket.socket, sessions: str,
          stopping: Callable[[], bool] = system_stopping) -> int:
    """Answers the control socket and the sessions' endpoints (made in `sessions`), and drives the panel
    until a signal or a device error that does not clear; `stopping` says whether the console is shutting
    down (system_stopping)."""
    return Loop(player, listener, sessions, stopping).run()

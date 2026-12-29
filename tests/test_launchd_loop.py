"""mun-launchd's own main(): the real start-up order, event loop and sockets on
a host, with systemd, the game user and the signal handlers stood in for.
What one step of the loop cannot handle must stay that step's failure."""

import json
import os
import shutil
import signal
import socket
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "mun-launchd"))
sys.path.insert(0, str(ROOT / "tests"))

import card_link  # noqa: E402
import directory_saves as session_saves  # noqa: E402
import launchd  # noqa: E402
import shell_control  # noqa: E402
import test_directory_saves as directory_saves  # noqa: E402

GAME_UNIT = ("ActiveState=active\nSubState=running\nResult=success\nExecMainStatus=0\nExecMainCode=0\n"
             "LoadState=loaded\nExecMainStartTimestampMonotonic=123\n")
GAME_OVER = GAME_UNIT.replace("ActiveState=active", "ActiveState=inactive").replace("running", "dead")


class Done:
    def __init__(self, stdout="", code=0):
        self.returncode, self.stdout, self.stderr = code, stdout, ""


class RunningLauncher:
    """launchd.main() in a thread. `units` are the session ids systemd lists as
    running game units when the launcher starts."""

    def __init__(self, case: unittest.TestCase, units=(), **settings):
        self.case, self.units = case, list(units)
        self.settings = {"POLL_INTERVAL": 0.02, "READER_GRACE": 60.0, **settings}     # launchd's own constants
        self.folder = Path(tempfile.mkdtemp(prefix="ml"))
        self.root = self.folder / "lr"
        self.root.mkdir()
        self.socket = self.folder / "l.sock"
        self.lines, self.handlers, self.error, self.managers, self.commands = [], {}, None, [], []
        self.orphan = None                      # what systemctl answers about a compositor an earlier launcher left
        self.silent = lambda cmd: False         # the questions it does not answer, and in which way:
        self.silence = "fails"                  # or "hangs", or "says nothing" as if it had answered
        self.game = GAME_UNIT
        self.stopping = GAME_OVER               # what is said of a game from when it is asked to stop
        self.serving = threading.Event()        # its first tick: what comes before the loop is done
        self.thread = threading.Thread(target=self._main, daemon=True)
        case.addCleanup(shutil.rmtree, self.folder, True)

    def systemctl(self, cmd, check=False, timeout=None, **_):
        self.commands.append(list(cmd))
        if self.silent(cmd) and self.silence == "says nothing":
            return Done()
        if self.silent(cmd):
            if self.silence == "hangs" and timeout is None:
                time.sleep(20)                  # longer than any of these tests waits
            elif self.silence == "hangs":
                raise launchd.subprocess.TimeoutExpired(cmd, timeout)
            if check:
                raise launchd.subprocess.CalledProcessError(1, cmd)
            return Done(code=1)
        if cmd[0] == "findmnt":
            return Done("rw,nosuid,nodev")
        if self.orphan and "mun-compositor" in " ".join(cmd):
            return self.orphan(cmd)
        if cmd[:3] == ["systemctl", "stop", "--no-block"] and cmd[3].startswith("mun-game-"):
            self.game = self.stopping
        if cmd[:2] == ["systemctl", "list-units"]:
            return Done("".join(f"mun-game-{sid}.service loaded active running Game session {sid}\n"
                                for sid in self.units) if "mun-game-*" in cmd else "")
        if cmd[:2] == ["systemctl", "show"]:
            return Done(self.game if cmd[2].startswith("mun-game-")
                        else "LoadState=loaded\nActiveState=inactive\nSubState=dead\nResult=success\n")
        return Done()

    def session_left_running(self, sid: str, saves=None) -> None:
        """What a launcher that ended leaves of a single-object game: the
        session's directory and record, and the name of a socket nobody serves."""
        (self.root / sid / "work").mkdir(parents=True)
        (self.root / sid / "session.json").write_text(json.dumps(
            {"slot": "c1", "serial": "NPT-x", "insertion": "i1", "card_id": "mun.collect", "title": "MUN Collect",
             "version": "1.0", "profile": "linux-arm64-v0", "saves": saves, "naming": "mun", "started_at": 0.0,
             "dest": str(self.root / sid)}))
        dead = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        dead.bind(str(self.root / sid / "save.sock"))
        dead.close()
        self.units.append(sid)

    def _main(self) -> None:
        def runner_init(runner, root=self.root):
            runner.root, runner.uid, runner.gid = root, os.getuid(), os.getgid()

        def manager(*args, **kwargs):
            made = real_manager(*args, **kwargs)
            tick = made.tick
            made.tick = lambda: (self.serving.set(), tick())
            self.managers.append(made)
            return made

        real_manager, patch = launchd.SessionManager, unittest.mock.patch.object
        with patch(launchd, "LAUNCH_ROOT", self.root), patch(launchd, "RESULT_FILE", self.root / "last-result.json"), \
                patch(launchd, "CARDD_SOCKET", self.folder / "no-cardd.sock"), \
                patch(card_link, "CARDD_CONTROL", self.folder / "no-control.sock"), \
                patch(launchd, "CONTENT_MOUNT", self.folder / "cm"), patch(launchd, "log", self.lines.append), \
                unittest.mock.patch.multiple(launchd, **self.settings), \
                patch(launchd.subprocess, "run", self.systemctl), patch(launchd.Runner, "__init__", runner_init), \
                patch(launchd.os, "chown", lambda *a, **k: None), \
                patch(launchd.signal, "signal", self.handlers.__setitem__), \
                patch(launchd, "SessionManager", manager):
            try:
                launchd.main(["--socket", str(self.socket), "serve"])
            except BaseException as exc:  # noqa: BLE001 - the test reports how the launcher ended
                self.error = exc

    def __enter__(self) -> "RunningLauncher":
        self.thread.start()
        # Not before: the games an earlier launcher left are taken up, or ended, on the way there.
        self.wait(self.serving.is_set, "the launcher never reached its event loop")
        return self

    def __exit__(self, *_) -> None:
        if signal.SIGTERM in self.handlers:
            self.handlers[signal.SIGTERM]()
        self.thread.join(5)

    @property
    def manager(self) -> "launchd.SessionManager":
        return self.managers[0]

    def wait(self, condition, why: str, seconds: float = 5.0) -> None:
        deadline = time.monotonic() + seconds
        while not condition():
            if self.error is not None or not self.thread.is_alive():
                self.case.fail(f"the launcher ended: {self.error!r}")
            if time.monotonic() > deadline:
                self.case.fail(why)
            time.sleep(0.01)

    def alive(self) -> None:
        """The launcher still serves: a new shell client gets its snapshot."""
        self.case.assertEqual(self.shell_request(None)["type"], "snapshot", f"launcher ended: {self.error!r}")

    def connect(self, path: Path) -> socket.socket:
        conn = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.case.addCleanup(conn.close)
        conn.settimeout(5)
        deadline = time.monotonic() + 5
        while True:
            try:
                conn.connect(str(path))
                return conn
            except (ConnectionRefusedError, BlockingIOError):
                # The listener's queue is full for a moment: refused on
                # macOS, "try again" on Linux.
                if time.monotonic() > deadline:
                    raise
                time.sleep(0.01)

    def shell_request(self, request) -> dict:
        """One shell client: its snapshot, or the answer to `request` after it."""
        conn = self.connect(self.socket)
        lines = _lines(conn)
        answer = next(lines)
        if request is not None:
            conn.sendall(json.dumps(request).encode() + b"\n")
            answer = next(lines)
        conn.close()
        return answer

    def open_gate(self, sid: str) -> Path:
        """Open the save socket of `sid` on the loop, as the start of a game does."""
        (self.root / sid / "work").mkdir(parents=True, exist_ok=True)
        opened = threading.Event()
        self.manager.schedule(lambda: (self.manager.gate_open(sid), opened.set()))
        self.case.assertTrue(opened.wait(5), f"launcher ended: {self.error!r}")
        return self.root / sid / "save.sock"

    def save(self, path: Path, line: bytes) -> dict:
        conn = self.connect(path)
        try:
            conn.sendall(line)
        except OSError:
            # Answered and closed before the whole line was taken: a broken
            # pipe or a reset on Linux, "socket is not connected" on macOS.
            pass
        return next(_lines(conn))


def _lines(conn: socket.socket):
    data = b""
    while True:
        while b"\n" not in data:
            chunk = conn.recv(65536)
            if not chunk:
                return
            data += chunk
        line, _, data = data.partition(b"\n")
        yield json.loads(line)


class LeftCompositor(unittest.TestCase):
    SID, SHELL = "s0123456789", ["systemctl", "start", "--no-block", "mun-shell.service"]

    def test_the_dashboard_is_asked_for_once_it_has_ended_and_the_launcher_serves_meanwhile(self):
        launcher, state = RunningLauncher(self, HURRY_INTERVAL=0.01), {"now": "active"}

        def answers(cmd):
            if cmd[1] == "show":
                return Done(f"ActiveState={state['now']}\nJob=0\n")
            return Done(f"mun-compositor@{self.SID}.service loaded active running x\n" if cmd[1] == "list-units" else "")
        launcher.orphan = answers
        with launcher:
            launcher.wait(lambda: sum(cmd[1] == "show" for cmd in launcher.commands) > 5, "it is not looked at again")
            launcher.alive()
            self.assertNotIn(self.SHELL, launcher.commands)
            self.assertIn(["systemctl", "stop", "--no-block", f"mun-compositor@{self.SID}.service"], launcher.commands)
            state["now"] = "inactive"
            launcher.wait(lambda: self.SHELL in launcher.commands, "the shell never came back")
            launcher.wait(lambda: not launcher.manager.hurried, "it is still waited for")
            self.assertEqual(launcher.commands.count(self.SHELL), 1)
        self.assertIsNone(launcher.error)


class SystemdThatDoesNotAnswer(unittest.TestCase):
    """No answer is neither "a game runs" nor "none does": Home stays down, the
    game's clocks up and its session as it was, until there is one."""
    SHELL, CLOCKS = LeftCompositor.SHELL, ["systemctl", "stop", launchd.PERFORMANCE_UNIT]

    def gave_nothing_back(self, launcher, sid):
        self.assertNotIn(self.SHELL, launcher.commands)
        self.assertNotIn(self.CLOCKS, launcher.commands)
        self.assertNotIn(["systemctl", "stop", "--no-block", f"mun-game-{sid}.service"], launcher.commands)
        self.assertTrue((launcher.root / sid / "session.json").exists(), "the next launcher adopts it from this")

    def test_a_launcher_that_is_not_told_which_games_there_are_ends_and_the_next_one_adopts(self):
        # An empty list of units is an answer: there is none.
        for question, silence in (("list-units", "fails"), ("list-units", "hangs"), ("show", "fails"), ("show", "hangs"), ("show", "says nothing")):
            with self.subTest(question, silence=silence):
                launcher = RunningLauncher(self)
                launcher.session_left_running("sleft")
                launcher.silence = silence
                launcher.silent = lambda cmd, question=question: cmd[1] == question and "mun-game-" in " ".join(cmd)
                launcher.thread.start()
                launcher.thread.join(5)
                self.assertIsInstance(launcher.error, (launchd.subprocess.SubprocessError, RuntimeError), "systemd starts another a second later")
                self.gave_nothing_back(launcher, "sleft")
                after = RunningLauncher(self)
                after.root, after.units = launcher.root, ["sleft"]
                with after:
                    self.assertEqual((after.manager.session or {}).get("id"), "sleft")
                self.gave_nothing_back(after, "sleft")

    def test_a_game_goes_on_through_questions_without_an_answer_and_ends_once(self):
        launcher, asked = RunningLauncher(self), []
        launcher.session_left_running("splay")
        about = lambda cmd: cmd[1] == "show" and cmd[2] == "mun-game-splay.service"  # noqa: E731
        with launcher:
            launcher.silent = lambda cmd: about(cmd) and not asked.append(cmd)
            for launcher.silence in ("fails", "hangs", "says nothing"):
                with self.subTest(launcher.silence):
                    before = len(asked)
                    launcher.wait(lambda before=before: len(asked) > before + 5, "it is not asked again")
                    self.assertEqual(launcher.manager.state, "running")
                    self.gave_nothing_back(launcher, "splay")
                    launcher.alive()
            launcher.silent = lambda cmd: False
            launcher.game = GAME_OVER
            launcher.wait(lambda: self.SHELL in launcher.commands, "the shell never came back")
            launcher.wait(lambda: launcher.manager.state == "idle", "the session never ended")
        self.assertEqual([launcher.commands.count(c) for c in (self.CLOCKS, self.SHELL)], [1, 1])
        self.assertLess(launcher.commands.index(self.CLOCKS), launcher.commands.index(self.SHELL))


class AGameThatCannotBeTakenUp(unittest.TestCase):
    """The whole of it is in test_lost_games.py; here, through the launcher's own start and loop."""
    GAME, SHELL, CLOCKS = "slost", LeftCompositor.SHELL, SystemdThatDoesNotAnswer.CLOCKS

    def test_the_launcher_serves_until_it_ends_and_only_then_the_dashboard_is_asked_for(self):
        launcher = RunningLauncher(self, HURRY_INTERVAL=0.01)
        launcher.session_left_running(self.GAME)
        (launcher.root / self.GAME / "session.json").unlink()
        launcher.stopping = GAME_UNIT.replace("ActiveState=active", "ActiveState=deactivating") + "Job=412\n"
        with launcher:
            looks = lambda: sum(cmd[:3] == ["systemctl", "show", f"mun-game-{self.GAME}.service"] for cmd in launcher.commands)  # noqa: E731
            before = looks()
            launcher.wait(lambda: looks() > before + 5, "it is not looked at again")
            for request, answer in (({"type": "launch"}, "busy"), ({"type": "select", "key": "x"}, "busy"), ({"type": "release", "serial": "NPT-x"}, "in_use")):
                self.assertEqual(launcher.shell_request(request)["error"]["code"], answer)
            self.assertEqual(launcher.shell_request(None)["state"], "stopping")
            self.assertTrue((launcher.root / self.GAME / "work").exists())
            self.assertFalse([cmd for cmd in launcher.commands if cmd in (self.SHELL, self.CLOCKS)])
            launcher.game = GAME_OVER
            launcher.wait(lambda: self.SHELL in launcher.commands, "the shell never came back")
            launcher.wait(lambda: not launcher.manager.hurried, "it is still waited for")
            self.assertFalse((launcher.root / self.GAME).exists())
            self.assertEqual(launcher.shell_request(None)["state"], "idle")
        self.assertIsNone(launcher.error)
        self.assertEqual([launcher.commands.count(c) for c in (self.CLOCKS, self.SHELL)], [1, 1])


class AWorldToShow(unittest.TestCase):
    """The shell's request for the world of a game nobody opens (docs/library.md, "The game shown")."""

    def test_it_is_passed_on_between_sessions_only_and_the_shell_is_told_nothing(self):
        asked, answers = [], iter(({"ok": True}, {"ok": False, "error": {"code": "world_unavailable"}}))
        launcher = RunningLauncher(self)
        with unittest.mock.patch.object(launchd, "stage_via_cardd", lambda request, reply: (asked.append(request), reply(next(answers)))), launcher:
            conn = launcher.connect(launcher.socket)
            self.addCleanup(conn.close)
            lines = _lines(conn)
            self.assertEqual(next(lines)["state"], "idle")

            def ask(key):       # the status asked for after it is the next line there is
                conn.sendall(b"".join(json.dumps(m).encode() + b"\n" for m in ({"type": "world", "key": key}, {"type": "status"})))
                return next(lines)["type"]
            self.assertEqual([ask("console/reef.mun"), ask("k" * 300)], ["snapshot"] * 2)
            self.assertEqual(asked, [{"type": "world", "key": "console/reef.mun"}, {"type": "world", "key": "k" * 256}])
            with unittest.mock.patch.object(launcher.manager, "state", "running"):
                self.assertEqual((ask("console/reef.mun"), len(asked)), ("snapshot", 2))
        self.assertIsNone(launcher.error)


class LoopSurvivalTests(unittest.TestCase):
    def test_late_removal_through_the_feed_preserves_the_new_game(self):
        launcher = RunningLauncher(self)
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as reader:
            reader.bind(str(launcher.folder / "no-cardd.sock"))
            reader.listen(1)
            reader.settimeout(5)
            with launcher:
                feed, _ = reader.accept()
                self.addCleanup(feed.close)
                feed.settimeout(5)
                current = {"slot": "c1", "insertion": "new", "active": True}
                messages = [
                    {"type": "snapshot", "cards": [current]},
                    {"type": "removed", "slot": "c1", "insertion": "old"},
                    {"type": "card", "card": {"slot": "c2", "active": False}},
                ]
                feed.sendall(b"".join(json.dumps(m).encode() + b"\n" for m in messages))
                # The second slot proves the loop has consumed the preceding removal.
                launcher.wait(lambda: "c2" in launcher.manager.cards.cards, "reader events not processed")
                self.assertEqual(launcher.manager.cards.active(), current)
            self.assertIsNone(launcher.error)
            self.assertEqual(feed.recv(1), b"")

    def test_shutting_down_closes_the_loop_sockets_including_failed_connections(self):
        launcher = RunningLauncher(self)
        owned = []
        register_cleanup = self.addCleanup

        class ObservedSocket(socket.socket):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                if threading.current_thread() is launcher.thread:
                    owned.append(self)  # hold a reference so garbage collection cannot close it
                    register_cleanup(self.close)

        with unittest.mock.patch.object(socket, "socket", ObservedSocket), launcher:
            client = launcher.connect(launcher.socket)
            self.assertEqual(next(_lines(client))["type"], "snapshot")
            launcher.open_gate("active")
        self.assertFalse(launcher.thread.is_alive())
        self.assertIsNone(launcher.error)
        self.assertTrue(owned)
        self.assertEqual([conn for conn in owned if conn.fileno() >= 0], [])
        self.assertEqual(client.recv(1), b"")

    def test_hostile_lines_on_both_sockets_are_refused_requests(self):
        with RunningLauncher(self) as launcher:
            gate = launcher.open_gate("s1")
            for line in (b"[" * 20000 + b"\n", b'{"type":"save","schema":1,"data":{"a":' + b"[" * 60000 + b"\n"):
                game = launcher.connect(gate)
                game.sendall(line)
            shell = launcher.connect(launcher.socket)
            shell.sendall(b"1\n[]\nnull\n" + b"[" * 4000 + b"\n")
            self.assertEqual(launcher.save(gate, b'{"type":"save","schema":1,"data":{"n":1}}\n')["error"]["code"],
                             "no_session", "a request after them is still answered (no session in this fixture)")
            launcher.alive()

    def test_a_callback_that_raises_does_not_take_the_others_or_the_loop_with_it(self):
        with RunningLauncher(self) as launcher:
            ran = threading.Event()
            launcher.manager.schedule(lambda: 1 / 0)
            launcher.manager.schedule(ran.set)
            self.assertTrue(ran.wait(5), f"launcher ended: {launcher.error!r}")
            launcher.alive()
            trace = [line for line in launcher.lines if "ZeroDivisionError" in line]
            self.assertEqual(len(trace), 1)
            self.assertIn("Traceback", trace[0])

    def test_a_tick_that_keeps_raising_is_logged_once_and_requests_are_still_served(self):
        with RunningLauncher(self) as launcher:
            ticks = []

            def tick():
                ticks.append(1)
                raise RuntimeError("tick step broke")
            launcher.manager.tick = tick
            launcher.wait(lambda: len(ticks) >= 5, "the loop stopped ticking")
            launcher.alive()
            self.assertEqual(len([line for line in launcher.lines if "tick step broke" in line]), 1)

    def test_a_request_that_raises_is_answered_as_failed(self):
        with RunningLauncher(self) as launcher:
            launcher.manager.launch = unittest.mock.Mock(side_effect=KeyError("slot"))
            answer = launcher.shell_request({"type": "launch", "slot": "c1", "serial": "NPT-x", "version": "1"})
            self.assertEqual((answer["type"], answer["accepted"], answer["error"]["code"]),
                             ("launch_result", False, "launcher_error"))
            gate = launcher.open_gate("s1")
            launcher.manager.save_request = unittest.mock.Mock(side_effect=KeyError("slot"))
            answer = launcher.save(gate, b'{"type":"save","schema":1,"data":{"n":1}}\n')
            self.assertEqual((answer["type"], answer["ok"], answer["error"]["code"]), ("saved", False, "save_failed"))
            launcher.alive()

    def test_a_session_that_cannot_be_adopted_is_ended_and_the_launcher_starts(self):
        launcher = RunningLauncher(self)
        launcher.session_left_running("sbroken")
        with unittest.mock.patch.object(launchd.SessionManager, "adopt", side_effect=RuntimeError("adopt broke")), launcher:
            launcher.alive()
            self.assertEqual(launcher.manager.results.current()["reason"], "interrupted")
            self.assertFalse((launcher.root / "sbroken").exists())


class AdoptionTests(unittest.TestCase):
    """A launcher that starts while a game runs (after a restart of any kind)."""

    def test_the_adopted_game_can_save_again_through_its_socket(self):
        launcher = RunningLauncher(self)
        launcher.session_left_running("sadopt1")
        with launcher:
            self.assertEqual((launcher.manager.state, launcher.manager.session["id"]), ("running", "sadopt1"))
            answer = launcher.save(launcher.root / "sadopt1" / "save.sock", b'{"type":"save","schema":1,"data":{"n":1}}\n')
            self.assertEqual((answer["type"], answer["error"]["code"]), ("saved", "reader_unavailable"),
                             "served by this launcher (no card service in this fixture)")

    def test_a_launcher_that_finds_no_game_opens_no_socket_and_brings_the_shell_back(self):
        with RunningLauncher(self) as launcher:
            self.assertEqual(launcher.manager.state, "idle")
            self.assertEqual([path.name for path in launcher.root.iterdir() if path.is_dir()], [])
            self.assertIn(["systemctl", "start", "--no-block", shell_control.SHELL_UNIT], launcher.commands)


def still_open(conn: socket.socket) -> bool:
    """Whether the launcher still holds its end of `conn` (nothing was sent to it)."""
    conn.setblocking(False)
    try:
        return conn.recv(1) != b""
    except BlockingIOError:
        return True
    except OSError:
        return False


class ConnectionBoundTests(unittest.TestCase):
    SAVE = b'{"type":"save","schema":1,"data":{"n":1}}\n'

    def test_idle_connections_to_a_save_socket_are_bounded_and_a_save_still_gets_in(self):
        with RunningLauncher(self) as launcher:
            gate = launcher.open_gate("s1")
            idle = [launcher.connect(gate) for _ in range(60)]
            self.assertEqual(launcher.save(gate, self.SAVE)["type"], "saved")
            launcher.alive()
            self.assertLessEqual(sum(still_open(conn) for conn in idle), launchd.SAVE_CLIENTS_MAX)

    def test_a_connection_that_never_sends_its_request_is_closed(self):
        with RunningLauncher(self, SAVE_REQUEST_TIMEOUT=0.2) as launcher:
            gate = launcher.open_gate("s1")
            silent, slow = launcher.connect(gate), launcher.connect(gate)
            slow.sendall(self.SAVE[:10])                       # a line that never ends is no request either
            started = time.monotonic()
            self.assertEqual((silent.recv(1), slow.recv(1)), (b"", b""), "closed by the launcher, nothing sent")
            self.assertLess(time.monotonic() - started, 3)
            self.assertEqual(launcher.save(gate, self.SAVE)["type"], "saved")

    def test_a_connection_gets_one_answer(self):
        with RunningLauncher(self) as launcher:
            conn = launcher.connect(launcher.open_gate("s1"))
            conn.sendall(self.SAVE)
            answers = _lines(conn)
            self.assertEqual(next(answers)["type"], "saved")
            try:
                conn.sendall(self.SAVE)
            except OSError:
                pass
            self.assertEqual(list(answers), [])

    def test_a_save_is_judged_by_its_size_however_its_line_spells_it(self):
        with RunningLauncher(self) as launcher:
            gate = launcher.open_gate("s1")
            text = {"text": "漢" * (20 * 1024)}                       # 60 KiB as the card stores it
            escaped = json.dumps({"type": "save", "schema": 1, "data": text}).encode("ascii") + b"\n"
            self.assertGreater(len(escaped), 120 * 1024, "twice that with every character escaped")
            self.assertEqual(launcher.save(gate, escaped)["error"]["code"], "no_session",
                             "read as a request (there is no session in this fixture)")
            endless = b'{"type":"save","schema":1,"data":{"t":"' + b"a" * (launchd.SAVE_LINE_MAX + 4096)
            answer = launcher.save(gate, endless)
            self.assertEqual((answer["type"], answer["ok"], answer["error"]["code"]), ("saved", False, "save_too_large"),
                             "a line no save can need is answered, not only closed")

    def test_clients_of_the_shell_socket_are_bounded_and_the_first_ones_stay(self):
        with RunningLauncher(self) as launcher:
            first = launcher.connect(launcher.socket)
            answers = _lines(first)
            self.assertEqual(next(answers)["type"], "snapshot")
            crowd = [launcher.connect(launcher.socket) for _ in range(launchd.CLIENTS_MAX + 20)]
            first.sendall(b'{"type":"status"}\n')
            self.assertEqual(next(answers)["type"], "snapshot", "an established client is still served")
            time.sleep(0.2)
            self.assertLessEqual(sum(still_open(conn) for conn in crowd), launchd.CLIENTS_MAX - 1)
            for conn in crowd:
                conn.close()
            launcher.alive()                                   # and there is room again once they leave


class StepFailureTests(unittest.TestCase):
    """The pieces a step is made of keep their own failures."""

    start, write = directory_saves.SessionTests.start, directory_saves.SessionTests.write

    def test_a_result_that_cannot_be_written_is_still_the_result(self):
        folder = Path(tempfile.mkdtemp(prefix="ml"))
        self.addCleanup(shutil.rmtree, folder, True)
        store = launchd.ResultStore(folder / "gone" / "last-result.json")     # as on a full launch file system
        store.store({"session": "s1", "reason": "exited"})
        self.assertEqual(store.current()["reason"], "exited")
        store.acknowledge()
        self.assertTrue(store.current()["acknowledged"])

    def test_an_unexpected_failure_of_a_capture_is_that_captures_failure(self):
        h, sid = self.start()
        with unittest.mock.patch.object(session_saves, "unit_check", side_effect=RuntimeError("check broke")):
            self.write(h, "save-0000.sav", directory_saves.SLOT)
            h.advance(0.5)
            self.assertEqual(h.m.state, "running")
            self.assertEqual(h.m.sync.last_error["code"], "save_failed")
            self.write(h, "save-0000.sav", directory_saves.SLOT)
            h.runner.finish(sid, code=0)
            h.advance(0.5)
            h.pump()
        self.assertEqual(h.m.state, "idle", "the session ends without waiting for the save deadline")
        self.assertFalse(h.result()["saves"]["ok"])
        self.assertIn("La última partida no se guardó", h.result()["saves"]["message"])

    def test_text_that_cannot_be_encoded_does_not_keep_a_message_from_the_shell(self):
        ours, theirs = socket.socketpair()
        self.addCleanup(ours.close)
        self.addCleanup(theirs.close)
        server = launchd.Server(Path("unused"), None)
        server.clients[ours] = None
        server.broadcast({"type": "session", "title": "half a pair: \ud83d"})
        theirs.settimeout(2)
        self.assertEqual(json.loads(theirs.recv(4096))["type"], "session")
        self.assertIn(ours, server.clients)


if __name__ == "__main__":
    unittest.main()

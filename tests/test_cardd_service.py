"""mun-cardd as it runs: the real `main()`, its sockets, its queue and its
loop, with only the platform replaced (no udev, no mounts, no root).

What is checked here is that the loop outlives its work: a line that is not
a request, a request whose handling fails, a worker thread or a scheduled
callback that raises are each that one piece's failure, answered and logged,
and the service goes on serving the card and the session it has."""

import json
import socket
import time
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(ROOT / "services" / "mun-cardd"))
sys.path.insert(0, str(ROOT / "tools" / "mun-card"))

import cardd  # noqa: E402
from test_cardd import RealDirMounter, game_info  # noqa: E402


class BrokenReaderMounter(RealDirMounter):
    """Mounts as RealDirMounter does, except a device named `vdx`, for which
    the platform fails in a way the service does not expect."""

    def mount(self, card, path):
        if card.device == "vdx":
            raise RuntimeError("the platform failed in an unforeseen way")
        return super().mount(card, path)


class RunningService:
    """`cardd.main()` on a thread, with temporary sockets. `devices` is what
    a rescan finds; `udev` delivers an event as the monitor would."""

    def __init__(self, test, devices=(("vdc", "NPT-game", "/dev/vdc"),), monitor_fails=False):
        self.tmp = Path(tempfile.mkdtemp(prefix="cardd-"))
        test.addCleanup(__import__("shutil").rmtree, self.tmp, True)
        self.control = self.tmp / "control.sock"
        self.devices = list(devices)
        self.logs, self.handlers, self.udev = [], {}, None
        self.mounter = BrokenReaderMounter(self.tmp / "cards")
        (self.tmp / "launch").mkdir()

        real_monitor = cardd.start_udev_monitor

        def monitor(callback):
            if monitor_fails:
                # The service's own start of the monitor, on a system whose netlink
                # monitor cannot be opened: no events, only the device scans.
                with patch.dict(sys.modules, {"pyudev": failing_pyudev()}):
                    self.udev = real_monitor(callback) or False
                return None
            self.udev = callback
        for p in (patch.object(cardd, "CONTROL_SOCKET_PATH", self.control),
                  patch.object(cardd, "SHAPE_ROOT", self.tmp / "shape"),
                  patch.object(cardd, "LAUNCH_ROOT_PREFIX", str(self.tmp / "launch") + "/"),
                  patch.object(cardd, "Mounter", lambda root: self.mounter),
                  patch.object(cardd, "validate_mount", lambda mount: game_info()),
                  patch.object(cardd, "enumerate_devices", lambda: list(self.devices)),
                  patch.object(cardd, "start_udev_monitor", monitor),
                  patch.object(cardd, "log", self.logs.append),
                  # Signals belong to the main thread; the loop is stopped through its own handler.
                  patch.object(cardd.signal, "signal", lambda number, handler: self.handlers.__setitem__(number, handler))):
            p.start(); test.addCleanup(p.stop)
        self.result = []
        self.thread = threading.Thread(target=self.run, name="cardd-main", daemon=True)
        self.thread.start()
        test.addCleanup(self.stop)
        waited = threading.Event()
        for _ in range(500):
            # The control socket exists before the udev monitor is started:
            # events can be delivered only once main() has handed over its callback.
            if self.control.exists() and self.udev is not None and (not self.devices or self.card()):
                return
            if not self.thread.is_alive():
                break
            waited.wait(0.01)
        raise AssertionError(f"the service did not start: {self.result} {self.logs}")

    def run(self):
        try:
            self.result.append(cardd.main(["--socket", str(self.tmp / "cardd.sock"),
                                           "--mount-root", str(self.tmp / "mounts"), "--rescan", "0.2"]))
        except BaseException as exc:      # noqa: BLE001 - the defect under test: the loop ended
            self.result.append(exc)

    def stop(self):
        if self.thread.is_alive() and cardd.signal.SIGTERM in self.handlers:
            self.handlers[cardd.signal.SIGTERM](cardd.signal.SIGTERM, None)
        self.thread.join(5)

    def card(self):
        """The valid card, as a new client of the event socket is told."""
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(5)
            sock.connect(str(self.tmp / "cardd.sock"))
            data = b""
            while not data.endswith(b"\n"):
                data += sock.recv(1 << 16)
        # The first line is the snapshot a new client is told; an event may
        # follow it in the same read.
        cards = [c for c in json.loads(data.split(b"\n", 1)[0].decode("utf-8"))["cards"] if c["state"] == "valid"]
        return cards[0] if cards else None

    def connect(self):
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(5)
        deadline = time.monotonic() + 5
        while True:
            try:
                sock.connect(str(self.control))
                return sock
            except (ConnectionRefusedError, BlockingIOError):
                # The control socket's queue is short and full for a moment:
                # refused on macOS, "try again" on Linux.
                if time.monotonic() > deadline:
                    raise
                time.sleep(0.01)

    @staticmethod
    def exchange(sock, line):
        """Send one line (bytes, or a request to serialise as the launcher does) and read one reply."""
        sock.sendall((line if isinstance(line, bytes) else json.dumps(line).encode("utf-8")) + b"\n")
        data = b""
        while b"\n" not in data:
            chunk = sock.recv(1 << 16)
            if not chunk:
                raise AssertionError(f"the service closed the connection without answering {line[:60]!r}")
            data += chunk
        return json.loads(data.decode("utf-8"))            # strict UTF-8, one line

    def ask(self, line):
        with self.connect() as sock:
            return self.exchange(sock, line)

    def save_request(self, **over):
        card = self.card()
        request = {"type": "save", "slot": card["slot"], "insertion": card["insertion"], "serial": card["serial"],
                   "version": "0.1.0", "game": "mun.collect", "session": "s1", "schema": 1, "payload": {"x": 1}}
        request.update(over)
        return request

    def tracebacks(self):
        return [entry for entry in self.logs if "Traceback (most recent call last)" in entry]

    def assert_serving(self, test):
        """Still the same service: the loop runs, the card is the same insertion, a save is written."""
        test.assertTrue(self.thread.is_alive(), f"the service ended: {self.result}")
        reply = self.ask(self.save_request())
        test.assertTrue(reply.get("ok"), reply)


class ServiceLoopTests(unittest.TestCase):
    def test_an_ordinary_session_saves_and_releases_through_the_real_loop(self):
        service = RunningService(self)
        insertion = service.card()["insertion"]
        reply = service.ask(service.save_request(payload={"level": 3, "name": "ñ"}))
        self.assertEqual((reply["type"], reply["ok"], reply["session"]), ("saved", True, "s1"))
        saved = json.loads((service.tmp / "cards" / "c1" / "saves" / "mun.collect" / "save.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["payload"], {"level": 3, "name": "ñ"})
        self.assertEqual(service.card()["insertion"], insertion)
        self.assertTrue(service.ask({"type": "release", "serial": "NPT-game"})["ok"])
        self.assertEqual(service.tracebacks(), [])
        service.stop()
        self.assertEqual(service.result, [0])

    def test_a_save_of_text_outside_ascii_goes_from_the_launcher_to_the_card(self):
        # The launcher's own forwarding (card_link.stage_via_cardd) against the
        # real service: 64 KiB of accented text is a save within its bound.
        sys.path.insert(0, str(ROOT / "services" / "mun-launchd"))
        import card_link
        service = RunningService(self)
        service.card()
        data = {"name": "é" * 32000}
        replies = []
        with patch.object(card_link, "CARDD_CONTROL", service.control):
            card_link.stage_via_cardd(service.save_request(payload=data), replies.append)
            deadline = time.monotonic() + 20
            while not replies and time.monotonic() < deadline:
                time.sleep(0.02)
        self.assertEqual((replies[0]["ok"], replies[0].get("error")), (True, None))
        saved = json.loads((service.tmp / "cards" / "c1" / "saves" / "mun.collect" / "save.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["payload"], data)
        self.assertEqual(service.tracebacks(), [])

    def test_a_question_about_a_session_s_save_is_answered_on_the_socket(self):
        # Asked of a card whose game keeps one save object: the question is
        # taken and refused as about directory saves, which it alone asks of.
        service = RunningService(self)
        card = service.card()
        reply = service.ask({"type": "save_state", "slot": card["slot"], "insertion": card["insertion"],
                             "serial": card["serial"], "version": "0.1.0", "game": "mun.collect", "session": "s1"})
        self.assertEqual((reply["type"], reply["session"], reply["ok"], reply["error"]["code"]),
                         ("save_state", "s1", False, "save_invalid"))
        service.assert_serving(self)

    def test_lines_that_are_not_a_request_are_answered_and_the_service_goes_on(self):
        service = RunningService(self)
        insertion = service.card()["insertion"]
        lines = [b"1", b"[]", b'"save"', b"null", b"true", b"3.5", b"{", b"\xff\xfe\x00", b"",
                 b"[" * 60000,                      # deeper than the JSON parser goes
                 b'{"type": 5}', b'{"type": ["stage"]}', b'{"type": {"save": 1}}']
        with service.connect() as sock:              # one connection: each line gets its answer
            for line in lines:
                reply = service.exchange(sock, line)
                self.assertEqual((reply["type"], reply["error"]["code"]), ("error", "bad_request"), line[:40])
            self.assertEqual(service.exchange(sock, {"type": "release", "serial": "NPT-none"}),
                             {"type": "released", "ok": True, "detail": "no such card"})
        for line in lines:                           # and as the only line of a connection
            self.assertEqual(service.ask(line)["error"]["code"], "bad_request", line[:40])
        service.assert_serving(self)
        self.assertEqual(service.card()["insertion"], insertion, "not restarted: the session's card is the same insertion")
        self.assertEqual(service.tracebacks(), [], "a line that is not a request is not an internal error")

    def test_a_save_with_text_utf8_cannot_carry_is_refused_on_the_wire(self):
        service = RunningService(self)
        request = service.save_request(payload={"n": "\ud800"}, session="s\ud800")
        wire = json.dumps(request).encode("ascii")             # as the launcher forwards it: the escape, in ASCII
        self.assertIn(b'"\\ud800"', wire)
        reply = service.ask(wire)
        self.assertEqual((reply["type"], reply["ok"], reply["error"]["code"]), ("saved", False, "save_invalid"))
        self.assertEqual(reply["session"], "s?")
        service.assert_serving(self)
        self.assertEqual(service.tracebacks(), [])

    def test_a_request_whose_handling_fails_is_answered_with_an_error(self):
        service = RunningService(self)
        for kind, answer in (("release", "released"), ("save", "saved"), ("stage", "staged")):
            with self.subTest(request=kind), service.connect() as sock, \
                    patch.object(cardd.CardManager, kind, side_effect=RuntimeError("an unforeseen failure")):
                before = len(service.tracebacks())
                reply = service.exchange(sock, {"type": kind, "serial": "NPT-game", "session": "s7"})
                self.assertEqual((reply["type"], reply["ok"], reply["error"]["code"]), (answer, False, "internal_error"))
                self.assertEqual(reply.get("session"), "s7")
                logged = service.tracebacks()[before:]
                self.assertEqual(len(logged), 1, "logged once")
                self.assertIn("RuntimeError: an unforeseen failure", logged[0])
                # The same connection is still served.
                self.assertEqual(service.exchange(sock, b"[]")["error"]["code"], "bad_request")
        service.assert_serving(self)

    def test_a_save_worker_that_fails_unexpectedly_answers_and_frees_the_card(self):
        service = RunningService(self)
        with patch.object(cardd, "_write_save", side_effect=RuntimeError("an unforeseen failure")):
            reply = service.ask(service.save_request())
        self.assertEqual((reply["type"], reply["ok"], reply["error"]["code"]), ("saved", False, "write_failed"))
        self.assertEqual(reply["session"], "s1")
        logged = service.tracebacks()
        self.assertEqual(len(logged), 1); self.assertIn("RuntimeError: an unforeseen failure", logged[0])
        # Not left "saving": the next save is written, and a safe release is not kept waiting.
        service.assert_serving(self)
        self.assertTrue(service.ask({"type": "release", "serial": "NPT-game"})["ok"])

    def test_a_stage_worker_that_fails_unexpectedly_answers(self):
        service = RunningService(self)
        card = service.card()
        dest = service.tmp / "launch" / "s1"; (dest / "work").mkdir(parents=True)
        request = {"type": "stage", "slot": card["slot"], "insertion": card["insertion"], "serial": card["serial"],
                   "version": "0.1.0", "session": "s1", "dest": str(dest)}
        with patch.object(cardd, "_copy_save_out", side_effect=RuntimeError("an unforeseen failure")):
            reply = service.ask(request)
        self.assertEqual((reply["type"], reply["ok"], reply["error"]["code"]), ("staged", False, "stage_failed"))
        self.assertEqual(reply["session"], "s1")
        self.assertEqual(len(service.tracebacks()), 1)
        (dest / "game").unlink()
        reply = service.ask(request)                 # the valid case: the same request, staged
        self.assertTrue(reply["ok"], reply); self.assertEqual(reply["save"], {"present": False})
        service.assert_serving(self)

    def test_a_scheduled_callback_that_raises_does_not_end_the_loop(self):
        service = RunningService(self, devices=())
        service.udev("add", "vdx", "NPT-broken", "/dev/vdx")        # its mount fails in an unforeseen way
        service.udev("add", "vdc", "NPT-game", "/dev/vdc")          # scheduled behind it
        waited = threading.Event()
        for _ in range(500):
            if service.tracebacks():
                break
            waited.wait(0.01)
        logged = service.tracebacks()
        self.assertEqual(len(logged), 1, "logged once")
        self.assertIn("RuntimeError: the platform failed in an unforeseen way", logged[0])
        self.assertTrue(service.thread.is_alive(), f"the service ended: {service.result}")
        # The loop still answers, timers and rescans still run, and the service stops when told.
        self.assertEqual(service.ask({"type": "release", "serial": "NPT-none"})["ok"], True)
        waited.wait(0.5)
        self.assertEqual(len(service.tracebacks()), 1, "a rescan does not meet the same failure again")
        service.stop()
        self.assertEqual(service.result, [0])

    def test_a_rescan_that_raises_does_not_end_the_loop(self):
        service = RunningService(self)
        boom = patch.object(cardd, "enumerate_devices", side_effect=RuntimeError("sysfs failed in an unforeseen way"))
        boom.start()
        try:
            waited = threading.Event()
            for _ in range(500):
                if service.tracebacks():
                    break
                waited.wait(0.01)
            self.assertIn("RuntimeError: sysfs failed in an unforeseen way", service.tracebacks()[0])
        finally:
            boom.stop()
        service.assert_serving(self)


class FakeNetlinkMonitor:
    """pyudev's Monitor as the kernel feeds it: an event emitted before the
    monitor is started is never received (udev_monitor_enable_receiving)."""

    def __init__(self):
        self.started = False
        self.queue = []
        self.ready = threading.Condition()

    def filter_by(self, subsystem, device_type):
        pass

    def start(self):
        self.started = True

    def emit(self, action, name):
        with self.ready:
            if self.started:
                self.queue.append(type("Device", (), {"action": action, "sys_name": name, "device_node": f"/dev/{name}"}))
                self.ready.notify()

    def finish(self):
        with self.ready:
            self.queue.append(None)   # end iter(monitor.poll, None)
            self.ready.notify()

    def poll(self, timeout=None):
        with self.ready:
            self.start()   # as pyudev's poll() does
            self.ready.wait_for(lambda: self.queue)
            return self.queue.pop(0)


def failing_pyudev():
    """A pyudev whose netlink monitor cannot be started."""
    monitor = FakeNetlinkMonitor()

    def start():
        raise OSError("monitor unavailable")
    monitor.start = start
    return type("pyudev", (), {"Context": staticmethod(lambda: None),
                               "Monitor": type("Monitor", (), {"from_netlink": staticmethod(lambda context: monitor)})})


class UdevMonitorTests(unittest.TestCase):
    def test_the_monitor_listens_before_it_is_handed_back(self):
        # main() runs the first scan right after this returns: an insertion between the two must reach the
        # service at once, not at the next rescan. The thread is held off its first poll, as a busy start may.
        monitor = FakeNetlinkMonitor()
        fake = type("pyudev", (), {"Context": staticmethod(lambda: None),
                                   "Monitor": type("Monitor", (), {"from_netlink": staticmethod(lambda context: monitor)})})
        seen, held = [], threading.Event()
        real_thread = threading.Thread

        def thread(target, **kwargs):
            def late():
                held.wait(5)
                target()
            return real_thread(target=late, **kwargs)
        with patch.dict(sys.modules, {"pyudev": fake}), patch.object(cardd.threading, "Thread", thread), \
                patch.object(cardd, "card_serial", lambda name: f"NPT-{name}"):
            worker = cardd.start_udev_monitor(lambda *event: seen.append(event))
            self.assertIsNotNone(worker)
            monitor.emit("add", "sdz")          # after the first scan, before the thread's first poll
            monitor.finish()
            held.set()
            worker.join(5)
            self.assertFalse(worker.is_alive())
        self.assertEqual(seen, [("add", "sdz", "NPT-sdz", "/dev/sdz")])

    def test_a_monitor_that_cannot_start_leaves_the_device_scans_available(self):
        monitor, lines = FakeNetlinkMonitor(), []
        fake = type("pyudev", (), {"Context": staticmethod(lambda: None),
                                   "Monitor": type("Monitor", (), {"from_netlink": staticmethod(lambda context: monitor)})})
        with patch.dict(sys.modules, {"pyudev": fake}), patch.object(cardd, "log", lines.append), \
                patch.object(monitor, "start", side_effect=OSError("monitor unavailable")):
            self.assertIsNone(cardd.start_udev_monitor(lambda *event: self.fail(str(event))))
        self.assertEqual(len(lines), 1)
        self.assertIn("monitor unavailable", lines[0])

    def test_without_a_monitor_the_first_scan_and_the_rescans_still_find_cards(self):
        # The real loop with the monitor refused: the card present at start comes from the first scan
        # (RunningService waits for it), and a card put in later from a periodic rescan.
        service = RunningService(self, monitor_fails=True)
        self.assertFalse(service.udev, "no monitor was handed back")
        self.assertTrue(any("monitor unavailable" in line for line in service.logs), service.logs)
        self.assertEqual(service.card()["serial"], "NPT-game")
        service.devices[:] = [("vdd", "NPT-later", "/dev/vdd")]   # the first one out, another in
        deadline = time.monotonic() + 5
        while (service.card() or {}).get("serial") != "NPT-later" and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertEqual((service.card() or {}).get("serial"), "NPT-later")
        self.assertEqual(service.tracebacks(), [])


if __name__ == "__main__":
    unittest.main()

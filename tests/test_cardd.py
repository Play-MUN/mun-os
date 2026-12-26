"""State-machine tests for mun-cardd with injected platform pieces (no udev, no root)."""

import hashlib
import shutil
import sys
from unittest.mock import Mock, patch
import os
import json
import stat as statmod
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "mun-cardd"))
sys.path.insert(0, str(ROOT / "tools" / "mun-card"))

import cardd  # noqa: E402
import card_saves  # noqa: E402
import card_wire  # noqa: E402
from mun_card.errors import CardError  # noqa: E402


def popen_from(run):
    """A stand-in for subprocess.Popen answering as `run` (a stand-in for
    subprocess.run) does: the service starts mount commands with Popen, to
    keep one that does not end within its bound."""
    class Command:
        def __init__(self, argv, **kwargs):
            result = run(argv, **kwargs)
            self.returncode, self.output = result.returncode, (result.stdout, result.stderr)

        def communicate(self, timeout=None):
            return self.output

        def poll(self):
            return self.returncode

        def wait(self, timeout=None):
            return self.returncode
    return Command


class FakeMounter:
    def __init__(self, fail_for=()):
        self.mounted = {}
        self.fail_for = set(fail_for)
        self.log = []

    def device_path(self, device):
        return f"/dev/{device}"

    # Nothing is ever left running, and the kernel's table is not consulted:
    # unknown, so closing a card remounts it, as the service does then.
    def settled(self, target):
        return True

    def read_only(self, target):
        return None

    def mount(self, card, path):
        if card.device in self.fail_for:
            raise CardError("image_needs_recovery", "El sistema de archivos necesita recuperación y no se monta")
        if card.device == "vanish":
            raise FileNotFoundError(2, "No such file or directory", path)
        target = f"/run/test/{card.slot}"
        self.mounted[card.slot] = target
        self.log.append(("mount", card.slot))
        return target

    fail_strict_unmount = False

    def unmount(self, card, strict=False):
        if card.mount:
            if strict and self.fail_strict_unmount:
                self.log.append(("umount-failed", card.slot))
                raise CardError("unmount_failed", "No se pudo desmontar la tarjeta de forma segura", "target is busy")
            self.mounted.pop(card.slot, None)
            self.log.append(("umount", card.slot))
            card.mount = None

    # The kernel refuses a remount to read-only while a file removed from the
    # card is still open (docs/saves.md); tests turn this on and off.
    refuse_read_only = False

    def remount(self, card, rw):
        if not card.mount:
            raise CardError("card_removed", "La tarjeta ya no está montada")
        if not rw and self.refuse_read_only:
            self.log.append(("remount-refused", card.slot, "ro"))
            raise CardError("sync_failed", "No se pudo cambiar el modo de la tarjeta",
                            f"mount: {card.mount}: mount point is busy.")
        self.log.append(("remount", card.slot, "rw" if rw else "ro"))


class Harness:
    """Drives CardManager synchronously: scheduled callbacks run when `pump()` is called."""

    def __init__(self, mounter=None, validator=None):
        self.events = []
        self.pending = []
        self.validation_gate = threading.Event()
        self.validation_gate.set()
        self.validator_calls = 0

        def default_validator(mount):
            self.validator_calls += 1
            self.validation_gate.wait(5)
            return {"id": "mun.testcard", "title": "MUN Test Card", "version": "0.1.0", "kind": "test",
                    "arch": "aarch64", "profile": "linux-arm64-v0", "root": "content", "entry": None,
                    "cover": "cover.png", "saves": "saves", "runnable": False, "schema": 1}
        self.mounter = mounter or FakeMounter()
        self.manager = cardd.CardManager(self.mounter, validator or default_validator,
                                         self.events.append, self.pending.append)

    def pump(self, timeout=5.0):
        """Wait for worker threads to schedule, then run scheduled callbacks."""
        deadline = threading.Event()
        for _ in range(int(timeout * 100)):
            if self.pending:
                break
            deadline.wait(0.01)
        while self.pending:
            fn = self.pending.pop(0)
            fn()

    def states(self):
        return [(e["card"]["slot"], e["card"]["state"], e["card"]["active"]) for e in self.events if e["type"] == "card"]


class NoProcessMounter(FakeMounter):
    """A mount that cannot start its process while `lacking` holds the device, as the
    service's task limit makes it (Mounter._run raises Unstarted); `broken` mounts run and fail."""

    def __init__(self):
        super().__init__()
        self.lacking, self.broken, self.attempts = set(), set(), []

    def mount(self, card, path):
        self.attempts.append(card.device)
        if card.device in self.lacking:
            raise cardd.Unstarted("mount_failed", "No se pudo montar la tarjeta en solo lectura",
                                  "mount no pudo empezar: [Errno 11] Resource temporarily unavailable")
        if card.device in self.broken:
            raise CardError("mount_failed", "No se pudo montar la tarjeta en solo lectura", "wrong fs type")
        return super().mount(card, path)


class RefusedForWantOfAProcessTests(unittest.TestCase):
    """A card refused only because its mount could not start a process is read again at a rescan,
    silently until a mount starts, and never keeps another card waiting: it never mounted."""

    def setUp(self):
        self.mounter = NoProcessMounter()
        self.h = Harness(self.mounter)
        self.lines = []
        patcher = patch.object(cardd, "log", self.lines.append)
        patcher.start()
        self.addCleanup(patcher.stop)

    def insert(self, device, serial, reads=False):
        # `reads`: the card is mounted and its validation worker schedules its result.
        self.h.manager.device_added(device, serial, f"/dev/{device}")
        self.h.pump(5 if reads else 0.05)
        return self.h.manager.cards[device]

    def refusals(self):
        return [line for line in self.lines if "refused" in line]

    def test_a_card_refused_for_want_of_a_process_is_read_once_processes_are_free(self):
        self.mounter.lacking.add("vdc")
        card = self.insert("vdc", "NPT-a")
        self.assertEqual((card.state, card.error["code"], card.retry), ("invalid", "mount_failed", True))
        told, logged = len(self.h.events), len(self.refusals())
        for _ in range(3):                                    # rescans while processes still lack
            self.h.manager.retry_refused(); self.h.pump(0.05)
        self.assertEqual(self.mounter.attempts, ["vdc"] * 4)
        self.assertEqual((len(self.h.events), len(self.refusals())), (told, logged), "no flicker, no repeated line")
        self.mounter.lacking.clear()
        self.h.manager.retry_refused(); self.h.pump()
        self.assertEqual((card.state, card.active, card.retry, card.error), ("valid", True, False, None))
        self.assertEqual(self.h.states()[-2:], [(card.slot, "reading", True), (card.slot, "valid", True)])

    def test_a_promoted_waiting_card_refused_for_want_of_a_process_is_read_again(self):
        first = self.insert("vdc", "NPT-a", reads=True)
        self.mounter.lacking.add("vdd")
        second = self.insert("vdd", "NPT-b")
        self.assertEqual(second.state, "waiting")
        self.h.manager.device_removed("vdc"); self.h.pump(0.05)   # the second is promoted, and cannot mount
        self.assertEqual((second.state, second.retry), ("invalid", True))
        self.mounter.lacking.clear()
        self.h.manager.retry_refused(); self.h.pump()
        self.assertEqual(second.state, "valid")
        self.assertNotIn("vdc", self.h.manager.cards, first.slot)

    def test_a_mount_that_ran_and_failed_or_an_invalid_card_is_not_tried_again(self):
        self.mounter.broken.add("vdc")
        broken = self.insert("vdc", "NPT-a")
        self.assertEqual((broken.state, broken.retry), ("invalid", False))
        self.h.manager.retry_refused(); self.h.pump(0.05)
        self.assertEqual(self.mounter.attempts, ["vdc"])
        self.h.manager.device_removed("vdc"); self.h.pump(0.05)
        invalid = Harness(NoProcessMounter(), validator=lambda mount: (_ for _ in ()).throw(
            CardError("manifest_syntax", "El manifiesto no es TOML válido")))
        invalid.manager.device_added("vde", "NPT-c", "/dev/vde"); invalid.pump()
        card = invalid.manager.cards["vde"]
        self.assertEqual((card.state, card.retry), ("invalid", False))
        invalid.manager.retry_refused(); invalid.pump(0.05)
        self.assertEqual(invalid.mounter.attempts, ["vde"])

    def test_a_new_card_goes_ahead_of_a_card_that_could_not_start_and_that_one_waits(self):
        self.mounter.lacking.add("vdc")
        refused = self.insert("vdc", "NPT-a")
        newer = self.insert("vdd", "NPT-b", reads=True)       # processes free for the newer one
        self.assertEqual((newer.state, newer.active), ("valid", True))
        self.assertEqual((refused.state, refused.active, refused.retry), ("waiting", False, False))
        self.assertEqual([c.slot for c in self.h.manager.cards.values() if c.active], [newer.slot], "one active card")
        self.mounter.lacking.clear()
        self.h.manager.retry_refused(); self.h.pump(0.05)     # the newer holds the console: nothing happens
        self.assertEqual(refused.state, "waiting")
        self.h.manager.device_removed("vdd"); self.h.pump()
        self.assertEqual((refused.state, refused.active), ("valid", True))

    def test_a_refused_card_taken_out_while_it_waits_for_a_process_is_simply_gone(self):
        self.mounter.lacking.add("vdc")
        self.insert("vdc", "NPT-a")
        self.h.manager.device_removed("vdc"); self.h.pump(0.05)
        self.h.manager.retry_refused(); self.h.pump(0.05)
        self.assertEqual((self.h.manager.cards, self.mounter.attempts), ({}, ["vdc"]))


class CardManagerTests(unittest.TestCase):
    def test_insert_validate_remove(self):
        h = Harness()
        h.manager.device_added("vdc", "NPT-card01", "/dev/vdc")
        h.pump()
        self.assertEqual(h.states(), [("c1", "reading", True), ("c1", "valid", True)])
        valid = [e for e in h.events if e["type"] == "card"][-1]["card"]
        self.assertEqual(valid["info"]["title"], "MUN Test Card")
        self.assertNotIn("cover_path", valid, "mounts are private to the service; no paths cross the socket")
        h.manager.device_removed("vdc")
        self.assertEqual(h.events[-1]["type"], "removed")
        self.assertEqual(h.mounter.log, [("mount", "c1"), ("umount", "c1")])
        self.assertEqual(h.manager.snapshot()["cards"], [])

    def test_ignores_non_lab_devices(self):
        h = Harness()
        h.manager.device_added("vda", "NEPTUNE-SYSTEM", "/dev/vda")   # a system disk named before MUN
        h.manager.device_added("vdb", "MUN-SYSTEM", "/dev/vdb")       # a MUN OS image guest
        h.manager.device_added("vdd", "", "/dev/vdd")
        self.assertEqual(h.events, [])
        self.assertEqual(h.mounter.log, [])

    def test_reinsertion_gets_a_new_slot_and_fresh_validation(self):
        h = Harness()
        h.manager.device_added("vdc", "NPT-card01", "/dev/vdc"); h.pump()
        h.manager.device_removed("vdc")
        h.manager.device_added("vdc", "NPT-card01", "/dev/vdc"); h.pump()
        self.assertEqual(h.states()[-1], ("c2", "valid", True))
        self.assertEqual(h.validator_calls, 2)

    def test_removal_during_validation_discards_stale_result(self):
        h = Harness()
        h.validation_gate.clear()          # validator blocks
        h.manager.device_added("vdc", "NPT-card01", "/dev/vdc")
        self.assertEqual(h.states(), [("c1", "reading", True)])
        h.manager.device_removed("vdc")    # removed while the worker is still busy
        h.validation_gate.set()
        h.pump()
        self.assertEqual([e["type"] for e in h.events], ["card", "removed"], "no valid event after removal")
        self.assertEqual(h.mounter.mounted, {})

    def test_invalid_card_is_reported_and_unmounted(self):
        def bad_validator(mount):
            raise CardError("arch_unsupported", "La arquitectura del contenido no es compatible", "x86_64")
        h = Harness(validator=bad_validator)
        h.manager.device_added("vdc", "NPT-bad", "/dev/vdc"); h.pump()
        self.assertEqual(h.states()[-1], ("c1", "invalid", True))
        self.assertEqual(h.events[-1]["card"]["error"]["code"], "arch_unsupported")
        self.assertEqual(h.mounter.mounted, {})

    def test_unmountable_image_is_invalid_without_worker(self):
        h = Harness(mounter=FakeMounter(fail_for={"vdc"}))
        h.manager.device_added("vdc", "NPT-dirty", "/dev/vdc")
        self.assertEqual(h.states()[-1], ("c1", "invalid", True))
        self.assertEqual(h.events[-1]["card"]["error"]["code"], "image_needs_recovery")

    def test_device_vanishing_before_mount_is_an_invalid_card_not_a_crash(self):
        h = Harness()
        h.manager.device_added("vanish", "NPT-gone", "/dev/vanish")
        self.assertEqual(h.states()[-1], ("c1", "invalid", True))
        self.assertEqual(h.events[-1]["card"]["error"]["code"], "source_unreadable")

    def test_second_card_waits_then_is_promoted_on_removal(self):
        h = Harness()
        h.manager.device_added("vdc", "NPT-one", "/dev/vdc"); h.pump()
        h.manager.device_added("vdd", "NPT-two", "/dev/vdd")
        self.assertEqual(h.states()[-1], ("c2", "waiting", False))
        self.assertEqual(h.events[-1]["card"]["error"]["code"], "another_card_active")
        self.assertEqual(h.mounter.log, [("mount", "c1")], "waiting card must not be mounted")
        h.manager.device_removed("vdc")
        h.pump()
        self.assertEqual(h.states()[-2:], [("c2", "reading", True), ("c2", "valid", True)])
        snap = h.manager.snapshot()
        self.assertEqual([(c["slot"], c["active"]) for c in snap["cards"]], [("c2", True)])

    def test_removing_waiting_card_does_not_disturb_active(self):
        h = Harness()
        h.manager.device_added("vdc", "NPT-one", "/dev/vdc"); h.pump()
        h.manager.device_added("vdd", "NPT-two", "/dev/vdd")
        h.manager.device_removed("vdd")
        removed = dict(h.events[-1]); removed.pop("insertion")
        self.assertEqual(removed, {"type": "removed", "slot": "c2", "device": "vdd", "serial": "NPT-two"})
        self.assertEqual(h.manager.snapshot()["cards"][0]["state"], "valid")

    def test_snapshot_carries_protocol_and_reader_state(self):
        h = Harness()
        snap = h.manager.snapshot()
        self.assertEqual((snap["type"], snap["protocol"], snap["reader"], snap["cards"]), ("snapshot", 1, "ready", []))

    def test_internal_validator_crash_becomes_visible_error(self):
        def crash(mount):
            raise RuntimeError("boom")
        h = Harness(validator=crash)
        h.manager.device_added("vdc", "NPT-x", "/dev/vdc"); h.pump()
        self.assertEqual(h.events[-1]["card"]["error"]["code"], "internal_error")


class InsertionIdentityTests(unittest.TestCase):
    """R2: every insertion carries a token that a slot number or serial cannot replace."""

    def game_validator(self, mount):
        return {"id": "mun.collect", "title": "MUN Collect", "version": "0.1.0", "kind": "game", "arch": "aarch64",
                "profile": "linux-arm64-v0", "root": "content", "entry": "content/mun-collect", "cover": None,
                "saves": "saves", "runnable": True, "schema": 1}

    def test_insertion_token_is_published_and_changes_on_reinsertion(self):
        h = Harness()
        h.manager.device_added("vdc", "NPT-card01", "/dev/vdc"); h.pump()
        first = h.manager.snapshot()["cards"][0]
        self.assertEqual(len(first["insertion"]), 16)
        h.manager.device_removed("vdc")
        self.assertEqual(h.events[-1]["insertion"], first["insertion"], "removal names the insertion that ended")
        h.manager.device_added("vdc", "NPT-card01", "/dev/vdc"); h.pump()
        second = h.manager.snapshot()["cards"][0]
        self.assertEqual((first["serial"], second["serial"]), ("NPT-card01", "NPT-card01"))
        self.assertNotEqual(first["insertion"], second["insertion"])
        other = Harness(); other.manager.device_added("vdc", "NPT-card01", "/dev/vdc"); other.pump()
        self.assertNotEqual(other.manager.snapshot()["cards"][0]["insertion"], second["insertion"],
                            "a restarted service reuses c1 but never an insertion token")

    def test_stage_rejects_a_request_for_another_insertion(self):
        h = Harness(validator=self.game_validator)
        h.manager.device_added("vdc", "NPT-game", "/dev/vdc"); h.pump()
        card = h.manager.snapshot()["cards"][0]
        replies = []
        base = {"type": "stage", "slot": "c1", "serial": "NPT-game", "version": "0.1.0", "session": "s1", "dest": "/nowhere"}
        h.manager.stage(dict(base, insertion="stale-token"), replies.append)
        self.assertEqual(replies[-1]["error"]["code"], "card_mismatch")
        h.manager.stage(dict(base, insertion=card["insertion"]), replies.append)
        self.assertEqual(replies[-1]["error"]["code"], "bad_destination", "the right insertion passes the identity check")


class TransportTests(unittest.TestCase):
    """R3: large legal frames survive slow readers; oversize lines are handled explicitly."""

    def big_snapshot(self, cover_bytes=800 * 1024):
        import base64
        cover = base64.b64encode(b"\x89PNG" + bytes(range(256)) * (cover_bytes // 256)).decode("ascii")
        return {"type": "snapshot", "protocol": 1, "reader": "ready",
                "cards": [{"slot": "c1", "insertion": "abc", "serial": "NPT-big", "state": "valid", "active": True,
                           "info": {"id": "mun.big", "title": "Big", "version": "0.1.0", "kind": "test", "cover_data": cover},
                           "error": None}]}

    def pair(self):
        import socket
        a, b = socket.socketpair()
        a.setblocking(False)
        a.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 8192)
        b.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 8192)
        self.addCleanup(a.close); self.addCleanup(b.close)
        return a, b

    def test_partial_write_is_queued_not_dropped_and_completes_when_drained(self):
        import json, selectors
        server = card_wire.Server(Path("/nonexistent.sock"), "nobody", log=cardd.log)
        sel = selectors.DefaultSelector(); server.selector = sel
        a, b = self.pair()
        server.clients.append(a); sel.register(a, selectors.EVENT_READ, "client")
        server._send(a, self.big_snapshot())          # peer is not reading yet
        self.assertIn(a, server.clients, "backpressure is not a dead client")
        self.assertGreater(len(server.outbox.pending[a]), 0)
        self.assertTrue(sel.get_key(a).events & selectors.EVENT_WRITE, "asks to be woken when writable")
        received = bytearray()
        for _ in range(100000):
            try:
                chunk = b.recv(65536)
            except BlockingIOError:
                chunk = b""
            received += chunk
            server.on_event(a, selectors.EVENT_WRITE)
            if not server.outbox.pending.get(a) and received.endswith(b"\n"):
                break
        self.assertEqual(sel.get_key(a).events, selectors.EVENT_READ, "write interest cleared once drained")
        line, _, rest = bytes(received).partition(b"\n")
        self.assertEqual(rest, b"")
        self.assertEqual(json.loads(line)["cards"][0]["info"]["cover_data"], self.big_snapshot()["cards"][0]["info"]["cover_data"])
        self.assertGreater(len(line), 1 << 20, "a legal cover produces a line over 1 MiB")
        self.assertLessEqual(len(line) + 1, card_wire.MAX_FRAME_BYTES)

    def test_client_that_never_reads_is_dropped_at_the_outbox_limit(self):
        server = card_wire.Server(Path("/nonexistent.sock"), "nobody", log=cardd.log)
        server.outbox.limit = 3 * 1024 * 1024
        a, b = self.pair(); server.clients.append(a)
        for _ in range(3):
            server._send(a, self.big_snapshot())
        self.assertNotIn(a, server.clients, "over the limit: dropped, memory bounded")
        self.assertNotIn(a, server.outbox.pending)

    def test_frame_over_budget_keeps_state_and_omits_cover(self):
        import json
        frame = card_wire.encode_frame(self.big_snapshot(cover_bytes=2 * 1024 * 1024), cardd.log)
        self.assertLessEqual(len(frame), card_wire.MAX_FRAME_BYTES)
        card = json.loads(frame)["cards"][0]
        self.assertEqual((card["state"], card["info"]["id"], card["info"].get("cover_omitted")), ("valid", "mun.big", True))
        self.assertNotIn("cover_data", card["info"])
        self.assertEqual(json.loads(card_wire.encode_frame({"type": "removed", "slot": "c1"}, cardd.log)), {"type": "removed", "slot": "c1"})

    def test_two_clients_one_slow_do_not_disturb_each_other(self):
        import json
        server = card_wire.Server(Path("/nonexistent.sock"), "nobody", log=cardd.log)
        slow_a, slow_b = self.pair(); fast_a, fast_b = self.pair()
        fast_a.setsockopt(__import__("socket").SOL_SOCKET, __import__("socket").SO_SNDBUF, 4 * 1024 * 1024)
        fast_b.setsockopt(__import__("socket").SOL_SOCKET, __import__("socket").SO_RCVBUF, 4 * 1024 * 1024)
        server.clients += [slow_a, fast_a]
        server.broadcast(self.big_snapshot(cover_bytes=64 * 1024))
        self.assertEqual(server.clients, [slow_a, fast_a])
        fast_b.setblocking(False)
        got = fast_b.recv(4 * 1024 * 1024)
        self.assertTrue(got.endswith(b"\n") and json.loads(got)["type"] == "snapshot")
        self.assertGreater(len(server.outbox.pending[slow_a]), 0, "the slow one still has bytes queued")


class ClientBoundTests(unittest.TestCase):
    """The shell's socket keeps a bounded number of clients and unread bytes.

    Its readers are the shell, the launcher and the console reset; a client
    that connects and never reads must not make the service hold the card
    events it leaves unread without bound, nor keep a reader that does read
    from reconnecting.
    """

    COVER = 1400 * 1024   # about the largest legal cover: a 1 MiB PNG in base64

    def setUp(self):
        import socket
        # AF_UNIX paths are short: the socket goes in /tmp, not in a long TMPDIR.
        # TemporaryDirectory makes its own directory there, private (0700) and
        # with a random name, so a shared parent is safe.
        directory = tempfile.TemporaryDirectory(prefix="cardd-", dir="/tmp" if os.name == "posix" else None)  # nosec B108
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "cardd.sock"
        self.server = card_wire.Server(self.path, "nobody", log=cardd.log)
        big = lambda _: TransportTests.big_snapshot(None, self.COVER)   # noqa: E731
        self.server.manager = type("Manager", (), {"snapshot": big, "greeting": lambda manager: [big(manager)]})()
        self.listener = self.server.start()
        self.addCleanup(self.listener.close)
        self.addCleanup(lambda: [self.server.drop(conn) for conn in list(self.server.clients)])
        self.socket = socket

    def connect(self, reading=False):
        peer = self.socket.socket(self.socket.AF_UNIX, self.socket.SOCK_STREAM)
        if not reading:
            peer.setsockopt(self.socket.SOL_SOCKET, self.socket.SO_RCVBUF, 8192)
        peer.connect(str(self.path))
        self.addCleanup(peer.close)
        return peer, self.server.accept()

    def pending(self):
        return sum(len(queued) for queued in self.server.outbox.pending.values())

    def drain(self, peer, conn):
        """Everything the service has sent a reading peer so far, as whole lines
        (`conn` is the service's end of that peer's connection)."""
        import json
        peer.setblocking(False)
        received = bytearray()
        for _ in range(100000):
            for other in list(self.server.outbox.pending):
                self.server.on_event(other, __import__("selectors").EVENT_WRITE)
            try:
                chunk = peer.recv(1 << 20)
            except BlockingIOError:
                chunk = b""
            received += chunk
            if not chunk and received.endswith(b"\n") and not self.server.outbox.pending.get(conn):
                break
        return [json.loads(line) for line in bytes(received).splitlines()]

    def test_clients_that_never_read_are_bounded_in_number_and_in_unread_bytes(self):
        for _ in range(card_wire.MAX_CLIENTS + 8):
            self.connect()
        self.assertLessEqual(len(self.server.clients), card_wire.MAX_CLIENTS)
        self.assertLessEqual(self.pending(), card_wire.OUTBOX_TOTAL_MAX_BYTES)
        for _ in range(4):
            self.server.broadcast(self.server.manager.snapshot())
            self.assertLessEqual(self.pending(), card_wire.OUTBOX_TOTAL_MAX_BYTES)

    def test_a_reader_keeps_its_events_while_clients_that_never_read_are_dropped(self):
        reader, reader_conn = self.connect(reading=True)
        reader.setsockopt(self.socket.SOL_SOCKET, self.socket.SO_RCVBUF, 4 * 1024 * 1024)
        for _ in range(card_wire.MAX_CLIENTS - 1):
            self.connect()
        events = []
        for number in range(6):
            event = dict(self.server.manager.snapshot(), type="card", number=number)
            self.server.broadcast(event)
            events += self.drain(reader, reader_conn)
            self.assertLessEqual(self.pending(), card_wire.OUTBOX_TOTAL_MAX_BYTES)
            self.assertIn(reader_conn, self.server.clients, "the reader is never the one dropped")
        self.assertEqual([event.get("number") for event in events if event["type"] == "card"], list(range(6)))
        self.assertEqual(events[0]["type"], "snapshot")
        self.assertEqual(events[-1]["cards"][0]["info"]["cover_data"],
                         self.server.manager.snapshot()["cards"][0]["info"]["cover_data"], "covers arrive whole")

    def test_a_reader_reconnects_when_the_slots_are_held_by_clients_that_never_read(self):
        for _ in range(card_wire.MAX_CLIENTS):
            self.connect()
        reader, conn = self.connect(reading=True)
        self.assertIsNotNone(conn, "admitted in place of a client that leaves its events unread")
        self.assertEqual(self.drain(reader, conn)[0]["type"], "snapshot")

    def test_readers_that_read_are_not_dropped_for_a_newcomer(self):
        readers = [self.connect(reading=True) for _ in range(card_wire.MAX_CLIENTS)]
        for peer, conn in readers:
            peer.setsockopt(self.socket.SOL_SOCKET, self.socket.SO_RCVBUF, 4 * 1024 * 1024)
            self.drain(peer, conn)
        refused, conn = self.connect()
        self.assertIsNone(conn, "full, and every client reads: the newcomer is refused")
        self.assertEqual(len(self.server.clients), card_wire.MAX_CLIENTS)
        refused.settimeout(5)
        self.assertEqual(refused.recv(1), b"", "the refused connection is closed")

    def small_snapshot(self):
        """A console with no disk: a snapshot the kernel's buffers hold whole,
        so a client that never reads has nothing queued in the outbox."""
        self.server.manager = type("Manager", (), {"greeting": lambda _: [{"type": "snapshot", "cards": []}]})()

    @unittest.skipUnless(sys.platform.startswith("linux"),
                         "only Linux says how much a Unix socket's peer left unread (where the service runs)")
    def test_clients_that_never_read_a_small_snapshot_do_not_keep_a_reader_out(self):
        self.small_snapshot()
        idle = [self.connect() for _ in range(card_wire.MAX_CLIENTS)]
        self.assertIsNone(self.server.outbox.most_behind(), "nothing queued here: the kernel holds each snapshot")
        reader, conn = self.connect(reading=True)
        self.assertIsNotNone(conn, "admitted in place of a client that left its snapshot unread")
        self.assertEqual(len(self.server.clients), card_wire.MAX_CLIENTS)
        self.assertEqual(sum(1 for _, kept in idle if kept in self.server.clients), card_wire.MAX_CLIENTS - 1)
        self.assertEqual(self.drain(reader, conn)[0]["type"], "snapshot")

    def test_the_client_that_left_most_unread_in_the_kernel_makes_room(self):
        self.small_snapshot()
        clients = [self.connect()[1] for _ in range(card_wire.MAX_CLIENTS)]
        unread = dict.fromkeys(clients, 0)
        with patch.object(card_wire, "unread_by_peer", lambda conn: unread.get(conn)):
            unread[clients[2]], unread[clients[3]], unread[clients[4]] = 5, 9, 9
            _, conn = self.connect()
            self.assertIsNotNone(conn)
            self.assertNotIn(clients[4], self.server.clients, "the most unread, the later of equals, makes room")
            self.assertIn(clients[3], self.server.clients)
            for client in clients:
                unread[client] = 0
            _, refused = self.connect()
            self.assertIsNone(refused, "everyone has read everything: the newcomer is refused")
        with patch.object(card_wire, "unread_by_peer", lambda conn: None):
            _, refused = self.connect()
            self.assertIsNone(refused, "where the kernel does not say, a full socket refuses")


class SpecialFileTests(unittest.TestCase):
    """R4: objects that are not regular files under a save name are rejected without
    blocking. Each case runs in its own process with a timeout, because the defect was a
    hang: a FIFO opened for reading with no writer never returns."""

    SCRIPT = r'''
import json, os, sys
sys.path.insert(0, sys.argv[1]); sys.path.insert(0, sys.argv[2])
import cardd, card_saves
mount, mode = sys.argv[3], sys.argv[4]
info = {"id": "mun.collect", "saves": "saves", "version": "0.1.0", "kind": "game", "entry": "content/mun-collect"}
if mode == "restore":
    os.makedirs(os.path.join(mount, "work"), exist_ok=True)
    out = card_saves._copy_save_out(__import__("pathlib").Path(mount), info, __import__("pathlib").Path(mount, "work", "save.json"), log=cardd.log)
    print(json.dumps(out))
else:
    class Mounter:
        log = []
        def remount(self, card, rw):
            self.log.append("rw" if rw else "ro")
    card = cardd.Card(slot="c1", device="vdc", serial="NPT-game", state="valid", active=True, info=info, mount=mount)
    m = Mounter()
    try:
        out = card_saves._write_save(m, card, info, b'{"format": "neptune-save/1", "schema": 1, "payload": {"n": 9}}\n', 0, lambda: 0, log=cardd.log)
    except cardd.CardError as exc:
        out = {"ok": False, "error": exc.to_dict()}
    out["remounts"] = m.log
    print(json.dumps(out))
'''

    def setUp(self):
        import tempfile
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / "content").mkdir(); (self.tmp / "saves" / "mun.collect").mkdir(parents=True)
        self.game_dir = self.tmp / "saves" / "mun.collect"

    def run_isolated(self, mode):
        import subprocess, sys
        result = subprocess.run([sys.executable, "-c", self.SCRIPT, str(ROOT / "services" / "mun-cardd"),
                                 str(ROOT / "tools" / "mun-card"), str(self.tmp), mode],
                                capture_output=True, text=True, timeout=10)   # the old code never returned
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout.strip().splitlines()[-1])

    def names(self):
        return sorted(p.name for p in self.game_dir.iterdir())

    def test_fifo_under_the_canonical_name_is_an_empty_slot_for_restore(self):
        os.mkfifo(self.game_dir / "save.json")
        self.assertEqual(self.run_isolated("restore"), {"present": False})
        self.assertFalse((self.tmp / "work" / "save.json").exists())

    def test_fifo_under_the_previous_name_is_not_a_recovery_source(self):
        os.mkfifo(self.game_dir / "save.json.prev")
        self.assertEqual(self.run_isolated("restore"), {"present": False})

    def test_fifo_under_the_canonical_name_falls_back_to_a_valid_previous(self):
        os.mkfifo(self.game_dir / "save.json")
        (self.game_dir / "save.json.prev").write_bytes(b'{"format": "neptune-save/1", "schema": 1, "payload": {"n": 1}}\n')
        out = self.run_isolated("restore")
        self.assertEqual((out["present"], out["copied"], out["recovered"]), (True, True, True))

    def test_writer_moves_a_canonical_fifo_aside_and_returns_read_only(self):
        os.mkfifo(self.game_dir / "save.json")
        out = self.run_isolated("write")
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["remounts"], ["rw", "ro"], "the card is read-only again: cleanup completed")
        names = self.names()
        self.assertIn("save.json", names); self.assertTrue((self.game_dir / "save.json").is_file())
        aside = [n for n in names if n.startswith("save.json.damaged-")]
        self.assertEqual(len(aside), 1); self.assertTrue(statmod.S_ISFIFO(os.lstat(self.game_dir / aside[0]).st_mode))
        self.assertNotIn("save.json.tmp", names)

    def test_writer_replaces_a_fifo_left_under_the_temporary_name(self):
        os.mkfifo(self.game_dir / "save.json.tmp")
        out = self.run_isolated("write")
        self.assertTrue(out["ok"], out); self.assertEqual(out["remounts"], ["rw", "ro"])
        self.assertEqual(self.names(), ["save.json"]); self.assertTrue((self.game_dir / "save.json").is_file())

    def test_special_files_are_never_opened_blocking(self):
        # Direct check of the helper: a FIFO is answered as absent without opening it.
        os.mkfifo(self.game_dir / "save.json")
        dir_fd = os.open(self.game_dir, os.O_RDONLY | os.O_DIRECTORY)
        try:
            import signal
            def alarm(*_):
                raise TimeoutError("blocked on a special file")
            signal.signal(signal.SIGALRM, alarm); signal.alarm(3)
            try:
                self.assertIsNone(card_saves._read_regular(dir_fd, "save.json", 1024))
            finally:
                signal.alarm(0)
        finally:
            os.close(dir_fd)


class StagingCopyTests(unittest.TestCase):
    """_copy_bounded: the only path by which card bytes reach an executable location."""

    def setUp(self):
        import tempfile
        self.tmp = Path(tempfile.mkdtemp())
        self.src = self.tmp / "content"; self.src.mkdir()
        self.dest = self.tmp / "session"; self.dest.mkdir()

    def elf(self, machine=183, cls=2, data=1):
        return b"\x7fELF" + bytes([cls, data, 1, 0]) + b"\0" * 8 + (2).to_bytes(2, "little") + machine.to_bytes(2, "little") + b"\0" * 100

    def test_aarch64_elf_is_copied_and_published_read_only(self):
        (self.src / "game").write_bytes(self.elf())
        reply = cardd._copy_bounded(self.src / "game", self.dest, 1, lambda: 1)
        self.assertTrue(reply["ok"]); self.assertEqual(reply["size"], 120)
        self.assertEqual(oct((self.dest / "game").stat().st_mode & 0o777), "0o555")
        self.assertFalse((self.dest / "game.part").exists())

    def test_non_elf_and_foreign_elf_entries_are_rejected_before_copy(self):
        (self.src / "text").write_text("this is text, not an ELF executable\n")
        (self.src / "x86").write_bytes(self.elf(machine=62))
        (self.src / "elf32").write_bytes(self.elf(cls=1))
        for name in ("text", "x86", "elf32"):
            with self.assertRaises(CardError) as ctx:
                cardd._copy_bounded(self.src / name, self.dest, 1, lambda: 1)
            self.assertEqual(ctx.exception.code, "entry_not_executable", name)
        self.assertEqual(sorted(p.name for p in self.dest.iterdir()), [])

    def test_symlink_and_removal_during_copy_leave_nothing_behind(self):
        (self.src / "game").write_bytes(self.elf())
        (self.src / "link").symlink_to(self.src / "game")
        with self.assertRaises(OSError):
            cardd._copy_bounded(self.src / "link", self.dest, 1, lambda: 1)
        with self.assertRaises(CardError) as ctx:
            cardd._copy_bounded(self.src / "game", self.dest, 1, lambda: 2)   # card generation moved on
        self.assertEqual(ctx.exception.code, "card_removed")
        self.assertEqual(sorted(p.name for p in self.dest.iterdir()), [])


class StageCopyIsWhole(unittest.TestCase):
    """The executable's copy is published only whole: a write that takes part of a chunk is written again, one
    that takes nothing fails, and a copy that is not the entry byte for byte is never published."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.src = self.tmp / "content"; self.src.mkdir()
        self.dest = self.tmp / "session"; self.dest.mkdir()
        # An AArch64 ELF header, then 3 MiB of bytes that differ: more than one chunk of the copy.
        self.entry = (b"\x7fELF" + bytes([2, 1, 1, 0]) + b"\0" * 8 + (2).to_bytes(2, "little")
                      + (183).to_bytes(2, "little") + bytes(range(256)) * (3 * 4096))
        (self.src / "game").write_bytes(self.entry)

    def copy(self):
        return cardd._copy_bounded(self.src / "game", self.dest, 1, lambda: 1)

    def test_writes_that_take_part_of_a_chunk_still_give_the_whole_entry(self):
        real = os.write
        with patch.object(cardd.os, "write", lambda fd, data: real(fd, bytes(data[:4096]))):
            reply = self.copy()
        self.assertEqual((self.dest / "game").read_bytes(), self.entry)
        self.assertEqual((reply["size"], reply["sha256"]), (len(self.entry), hashlib.sha256(self.entry).hexdigest()))

    def test_a_write_that_takes_nothing_fails_and_publishes_nothing(self):
        real, calls = os.write, []

        def first_part_then_nothing(fd, data):
            calls.append(len(data))
            return real(fd, bytes(data[:4096])) if len(calls) == 1 else 0
        with patch.object(cardd.os, "write", first_part_then_nothing):
            with self.assertRaises(OSError):
                self.copy()
        self.assertEqual(sorted(p.name for p in self.dest.iterdir()), [], "no game and no game.part")

    def test_a_copy_that_is_not_the_entry_is_not_published(self):
        # A write that says it took everything and kept only part: what reading the copy back catches.
        real = os.write
        with patch.object(cardd.os, "write", lambda fd, data: (real(fd, bytes(data[:4096])), len(data))[1]):
            with self.assertRaises(OSError):
                self.copy()
        self.assertEqual(sorted(p.name for p in self.dest.iterdir()), [])

    def test_an_entry_of_exactly_the_limit_is_copied_and_one_byte_more_is_not(self):
        with patch.object(cardd, "STAGE_MAX_BYTES", len(self.entry)):
            self.assertEqual(self.copy()["size"], len(self.entry))
            (self.dest / "game").unlink()
            (self.src / "game").write_bytes(self.entry + b"\0")
            with self.assertRaises(CardError) as refused:
                self.copy()
        self.assertEqual(refused.exception.code, "entry_too_large")
        self.assertEqual(sorted(p.name for p in self.dest.iterdir()), [])

    def test_what_was_read_of_the_entry_is_given_back_as_the_copy_grows(self):
        # The service pays for the pages it reads and for the copy: after each chunk, none read so far is kept.
        given = []
        with patch.object(cardd.os, "posix_fadvise", lambda fd, start, length, advice: given.append((start, length, advice)),
                          create=True), patch.object(cardd.os, "POSIX_FADV_DONTNEED", 4, create=True):
            self.copy()
        chunk = 1 << 20
        ends = [min(end, len(self.entry)) for end in range(chunk, len(self.entry) + chunk, chunk)]
        self.assertEqual(given, [(0, end, 4) for end in ends])
        self.assertEqual((self.dest / "game").read_bytes(), self.entry)


def game_info(**over):
    info = {"id": "mun.collect", "title": "MUN Collect", "version": "0.1.0", "kind": "game", "arch": "aarch64",
            "profile": "linux-arm64-v0", "root": "content", "entry": "content/mun-collect", "cover": None,
            "saves": "saves", "runnable": True, "schema": 1}
    info.update(over)
    return info


class RealDirMounter(FakeMounter):
    """A mounter whose mount point is a real temporary directory, for write tests."""

    def __init__(self, root):
        super().__init__()
        self.root = root

    def mount(self, card, path):
        target = self.root / card.slot
        target.mkdir(parents=True, exist_ok=True)
        (target / "content").mkdir(exist_ok=True)
        (target / "saves").mkdir(exist_ok=True)
        elf = b"\x7fELF" + bytes([2, 1, 1, 0]) + b"\0" * 8 + (2).to_bytes(2, "little") + (183).to_bytes(2, "little") + b"\0" * 100
        (target / "content" / "mun-collect").write_bytes(elf)
        self.mounted[card.slot] = str(target)
        self.log.append(("mount", card.slot))
        return str(target)


class SaveWriteTests(unittest.TestCase):
    """The save write protocol (docs/saves.md): link-safe paths, exclusive temporaries, the current
    save kept until its replacement is published, errors reported, card read-only again."""

    ENTRY = b"\x7fELF the game executable, must never change"

    def setUp(self):
        import tempfile
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / "content").mkdir(); (self.tmp / "saves").mkdir()
        self.entry = self.tmp / "content" / "mun-collect"; self.entry.write_bytes(self.ENTRY)
        self.info = game_info()
        self.card = cardd.Card(slot="c1", device="vdc", serial="NPT-game", state="valid", active=True,
                               info=self.info, mount=str(self.tmp))
        self.mounter = FakeMounter()
        self.game_dir = self.tmp / "saves" / "mun.collect"
        self.target = self.game_dir / "save.json"

    def envelope(self, n):
        return ('{"format": "neptune-save/1", "schema": 1, "payload": {"n": %d}}\n' % n).encode()

    def write(self, payload=None, generation=0, current=None):
        return card_saves._write_save(self.mounter, self.card, self.info, payload or self.envelope(1), generation, current or (lambda: 0), log=cardd.log)

    def test_a_card_unmounted_under_a_save_is_a_removed_card(self):
        # The reader's thread unmounts a pulled card after the writer has
        # compared generations: the writer finds no mount.
        self.card.mount = None
        with self.assertRaises(CardError) as refused:
            self.write()
        self.assertEqual(refused.exception.code, "card_removed")
        self.assertEqual(self.mounter.log, [])

    def handout(self):
        work = self.tmp / "work"; work.mkdir(exist_ok=True)
        return card_saves._copy_save_out(self.tmp, self.info, work / "save.json", log=cardd.log), work / "save.json"

    def names(self):
        return sorted(p.name for p in self.game_dir.iterdir()) if self.game_dir.exists() else []

    # --- the protocol -----------------------------------------------------------------
    def test_first_save_creates_dir_and_file_and_ends_read_only(self):
        outcome = self.write()
        self.assertTrue(outcome["ok"]); self.assertEqual(outcome["bytes"], len(self.envelope(1)))
        self.assertEqual(self.names(), ["save.json"])
        self.assertEqual(self.mounter.log, [("remount", "c1", "rw"), ("remount", "c1", "ro")])

    def test_second_save_keeps_the_previous_envelope(self):
        self.write(self.envelope(1)); self.write(self.envelope(2))
        self.assertIn(b'"n": 2', self.target.read_bytes())
        self.assertIn(b'"n": 1', self.target.with_name("save.json.prev").read_bytes())
        self.assertEqual(self.names(), ["save.json", "save.json.prev"])

    def test_damaged_current_file_is_moved_aside_not_deleted(self):
        self.game_dir.mkdir(); self.target.write_bytes(b"garbage that is not an envelope")
        self.write()
        aside = [n for n in self.names() if n.startswith("save.json.damaged-")]
        self.assertEqual(len(aside), 1); self.assertEqual((self.game_dir / aside[0]).read_bytes(), b"garbage that is not an envelope")
        self.assertNotIn("save.json.prev", self.names())

    def test_no_space_is_reported_and_leaves_no_temporary(self):
        import errno
        def failing_write(fd, data):
            raise OSError(errno.ENOSPC, "No space left on device")
        with patch.object(os, "write", failing_write):
            with self.assertRaises(CardError) as ctx:
                self.write()
        self.assertEqual(ctx.exception.code, "no_space")
        self.assertEqual(self.names(), [])
        self.assertEqual(self.mounter.log[-1], ("remount", "c1", "ro"), "read-only again even after a failure")

    def test_card_removed_mid_write_is_reported(self):
        calls = {"n": 0}
        def generation():
            calls["n"] += 1
            return 0 if calls["n"] < 2 else 1
        with self.assertRaises(CardError) as ctx:
            self.write(generation=0, current=generation)
        self.assertEqual(ctx.exception.code, "card_removed"); self.assertEqual(self.names(), [])

    # --- R1: links can never redirect a write -----------------------------------------------
    def test_symlinked_temporary_cannot_redirect_the_write(self):
        self.game_dir.mkdir(); (self.game_dir / "save.json.tmp").symlink_to(self.entry)
        self.assertTrue(self.write()["ok"])
        self.assertEqual(self.entry.read_bytes(), self.ENTRY, "the executable is untouched")
        self.assertEqual(self.names(), ["save.json"]); self.assertFalse(self.target.is_symlink())

    def test_hard_linked_temporary_cannot_redirect_the_write(self):
        self.game_dir.mkdir(); os.link(self.entry, self.game_dir / "save.json.tmp")
        self.assertTrue(self.write()["ok"])
        self.assertEqual(self.entry.read_bytes(), self.ENTRY); self.assertEqual(self.entry.stat().st_nlink, 1)
        self.assertEqual(self.names(), ["save.json"])

    def test_symlinked_canonical_name_is_moved_aside_never_written_through(self):
        self.game_dir.mkdir(); self.target.symlink_to(self.entry)
        self.assertTrue(self.write()["ok"])
        self.assertEqual(self.entry.read_bytes(), self.ENTRY)
        aside = [n for n in self.names() if n.startswith("save.json.damaged-")]
        self.assertEqual(len(aside), 1); self.assertTrue((self.game_dir / aside[0]).is_symlink())
        self.assertFalse(self.target.is_symlink()); self.assertIn(b'"n": 1', self.target.read_bytes())

    def test_symlinked_game_or_saves_directory_is_refused(self):
        (self.tmp / "saves" / "mun.collect").symlink_to(self.tmp / "content", target_is_directory=True)
        with self.assertRaises(CardError) as ctx:
            self.write()
        self.assertEqual(ctx.exception.code, "save_path_unsafe")
        self.assertEqual(sorted(p.name for p in (self.tmp / "content").iterdir()), ["mun-collect"], "nothing written into content")
        self.assertEqual(self.mounter.log[-1], ("remount", "c1", "ro"))
        (self.tmp / "saves" / "mun.collect").unlink(); (self.tmp / "saves").rmdir()
        (self.tmp / "saves").symlink_to(self.tmp / "content", target_is_directory=True)
        with self.assertRaises(CardError) as ctx:
            self.write()
        self.assertEqual(ctx.exception.code, "save_path_unsafe")
        self.assertEqual(sorted(p.name for p in (self.tmp / "content").iterdir()), ["mun-collect"])

    # --- a card without its saves directory (docs/game-cards.md: "if present ... a directory") ---
    def test_a_card_without_a_saves_directory_gets_one_at_its_first_save(self):
        (self.tmp / "saves").rmdir()
        self.assertEqual(self.handout()[0], {"present": False})
        self.assertFalse((self.tmp / "saves").exists(), "reading a save creates nothing")
        outcome = self.write()
        self.assertTrue(outcome["ok"], outcome)
        self.assertEqual(self.names(), ["save.json"])
        for made in (self.tmp / "saves", self.game_dir):
            info = os.lstat(made)
            self.assertTrue(statmod.S_ISDIR(info.st_mode)); self.assertEqual(oct(info.st_mode & 0o777), "0o755")
        self.assertEqual(self.mounter.log, [("remount", "c1", "rw"), ("remount", "c1", "ro")])
        self.assert_loadable_old_save()

    def test_a_saves_location_of_several_folders_is_made_one_at_a_time(self):
        (self.tmp / "saves").rmdir()
        self.info["saves"] = "data/slot/saves"
        (self.tmp / "data").mkdir()                       # the first exists, the others do not
        self.assertTrue(self.write()["ok"])
        self.assertEqual(sorted(p.name for p in (self.tmp / "data" / "slot" / "saves" / "mun.collect").iterdir()), ["save.json"])
        self.assertEqual(sorted(p.name for p in self.tmp.iterdir()), ["content", "data"])

    def test_a_missing_saves_directory_is_never_made_through_a_link(self):
        (self.tmp / "saves").rmdir()
        (self.tmp / "saves").symlink_to(self.tmp / "content" / "elsewhere", target_is_directory=True)   # points at nothing
        with self.assertRaises(CardError) as ctx:
            self.write()
        self.assertEqual(ctx.exception.code, "save_path_unsafe")
        (self.tmp / "saves").unlink()
        self.info["saves"] = "data/saves"
        (self.tmp / "data").symlink_to(self.tmp / "content", target_is_directory=True)
        with self.assertRaises(CardError) as ctx:
            self.write()
        self.assertEqual(ctx.exception.code, "save_path_unsafe")
        self.assertEqual(sorted(p.name for p in (self.tmp / "content").iterdir()), ["mun-collect"], "nothing made in content")
        self.assertEqual(self.mounter.log[-1], ("remount", "c1", "ro"))

    def test_a_file_where_the_saves_directory_should_be_is_refused(self):
        (self.tmp / "saves").rmdir(); (self.tmp / "saves").write_bytes(b"not a folder")
        with self.assertRaises(CardError) as ctx:
            self.write()
        self.assertEqual(ctx.exception.code, "save_path_unsafe")
        self.assertEqual((self.tmp / "saves").read_bytes(), b"not a folder")

    def test_restore_never_follows_links(self):
        (self.tmp / "saves" / "mun.collect").symlink_to(self.tmp / "content", target_is_directory=True)
        outcome, copy = self.handout()
        self.assertEqual((outcome["present"], outcome["copied"], outcome["error"]["code"]), (True, False, "save_path_unsafe"))
        self.assertFalse(copy.exists())
        (self.tmp / "saves" / "mun.collect").unlink(); self.game_dir.mkdir(); self.target.symlink_to(self.entry)
        outcome, copy = self.handout()
        self.assertEqual(outcome, {"present": False}, "a linked save.json is not a save; the entry is never handed out")

    # --- R2: the current save survives a failure at every boundary ----------------------------
    def failing(self, func_name, when):
        """Patch os.<func_name> to raise EIO on the call for which `when(args) is True`."""
        import errno
        original = getattr(os, func_name)
        def wrapper(*args, **kwargs):
            if when(args, kwargs):
                raise OSError(errno.EIO, "Input/output error")
            return original(*args, **kwargs)
        return patch.object(os, func_name, wrapper)

    def assert_loadable_old_save(self):
        outcome, copy = self.handout()
        self.assertTrue(outcome["present"] and outcome["copied"], outcome)
        self.assertIn(b'"n": 1', copy.read_bytes(), "relaunch loads the prior progress")

    def test_failure_writing_the_temporary_keeps_the_current_save(self):
        self.write(self.envelope(1))
        with self.failing("fsync", lambda a, k: True):
            with self.assertRaises(CardError) as ctx:
                self.write(self.envelope(2))
        self.assertEqual(ctx.exception.code, "sync_failed")
        self.assertEqual(self.names(), ["save.json"]); self.assertIn(b'"n": 1', self.target.read_bytes())
        self.assert_loadable_old_save()

    def test_failure_preserving_the_backup_keeps_the_current_save(self):
        self.write(self.envelope(1))
        with self.failing("link", lambda a, k: True):
            with self.assertRaises(CardError) as ctx:
                self.write(self.envelope(2))
        self.assertEqual(ctx.exception.code, "sync_failed")
        self.assertEqual(self.names(), ["save.json"]); self.assertIn(b'"n": 1', self.target.read_bytes())
        self.assert_loadable_old_save()

    def test_failure_at_the_final_rename_keeps_the_current_save(self):
        self.write(self.envelope(1))
        with self.failing("replace", lambda a, k: a[1] == "save.json"):
            with self.assertRaises(CardError) as ctx:
                self.write(self.envelope(2))
        self.assertEqual(ctx.exception.code, "sync_failed")
        self.assertEqual(self.names(), ["save.json", "save.json.prev"])
        self.assertIn(b'"n": 1', self.target.read_bytes(), "canonical name still the old save")
        self.assertIn(b'"n": 1', self.target.with_name("save.json.prev").read_bytes())
        self.assert_loadable_old_save()

    def test_failure_syncing_the_directory_is_reported_but_the_slot_is_loadable(self):
        self.write(self.envelope(1))
        calls = {"n": 0}
        def second_fsync(a, k):
            calls["n"] += 1
            return calls["n"] == 2          # the directory fsync, after the rename
        with self.failing("fsync", second_fsync):
            with self.assertRaises(CardError) as ctx:
                self.write(self.envelope(2))
        self.assertEqual(ctx.exception.code, "sync_failed")
        self.assertEqual(self.names(), ["save.json", "save.json.prev"])
        outcome, copy = self.handout()
        self.assertTrue(outcome["copied"]); self.assertTrue(b'"n": 2' in copy.read_bytes() or b'"n": 1' in copy.read_bytes())

    def test_an_unforeseen_failure_leaves_no_temporary_and_the_card_read_only(self):
        self.write(self.envelope(1))
        with patch.object(card_saves, "_is_envelope", side_effect=RuntimeError("not a failure the protocol expects")):
            with self.assertRaises(RuntimeError):
                self.write(self.envelope(2))
        self.assertEqual(self.names(), ["save.json"]); self.assertIn(b'"n": 1', self.target.read_bytes())
        self.assertEqual(self.mounter.log[-1], ("remount", "c1", "ro"), "never left writable")
        self.assert_loadable_old_save()

    def test_stale_temporary_from_an_earlier_crash_is_replaced(self):
        self.write(self.envelope(1))
        (self.game_dir / "save.json.tmp").write_bytes(b"half written")
        self.assertTrue(self.write(self.envelope(2))["ok"])
        self.assertEqual(self.names(), ["save.json", "save.json.prev"]); self.assertIn(b'"n": 2', self.target.read_bytes())

    def test_missing_current_with_a_valid_previous_is_recovered_and_said_so(self):
        self.write(self.envelope(1)); self.write(self.envelope(2))
        self.target.unlink()                                   # an older writer or a manual edit left only .prev
        outcome, copy = self.handout()
        self.assertEqual((outcome["present"], outcome["copied"], outcome["recovered"]), (True, True, True))
        document = json.loads(copy.read_text())
        self.assertEqual(document["payload"], {"n": 1}); self.assertEqual(document["recovered_from"], "save.json.prev")

    def test_missing_current_with_a_damaged_previous_is_an_empty_slot(self):
        self.game_dir.mkdir(); (self.game_dir / "save.json.prev").write_bytes(b"not an envelope")
        outcome, copy = self.handout()
        self.assertEqual(outcome, {"present": False}); self.assertFalse(copy.exists())


class ReleaseUnmountTests(unittest.TestCase):
    """R3: safe release confirms only a strict unmount; removed-device cleanup stays best effort."""

    def setUp(self):
        # The card is mounted, as far as the kernel's table says: this host's
        # own table (Linux) knows nothing of /run/mun/cards.
        stand_in = patch.object(cardd.Mounter, "mounted", lambda self, target: True)
        stand_in.start()
        self.addCleanup(stand_in.stop)

    def card(self):
        return cardd.Card(slot="c1", device="vdc", serial="NPT-game", state="valid", active=True, info=game_info(), mount="/run/mun/cards/c1")

    def test_strict_unmount_failure_is_raised_and_the_mount_kept(self):
        mounter = cardd.Mounter(Path("/run/mun/cards"))
        card = self.card(); calls = []
        def run(cmd, **kwargs):
            calls.append(cmd); return Mock(returncode=32, stderr="umount: target is busy.", stdout="")
        with patch.object(cardd.subprocess, "run", run), patch.object(cardd.subprocess, "Popen", popen_from(run)):
            with self.assertRaises(CardError) as ctx:
                mounter.unmount(card, strict=True)
        self.assertEqual(ctx.exception.code, "unmount_failed"); self.assertIn("busy", ctx.exception.detail)
        self.assertEqual(card.mount, "/run/mun/cards/c1", "still tracked: the caller can retry")
        self.assertEqual(calls, [["umount", "/run/mun/cards/c1"]], "no lazy detach on the safe path")

    def test_best_effort_unmount_after_removal_falls_back_to_lazy_and_forgets(self):
        mounter = cardd.Mounter(Path("/run/mun/cards"))
        card = self.card(); calls = []
        def run(cmd, **kwargs):
            calls.append(cmd); return Mock(returncode=32, stderr="umount: target is busy.", stdout="")
        with patch.object(cardd.subprocess, "run", run), patch.object(cardd.subprocess, "Popen", popen_from(run)), \
                patch.object(Path, "rmdir", lambda self: None):
            mounter.unmount(card)
        self.assertIsNone(card.mount)
        self.assertEqual(calls, [["umount", "/run/mun/cards/c1"], ["umount", "-l", "/run/mun/cards/c1"]])

    def test_release_reports_a_failed_unmount_and_allows_retry(self):
        h = Harness(validator=lambda mount: game_info())
        h.manager.device_added("vdc", "NPT-game", "/dev/vdc"); h.pump()
        h.mounter.fail_strict_unmount = True
        replies = []
        h.manager.release({"type": "release", "serial": "NPT-game"}, replies.append)
        self.assertFalse(replies[-1]["ok"]); self.assertEqual(replies[-1]["error"]["code"], "unmount_failed")
        card = h.manager.snapshot()["cards"][0]
        self.assertEqual(card["state"], "valid", "not released: still usable, host must not unplug")
        self.assertIn("c1", h.mounter.mounted)
        stage_replies = []
        h.manager.stage({"type": "stage", "slot": "c1", "insertion": card["insertion"], "serial": "NPT-game",
                         "version": "0.1.0", "session": "s1", "dest": "/nowhere"}, stage_replies.append)
        self.assertEqual(stage_replies[-1]["error"]["code"], "bad_destination", "writes/stages are allowed again, not refused as releasing")
        h.mounter.fail_strict_unmount = False
        h.manager.release({"type": "release", "serial": "NPT-game"}, replies.append)
        self.assertTrue(replies[-1]["ok"]); self.assertEqual(h.manager.snapshot()["cards"][0]["state"], "released")
        self.assertEqual(h.mounter.log[-1], ("umount", "c1"))


class SaveRequestTests(unittest.TestCase):
    """CardManager.save/release: authority, identity binding, one writer, safe release."""

    def setUp(self):
        import tempfile
        self.tmp = Path(tempfile.mkdtemp())
        self.mounter = RealDirMounter(self.tmp)
        self.h = Harness(mounter=self.mounter, validator=lambda mount: game_info())
        self.h.manager.device_added("vdc", "NPT-game", "/dev/vdc"); self.h.pump()
        self.card = self.h.manager.snapshot()["cards"][0]
        self.replies = []

    def request(self, **over):
        base = {"type": "save", "slot": "c1", "insertion": self.card["insertion"], "serial": "NPT-game",
                "version": "0.1.0", "game": "mun.collect", "session": "s1", "schema": 1, "payload": {"x": 1, "taken": [0, 1]}}
        base.update(over)
        return base

    def save(self, **over):
        before = len(self.replies)
        self.h.manager.save(self.request(**over), self.replies.append)
        if len(self.replies) == before:      # accepted: the worker answers later
            self.h.pump()
        return self.replies[-1]

    def test_save_writes_envelope_bound_to_the_session(self):
        reply = self.save()
        self.assertTrue(reply["ok"], reply)
        saved = json.loads((self.tmp / "c1" / "saves" / "mun.collect" / "save.json").read_text())
        self.assertEqual((saved["format"], saved["game"], saved["content_version"], saved["schema"]), ("neptune-save/1", "mun.collect", "0.1.0", 1))
        self.assertEqual(saved["session"], "s1"); self.assertEqual(saved["insertion"], self.card["insertion"])
        self.assertEqual(saved["payload"], {"x": 1, "taken": [0, 1]})
        self.assertEqual(self.mounter.log[-2:], [("remount", "c1", "rw"), ("remount", "c1", "ro")])

    def test_wrong_insertion_serial_version_or_game_is_refused_before_any_write(self):
        for over in ({"insertion": "stale"}, {"serial": "NPT-other"}, {"version": "0.2.0"}, {"game": "mun.other"}):
            self.assertEqual(self.save(**over)["error"]["code"], "card_mismatch", over)
        self.assertFalse((self.tmp / "c1" / "saves" / "mun.collect").exists())
        self.assertNotIn(("remount", "c1", "rw"), self.mounter.log)

    def test_bad_payloads_are_refused(self):
        self.assertEqual(self.save(payload="text")["error"]["code"], "save_invalid")
        self.assertEqual(self.save(schema=0)["error"]["code"], "save_invalid")
        self.assertEqual(self.save(schema=True)["error"]["code"], "save_invalid")
        self.assertEqual(self.save(payload={"big": "x" * (64 * 1024)})["error"]["code"], "save_too_large")

    def test_text_that_utf8_cannot_carry_is_refused_before_any_write(self):
        # JSON spells a lone surrogate in plain ASCII ("\\ud800"); no file can hold it as UTF-8.
        for payload in ({"n": "\ud800"}, {"\udfff": 1}, {"deep": [{"name": "ok\ud83d"}]}):
            reply = self.save(payload=payload)
            self.assertEqual((reply["ok"], reply["error"]["code"]), (False, "save_invalid"), payload)
        self.assertEqual(self.save(session="s\ud800")["error"]["code"], "save_invalid")
        self.assertFalse((self.tmp / "c1" / "saves" / "mun.collect").exists())
        self.assertNotIn(("remount", "c1", "rw"), self.mounter.log)
        # Text UTF-8 does carry is saved as before, and the card is not left busy.
        reply = self.save(payload={"name": "ñ 収集 \U0001f642"})
        self.assertTrue(reply["ok"], reply)
        saved = json.loads((self.tmp / "c1" / "saves" / "mun.collect" / "save.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["payload"], {"name": "ñ 収集 \U0001f642"})

    def test_one_save_at_a_time_and_release_waits_for_it(self):
        gate = threading.Event()
        original = cardd._write_save
        def slow_write(*args, **kwargs):
            gate.wait(5)
            return original(*args, **kwargs)
        with patch.object(cardd, "_write_save", slow_write):
            self.h.manager.save(self.request(), self.replies.append)
            self.h.manager.save(self.request(session="s2"), self.replies.append)
            self.assertEqual(self.replies[-1]["error"]["code"], "save_busy")
            released = []
            self.h.manager.release({"type": "release", "serial": "NPT-game"}, released.append)
            self.assertEqual(released, [], "release waits for the write in flight")
            self.h.manager.save(self.request(session="s3"), self.replies.append)
            self.assertEqual(self.replies[-1]["error"]["code"], "card_unavailable", "no new writes once releasing")
            gate.set()
            self.h.pump()
        self.assertTrue(any(r.get("ok") for r in self.replies if r.get("session") == "s1"))
        self.assertTrue(released and released[0]["ok"])
        self.assertEqual(self.h.manager.snapshot()["cards"][0]["state"], "released")
        self.assertEqual(self.mounter.log[-1], ("umount", "c1"))

    def held_writes(self):
        """`_write_save` waiting on a gate; how many ran at once at most."""
        gate, seen = threading.Event(), {"now": 0, "most": 0, "writes": 0}
        original = cardd._write_save
        def slow_write(*args, **kwargs):
            seen["now"] += 1
            seen["writes"] += 1
            seen["most"] = max(seen["most"], seen["now"])
            try:
                gate.wait(5)
                return original(*args, **kwargs)
            finally:
                seen["now"] -= 1
        patcher = patch.object(cardd, "_write_save", slow_write)
        patcher.start()
        self.addCleanup(patcher.stop)
        return gate, seen

    def saved_payloads(self):
        folder = self.tmp / "c1" / "saves" / "mun.collect"
        return [json.loads((folder / name).read_text())["payload"] if (folder / name).exists() else None
                for name in ("save.json", "save.json.prev")]

    def test_a_later_save_of_the_same_session_waits_for_the_write_under_way(self):
        gate, seen = self.held_writes()
        self.h.manager.save(self.request(payload={"n": 1}), self.replies.append)
        self.h.manager.save(self.request(payload={"n": 2}), self.replies.append)
        self.assertEqual(self.replies, [], "the second is neither refused nor written yet")
        # One waits, no more; and only the session whose save is being written.
        self.h.manager.save(self.request(payload={"n": 3}), self.replies.append)
        self.h.manager.save(self.request(payload={"n": 4}, session="s2"), self.replies.append)
        self.assertEqual([r["error"]["code"] for r in self.replies], ["save_busy", "save_busy"])
        gate.set()
        self.h.pump(); self.h.pump()
        self.assertEqual([r["ok"] for r in self.replies[2:]], [True, True])
        self.assertEqual(self.saved_payloads(), [{"n": 2}, {"n": 1}], "in the order asked, the later one last")
        self.assertEqual((seen["writes"], seen["most"]), (2, 1), "never two writes at once")
        self.assertFalse(self.h.manager.cards["vdc"].saving)

    def test_a_save_that_waited_is_examined_again_before_it_is_written(self):
        # What was true when it was asked may not be when its turn comes.
        def released(manager):
            manager.release({"type": "release", "serial": "NPT-game"}, lambda reply: None)
        def taken_out(manager):
            manager.device_removed("vdc")
        def another_put_in(manager):
            manager.device_removed("vdc")
            manager.device_added("vdc", "NPT-game", "/dev/vdc")
        for meanwhile in (released, taken_out, another_put_in):
            with self.subTest(meanwhile=meanwhile.__name__):
                self.setUp()
                gate, seen = self.held_writes()
                self.h.manager.save(self.request(payload={"n": 1}), self.replies.append)
                self.h.manager.save(self.request(payload={"n": 2}), self.replies.append)
                meanwhile(self.h.manager)
                gate.set()
                for _ in range(4):
                    self.h.pump(0.3)
                self.assertEqual(len(self.replies), 2, self.replies)
                self.assertEqual((self.replies[1]["ok"], self.replies[1]["error"]["code"]), (False, "card_unavailable"))
                self.assertEqual(seen["writes"], 1, "the save that waited was never written")
                self.assertNotEqual(self.saved_payloads()[0], {"n": 2})
                self.assertFalse((self.tmp / "c2" / "saves" / "mun.collect").exists(), "nothing on another insertion")

    def test_a_save_with_no_write_under_way_does_not_wait(self):
        gate, seen = self.held_writes()
        gate.set()
        for n in (1, 2, 3):
            self.assertTrue(self.save(payload={"n": n})["ok"])
            self.assertIsNone(self.h.manager.cards["vdc"].next_save)
        self.assertEqual((seen["writes"], seen["most"], self.saved_payloads()[0]), (3, 1, {"n": 3}))

    def test_release_of_idle_card_unmounts_at_once(self):
        released = []
        self.h.manager.release({"type": "release", "serial": "NPT-game"}, released.append)
        self.assertTrue(released[0]["ok"]); self.assertEqual(self.mounter.log[-1], ("umount", "c1"))
        self.assertEqual(self.h.events[-1]["card"]["state"], "released")
        stage_replies = []
        self.h.manager.stage({"type": "stage", "slot": "c1", "insertion": self.card["insertion"], "serial": "NPT-game",
                              "version": "0.1.0", "session": "s9", "dest": "/run/mun/launch/s9"}, stage_replies.append)
        self.assertEqual(stage_replies[-1]["error"]["code"], "card_unavailable")

    def test_stage_hands_the_current_save_to_the_session(self):
        self.save()
        dest = self.tmp / "dest"; (dest / "work").mkdir(parents=True)
        replies = []
        with patch.object(cardd, "_copy_bounded", lambda *a, **k: {"ok": True, "path": "x", "size": 1, "sha256": "ab"}), \
                patch.object(cardd, "LAUNCH_ROOT_PREFIX", str(self.tmp) + "/"):
            self.h.manager.stage({"type": "stage", "slot": "c1", "insertion": self.card["insertion"], "serial": "NPT-game",
                                  "version": "0.1.0", "session": "s2", "dest": str(dest)}, replies.append)
            self.h.pump()
        self.assertTrue(replies[-1]["ok"]); self.assertEqual(replies[-1]["save"]["copied"], True)
        self.assertEqual(json.loads((dest / "work" / "save.json").read_text())["payload"], {"x": 1, "taken": [0, 1]})
        self.assertEqual(oct((dest / "work" / "save.json").stat().st_mode & 0o777), "0o600")

    def test_stage_without_a_save_reports_none(self):
        dest = self.tmp / "dest"; (dest / "work").mkdir(parents=True)
        replies = []
        with patch.object(cardd, "_copy_bounded", lambda *a, **k: {"ok": True, "path": "x", "size": 1, "sha256": "ab"}), \
                patch.object(cardd, "LAUNCH_ROOT_PREFIX", str(self.tmp) + "/"):
            self.h.manager.stage({"type": "stage", "slot": "c1", "insertion": self.card["insertion"], "serial": "NPT-game",
                                  "version": "0.1.0", "session": "s2", "dest": str(dest)}, replies.append)
            self.h.pump()
        self.assertEqual(replies[-1]["save"], {"present": False}); self.assertFalse((dest / "work" / "save.json").exists())

    def test_stage_names_the_content_directory_only_for_mount_access(self):
        dest = self.tmp / "dest"; (dest / "work").mkdir(parents=True)
        replies = []
        with patch.object(cardd, "_copy_bounded", lambda *a, **k: {"ok": True, "path": "x", "size": 1, "sha256": "ab"}), \
                patch.object(cardd, "LAUNCH_ROOT_PREFIX", str(self.tmp) + "/"):
            request = {"type": "stage", "slot": "c1", "insertion": self.card["insertion"], "serial": "NPT-game",
                       "version": "0.1.0", "session": "s3", "dest": str(dest)}
            self.h.manager.stage(request, replies.append); self.h.pump()
            self.assertNotIn("content", replies[-1], "copy access: nothing to bind")
            card = next(iter(self.h.manager.cards.values()))
            card.info["access"] = "mount"
            self.h.manager.stage(request, replies.append); self.h.pump()
        self.assertTrue(replies[-1]["ok"])
        self.assertEqual(replies[-1]["content"], {"device": self.mounter.device_path(card.device), "root": "content"})

    def test_mount_options_load_the_journal_read_only(self):
        options = cardd.MOUNT_OPTIONS.split(",")
        self.assertEqual(options[:4], ["ro", "nosuid", "nodev", "noexec"])
        self.assertNotIn("noload", options, "no noload: a later rw remount must be journaled")


if __name__ == "__main__":
    unittest.main()


class DirectorySaveCardTests(unittest.TestCase):
    """Directory saves on the card side: the payload file, per-card bounds, integrity,
    a damaged envelope never becomes the previous copy, restore falls back."""

    # "any": the units these tests write are placeholders, not a game's files;
    # what a unit's check refuses is tested beside the launcher's restore.
    SPEC = {"saves_directory": ".Sample/save", "saves_units": ["*.sav"], "saves_checks": ["any"],
            "saves_max_bytes": 1024 * 1024}

    def setUp(self):
        import tempfile
        self.tmp = Path(tempfile.mkdtemp())
        self.launch = self.tmp / "launch"
        (self.launch / "s1" / "sync").mkdir(parents=True)
        self.mounter = RealDirMounter(self.tmp / "cards")
        self.info = game_info(id="sample.lab", **self.SPEC)
        self.h = Harness(mounter=self.mounter, validator=lambda mount: dict(self.info))
        self.h.manager.device_added("vdc", "NPT-game", "/dev/vdc"); self.h.pump()
        self.card = self.h.manager.snapshot()["cards"][0]
        self.replies = []
        self.sequence = 0
        patches = [patch.object(card_saves, "LAUNCH_ROOT_PREFIX", str(self.launch) + "/"),
                   patch.object(card_saves, "PAYLOAD_OWNER_UID", os.getuid())]
        for p in patches:
            p.start(); self.addCleanup(p.stop)

    def payload(self, files):
        import base64, hashlib
        return {"captured_at": "2026-09-26T10:00:00Z", "carried": [],
                "files": [{"path": n, "size": len(d), "sha256": hashlib.sha256(d).hexdigest(),
                           "data": base64.b64encode(d).decode()} for n, d in files.items()]}

    def save_files(self, files=None, payload=None, **over):
        import hashlib
        self.sequence += 1
        raw = json.dumps(payload if payload is not None else self.payload(files)).encode()
        path = self.launch / "s1" / "sync" / f"payload-{self.sequence}.json"
        path.write_bytes(raw)
        request = {"type": "save", "slot": "c1", "insertion": self.card["insertion"], "serial": "NPT-game",
                   "version": "0.1.0", "game": "sample.lab", "session": "s1", "schema": 1, "payload_kind": "files",
                   "payload_file": str(path), "payload_size": len(raw), "payload_sha256": hashlib.sha256(raw).hexdigest(),
                   # As a launcher that asked first: over what the card would hand out now.
                   "base": card_saves._offered_units(self.tmp / "cards" / "c1", self.info)}
        request.update(over)
        before = len(self.replies)
        self.h.manager.save(request, self.replies.append)
        if len(self.replies) == before:
            self.h.pump()
        return self.replies[-1]

    def save_dir(self):
        return self.tmp / "cards" / "c1" / "saves" / "sample.lab"

    def test_files_payload_is_written_as_an_envelope_with_its_kind(self):
        import zlib
        unit = zlib.compress(b"<Flag a='1'/><Pos x='2'/>")
        reply = self.save_files({"save-0000.sav": unit})
        self.assertTrue(reply["ok"], reply)
        saved = json.loads((self.save_dir() / "save.json").read_text())
        self.assertEqual((saved["payload_kind"], saved["game"]), ("files", "sample.lab"))
        self.assertEqual(saved["payload"]["files"][0]["path"], "save-0000.sav")

    def test_payload_file_outside_the_launch_root_link_or_mismatch_is_refused(self):
        import hashlib
        outside = self.tmp / "elsewhere.json"; outside.write_text("{}")
        self.assertEqual(self.save_files({}, payload_file=str(outside))["error"]["code"], "save_invalid")
        self.assertEqual(self.save_files({}, payload_file=str(self.launch / "s1" / ".." / "x"))["error"]["code"], "save_invalid")
        link = self.launch / "s1" / "sync" / "link.json"; link.symlink_to(outside)
        self.assertEqual(self.save_files({}, payload_file=str(link), payload_size=2,
                                         payload_sha256=hashlib.sha256(b"{}").hexdigest())["error"]["code"], "save_invalid")
        self.assertEqual(self.save_files({"a.sav": b"x"}, payload_sha256="0" * 64)["error"]["code"], "save_invalid")
        self.assertEqual(self.save_files({"a.sav": b"x"}, payload_size=10 ** 9)["error"]["code"], "save_too_large")
        self.assertFalse((self.save_dir() / "save.json").exists())

    def test_payload_whose_files_do_not_match_or_escape_is_refused(self):
        bad = self.payload({"a.sav": b"abc"}); bad["files"][0]["sha256"] = "0" * 64
        self.assertEqual(self.save_files(payload=bad)["error"]["code"], "save_invalid")
        escape = self.payload({"a.sav": b"abc"}); escape["files"][0]["path"] = "../a.sav"
        self.assertEqual(self.save_files(payload=escape)["error"]["code"], "save_invalid")
        big = self.payload({"a.sav": b"x" * (1024 * 1024 + 1)})
        self.assertIn(self.save_files(payload=big)["error"]["code"], ("save_invalid", "save_too_large"))
        self.assertFalse((self.save_dir() / "save.json").exists())

    def test_a_files_payload_with_text_utf8_cannot_carry_is_refused(self):
        payload = self.payload({"save-0000.sav": b"abc"}); payload["captured_at"] = "\ud800"
        reply = self.save_files(payload=payload)      # in the payload file it is the ASCII escape
        self.assertEqual((reply["ok"], reply["error"]["code"]), (False, "save_invalid"))
        self.assertFalse((self.save_dir() / "save.json").exists())
        self.assertTrue(self.save_files({"save-0000.sav": b"abc"})["ok"])

    def test_single_object_saves_are_refused_on_a_directory_card(self):
        before = len(self.replies)
        self.h.manager.save({"type": "save", "slot": "c1", "insertion": self.card["insertion"], "serial": "NPT-game",
                             "version": "0.1.0", "game": "sample.lab", "session": "s1", "schema": 1,
                             "payload": {"x": 1}}, self.replies.append)
        self.assertEqual(len(self.replies), before + 1)
        self.assertEqual(self.replies[-1]["error"]["code"], "save_invalid")

    def test_a_damaged_envelope_never_replaces_the_previous_copy(self):
        good = self.save_files({"save-0000.sav": b"one"}); self.assertTrue(good["ok"])
        first = (self.save_dir() / "save.json").read_bytes()
        # The current envelope is damaged on the card (its file no longer matches its hash).
        document = json.loads(first); document["payload"]["files"][0]["sha256"] = "0" * 64
        (self.save_dir() / "save.json").write_text(json.dumps(document))
        (self.save_dir() / "save.json.prev").write_bytes(first)
        self.assertTrue(self.save_files({"save-0000.sav": b"two"})["ok"])
        self.assertEqual((self.save_dir() / "save.json.prev").read_bytes(), first, "the valid previous copy stays")
        self.assertTrue(list(self.save_dir().glob("save.json.damaged-*")), "the damaged one is kept aside")

    def counted_checks(self):
        """The envelope's whole check, counting how often it runs."""
        real, ran = card_saves.envelope_problem, []

        def check(*args):
            ran.append(args)
            return real(*args)
        return patch.object(card_saves, "envelope_problem", check), ran

    def test_the_save_that_is_replaced_is_checked_once(self):
        self.assertTrue(self.save_files({"save-0000.sav": b"one"})["ok"])
        first = (self.save_dir() / "save.json").read_bytes()
        base = card_saves._offered_units(self.tmp / "cards" / "c1", self.info)     # the launcher's question, before
        counting, ran = self.counted_checks()
        with counting:
            self.assertTrue(self.save_files({"save-0000.sav": b"two"}, base=base)["ok"])
        self.assertEqual(len(ran) - 1, 1, "save_files asks once itself; the save, once")
        self.assertEqual((self.save_dir() / "save.json.prev").read_bytes(), first)

    def test_a_save_that_changed_after_it_was_checked_is_checked_again(self):
        """Between the check of the base and the write: what becomes the
        previous copy is what is there then, and only if it is intact."""
        self.assertTrue(self.save_files({"save-0000.sav": b"one"})["ok"])
        first = (self.save_dir() / "save.json").read_bytes()
        (self.save_dir() / "save.json.prev").write_bytes(first)
        document = json.loads(first); document["payload"]["files"][0]["sha256"] = "0" * 64
        damaged = json.dumps(document).encode()
        real = cardd._check_base

        def then_damaged(*args):
            found = real(*args)
            (self.save_dir() / "save.json").write_bytes(damaged)
            return found
        with patch.object(cardd, "_check_base", then_damaged):
            self.assertTrue(self.save_files({"save-0000.sav": b"two"})["ok"])
        self.assertEqual((self.save_dir() / "save.json.prev").read_bytes(), first, "the valid previous copy stays")
        aside, = self.save_dir().glob("save.json.damaged-*")
        self.assertEqual(aside.read_bytes(), damaged)

    def test_the_previous_copy_never_vouches_for_the_save_it_stood_in_for(self):
        self.assertTrue(self.save_files({"save-0000.sav": b"one"})["ok"])
        first = (self.save_dir() / "save.json").read_bytes()
        (self.save_dir() / "save.json").write_bytes(b"not json")
        (self.save_dir() / "save.json.prev").write_bytes(first)
        card = next(iter(self.h.manager.cards.values()))
        units = card_saves._offered_units(self.tmp / "cards" / "c1", self.info)
        self.assertEqual(list(units), ["save-0000.sav"], "the previous copy is what the launch is given")
        self.assertIsNone(card_saves._check_base(card, self.info, units))

    def test_restore_falls_back_to_the_previous_copy_or_reports_damage(self):
        self.assertTrue(self.save_files({"save-0000.sav": b"one"})["ok"])
        self.assertTrue(self.save_files({"save-0000.sav": b"two"})["ok"])
        target = self.tmp / "work"; target.mkdir()
        (self.save_dir() / "save.json").write_text('{"format": "neptune-save/1", "payload_kind": "files", "payload": {"files": 3}}')
        out = card_saves._copy_save_out(self.tmp / "cards" / "c1", self.info, target / "save.json", log=cardd.log)
        self.assertEqual((out["copied"], out["recovered"]), (True, True))
        restored = json.loads((target / "save.json").read_text())
        self.assertEqual(restored["recovered_from"], "save.json.prev")
        (self.save_dir() / "save.json.prev").write_text("not json")
        out = card_saves._copy_save_out(self.tmp / "cards" / "c1", self.info, target / "save2.json", log=cardd.log)
        self.assertEqual((out["copied"], out["error"]["code"]), (False, "save_damaged"))

    # --- what the card holds of a session, and what a save is made over --------
    def asked(self, **over):
        request = {"type": "save_state", "slot": "c1", "insertion": self.card["insertion"], "serial": "NPT-game",
                   "version": "0.1.0", "game": "sample.lab", "session": "s1"}
        request.update(over)
        before = len(self.replies)
        self.h.manager.save_state(request, self.replies.append)
        if len(self.replies) == before:
            self.h.pump()
        return self.replies[-1]

    @staticmethod
    def digests(files):
        import hashlib
        return {name: hashlib.sha256(data).hexdigest() for name, data in files.items()}

    def test_the_units_the_next_launch_would_be_given_by_their_digests(self):
        self.assertEqual(self.asked(), {"type": "save_state", "session": "s1", "ok": True, "units": {}})
        first = {"save-0000.sav": b"one", "save-0001.sav": b"two"}
        self.assertTrue(self.save_files(first)["ok"])
        self.assertEqual(self.asked()["units"], self.digests(first))
        # The current envelope damaged: the previous copy is what the next
        # launch would be given, and what is told.
        second = {"save-0000.sav": b"three", "save-0001.sav": b"two"}
        self.assertTrue(self.save_files(second)["ok"])
        document = json.loads((self.save_dir() / "save.json").read_text())
        document["payload"]["files"][0]["sha256"] = "0" * 64
        (self.save_dir() / "save.json").write_text(json.dumps(document))
        self.assertEqual(self.asked()["units"], self.digests(first))
        # Damaged with no copy to fall back to: nothing would be given.
        (self.save_dir() / "save.json.prev").write_text("not json")
        self.assertEqual(self.asked()["units"], {})

    def test_asked_only_of_the_session_s_card_and_edition(self):
        for over, code in (({"insertion": "another"}, "card_mismatch"), ({"version": "0.2.0"}, "card_mismatch"),
                           ({"game": "other.game"}, "card_mismatch"), ({"serial": "NPT-other"}, "card_mismatch"),
                           ({"slot": "c9"}, "card_unavailable")):
            with self.subTest(over=over):
                self.assertEqual(self.asked(**over)["error"]["code"], code)

    def test_a_directory_save_is_written_only_over_the_units_it_names(self):
        first = {"save-0000.sav": b"one", "save-0001.sav": b"two"}
        self.assertTrue(self.save_files(first)["ok"])
        written = (self.save_dir() / "save.json").read_bytes()
        older = {"save-0000.sav": b"zero", "save-0001.sav": b"two"}
        for base, code in ((None, "save_invalid"), ({"save-0000.sav": "no digest"}, "save_invalid"),
                           (self.digests(older), "save_changed"), (self.digests({"save-0000.sav": b"one"}), "save_changed"),
                           ({}, "save_changed")):
            with self.subTest(base=base):
                reply = self.save_files({"save-0000.sav": b"new"}, base=base)
                self.assertEqual((reply["ok"], reply["error"]["code"]), (False, code))
                self.assertEqual((self.save_dir() / "save.json").read_bytes(), written, "nothing written over the card")
        self.assertTrue(self.save_files({"save-0000.sav": b"new", "save-0001.sav": b"two"}, base=self.digests(first))["ok"])
        self.assertEqual(self.asked()["units"], self.digests({"save-0000.sav": b"new", "save-0001.sav": b"two"}))

    def test_a_question_during_a_write_is_answered_once_it_ends(self):
        first = {"save-0000.sav": b"one"}
        gate, entered = threading.Event(), threading.Event()
        real = cardd._write_save

        def slow(*args, **kwargs):
            entered.set()
            gate.wait(10)
            return real(*args, **kwargs)
        with patch.object(cardd, "_write_save", slow):
            self.sequence += 1
            raw = json.dumps(self.payload(first)).encode()
            path = self.launch / "s1" / "sync" / f"payload-{self.sequence}.json"
            path.write_bytes(raw)
            import hashlib
            self.h.manager.save({"type": "save", "slot": "c1", "insertion": self.card["insertion"], "serial": "NPT-game",
                                 "version": "0.1.0", "game": "sample.lab", "session": "s1", "schema": 1,
                                 "payload_kind": "files", "payload_file": str(path), "payload_size": len(raw),
                                 "payload_sha256": hashlib.sha256(raw).hexdigest(), "base": {}}, self.replies.append)
            self.assertTrue(entered.wait(5))
            earlier, later = [], []
            request = {"type": "save_state", "slot": "c1", "insertion": self.card["insertion"], "serial": "NPT-game",
                       "version": "0.1.0", "game": "sample.lab", "session": "s1"}
            self.h.manager.save_state(dict(request), earlier.append)
            self.h.manager.save_state(dict(request), later.append)
            self.assertEqual((earlier[0]["error"]["code"], later), ("save_busy", []), "the later takes the earlier's place")
            gate.set()
            for _ in range(5):
                self.h.pump()
                if later:
                    break
        self.assertEqual(later[0]["units"], self.digests(first), "answered with the write that was under way in it")

    def test_a_session_s_save_and_question_reach_only_its_edition(self):
        card = self.h.manager.cards["vdc"]
        card.edition = "a" * 64
        other = "b" * 64
        reply = self.save_files({"save-0000.sav": b"one"}, edition=other)
        self.assertEqual((reply["ok"], reply.get("error", {}).get("code")), (False, "card_mismatch"))
        self.assertFalse((self.save_dir() / "save.json").exists(), "nothing of it written")
        self.assertEqual(self.asked(edition=other).get("error", {}).get("code"), "card_mismatch")
        # The same edition, or a request that names none (an edition not
        # known to the session), as before.
        self.assertTrue(self.save_files({"save-0000.sav": b"one"}, edition="a" * 64)["ok"])
        self.assertTrue(self.save_files({"save-0000.sav": b"two"})["ok"])
        self.assertEqual(self.asked(edition="a" * 64)["units"], self.digests({"save-0000.sav": b"two"}))

    def test_a_save_is_read_to_its_end_whatever_each_read_returns(self):
        import errno
        data = bytes(range(256)) * 40
        (self.tmp / "piece.json").write_bytes(data)
        fd = os.open(self.tmp, os.O_RDONLY | os.O_DIRECTORY)
        self.addCleanup(os.close, fd)
        real = os.read
        with patch.object(os, "read", lambda descriptor, count: real(descriptor, min(count, 7))):
            self.assertEqual(card_saves._read_regular(fd, "piece.json", len(data) + 1), data)
            self.assertEqual(card_saves._read_regular(fd, "piece.json", 1000), data[:1000], "never past the bound")

        def failing(descriptor, count):
            raise OSError(errno.EIO, "Input/output error")
        with patch.object(os, "read", failing), self.assertRaises(OSError):
            card_saves._read_regular(fd, "piece.json", len(data) + 1)

    def test_bounds_follow_the_card(self):
        self.assertEqual(cardd.save_bounds({}), (cardd.SAVE_MAX_BYTES, cardd.SAVE_FILE_MAX_BYTES))
        payload, file_bound = cardd.save_bounds({"saves_max_bytes": 3 * 1024 * 1024})
        self.assertEqual(payload, 4 * 1024 * 1024 + 64 * 1024); self.assertEqual(file_bound, payload + 8 * 1024)


class NamingGenerationSaveTests(unittest.TestCase):
    """Naming generations on the card side: a card's saves are written in its own
    generation's format, and the console, not the game, refuses to hand out
    an envelope of the other generation, for single-object and directory saves."""

    FORMATS = {"mun": "mun-save/1", "earlier": "neptune-save/1"}
    DIRECTORY = {"saves_directory": ".Sample/save", "saves_units": ["*.sav"], "saves_checks": ["zlib-xml"],
                 "saves_max_bytes": 1024 * 1024}

    def setUp(self):
        import tempfile
        self.tmp = Path(tempfile.mkdtemp())
        self.game_dir = self.tmp / "saves" / "mun.collect"
        self.game_dir.mkdir(parents=True)
        (self.tmp / "work").mkdir()

    def envelope(self, fmt, n=1, **extra):
        return (json.dumps({"format": fmt, "game": "mun.collect", "schema": 1, "payload": {"n": n}, **extra}) + "\n").encode()

    def files_envelope(self, fmt, data=b"<Save/>", compress=True, **extra):
        # The card declares its units zlib-xml: a unit is what such a game writes.
        import base64, hashlib, zlib
        data = zlib.compress(data) if compress else data
        payload = {"files": [{"path": "save-0000.sav", "size": len(data), "sha256": hashlib.sha256(data).hexdigest(),
                              "data": base64.b64encode(data).decode()}]}
        return self.envelope(fmt, payload_kind="files", **extra).replace(b'{"n": 1}', json.dumps(payload).encode())

    def handout(self, info):
        target = self.tmp / "work" / "save.json"
        if target.exists():
            target.unlink()
        return card_saves._copy_save_out(self.tmp, info, target, log=cardd.log), target

    def test_each_generation_writes_its_own_format(self):
        for naming, expected in (("mun", "mun-save/1"), ("earlier", "neptune-save/1"), (None, "neptune-save/1")):
            with self.subTest(naming=naming):
                import tempfile
                root = Path(tempfile.mkdtemp())
                info = game_info(**({"naming": naming} if naming else {}))
                h = Harness(mounter=RealDirMounter(root), validator=lambda mount, info=info: dict(info))
                h.manager.device_added("vdc", "NPT-game", "/dev/vdc"); h.pump()
                card = h.manager.snapshot()["cards"][0]
                replies = []
                h.manager.save({"type": "save", "slot": "c1", "insertion": card["insertion"], "serial": "NPT-game",
                                "version": "0.1.0", "game": "mun.collect", "session": "s1", "schema": 1,
                                "payload": {"x": 1}}, replies.append)
                h.pump()
                self.assertTrue(replies[-1]["ok"], replies)
                saved = json.loads((root / "c1" / "saves" / "mun.collect" / "save.json").read_text())
                self.assertEqual(saved["format"], expected)

    def test_single_object_save_of_the_other_generation_uses_the_previous_one(self):
        for naming, other in (("mun", "earlier"), ("earlier", "mun")):
            with self.subTest(card=naming):
                (self.game_dir / "save.json").write_bytes(self.envelope(self.FORMATS[other], 3))
                (self.game_dir / "save.json.prev").write_bytes(self.envelope(self.FORMATS[naming], 2))
                out, target = self.handout(game_info(naming=naming))
                self.assertEqual((out["copied"], out["recovered"]), (True, True))
                handed = json.loads(target.read_bytes())
                self.assertEqual((handed["format"], handed["payload"]), (self.FORMATS[naming], {"n": 2}))
                self.assertEqual(handed["recovered_from"], "save.json.prev")

    def test_single_object_save_of_the_other_generation_without_a_previous_one_is_not_handed_out(self):
        (self.game_dir / "save.json").write_bytes(self.envelope("neptune-save/1", 3))
        for previous in (None, self.envelope("neptune-save/1", 2), b"not json"):
            with self.subTest(previous=previous):
                prev = self.game_dir / "save.json.prev"
                if previous is None:
                    prev.unlink(missing_ok=True)
                else:
                    prev.write_bytes(previous)
                out, target = self.handout(game_info(naming="mun"))
                self.assertEqual((out["copied"], out["error"]["code"]), (False, "save_other_generation"))
                self.assertFalse(target.exists(), "a game that reads both formats must not see it")
                self.assertIn(b"neptune-save/1", (self.game_dir / "save.json").read_bytes(), "left on the card")

    def test_a_single_object_file_that_is_not_an_envelope_is_still_handed_to_the_game(self):
        (self.game_dir / "save.json").write_bytes(b"garbage {")
        out, target = self.handout(game_info(naming="mun"))
        self.assertTrue(out["copied"])
        self.assertEqual(target.read_bytes(), b"garbage {")

    def test_a_current_save_of_the_other_generation_is_moved_aside_when_the_game_saves(self):
        info = game_info(naming="mun")
        card = cardd.Card(slot="c1", device="vdc", serial="NPT-game", state="valid", active=True, info=info, mount=str(self.tmp))
        (self.game_dir / "save.json").write_bytes(self.envelope("neptune-save/1", 3))
        outcome = card_saves._write_save(FakeMounter(), card, info, self.envelope("mun-save/1", 4), 0, lambda: 0, log=cardd.log)
        self.assertTrue(outcome["ok"], outcome)
        aside = list(self.game_dir.glob("save.json.damaged-*"))
        self.assertEqual(len(aside), 1)
        self.assertEqual(aside[0].read_bytes(), self.envelope("neptune-save/1", 3), "kept byte for byte")
        self.assertFalse((self.game_dir / "save.json.prev").exists(), "never the previous copy of this card")

    def test_directory_save_of_the_other_generation_falls_back_or_is_refused(self):
        info = game_info(naming="mun", **self.DIRECTORY)
        (self.game_dir / "save.json").write_bytes(self.files_envelope("neptune-save/1", b"<old/>"))
        (self.game_dir / "save.json.prev").write_bytes(self.files_envelope("mun-save/1", b"<prev/>"))
        out, target = self.handout(info)
        self.assertEqual((out["copied"], out["recovered"]), (True, True))
        self.assertEqual(json.loads(target.read_bytes())["format"], "mun-save/1")
        (self.game_dir / "save.json.prev").write_bytes(self.files_envelope("neptune-save/1", b"<prev/>"))
        out, target = self.handout(info)
        self.assertEqual((out["copied"], out["error"]["code"]), (False, "save_other_generation"))
        self.assertFalse(target.exists())
        # The same envelopes are valid on a card of the earlier generation.
        out, target = self.handout(game_info(naming="earlier", **self.DIRECTORY))
        self.assertEqual((out["copied"], out["recovered"]), (True, False))


    def test_a_previous_copy_is_handed_out_only_if_the_launcher_would_restore_it(self):
        # A directory-save game cannot tell the player its save is damaged:
        # the console falls back to save.json.prev, and must not hand out one
        # the launcher then refuses (docs/saves.md).
        info = game_info(naming="mun", **self.DIRECTORY)
        refused = {
            "a unit failing its check": self.files_envelope("mun-save/1", b"<prev/>", compress=False),
            "another game's": self.files_envelope("mun-save/1", b"<prev/>", game="other.game"),
            "another schema": self.files_envelope("mun-save/1", b"<prev/>", schema=2),
        }
        for what, previous in refused.items():
            with self.subTest(what):
                (self.game_dir / "save.json").write_bytes(b"{torn")
                (self.game_dir / "save.json.prev").write_bytes(previous)
                out, target = self.handout(info)
                self.assertEqual((out["copied"], out["error"]["code"]), (False, "save_damaged"))
                self.assertFalse(target.exists())
        (self.game_dir / "save.json.prev").write_bytes(self.files_envelope("mun-save/1", b"<prev/>"))
        out, target = self.handout(info)
        self.assertEqual((out["copied"], out["recovered"]), (True, True))

    def test_a_save_of_countless_small_values_is_refused_without_parsing_it(self):
        import time, tracemalloc
        info = game_info(naming="mun", **dict(self.DIRECTORY, saves_max_bytes=8 * 1024 * 1024))
        _, limit = cardd.save_bounds(info)
        (self.game_dir / "save.json").write_bytes(b"{torn")
        (self.game_dir / "save.json.prev").write_bytes(b"[" + b"0," * (limit // 2 - 8) + b"0]")
        tracemalloc.start()
        started = time.perf_counter()
        try:
            out, _ = self.handout(info)
            seconds, peak = time.perf_counter() - started, tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        self.assertEqual(out["error"]["code"], "save_damaged")
        self.assertLess(peak, 64 * 1024 * 1024, "parsed into objects")
        self.assertLess(seconds, 1.0)


class ReaderSlotTests(unittest.TestCase):
    """A board's card reader (MUN_CARDD_SLOTS): only a whole disk under the
    named controller is a card, named by its CID; the board's other disks,
    the system's eMMC among them, never are. Checked on a sysfs tree laid out
    as the Dragon Q6A's (2026-11-12)."""

    SLOT = "devices/platform/soc@0/8804000.mmc"
    CID = "1b534d454231515430c1b2c3d40169b2"

    def setUp(self):
        import tempfile
        self.sys = Path(tempfile.mkdtemp())
        self.addCleanup(__import__("shutil").rmtree, self.sys)
        (self.sys / "block").mkdir()
        self.disk("mmcblk1", f"{self.SLOT}/mmc_host/mmc1/mmc1:aaaa", cid=self.CID)               # the microSD slot
        self.disk("mmcblk0", "devices/platform/soc@0/7c4000.mmc/mmc_host/mmc0/mmc0:0001",
                  cid="45010044413230313601d7a3b2c10e2d")                                         # the eMMC: the system
        self.disk("sda", "devices/platform/soc@0/a600000.usb/xhci-hcd.1.auto/usb2/2-1/2-1:1.0/host0/target0:0:0/0:0:0:0")
        self.disk("vdc", "devices/platform/a003c00.virtio_mmio/virtio1", serial="NPT-card01")
        # A controller whose name starts like the slot's, to catch a prefix of a name.
        self.disk("mmcblk2", "devices/platform/soc@0/8804000.mmc2/mmc_host/mmc2/mmc2:aaaa", cid=self.CID)

    def disk(self, name, parent, cid=None, serial=None):
        real = self.sys / parent / "block" / name
        real.mkdir(parents=True)
        if cid is not None:
            (self.sys / parent / "cid").write_text(cid + "\n")
            (real / "device").symlink_to(self.sys / parent)
        if serial is not None:
            (real / "serial").write_text(serial + "\n")
        (self.sys / "block" / name).symlink_to(real)

    def found(self, slots):
        with patch.object(cardd, "SYS_ROOT", self.sys), patch.object(cardd, "SLOTS", slots):
            return {name: serial for name, serial, _ in cardd.enumerate_devices()}

    def test_without_a_reader_only_virtio_cards_are_found(self):
        self.assertEqual(self.found(()), {"vdc": "NPT-card01"})

    def test_the_slots_card_is_found_by_its_cid_and_nothing_else_of_the_board(self):
        self.assertEqual(self.found((self.SLOT,)), {"vdc": "NPT-card01", "mmcblk1": f"NPT-sd-{self.CID}"})

    def test_a_card_without_a_readable_cid_is_not_a_card(self):
        (self.sys / self.SLOT / "mmc_host/mmc1/mmc1:aaaa/cid").write_text("not hex\n")
        self.assertEqual(self.found((self.SLOT,)), {"vdc": "NPT-card01"})

    def test_the_reader_is_read_from_the_environment(self):
        script = ("import os, sys; sys.path.insert(0, sys.argv[1]); os.environ['MUN_CARDD_SLOTS'] = "
                  "'/devices/platform/soc@0/8804000.mmc/:/x/'; import cardd; print(cardd.SLOTS)")
        import subprocess
        out = subprocess.run([sys.executable, "-c", script, str(ROOT / "services" / "mun-cardd")],
                             capture_output=True, text=True, env=dict(os.environ, PYTHONPATH=str(ROOT / "tools" / "mun-card")))
        self.assertEqual(out.stdout.strip(), "('devices/platform/soc@0/8804000.mmc', 'x')", out.stderr)


class UnmountWithoutProcessesTests(unittest.TestCase):
    """A card refused, or gone, whose unmount cannot even start: no process
    and no thread to be had, as when the card service has reached its task
    limit. The shell still hears the refusal or the removal; the mount is
    kept as it really is, never forgotten while it stands; a safe release
    meanwhile is refused, not reported as done; and once processes can
    start again the service's loop gets the unmount it owes through."""

    TARGET = "/run/mun/cards/c1"

    def setUp(self):
        self.mounted = set()
        self.processes = True
        self.failures = []
        mounted = self.mounted
        real_start = threading.Thread.start

        def start(thread):
            if not self.processes:
                raise RuntimeError("can't start new thread")
            return real_start(thread)

        class Mounter(cardd.Mounter):
            def mount(self, card, path):
                target = f"/run/mun/cards/{card.slot}"
                mounted.add(target)
                return target

            @staticmethod
            def mounted(target):
                return target in mounted

        def run(argv, **kwargs):
            if not self.processes:
                raise BlockingIOError(11, "Resource temporarily unavailable")
            if argv[0] == "umount":
                mounted.discard(argv[-1])
            return Mock(returncode=0, stdout="", stderr="")

        def refuse(mount):
            raise CardError("image_has_errors", "El sistema de archivos está marcado con errores")

        for p in (patch.object(cardd.subprocess, "Popen", popen_from(run)),
                  patch.object(cardd.threading.Thread, "start", start),
                  patch.object(Path, "rmdir", lambda self: None)):
            p.start()
            self.addCleanup(p.stop)
        self.h = Harness(mounter=Mounter(Path("/run/mun/cards")), validator=refuse)

    def pump(self):
        # As the service runs its callbacks: one that fails is logged and the
        # loop goes on (main's guard), so a failure shows here as a missing effect.
        for _ in range(500):
            if self.h.pending:
                break
            threading.Event().wait(0.01)
        while self.h.pending:
            try:
                self.h.pending.pop(0)()
            except Exception as exc:  # noqa: BLE001
                self.failures.append(exc)

    def wake(self):
        # What the service's loop does on a wake once a retry is due: the
        # timers that had no thread of their own, then the owed unmounts
        # (main()); then what they scheduled.
        for step in ("run_due", "retry_unmounts"):
            if hasattr(self.h.manager, step):
                getattr(self.h.manager, step)(now=float("inf"))
        self.pump()

    def states(self):
        return [event["card"]["state"] for event in self.h.events if event.get("type") == "card"]

    def test_the_refusal_is_said_and_the_mount_kept_until_it_can_go(self):
        self.h.manager.device_added("vdc", "NPT-bad", "/dev/vdc")
        self.processes = False                  # validation refuses; no umount can start
        self.pump()
        card = self.h.manager.cards["vdc"]
        self.assertEqual(self.states()[-1], "invalid", "the shell must hear the refusal")
        self.assertEqual(card.mount, self.TARGET, "a mount that stands is not forgotten")
        self.assertIn(self.TARGET, self.mounted)
        self.assertEqual(self.failures, [])
        replies = []
        self.h.manager.release({"type": "release", "serial": "NPT-bad"}, replies.append)
        self.assertFalse(replies[-1]["ok"], "not safe to remove while it is mounted")
        self.assertNotIn("released", self.states())
        self.wake()                             # still no process: still owed
        self.assertEqual(card.mount, self.TARGET)
        self.processes = True
        self.wake()
        self.assertIsNone(card.mount)
        self.assertNotIn(self.TARGET, self.mounted)
        self.h.manager.release({"type": "release", "serial": "NPT-bad"}, replies.append)
        self.assertTrue(replies[-1]["ok"], replies[-1])
        self.assertEqual(self.states()[-1], "released")
        self.assertEqual(self.h.manager.unmounts_owed, {}, "nothing is tried again once it is unmounted")

    def test_a_card_gone_while_its_unmount_cannot_start_is_unmounted_later(self):
        self.h.manager.device_added("vdc", "NPT-bad", "/dev/vdc")
        self.pump()
        self.mounted.add(self.TARGET)           # refused and unmounted; mounted again for this case
        card = next(iter(self.h.manager.cards.values()))
        card.mount = self.TARGET
        self.processes = False
        try:                                    # as main's guard runs it
            self.h.manager.device_removed("vdc")
        except Exception as exc:  # noqa: BLE001
            self.failures.append(exc)
        self.assertIn("removed", [event.get("type") for event in self.h.events], "the shell must hear the removal")
        self.assertIn(self.TARGET, self.mounted, "the mount stands")
        self.assertIn("c1", self.h.manager.unmounts_owed)
        replies = []
        self.h.manager.release({"type": "release", "serial": "NPT-bad"}, replies.append)
        self.assertFalse(replies[-1]["ok"], "gone but still mounted: not a safe removal either")
        self.processes = True
        self.wake()
        self.assertNotIn(self.TARGET, self.mounted)
        self.assertEqual(self.h.manager.unmounts_owed, {})

    def test_a_timer_without_a_thread_runs_from_the_loop(self):
        ran = []
        self.processes = False
        try:                                    # as main's guard runs a callback
            self.h.manager.later(5.0, lambda: ran.append(True))
        except Exception as exc:  # noqa: BLE001
            self.failures.append(exc)
        self.assertEqual(ran, [], "not before it is due")
        self.processes = True
        self.wake()
        self.assertEqual(ran, [True], "a timer that had no thread still runs")

    def test_a_timer_that_fails_costs_the_others_nothing(self):
        ran = []

        def broken():
            raise OSError("broken")

        self.processes = False
        for fn in (broken, lambda: ran.append(True)):
            try:
                self.h.manager.later(1.0, fn)
            except Exception as exc:  # noqa: BLE001
                self.failures.append(exc)
        self.processes = True
        try:                                    # as main's guard runs the loop's step
            self.wake()
        except Exception as exc:  # noqa: BLE001
            self.failures.append(exc)
        self.assertEqual(ran, [True], "the timer after the failing one still runs")

    def test_an_export_that_cannot_be_removed_inline_does_not_stop_its_caller(self):
        self.processes = False
        with patch.object(cardd, "_remove_tree", side_effect=OSError(30, "Read-only file system")):
            cardd._remove_in_background(Path("/run/mun/shape/0000000000000000.1"))

    def test_an_export_removed_without_a_thread_is_removed_at_once(self):
        import tempfile
        export = Path(tempfile.mkdtemp()) / "insertion.1"
        (export / "world").mkdir(parents=True)
        (export / "world" / "a.png").write_bytes(b"x")
        self.processes = False
        cardd._remove_in_background(export)
        self.assertFalse(export.exists())


class SaveThreadStartTests(unittest.TestCase):
    """A save that cannot even start its worker (the system refuses a new
    thread) fails at once and leaves the card free, as a save that fails."""

    def test_a_save_whose_worker_cannot_start_fails_and_frees_the_card(self):
        import tempfile
        root = Path(tempfile.mkdtemp())
        info = game_info(naming="mun")
        h = Harness(mounter=RealDirMounter(root), validator=lambda mount, info=info: dict(info))
        h.manager.device_added("vdc", "NPT-game", "/dev/vdc"); h.pump()
        card = h.manager.snapshot()["cards"][0]
        request = {"type": "save", "slot": "c1", "insertion": card["insertion"], "serial": "NPT-game",
                   "version": "0.1.0", "game": "mun.collect", "session": "s1", "schema": 1, "payload": {"x": 1}}
        replies = []
        with patch.object(cardd.threading.Thread, "start", side_effect=RuntimeError("can't start new thread")):
            h.manager.save(dict(request), replies.append)
        h.pump()
        self.assertEqual((replies[-1]["ok"], replies[-1]["error"]["code"]), (False, "write_failed"))
        self.assertFalse(h.manager.cards["vdc"].saving, "the card is not left saving")
        h.manager.save(dict(request), replies.append)      # and the next save goes through
        h.pump()
        self.assertTrue(replies[-1]["ok"], replies[-1])

    def test_a_card_whose_validation_cannot_start_is_refused_not_left_reading(self):
        h = Harness()
        with patch.object(cardd.threading.Thread, "start", side_effect=RuntimeError("can't start new thread")):
            h.manager.device_added("vdc", "NPT-game", "/dev/vdc")
            h.pump(timeout=0.2)
        card = h.manager.snapshot()["cards"][0]
        self.assertEqual((card["state"], card["error"]["code"]), ("invalid", "internal_error"))
        self.assertNotIn("c1", h.mounter.mounted, "and not left mounted")

    def test_a_stage_whose_worker_cannot_start_is_answered_at_once(self):
        import tempfile
        root = Path(tempfile.mkdtemp())
        info = game_info(naming="mun")
        h = Harness(mounter=RealDirMounter(root), validator=lambda mount, info=info: dict(info))
        h.manager.device_added("vdc", "NPT-game", "/dev/vdc"); h.pump()
        card = h.manager.snapshot()["cards"][0]
        replies = []
        with patch.object(cardd, "LAUNCH_ROOT_PREFIX", str(root) + "/"), \
                patch.object(cardd.threading.Thread, "start", side_effect=RuntimeError("can't start new thread")):
            h.manager.stage({"type": "stage", "slot": "c1", "insertion": card["insertion"], "serial": "NPT-game",
                             "version": "0.1.0", "session": "s1", "dest": str(root / "launch" / "s1")},
                            replies.append)
        self.assertEqual((replies[-1]["ok"], replies[-1]["error"]["code"]), (False, "stage_failed"))

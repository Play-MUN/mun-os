"""The limits the console's processes share, and how each side applies them.

The launcher does not ship the card tool, and the shell is C++, so some
limits are written more than once on purpose. Here the copies are held to
one value, and the readers of a service's socket to the same answer for the
same line: at the limit, one byte either side of it, however the stream is
cut into reads. services/mun-shell/tests/lineframes_test.cpp puts the same
cases to the shell's reader.
"""
import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for part in ("services/mun-launchd", "services/mun-cardd", "tools/mun-card"):
    sys.path.insert(0, str(ROOT / part))

import cardd  # noqa: E402
import card_link  # noqa: E402
import card_saves  # noqa: E402
import card_wire  # noqa: E402
import directory_saves  # noqa: E402
import launch_frames  # noqa: E402
import launchd  # noqa: E402
import runtime_profiles  # noqa: E402
import save_units  # noqa: E402
from mun_card import saves, validate  # noqa: E402

# The launcher's modules that hold a limit or a format.
LAUNCHER = (launchd, launch_frames, runtime_profiles, save_units, directory_saves)
# What the launcher keeps a copy of, and whose value it copies.
LAUNCHER_COPIES = {
    saves: ("DIRECTORY_SAVE_SCHEMA", "ENVELOPE_MAX_SEPARATORS", "INFLATE_FACTOR", "INFLATE_LIMIT",
            "INFLATE_TOTAL_FACTOR", "INFLATING_CHECKS", "JSON_MAX_DEPTH", "SAVE_MAX_BYTES", "XML_INFLATE_LIMIT"),
    cardd: ("PROTOCOL", "SAVE_MAX_BYTES", "SOCKET_GROUP"),
    card_saves: ("SAVE_FORMATS",),
    card_wire: ("MAX_FRAME_BYTES",),
    validate: ("DIRECTORY_SAVES_MAX_BYTES", "SAVE_FORMATS"),
}
# One name, two shapes: the validator's tuple of the profiles a card may ask
# for, the launcher's table of how each is run. Held to the same profiles.
SAME_KEYS = {validate: ("PROFILES",)}
# The same limit under the launcher's own name: (the launcher's, the owner, the owner's).
LAUNCHER_RENAMED = (("MAX_UNIT_FILES", saves, "FILES_PAYLOAD_MAX_FILES"),)


def shell_frame_limit() -> int:
    """kServiceFrameMaxBytes as lineframes.h writes it: a product of integers."""
    header = (ROOT / "services/mun-shell/src/lineframes.h").read_text(encoding="utf-8")
    written = re.search(r"kServiceFrameMaxBytes = ([0-9* ]+);", header).group(1)
    value = 1
    for factor in written.split("*"):
        value *= int(factor)
    return value


class CopiesAgreeTests(unittest.TestCase):
    def test_the_launchers_copies_have_their_owners_values(self):
        for owner, names in LAUNCHER_COPIES.items():
            for name in names:
                copy = next(getattr(module, name) for module in LAUNCHER if hasattr(module, name))
                self.assertEqual(copy, getattr(owner, name), f"{name} differs from {owner.__name__}")
        for name, owner, owners_name in LAUNCHER_RENAMED:
            self.assertEqual(getattr(save_units, name), getattr(owner, owners_name), f"{name} differs from {owner.__name__}")

    def test_every_value_written_twice_is_listed_here(self):
        # A limit that gains a second copy without being held to the first
        # is how copies drift: a shared name must be a listed one.
        def constants(module):
            return {name for name, value in vars(module).items()
                    if name.isupper() and isinstance(value, (int, float, str, tuple, frozenset, dict))}
        launcher = set().union(*(constants(module) for module in LAUNCHER))
        for owner, names in LAUNCHER_COPIES.items():
            self.assertEqual(launcher & constants(owner), set(names) | set(SAME_KEYS.get(owner, ())), owner.__name__)

    def test_the_launcher_runs_the_profiles_a_card_may_ask_for(self):
        self.assertEqual(set(runtime_profiles.PROFILES), set(validate.PROFILES))

    def test_the_shell_the_launcher_and_the_card_service_frame_alike(self):
        self.assertEqual({shell_frame_limit(), launch_frames.MAX_FRAME_BYTES, card_wire.MAX_FRAME_BYTES},
                         {card_wire.MAX_FRAME_BYTES})


def message(size: int, text: str = "") -> bytes:
    """A JSON line of exactly `size` bytes, newline included."""
    head, tail = b'{"t":"' + text.encode("utf-8"), b'"}\n'
    return head + b"x" * (size - len(head) - len(tail)) + tail


def read(stream: bytes, step: int, limit: int):
    """The messages a reader hands out for `stream` in reads of `step`
    bytes, and whether it refused a line."""
    reader, out = launch_frames.LineReader(limit=limit), []
    for start in range(0, len(stream), step):
        try:
            out.extend(reader.feed(stream[start:start + step]))
        except launch_frames.FrameTooLarge as too_long:
            return out + too_long.messages, True
    return out, False


class ReaderAtTheLimitTests(unittest.TestCase):
    def around(self, limit, steps):
        under, exact, over = message(limit - 1), message(limit), message(limit + 1)
        for step in steps:
            with self.subTest(limit=limit, step=step):
                self.assertEqual(read(under, step, limit), ([json.loads(under)], False))
                self.assertEqual(read(exact, step, limit), ([json.loads(exact)], False))
                self.assertEqual(read(over, step, limit), ([], True))
                self.assertEqual(read(over[:limit], step, limit), ([], True), "refused before its newline")
                self.assertEqual(read(over[:limit - 1], step, limit), ([], False), "still waiting")

    def test_every_way_of_cutting_a_small_stream(self):
        self.around(64, range(1, 67))

    def test_the_real_limit(self):
        limit = launch_frames.MAX_FRAME_BYTES
        self.around(limit, (4096, 65536, limit + 1))

    def test_two_messages_and_split_characters(self):
        first, second = message(40, "ñ€𝄞"), message(24)
        for step in range(1, len(first) + len(second) + 1):
            with self.subTest(step=step):
                self.assertEqual(read(first + second, step, 64), ([json.loads(first), json.loads(second)], False))
        self.assertEqual(json.loads(first)["t"][:3], "ñ€𝄞")

    def test_whole_lines_before_a_refused_one_are_handed_out_once_however_the_stream_is_cut(self):
        first, second, after = message(40, "ñ€𝄞"), message(24), message(30)
        for over in (message(65), message(65)[:64]):           # ended, and not
            stream = first + second + over + after
            for step in range(1, len(stream) + 1):
                with self.subTest(step=step, ended=over.endswith(b"\n")):
                    self.assertEqual(read(stream, step, 64), ([json.loads(first), json.loads(second)], True),
                                     "the two before it, once each; nothing of what follows")

    def test_the_lines_before_it_come_with_the_refusal_only_when_not_handed_out_already(self):
        reader = launch_frames.LineReader(limit=64)
        self.assertEqual(reader.feed(message(24)), [json.loads(message(24))])
        with self.assertRaises(launch_frames.FrameTooLarge) as refused:
            reader.feed(message(30) + message(65))
        self.assertEqual(refused.exception.messages, [json.loads(message(30))])
        with self.assertRaises(launch_frames.FrameTooLarge) as refused:
            reader.feed(message(65))
        self.assertEqual(refused.exception.messages, [])

    def test_nothing_is_kept_after_a_refused_line(self):
        reader = launch_frames.LineReader(limit=64)
        with self.assertRaises(launch_frames.FrameTooLarge):
            reader.feed(message(65) + message(24))
        self.assertEqual(reader.feed(message(24)), [json.loads(message(24))])


class SenderAndReaderTests(unittest.TestCase):
    """What the card service writes at its limit is what its readers take."""

    def frame_of(self, size):
        card = {"type": "card", "card": {"state": "valid", "info": {"title": "T", "cover_data": ""}}}
        room = size - len(card_wire.encode_frame(card, cardd.log))
        card["card"]["info"]["cover_data"] = "x" * room
        return card_wire.encode_frame(card, cardd.log)

    def test_a_frame_of_exactly_the_limit_is_sent_whole_and_read(self):
        limit = card_wire.MAX_FRAME_BYTES
        frame = self.frame_of(limit)
        self.assertEqual(len(frame), limit)
        (received,), refused = read(frame, 65536, limit)
        self.assertFalse(refused)
        self.assertEqual(received, json.loads(frame))
        self.assertGreater(len(received["card"]["info"]["cover_data"]), limit - 200)

    def test_one_byte_more_travels_without_its_cover(self):
        limit = card_wire.MAX_FRAME_BYTES
        frame = self.frame_of(limit + 1)
        self.assertLess(len(frame), limit)
        (received,), refused = read(frame, 65536, limit)
        self.assertFalse(refused)
        self.assertEqual(received["card"]["state"], "valid")
        self.assertNotIn("x" * 64, frame.decode("utf-8"))


if __name__ == "__main__":
    unittest.main()


class LauncherReadersTests(unittest.TestCase):
    """Each place the launcher reads lines acts once on what came before a
    line it refuses, in one read or in two."""

    REQUEST = b'{"type":"status"}\n'

    def shell_client(self):
        import contextlib, io, shutil, socket, tempfile
        folder = Path(tempfile.mkdtemp(prefix="ml"))
        self.addCleanup(shutil.rmtree, folder, True)
        manager = type("Manager", (), {"state": "idle", "snapshot": lambda self: {"type": "snapshot", "state": "idle"}})()
        server = launchd.Server(folder / "l.sock", manager)
        with contextlib.redirect_stdout(io.StringIO()):
            listener = server.start()
        self.addCleanup(listener.close)
        shell = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.addCleanup(shell.close)
        shell.settimeout(2)
        shell.connect(str(folder / "l.sock"))
        conn = server.accept()
        self.addCleanup(conn.close)
        return server, conn, shell

    def answers(self, shell) -> list:
        data = b""
        while True:
            chunk = shell.recv(65536)
            if not chunk:
                break
            data += chunk
        return [json.loads(line)["type"] for line in data.splitlines()]

    def test_the_shells_request_before_a_line_with_no_end_is_answered_once_and_the_client_dropped(self):
        long = b"A" * (launchd.CLIENT_LINE_MAX + 1)
        for pieces in ([self.REQUEST + long], [self.REQUEST, long]):
            with self.subTest(reads=len(pieces)):
                server, conn, shell = self.shell_client()
                alive = True
                for piece in pieces:
                    for start in range(0, len(piece), 2048):
                        if not alive:
                            break                       # dropped: the rest of the line has no reader
                        shell.sendall(piece[start:start + 2048])
                        while alive and self.pending(conn):
                            alive = server.handle(conn)
                self.assertFalse(alive)
                self.assertNotIn(conn, server.clients)
                self.assertEqual(self.answers(shell), ["snapshot", "snapshot"], "the greeting, and the one answer")

    @staticmethod
    def pending(conn) -> bool:
        import select
        return bool(select.select([conn], [], [], 0)[0])

    def test_a_command_reads_its_answer_from_before_a_refused_line(self):
        reader = launch_frames.LineReader(limit=64)
        got = []
        with self.assertRaises(launch_frames.FrameTooLarge):
            for told in card_link.read_lines(reader, message(24, "a") + message(65)):
                got.append(told)
        self.assertEqual(got, [json.loads(message(24, "a"))])
        self.assertEqual(list(card_link.read_lines(launch_frames.LineReader(limit=64), message(24, "b"))),
                         [json.loads(message(24, "b"))])

    def test_a_line_no_reader_would_take_is_not_written(self):
        with self.assertRaises(ValueError):
            launch_frames.encode_line({"type": "snapshot", "title": "t" * launch_frames.MAX_FRAME_BYTES})
        exact = {"type": "x", "t": ""}
        exact["t"] = "t" * (launch_frames.MAX_FRAME_BYTES - len(launch_frames.encode_line(exact)))
        self.assertEqual(len(launch_frames.encode_line(exact)), launch_frames.MAX_FRAME_BYTES)

    def test_an_answer_of_the_card_service_that_never_ends_is_not_gathered_without_bound(self):
        import shutil, socket, tempfile, threading
        folder = Path(tempfile.mkdtemp(prefix="ml"))
        self.addCleanup(shutil.rmtree, folder, True)
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.addCleanup(listener.close)
        listener.bind(str(folder / "c.sock"))
        listener.listen(1)
        sent = []

        def endless():
            conn, _ = listener.accept()
            conn.settimeout(5)
            try:
                conn.recv(65536)
                while sum(sent) < 4 * launch_frames.MAX_FRAME_BYTES:
                    sent.append(conn.send(b"A" * 65536))
            except OSError:
                pass                      # the launcher stopped reading and closed
            finally:
                conn.close()
        thread = threading.Thread(target=endless, daemon=True)
        thread.start()
        answered, got = threading.Event(), []
        original, card_link.CARDD_CONTROL = card_link.CARDD_CONTROL, folder / "c.sock"
        self.addCleanup(setattr, card_link, "CARDD_CONTROL", original)
        card_link.stage_via_cardd({"type": "release", "serial": "NPT-x"}, lambda reply: (got.append(reply), answered.set()))
        self.assertTrue(answered.wait(10))
        thread.join(5)
        self.assertEqual((got[0]["ok"], got[0]["error"]["code"]), (False, "prepare_failed"))
        self.assertLess(sum(sent), 4 * launch_frames.MAX_FRAME_BYTES, "it stopped reading at the limit of a line")


class ControlSocketTests(unittest.TestCase):
    """The card service's control socket: its own line limit, held before
    anything is decoded, for a line that has ended and one that has not."""

    def dispatched(self, stream: bytes, step: int):
        from unittest.mock import Mock
        server = card_wire.ControlServer(Path("/unused"), Mock(), log=cardd.log)
        conn, replies = Mock(), []
        server.buffers[conn] = b""
        server._reply = lambda conn, told: replies.append(told.get("error", {}).get("message"))
        for start in range(0, len(stream), step):
            conn.recv.return_value = stream[start:start + step]
            if not server.handle(conn):
                break
        return [call.args[0]["n"] for call in server.manager.release.call_args_list], replies, conn in server.buffers

    @staticmethod
    def request(size: int, n: int = 0) -> bytes:
        head = b'{"type":"release","n":%d,"serial":"NPT-test"}' % n
        return head + b" " * (size - len(head) - 1) + b"\n"

    def test_a_line_at_the_limit_is_taken_and_one_byte_more_is_not_however_it_is_cut(self):
        limit = card_wire.CONTROL_LINE_MAX_BYTES
        for step in (4096, 65536, limit - 1, limit, limit + 1, limit + 2):
            with self.subTest(step=step):
                self.assertEqual(self.dispatched(self.request(limit - 1), step), ([0], [], True))
                self.assertEqual(self.dispatched(self.request(limit), step), ([0], [], True))
                self.assertEqual(self.dispatched(self.request(limit + 1), step), ([], ["Petición demasiado grande"], False))
                self.assertEqual(self.dispatched(self.request(limit + 1)[:limit], step),
                                 ([], ["Petición demasiado grande"], False), "refused before its newline")
                self.assertEqual(self.dispatched(self.request(limit + 1)[:limit - 1], step), ([], [], True), "still waiting")

    def test_requests_before_a_refused_line_are_handled_once_and_nothing_after_it(self):
        limit = card_wire.CONTROL_LINE_MAX_BYTES
        stream = self.request(60, 1) + self.request(70, 2) + self.request(limit + 1, 3) + self.request(60, 4)
        for step in (1 << 20, 65536, 4096, 61, 60, 59, 7):
            with self.subTest(step=step):
                self.assertEqual(self.dispatched(stream, step), ([1, 2], ["Petición demasiado grande"], False))

    def test_a_request_nested_past_the_bound_is_refused_without_being_parsed(self):
        deep = b'{"type":"release","serial":' + b"[" * 100000 + b"]" * 100000 + b"}\n"
        self.assertLess(len(deep), card_wire.CONTROL_LINE_MAX_BYTES + 100000)
        short = b'{"type":"release","n":5,"serial":' + b"[" * 70 + b"]" * 70 + b"}\n"
        self.assertEqual(self.dispatched(short + self.request(60, 6), 65536), ([6], ["JSON inválido"], True))
        within = b'{"type":"release","n":7,"serial":' + b"[" * 60 + b"]" * 60 + b"}\n"
        self.assertEqual(self.dispatched(within, 65536), ([7], [], True))

    def test_the_largest_save_the_launcher_forwards_fits_in_a_line(self):
        payload = {"k": "é" * ((saves.SAVE_MAX_BYTES - 8) // 2)}
        self.assertLessEqual(len(json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()), saves.SAVE_MAX_BYTES)
        forwarded = {"type": "save", "slot": "c999", "insertion": "f" * 16, "serial": "NPT-lib-" + "f" * 16,
                     "version": "9" * validate.VERSION_MAX_CHARS, "game": "a" * 64, "session": "s" * 64, "schema": 1,
                     "payload": payload}
        line = (json.dumps(forwarded, ensure_ascii=False) + "\n").encode("utf-8")
        self.assertLessEqual(len(line), card_wire.CONTROL_LINE_MAX_BYTES)

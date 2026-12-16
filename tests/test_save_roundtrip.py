"""A directory save from the game's file to the next launch (docs/saves.md).

The launcher's session and capture and the card service's manager and
write are the real ones, joined here as the control socket joins them.
What each case reads back is what the card service would hand the next
launch (`_copy_save_out`): the bytes, not what either service believes.

Stood in for: the game (files written into its save directory), the
mount (a temporary directory), the directory watch, the session's clock,
and the transport, which can lose an answer as a socket that timed out
does, or be down."""
import base64
import builtins
import contextlib
import errno
import functools
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import unittest
import zlib
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_cardd_saves as card_side  # noqa: E402
import card_saves  # noqa: E402
import test_directory_saves as launcher_side  # noqa: E402

import card_link  # noqa: E402 - beside the launcher, which is imported by now
import directory_saves  # noqa: E402
import save_units  # noqa: E402

cardd, launchd = card_side.cardd, launcher_side.launchd
A, B = launcher_side.SLOT, launcher_side.SLOT2
# A third state of the same unit, as valid as the other two.
C = zlib.compress(b"<Flag a='3'/><Pos x='4' y='4'/>\n\0")
UNIT = "save-0000.sav"
TIMEOUT = {"ok": False, "error": {"code": "save_timeout", "message": "El lector no respondió al guardado"}}
NOT_SENT = {"ok": False, "error": {"code": "save_failed", "message": "No se pudo hablar con el lector de tarjetas"}}


class RemovingRunner(launcher_side.TempRunner):
    """As the launcher's own runner: a session's directory goes with it."""

    def remove_dir(self, sid):
        super().remove_dir(sid)
        shutil.rmtree(self.root / sid, ignore_errors=True)


class Rig:
    """One session of a directory-save game over one card."""

    def __init__(self, case):
        self.case = case
        self.disk = Path(tempfile.mkdtemp())
        case.addCleanup(shutil.rmtree, self.disk, True)
        self.info = card_side.game_info(**launcher_side.sample_card()["info"])
        self.cards = card_side.Harness(mounter=card_side.RealDirMounter(self.disk), validator=lambda mount: self.info)
        self.cards.manager.device_added("vdc", "NPT-aq", "/dev/vdc")
        self.cards.pump()
        self.card = self.cards.manager.cards["vdc"]
        self.card.insertion = "ins-1"            # the insertion the session was started from

        self.session = launcher_side.SessionTests()
        self.h, self.sid = self.session.start()
        self.runner = self.h.runner = self.h.m.runner = self._removing(self.h.runner)
        case.addCleanup(shutil.rmtree, self.runner.root, True)

        self.gate = threading.Event()            # set: writes go through; clear: they wait
        self.gate.set()
        self.fail_write = {}                     # nth write (from 0) -> the CardError it ends with
        self.writes = self.active = self.most_active = 0
        self.entered = threading.Event()
        self.lose = set()                        # requests whose answer never reaches the launcher
        self.down = False                        # the card service cannot be reached
        self.unsent = False                      # no save can be sent, as when its thread cannot start; questions can
        self.requests = []                       # (reply to the launcher, whether a write was under way)
        self.answers = []                        # (request, ok, code) as the card service answered
        self.questions = []                      # what the card service told of what the card holds (save_state)
        self.before_told = None                  # run once the card service has answered a question, before the launcher hears
        self.delayed = set()                     # saves the card service has not taken from its socket yet
        self.held_back = {}                      # number -> (request, reply) of those
        self.h.m.saver = self._link
        self.stopped_at = None

        real = cardd._write_save

        def write(*args, **kwargs):
            number, self.writes = self.writes, self.writes + 1
            self.active += 1
            self.most_active = max(self.most_active, self.active)
            self.entered.set()
            try:
                if not self.gate.wait(10):
                    raise RuntimeError("the test never let the write go on")
                if number in self.fail_write:
                    raise self.fail_write[number]
                return real(*args, **kwargs)
            finally:
                self.active -= 1
        for target, name, value in ((card_saves, "PAYLOAD_OWNER_UID", os.getuid()),
                                    (cardd, "LAUNCH_ROOT_PREFIX", str(self.runner.root) + "/"),          # where a launch is staged
                                    (card_saves, "LAUNCH_ROOT_PREFIX", str(self.runner.root) + "/"),     # where a payload is read
                                    (cardd, "_write_save", write)):
            patcher = patch.object(target, name, value)
            patcher.start()
            case.addCleanup(patcher.stop)

    @staticmethod
    def _removing(runner):
        runner.__class__ = RemovingRunner
        return runner

    def _link(self, request, reply):
        if request.get("type") == "save_state":
            # A question on the same socket, as the control socket takes it;
            # numbered apart from the saves the cases count.
            if self.down:
                reply({"ok": False, "error": {"code": "save_state_failed", "message": "No se pudo hablar con el lector de tarjetas"}})
                return

            def told(outcome):
                self.questions.append(outcome)
                if self.before_told is not None:
                    hook, self.before_told = self.before_told, None
                    hook()
                reply(outcome)
            self.cards.manager.save_state(request, told)
            return
        number = len(self.requests)
        self.requests.append((reply, self.card.saving))
        if self.down or self.unsent:
            reply(dict(NOT_SENT))
            return

        def answered(outcome):
            self.answers.append((number, outcome.get("ok"), (outcome.get("error") or {}).get("code")))
            if number not in self.lose:
                reply(outcome)
        if number in self.delayed:
            self.held_back[number] = (request, answered)
            return
        self.cards.manager.save(request, answered)

    def deliver(self, number):
        """The card service takes from its socket, now, a save it had not
        read yet, and writes it to the end."""
        request, answered = self.held_back.pop(number)
        self.cards.manager.save(request, answered)
        for _ in range(40):
            if not (self.cards.pending or self.active or self.card.saving):
                return
            self.cards.pump(0.5)

    def launcher_restarts(self):
        """The launcher stops where it is and another adopts the session: the
        game, its directory and the card service go on as they were."""
        old = self.h
        session = json.loads(json.dumps(old.m.session))
        old.m.sync.close()
        h = launcher_side.Harness(launcher_side.sample_card())
        h.runner = h.m.runner = self.runner
        h.watch, h.savedir, h.time = launcher_side.FakeInotify(), old.savedir, old.time
        h.m.saver = self._link
        platform = directory_saves.CapturePlatform(inotify_factory=lambda: h.watch, root_ids=(os.getuid(), os.getgid()),
                                           lease=self.runner.host.lease)
        h.m.sync_factory = lambda *args, **named: launchd.DirectorySync(*args, platform=platform, **named)
        h.m.adopt(self.sid, session)
        self.case.assertIsNotNone(h.m.sync, "the adopting launcher watches the saves again")
        self.h = h

    # --- the game and the clock ---------------------------------------------
    def game_writes(self, data):
        self.session.write(self.h, UNIT, data)

    def tick(self, seconds=0.5):
        self.h.advance(seconds)

    def settle(self):
        """Let the card service's workers and both loops run until nothing moves."""
        for _ in range(40):
            # A question about what the card holds is read on a worker too
            # (counted as a read of the card, `staging`).
            reading = self.card.staging
            if self.cards.pending or self.active or self.card.saving and self.gate.is_set() or reading:
                self.cards.pump(0.5)
            self.h.pump()
            if not self.cards.pending and not self.h.pending and not (self.card.saving and self.gate.is_set()) \
                    and not self.card.staging:
                return
        self.case.fail("the services never came to rest")

    def game_stops(self):
        self.h.runner.finish(self.sid, code=0)
        self.stopped_at = self.h.time
        self.tick()

    def answer_times_out(self, number):
        """The launcher's socket for that request gives up, as after SAVE_TIMEOUT."""
        self.requests[number][0](dict(TIMEOUT))
        self.h.pump()

    # --- what came of it ------------------------------------------------------
    def next_launch(self, slot="c1"):
        """The unit's bytes as the next launch would be given them, or None."""
        out = self.disk / "offered.json"
        if out.exists():
            out.unlink()
        copied = card_saves._copy_save_out(self.disk / slot, self.info, out, log=cardd.log)
        if not copied.get("copied"):
            return None
        files = json.loads(out.read_bytes())["payload"]["files"]
        return base64.b64decode(files[0]["data"])

    def notes(self):
        saves = self.h.result()["saves"]
        return [note["code"] for note in saves["notes"]], saves["ok"]

    def ended_within_the_deadline(self):
        self.case.assertEqual(self.h.m.state, "idle")
        self.case.assertLessEqual(self.h.time - self.stopped_at, card_link.SAVE_TIMEOUT + 5 + 1)
        self.case.assertLessEqual(self.most_active, 1, "two writes of a card at once")


class OrdinarySaves(unittest.TestCase):
    """The legitimate paths: what they did before, and nothing waited for."""

    def test_a_save_then_a_newer_one_at_exit_gives_the_newer(self):
        rig = Rig(self)
        rig.game_writes(A); rig.tick(); rig.settle()
        rig.game_writes(B); rig.game_stops(); rig.settle()
        rig.ended_within_the_deadline()
        self.assertEqual((rig.next_launch(), rig.notes()), (B, (["saved"], True)))
        self.assertEqual(rig.answers, [(0, True, None), (1, True, None)])
        # No waits added to the ordinary path: no request met a write under
        # way, and the session ended on the tick that saw the game stop.
        self.assertEqual([waited for _, waited in rig.requests], [False, False])
        self.assertEqual(rig.h.time - rig.stopped_at, 0.5)

    def test_nothing_is_held_for_a_save_that_does_not_wait(self):
        rig = Rig(self)
        with patch.object(cardd, "_payload_home", side_effect=AssertionError("asked of a save that did not wait")):
            for data in (A, B, C):
                rig.game_writes(data); rig.tick(); rig.settle()
                self.assertEqual(rig.next_launch(), data)
        self.assertIsNone(rig.card.next_save)

    def test_unchanged_known_data_is_not_written_again(self):
        rig = Rig(self)
        rig.game_writes(A); rig.tick(); rig.settle()
        rig.game_writes(A); rig.game_stops(); rig.settle()
        rig.ended_within_the_deadline()
        self.assertEqual((rig.next_launch(), rig.notes(), len(rig.requests)), (A, (["saved"], True), 1))

    def test_going_back_after_a_confirmed_save_writes_what_the_game_holds(self):
        rig = Rig(self)
        for data in (A, B):
            rig.game_writes(data); rig.tick(); rig.settle()
        rig.game_writes(A); rig.game_stops(); rig.settle()
        rig.ended_within_the_deadline()
        self.assertEqual((rig.next_launch(), rig.notes(), len(rig.requests)), (A, (["saved"], True), 3))


class NewerSaveBehindASlowWrite(unittest.TestCase):
    """The write of A is still under way when the launcher gives up on its
    answer; the game has saved B, or A again, and stopped. What the card
    holds is not known: the last capture asks first, and the question
    waits for A's write to end."""

    def slow_first_write(self, last):
        rig = Rig(self)
        rig.gate.clear()
        rig.lose.add(0)
        rig.game_writes(A); rig.tick()
        self.assertTrue(rig.entered.wait(5), "the first write never started")
        rig.game_writes(last); rig.game_stops()
        self.assertEqual((rig.h.m.state, len(rig.requests)), ("saving", 1), "one write at a time from the launcher too")
        rig.tick(card_link.SAVE_TIMEOUT - 0.5)
        rig.answer_times_out(0)
        return rig

    def test_the_newer_save_is_written_once_the_first_ends(self):
        rig = self.slow_first_write(B)
        self.assertEqual((len(rig.requests), rig.card.asked is not None, rig.answers), (1, True, []),
                         "B is not sent while A is being written: the question about the card waits for it")
        rig.gate.set(); rig.settle()
        rig.ended_within_the_deadline()
        self.assertEqual((rig.next_launch(), rig.notes()), (B, (["saved"], True)))
        self.assertEqual(rig.answers, [(0, True, None), (1, True, None)])

    def test_the_same_save_again_is_safe(self):
        rig = self.slow_first_write(A)
        rig.gate.set(); rig.settle()
        rig.ended_within_the_deadline()
        self.assertEqual((rig.next_launch(), rig.notes()), (A, (["saved"], True)))

    def test_a_writer_that_never_ends_is_given_up_at_the_deadline(self):
        rig = self.slow_first_write(B)
        # The session's one deadline: SAVE_TIMEOUT + 5 from the tick that saw
        # the game stop (0.5 s after it did); 20 s of it have gone by.
        rig.tick(5.6)
        rig.ended_within_the_deadline()
        # B was never sent: not on the card. A may be.
        expected = (["not_saved", "earlier_unconfirmed"], False)
        self.assertEqual(rig.notes(), expected)
        self.assertFalse((rig.runner.root / rig.sid).exists(), "the session and its payloads are gone")
        # The first write ends at last; the question is answered to nobody,
        # and the card holds A.
        rig.gate.set(); rig.settle()
        self.assertEqual((rig.next_launch(), rig.writes), (A, 1))
        self.assertEqual([(number, ok) for number, ok, _ in rig.answers], [(0, True)])
        self.assertEqual(rig.notes(), expected, "a result is not rewritten afterwards")

    def test_no_space_for_the_newer_save_is_said_apart_from_the_unanswered_one(self):
        rig = self.slow_first_write(B)
        rig.fail_write[1] = cardd.CardError("no_space", "No hay espacio en la tarjeta para guardar la partida")
        rig.gate.set(); rig.settle()
        rig.ended_within_the_deadline()
        self.assertEqual(rig.answers, [(0, True, None), (1, False, "no_space")])
        self.assertEqual((rig.next_launch(), rig.notes()), (A, (["not_saved", "earlier_unconfirmed"], False)))
        self.assertEqual(rig.h.result()["saves"]["notes"][0]["error"], "no_space")

    def test_the_medium_taken_out_and_another_put_in_gets_nothing(self):
        rig = self.slow_first_write(B)
        rig.cards.manager.device_removed("vdc")
        rig.cards.manager.device_added("vdc", "NPT-aq", "/dev/vdc")     # the same serial: another insertion
        rig.gate.set(); rig.settle()
        rig.ended_within_the_deadline()
        replacement = rig.cards.manager.cards["vdc"]
        self.assertNotEqual((replacement.slot, replacement.insertion), ("c1", "ins-1"))
        self.assertIsNone(rig.next_launch(replacement.slot), "nothing of the session on the other insertion")
        self.assertEqual(rig.writes, 1, "the save that waited was never written")
        self.assertFalse(rig.notes()[1])
        self.assertNotIn("saved", rig.notes()[0])

    def test_a_release_asked_for_meanwhile_goes_first(self):
        rig = self.slow_first_write(B)
        released = []
        rig.cards.manager.release({"type": "release", "serial": "NPT-aq"}, released.append)
        rig.gate.set(); rig.settle()
        rig.ended_within_the_deadline()
        self.assertTrue(released and released[0]["ok"], released)
        self.assertEqual((rig.writes, len(rig.requests), rig.questions[0]["error"]["code"]), (1, 1, "card_unavailable"))
        self.assertEqual(rig.notes(), (["not_saved", "earlier_unconfirmed"], False))

    def test_the_card_service_out_of_reach_for_the_newer_save(self):
        rig = Rig(self)
        rig.gate.clear()
        rig.lose.add(0)
        rig.game_writes(A); rig.tick()
        self.assertTrue(rig.entered.wait(5))
        rig.game_writes(B); rig.game_stops()
        rig.tick(card_link.SAVE_TIMEOUT - 0.5)
        rig.down = True
        rig.answer_times_out(0)
        rig.ended_within_the_deadline()
        self.assertEqual(rig.notes(), (["not_saved", "earlier_unconfirmed"], False))
        rig.gate.set(); rig.settle()
        self.assertEqual(rig.next_launch(), A, "what the result did not claim: the first write landed, B never left")


def digest(data):
    return hashlib.sha256(data).hexdigest()


class AWaitingSaveWhileTheSessionGoesOn(unittest.TestCase):
    """A is still being written and the launcher has given up on its answer.
    A save of the session arrives meanwhile, B, prepared over what A
    carries, and the card service accepts it to wait for its turn. The
    launcher asks first in that case and never sends it
    (AQuestionWhileAWriteIsUnderWay); a client that does is answered as
    here: at B's turn the session, the card, the insertion and what the
    card holds are examined again."""

    def b_waits(self):
        rig = Rig(self)
        self.journal = []
        patcher = patch.object(cardd, "log", self.journal.append)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(rig.gate.set)
        rig.gate.clear()
        rig.lose.add(0)
        rig.game_writes(A); rig.tick()
        self.assertTrue(rig.entered.wait(5), "the first write never started")
        rig.tick(card_link.SAVE_TIMEOUT); rig.answer_times_out(0)
        self.answered = []
        rig.cards.manager.save(self.save_of(rig, B, "payload-b.json"), self.answered.append)
        self.assertIsNotNone(rig.card.next_save, "B was accepted to wait behind A")
        self.payload = Path(rig.card.next_save[0]["payload_file"])
        self.assertTrue(self.payload.is_file())
        # The session's directory is held while B waits, and let go at its
        # turn whatever comes of it.
        held = rig.card.next_save[2].home
        self.assertTrue(os.fstat(held).st_nlink)
        self.addCleanup(self.let_go, held)
        return rig

    @staticmethod
    def save_of(rig, data, name):
        """A save of the session as the launcher makes one, of `data` over
        the units A carries, its payload in the session's directory."""
        raw = directory_saves._payload_bytes({UNIT: data}, [], 0)
        path = rig.h.m.sync.sync_dir / name
        path.write_bytes(raw)
        session = rig.h.m.session
        return dict(rig.h.m._directory_save_names(session), type="save", schema=directory_saves.DIRECTORY_SAVE_SCHEMA,
                    payload_kind="files", payload_file=str(path), payload_size=len(raw), payload_sha256=digest(raw),
                    base={UNIT: digest(A)})

    def let_go(self, held):
        with self.assertRaises(OSError, msg="the session's directory is still held after the save's turn"):
            os.fstat(held)

    def refused(self):
        return [line for line in self.journal if "that waited is not written" in line]

    def the_game_goes_on_to(self, rig, last):
        """The session is as usable as before: a later state, saved and
        confirmed, is what the next launch gets."""
        rig.game_writes(last); rig.tick(); rig.settle()
        rig.game_stops(); rig.settle()
        rig.ended_within_the_deadline()
        self.assertEqual((rig.next_launch(), rig.notes()), (last, (["saved"], True)))

    def test_it_is_written_at_its_turn_over_what_the_first_left(self):
        rig = self.b_waits()
        rig.gate.set(); rig.settle()
        self.assertEqual((rig.next_launch(), rig.writes, [ok for _, ok, _ in rig.answers]), (B, 2, [True]))
        self.assertEqual(([answer["ok"] for answer in self.answered], self.refused()), ([True], []))
        self.the_game_goes_on_to(rig, A)

    def test_prepared_over_what_the_first_did_not_leave_it_is_refused_at_its_turn(self):
        # The first fails in the writing: the card holds nothing, not the
        # units B was prepared over.
        rig = Rig(self)
        rig.fail_write[0] = cardd.CardError("sync_failed", "La tarjeta devolvió un error al escribir")
        self.journal = []
        patcher = patch.object(cardd, "log", self.journal.append)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(rig.gate.set)
        rig.gate.clear()
        rig.lose.add(0)
        rig.game_writes(A); rig.tick()
        self.assertTrue(rig.entered.wait(5), "the first write never started")
        answered = []
        rig.cards.manager.save(self.save_of(rig, B, "payload-b.json"), answered.append)
        rig.gate.set(); rig.cards.pump(0.5); rig.cards.pump(0.5)
        self.assertEqual((rig.next_launch(), rig.writes), (None, 1))
        self.assertEqual([answer["error"]["code"] for answer in answered], ["save_changed"])

    def test_one_write_at_a_time_and_one_waiting(self):
        rig = self.b_waits()
        third = []
        rig.cards.manager.save(self.save_of(rig, C, "payload-c.json"), third.append)
        self.assertEqual([answer["error"]["code"] for answer in third], ["save_busy"], "a third is refused while one waits")
        rig.gate.set(); rig.settle()
        self.assertEqual((rig.most_active, rig.next_launch()), (1, B))
        self.the_game_goes_on_to(rig, A)

    # --- what still refuses it ------------------------------------------------
    def test_a_session_that_is_over_is_refused_and_the_journal_says_so(self):
        rig = self.b_waits()
        rig.game_stops()
        # The session's one deadline, as it was: SAVE_TIMEOUT + 5 from the
        # tick that saw the game stop.
        rig.tick(card_link.SAVE_TIMEOUT + 5.1)
        rig.ended_within_the_deadline()
        self.assertFalse((rig.runner.root / rig.sid).exists(), "the session's directory went with it")
        rig.gate.set(); rig.settle()
        self.assertEqual((rig.next_launch(), rig.writes), (A, 1))
        self.assertEqual(self.refused(), [f"save for session {rig.sid} that waited is not written: save_invalid"])
        self.assertEqual(rig.notes(), (["save_unconfirmed"], False))

    def test_a_directory_made_again_under_the_same_name_is_not_the_session(self):
        rig = self.b_waits()
        home = self.payload.parent
        kept = self.payload.read_bytes()
        shutil.rmtree(home)
        home.mkdir(mode=0o700)
        self.payload.write_bytes(kept)       # the very bytes, where they were: still not that session
        rig.gate.set(); rig.cards.pump(0.5); rig.cards.pump(0.5)
        self.assertEqual((rig.next_launch(), rig.writes), (A, 1))
        self.assertEqual(self.refused(), [f"save for session {rig.sid} that waited is not written: save_invalid"])

    def test_the_medium_taken_out_and_another_put_in_gets_nothing(self):
        rig = self.b_waits()
        rig.cards.manager.device_removed("vdc")
        rig.cards.manager.device_added("vdc", "NPT-aq", "/dev/vdc")     # the same serial: another insertion
        rig.gate.set(); rig.cards.pump(0.5); rig.cards.pump(0.5)
        replacement = rig.cards.manager.cards["vdc"]
        self.assertNotEqual((replacement.slot, replacement.insertion), ("c1", "ins-1"))
        self.assertIsNone(rig.next_launch(replacement.slot), "nothing of the session on the other insertion")
        self.assertEqual(rig.writes, 1, "the save that waited was never written")
        self.assertEqual(self.refused(), [f"save for session {rig.sid} that waited is not written: card_unavailable"])

    def test_a_release_asked_for_meanwhile_goes_first(self):
        rig = self.b_waits()
        released = []
        rig.cards.manager.release({"type": "release", "serial": "NPT-aq"}, released.append)
        rig.gate.set(); rig.cards.pump(0.5); rig.cards.pump(0.5)
        self.assertTrue(released and released[0]["ok"], released)
        self.assertEqual((rig.next_launch(), rig.writes), (A, 1))
        self.assertEqual(self.refused(), [f"save for session {rig.sid} that waited is not written: card_unavailable"])


class AQuestionWhileAWriteIsUnderWay(unittest.TestCase):
    """A is still being written and the launcher has given up on its answer:
    what the card holds is not known. The game goes on and saves B. The
    launcher asks the card service first, and the question waits for A's
    write to end; B is then written over what A left, whatever it was."""

    def asks(self, rig=None):
        rig = rig or Rig(self)
        self.addCleanup(rig.gate.set)
        rig.gate.clear()
        rig.lose.add(0)
        rig.game_writes(A); rig.tick()
        self.assertTrue(rig.entered.wait(5), "the first write never started")
        rig.tick(card_link.SAVE_TIMEOUT); rig.answer_times_out(0)
        rig.game_writes(B); rig.tick()
        self.assertEqual((len(rig.requests), rig.questions), (1, []), "B is not sent; the question waits")
        self.assertIsNotNone(rig.card.asked)
        return rig

    def test_answered_once_the_write_ends_b_is_written_over_it(self):
        rig = self.asks()
        rig.gate.set(); rig.settle()
        self.assertEqual((rig.questions[0]["units"], rig.next_launch(), rig.writes), ({UNIT: digest(A)}, B, 2))
        self.assertEqual([(number, ok) for number, ok, _ in rig.answers], [(0, True), (1, True)])
        rig.game_writes(C); rig.tick(); rig.settle()
        rig.game_stops(); rig.settle()
        rig.ended_within_the_deadline()
        self.assertEqual((rig.next_launch(), rig.notes()), (C, (["saved"], True)))

    def test_the_write_failing_is_in_the_answer_too(self):
        rig = Rig(self)
        rig.fail_write[0] = cardd.CardError("sync_failed", "La tarjeta devolvió un error al escribir")
        rig = self.asks(rig)
        rig.gate.set(); rig.settle()
        self.assertEqual((rig.questions[0]["units"], rig.next_launch(), rig.writes), ({}, B, 2))
        rig.game_stops(); rig.settle()
        self.assertEqual(rig.notes(), (["saved"], True))

    def test_a_launcher_that_adopts_the_session_asks_again(self):
        rig = self.asks()
        rig.launcher_restarts()
        rig.tick()
        rig.gate.set(); rig.settle()
        self.assertEqual((len(rig.questions), rig.questions[-1]["units"], rig.next_launch()), (2, {UNIT: digest(A)}, B))
        self.assertEqual(rig.questions[0]["error"]["code"], "save_busy", "the earlier question gave its place")
        rig.game_stops(); rig.settle()
        rig.ended_within_the_deadline()
        self.assertEqual(rig.notes(), (["saved"], True))

    def test_the_medium_taken_out_meanwhile_nothing_is_written_and_the_player_is_told(self):
        rig = self.asks()
        rig.cards.manager.device_removed("vdc")
        rig.cards.manager.device_added("vdc", "NPT-aq", "/dev/vdc")     # the same serial: another insertion
        rig.gate.set(); rig.settle()
        replacement = rig.cards.manager.cards["vdc"]
        self.assertEqual((rig.questions[0]["error"]["code"], rig.writes), ("card_unavailable", 1))
        self.assertIsNone(rig.next_launch(replacement.slot), "nothing of the session on the other insertion")
        rig.game_stops(); rig.settle()
        rig.ended_within_the_deadline()
        saves = rig.h.result()["saves"]
        self.assertEqual(([note["code"] for note in saves["notes"]], saves["error"]["code"]),
                         (["not_saved", "earlier_unconfirmed"], "card_unverified"))

    def test_a_release_asked_for_meanwhile_goes_first(self):
        rig = self.asks()
        released = []
        rig.cards.manager.release({"type": "release", "serial": "NPT-aq"}, released.append)
        rig.gate.set(); rig.settle()
        self.assertTrue(released and released[0]["ok"], released)
        self.assertEqual((rig.questions[0]["error"]["code"], rig.next_launch(), rig.writes), ("card_unavailable", A, 1))


class GoingBackAfterAnUncertainWrite(unittest.TestCase):
    """A is confirmed; B is sent; the game goes back to A and stops. What
    the next launch gets is A, whatever became of B."""

    def go_back(self, fate):
        rig = Rig(self)
        rig.game_writes(A); rig.tick(); rig.settle()
        self.assertEqual(rig.answers, [(0, True, None)])
        if fate == "lost":
            rig.lose.add(1)
        elif fate == "refused":
            rig.fail_write[1] = cardd.CardError("no_space", "No hay espacio en la tarjeta para guardar la partida")
        rig.game_writes(B); rig.tick(); rig.settle()
        if fate == "lost":
            self.assertEqual(rig.answers[1], (1, True, None), "written, and the launcher never told")
            rig.tick(card_link.SAVE_TIMEOUT)
            rig.answer_times_out(1)
        rig.game_writes(A); rig.game_stops(); rig.settle()
        rig.ended_within_the_deadline()
        return rig

    def test_after_an_answer_that_never_came(self):
        rig = self.go_back("lost")
        self.assertEqual((rig.next_launch(), rig.notes(), len(rig.requests)), (A, (["saved"], True), 3))

    def test_after_a_write_that_failed(self):
        rig = self.go_back("refused")
        self.assertEqual((rig.next_launch(), rig.notes()), (A, (["saved"], True)))

    def test_after_a_confirmed_write(self):
        rig = self.go_back("confirmed")
        self.assertEqual((rig.next_launch(), rig.notes(), len(rig.requests)), (A, (["saved"], True), 3))


class AfterALauncherRestart(unittest.TestCase):
    """The launcher is restarted during the session. What it did not know
    of the card, the one that adopts the session does not know either."""

    def lost_answer_for_b(self):
        rig = Rig(self)
        rig.game_writes(A); rig.tick(); rig.settle()
        rig.lose.add(1)
        rig.game_writes(B); rig.tick(); rig.settle()
        self.assertEqual((rig.next_launch(), rig.answers[1]), (B, (1, True, None)), "B is on the card; the launcher was not told")
        rig.tick(card_link.SAVE_TIMEOUT)
        rig.answer_times_out(1)
        return rig

    def test_back_to_the_confirmed_state_before_or_after_the_restart(self):
        for before in (True, False):
            with self.subTest(game_goes_back="before" if before else "after"):
                rig = self.lost_answer_for_b()
                if before:
                    rig.game_writes(A)
                rig.launcher_restarts()
                if not before:
                    rig.game_writes(A)
                rig.game_stops(); rig.settle()
                rig.ended_within_the_deadline()
                self.assertEqual((rig.next_launch(), rig.notes(), rig.writes), (A, (["saved"], True), 3))

    def test_nothing_changed_since_the_unanswered_write(self):
        # What the game holds is written once more: that settles it.
        rig = self.lost_answer_for_b()
        rig.launcher_restarts()
        rig.game_stops(); rig.settle()
        rig.ended_within_the_deadline()
        self.assertEqual((rig.next_launch(), rig.notes(), rig.writes), (B, (["saved"], True), 3))

    def test_the_card_service_out_of_reach_after_the_restart_is_no_saved(self):
        # Going by the record of the last confirmed write, this was "saved"
        # with that write's time, and the next launch got B.
        rig = self.lost_answer_for_b()
        rig.launcher_restarts()
        rig.game_writes(A)
        rig.down = True
        rig.game_stops(); rig.settle()
        rig.ended_within_the_deadline()
        codes, ok = rig.notes()
        self.assertEqual((ok, "saved" in codes, rig.next_launch(), rig.writes), (False, False, B, 2))

    def test_the_medium_replaced_after_the_restart_gets_nothing(self):
        rig = self.lost_answer_for_b()
        rig.launcher_restarts()
        rig.game_writes(A)
        rig.cards.manager.device_removed("vdc")
        rig.cards.manager.device_added("vdc", "NPT-aq", "/dev/vdc")
        rig.cards.pump()
        rig.game_stops(); rig.settle()
        rig.ended_within_the_deadline()
        codes, ok = rig.notes()
        replacement = rig.cards.manager.cards["vdc"]
        self.assertEqual((ok, "saved" in codes, rig.writes), (False, False, 2))
        self.assertIsNone(rig.next_launch(replacement.slot))

    def test_with_nothing_in_doubt_adoption_writes_nothing_it_need_not(self):
        # A game that has not saved: no save is made, least of all an empty
        # one. A confirmed save the game has not touched: not written again.
        rig = Rig(self)
        rig.launcher_restarts()
        rig.game_stops(); rig.settle()
        rig.ended_within_the_deadline()
        self.assertEqual((rig.writes, rig.notes(), rig.next_launch()), (0, ([], True), None))
        rig = Rig(self)
        rig.game_writes(A); rig.tick(); rig.settle()
        rig.launcher_restarts()
        rig.game_stops(); rig.settle()
        rig.ended_within_the_deadline()
        self.assertEqual((rig.writes, rig.next_launch()), (1, A))

    def test_a_confirmed_write_then_the_restart_then_back(self):
        rig = Rig(self)
        for data in (A, B):
            rig.game_writes(data); rig.tick(); rig.settle()
        rig.launcher_restarts()
        rig.game_writes(A)
        rig.game_stops(); rig.settle()
        rig.ended_within_the_deadline()
        self.assertEqual((rig.next_launch(), rig.notes(), rig.writes), (A, (["saved"], True), 3))


class TheSameSaveAfterALauncherRestart(unittest.TestCase):
    """B was written and its answer lost; the launcher restarts; the last
    attempt of the session is refused. Whether that attempt held anything
    else than B is told by the files, not by when they were captured, and
    is not said at all when B can no longer be read back."""

    def refused_after_restart(self, then, restart=True, spoil=False):
        rig = AfterALauncherRestart.lost_answer_for_b(self)
        rig.down = True                                # from here on the card service is out of reach
        if restart:
            rig.launcher_restarts()
        if spoil:
            witness = rig.h.m.sync.sync_dir / "unanswered.json"
            witness.write_bytes(witness.read_bytes()[:40])
            rig.launcher_restarts()
        rig.tick(90)                                   # captured at another minute than B was
        if then is not None:
            rig.game_writes(then)
        rig.game_stops(); rig.settle()
        rig.ended_within_the_deadline()
        self.assertEqual(rig.next_launch(), B, "what the card holds: the unanswered write")
        return rig.notes()

    def test_the_same_contents_at_another_time_are_not_called_lost(self):
        for restart in (False, True):
            with self.subTest(restart=restart):
                self.assertEqual(self.refused_after_restart(None, restart), (["save_unconfirmed", "saved_earlier"], False))
        # Written again by the game, byte for byte: the same.
        self.assertEqual(self.refused_after_restart(B), (["save_unconfirmed", "saved_earlier"], False))

    def test_other_contents_of_the_same_length_are_two_facts(self):
        # A unit as valid as B, of B's length, with other data in it.
        other = next(unit for unit in (launcher_side.zlib.compress(b"<Flag a='%d'/><Pos x='%d' y='%d'/>\n\0" % (a, x, y))
                                       for a in range(3, 10) for x in range(10) for y in range(10))
                     if len(unit) == len(B) and unit != B)
        for restart in (False, True):
            with self.subTest(restart=restart):
                self.assertEqual(self.refused_after_restart(other, restart), (["not_saved", "earlier_unconfirmed"], False))
        self.assertEqual(self.refused_after_restart(A), (["not_saved", "earlier_unconfirmed"], False))

    def test_a_witness_that_cannot_be_read_back_leaves_it_unconfirmed(self):
        # What B held is not known any more: nothing is said to differ from it.
        for then in (None, A):
            with self.subTest(changed=then is not None):
                codes, ok = self.refused_after_restart(then, spoil=True)
                self.assertEqual((codes[0], "not_saved" in codes, "saved" in codes, ok), ("save_unconfirmed", False, False, False))

    def test_a_write_confirmed_after_the_restart_settles_it(self):
        rig = AfterALauncherRestart.lost_answer_for_b(self)
        rig.launcher_restarts()
        rig.tick(90)
        rig.game_stops(); rig.settle()
        rig.ended_within_the_deadline()
        self.assertEqual((rig.next_launch(), rig.notes()), (B, (["saved"], True)))


def no_room(*names):
    """The session's directory refuses to make any of these files: a
    rename onto the name, or creating it, is answered "no space"."""
    replace, opener = os.replace, os.open

    def refuse(path):
        if Path(path).name in names:
            raise OSError(errno.ENOSPC, "No space left on device")

    def replacing(source, target, *args, **kwargs):
        refuse(target)
        return replace(source, target, *args, **kwargs)

    def opening(path, flags, *args, **kwargs):
        if flags & os.O_CREAT:
            refuse(path)
        return opener(path, flags, *args, **kwargs)
    return patch.multiple(os, replace=replacing, open=opening)


class WhenTheDoubtCannotBeRecorded(unittest.TestCase):
    """The session's directory is full, or fails, at the moment a write is
    left in doubt. The doubt is not lost with it: the next launch never
    gets a save the session reported otherwise."""
    WITNESSES = ("unanswered.json", "failed.json", "doubt")

    def back_to_a(self, rig, restarts=1):
        for _ in range(restarts):
            rig.launcher_restarts()
        rig.game_writes(A)
        rig.game_stops(); rig.settle()
        rig.ended_within_the_deadline()
        return rig.next_launch(), rig.notes()

    def lost_answer_for_b(self, refused):
        rig = Rig(self)
        rig.game_writes(A); rig.tick(); rig.settle()
        rig.lose.add(1)
        rig.game_writes(B); rig.tick(); rig.settle()
        self.assertEqual(rig.next_launch(), B)
        rig.tick(card_link.SAVE_TIMEOUT)
        with no_room(*refused):
            rig.answer_times_out(1)
        return rig

    def test_no_room_when_the_answer_never_came(self):
        # A confirmed, B written and its answer lost, no room to say so;
        # the launcher restarts and the game goes back to A.
        for restarts in (1, 2, 3):
            with self.subTest(restarts=restarts):
                rig = self.lost_answer_for_b(self.WITNESSES)
                self.assertEqual(self.back_to_a(rig, restarts), (A, (["saved"], True)))
        # With room: the same.
        self.assertEqual(self.back_to_a(self.lost_answer_for_b(())), (A, (["saved"], True)))

    def test_no_room_at_the_first_adoption_either(self):
        # The launcher dies with B in flight. The one that adopts the
        # session cannot record the doubt and is restarted in turn.
        rig = Rig(self)
        rig.game_writes(A); rig.tick(); rig.settle()
        rig.lose.add(1)
        rig.game_writes(B); rig.tick(); rig.settle()
        self.assertEqual(rig.next_launch(), B)
        with no_room(*self.WITNESSES):
            rig.launcher_restarts()
            rig.launcher_restarts()
        self.assertEqual(self.back_to_a(rig), (A, (["saved"], True)))

    def test_no_room_and_the_card_service_out_of_reach_is_never_saved(self):
        rig = self.lost_answer_for_b(self.WITNESSES)
        rig.launcher_restarts()
        rig.game_writes(A)
        rig.down = True
        rig.game_stops(); rig.settle()
        rig.ended_within_the_deadline()
        codes, ok = rig.notes()
        self.assertEqual((ok, "saved" in codes, rig.next_launch()), (False, False, B))

    def test_no_room_for_the_record_of_a_confirmed_write(self):
        # B confirmed, and its record could not replace A's. The adopting
        # launcher must not take A's record for what the card holds.
        rig = Rig(self)
        rig.game_writes(A); rig.tick(); rig.settle()
        rig.game_writes(B); rig.tick()
        with no_room("synced.json"):
            rig.settle()
        self.assertEqual(rig.next_launch(), B)
        self.assertEqual(self.back_to_a(rig), (A, (["saved"], True)))

    def test_no_room_changes_nothing_of_an_ordinary_session(self):
        # Nothing in doubt: nothing to record, nothing written twice.
        with no_room(*self.WITNESSES):
            rig = Rig(self)
            rig.game_writes(A); rig.tick(); rig.settle()
            rig.launcher_restarts()
            rig.game_stops(); rig.settle()
            rig.ended_within_the_deadline()
            self.assertEqual((rig.writes, rig.notes(), rig.next_launch()), (1, (["saved"], True), A))
            rig = Rig(self)
            rig.launcher_restarts()
            rig.launcher_restarts()
            rig.game_stops(); rig.settle()
            rig.ended_within_the_deadline()
            self.assertEqual((rig.writes, rig.notes(), rig.next_launch()), (0, ([], True), None))


def unremovable(prefix):
    """Files of the session's directory whose name starts so cannot be
    removed: the unlink is answered with an I/O error."""
    unlink = Path.unlink

    def unlinking(path, *args, **kwargs):
        if path.name.startswith(prefix):
            raise OSError(errno.EIO, "Input/output error")
        return unlink(path, *args, **kwargs)
    return patch.object(Path, "unlink", unlinking)


class WhenTheRecordCannotBeKeptAgainAndAgain(unittest.TestCase):
    """Every write is confirmed and the record of it cannot replace the one
    before, write after write. The session keeps what a launcher adopting
    it needs, and not one whole payload for every save."""
    STATES = (A, B, C, B, A, C, A, B)

    def kept(self, rig):
        """The session's private files, by name."""
        return sorted(path.name for path in rig.h.m.sync.sync_dir.iterdir())

    def save_each(self, rig, states):
        for state in states:
            rig.game_writes(state); rig.tick(); rig.settle()
            self.assertEqual(rig.next_launch(), state, "every one of them reaches the card")

    def test_one_payload_is_kept_however_many_are_confirmed(self):
        rig = Rig(self)
        with no_room("synced.json"):
            self.save_each(rig, self.STATES)
            sync = rig.h.m.sync
            self.assertEqual(rig.writes, len(self.STATES))
            # The newest payload, where it was written, and the record that
            # could not be replaced: what was restored, intact.
            self.assertEqual(self.kept(rig), [f"payload-{sync.sequence}.json", "synced.json"])
            self.assertEqual((sync.evidence, sync.stale), ([sync.sync_dir / f"payload-{sync.sequence}.json"], []))
            rig.game_writes(C); rig.game_stops(); rig.settle()
        rig.ended_within_the_deadline()
        self.assertEqual((rig.next_launch(), rig.notes()), (C, (["saved"], True)))

    def test_a_launcher_restart_in_the_middle_reads_a_doubt_and_settles_it(self):
        rig = Rig(self)
        with no_room("synced.json"):
            self.save_each(rig, self.STATES[:3])
            rig.launcher_restarts()
            # The adopting launcher cannot tell the payload left from a write
            # that was never answered: it says unknown, and one file says it.
            sync = rig.h.m.sync
            self.assertEqual((sync.card_known, len(sync.evidence), self.kept(rig)), (False, 1, ["synced.json", "unanswered.json"]))
            rig.tick(); rig.settle()
            self.assertEqual(rig.next_launch(), self.STATES[2], "written again, the same state")
            self.save_each(rig, self.STATES[3:6])
            self.assertEqual(len(self.kept(rig)), 2)
            rig.game_writes(A); rig.game_stops(); rig.settle()
        rig.ended_within_the_deadline()
        self.assertEqual((rig.next_launch(), rig.notes()), (A, (["saved"], True)))

    def test_once_the_record_can_be_kept_nothing_else_stays(self):
        rig = Rig(self)
        with no_room("synced.json"):
            self.save_each(rig, self.STATES[:3])
        self.save_each(rig, [B])
        sync = rig.h.m.sync
        self.assertEqual((self.kept(rig), sync.evidence, sync.card_known), (["synced.json"], [], True))
        # And an adopting launcher finds nothing in doubt: no write it need not make.
        writes = rig.writes
        rig.launcher_restarts()
        rig.game_stops(); rig.settle()
        rig.ended_within_the_deadline()
        self.assertEqual((rig.writes, rig.next_launch(), rig.notes()), (writes, B, (["saved"], True)))

    def test_payloads_that_cannot_be_removed_either_stop_at_the_bound(self):
        bound = directory_saves.STALE_PAYLOADS_MAX
        rig = Rig(self)
        with no_room("synced.json"):
            with unremovable("payload-"):
                confirmed = [A, B, C, B, A][:bound + 1]
                self.save_each(rig, confirmed)
                writes = rig.writes
                sync = rig.h.m.sync
                self.assertEqual((len(sync.stale), len(sync.evidence)), (bound, 1))
                # One more state: no payload is prepared for it, nothing is
                # sent, and it is said. The card holds the last one confirmed.
                rig.game_writes(A if confirmed[-1] != A else B); rig.tick(); rig.settle()
                self.assertEqual((rig.writes, rig.next_launch()), (writes, confirmed[-1]))
                self.assertEqual(sync.last_error["code"], "save_failed")
                self.assertEqual(len([name for name in self.kept(rig) if name.startswith("payload-")]), bound + 1)
                # What tells an adopting launcher the state is all still there.
                self.assertTrue(sync.evidence[0].is_file() and (sync.sync_dir / "synced.json").is_file())
                self.assertEqual(rig.h.m.sync.summary("exited")["notes"], [{"code": "not_saved", "error": "save_failed"}])
            # They can be removed again: the state that waited is saved at the
            # next save point, and the session ends as any other.
            last = C if confirmed[-1] != C else B
            rig.game_writes(last); rig.tick(); rig.settle()
            self.assertEqual((rig.next_launch(), sync.stale), (last, []))
            self.assertEqual(len([name for name in self.kept(rig) if name.startswith("payload-")]), 1)
        rig.game_stops(); rig.settle()
        rig.ended_within_the_deadline()
        self.assertEqual((rig.next_launch(), rig.notes()), (last, (["saved"], True)))

    def test_an_ordinary_session_keeps_only_its_record(self):
        rig = Rig(self)
        self.save_each(rig, self.STATES)
        sync = rig.h.m.sync
        self.assertEqual((self.kept(rig), sync.evidence, rig.writes), (["synced.json"], [], len(self.STATES)))


def stops_midway():
    """A payload takes half of its bytes and no more: no room left for it."""
    def half(fd, data):
        os.write(fd, data[:len(data) // 2])
        raise OSError(errno.ENOSPC, "No space left on device")
    return patch.object(directory_saves, "_write_all", half)


class WhenAPayloadIsLeftBehind(unittest.TestCase):
    """A is on the card. Save point after save point, the next payload
    cannot be finished, or the card service cannot be reached and the
    payload it was not given cannot be removed. What stays in the session's
    directory is bounded, none of it is taken for a write in doubt that
    never was, and the session saves again once it can."""
    SAVES = (B, C, B, C, B, C, B, C)
    BOUND = directory_saves.STALE_PAYLOADS_MAX

    kept = WhenTheRecordCannotBeKeptAgainAndAgain.kept

    def left(self, rig):
        return [name for name in self.kept(rig) if name != "synced.json"]

    def fails_each_time(self, half, refused, unremovable_too):
        rig = Rig(self)
        rig.game_writes(A); rig.tick(); rig.settle()
        self.assertEqual((rig.next_launch(), self.left(rig)), (A, []))
        rig.down = refused
        faults = [stops_midway()] if half else []
        if unremovable_too:
            faults.append(unremovable("payload-"))
        for fault in faults:
            fault.start()
            self.addCleanup(fault.stop)
        for state in self.SAVES:
            rig.game_writes(state); rig.tick(); rig.settle()
            self.assertEqual(rig.h.m.sync.last_error["code"], "save_failed")
            self.assertLessEqual(len(self.left(rig)), self.BOUND)
        self.assertEqual((rig.writes, rig.next_launch()), (1, A), "nothing reached the card, which holds A")
        return rig, faults

    def saves_again(self, rig, faults):
        """The faults are over: the next save point is written, nothing is
        left of the failed ones, and the session ends as any other."""
        for fault in faults:
            fault.stop()
        rig.down = False
        last = launcher_side.zlib.compress(b"<Flag a='7'/><Pos x='1' y='2'/>\n\0")
        rig.game_writes(last); rig.tick(); rig.settle()
        self.assertEqual((rig.next_launch(), self.left(rig), rig.h.m.sync.stale), (last, [], []))
        rig.game_stops(); rig.settle()
        rig.ended_within_the_deadline()
        self.assertEqual((rig.next_launch(), rig.notes()), (last, (["saved"], True)))

    def test_a_payload_that_stops_midway_leaves_nothing(self):
        rig, faults = self.fails_each_time(half=True, refused=False, unremovable_too=False)
        sync = rig.h.m.sync
        self.assertEqual((self.left(rig), sync.stale, sync.evidence, sync.card_known), ([], [], [], True))
        self.assertEqual(sync.summary("exited")["notes"], [{"code": "not_saved", "error": "save_failed"}])
        self.saves_again(rig, faults)

    def test_halves_that_cannot_be_removed_stop_at_the_bound(self):
        rig, faults = self.fails_each_time(half=True, refused=False, unremovable_too=True)
        sync = rig.h.m.sync
        # Each is counted, none is evidence: no write was ever sent.
        self.assertEqual(self.left(rig), [f"payload-{number}.json.tmp" for number in range(2, 2 + self.BOUND)])
        self.assertEqual((len(sync.stale), sync.evidence, sync.card_known, sync.unanswered), (self.BOUND, [], True, False))
        self.saves_again(rig, faults)

    def test_refused_payloads_that_cannot_be_removed_stop_at_the_bound(self):
        rig, faults = self.fails_each_time(half=False, refused=True, unremovable_too=True)
        sync = rig.h.m.sync
        self.assertEqual(self.left(rig), [f"payload-{number}.json" for number in range(2, 2 + self.BOUND)])
        self.assertEqual((len(sync.stale), sync.evidence, sync.card_known, sync.unanswered), (self.BOUND, [], True, False))
        self.assertEqual(sync.summary("exited")["notes"], [{"code": "not_saved", "error": "save_failed"}])
        self.saves_again(rig, faults)

    def test_a_refused_payload_that_can_be_removed_leaves_nothing(self):
        rig, faults = self.fails_each_time(half=False, refused=True, unremovable_too=False)
        self.assertEqual((self.left(rig), rig.h.m.sync.stale), ([], []))
        self.saves_again(rig, faults)

    def test_a_launcher_adopting_the_session_takes_no_half_for_a_write(self):
        # Halves that could not be removed, then another launcher: it
        # counts them as the first did, holds nothing in doubt, and with
        # the card service out of reach at the end says not saved, which
        # is what happened. A stays on the card.
        rig, faults = self.fails_each_time(half=True, refused=False, unremovable_too=True)
        rig.launcher_restarts()
        sync = rig.h.m.sync
        self.assertEqual((len(sync.stale), sync.evidence, sync.card_known, sync.unanswered), (self.BOUND, [], True, False))
        rig.down = True
        rig.tick(); rig.settle()
        self.assertEqual(len(self.left(rig)), self.BOUND, "the adopting launcher adds none")
        rig.game_stops(); rig.settle()
        rig.ended_within_the_deadline()
        self.assertEqual((rig.writes, rig.next_launch(), rig.notes()), (1, A, (["not_saved"], False)))

    def test_a_launcher_adopting_the_session_saves_once_the_halves_can_go(self):
        rig, faults = self.fails_each_time(half=True, refused=False, unremovable_too=True)
        rig.launcher_restarts()
        self.saves_again(rig, faults)

    def test_refused_payloads_adopted_stay_bounded_and_are_settled(self):
        # Whole payloads under their own names: the adopting launcher cannot
        # tell them from a write that was sent, so it holds a doubt (which
        # costs a write), and still adds no file beyond the bound.
        rig, faults = self.fails_each_time(half=False, refused=True, unremovable_too=True)
        rig.launcher_restarts()
        sync = rig.h.m.sync
        self.assertEqual((sync.card_known, len(sync.evidence) + len(sync.stale)), (False, self.BOUND))
        # What it may leave: those it cannot remove, the payloads it keeps
        # apart as what the card may hold, and the one name for the rest.
        most = self.BOUND + directory_saves.UNANSWERED_APART_MAX + 1
        for state in self.SAVES:
            rig.game_writes(state); rig.tick(); rig.settle()
            self.assertLessEqual(len(self.left(rig)), most)
        self.assertEqual((rig.writes, rig.next_launch()), (1, A))
        self.saves_again(rig, faults)


class AnOlderPayloadBesideTheUnansweredWrite(unittest.TestCase):
    """B reached the card and its answer never came, so its payload is the
    witness. Another payload is in the session's directory too, under its
    own name, and the launcher restarts. The one adopting the session
    cannot tell which of the two came last: neither replaces the other,
    and what it says at the end is said of both."""
    D = launcher_side.zlib.compress(b"<Flag a='8'/><Pos x='5' y='6'/>\n\0")

    kept = WhenTheRecordCannotBeKeptAgainAndAgain.kept

    def b_unanswered(self, rig):
        """The game goes on to B; the card writes it; no answer comes."""
        rig.lose.add(len(rig.requests))
        rig.game_writes(B); rig.tick(); rig.settle()
        self.assertEqual(rig.next_launch(), B)
        rig.tick(card_link.SAVE_TIMEOUT)
        rig.answer_times_out(len(rig.requests) - 1)
        self.assertTrue((rig.h.m.sync.sync_dir / "unanswered.json").is_file())

    def a_refused_stays(self):
        """A was never given to the card service and its payload cannot
        be removed, then or when B's becomes the witness."""
        rig = Rig(self)
        with unremovable("payload-"):
            rig.down = True
            rig.game_writes(A); rig.tick(); rig.settle()
            self.assertEqual((rig.writes, rig.next_launch()), (0, None))
            rig.down = False
            self.b_unanswered(rig)
        self.assertEqual(self.kept(rig), ["payload-1.json", "synced.json", "unanswered.json"])
        return rig

    def a_confirmed_stays(self):
        """A was confirmed, its record could not be kept, and its payload
        cannot be removed when B's becomes the witness."""
        rig = Rig(self)
        with no_room("synced.json"):
            rig.game_writes(A); rig.tick(); rig.settle()
        self.assertEqual(rig.next_launch(), A)
        with no_room("synced.json"), unremovable("payload-"):     # nor can the record be kept at a later tick
            self.b_unanswered(rig)
        self.assertEqual(self.kept(rig), ["payload-1.json", "synced.json", "unanswered.json"])
        self.assertEqual(rig.h.m.sync.stale, [rig.h.m.sync.sync_dir / "payload-1.json"])
        return rig

    def c_in_flight(self):
        """The other order: B unanswered first, then C sent, written, and
        the launcher gone before any answer."""
        rig = Rig(self)
        self.b_unanswered(rig)
        rig.lose.add(len(rig.requests))
        rig.game_writes(C); rig.tick(); rig.settle()
        self.assertEqual(rig.next_launch(), C)
        self.assertEqual(self.kept(rig), ["payload-2.json", "synced.json", "unanswered.json"])
        return rig

    def ends_out_of_reach(self, rig, restarts, then=None, holds=B):
        rig.down = True
        for _ in range(restarts):
            rig.launcher_restarts()
        rig.tick(90)
        if then is not None:
            rig.game_writes(then)
        rig.game_stops(); rig.settle()
        rig.ended_within_the_deadline()
        self.assertEqual(rig.next_launch(), holds, "what the next launch is given")
        return rig.notes()

    def test_b_unchanged_is_unconfirmed_whatever_stayed_beside_it(self):
        for older in (self.a_refused_stays, self.a_confirmed_stays):
            for restarts in (0, 1, 2):
                with self.subTest(older=older.__name__, restarts=restarts):
                    codes, ok = self.ends_out_of_reach(older(), restarts)
                    self.assertEqual((codes[0], "not_saved" in codes, "saved" in codes, ok), ("save_unconfirmed", False, False, False))

    def test_both_stand_for_the_adopting_launcher_and_the_one_after(self):
        rig = self.a_refused_stays()
        for _ in range(2):
            rig.launcher_restarts()
            sync = rig.h.m.sync
            self.assertEqual(sorted(path.name for path in sync.evidence), ["payload-1.json", "unanswered.json"])
            self.assertEqual((sync.card_known, sync.unanswered, sync.stale), (False, True, []))
            self.assertEqual([files[UNIT] for files in sync.unanswered_snapshots], [B, A])

    def test_the_newer_payload_in_flight_is_not_taken_for_lost_either(self):
        # C is on the card. Ended on C, or gone back to B: either may be
        # what the card holds as far as the files say, and neither is
        # said to be lost.
        for then in (None, B):
            with self.subTest(back_to_b=then is not None):
                codes, ok = self.ends_out_of_reach(self.c_in_flight(), 1, then, holds=C)
                self.assertEqual((codes[0], "not_saved" in codes, "saved" in codes, ok), ("save_unconfirmed", False, False, False))

    def test_contents_neither_of_them_held_are_still_two_facts(self):
        # D is in neither payload: it was refused and is not on the card,
        # and an earlier write of the session may be.
        for older, holds in ((self.a_refused_stays, B), (self.a_confirmed_stays, B), (self.c_in_flight, C)):
            for restarts in (1, 2):
                with self.subTest(older=older.__name__, restarts=restarts):
                    self.assertEqual(self.ends_out_of_reach(older(), restarts, self.D, holds),
                                     (["not_saved", "earlier_unconfirmed"], False))

    def test_the_witness_of_a_failed_write_is_not_replaced_either(self):
        # A never left and stays; B failed in the writing, which is its
        # own witness. The adopting launcher keeps that one too.
        rig = Rig(self)
        with unremovable("payload-"):
            rig.down = True
            rig.game_writes(A); rig.tick(); rig.settle()
            rig.down = False
            rig.fail_write[0] = cardd.CardError("no_space", "No hay espacio en la tarjeta para guardar la partida")
            rig.game_writes(B); rig.tick(); rig.settle()
        self.assertEqual((rig.next_launch(), self.kept(rig)), (None, ["failed.json", "payload-1.json", "synced.json"]))
        for _ in range(2):
            rig.launcher_restarts()
            sync = rig.h.m.sync
            self.assertEqual(sorted(path.name for path in sync.evidence), ["failed.json", "payload-1.json"])
            self.assertEqual((sync.card_known, self.kept(rig)), (False, ["failed.json", "payload-1.json", "synced.json"]))
        rig.game_writes(self.D); rig.tick(); rig.settle()
        self.assertEqual((rig.next_launch(), self.kept(rig)), (self.D, ["synced.json"]))
        rig.game_stops(); rig.settle()
        rig.ended_within_the_deadline()
        self.assertEqual((rig.next_launch(), rig.notes()), (self.D, (["saved"], True)))

    def test_one_of_them_unreadable_leaves_it_unconfirmed(self):
        rig = self.a_refused_stays()
        older = rig.h.m.sync.sync_dir / "payload-1.json"
        older.write_bytes(older.read_bytes()[:40])
        codes, ok = self.ends_out_of_reach(rig, 1, self.D)
        self.assertEqual((codes[0], "not_saved" in codes, "saved" in codes, ok), ("save_unconfirmed", False, False, False))

    def test_a_write_confirmed_after_the_restart_settles_both(self):
        for older in (self.a_refused_stays, self.a_confirmed_stays, self.c_in_flight):
            with self.subTest(older=older.__name__):
                rig = older()
                rig.launcher_restarts()
                rig.game_writes(self.D); rig.tick(); rig.settle()
                self.assertEqual((rig.next_launch(), self.kept(rig)), (self.D, ["synced.json"]))
                rig.game_stops(); rig.settle()
                rig.ended_within_the_deadline()
                self.assertEqual((rig.next_launch(), rig.notes()), (self.D, (["saved"], True)))


_NOT_OPENED = []    # the directory whose listing is refused on opening, while one is


def _refuse_opening(event, args):
    # An audit hook cannot be taken out again: this one is put in once and
    # does nothing unless a test names a directory. It refuses the call
    # itself, however the caller came by the function, so it reaches a
    # listing made through pathlib too.
    if _NOT_OPENED and event == "os.scandir" and isinstance(args[0], (str, Path)) and Path(args[0]) == _NOT_OPENED[0]:
        raise OSError(errno.EMFILE, "Too many open files")


sys.addaudithook(_refuse_opening)


@contextlib.contextmanager
def _not_opened(folder):
    _NOT_OPENED.append(folder)
    try:
        yield
    finally:
        _NOT_OPENED.clear()


def unlistable(folder, after=None):
    """Listing `folder` fails: on opening it or, with `after`, once that
    many of its entries were given. Every other listing is the real one."""
    if after is None:
        return _not_opened(folder)
    scandir = os.scandir

    class Cut:
        def __init__(self, entries):
            self.entries, self.given = entries, 0

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self.entries.close()

        def __iter__(self):
            return self

        def __next__(self):
            if self.given >= after:
                raise OSError(errno.EIO, "Input/output error")
            self.given += 1
            return next(self.entries)

    def listing(path="."):
        if not isinstance(path, (str, Path)) or Path(path) != folder:
            return scandir(path)
        return Cut(scandir(path))
    return patch.object(os, "scandir", listing)


class WhenWhatWasKeptCannotBeListed(unittest.TestCase):
    """A launcher adopts a session and cannot list what the one before it
    kept. That is not "nothing was kept": a write whose answer never came
    may be among it."""

    FAULTS = (("opening", None), ("first entry", 0), ("second entry", 1))

    def b_in_flight_then_back_to_a(self):
        """A confirmed; B on the card, its answer lost and its payload still
        where it was written; the game back at A, which the record names."""
        rig = Rig(self)
        rig.game_writes(A); rig.tick(); rig.settle()
        rig.lose.add(1)
        rig.game_writes(B); rig.tick(); rig.settle()
        self.assertEqual((rig.next_launch(), sorted(self.kept(rig))), (B, ["payload-2.json", "synced.json"]))
        rig.game_writes(A)
        return rig

    @staticmethod
    def kept(rig):
        # The test's own look, by a call the fault does not refuse:
        # pathlib's iterdir() is os.scandir on some Pythons.
        return os.listdir(rig.h.m.sync.sync_dir)

    def test_listed_again_the_write_in_doubt_is_found_and_settled(self):
        for name, after in self.FAULTS:
            with self.subTest(fails_at=name):
                rig = self.b_in_flight_then_back_to_a()
                with unlistable(rig.h.m.sync.sync_dir, after):
                    rig.launcher_restarts()
                    rig.tick(); rig.settle()
                    self.assertEqual((rig.writes, len(rig.requests), sorted(self.kept(rig))),
                                     (2, 2, ["payload-2.json", "synced.json"]),
                                     "nothing is sent, and nothing touched, on a listing that failed")
                rig.tick(); rig.settle()
                self.assertEqual(sorted(self.kept(rig)), ["synced.json"])
                rig.game_stops(); rig.settle()
                rig.ended_within_the_deadline()
                self.assertEqual((rig.next_launch(), rig.notes(), rig.writes), (A, (["saved"], True), 3))

    def test_with_the_card_service_out_of_reach_it_is_not_called_saved(self):
        for name, after in self.FAULTS:
            with self.subTest(fails_at=name):
                rig = self.b_in_flight_then_back_to_a()
                rig.unsent = True               # asked what the card holds, and then no save can be sent
                with unlistable(rig.h.m.sync.sync_dir, after):
                    rig.launcher_restarts()
                rig.tick(); rig.settle()
                # Found once it could be listed, kept as the witness, and
                # the next payload numbered after it.
                self.assertEqual(sorted(self.kept(rig)), ["synced.json", "unanswered.json"])
                self.assertEqual(rig.h.m.sync.sequence, 3)
                rig.game_stops(); rig.settle()
                rig.ended_within_the_deadline()
                codes, ok = rig.notes()
                self.assertEqual((rig.next_launch(), codes[:2], ok, rig.writes),
                                 (B, ["not_saved", "earlier_unconfirmed"], False, 2))

    def test_never_listed_the_session_ends_unconfirmed_and_keeps_what_it_had(self):
        for name, after in self.FAULTS:
            for down in (False, True):
                with self.subTest(fails_at=name, card_service_down=down):
                    rig = self.b_in_flight_then_back_to_a()
                    rig.down = down
                    with unlistable(rig.h.m.sync.sync_dir, after):
                        rig.launcher_restarts()
                        rig.tick(); rig.settle()
                        self.assertEqual(sorted(self.kept(rig)), ["payload-2.json", "synced.json"])
                        rig.game_stops(); rig.settle()
                    rig.ended_within_the_deadline()
                    self.assertEqual((rig.next_launch(), rig.notes(), rig.writes, len(rig.requests)),
                                     (B, (["save_unconfirmed", "saved_earlier"], False), 2, 2))

    def test_with_nothing_in_doubt_a_confirmed_save_is_still_saved(self):
        # The control: the same faults over a directory that keeps only the
        # record. Once listed, nothing is written that need not be.
        for name, after in self.FAULTS:
            with self.subTest(fails_at=name):
                rig = Rig(self)
                rig.game_writes(A); rig.tick(); rig.settle()
                with unlistable(rig.h.m.sync.sync_dir, after):
                    rig.launcher_restarts()
                    rig.tick(); rig.settle()
                rig.game_stops(); rig.settle()
                rig.ended_within_the_deadline()
                self.assertEqual((rig.next_launch(), rig.notes(), rig.writes), (A, (["saved"], True), 1))

    def test_a_listing_that_works_is_as_before(self):
        rig = self.b_in_flight_then_back_to_a()
        rig.launcher_restarts()
        rig.game_stops(); rig.settle()
        rig.ended_within_the_deadline()
        self.assertEqual((rig.next_launch(), rig.notes(), rig.writes), (A, (["saved"], True), 3))


class WhatTheCardMayHoldAfterMoreThanOneRestart(unittest.TestCase):
    """Writes that may be on the card stay known as such however many
    launchers adopt the session after the one that sent them: each finds
    in the directory what the one before it found."""
    APART = directory_saves.UNANSWERED_APART_MAX

    @staticmethod
    def kept(rig):
        return sorted(path.name for path in rig.h.m.sync.sync_dir.iterdir() if path.name != "synced.json")

    def b_unanswered_then_c_not_sent(self):
        """B is on the card and its answer never came; its witness could
        not be made, so its payload stays where it was written. C, made
        over what the card service said the card holds, could not be sent,
        and its payload could not be removed. From then on the card service
        is out of reach."""
        rig = Rig(self)
        rig.lose.add(0)
        rig.game_writes(B); rig.tick(); rig.settle()
        rig.tick(card_link.SAVE_TIMEOUT)
        with no_room("unanswered.json"):
            rig.answer_times_out(0)
        rig.unsent = True
        with unremovable("payload-"):
            rig.game_writes(C); rig.tick(); rig.settle()
        rig.unsent, rig.down = False, True
        self.assertEqual((rig.next_launch(), self.kept(rig), len(rig.questions)), (B, ["payload-1.json", "payload-2.json"], 1))
        return rig

    def ends(self, rig):
        rig.tick(); rig.settle()
        rig.game_stops(); rig.settle()
        rig.ended_within_the_deadline()
        codes, ok = rig.notes()
        return rig.next_launch(), codes[:2], ok

    def test_back_at_the_unanswered_state_it_is_unconfirmed_for_any_launcher(self):
        for restarts in (1, 2, 3, 6):
            with self.subTest(restarts=restarts):
                rig = self.b_unanswered_then_c_not_sent()
                rig.game_writes(B)
                for _ in range(restarts):
                    rig.launcher_restarts()
                    self.assertEqual(self.kept(rig), ["payload-1.json", "unanswered.json"])
                    self.assertEqual(sorted(files[UNIT] for files in rig.h.m.sync.unanswered_snapshots), sorted([B, C]))
                self.assertEqual(self.ends(rig), (B, ["save_unconfirmed"], False))

    def test_other_contents_refused_are_still_two_facts(self):
        # The control: A is in neither payload, so it is known not saved.
        for restarts in (1, 2, 3, 6):
            with self.subTest(restarts=restarts):
                rig = self.b_unanswered_then_c_not_sent()
                rig.game_writes(A)
                for _ in range(restarts):
                    rig.launcher_restarts()
                self.assertEqual(self.ends(rig), (B, ["not_saved", "earlier_unconfirmed"], False))

    def test_the_card_service_back_settles_it(self):
        for restarts in (1, 2, 3, 6):
            with self.subTest(restarts=restarts):
                rig = self.b_unanswered_then_c_not_sent()
                rig.game_writes(A)
                for _ in range(restarts):
                    rig.launcher_restarts()
                rig.down = False
                rig.tick(); rig.settle()
                self.assertEqual(self.kept(rig), [])
                self.assertEqual(self.ends(rig), (A, ["saved"], True))

    def unanswered_each_restart(self, states):
        """Each state reaches the card, its answer is lost and the launcher
        is restarted with the write still in flight."""
        rig = Rig(self)
        rig.lose.update(range(len(states)))
        for state in states:
            rig.game_writes(state); rig.tick(); rig.settle()
            self.assertEqual(rig.next_launch(), state)
            rig.launcher_restarts()
        return rig

    def test_as_many_as_are_kept_apart_are_each_known(self):
        rig = self.unanswered_each_restart([A, B])
        self.assertEqual(self.kept(rig), ["payload-2.json", "unanswered.json"])
        self.assertEqual([files[UNIT] for files in rig.h.m.sync.unanswered_snapshots], [A, B])
        rig.game_writes(C)
        rig.down = True
        self.assertEqual(self.ends(rig), (B, ["not_saved", "earlier_unconfirmed"], False))

    def test_more_than_are_kept_apart_are_not_told_apart_and_stay_bounded(self):
        states = [A, B, C, self.D, A, C, B, self.D]
        for count in range(self.APART + 1, len(states) + 1):
            with self.subTest(unanswered=count):
                rig = self.unanswered_each_restart(states[:count])
                # One name stands for those that were set aside; what the
                # card may hold is no longer known, and is not said to be.
                kept = self.kept(rig)
                self.assertEqual((kept[:1], kept[-1:], len(kept)), (["others.json"], ["unanswered.json"], self.APART + 1))
                self.assertIsNone(rig.h.m.sync.unanswered_snapshots)
                last = states[count - 1]
                other = next(state for state in (A, B, C, self.D) if state != last)
                rig.game_writes(other)
                rig.down = True
                rig.tick(); rig.settle()
                rig.launcher_restarts()          # and the launcher after it knows no more
                self.assertIsNone(rig.h.m.sync.unanswered_snapshots)
                self.assertLessEqual(len(self.kept(rig)), self.APART + 1)
                self.assertEqual(self.ends(rig), (last, ["save_unconfirmed"], False))

    D = zlib.compress(b"<Flag a='8'/><Pos x='5' y='6'/>\n\0")

    def test_set_aside_they_go_with_the_next_confirmed_write(self):
        rig = self.unanswered_each_restart([A, B, C, self.D])
        rig.game_writes(B)
        rig.tick(); rig.settle()
        self.assertEqual(self.kept(rig), [])
        self.assertEqual(self.ends(rig), (B, ["saved"], True))

    def test_when_they_cannot_be_set_aside_they_stay_and_count(self):
        rig = self.unanswered_each_restart([A, B])
        rig.lose.add(2)
        rig.game_writes(C); rig.tick(); rig.settle()
        with no_room("others.json"):
            rig.launcher_restarts()
        sync = rig.h.m.sync
        self.assertEqual(self.kept(rig), ["payload-2.json", "payload-3.json", "unanswered.json"])
        self.assertEqual((sync.unanswered_snapshots, [path.name for path in sync.stale]), (None, ["payload-2.json"]))
        rig.launcher_restarts()                  # the directory working again
        self.assertEqual(self.kept(rig), ["others.json", "payload-3.json", "unanswered.json"])
        rig.game_writes(A)
        rig.down = True
        self.assertEqual(self.ends(rig), (C, ["save_unconfirmed"], False))

    def unanswered_and_never_set_aside(self):
        """Every write reaches the card and loses its answer, the launcher
        is restarted each time, and no payload can be given the one name
        the older ones are set aside under."""
        rig = Rig(self)
        states = [A, B, C, self.D, A, B, C, self.D, A, B]
        rig.lose.update(range(len(states)))
        # The witness and those kept apart, then those that could not be
        # set aside, up to the bound on what cannot be removed.
        most = self.APART + directory_saves.STALE_PAYLOADS_MAX
        with no_room("others.json"):
            for state in states:
                rig.game_writes(state); rig.tick(); rig.settle()
                rig.launcher_restarts()
                self.assertLessEqual(len(self.kept(rig)), most)
        # Each payload kept was sent, and nothing was sent after the last
        # one that could be kept: the card holds that one.
        self.assertEqual(rig.next_launch(), states[most - 1])
        self.assertEqual(len(self.kept(rig)), most)
        return rig, states

    def test_those_that_cannot_be_set_aside_are_bounded_and_nothing_is_said_saved(self):
        rig, states = self.unanswered_and_never_set_aside()
        with no_room("others.json"):
            sent = rig.next_launch()
            self.assertNotEqual(sent, states[-1])
            self.assertEqual(self.ends(rig), (sent, ["save_unconfirmed"], False))

    def test_those_that_could_not_be_set_aside_go_with_the_next_confirmed_write(self):
        # The control: the directory working again, the game saves as ever.
        rig, states = self.unanswered_and_never_set_aside()
        rig.lose.clear()
        rig.game_writes(C); rig.tick(); rig.settle()
        self.assertEqual(self.kept(rig), [])
        self.assertEqual(self.ends(rig), (C, ["saved"], True))

    def test_one_that_cannot_be_set_aside_does_not_stop_the_next_save(self):
        # The control: below the bound a save is still prepared and sent.
        rig = self.unanswered_each_restart([A, B])
        rig.lose.add(2)
        rig.game_writes(C); rig.tick(); rig.settle()
        with no_room("others.json"):
            rig.launcher_restarts()
            rig.game_writes(self.D); rig.tick(); rig.settle()
            self.assertEqual(rig.next_launch(), self.D)
            self.assertEqual(self.kept(rig), [])


class TwoWritesUnansweredInOneSession(unittest.TestCase):
    """The launcher gives up on the answer to A; the game saves B, and the
    question that comes before B waits for A's write, which does not end
    while the session lasts. A was not confirmed and may come to be on the
    card; B never left the console."""

    def a_unanswered_b_asked(self):
        rig = Rig(self)
        self.addCleanup(rig.gate.set)
        rig.gate.clear()
        rig.lose.add(0)
        rig.game_writes(A); rig.tick()
        self.assertTrue(rig.entered.wait(5), "the first write never started")
        rig.tick(card_link.SAVE_TIMEOUT); rig.answer_times_out(0)
        rig.game_writes(B); rig.tick()
        self.assertEqual((len(rig.requests), rig.card.asked is not None), (1, True))
        self.assertIsNone(rig.next_launch(), "nothing is on the card yet")
        return rig

    def ends_out_of_reach(self, rig, last):
        """The session ends at its deadline with the card service out of
        reach of anything new; then the write that was under way ends."""
        rig.game_writes(last)
        rig.down = True
        rig.tick(); rig.settle()
        rig.game_stops(); rig.settle()
        rig.tick(card_link.SAVE_TIMEOUT + 5.1)          # the session's one deadline, from the tick that saw the stop
        rig.ended_within_the_deadline()
        codes, ok = rig.notes()
        rig.gate.set(); rig.settle()
        return rig.next_launch(), codes[:2], ok

    def test_back_at_the_first_it_is_unconfirmed_and_the_card_holds_it(self):
        self.assertEqual(self.ends_out_of_reach(self.a_unanswered_b_asked(), A), (A, ["save_unconfirmed"], False))

    def test_at_the_second_it_was_never_sent_and_is_not_saved(self):
        self.assertEqual(self.ends_out_of_reach(self.a_unanswered_b_asked(), B), (A, ["not_saved", "earlier_unconfirmed"], False))

    def test_other_contents_are_still_two_facts(self):
        self.assertEqual(self.ends_out_of_reach(self.a_unanswered_b_asked(), C), (A, ["not_saved", "earlier_unconfirmed"], False))

    def test_the_same_contents_unanswered_twice_are_one_payload(self):
        rig = Rig(self)
        rig.lose.update([0, 1])
        rig.game_writes(B); rig.tick(); rig.settle()
        rig.tick(card_link.SAVE_TIMEOUT); rig.answer_times_out(0)
        rig.h.m.sync.pending = True              # the next save point: the same bytes, written again
        rig.tick(); rig.settle()
        rig.tick(card_link.SAVE_TIMEOUT); rig.answer_times_out(1)
        sync = rig.h.m.sync
        self.assertEqual((rig.writes, [path.name for path in sync.evidence], sync.unanswered_snapshots),
                         (2, ["unanswered.json"], [{UNIT: B}]))


class WhatWasRefusedIsSaidOfTheCaptureItWasToldOf(unittest.TestCase):
    """B is on the card and its answer never came. A is refused: other
    progress, known not saved. Then the game holds something else, and
    that last capture ends before anything is sent. What the player is
    told is about that last capture, not about A."""

    def b_unanswered_then_a_refused(self):
        rig = Rig(self)
        rig.lose.add(0)
        rig.game_writes(B); rig.tick(); rig.settle()
        rig.tick(card_link.SAVE_TIMEOUT); rig.answer_times_out(0)
        rig.down = True
        rig.game_writes(A); rig.tick(); rig.settle()
        self.assertEqual((rig.next_launch(), rig.h.m.sync.newer_refused), (B, True))
        return rig

    def ends(self, rig):
        rig.game_stops(); rig.settle()
        rig.ended_within_the_deadline()
        codes, ok = rig.notes()
        return rig.next_launch(), codes[:2], ok, rig.writes

    UNCONFIRMED = (B, ["save_unconfirmed"], False, 1)
    TWO_FACTS = (B, ["not_saved", "earlier_unconfirmed"], False, 1)

    def over_the_bound(self, last):
        """A and C not sent and neither payload can be removed: at the
        bound, the last capture is not even prepared."""
        rig = Rig(self)
        rig.lose.add(0)
        rig.game_writes(B); rig.tick(); rig.settle()
        rig.tick(card_link.SAVE_TIMEOUT); rig.answer_times_out(0)
        rig.unsent = True
        with unremovable("payload-"):
            for state in (A, C):
                rig.game_writes(state); rig.tick(); rig.settle()
            self.assertEqual(len(rig.h.m.sync.stale), directory_saves.STALE_PAYLOADS_MAX)
            requests = len(rig.requests)
            rig.game_writes(last); rig.tick(); rig.settle()
            self.assertEqual(len(rig.requests), requests, "at the bound nothing is prepared or sent")
            return self.ends(rig)

    def test_at_the_bound_back_at_the_unanswered_state_is_unconfirmed(self):
        self.assertEqual(self.over_the_bound(B), self.UNCONFIRMED)

    def test_at_the_bound_other_contents_are_still_two_facts(self):
        self.assertEqual(self.over_the_bound(A), self.TWO_FACTS)

    def test_a_payload_that_cannot_be_prepared(self):
        for name, fault in (("no room to begin it", lambda: no_room("payload-3.json.tmp", "payload-4.json.tmp")),
                            ("no room to finish it", stops_midway)):
            for last, told in ((B, self.UNCONFIRMED), (C, self.TWO_FACTS)):
                with self.subTest(fault=name, back_at_the_unanswered_state=last == B):
                    rig = self.b_unanswered_then_a_refused()
                    with fault():
                        rig.game_writes(last); rig.tick(); rig.settle()
                        self.assertEqual(self.ends(rig), told)

    def test_more_than_a_save_may_be_is_no_write_that_was_unanswered(self):
        # Nothing over the card's bound was ever sent: it is other contents
        # than the write in doubt, and known not saved.
        rig = self.b_unanswered_then_a_refused()
        rig.session.write(rig.h, UNIT, os.urandom(launcher_side.SPEC["max_bytes"] + 1))
        rig.tick(); rig.settle()
        self.assertEqual(self.ends(rig), self.TWO_FACTS)
        self.assertEqual(rig.h.result()["saves"]["notes"][0].get("error"), "save_too_large")

    def test_a_capture_that_could_not_read_the_units_calls_nothing_lost(self):
        rig = self.b_unanswered_then_a_refused()
        rig.game_writes(B)
        with patch.object(directory_saves.DirectorySync, "_read_units", side_effect=OSError(errno.EIO, "Input/output error")):
            self.assertEqual(self.ends(rig), self.UNCONFIRMED)

    def test_the_last_capture_refused_is_told_of_itself(self):
        # The controls: the last capture is sent and refused.
        for last, told in ((B, self.UNCONFIRMED), (C, self.TWO_FACTS), (A, self.TWO_FACTS)):
            with self.subTest(back_at_the_unanswered_state=last == B):
                rig = self.b_unanswered_then_a_refused()
                rig.game_writes(last); rig.tick(); rig.settle()
                self.assertEqual(self.ends(rig), told)

    def test_the_card_service_back_settles_it(self):
        rig = self.b_unanswered_then_a_refused()
        rig.down = False
        rig.game_writes(C); rig.tick(); rig.settle()
        self.assertEqual(self.ends(rig), (C, ["saved"], True, 2))


SLOT = "save-0001.sav"      # a second unit of the same save


def units_in(envelope):
    """The units of a save as the card service wrote it or offers it."""
    return {entry["path"]: base64.b64decode(entry["data"]) for entry in json.loads(envelope.read_bytes())["payload"]["files"]}


def next_launch_units(rig):
    """Every unit the next launch of the game is given, by the card service's own copy."""
    rig.next_launch()
    return units_in(rig.disk / "offered.json")


def on_the_card(rig, name="save.json"):
    found, = (rig.disk / "c1").rglob(name)
    return found


@contextlib.contextmanager
def record_unreadable(rig, times=None, error=errno.EIO):
    """Opening the session's record of the last save written fails: every
    time, or the first `times`. Yields the failures as they happen."""
    record, opener, failures = rig.h.m.sync.sync_dir / "synced.json", open, []

    def opening(path, *args, **kwargs):
        if path == record and (times is None or len(failures) < times):
            failures.append(error)
            raise OSError(error, os.strerror(error))
        return opener(path, *args, **kwargs)
    with patch("builtins.open", opening):
        yield failures


class WhenTheRecordOfTheLastSaveCannotBeRead(unittest.TestCase):
    """A save of two units, both confirmed. The game removes the first from
    its directory, or leaves it torn, and goes on saving the second: the
    first stays on the card as it was (docs/saves.md), carried from the
    session's record of the last save written. A launcher that adopts the
    session and cannot read that record has nothing to carry it from."""

    def two_units(self, torn):
        rig = Rig(self)
        rig.game_writes(A)
        rig.session.write(rig.h, SLOT, B)
        rig.tick(); rig.settle()
        self.assertEqual(next_launch_units(rig), {UNIT: A, SLOT: B})
        if torn:
            rig.game_writes(A[:4])
        else:
            (rig.h.savedir / UNIT).unlink()
        return rig

    def saves_the_second(self, rig, data):
        rig.session.write(rig.h, SLOT, data)
        rig.tick(); rig.settle()

    def ends(self, rig):
        rig.game_stops(); rig.settle()
        rig.ended_within_the_deadline()
        return rig.notes()

    KEPT = {False: (["saved"], True), True: (["saved", "slot_kept_previous"], False)}

    def test_read_at_the_next_tick_the_first_unit_is_carried(self):
        for error in (errno.EIO, errno.EMFILE):
            for torn in (False, True):
                with self.subTest(error=errno.errorcode[error], torn=torn):
                    rig = self.two_units(torn)
                    with record_unreadable(rig, times=1, error=error) as failures:
                        rig.launcher_restarts()
                        self.assertEqual(failures, [error])
                    self.saves_the_second(rig, C)
                    self.assertEqual((self.ends(rig), next_launch_units(rig)), (self.KEPT[torn], {UNIT: A, SLOT: C}))

    def test_and_a_save_after_it_leaves_it_in_both_copies(self):
        rig = self.two_units(torn=False)
        with record_unreadable(rig, times=1):
            rig.launcher_restarts()
        self.saves_the_second(rig, C)
        self.saves_the_second(rig, B)
        self.assertEqual(self.ends(rig), (["saved"], True))
        self.assertEqual(next_launch_units(rig), {UNIT: A, SLOT: B})
        self.assertEqual(units_in(on_the_card(rig, "save.json.prev")), {UNIT: A, SLOT: C})

    def never_read(self, rig, spoil):
        """What is the same whatever keeps the record from being read: no
        write is sent, the card's two copies are not touched, and the
        result does not say saved."""
        before = on_the_card(rig).read_bytes()
        sent = len(rig.requests)
        with spoil():
            rig.launcher_restarts()
            self.saves_the_second(rig, C)
            rig.launcher_restarts()             # nor by the launcher after it
            self.saves_the_second(rig, C)
            told = self.ends(rig)
        self.assertEqual((told, len(rig.requests)), ((["save_unconfirmed"], False), sent))
        self.assertEqual(on_the_card(rig).read_bytes(), before)
        self.assertEqual(next_launch_units(rig), {UNIT: A, SLOT: B})

    def test_never_read_nothing_is_written_and_the_card_keeps_both(self):
        for torn in (False, True):
            with self.subTest(torn=torn):
                rig = self.two_units(torn)
                self.never_read(rig, functools.partial(record_unreadable, rig))

    def test_a_record_that_is_not_whole_is_not_an_empty_one(self):
        rig = self.two_units(torn=False)
        record = rig.h.m.sync.sync_dir / "synced.json"
        record.write_bytes(record.read_bytes()[:40])
        self.never_read(rig, contextlib.nullcontext)

    def test_not_read_by_two_launchers_and_then_read(self):
        rig = self.two_units(torn=False)
        sent = len(rig.requests)
        with record_unreadable(rig):
            rig.launcher_restarts()
            self.saves_the_second(rig, C)
            rig.launcher_restarts()
            rig.tick(); rig.settle()
            self.assertEqual(len(rig.requests), sent)
        rig.tick(); rig.settle()                # read at this tick: the capture owed is made
        self.assertEqual((self.ends(rig), next_launch_units(rig)), ((["saved"], True), {UNIT: A, SLOT: C}))

    def test_read_only_once_the_game_has_stopped(self):
        rig = self.two_units(torn=False)
        with record_unreadable(rig):
            rig.launcher_restarts()
            self.saves_the_second(rig, C)
        self.assertEqual((self.ends(rig), next_launch_units(rig)), ((["saved"], True), {UNIT: A, SLOT: C}))

    def test_read_at_once_as_ever(self):
        # The controls: no fault, and a fault on another file.
        for torn in (False, True):
            with self.subTest(torn=torn):
                rig = self.two_units(torn)
                with record_unreadable(rig, times=0) as failures:
                    rig.launcher_restarts()
                    self.saves_the_second(rig, C)
                    self.assertEqual((self.ends(rig), next_launch_units(rig)), (self.KEPT[torn], {UNIT: A, SLOT: C}))
                self.assertEqual(failures, [])


class AConfirmedSlotIsNeverLost(unittest.TestCase):
    """Two slots on the card, confirmed. A later save of the session cannot
    take the second from the game's directory, which removed it; the card
    holds it, and it is carried as the card holds it or nothing is
    written over it. What the next launch receives is read back as bytes."""
    OTHER = "save-0001.sav"

    def both_confirmed_then_the_record_not_kept(self):
        """A and B confirmed; then B in the second slot again, confirmed,
        with no room for the record: the card holds both, and a launcher
        that adopts the session finds the older record beside the payload."""
        rig = Rig(self)
        rig.game_writes(A); rig.tick(); rig.settle()
        with no_room("synced.json"):
            rig.session.write(rig.h, self.OTHER, B); rig.tick(); rig.settle()
        self.assertEqual((rig.answers[-1][1], next_launch_units(rig)), (True, {UNIT: A, self.OTHER: B}))
        return rig

    def unreadable(self, sync_dir, name, times):
        """Opening that file of the session's directory fails, `times` times."""
        original, hits = builtins.open, []

        def opening(file, *args, **kwargs):
            if isinstance(file, Path) and file.parent == sync_dir and file.name == name and len(hits) < times:
                hits.append(name)
                raise OSError(errno.EIO, "Input/output error")
            return original(file, *args, **kwargs)
        return patch.object(builtins, "open", opening), hits

    def the_second_removed_and_the_first_saved(self, rig, data=C):
        (rig.h.savedir / self.OTHER).unlink()
        rig.game_writes(data); rig.tick(); rig.settle()

    def ends(self, rig):
        rig.game_stops(); rig.settle()
        rig.ended_within_the_deadline()
        return rig.notes(), next_launch_units(rig)

    def test_what_was_kept_read_once_with_an_error_on_adoption(self):
        for errors in (0, 1):
            with self.subTest(read_errors=errors):
                rig = self.both_confirmed_then_the_record_not_kept()
                fault, hits = self.unreadable(rig.h.m.sync.sync_dir, "unanswered.json", errors)
                with fault:
                    rig.launcher_restarts()
                self.assertEqual(hits, ["unanswered.json"] * errors)
                self.the_second_removed_and_the_first_saved(rig)
                self.assertEqual(self.ends(rig), ((["saved"], True), {UNIT: C, self.OTHER: B}))

    def test_the_record_not_kept_and_the_slot_confirmed_carried(self):
        rig = self.both_confirmed_then_the_record_not_kept()
        with no_room("synced.json"):
            rig.launcher_restarts()
        self.the_second_removed_and_the_first_saved(rig)
        self.assertEqual(self.ends(rig), ((["saved"], True), {UNIT: C, self.OTHER: B}))

    def test_with_no_copy_to_carry_the_card_is_kept_and_the_player_told_then_saved_once_it_can_be(self):
        rig = self.both_confirmed_then_the_record_not_kept()
        fault, hits = self.unreadable(rig.h.m.sync.sync_dir, "unanswered.json", 2)
        with fault:
            rig.launcher_restarts()
            self.the_second_removed_and_the_first_saved(rig)
            self.assertEqual(len(hits), 2, "read back on adoption and again for the capture")
            # The card holds B in the second slot and no copy of it can be
            # read: nothing is written over the card, and the player is told.
            self.assertEqual((len(rig.requests), next_launch_units(rig)), (2, {UNIT: A, self.OTHER: B}))
            self.assertEqual(rig.h.m.sync.summary("exited")["notes"],
                             [{"code": "not_saved", "error": "save_failed"}, {"code": "earlier_unconfirmed"}])
        # The fault goes; the game saves again and the second slot is kept.
        rig.game_writes(self.D); rig.tick(); rig.settle()
        self.assertEqual(self.ends(rig), ((["saved"], True), {UNIT: self.D, self.OTHER: B}))

    D = zlib.compress(b"<Flag a='8'/><Pos x='5' y='6'/>\n\0")
    E = zlib.compress(b"<Flag a='9'/><Pos x='6' y='7'/>\n\0")

    def test_a_write_that_ends_after_the_answer_is_found_and_its_slot_kept(self):
        # Both slots confirmed. The launcher sends C and E and stops before
        # the card service has read that save from its socket. The launcher
        # that adopts the session cannot rename its payload, which stays
        # where it was written. The game removes the second slot and saves
        # D. Asked, the card service says A and B; the write of C and E ends
        # right after it answers. The save made over A and B is refused;
        # asked again, the launcher carries E, of which it keeps the payload.
        rig = Rig(self)
        rig.game_writes(A); rig.session.write(rig.h, self.OTHER, B); rig.tick(); rig.settle()
        late = len(rig.requests)
        rig.delayed.add(late)
        rig.game_writes(C); rig.session.write(rig.h, self.OTHER, self.E); rig.tick(); rig.settle()
        with no_room("unanswered.json"):
            rig.launcher_restarts()
        self.assertEqual(sorted(os.listdir(rig.h.m.sync.sync_dir)), [f"payload-{late + 1}.json", "synced.json"])
        rig.before_told = lambda: rig.deliver(late)
        self.the_second_removed_and_the_first_saved(rig, self.D)
        self.assertEqual(rig.answers[-3:], [(late, True, None), (late + 1, False, "save_changed"), (late + 2, True, None)])
        self.assertEqual([answer["units"] for answer in rig.questions],
                         [{UNIT: digest(A), self.OTHER: digest(B)}, {UNIT: digest(C), self.OTHER: digest(self.E)}])
        self.assertEqual(self.ends(rig), ((["saved"], True), {UNIT: self.D, self.OTHER: self.E}))

    def test_through_restarts_and_saves(self):
        rig = self.both_confirmed_then_the_record_not_kept()
        fault, hits = self.unreadable(rig.h.m.sync.sync_dir, "unanswered.json", 1)
        with fault:
            rig.launcher_restarts()
        for data in (C, self.D, A):
            self.the_second_removed_and_the_first_saved(rig, data) if (rig.h.savedir / self.OTHER).exists() \
                else (rig.game_writes(data), rig.tick(), rig.settle())
            self.assertEqual(next_launch_units(rig), {UNIT: data, self.OTHER: B})
            rig.launcher_restarts()
        self.assertEqual(self.ends(rig), ((["saved"], True), {UNIT: A, self.OTHER: B}))


class ASaveReadInPieces(unittest.TestCase):
    """Three slots on the card (A, B, C), the copy before them A and A, the
    record of the last write not kept. The game removes the second and
    third slots and saves the first as B in a session adopted after a
    launcher restart. The card's save is read in pieces of 17 bytes each
    time it is read, as a read may legally return before the end of a
    file: what the card service tells the launcher, what a save is checked
    against and what the next launch is given are the same either way."""
    SECOND, THIRD = "save-0001.sav", "save-0002.sav"
    PIECE = 17

    def three_slots_adopted(self):
        rig = Rig(self)
        rig.game_writes(A); rig.session.write(rig.h, self.SECOND, A)
        rig.tick(); rig.settle()
        with no_room("synced.json"):
            rig.session.write(rig.h, self.SECOND, B); rig.session.write(rig.h, self.THIRD, C)
            rig.tick(); rig.settle()
        self.assertEqual(next_launch_units(rig), {UNIT: A, self.SECOND: B, self.THIRD: C})
        (rig.h.savedir / self.SECOND).unlink()
        (rig.h.savedir / self.THIRD).unlink()
        rig.launcher_restarts()
        return rig

    def in_pieces(self, path):
        """Every read of that file returns at most PIECE bytes, none of them
        changed; the pieces returned are counted."""
        real, pieces, target = os.read, [], os.stat(path)

        def read(fd, count):
            st = os.fstat(fd)
            if (st.st_dev, st.st_ino) == (target.st_dev, target.st_ino) and count > self.PIECE:
                data = real(fd, self.PIECE)
                pieces.append(len(data))
                return data
            return real(fd, count)
        return patch.object(os, "read", read), pieces

    def saves_b_and_ends(self, rig, fault=contextlib.nullcontext()):
        with fault:
            rig.game_writes(B); rig.tick(); rig.settle()
            rig.game_stops(); rig.settle()
        rig.ended_within_the_deadline()
        return next_launch_units(rig), rig.notes()

    def test_a_whole_save_read_in_pieces_is_the_whole_save(self):
        for pieces in (False, True):
            with self.subTest(read_in_pieces=pieces):
                rig = self.three_slots_adopted()
                fault, read = self.in_pieces(on_the_card(rig)) if pieces else (contextlib.nullcontext(), [])
                self.assertEqual(self.saves_b_and_ends(rig, fault),
                                 ({UNIT: B, self.SECOND: B, self.THIRD: C}, (["saved"], True)))
                if pieces:
                    self.assertGreater(len(read), 10, "the save was read in many pieces")

    def test_a_damaged_save_gives_way_to_the_copy_before_it_read_whole_or_in_pieces(self):
        # The current save damaged on the card (a unit's bytes no longer
        # match its digest): the next launch would be given the copy before
        # it, A and A, and that is what the launcher is told and what the
        # save is made over. The damaged one is set aside on the card, its
        # third slot in it, not removed.
        for pieces in (False, True):
            with self.subTest(read_in_pieces=pieces):
                rig = self.three_slots_adopted()
                current = on_the_card(rig)
                document = json.loads(current.read_bytes())
                entry = next(e for e in document["payload"]["files"] if e["path"] == self.THIRD)
                entry["data"] = base64.b64encode(A).decode("ascii")       # another unit's bytes under C's digest
                current.write_text(json.dumps(document))
                fault = self.in_pieces(current)[0] if pieces else contextlib.nullcontext()
                self.assertEqual(self.saves_b_and_ends(rig, fault), ({UNIT: B, self.SECOND: A}, (["saved"], True)))
                damaged, = (rig.disk / "c1").rglob("save.json.damaged-*")
                self.assertIn(self.THIRD, damaged.read_text())


class AUnitIsCarriedAsTheCardHoldsIt(unittest.TestCase):
    """A save of two units, A and B, confirmed. The first is then written
    as B, and the game removes it from its directory and saves the second
    as C. The first goes to the card as the card holds it: A (the record)
    or B, as the write that carried B is known to have ended, or, when that
    is not known, as the card service says when asked."""

    def two_units(self):
        rig = Rig(self)
        rig.game_writes(A)
        rig.session.write(rig.h, SLOT, B)
        rig.tick(); rig.settle()
        self.assertEqual(next_launch_units(rig), {UNIT: A, SLOT: B})
        return rig

    def the_first_becomes_b(self, rig):
        rig.game_writes(B)
        rig.tick(); rig.settle()

    def removes_the_first_and_saves_the_second(self, rig, data=C):
        (rig.h.savedir / UNIT).unlink()
        rig.session.write(rig.h, SLOT, data)
        rig.tick(); rig.settle()

    def ends(self, rig):
        rig.game_stops(); rig.settle()
        rig.ended_within_the_deadline()
        return rig.notes()

    @staticmethod
    def kept(rig):
        return sorted(os.listdir(rig.h.m.sync.sync_dir))

    def confirmed_and_not_recorded(self):
        rig = self.two_units()
        with no_room("synced.json"):
            self.the_first_becomes_b(rig)
        self.assertEqual(next_launch_units(rig), {UNIT: B, SLOT: B})     # the card service wrote it and said so
        return rig

    def test_the_launcher_that_was_told_carries_what_was_confirmed(self):
        # The control with no restart: this launcher knows the card holds B.
        rig = self.confirmed_and_not_recorded()
        with no_room("synced.json"):
            self.removes_the_first_and_saves_the_second(rig)
            self.assertEqual((self.ends(rig), next_launch_units(rig)), ((["saved"], True), {UNIT: B, SLOT: C}))

    def test_the_record_is_kept_at_the_next_tick_it_can_be(self):
        rig = self.confirmed_and_not_recorded()
        self.assertEqual(self.kept(rig), ["payload-2.json", "synced.json"])
        rig.tick()
        self.assertEqual(self.kept(rig), ["synced.json"])
        rig.launcher_restarts()                 # and the launcher after it reads the newer record
        self.removes_the_first_and_saves_the_second(rig)
        self.assertEqual((self.ends(rig), next_launch_units(rig)), ((["saved"], True), {UNIT: B, SLOT: C}))

    def test_adopted_with_the_older_record_the_confirmed_unit_is_carried(self):
        rig = self.confirmed_and_not_recorded()
        sent = len(rig.requests)
        with no_room("synced.json"):
            rig.launcher_restarts()
        self.removes_the_first_and_saves_the_second(rig)
        # The record says A and the payload beside it B: this launcher asks
        # which the card holds, and is told B, which the payload carried.
        self.assertEqual((len(rig.questions), len(rig.requests), next_launch_units(rig)),
                         (1, sent + 1, {UNIT: B, SLOT: C}))
        self.assertEqual(self.ends(rig), (["saved"], True))
        self.assertEqual(next_launch_units(rig), {UNIT: B, SLOT: C})

    def test_and_a_save_that_has_every_unit_in_place_settles_it(self):
        rig = self.confirmed_and_not_recorded()
        with no_room("synced.json"):
            rig.launcher_restarts()
        self.removes_the_first_and_saves_the_second(rig)
        rig.game_writes(A)                      # the game's own choice now, not a carry
        rig.tick(); rig.settle()
        self.assertEqual(self.kept(rig), ["synced.json"])
        self.assertEqual((self.ends(rig), next_launch_units(rig)), ((["saved"], True), {UNIT: A, SLOT: C}))

    def test_a_write_refused_is_no_ground_to_keep_the_record_s_unit_back(self):
        # The control: B never reached the card, nothing is in doubt, and
        # the first unit is carried from the record as ever.
        rig = self.two_units()
        rig.down = True
        self.the_first_becomes_b(rig)
        rig.down = False
        self.assertEqual(next_launch_units(rig), {UNIT: A, SLOT: B})
        for restarts in (0, 1, 2):
            with self.subTest(restarts=restarts):
                for _ in range(restarts):
                    rig.launcher_restarts()
                self.removes_the_first_and_saves_the_second(rig, C if restarts % 2 == 0 else B)
                self.assertEqual(next_launch_units(rig)[UNIT], A)
                rig.game_writes(A)
        self.assertEqual(self.ends(rig), (["saved"], True))

    def unanswered(self, written):
        """The write of B is sent and never answered: `written`, the card
        service made it; otherwise it was still waiting when the launcher
        gave up, and is given up too."""
        rig = self.two_units()
        if written:
            rig.lose.add(len(rig.requests))
            self.the_first_becomes_b(rig)
        else:
            self.addCleanup(rig.gate.set)
            rig.gate.clear()
            rig.fail_write[rig.writes] = cardd.CardError("save_io_error", "no se pudo escribir")
            rig.lose.add(len(rig.requests))
            rig.game_writes(B); rig.tick()
            self.assertTrue(rig.entered.wait(5), "the write never started")
        rig.tick(card_link.SAVE_TIMEOUT); rig.answer_times_out(len(rig.requests) - 1)
        if not written:
            rig.gate.set(); rig.settle()
        self.assertEqual(next_launch_units(rig), {UNIT: B if written else A, SLOT: B})
        return rig

    def test_a_write_unanswered_is_carried_as_the_card_holds_it(self):
        # B landed (`written`) or failed in the card service: the first unit
        # is carried as B or as A, whichever the card holds; never the other.
        for written in (True, False):
            for restarts in (0, 1, 2):
                with self.subTest(written=written, restarts=restarts):
                    rig = self.unanswered(written)
                    held = next_launch_units(rig)[UNIT]
                    for _ in range(restarts):
                        rig.launcher_restarts()
                    self.removes_the_first_and_saves_the_second(rig)
                    self.assertEqual((len(rig.questions), next_launch_units(rig)), (1, {UNIT: held, SLOT: C}))
                    self.assertEqual(self.ends(rig), (["saved"], True))
                    self.assertEqual(next_launch_units(rig), {UNIT: held, SLOT: C})

    def test_a_unit_they_agree_on_is_carried_with_a_write_in_doubt(self):
        # The control: the unanswered write changed the second unit only.
        for restarts in (0, 1, 2):
            with self.subTest(restarts=restarts):
                rig = self.two_units()
                rig.lose.add(len(rig.requests))
                rig.session.write(rig.h, SLOT, A)
                rig.tick(); rig.settle()
                rig.tick(card_link.SAVE_TIMEOUT); rig.answer_times_out(len(rig.requests) - 1)
                for _ in range(restarts):
                    rig.launcher_restarts()
                self.removes_the_first_and_saves_the_second(rig)
                self.assertEqual((self.ends(rig), next_launch_units(rig)), ((["saved"], True), {UNIT: A, SLOT: C}))

    def test_a_unit_only_the_unanswered_write_had_is_not_dropped(self):
        third = "save-0002.sav"
        for restarts in (0, 1):
            with self.subTest(restarts=restarts):
                rig = self.two_units()
                rig.lose.add(len(rig.requests))
                rig.session.write(rig.h, third, C)
                rig.tick(); rig.settle()
                rig.tick(card_link.SAVE_TIMEOUT); rig.answer_times_out(len(rig.requests) - 1)
                self.assertEqual(next_launch_units(rig), {UNIT: A, SLOT: B, third: C})
                (rig.h.savedir / third).unlink()
                for _ in range(restarts):
                    rig.launcher_restarts()
                rig.session.write(rig.h, SLOT, C)
                rig.tick(); rig.settle()
                self.assertEqual(self.ends(rig), (["saved"], True))
                self.assertEqual(next_launch_units(rig), {UNIT: A, SLOT: C, third: C})


class WhatASessionKeepsBesideItsRecord(unittest.TestCase):
    """One bound for every file a session has beside its record, whatever
    each one is and whichever fault left it there."""
    MOST = directory_saves.KEPT_PAYLOADS_MAX

    @staticmethod
    def state(number):
        return zlib.compress(b"<Flag a='%d'/><Pos x='1' y='2'/>\n\0" % number)

    @staticmethod
    def kept(rig):
        return sorted(set(os.listdir(rig.h.m.sync.sync_dir)) - {"synced.json"})

    def test_a_failed_write_refusals_and_what_cannot_be_removed_or_set_aside(self):
        # Every kind at once: the witness of a write that failed in the
        # writing, payloads refused that cannot be removed, adopted again
        # and again, and from the third restart no payload can be given
        # the name the older ones are set aside under.
        for no_others_from in (None, 5):
            with self.subTest(others_refused_from=no_others_from):
                rig = Rig(self)
                rig.game_writes(self.state(0)); rig.tick(); rig.settle()
                rig.fail_write[1] = cardd.CardError("no_space", "No hay espacio en la tarjeta para guardar la partida")
                rig.game_writes(self.state(1)); rig.tick(); rig.settle()
                self.assertEqual(self.kept(rig), ["failed.json"])
                rig.unsent = True                   # each capture is asked for and prepared, and none can be sent
                seen = []
                with contextlib.ExitStack() as faults:
                    faults.enter_context(unremovable("payload-"))
                    for number in range(2, 14):
                        if number == no_others_from:
                            self.assertIn("others.json", self.kept(rig))
                            faults.enter_context(no_room("others.json"))
                        # Looked at after every step, the payload being
                        # prepared or sent included.
                        for step in (functools.partial(rig.game_writes, self.state(number)), rig.tick, rig.settle,
                                     rig.launcher_restarts):
                            step()
                            seen.append(len(self.kept(rig)))
                self.assertLessEqual(max(seen), self.MOST, seen)
                self.assertEqual(rig.next_launch(), self.state(0))      # nothing of it reached the card
                self.assertEqual(max(seen), self.MOST, "the bound was reached, not merely kept under")
                # And it is all gone with the next write confirmed.
                rig.unsent = False
                rig.game_writes(self.state(14)); rig.tick(); rig.settle()
                self.assertEqual((self.kept(rig), rig.next_launch()), ([], self.state(14)))

    def test_a_session_with_no_fault_is_never_held_back_by_it(self):
        # The control: writes unanswered one after another, each made by
        # the card service, are all sent; the bound is for what stays.
        rig = Rig(self)
        states = [self.state(number) for number in range(8)]
        rig.lose.update(range(len(states)))
        for number, state in enumerate(states):
            rig.game_writes(state); rig.tick(); rig.settle()
            self.assertEqual((len(rig.requests), rig.next_launch()), (number + 1, state))
            rig.launcher_restarts()
            self.assertLess(len(self.kept(rig)), self.MOST)

    def test_the_most_it_may_keep_fits_in_the_launch_store(self):
        # The store is one tmpfs for the staged game, the game's own save
        # directory and what the session keeps: each at its largest.
        mount = (Path(__file__).resolve().parent.parent / "services/mun-launchd/deploy/run-mun-launch.mount").read_text()
        store = int(re.search(r"size=(\d+)M", mount).group(1)) * 1024 * 1024
        largest = save_units.DIRECTORY_SAVES_MAX_BYTES
        # The largest payload: every unit a snapshot may hold, each name as
        # long as a name may be, their bytes adding up to the bound.
        names = [f"{number:02d}".ljust(128, "n") for number in range(save_units.MAX_UNIT_FILES)]
        self.assertTrue(all(save_units._SEGMENT.fullmatch(name) for name in names))
        snapshot = dict.fromkeys(names, b"")
        snapshot[names[0]] = bytes(largest)
        payload = len(directory_saves._payload_bytes(snapshot, names, 0.0))
        self.assertGreater(payload, largest * 4 // 3)
        staged_game, record = cardd.STAGE_MAX_BYTES, payload
        everything = staged_game + largest + record + self.MOST * payload
        self.assertLessEqual(everything, store)
        self.assertGreater(everything + payload, store, "one more payload would not fit: the bound is not loose")


if __name__ == "__main__":
    unittest.main()

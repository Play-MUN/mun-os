"""Safe release against what else the card service is doing with the card:
a verdict still on its way, a second request, a save, the card being pulled.
A released card is unmounted; nothing read before may speak for it after."""
import json
import shutil
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_cardd import CardError, FakeMounter, Harness, RealDirMounter, cardd, game_info  # noqa: E402
import card_saves  # noqa: E402

RELEASE = {"type": "release", "serial": "NPT-game"}


class VerdictAfterReleaseTests(unittest.TestCase):
    """The reader's verdict is queued for the manager, and the release is
    asked before the manager takes it."""

    def read_then_release(self, valid, unmount_fails=False):
        queued = threading.Event()

        def validate(mount):
            if not valid:
                raise CardError("manifest_missing", "Falta el manifiesto")
            return game_info()

        self.h = Harness(validator=validate)

        def schedule(step):
            self.h.pending.append(step)
            queued.set()

        self.h.manager.schedule = schedule
        self.h.mounter.fail_strict_unmount = unmount_fails
        self.h.manager.device_added("vdc", "NPT-game", "/dev/vdc")
        self.assertTrue(queued.wait(5), "the reader's verdict was never queued")
        self.assertEqual(self.h.states(), [("c1", "reading", True)])
        self.released = []
        self.h.manager.release(dict(RELEASE), self.released.append)
        self.h.pump()
        return self.h.manager.cards["vdc"]

    def test_a_card_released_while_read_is_not_made_valid_by_its_verdict(self):
        card = self.read_then_release(valid=True)
        self.assertEqual([reply["ok"] for reply in self.released], [True])
        self.assertEqual([state for _, state, _ in self.h.states()], ["reading", "released"])
        self.assertEqual((card.state, card.mount, card.info), ("released", None, None))
        self.assertEqual(self.h.mounter.log, [("mount", "c1"), ("umount", "c1")])

    def test_a_card_released_while_read_is_not_made_invalid_by_its_verdict(self):
        card = self.read_then_release(valid=False)
        self.assertEqual([reply["ok"] for reply in self.released], [True])
        self.assertEqual([state for _, state, _ in self.h.states()], ["reading", "released"])
        self.assertEqual((card.state, card.error), ("released", None))

    def test_a_release_that_fails_leaves_the_verdict_to_decide(self):
        for valid, state in ((True, "valid"), (False, "invalid")):
            with self.subTest(valid=valid):
                card = self.read_then_release(valid=valid, unmount_fails=True)
                self.assertEqual([reply["error"]["code"] for reply in self.released], ["unmount_failed"])
                self.assertEqual([state_ for _, state_, _ in self.h.states()], ["reading", state])
                self.assertEqual(card.state, state)

    def test_a_card_that_could_not_be_mounted_is_released_as_what_it_is(self):
        h = Harness(mounter=FakeMounter(fail_for=("vdc",)))
        h.manager.device_added("vdc", "NPT-game", "/dev/vdc")
        self.assertEqual(h.states()[-1][1], "invalid")
        released = []
        h.manager.release(dict(RELEASE), released.append)
        self.assertEqual([reply["ok"] for reply in released], [True])
        self.assertEqual(h.states()[-1][1], "released")
        self.assertNotIn(("umount", "c1"), h.mounter.log, "nothing was mounted")

    def test_the_same_card_put_in_again_is_read_afresh(self):
        self.read_then_release(valid=True)
        self.h.manager.device_removed("vdc")
        self.h.manager.device_added("vdc", "NPT-game", "/dev/vdc")
        self.h.pump()
        self.assertEqual(self.h.states()[-2:], [("c2", "reading", True), ("c2", "valid", True)])


class ReleaseNamesItsInsertionTests(unittest.TestCase):
    """A request made for one insertion, handled when the same serial is in
    again: the card in the reader now was never asked for."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="release-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.mounter = RealDirMounter(self.tmp)
        self.h = Harness(mounter=self.mounter, validator=lambda mount: game_info())
        self.first = self.put_in()

    def put_in(self):
        self.h.manager.device_added("vdc", "NPT-game", "/dev/vdc")
        self.h.pump()
        return self.h.manager.cards["vdc"]

    def ask(self, **named):
        answers = []
        self.h.manager.release(dict(RELEASE, **named), answers.append)
        while self.h.pending:       # a release answers on this thread: nothing to wait for
            self.h.pending.pop(0)()
        return answers

    def pull_and_put_back(self):
        self.h.manager.device_removed("vdc")
        second = self.put_in()
        self.assertNotEqual(second.insertion, self.first.insertion)
        return second

    def test_a_request_for_the_insertion_in_the_reader_releases_it(self):
        answers = self.ask(insertion=self.first.insertion)
        self.assertEqual([(a["ok"], a["insertion"]) for a in answers], [(True, self.first.insertion)])
        self.assertEqual((self.first.state, self.first.mount), ("released", None))

    def test_a_request_for_an_insertion_that_left_does_not_touch_the_card_put_in_since(self):
        asked_for = self.first.insertion
        second = self.pull_and_put_back()
        mount = second.mount
        answers = self.ask(insertion=asked_for)
        self.assertEqual([a["error"]["code"] for a in answers], ["card_mismatch"])
        self.assertEqual((second.state, second.mount, second.releasing), ("valid", mount, False))
        self.assertNotIn(("umount", second.slot), self.mounter.log)
        self.assertEqual(self.h.states()[-1], (second.slot, "valid", True), "nothing was published about it")

    def test_the_card_put_in_since_still_saves(self):
        asked_for = self.first.insertion
        second = self.pull_and_put_back()
        self.ask(insertion=asked_for)
        saved = []
        self.h.manager.save({"type": "save", "slot": second.slot, "insertion": second.insertion, "serial": "NPT-game",
                             "version": "0.1.0", "game": "mun.collect", "session": "s1", "schema": 1,
                             "payload": {"n": 7}}, saved.append)
        for _ in range(50):
            if saved:
                break
            self.h.pump()
            threading.Event().wait(0.02)
        self.assertEqual([reply["ok"] for reply in saved], [True])
        stored = json.loads((self.tmp / second.slot / "saves" / "mun.collect" / "save.json").read_text())
        self.assertEqual(stored["payload"], {"n": 7})

    def test_a_stale_request_does_not_join_or_end_the_wait_of_a_release_of_the_new_card(self):
        asked_for = self.first.insertion
        second = self.pull_and_put_back()
        second.saving = True                      # a save in flight holds the new card's own release
        waiting = self.ask(insertion=second.insertion)
        self.assertEqual(waiting, [])
        stale = self.ask(insertion=asked_for)
        self.assertEqual([a["error"]["code"] for a in stale], ["card_mismatch"])
        self.assertEqual(len(second.release_replies), 1, "the stale request did not join the wait")
        second.saving = False
        self.h.manager._advance_release(second)
        self.assertEqual([(a["ok"], a["insertion"]) for a in waiting], [(True, second.insertion)])
        self.assertEqual(len(stale), 1, "and hears nothing more")

    def test_a_request_from_before_the_service_restarted_is_for_no_card_of_the_new_service(self):
        asked_for = self.first.insertion
        again = Harness(mounter=RealDirMounter(self.tmp), validator=lambda mount: game_info())
        again.manager.device_added("vdc", "NPT-game", "/dev/vdc")
        again.pump()
        card = again.manager.cards["vdc"]
        self.assertEqual(card.slot, self.first.slot, "the slot's name is used again")
        answers = []
        again.manager.release(dict(RELEASE, insertion=asked_for), answers.append)
        self.assertEqual([a["error"]["code"] for a in answers], ["card_mismatch"])
        self.assertEqual(card.state, "valid")

    def test_a_request_that_names_no_insertion_is_for_the_card_in_the_reader(self):
        """The operator's `mun-launchd release SERIAL`."""
        second = self.pull_and_put_back()
        answers = self.ask()
        self.assertEqual([(a["ok"], a["insertion"]) for a in answers], [(True, second.insertion)])
        self.assertEqual(second.state, "released")


class SavingHarness(unittest.TestCase):
    """A game card on a real directory, with a save held at its first step."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="release-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.mounter = RealDirMounter(self.tmp)
        self.h = Harness(mounter=self.mounter, validator=lambda mount: game_info())
        self.h.manager.device_added("vdc", "NPT-game", "/dev/vdc")
        self.h.pump()
        self.insertion = self.h.manager.snapshot()["cards"][0]["insertion"]
        self.saved = []
        self.started, self.gate = threading.Event(), threading.Event()
        self.addCleanup(self.gate.set)
        write = cardd._write_save

        def held(*args, **kwargs):
            self.started.set()
            if not self.gate.wait(8):
                raise RuntimeError("the test never let the save go on")
            return write(*args, **kwargs)

        patcher = patch.object(cardd, "_write_save", held)
        patcher.start()
        self.addCleanup(patcher.stop)

    def save(self, n):
        self.h.manager.save({"type": "save", "slot": "c1", "insertion": self.insertion, "serial": "NPT-game",
                             "version": "0.1.0", "game": "mun.collect", "session": "s1", "schema": 1,
                             "payload": {"n": n}}, self.saved.append)

    def stored(self, slot="c1"):
        path = self.tmp / slot / "saves" / "mun.collect" / "save.json"
        return json.loads(path.read_text())["payload"] if path.exists() else None


class TwoReleasesTests(SavingHarness):
    def ask_twice_while_saving(self):
        self.save(1)
        self.assertTrue(self.started.wait(5))
        self.first, self.second = [], []
        self.h.manager.release(dict(RELEASE), self.first.append)
        self.h.manager.release(dict(RELEASE), self.second.append)
        self.assertEqual((self.first, self.second), ([], []), "both wait for the save in flight")

    def test_each_request_is_answered_once_when_the_save_ends(self):
        self.ask_twice_while_saving()
        self.gate.set()
        self.h.pump()
        self.assertEqual([reply["ok"] for reply in self.saved], [True])
        self.assertEqual(self.stored(), {"n": 1})
        self.assertEqual(([reply["ok"] for reply in self.first], [reply["ok"] for reply in self.second]), ([True], [True]))
        self.assertEqual(self.mounter.log.count(("umount", "c1")), 1)
        self.assertEqual(self.h.manager.cards["vdc"].state, "released")

    def test_both_hear_an_unmount_that_fails_and_the_card_stays_usable(self):
        self.ask_twice_while_saving()
        self.mounter.fail_strict_unmount = True
        self.gate.set()
        self.h.pump()
        for answers in (self.first, self.second):
            self.assertEqual([reply["error"]["code"] for reply in answers], ["unmount_failed"])
        card = self.h.manager.cards["vdc"]
        self.assertEqual((card.state, card.releasing), ("valid", False))
        self.assertEqual(self.stored(), {"n": 1})

    def test_both_hear_that_the_card_was_pulled(self):
        self.ask_twice_while_saving()
        self.h.manager.device_removed("vdc")
        for answers in (self.first, self.second):
            self.assertEqual([reply["error"]["code"] for reply in answers], ["card_removed"])
        self.gate.set()
        self.h.pump()
        self.assertEqual((len(self.first), len(self.second)), (1, 1), "nothing answers them again")
        self.assertEqual([reply["error"]["code"] for reply in self.saved], ["card_removed"])


class PulledUnderASaveTests(SavingHarness):
    def test_a_card_pulled_and_put_back_under_a_write_keeps_its_save_and_the_new_one_is_untouched(self):
        self.gate.set()
        self.save(1)
        self.h.pump()
        self.assertEqual(self.stored(), {"n": 1})
        # The second save is held inside the write itself: its mount is read
        # and remounted for writing, its directory not yet opened.
        writing, go_on = threading.Event(), threading.Event()
        self.addCleanup(go_on.set)
        open_dir = card_saves.open_save_dir

        def held(*args, **kwargs):
            writing.set()
            if not go_on.wait(8):
                raise RuntimeError("the test never let the write go on")
            return open_dir(*args, **kwargs)

        with patch.object(card_saves, "open_save_dir", held):
            self.save(2)
            self.assertTrue(writing.wait(5))
            self.h.manager.device_removed("vdc")
            self.h.manager.device_added("vdc", "NPT-game", "/dev/vdc")
            go_on.set()
            for _ in range(10):
                if len(self.saved) == 2:
                    break
                self.h.pump()
        self.assertEqual(self.saved[1]["error"]["code"], "card_removed")
        self.assertEqual(self.stored("c1"), {"n": 1}, "the save it had is the save it keeps")
        self.assertIsNone(self.stored("c2"), "the card put in is not written to by the earlier session")
        self.assertNotIn(("remount", "c2", "rw"), self.mounter.log)


class MountReadOnceTests(unittest.TestCase):
    def test_a_card_pulled_as_its_mount_is_read_is_a_removed_card(self):
        tmp = Path(tempfile.mkdtemp(prefix="release-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        (tmp / "saves").mkdir()

        class Pulled(cardd.Card):
            """Its reader pulls it the moment the writer has looked at its mount."""
            armed = False

            def __getattribute__(self, name):
                value = super().__getattribute__(name)
                if name == "mount" and value is not None and super().__getattribute__("armed"):
                    self.armed = False
                    self.mount = None
                    self.generation += 1
                return value

        card = Pulled(slot="c1", device="vdc", serial="NPT-game", state="valid", active=True,
                      info=game_info(), mount=str(tmp))
        mounter = RealDirMounter(tmp)
        card.armed = True
        with self.assertRaises(CardError) as refused:
            card_saves._write_save(mounter, card, card.info, b'{"format": "neptune-save/1", "schema": 1, "payload": {}}\n',
                              0, lambda: card.generation, log=cardd.log)
        self.assertEqual(refused.exception.code, "card_removed")
        self.assertEqual(list((tmp / "saves").iterdir()), [], "nothing was written")

    def test_the_remount_names_the_mount_it_checked(self):
        ran = []

        class Recording(cardd.Mounter):
            def _run(self, kind, argv, target, code, message):
                ran.append((argv[-1], target))
                return 0, ""

        class Pulled(cardd.Card):
            armed = False

            def __getattribute__(self, name):
                value = super().__getattribute__(name)
                if name == "mount" and value is not None and super().__getattribute__("armed"):
                    self.armed = False
                    self.mount = None
                return value

        card = Pulled(slot="c1", device="vdc", serial="NPT-game", mount="/run/mun/cards/c1")
        card.armed = True
        Recording(Path("/run/mun/cards")).remount(card, rw=True)
        self.assertEqual(ran, [("/run/mun/cards/c1", "/run/mun/cards/c1")])


class RefusalCauseTests(unittest.TestCase):
    """A release refused because the card is still in use says why beside
    its code, as data (`cause`), and whether the release goes on
    (`pending`): the interface words its notice from them, never from the
    service's sentence. What each cause promises is held against what the
    card then does. A refusal the service gives no reason for carries no
    cause."""

    def setUp(self):
        self.h = Harness(validator=lambda mount: game_info())
        self.timers = []
        self.h.manager.later = lambda seconds, fn: self.timers.append(fn)
        self.h.manager.device_added("vdc", "NPT-game", "/dev/vdc")
        self.h.pump()
        self.card = self.h.manager.cards["vdc"]

    def release(self, **named):
        answers = []
        self.h.manager.release({**RELEASE, "insertion": self.card.insertion, **named}, answers.append)
        return answers

    def test_a_reading_not_over_by_the_deadline_is_reading_and_the_release_goes_on_by_itself(self):
        self.card.edition_reading = True     # the console's own reading of the card has not ended
        answers = self.release()
        self.assertEqual((answers, len(self.timers)), ([], 1), "it waits, to a deadline")
        self.timers.pop()()
        self.assertEqual([(a["ok"], a["insertion"]) for a in answers], [(False, self.card.insertion)])
        error = answers[0]["error"]
        self.assertEqual((error["code"], error["cause"], error["pending"]), ("card_busy", "reading", True))
        self.assertEqual(error["message"], "La tarjeta sigue en uso; no la retires", "the existing fields stay")
        self.assertTrue(self.card.releasing)
        self.assertNotIn(("umount", "c1"), self.h.mounter.log)
        # The reading ends: the release finishes with no one asking again,
        # and the card is published as released.
        self.h.manager._edition_ended(self.card, self.card.generation, None)
        self.assertEqual((self.card.state, self.h.states()[-1][1]), ("released", "released"))
        self.assertEqual(self.h.mounter.log[-1], ("umount", "c1"))
        self.assertEqual(len(answers), 1)

    def test_a_card_that_cannot_be_closed_is_close_failed_and_the_release_is_called_off(self):
        self.card.writable = True            # a save left it writable
        self.h.mounter.refuse_read_only = True
        answers = self.release()
        error = answers[0]["error"]
        self.assertEqual((answers[0]["ok"], answers[0]["insertion"]), (False, self.card.insertion))
        self.assertEqual((error["code"], error["cause"], error["pending"]), ("card_busy", "close_failed", False))
        self.assertEqual((self.card.state, self.card.releasing), ("valid", False), "called off: in use, as before")
        self.assertEqual(self.timers, [], "nothing goes on by itself")
        # Asked again once the card can be closed, it is released.
        self.h.mounter.refuse_read_only = False
        self.assertEqual([a["ok"] for a in self.release()], [True])
        self.assertEqual(self.card.state, "released")

    def test_a_refusal_given_no_reason_carries_no_cause(self):
        refusals = []
        self.h.mounter.fail_strict_unmount = True
        refusals += self.release()                              # unmount_failed
        self.h.mounter.fail_strict_unmount = False
        refusals += self.release(insertion="0" * 16)            # card_mismatch
        self.card.edition_reading = True
        waiting = [self.release() for _ in range(cardd.RELEASE_WAITERS_MAX)]
        refusals += self.release()                              # release_pending
        self.h.manager.device_removed("vdc")
        refusals += waiting[0]                                  # card_removed
        self.assertEqual([a["error"]["code"] for a in refusals],
                         ["unmount_failed", "card_mismatch", "release_pending", "card_removed"])
        self.assertEqual([("cause" in a["error"], "pending" in a["error"]) for a in refusals], [(False, False)] * 4)


class PendingReleaseOutcomeTests(unittest.TestCase):
    """A release answered at the deadline that it goes on by itself
    (`pending`) still ends, and how is told once nobody is left to answer:
    the card published as `released`, or, if it could not be let go of,
    published with `release_failed` for that attempt and in use again.
    Each request is answered once; nothing is taken from time or from the
    card being taken out."""

    def setUp(self):
        self.h = Harness(validator=lambda mount: game_info())
        self.timers = []
        self.h.manager.later = lambda seconds, fn: self.timers.append(fn)
        self.h.manager.device_added("vdc", "NPT-game", "/dev/vdc")
        self.h.pump()
        self.card = self.h.manager.cards["vdc"]

    def pending(self):
        """Eject safely asked while the console still reads the card, past the deadline."""
        self.card.edition_reading = True
        answers = []
        self.h.manager.release({**RELEASE, "insertion": self.card.insertion}, answers.append)
        self.timers.pop()()
        self.assertEqual([(a["error"]["cause"], a["error"]["pending"]) for a in answers], [("reading", True)])
        self.events = len(self.h.events)
        return answers

    def reading_ends(self):
        self.h.manager._edition_ended(self.card, self.card.generation, None)

    def published(self):
        return [e for e in self.h.events[self.events:] if e["type"] in ("card", "removed")]

    def test_it_ends_released_and_says_so_with_the_card(self):
        answers = self.pending()
        self.reading_ends()
        self.assertEqual([(e["card"]["state"], e["card"]["release_failed"]) for e in self.published()], [("released", None)])
        self.assertEqual(len(answers), 1)

    def failed_after_the_wait(self, fault):
        answers = self.pending()
        fault()
        self.reading_ends()
        published = self.published()
        self.assertEqual(len(published), 1, "said once, with the card")
        record = published[0]["card"]
        self.assertEqual((record["insertion"], record["state"]), (self.card.insertion, "valid"))
        self.assertEqual(record["release_failed"]["attempt"], answers[0]["attempt"], "for the attempt the wait was for")
        self.assertFalse(self.card.releasing, "called off: in use again")
        self.assertEqual(len(answers), 1, "each request answered once")
        self.assertEqual(self.h.manager.snapshot()["cards"][0]["release_failed"], record["release_failed"])
        return answers, record["release_failed"]["error"]

    def test_a_card_that_cannot_be_closed_at_the_end_is_published_as_not_released(self):
        def unclosable():
            self.card.writable = True
            self.h.mounter.refuse_read_only = True
        _, error = self.failed_after_the_wait(unclosable)
        self.assertEqual((error["code"], error["cause"], error["pending"]), ("card_busy", "close_failed", False))

    def test_an_unmount_that_fails_at_the_end_is_published_as_not_released(self):
        def stuck():
            self.h.mounter.fail_strict_unmount = True
        _, error = self.failed_after_the_wait(stuck)
        self.assertEqual(error["code"], "unmount_failed")
        self.assertNotIn("cause", error)

    def test_tried_again_after_that_failure_a_new_attempt_ends_released(self):
        def stuck():
            self.h.mounter.fail_strict_unmount = True
        answers, _ = self.failed_after_the_wait(stuck)
        self.h.mounter.fail_strict_unmount = False
        again = []
        self.h.manager.release({**RELEASE, "insertion": self.card.insertion}, again.append)
        self.assertEqual([a["ok"] for a in again], [True])
        self.assertGreater(again[0]["attempt"], answers[0]["attempt"], "a later attempt than the one that failed")
        self.assertEqual(self.card.state, "released")

    def test_taken_out_during_the_wait_only_its_removal_is_said(self):
        answers = self.pending()
        insertion = self.card.insertion
        self.h.manager.device_removed("vdc")
        self.assertEqual([(e["type"], e.get("insertion")) for e in self.published()], [("removed", insertion)])
        self.assertEqual(len(answers), 1, "nobody is told it was released")
        # Put in again: another insertion, which nothing of that release speaks for.
        self.h.manager.device_added("vdc", "NPT-game", "/dev/vdc")
        self.h.pump()
        again = self.h.manager.cards["vdc"]
        self.assertNotEqual(again.insertion, insertion)
        self.assertEqual((again.state, again.releasing, again.to_dict()["release_failed"]), ("valid", False, None))

    def test_a_failure_with_its_requests_still_waiting_is_their_answer_and_not_published(self):
        self.card.edition_reading = True
        answers = []
        self.h.manager.release({**RELEASE, "insertion": self.card.insertion}, answers.append)
        self.events = len(self.h.events)
        self.h.mounter.fail_strict_unmount = True
        self.reading_ends()                     # before the deadline
        self.assertEqual([a["error"]["code"] for a in answers], ["unmount_failed"])
        self.assertEqual(self.published(), [])
        self.assertIsNone(self.card.release_failed)


if __name__ == "__main__":
    unittest.main()

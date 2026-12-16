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


if __name__ == "__main__":
    unittest.main()

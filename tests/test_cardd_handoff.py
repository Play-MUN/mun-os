"""A card in the reader and the console's library (docs/library.md): what is
in the reader, what the console holds as its game and what is being played
are three things. A card that is merely there does not close the library;
it is set aside safely and read again afterwards. A card released is safe
to take out and stays so. Nothing here ends a save or a game."""

import json
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_cardd_library as lib  # noqa: E402 - its harness; its cases stay its own
import card_wire  # noqa: E402 - beside the service, which the harness has imported
import card_saves  # noqa: E402

cardd = lib.cardd
HELLO = "console/hello.mundisk"
SAVE = {"type": "save", "serial": "NPT-disc", "version": "0.1.0", "game": "mun.collect", "session": "s1", "schema": 1}


class Reader(lib.LibraryHarness):
    """A console with one game in its library and a game card in the reader."""

    def setUp(self):
        super().setUp()
        self.package("hello.mundisk")
        self.scan()
        self.manager.device_added("vdc", "NPT-disc", "/dev/vdc")
        self.settle()
        self.disc = self.manager.cards["vdc"]
        self.assertEqual((self.disc.state, self.disc.active), ("valid", True))

    def settle(self):
        """Run what the workers hand back, until nothing more comes."""
        for _ in range(3):
            self.h.pump(0.2)

    def ask(self, key=HELLO):
        replies = []
        self.manager.select({"key": key}, replies.append)
        self.settle()
        return replies

    def held(self):
        return next((card for card in self.manager.cards.values() if card.package is not None), None)

    def active(self):
        return [card.slot for card in self.manager.cards.values() if card.active]

    def save_on_disc(self, n):
        saved = []
        self.manager.save(dict(SAVE, slot=self.disc.slot, insertion=self.disc.insertion, payload={"n": n}), saved.append)
        self.settle()
        # The reply comes from the card service's writer thread: on a loaded
        # host it can come after settle's fixed pumps. Wait for it, bounded.
        deadline = time.monotonic() + 5
        while not saved and time.monotonic() < deadline:
            self.h.pump(0.1)
        self.assertEqual([reply["ok"] for reply in saved], [True], saved)

    def disc_save(self):
        path = self.tmp / "mounts" / self.disc.slot / "saves" / "mun.collect" / "save.json"
        return path.read_bytes() if path.exists() else None


class SetAsideTests(Reader):
    def test_a_game_of_the_library_opens_with_a_card_in_the_reader(self):
        replies = self.ask()
        self.assertEqual([reply["ok"] for reply in replies], [True])
        game = self.held()
        self.assertEqual((game.state, game.active, replies[0]["serial"]), ("valid", True, game.serial))
        self.assertEqual((self.disc.state, self.disc.active, self.disc.mount), ("waiting", False, None))
        self.assertEqual(self.disc.error["code"], "another_card_active")
        self.assertIn(("umount", self.disc.slot), self.h.mounter.log)
        self.assertEqual(self.active(), [game.slot], "one card is active at a time")

    def test_no_message_ever_shows_two_active_cards(self):
        self.ask()
        self.manager.release({"serial": self.held().serial}, lambda reply: None)
        self.settle()
        shown = {}
        for event in self.h.events:
            if event["type"] == "card":
                shown[event["card"]["slot"]] = event["card"]["active"]
            elif event["type"] == "removed":
                shown.pop(event["slot"], None)
            self.assertLessEqual(sum(shown.values()), 1, event)

    def test_given_back_the_card_is_read_again_as_the_same_insertion(self):
        insertion = self.disc.insertion
        self.ask()
        answers = []
        self.manager.release({"serial": self.held().serial}, answers.append)
        self.settle()
        self.assertEqual([answer["ok"] for answer in answers], [True])
        self.assertIsNone(self.held())
        self.assertEqual((self.disc.state, self.disc.active, self.disc.insertion), ("valid", True, insertion))
        self.assertIsNotNone(self.disc.mount)

    def test_the_cards_save_is_as_it_was_and_the_games_goes_to_the_console(self):
        self.save_on_disc(1)
        before = self.disc_save()
        self.assertEqual(json.loads(before)["payload"], {"n": 1})
        self.ask()
        game, saved = self.held(), []
        self.manager.save(dict(SAVE, slot=game.slot, insertion=game.insertion, serial=game.serial, payload={"n": 50}),
                          saved.append)
        self.settle()
        self.assertEqual([reply["ok"] for reply in saved], [True], saved)
        self.assertEqual(self.disc_save(), before, "the card was not written while it waited")
        kept = list(self.store.rglob("save.json"))
        self.assertEqual([json.loads(path.read_text())["payload"] for path in kept], [{"n": 50}])
        self.manager.release({"serial": game.serial}, lambda reply: None)
        self.settle()
        self.assertEqual(self.disc_save(), before)
        self.save_on_disc(2)                    # and the card saves again, as itself
        self.assertEqual(json.loads(self.disc_save())["payload"], {"n": 2})

    def test_a_card_with_a_save_in_flight_is_not_set_aside(self):
        self.disc.saving = True
        replies = self.ask()
        self.assertEqual([reply["error"]["code"] for reply in replies], ["save_pending"])
        self.assertEqual((self.disc.state, self.disc.active, self.disc.releasing), ("valid", True, False))
        self.assertEqual((self.loops, self.held()), ([], None))

    def test_nor_one_whose_game_is_being_copied_for_the_launcher(self):
        self.disc.staging = 1
        self.assertEqual([reply["error"]["code"] for reply in self.ask()], ["stage_pending"])
        self.assertEqual((self.disc.state, self.disc.active), ("valid", True))

    def test_nor_one_that_is_being_ejected(self):
        self.disc.edition, self.disc.edition_reading = "", True
        self.manager.release({"serial": "NPT-disc"}, lambda reply: None)
        self.assertEqual([reply["error"]["code"] for reply in self.ask()], ["release_pending"])

    def test_only_a_medium_that_can_be_taken_out_is_said_not_to_be(self):
        # Still open for writing, neither is released; the warning not to
        # take it out is the card's, never a game of the library's.
        self.h.mounter.refuse_read_only = True
        self.disc.writable = True
        card = []
        self.manager.release({"serial": "NPT-disc"}, card.append)
        self.assertEqual([(reply["error"]["code"], "no la retires" in reply["error"]["message"]) for reply in card],
                         [("card_busy", True)])
        self.assertEqual([(reply["error"]["cause"], reply["error"]["pending"]) for reply in card], [("close_failed", False)])
        self.h.mounter.refuse_read_only = False
        self.ask()
        game = self.held()
        self.h.mounter.refuse_read_only = True
        game.writable = True
        package = []
        self.manager.release({"serial": game.serial}, package.append)
        self.assertEqual([(reply["error"]["code"], "retire" in reply["error"]["message"]) for reply in package],
                         [("game_busy", False)])
        self.assertEqual([(reply["error"]["cause"], reply["error"]["pending"]) for reply in package], [("close_failed", False)])
        self.assertTrue(game.holds)

    def test_an_unmount_that_fails_refuses_the_choice_and_keeps_the_card(self):
        self.h.mounter.fail_strict_unmount = True
        replies = self.ask()
        self.assertEqual([reply["error"]["code"] for reply in replies], ["unmount_failed"])
        self.assertEqual((self.disc.state, self.disc.active, self.disc.releasing, self.disc.aside),
                         ("valid", True, False, False))
        self.assertIsNotNone(self.disc.mount)
        self.assertEqual((self.loops, self.held()), ([], None))
        self.save_on_disc(3)                    # still the console's card: it saves

    def test_another_game_of_the_library_is_still_refused_until_the_first_is_given_back(self):
        self.package("other.mundisk", edition=lib.EDITION_B)
        self.scan()
        self.ask()
        replies = self.ask("console/other.mundisk")
        self.assertEqual([reply["error"]["code"] for reply in replies], ["another_card_active"])

    def test_pulled_while_it_is_set_aside_the_game_still_opens(self):
        self.disc.edition, self.disc.edition_reading = "", True     # the console still reads it: the unmount waits
        replies = []
        self.manager.select({"key": HELLO}, replies.append)
        self.assertEqual(replies, [], "waiting for the card to be let go")
        self.manager.device_removed("vdc")
        self.settle()
        self.assertEqual([reply["ok"] for reply in replies], [True])
        self.assertEqual(self.active(), [self.held().slot])

    def test_a_release_asked_meanwhile_ends_released_not_waiting(self):
        self.disc.edition, self.disc.edition_reading = "", True
        chosen, released = [], []
        self.manager.select({"key": HELLO}, chosen.append)
        self.manager.release({"serial": "NPT-disc"}, released.append)
        self.manager._edition_ended(self.disc, self.disc.generation, None)
        self.settle()
        self.assertEqual(([reply["ok"] for reply in chosen], [reply["ok"] for reply in released]), ([True], [True]))
        self.assertEqual(self.disc.state, "released")
        self.manager.release({"serial": self.held().serial}, lambda reply: None)
        self.settle()
        self.assertEqual((self.disc.state, self.disc.mount), ("released", None), "told safe to take out: never read again")


class Choosing(Reader):
    """A choice from the library made while the console still reads the
    card in the reader: the card is let go of only when that reading ends,
    so whatever happens meanwhile happens while the card is being let go of."""

    def setUp(self):
        super().setUp()
        self.insertion = self.disc.insertion
        self.timers, self.chosen = [], []
        self.manager.later = lambda seconds, work: self.timers.append(work)
        self.seen = self.watch()

    def watch(self):
        """Each message the service publishes from here on, with the titles
        that hold the console when it is said: inside the service, and for
        a client that has heard everything up to it."""
        seen, publish = [], self.manager.publish
        shown = {card["slot"]: card["active"] and card["state"] != "released" for card in self.manager.snapshot()["cards"]}

        def said(event):
            if event["type"] == "card":
                shown[event["card"]["slot"]] = event["card"]["active"] and event["card"]["state"] != "released"
            elif event["type"] == "removed":
                shown.pop(event["slot"], None)
            seen.append((sum(card.holds for card in self.manager.cards.values()), sum(shown.values()), event["type"]))
            publish(event)
        self.manager.publish = said
        return seen

    def choose(self):
        self.disc.edition, self.disc.edition_reading = "", True
        self.manager.select({"key": HELLO}, self.chosen.append)
        self.assertEqual(self.chosen, [], "waiting for the card to be let go")

    def reading_ends(self):
        self.manager._edition_ended(self.disc, self.disc.generation, None)
        self.settle()

    def give_back(self):
        self.manager.release({"serial": self.held().serial}, lambda reply: None)
        self.settle()

    def one_title(self):
        """Never two, in any state published or held, and one now."""
        self.assertLessEqual(max((inside for inside, _, _ in self.seen), default=0), 1, self.seen)
        self.assertLessEqual(max((told for _, told, _ in self.seen), default=0), 1, self.seen)
        self.assertEqual([card["slot"] for card in self.manager.snapshot()["cards"]
                          if card["active"] and card["state"] != "released"],
                         [card.slot for card in self.manager.cards.values() if card.holds])
        self.assertEqual(sum(card.holds for card in self.manager.cards.values()), 1)

    def restored(self, code):
        """Refused once with `code`, and the card is the console's again:
        the insertion it was, read and mounted."""
        self.assertEqual([reply["error"]["code"] for reply in self.chosen], [code])
        self.assertEqual(self.manager.cards["vdc"], self.disc)
        self.assertEqual((self.disc.insertion, self.disc.state, self.disc.holds), (self.insertion, "valid", True))
        self.assertIsNotNone(self.disc.mount)
        self.assertFalse(self.disc.releasing or self.disc.aside)
        self.one_title()


class OneTitleTests(Choosing):
    """One title holds the console, whatever ends while a card is being let go of: the
    game chosen takes it, and a second card goes on waiting for its turn."""

    def setUp(self):
        super().setUp()
        self.manager.device_added("vdd", "NPT-second", "/dev/vdd")
        self.second = self.manager.cards["vdd"]
        self.assertEqual(self.second.state, "waiting")

    def test_chosen_with_a_second_card_waiting_only_the_game_holds(self):
        self.choose()
        self.reading_ends()
        self.assertEqual([reply["ok"] for reply in self.chosen], [True])
        self.assertEqual((self.disc.state, self.second.state, self.held().holds), ("waiting", "waiting", True))
        self.one_title()

    def test_the_card_pulled_during_the_choice_does_not_give_the_second_its_turn_too(self):
        self.choose()
        self.manager.device_removed("vdc")
        self.settle()
        self.assertEqual([reply["ok"] for reply in self.chosen], [True])
        self.assertEqual((self.second.state, self.second.active, self.second.mount), ("waiting", False, None))
        self.assertTrue(self.held().holds)
        self.one_title()

    def test_nor_does_the_card_ejected_during_the_choice(self):
        self.choose()
        ejected = []
        self.manager.release({"serial": "NPT-disc", "insertion": self.insertion}, ejected.append)
        self.reading_ends()
        self.assertEqual(([reply["ok"] for reply in self.chosen], [reply["ok"] for reply in ejected]), ([True], [True]))
        self.assertEqual((self.disc.state, self.disc.mount), ("released", None))
        self.assertEqual((self.second.state, self.second.active), ("waiting", False))
        self.one_title()

    def test_the_second_card_has_its_turn_when_the_game_is_given_back(self):
        self.choose()
        self.manager.device_removed("vdc")
        self.settle()
        self.give_back()
        self.assertIsNone(self.held())
        self.assertEqual((self.second.state, self.second.active), ("valid", True))
        self.one_title()

    def test_and_the_card_ejected_is_not_read_again_then(self):
        self.choose()
        self.manager.release({"serial": "NPT-disc", "insertion": self.insertion}, lambda reply: None)
        self.reading_ends()
        mounts = self.h.mounter.log.count(("mount", self.disc.slot))
        self.give_back()
        self.assertEqual((self.disc.state, self.disc.mount, self.disc.active), ("released", None, False))
        self.assertEqual(self.h.mounter.log.count(("mount", self.disc.slot)), mounts, "told safe to take out")
        self.assertEqual((self.second.state, self.second.active), ("valid", True))
        self.one_title()

    def test_a_card_put_in_during_the_choice_waits(self):
        self.choose()
        self.manager.device_added("vde", "NPT-third", "/dev/vde")
        self.reading_ends()
        self.assertEqual([reply["ok"] for reply in self.chosen], [True])
        self.assertEqual(self.manager.cards["vde"].state, "waiting")
        self.one_title()

    def test_with_the_game_refused_and_the_card_pulled_the_second_has_its_turn(self):
        self.choose()
        (self.console / "hello.mundisk").unlink()
        self.manager.library_scan()
        self.manager.device_removed("vdc")
        self.settle()
        self.assertEqual([reply["error"]["code"] for reply in self.chosen], ["package_unavailable"])
        self.assertEqual((self.second.state, self.second.active), ("valid", True))
        self.one_title()


class FailedChoiceTests(Choosing):
    """Setting a card aside is undone when the game does not come to hold
    the console: the card is the console's again, the insertion it was,
    with its saves. A card released or taken out is not brought back."""

    def test_a_game_that_cannot_be_attached_gives_the_card_back(self):
        self.save_on_disc(1)
        before = self.disc_save()
        with patch.object(cardd, "loop_attach", side_effect=cardd.CardError("mount_failed", "No se pudo abrir el juego")):
            self.manager.select({"key": HELLO}, self.chosen.append)
            self.settle()
        self.assertIn(("umount", self.disc.slot), self.h.mounter.log, "it had been let go of")
        self.restored("mount_failed")
        self.assertEqual(self.disc_save(), before)
        self.save_on_disc(2)        # and it is written as before

    def test_a_game_that_left_the_library_during_the_wait_gives_the_card_back(self):
        self.save_on_disc(1)
        before = self.disc_save()
        self.choose()
        (self.console / "hello.mundisk").unlink()
        self.manager.library_scan()
        self.reading_ends()
        self.restored("package_unavailable")
        self.assertEqual(self.disc_save(), before)

    def test_past_the_deadline_the_card_is_never_let_go_of(self):
        self.choose()
        self.timers.pop()()
        self.assertEqual([reply["error"]["code"] for reply in self.chosen], ["card_busy"])
        self.assertNotIn("cause", self.chosen[0]["error"], "a choice refused is no release the player asked for")
        self.assertFalse(self.disc.releasing, "nothing is pending for a choice already refused")
        self.reading_ends()
        self.assertNotIn(("umount", self.disc.slot), self.h.mounter.log)
        self.restored("card_busy")

    def test_and_chosen_again_afterwards_the_game_opens(self):
        self.choose()
        self.timers.pop()()
        self.reading_ends()
        again = self.ask()
        self.assertEqual([reply["ok"] for reply in again], [True])
        self.assertEqual((self.disc.state, self.held().holds), ("waiting", True))
        self.one_title()

    def test_a_deadline_that_comes_after_the_reading_ended_changes_nothing(self):
        self.choose()
        self.reading_ends()
        self.timers.pop()()
        self.settle()
        self.assertEqual([reply["ok"] for reply in self.chosen], [True])
        self.assertEqual((self.disc.state, self.disc.insertion), ("waiting", self.insertion))
        self.one_title()

    def test_an_unmount_that_fails_never_displaced_the_card(self):
        self.h.mounter.fail_strict_unmount = True
        self.manager.select({"key": HELLO}, self.chosen.append)
        self.settle()
        self.restored("unmount_failed")

    def test_a_card_the_player_ejected_meanwhile_is_not_brought_back(self):
        self.choose()
        ejected = []
        self.manager.release({"serial": "NPT-disc", "insertion": self.insertion}, ejected.append)
        (self.console / "hello.mundisk").unlink()
        self.manager.library_scan()
        self.reading_ends()
        self.assertEqual([reply["error"]["code"] for reply in self.chosen], ["package_unavailable"])
        self.assertEqual([reply["ok"] for reply in ejected], [True])
        self.assertEqual((self.disc.state, self.disc.mount, self.disc.holds), ("released", None, False))

    def test_nor_one_ejected_past_the_deadline(self):
        self.choose()
        ejected = []
        self.manager.release({"serial": "NPT-disc", "insertion": self.insertion}, ejected.append)
        self.timers.pop()()
        self.assertEqual([reply["error"]["code"] for reply in self.chosen + ejected], ["card_busy", "card_busy"])
        self.assertEqual((ejected[0]["error"]["cause"], ejected[0]["error"]["pending"]), ("reading", True))
        self.assertNotIn("cause", self.chosen[0]["error"])
        self.assertTrue(self.disc.releasing, "the player's release stays pending")
        self.reading_ends()
        self.assertEqual((self.disc.state, self.disc.mount), ("released", None))

    def test_nor_one_taken_out(self):
        self.choose()
        (self.console / "hello.mundisk").unlink()
        self.manager.library_scan()
        self.manager.device_removed("vdc")
        self.settle()
        self.assertEqual([reply["error"]["code"] for reply in self.chosen], ["package_unavailable"])
        self.assertEqual(self.manager.cards, {})

    def test_a_game_refused_once_opened_gives_the_card_back_when_it_is_given_back(self):
        # The file is not the edition chosen: the game stays, refused, for
        # the player to be asked, and the interface gives it back.
        self.opened = lib.EDITION_B
        self.assertEqual([reply["ok"] for reply in self.ask()], [True])
        self.assertEqual((self.held().state, self.held().error["code"]), ("invalid", "edition_changed"))
        self.assertEqual(self.disc.state, "waiting")
        self.give_back()
        self.assertEqual((self.disc.insertion, self.disc.state, self.disc.holds), (self.insertion, "valid", True))


class RefusedGameTests(Choosing):
    """A game of the library that was opened and then refused keeps the
    console until it is given back, so that the player is told before
    anything else takes its place. Every way out of that leaves one title
    holding the console, and the card that was set aside is the console's
    again unless the player took it out or ejected it meanwhile."""

    def setUp(self):
        super().setUp()
        self.opened = lib.EDITION_B          # the file is not the edition chosen
        self.assertEqual([reply["ok"] for reply in self.ask()], [True])
        self.game = self.held()
        self.assertEqual((self.game.state, self.game.error["code"], self.game.holds), ("invalid", "edition_changed", True))
        self.assertEqual((self.disc.state, self.disc.holds, self.disc.mount), ("waiting", False, None))

    def test_nothing_else_happens_until_it_is_given_back(self):
        self.manager.library_scan()
        self.settle()
        self.assertEqual((self.held(), self.game.holds, self.disc.state), (self.game, True, "waiting"))
        self.one_title()

    def test_given_back_the_card_is_the_consoles_again(self):
        self.give_back()
        self.assertIsNone(self.held())
        self.assertEqual((self.disc.insertion, self.disc.state, self.disc.holds), (self.insertion, "valid", True))
        self.assertIsNotNone(self.disc.mount)
        self.one_title()

    def test_it_is_not_prepared_for_the_launcher(self):
        staged = []
        self.manager.stage({"slot": self.game.slot, "serial": self.game.serial, "insertion": self.game.insertion,
                            "dest": str(self.tmp / "launch"), "session": "s1"}, staged.append)
        self.settle()
        self.assertEqual([(reply["ok"], reply["error"]["code"]) for reply in staged], [(False, "card_unavailable")])
        self.assertEqual((self.game.holds, self.disc.state), (True, "waiting"))
        self.one_title()

    def test_another_game_chosen_takes_its_place_and_the_card_goes_on_waiting(self):
        self.package("other.mundisk")
        self.scan()
        self.opened = None
        replies = self.ask("console/other.mundisk")
        self.assertEqual([reply["ok"] for reply in replies], [True])
        self.assertNotIn(self.game, self.manager.cards.values())
        self.assertEqual((self.held().package.key, self.held().state, self.disc.state),
                         ("console/other.mundisk", "valid", "waiting"))
        self.one_title()
        self.give_back()
        self.assertEqual((self.disc.insertion, self.disc.state, self.disc.holds), (self.insertion, "valid", True))
        self.one_title()

    def test_its_file_gone_from_the_library_it_still_waits_to_be_given_back(self):
        (self.console / "hello.mundisk").unlink()
        self.manager.library_scan()
        self.settle()
        self.assertEqual((self.game.holds, self.disc.state), (True, "waiting"))
        self.one_title()
        self.give_back()
        self.assertEqual((self.held(), self.disc.insertion, self.disc.state, self.disc.holds), (None, self.insertion, "valid", True))
        self.one_title()

    def test_the_card_taken_out_meanwhile_is_gone_and_nothing_takes_its_place(self):
        self.manager.device_removed("vdc")
        self.settle()
        self.assertEqual(list(self.manager.cards.values()), [self.game])
        self.one_title()
        self.give_back()
        self.assertEqual(self.manager.cards, {})

    def test_the_card_ejected_meanwhile_is_not_read_again_when_it_is_given_back(self):
        answers = []
        self.manager.release({"serial": "NPT-disc"}, answers.append)
        self.settle()
        self.assertEqual([answer["ok"] for answer in answers], [True])
        self.assertEqual((self.disc.state, self.game.holds), ("released", True))
        self.one_title()
        mounts = [entry for entry in self.h.mounter.log if entry[0] == "mount"]
        self.give_back()
        self.assertEqual((self.held(), self.disc.state, self.disc.holds, self.disc.mount), (None, "released", False, None))
        self.assertEqual([entry for entry in self.h.mounter.log if entry[0] == "mount"], mounts)

    def test_a_second_card_goes_on_waiting_and_the_first_has_the_console_back(self):
        self.manager.device_added("vdd", "NPT-second", "/dev/vdd")
        self.settle()
        second = self.manager.cards["vdd"]
        self.assertEqual((second.state, self.game.holds), ("waiting", True))
        self.one_title()
        self.give_back()
        self.assertEqual((self.disc.insertion, self.disc.state, self.disc.holds, second.state),
                         (self.insertion, "valid", True, "waiting"))
        self.one_title()


class ReleasedCardTests(Reader):
    def release(self):
        answers = []
        self.manager.release({"serial": "NPT-disc"}, answers.append)
        self.settle()
        self.assertEqual([answer["ok"] for answer in answers], [True])

    def test_released_it_is_still_shown_and_is_no_longer_being_released(self):
        self.release()
        self.assertEqual((self.disc.state, self.disc.active, self.disc.releasing, self.disc.holds),
                         ("released", True, False, False))

    def test_a_game_of_the_library_opens_and_the_card_is_not_mounted_again(self):
        self.release()
        mounts = self.h.mounter.log.count(("mount", self.disc.slot))
        self.assertEqual([reply["ok"] for reply in self.ask()], [True])
        self.assertEqual((self.disc.state, self.disc.active), ("released", False))
        self.assertEqual(self.active(), [self.held().slot])
        self.manager.release({"serial": self.held().serial}, lambda reply: None)
        self.settle()
        self.assertEqual((self.disc.state, self.disc.mount), ("released", None))
        self.assertEqual(self.h.mounter.log.count(("mount", self.disc.slot)), mounts)

    def test_a_second_card_that_waited_has_its_turn(self):
        self.manager.device_added("vdd", "NPT-second", "/dev/vdd")
        second = self.manager.cards["vdd"]
        self.assertEqual(second.state, "waiting")
        self.release()
        self.assertEqual((second.state, second.active), ("valid", True))
        self.assertEqual((self.disc.state, self.disc.active), ("released", False))

    def test_a_release_that_fails_leaves_the_card_holding_the_console(self):
        self.h.mounter.fail_strict_unmount = True
        answers = []
        self.manager.release({"serial": "NPT-disc"}, answers.append)
        self.assertEqual([answer["error"]["code"] for answer in answers], ["unmount_failed"])
        self.assertTrue(self.disc.holds)
        self.manager.device_added("vdd", "NPT-second", "/dev/vdd")
        self.assertEqual(self.manager.cards["vdd"].state, "waiting")


class MediumLeavesTheLibraryTests(unittest.TestCase):
    def setUp(self):
        # The medium harness of the library's own tests, used and not run again.
        self.case = lib.MediumTests("test_it_becomes_a_location_and_is_not_the_active_card")
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)

    def released(self, fails=False):
        case = self.case
        case.insert_medium()
        self.assertEqual([row["state"] for row in case.manager.snapshot()["library"]["packages"]], ["valid"])
        case.h.mounter.fail_strict_unmount = fails
        del case.h.events[:]
        answers = []
        case.manager.release({"serial": "NPT-medium"}, answers.append)
        return answers

    def test_released_its_location_and_its_games_are_gone_before_anyone_is_told(self):
        case = self.case
        answers = self.released()
        self.assertEqual([answer["ok"] for answer in answers], [True])
        self.assertIsNone(case.card().mount)
        library = case.manager.snapshot()["library"]
        self.assertEqual((library["locations"], library["packages"]), (["console"], []))
        kinds = [event["type"] for event in case.h.events]
        self.assertIn("library", kinds, "the shell is told the rows left")
        self.assertLess(kinds.index("library"), len(kinds) - 1 - kinds[::-1].index("card"),
                        "before the card is told released")

    def test_a_scan_afterwards_does_not_bring_them_back(self):
        case = self.case
        self.released()
        case.scan()
        self.assertEqual(case.manager.snapshot()["library"]["packages"], [])

    def test_a_release_that_fails_keeps_the_location_and_the_games(self):
        case = self.case
        answers = self.released(fails=True)
        self.assertEqual([answer["error"]["code"] for answer in answers], ["unmount_failed"])
        library = case.manager.snapshot()["library"]
        self.assertEqual(library["locations"], sorted(["console", lib.MEDIUM]))
        self.assertEqual([(row["location"], row["state"]) for row in library["packages"]], [(lib.MEDIUM, "valid")])
        self.assertEqual(case.card().state, "library")


class WaitersTests(Reader):
    def waiting(self, count):
        self.disc.saving = True                 # a save in flight: every request waits
        answers = [[] for _ in range(count)]
        for mine in answers:
            self.manager.release({"serial": "NPT-disc"}, mine.append)
        return answers

    def end_save(self):
        self.disc.saving = False
        self.manager._advance_release(self.disc)
        self.settle()

    def test_one_that_cannot_be_told_does_not_silence_the_others_or_stop_the_release(self):
        self.disc.saving = True
        told = []

        def broken(reply):
            raise RuntimeError("the connection is gone")
        for reply in (broken, told.append, broken, told.append):
            self.manager.release({"serial": "NPT-disc"}, reply)
        with patch.object(cardd, "log", lambda message: None):
            self.end_save()
        self.assertEqual([reply["ok"] for reply in told], [True, True])
        self.assertEqual((self.disc.state, self.disc.mount), ("released", None))

    def test_past_the_bound_a_request_is_answered_at_once_and_the_rest_still_hear(self):
        answers = self.waiting(cardd.RELEASE_WAITERS_MAX + 3)
        kept, refused = answers[:cardd.RELEASE_WAITERS_MAX], answers[cardd.RELEASE_WAITERS_MAX:]
        self.assertEqual(len(self.disc.release_replies), cardd.RELEASE_WAITERS_MAX)
        self.assertEqual([[reply["error"]["code"] for reply in mine] for mine in refused], [["release_pending"]] * 3)
        self.assertEqual(kept, [[] for _ in kept])
        self.end_save()
        self.assertEqual([[reply["ok"] for reply in mine] for mine in kept], [[True]] * cardd.RELEASE_WAITERS_MAX)
        self.assertEqual([len(mine) for mine in refused], [1, 1, 1], "nobody is answered twice")

    def test_connections_that_close_are_not_kept_and_the_release_goes_on(self):
        self.disc.saving = True
        server = card_wire.ControlServer(Path("/unused"), self.manager, log=cardd.log)
        for _ in range(32):
            conn = Mock()
            server.buffers[conn] = b""
            conn.recv.return_value = b'{"type":"release","serial":"NPT-disc"}\n'
            server.handle(conn)
            server.drop(conn)
        self.assertEqual((self.disc.release_replies, server.releases, server.buffers), ([], {}, {}))
        self.assertTrue(self.disc.releasing, "asked for: it does not depend on who waits")
        alive, heard = Mock(), []
        server.buffers[alive] = b""
        alive.recv.return_value = b'{"type":"release","serial":"NPT-disc"}\n'
        server._reply = lambda conn, message: heard.append((conn, message["ok"]))
        server.handle(alive)
        self.end_save()
        self.assertEqual(heard, [(alive, True)])
        self.assertEqual(self.disc.state, "released")


class ConsoleReadingTests(Reader):
    """The console reads a card's edition off its own thread, with files of
    the card open: a card is not unmounted under it."""

    def reading(self):
        """A card whose edition is being read, held inside the reading."""
        self.manager.device_removed("vdc")
        inside, go_on = threading.Event(), threading.Event()
        self.addCleanup(go_on.set)

        def of_mount(mount, manifest, root, entry, cover, check=lambda: None):
            inside.set()
            go_on.wait(8)
            check()
            return lib.EDITION_A

        patcher = patch.object(cardd.card_edition, "of_mount", of_mount)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.manager.device_added("vdc", "NPT-disc", "/dev/vdc")
        self.h.pump()
        self.disc = self.manager.cards["vdc"]
        self.assertTrue(inside.wait(5))
        self.assertTrue(self.disc.edition_reading)
        return go_on

    def test_a_release_waits_for_the_reading_and_then_unmounts(self):
        go_on = self.reading()
        answers = []
        self.manager.release({"serial": "NPT-disc"}, answers.append)
        self.assertEqual(answers, [])
        self.assertNotIn(("umount", self.disc.slot), self.h.mounter.log, "not unmounted under the reading")
        go_on.set()
        self.settle()
        self.assertEqual([answer["ok"] for answer in answers], [True])
        self.assertEqual((self.disc.state, self.disc.edition, self.disc.edition_reading), ("released", "", False))

    def test_a_reading_that_does_not_end_is_answered_busy_at_the_deadline_and_the_release_stays_pending(self):
        go_on = self.reading()
        timers = []
        self.manager.later = lambda seconds, fn: timers.append((seconds, fn))
        answers = []
        self.manager.release({"serial": "NPT-disc"}, answers.append)
        self.assertEqual([seconds for seconds, _ in timers], [cardd.SHAPE_RELEASE_WAIT])
        timers[0][1]()
        self.assertEqual([answer["error"]["code"] for answer in answers], ["card_busy"])
        self.assertTrue(self.disc.releasing)
        go_on.set()
        self.settle()
        self.assertEqual(self.disc.state, "released")
        self.assertEqual(len(answers), 1)

    def test_a_release_that_then_fails_has_the_edition_read_after_all(self):
        go_on = self.reading()
        self.h.mounter.fail_strict_unmount = True
        answers = []
        self.manager.release({"serial": "NPT-disc"}, answers.append)
        go_on.set()
        self.settle()
        self.assertEqual([answer["error"]["code"] for answer in answers], ["unmount_failed"])
        self.settle()
        self.assertEqual((self.disc.state, self.disc.edition), ("valid", lib.EDITION_A))

    def test_a_card_read_to_the_end_has_its_edition(self):
        go_on = self.reading()
        go_on.set()
        self.settle()
        self.assertEqual((self.disc.edition, self.disc.edition_reading), (lib.EDITION_A, False))


class CopyForTheLauncherTests(Reader):
    def test_a_release_waits_for_the_copy_and_the_launcher_is_answered_first(self):
        inside, go_on = threading.Event(), threading.Event()
        self.addCleanup(go_on.set)
        copy = cardd._copy_bounded

        def held(*args, **kwargs):
            inside.set()
            go_on.wait(8)
            return copy(*args, **kwargs)

        order = []
        dest = self.tmp / "launch"
        dest.mkdir()
        with patch.object(cardd, "_copy_bounded", held), patch.object(cardd, "LAUNCH_ROOT_PREFIX", str(self.tmp) + "/"):
            self.manager.stage({"type": "stage", "slot": self.disc.slot, "serial": "NPT-disc", "version": "0.1.0",
                                "insertion": self.disc.insertion, "session": "s1", "dest": str(dest)},
                               lambda reply: order.append(("staged", reply["ok"])))
            self.assertTrue(inside.wait(5))
            self.manager.release({"serial": "NPT-disc"}, lambda reply: order.append(("released", reply["ok"])))
            self.assertEqual((order, self.disc.staging), ([], 1))
            self.assertNotIn(("umount", self.disc.slot), self.h.mounter.log)
            go_on.set()
            self.settle()
        self.assertEqual(order, [("staged", True), ("released", True)])
        self.assertEqual((self.disc.staging, self.disc.state), (0, "released"))
        self.assertTrue((dest / "game").is_file())

    def stage_disc(self, dest, replies):
        self.manager.stage({"type": "stage", "slot": self.disc.slot, "serial": "NPT-disc", "version": "0.1.0",
                            "insertion": self.disc.insertion, "session": "s1", "dest": str(dest)}, replies.append)

    def test_the_laboratory_delay_places_a_removal_inside_the_preparation(self):
        # MUN_CARDD_STAGE_DELAY (docs/development/settings.md): the copy is
        # counted as reading the card and has copied nothing when the card
        # leaves; the launcher is told so and no game is left behind.
        replies, dest = [], self.tmp / "launch"
        dest.mkdir()
        with patch.object(cardd, "STAGE_DELAY", 0.4), patch.object(cardd, "LAUNCH_ROOT_PREFIX", str(self.tmp) + "/"):
            self.stage_disc(dest, replies)
            self.assertEqual((replies, self.disc.staging), ([], 1))
            self.manager.device_removed("vdc")
            deadline = time.monotonic() + 5
            while not replies and time.monotonic() < deadline:
                self.h.pump(0.1)
        self.assertEqual([(reply["type"], reply["ok"], reply["error"]["code"]) for reply in replies],
                         [("staged", False, "card_removed")])
        self.assertEqual(sorted(path.name for path in dest.iterdir()), [])

    def test_no_session_is_prepared_while_an_earlier_save_is_still_being_written(self):
        # A game killed while its save was being written, and played again
        # at once: the new session was prepared, and given the save before,
        # while the write of the one that ended had not landed (seen with
        # MUN_CARDD_SAVE_DELAY in a guest). The preparation is refused until
        # the write has answered; then the same request is served.
        replies, saved, dest = [], [], self.tmp / "launch"
        (dest / "work").mkdir(parents=True)    # the launcher's: the save is given to the session there
        with patch.object(card_saves, "SAVE_DELAY", 0.4), patch.object(cardd, "LAUNCH_ROOT_PREFIX", str(self.tmp) + "/"):
            self.manager.save(dict(SAVE, slot=self.disc.slot, insertion=self.disc.insertion, payload={"n": 7}), saved.append)
            self.assertEqual((saved, self.disc.saving), ([], True))
            self.stage_disc(dest, replies)
            self.assertEqual([(reply["ok"], reply["error"]["code"]) for reply in replies], [(False, "save_pending")])
            self.assertEqual((self.disc.staging, sorted(path.name for path in dest.iterdir())), (0, ["work"]))
            deadline = time.monotonic() + 5
            while not saved and time.monotonic() < deadline:
                self.h.pump(0.1)
            self.assertEqual([reply["ok"] for reply in saved], [True], saved)
            self.assertEqual(json.loads(self.disc_save())["payload"], {"n": 7})
            del replies[:]
            self.stage_disc(dest, replies)
            while not replies and time.monotonic() < deadline:
                self.h.pump(0.1)
        self.assertEqual([reply["ok"] for reply in replies], [True], replies)
        self.assertTrue((dest / "game").is_file())

    def test_the_laboratory_delay_alone_changes_nothing_but_the_time(self):
        replies, dest = [], self.tmp / "launch"
        dest.mkdir()
        with patch.object(cardd, "STAGE_DELAY", 0.3), patch.object(cardd, "LAUNCH_ROOT_PREFIX", str(self.tmp) + "/"):
            started = time.monotonic()
            self.stage_disc(dest, replies)
            while not replies and time.monotonic() < started + 5:
                self.h.pump(0.1)
            took = time.monotonic() - started
        self.assertEqual([reply["ok"] for reply in replies], [True])
        self.assertGreaterEqual(took, 0.3)
        self.assertTrue((dest / "game").is_file())
        self.assertEqual(cardd.STAGE_DELAY, 0, "no delay unless the laboratory sets one")


if __name__ == "__main__":
    unittest.main()

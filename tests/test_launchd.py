"""State-machine tests for mun-launchd with fake systemd, shell, cards and staging."""

import ctypes
import json
import os
import shutil
import socket
import struct
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "mun-launchd"))

import display_hold  # noqa: E402
import card_link  # noqa: E402
import launchd  # noqa: E402
import runtime_profiles  # noqa: E402
import save_units  # noqa: E402


def game_card(slot="c1", serial="NPT-game", version="0.1.0", kind="game", entry="content/mun-collect", state="valid",
              insertion="ins-1", card_id="mun.collect"):
    return {"slot": slot, "insertion": insertion, "serial": serial, "state": state, "active": True,
            "info": {"id": card_id, "title": "MUN Collect", "version": version, "kind": kind, "entry": entry}}


class FakeRunner:
    def __init__(self):
        self.dirs = set(); self.started = []; self.stopped = []; self.forgotten = []; self.status = {}
        self.fail_start = False
        self.uid = 4242   # stands for the game user's uid

    def prepare_dir(self, sid):
        self.dirs.add(sid); return Path("/run/mun/launch") / sid

    def remove_dir(self, sid):
        self.dirs.discard(sid)

    def start_unit(self, sid, session):
        if self.fail_start:
            raise RuntimeError("systemd-run failed: no such user")
        self.started.append(sid)
        self.status[sid] = {"active": True, "finished": False, "over": False, "changing": False,
                            "result": None, "exit_code": None, "signal": None}

    def unit_status(self, sid):
        return self.status.get(sid, {"active": False, "finished": True, "over": True, "result": "success", "exit_code": 0, "signal": None})

    def keep_session(self, sid, session):
        self.records = getattr(self, "records", {})
        self.records[sid] = dict(session)

    def drop_session(self, sid):
        getattr(self, "records", {}).pop(sid, None)

    def forget_unit(self, sid):
        self.forgotten.append(sid)

    def stop_unit(self, sid):
        self.stopped.append(sid)
        self.status[sid] = {"active": False, "finished": True, "over": True, "result": "success", "exit_code": None, "signal": 15}

    def finish(self, sid, code=0, signal=None, result="success", started=True):
        self.status[sid] = {"active": False, "finished": True, "over": True, "result": result, "exit_code": code, "signal": signal,
                            "started": started}

    # A cleanup unit that succeeded, unless a test says otherwise.
    DONE = {"load": "loaded", "state": "active", "substate": "exited", "result": "success"}

    def cleanup_status(self, sid):
        return getattr(self, "cleanup", {}).get(sid, self.DONE)

    def release_cleanup(self, sid, outcome):
        self.released = getattr(self, "released", []) + [(sid, outcome)]

    def list_cleanup_units(self):
        return list(getattr(self, "cleanup", {}))


class FakeShell:
    def __init__(self): self.log = []
    def stop(self): self.log.append("stop")
    def start(self): self.log.append("start")
    def running(self): return self.log[-1:] == ["start"]


class FakePerformance:
    """PerformanceHold's calls, written into the shell's log to see the order."""
    def __init__(self, log): self.log = log
    def hold(self): self.log.append("performance on")
    def release(self): self.log.append("performance off")


class Harness:
    def __init__(self, card=None, stage_ok=True, stage_error=None):
        self.cards = launchd.CardView()
        self.cards.apply({"type": "snapshot", "cards": [card] if card else []})
        self.runner, self.shell = FakeRunner(), FakeShell()
        self.events, self.pending, self.stage_requests = [], [], []
        self.time = 100.0
        self.stage_ok, self.stage_error = stage_ok, stage_error
        self.auto_stage = True
        events = launchd.SessionEvents(publish=self.events.append, schedule=self.pending.append, clock=lambda: self.time)
        self.m = launchd.SessionManager(launchd.CardAccess(self.cards, self.stager), self.runner, self.shell, events)

    def stager(self, request, reply):
        self.stage_requests.append(request)
        if self.auto_stage:
            reply({"ok": True, "path": request["dest"] + "/game", "size": 707208, "sha256": "ab" * 32} if self.stage_ok
                  else {"ok": False, "error": self.stage_error or {"code": "entry_too_large", "message": "demasiado grande"}})

    def pump(self):
        while self.pending:
            self.pending.pop(0)()

    def advance(self, seconds):
        self.time += seconds
        self.m.tick()

    def result(self):
        return self.m.results.current()


EDITION, OTHER_EDITION = "a" * 64, "b" * 64


class TheEditionAcrossAReaderRestart(unittest.TestCase):
    """The reader restarts while a game runs and publishes the card again
    under a new insertion. The session goes on with it only if it is the
    same game: serial, card id and content version, and the edition where
    the session knows its own; a game of the library keeps its saves by
    edition."""

    def running(self, edition=EDITION):
        h = Harness(dict(game_card(), edition=edition) if edition else game_card())
        sid = h.m.launch({"slot": "c1", "serial": "NPT-game", "version": "0.1.0"})["session"]
        h.pump(); h.advance(0.5)
        self.assertEqual(h.m.state, "running")
        return h, sid

    @staticmethod
    def reconnects(h, edition, version="0.1.0"):
        h.cards.connected = False
        h.m.reader_disconnected()
        card = game_card(insertion="ins-2", version=version)
        if edition:
            card["edition"] = edition
        h.cards.apply({"type": "snapshot", "cards": [card]})
        h.m.reader_reconnected()

    @staticmethod
    def edition_read(h, insertion, edition):
        h.cards.apply({"type": "edition", "slot": "c1", "insertion": insertion, "edition": edition})
        h.m.card_changed()

    @staticmethod
    def game_saves(h, sid):
        replies = []
        h.m.save_request(sid, {"type": "save", "schema": 1, "data": {"level": 2}}, replies.append)
        h.pump()
        return [request for request in h.stage_requests if request.get("type") == "save"], replies

    def test_the_same_edition_takes_the_session_up_and_its_saves_name_it(self):
        h, sid = self.running()
        self.reconnects(h, EDITION)
        self.assertEqual((h.m.state, h.m.session["insertion"], h.runner.stopped), ("running", "ins-2", []))
        sent, _ = self.game_saves(h, sid)
        self.assertEqual([(request["insertion"], request.get("edition")) for request in sent], [("ins-2", EDITION)])

    def test_another_edition_of_the_same_version_ends_the_session_and_gets_no_save(self):
        h, sid = self.running()
        self.reconnects(h, OTHER_EDITION)
        self.assertEqual((h.m.state, h.m.session["insertion"], h.runner.stopped), ("stopping", "ins-1", [sid]))
        sent, replies = self.game_saves(h, sid)
        self.assertEqual((sent, replies[0]["error"]["code"]), ([], "no_session"), "nothing of it reaches the other edition")

    def test_another_version_ends_the_session_as_before(self):
        h, sid = self.running()
        self.reconnects(h, EDITION, version="0.2.0")
        self.assertEqual(h.m.state, "stopping")

    def test_an_edition_still_to_be_read_is_waited_for(self):
        for later, state in ((EDITION, "running"), (OTHER_EDITION, "stopping")):
            with self.subTest(same=later == EDITION):
                h, sid = self.running()
                self.reconnects(h, None)
                self.assertEqual((h.m.state, h.m.session["insertion"]), ("running", "ins-1"), "waited for, not taken up yet")
                self.edition_read(h, "ins-2", later)
                self.assertEqual(h.m.state, state)

    def test_an_edition_never_read_ends_the_session_at_the_deadline(self):
        h, sid = self.running()
        self.reconnects(h, None)
        h.advance(launchd.READER_GRACE + 1)
        self.assertEqual((h.m.state, h.runner.stopped), ("stopping", [sid]))

    def test_an_edition_read_after_the_launch_counts(self):
        h, sid = self.running(edition=None)
        self.edition_read(h, "ins-9", EDITION)
        self.assertIsNone(h.m.session.get("edition"), "not of another insertion")
        self.edition_read(h, "ins-1", EDITION)
        self.assertEqual(h.m.session.get("edition"), EDITION)
        self.reconnects(h, OTHER_EDITION)
        self.assertEqual(h.m.state, "stopping")

    def test_with_no_edition_known_the_session_is_reverified_as_before(self):
        # A card service that reads no edition: serial, card id and version.
        h, sid = self.running(edition=None)
        self.reconnects(h, None)
        self.assertEqual((h.m.state, h.m.session["insertion"]), ("running", "ins-2"))
        # A session that never learned its own cannot tell another edition
        # from its own: it is taken up, and takes that edition from then on.
        h, sid = self.running(edition=None)
        self.reconnects(h, OTHER_EDITION)
        self.assertEqual((h.m.state, h.m.session["insertion"], h.m.session.get("edition")), ("running", "ins-2", OTHER_EDITION))


class RecordedRunner(launchd.Runner):
    """The launcher's own runner over a temporary launch root, its session
    records real files; the units themselves are FakeRunner's."""

    def __init__(self, root):
        # Not Runner.__init__, which looks up the game's user of a console.
        self.root, self.uid, self.gid = root, os.getuid(), os.getgid()
        self.units = FakeRunner()
        self.commands = []    # each systemd-run command line start_unit() built

    def prepare_dir(self, sid):
        (self.root / sid / "work").mkdir(parents=True)
        return self.root / sid

    def start_unit(self, sid, session):
        with patch.object(launchd.subprocess, "run", return_value=launchd.subprocess.CompletedProcess([], 0)) as run:
            super().start_unit(sid, session)
        self.commands.append(run.call_args[0][0])
        self.units.start_unit(sid, session)

    def list_game_units(self):
        return [self.unit_name(sid) for sid in self.units.started]

    def unit_status(self, sid):
        return self.units.unit_status(sid)

    def stop_unit(self, sid):
        self.units.stop_unit(sid)

    def cleanup_status(self, sid):
        return self.units.cleanup_status(sid)

    def release_cleanup(self, sid, outcome):
        self.units.release_cleanup(sid, outcome)

    def thaw(self, sid):
        pass

    def remove_dir(self, sid):
        pass

    def forget_unit(self, sid):
        pass

    def record(self, sid):
        path = self.root / sid / "session.json"
        return json.loads(path.read_text()) if path.exists() else None


class TheEditionKeptForRecovery(unittest.TestCase):
    """A session's edition, once known, is in the record a launcher that
    adopts the session after a restart goes by, as is the insertion it was
    re-verified on: a game of edition A goes on, and saves, with A after the
    reader and the launcher restart, and ends when B is there, which gets
    nothing of it."""

    def setUp(self):
        import tempfile
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(__import__("shutil").rmtree, self.tmp, True)
        self.runner = RecordedRunner(self.tmp / "launch")
        self.runner.root.mkdir()

    def launched(self, edition=None):
        h = Harness(dict(game_card(), edition=edition) if edition else game_card())
        h.m.runner = self.runner
        sid = h.m.launch({"slot": "c1", "serial": "NPT-game", "version": "0.1.0"})["session"]
        h.pump(); h.advance(0.5)
        self.assertEqual(h.m.state, "running")
        return h, sid

    def launcher_restarts(self):
        h = Harness()
        h.m.runner = self.runner
        h.cards.connected = False
        return h, launchd.reconcile_sessions(self.runner, h.m, self.runner.root)

    def card_of_edition(self, edition):
        """A card the card service publishes under a new insertion, of that
        edition, with the same serial, game and version; its saves real files."""
        import test_cardd as card_side
        service = card_side.Harness(mounter=card_side.RealDirMounter(self.tmp / edition[:1]),
                                    validator=lambda mount: card_side.game_info())
        service.manager.device_added("vdc", "NPT-game", "/dev/vdc")
        service.pump()
        service.manager.cards["vdc"].edition = edition
        return service, service.manager.snapshot()["cards"][0]

    def reader_brings(self, h, card):
        h.cards.connected = False
        h.m.reader_disconnected()
        h.cards.apply({"type": "snapshot", "cards": [card]})
        h.m.reader_reconnected()

    def game_saves(self, h, sid, service):
        h.m.saver = service.manager.save
        replies = []
        h.m.save_request(sid, {"type": "save", "schema": 1, "data": {"level": 7}}, replies.append)
        if h.m.state == "running":
            service.pump()
        h.pump()
        saved = self.tmp / service.manager.cards["vdc"].edition[:1] / "c1" / "saves" / "mun.collect" / "save.json"
        return replies[0].get("ok"), json.loads(saved.read_text())["payload"] if saved.exists() else None

    def test_an_edition_read_after_the_launch_is_in_the_record(self):
        for edition, goes_on in ((EDITION, True), (OTHER_EDITION, False)):
            with self.subTest(goes_on=goes_on):
                self.setUp()
                h, sid = self.launched()
                self.assertIsNone(self.runner.record(sid).get("edition"))
                h.cards.apply({"type": "edition", "slot": "c1", "insertion": "ins-1", "edition": EDITION})
                h.m.card_changed()
                self.assertEqual(self.runner.record(sid)["edition"], EDITION)
                h, adopted = self.launcher_restarts()
                self.assertTrue(adopted)
                service, card = self.card_of_edition(edition)
                self.reader_brings(h, card)
                outcome = self.game_saves(h, sid, service)
                self.assertEqual((h.m.state, outcome), ("running", (True, {"level": 7})) if goes_on
                                 else ("stopping", (False, None)))

    def test_an_edition_named_by_a_snapshot_of_its_own_insertion_is_learned_and_kept(self):
        for edition, goes_on in ((EDITION, True), (OTHER_EDITION, False)):
            with self.subTest(goes_on=goes_on):
                self.setUp()
                h, sid = self.launched()
                self.reader_brings(h, dict(game_card(), edition=EDITION))     # the same insertion, now with its edition
                self.assertEqual((h.m.session.get("edition"), self.runner.record(sid)["edition"]), (EDITION, EDITION))
                service, card = self.card_of_edition(edition)
                self.reader_brings(h, card)
                outcome = self.game_saves(h, sid, service)
                self.assertEqual((h.m.state, outcome), ("running", (True, {"level": 7})) if goes_on
                                 else ("stopping", (False, None)))

    def test_the_insertion_re_verified_on_is_in_the_record(self):
        h, sid = self.launched(EDITION)
        service, card = self.card_of_edition(EDITION)
        self.reader_brings(h, card)
        record = self.runner.record(sid)
        self.assertEqual((record["insertion"], record["edition"]), (card["insertion"], EDITION))
        h, adopted = self.launcher_restarts()
        h.cards.apply({"type": "snapshot", "cards": [card]})
        h.m.reader_reconnected()
        self.assertEqual((adopted, h.m.state, self.game_saves(h, sid, service)), (True, "running", (True, {"level": 7})))

    def test_a_record_that_cannot_be_written_is_removed_and_written_again_once_it_can(self):
        h, sid = self.launched()
        real = launchd.os.replace

        def refused(source, target, *args, **kwargs):
            if Path(target).name == "session.json":
                raise OSError(28, "No space left on device")
            return real(source, target, *args, **kwargs)
        with patch.object(launchd.os, "replace", refused):
            h.cards.apply({"type": "edition", "slot": "c1", "insertion": "ins-1", "edition": EDITION})
            h.m.card_changed()
            self.assertEqual((h.m.session.get("edition"), self.runner.record(sid)), (EDITION, None),
                             "known to this launcher; no record a later one would take for it")
            self.assertEqual(sorted(p.name for p in (self.runner.root / sid).iterdir()), ["work"], "no half record left")
            h.advance(0.5)
            self.assertIsNone(self.runner.record(sid), "tried again, still refused")
            later, adopted = self.launcher_restarts()
            self.assertEqual((adopted, self.runner.units.stopped), (False, [sid]),
                             "a launcher that comes now ends the game as interrupted")
        # The same once the fault has gone, for a launcher that did not restart.
        h, sid = self.launched()
        with patch.object(launchd.os, "replace", refused):
            h.cards.apply({"type": "edition", "slot": "c1", "insertion": "ins-1", "edition": EDITION})
            h.m.card_changed()
        h.advance(0.5)
        self.assertEqual(self.runner.record(sid)["edition"], EDITION, "written at the next tick")
        h, adopted = self.launcher_restarts()
        self.assertEqual((adopted, h.m.session["edition"]), (True, EDITION))

    def learned_with_the_record_unwritable(self):
        """Edition A learned after the launch, its record neither written
        nor removed (the session's directory refusing both), then a launcher
        restart: the record it adopts from holds no edition."""
        h, sid = self.launched()
        real_replace, real_unlink = launchd.os.replace, Path.unlink

        def replacing(source, target, *args, **kwargs):
            if Path(target).name == "session.json":
                raise OSError(13, "Permission denied")
            return real_replace(source, target, *args, **kwargs)

        def unlinking(path, *args, **kwargs):
            if path.name == "session.json":
                raise OSError(13, "Permission denied")
            return real_unlink(path, *args, **kwargs)
        with patch.object(launchd.os, "replace", replacing), patch.object(Path, "unlink", unlinking):
            h.cards.apply({"type": "edition", "slot": "c1", "insertion": "ins-1", "edition": EDITION})
            h.m.card_changed()
        self.assertEqual((h.m.session["edition"], self.runner.record(sid)["edition"]), (EDITION, None))
        restored, adopted = self.launcher_restarts()
        self.assertTrue(adopted)
        return restored, sid

    def ends(self, h, sid):
        """The game is stopped and the session's result is what the player is told."""
        self.runner.units.finish(sid, signal=15)
        h.advance(0.5)
        return h.m.state, h.result()["reason"], h.result()["message"]

    def test_adopted_from_a_record_without_its_edition_no_other_insertion_is_taken_up(self):
        # Neither B nor A on a new insertion: the record does not say which
        # edition the session was, so nothing shows either is its own. The
        # game ends, and the card put in gets nothing of it.
        for edition in (OTHER_EDITION, EDITION):
            with self.subTest(edition=edition[:1]):
                self.setUp()
                h, sid = self.learned_with_the_record_unwritable()
                service, card = self.card_of_edition(edition)
                self.reader_brings(h, card)
                self.assertEqual((h.m.state, self.game_saves(h, sid, service)), ("stopping", (False, None)))
                self.assertEqual(self.ends(h, sid), ("idle", "edition_unverified",
                                                     "No se pudo comprobar que la tarjeta fuera la misma edición de la sesión"))
                self.assertFalse(list((self.tmp / edition[:1]).rglob("save.json*")), "the card put in is as it was")

    def test_adopted_from_a_record_without_its_edition_its_own_insertion_goes_on(self):
        h, sid = self.learned_with_the_record_unwritable()
        own, = (dict(card, edition=None) for card in [game_card()])
        h.cards.apply({"type": "snapshot", "cards": [own]})
        h.m.reader_reconnected()
        self.assertEqual((h.m.state, h.m.session["insertion"]), ("running", "ins-1"))
        # Once its own insertion names its edition, that is proof enough for
        # a new insertion of the same edition.
        h.cards.apply({"type": "edition", "slot": "c1", "insertion": "ins-1", "edition": EDITION})
        h.m.card_changed()
        service, card = self.card_of_edition(EDITION)
        self.reader_brings(h, card)
        self.assertEqual((h.m.state, self.game_saves(h, sid, service)), ("running", (True, {"level": 7})))

    def test_a_record_of_a_session_that_never_knew_its_edition_is_taken_up_as_before(self):
        # A record an earlier launcher wrote, with no edition at all: adopted,
        # and re-verified on a new insertion by serial, game and version.
        h, sid = self.launched()
        record = self.runner.record(sid)
        record.pop("edition", None)
        (self.runner.root / sid / "session.json").write_text(json.dumps(record))
        h, adopted = self.launcher_restarts()
        service, card = self.card_of_edition(OTHER_EDITION)
        self.reader_brings(h, card)
        self.assertEqual((adopted, h.m.state, h.m.session["insertion"]), (True, "running", card["insertion"]))


class LaunchTests(unittest.TestCase):
    def test_residual_work_blocks_another_launch_until_reclaimed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            h = Harness(game_card())
            result_path = root / "result.json"
            h.m.results = launchd.ResultStore(result_path)

            class DiskRunner(FakeRunner):
                def prepare_dir(self, sid):
                    path = root / sid
                    (path / "work").mkdir(parents=True)
                    return path

                remove_dir = launchd.Runner.remove_dir
                keep_session = launchd.Runner.keep_session

                def list_game_units(self):
                    return []

            h.runner = h.m.runner = DiskRunner()
            h.runner.root = root
            request = {"slot": "c1", "serial": "NPT-game", "version": "0.1.0"}
            sid = h.m.launch(request)["session"]
            h.pump()
            h.advance(0.5)
            work = root / sid / "work" / "scratch"
            work.write_bytes(b"temporary")
            unlink = os.unlink

            def fail_cleanup(name, *args, **kwargs):
                if os.path.basename(name) == "scratch":
                    raise PermissionError("simulated failure to unlink")
                return unlink(name, *args, **kwargs)

            h.runner.finish(sid)
            with patch.object(os, "unlink", fail_cleanup):
                h.advance(0.5)
                self.assertEqual(h.m.state, "idle")
                self.assertTrue(work.exists())
                self.assertEqual((h.result().get("platform") or {}).get("code"), "cleanup_pending")
                retry = h.m.launch(request)
                self.assertFalse(retry["accepted"])
                self.assertEqual(retry["error"]["code"], "cleanup_pending")
                self.assertEqual(len(h.stage_requests), 1)
                # A fresh manager sees only the files that survived the failure.
                h = Harness(game_card())
                h.runner = h.m.runner = DiskRunner()
                h.runner.root = root
                h.m.results = launchd.ResultStore(result_path)
                launchd.reconcile_sessions(h.runner, h.m, root)
                self.assertEqual(h.result()["reason"], "exited")
                self.assertFalse(h.m.launch(request)["accepted"])

            self.assertTrue(h.m.launch(request)["accepted"])
            self.assertFalse((root / sid).exists())
            self.assertEqual(len(h.stage_requests), 1)

    def test_disappearing_child_does_not_count_as_a_reclaimed_session(self):
        with tempfile.TemporaryDirectory() as tmp:
            session = Path(tmp) / "stopped"
            session.mkdir()
            with patch.object(shutil, "rmtree", side_effect=FileNotFoundError):
                with self.assertRaises(FileNotFoundError):
                    launchd.remove_session_tree(session)
            session.rmdir()
            launchd.remove_session_tree(session)

    def test_deep_work_tree_does_not_interrupt_return_to_the_menu(self):
        h = Harness(game_card())
        sid = h.m.launch({"slot": "c1", "serial": "NPT-game", "version": "0.1.0"})["session"]
        h.pump()
        h.advance(0.5)
        h.runner.finish(sid)
        with patch.object(h.runner, "remove_dir", side_effect=RecursionError):
            h.advance(0.5)
        self.assertEqual(h.m.state, "idle")
        self.assertEqual(h.shell.log[-1], "start")
        self.assertEqual(h.result()["platform"]["code"], "cleanup_pending")

    def test_happy_path_launch_run_exit_restores_shell(self):
        h = Harness(game_card())
        reply = h.m.launch({"slot": "c1", "serial": "NPT-game", "version": "0.1.0"})
        self.assertTrue(reply["accepted"]); sid = reply["session"]
        self.assertEqual(h.m.state, "preparing")
        h.pump()   # staged
        self.assertEqual(h.m.state, "starting")
        self.assertEqual(h.shell.log, ["stop"]); self.assertEqual(h.runner.started, [sid])
        h.advance(0.5); self.assertEqual(h.m.state, "running")
        h.runner.finish(sid, code=0); h.advance(0.5)
        self.assertEqual(h.m.state, "idle")
        self.assertEqual(h.shell.log, ["stop", "start"])
        self.assertNotIn(sid, h.runner.dirs, "session dir removed")
        self.assertEqual(h.result()["reason"], "exited")
        self.assertFalse(h.result()["acknowledged"])

    def test_the_console_runs_at_its_fastest_only_while_the_game_does(self):
        h = Harness(game_card())
        h.m.performance = FakePerformance(h.shell.log)
        sid = h.m.launch({"slot": "c1", "serial": "NPT-game", "version": "0.1.0"})["session"]; h.pump()
        self.assertEqual(h.shell.log, ["stop", "performance on"], "on after the shell stops, before the game's unit")
        self.assertEqual(h.runner.started, [sid])
        h.advance(0.5); h.runner.finish(sid, code=0); h.advance(0.5)
        self.assertEqual(h.shell.log, ["stop", "performance on", "performance off", "start"])

    def test_recovery_without_a_surviving_game_releases_a_stranded_hold(self):
        with tempfile.TemporaryDirectory() as directory:
            h = Harness()
            h.m.performance = FakePerformance(h.shell.log)
            runner = RecordedRunner(Path(directory))
            self.assertFalse(launchd.reconcile_sessions(runner, h.m, runner.root))
            self.assertEqual(h.shell.log, ["performance off"])

    def test_a_survivor_keeps_its_governors_until_it_exits(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            h = Harness(game_card())
            h.m.performance = FakePerformance(h.shell.log)
            h.m.runner = runner = RecordedRunner(root)
            (root / "s1").mkdir()
            (root / "s1/session.json").write_text(json.dumps(game_card()))
            runner.units.start_unit("s1", {})
            self.assertTrue(launchd.reconcile_sessions(runner, h.m, root))
            self.assertEqual(h.shell.log, [])
            runner.units.finish("s1", code=0)
            h.advance(0.5)
            self.assertEqual(h.shell.log, ["performance off", "start"])

    def test_performance_command_failure_never_blocks_return_to_home(self):
        for failure in (OSError("missing"), launchd.subprocess.TimeoutExpired("systemctl", 4)):
            h = Harness(game_card())
            h.m.performance = launchd.PerformanceHold()
            with patch.object(launchd.subprocess, "run", side_effect=failure) as call:
                sid = h.m.launch({"slot": "c1", "serial": "NPT-game", "version": "0.1.0"})["session"]
                h.pump()
                self.assertEqual(h.runner.started, [sid])
                h.advance(0.5)
                h.runner.finish(sid, code=0)
                h.advance(0.5)
                self.assertEqual(h.shell.log, ["stop", "start"])
                self.assertGreater(call.call_args.kwargs["timeout"], 0)

    def test_a_game_that_fails_to_start_leaves_the_performance_off(self):
        h = Harness(game_card()); h.runner.fail_start = True
        h.m.performance = FakePerformance(h.shell.log)
        h.m.launch({"slot": "c1", "serial": "NPT-game", "version": "0.1.0"}); h.pump()
        self.assertEqual(h.result()["reason"], "start_failed")
        self.assertEqual(h.shell.log, ["stop", "performance on", "performance off", "start"])

    def test_rejections(self):
        h = Harness(game_card())
        self.assertEqual(h.m.launch({"slot": "c9", "serial": "NPT-game", "version": "0.1.0"})["error"]["code"], "card_mismatch")
        self.assertEqual(h.m.launch({"slot": "c1", "serial": "NPT-game", "version": "9.9"})["error"]["code"], "card_mismatch")
        h2 = Harness(game_card(kind="test", entry=None))
        self.assertEqual(h2.m.launch({"slot": "c1", "serial": "NPT-game", "version": "0.1.0"})["error"]["code"], "not_runnable")
        h3 = Harness(None); h3.cards.connected = False
        self.assertEqual(h3.m.launch({"slot": "c1", "serial": "NPT-game", "version": "0.1.0"})["error"]["code"], "reader_unavailable")

    def test_an_option_of_the_games_menu_reaches_the_game_and_no_other(self):
        # docs/game-cards.md, The game's menu; docs/runtime.md: MUN_MENU_ENTRY, absent for Play.
        card = game_card()
        card["info"]["menu"] = [{"id": "gallery", "label": "Gallery", "icon": "gallery"}]
        h = Harness(card)
        for refused in ("secret", 5, ["gallery"]):
            reply = h.m.launch({"slot": "c1", "serial": "NPT-game", "version": "0.1.0", "entry": refused})
            self.assertEqual(reply["error"]["code"], "entry_unknown", refused)
        self.assertEqual(h.m.state, "idle"); self.assertEqual(h.runner.dirs, set(), "nothing prepared")
        sid = h.m.launch({"slot": "c1", "serial": "NPT-game", "version": "0.1.0", "entry": "gallery"})["session"]
        session = h.m.session
        self.assertEqual(session["entry"], "gallery")
        env = runtime_profiles.unit_environment("linux-arm64-gl-v0", sid, session, Path("/x") / sid)
        self.assertEqual(env["MUN_MENU_ENTRY"], "gallery")
        play = runtime_profiles.unit_environment("linux-arm64-gl-v0", sid, dict(session, entry=""), Path("/x") / sid)
        self.assertNotIn("MUN_MENU_ENTRY", play)
        self.assertEqual(Harness(game_card()).m.launch({"slot": "c1", "serial": "NPT-game", "version": "0.1.0",
                                                        "entry": "gallery"})["error"]["code"], "entry_unknown",
                         "a card without a menu offers no option")

    def test_the_consoles_language_reaches_the_game_and_an_unknown_one_is_not_told(self):
        # The shell sends its language with the launch (docs/runtime.md, Environment); the values the game reads
        # are the contract's: the language, and the POSIX locale name of the console's two languages.
        for language, posix in (("es", "es_ES.UTF-8"), ("en", "en_US.UTF-8")):
            h = Harness(game_card())
            sid = h.m.launch({"slot": "c1", "serial": "NPT-game", "version": "0.1.0", "language": language})["session"]
            self.assertEqual(h.m.session["language"], language)
            env = runtime_profiles.unit_environment("linux-arm64-gl-v0", sid, h.m.session, Path("/x") / sid)
            self.assertEqual((env["MUN_LANGUAGE"], env["LANG"], env["LANGUAGE"]), (language, posix, language))
            earlier = runtime_profiles.unit_environment("linux-arm64-v0", sid, dict(h.m.session, naming="earlier"), Path("/x"))
            self.assertEqual(earlier["NEPTUNE_LANGUAGE"], language, "both names, as every MUN_ variable")
        for unknown in (None, "fr", "es_ES", "ES", 5, ["es"], {"es": 1}):
            h = Harness(game_card())
            request = {"slot": "c1", "serial": "NPT-game", "version": "0.1.0"}
            if unknown is not None:
                request["language"] = unknown
            reply = h.m.launch(request)
            self.assertTrue(reply["accepted"], "a hint the console cannot use does not refuse the game: %r" % (unknown,))
            self.assertIsNone(h.m.session["language"])
            env = runtime_profiles.unit_environment("linux-arm64-gl-v0", reply["session"], h.m.session, Path("/x"))
            self.assertFalse({"MUN_LANGUAGE", "LANG", "LANGUAGE"} & set(env), unknown)
        # A record written before the language existed, or altered on disk, tells nothing either.
        self.assertNotIn("LANG", runtime_profiles.unit_environment("linux-arm64-gl-v0", "s1", {"language": "xx"}, Path("/x")))

    def test_duplicate_requests_are_busy(self):
        h = Harness(game_card())
        first = h.m.launch({"slot": "c1", "serial": "NPT-game", "version": "0.1.0"})
        second = h.m.launch({"slot": "c1", "serial": "NPT-game", "version": "0.1.0"})
        self.assertTrue(first["accepted"]); self.assertEqual(second["error"]["code"], "busy")
        self.assertEqual(len(h.stage_requests), 1)

    def test_card_removed_during_preparation_cancels_without_touching_shell(self):
        h = Harness(game_card()); h.auto_stage = False
        h.m.launch({"slot": "c1", "serial": "NPT-game", "version": "0.1.0"})
        h.cards.apply({"type": "removed", "slot": "c1"}); h.m.card_removed("c1")
        self.assertEqual(h.m.state, "idle"); self.assertEqual(h.result()["reason"], "card_removed")
        self.assertEqual(h.shell.log, ["start"], "shell was never stopped; start is harmless")
        self.assertEqual(h.runner.started, [])

    def test_stage_failure_reports_and_keeps_shell(self):
        h = Harness(game_card(), stage_ok=False, stage_error={"code": "entry_too_large", "message": "demasiado grande"})
        h.m.launch({"slot": "c1", "serial": "NPT-game", "version": "0.1.0"}); h.pump()
        self.assertEqual(h.m.state, "idle"); self.assertEqual(h.result()["reason"], "entry_too_large")
        self.assertEqual(h.runner.started, [])

    def test_start_failure_restores_shell(self):
        h = Harness(game_card()); h.runner.fail_start = True
        h.m.launch({"slot": "c1", "serial": "NPT-game", "version": "0.1.0"}); h.pump()
        self.assertEqual(h.m.state, "idle"); self.assertEqual(h.result()["reason"], "start_failed")
        self.assertEqual(h.shell.log, ["stop", "start"])

    def test_card_removed_while_running_stops_unit_then_restores(self):
        h = Harness(game_card())
        sid = h.m.launch({"slot": "c1", "serial": "NPT-game", "version": "0.1.0"})["session"]; h.pump(); h.advance(0.5)
        self.assertEqual(h.m.state, "running")
        h.cards.apply({"type": "removed", "slot": "c1"}); h.m.card_removed("c1")
        self.assertEqual(h.m.state, "stopping"); self.assertEqual(h.runner.stopped, [sid])
        h.advance(0.5)
        self.assertEqual(h.m.state, "idle"); self.assertEqual(h.result()["reason"], "card_removed")
        self.assertEqual(h.shell.log[-1], "start")

    def test_reader_lost_grace_then_stop(self):
        h = Harness(game_card())
        h.m.launch({"slot": "c1", "serial": "NPT-game", "version": "0.1.0"}); h.pump(); h.advance(0.5)
        h.cards.connected = False; h.m.reader_disconnected()
        h.advance(2.0); self.assertEqual(h.m.state, "running", "within grace the game keeps running")
        h.advance(4.0); self.assertEqual(h.m.state, "stopping")
        h.advance(0.5); self.assertEqual(h.result()["reason"], "reader_lost")

    def test_reader_reconnect_without_card_ends_session(self):
        h = Harness(game_card())
        h.m.launch({"slot": "c1", "serial": "NPT-game", "version": "0.1.0"}); h.pump(); h.advance(0.5)
        h.cards.connected = False; h.m.reader_disconnected()
        h.cards.apply({"type": "snapshot", "cards": []}); h.m.reader_reconnected()
        self.assertEqual(h.m.state, "stopping"); h.advance(0.5)
        self.assertEqual(h.result()["reason"], "card_removed")

    def test_crash_and_failure_results(self):
        h = Harness(game_card())
        sid = h.m.launch({"slot": "c1", "serial": "NPT-game", "version": "0.1.0"})["session"]; h.pump(); h.advance(0.5)
        h.runner.finish(sid, code=None, signal=9, result="signal"); h.advance(0.5)
        self.assertEqual(h.result()["reason"], "crashed"); self.assertEqual(h.result()["signal"], 9)
        self.assertEqual(h.runner.forgotten, [sid])  # failed unit reset only after its result was read
        sid = h.m.launch({"slot": "c1", "serial": "NPT-game", "version": "0.1.0"})["session"]; h.pump(); h.advance(0.5)
        h.runner.finish(sid, code=3, result="exit-code"); h.advance(0.5)
        self.assertEqual(h.result()["reason"], "failed"); self.assertEqual(h.result()["code"], 3)

    def test_prepare_timeout(self):
        h = Harness(game_card()); h.auto_stage = False
        h.m.launch({"slot": "c1", "serial": "NPT-game", "version": "0.1.0"})
        h.advance(25.0)
        self.assertEqual(h.m.state, "idle"); self.assertEqual(h.result()["reason"], "prepare_failed")

    # --- R2: continuity is proven by the insertion token, never by the slot ----
    def running_session(self):
        h = Harness(game_card())
        sid = h.m.launch({"slot": "c1", "serial": "NPT-game", "version": "0.1.0"})["session"]; h.pump(); h.advance(0.5)
        self.assertEqual(h.m.state, "running"); self.assertEqual(h.m.session["insertion"], "ins-1")
        self.assertEqual(h.stage_requests[0]["insertion"], "ins-1", "cardd is asked to stage this very insertion")
        return h, sid

    def test_reconnect_with_another_card_in_the_reused_slot_ends_session(self):
        h, sid = self.running_session()
        h.cards.connected = False; h.m.reader_disconnected()
        h.cards.apply({"type": "snapshot", "cards": [game_card(insertion="ins-9", serial="NPT-other", version="9.9.9")]})
        h.m.reader_reconnected()
        self.assertEqual(h.m.state, "stopping"); self.assertEqual(h.runner.stopped, [sid])
        h.advance(0.5); self.assertEqual(h.result()["reason"], "card_removed")

    def test_reconnect_same_serial_but_other_content_ends_session(self):
        h, sid = self.running_session()
        h.cards.connected = False; h.m.reader_disconnected()
        for other in (game_card(insertion="ins-9", version="0.2.0"), game_card(insertion="ins-9", card_id="mun.other"),
                      game_card(insertion="ins-9", state="invalid")):
            h.cards.apply({"type": "snapshot", "cards": [other]})
            self.assertEqual(h.m._continuity(h.cards.active()), "other")
        h.m.reader_reconnected(); self.assertEqual(h.m.state, "stopping")

    def test_reconnect_after_reader_restart_reverifies_same_card(self):
        h, sid = self.running_session()
        h.cards.connected = False; h.m.reader_disconnected()
        # cardd restarted: same card rescanned as c1 with a fresh insertion token
        h.cards.apply({"type": "snapshot", "cards": [game_card(slot="c1", insertion="ins-2")]}); h.m.reader_reconnected()
        self.assertEqual(h.m.state, "running"); self.assertEqual(h.runner.stopped, [])
        self.assertEqual(h.m.session["insertion"], "ins-2", "session follows the re-verified insertion")
        h.cards.apply({"type": "removed", "slot": "c1", "insertion": "ins-2"}); h.m.card_removed("c1", "ins-2")
        self.assertEqual(h.m.state, "stopping", "the re-verified insertion is the one whose removal ends the session")

    def test_reconnect_while_reader_still_reading_waits_then_reverifies(self):
        h, sid = self.running_session()
        h.cards.connected = False; h.m.reader_disconnected(); h.advance(1.0)
        h.cards.apply({"type": "snapshot", "cards": [game_card(insertion="ins-2", state="reading")]}); h.m.reader_reconnected()
        self.assertEqual(h.m.state, "running", "a rescanned card is 'reading' first: no verdict yet")
        self.assertIsNotNone(h.m.reader_lost_at, "the wait stays bounded")
        h.advance(1.0)
        h.cards.apply({"type": "card", "card": game_card(insertion="ins-2")}); h.m.card_changed()
        self.assertIsNone(h.m.reader_lost_at); self.assertEqual(h.m.session["insertion"], "ins-2")
        h.advance(60.0); self.assertEqual(h.m.state, "running")

    def test_reconnect_with_card_that_never_validates_ends_at_the_deadline(self):
        h, sid = self.running_session()
        h.cards.connected = False; h.m.reader_disconnected(); h.advance(1.0)
        h.cards.apply({"type": "snapshot", "cards": [game_card(insertion="ins-2", state="reading")]}); h.m.reader_reconnected()
        h.advance(3.0); self.assertEqual(h.m.state, "running")
        h.advance(2.0); self.assertEqual(h.m.state, "stopping")
        h.advance(0.5); self.assertEqual(h.result()["reason"], "card_removed")

    def test_reconnect_with_reading_card_of_another_serial_ends_at_once(self):
        h, sid = self.running_session()
        h.cards.connected = False; h.m.reader_disconnected()
        h.cards.apply({"type": "snapshot", "cards": [game_card(insertion="ins-9", serial="NPT-demo", state="reading")]})
        h.m.reader_reconnected()
        self.assertEqual(h.m.state, "stopping")

    def test_removed_event_for_another_insertion_in_same_slot_is_ignored(self):
        h, sid = self.running_session()
        h.m.card_removed("c1", "ins-stale")
        self.assertEqual(h.m.state, "running")
        h.m.card_removed("c1", "ins-1")
        self.assertEqual(h.m.state, "stopping")

    # --- the identity of a pending copy is frozen until it starts ---------------
    def preparing_session(self, insertion="ins-1"):
        h = Harness(game_card(insertion=insertion)); h.auto_stage = False
        sid = h.m.launch({"slot": "c1", "serial": "NPT-game", "version": "0.1.0"})["session"]
        self.assertEqual(h.m.state, "preparing")
        self.assertEqual(h.stage_requests[0]["insertion"], insertion)
        return h, sid, dict(h.stage_requests[0])

    def old_success(self, h, sid, request):
        """The staging reply for `request`, arriving after the reader moved on."""
        h.m._staged(sid, {"ok": True, "session": sid, "path": request["dest"] + "/game",
                          "size": 707504, "sha256": "ab" * 32})

    def test_reconnect_with_a_valid_rescanned_card_cancels_the_preparation(self):
        h, sid, request = self.preparing_session()
        h.cards.connected = False; h.m.reader_disconnected()
        h.cards.apply({"type": "snapshot", "cards": [game_card(insertion="ins-2")]})
        h.m.reader_reconnected()      # same serial/id/version, new insertion
        self.assertIsNone(h.m.session, "the session is gone, not re-pointed at ins-2")
        self.assertEqual(h.m.state, "idle"); self.assertEqual(h.result()["reason"], "prepare_failed")
        self.old_success(h, sid, request)
        self.assertEqual(h.runner.started, [], "a late success must not start the old copy")
        self.assertEqual(h.m.state, "idle"); self.assertEqual(h.result()["reason"], "prepare_failed")
        self.assertEqual(h.shell.log, ["start"], "the shell was never stopped while preparing")

    def test_reconnect_reading_then_valid_cancels_before_the_old_reply(self):
        h, sid, request = self.preparing_session()
        h.cards.connected = False; h.m.reader_disconnected()
        h.cards.apply({"type": "snapshot", "cards": [game_card(insertion="ins-2", state="reading")]})
        h.m.reader_reconnected()      # a rescanned card: not the insertion the copy was authorised against
        self.assertIsNone(h.m.session); self.assertEqual(h.result()["reason"], "prepare_failed")
        h.cards.apply({"type": "card", "card": game_card(insertion="ins-2")}); h.m.card_changed()
        self.old_success(h, sid, request)
        self.assertEqual(h.runner.started, []); self.assertEqual(h.m.state, "idle")
        self.assertEqual(h.shell.log, ["start"])

    def test_reconnect_with_the_same_insertion_keeps_preparing(self):
        # The launcher's own socket may drop while the card service stays up: the
        # copy is still authorised, so the session must survive and then start.
        h, sid, request = self.preparing_session()
        h.cards.connected = False; h.m.reader_disconnected()
        h.cards.apply({"type": "snapshot", "cards": [game_card(insertion="ins-1")]}); h.m.reader_reconnected()
        self.assertEqual(h.m.state, "preparing"); self.assertIsNone(h.m.reader_lost_at)
        self.old_success(h, sid, request)
        self.assertEqual(h.m.state, "starting"); self.assertEqual(h.runner.started, [sid])

    def test_staged_reply_is_refused_if_the_session_identity_moved(self):
        h, sid, request = self.preparing_session()
        h.m.session["insertion"] = "ins-2"    # no path does this; the guard is a backstop
        self.old_success(h, sid, request)
        self.assertEqual(h.runner.started, []); self.assertEqual(h.result()["reason"], "prepare_failed")

    def test_staged_copy_starts_only_for_the_staged_insertion(self):
        h = Harness(game_card()); h.auto_stage = False
        sid = h.m.launch({"slot": "c1", "serial": "NPT-game", "version": "0.1.0"})["session"]
        request = h.stage_requests[0]
        # Between copy and start the reader re-registered a card in c1: same
        # serial/version, different insertion. Not proven continuity: no start.
        h.cards.apply({"type": "card", "card": game_card(insertion="ins-2")})
        h.stager_reply = None
        h.m._staged(sid, {"ok": True, "path": request["dest"] + "/game", "size": 1, "sha256": "ab" * 32})
        self.assertEqual(h.m.state, "idle"); self.assertEqual(h.runner.started, [])
        self.assertEqual(h.result()["reason"], "card_removed"); self.assertEqual(h.shell.log, ["start"])

    def test_adopted_session_without_reader_ends_after_grace(self):
        # R1: after a launcher restart the reader may never come back; the adopted
        # game gets the same 5 s grace as a supervised one, then stops.
        h = Harness(None); h.cards.connected = False
        h.runner.status["sabc"] = {"active": True, "finished": False, "result": None, "exit_code": None, "signal": None}
        h.m.adopt("sabc", {"slot": "c1", "serial": "NPT-game", "card_id": "mun.collect", "title": "MUN Collect", "version": "0.1.0"})
        self.assertIsNotNone(h.m.reader_lost_at, "grace armed at adoption while disconnected")
        h.advance(2.0); self.assertEqual(h.m.state, "running")
        h.advance(4.0); self.assertEqual(h.m.state, "stopping"); self.assertEqual(h.runner.stopped, ["sabc"])
        h.advance(0.5); self.assertEqual(h.result()["reason"], "reader_lost")

    def test_adopted_session_reader_back_within_grace_keeps_running(self):
        h = Harness(None); h.cards.connected = False
        h.runner.status["sabc"] = {"active": True, "finished": False, "result": None, "exit_code": None, "signal": None}
        h.m.adopt("sabc", {"slot": "c1", "serial": "NPT-game", "card_id": "mun.collect", "title": "MUN Collect", "version": "0.1.0"})
        h.advance(2.0)
        h.cards.apply({"type": "snapshot", "cards": [game_card()]}); h.m.reader_reconnected()
        self.assertIsNone(h.m.reader_lost_at)
        h.advance(60.0); self.assertEqual(h.m.state, "running"); self.assertEqual(h.runner.stopped, [])

    def test_adopt_survivor_and_acknowledge(self):
        h = Harness(game_card())
        h.m.adopt("sabc", {"slot": "c1", "serial": "NPT-game", "card_id": "mun.collect", "title": "MUN Collect", "version": "0.1.0"})
        self.assertEqual(h.m.state, "running")
        h.runner.status["sabc"] = {"active": True, "finished": False, "result": None, "exit_code": None, "signal": None}
        h.runner.finish("sabc", code=0); h.advance(0.5)
        self.assertEqual(h.m.state, "idle"); self.assertFalse(h.result()["acknowledged"])
        h.m.acknowledge(); self.assertTrue(h.result()["acknowledged"])
        self.assertEqual(h.m.snapshot()["state"], "idle")


class FeedReaderTests(unittest.TestCase):
    """Card events can arrive in fragments and reuse a slot from an earlier insertion."""

    def test_delayed_removal_keeps_the_new_insertion_visible(self):
        view = launchd.CardView()
        current = game_card(insertion="new")
        view.apply({"type": "snapshot", "cards": [current]})
        removed = view.apply({"type": "removed", "slot": "c1", "insertion": "old"})
        self.assertEqual(removed, "c1", "the session supervisor must still see the event")
        self.assertEqual(view.active(), current)
        view.apply({"type": "removed", "slot": "c1", "insertion": "new"})
        self.assertIsNone(view.active())

    def test_only_string_slots_can_remove_a_card(self):
        view = launchd.CardView()
        current = game_card()
        view.apply({"type": "snapshot", "cards": [current]})
        for slot in ([], {}, 1, None):
            self.assertIsNone(view.apply({"type": "removed", "slot": slot}))
            self.assertEqual(view.active(), current)
        view.apply({"type": "removed", "slot": "c1"})
        self.assertIsNone(view.active(), "older events can lack an insertion token")

    def test_fragmented_lines_are_reassembled_in_order(self):
        import json
        reader = launchd.LineReader()
        big = json.dumps({"type": "card", "card": {"slot": "c1", "cover": "x" * (1300 * 1024)}}) + "\n"
        stream = (json.dumps({"type": "snapshot", "cards": []}) + "\n" + big + "garbage\n"
                  + json.dumps({"type": "removed", "slot": "c1"}) + "\n").encode()
        messages = []
        for i in range(0, len(stream), 7777):
            messages += reader.feed(stream[i:i + 7777])
        self.assertEqual([m["type"] for m in messages], ["snapshot", "card", "removed"])
        self.assertEqual(len(messages[1]["card"]["cover"]), 1300 * 1024)
        self.assertEqual(bytes(reader.buffer), b"")

    def test_unfinished_line_over_budget_is_a_protocol_break(self):
        reader = launchd.LineReader(limit=1000)
        reader.feed(b"x" * 600)
        with self.assertRaises(launchd.FrameTooLarge):
            reader.feed(b"y" * 600)
        self.assertEqual(bytes(reader.buffer), b"", "buffer released; caller reconnects for a fresh snapshot")


class SaveGateTests(unittest.TestCase):
    """Saves are accepted only from the running session and bound to its insertion (docs/saves.md)."""

    def running(self):
        h = Harness(game_card())
        h.saves = []
        h.m.saver = lambda request, reply: h.saves.append((request, reply))
        h.opened, h.closed = [], []
        h.m.gate_open = h.opened.append
        h.m.gate_close = lambda: h.closed.append(True)
        sid = h.m.launch({"slot": "c1", "serial": "NPT-game", "version": "0.1.0"})["session"]; h.pump(); h.advance(0.5)
        self.assertEqual(h.m.state, "running"); self.assertEqual(h.opened, [sid], "socket opened before the game started")
        return h, sid

    def test_save_is_forwarded_bound_to_session_and_insertion(self):
        h, sid = self.running()
        replies = []
        h.m.save_request(sid, {"type": "save", "schema": 1, "data": {"x": 1}}, replies.append)
        request, reply = h.saves[-1]
        self.assertEqual((request["type"], request["session"], request["insertion"], request["serial"], request["game"], request["version"]),
                         ("save", sid, "ins-1", "NPT-game", "mun.collect", "0.1.0"))
        self.assertEqual(request["payload"], {"x": 1})
        self.assertEqual(replies, [], "no answer to the game before the card service has written")
        reply({"ok": True, "bytes": 120}); h.pump()
        self.assertEqual(replies, [{"type": "saved", "ok": True, "bytes": 120}])

    def test_save_refused_unless_running(self):
        h = Harness(game_card()); replies = []
        h.m.save_request("sx", {"type": "save", "schema": 1, "data": {}}, replies.append)
        self.assertEqual(replies[-1]["error"]["code"], "no_session")
        h, sid = self.running(); replies = []
        h.m.save_request("other", {"type": "save", "schema": 1, "data": {}}, replies.append)
        self.assertEqual(replies[-1]["error"]["code"], "no_session")
        h.cards.connected = False
        h.m.save_request(sid, {"type": "save", "schema": 1, "data": {}}, replies.append)
        self.assertEqual(replies[-1]["error"]["code"], "reader_unavailable")

    def test_bad_requests_and_one_at_a_time(self):
        h, sid = self.running(); replies = []
        h.m.save_request(sid, {"type": "save", "schema": 1, "data": "no"}, replies.append)
        self.assertEqual(replies[-1]["error"]["code"], "save_invalid")
        h.m.save_request(sid, {"type": "save", "schema": 0, "data": {}}, replies.append)
        self.assertEqual(replies[-1]["error"]["code"], "save_invalid")
        h.m.save_request(sid, {"type": "save", "schema": 1, "data": {"b": "x" * 70000}}, replies.append)
        self.assertEqual(replies[-1]["error"]["code"], "save_too_large")
        h.m.save_request(sid, {"type": "save", "schema": 1, "data": {"a": 1}}, replies.append)
        h.m.save_request(sid, {"type": "save", "schema": 1, "data": {"a": 2}}, replies.append)
        self.assertEqual(replies[-1]["error"]["code"], "save_busy")
        h.saves[-1][1]({"ok": False, "error": {"code": "no_space", "message": "lleno"}}); h.pump()
        self.assertEqual(replies[-1], {"type": "saved", "ok": False, "error": {"code": "no_space", "message": "lleno"}})
        h.m.save_request(sid, {"type": "save", "schema": 1, "data": {"a": 3}}, replies.append)
        self.assertEqual(len(h.saves), 2, "after the reply the next save is accepted")

    def test_a_save_that_cannot_be_forwarded_is_answered_and_the_next_one_goes_through(self):
        h, sid = self.running(); replies = []
        forward = h.m.saver

        def no_thread(request, reply):
            raise RuntimeError("can't start new thread")
        h.m.saver = no_thread
        h.m.save_request(sid, {"type": "save", "schema": 1, "data": {"a": 1}}, replies.append)
        self.assertEqual((replies[-1]["ok"], replies[-1]["error"]["code"]), (False, "save_failed"))
        h.m.saver = forward
        h.m.save_request(sid, {"type": "save", "schema": 1, "data": {"a": 2}}, replies.append)
        self.assertEqual([request["payload"] for request, _ in h.saves], [{"a": 2}], "the next save is forwarded")
        h.m.save_request(sid, {"type": "save", "schema": 1, "data": {"a": 3}}, replies.append)
        self.assertEqual(replies[-1]["error"]["code"], "save_busy", "still one save at a time")
        h.saves[-1][1]({"ok": True, "bytes": 10}); h.pump()
        self.assertEqual(replies[-1], {"type": "saved", "ok": True, "bytes": 10})

    def test_a_forward_without_a_thread_answers_with_the_failure_of_its_kind(self):
        for kind, code in (("save", "save_failed"), ("stage", "prepare_failed")):
            replies = []
            with patch.object(launchd.threading.Thread, "start", side_effect=RuntimeError("can't start new thread")):
                card_link.stage_via_cardd({"type": kind}, replies.append)
            self.assertEqual(len(replies), 1, kind)
            self.assertEqual((replies[0]["ok"], replies[0]["error"]["code"]), (False, code))

    def test_the_size_of_a_save_is_that_of_its_compact_utf8_text_as_the_card_stores_it(self):
        h, sid = self.running()
        replies = []
        cjk = {"text": "漢" * (11 * 1024)}                   # 33 KiB as UTF-8, 66 KiB with every character escaped
        h.m.save_request(sid, {"type": "save", "schema": 1, "data": cjk}, replies.append)
        self.assertEqual((replies, [request["payload"] for request, _ in h.saves]), ([], [cjk]), "accepted and forwarded")
        h.saves.pop()[1]({"ok": True, "bytes": 34000}); h.pump()
        self.assertTrue(replies.pop()["ok"])
        frame = len('{"t":""}')
        for size, code in ((launchd.SAVE_MAX_BYTES, None), (launchd.SAVE_MAX_BYTES + 1, "save_too_large"),
                           (65 * 1024, "save_too_large")):
            with self.subTest(size):
                h.m.save_request(sid, {"type": "save", "schema": 1, "data": {"t": "a" * (size - frame)}}, replies.append)
                if code is None:
                    self.assertEqual(replies, [])
                    h.saves.pop()[1]({"ok": True, "bytes": size}); h.pump()
                    self.assertTrue(replies.pop()["ok"])
                else:
                    self.assertEqual((replies.pop()["error"]["code"], h.saves), (code, []))

    def test_a_save_whose_text_cannot_be_utf8_is_refused_here_and_not_forwarded(self):
        h, sid = self.running()
        (request,) = launchd.LineReader(limit=launchd.SAVE_LINE_MAX).feed(
            b'{"type":"save","schema":1,"data":{"n":"\\ud800"}}\n')     # JSON can spell half a surrogate pair
        replies = []
        h.m.save_request(sid, request, replies.append)
        self.assertEqual((replies[0]["ok"], replies[0]["error"]["code"], h.saves), (False, "save_invalid", []))
        h.m.save_request(sid, {"type": "save", "schema": 1, "data": {"n": "\U0001f600 a whole pair"}}, replies.append)
        self.assertEqual(len(h.saves), 1, "a character outside the basic plane is ordinary text")

    def test_late_reply_after_the_session_ended_is_not_delivered(self):
        h, sid = self.running(); replies = []
        h.m.save_request(sid, {"type": "save", "schema": 1, "data": {"a": 1}}, replies.append)
        h.runner.finish(sid, code=0); h.advance(0.5)
        self.assertEqual(h.m.state, "saving", "the session waits for the answer its result needs")
        h.saves[-1][1]({"ok": True, "bytes": 5}); h.pump()
        self.assertEqual(replies, [], "nobody to confirm to; nothing is confirmed")
        self.assertEqual(h.m.state, "idle"); self.assertEqual(h.closed, [True], "socket closed with the session")

    def test_release_is_refused_while_the_card_has_a_session(self):
        h, sid = self.running()
        self.assertEqual(h.m.release_request("NPT-game")["error"]["code"], "in_use")
        self.assertIsNone(h.m.release_request("NPT-other"))
        h.runner.finish(sid, code=0); h.advance(0.5)
        self.assertIsNone(h.m.release_request("NPT-game"))

    def test_the_medium_that_holds_the_game_being_played_is_not_released(self):
        h, sid = self.running()
        h.m.cards.active()["library"] = {"key": "medium-1/game.mun", "location": "medium-1", "medium": "NPT-sd"}
        self.assertEqual(h.m.release_request("NPT-sd")["error"]["code"], "in_use")
        self.assertIsNone(h.m.release_request("NPT-another"))
        h.runner.finish(sid, code=0); h.advance(0.5)
        self.assertIsNone(h.m.release_request("NPT-sd"), "chosen and not played: the card service gives it back first")

    def test_adopted_session_reopens_its_save_socket(self):
        h = Harness(game_card()); opened = []
        h.m.gate_open = opened.append
        h.runner.status["sabc"] = {"active": True, "finished": False, "result": None, "exit_code": None, "signal": None}
        h.m.adopt("sabc", {"slot": "c1", "insertion": "ins-1", "serial": "NPT-game", "card_id": "mun.collect", "title": "MUN Collect", "version": "0.1.0"})
        self.assertEqual(opened, ["sabc"])


if __name__ == "__main__":
    unittest.main()


class SocketSaveResultTests(unittest.TestCase):
    """What a session's result says of the saves its game asked for over
    its socket (docs/saves.md): saved only when the card service confirmed
    the last one asked, however the game ended and whenever the answer
    came. Why the game ended is kept beside it."""

    SAVE = {"type": "save", "schema": 1, "data": {"a": 1}}

    def setUp(self):
        self.h, self.sid = SaveGateTests.running(self)
        self.told = []

    def ask(self):
        self.h.m.save_request(self.sid, dict(self.SAVE), self.told.append)

    def answer(self, ok=True, code="write_failed", index=-1):
        self.h.saves[index][1]({"ok": True, "bytes": 9} if ok else {"ok": False, "error": {"code": code}})
        self.h.pump()

    def end(self, **how):
        self.h.runner.finish(self.sid, **(how or {"code": 0}))
        self.h.advance(0.5)

    def notes(self):
        saves = self.h.result()["saves"]
        return [note["code"] for note in saves["notes"]], saves["ok"]

    def test_a_game_that_asked_for_none_is_said_to_have_asked_for_none(self):
        self.end()
        self.assertEqual((self.notes(), self.h.result()["reason"], self.h.m.state), ((["no_save_asked"], True), "exited", "idle"))

    def test_the_last_one_confirmed_is_saved_with_its_time(self):
        before = time.time()
        self.ask(); self.answer()
        self.end()
        self.assertEqual(self.notes(), (["saved"], True))
        self.assertGreaterEqual(self.h.result()["saves"]["notes"][0]["saved_at"], before)
        self.assertEqual([reply["ok"] for reply in self.told], [True])

    def test_the_last_one_refused_is_not_saved_and_the_earlier_one_is_said_as_earlier(self):
        self.ask(); self.answer()
        self.ask(); self.answer(ok=False)
        self.end()
        self.assertEqual(self.notes(), (["not_saved", "saved_earlier"], False))
        self.assertEqual(self.h.result()["saves"]["notes"][0]["error"], "write_failed")

    def test_one_sent_and_never_answered_is_unconfirmed_not_lost(self):
        # The card service may still write it: neither saved nor not saved.
        self.ask(); self.answer(ok=False, code="save_timeout")
        self.assertEqual(self.told[-1]["error"]["code"], "save_timeout")
        self.end()
        self.assertEqual(self.notes(), (["save_unconfirmed"], False))

    def test_one_never_answered_after_one_confirmed_names_the_earlier_one(self):
        self.ask(); self.answer()
        self.ask(); self.answer(ok=False, code="save_timeout")
        self.end()
        self.assertEqual(self.notes(), (["save_unconfirmed", "saved_earlier"], False))

    def test_one_confirmed_after_one_never_answered_is_saved(self):
        self.ask(); self.answer(ok=False, code="save_timeout")
        self.ask(); self.answer()
        self.end()
        self.assertEqual(self.notes(), (["saved"], True))

    def test_a_crash_with_one_out_that_is_never_answered_stays_unconfirmed(self):
        self.ask()
        self.end(signal=9)
        self.assertEqual((self.notes(), self.h.m.state), ((["save_unconfirmed"], False), "saving"))
        self.answer(ok=False, code="save_timeout")
        self.assertEqual((self.notes(), self.h.result()["reason"], self.h.m.state),
                         ((["save_unconfirmed"], False), "crashed", "idle"))

    def refuse(self):
        """One the console refuses without sending it on: over the bound."""
        self.h.m.save_request(self.sid, dict(self.SAVE, data={"later": "x" * (launchd.SAVE_MAX_BYTES + 1)}), self.told.append)
        self.assertEqual(self.told[-1]["error"]["code"], "save_too_large")

    def test_a_later_one_refused_is_not_saved_whenever_the_earlier_answer_comes(self):
        # The same two requests, the first one's confirmation before the
        # second or after it: the last one asked was refused either way.
        for early in (True, False):
            with self.subTest(early=early):
                self.setUp()
                self.ask()
                if early:
                    self.answer()
                self.refuse()
                if not early:
                    self.answer()
                self.end()
                self.assertEqual(self.notes(), (["not_saved", "saved_earlier"], False))
                self.assertEqual((self.h.result()["saves"]["asked"], len(self.h.saves)), (2, 1))
                self.assertEqual([reply["ok"] for reply in self.told], [True, False] if early else [False, True])

    def test_an_earlier_one_that_fails_late_leaves_the_refusal_of_the_last(self):
        self.ask(); self.refuse(); self.answer(ok=False, code="no_space")
        self.end()
        saves = self.h.result()["saves"]
        self.assertEqual((self.notes(), saves["notes"][0]["error"]), ((["not_saved"], False), "save_too_large"))

    def test_one_refused_after_one_never_answered_is_not_saved(self):
        self.ask(); self.answer(ok=False, code="save_timeout")
        self.refuse()
        self.end()
        self.assertEqual(self.notes(), (["not_saved"], False))

    def test_one_confirmed_after_one_refused_is_saved(self):
        self.refuse()
        self.ask(); self.answer()
        self.end()
        self.assertEqual((self.notes(), self.h.result()["saves"]["asked"]), ((["saved"], True), 2))

    def test_one_refused_with_one_out_at_the_end_still_waits_for_what_is_out(self):
        # The earlier write may yet be confirmed: said as earlier when it is.
        self.ask(); self.refuse()
        self.end(signal=9)
        self.assertEqual((self.notes(), self.h.m.state), ((["not_saved"], False), "saving"))
        self.answer()
        self.assertEqual((self.notes(), self.h.m.state), ((["not_saved", "saved_earlier"], False), "idle"))

    def test_one_that_could_not_be_sent_is_counted_once_and_not_waited_for(self):
        def broken(request, respond):
            raise RuntimeError("cannot start worker")
        forward, self.h.m.saver = self.h.m.saver, broken
        self.ask()
        self.assertEqual(self.told[-1]["error"]["code"], "save_failed")
        self.h.m.saver = forward
        self.end()
        saves = self.h.result()["saves"]
        self.assertEqual((self.h.m.state, self.notes(), saves["asked"], saves["notes"][0]["error"]),
                         ("idle", (["not_saved"], False), 1, "save_failed"))

    def test_after_one_that_could_not_be_sent_the_next_is_sent_and_saved(self):
        def broken(request, respond):
            raise RuntimeError("cannot start worker")
        forward, self.h.m.saver = self.h.m.saver, broken
        self.ask()
        self.h.m.saver = forward
        self.ask(); self.answer()
        self.end()
        self.assertEqual((self.h.m.state, self.notes(), self.h.result()["saves"]["asked"]), ("idle", (["saved"], True), 2))

    def test_an_answer_is_never_taken_for_another_sessions_request(self):
        # Session one ends with a write out and its wait given up; session
        # two refuses one of its own. The late confirmation is session
        # one's alone.
        self.ask()
        self.end()
        self.h.advance(card_link.SAVE_TIMEOUT + 6)
        first = self.sid
        self.sid = self.h.m.launch({"slot": "c1", "serial": "NPT-game", "version": "0.1.0"})["session"]
        self.h.pump(); self.h.advance(0.5)
        self.refuse()
        self.h.saves[0][1]({"ok": True, "bytes": 9}); self.h.pump()
        self.end()
        self.assertNotEqual(first, self.sid)
        self.assertEqual((self.notes(), self.h.result()["session"]), ((["not_saved"], False), self.sid))

    def test_one_too_large_to_send_is_not_saved_either(self):
        self.h.m.save_request(self.sid, {"type": "save", "schema": 1, "data": {"a": "x" * (launchd.SAVE_MAX_BYTES + 1)}},
                              self.told.append)
        self.assertEqual(self.told[-1]["error"]["code"], "save_too_large")
        self.end()
        self.assertEqual(self.notes(), (["not_saved"], False))

    def test_a_request_refused_while_another_is_out_changes_nothing(self):
        self.ask(); self.ask()
        self.assertEqual(self.told[-1]["error"]["code"], "save_busy")
        self.answer(index=0)
        self.end()
        self.assertEqual(self.notes(), (["saved"], True))

    def test_a_game_that_exits_with_one_out_is_unconfirmed_until_the_answer(self):
        self.ask()
        self.end()
        self.assertEqual((self.notes(), self.h.m.state), ((["save_unconfirmed"], False), "saving"))
        self.assertEqual(self.h.shell.log[-1], "stop", "the player is not shown a result that may still change")
        self.answer()
        self.assertEqual((self.notes(), self.h.m.state, self.h.result()["reason"]), ((["saved"], True), "idle", "exited"))
        self.assertEqual(self.told, [], "the game is not there to be told")

    def test_a_crash_with_one_out_that_then_fails_is_not_saved_and_still_a_crash(self):
        self.ask(); self.answer()
        self.ask()
        self.end(code=None, signal=11, result="signal")
        self.assertEqual(self.notes(), (["save_unconfirmed", "saved_earlier"], False))
        self.answer(ok=False)
        result = self.h.result()
        self.assertEqual((self.notes(), result["reason"], result["signal"]), ((["not_saved", "saved_earlier"], False), "crashed", 11))

    def test_a_crash_with_one_out_that_is_then_written_is_saved(self):
        self.ask()
        self.end(code=None, signal=9, result="signal")
        self.answer()
        self.assertEqual((self.notes(), self.h.result()["reason"]), ((["saved"], True), "crashed"))

    def test_with_no_answer_by_the_deadline_it_stays_unconfirmed(self):
        self.ask()
        self.end()
        self.h.advance(card_link.SAVE_TIMEOUT + 4)
        self.assertEqual(self.h.m.state, "saving")
        self.h.advance(2)
        self.assertEqual((self.notes(), self.h.m.state), ((["save_unconfirmed"], False), "idle"))

    def test_an_answer_after_the_deadline_is_written_into_that_result(self):
        self.ask()
        self.end()
        self.h.advance(card_link.SAVE_TIMEOUT + 6)
        self.answer(ok=False)
        self.assertEqual(self.notes(), (["not_saved"], False))
        self.assertEqual(self.told, [])

    def test_nor_does_it_reach_the_next_session_or_its_result(self):
        self.ask()
        self.end()
        self.h.advance(card_link.SAVE_TIMEOUT + 6)
        late = self.h.saves[-1][1]
        again = self.h.m.launch({"slot": "c1", "serial": "NPT-game", "version": "0.1.0"})["session"]
        self.h.pump(); self.h.advance(0.5)
        heard = []
        self.h.m.save_request(again, dict(self.SAVE), heard.append)
        late({"ok": True, "bytes": 9}); self.h.pump()
        self.assertEqual(heard, [], "the earlier session's answer is not this game's")
        self.assertTrue(self.h.m.session["saving"])
        self.h.saves[-1][1]({"ok": False, "error": {"code": "write_failed"}}); self.h.pump()
        self.sid = again
        self.end()
        self.assertEqual((self.notes(), self.h.result()["session"]), ((["not_saved"], False), again))

    def test_after_a_launcher_restart_what_was_asked_before_is_not_known(self):
        record = json.loads(json.dumps(self.h.m.session))
        self.h.m.asked = None
        self.h.m.adopt(self.sid, record)
        self.end()
        self.assertEqual(self.notes(), (["unchecked"], False))

    def test_but_a_save_confirmed_after_it_is_saved(self):
        record = json.loads(json.dumps(self.h.m.session))
        self.h.m.adopt(self.sid, record)
        self.ask(); self.answer()
        self.end()
        self.assertEqual(self.notes(), (["saved"], True))

    def test_a_game_that_never_ran_has_no_saves_to_speak_of(self):
        h = Harness(game_card()); h.stage_ok = False
        h.m.launch({"slot": "c1", "serial": "NPT-game", "version": "0.1.0"}); h.pump(); h.advance(0.5)
        self.assertNotIn("saves", h.result())


class RuntimeProfileTests(unittest.TestCase):
    """The unit a game gets is decided by the manifest profile the validator accepted."""

    def test_framebuffer_profile_keeps_the_v0_unit(self):
        props = runtime_profiles.unit_properties("linux-arm64-v0", "s1", Path("/run/mun/launch/s1"))
        self.assertIn("DeviceAllow=/dev/fb0 rw", props); self.assertIn("DeviceAllow=char-input r", props)
        self.assertNotIn("DeviceAllow=char-drm rw", props); self.assertNotIn("SupplementaryGroups=audio", props)
        self.assertIn("MemoryMax=512M", props); self.assertIn("DevicePolicy=closed", props)
        env = runtime_profiles.unit_environment("linux-arm64-v0", "s1", {"card_id": "mun.collect", "version": "0.1.0"}, Path("/x/s1"))
        self.assertEqual(env["MUN_RUNTIME_PROFILE"], "linux-arm64-v0")
        self.assertNotIn("SDL_VIDEODRIVER", env)
        self.assertEqual(env["MUN_SAVE_SOCKET"], "/x/s1/save.sock")

    def test_games_built_before_the_mun_naming_get_the_same_environment_under_neptune_names(self):
        # MUN Collect on existing cards was built to read NEPTUNE_SAVE_FILE and
        # NEPTUNE_SAVE_SOCKET (docs/game-cards.md); a game built now reads MUN_*.
        session = {"card_id": "mun.collect", "version": "0.1.0", "content": {"device": "/dev/vdc", "root": "content"}}
        env = runtime_profiles.unit_environment("linux-arm64-gl-v0", "s1", session, Path("/x/s1"))
        mun = {k[len("MUN_"):]: v for k, v in env.items() if k.startswith("MUN_")}
        neptune = {k[len("NEPTUNE_"):]: v for k, v in env.items() if k.startswith("NEPTUNE_")}
        self.assertEqual(mun, neptune, "one source, two names, the same values")
        self.assertEqual(set(mun), {"CARD_ID", "CONTENT_VERSION", "SESSION", "RUNTIME_PROFILE", "CONTENT_DIR",
                                    "SAVE_FILE", "SAVE_SOCKET"})
        self.assertEqual(neptune["SAVE_FILE"], "/x/s1/work/save.json")
        self.assertEqual(neptune["CONTENT_DIR"], "/run/mun/card/content")

    def test_cards_with_mun_names_get_the_mun_variables_only(self):
        # NEPTUNE_* exists for games on earlier cards (docs/game-cards.md); a card with
        # mun.toml carries games built for MUN_* alone.
        session = {"card_id": "mun.collect", "version": "0.1.0", "naming": "mun",
                   "content": {"device": "/dev/vdc", "root": "content"}}
        env = runtime_profiles.unit_environment("linux-arm64-gl-v0", "s1", session, Path("/x/s1"))
        self.assertFalse([k for k in env if k.startswith("NEPTUNE_")])
        self.assertEqual(env["MUN_SAVE_FILE"], "/x/s1/work/save.json")
        self.assertEqual(env["MUN_CONTENT_DIR"], "/run/mun/card/content")
        earlier = runtime_profiles.unit_environment("linux-arm64-v0", "s1", dict(session, naming="earlier"), Path("/x/s1"))
        self.assertEqual(earlier["NEPTUNE_SAVE_FILE"], earlier["MUN_SAVE_FILE"])

    def test_a_naming_generation_the_launcher_does_not_know_is_refused_before_anything_is_staged(self):
        # The card service describes a card with "mun" or "earlier" (validate_card), or with nothing when it is
        # from before the generations. Anything else would make the launcher guess the format of the saves.
        directory_saves = {"saves_directory": ".Sample/save", "saves_units": ["*.sav"], "saves_checks": ["zlib-xml"],
                           "saves_max_bytes": 65536}
        for naming in ("bogus", "", "MUN", [], ["mun"], {}, {"mun": 1}, 1, True, None):
            for extra in ({}, directory_saves):
                with self.subTest(naming=naming, directory_saves=bool(extra)):
                    card = game_card()
                    card["info"].update(extra, naming=naming)
                    h = Harness(card)
                    reply = h.m.launch({"slot": "c1", "serial": "NPT-game", "version": "0.1.0"})
                    self.assertFalse(reply["accepted"])
                    self.assertEqual(reply["error"]["code"], "not_runnable")
                    self.assertTrue(reply["error"]["detail"].startswith("naming "), reply["error"])
                    self.assertEqual((h.stage_requests, h.runner.dirs, h.shell.log, h.m.session), ([], set(), [], None))
        # The same card, described as the card service does, is launched.
        card = game_card()
        card["info"].update(directory_saves, naming="mun")
        self.assertTrue(Harness(card).m.launch({"slot": "c1", "serial": "NPT-game", "version": "0.1.0"})["accepted"])

    def test_a_record_naming_no_generation_it_knows_is_read_as_earlier_without_failing(self):
        # A record is read to close the session it describes: it is never refused.
        for naming in ("bogus", "", [], ["mun"], {}, 1, None):
            with self.subTest(naming=naming):
                self.assertEqual(save_units.card_naming({"naming": naming}), "earlier")

    def test_the_card_naming_travels_in_the_session_and_its_record(self):
        for naming, expected in (("mun", "mun"), ("earlier", "earlier"), (None, "earlier")):
            with self.subTest(naming=naming):
                card = game_card()
                if naming is not None:
                    card["info"]["naming"] = naming
                h = Harness(card)
                self.assertTrue(h.m.launch({"slot": "c1", "serial": "NPT-game", "version": "0.1.0"})["accepted"])
                self.assertEqual(h.m.session["naming"], expected)
                record = json.loads(json.dumps(h.m.session))       # what session.json holds for adoption
                self.assertEqual(save_units.card_naming(record), expected)
        self.assertEqual(save_units.card_naming({}), "earlier", "a record from before the naming generations")

    def test_a_single_object_save_of_the_other_generation_is_reported_with_the_result(self):
        card = game_card(); card["info"]["naming"] = "mun"
        h = Harness(card); h.auto_stage = False
        sid = h.m.launch({"slot": "c1", "serial": "NPT-game", "version": "0.1.0"})["session"]
        h.m._staged(sid, {"ok": True, "path": "x", "size": 1, "sha256": "ab" * 32,
                          "save": {"present": True, "copied": False,
                                   "error": {"code": "save_other_generation", "detail": "save.json es neptune-save/1"}}})
        self.assertEqual(h.m.state, "starting", "the game still starts, without the save")
        h.advance(0.5); h.runner.finish(sid, code=0); h.advance(0.5)
        self.assertFalse(h.result()["saves"]["ok"])
        self.assertIn("no se usó", h.result()["saves"]["message"])

    def test_gl_profile_opens_drm_alsa_and_input_only_and_points_sdl_at_them(self):
        props = runtime_profiles.unit_properties("linux-arm64-gl-v0", "s2", Path("/run/mun/launch/s2"))
        allowed = [p for p in props if p.startswith("DeviceAllow=")]
        self.assertEqual(sorted(allowed), sorted(["DeviceAllow=char-drm rw", "DeviceAllow=char-alsa rw", "DeviceAllow=char-input r"]))
        for common in ("CapabilityBoundingSet=", "PrivateNetwork=yes", "ProtectSystem=strict", "NoNewPrivileges=yes",
                       "DevicePolicy=closed", "ReadWritePaths=/run/mun/launch/s2/work"):
            self.assertIn(common, props)
        self.assertIn("SupplementaryGroups=render", props); self.assertIn("SupplementaryGroups=audio", props)
        env = runtime_profiles.unit_environment("linux-arm64-gl-v0", "s2", {}, Path("/x/s2"))
        self.assertEqual((env["SDL_VIDEODRIVER"], env["SDL_AUDIODRIVER"], env["ALSOFT_DRIVERS"]), ("kmsdrm", "alsa", "alsa"))
        self.assertEqual(env["HOME"], "/x/s2/work")

    def test_input_devices_can_be_read_and_never_written_in_any_profile(self):
        # A descriptor open for writing on an event device injects events for
        # the whole console: a game wrote Ctrl+Alt+Del and the console rebooted.
        for profile in runtime_profiles.PROFILES:
            with self.subTest(profile):
                props = runtime_profiles.unit_properties(profile, "s1", Path("/run/mun/launch/s1"))
                self.assertIn("DevicePolicy=closed", props)
                inputs = [p for p in props if p.startswith("DeviceAllow=") and "input" in p]
                self.assertEqual(inputs, ["DeviceAllow=char-input r"])

    def test_a_profiles_groups_are_the_only_groups_a_game_gets(self):
        # systemd adds every group the unit's user is a member of to the ones
        # the unit names, so the game user must be a member of none.
        lines = [line.split() for line in (ROOT / "services" / "mun-launchd" / "deploy" / "sysusers.conf")
                 .read_text().splitlines() if line.strip() and not line.startswith("#")]
        self.assertEqual([line for line in lines if line[0] == "m"], [], "no membership for mun-game")
        created = {line[1] for line in lines if line[0] == "g"}
        for profile, spec in runtime_profiles.PROFILES.items():
            with self.subTest(profile):
                props = runtime_profiles.unit_properties(profile, "s1", Path("/run/mun/launch/s1"))
                groups = [p[len("SupplementaryGroups="):] for p in props if p.startswith("SupplementaryGroups=")]
                self.assertEqual(sorted(groups), sorted(spec["groups"]))
                self.assertLessEqual(set(groups), created, "a group a profile names must exist on the console")
        self.assertEqual(runtime_profiles.PROFILES["linux-arm64-v0"]["groups"], ("video", "input"))

    def test_shared_memory_and_ipc_are_the_sessions_own_and_bounded_in_both_profiles(self):
        def size(text):
            return int(text[:-1]) * {"M": 1 << 20, "G": 1 << 30}[text[-1]]
        for profile in runtime_profiles.PROFILES:
            with self.subTest(profile):
                props = runtime_profiles.unit_properties(profile, "s1", Path("/run/mun/launch/s1"))
                self.assertIn("PrivateIPC=yes", props, "System V IPC and POSIX message queues end with the session")
                (shm,) = [p for p in props if p.startswith("TemporaryFileSystem=/dev/shm")]
                path, _, options = shm[len("TemporaryFileSystem="):].partition(":")
                options = dict(option.partition("=")[::2] for option in options.split(","))
                self.assertEqual(path, "/dev/shm")
                self.assertEqual(options["mode"], "1777", "the game user must be able to shm_open")
                self.assertIn("nosuid", options); self.assertIn("nodev", options)
                self.assertNotIn("noexec", options, "as the system's own /dev/shm: engines map code from it")
                (memory,) = [p[len("MemoryMax="):] for p in props if p.startswith("MemoryMax=")]
                self.assertLess(size(options["size"]), size(memory), "fills up before the session's memory does")

    def test_engines_are_told_that_udev_will_not_announce_a_gamepad_in_every_profile(self):
        # udev speaks over netlink and the unit has a network namespace of its
        # own: engines watch /dev/input themselves only when they find the
        # file of systemd's container interface.
        for profile in runtime_profiles.PROFILES:
            with self.subTest(profile):
                props = runtime_profiles.unit_properties(profile, "s1", Path("/run/mun/launch/s1"))
                self.assertIn("PrivateNetwork=yes", props)
                (bound,) = [p for p in props if p.startswith("BindReadOnlyPaths=")]
                source, _, target = bound[len("BindReadOnlyPaths="):].partition(":")
                self.assertEqual(target, "/run/host/container-manager")
                self.assertEqual(Path(source).parent, Path(runtime_profiles.__file__).resolve().parent, "installed beside the module")
                # Its mount point is the unit's: in the console's own /run/host
                # the file would tell the system that it runs in a container.
                (host,) = [p for p in props if p.startswith("TemporaryFileSystem=/run/host:")]
                self.assertIn("ro", host.partition(":")[2].split(","))

    def test_unknown_profile_is_refused_before_a_unit_exists(self):
        with self.assertRaises(RuntimeError):
            runtime_profiles.unit_properties("windows-v9", "s3", Path("/x/s3"))
        with self.assertRaises(RuntimeError):
            runtime_profiles.unit_environment(None, "s3", {}, Path("/x/s3"))

    def test_launch_records_the_card_profile_in_the_session(self):
        card = game_card(); card["info"]["profile"] = "linux-arm64-gl-v0"
        h = Harness(card)
        reply = h.m.launch({"slot": "c1", "serial": "NPT-game", "version": "0.1.0"})
        self.assertTrue(reply["accepted"])
        self.assertEqual(h.m.session["profile"], "linux-arm64-gl-v0")
        self.assertEqual(h.stage_requests[0]["dest"], "/run/mun/launch/" + reply["session"], "staging is profile-independent")


class ContentAccessTests(unittest.TestCase):
    """A mount-access card gets its device mounted read-only at a fixed path inside the unit."""

    GRANT = {"device": "/dev/vdc", "root": "content"}

    def test_staged_content_grant_is_kept_mounted_and_announced(self):
        h = Harness(game_card()); h.auto_stage = False
        sid = h.m.launch({"slot": "c1", "serial": "NPT-game", "version": "0.1.0"})["session"]
        h.m._staged(sid, {"ok": True, "path": "x", "size": 1, "sha256": "ab" * 32, "content": dict(self.GRANT, extra="ignored")})
        self.assertEqual(h.m.state, "starting")
        self.assertEqual(h.m.session["content"], self.GRANT)
        props = runtime_profiles.unit_properties("linux-arm64-gl-v0", sid, Path("/run/mun/launch") / sid, h.m.session["content"])
        self.assertIn("MountImages=-/dev/vdc:/run/mun/card:root:ro,nosuid,nodev,noexec,errors=remount-ro", props)
        self.assertIn("DeviceAllow=/dev/vdc r", props)
        self.assertIn("DevicePolicy=closed", props)
        env = runtime_profiles.unit_environment("linux-arm64-gl-v0", sid, h.m.session, Path("/x"))
        self.assertEqual(env["MUN_CONTENT_DIR"], "/run/mun/card/content")
        self.assertEqual(env["NEPTUNE_CONTENT_DIR"], env["MUN_CONTENT_DIR"])

    def test_the_games_mount_of_the_card_never_takes_its_error_policy_from_the_card(self):
        # ext4 acts on a file system error as the card's own superblock says
        # unless the mount says otherwise, and a card can say "panic".
        for profile in runtime_profiles.PROFILES:
            with self.subTest(profile):
                props = runtime_profiles.unit_properties(profile, "s1", Path("/run/mun/launch/s1"), self.GRANT)
                (mount,) = [p for p in props if p.startswith("MountImages=")]
                options = mount.rsplit(":", 1)[1].split(",")
                self.assertEqual([o for o in options if o.startswith("errors=")], ["errors=remount-ro"])
                for kept in ("ro", "nosuid", "nodev", "noexec"):
                    self.assertIn(kept, options)

    def test_copy_access_has_no_mount_and_no_content_variable(self):
        h = Harness(game_card())
        reply = h.m.launch({"slot": "c1", "serial": "NPT-game", "version": "0.1.0"}); h.pump()
        self.assertIsNone(h.m.session["content"])
        props = runtime_profiles.unit_properties("linux-arm64-v0", reply["session"], Path("/x"), None)
        self.assertFalse(any(p.startswith("MountImages=") or (p.startswith("DeviceAllow=/dev/") and p.endswith(" r"))
                             for p in props), "no mount of the card and no access to its device")
        env = runtime_profiles.unit_environment("linux-arm64-v0", reply["session"], h.m.session, Path("/x"))
        self.assertNotIn("MUN_CONTENT_DIR", env); self.assertNotIn("NEPTUNE_CONTENT_DIR", env)

    def test_content_grants_that_are_not_a_plain_device_and_safe_root_cancel_the_launch(self):
        bad = ["/run/mun/cards/c1/content", 7, {"device": "/dev/vdc:/etc", "root": "content"},
               {"device": "/dev/../etc", "root": "content"}, {"device": "/dev/vdc", "root": "../saves"},
               {"device": "/dev/vdc", "root": "/content"}, {"device": "/dev/vdc", "root": "content:x"}, {"device": "/dev/vdc"}]
        for grant in bad:
            h = Harness(game_card()); h.auto_stage = False
            sid = h.m.launch({"slot": "c1", "serial": "NPT-game", "version": "0.1.0"})["session"]
            h.m._staged(sid, {"ok": True, "path": "x", "size": 1, "sha256": "ab" * 32, "content": grant})
            self.assertEqual(h.m.state, "idle", grant)
            self.assertEqual(h.result()["reason"], "prepare_failed", grant)
            self.assertEqual(h.runner.started, [], "no unit was started")
        self.assertEqual(launchd.content_grant({"device": "/dev/vdc", "root": "data/sample"}), {"device": "/dev/vdc", "root": "data/sample"})


class UnitStatusTests(unittest.TestCase):
    """systemctl show → session judgement; a queued unit is not a finished one."""

    def show(self, **props):
        base = {"ActiveState": "inactive", "SubState": "dead", "Result": "success", "ExecMainStatus": "0",
                "ExecMainCode": "0", "LoadState": "loaded", "ExecMainStartTimestampMonotonic": "0"}
        base.update(props)
        return "\n".join(f"{k}={v}" for k, v in base.items()) + "\n"

    def test_a_unit_whose_start_job_has_not_run_is_neither_active_nor_finished(self):
        status = launchd.parse_unit_status(self.show())
        self.assertFalse(status["active"]); self.assertFalse(status["finished"])

    def test_running_exited_crashed_and_setup_failure_are_judged_as_before(self):
        running = launchd.parse_unit_status(self.show(ActiveState="active", SubState="running", ExecMainStartTimestampMonotonic="123"))
        self.assertTrue(running["active"]); self.assertFalse(running["finished"])
        exited = launchd.parse_unit_status(self.show(ExecMainStartTimestampMonotonic="123", ExecMainCode="1", ExecMainStatus="0"))
        self.assertTrue(exited["finished"]); self.assertEqual(exited["exit_code"], 0)
        crashed = launchd.parse_unit_status(self.show(ActiveState="failed", Result="signal", ExecMainStartTimestampMonotonic="123",
                                                      ExecMainCode="2", ExecMainStatus="6"))
        self.assertTrue(crashed["finished"]); self.assertEqual(crashed["signal"], 6)
        setup_failed = launchd.parse_unit_status(self.show(ActiveState="failed", Result="exit-code", ExecMainCode="1", ExecMainStatus="226"))
        self.assertTrue(setup_failed["finished"], "no start timestamp, but Result says it failed"); self.assertEqual(setup_failed["exit_code"], 226)
        gone = launchd.parse_unit_status(self.show(LoadState="not-found"))
        self.assertTrue(gone["finished"])

    def test_a_queued_unit_keeps_the_session_starting_until_the_timeout(self):
        h = Harness(game_card())
        sid = h.m.launch({"slot": "c1", "serial": "NPT-game", "version": "0.1.0"})["session"]; h.pump()
        h.runner.status[sid] = launchd.parse_unit_status(self.show())
        h.advance(0.5); self.assertEqual(h.m.state, "starting", "not yet started: keep waiting")
        self.assertIn(sid, h.runner.dirs, "the session directory must survive until the unit ran")
        h.runner.status[sid] = launchd.parse_unit_status(self.show(ActiveState="active", SubState="running", ExecMainStartTimestampMonotonic="9"))
        h.advance(0.5); self.assertEqual(h.m.state, "running")


class SessionEndingTests(unittest.TestCase):
    """Finding N1 (2026-09-26): the game's ending is judged from its own process;
    what failed around it (the unit, its cleanup) is reported apart, never
    folded into the game's result and never dropped."""

    def ended(self, **finish):
        h = Harness(game_card())
        sid = h.m.launch({"slot": "c1", "serial": "NPT-game", "version": "0.1.0"})["session"]; h.pump(); h.advance(0.5)
        h.runner.finish(sid, **finish); h.advance(0.5)
        self.assertEqual(h.m.state, "idle")
        return h, sid, h.result()

    def test_a_normal_exit_is_exited_without_a_platform_line(self):
        _, _, result = self.ended(code=0)
        self.assertEqual(result["reason"], "exited"); self.assertNotIn("platform", result)

    def test_exit_0_under_a_failed_unit_result_is_exited_and_the_failure_is_shown_apart(self):
        # What N1 looked like: the game exited 0, the unit ended exit-code
        # because a process of the console's around it failed.
        _, _, result = self.ended(code=0, result="exit-code")
        self.assertEqual((result["reason"], result["code"]), ("exited", 0), "the game ended normally")
        self.assertFalse(result["platform"]["ok"])
        self.assertIn("La consola no cerró la sesión con normalidad (systemd: exit-code)", result["platform"]["message"])

    def test_crashes_nonzero_exits_and_start_failures_stay_what_they_are(self):
        self.assertEqual(self.ended(code=None, signal=11, result="signal")[2]["reason"], "crashed")
        self.assertEqual(self.ended(code=3, result="exit-code")[2]["reason"], "failed")
        _, _, never = self.ended(code=0, result="resources", started=False)
        self.assertEqual(never["reason"], "start_failed", "a unit that never ran did not end with the game's code 0")
        self.assertIn("resources", never["detail"])

    def test_a_failed_cleanup_unit_is_reported_with_the_result(self):
        h = Harness(game_card())
        sid = h.m.launch({"slot": "c1", "serial": "NPT-game", "version": "0.1.0"})["session"]; h.pump(); h.advance(0.5)
        h.runner.cleanup = {sid: {"state": "failed", "result": "exit-code"}}
        h.runner.finish(sid, code=0); h.advance(0.5)
        result = h.result()
        self.assertEqual(result["reason"], "exited")
        self.assertIn("La limpieza de la sesión falló (systemd: exit-code)", result["platform"]["message"])
        self.assertNotIn(sid, h.runner.dirs, "and the launcher removed the session itself")

    def test_a_finished_cleanup_is_released_and_reports_nothing(self):
        h, sid, result = self.ended(code=0)
        self.assertNotIn("platform", result)
        self.assertEqual(h.runner.released, [(sid, "succeeded")])
        self.assertEqual(h.m.cleanups, {})

    def test_status_parsing_keeps_the_game_and_the_unit_apart(self):
        show = UnitStatusTests().show
        exit0_unit_failed = launchd.parse_unit_status(show(ActiveState="failed", Result="exit-code", ExecMainCode="1",
                                                           ExecMainStatus="0", ExecMainStartTimestampMonotonic="77"))
        self.assertEqual((exit0_unit_failed["exit_code"], exit0_unit_failed["signal"], exit0_unit_failed["started"],
                          exit0_unit_failed["result"]), (0, None, True, "exit-code"))
        never = launchd.parse_unit_status(show(ActiveState="failed", Result="resources"))
        self.assertIs(never["started"], False)
        dumped = launchd.parse_unit_status(show(ActiveState="failed", Result="core-dump", ExecMainCode="3",
                                                ExecMainStatus="11", ExecMainStartTimestampMonotonic="5"))
        self.assertEqual((dumped["signal"], dumped["exit_code"]), (11, None), "a core dump is a crash, not exit code 11")
        self.assertIsNone(launchd.parse_unit_status(show(LoadState="not-found"))["started"])


RUNNING = {"load": "loaded", "state": "activating", "substate": "start", "result": "success"}
FAILED = {"load": "loaded", "state": "failed", "substate": "failed", "result": "exit-code"}


class CleanupOutcomeTests(unittest.TestCase):
    """N1 follow-up (2026-09-26): a cleanup still running when the session ends
    is watched until it succeeds, fails or times out, and whatever it says goes
    with that session's result, never another's."""

    def session_ending_with_cleanup(self, cleanup=RUNNING):
        h = Harness(game_card())
        sid = h.m.launch({"slot": "c1", "serial": "NPT-game", "version": "0.1.0"})["session"]; h.pump(); h.advance(0.5)
        h.runner.cleanup = {sid: dict(cleanup)}
        h.runner.finish(sid, code=0); h.advance(0.5)
        self.assertEqual(h.m.state, "idle", "the session is over: the shell does not wait for its cleanup")
        self.assertEqual(h.shell.log[-1], "start")
        self.assertNotIn("platform", h.result())
        self.assertIn(sid, h.m.cleanups)
        return h, sid

    def test_pending_then_success(self):
        h, sid = self.session_ending_with_cleanup()
        h.advance(0.5)
        self.assertIn(sid, h.m.cleanups, "still running: still watched")
        h.runner.cleanup[sid] = dict(FakeRunner.DONE)
        h.advance(0.5)
        self.assertEqual(h.m.cleanups, {})
        self.assertEqual(h.runner.released, [(sid, "succeeded")])
        self.assertNotIn("platform", h.result())

    def test_pending_then_failure_reaches_that_sessions_result_and_is_shown_again(self):
        h, sid = self.session_ending_with_cleanup()
        h.m.acknowledge()                        # the player already dismissed the result
        h.runner.cleanup[sid] = dict(FAILED)
        events = len(h.events)
        h.advance(0.5)
        result = h.result()
        self.assertEqual((result["session"], result["reason"]), (sid, "exited"), "still the game's own ending")
        self.assertIn("La limpieza de la sesión falló (systemd: exit-code)", result["platform"]["message"])
        self.assertFalse(result["acknowledged"], "new information: shown again")
        self.assertEqual(h.events[-1]["last_result"]["platform"]["code"], "cleanup_failed")
        self.assertGreater(len(h.events), events)
        self.assertEqual(h.runner.released, [(sid, "failed")])
        self.assertEqual(h.m.cleanups, {})

    def test_pending_then_timeout(self):
        h, sid = self.session_ending_with_cleanup()
        h.advance(launchd.CLEANUP_TIMEOUT - 1)
        self.assertNotIn("platform", h.result())
        h.advance(2)
        self.assertIn(f"no terminó en {int(launchd.CLEANUP_TIMEOUT)} s", h.result()["platform"]["message"])
        self.assertEqual(h.runner.released, [(sid, "timeout")], "a cleanup past every bound is stopped")
        self.assertEqual(h.m.cleanups, {})
        h.advance(30)
        self.assertEqual(len(h.runner.released), 1, "reported once")

    def test_a_late_failure_never_lands_on_a_later_sessions_result(self):
        h, first = self.session_ending_with_cleanup()
        second = h.m.launch({"slot": "c1", "serial": "NPT-game", "version": "0.1.0"})["session"]; h.pump(); h.advance(0.5)
        h.runner.finish(second, code=0); h.advance(0.5)
        self.assertEqual(h.result()["session"], second)
        h.runner.cleanup[first] = dict(FAILED)
        h.advance(0.5)
        self.assertEqual(h.result()["session"], second)
        self.assertNotIn("platform", h.result(), "the first session's notice is not the second's")
        self.assertEqual(h.m.cleanups, {})

    def test_a_late_failure_while_the_next_game_runs_goes_to_its_own_session(self):
        h, first = self.session_ending_with_cleanup()
        second = h.m.launch({"slot": "c1", "serial": "NPT-game", "version": "0.1.0"})["session"]; h.pump(); h.advance(0.5)
        self.assertEqual(h.m.state, "running")
        h.runner.cleanup[first] = dict(FAILED)
        h.advance(0.5)
        self.assertEqual(h.result()["session"], first)
        self.assertIn("La limpieza de la sesión falló", h.result()["platform"]["message"])
        self.assertEqual(h.m.session["id"], second, "the running session is untouched")

    def test_a_session_that_never_started_a_unit_waits_for_no_cleanup(self):
        h = Harness(game_card(), stage_ok=False)
        sid = h.m.launch({"slot": "c1", "serial": "NPT-game", "version": "0.1.0"})["session"]; h.pump()
        h.runner.cleanup = {sid: {"load": "loaded", "state": "inactive", "substate": "dead", "result": "success"}}
        h.advance(launchd.CLEANUP_TIMEOUT + 1)
        self.assertEqual(h.m.cleanups, {})
        self.assertNotIn("platform", h.result())

    def test_a_missing_cleanup_unit_is_reported(self):
        h = Harness(game_card())
        sid = h.m.launch({"slot": "c1", "serial": "NPT-game", "version": "0.1.0"})["session"]; h.pump(); h.advance(0.5)
        h.runner.cleanup = {sid: {"load": "not-found", "state": "inactive", "substate": "dead", "result": "success"}}
        h.runner.finish(sid, code=0); h.advance(0.5)
        self.assertIn("su unidad no está instalada", h.result()["platform"]["message"])

    def test_outcomes(self):
        outcome = launchd.cleanup_outcome
        self.assertEqual(outcome(FakeRunner.DONE), "succeeded")
        self.assertEqual(outcome(FAILED), "failed")
        self.assertEqual(outcome(RUNNING), "pending")
        self.assertEqual(outcome({"load": "loaded", "state": "inactive", "substate": "dead", "result": "success"}), "pending",
                         "inactive is not proof of success: it is also how a cleanup looks before it starts")
        self.assertEqual(outcome({"load": "not-found"}), "missing")


class StartupCleanupSweepTests(unittest.TestCase):
    """Cleanup units left by sessions that ended while no launcher watched."""

    def test_sweep_releases_reports_and_watches(self):
        import tempfile, shutil
        root = Path(tempfile.mkdtemp()) / "launch"; root.mkdir()
        self.addCleanup(shutil.rmtree, root.parent, True)
        (root / "sorphan").mkdir()
        (root / "sorphan" / "session.json").write_text('{"card_id": "mun.collect"}')
        runner = FakeRunner()
        runner.list_game_units = lambda: []
        runner.cleanup = {
            "sorphan": dict(FAILED),                                 # its session is recorded now
            "sstored": dict(FAILED),                                 # its result was stored before the launcher died
            "sdone": dict(FakeRunner.DONE),
            "srunning": dict(RUNNING),
            "slive": {"load": "loaded", "state": "inactive", "substate": "dead", "result": "success"},
        }
        h = Harness(None)
        h.m.runner = runner
        h.m.results.store({"session": "sstored", "reason": "exited", "message": "La sesión terminó", "acknowledged": True})
        notices = launchd.sweep_cleanups(runner, h.m)
        self.assertEqual(set(notices), {"sorphan", "sstored"})
        self.assertEqual(sorted(runner.released), [("sdone", "succeeded"), ("sorphan", "failed"), ("sstored", "failed")])
        self.assertEqual(set(h.m.cleanups), {"srunning"}, "a running one is watched; an inactive one is a live game's")
        stored = []
        original = h.m.results.store
        h.m.results.store = lambda result: (stored.append(result), original(result))
        self.assertFalse(launchd.reconcile_sessions(runner, h.m, root, notices))
        orphan = next(r for r in stored if r["session"] == "sorphan")
        self.assertEqual(orphan["reason"], "interrupted")
        self.assertIn("La limpieza de la sesión falló", orphan["platform"]["message"])
        self.assertFalse((root / "sorphan").exists())


class CleanupUnitTests(unittest.TestCase):
    """N1: the cleanup is not a process of the game unit any more."""

    DEPLOY = ROOT / "services" / "mun-launchd" / "deploy"

    def test_the_game_unit_triggers_its_cleanup_unit_and_keeps_its_sandbox(self):
        content = {"device": "/dev/vdc", "root": "content"}
        props = runtime_profiles.unit_properties("linux-arm64-gl-v0", "s9", Path("/run/mun/launch/s9"), content)
        self.assertFalse([p for p in props if p.startswith("ExecStopPost")], "nothing runs in the game's mount namespace at stop")
        self.assertIn("OnSuccess=mun-launch-cleanup@s9.service", props)
        self.assertIn("OnFailure=mun-launch-cleanup@s9.service", props)
        for kept in ("MountImages=-/dev/vdc:/run/mun/card:root:ro,nosuid,nodev,noexec,errors=remount-ro", "NoNewPrivileges=yes",
                     "CapabilityBoundingSet=", "ProtectSystem=strict", "PrivateNetwork=yes", "DevicePolicy=closed",
                     "DeviceAllow=/dev/vdc r", "ReadWritePaths=/run/mun/launch/s9/work", "RestrictNamespaces=yes"):
            self.assertIn(kept, props)

    def test_the_cleanup_unit_mounts_nothing_of_the_card_and_is_installed(self):
        unit = (self.DEPLOY / "mun-launch-cleanup@.service").read_text()
        self.assertIn("ExecStart=/usr/local/libexec/mun-launch-cleanup %i", unit)
        self.assertIn("Type=oneshot", unit)
        self.assertIn("RemainAfterExit=yes", unit, "success must stay visible until the launcher has seen it")
        self.assertIn("TimeoutStartSec=10s", unit)
        self.assertLess(10, launchd.CLEANUP_TIMEOUT, "the launcher waits longer than the unit's own bound")
        for absent in ("MountImages", "RootImage", "BindPaths"):
            self.assertNotIn(absent + "=", unit)
        # Installed by the staging script the image build runs.
        self.assertIn("mun-launch-cleanup@.service", (self.DEPLOY / "stage.sh").read_text())


def unit_file(name: str) -> dict:
    """A unit file of deploy/ as {section: [(key, value), ...]}."""
    sections, current = {}, None
    for line in (ROOT / "services" / "mun-launchd" / "deploy" / name).read_text().splitlines():
        line = line.strip()
        if line.startswith("[") and line.endswith("]"):
            current = sections.setdefault(line[1:-1], [])
        elif line and not line.startswith("#") and current is not None:
            key, _, value = line.partition("=")
            current.append((key, value))
    return sections


class LauncherUnitTests(unittest.TestCase):
    """While a game runs, the launcher is what ends the session when the card
    goes and what brings the shell back: its unit may never stay stopped."""

    def test_the_launcher_may_write_the_cache_volume_and_starts_without_it(self):
        # ProtectSystem=strict makes /var/lib read-only for the launcher: the cache root
        # needs its own exception, or every cache silently fails (game_cache.prepare).
        unit = unit_file("mun-launchd.service")
        service, wants = unit["Service"], unit["Unit"]
        self.assertIn(("ProtectSystem", "strict"), service)
        self.assertIn(("ReadWritePaths", "-" + str(launchd.game_cache.VOLUME_MOUNT)), service)
        self.assertIn(("Wants", "var-lib-mun-cache.mount"), wants)
        self.assertIn(("After", "var-lib-mun-cache.mount"), wants)
        self.assertNotIn("var-lib-mun-cache.mount", " ".join(v for k, v in wants if k in ("Requires", "BindsTo")))

    def test_the_cache_volume_is_the_one_the_launcher_and_its_check_name(self):
        mount = dict(unit_file("var-lib-mun-cache.mount")["Mount"])
        self.assertEqual(mount["What"], str(launchd.game_cache.VOLUME_IMAGE))
        self.assertEqual(mount["Where"], str(launchd.game_cache.VOLUME_MOUNT))
        self.assertEqual(Path(mount["Where"]), Path("/var/lib/mun/cache"), "GAME_CACHE_ROOT's default")
        self.assertTrue({"nodev", "nosuid", "noexec"} <= set(mount["Options"].split(",")))
        check = unit_file("mun-cache-volume.service")
        self.assertIn(("Before", "var-lib-mun-cache.mount shutdown.target"), check["Unit"])
        self.assertIn("game_cache.py volume", dict(check["Service"])["ExecStart"])

    def test_every_mount_of_the_cache_volume_is_held_before_a_trim(self):
        # The setting is the loop device's, and a mount takes any free one, so each mount brings the unit
        # in and each unmount ends it; the condition keeps it quiet on a console without the volume.
        self.assertIn(("Wants", "mun-cache-hold.service"), unit_file("var-lib-mun-cache.mount")["Unit"])
        hold = unit_file("mun-cache-hold.service")
        for needed in (
            ("BindsTo", "var-lib-mun-cache.mount"),
            ("After", "var-lib-mun-cache.mount"),
            ("Before", "fstrim.service shutdown.target"),
            ("ConditionPathIsMountPoint", str(launchd.game_cache.VOLUME_MOUNT)),
        ):
            self.assertIn(needed, hold["Unit"])
        self.assertIn(("RemainAfterExit", "yes"), hold["Service"])
        self.assertIn("game_cache.py hold", dict(hold["Service"])["ExecStart"])
        stage = (Path(launchd.__file__).parent / "deploy" / "stage.sh").read_text(encoding="utf-8")
        self.assertIn("mun-cache-hold.service", stage, "the image has it")

    def test_no_unit_of_the_image_is_named_as_a_games_session(self):
        # The launcher ends every unit of that name when it starts, and the cleanup waits for them.
        root = Path(__file__).resolve().parents[1]
        units = [path for place in ("services", "os") for path in (root / place).rglob("*")
                 if path.suffix in (".service", ".mount", ".socket", ".timer", ".target")]
        self.assertIn("mun-launchd.service", [path.name for path in units])
        self.assertEqual([path.name for path in units if path.name.startswith(launchd.UNIT_PREFIX)], [])

    def test_the_launcher_is_restarted_however_often_and_however_it_ended(self):
        unit = unit_file("mun-launchd.service")
        service = dict(unit["Service"])
        self.assertEqual(service["Restart"], "always")
        self.assertIn(("StartLimitIntervalSec", "0"), unit["Unit"],
                      "no start limit: five quick failures must not leave the console without a launcher")
        self.assertNotIn("StartLimitIntervalSec", service, "systemd reads it in [Unit] only")
        self.assertGreaterEqual(float(service["RestartSec"]), 1, "a launcher that keeps failing must not spin")
        self.assertLessEqual(float(service["RestartSec"]), launchd.READER_GRACE,
                             "and a running game is not left unsupervised for long")

    def test_the_launcher_has_a_memory_ceiling_far_above_its_own_needs(self):
        # The largest save envelope a card may hold is read, parsed and its
        # units checked in under 200 MiB (tests/test_launchd_input.py); the
        # ceiling is a backstop for what no test foresaw, never a limit a
        # legitimate card reaches.
        service = dict(unit_file("mun-launchd.service")["Service"])
        self.assertEqual(service.get("MemoryMax"), "512M")
        self.assertNotIn("MemoryHigh", service, "throttled, it would stall the game it supervises")

    def test_a_failure_still_brings_the_shell_back(self):
        unit = unit_file("mun-launchd.service")
        self.assertIn(("OnFailure", "mun-shell-restore.service"), unit["Unit"])
        # Going straight back to "activating" would skip the failed state that triggers it.
        self.assertNotEqual(dict(unit["Service"]).get("RestartMode", "normal"), "direct")
        restore = dict(unit_file("mun-shell-restore.service")["Service"])
        self.assertEqual(restore["ExecStart"], "/usr/local/libexec/mun-launch-cleanup --restore-only")


class CardRecordsCliTests(unittest.TestCase):
    """`launchd.py cards`: the lab's authority on the current insertion's state."""

    def serve_once(self, payload):
        import socket as socketmod
        import tempfile
        import threading
        directory = tempfile.mkdtemp(prefix="npt-cards-", dir="/tmp")
        self.addCleanup(lambda: __import__("shutil").rmtree(directory, True))
        path = Path(directory) / "cardd.sock"
        server = socketmod.socket(socketmod.AF_UNIX, socketmod.SOCK_STREAM)
        server.bind(str(path)); server.listen(1)
        def run():
            conn, _ = server.accept()
            with conn:
                # A snapshot as cardd sends it: large, in fragments, cover included.
                for i in range(0, len(payload), 4096):
                    conn.sendall(payload[i:i + 4096])
            server.close()
        threading.Thread(target=run, daemon=True).start()
        return path

    def run_cli(self, path):
        import contextlib, io
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = card_link.card_records(path, timeout=5)
        return code, __import__("json").loads(out.getvalue().strip().splitlines()[-1])

    def test_snapshot_becomes_identity_and_state_only(self):
        import json
        card = {"slot": "c1", "serial": "NPT-demo", "state": "released", "insertion": "ab12", "active": True,
                "device": "vdc", "info": {"title": "Demo", "cover_data": "A" * 300000}, "error": {}}
        payload = (json.dumps({"type": "snapshot", "protocol": 1, "reader": "ready", "cards": [card]}) + "\n").encode()
        code, reply = self.run_cli(self.serve_once(payload))
        self.assertEqual(code, 0)
        self.assertEqual(reply["cards"], [{"slot": "c1", "serial": "NPT-demo", "state": "released",
                                           "insertion": "ab12", "active": True, "device": "vdc"}])
        self.assertNotIn("cover_data", json.dumps(reply), "no manifest or cover leaves the guest")

    def test_no_snapshot_or_no_service_is_an_error_not_an_empty_list(self):
        code, reply = self.run_cli(self.serve_once(b""))
        self.assertEqual(code, 1); self.assertFalse(reply["ok"]); self.assertEqual(reply["error"]["code"], "no_snapshot")
        code, reply = self.run_cli(Path("/tmp/npt-no-such-cardd.sock"))
        self.assertEqual(code, 1); self.assertEqual(reply["error"]["code"], "cardd_unavailable")


class FakeDRM:
    """A card as far as DisplayHold can tell: one connected connector on one
    CRTC showing `mode`; its master, if any, by descriptor ("shell" for the
    shell); the calls in order. As the kernel does, whoever opens the card
    while nobody is master becomes master."""

    def __init__(self, mode=None, connected=True, master="shell", privileged=False):
        self.mode = mode or self.modeinfo(2560, 1440)
        # Whether the caller has CAP_SYS_ADMIN: the launcher's unit has not,
        # and the kernel answers a descriptor that is not the master
        # differently for it (EACCES, not EINVAL).
        self.privileged = privileged
        self.connected, self.master, self.calls, self.fail = connected, master, [], set()
        self.crtc_fb, self.next_fd, self.closed = 40, 9, []
        self.refusal = 22                      # the errno of a call in `fail`

    @staticmethod
    def modeinfo(width, height):
        return struct.pack("<IHHHHHHHHHHIII32s", 241500, width, width + 48, width + 80, width + 160, 0,
                                   height, height + 3, height + 8, height + 41, 0, 60, 0x9, 0x40, f"{width}x{height}".encode())

    def open(self, path, flags):
        fd, self.next_fd = self.next_fd, self.next_fd + 1
        self.calls.append(f"open {fd}")
        if self.master is None:
            self.master = fd
        return fd

    def close(self, fd):
        self.closed.append(fd)
        if self.master == fd:
            self.master = None

    def __call__(self, fd, request, buffer=None, mutate=False):
        name = {v: k for k, v in vars(display_hold).items() if k.startswith("DRM_") and isinstance(v, int)}[request]
        self.calls.append(name)
        if name in self.fail:
            raise OSError(self.refusal, "refused")
        if name == "DRM_DROP_MASTER":
            if self.master != fd:
                raise OSError(22, "Invalid argument") if self.privileged else OSError(13, "Permission denied")
            self.master = None
            return 0
        fmt = {"DRM_GETRESOURCES": display_hold.DRM_RES, "DRM_GETCONNECTOR": display_hold.DRM_CONNECTOR,
               "DRM_GETENCODER": display_hold.DRM_ENCODER, "DRM_GETCRTC": display_hold.DRM_CRTC, "DRM_SETCRTC": display_hold.DRM_CRTC,
               "DRM_CREATE_DUMB": display_hold.DRM_DUMB, "DRM_ADDFB": display_hold.DRM_FB, "DRM_RMFB": "<I",
               "DRM_DESTROY_DUMB": "<I"}[name]
        values = list(struct.unpack(fmt, bytes(buffer)))
        if name == "DRM_GETRESOURCES":
            values[6] = 1
            if values[2]:
                ctypes.c_uint32.from_address(values[2]).value = 37
        elif name == "DRM_GETCONNECTOR":
            values[7], values[11] = 31, 1 if self.connected else 2
        elif name == "DRM_GETENCODER":
            values[2] = 36
        elif name == "DRM_GETCRTC":
            values[3], values[7], values[8] = self.crtc_fb, 1, self.mode
        elif name == "DRM_SETCRTC":
            if self.master != fd:
                raise OSError(13, "Permission denied")     # only the master sets a mode
            self.crtc_fb, self.mode = values[3], values[8]
        elif name == "DRM_CREATE_DUMB":
            values[4], values[5] = 7, values[1] * 4
        elif name == "DRM_ADDFB":
            values[0] = 50
        buffer[:] = struct.pack(fmt, *values)
        return 0


class DisplayHoldTests(unittest.TestCase):
    def display(self, drm):
        return display_hold.DisplayHold(ioctl=drm, opener=drm.open, closer=drm.close, log=launchd.log)

    def test_the_mode_the_shell_shows_is_put_back_exactly_and_master_given_up(self):
        drm = FakeDRM()
        display = self.display(drm)
        shown = display.current()
        self.assertEqual(shown, (37, 36, drm.mode))
        self.assertEqual(drm.master, "shell", "reading takes nothing from the shell")
        drm.master = None                                            # the shell has stopped,
        drm.mode, drm.crtc_fb = FakeDRM.modeinfo(1920, 1080), 41     # and the kernel's console took the display back
        self.assertEqual(display.hold(shown), "2560x1440")
        self.assertEqual(drm.mode, shown[2], "the exact mode, as the display listed it")
        self.assertEqual(drm.crtc_fb, 50)
        self.assertIsNone(drm.master, "the game must be able to become master")
        self.assertEqual(drm.calls[-5:], ["open 10", "DRM_CREATE_DUMB", "DRM_ADDFB", "DRM_SETCRTC", "DRM_DROP_MASTER"])
        display.release()
        self.assertEqual(drm.calls[-2:], ["DRM_RMFB", "DRM_DESTROY_DUMB"])
        self.assertEqual(drm.closed, [10], "the reader stays open, the holder goes")
        self.assertIsNone(display.fb)

    def test_a_failure_never_keeps_master_or_blocks_the_game(self):
        drm = FakeDRM()
        display = self.display(drm)
        shown = display.current()
        drm.master = None
        drm.fail = {"DRM_SETCRTC"}
        self.assertIsNone(display.hold(shown))
        self.assertIsNone(drm.master)
        self.assertEqual(drm.calls[-2:], ["DRM_RMFB", "DRM_DESTROY_DUMB"], "the buffer is freed")
        without = display_hold.DisplayHold(opener=lambda path, flags: (_ for _ in ()).throw(OSError(2, "No such file")), log=launchd.log)
        self.assertIsNone(without.current())

    def test_someone_else_mastering_the_display_is_left_alone(self):
        drm = FakeDRM()
        display = self.display(drm)
        shown = display.current()                # the shell has not let go
        self.assertIsNone(display.hold(shown))
        self.assertEqual(drm.master, "shell")
        self.assertEqual(drm.mode, shown[2])

    def test_nothing_is_held_without_a_connected_display(self):
        self.assertIsNone(self.display(FakeDRM(connected=False)).current())

    def test_any_call_refused_leaves_no_master_no_buffer_and_no_descriptor(self):
        # Whichever call the card refuses, nothing escapes, the launcher is
        # not left master (the game could not become it) and what was
        # opened to hold the mode is closed again.
        names = ["DRM_GETRESOURCES", "DRM_GETCONNECTOR", "DRM_GETENCODER", "DRM_GETCRTC", "DRM_CREATE_DUMB",
                 "DRM_ADDFB", "DRM_SETCRTC", "DRM_DROP_MASTER", "DRM_RMFB", "DRM_DESTROY_DUMB"]
        for name in names:
            with self.subTest(refused=name):
                drm = FakeDRM()
                display = self.display(drm)
                shown = display.current()
                drm.master = None
                drm.fail = {name}
                held = display.hold(shown) if shown is not None else None
                self.assertNotIn(drm.master, (9, 10), f"{name}: the launcher is master when the game would start")
                display.release()
                self.assertNotIn(drm.master, (9, 10), f"{name}: the launcher kept the display")
                self.assertEqual((display.holder, display.fb, display.handle), (None, None, None))
                opened = [int(call.split()[1]) for call in drm.calls if call.startswith("open ")]
                self.assertEqual(sorted(set(opened) - set(drm.closed)), [9] if opened else [], "only the reader stays open")
                if name in ("DRM_CREATE_DUMB", "DRM_ADDFB", "DRM_SETCRTC"):
                    self.assertIsNone(held)

    def test_mastership_that_cannot_be_given_up_is_closed_before_the_game_starts(self):
        # The mode is set and the card then refuses to take mastership back:
        # the game, opening the card next, could not become master. Looked
        # at when hold() returns, which is when the game is started, not
        # after release(), which is the end of the session.
        for refusal in (13, 22, 5):
            with self.subTest(errno=refusal):
                drm = FakeDRM()
                display = self.display(drm)
                shown = display.current()
                drm.master = None
                drm.fail, drm.refusal = {"DRM_DROP_MASTER"}, refusal
                self.assertIsNone(display.hold(shown), "nothing is promised to the game")
                self.assertIsNone(drm.master)
                self.assertEqual((drm.closed, display.holder, display.fb), ([10], None, None))
                self.assertIn("DRM_SETCRTC", drm.calls)
                display.release()
                self.assertEqual(drm.closed, [10], "released once")
        # The ordinary hold gives it up and keeps the holder for the buffer.
        drm = FakeDRM()
        display = self.display(drm)
        shown = display.current()
        drm.master = None
        self.assertEqual((display.hold(shown), drm.master, drm.closed, display.holder), ("2560x1440", None, [], 10))

    def test_a_reader_that_became_master_gives_it_up_or_is_closed(self):
        # The launcher's first look at the card with nobody its master (no
        # shell yet): opening made it master.
        drm = FakeDRM(master=None)
        display = self.display(drm)
        self.assertIsNotNone(display.current())
        self.assertEqual((drm.master, display.reader, drm.closed), (None, 9, []), "given up, and the reader kept")
        # Refused for a reason other than "you are not the master" (which
        # the kernel says as EINVAL or, to a process without CAP_SYS_ADMIN,
        # as EACCES; it gives neither to a descriptor that is the master).
        drm = FakeDRM(master=None)
        drm.fail, drm.refusal = {"DRM_DROP_MASTER"}, 5
        display = self.display(drm)
        self.assertIsNone(display.current())
        self.assertEqual((drm.master, display.reader, drm.closed), (None, None, [9]), "closed: the one way left")
        drm.fail = set()
        self.assertIsNotNone(display.current(), "asked again at the next launch, with a new descriptor")
        self.assertEqual((drm.master, display.reader), (None, 10))
        # "Not the master" (EINVAL) is the ordinary answer while the shell is: nothing to close.
        drm = FakeDRM()
        display = self.display(drm)
        self.assertIsNotNone(display.current())
        self.assertEqual((drm.master, display.reader, drm.closed, drm.calls[1]), ("shell", 9, [], "DRM_DROP_MASTER"))

    def test_no_device_when_reading_or_when_holding(self):
        def refuse(path, flags):
            raise OSError(2, "No such file or directory")
        absent = display_hold.DisplayHold(opener=refuse, log=launchd.log)
        self.assertIsNone(absent.current())
        self.assertIsNone(absent.current(), "asked again at the next launch, and still nothing kept")
        self.assertIsNone(absent.reader)
        absent.release()
        # There to be read, gone when the mode is to be put back.
        drm = FakeDRM()
        display = self.display(drm)
        shown = display.current()
        display.opener = refuse
        self.assertIsNone(display.hold(shown))
        self.assertEqual((display.holder, drm.closed), (None, []))

    def test_not_being_the_master_is_read_as_the_kernel_says_it_with_or_without_privilege(self):
        # Linux 6.12, measured: EACCES to a process without CAP_SYS_ADMIN
        # (the launcher's unit), EINVAL to one with it.
        for privileged in (False, True):
            with self.subTest(privileged=privileged):
                drm = FakeDRM(privileged=privileged)
                display = self.display(drm)
                shown = display.current()
                self.assertIsNotNone(shown, "the shell's mode is read")
                self.assertIsNotNone(display.reader, "and the reader is kept")
                self.assertEqual(drm.closed, [])
                drm.master = None
                self.assertEqual(display.hold(shown), "2560x1440")

    def test_the_mode_read_is_the_one_put_back_whatever_the_display_shows_since(self):
        drm = FakeDRM(mode=FakeDRM.modeinfo(1920, 1080))
        display = self.display(drm)
        first = display.current()
        drm.mode = FakeDRM.modeinfo(1280, 720)                    # the player changed the resolution
        second = display.current()
        self.assertEqual((display.size(first[2]), display.size(second[2])), ("1920x1080", "1280x720"))
        self.assertEqual(drm.calls.count("open 9"), 1, "one reader for every read")
        drm.master = None
        self.assertEqual(display.hold(second), "1280x720")
        self.assertEqual(drm.mode, second[2])

    def test_holding_again_frees_what_was_held_and_release_is_safe_twice(self):
        drm = FakeDRM()
        display = self.display(drm)
        shown = display.current()
        drm.master = None
        self.assertEqual(display.hold(shown), "2560x1440")
        self.assertEqual(display.hold(shown), "2560x1440")
        self.assertEqual(drm.closed, [10], "the first holder went before the second was opened")
        self.assertEqual(drm.calls.count("DRM_RMFB"), 1)
        display.release()
        display.release()
        self.assertEqual((drm.closed, drm.calls.count("DRM_RMFB"), display.holder), ([10, 11], 2, None))

    def test_a_close_that_fails_still_forgets_the_descriptor(self):
        drm = FakeDRM()
        closed = []
        def close(fd):
            closed.append(fd)
            raise OSError(5, "Input/output error")
        display = display_hold.DisplayHold(ioctl=drm, opener=drm.open, closer=close, log=launchd.log)
        shown = display.current()
        drm.master = None
        display.hold(shown)
        display.release()
        display.release()
        self.assertEqual((closed, display.holder, display.fb), ([10], None, None))


class DisplayLaunchTests(unittest.TestCase):
    def launch(self, profile):
        card = game_card()
        card["info"]["profile"] = profile
        h = Harness(card)
        h.drm = FakeDRM()
        h.m.display = display_hold.DisplayHold(ioctl=h.drm, opener=h.drm.open, closer=h.drm.close, log=launchd.log)

        def stop():
            h.shell.log.append("stop")
            h.drm.calls.append("shell stopped")
            h.drm.master = None
        h.shell.stop = stop
        reply = h.m.launch({"slot": "c1", "serial": "NPT-game", "version": "0.1.0"})
        h.pump()
        return h, reply["session"]

    def test_whoever_is_master_when_the_game_starts_is_not_the_launcher(self):
        # Seen at the moment the unit is started, where it matters.
        for refused in (False, True):
            with self.subTest(drop_refused=refused):
                card = game_card()
                card["info"]["profile"] = runtime_profiles.GL_PROFILE
                h = Harness(card)
                h.drm = FakeDRM()
                h.m.display = display_hold.DisplayHold(ioctl=h.drm, opener=h.drm.open, closer=h.drm.close, log=launchd.log)
                at_start = []
                start_unit = h.runner.start_unit

                def start(sid, session, at_start=at_start, drm=h.drm, start_unit=start_unit):
                    at_start.append((drm.master, session.get("display")))
                    return start_unit(sid, session)
                h.runner.start_unit = start

                def stop(h=h, refused=refused):
                    h.shell.log.append("stop")
                    h.drm.master = None
                    if refused:
                        h.drm.fail, h.drm.refusal = {"DRM_DROP_MASTER"}, 13
                h.shell.stop = stop
                sid = h.m.launch({"slot": "c1", "serial": "NPT-game", "version": "0.1.0"})["session"]
                h.pump()
                self.assertEqual(at_start, [(None, None if refused else "2560x1440")])
                self.assertEqual(h.runner.started, [sid], "the game starts either way")

    def test_a_gl_game_finds_the_consoles_mode_and_is_told_it(self):
        h, sid = self.launch(runtime_profiles.GL_PROFILE)
        calls = h.drm.calls
        self.assertLess(calls.index("DRM_GETCRTC"), calls.index("shell stopped"), "read while the shell shows it")
        self.assertLess(calls.index("shell stopped"), calls.index("DRM_SETCRTC"), "put back once the shell is gone")
        self.assertIsNone(h.drm.master, "left for the game")
        self.assertEqual(h.runner.started, [sid])
        self.assertEqual(h.m.session["display"], "2560x1440")
        env = runtime_profiles.unit_environment(runtime_profiles.GL_PROFILE, sid, h.m.session, Path("/x") / sid)
        self.assertEqual(env["MUN_DISPLAY_MODE"], "2560x1440")
        h.advance(0.5)
        h.runner.finish(sid, code=0)
        h.advance(0.5)
        self.assertIn("DRM_RMFB", h.drm.calls, "the black buffer goes with the session")
        self.assertEqual(h.shell.log, ["stop", "start"])

    def test_a_framebuffer_game_is_left_the_kernels_console(self):
        h, sid = self.launch(runtime_profiles.FRAMEBUFFER_PROFILE)
        self.assertNotIn("DRM_SETCRTC", h.drm.calls)
        self.assertNotIn("display", h.m.session)
        self.assertEqual(h.runner.started, [sid])


class UnansweredSaveTests(unittest.TestCase):
    """What the launcher's forwarding says of a save by what happened to
    the request: one the card service received and did not answer may
    still be written (`save_timeout`); one that never reached it was not
    (`save_failed`)."""

    def forward(self, behave, kind="save"):
        folder = Path(tempfile.mkdtemp(prefix="mun-fw-", dir="/tmp"))
        self.addCleanup(shutil.rmtree, folder, True)
        control, replies, received = folder / "c.sock", [], []
        if behave is not None:
            server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            self.addCleanup(server.close)
            server.bind(str(control))
            server.listen(1)

            def serve():
                peer, _ = server.accept()
                with peer:
                    received.append(peer.recv(65536))
                    behave(peer)
            threading.Thread(target=serve, daemon=True).start()
        # The wait for an answer, shortened: what is asserted is what a
        # wait that ran out says, not how long it is.
        with patch.object(card_link, "CARDD_CONTROL", control), patch.object(card_link, "SAVE_TIMEOUT", 0.3), \
                patch.object(card_link, "PREPARE_TIMEOUT", 0.3):
            card_link.stage_via_cardd({"type": kind, "payload": {"a": 1}}, replies.append)
            deadline = time.monotonic() + 5
            while not replies and time.monotonic() < deadline:
                time.sleep(0.01)
        self.assertEqual(len(replies), 1)
        return replies[0], received

    def test_a_save_received_and_left_unanswered_is_unanswered_not_failed(self):
        reply, received = self.forward(lambda peer: time.sleep(1))
        self.assertTrue(received and received[0].endswith(b"\n"))
        self.assertEqual((reply["ok"], reply["error"]["code"]), (False, "save_timeout"))

    def test_so_is_one_whose_connection_closed_without_an_answer(self):
        reply, _ = self.forward(lambda peer: None)
        self.assertEqual((reply["ok"], reply["error"]["code"]), (False, "save_timeout"))

    def test_a_save_that_never_reached_the_service_failed(self):
        reply, received = self.forward(None)
        self.assertEqual((reply["ok"], reply["error"]["code"], received), (False, "save_failed", []))

    def test_an_answer_is_passed_on_as_it_is(self):
        for answer in ({"ok": True, "bytes": 9}, {"ok": False, "error": {"code": "no_space"}}):
            reply, _ = self.forward(lambda peer, answer=answer: peer.sendall((json.dumps(answer) + "\n").encode()))
            self.assertEqual(reply, answer)

    def test_a_preparation_left_unanswered_is_still_a_failed_preparation(self):
        reply, _ = self.forward(lambda peer: time.sleep(1), kind="stage")
        self.assertEqual((reply["ok"], reply["error"]["code"]), (False, "prepare_failed"))

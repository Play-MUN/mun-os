"""How a game's end is told: the reason, and the process's own code or signal beside it
(services/mun-launchd/game_end.py, gpu_fault.py)."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "mun-launchd"))

import game_end  # noqa: E402
import gpu_fault  # noqa: E402
from gpu_fault import FAULTS_KEPT, KernelLine, evidence, keep, kernel_lines  # noqa: E402
from session_compositor import CompositorStatus  # noqa: E402

GAME = Path("/run/mun/launch/s0123456789/game")


def status(code=0, signal=None, result="success", started=True, exited_at=2_000_000):
    return {"exit_code": None if signal else code, "signal": signal, "result": result, "started": started,
            "exited_at": exited_at}


class WhoEndedFirst(unittest.TestCase):
    ENDS = ((status(), "exited", 0, None), (status(code=3, result="exit-code"), "failed", 3, None),
            (status(signal=11, result="core-dump"), "crashed", None, 11))

    def test_the_games_own_end_with_its_compositor_up_or_without_one(self):
        for compositor in (None, CompositorStatus("up")):
            for how, reason, code, signal in self.ENDS:
                with self.subTest(reason=reason, compositor=compositor):
                    end = game_end.ending(how, compositor)
                    self.assertEqual((end.reason, end.code, end.signal, end.detail), (reason, code, signal, ""))

    def test_a_compositor_that_fell_first_took_the_display_however_the_game_took_it(self):
        for how, _, code, signal in self.ENDS:
            with self.subTest(code=code, signal=signal):
                end = game_end.ending(how, CompositorStatus("ended", 1_999_999))
                self.assertEqual((end.reason, end.code, end.signal), ("display_lost", code, signal),
                                 "the reason is the console's, the process's end stays its own")

    def test_a_compositor_seen_to_end_after_changes_nothing_but_that_it_is_said(self):
        for how, reason, code, signal in self.ENDS:
            end = game_end.ending(how, CompositorStatus("ended", how["exited_at"] + 3_200))
            self.assertEqual((end.reason, end.code, end.signal), (reason, code, signal))
            self.assertIn("3.2 ms after the game", end.detail)

    def test_an_order_that_cannot_be_told_keeps_the_games_end_and_says_so(self):
        unknown = ((status(signal=11), CompositorStatus("ended", 2_000_000)), (status(signal=11), CompositorStatus("ended")),
                   (status(signal=11, exited_at=None), CompositorStatus("ended", 5)), (status(signal=11), CompositorStatus("unknown")))
        for how, compositor in unknown:
            with self.subTest(compositor=compositor):
                end = game_end.ending(how, compositor)
                self.assertEqual((end.reason, end.signal), ("crashed", 11))
                self.assertIn("compositor", end.detail)

    def test_a_game_that_never_ran_did_not_lose_a_display(self):
        end = game_end.ending(status(started=False, result="resources"), CompositorStatus("ended", 1))
        self.assertEqual((end.reason, end.detail), ("start_failed", "systemd: resources"))

    def test_only_an_end_of_its_own_and_bad_is_abnormal(self):
        self.assertEqual([game_end.ending(how).abnormal for how, *_ in self.ENDS], [False, True, True])
        self.assertFalse(game_end.ending(status(signal=11), CompositorStatus("ended", 1)).abnormal, "display_lost")


# As drivers/gpu/drm/msm/msm_gpu.c (Linux 7.0) formats them, with the prefix DRM_DEV_ERROR gives a line. Not a
# capture of a real fault: none has been seen on the reference board.
PREFIX = "msm_dpu ae01000.display-controller: [drm:recover_worker [msm]] *ERROR* 6.3.5.0: "
RECOVER = PREFIX + "hangcheck recover!"
OFFENDER = PREFIX + "offending task: vkcube (%s --fullscreen)"
# Seen on the reference board, and not the GPU: the display controller's own.
DISPLAY = "msm_dpu ae01000.display-controller: [drm:dpu_encoder_frame_done_timeout [msm]] *ERROR* enc33 frame done timeout"


class Evidence(unittest.TestCase):
    def test_the_kernel_naming_this_sessions_game_is_evidence(self):
        for line in (OFFENDER % GAME, PREFIX + f"offending task: game ({GAME})"):
            fault = evidence(GAME, [KernelLine(8.0, RECOVER), KernelLine(8.1, line), KernelLine(8.2, "usb 1-1: new device")])
            self.assertEqual((fault["at"], fault["gpu"]), (8.1, "6.3.5.0"))
            self.assertEqual(len(fault["lines"]), 2, "its own lines beside it, not the usb's")

    def test_nothing_else_is(self):
        others = {"a display error": DISPLAY, "a recovery that names no one": RECOVER,
                  "an unknown task": PREFIX + "offending task: unknown",
                  "another process": OFFENDER % "/usr/lib/mun/weston/bin/weston",
                  "another session's game": OFFENDER % "/run/mun/launch/s9999999999/game",
                  "a program whose path begins alike": PREFIX + f"offending task: x ({GAME}2)",
                  "the path as an argument": PREFIX + f"offending task: x (/bin/x {GAME})"}
        for why, line in others.items():
            with self.subTest(why):
                self.assertIsNone(evidence(GAME, [KernelLine(8.0, line)]))

    def test_the_lines_are_the_kernels_own_and_of_this_session(self):
        def entry(at, text, **more):
            return json.dumps({"_SOURCE_MONOTONIC_TIMESTAMP": str(int(at * 1e6)), "MESSAGE": text, **more})
        journal = "\n".join([entry(4.9, "before"), entry(5.0, "at the start"), entry(6, "after", SYSLOG_FACILITY="0"),
                             entry(6, "written by a program", SYSLOG_FACILITY="1"), entry(6, [1, 2]), "{", "[]",
                             json.dumps({"MESSAGE": "no time"})])
        asked = []

        def run(command, timeout):
            asked.append(command)
            return subprocess.CompletedProcess(command, 0, journal, "")
        self.assertEqual([line.text for line in kernel_lines(5.0, run)], ["at the start", "after"])
        self.assertEqual(asked[0], ["journalctl", "--sync"], "what was said just now is waited for")

    def test_without_a_journal_there_is_no_evidence(self):
        for error in (OSError("none"), subprocess.TimeoutExpired("journalctl", 3)):
            def run(command, timeout, error=error):
                raise error
            self.assertEqual(kernel_lines(0.0, run), [])

    def test_the_end_keeps_the_processs_own_facts(self):
        own = game_end.ending(status(signal=6, result="core-dump"))
        fault = {"at": 8.1, "gpu": "6.3.5.0", "lines": []}
        end = game_end.with_fault(own, fault)
        self.assertEqual((end.reason, end.signal, end.code), ("gpu_lost", 6, None))
        self.assertEqual(game_end.with_fault(own, None), own, "no fault, no change")
        for other in ("exited", "display_lost", "start_failed"):
            told = game_end.with_fault(game_end.Ending(other, "…", code=0), fault)
            self.assertEqual((told.reason, told.message, told.code), (other, "…", 0))
            self.assertIn("GPU 6.3.5.0", told.detail)
        self.assertIn("6.3.5.0", end.detail)


class Kept(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name) / "gpu-faults"

    def test_a_fault_is_kept_in_private_and_the_oldest_leave(self):
        for number in range(FAULTS_KEPT + 2):
            path = keep(self.directory, f"s{number}", {"at": 1.0, "gpu": "6.3.5.0", "lines": ["x"]}, {"card_id": "mun.a"})
            os.utime(path, (1000 + number, 1000 + number))
        self.assertEqual(sorted(path.name for path in self.directory.iterdir()),
                         sorted(f"s{number}.json" for number in range(2, FAULTS_KEPT + 2)))
        self.assertEqual((path.stat().st_mode & 0o777, self.directory.stat().st_mode & 0o777), (0o600, 0o700))
        self.assertEqual(json.loads(path.read_text())["card_id"], "mun.a")

    def test_one_that_cannot_be_kept_is_a_fault_all_the_same(self):
        self.directory.write_text("a file in its place")
        logged = []
        faults = gpu_fault.GpuFaults(self.directory, logged.append, lambda since: [KernelLine(8.1, OFFENDER % GAME)])
        self.assertIsNotNone(faults.under("s1", GAME, 5.0, {}))
        self.assertIn("could not be kept", logged[-1])
        self.assertIsNone(gpu_fault.GpuFaults(self.directory, logged.append, lambda since: []).under("s1", GAME, 5.0, {}))


if __name__ == "__main__":
    unittest.main()

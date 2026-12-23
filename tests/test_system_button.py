"""The system button the launcher reads while a game has the console (system_button.py)."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "mun-launchd"))
sys.path.insert(0, str(ROOT / "tests"))

import system_button  # noqa: E402
from system_button import BTN_MODE, EV_KEY, EV_SYN, EVENT, KEY_HOMEPAGE, SYN_DROPPED, SystemButton  # noqa: E402
from test_launchd import Harness, game_card, unit_file  # noqa: E402

REQUEST = {"slot": "c1", "serial": "NPT-game", "version": "0.1.0"}
# linux/input-event-codes.h
BTN_SOUTH, EV_ABS, SYN_REPORT = 0x130, 0x03, 0


class Devices:
    """Event devices stood in for by pipes: what is written to one is what
    its reader gets, in the kernel's own layout (struct input_event)."""

    def __init__(self, case: unittest.TestCase):
        tmp = tempfile.TemporaryDirectory()
        case.addCleanup(tmp.cleanup)
        case.addCleanup(self.close)
        self.root = Path(tmp.name)
        self.writers, self.readers, self.refused, self.opened = {}, {}, set(), []
        self.time = 50.0

    def add(self, name: str) -> None:
        (self.root / name).write_bytes(b"")

    def remove(self, name: str) -> None:
        (self.root / name).unlink()

    def opener(self, path: Path):
        self.opened.append(path.name)
        if path.name in self.refused:
            return None
        read, write = os.pipe()
        os.set_blocking(read, False)
        self.writers[path.name], self.readers[path.name] = write, read
        return read

    def send(self, name: str, kind: int, code: int, value: int) -> None:
        """An event at this moment of the devices' clock, as the kernel stamps it."""
        seconds, micros = divmod(round(self.time * 1e6), 1_000_000)
        os.write(self.writers[name], EVENT.pack(seconds, micros, kind, code, value)
                 + EVENT.pack(seconds, micros, EV_SYN, SYN_REPORT, 0))

    def button(self, hold: float = 1.0) -> SystemButton:
        return SystemButton(self.root, hold=hold, clock=lambda: self.time, opener=self.opener)

    def is_open(self, name: str) -> bool:
        try:
            os.fstat(self.readers.get(name, -1))
        except OSError:
            return False
        return True

    def close(self) -> None:
        for fd in list(self.writers.values()) + list(self.readers.values()):
            try:
                os.close(fd)
            except OSError:
                pass


class Holding(unittest.TestCase):
    def setUp(self):
        self.devices = Devices(self)
        self.devices.add("event3")
        self.button = self.devices.button()
        self.button.watch()
        self.assertFalse(self.button.held())      # the device is found and opened

    def after(self, seconds: float) -> bool:
        self.devices.time += seconds
        return self.button.held()

    def test_a_button_held_for_the_whole_time_is_told_once(self):
        self.devices.send("event3", EV_KEY, BTN_MODE, 1)
        self.assertFalse(self.after(0.0))
        self.assertFalse(self.after(0.5))
        self.assertTrue(self.after(0.5), "one second after it was seen going down")
        self.assertFalse(self.after(0.5), "the same hold is not told twice")
        self.assertFalse(self.after(5.0))

    def test_a_press_let_go_before_the_time_is_nothing(self):
        self.devices.send("event3", EV_KEY, BTN_MODE, 1)
        self.assertFalse(self.after(0.5))
        self.devices.send("event3", EV_KEY, BTN_MODE, 0)
        self.assertFalse(self.after(0.5))
        self.assertFalse(self.after(5.0))

    def test_a_press_and_its_release_read_together_are_nothing(self):
        self.devices.send("event3", EV_KEY, BTN_MODE, 1)
        self.devices.send("event3", EV_KEY, BTN_MODE, 0)
        self.assertFalse(self.after(5.0))

    def test_what_is_told_is_the_instant_the_hold_was_complete_whenever_it_is_read(self):
        self.devices.time = 60.0
        self.devices.send("event3", EV_KEY, BTN_MODE, 1)
        self.devices.time = 63.0                       # the launcher was busy
        self.assertEqual(self.button.held(), 61.0)

    def test_a_hold_completed_and_let_go_between_two_reads_is_told(self):
        self.devices.time = 60.0
        self.devices.send("event3", EV_KEY, BTN_MODE, 1)
        self.devices.time = 61.2
        self.devices.send("event3", EV_KEY, BTN_MODE, 0)
        self.devices.time = 61.5
        self.assertEqual(self.button.held(), 61.0)
        self.assertIsNone(self.button.held(), "once")
        self.devices.send("event3", EV_KEY, BTN_MODE, 1)
        self.devices.time = 62.4
        self.devices.send("event3", EV_KEY, BTN_MODE, 0)
        self.assertIsNone(self.button.held(), "nine tenths of a second are no hold")

    def test_let_go_and_held_again_it_is_told_again(self):
        self.devices.send("event3", EV_KEY, BTN_MODE, 1)
        self.after(0.0)
        self.assertTrue(self.after(1.0))
        self.devices.send("event3", EV_KEY, BTN_MODE, 0)
        self.assertFalse(self.after(0.5))
        self.devices.send("event3", EV_KEY, BTN_MODE, 1)
        self.assertFalse(self.after(0.5))
        self.assertTrue(self.after(1.0))

    def test_a_keyboards_home_page_key_counts_and_its_repeats_do_not_restart_the_hold(self):
        self.devices.send("event3", EV_KEY, KEY_HOMEPAGE, 1)
        self.assertFalse(self.after(0.0))
        self.assertFalse(self.after(0.5))
        self.devices.send("event3", EV_KEY, KEY_HOMEPAGE, 2)
        self.assertTrue(self.after(0.5), "counted from when the press was read, not from the repeat")

    def test_a_key_held_from_before_is_no_press_however_it_repeats(self):
        for _ in range(8):
            self.devices.send("event3", EV_KEY, KEY_HOMEPAGE, 2)
            self.assertFalse(self.after(0.5), "it went down before anybody listened")
        self.devices.send("event3", EV_KEY, KEY_HOMEPAGE, 0)
        self.assertFalse(self.after(0.5))
        self.devices.send("event3", EV_KEY, KEY_HOMEPAGE, 1)
        self.assertFalse(self.after(0.0))
        self.assertTrue(self.after(1.0), "let go and pressed, it counts")

    def test_the_games_buttons_and_sticks_are_not_the_system_button(self):
        self.devices.send("event3", EV_KEY, BTN_SOUTH, 1)
        self.devices.send("event3", EV_ABS, 0, 127)
        self.assertFalse(self.after(5.0))

    def test_any_key_going_down_says_the_player_is_there_and_nothing_else_does(self):
        self.assertIsNone(self.button.last_press)
        self.devices.send("event3", EV_ABS, 0, 127)
        self.after(1.0)
        self.assertIsNone(self.button.last_press, "a stick is not a press")
        self.devices.send("event3", EV_KEY, BTN_SOUTH, 1)
        self.after(0.0)
        pressed = self.devices.time
        self.assertEqual(self.button.last_press, pressed)
        self.devices.send("event3", EV_KEY, BTN_SOUTH, 2)
        self.devices.send("event3", EV_KEY, BTN_SOUTH, 0)
        self.after(1.0)
        self.assertEqual(self.button.last_press, pressed, "a repeat or a release is not a new press")
        self.button.unwatch()
        self.assertIsNone(self.button.last_press)

    def test_lost_events_forget_the_hold(self):
        self.devices.send("event3", EV_KEY, BTN_MODE, 1)
        self.assertFalse(self.after(0.5))
        self.devices.send("event3", EV_SYN, SYN_DROPPED, 0)
        self.assertFalse(self.after(5.0), "the button may have been let go among what was lost")

    def test_a_controller_that_goes_away_is_not_holding(self):
        self.devices.send("event3", EV_KEY, BTN_MODE, 1)
        self.assertFalse(self.after(0.5))
        self.devices.remove("event3")
        self.assertFalse(self.after(5.0))
        self.assertFalse(self.devices.is_open("event3"), "and its descriptor is closed")

    def test_a_controller_switched_off_is_not_holding(self):
        self.devices.send("event3", EV_KEY, BTN_MODE, 1)
        self.assertFalse(self.after(0.5))
        os.close(self.devices.writers.pop("event3"))       # the reader meets the end
        self.assertFalse(self.after(5.0))
        self.assertFalse(self.devices.is_open("event3"))

    def test_a_controller_that_appears_during_the_game_is_read(self):
        self.devices.add("event9")
        self.assertFalse(self.after(0.5))
        self.devices.send("event9", EV_KEY, BTN_MODE, 1)
        self.assertFalse(self.after(0.0))
        self.assertTrue(self.after(1.0))


class Watching(unittest.TestCase):
    def setUp(self):
        self.devices = Devices(self)
        self.devices.add("event0")

    def test_nothing_is_opened_until_a_launch_asks(self):
        button = self.devices.button()
        self.assertFalse(button.held())
        self.assertEqual(self.devices.opened, [])

    def test_the_devices_there_are_are_open_once_it_watches(self):
        button = self.devices.button()
        button.watch()
        self.assertEqual(self.devices.opened, ["event0"], "nothing keeps a press for a reader that comes later")
        button.watch()
        self.assertEqual(self.devices.opened, ["event0"], "and once")

    def test_only_event_devices_are_opened(self):
        self.devices.add("js0")
        self.devices.add("mice")
        button = self.devices.button()
        button.watch(); button.held()
        self.assertEqual(self.devices.opened, ["event0"])

    def test_the_devices_are_closed_when_the_dashboard_is_back(self):
        button = self.devices.button()
        button.watch(); button.held()
        self.devices.send("event0", EV_KEY, BTN_MODE, 1)
        button.held()
        button.unwatch()
        self.assertFalse(self.devices.is_open("event0"))
        self.devices.time += 5.0
        self.assertFalse(button.held(), "a hold from the last game is not carried to the next")

    def test_a_device_without_the_button_is_not_asked_again_until_it_is_another(self):
        self.devices.refused.add("event0")
        button = self.devices.button()
        button.watch()
        for _ in range(3):
            button.held()
        self.assertEqual(self.devices.opened, ["event0"])
        self.devices.remove("event0"); button.held()
        self.devices.add("event0"); button.held()
        self.assertEqual(self.devices.opened, ["event0", "event0"])

    def test_a_directory_that_is_not_there_is_no_error(self):
        button = SystemButton(self.devices.root / "absent", clock=lambda: 0.0, opener=self.devices.opener)
        button.watch()
        self.assertFalse(button.held())


class KernelInterface(unittest.TestCase):
    def test_the_request_numbers_are_those_of_linux_input_h(self):
        # _IOC(dir, 'E', nr, size) = dir << 30 | size << 16 | 'E' << 8 | nr,
        # with _IOC_WRITE 1 and _IOC_READ 2 (asm-generic/ioctl.h).
        # EVIOCSMASK is _IOW('E', 0x93, struct input_mask), 16 bytes:
        self.assertEqual(system_button.EVIOCSMASK, (1 << 30) | (16 << 16) | (0x45 << 8) | 0x93)
        # EVIOCSCLOCKID is _IOW('E', 0xa0, int), 4 bytes:
        self.assertEqual(system_button.EVIOCSCLOCKID, (1 << 30) | (4 << 16) | (0x45 << 8) | 0xa0)
        # EVIOCGBIT(EV_KEY, 96) is _IOC(_IOC_READ, 'E', 0x20 + 1, 96):
        self.assertEqual(system_button.eviocgbit(EV_KEY, 96), (2 << 30) | (96 << 16) | (0x45 << 8) | 0x21)

    def test_the_key_bitmap_holds_every_key_code(self):
        # KEY_MAX is 0x2ff (linux/input-event-codes.h): 0x300 bits.
        self.assertEqual(system_button.KEY_BYTES * 8, 0x300)
        self.assertEqual((BTN_MODE, KEY_HOMEPAGE), (0x13c, 172))

    def test_a_device_is_one_with_a_system_button_by_its_key_bitmap(self):
        def bitmap(*codes):
            keys = bytearray(system_button.KEY_BYTES)
            for code in codes:
                keys[code // 8] |= 1 << (code % 8)
            return bytes(keys)
        self.assertTrue(system_button.has_button(bitmap(BTN_SOUTH, BTN_MODE)))
        self.assertTrue(system_button.has_button(bitmap(KEY_HOMEPAGE)))
        self.assertFalse(system_button.has_button(bitmap(BTN_SOUTH, BTN_MODE - 1, BTN_MODE + 1)))
        self.assertFalse(system_button.has_button(b""))

    def test_a_file_that_is_no_input_device_is_not_watched_and_not_left_open(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "event0"
            path.write_bytes(b"")
            before = len(os.listdir("/dev/fd"))
            self.assertIsNone(system_button.open_device(path))
            self.assertIsNone(system_button.open_device(Path(tmp) / "absent"))
            self.assertEqual(len(os.listdir("/dev/fd")), before)


class FakeButton:
    """Its holds are complete at `hold`, on the launcher's clock."""

    def __init__(self):
        self.watching, self.hold = False, None

    def watch(self):
        self.watching = True

    def unwatch(self):
        self.watching = False

    def held(self):
        held, self.hold = self.hold, None
        return held


class InTheLauncher(unittest.TestCase):
    def harness(self, **options):
        h = Harness(game_card(), **options)
        h.m.button = FakeButton()
        return h

    def test_it_is_watched_from_the_launch_until_the_dashboard_is_back(self):
        h = self.harness()
        self.assertFalse(h.m.button.watching)
        h.m.launch(REQUEST)
        self.assertTrue(h.m.button.watching, "from Play on, loading included")
        h.pump(); h.advance(0.5)
        self.assertEqual(h.m.state, "running")
        h.runner.status[h.runner.started[0]] = {"active": False, "finished": True, "result": "success",
                                                "exit_code": 0, "signal": None}
        h.advance(0.5)
        self.assertEqual(h.m.state, "idle")
        self.assertFalse(h.m.button.watching)

    def test_held_while_the_game_is_prepared_it_cancels_and_the_shell_never_stops(self):
        h = self.harness()
        h.auto_stage = False
        h.m.launch(REQUEST)
        h.m.button.hold = h.time
        h.advance(0.5)
        self.assertEqual((h.m.state, h.result()["reason"]), ("idle", "cancelled"))
        self.assertNotIn("stop", h.shell.log)
        self.assertEqual(h.runner.started, [])

    def test_a_press_right_after_the_acceptance_cancels_whenever_the_launcher_first_looks(self):
        for first_look in (0.01, 0.5, 0.7, 1.1, 3.0):
            with self.subTest(first_look=first_look):
                h, devices = Harness(game_card()), Devices(self)
                h.auto_stage = False
                devices.add("event1")
                h.m.button = devices.button()
                self.assertTrue(h.m.launch(REQUEST)["accepted"])
                accepted = devices.time = h.time
                # Down 18 ms after the acceptance and up at 1.22 s; a look every half second.
                steps = [(0.018, 1), (1.22, 0)] + [(first_look + tick / 2, None) for tick in range(4)]
                for at, value in sorted(steps, key=lambda step: step[0]):
                    devices.time = accepted + at
                    if value is None:
                        h.advance(devices.time - h.time)
                    elif devices.is_open("event1"):     # the kernel keeps nothing for a reader that is not there
                        devices.send("event1", EV_KEY, KEY_HOMEPAGE, value)
                self.assertEqual((h.m.state, (h.result() or {}).get("reason")), ("idle", "cancelled"))
                self.assertEqual(h.runner.started, [])

    def test_held_while_the_game_starts_it_cancels_and_the_unit_is_stopped(self):
        h = self.harness()
        h.m.launch(REQUEST); h.pump()
        self.assertEqual(h.m.state, "starting")
        h.m.button.hold = h.time
        h.advance(0.5)
        self.assertEqual((h.m.state, h.result()["reason"]), ("stopping", "cancelled"))
        self.assertEqual(h.runner.stopped, h.runner.started)

    def test_held_while_the_game_runs_it_closes_the_game(self):
        h = self.harness()
        h.m.launch(REQUEST); h.pump(); h.advance(0.5)
        self.assertEqual(h.m.state, "running")
        h.m.button.hold = h.time
        h.advance(0.5)
        self.assertEqual((h.m.state, h.result()["reason"]), ("stopping", "closed_by_player"))
        self.assertEqual(h.runner.stopped, h.runner.started)
        h.runner.status[h.runner.started[0]] = {"active": False, "finished": True, "result": "success",
                                                "exit_code": None, "signal": 15}
        h.advance(0.5)
        self.assertEqual((h.m.state, h.result()["reason"]), ("idle", "closed_by_player"),
                         "the signal that stopped it is not told as a crash")
        self.assertEqual(h.shell.log[-1], "start")

    def test_held_once_the_game_is_being_stopped_it_changes_nothing(self):
        h = self.harness()
        h.m.launch(REQUEST); h.pump(); h.advance(0.5)
        h.cards.connected = False; h.m.reader_disconnected()
        h.advance(6.0)
        self.assertEqual((h.m.state, h.result()["reason"]), ("stopping", "reader_lost"))
        h.m.button.hold = h.time
        h.advance(0.5)
        self.assertEqual(h.result()["reason"], "reader_lost")

    def test_a_launcher_without_the_reader_still_launches(self):
        h = Harness(game_card())
        self.assertIsNone(h.m.button)
        h.m.launch(REQUEST); h.pump(); h.advance(0.5)
        self.assertEqual(h.m.state, "running")


class Installed(unittest.TestCase):
    def test_the_launcher_may_read_the_input_devices_and_only_read_them(self):
        service = unit_file("mun-launchd.service")["Service"]
        self.assertIn(("DevicePolicy", "closed"), service)
        self.assertIn(("DeviceAllow", "char-input r"), service)
        allowed = [value for key, value in service if key == "DeviceAllow" and "input" in value]
        self.assertEqual(allowed, ["char-input r"], "never written to")

    def test_the_module_is_installed_beside_the_launcher(self):
        with tempfile.TemporaryDirectory() as dest:
            source = ROOT / "services" / "mun-launchd"
            subprocess.run(["sh", str(source / "deploy" / "stage.sh"), str(source), dest], check=True,
                           capture_output=True)
            self.assertTrue((Path(dest) / "opt/mun/launchd/system_button.py").is_file())


if __name__ == "__main__":
    unittest.main()

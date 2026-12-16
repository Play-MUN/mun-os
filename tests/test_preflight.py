"""What refuses a launch while the dashboard is still on screen (preflight.py)."""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "mun-launchd"))
sys.path.insert(0, str(ROOT / "tests"))

import preflight  # noqa: E402
from preflight import CRITICAL_MARGIN  # noqa: E402
from test_launchd import Harness, game_card  # noqa: E402

REQUEST = {"slot": "c1", "serial": "NPT-game", "version": "0.1.0"}


class Sysfs:
    """The two directories the checks read, built as the kernel lays them out."""

    def __init__(self, case: unittest.TestCase):
        tmp = tempfile.TemporaryDirectory()
        case.addCleanup(tmp.cleanup)
        self.drm, self.thermal = Path(tmp.name) / "drm", Path(tmp.name) / "thermal"
        self.drm.mkdir()
        self.thermal.mkdir()
        self.zones = 0

    def connector(self, name: str, status: str) -> None:
        (self.drm / name).mkdir()
        (self.drm / name / "status").write_text(status + "\n")

    def zone(self, name: str, temp, trips=()) -> Path:
        """A thermal zone: its type, its reading (None: one that cannot be
        read) and its trip points as (type, millidegrees)."""
        zone = self.thermal / f"thermal_zone{self.zones}"
        self.zones += 1
        zone.mkdir()
        (zone / "type").write_text(name + "\n")
        if temp is not None:
            (zone / "temp").write_text(f"{temp}\n")
        for index, (kind, value) in enumerate(trips):
            (zone / f"trip_point_{index}_type").write_text(kind + "\n")
            (zone / f"trip_point_{index}_temp").write_text(f"{value}\n")
        return zone

    def refusal(self):
        return preflight.refusal(self.drm, self.thermal)


class TheDisplay(unittest.TestCase):
    def setUp(self):
        self.sys = Sysfs(self)

    def test_a_connected_display_refuses_nothing(self):
        self.sys.connector("card0-HDMI-A-1", "connected")
        self.assertIs(preflight.display_connected(self.sys.drm), True)
        self.assertIsNone(self.sys.refusal())

    def test_no_display_plugged_in_refuses_the_launch(self):
        self.sys.connector("card0-HDMI-A-1", "disconnected")
        self.assertIs(preflight.display_connected(self.sys.drm), False)
        self.assertEqual(self.sys.refusal()["code"], "no_display")

    def test_one_connected_among_several_is_enough(self):
        self.sys.connector("card0-DP-1", "disconnected")
        self.sys.connector("card0-HDMI-A-1", "connected")
        self.assertIs(preflight.display_connected(self.sys.drm), True)

    def test_a_connector_the_kernel_knows_nothing_of_does_not_refuse(self):
        # As the Q6A's writeback connector reads beside its HDMI one.
        self.sys.connector("card0-Writeback-1", "unknown")
        self.assertIsNone(preflight.display_connected(self.sys.drm))
        self.assertIsNone(self.sys.refusal())

    def test_an_unknown_connector_does_not_hide_a_disconnected_one(self):
        self.sys.connector("card0-HDMI-A-1", "disconnected")
        self.sys.connector("card0-Writeback-1", "unknown")
        self.assertIs(preflight.display_connected(self.sys.drm), False)

    def test_a_card_with_no_connectors_to_read_does_not_refuse(self):
        (self.sys.drm / "card0").mkdir()
        (self.sys.drm / "version").write_text("drm 1.1.0\n")
        self.assertIsNone(preflight.display_connected(self.sys.drm))
        self.assertIsNone(preflight.display_connected(self.sys.drm / "absent"))
        self.assertIsNone(self.sys.refusal())


class TheTemperature(unittest.TestCase):
    def setUp(self):
        self.sys = Sysfs(self)
        self.sys.connector("card0-HDMI-A-1", "connected")

    def test_the_limit_is_the_hot_trip(self):
        zone = self.sys.zone("ddr-thermal", 40000, [("hot", 90000), ("critical", 110000)])
        # hot 90000; critical 110000 - margin 10000 = 100000; the lower is 90000.
        self.assertEqual(preflight.zone_limit(zone), 90000)

    def test_without_a_hot_trip_the_limit_is_the_margin_below_critical(self):
        zone = self.sys.zone("cpu0-thermal", 40000, [("passive", 90000), ("passive", 95000), ("critical", 110000)])
        self.assertEqual(preflight.zone_limit(zone), 110000 - CRITICAL_MARGIN)

    def test_the_lower_of_the_two_when_critical_is_close_to_hot(self):
        zone = self.sys.zone("near", 40000, [("hot", 105000), ("critical", 110000)])
        # critical 110000 - 10000 = 100000 is under the hot trip, 105000.
        self.assertEqual(preflight.zone_limit(zone), 110000 - CRITICAL_MARGIN)

    def test_the_kernels_throttling_trips_are_not_limits(self):
        zone = self.sys.zone("throttled", 96000, [("passive", 90000), ("active", 95000)])
        self.assertIsNone(preflight.zone_limit(zone))
        self.assertIsNone(self.sys.refusal())

    def test_a_zone_at_its_limit_refuses_the_launch_and_names_itself(self):
        self.sys.zone("cpu0-thermal", 41000, [("passive", 90000), ("critical", 110000)])
        self.sys.zone("ddr-thermal", 90000, [("hot", 90000), ("critical", 110000)])
        refused = self.sys.refusal()
        self.assertEqual(refused["code"], "too_hot")
        self.assertIn("ddr-thermal", refused["detail"])
        self.assertIn("90.0", refused["detail"])

    def test_just_under_its_limit_refuses_nothing(self):
        self.sys.zone("ddr-thermal", 89999, [("hot", 90000), ("critical", 110000)])
        self.assertIsNone(self.sys.refusal())

    def test_the_zone_furthest_over_its_limit_is_the_one_named(self):
        self.sys.zone("ddr-thermal", 91000, [("hot", 90000)])          # 1 K over
        self.sys.zone("cpu0-thermal", 104000, [("critical", 110000)])  # 4 K over 100000
        self.assertEqual(preflight.too_hot(self.sys.thermal), ("cpu0-thermal", 104000, 100000))

    def test_a_zone_without_trip_points_is_not_an_input_however_hot_it_reads(self):
        self.sys.zone("ufs-thermal", 140000)
        self.assertIsNone(preflight.too_hot(self.sys.thermal))
        self.assertIsNone(self.sys.refusal())

    def test_a_zone_that_cannot_be_read_is_skipped(self):
        self.sys.zone("silent", None, [("hot", 90000)])
        zone = self.sys.zone("garbled", 40000, [("hot", 90000)])
        (zone / "temp").write_text("not a number\n")
        self.assertIsNone(self.sys.refusal())

    def test_the_zones_read_on_a_radxa_dragon_q6a_in_its_menu_refuse_nothing(self):
        """Readings and trip points taken from the board on 2026-12-14, at
        its dashboard: one zone of each shape it has."""
        self.sys.zone("aoss0-thermal", 39300, [("hot", 90000), ("critical", 110000)])
        self.sys.zone("cpu0-thermal", 40100, [("passive", 90000), ("passive", 95000), ("critical", 110000)])
        self.sys.zone("gpuss0-thermal", 38700, [("passive", 95000), ("passive", 100000), ("passive", 105000),
                                                ("critical", 110000)])
        self.sys.zone("pm8350c-thermal", 37000, [("passive", 95000), ("critical", 115000)])
        self.sys.zone("pm7250b-thermal", 40182, [("passive", 95000), ("hot", 115000), ("critical", 145000)])
        self.sys.zone("xo-thermal", 38102)
        self.sys.zone("ufs-thermal", 74154)
        limits = {(z / "type").read_text().strip(): preflight.zone_limit(z)
                  for z in sorted(self.sys.thermal.iterdir())}
        self.assertEqual(limits, {"aoss0-thermal": 90000, "cpu0-thermal": 100000, "gpuss0-thermal": 100000,
                                  "pm8350c-thermal": 105000, "pm7250b-thermal": 115000,
                                  "xo-thermal": None, "ufs-thermal": None})
        self.assertIsNone(self.sys.refusal())


class InTheLauncher(unittest.TestCase):
    def test_a_refusal_is_answered_before_anything_is_prepared_or_stopped(self):
        h = Harness(game_card())
        asked = []
        h.m.preflight = lambda: asked.append(1) or {"code": "no_display", "message": "No hay ninguna pantalla conectada a la consola"}
        answer = h.m.launch(REQUEST)
        h.pump()
        self.assertEqual(asked, [1])
        self.assertFalse(answer["accepted"])
        self.assertEqual(answer["error"]["code"], "no_display")
        self.assertEqual(h.m.state, "idle")
        self.assertIsNone(h.m.session)
        self.assertEqual(h.stage_requests, [], "nothing was copied")
        self.assertEqual(h.shell.log, [], "the dashboard never left the screen")
        self.assertIsNone(h.result(), "a refusal is an answer, not a session's result")

    def test_a_launch_nothing_refuses_goes_on_as_before(self):
        h = Harness(game_card())
        h.m.preflight = lambda: None
        self.assertTrue(h.m.launch(REQUEST)["accepted"])
        h.pump()
        self.assertEqual(h.m.state, "starting")
        self.assertEqual(h.shell.log[:1], ["stop"])

    def test_a_card_that_cannot_be_played_is_refused_for_that_first(self):
        h = Harness()
        asked = []
        h.m.preflight = lambda: asked.append(1) or {"code": "too_hot", "message": "x"}
        self.assertEqual(h.m.launch(REQUEST)["error"]["code"], "card_mismatch")
        self.assertEqual(asked, [], "the console's state is not read for a launch that could not be")

    def test_the_next_launch_is_asked_again(self):
        h = Harness(game_card())
        answers = [{"code": "too_hot", "message": "x"}, None]
        h.m.preflight = lambda: answers.pop(0)
        self.assertFalse(h.m.launch(REQUEST)["accepted"])
        self.assertTrue(h.m.launch(REQUEST)["accepted"])


class Installed(unittest.TestCase):
    def test_the_module_is_installed_beside_the_launcher(self):
        with tempfile.TemporaryDirectory() as dest:
            source = ROOT / "services" / "mun-launchd"
            subprocess.run(["sh", str(source / "deploy" / "stage.sh"), str(source), dest], check=True,
                           capture_output=True)
            self.assertTrue((Path(dest) / "opt/mun/launchd/preflight.py").is_file())

    def test_the_running_launcher_reads_the_real_checks(self):
        source = (ROOT / "services/mun-launchd/launchd.py").read_text(encoding="utf-8")
        self.assertIn("manager.preflight = preflight.refusal", source)


if __name__ == "__main__":
    unittest.main()

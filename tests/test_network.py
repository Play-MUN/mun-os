"""mun-network (services/mun-network/network.py): the console's Wi-Fi as the
shell asks for it, against a stand-in wpa_supplicant that answers on a
control socket as the real one does and sends its events. The helper runs
as a process, as sudo runs it; systemctl and wpa_supplicant are stand-ins
that record how they were called. Any host with Python 3 and UNIX sockets.
"""
import json
import os
import socket
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / "services" / "mun-network" / "network.py"
SUDOERS = ROOT / "services" / "mun-shell" / "deploy" / "mun-shell.sudoers"


def escaped(ssid: bytes) -> str:
    """An SSID as wpa_supplicant prints it (printf_encode)."""
    out = []
    for byte in ssid:
        if byte == 0x5C:
            out.append("\\\\")
        elif byte == 0x22:
            out.append('\\"')
        elif 0x20 <= byte <= 0x7E:
            out.append(chr(byte))
        else:
            out.append(f"\\x{byte:02x}")
    return "".join(out)


class Supplicant(threading.Thread):
    """A stand-in wpa_supplicant: networks chosen, a scan's results, and what
    a choice leads to (`on_select`: "connected", "wrong" or "silent")."""

    def __init__(self, path: Path):
        super().__init__(daemon=True)
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 65536)
        self.sock.bind(str(path))
        self.commands = []
        self.attached = []
        self.networks = {}       # id -> {"ssid": bytes, "current": bool}
        self.scan = []           # (ssid bytes, signal, flags)
        self.joined = None       # ssid bytes
        self.on_select = "connected"
        self.next_id = 0
        self.stopping = False

    def add(self, ssid: bytes, current=False) -> int:
        number = self.next_id
        self.next_id += 1
        self.networks[number] = {"ssid": ssid, "current": current}
        if current:
            self.joined = ssid
        return number

    def emit(self, event: str):
        for address in self.attached:
            self.sock.sendto(f"<2>{event}".encode(), address)

    def answer(self, command: str):
        words = command.split(" ")
        if command == "ATTACH":
            return "OK\n", None
        if command == "SCAN":
            return "OK\n", "CTRL-EVENT-SCAN-RESULTS "
        if command == "SCAN_RESULTS":
            lines = ["bssid / frequency / signal level / flags / ssid"]
            for index, (ssid, signal, flags) in enumerate(self.scan):
                lines.append(f"02:00:00:00:00:{index:02x}\t2412\t{signal}\t{flags}\t{escaped(ssid)}")
            return "\n".join(lines) + "\n", None
        if command == "LIST_NETWORKS":
            lines = ["network id / ssid / bssid / flags"]
            for number, network in sorted(self.networks.items()):
                lines.append(f"{number}\t{escaped(network['ssid'])}\tany\t{'[CURRENT]' if network['current'] else ''}")
            return "\n".join(lines) + "\n", None
        if command == "STATUS":
            if self.joined is None:
                return "wpa_state=DISCONNECTED\n", None
            return f"bssid=02:00:00:00:00:01\nssid={escaped(self.joined)}\nwpa_state=COMPLETED\n", None
        if command == "ADD_NETWORK":
            return f"{self.add(b'')}\n", None
        if words[0] == "SET_NETWORK" and words[2] == "ssid":
            self.networks[int(words[1])]["ssid"] = bytes.fromhex(words[3])
            return "OK\n", None
        if words[0] == "REMOVE_NETWORK":
            self.networks.pop(int(words[1]), None)
            return "OK\n", None
        if words[0] == "SELECT_NETWORK":
            chosen = self.networks[int(words[1])]
            if self.on_select == "connected":
                self.joined = chosen["ssid"]
                return "OK\n", "CTRL-EVENT-CONNECTED - Connection to 02:00:00:00:00:01 completed [id=0 id_str=]"
            if self.on_select == "wrong":
                return "OK\n", (f'CTRL-EVENT-SSID-TEMP-DISABLED id={words[1]} ssid="{escaped(chosen["ssid"])}" '
                                "auth_failures=1 duration=10 reason=WRONG_KEY")
            return "OK\n", None
        if words[0] in ("SET_NETWORK", "ENABLE_NETWORK", "SAVE_CONFIG", "DETACH"):
            return "OK\n", None
        return "UNKNOWN COMMAND\n", None

    def run(self):
        while not self.stopping:
            try:
                data, address = self.sock.recvfrom(65536)
            except OSError:
                return
            command = data.decode()
            self.commands.append(command)
            if command == "ATTACH":
                self.attached.append(address)
            reply, event = self.answer(command)
            self.sock.sendto(reply.encode(), address)
            if event:
                self.emit(event)

    def stop(self):
        self.stopping = True
        self.sock.close()


class NetworkHelperTest(unittest.TestCase):
    def setUp(self):
        # A short path: a UNIX socket's name has about a hundred bytes.
        self.dir = tempfile.mkdtemp(prefix="mn-", dir="/tmp")
        root = Path(self.dir)
        self.ctrl = root / "ctrl"
        self.net = root / "net"
        self.state = root / "state"
        self.ctrl.mkdir()
        (self.net / "eth0").mkdir(parents=True)
        self.calls = root / "calls.log"
        stand_in = root / "stand-in"
        stand_in.write_text(f"#!/bin/sh\nprintf '%s\\n' \"$0 $*\" >> '{self.calls}'\n")
        stand_in.chmod(0o755)
        (root / "systemctl").symlink_to(stand_in)
        (root / "wpa_supplicant").symlink_to(stand_in)
        (root / "networkctl").symlink_to(stand_in)
        # The player has allowed the console to connect (the welcome), as
        # every case assumes but those about that answer itself.
        self.internet = root / "internet"
        self.internet.mkdir(mode=0o700)
        (self.internet / "allowed").touch()
        self.networkd = root / "networkd"
        default = root / "wifi-default.conf"
        default.write_text("ctrl_interface=DIR=/run/wpa_supplicant GROUP=root\nupdate_config=1\n")
        self.env = dict(os.environ, MUN_NETWORK_CTRL_DIR=str(self.ctrl), MUN_NETWORK_SYS_NET=str(self.net),
                        MUN_NETWORK_SYSTEMCTL=str(root / "systemctl"), MUN_NETWORK_STATE_DIR=str(self.state),
                        MUN_NETWORK_DEFAULT_CONFIG=str(default), MUN_NETWORK_WPA_SUPPLICANT=str(root / "wpa_supplicant"),
                        MUN_NETWORK_SCAN_WAIT="2", MUN_NETWORK_CONNECT_WAIT="1", MUN_NETWORK_RADIO_WAIT="0.6",
                        MUN_NETWORK_INTERNET_DIR=str(self.internet), MUN_NETWORK_NETWORKD_RUN=str(self.networkd),
                        MUN_NETWORK_NETWORKCTL=str(root / "networkctl"), TMPDIR=self.dir)
        self.supplicant = None

    def tearDown(self):
        if self.supplicant:
            self.supplicant.stop()
        subprocess.run(["rm", "-rf", self.dir], check=False)

    def radio(self, running=True):
        (self.net / "wlan0").mkdir(exist_ok=True)
        (self.net / "wlan0" / "phy80211").mkdir(exist_ok=True)
        if running:
            self.supplicant = Supplicant(self.ctrl / "wlan0")
            self.supplicant.start()
        return self.supplicant

    def run_helper(self, *words, request=None, umask=None):
        # `umask`: as the unit running the helper sets it (UMask=).
        done = subprocess.run([sys.executable, str(HELPER), *words], env=self.env, capture_output=True, text=True,
                              input=json.dumps(request) if isinstance(request, dict) else request, timeout=20,
                              preexec_fn=(lambda: os.umask(umask)) if umask is not None else None)
        return done.returncode, done.stdout, done.stderr

    def calls_made(self):
        return [line.split(" ", 1)[1] for line in self.calls.read_text().splitlines()] if self.calls.exists() else []

    # ------------------------------------------------------------- state

    def test_without_a_radio_it_says_so(self):
        code, out, _ = self.run_helper("state")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out), {"radio": False, "interface": "", "on": True, "running": False,
                                           "ssid": "", "name": "", "saved": [], "internet": True})
        code, _, err = self.run_helper("scan")
        self.assertEqual(code, 69, err)

    def test_a_radio_without_its_supplicant_is_wifi_off(self):
        self.radio(running=False)
        (self.state).mkdir()
        (self.state / "off").touch()
        code, out, _ = self.run_helper("state")
        state = json.loads(out)
        self.assertEqual((code, state["radio"], state["on"], state["running"]), (0, True, False, False))
        code, _, err = self.run_helper("connect", request={"ssid": b"Home".hex()})
        self.assertEqual(code, 69, err)

    def test_the_network_joined_and_the_ones_chosen(self):
        supplicant = self.radio()
        supplicant.add("Café ☕".encode(), current=True)
        supplicant.add(b"Back\\room")
        code, out, _ = self.run_helper("state")
        state = json.loads(out)
        self.assertEqual(code, 0)
        self.assertEqual((state["ssid"], state["name"]), ("Café ☕".encode().hex(), "Café ☕"))
        self.assertEqual([n["name"] for n in state["saved"]], ["Café ☕", "Back\\room"])

    # -------------------------------------------------------------- scan

    def test_a_scan_lists_each_network_once_at_its_strongest(self):
        supplicant = self.radio()
        supplicant.add(b"Home", current=True)
        supplicant.scan = [(b"Cafe", -70, "[WPA2-PSK-CCMP][ESS]"), (b"Cafe", -50, "[WPA2-PSK-CCMP][ESS]"),
                           (b"Home", -80, "[RSN-SAE-CCMP][ESS]"), (b"", -40, "[ESS]"), (b"\x00\x00", -40, "[ESS]"),
                           (b"Office", -60, "[WPA2-EAP-CCMP][ESS]"), (b"Lobby", -65, "[ESS]"),
                           (b"Tab\there", -90, "[WEP][ESS]")]
        code, out, err = self.run_helper("scan")
        self.assertEqual(code, 0, err)
        networks = json.loads(out)
        self.assertEqual([n["name"] for n in networks], ["Home", "Cafe", "Office", "Lobby", "Tab�here"],
                         "the one joined first, then by signal; hidden ones left out")
        self.assertEqual([n["security"] for n in networks], ["sae", "psk", "enterprise", "open", "wep"])
        self.assertEqual(networks[1]["signal"], -50)
        self.assertEqual([(n["saved"], n["current"]) for n in networks[:2]], [(True, True), (False, False)])
        self.assertEqual(networks[4]["ssid"], b"Tab\there".hex(), "the bytes themselves, a tab included")
        self.assertIn("SCAN", supplicant.commands)

    # ----------------------------------------------------------- connect

    def test_joining_a_new_network_keeps_it_and_never_prints_the_passphrase(self):
        supplicant = self.radio()
        supplicant.scan = [(b"Cafe", -50, "[WPA2-PSK-CCMP][ESS]")]
        passphrase = 'a "quoted" pass phrase'
        code, out, err = self.run_helper("connect", request={"ssid": b"Cafe".hex(), "passphrase": passphrase})
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out), {"ssid": b"Cafe".hex(), "name": "Cafe", "connected": True})
        self.assertNotIn(passphrase, out + err)
        sent = supplicant.commands
        self.assertIn(f"SET_NETWORK 0 ssid {b'Cafe'.hex()}", sent)
        self.assertIn("SET_NETWORK 0 key_mgmt WPA-PSK WPA-PSK-SHA256 SAE", sent)
        self.assertIn(f'SET_NETWORK 0 psk "{passphrase}"', sent)
        self.assertLess(sent.index("SELECT_NETWORK 0"), sent.index("ENABLE_NETWORK all"))
        self.assertEqual(sent[-1], "SAVE_CONFIG")
        self.assertEqual([n["ssid"] for n in supplicant.networks.values()], [b"Cafe"])

    def test_a_refused_passphrase_leaves_nothing_chosen(self):
        supplicant = self.radio()
        supplicant.scan = [(b"Cafe", -50, "[WPA2-PSK-CCMP][ESS]")]
        supplicant.on_select = "wrong"
        code, _, err = self.run_helper("connect", request={"ssid": b"Cafe".hex(), "passphrase": "not the one"})
        self.assertEqual(code, 66, err)
        self.assertEqual(supplicant.networks, {})
        self.assertNotIn("SAVE_CONFIG", supplicant.commands)
        self.assertEqual(supplicant.commands[-1], "ENABLE_NETWORK all", "the networks chosen before may be joined again")

    def test_a_network_not_reached_in_time_is_not_kept(self):
        supplicant = self.radio()
        supplicant.on_select = "silent"
        code, _, err = self.run_helper("connect", request={"ssid": b"Far".hex(), "passphrase": "12345678"})
        self.assertEqual(code, 67, err)
        self.assertEqual(supplicant.networks, {})
        self.assertNotIn("SAVE_CONFIG", supplicant.commands)

    def refused_while_configuring(self, refused):
        """A step of a new network's configuration refused by wpa_supplicant:
        the attempt fails as the service's, and the networks chosen before
        are exactly what stays, all of them enabled again, nothing saved."""
        supplicant = self.radio()
        home = supplicant.add(b"Home", current=True)
        supplicant.scan = [(b"Cafe", -50, "[WPA2-PSK-CCMP][ESS]")]
        ordinary = supplicant.answer

        def answer(command):
            words = command.split(" ")
            if words[0] == refused or (words[0] == "SET_NETWORK" and words[2] == refused):
                return "FAIL\n", None
            return ordinary(command)
        supplicant.answer = answer
        code, _, err = self.run_helper("connect", request={"ssid": b"Cafe".hex(), "passphrase": "the right one"})
        self.assertEqual(code, 70, err)
        self.assertEqual([(number, n["ssid"]) for number, n in supplicant.networks.items()], [(home, b"Home")])
        self.assertEqual(supplicant.commands[-1], "ENABLE_NETWORK all", "the networks chosen before may be joined again")
        self.assertNotIn("SAVE_CONFIG", supplicant.commands)
        code, out, err = self.run_helper("state")
        self.assertEqual([n["name"] for n in json.loads(out)["saved"]], ["Home"], err)

    def test_a_key_management_refused_keeps_only_the_networks_chosen_before(self):
        self.refused_while_configuring("key_mgmt")

    def test_management_frame_protection_refused_keeps_only_the_networks_chosen_before(self):
        self.refused_while_configuring("ieee80211w")

    def test_a_passphrase_refused_by_the_service_keeps_only_the_networks_chosen_before(self):
        self.refused_while_configuring("psk")

    def test_a_selection_refused_keeps_only_the_networks_chosen_before(self):
        self.refused_while_configuring("SELECT_NETWORK")

    def test_an_add_wpa_supplicant_refuses_is_a_failure_of_the_service(self):
        supplicant = self.radio()
        supplicant.add(b"Home")
        supplicant.scan = [(b"Cafe", -50, "[WPA2-PSK-CCMP][ESS]")]
        ordinary = supplicant.answer
        supplicant.answer = lambda command: ("FAIL\n", None) if command == "ADD_NETWORK" else ordinary(command)
        code, _, err = self.run_helper("connect", request={"ssid": b"Cafe".hex(), "passphrase": "the right one"})
        self.assertEqual(code, 70, err)
        self.assertEqual([n["ssid"] for n in supplicant.networks.values()], [b"Home"])
        self.assertNotIn("SET_NETWORK", " ".join(supplicant.commands))

    def test_a_network_chosen_before_is_joined_without_its_passphrase(self):
        supplicant = self.radio()
        number = supplicant.add(b"Home")
        supplicant.scan = [(b"Home", -50, "[WPA2-PSK-CCMP][ESS]")]
        code, _, err = self.run_helper("connect", request={"ssid": b"Home".hex()})
        self.assertEqual(code, 0, err)
        self.assertNotIn("ADD_NETWORK", supplicant.commands)
        self.assertIn(f"SELECT_NETWORK {number}", supplicant.commands)

    def test_a_new_passphrase_replaces_the_old_choice_once_it_works(self):
        supplicant = self.radio()
        supplicant.add(b"Home")
        supplicant.scan = [(b"Home", -50, "[WPA2-PSK-CCMP][ESS]")]
        code, _, err = self.run_helper("connect", request={"ssid": b"Home".hex(), "passphrase": "the new one"})
        self.assertEqual(code, 0, err)
        self.assertEqual(list(supplicant.networks), [1], "the old entry removed, the new one kept")
        self.assertIn("REMOVE_NETWORK 0", supplicant.commands)

    def test_an_open_network_needs_no_passphrase(self):
        supplicant = self.radio()
        supplicant.scan = [(b"Lobby", -60, "[ESS]")]
        code, _, err = self.run_helper("connect", request={"ssid": b"Lobby".hex()})
        self.assertEqual(code, 0, err)
        self.assertIn("SET_NETWORK 0 key_mgmt NONE", supplicant.commands)

    def test_what_the_console_cannot_join_is_refused_before_anything_is_added(self):
        supplicant = self.radio()
        supplicant.scan = [(b"Office", -60, "[WPA2-EAP-CCMP][ESS]"), (b"Old", -60, "[WEP][ESS]"),
                           (b"Cafe", -60, "[WPA2-PSK-CCMP][ESS]")]
        for ssid, passphrase, code_wanted in ((b"Office", "12345678", 65), (b"Old", "12345678", 65), (b"Cafe", None, 64)):
            request = {"ssid": ssid.hex()} if passphrase is None else {"ssid": ssid.hex(), "passphrase": passphrase}
            code, _, err = self.run_helper("connect", request=request)
            self.assertEqual(code, code_wanted, (ssid, err))
        self.assertNotIn("ADD_NETWORK", supplicant.commands)

    def test_requests_not_in_their_form_are_refused_before_wpa_supplicant_hears_them(self):
        supplicant = self.radio()
        for request in ("not json", json.dumps([1]), json.dumps({"ssid": "Cafe"}), json.dumps({"ssid": "00" * 33}),
                        json.dumps({"ssid": "ab", "passphrase": "short"}), json.dumps({"ssid": "ab", "passphrase": "x" * 64}),
                        json.dumps({"ssid": "ab", "passphrase": "contraseña-larga"}),
                        json.dumps({"ssid": "ab", "passphrase": "new\nline!"}),
                        json.dumps({"ssid": "ab", "extra": 1}), "{" + " " * 5000 + "}"):
            code, _, err = self.run_helper("connect", request=request)
            self.assertEqual(code, 64, (request[:40], err))
        self.assertEqual(supplicant.commands, [])
        for words in (["connect", "now"], ["wifi"], ["wifi", "maybe"], ["state", "all"], ["reboot"], []):
            self.assertEqual(self.run_helper(*words)[0], 64, words)

    # ------------------------------------------------------------ forget

    def test_forgetting_removes_every_entry_of_the_network_and_saves(self):
        supplicant = self.radio()
        supplicant.add(b"Home", current=True)
        supplicant.add(b"Cafe")
        supplicant.add(b"Home")
        code, out, err = self.run_helper("forget", request={"ssid": b"Home".hex()})
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["forgotten"], 2)
        self.assertEqual([n["ssid"] for n in supplicant.networks.values()], [b"Cafe"])
        self.assertEqual(supplicant.commands[-1], "SAVE_CONFIG")
        code, out, _ = self.run_helper("forget", request={"ssid": b"Nowhere".hex()})
        self.assertEqual((code, json.loads(out)["forgotten"]), (0, 0))

    # ------------------------------------------------------ Wi-Fi on, off

    def test_wifi_on_and_off_go_through_the_switch_unit(self):
        self.assertEqual(self.run_helper("wifi", "off")[0], 0)
        self.assertEqual(self.run_helper("wifi", "on")[0], 0)
        self.assertEqual(self.calls_made(), ["start mun-wifi-switch@off.service", "start mun-wifi-switch@on.service"])

    def test_the_switch_keeps_the_choice_and_acts_on_it(self):
        self.assertEqual(self.run_helper("switch", "off")[0], 0)
        self.assertTrue((self.state / "off").exists())
        self.assertEqual(stat.S_IMODE(self.state.stat().st_mode), 0o700)
        self.assertEqual(self.run_helper("switch", "on")[0], 0)
        self.assertFalse((self.state / "off").exists())
        self.assertEqual(self.calls_made(), ["stop mun-wifi.service", "start mun-wifi.service"])

    # ------------------------------------------- the player's leave to connect

    def wired(self, name="eth0"):
        (self.net / name).mkdir(exist_ok=True)
        (self.net / name / "type").write_text("1\n")

    def test_without_the_players_leave_nothing_joins_and_wifi_stays_off(self):
        (self.internet / "allowed").unlink()
        code, out, _ = self.run_helper("state")
        self.assertEqual((code, json.loads(out)["internet"]), (0, False))
        self.radio()
        self.assertEqual(self.run_helper("wifi", "on")[0], 69)
        self.assertEqual(self.run_helper("connect", request={"ssid": b"Home".hex(), "passphrase": "correct horse"})[0], 69)
        self.assertEqual(self.supplicant.networks, {})
        self.assertEqual(self.run_helper("wifi", "off")[0], 0)
        self.assertEqual(self.calls_made(), ["start mun-wifi-switch@off.service"])

    def test_internet_on_and_off_go_through_their_switch_unit(self):
        code, out, _ = self.run_helper("internet", "off")
        self.assertEqual((code, json.loads(out)), (0, {"internet": False}))
        self.assertEqual(self.run_helper("internet", "on")[0], 0)
        self.assertEqual(self.calls_made(), ["start mun-internet-switch@off.service", "start mun-internet-switch@on.service"])

    def test_the_internet_switch_keeps_the_answer_and_acts_on_it(self):
        self.wired()
        self.radio(running=False)
        dropin = self.networkd / "20-mun-wired.network.d" / "50-mun-internet.conf"
        self.assertEqual(self.run_helper("internet-switch", "off")[0], 0)
        self.assertFalse((self.internet / "allowed").exists())
        self.assertFalse(dropin.exists())
        self.assertEqual(self.calls_made(), ["reload", "down eth0", "stop mun-wifi.service"])
        self.calls.unlink()
        self.assertEqual(self.run_helper("internet-switch", "on")[0], 0)
        self.assertEqual(stat.S_IMODE((self.internet / "allowed").stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.internet.stat().st_mode), 0o700)
        self.assertIn("ActivationPolicy=up", dropin.read_text())
        self.assertEqual(self.calls_made(), ["reload", "up eth0", "start mun-wifi.service"])

    def test_the_answer_yes_leaves_wifi_off_if_the_player_turned_it_off(self):
        self.wired()
        self.state.mkdir(mode=0o700)
        (self.state / "off").touch()
        self.assertEqual(self.run_helper("internet-switch", "on")[0], 0)
        self.assertEqual(self.calls_made(), ["reload", "up eth0"])

    def test_the_wired_drop_in_can_be_read_by_networkd_under_the_units_umask(self):
        # systemd-networkd reads the drop-in as its own user; the switch and boot units run with UMask=0077.
        self.wired()
        dropin = self.networkd / "20-mun-wired.network.d" / "50-mun-internet.conf"
        for words in (("internet-switch", "on"), ("internet-boot",)):
            with self.subTest(words=words):
                shutil.rmtree(self.networkd, ignore_errors=True)
                self.assertEqual(self.run_helper(*words, umask=0o077)[0], 0)
                modes = [stat.S_IMODE(path.stat().st_mode) for path in (self.networkd, dropin.parent, dropin)]
                self.assertEqual(modes, [0o755, 0o755, 0o644])

    def test_at_boot_the_wired_links_come_up_only_with_the_answer(self):
        dropin = self.networkd / "20-mun-wired.network.d" / "50-mun-internet.conf"
        code, out, _ = self.run_helper("internet-boot")
        self.assertEqual((code, "may connect" in out, dropin.exists()), (0, True, True))
        (self.internet / "allowed").unlink()
        code, out, _ = self.run_helper("internet-boot")
        self.assertEqual((code, "may not connect" in out, dropin.exists()), (0, True, False))
        self.assertEqual(self.calls_made(), [])

    def test_run_wifi_waits_for_the_players_leave(self):
        self.radio(running=False)
        (self.internet / "allowed").unlink()
        code, out, _ = self.run_helper("run-wifi")
        self.assertEqual((code, "not allowed to connect" in out), (0, True))
        self.assertEqual(self.calls_made(), [])

    # ------------------------------------------------- run-wifi (the unit)

    def test_run_wifi_starts_wpa_supplicant_on_the_radio_with_its_own_configuration(self):
        self.radio(running=False)
        code, _, err = self.run_helper("run-wifi")
        self.assertEqual(code, 0, err)
        config = self.state / "networks.conf"
        self.assertEqual(stat.S_IMODE(config.stat().st_mode), 0o600)
        self.assertIn("update_config=1", config.read_text())
        self.assertEqual(self.calls_made(), [f"-i wlan0 -c {config} -D nl80211"])

    def test_run_wifi_keeps_the_networks_already_chosen(self):
        self.radio(running=False)
        self.state.mkdir(mode=0o700)
        (self.state / "networks.conf").write_text("network={\n\tssid=\"Home\"\n}\n")
        self.assertEqual(self.run_helper("run-wifi")[0], 0)
        self.assertIn('ssid="Home"', (self.state / "networks.conf").read_text())

    def test_run_wifi_ends_quietly_without_a_radio_or_with_wifi_off(self):
        code, out, _ = self.run_helper("run-wifi")
        self.assertEqual(code, 0)
        self.assertIn("no wireless interface", out)
        self.radio(running=False)
        self.state.mkdir(mode=0o700)
        (self.state / "off").touch()
        code, out, _ = self.run_helper("run-wifi")
        self.assertEqual((code, "Wi-Fi is off" in out), (0, True))
        self.assertEqual(self.calls_made(), [])


class SudoersTest(unittest.TestCase):
    def test_the_shell_may_ask_exactly_the_players_words_and_never_the_units(self):
        rule = SUDOERS.read_text()
        named = sorted(line.strip().split("/usr/local/libexec/mun-network ", 1)[1]
                       for line in rule.replace(",", "\n").splitlines() if "/usr/local/libexec/mun-network " in line)
        self.assertEqual(named, ["connect", "forget", "internet off", "internet on", "scan", "state", "wifi off", "wifi on"])
        self.assertNotIn("mun-network *", rule)
        self.assertNotIn("run-wifi", rule)
        self.assertNotIn("switch", rule)


if __name__ == "__main__":
    unittest.main()

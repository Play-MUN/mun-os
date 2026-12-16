"""mun-bluetooth (services/mun-bluetooth/bluetooth.py): the console's
Bluetooth controllers as the shell asks for them, against stand-ins for
busctl and bluetoothctl that answer as BlueZ does from a state file and
record how they were called. The helper runs as a process, as sudo runs it.
Any host with Python 3.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / "services" / "mun-bluetooth" / "bluetooth.py"
SUDOERS = ROOT / "services" / "mun-shell" / "deploy" / "mun-shell.sudoers"
ADAPTER = "/org/bluez/hci0"
PAD = "AA:BB:CC:DD:EE:01"
OTHER = "AA:BB:CC:DD:EE:02"

# The stand-ins share one state: the adapter, the devices BlueZ lists, the
# ones a discovery would find, and how a pairing or a connection ends.
#
# busctl answers a call as systemd's busctl does (format_cmdline and
# cescape in systemd's source): the signature, then the values; an array as
# its count and its elements, a variant as its signature and its value, a
# string quoted with C escapes and any byte below 0x20 or from 0x7f in
# octal. Asked for JSON (--json), it fails as systemd 257's busctl did on
# the Q6A when an answer holds a dictionary with integer keys, as a
# device's ManufacturerData (a{qv}) is: "Failed to create new json object:
# Invalid argument".
BUSCTL = r'''#!/usr/bin/env python3
import json, sys
state_file, log_file = sys.argv[0] + ".state", sys.argv[0] + ".log"
as_json = any(a.startswith("--json") for a in sys.argv[1:])
args = [a for a in sys.argv[1:] if not a.startswith("--")]
with open(log_file, "a") as log:
    log.write(" ".join(args) + "\n")
state = json.load(open(state_file))
def save():
    json.dump(state, open(state_file, "w"))
def fail(words):
    print("Call failed: " + words, file=sys.stderr); sys.exit(1)
if not state.get("bluetoothd", True):
    fail("The name org.bluez was not provided by any .service files")
def kind(key, v):
    if key == "ManufacturerData": return "a{qv}"
    if key == "Class": return "u"
    if key == "Appearance": return "q"
    return "b" if isinstance(v, bool) else "n" if isinstance(v, int) else "s"
def text(s):
    named = {7: "a", 8: "b", 12: "f", 10: "n", 13: "r", 9: "t", 11: "v", 92: "\\", 34: '"', 39: "'"}
    out = ""
    for b in s.encode("utf-8"):
        out += "\\" + named[b] if b in named else "\\%03o" % b if b < 32 or b >= 127 else chr(b)
    return '"' + out + '"'
def value(k, v):
    if k == "a{qv}":
        return " ".join([str(len(v))] + [f"{key} ay {len(data)} " + " ".join(map(str, data)) for key, data in v.items()])
    return ("true" if v else "false") if k == "b" else str(v) if k in "nuq" else text(v)
def props(d):
    return " ".join([str(len(d))] + [f"{text(key)} {kind(key, v)} {value(kind(key, v), v)}" for key, v in d.items()])
if args[:5] == ["call", "org.bluez", "/", "org.freedesktop.DBus.ObjectManager", "GetManagedObjects"]:
    if state.get("garbled"):
        print(state["garbled"]); sys.exit(0)
    tree = {"/org/bluez": {"org.bluez.AgentManager1": {}}}
    if state.get("adapter"):
        tree["/org/bluez/hci0"] = {"org.bluez.Adapter1": state["adapter"]}
    for path, p in state["devices"].items():
        tree[path] = {"org.bluez.Device1": p}
    if as_json:
        if any("ManufacturerData" in p for p in state["devices"].values()):
            fail("Failed to create new json object: Invalid argument")
        variant = lambda v: {"type": "b" if isinstance(v, bool) else "n" if isinstance(v, int) else "s", "data": v}
        print(json.dumps({"type": "a{oa{sa{sv}}}", "data": [{o: {i: {k: variant(v) for k, v in p.items()}
                                                               for i, p in ifaces.items()} for o, ifaces in tree.items()}]}))
    else:
        print("a{oa{sa{sv}}} " + " ".join([str(len(tree))] + [f"{text(o)} " + " ".join(
            [str(len(ifaces))] + [f"{text(i)} {props(p)}" for i, p in ifaces.items()]) for o, ifaces in tree.items()]))
elif args[0] == "set-property":
    path, iface, prop, value = args[2], args[3], args[4], args[6] == "true"
    if iface == "org.bluez.Adapter1": state["adapter"][prop] = value
    else:
        state["devices"][path][prop] = value
        # BlueZ drops the link of a device it is told to block.
        if prop == "Blocked" and value: state["devices"][path]["Connected"] = False
    save()
elif args[0] == "call" and args[4] == "Disconnect":
    path = args[2]
    if not state["devices"][path].get("Connected"): fail("Not Connected")
    state["devices"][path]["Connected"] = False
    save()
elif args[0] == "call" and args[4] in ("Pair", "Connect"):
    path = args[2]
    # BlueZ 5.82 on the Q6A: with nothing registered at all to answer its
    # pairing questions, a pairing fails.
    if args[4] == "Pair" and not state.get("handler"):
        fail("Authentication Failed")
    result = state.get("results", {}).get(path, {}).get(args[4], "ok")
    if result != "ok": fail(result)
    state["devices"][path]["Paired" if args[4] == "Pair" else "Connected"] = True
    save()
elif args[0] == "call" and args[4] == "RemoveDevice":
    state["devices"].pop(args[6], None); save()
else:
    fail("Unknown method")
'''

# bluetoothctl: a scan (--timeout N scan on) finds what is discoverable;
# asked to answer pairing questions (--agent CAPABILITY), it says
# "Agent registered" once it has reached bluetoothd, takes `default-agent`
# and `quit` on its standard input and is what answers them until it ends.
BLUETOOTHCTL = r'''#!/usr/bin/env python3
import json, sys
state_file, log_file = sys.argv[0] + ".state", sys.argv[0] + ".log"
with open(log_file, "a") as log:
    log.write(" ".join(sys.argv[1:]) + "\n")
def update(**values):
    state = json.load(open(state_file)); state.update(values); json.dump(state, open(state_file, "w"))
state = json.load(open(state_file))
if sys.argv[1:2] == ["--agent"]:
    if state.get("handler_fails"):
        sys.exit(1)
    print("[bluetooth]# Agent registered", flush=True)
    for line in sys.stdin:
        if line.strip() == "default-agent":
            update(handler=sys.argv[2])
            print("Default agent request successful", flush=True)
        elif line.strip() == "quit":
            break
    update(handler=None)
else:
    state["devices"].update(state.pop("discoverable", {}))
    json.dump(state, open(state_file, "w"))
'''


def device(address, name, paired=False, connected=False, rssi=None, icon="input-gaming", maker=None, **more):
    props = {"Address": address, "Name": name, "Alias": name, "Paired": paired,
             "Connected": connected, "Trusted": paired}
    if icon is not None:
        props["Icon"] = icon
    props.update(more)
    if rssi is not None:
        props["RSSI"] = rssi
    if maker is not None:
        props["ManufacturerData"] = maker
    return f"{ADAPTER}/dev_{address.replace(':', '_')}", props


class BluetoothHelperTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="mb-"))
        self.busctl = self.dir / "busctl"
        self.btctl = self.dir / "bluetoothctl"
        self.busctl.write_text(BUSCTL)
        self.btctl.write_text(BLUETOOTHCTL)
        for tool in (self.busctl, self.btctl):
            tool.chmod(0o755)
        self.env = dict(os.environ, MUN_BLUETOOTH_BUSCTL=str(self.busctl), MUN_BLUETOOTH_BLUETOOTHCTL=str(self.btctl),
                        MUN_BLUETOOTH_SCAN_SECONDS="10", MUN_BLUETOOTH_LOOK_AGAIN_SECONDS="6")
        self.state({"adapter": {"Address": "00:11:22:33:44:55", "Powered": True}, "devices": {}})

    def tearDown(self):
        subprocess.run(["rm", "-rf", str(self.dir)], check=False)

    def state(self, value=None):
        """Write the stand-ins' shared state, or read it back."""
        for tool in (self.busctl, self.btctl):
            path = Path(str(tool) + ".state")
            if value is None:
                if tool is self.busctl:
                    return json.loads(path.read_text())
                continue
            path.unlink(missing_ok=True)
        target = Path(str(self.busctl) + ".state")
        target.write_text(json.dumps(value))
        Path(str(self.btctl) + ".state").unlink(missing_ok=True)
        Path(str(self.btctl) + ".state").symlink_to(target)

    def calls(self, tool):
        log = Path(str(tool) + ".log")
        return log.read_text().splitlines() if log.exists() else []

    def run_helper(self, *words, request=None):
        done = subprocess.run([sys.executable, str(HELPER), *words], env=self.env, capture_output=True, text=True,
                              input=json.dumps(request) if isinstance(request, dict) else request, timeout=30)
        return done.returncode, done.stdout, done.stderr

    def with_devices(self, *pairs, discoverable=(), results=None):
        state = self.state()
        state["devices"] = dict(pairs)
        state["discoverable"] = dict(discoverable)
        state["results"] = results or {}
        self.state(state)

    # ------------------------------------------------------------- state

    def test_no_adapter_or_no_bluetoothd_is_no_adapter(self):
        self.state({"adapter": None, "devices": {}})
        code, out, _ = self.run_helper("state")
        self.assertEqual((code, json.loads(out)), (0, {"adapter": False, "powered": False, "devices": []}))
        self.assertEqual(self.run_helper("scan")[0], 69)
        self.state({"bluetoothd": False, "adapter": None, "devices": {}})
        code, out, _ = self.run_helper("state")
        self.assertEqual((code, json.loads(out)["adapter"]), (0, False))
        self.assertEqual(self.run_helper("pair", request={"address": PAD})[0], 70)

    def test_state_lists_the_paired_devices_the_connected_first(self):
        self.with_devices(device(OTHER, "Zeta pad", paired=True), device(PAD, "Nova\x1b[2J Lite", paired=True, connected=True),
                          device("AA:BB:CC:DD:EE:03", "Not paired"), ("/org/bluez/hci0/dev_bad", {"Address": "not-one", "Paired": True}))
        code, out, _ = self.run_helper("state")
        state = json.loads(out)
        self.assertEqual(code, 0)
        self.assertEqual([(d["address"], d["name"], d["connected"]) for d in state["devices"]],
                         [(PAD, "Nova[2J Lite", True), (OTHER, "Zeta pad", False)], "control characters dropped")

    def test_devices_in_range_with_manufacturer_data_hide_nothing(self):
        # On the Q6A, 21 of the 29 devices in range carried ManufacturerData
        # (a phone's: company 76, Apple); busctl's JSON of the whole answer
        # failed and the adapter read as absent.
        maker = {"76": [16, 7, 59, 31]}
        self.with_devices(device(PAD, "Nova Lite", paired=True, connected=True),
                          device(OTHER, "", rssi=-44, icon="", maker=maker),
                          device("AA:BB:CC:DD:EE:03", "Phone", rssi=-60, icon="phone", maker={"6": [1], "117": [66, 4]}),
                          discoverable=[device("AA:BB:CC:DD:EE:04", "Wireless Controller", rssi=-51, maker=maker)])
        code, out, err = self.run_helper("state")
        self.assertEqual((code, json.loads(out)["adapter"], [d["name"] for d in json.loads(out)["devices"]]),
                         (0, True, ["Nova Lite"]), err)
        code, out, err = self.run_helper("scan")
        # The answer is read whole all the same: the controller that carries
        # it is listed. The phone is read too and left out for what it is.
        self.assertEqual((code, [d["name"] for d in json.loads(out)]), (0, ["Wireless Controller"]), err)

    def test_names_are_read_as_bluez_holds_them(self):
        # busctl escapes a name's bytes; the helper reads them back and keeps
        # what a person can read (no control characters).
        self.with_devices(device(PAD, "Iván\u2019s \"pad\" \\ 2\tok", paired=True))
        code, out, err = self.run_helper("state")
        self.assertEqual((code, json.loads(out)["devices"][0]["name"]), (0, "Iván\u2019s \"pad\" \\ 2ok"), err)

    def test_an_answer_not_in_busctls_form_is_no_answer(self):
        for garbled in ('a{oa{sa{sv}}} 1 "/org/bluez"', 'a{oa{sa{sv}}} 1 "/org/bluez" 1 "x" 1 "k" s "no end',
                        '"not a signature"', "a{oa{sa{sv}}} two"):
            state = self.state()
            state["garbled"] = garbled
            self.state(state)
            code, out, _ = self.run_helper("state")
            self.assertEqual((code, json.loads(out)["adapter"]), (0, False), garbled)
            self.assertEqual(self.run_helper("scan")[0], 70, garbled)

    # -------------------------------------------------------------- scan

    def test_a_scan_powers_the_adapter_and_lists_what_is_new_by_signal(self):
        state = self.state()
        state["adapter"]["Powered"] = False
        self.state(state)
        self.with_devices(device(PAD, "Paired one", paired=True),
                          discoverable=[device(OTHER, "Far pad", rssi=-80), device("AA:BB:CC:DD:EE:03", "Near pad", rssi=-40),
                                        device("AA:BB:CC:DD:EE:04", "", rssi=-30)])
        code, out, err = self.run_helper("scan")
        self.assertEqual(code, 0, err)
        self.assertEqual([d["name"] for d in json.loads(out)], ["Near pad", "Far pad"], "unnamed and paired left out")
        self.assertIn("set-property org.bluez /org/bluez/hci0 org.bluez.Adapter1 Powered b true", self.calls(self.busctl))
        self.assertEqual(self.calls(self.btctl), ["--timeout 10 scan on"])

    # -------------------------------------------------------------- pair

    def test_pairing_pairs_trusts_and_connects(self):
        path, props = device(PAD, "Nova Lite", rssi=-50)
        self.with_devices((path, props))
        code, out, err = self.run_helper("pair", request={"address": PAD})
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out), {"address": PAD, "name": "Nova Lite", "paired": True, "connected": True})
        made = self.calls(self.busctl)
        order = [f"call org.bluez {path} org.bluez.Device1 Pair", f"set-property org.bluez {path} org.bluez.Device1 Trusted b true",
                 f"call org.bluez {path} org.bluez.Device1 Connect"]
        self.assertEqual([c for c in made if c in order], order)
        self.assertEqual(self.calls(self.btctl), ["--agent NoInputNoOutput"], "something to answer the pairing")
        self.assertIsNone(self.state().get("handler"), "and nothing left once it is over")

    def test_no_answer_registered_stops_the_pairing_before_bluez_hears_it(self):
        path, props = device(PAD, "Nova Lite", rssi=-50)
        self.with_devices((path, props))
        state = self.state()
        state["handler_fails"] = True
        self.state(state)
        self.env["MUN_BLUETOOTH_HANDLER_WAIT"] = "1"
        code, _, err = self.run_helper("pair", request={"address": PAD})
        self.assertEqual(code, 70, err)
        self.assertIn("answers pairing questions", err)
        self.assertNotIn(f"call org.bluez {path} org.bluez.Device1 Pair", self.calls(self.busctl))

    def test_a_device_gone_from_the_list_is_looked_for_again(self):
        path, props = device(PAD, "Nova Lite")
        self.with_devices(discoverable=[(path, props)])
        code, _, err = self.run_helper("pair", request={"address": PAD})
        self.assertEqual(code, 0, err)
        self.assertEqual(self.calls(self.btctl), ["--timeout 6 scan on", "--agent NoInputNoOutput"],
                         "looked for again, then paired with something to answer")

    def test_a_device_not_found_again_is_not_reached(self):
        code, _, err = self.run_helper("pair", request={"address": PAD})
        self.assertEqual(code, 67, err)
        self.assertNotIn("Pair", " ".join(self.calls(self.busctl)))

    def test_a_refused_or_unanswered_pairing_says_which(self):
        for words, wanted in (("Authentication Failed", 66), ("Authentication Rejected", 66), ("Page Timeout", 67),
                              ("Connection Attempt Failed", 67)):
            path, props = device(PAD, "Nova Lite")
            self.with_devices((path, props), results={path: {"Pair": words}})
            code, _, err = self.run_helper("pair", request={"address": PAD})
            self.assertEqual(code, wanted, (words, err))
            self.assertFalse(self.state()["devices"][path].get("Trusted"), "not trusted when not paired")

    def test_a_paired_device_is_not_paired_again_and_one_that_does_not_connect_stays_paired(self):
        path, props = device(PAD, "Nova Lite", paired=True)
        self.with_devices((path, props), results={path: {"Connect": "Host is down"}})
        code, out, err = self.run_helper("pair", request={"address": PAD})
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["connected"], False)
        self.assertNotIn(f"call org.bluez {path} org.bluez.Device1 Pair", self.calls(self.busctl))
        self.assertEqual(self.calls(self.btctl), [], "nothing registered when there is nothing to pair")

    # ------------------------------------------------------------ forget

    def test_forgetting_removes_the_device(self):
        path, props = device(PAD, "Nova Lite", paired=True)
        self.with_devices((path, props))
        code, out, err = self.run_helper("forget", request={"address": PAD})
        self.assertEqual((code, json.loads(out)["forgotten"]), (0, True), err)
        self.assertIn(f"call org.bluez /org/bluez/hci0 org.bluez.Adapter1 RemoveDevice o {path}", self.calls(self.busctl))
        code, out, _ = self.run_helper("forget", request={"address": PAD})
        self.assertEqual((code, json.loads(out)["forgotten"]), (0, False))

    # ------------------------------------------- what may drive the console

    def test_a_scan_offers_controllers_keyboards_and_mice_and_nothing_else(self):
        # The class of device is Bluetooth's (Assigned Numbers, Baseband):
        # major class in bits 8-12 (5 peripheral, 1 computer, 2 phone, 4
        # audio/video), a peripheral's keyboard bit 6, pointing bit 7, and
        # gamepad the value 2 in bits 2-5. The appearances are the HID ones
        # of the Low Energy list: 0x03C2 mouse, 0x03C4 gamepad, 0x0040 phone.
        peripheral = 5 << 8
        found = [
            device("AA:BB:CC:DD:EE:10", "Pad by icon", rssi=-40),
            device("AA:BB:CC:DD:EE:11", "Keyboard by icon", rssi=-41, icon="input-keyboard"),
            device("AA:BB:CC:DD:EE:12", "Mouse by icon", rssi=-42, icon="input-mouse"),
            device("AA:BB:CC:DD:EE:13", "Pad by class", rssi=-43, icon=None, Class=peripheral | (2 << 2)),
            device("AA:BB:CC:DD:EE:14", "Keyboard by class", rssi=-44, icon=None, Class=peripheral | 0x40),
            device("AA:BB:CC:DD:EE:15", "Combo by class", rssi=-45, icon=None, Class=peripheral | 0xC0),
            device("AA:BB:CC:DD:EE:16", "Mouse by class", rssi=-46, icon=None, Class=peripheral | 0x80),
            device("AA:BB:CC:DD:EE:17", "Pad by appearance", rssi=-47, icon=None, Appearance=0x03C4),
            device("AA:BB:CC:DD:EE:18", "Mouse by appearance", rssi=-48, icon=None, Appearance=0x03C2),
            device("AA:BB:CC:DD:EE:20", "A laptop", rssi=-20, icon="computer", Class=(1 << 8) | (3 << 2)),
            device("AA:BB:CC:DD:EE:21", "A phone", rssi=-21, icon="phone", Class=(2 << 8) | (3 << 2)),
            device("AA:BB:CC:DD:EE:22", "A television", rssi=-22, icon="video-display", Class=(4 << 8) | (15 << 2)),
            device("AA:BB:CC:DD:EE:23", "Headphones", rssi=-23, icon="audio-headphones", Class=(4 << 8) | (6 << 2)),
            device("AA:BB:CC:DD:EE:24", "A phone by appearance", rssi=-24, icon=None, Appearance=0x0040),
            device("AA:BB:CC:DD:EE:25", "Says nothing", rssi=-25, icon=None),
            device("AA:BB:CC:DD:EE:26", "A tablet", rssi=-26, icon="input-tablet", Class=peripheral | (5 << 2)),
        ]
        self.with_devices(discoverable=found)
        code, out, err = self.run_helper("scan")
        self.assertEqual(code, 0, err)
        self.assertEqual([(d["name"], d["kind"]) for d in json.loads(out)], [
            ("Pad by icon", "controller"), ("Keyboard by icon", "keyboard"), ("Mouse by icon", "mouse"),
            ("Pad by class", "controller"), ("Keyboard by class", "keyboard"), ("Combo by class", "keyboard"),
            ("Mouse by class", "mouse"), ("Pad by appearance", "controller"), ("Mouse by appearance", "mouse")])

    # ------------------------------------------------ disconnecting by hand

    def test_disconnecting_keeps_the_controller_away_and_paired(self):
        path, props = device(PAD, "Nova Lite", paired=True, connected=True)
        self.with_devices((path, props))
        code, out, err = self.run_helper("disconnect", request={"address": PAD})
        self.assertEqual((code, json.loads(out)), (0, {"address": PAD, "connected": False, "blocked": True}), err)
        calls = self.calls(self.busctl)
        disconnected = calls.index(f"call org.bluez {path} org.bluez.Device1 Disconnect")
        blocked = calls.index(f"set-property org.bluez {path} org.bluez.Device1 Blocked b true")
        self.assertLess(disconnected, blocked)
        listed = json.loads(self.run_helper("state")[1])["devices"]
        self.assertEqual([(d["address"], d["paired"], d["connected"], d["blocked"]) for d in listed],
                         [(PAD, True, False, True)])

    def test_a_controller_already_off_is_kept_away_all_the_same(self):
        path, props = device(PAD, "Nova Lite", paired=True, connected=False)
        self.with_devices((path, props))
        code, out, err = self.run_helper("disconnect", request={"address": PAD})
        self.assertEqual((code, json.loads(out)["blocked"]), (0, True), err)
        self.assertTrue(self.state()["devices"][path]["Blocked"])

    def test_connecting_lets_it_back_and_calls_it(self):
        path, props = device(PAD, "Nova Lite", paired=True, Blocked=True)
        self.with_devices((path, props))
        code, out, err = self.run_helper("connect", request={"address": PAD})
        self.assertEqual((code, json.loads(out)), (0, {"address": PAD, "connected": True, "blocked": False}), err)
        calls = self.calls(self.busctl)
        self.assertLess(calls.index(f"set-property org.bluez {path} org.bluez.Device1 Blocked b false"),
                        calls.index(f"call org.bluez {path} org.bluez.Device1 Connect"))

    def test_a_controller_that_is_off_is_let_back_and_waited_for(self):
        path, props = device(PAD, "Nova Lite", paired=True, Blocked=True)
        self.with_devices((path, props), results={path: {"Connect": "Host is down"}})
        code, out, err = self.run_helper("connect", request={"address": PAD})
        self.assertEqual((code, json.loads(out)), (0, {"address": PAD, "connected": False, "blocked": False}), err)
        self.assertFalse(self.state()["devices"][path]["Blocked"])

    def test_a_device_that_is_not_paired_is_neither_disconnected_nor_connected(self):
        path, props = device(PAD, "Stranger", paired=False)
        self.with_devices((path, props))
        for word in ("disconnect", "connect"):
            self.assertEqual(self.run_helper(word, request={"address": PAD})[0], 67, word)
            self.assertEqual(self.run_helper(word, request={"address": OTHER})[0], 67, word)
        self.assertFalse(any("Blocked" in call or "Connect" in call for call in self.calls(self.busctl)))

    def test_release_lets_back_every_controller_kept_away_and_only_those(self):
        kept = device(PAD, "Kept away", paired=True, Blocked=True)
        free = device(OTHER, "Free", paired=True, connected=True)
        stranger = device("AA:BB:CC:DD:EE:03", "Not paired", paired=False, Blocked=True)
        self.with_devices(kept, free, stranger)
        code, out, err = self.run_helper("release")
        self.assertEqual((code, json.loads(out)), (0, {"released": [PAD]}), err)
        state = self.state()["devices"]
        self.assertFalse(state[kept[0]]["Blocked"])
        self.assertTrue(state[stranger[0]]["Blocked"], "one the console never paired is not its to let in")
        self.assertEqual(json.loads(self.run_helper("release")[1]), {"released": []})

    # ---------------------------------------------------------- refusals

    def test_requests_not_in_their_form_are_refused_before_bluez_hears_them(self):
        for request in ("not json", json.dumps([PAD]), json.dumps({"address": PAD.lower()}),
                        json.dumps({"address": "AA:BB:CC:DD:EE"}), json.dumps({"address": PAD, "extra": 1}),
                        json.dumps({"address": PAD + "\n"}), "{" + " " * 2000 + "}"):
            code, _, err = self.run_helper("pair", request=request)
            self.assertEqual(code, 64, (request[:30], err))
        self.assertEqual(self.calls(self.busctl), [])
        for words in (["pair", PAD], ["scan", "long"], ["power", "off"], []):
            self.assertEqual(self.run_helper(*words)[0], 64, words)


class SudoersTest(unittest.TestCase):
    def test_the_shell_may_ask_exactly_these_words(self):
        rule = SUDOERS.read_text()
        named = sorted(line.strip().split("/usr/local/libexec/mun-bluetooth ", 1)[1]
                       for line in rule.replace(",", "\n").splitlines() if "/usr/local/libexec/mun-bluetooth " in line)
        self.assertEqual(named, ["connect", "disconnect", "forget", "pair", "release", "scan", "state"])
        self.assertNotIn("mun-bluetooth *", rule)


if __name__ == "__main__":
    unittest.main()

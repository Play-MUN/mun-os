"""mun-bluetooth-links (services/mun-bluetooth/links.py): what it sends to the
adapter for each thing the adapter reports. The packets expected are written
out from the Bluetooth Core specification 5.4 (Vol 4, Part E): a command is
01, its opcode little-endian (OGF << 10 | OCF; Link Policy is OGF 0x02), its
parameter length and its parameters; an event is 04, its code, its length
and its parameters. The socket loop needs Linux and an adapter; this checks
the decisions, and the unit as it is installed. Any host with Python 3.
"""
import configparser
import errno
import importlib.util
import os
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("links", ROOT / "services" / "mun-bluetooth" / "links.py")
assert spec and spec.loader
links = importlib.util.module_from_spec(spec)
spec.loader.exec_module(links)

PAD = bytes.fromhex("554433221102")  # Synthetic controller, least significant byte first.
HANDLE = 0x0080  # 128

# Write Default Link Policy Settings: OCF 0x000F, opcode 0x02 << 10 | 0x0F = 0x080F; policy 0x0001 (role switch).
WRITE_DEFAULT = bytes([0x01, 0x0F, 0x08, 0x02, 0x01, 0x00])
# Read Default Link Policy Settings: OCF 0x000E, opcode 0x080E, no parameters.
READ_DEFAULT = bytes([0x01, 0x0E, 0x08, 0x00])
# Write Link Policy Settings: OCF 0x000D, opcode 0x080D; handle 0x0080, policy 0x0001.
WRITE_LINK = bytes([0x01, 0x0D, 0x08, 0x04, 0x80, 0x00, 0x01, 0x00])
# Exit Sniff Mode: OCF 0x0004, opcode 0x0804; handle 0x0080.
EXIT_SNIFF = bytes([0x01, 0x04, 0x08, 0x02, 0x80, 0x00])


def event(code, params):
    return bytes([0x04, code, len(params)]) + params


def connection_complete(status=0, link_type=0x01, handle=HANDLE):
    # 7.7.3: status, connection handle, BD_ADDR, link type, encryption enabled.
    return event(0x03, struct.pack("<BH6sBB", status, handle, PAD, link_type, 0))


def mode_change(mode, status=0, interval=8):
    # 7.7.20: status, connection handle, current mode (0 active, 2 Sniff), interval.
    return event(0x14, struct.pack("<BHBH", status, HANDLE, mode, interval))


def command_complete(opcode, status, rest=b""):
    # 7.7.14: number of HCI command packets allowed, command opcode, then the command's return parameters.
    return event(0x0E, struct.pack("<BHB", 1, opcode, status) + rest)


class Decisions(unittest.TestCase):
    def setUp(self):
        self.keeper = links.Keeper()

    def test_adapter_up_sets_the_default_and_holds_each_link_active(self):
        sent = self.keeper.adapter_up([(HANDLE, "02:11:22:33:44:55")])
        self.assertEqual(sent, [WRITE_DEFAULT, READ_DEFAULT, WRITE_LINK, EXIT_SNIFF])
        self.assertNotIn("02:11:22:33:44:55", " ".join(self.keeper.log))

    def test_adapter_up_without_links(self):
        self.assertEqual(self.keeper.adapter_up([]), [WRITE_DEFAULT, READ_DEFAULT])

    def test_the_policy_never_allows_sniff(self):
        self.assertEqual(links.POLICY & 0x0004, 0)

    def test_a_new_acl_link_gets_the_policy(self):
        self.assertEqual(self.keeper.event(connection_complete()), [WRITE_LINK, EXIT_SNIFF])
        self.assertNotIn("02:11:22:33:44:55", self.keeper.log[-1])

    def test_failed_or_non_acl_connections_are_left_alone(self):
        self.assertEqual(self.keeper.event(connection_complete(status=0x04)), [])
        self.assertEqual(self.keeper.event(connection_complete(link_type=0x00)), [])  # SCO

    def test_a_link_that_enters_sniff_is_sent_back(self):
        self.assertEqual(self.keeper.event(mode_change(2)), [WRITE_LINK, EXIT_SNIFF])

    def test_a_link_back_to_active_needs_nothing(self):
        self.assertEqual(self.keeper.event(mode_change(0)), [])
        self.assertEqual(self.keeper.event(mode_change(2, status=0x0C)), [])

    def test_the_default_read_back_is_reported(self):
        self.assertEqual(self.keeper.event(command_complete(0x080E, 0, struct.pack("<H", 0x0005))), [])
        self.assertIn("0x0005", self.keeper.log[-1])
        self.assertIn("Sniff", self.keeper.log[-1])
        self.keeper.event(command_complete(0x080E, 0, struct.pack("<H", 0x0000)))
        self.assertNotIn("Sniff", self.keeper.log[-1])

    def test_refusals_are_reported(self):
        self.keeper.event(command_complete(0x080F, 0x12))
        self.assertIn("refused", self.keeper.log[-1])
        self.keeper.event(command_complete(0x080D, 0x02, struct.pack("<H", HANDLE)))
        self.assertIn("refused", self.keeper.log[-1])

    def test_malformed_packets_are_ignored(self):
        for packet in (b"", b"\x04", b"\x04\x03", b"\x04\x03\x0b\x00", b"\x02\x03\x00", mode_change(2)[:-1]):
            with self.subTest(packet=packet):
                self.assertEqual(self.keeper.event(packet), [])

    def test_the_socket_filter_reads_these_three_events_only(self):
        # struct hci_ufilter: type mask (bit 4, event packets), two event masks, opcode.
        mask = (1 << 0x03) | (1 << 0x0E) | (1 << 0x14)
        # Linux copies sizeof(struct hci_ufilter), including trailing alignment.
        data = links.event_filter()
        self.assertEqual(len(data), 16)
        self.assertEqual(struct.unpack_from("<IIIH", data), (1 << 4, mask, 0, 0))
        self.assertEqual(data[14:], bytes(2))

    def test_write_success_triggers_a_read_of_the_actual_link_policy(self):
        answer = command_complete(0x080D, 0, struct.pack("<H", HANDLE))
        self.assertEqual(self.keeper.event(answer), [bytes.fromhex("010c08028000")])
        self.keeper.event(command_complete(0x080C, 0, struct.pack("<HH", HANDLE, 4)))
        self.assertIn("Sniff", self.keeper.log[-1])
        self.assertEqual(self.keeper.event(command_complete(0x080C, 0, b"")), [])

    def test_a_refused_read_does_not_report_a_policy(self):
        self.keeper.event(command_complete(0x080C, 2, struct.pack("<HH", HANDLE, 0)))
        self.assertIn("refused", self.keeper.log[-1])
        self.assertNotIn("policy now", self.keeper.log[-1])


class Waiting(unittest.TestCase):
    """No adapter yet is not an error: the service is started before the
    kernel has registered Bluetooth."""

    def test_no_bluetooth_yet_is_waited_for_in_silence(self):
        # socket(AF_BLUETOOTH) before the kernel has the family; bind() to
        # hci0 before the adapter exists; an adapter that is down.
        for code in (errno.EAFNOSUPPORT, errno.ENODEV, errno.ENETDOWN):
            self.assertIn(code, links.ADAPTER_ABSENT, errno.errorcode[code])

    def test_other_errors_are_not_silenced(self):
        for code in (errno.EPERM, errno.EACCES, errno.EINVAL):
            self.assertNotIn(code, links.ADAPTER_ABSENT, errno.errorcode[code])


class InstalledUnit(unittest.TestCase):
    """The unit as deploy/stage.sh installs it. On the Dragon Q6A a
    ConditionPathIsDirectory=/sys/class/bluetooth was evaluated about a second
    before the kernel registered Bluetooth, at every power-on: systemd skipped
    the unit and nothing started it again, so links stayed in Sniff."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        src = ROOT / "services" / "mun-bluetooth"
        done = subprocess.run(["sh", str(src / "deploy" / "stage.sh"), str(src), cls.tmp.name],
                              capture_output=True, text=True)
        assert done.returncode == 0, done.stderr
        cls.dest = Path(cls.tmp.name)
        cls.unit = configparser.RawConfigParser(strict=False, interpolation=None)
        cls.unit.optionxform = str  # systemd's keys are case-sensitive
        cls.unit.read(cls.dest / "etc/systemd/system/mun-bluetooth-links.service")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_nothing_can_skip_it_at_boot(self):
        gates = [key for key in self.unit["Unit"] if key.startswith(("Condition", "Assert"))]
        self.assertEqual(gates, [], "a unit skipped at boot is not started when the adapter appears")

    def test_it_starts_with_the_console_and_is_kept_running(self):
        self.assertEqual(self.unit["Install"]["WantedBy"], "multi-user.target")
        self.assertEqual(self.unit["Service"]["Restart"], "always")
        self.assertNotIn("BindsTo", self.unit["Unit"])
        self.assertNotIn("Requisite", self.unit["Unit"])

    def test_it_runs_the_program_staged_beside_it(self):
        program = self.unit["Service"]["ExecStart"]
        self.assertEqual(program, "/usr/local/libexec/mun-bluetooth-links")
        staged = self.dest / program.lstrip("/")
        self.assertTrue(os.access(staged, os.X_OK))
        self.assertEqual(staged.read_bytes(), (ROOT / "services/mun-bluetooth/links.py").read_bytes())

    def test_the_image_enables_it(self):
        preset = (ROOT / "os/mkosi/mkosi.extra/usr/lib/systemd/system-preset/10-mun.preset").read_text()
        self.assertIn("enable mun-bluetooth-links.service", preset.splitlines())


if __name__ == "__main__":
    unittest.main()

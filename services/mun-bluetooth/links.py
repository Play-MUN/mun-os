#!/usr/bin/env python3
"""mun-bluetooth-links: keeps the console's Bluetooth links out of Sniff, so
that a controller's input arrives as it is sent.

Sniff is the link's power-saving mode: the two radios agree to meet only at
intervals. A controller in it may batch or drop its reports. On the
Dragon Q6A's radio (AICSemi AIC8800, Bluetooth and Wi-Fi in one chip) a
DualShock 4-type controller let into Sniff stopped reaching the console for
up to 20.5 s at a time, then delivered a few reports at once and skipped the
rest. Held in active mode on the same link, it delivered every report for
two minutes with none later than 25 ms. Holding links active costs the
controller some battery, which a console accepts for its input.

Run by systemd as root (deploy/mun-bluetooth-links.service), on one raw HCI
socket bound to the adapter:

- When the adapter comes up (at start, and whenever it is initialised
  again: the radio re-enumerates on USB at times), its default link
  policy, which new links take, becomes role switch only (no Sniff, Hold or
  Park). Each link already up gets the same policy and is asked to leave
  Sniff.
- On each new ACL link (Connection Complete), that link's policy is set
  the same way.
- When a link reports that it entered Sniff anyway (Mode Change, mode 2),
  its policy is set again and it is asked to leave Sniff.

A radio may keep only some of the bits asked for (the Q6A's kept no role
switch on one link when asked for role switch alone): what matters is that
Sniff is not among them. Successful writes are checked by reading the policy back. Nothing here pairs, connects or forgets a device: bluetoothd does
that. Standard library only; Linux only.
"""

import errno
import fcntl
import select
import socket
import struct
import sys
import time
from typing import List, Optional, Tuple

ADAPTER = 0  # hci0, the console's only adapter

# HCI packet types and the commands used (Bluetooth Core 5.4, Vol 4 Part E,
# 7.2 Link Policy commands: OGF 0x02).
COMMAND_PACKET = 0x01
EVENT_PACKET = 0x04
OGF_LINK_POLICY = 0x02
EXIT_SNIFF_MODE = 0x0004
READ_LINK_POLICY = 0x000C
WRITE_LINK_POLICY = 0x000D
READ_DEFAULT_LINK_POLICY = 0x000E
WRITE_DEFAULT_LINK_POLICY = 0x000F

# Link policy bits (7.2.10): 0x0001 role switch, 0x0002 Hold, 0x0004 Sniff.
ROLE_SWITCH = 0x0001
SNIFF = 0x0004
POLICY = ROLE_SWITCH

# Events read (7.7).
CONNECTION_COMPLETE = 0x03
COMMAND_COMPLETE = 0x0E
MODE_CHANGE = 0x14
ACL_LINK = 0x01
MODE_SNIFF = 0x02

# Linux's HCI socket interface (include/net/bluetooth/hci_sock.h).
SOL_HCI = 0
HCI_FILTER = 2
HCIGETDEVINFO = 0x800448D3  # _IOR('H', 211, int)
HCIGETCONNLIST = 0x800448D4  # _IOR('H', 212, int)
HCI_UP = 1 << 0  # struct hci_dev_info.flags
DEV_INFO_SIZE = 92  # sizeof(struct hci_dev_info)
CONN_INFO = struct.Struct("<H6sBBHI")  # struct hci_conn_info: handle, bdaddr, type, out, state, link_mode
MAX_LINKS = 16

CHECK_SECONDS = 2.0  # how often the adapter's state is read while no event comes
# No adapter to talk to, yet or any more: waited for without a word. The unit
# starts this before the kernel has registered Bluetooth (no such address
# family, then no such device), and the radio goes away and comes back.
# (Linux's EBADFD has no name on the other hosts the checks run on.)
ADAPTER_ABSENT = tuple(
    getattr(errno, name)
    for name in ("EAFNOSUPPORT", "ENODEV", "ENETDOWN", "EBADFD", "EIO")
    if hasattr(errno, name)
)


def opcode(ocf: int) -> int:
    return (OGF_LINK_POLICY << 10) | ocf


def command(ocf: int, params: bytes = b"") -> bytes:
    """An HCI command packet of the Link Policy group."""
    return struct.pack("<BHB", COMMAND_PACKET, opcode(ocf), len(params)) + params


def address(raw: bytes) -> str:
    """A BD_ADDR as HCI carries it (little-endian) in BlueZ's writing."""
    return ":".join("%02X" % b for b in reversed(raw))


class Keeper:
    """What to send, and what to say, for each thing the adapter reports.
    No I/O: the loop below sends the packets it returns and prints its log."""

    def __init__(self) -> None:
        self.log: List[str] = []

    def adapter_up(self, links: List[Tuple[int, str]]) -> List[bytes]:
        """The adapter has come up with these ACL links (handle, address)."""
        self.log.append("adapter up: default link policy 0x%04x (no Sniff), %d link(s) already up" % (POLICY, len(links)))
        out = [command(WRITE_DEFAULT_LINK_POLICY, struct.pack("<H", POLICY)), command(READ_DEFAULT_LINK_POLICY)]
        for handle, addr in links:
            out += self.hold_active(handle, addr, "already up")
        return out

    def hold_active(self, handle: int, addr: str, why: str) -> List[bytes]:
        self.log.append("link handle %d (%s): requesting policy 0x%04x, leave Sniff" % (handle, why, POLICY))
        return [
            command(WRITE_LINK_POLICY, struct.pack("<HH", handle, POLICY)),
            command(EXIT_SNIFF_MODE, struct.pack("<H", handle)),
        ]

    def event(self, packet: bytes) -> List[bytes]:
        """One packet read from the HCI socket; malformed or unrelated ones are ignored."""
        if len(packet) < 3 or packet[0] != EVENT_PACKET or len(packet) < 3 + packet[2]:
            return []
        code, params = packet[1], packet[3:3 + packet[2]]
        if code == CONNECTION_COMPLETE and len(params) >= 11:
            status, handle, raw, link_type = struct.unpack_from("<BH6sB", params)
            if status == 0 and link_type == ACL_LINK:
                return self.hold_active(handle & 0x0FFF, address(raw), "new")
        elif code == MODE_CHANGE and len(params) >= 6:
            status, handle, mode, interval = struct.unpack_from("<BHBH", params)
            if status == 0 and mode == MODE_SNIFF:
                return self.hold_active(handle & 0x0FFF, "?", "entered Sniff, interval %d slots" % interval)
        elif code == COMMAND_COMPLETE and len(params) >= 4:
            (op,) = struct.unpack_from("<H", params, 1)
            status = params[3]
            if op == opcode(READ_DEFAULT_LINK_POLICY) and status == 0 and len(params) >= 6:
                (policy,) = struct.unpack_from("<H", params, 4)
                self.log.append("adapter's default link policy now 0x%04x%s"
                                % (policy, " (still lets links into Sniff)" if policy & SNIFF else ""))
            elif op in (opcode(WRITE_DEFAULT_LINK_POLICY), opcode(READ_DEFAULT_LINK_POLICY)) and status:
                self.log.append("the adapter refused the default link policy (status 0x%02x)" % status)
            elif op == opcode(WRITE_LINK_POLICY) and len(params) >= 6:
                (handle,) = struct.unpack_from("<H", params, 4)
                if status:
                    self.log.append("link handle %d refused its policy (status 0x%02x)" % (handle, status))
                else:
                    return [command(READ_LINK_POLICY, struct.pack("<H", handle))]
            elif op == opcode(READ_LINK_POLICY) and len(params) >= 6:
                (handle,) = struct.unpack_from("<H", params, 4)
                if status:
                    self.log.append("link handle %d refused read (status 0x%02x)" % (handle, status))
                elif len(params) >= 8:
                    (policy,) = struct.unpack_from("<H", params, 6)
                    self.log.append("link handle %d policy now 0x%04x%s" %
                                    (handle, policy, " (still allows Sniff)" if policy & SNIFF else ""))
        return []


def event_filter() -> bytes:
    """struct hci_ufilter: event packets only, of the three events above. A
    command's Command Status is not read: Exit Sniff Mode on a link that is
    active is refused that way, and that refusal says nothing."""
    mask = 0
    for code in (CONNECTION_COMPLETE, COMMAND_COMPLETE, MODE_CHANGE):
        mask |= 1 << code
    # Linux checks sizeof(struct hci_ufilter), including its two bytes of tail padding.
    return struct.pack("<IIIH2x", 1 << EVENT_PACKET, mask, 0, 0)


def adapter_is_up(sock: socket.socket) -> bool:
    info = bytearray(struct.pack("<H", ADAPTER) + bytes(DEV_INFO_SIZE - 2))
    fcntl.ioctl(sock.fileno(), HCIGETDEVINFO, info)
    (flags,) = struct.unpack_from("<I", info, 16)
    return bool(flags & HCI_UP)


def acl_links(sock: socket.socket) -> List[Tuple[int, str]]:
    request = bytearray(struct.pack("<HH", ADAPTER, MAX_LINKS) + bytes(CONN_INFO.size * MAX_LINKS))
    fcntl.ioctl(sock.fileno(), HCIGETCONNLIST, request)
    (count,) = struct.unpack_from("<H", request, 2)
    links = []
    for i in range(min(count, MAX_LINKS)):
        handle, raw, link_type, _out, _state, _mode = CONN_INFO.unpack_from(request, 4 + i * CONN_INFO.size)
        if link_type == ACL_LINK:
            links.append((handle, address(raw)))
    return links


def say(keeper: Keeper) -> None:
    for line in keeper.log:
        print("mun-bluetooth-links: " + line, flush=True)
    keeper.log.clear()


def serve() -> None:
    """Until stopped: one socket at a time; a socket that cannot be opened
    or that fails (no adapter yet, or it went away) is closed and a new one
    opened CHECK_SECONDS later. It never ends for want of an adapter: nothing
    would start it again when one appears."""
    family = getattr(socket, "AF_BLUETOOTH", None)
    protocol = getattr(socket, "BTPROTO_HCI", None)
    if family is None or protocol is None:
        sys.exit("Bluetooth HCI unavailable in this build of Python")
    keeper = Keeper()
    while True:
        sock: Optional[socket.socket] = None
        try:
            sock = socket.socket(family, socket.SOCK_RAW, protocol)
            sock.bind((ADAPTER,))
            sock.setsockopt(SOL_HCI, HCI_FILTER, event_filter())
            was_up = False
            while True:
                up = adapter_is_up(sock)
                if up and not was_up:
                    for packet in keeper.adapter_up(acl_links(sock)):
                        sock.send(packet)
                    say(keeper)
                was_up = up
                ready, _, _ = select.select([sock], [], [], CHECK_SECONDS)
                if ready:
                    for packet in keeper.event(sock.recv(260)):
                        sock.send(packet)
                    say(keeper)
        except OSError as error:
            if error.errno not in ADAPTER_ABSENT:
                print("mun-bluetooth-links: %s" % error, file=sys.stderr, flush=True)
        finally:
            if sock is not None:
                sock.close()
        time.sleep(CHECK_SECONDS)


if __name__ == "__main__":
    if sys.argv[1:]:
        sys.exit("usage: mun-bluetooth-links (no arguments; run by systemd)")
    serve()

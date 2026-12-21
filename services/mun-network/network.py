#!/usr/bin/env python3
"""mun-network: the console's Wi-Fi, for MUN Shell's Settings › Network.

A fixed vocabulary, run by the shell through sudo under an exact sudoers
rule (services/mun-shell/deploy/mun-shell.sudoers), as the clock's helper is:

    mun-network state        the radio, whether Wi-Fi is on, the network
                             joined and the networks the player chose (JSON)
    mun-network scan         the networks in reach (JSON)
    mun-network connect      join a network; {"ssid": HEX, "passphrase": TEXT}
                             on standard input, the passphrase left out for an
                             open network or one already chosen
    mun-network forget       forget a network; {"ssid": HEX} on standard input
    mun-network wifi on|off  Wi-Fi on or off, kept across starts
    mun-network internet on|off
                             whether the console may connect at all, by cable
                             or Wi-Fi: the player's answer, kept across starts

and, for the console's own units only (no sudoers rule names them):

    mun-network run-wifi     mun-wifi.service: wait for the radio, then run
                             wpa_supplicant on it
    mun-network switch on|off
                             mun-wifi-switch@.service: keep the choice and
                             start or stop mun-wifi.service
    mun-network internet-switch on|off
                             mun-internet-switch@.service: keep the answer,
                             bring the wired links up or down and start or
                             stop mun-wifi.service
    mun-network internet-boot
                             mun-internet.service, before systemd-networkd:
                             the wired links come up by themselves only once
                             the player has allowed it

The console is offline by design: until the player allows it (the
welcome's question, or Settings › Network), nothing connects, a cable in
included. The wired links are left down (the image's .network sets
ActivationPolicy=manual); the answer "yes" is kept in
/var/lib/mun-internet/allowed and puts a runtime drop-in for
systemd-networkd in place that brings them up (ActivationPolicy=up), and
Wi-Fi starts only with it. A console reset removes the answer.

The networks are wpa_supplicant's: it keeps the ones chosen in its
configuration (/var/lib/mun-wifi/networks.conf, root only) and joins them
again by itself. This helper speaks to it over its control socket. Run by
the shell it runs inside the shell's sandbox (a read-only system and a
private /tmp), so it writes nothing itself: wpa_supplicant saves the
networks (SAVE_CONFIG), and Wi-Fi on or off is kept by starting
mun-wifi-switch@on or @off, which runs outside it. Its own end of the
control socket is an abstract address, which wpa_supplicant can answer
from outside that private /tmp.

An SSID is up to 32 bytes of anything, so it travels as hex both ways and
its name is given apart, decoded for showing only. A passphrase comes on
standard input, never on a command line, and is never printed; it is kept
in wpa_supplicant's configuration, readable by root alone, since WPA3 needs
the passphrase itself rather than a key derived from it.

Exit status: 0 done; 64 refused (a word or a value not accepted); 65 a
network this console cannot join (enterprise or WEP); 66 the passphrase was
refused; 67 the network was not reached in time; 69 no radio, Wi-Fi off, or
the console not allowed to connect;
70 wpa_supplicant did not answer; systemctl's status when turning Wi-Fi on or
off fails. Standard library only.
"""

import contextlib
import json
import os
import re
import select
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Dict, List, Optional

CTRL_DIR = Path(os.environ.get("MUN_NETWORK_CTRL_DIR", "/run/wpa_supplicant"))
SYS_NET = Path(os.environ.get("MUN_NETWORK_SYS_NET", "/sys/class/net"))
SYSTEMCTL = os.environ.get("MUN_NETWORK_SYSTEMCTL", "/usr/bin/systemctl")
STATE_DIR = Path(os.environ.get("MUN_NETWORK_STATE_DIR", "/var/lib/mun-wifi"))
DEFAULT_CONFIG = Path(os.environ.get("MUN_NETWORK_DEFAULT_CONFIG", "/usr/lib/mun/wifi-default.conf"))
WPA_SUPPLICANT = os.environ.get("MUN_NETWORK_WPA_SUPPLICANT", "/usr/sbin/wpa_supplicant")
CONFIG = STATE_DIR / "networks.conf"
OFF = STATE_DIR / "off"
UNIT = "mun-wifi.service"
# The player's answer to whether the console may connect, and what puts it in
# force for the wired links (systemd-networkd's runtime drop-in for the
# image's 20-mun-wired.network).
INTERNET_DIR = Path(os.environ.get("MUN_NETWORK_INTERNET_DIR", "/var/lib/mun-internet"))
ALLOWED = INTERNET_DIR / "allowed"
NETWORKD_RUN = Path(os.environ.get("MUN_NETWORK_NETWORKD_RUN", "/run/systemd/network"))
WIRED_DROPIN = NETWORKD_RUN / "20-mun-wired.network.d" / "50-mun-internet.conf"
NETWORKCTL = os.environ.get("MUN_NETWORK_NETWORKCTL", "/usr/bin/networkctl")
ARPHRD_ETHER = "1"

# How long a scan, a join and the radio's arrival are waited for. The Q6A's
# radio is a USB device that loads its firmware some seconds into the boot.
SCAN_WAIT = float(os.environ.get("MUN_NETWORK_SCAN_WAIT", "10"))
CONNECT_WAIT = float(os.environ.get("MUN_NETWORK_CONNECT_WAIT", "25"))
RADIO_WAIT = float(os.environ.get("MUN_NETWORK_RADIO_WAIT", "60"))
ANSWER_WAIT = 5.0
INPUT_MAX = 4096

EXIT_USAGE = 64
EXIT_UNSUPPORTED = 65
EXIT_WRONG_KEY = 66
EXIT_NOT_REACHED = 67
EXIT_NO_RADIO = 69
EXIT_NO_ANSWER = 70


class Failure(Exception):
    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code


# ------------------------------------------------------------------ the radio

def interface() -> Optional[str]:
    """The console's wireless interface: the first, by name, with a phy."""
    try:
        names = sorted(entry.name for entry in SYS_NET.iterdir())
    except OSError:
        return None
    for name in names:
        if (SYS_NET / name / "phy80211").exists():
            return name
    return None


def wired_links() -> List[str]:
    """The console's wired interfaces: Ethernet links that are not a radio."""
    try:
        names = sorted(entry.name for entry in SYS_NET.iterdir())
    except OSError:
        return []
    links = []
    for name in names:
        try:
            kind = (SYS_NET / name / "type").read_text().strip()
        except OSError:
            continue
        if kind == ARPHRD_ETHER and not (SYS_NET / name / "phy80211").exists():
            links.append(name)
    return links


def allowed() -> bool:
    return ALLOWED.exists()


def require_allowed() -> None:
    if not allowed():
        raise Failure(EXIT_NO_RADIO, "the console is not allowed to connect (mun-network internet on)")


def networkctl(*arguments: str) -> subprocess.CompletedProcess:
    """networkctl, its failure said in the journal: the answer is kept either
    way, and the next start puts it in force."""
    done = subprocess.run([NETWORKCTL, *arguments], capture_output=True, text=True, timeout=30)
    if done.returncode != 0:
        print(f"mun-network: networkctl {' '.join(arguments)} failed ({done.returncode}): {done.stderr.strip()}",
              file=sys.stderr)
    return done


def systemctl(*arguments: str) -> subprocess.CompletedProcess:
    return subprocess.run([SYSTEMCTL, *arguments], stdin=subprocess.DEVNULL, capture_output=True, text=True)


# ----------------------------------------------------- wpa_supplicant's words

ESCAPES = {"\\": 0x5C, '"': 0x22, "e": 0x1B, "n": 0x0A, "r": 0x0D, "t": 0x09}


def unescape(text: str) -> bytes:
    """The bytes of an SSID as wpa_supplicant prints it (printf_encode):
    printable ASCII as is, the rest as \\xNN, and \\\\, \\", \\e, \\n, \\r, \\t."""
    out = bytearray()
    i = 0
    while i < len(text):
        c = text[i]
        if c == "\\" and i + 1 < len(text):
            n = text[i + 1]
            if n == "x" and re.fullmatch(r"[0-9a-fA-F]{2}", text[i + 2:i + 4]):
                out.append(int(text[i + 2:i + 4], 16))
                i += 4
                continue
            if n in ESCAPES:
                out.append(ESCAPES[n])
                i += 2
                continue
        out += c.encode("utf-8")
        i += 1
    return bytes(out)


def name_of(ssid: bytes) -> str:
    """An SSID as a person reads it: UTF-8 where it is, never a control
    character."""
    text = ssid.decode("utf-8", "replace")
    return "".join(ch if ch.isprintable() else "�" for ch in text)


def security_of(flags: str) -> str:
    """What a network asks, from its scan flags: "[WPA2-PSK-CCMP][ESS]"."""
    if "EAP" in flags:
        return "enterprise"
    if "PSK" in flags:
        return "psk"
    if "SAE" in flags:
        return "sae"
    if "OWE" in flags:
        return "owe"
    if "WEP" in flags:
        return "wep"
    return "open"


def key_values(reply: str) -> Dict[str, str]:
    return dict(line.split("=", 1) for line in reply.splitlines() if "=" in line)


class Control:
    """One conversation with wpa_supplicant over its control socket. Its
    answers and its events ("<3>CTRL-EVENT-…", once attached) arrive on the
    same socket; events met while waiting for an answer are kept."""

    def __init__(self, ifname: str):
        self.path = str(CTRL_DIR / ifname)
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        self.own = None
        try:
            # Autobind: an abstract address, which wpa_supplicant can send
            # to from outside the caller's private /tmp.
            self.sock.bind("")
        except OSError:
            # Not Linux (a host's tests): a path of its own, removed at close.
            self.own = tempfile.mktemp(prefix="mun-network-", dir=os.environ.get("TMPDIR", "/tmp"))
            self.sock.bind(self.own)
        try:
            self.sock.connect(self.path)
        except OSError as exc:
            self.close()
            raise Failure(EXIT_NO_ANSWER, f"wpa_supplicant's control socket {self.path}: {exc.strerror}")
        self.events: List[str] = []

    def close(self) -> None:
        self.sock.close()
        if self.own:
            with contextlib.suppress(OSError):
                os.unlink(self.own)

    def _receive(self, deadline: float) -> Optional[str]:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return None
        ready, _, _ = select.select([self.sock], [], [], remaining)
        if not ready:
            return None
        return self.sock.recv(65536).decode("utf-8", "replace")

    def request(self, command: str) -> str:
        try:
            self.sock.send(command.encode("utf-8"))
        except OSError as exc:
            raise Failure(EXIT_NO_ANSWER, f"wpa_supplicant: {command.split()[0]}: {exc.strerror}")
        deadline = time.monotonic() + ANSWER_WAIT
        while True:
            reply = self._receive(deadline)
            if reply is None:
                raise Failure(EXIT_NO_ANSWER, f"wpa_supplicant did not answer {command.split()[0]}")
            if re.match(r"<\d>", reply):
                self.events.append(reply[3:])
                continue
            return reply

    def ok(self, command: str) -> None:
        reply = self.request(command).strip()
        if reply != "OK":
            raise Failure(EXIT_NO_ANSWER, f"wpa_supplicant refused {command.split()[0]}: {reply}")

    def event(self, until: float) -> Optional[str]:
        if self.events:
            return self.events.pop(0)
        while True:
            reply = self._receive(until)
            if reply is None:
                return None
            if re.match(r"<\d>", reply):
                return reply[3:]

    def saved(self) -> List[dict]:
        """The networks chosen: {id, ssid (hex), name, current}."""
        networks = []
        for line in self.request("LIST_NETWORKS").splitlines()[1:]:
            fields = line.split("\t")
            if len(fields) < 2 or not fields[0].isdigit():
                continue
            ssid = unescape(fields[1])
            networks.append({"id": int(fields[0]), "ssid": ssid.hex(), "name": name_of(ssid),
                             "current": "[CURRENT]" in (fields[3] if len(fields) > 3 else "")})
        return networks

    def joined(self) -> Optional[bytes]:
        status = key_values(self.request("STATUS"))
        if status.get("wpa_state") != "COMPLETED" or "ssid" not in status:
            return None
        return unescape(status["ssid"])

    def results(self) -> List[dict]:
        """The scan's networks, one per SSID at its strongest; hidden ones
        (no SSID) left out."""
        strongest: Dict[str, dict] = {}
        for line in self.request("SCAN_RESULTS").splitlines()[1:]:
            fields = line.split("\t")
            if len(fields) < 5:
                continue
            ssid = unescape(fields[4])
            if not ssid or set(ssid) == {0}:
                continue
            try:
                signal = int(fields[2])
            except ValueError:
                continue
            key = ssid.hex()
            if key not in strongest or signal > strongest[key]["signal"]:
                strongest[key] = {"ssid": key, "name": name_of(ssid), "signal": signal,
                                  "security": security_of(fields[3])}
        return list(strongest.values())


def quietly(ctl: Control, command: str) -> None:
    """Send a command whose refusal or silence changes nothing of what the
    caller reports (the cleanup after a failure)."""
    try:
        ctl.request(command)
    except Failure:
        pass


def control() -> Control:
    ifname = interface()
    if ifname is None:
        raise Failure(EXIT_NO_RADIO, "no wireless interface")
    if not (CTRL_DIR / ifname).exists():
        raise Failure(EXIT_NO_RADIO, f"Wi-Fi is off: no wpa_supplicant on {ifname}")
    return Control(ifname)


# ------------------------------------------------------------------- requests

def read_request(required: tuple, optional: tuple = ()) -> dict:
    raw = sys.stdin.buffer.read(INPUT_MAX + 1)
    if len(raw) > INPUT_MAX:
        raise Failure(EXIT_USAGE, "the request is too long")
    try:
        request = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise Failure(EXIT_USAGE, "the request is not JSON")
    if not isinstance(request, dict) or set(request) - set(required) - set(optional) or not set(required) <= set(request):
        raise Failure(EXIT_USAGE, f"the request needs {', '.join(required)}" + (f" and may have {', '.join(optional)}" if optional else ""))
    return request


def ssid_from(request: dict) -> bytes:
    value = request["ssid"]
    if not isinstance(value, str) or not re.fullmatch(r"(?:[0-9a-f]{2}){1,32}", value):
        raise Failure(EXIT_USAGE, "an SSID is 1 to 32 bytes, in lowercase hex")
    return bytes.fromhex(value)


def passphrase_from(request: dict) -> Optional[str]:
    """WPA's passphrase: 8 to 63 printable ASCII characters, or the key
    itself as 64 hex digits."""
    value = request.get("passphrase")
    if value is None:
        return None
    if not isinstance(value, str):
        raise Failure(EXIT_USAGE, "the passphrase is text")
    if re.fullmatch(r"[0-9a-fA-F]{64}", value):
        return value
    if not 8 <= len(value) <= 63 or any(not 0x20 <= ord(ch) <= 0x7E for ch in value):
        raise Failure(EXIT_USAGE, "a passphrase is 8 to 63 printable ASCII characters")
    return value


def state() -> dict:
    ifname = interface()
    out = {"radio": ifname is not None, "interface": ifname or "", "on": not OFF.exists(),
           "running": False, "ssid": "", "name": "", "saved": [], "internet": allowed()}
    if ifname is None or not (CTRL_DIR / ifname).exists():
        return out
    ctl = Control(ifname)
    try:
        out["running"] = True
        joined = ctl.joined()
        if joined is not None:
            out["ssid"], out["name"] = joined.hex(), name_of(joined)
        out["saved"] = [{k: n[k] for k in ("ssid", "name")} for n in ctl.saved()]
    finally:
        ctl.close()
    return out


def scan() -> List[dict]:
    ctl = control()
    try:
        ctl.ok("ATTACH")
        reply = ctl.request("SCAN").strip()
        if reply not in ("OK", "FAIL-BUSY"):
            raise Failure(EXIT_NO_ANSWER, f"wpa_supplicant refused SCAN: {reply}")
        # A scan already under way (FAIL-BUSY) ends with the same event. If
        # none comes in time, what the last scan found is shown.
        until = time.monotonic() + SCAN_WAIT
        while (event := ctl.event(until)) is not None:
            if event.startswith(("CTRL-EVENT-SCAN-RESULTS", "CTRL-EVENT-SCAN-FAILED")):
                break
        saved = {n["ssid"] for n in ctl.saved()}
        joined = ctl.joined()
        networks = ctl.results()
    finally:
        ctl.close()
    current = joined.hex() if joined is not None else ""
    for network in networks:
        network["saved"] = network["ssid"] in saved
        network["current"] = network["ssid"] == current
    networks.sort(key=lambda n: (not n["current"], -n["signal"], n["name"]))
    return networks


def connect() -> dict:
    request = read_request(("ssid",), ("passphrase",))
    require_allowed()
    ssid = ssid_from(request)
    passphrase = passphrase_from(request)
    ctl = control()
    try:
        ctl.ok("ATTACH")
        chosen = [n for n in ctl.saved() if n["ssid"] == ssid.hex()]
        found = {n["ssid"]: n for n in ctl.results()}.get(ssid.hex())
        security = found["security"] if found else ("psk" if passphrase is not None else "open")
        if chosen and passphrase is None:
            network, new = chosen[0]["id"], False
        else:
            if security in ("enterprise", "wep"):
                raise Failure(EXIT_UNSUPPORTED, f"this console cannot join a network that asks for {security}")
            if security in ("psk", "sae") and passphrase is None:
                raise Failure(EXIT_USAGE, "this network asks for a passphrase")
            added = ctl.request("ADD_NETWORK").strip()
            if not added.isdigit():
                raise Failure(EXIT_NO_ANSWER, f"wpa_supplicant refused ADD_NETWORK: {added}")
            network, new = int(added), True
        try:
            if new:
                ctl.ok(f"SET_NETWORK {network} ssid {ssid.hex()}")
                if passphrase is not None:
                    if len(passphrase) == 64 and re.fullmatch(r"[0-9a-fA-F]{64}", passphrase):
                        ctl.ok(f"SET_NETWORK {network} key_mgmt WPA-PSK WPA-PSK-SHA256")
                        ctl.ok(f"SET_NETWORK {network} psk {passphrase.lower()}")
                    else:
                        # WPA2 and WPA3 alike: protected management frames
                        # where the network offers them.
                        ctl.ok(f"SET_NETWORK {network} key_mgmt WPA-PSK WPA-PSK-SHA256 SAE")
                        ctl.ok(f"SET_NETWORK {network} ieee80211w 1")
                        ctl.ok(f'SET_NETWORK {network} psk "{passphrase}"')
                elif security == "owe":
                    ctl.ok(f"SET_NETWORK {network} key_mgmt OWE")
                    ctl.ok(f"SET_NETWORK {network} ieee80211w 2")
                else:
                    ctl.ok(f"SET_NETWORK {network} key_mgmt NONE")
            # Only what follows the choice counts.
            ctl.events.clear()
            ctl.ok(f"SELECT_NETWORK {network}")
            outcome = EXIT_NOT_REACHED
            until = time.monotonic() + CONNECT_WAIT
            while (event := ctl.event(until)) is not None:
                if event.startswith("CTRL-EVENT-CONNECTED"):
                    outcome = 0
                    break
                if event.startswith("CTRL-EVENT-SSID-TEMP-DISABLED") and "reason=WRONG_KEY" in event:
                    outcome = EXIT_WRONG_KEY
                    break
            if outcome != 0:
                raise Failure(outcome, "the passphrase was refused" if outcome == EXIT_WRONG_KEY
                              else f"the network was not reached in {CONNECT_WAIT:g} s")
        except Failure:
            # Not joined, whichever step failed: a network added for this
            # attempt is none of the player's choices and goes, and every
            # chosen network may be joined again by itself. Both said
            # quietly, so that what is reported is why the attempt failed.
            if new:
                quietly(ctl, f"REMOVE_NETWORK {network}")
            quietly(ctl, "ENABLE_NETWORK all")
            raise
        # Joined: a new choice replaces an older one of the same network,
        # and every chosen network may be joined again by itself.
        if new:
            for old in chosen:
                ctl.ok(f"REMOVE_NETWORK {old['id']}")
        ctl.ok("ENABLE_NETWORK all")
        ctl.ok("SAVE_CONFIG")
    finally:
        ctl.close()
    return {"ssid": ssid.hex(), "name": name_of(ssid), "connected": True}


def forget() -> dict:
    ssid = ssid_from(read_request(("ssid",)))
    ctl = control()
    try:
        chosen = [n["id"] for n in ctl.saved() if n["ssid"] == ssid.hex()]
        for network in chosen:
            ctl.ok(f"REMOVE_NETWORK {network}")
        if chosen:
            ctl.ok("SAVE_CONFIG")
    finally:
        ctl.close()
    return {"ssid": ssid.hex(), "forgotten": len(chosen)}


def wifi(word: str) -> dict:
    if word == "on":
        require_allowed()
    done = systemctl("start", f"mun-wifi-switch@{word}.service")
    if done.returncode != 0:
        raise Failure(done.returncode, f"Wi-Fi {word}: {done.stderr.strip()}")
    return {"on": word == "on"}


def internet(word: str) -> dict:
    done = systemctl("start", f"mun-internet-switch@{word}.service")
    if done.returncode != 0:
        raise Failure(done.returncode, f"internet {word}: {done.stderr.strip()}")
    return {"internet": word == "on"}


# --------------------------------------------------------- the console's own

def switch(word: str) -> None:
    """Outside the shell's sandbox: keep the choice, then act on it."""
    STATE_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    if word == "off":
        OFF.touch(mode=0o600)
        systemctl("stop", UNIT)
    else:
        OFF.unlink(missing_ok=True)
        done = systemctl("start", UNIT)
        if done.returncode != 0:
            raise Failure(done.returncode, f"could not start {UNIT}: {done.stderr.strip()}")


def put_wired_dropin(on: bool) -> None:
    """The runtime drop-in that brings the wired links up, in place or not."""
    if on:
        WIRED_DROPIN.parent.mkdir(parents=True, exist_ok=True)
        # DHCP and router advertisements named again: a development image's
        # own drop-in, read before this one, keeps the cable to its
        # link-local address for the laboratory until the player allows more.
        WIRED_DROPIN.write_text("# Written by mun-network: the player allowed the console to connect.\n"
                                "[Link]\nActivationPolicy=up\n\n[Network]\nDHCP=yes\nIPv6AcceptRA=yes\n")
        # systemd-networkd reads it as its own unprivileged user, and the
        # units that write it run with UMask=0077: left as created, the
        # directory and the file are root's alone, networkd skips them
        # without a word and the cable never asks for an address.
        for directory in (NETWORKD_RUN, WIRED_DROPIN.parent):
            os.chmod(directory, 0o755)
        os.chmod(WIRED_DROPIN, 0o644)
    else:
        WIRED_DROPIN.unlink(missing_ok=True)


def internet_switch(word: str) -> None:
    """Outside the shell's sandbox: keep the player's answer, then act on it."""
    INTERNET_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    if word == "on":
        ALLOWED.touch(mode=0o600)
        put_wired_dropin(True)
        networkctl("reload")
        for link in wired_links():
            networkctl("up", link)
        if not OFF.exists():
            systemctl("start", UNIT)
    else:
        ALLOWED.unlink(missing_ok=True)
        put_wired_dropin(False)
        networkctl("reload")
        for link in wired_links():
            networkctl("down", link)
        systemctl("stop", UNIT)


def internet_boot() -> None:
    """mun-internet.service, before systemd-networkd reads its files: the
    wired links come up by themselves only with the player's answer."""
    put_wired_dropin(allowed())
    print("mun-network: the console " + ("may" if allowed() else "may not") + " connect")


def run_wifi() -> None:
    """mun-wifi.service: wpa_supplicant on the radio, with the networks
    chosen. A console without a radio ends here, quietly: nothing waits for
    Wi-Fi."""
    if OFF.exists():
        print("mun-network: Wi-Fi is off")
        return
    if not allowed():
        print("mun-network: the console is not allowed to connect; Wi-Fi not started")
        return
    until = time.monotonic() + RADIO_WAIT
    while (ifname := interface()) is None:
        if time.monotonic() >= until:
            print(f"mun-network: no wireless interface after {RADIO_WAIT:g} s; Wi-Fi not started")
            return
        time.sleep(0.5)
    STATE_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not CONFIG.exists():
        descriptor = os.open(CONFIG, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "wb") as sink, DEFAULT_CONFIG.open("rb") as source:
            shutil.copyfileobj(source, sink)
    sys.stdout.flush()
    os.execv(WPA_SUPPLICANT, [WPA_SUPPLICANT, "-i", ifname, "-c", str(CONFIG), "-D", "nl80211"])


USAGE = "usage: mun-network state | scan | connect | forget | wifi on|off | internet on|off"


def main(argv: List[str]) -> int:
    words = argv[1:]
    try:
        if words == ["state"]:
            print(json.dumps(state()))
        elif words == ["scan"]:
            print(json.dumps(scan()))
        elif words == ["connect"]:
            print(json.dumps(connect()))
        elif words == ["forget"]:
            print(json.dumps(forget()))
        elif len(words) == 2 and words[0] == "wifi" and words[1] in ("on", "off"):
            print(json.dumps(wifi(words[1])))
        elif len(words) == 2 and words[0] == "internet" and words[1] in ("on", "off"):
            print(json.dumps(internet(words[1])))
        elif len(words) == 2 and words[0] == "switch" and words[1] in ("on", "off"):
            switch(words[1])
        elif len(words) == 2 and words[0] == "internet-switch" and words[1] in ("on", "off"):
            internet_switch(words[1])
        elif words == ["internet-boot"]:
            internet_boot()
        elif words == ["run-wifi"]:
            run_wifi()
        else:
            print(f"mun-network: {USAGE}", file=sys.stderr)
            return EXIT_USAGE
    except Failure as failure:
        print(f"mun-network: {failure}", file=sys.stderr)
        return failure.code
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

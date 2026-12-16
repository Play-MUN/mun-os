# mun-network

The console's network, for MUN Shell's welcome and Settings › Network.
Nothing connects, cable or Wi-Fi, until the player allows the console to
go online: the welcome asks at the first start and after a console reset,
and Settings › Network changes the answer. Once allowed, a cable needs
nothing more (DHCP, `systemd-networkd`,
`os/mkosi/mkosi.extra/usr/lib/systemd/network/`), Wi-Fi joins only the
networks the player chose, and nothing in playing, saving or launching
waits for a network ([architecture](../../docs/architecture.md), Offline).

| Piece | What it does |
| --- | --- |
| `network.py`, installed as `/usr/local/libexec/mun-network` | The helper the shell asks, through sudo, and the units run |
| `deploy/mun-wifi.service` | Waits for the radio (up to 60 s: the Q6A's is a USB device that loads its firmware some seconds into the boot), then runs wpa_supplicant on it with the networks chosen; a console without a radio, or with Wi-Fi off, ends it quietly |
| `deploy/mun-wifi-switch@.service` | Wi-Fi on or off: keeps the choice in `/var/lib/mun-wifi/off` and starts or stops `mun-wifi.service` |
| `deploy/mun-internet.service` | At every start, before `systemd-networkd`: brings the wired links up only if the player allowed the console online |
| `deploy/mun-internet-switch@.service` | Internet on or off: keeps the answer in `/var/lib/mun-internet/allowed`, brings the wired links up or down and starts or stops `mun-wifi.service` |
| `deploy/wifi-default.conf` | wpa_supplicant's first configuration (no Wi-Fi Direct), copied to `/var/lib/mun-wifi/networks.conf` |
| `20-mun-wired.network` (the image's) | The cable's address by DHCP, its link left down (`ActivationPolicy=manual`) until the internet is allowed |
| `25-mun-wireless.network` (the image's) | The address by DHCP once a network is joined, as on a cable |

## What the shell may ask

Run as root through the shell's sudoers rule
(`services/mun-shell/deploy/mun-shell.sudoers`, these exact words):

| Words | Standard input | Answer on standard output |
| --- | --- | --- |
| `state` | — | `{"radio", "interface", "internet", "on", "running", "ssid", "name", "saved": [{"ssid", "name"}]}` |
| `scan` | — | `[{"ssid", "name", "signal", "security", "saved", "current"}]`, one per network at its strongest, the one joined first, then by signal; hidden networks left out |
| `connect` | `{"ssid": HEX, "passphrase": TEXT}`; the passphrase left out for an open network or one already chosen | `{"ssid", "name", "connected": true}` |
| `forget` | `{"ssid": HEX}` | `{"ssid", "forgotten": N}` |
| `wifi on`, `wifi off` | — | `{"on"}` |
| `internet on`, `internet off` | — | `{"internet"}` |

- **An SSID travels as hex**, both ways: it is up to 32 bytes of anything.
  `name` is the same SSID decoded for showing (UTF-8 where it is, a
  replacement character for anything else), never sent back.
- **`security`**: `open`, `psk` (WPA2, or WPA2 and WPA3 together), `sae`
  (WPA3 only), `owe` (enhanced open), `enterprise` or `wep`. The console
  joins the first four; the last two are refused (65).
- **A passphrase** is 8 to 63 printable ASCII characters, or the key itself
  as 64 hex digits. It comes on standard input, never on a command line,
  and is never printed. wpa_supplicant keeps it in
  `/var/lib/mun-wifi/networks.conf`, readable by root alone: WPA3 needs the
  passphrase itself, not a key derived from it.
- **Joining** waits up to 25 s for the network. A new choice is kept only
  once joined; a refused passphrase, a network not reached, or any step
  of the new choice's configuration that wpa_supplicant refuses leaves the
  choices as they were. A new passphrase for a network already chosen
  replaces the old one once it works.

Exit status: 0 done; 64 refused (a word or a value not accepted, a
passphrase missing); 65 a network this console cannot join; 66 the
passphrase was refused; 67 the network was not reached in time; 69 no
radio, Wi-Fi off, or the internet not allowed (`connect` and `wifi on`
then refuse); 70 wpa_supplicant did not answer, or refused a step;
systemctl's status when turning Wi-Fi or the internet on or off fails.

## How it works

- **wpa_supplicant keeps the networks.** The helper speaks to it over its
  control socket (`/run/wpa_supplicant/<interface>`): `LIST_NETWORKS`,
  `SCAN` and its results, `ADD_NETWORK`, `SELECT_NETWORK` and the events
  that follow, `SAVE_CONFIG`. wpa_supplicant joins the networks chosen
  again by itself at every start.
- **The helper writes nothing.** Run by the shell, it runs inside the
  shell's sandbox: a read-only system and a private `/tmp`. Its own end of
  the control socket is an abstract address, which wpa_supplicant answers
  from outside that `/tmp`; wpa_supplicant saves the networks; Wi-Fi on or
  off is kept by `mun-wifi-switch@on|off.service`, which runs outside it.
- **The internet is the player's.** `/var/lib/mun-internet/allowed`
  (root's alone) is the answer; without it the wired links stay down and
  `mun-wifi.service` does not run wpa_supplicant. A link brought up is
  told so for this start only: a drop-in in `/run/systemd/network/`
  turns `ActivationPolicy=manual` into `up` and `networkctl` reloads and
  brings each wired link up; withdrawing removes it and brings them down.
  Wi-Fi's own on or off is kept apart, and comes back as it was when the
  internet is allowed again.
- **The radio** is the first wireless interface by name. The Q6A's radio
  (a Quectel FCU760K, AIC8800D80 over USB) needs drivers and firmware the
  image does not carry yet; until they are there, Settings says there is no
  Wi-Fi adapter.
- **A console reset** empties `/var/lib/mun-wifi/` and
  `/var/lib/mun-internet/` (services/mun-reset): Wi-Fi is on again and
  knows no network, and the internet is not allowed until the welcome
  asks again.

## Checks

`tests/test_network.py`, in `make check`: the helper as a process against a
stand-in wpa_supplicant that answers on a control socket and sends its
events; systemctl, networkctl and wpa_supplicant as stand-ins that record
how they were called; and the sudoers rule, which names exactly the words
above.

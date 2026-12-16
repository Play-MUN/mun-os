# mun-bluetooth

The console's Bluetooth controllers, for MUN Shell's Settings › Controllers:
which adapter there is, the controllers paired, looking for a controller
in pairing mode, pairing it, disconnecting it by hand and forgetting it. BlueZ (`bluetoothd`, Debian's
`bluez`) keeps the pairings in `/var/lib/bluetooth` and connects a
controller again by itself when it wakes, since each one paired here is
trusted. Without an adapter `bluetoothd` does not start, and the helper
says there is none.

## What the shell may ask

Run as root through the shell's sudoers rule
(`services/mun-shell/deploy/mun-shell.sudoers`, these exact words),
installed as `/usr/local/libexec/mun-bluetooth`:

| Words | Standard input | Answer on standard output |
| --- | --- | --- |
| `state` | — | `{"adapter", "powered", "devices": [{"address", "name", "icon", "kind", "paired", "connected", "trusted", "blocked", "signal"}]}`, the devices paired, the connected ones first |
| `scan` | — | The controllers, keyboards and mice found in 10 s that are not paired and have a name, by signal: `[{"address", "name", "icon", "kind", …}]` |
| `pair` | `{"address": "AA:BB:CC:DD:EE:FF"}` | `{"address", "name", "paired": true, "connected"}` |
| `forget` | `{"address": "AA:BB:CC:DD:EE:FF"}` | `{"address", "forgotten"}` |
| `disconnect` | `{"address": "AA:BB:CC:DD:EE:FF"}` | `{"address", "connected": false, "blocked": true}` |
| `connect` | `{"address": "AA:BB:CC:DD:EE:FF"}` | `{"address", "connected", "blocked": false}` |
| `release` | — | `{"released": [address, …]}`, the devices that were kept away |

- **An address** is six pairs of hex digits in capitals, separated by
  colons, as BlueZ writes it; anything else is refused before BlueZ sees
  it.
- **Pairing** is Just Works, as controllers ask for. While it lasts,
  bluetoothctl answers BlueZ's pairing questions, by default and with no
  input and no output (`--agent NoInputNoOutput`, then `default-agent`):
  BlueZ refuses a pairing while nothing at all is registered to answer
  them, and accepts by itself, never asking, a pairing it started of a
  device that asks for no PIN or passkey. A device that wants a PIN or a
  passkey typed refuses (66); if bluetoothd does not register bluetoothctl
  for that, the pairing stops before it starts (70). A device paired is trusted, then connected;
  one that pairs but does not connect at once is still paired
  (`connected: false`) and connects when it wakes.
- **Only what can drive the console is offered.** A scan lists a device
  that says it is a controller, a keyboard or a mouse (`kind`), by
  BlueZ's icon, the class of a classic device (a peripheral whose minor
  class says gamepad, joystick, keyboard or pointing device) or the
  appearance of a Low Energy one. A computer, a phone, a television or
  headphones in range are never listed, nor is a device that says nothing
  about itself.
- **Disconnecting by hand keeps the device away.** A controller that is on
  connects again by itself within seconds of a plain disconnection, so
  `disconnect` also sets BlueZ's `Blocked` on it: it stays paired and is
  refused until `connect` (that device; `connected` says whether it
  answered, and one that is off connects when it wakes) or `release`
  (every device kept away) clears it. BlueZ keeps `Blocked` across a
  restart. The shell asks for `release` when nothing is left to drive the
  console, and has a controller that comes back then confirm with A and B
  (`services/mun-shell/qml/stage/Pairing.qml`). A device that is not
  paired is neither disconnected nor connected (67).
- **A device chosen that BlueZ no longer lists** (found by an earlier scan
  and gone since) is looked for again for 6 s before it is given up (67).

Exit status: 0 done; 64 refused (a word or a value not accepted); 66 the
device refused to pair; 67 the device was not reached (not found, not in
pairing mode, or gone); 69 no Bluetooth adapter; 70 bluetoothd did not
answer.

## Links out of Sniff

`mun-bluetooth-links` (`links.py`, installed as
`/usr/local/libexec/mun-bluetooth-links`, run as root by
`mun-bluetooth-links.service`) requests active mode for the adapter's
classic ACL links. This applies to other classic peripherals too. Sniff is the link's power-saving mode, in which the two radios
meet only at intervals. On the Dragon Q6A's radio a DualShock 4-type
controller let into Sniff stopped reaching the console for up to 20.5 s at a
time, then delivered a few reports at once and skipped the rest; held active
on the same link it delivered every report for two minutes, none later than
25 ms. A controller spends some more battery that way, which a console
accepts for its input.

- It starts with the console and waits for the adapter: its unit has no
  condition on one. The kernel registers Bluetooth about a second after the
  unit is started, and systemd does not start again a unit it skipped.
- When the adapter comes up, at start and each time it is initialised
  again, its default link policy (which new links take) becomes role switch
  only, without Sniff, Hold or Park; each link already up gets that policy
  and is asked to leave Sniff.
- Each new ACL link gets the same policy as it completes.
- A link that reports it entered Sniff anyway gets the policy again and is
  asked to leave it.

It reads the adapter's events on one raw HCI socket (Link Policy commands,
Bluetooth Core 5.4, Vol 4, Part E, 7.2; it needs `CAP_NET_RAW`, the only
capability its unit keeps) and checks each link policy by reading it back after a successful write.
Its logs identify a link by its temporary handle. A policy read confirms
the setting only. Actual input intervals need a separate measurement. A
radio may keep fewer bits than asked for; what matters is that Sniff is not
among them. It pairs, connects and forgets nothing: bluetoothd does.

## How it works

- **D-Bus through busctl.** Every question and request but the scan is a
  call to BlueZ's objects (`GetManagedObjects`, `Device1.Pair`, `Trusted`,
  `Device1.Connect`, `Adapter1.RemoveDevice`). The helper reads busctl's
  own typed answer (the signature, then the values, as busctl's command
  line takes them), not its JSON: a device in range that advertises
  manufacturer data (`ManufacturerData`, a dictionary with integer keys,
  which most phones do) makes busctl's JSON of the whole answer fail, and
  the adapter would read as absent. An answer that cannot be read is no
  answer (70). An adapter that is off is powered on before a scan or a
  pairing.
- **The scan is bluetoothctl's** (`--timeout 10 scan on`): BlueZ stops a
  discovery as soon as the client that started it leaves, and busctl leaves
  at once.
- **The helper writes nothing.** Run by the shell, it runs inside the
  shell's sandbox; bluetoothd keeps what changes.
- **A console reset** empties `/var/lib/bluetooth` (services/mun-reset):
  every controller has to be paired again.
- **The Q6A's radio** (a Quectel FCU760K) needs its driver, which the
  `q6a-dev` profile builds into its image (`os/README.md`, pinned packages).

## Checks

`tests/test_bluetooth.py`, in `make check`: the helper as a process against
stand-ins for busctl and bluetoothctl that answer as BlueZ does and record
how they were called; and the sudoers rule, which names exactly the words
above. `tests/test_bluetooth_links.py`: what mun-bluetooth-links sends for
each thing the adapter reports, against packets written out from the
specification; and the unit as `deploy/stage.sh` installs it, which must
start without an adapter and be restarted if it ends. Its socket loop needs
Linux and an adapter: it is checked on a console, after a power-on, not
after a `systemctl start`.

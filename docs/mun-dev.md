# MUN Dev: the development board profile (experimental)

**English** · [Español](es/mun-dev.md)

MUN Dev is how MUN™ OS is developed on real hardware when a virtual console
is not enough: the Radxa Dragon Q6A (Qualcomm QCS6490, Adreno 643 graphics),
the board MUN is built on, with a display on HDMI, a controller, wired
network and its microSD slot. The `q6a-dev` profile of the image build makes
MUN OS for it.

**It is not the console yet.** The image says what it is (`environment =
"radxa-dragon-q6a"`, `release = false`), the assembled console has its own
parts and enclosure, and nothing on this page is a hardware qualification. The profile is experimental: it
exists so that the system meets a real GPU, a real display, real sound and
a real card, and it changes as that work does.

## What you get, and what you do not

- **The profile, in source.** Everything that makes the image is in
  [`os/mkosi/mkosi.profiles/q6a-dev/`](../os/mkosi/mkosi.profiles/q6a-dev/):
  you build the image yourself.
- **No downloadable image.** A preview release carries the QEMU image only.
  This profile installs packages that Debian does not have (the board's
  kernel, its GPU and audio DSP firmware, its audio topology, its radio's
  firmware and driver source:
  [`pinned-packages.json`](../os/mkosi/mkosi.profiles/q6a-dev/pinned-packages.json)
  names each with its source), some of it firmware that states no licence of
  its own, and `./mun dev sources` does not gather their source
  ([pinned packages](../os/README.md#pinned-packages)). Until that is
  settled, no image of this profile is published.
- **No support promise.** It is the board on our desk, with the displays and
  cards we have.

## Build and install

```sh
./mun dev build --profile q6a-dev --name NAME
```

The result is `mun-os-<version>-radxa-dragon-q6a.img.xz` under
`.local/mun/builds/NAME/`, the whole disk, with its `BUILD-INFO.json`
([image build](../os/README.md#profiles)). Write it to the board's eMMC, or
to a microSD card to start from the slot; everything on the target is
replaced:

```sh
xz -dc mun-os-<version>-radxa-dragon-q6a.img.xz | sudo dd of=/dev/DEVICE bs=4M conv=fsync
```

We write the eMMC from the vendor's system started from a microSD card, and
read it back against the image. The board's firmware must start the eMMC
before the slot for a card in the slot to be read by the console and not
booted. The board we use has firmware 6.0.251230 in its SPI flash, as it
came; we have not updated it. The profile boots through a plain boot entry
rather than a unified kernel image because a report about a later firmware
(6.0.260120) says that one restarts on such images; we have not tried
either on this board.

The image carries no SSH key: add yours to `/root/.ssh/authorized_keys` on
the installed system. The wired network takes an address by DHCP, and its
names through the DNS servers of the same answer (`systemd-resolved`, so
the clock's time server is found); SSH accepts keys only.

## What the profile does differently

- **Kernel and boot.** Radxa's kernel and device tree, started through
  Type 1 boot entries; a hidden menu with entries that print the boot on
  HDMI, for diagnosis (a key held at power-on shows it). Its "MUN OS
  diagnostic" entry starts the board without the interface and opens a root
  shell on tty1, HDMI and a USB keyboard, with no password
  (`systemd.debug_shell=tty1`,
  [`mkosi.postoutput`](../os/mkosi/mkosi.profiles/q6a-dev/mkosi.postoutput)).
  Anyone who can hold a key at power-on has root: the entry is there for a
  development board and must not be carried into a console image.
- **Display.** The shell draws through the GPU (Qt's eglfs on KMS, Mesa's
  freedreno) at 1920x1080 and 60 Hz whatever the display prefers, and the
  kernel starts in that mode too. The link is capped at 8 bits per channel
  (the board's DisplayPort-to-HDMI bridge washes out 10-bit input), and the
  cap is set before anything is shown.
- **The start.** The console shows MUN's standby picture from the moment
  the system can draw, then its start-up with sound. The board's firmware
  waits 1 s for a key at power-on instead of its 5: this is a setting of the
  firmware, kept in its flash, that the image imposes at every boot
  (`/usr/lib/mun/board-firmware-wait`); F2 and F12 at power-on still reach
  its menus, and masking `mun-board-firmware-wait.service` keeps another
  wait.
- **Sound.** On HDMI, through the board's audio DSP. The sound card comes
  up about 10 s into the boot (the vendor's kernel waits 5 s for an answer
  from the DSP), so the shell loads meanwhile and its start-up waits for the
  sound, up to 30 s (`MUN_SHELL_SOUND_WAIT`). The sound card appears a moment
  before its route to HDMI is set, and a device opened in between plays to
  nothing and fails: within that wait the shell opens the device only once
  the file the board's route script writes exists
  (`MUN_SHELL_SOUND_READY=/run/mun-board-audio/route-set`, set by the
  profile's drop-in for the shell's unit). A DSP whose services do not
  reach Linux has its link reset once.
  No saved mixer state is restored: on this board that restore turned the
  route to HDMI off.
- **Cards.** A card image written whole to a microSD card is read as a
  card in the board's slot (`MUN_CARDD_SLOTS`,
  [card service](../services/mun-cardd/README.md)).
- **Network.** The wired link keeps out of the PCIe power states L1.1 and
  L1.2. It can still go down: see *Known limits*.
- **Support.** A diagnostic dump on the boot partition at every boot and
  shutdown, and one line per boot about how the console started (times,
  sound, start-up, failed units), read over SSH with
  `/usr/lib/mun/board-report`.

The profile's [`mkosi.conf`](../os/mkosi/mkosi.profiles/q6a-dev/mkosi.conf)
says why each of these is there.

## What has been checked

We ran these checks on one Q6A, with a person at the display unless a row
says otherwise. Each build's `BUILD-INFO.json` identifies its commit, and a
result belongs to the build it was obtained with. The November checks refer
to earlier builds, and the 20 December results cover the system in
v0.1.0-dev.6. What came after is in
[a table of its own](#builds-on-the-way-to-v010-dev61).

| What | State |
| --- | --- |
| Arrival of a card, navigation, playing MUN Collect and coming back, a save written to the physical card, safe and abrupt removal | Checked on 13 November 2026, with an earlier image installed on the eMMC |
| Reef behind the menus (MUN Shape's motion), dimming after ten minutes, *Reduce motion* | Checked the same day: left running for 33.6 minutes with no restart of the shell or of the services, the display dimming after ten. Frame times were not recorded in that run and it says nothing about a frame rate: [where the motion stands](shape-motion.md#where-it-stands) has what was measured on this board then, when the motion did not hold 60 frames a second |
| Start-up: one change of picture after the firmware's, standby picture, sound from its first note | Checked on 14 November 2026 on three kinds of start (after unplugging, after a power cut, power button), with a television; with the November candidate's shell and board files on the earlier installation |
| An earlier candidate's image installed whole, and a walk on it | Checked on 16 November 2026: build `20261115T203329Z-4fcdda77249c` (commit `4fcdda7`) installed whole on the eMMC and read back; start-up (picture and sound), Reef on Home, a card put in and pulled while running, safe removal, playing MUN Collect and coming back, a save written to the card, power-off from the menu. A change of resolution and a save read back after a new insertion were not part of that walk |
| Installation on 20 December 2026 | We installed `20261220T125618Z-3be61b834089` on the NVMe SSD and verified it by reading it back. The build used the same source tree as `75ec2bd`. The only changes for v0.1.0-dev.6 after that commit were documentation and host tools. |
| Start-up and power | The system reported four starts of about 17 s each with no failed service. Three followed a full power-off, once automatically after two hours without input and twice from the menu. |
| Controller and network | The controller reconnected after every start. We also paired it again in Settings › Controllers. Ethernet and network time worked. |
| Game and saves | On the first launch of a Godot 3.6.3 test game (`linux-arm64-gl-v0`), the launcher recorded the first picture after 1.75 s. The game restored its save after each power cycle and after *Reset settings*. Holding the system button during play closed the game. |
| Front display | The display service logged 57 frames sent and 0 dropped in the test game. It also reported no drops during the console's own scenes. |
| Outside the 20 December tests | Starting without the front display, 20 launches in a row, holding the system button during loading, *Reset console*, both ends of the volume range and disconnecting the television while running. Launches in a row and the television were tried with later builds, below. |
| A start with no sound device | Pending on the board; the shell's own checks cover it |
| Displays | A 1080p monitor, a 3440x1440 monitor (the shell at 1080p) and a television, all on HDMI |
| Controllers | One pad, a GameSir Nova Lite over Bluetooth, drove the menus on this board with an earlier laboratory image, Bluetooth set up by hand. From v0.1.0-dev.6 on, Settings › Controllers pairs them ([`services/mun-bluetooth`](../services/mun-bluetooth/README.md)): in December 2026 a DualShock 4-type pad, paired there on build `20261213T193241Z-a1478649703b` with Bluetooth files installed by hand, came back by itself about 14 s after a cold power-on and sent a report every 9 ms (median; 26 ms at most over 150 s). One pad of one kind, on one board |

### Builds on the way to v0.1.0-dev.6.1

These are the last four builds we wrote to the NVMe SSD, from 26 to 28
December 2026, each read back against its image. **None of them is
v0.1.0-dev.6.1 itself.** After the last one the interface changed in three
things that have not been on the board: the layout of the start-up's first
screen, what is said on coming back from a game, and the sound of *Play*,
which is gone. The games were our own small samples, except the large one
that two rows name.

| Build | How | Results |
| --- | --- | --- |
| `20261226T210209Z-7433ce1bcbbe`, 26 December | A simulated controller, nobody at the display | 77 games opened and closed, 30 of them in a row. The Vulkan sample ran for 30 minutes at 60 pictures a second, with no reading over 43.6 °C; it is small and says nothing about a large game. A large game in Vulkan drew about 40 a second at 1080p, used 1,060 MiB at most and could be played 21 s after it was opened with its cache empty, 5 s with it filled. An executable of exactly 192 MiB was accepted in each of the three profiles, and one byte more was refused. A save of 8 MiB came back exact ten times out of ten with the processor and the memory loaded. The picture came back after the kernel was told, for 5 s, that the display was unplugged. **Reef behind Home missed too many refreshes**: up to 45 of the 540 in 9 s with a controller, and from 136 to 169 without one. The next build corrects it |
| `20261227T152509Z-2bbd9b5758e9`, 27 December | A simulated controller | Reef behind Home, in seven windows of 9 s: at most 1 refresh missed of 540. Without a controller its world holds still, as intended. Its first picture came between 1.30 and 1.52 s after the interface started. The three samples that save, in C, Godot 3 and Godot 4, saved, found their progress and ended with code 0, twice each |
| `20261227T192121Z-e4c23d337a5d`, 27 December | The windows with a simulated controller, the start with a person | Seven more windows: at most 3 refreshes missed of 540. One start after the power had been cut with the console off: the questions of a first start, a controller paired there, and the large game with its cache empty, which could be played 18.8 s after it started and ended with code 0 |
| `20261228T134950Z-10d0c2b99499`, 28 December | A person, with a DualShock 4-type controller over Bluetooth | Three starts, the last two from the console switched off, with no failed service and no late picture in the start-up. The questions of a first start are not asked again; the language and the controller stay, and internet, turned off in Settings, is still off at the next start. The samples in C and Godot 4 found their progress after a power-off. Inside the Vulkan sample the controller switched itself off after 10 minutes and came back 3 min 47 s later: the game obeyed it again and ended with code 0. The console says nothing while it is away. With the television unplugged for 8 s inside the Godot 4 sample, the picture came back and the game went on; the kernel logged an audio timeout, and sound was heard again in the menus. A test game drew 304 frames on the front display, with none dropped |

Not checked on the board with any of the four: joining a Wi-Fi network,
starting without the front display, changing between two microSD cards with
the same game, a card that cannot be read, and the sound inside a game after
the television comes back.

## Known limits

- The 5 s the vendor's kernel waits for the audio DSP are part of every
  start.
- The reset of a DSP whose services do not arrive has been done by hand on
  the one boot that needed it; the automatic one has not met such a boot
  yet.
- **The wired network can go down.** On our board, in its case, the wired
  link went down while the board ran, at moments when the board was touched
  (a card put in or taken out, the power button) and once with no card in
  (16 November 2026). The kernel reports PCIe completion timeouts on the
  network's link, and the link comes back at the next start. The cause
  remains undetermined. The console goes on: cards, games and saves work.
- Until it reaches a time server, the console's clock can be wrong: on 20
  December 2026 our board started at a date in 2147 until the wired
  network brought the time, which was then written to the board's clock.
  Whether that clock keeps the time while the board is off has not been
  checked.
- Sound is HDMI only. The radio's driver and firmware are in the image, and
  Wi-Fi joins networks from Settings › Network, and Bluetooth
  controllers pair from Settings › Controllers; on this board each has been
  checked with one network and one pad, no more.
- Power cuts have been survived, not studied: nothing here establishes
  what a card or the system disk holds after one.
- These measurements apply only to the Q6A and configurations tested here.

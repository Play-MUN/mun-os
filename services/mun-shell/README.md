# MUN Shell

The console's interface: the start-up, the stage (Home, and an arc at the
foot with Games, Universe, Home, Settings, Power off and Restart), a game's
pre-screen with its own row of options, playing and the session result,
safe eject, settings (language, clock, resolution, colour range, safe area,
interface sounds, automatic power off), the menus' sounds, information about the console and a clean power-off or restart, asked first, in
English or Spanish. What the console cannot do yet is shown in its place as
"Not available yet", never imitated. Launch contract:
[docs/runtime.md](../../docs/runtime.md).

The shell starts the stage (*The stage*), the interface that replaces Home
and its menu arcs; `MUN_SHELL_DESIGN=orbital` brings that interface back,
and most of what follows describes it, as the stage reuses its settings,
sounds, states and contracts.

Qt 6 Quick renders with the software scene graph through Qt's `linuxfb`
plugin, drawing into DRM dumb buffers with page flips: no display server
and no GPU dependency. When the shell stops for a game it releases the
display, and a game drawing on `/dev/fb0` has it (see *Display path*).
The same binary also runs on a graphics API (Qt's `eglfs` over a GPU's
OpenGL ES, on hardware that has one); it finds out which at run time and
draws the parts that depend on it accordingly (*How it is drawn*).

## Layout

| Path | Role |
| --- | --- |
| `src/main.cpp` | Process entry: waits for the display and has its mode chosen before Qt starts, loads the compiled-in fonts, tells QML whether this is the first start since boot, loads the QML module |
| `src/displaymode.*` | The display mode: the player's resolution if the display takes it, else the display's own (or, under a board's cap, the mode the cap picks); Qt's KMS configuration and the canvas's scale for it; the one-shot trial of a new mode; the wait for the display and the mode actually set, in the journal |
| `src/displaydevice.*` | The rules behind it, in standard C++ (no Qt, no libdrm): which DRM device is usable, what to say when none is, and which mode to start in under a cap |
| `src/systeminfo.*` | Real system facts read from `/proc`, `/sys`, `/etc/os-release`, `/usr/lib/mun/release`, `statvfs` and `getifaddrs` (identity, hardware, display, time zone, network interfaces), raw so the interface words them in its language |
| `src/shellsettings.*` | The player's settings, validated and kept in the service's state directory |
| `src/systemsounds.*` | The menus' sounds (move, enter, back), mixed on a worker thread and played through ALSA |
| `src/playbackhealth.h` | Whether the sound device plays what it is given at its rate (not just open), in standard C++, checked on the host |
| `src/startupclock.h`, `src/bootclock.*` | The start-up's clock: following its sound while it can be trusted, alone at real speed once not; in standard C++, checked on the host, and given to QML on the monotonic clock |
| `src/powercontrol.*` | Power and reset requests: runs `mun-power` and, for Reset console, `mun-reset request` through `sudo -n`; reports failure to the UI |
| `src/networkcontrol.*` | Settings › Network: the internet allowed or not (also the welcome's answer), the radio's state, a scan, joining and forgetting a network, Wi-Fi on or off, through `mun-network` ([services/mun-network](../mun-network/README.md)) run with `sudo -n`; a passphrase goes on its standard input, never on its command line |
| `src/bluetoothcontrol.*` | Settings › Controllers: the Bluetooth adapter, the controllers paired, a scan, pairing and forgetting one, through `mun-bluetooth` ([services/mun-bluetooth](../mun-bluetooth/README.md)) run with `sudo -n`; an address goes on its standard input |
| `src/controllers.h`, `qml/stage/Pairing.qml`, `qml/stage/Welcome.qml` | What can drive the console (the pads and keyboards `src/gamepads.*` counts, and each pad's battery: the power supply of scope Device on the pad's own HID device, read again every minute); a controller paired without menus while there is none; the welcome at a first start |
| `src/cardclient.*` | Mirror of the card service over its UNIX socket: snapshot, events, reconnection; exposes state, manifest, error, cover (data URL) and whether the active card arrived while the shell was watching to QML |
| `src/shape.*`, `src/contrast.h`, `src/readpalette.*` | A card's MUN Shape on the eligible surfaces: the export read and decoded off the GUI thread, its colours verified again with the contrast rule, the palette read from a cover, the phases of its coming in and leaving (*A game's identity*) |
| `src/pngchunks.h`, `src/decodingmarker.h` | What guards the reading of a card's images, in standard C++, checked on the host: the scan of a PNG's chunk headers before any image reader opens the file, and the marker that names the insertion being decoded, with the insertion a start skips for it |
| `src/soundcards.h` | The name of the system's first sound card, read from `/proc/asound/cards` for Settings › Sound › Output; in standard C++, checked on the host |
| `src/shapeworld.*`, `src/shapefront.h` | The package's world, prepared and painted on its own thread, and the fronts of its transitions |
| `src/motionscene.*`, `src/spritetrim.h`, `shaders/sprite.*` | The motion of a `mun-shape/1.1` package (draft, [docs/shape-motion.md](../../docs/shape-motion.md)): its images decoded off the GUI thread, one simulation drawn as one composed image or as scene graph nodes (on a graphics API, every run of things from one image as one node of quads), its reactions to the console's events |
| `src/framewatch.*` | The interface's frame and key timings while a world is drawn; the step down when navigation suffers |
| `src/renderinfo.*` | How the window is drawn: the software renderer or a graphics API, whether that API is accelerated, the renderer and render loop, in the journal |
| `src/memory.*` | Once the start-up is over, most of the memory the shell frees goes back to the system (glibc's thresholds fixed, then a trim) |
| `src/launchclient.*` | Client of `mun-launchd`: `launch(slot, serial, version)`, `release(serial)`, `acknowledge()`, launcher state and the last session result (read from `/run/mun/launch/last-result.json` at start, then over the socket) |
| `src/frontdisplay.*` | Client of `mun-displayd` ([services/mun-displayd](../mun-displayd/README.md)): Settings › Display › Front display (Off, Night, Normal, High) as the service holds it, whether a change was kept, and the player's activity: an application-wide filter sends `activity` at most once a second on any key press, the controllers' included, never which key; and `dashboard` once a start, when the dashboard is on the TV (the service ends its start-up scene and greets once a boot); and the console's language (`language`), told at the start ahead of the dashboard and again whenever the player changes it (`src/main.cpp`), so the service's scenes, its next start's included, are in it. With no service, the row says the display is not found |
| `src/backdrop.*`, `src/heroicon.*` | Home's painted layers: the network of light behind everything, and the large object of the entry in focus |
| `src/networknode.*`, `shaders/network.*` | The network on a graphics API: one geometry, built once, that the GPU places on every frame |
| `src/orbitalbackdrop.*`, `shaders/eclipse.*`, `shaders/wave.*` | Home's background in the orbital design: the night and its haze, the eclipse, the orbit and its dots, the waves; on a graphics API meshes and shaders moving at 10 frames a second, on the software renderer one still picture |
| `src/cssbox.*`, `src/blur.*` | Surfaces with CSS semantics (radii, gradients at any angle, outer and inset box shadows) and the blur they and the glows use |
| `src/surfacenode.*`, `shaders/box.*`, `shaders/shadow.*` | The same surfaces on a graphics API, drawn by the GPU from their parameters |
| `src/projectedview.*`, `qml/ProjectedLayer.qml` | Shows an item through a perspective transform: projected once per change into a copy (software renderer), or rendered into a layer that the GPU projects (graphics API) |
| `src/sceneclock.*` | One clock for the painted layers: a timer, or the frames the window renders |
| `src/shortintro.*`, `src/shortintromark.h`, `src/shortintroitem.*` | The start-up's picture, MUN's short intro, as a function of the sound's time, drawn on the CPU at the screen's size; the MUN mark it makes; the item that shows it. Not covered by the Apache License (`NAME-AND-LOGO.txt`) |
| `qml/Main.qml` | The scene, the navigation, the actions and the key handling |
| `qml/Panels.qml` | What each entry's panel and each dialog says, from the real state |
| `qml/Theme.qml`, `qml/I18n.qml` | Design tokens and motion; the two languages |
| `qml/KeyboardLayer.qml` | Text the console asks for (a Wi-Fi passphrase): a field and a keyboard on screen over everything; a controller moves over the keys, a keyboard types straight in (*The network*) |
| `qml/OrbitalMenu.qml`, `OrbitalNode`, `OrbitalIcon`, `OrbitalFocus`, `src/orbitalcard.*` | The orbital design's menus: the entries as nodes on the orbit's ring with their pills, their icons (each part painted once and moved by a transform), and the entry in focus large at the orbit's centre, the card object among them |
| `qml/ArcMenu.qml`, `ArcNode`, `DetailPanel`, `OptionRow`, `StatusBar`, `MoonPhase`, `ModalLayer`, `BootLayer`, `UiText`, `MarkText`, `Shadow`, `Material`, `Logo.js` | Components: the arcs and their entries, the panel and its options, the status line, dialogs, the start-up and power-off screen, text and shadows; the MUN logo |
| `tests/behaviour.py`, `tests/home_games.py` (which copy Home stands on), `tests/scenes/` | Behaviour regressions run on the compiled binary: offscreen with the software renderer, Home also through OpenGL on Xvfb (*A game's identity*), and the two drawing paths side by side (*On a graphics API*) |
| `tests/displaydevice_test.cpp`, `tests/startupclock_test.cpp`, `tests/playbackhealth_test.cpp`, `tests/pngchunks_test.cpp`, `tests/decodingmarker_test.cpp`, `tests/Makefile` | The display rules on fake sysfs trees and mode lists, the start-up's clock against sounds that stall, crawl, race, go back or recover, the device's health against devices that do, the chunk scan against PNGs that carry too much besides their pixels, and the decoding marker across starts; compiled and run on the host by `make check` |
| `tests/qml_test.js`, `tests/sources_test.py` | The logic the interface keeps in its QML files (the start-up's wait for the sound, the hand-overs of the screen, turning off, the options that need the launcher, the session's result in English), its own functions run under node against stand-ins, where node is installed; and what the sources and the units promise each other (the unit's memory ceiling, the board's sound file, the quiet retries of the sound device); both run by `make check` |
| `qml/stage/`, `src/stageimages.*`, `src/arcline.*`, `icons/`, `images/stage/`, `tools/icon_atlas.py` | The stage, the interface the shell starts (*The stage*): its design values, text, icons, top bar, navigation arc and hints, Home, Games, Universe, Settings and the dialogs; the pictures it is given; the icons' SVG sources, the atlas made from them and the tool that makes it |
| `fonts/` | Archivo, Michroma and Outfit, compiled in, with their licences |
| `sounds/` | The interface's sounds, compiled in: the menus' `move.wav`, `enter.wav`, `back.wav`, the console's events' (`game_return.wav`, `shape_exit.wav`, `eject.wav`, `shutdown.wav`, `success.wav`, `warning.wav`, `error.wav`, `controller_connect.wav`, `controller_disconnect.wav`); the start-up's sound is not among them: the image carries it (`/usr/share/mun-shell/startup.wav`, `MUN_SHELL_STARTUP_SOUND`) |
| `startup.wav` | The start-up's sound (16-bit 48 kHz stereo PCM), not compiled in: the image build installs it as `/usr/share/mun-shell/startup.wav`, under its own terms (`NAME-AND-LOGO.txt`) |
| `deploy/mun-shell.service` | systemd unit on tty1 as user `mun-shell` with the display (DRM) and evdev environment and the state directory |
| `deploy/mun-shell.sudoers` | Allows that user exactly the words of five root helpers: `mun-power`, `mun-reset`, `mun-time`, `mun-network` and `mun-bluetooth` |
| `deploy/mun-power` | Root-side helper with a fixed vocabulary in front of `systemctl` |
| `deploy/packages`, `deploy/build-packages` | Debian packages at run time and for compiling; the image build mirrors them in `os/mkosi/mkosi.conf` |
| `deploy/build.sh` | Compiles out of tree with a given build id; run by the image build |
| `deploy/stage.sh` | Installs a compiled shell, the unit, the power helper, the sudoers rule and `deploy/sysusers.conf` under a root directory, the image's |
| `deploy/standby-frame.py`, `deploy/standby.qml` | Make the standby picture from the shell just built: its own first frame at the first start of a boot, offscreen; run by the image build |
| `deploy/mun-standby`, `deploy/mun-standby.service` | Show the standby picture on the kernel's framebuffer as soon as the image's root is mounted |

Separation: the UI (QML) never touches the system; `SystemInfo` reads it;
`PowerControl` asks a root helper through a sudoers rule that names its
exact commands: `mun-power` with `poweroff` or `reboot`, and `mun-reset
request`, which only asks for a reset and refuses with a card in the slot or
a game running ([mun-reset](../mun-reset/README.md)); the reset itself is
never the shell's to run. The service runs unprivileged with
`ProtectSystem=strict`, and its unit bounds its memory (`MemoryMax=2G`,
`OOMPolicy=stop`): by itself the shell holds 150 to 250 MiB and what a
card may add is bounded, so only a fault reaches the ceiling, and it then
ends the shell alone, which starts again (*Recovery*), instead of the
kernel choosing a process among all of the console's.

## Identity

MUN Shell names the system from `/usr/lib/mun/release`, which a MUN OS image
build writes from its own metadata (`os/inputs.json` and the build profile):
*About this console* shows "MUN OS 0.1.0-dev · development · qemu-arm64"
with the machine, processor, memory, storage, display, network, kernel and
the build. A published release would say "release"; a system without that
file, its services installed outside an image build, says "MUN OS · lab
installation".

The look is MUN's night: a deep blue-black stage, lunar grey `#DAD7D1` for
type and surfaces, ash `#8F8C87` for what is secondary, copper
`#C27B48`/`#E39A63` for the focus, patina `#7FB3A3` for labels and the
network, the console's LED white `#DDE9FF`. Type: Archivo, a variable font
(labels are bold at 118 % width), for everything read; Michroma, the mark's
face, for short upper-case labels, the path at the bottom and the clock.

Home, in the previous design (kept, behind `MUN_SHELL_DESIGN=previous`, as
the reference the checks compare with): on the left a large object for the
entry in focus (the card, a
fan of cards, a gear, the power sign; in Settings a person with a globe, a
screen with sound, the network's arcs, a chip) floats at the centre of a
network of light: rings drifting out of it, slowly turning spokes, two
dashed orbits and a floor of lines sliding towards the viewer. Around it an
arc of entries (Card, My games,
Settings, Turn off), each a knob, a wire and a bar, leans back into the
scene; the chosen one turns moon-white with a copper edge. A on Turn off
asks to confirm and turns the console off. On the right a panel leans
back from its right edge: what the entry is, and its options. At the top
right, the slot, the network, tonight's moon and the time; at the bottom,
the path, starting at the console's mark (MUN™ › SETTINGS › SYSTEM), and
the keys (A Select, B Back). The card's crescent on the card object
(the logo's moon) fills while a card is in the slot. The ambient light at the orb follows the local hour:
cold at night, pale at dawn, grey-white by day, copper at dusk.

In the interface before the stage, Home's design is the orbital one, on a
graphics API and on the software renderer alike (`OrbitalBackdrop`, `OrbitalMenu`): a warm night, darker
downwards, with an eclipse's warm
haze, lit edge and halo at the top left; an orbit of rings whose gaps widen
outwards, its centre clear, a faint polar grid and a ring of dots; two
waves along the bottom. The entries (Card, Universe, Settings, Turn off)
are nodes on the orbit's node ring, each joined by a line to a pill of glass
with its icon and label. Each section has its own light, from MUN OS's
palette (`Theme.palette`: night, moon grey, moonlight, cyan and rose):
Card and Universe moonlight, Settings (and its sections) moon grey,
Turn off rose; cyan is kept, for now, for the network's light while
Ethernet or Wi-Fi is connected. The
chosen pill fills with its light, grows to the right and shows its detail
after a thin rule in place of its icon, its node lit in the same colour,
which the large icon and the panel's focus take too; with a game's MUN
Shape on, the game's colours lead as before. The entry in focus also stands large at the orbit's centre, where its
axes cross: when the focus comes to it, it grows in and plays a gesture of
its own, then rests (the disk turns a quarter, the satellite goes once
round the planet and settles, the gear turns a quarter, the power sign is
pressed; each of Settings' sections its own), drawn on every frame while
it runs, and hidden while a game's world covers the background. With a
card's MUN Shape, the card entry's large icon gives way to the card object
(`OrbitalCard`): the card's window on the disc, in its outline and light,
as below, over MUN's night or the game's world. The small icons rest. At each move the ring of dots
turns a step, as a dial. On a graphics API the waves and the eclipse move
slowly, at 10 frames a second; on the software renderer, as in the virtual
console, the background is drawn once and stays still. The panel leans
back a little from its right edge (7 degrees), in the same glass.
`MUN_SHELL_DESIGN=previous` brings back the previous design.
Only the shown design's pieces are made, so neither costs the other memory
or time; the navigation, the card's states, the sounds and MUN Shape are
the same in both.

Motion: the start-up plays once per boot, MUN's short intro over its sound
(5 s): out of black, the pieces of a broken display, straight-edged
slivers of square dots, turn about the middle on a flattened ring, the
nearer the faster, each turning over on its own axis (edge-on, it dims);
from 0.6 s they are drawn in, the near ones first, and their dots leave
them for their places in the MUN mark on the display's 256 x 64 lattice;
from 2.15 to 2.75 s the dots become the drawn mark (the letters in a white
to warm grey gradient, the crescent yellow, the trademark sign), which
holds to the end; a glow, the picture blurred at a quarter of its size,
lies over it all. It is drawn on the CPU (`src/shortintro.cpp`), a frame
a function of the sound's time, so that it plays the same on a board's GPU
and on a virtual console's software renderer, at 60 frames a second (the
design's 30, in twice the steps). A frame takes up to about 14 ms on the
Q6A's fast cores, longer beside the copy to the screen, so two threads of
the intro's own draw the frames in turn, up to eight ahead of the one shown
(133 ms, so that one held up by the services that start meanwhile is still in
time), from the moment it is shown; from 2.75 s nothing changes and nothing is
drawn again. Its last line in the journal says how many frames it drew,
how long the slowest took and how many the screen came to before they were
drawn. The system loads meanwhile: once the card
service and the launcher have answered, "A Skip" shows at the bottom right
and A (or Enter, or Space) ends the start-up; until then no key does
anything. When the intro is over (5 s), Home comes in if they have
answered; if not, the mark stays, still, until they do, or 20 s after the
start whatever they do. The start-up's sound, `startup.wav` here (under
its own terms: `NAME-AND-LOGO.txt`), is not compiled in: an image carries
it (`/usr/share/mun-shell/startup.wav`, or the file
`MUN_SHELL_STARTUP_SOUND` names; 16-bit 48 kHz stereo PCM, at most
4 MiB). Without it there is no intro: the screen stays black until the
system is ready (or 20 s), and Home comes in; the intro never holds the
console back beyond its own 5 s. Before the start-up begins the console is
in standby: black, as the intro begins. The system shows the same picture
earlier: the image build makes it from the shell just built, its own first
frame grabbed offscreen (`deploy/standby-frame.py`), and
`mun-standby.service` writes it to the kernel's framebuffer as soon as the
image's root is mounted, when that framebuffer is 1920x1080 at 32 bits;
so from there whatever the firmware left on screen is cleared, and nothing
changes on screen when the shell takes the display over. Where the unit's environment caps the display link's
bits per channel (`MUN_DISPLAY_MAX_BPC`, a board's), the service sets the
cap first (`mun-shell --cap-display`): setting it reconfigures the link and
a display goes dark for a moment, which left to the shell's start came
with the picture already shown. The shell then clears the framebuffer to black, which
the kernel shows again whenever no program drives the display (between
the shell and a game). The sound's first notes
are never the first thing the display hears: a display given a new stream
plays it only a moment later (on a board's HDMI display, about two
seconds), so the shell opens the sound device as it starts, before the
interface loads, feeding it silence, and the start-up begins only once the
device has played well for 2 s: not open, but playing at its rate, as what
it says it has played shows after every write (`src/playbackhealth.h`);
meanwhile the screen stays black. That is usually over before the
interface has loaded. Where the sound card comes up after the shell starts
(a board's audio DSP), the unit sets `MUN_SHELL_SOUND_WAIT` (seconds): the
shell looks for the device every 0.25 s until then, and the start-up waits
for one that plays well; `MUN_SHELL_SOUND_READY` may name a file the system
writes once the device is ready (a board's route to HDMI), before which it
is not opened within that wait; after it the device is opened whatever the
file, so a route that is never set costs no more than a card that never
comes. The `q6a-dev` profile sets both: 30 s, and
`/run/mun-board-audio/route-set`, which the board's route script writes.
A device that opens and then fails before it has played anything may only be
starting, as QEMU's does over a Mac's CoreAudio for about half a second: it
is looked for in the same way for 3 s, once, whatever the unit sets, and the
start-up waits for it. With no device at all nothing waits.
The `qemu-dev` profile sets `MUN_SHELL_SOUND_BUFFER` to 100 ms (40 ms
otherwise) because QEMU's device, given less, stops for good when the
computer's own takes a moment to start, and `MUN_SHELL_SOUND_WARM` to 0.5 s
in place of the 2 s a television needs.
`MUN_SHELL_SOUND_OUTPUT` declares where the sound goes, for Settings ›
Sound › Output: `hdmi` in the `q6a-dev` profile, `virtual` in the
`qemu-dev` profile's guests (QEMU's virtio-sound, heard on the computer
that runs them).
Once the device has come, the start-up waits for it to play
well up to 5 s from its first opening, then goes on without it; after the
wait, without a device it does not wait, and for a device that is open but
does not play well, up to 3 s. A device that opens and fails without
playing anything twice in a row is tried again only after a wait (0.25 s
while one is expected, then 5 s), and the journal says so once and no more
until it plays. The
journal says how long it waited, and follows the device: when it opened and
after how many attempts, when it played and when at its rate, its problems,
failed writes and their recovery, all with the time since boot. The picture
keeps time with the sound (`src/startupclock.h`): on every frame its clock
is what has been heard of it, the samples written to the device less what
the device still holds. The black screen waits up to 3 s for the sound's
first samples, and the picture holds while the sound stalls, up to 2 s,
then follows it again. A sound that does not advance from its start within
3 s, stalls longer, goes back, runs slower than 0.8 or faster than 1.25
times real time over a second, or whose device recovers twice, is not
followed any more: the picture goes on alone, at real speed, from where it
was, never back and never again from its start; with System sounds off or
no device it plays alone from the start. The journal says each time the
picture changes clock. *Reduce motion*
takes out the shake, the tremor and the flicker; every time stays. Moving to another entry: the chosen bar
turns light at once while its copper edge, glow and text colour settle in
0.3 s and it slides 4 px out; the new object loads in 0.9 s, a radar-like
sweep drawing its glowing wireframe with a copper line and its face
filling in over the second half while the previous object fades; a wave
leaves the object through the rings and spokes; the panel's content
changes and it slides to stay centred. Entering Settings, the main arc
fades and moves away and the Settings arc comes in its place; while a
panel's options have the focus, its arc dims. Left alone, the scene keeps
moving (*Reduce motion* holds it still); ten minutes after the last input the
interface dims to half its brightness, in 2 s, and the next key, wheel turn or click only
brings it back, in 0.25 s: it does nothing else, and that key does nothing
while it is held. The times count on the monotonic clock, so setting the
date or time does not move them. The menus' sounds are described under
*Sounds*.

### How it is drawn

The software scene graph repaints only what changes, but whatever moves in
Home's background changes the whole screen, and everything over it is
composed again on each of those frames. So the parts are made to be cheap to
compose:

- The background and the large object are painted in C++ (`Backdrop`,
  `HeroIcon`), not Canvas, and paced by one clock (`SceneClock`): the
  network drifts at 10 frames/s (its rings move 1.4 px a frame), a wave and
  the gear run at 20 and an object loads at 60; the float of the object only
  moves the painted image. Each drift frame repaints the whole screen, so
  the background paints its own frames: the gradients once per change of
  the light, then per frame a copy of them, the rings and spokes through
  `hairline` (a direct antialiased rasterizer: QPainter's general stroking
  spent 5.4 of the frame's 7.5 ms on them) and the orbits and floor with
  QPainter, handed to the scene graph without a further copy. Each object is
  painted once into still layers, as the item shows them, that a frame only
  clips, fades and copies (the gear's are turned).
- Surfaces, gradients at any angle and box shadows (`Box`, `BoxShadow`)
  follow CSS and paint once per change of size or style; each frame they
  cost a copy.
- A transformed item is slow in the software renderer: every glyph and
  image under it takes a per-pixel path, on every frame that repaints its
  region. The panel and each entry of the arcs are laid out flat, out of
  sight, and shown through `ProjectedLayer`, which projects them once per
  change with the design's exact perspective (`ProjectedView`, into an image
  cropped to what the projection covers), frame by frame only while an
  entry's transition runs, and stands them on whole pixels so that each
  frame copies them as they are. At a device pixel
  ratio under 1 (720p) Qt 6.8's software grab keeps only that fraction of
  an item, so the flat copies are given room to spare.
- Nothing clips inside a transformed item and layers draw wrongly in this
  renderer, so neither is used where it would be transformed; the options'
  list clips in the flat panel.

Measured in the laboratory's guest (QEMU on an ARM64 Mac, 4 vCPU, 1920×1080,
percent of one core used by the shell): Home with the network drifting
about 10 % (a frame takes 5.5 ms to paint and compose, and linuxfb then
composes the screen and copies it to the display), and 0 % at rest; one move about
13 % over the 3 s around it; Settings in focus (the gear turning) about
20 %; moving through the menu every 0.7 s about 31 %, while QEMU counts
about 73 display updates a second. These are virtual-machine figures; the
graphics path's are below.

#### On a graphics API

The software renderer's economies above cost a GPU more than they save it.
`RenderInfo` (`src/renderinfo.*`) says which renderer draws the window: what
was asked for before the window exists, then what the scene graph actually
started with (a graphics API that cannot start makes Qt fall back), and,
from the scene graph's own context, whether that API is accelerated (an
OpenGL renderer can itself be software, Mesa's llvmpipe). Its decision goes
to the journal once, as "mun-shell: renderer: …", with the renderer's name
and the render loop. On a graphics API:

- `ProjectedLayer` shows its flat content itself, rendered into a layer (a
  texture, so that an opacity on it applies to the whole, as on the copy)
  and drawn through the projection by the GPU, which renders the layer again
  only when the content changes; nothing is grabbed or projected on the CPU.
  Sampling a layer through the projection softens thin lines (a 2-pixel
  focus frame lost a tenth of its contrast), so the panel, which never fades
  as a whole, has no layer: the GPU draws its lines and glyphs through the
  projection at the display's own pixels, and its text and focus frame keep
  the contrast they have on the software path.
  The transform is the projection the copy uses, the plane's projective map
  with no depth: the design's perspectives would otherwise send parts of a
  panel outside the depth range a graphics API clips to.
- Under the threaded render loop that such an API usually runs, frames are
  presented on the render thread: `FrameWatch` reads a frame's time there
  and hands only that time to the GUI thread, where everything it keeps
  lives.
- The network is one geometry, built once (`NetworkNode`): every line of
  the rings, the spokes, the stretches a wave lights, the orbits and the
  floor, as vertices with the light `hairline` gives a line. Its vertex
  shader (`shaders/network.vert`) places them on every frame from a few
  numbers (how far the rings have drifted and the spokes turned, the waves
  in flight, the dashes' offsets, the floor's slide); the CPU computes those
  numbers, nothing else. The gradients under it are a texture, painted and
  uploaded once per change of the light, the image then let go. The
  shaders are compiled when the shell is built (Qt Shader Tools' `qsb`,
  `qt6-shadertools-dev`), not at run time. Up to eight waves at once: a
  ninth takes the place of the oldest.
- Surfaces and their shadows (`Box`, `BoxShadow`) are drawn by the GPU
  from their parameters (`src/surfacenode.*`): the rounded box from its
  distance, its gradient and its inset lines, and each outer shadow as
  its shape blurred by a Gaussian computed in the shader, exactly across
  and by eight samples along, the corners following each row. Nothing is
  painted or kept when a panel grows or a bar's glow changes colour. What
  the shaders do not draw (an inset with blur, more than four stops,
  insets or shadows; none is used today) is painted as before.
- The large object's layers (`HeroIcon`) are painted on a thread of their
  own, never where frames are made, and each becomes a texture, the image
  let go once uploaded. A frame sets their opacities, the load's sweep (a
  clip), the gear's turn (a transform) and the copper line (a little
  geometry), which the GPU applies; the whole loaded object is composed
  from the three layers already painted instead of being painted again.
  Until an object's layers are ready the previous one stays and the load
  waits, so navigation never waits for a painting. Only the layers of the
  object in focus and of the one fading out are kept.
- On an accelerated renderer, and only there, `SceneClock` ticks on the
  frames the window renders (Qt Quick's animation driver, which the threaded
  render loop paces by the display) instead of its timer, and the network
  drifts, its waves run, the gear turns and the object floats (by fractions
  of a pixel) on every frame: what moves costs the GPU, not a repaint. The journal says which ("mun-shell: motion: …"). While
  only lower rates are asked for (a slow layer at 10 or 20 frames a second)
  the clock ticks on its timer even there, so the window draws only the
  frames that change; for 600 ms after each key (`FrameWatch`) it ticks on
  every frame, so the motion a key starts is drawn at the display's rate
  from its first frame. With the software renderer, or OpenGL in software,
  the rates above stay. Rest and *Reduce motion* stop the motion as before,
  and a still screen draws nothing.

Measured once, on 31 October 2026, on the Radxa Dragon Q6A we develop on
([MUN Dev](../../docs/mun-dev.md)), with Home's earlier design (the network
and the gear below are that design's) and before MUN Shape's motion
existed. It has not been measured again with the orbital Home, and it is
what that day's runs gave, not a frame rate the console promises (OpenGL ES
3.2 on Mesa's freedreno, 1920×1080 at 60 Hz, the threaded render loop;
percent of one core used by the shell, sampled while a virtual keyboard
played the same keys): Home at
rest with the network drifting, 60 frames/s for about 18 %; moving through
Home's menu, about 60 frames/s, 99 % of frames within 25 ms and none over
40 ms in four runs, for about 60 %; moving through Settings' sections
about 58 frames/s, entering Settings still taking up to 90 ms once; the
gear turning, 60 frames/s for about 18 %. Before this path, the shell managed 10 to 13
frames/s on the same board and display.

`tests/behaviour.py` ("paths") draws the same still screen both ways in the
same binary, the software renderer offscreen and OpenGL on Mesa's llvmpipe
under Xvfb (in the image build's overlay), checks that each says in the
journal which renderer and clock it took, and compares the frames: Home's
network, objects loaded after a change, the panel's surface and shadow, a
chosen entry's bar, glow and knob. Where Xvfb is missing the case fails:
the OpenGL path is required. It cannot show an accelerated renderer's
timing; that is measured on hardware.

The same screen drawn by both renderers (the software renderer and OpenGL on
llvmpipe, in the same binary) differs by about one level in 255 on average,
the moving network and the clock aside; Home's network held still differs
by 0.03 levels on average, the orbits' dashes falling on the same pixels.

The objects are drawn, not images, so they stay sharp at any resolution.
The logo's letters and arc are vector paths (`qml/Logo.js`).

Archivo is Copyright 2020 The Archivo Project Authors
(<https://github.com/Omnibus-Type/Archivo>) and Michroma Copyright 2011 The
Michroma Project Authors (<https://github.com/googlefonts/Michroma-font>),
both under the SIL Open Font License 1.1, whose texts are
`fonts/Archivo-OFL.txt` and `fonts/Michroma-OFL.txt`. The files are
`ofl/archivo/Archivo[wdth,wght].ttf` (renamed `Archivo-Variable.ttf`) and
`ofl/michroma/Michroma-Regular.ttf` of the Google Fonts repository.
Characters they lack fall back to the image's fonts (`fonts-inter`).
Outfit, the stage's typeface, is Copyright 2021 The Outfit Project Authors
(<https://github.com/Outfitio/Outfit-Fonts>), under the same licence
(`fonts/Outfit-OFL.txt`); the file is `ofl/outfit/Outfit[wght].ttf` of the
Google Fonts repository, renamed `Outfit-Variable.ttf`.

### The stage

The shell starts the stage, the interface that replaces both of Home's
designs: the night sky and the horizon, the top bar
(the console's name; each pad connected, numbered, with its battery when
the system knows it; the network's state, tonight's moon, the time), the
navigation arc with its destinations (Games, Universe, Home, Settings,
Power off and, smaller beside it and out of sight until the controller
comes near, Restart) and the buttons' hints. Of its
screens it has Home, Games, Universe, Settings and the questions before
turning off and restarting. The start-up plays
over it at the first start of a boot, as over Home.
`MUN_SHELL_DESIGN=orbital` starts the interface before it, and
`MUN_SHELL_DESIGN=previous` that interface's previous design.

**The welcome** (`qml/stage/Welcome.qml`) comes after the start-up at the
console's first start and after a console reset, which removes the
settings file it is noted in (`interface/welcomed`; Settings' own reset
keeps it), over the stage's own landscape, with nothing else on it. It is
told as a landing on the moon, MUN's name and that landscape's ground: with
nothing to drive the console, MUN's name large and "You've landed.", and
the one small step to take, a controller connected by cable or by
Bluetooth, in both languages; then the language is chosen (left and
right, A; the languages are the list in `qml/I18n.qml`), then
whether the console may go online, Yes or No, No in focus first since MUN
needs no connection to play; then the giant leap, a last screen that asks
nothing, where A ends the welcome. B goes back one screen. Nothing
connects, cable or Wi-Fi, until the answer is Yes (*The network*).

The answer is asked of the console once, by that last A, and the welcome is
over when the console has kept it: an answer changed with B before then
never leaves the screen, and one changed while the console is still busy
with the one before goes after it, the last one holding. More than 0.4 s of
waiting is said (*One moment…*); B still goes back, and any other key does
nothing. If the console refuses, or has not answered in 15 s, the screen
says so and offers to try again or, after a Yes, to play without a
connection, which withdraws whatever was allowed. A refused No ends the
welcome only if the console, asked, says that it may not connect. Otherwise
the screen says that the earlier permission may still be in force, and the
other way on is *Go to Home without saving*: it waits for nothing, and the
welcome is not over, so the next boot asks again. Until then a marker in
the runtime directory (`welcome-deferred`) keeps it off the screen when the
shell starts anew, as it does after every game. A console whose network
service is broken still plays. A withdrawal still under way is followed to
its end, and ends the welcome if it is kept. The power going while an
answer is being kept has the same end as leaving without saving: the
welcome starts over.

The controller is in one of two places: on the arc, or in the screen above
it. On the arc, left and right move the controller's place only: the screen
shown stays, a short beam of the accent under the line follows the place,
and every icon is ivory. A, or up, opens the destination the controller is
on and goes into its screen, whose icon and name turn to the accent while
the beam goes. Power off and Restart open no screen: A on either asks the
question, as a moment of its own rather than a box (its icon in the accent,
«Turn the console off?» or «Restart the console?», and the two answers side
by side as pills, the one chosen filled with the accent). Restart stands
right beside Power off, smaller, and is not drawn until the controller comes
near: at 30 % from Settings, at 60 % from Power off and whole, with its name,
only under the controller, each a fade of 260 ms (none with reduced motion).
Its question starts on Cancel. Home
holds no controller: the A that opens it shows it, the next one is its
action. B from the screen's first level, or down past its last row, comes
back to the arc, on the destination open. In Settings the option in focus
is marked by the accent's pill at its left, as the section in focus is.

Settings (`SettingsScreen`) lists its sections on the left and the chosen
section's options on the right; the options show as soon as a section is
under the focus. What each section says and offers is the same as in Home's
Settings (`Panels`): the stage draws it and runs it, with
its own dialogs (`StageDialog`). Storage and Privacy are listed and say
"Not available yet". The on-screen keyboard is still Home's.

Home shows one game and its first action, which A on the arc does with Home
chosen. `HomeGame` decides which game and what is known of it; `HomeScreen`
draws it. It is the last game that got to start, when it is at hand; if not,
the one played last among those at hand, by the launcher's count
([docs/runtime.md](../../docs/runtime.md#time-played)); if none of them was
ever played, a new one, one on a microSD before the console's own. A game at
hand twice (two editions, or in the library and on a card) is two saves, and
Home never chooses between them: only the last game itself is shown then. When
every game at hand is one of those, the action is Choose in Games, which opens
none of them.

Under the title are where the game is, when it was played last and for how
long in all, whichever copy it was. The action is Continue only when the
launcher knows of a save of the copy shown: of its edition, kept where that
copy saves, which is the console for a game of the library and, for a whole
card, that card, by its serial. Otherwise it is Play: for another edition,
for the same one on another card, and on a console updated from one that did
not tell its saves apart, until the next is kept. The two start the game the
same way, through its world, and a save that is there is handed to it either
way. A new game has a second action, all the games at hand: up from the arc
goes to the two, left and right between them.

When the last game is not at hand a line at the foot says so and, when that is
certain, that it is on a microSD that is not inserted. With another copy of it
shown, the line speaks of the copy played last. With no game at all Home says
that the console is ready to play and what to do about it, with Universe's
covers and the way into it. Until the console's services have answered and the
packages of a medium have been read (or 1.2 s, for a service that does not
answer), Home says nothing.

A game with a world of its own has it behind Home, darkened to the left as
far as the words come, under the horizon's light and the ground
(`GameWorld.qml`, shown and not entered: a short fade in and out, MUN's
sounds, no cue). A medium that is the game has it from its own record; for a
game of the library Home asks for it when its row says there is one
([docs/library.md](../../docs/library.md#the-game-shown)). It is there only
while Home is, and with *MUN Shape* in full. Behind the bar's time and
network it is darkened too, unless its package's own words are light. Once it
is whole, what darkens it does not change, and is kept as one picture of its
own (`Stage.qml`), so that a moving world is drawn under one layer the size of
the screen instead of three. While Home asks for a controller the world holds
its last picture, and goes on from there when one is back.

Any other game has its cover at the right and, blurred over the sky and
dimmed, behind everything (`image://stage/room/...`, `src/stageimages.cpp`).
The blurred cover is also what stands behind while a world comes, and the
cover takes its place back when one has not come in 2.5 s. A game without a
cover has the sky.

Play is for that game alone: if the way to it ends (it has changed and the
player cancels, it cannot be opened), nothing is played when another game
is entered next.

The game is kept once a session ended by the game itself (exited, crashed,
failed) or by the player with the system button (`closed_by_player`), which
is how a game is usually left on a console. One that ended for another
reason, a launch the player cancelled included, may never have started, and
a launch over while the shell was still running did not. What is kept is its
title, its version, and where its saves are kept and its edition as the
launcher's result says them of the session (`where`, `console` for a game
of the library and `card` for a whole card, with that card's `serial`;
`storage` and `edition`), never as the medium found when the result is read,
which may by then be another copy; a result that does not say where keeps no
edition. They are under `[home]` in the player's settings file (`last-where`
and `last-serial`; a file written before the first says a game of the library
by its `last-key`), so that a console reset takes them too. Home takes a game
at hand for the one remembered only by its edition, and only where it saves: a
game of the library on the console, from whichever place its file is in and
under whichever name; a whole card on itself, and no other card with the same
game. The same edition elsewhere is another save, chosen in Games. A game of
the same title is another game, and one remembered without an edition or a
place, or on a whole card without its serial (a file written before it was
kept), is never guessed. That game not at hand is said to be on a microSD only
when that is certain: a whole card, unless the one in the reader may be it,
its edition not read yet or its serial never kept; a game of the library
opened from one (`last-storage`), while the reader holds none. Otherwise it is
said not to be available, or nothing is said of a card that may be it. Back
from a session of a whole card, the stage opens that card's world only when
the result names the card it holds, by its serial and its edition. What is
read back from the file is one line of bounded length or nothing.

The landscape and the arc are the stage and never move. What is read and
used (the title, the screens, the top bar and the hints) is drawn within
the safe area: at 97 % it draws in towards the centre by that much. Ten
minutes without input dim the stage; the next input only brings it back,
and the key that did it does nothing more until it is let go (at once
with Reduce motion, otherwise the veil comes slowly and leaves quickly).
The automatic power off counts time without input on the stage, never
while a game starts or runs, and turns off as Power off does: the screen
dark and the shutdown sound played out before the system goes down.

Games (`GamesScreen`) shows every game at hand as a grid of covers, three to
a row and two rows at a time: the library's valid packages, one for each
edition with the console's copy first, and before them the medium in the
reader when it is itself a game. Above the grid are a search by title and a
filter by place (All, Console, microSD: every medium of the library but
the console's own storage). A on a cover enters that game's world: its title, where it is kept, and
Play. A game of the library is selected at the launcher for it, which makes
it the card the console holds; the medium in the reader, when it is itself
a game, is held already, and its world also offers Eject safely. Play
starts the game. When its session is over the player is back in its world
(the game is still held), and B returns to the grid, on the same cover, the game given
back to the library. After the last game the grid always has one more
tile, More games, where the next game would be: A on it opens Universe.
With no game at all it is the grid's only tile, and nothing says the
console is empty; a filter or a search that leaves no game says so beside
it.

Universe (`UniverseScreen`) says beside its title that it is under
construction. It has four parts, Store, Catalog, Create and Community, each
a cover: the one in focus says at the left what it is and whether it is here
yet, and its picture opens at the right with the light of its colour over
the sky (`UniverseLight`). Create is the one there already is, the MUN
Devkit, and says where to find it. Left and right go over the covers and are
what the hints offer; A opens nothing, and down or B return to the arc. The
pictures (`images/stage/universe/`, 1024 pixels a side) are still: moving to
another part turns one into the other, at once with Reduce motion. The
four are decoded while the screen is shown, so that moving decodes nothing.

In a game's world its MUN Shape identity comes in, with the package's
transition, and leaves as the world is left (`GameWorld`): a medium in the
reader does not dress the stage by itself. The game's world is drawn over
the sky; the stage's horizon, its ground and the arc stay where they are,
over it (`image://stage/ground/...`), and the words stand on a plate of
the night's colour. A game without an identity shows its cover instead,
and behind it the same cover blurred, as on Home. The game's motion is told what happens there, as on
Home: its coming in after an insertion or after a game, Play in focus and
out of it, a launch, a launch refused or over before the game started, and
its leaving. Its menu sounds play there too, MUN's under a dialog.

The words that stand on the world itself (MUN's mark, the time with its
moon and network, the game's name, and the word over the row) take the
game's text colour and stand on its glass (`WorldGlass`), as the row's
buttons do. The glass is the game's plate colour at 74 %, or more where its
text needs it to keep 4.5:1 over any world (`Shape.wordsOpacity`,
[docs/shape.md](../../docs/shape.md), "Contrast"). Nothing is measured on
screen, so nothing changes while the world moves. A name too long for its
room beside the time ends in an ellipsis.

What needs no answer is said in a notice (`Notices.qml`): a plate that
comes down from the top, under the time in a game's world, stays 4.2 s and
goes, with the controller left where it is. There are four:

- a session that ended as the player meant, by the game itself or with the
  system button, after a minute of play or more: the game's title and for how
  long it was played. A shorter one is acknowledged with nothing shown. The
  launcher is told that it was seen once the notice has gone. That a game
  saved is for the game to say. A session that ended in any other way, or
  with a problem in its saves, is told in a dialog
  ([what the player is told](../../docs/saves.md#what-the-player-is-told));
- a microSD put in, once its packages have been read, with how many games
  it brings. One that was in as the shell started is not news, and one
  that brings none is not announced;
- the connection lost, when it is still lost 5 s later and it was not the
  player who turned it off or was changing it;
- a controller at 15 % of its battery or less, by its number, once until
  it is charged.

Nothing is said over the start-up, the welcome or a starting game. The
newest notice takes the place of the one shown, but for a controller's,
which waits for it to go.

A launch the launcher refuses, and an ejection or a giving back it
refuses, are said in a dialog with the reason; the world stays as it was,
so that either can be tried again. A medium still in use is told why, as
on Home ([Safe eject](#safe-eject)); a medium not ejected for another
reason is also said to be still in use.

A whole card the console refuses (a manifest it cannot read, a version
longer than it accepts, a file system with errors) has no cover and no
world. The stage says so in the same dialog, with the reason worded from
its code and the code itself, once for an insertion: the card service
repeating it says nothing more, and the same card put in again is said
again. A card already in when the console starts is said then. The dialog
leaves the screen, the focus and the place on the arc as they were; it
waits for another dialog, the keyboard or a starting game to be done, and
goes with the card if the card is taken out. A game of the library that is
refused keeps its own explanation in Games.

Under a place's filter a game kept in several places is that place's copy,
the one shown and the one played. When the games themselves change under
the player (a medium comes in or goes), the focus stays on the game it was
on, not on its position. Only the tiles on screen exist; each cover is decoded off the
interface's thread at the size of its tile, with its corners rounded
(`image://stage/cover/...`). A cover is examined as every image of a
package is before a decoder sees it, read as PNG and nothing else, and not
decoded at all when it is larger than a cover may be (1024 pixels a side).

It is built to cost nothing while nothing changes:

- **One picture behind everything.** The sky, the horizon's light and the
  two grounds are composed once, at the screen's size, into one opaque
  image (`image://stage/backdrop/<colour>`); the light's colour is a
  parameter, so that a game's look can give its own later. The moon is the
  same picture at every phase, its dark side shaded from the date.
- **Icons from one atlas.** The icons are SVG files in `icons/`, each one
  colour. `tools/icon_atlas.py` renders them into an 8-bit atlas
  (`images/stage/icons.png`, coverage only) with an index; the shell tints
  an icon as it is asked for (`image://stage/icon/<name>/<colour>`).
  The atlas is committed, so building needs no SVG renderer; the index
  keeps each source's hash, and `tests/sources_test.py` fails when an icon
  changed without the atlas being made again (`python3 tools/icon_atlas.py`,
  with `rsvg-convert` installed).
- **No frame at rest.** Nothing animates by itself. The clock wakes once a
  minute; the arc's line (`ArcLine`) is painted again only when the chosen
  destination changes. `tests/behaviour.py --only stage` requires that two
  seconds without input draw no frame, at 1080p and at 720p.

Sizes are written in the pixels of a 1920x1080 screen and multiplied by the
screen's own scale (`Tokens.unit`), as whole pixels. A background picture
is drawn as wide as that screen whatever width it was made at, its height
scaled with it (the sky, the far ground and the horizon's light come at
2560 pixels wide). The sky, the far ground, the horizon's light, the icons
and the MUN wordmark use the final art. The near ground and the moon are
still placeholders. The atlas includes only the icons used by the shell.

### Display path

The unit sets `QT_QPA_FB_DRM=1`: the linuxfb plugin opens the DRM device
and shows each frame with a page flip. It used to draw on `/dev/fb0`, which
on virtio-gpu is the kernel's fbdev emulation: it groups changes before
passing them to the display, and motion looked uneven. Counted in QEMU (its
`virtio_gpu_cmd_res_flush` trace) while a menu animated, with each frame
rendered in 1–3 ms either way, about 15 frames per second reached the
display through `/dev/fb0` and about 44 through DRM. Games keep drawing on
`/dev/fb0` (or DRM, for the GL profile): the launcher stops the shell
first, and the shell takes the display again when it restarts.

The device is `/dev/dri/card0`: Qt 6.8's linuxfb plugin opens that one
whatever its KMS configuration names. Before Qt starts, on linuxfb and on a
board's GPU (eglfs, which cannot start without an output connected), the
shell waits for card0 to be a usable display (`src/displaydevice.*`): driven by the real
display driver, not a framebuffer the firmware left (simpledrm and the
like), with a connector `connected`. It looks every 250 ms, and has the
kernel read the connectors again every 2 s while none is, for
`MUN_DISPLAY_WAIT_SECONDS` (30 by default; 0 to 600). The journal says what
it found:

```text
mun-shell: display: card0 HDMI-A-1 (virtio_gpu)
```

or, when the wait ran out, every DRM device with its driver and connectors,
the framebuffer devices, and why none is usable; a display connected on
another card is named, since only the image (its kernel and command line)
can make it card0. The shell then exits with 69, and the unit, which has no
condition on the display, starts it again 5 seconds later, with no limit.
So a display driver that comes up late, or a display plugged in later,
still gets the interface, and with it the start-up: the first start of a
boot is counted only once a display is there. An interface that does not load exits with 70;
both are failures, never the clean stop (1) or the restart for a new mode
(75).

### A game's identity (MUN Shape)

A valid card dresses Home while it is the active card
([docs/shape.md](../../docs/shape.md)), from what the card service exported
for this insertion and nothing else, and every package is drawn by the same
code (`src/shape.*`, `src/shapeworld.*`, `src/shapefront.h`):

- **What it dresses**:
  - The world behind Home (`ShapeWorld`): the package's backdrop, layers,
    sprite emitters and light textures, in motion (docs/shape.md, "How the
    console draws a world").
  - For a package with motion (format `mun-shape/1.1`, an experimental draft
    supported since v0.1.0-dev.5), its scene in place of the world (`MotionScene`,
    [docs/shape-motion.md](../../docs/shape-motion.md)): its planes,
    characters, particles and lights, the moments of activity, and its
    reactions to Play in focus, Play pressed, the card coming in, coming
    back after a game and being released; a launch that is refused, or
    accepted and ended before its game started (matched to this shell's own
    launch by its session), gives back what Play pressed changed. If it cannot be loaded (an image that
    does not decode, its images over 64 MiB decoded, its export gone, nothing in it to draw) the
    journal says why and Home draws the package's v1 world instead. The
    motion, its export and its insertion reach the scene together, and the
    export must be the insertion's own (`<insertion>.<attempt>`, as the card
    service names it). Each image is read as PNG and nothing else: its
    chunks scanned before any reader opens it (`src/pngchunks.h`), then its
    header, its sides within 2048, and only then its pixels, within what
    the motion may still decode. Before its images are decoded, the marker
    `shape-decoding-motion` in the runtime directory is written naming the
    insertion; if it cannot be, nothing is decoded and the v1 world is
    drawn. If decoding takes the shell down, the next start skips that
    insertion's motion and shows its v1 look, and keeps the insertion in
    `shape-skipped-motion` so that its later starts do too; other insertions
    are not affected. A clean stop (the launcher's, around every game)
    removes the markers (`ExecStopPost` in `deploy/mun-shell.service`), so a
    motion that was only being decoded is not skipped, and leaves what is
    kept, so one that ended the shell stays skipped after every game, until
    the card is put in again or the console restarts. MUN's panel sits on
    its plate over the motion as over a world.
    It is drawn by one of two ways
    (`MUN_SHELL_MOTION_BACKEND`, laboratory only): `cpu` composes each frame
    into one image at the look's resolution on a worker thread; `graph`
    (the default) puts one scene graph node per thing (on a graphics API,
    one node per run of things from one image). The graph draws of each
    plane only the parts that are not empty, and a plane that hides what is
    behind it without blending (`src/spritetrim.h`): what a frame costs the
    graphics follows what is seen of it, not how many planes a look stacks.
    The journal says the way,
    the look and the images decoded, and every 10 s the ticks, the frames
    composed, the ticks skipped and the composition times. With
    `MUN_SHELL_MOTION_TRACE` set (laboratory only) it also logs, each second
    of scene time, a digest of what the simulation decided (actors,
    particles, lights): the same events at the same steps give the same
    digests on any console, which is how two machines' runs are compared.
  - The main arc's entries: the game's plate under each label, in its
    material and at the opacity its text needs over any world; its text
    colour; a chosen bar of that colour with the plate's colour as label;
    its focus on the knob, wire and edge, all whole from the first frame the
    entry is dressed. While the game's options have the focus, the entries
    keep that plate and text as they are drawn (MUN's own entries fade; a
    dressed one never eases out of that fade), only the knobs and wires
    fade, and the chosen bar turns back into a plate, so the panel's option
    is the only focus.
  - The game's panel (the card entry's): plate, text, focus on its
    options.
  - Bands of MUN's glass in the plate's colour under the status line, the
    path and the hints, whose words take the text colour. The status
    line's lights keep MUN's colours, each on a socket of MUN's own (a dark
    disc with a fine rim, whole from the band's first dressed frame), so
    they show as MUN draws them on any band.
  - The card object: its screen shows the package's window image or the
    card's cover in place of the crescent, with an organic outline if the
    package asks (reached during the transition, then still) and its light
    in the game's colour. It is all of that or none: without that image
    (missing, or not decoded) the object is MUN's crescent, with neither the
    game's outline nor its light. In the orbital design the object is the
    disc at the orbit's centre while the card entry is in focus: the image
    covers the disc around its hole, the organic outline swells and
    recedes its edge, the light is a halo; without the image, MUN's disk
    icon stays whole. The transitions grow from the object where it
    stands, the orbit's centre there.
  - Outside the world (while it comes in, or when a package has none): the
    ambient light at the orb (the object's light while the object is the
    game's, else the palette's light) and a tint of MUN's world, both in the
    card's hue at MUN's own luminance.
  - The menus' sounds on those surfaces, with the package's insertion cue.
  - Where the game's colours do not hold but its world is drawn, the
    surfaces sit on MUN's own set on plates of their proven opacity. MUN's
    other panels on Home (*My games*, *Settings*, *Turn off*) sit on MUN's
    plate over a world.
- **Coming in and leaving** (`Shape`'s phases: ready, entering, present,
  leaving; Main.qml runs them): one progress drives the front, the card
  object, which changes first, and each surface, which changes as the front
  reaches it.
  - A card inserted on Home comes in with the package's transition (`tide`,
    `sweep` or `fade`) over its seconds. With Settings or a dialog open, it
    waits for Home wholly on screen (the arc's fade in, the dialog's fade out
    finished).
  - Back from a game, or after a changed choice, it returns with a 0.6 s
    fade, under any dialog, without the cue.
  - *Eject safely*: the identity stays until the card service has released
    the card, then leaves with the package's `out` over three quarters of
    its seconds (0.8–2.4 s). A release that fails keeps it.
  - Removed, replaced, or with Shape turned off: 0.5 s back to MUN, the way
    it came if it had not finished. A second card's identity waits until
    the first has left.
  - *Play*: the game's deep colour, at the luminance of MUN's hand-over,
    grows from the card object under MUN's words while the launcher takes
    the screen. Nothing waits for it.
- **Settings and dialogs** keep MUN's panels, focus and sounds over the
  game's world, which dims under a fixed MUN scrim.
- **Contrast**: only a plate blends, by the plan the checker proved for its
  surface (`neutral-text`, `shape-text`, `bridge` or `cut`), and its text and
  focus change at one point of it. No label eases through colours the rule
  has not proven, during a transition or when the choice moves.
- **The insertion cue** is of the orbital and previous designs: the stage
  plays none. It plays once, when the identity of a card that arrived
  while the shell was watching begins to come in (CardClient: the card was
  not the active one in the card service's snapshot), however long its copy
  took. A card found at start, as after a game or a reconnection, is not
  greeted. That first identity spends the insertion's cue, and a marker in
  the runtime directory (`shape-cue`) keeps it spent across the shell's
  restarts.
- **What stays MUN's**: Settings (their arc, panels, focus and sounds),
  every dialog and its sounds, the start-up and power-off, the hand-over's
  words, the layout, sizes, order and focus behaviour, every word and its
  language, the path's MUN™, the lights' colours. The focus there is always
  MUN's copper, lent colours included.
- **Where the colours come from**: the package's surfaces, as the card
  service's checker proved them, verified again here with the same rule
  (`src/contrast.h`) and replaced by MUN's, as a set, if they do not hold.
  Where the package has no palette, the card's `[presentation]` colours;
  with neither, the palette read from the cover (`src/readpalette.*`, the
  checker's algorithm). A lent or read accent becomes the focus only if it
  keeps 3:1 on MUN's plate. These only tint MUN, at once.
- **The world, navigation first**:
  - It is decoded and scaled once to the display's device pixels, only
    what can show (the backdrop's part the canvas shows, a layer's band of
    rows that show, a light texture's part that shows), and painted on a
    thread of its own into two frames that take turns. The GUI thread only
    shows the finished one; a frame never waits for another.
  - It moves at the package's rate (10 or 20 frames per second), its
    transitions' front at 30. A still world (*Reduce motion*) or one at rest
    draws nothing more.
  - Its detail level is chosen from the images' headers against the
    display's budget (136 MiB at 1080p, 200 MiB at 1440p), counting its
    peak: the frames and one frame more for a copy Qt may make of one, the
    export, what the level keeps, and the largest image being prepared,
    decoded in the format its header gives and converted. Levels: full;
    without light textures; the backdrop and the nearest layer at 10 frames
    per second; still (those two, composed once onto the backdrop); none.
    Each image is checked against what the level has left before its memory
    is taken; a level that would go over is given up for the next one first.
    `tests/behaviour.py` measures the shell's own peak against the estimate.
  - `FrameWatch` (`src/framewatch.*`) steps it down one level when
    navigation suffers for two 2-second windows in a row (95th percentile of
    the interface's frames over 25 ms, or keys taking over 50 ms to show);
    a transition's frames are timed, not judged.
  - An image that does not decode drops the whole world: the palette over
    MUN's world.
  - What it costs, measured in the laboratory's virtual machine (software
    renderer) at 1080p and 1440p: CPU at rest and navigating, key-to-frame
    time, frame pacing, memory and the estimate, in
    [docs/shape.md](../../docs/shape.md#measured). Light textures are most
    of a world's paint time; at 1440p the VM is at the watchdog's edge.
- **Decoding**: the export's `shape.json` (bound to the insertion), the
  window image, the cover and the world's images are read and decoded off
  the GUI thread. Before any image reader opens one of them its chunk
  headers are scanned (`src/pngchunks.h`): the checker's bounds on what a
  PNG carries besides its pixels, as stored (64 ancillary chunks and
  256 KiB; of them 16 text chunks and 32 KiB; one colour profile), held
  here again so that the shell does not lean on the card service alone. A
  reader asked only for a size already keeps, and inflates, every text
  chunk and the profile, outside Qt's allocation limit, which covers
  pixels. Then the dimensions are checked (1024 × 1024 for the
  window and the cover, 2048 for the world's large images, 256 for a
  sprite), and the pixels decoded under an allocation limit of 16 MiB. An
  image over a bound is not shown, as one that does not decode, and the
  journal says which. The shell reads only
  `/run/mun/shape/<insertion>.<attempt>/` for the insertion in the record.
  A marker in the runtime directory (`shape-decoding`) names the insertion
  whose images are being read, the world's headers and pixels included,
  and they are read only once it is written: if it cannot be, no image of
  that insertion is decoded and the journal says so. If the shell ends
  meanwhile, its next start finds the marker and skips that
  insertion's identity, so a decoder that crashes cannot do it in a loop,
  and keeps the insertion in `shape-skipped`: a clean stop removes the
  markers and not what is kept, so the insertion stays skipped over the
  shell's later starts, the ones after each game included, until the card
  is put in again (another insertion) or the console restarts (the runtime
  directory outlives the shell's restarts and not a reboot). A shell that
  ends for another reason while it reads leaves the same marker.
  Sounds are read in the mixer's format and within the contract's
  durations, the set whole or not at all.
- **Settings** (Appearance and accessibility; Sound): *MUN Shape* Full (default), Colors only
  (colours and plates; no world, images or sounds, MUN's object, the
  palette's light as the ambient) or Off (MUN alone); *Game sounds on the
  menus*; *Reduce motion*, which makes every transition a fade and holds the
  world and Home's objects still.
- **The journal** says what was applied, once per identity (`shape for
  insertion …: shape; dressed: entries glass 0.722, …; focus #F2B85C; window
  512x512; sounds back/enter/insert/move; world; arrival tide/tide 3.2 s;
  cue due`), when it comes in and leaves, and the world's detail level. It
  also says when the world was given to the display: `on screen: the world's
  first picture, at S s` for the faintest picture of its fade, and `on
  screen: the world whole` when it has come in. `S` is the kernel's monotonic
  clock, the one of `journalctl -o short-monotonic`; the picture is lit at
  the display's next refresh.
  With `MUN_SHELL_TIMING=FILE` (laboratory only), the interface's frame and
  key timings go to that file, with the long frames while the interface
  moves (100 ms or more between two frames of the same motion: stutters,
  counted but not judged), and the world's and the card object's paint
  times to the journal. A key's judged time ends at the next frame on
  screen, which may have been on its way before the key; the file also
  gives the time to the frame that shows it (`shown`: the first one whose
  scene was taken after the key). On the stage the same file gets the same
  lines. The stage's window and keys are
  always timed and nothing is asked of the scene clock for it, so the
  stage draws what it draws, with a log or without one. Navigation comes
  first there too: while a game's world of layers is drawn, a median time
  from a key to the frame that shows it over 50 ms, in two 2 s windows in
  a row, steps the world down one level of detail (and not again for 6 s).
  Frame intervals are logged and not judged on the stage: after a key they
  hold the world's own frames, at 10 or 20 a second, which are not late
  frames of the interface. The stage itself never changes for it. A world
  that is a motion scene has no levels to give up, on either interface.
- **Behaviour regressions**: `tests/behaviour.py BUILD_DIR/mun-shell` runs
  the compiled binary offscreen with a scene of `tests/scenes/` in place of
  `Main.qml` (`MUN_SHELL_QML_DIR`), against exports made with the card
  tool's checker and stand-ins for the card service's and the launcher's
  sockets. What it covers:
  - the card object when an image does not decode, and a result that comes
    after a newer card;
  - the insertion cue's rule;
  - the presence's phases and reasons: release, removal while coming in,
    another card, a changed choice, a result that waits;
  - the world alone: its detail, its frames in motion, still and at rest,
    its steps down, a world that does not decode;
  - the motion player alone (draft), both ways: it keeps drawing while
    what it draws grows on screen, simulating at its rate; a still frame
    holds and matches between the two ways, the character and the glow
    compared where they are; a plant bends from its foot in bands alike
    both ways; Play in focus takes a character to its path's end; an
    export gone, an image missing and images over their budget draw
    nothing and say so; a frame's list is bounded; events while held still
    do not pile up; the focus coming and going quickly; the same events at
    the same steps give the same simulation both ways, with particles, a
    light and reactions;
  - the motion with the shell's own `Main.qml`, in both designs: the
    reef's school mills below the card object with Play in focus, every
    fish of it in sight all the way round; Play
    pressed and the launch refused (the scene given back) or accepted (the
    dive), and pressed while the focus reaction settled; coming back after
    a game; released and removed; MUN's panel on its plate over a white
    motion; a motion that does not decode, drawn as the v1 world; a motion
    whose decoding took the shell down, skipped;
  - the world's memory at 1080p and 1440p, the shell's own peak measured
    against the estimate: layers and a backdrop that scale large, 16-bit
    and palette images, a sample stepped down to still (composed in place);
    and how the extreme ones look (covered to the edges, the backdrop's
    middle);
  - the shell's own `Main.qml` against the stand-ins, three ways, each
    required: the previous design on the software renderer (the
    reference), the orbital design on the software renderer (as the
    virtual console draws it) and the orbital design through OpenGL (on
    Xvfb, or a board's GPU with `--platform eglfs`); each way must come up
    in its design and on its renderer, with its menu entries and card
    object found, and one that cannot run fails. The cases: an arrival's
    tide, a dialog that makes it wait, a return under a dialog, a removal
    mid-tide, *Eject safely* confirmed and refused, another card, Reduce
    motion, Colors only, Off, a defective world, Settings over the world,
    the card object (a card block alone, with a world, a window that does
    not decode), the idle dimming and the key that wakes it;
  - with the options focused, frame by frame: a package ready after the
    options took the focus (a fade and a tide), *Eject safely*, a changed
    choice (Colors only, Off, Full), another card; the dressed entries are
    whole on every frame and MUN's ease; an arrival waits for Home's arc to
    be whole after Settings, and for a dialog's layer to fade;
  - the dressed arc's and panel's contrast measured on grabbed frames: the
    two samples and a palette at the rule's limit, over a white and a black
    world, on Home, with the options focused, and mid-transition; and on
    the real world during a tide;
  - what the shell tells the front display's service, against a stand-in
    on `MUN_DISPLAYD_SOCKET`: the console's language at the start, ahead
    of a dashboard told at once, and again at each change of the language
    alone.

  A player's steps and a card's events follow the shell's states rather
  than two clocks: a scene's step waits for the state it needs, a stand-in
  service sends what comes next once the scene has shown it, and a state
  or moment that does not come within its limit fails the case (a
  stand-in that waited for it sends nothing more). How long things take
  (a transition's length, a cue's moment), and whether a frame fell at a
  given point of a moving transition to be grabbed there, is a duration:
  judged with `--timing check`, the default, on a steady machine; with
  `--timing record` measured and kept in the report without being judged.
  What lasts is always judged: a dressed entry whole on every frame, the
  first dressed frame's and the settled screen's contrast.

  The image build runs it after compiling the shell, with `--timing
  record` (a builder's frames are the builder's, not the shell's), and
  fails with it; its measurements are the build's
  `logs/shell-behaviour.json`. Before a release, Home's durations are
  judged once on the release's commit
  ([releasing](../../docs/releasing.md#2-the-image-from-that-commit)).

## Resolution

The interface is laid out on a 1920×1080 logical canvas, the design's own
pixels, and scaled to the display mode: 2/3 at 1280×720, 1 at 1920×1080,
4/3 at 2560×1440. The objects are drawn, so a larger mode is a sharper
picture of the same layout, and in the laboratory a larger window. Other
aspect ratios centre the canvas; adaptive layout is a later concern.

Settings › Display › Resolution offers *Automatic*, the
display's own mode (the default; the laboratory's is 1920×1080), and 720p,
1080p and 1440p where the display takes them: listed by the connector (from the
display's EDID on real hardware, and in the laboratory from the EDID the
development image gives its virtual display, `os/builder/lab_edid.py`), or
on a virtual connector without them, which takes any mode and gets it as a
CVT reduced-blanking modeline (but a game looking for the current mode in
the connector's list would not find it there). Qt opens the
display once, so the mode is chosen before `QGuiApplication` exists
(`src/displaymode.cpp`): the shell writes Qt's KMS configuration for it to
`/run/mun-shell/kms.json` and points `QT_QPA_KMS_CONFIG` there. A change
restarts the shell: it exits with status 75, which the unit restarts at once
(`RestartForceExitStatus=75`), and returns to Display.

Settings › Display › Refresh rate offers the rates the display lists at
the size in use (the player's, or Automatic's), progressive modes only,
each once (60 Hz and 59.94 Hz are two), highest first, none above a board's
cap; it shows the rate in use as its value, and only that where there is
nothing to choose. A rate belongs to a size: it is stored with it
(`1920x1080@50000`, in millihertz), so under Automatic choosing one fixes
the size in use, and choosing a resolution again leaves the rate to the
board (its cap's rate, 60 Hz before 59.94) or to Qt (the first mode of that
size the display lists). The chosen mode is asked for as its own modeline,
not by size. A stored rate the display no longer lists falls back to the
board's, and the journal says so.

A new mode, of resolution or rate, is on trial. It is stored under a one-shot key that the next
start removes before opening the display, and the shell asks whether to
keep it: without an answer it goes back to the previous one after 15
seconds. A start that fails, shows nothing or loses power therefore leaves
the previous choice in place. A stored mode the display no longer offers
reads as Automatic until it does again. Reset settings returns to
Automatic.

The choice is the console's: a game on the GL profile starts in it, the
launcher keeping the display in that mode between the shell and the game
([docs/runtime.md](../../docs/runtime.md#display)); a framebuffer game gets
the size the kernel set at boot. One display is handled, the first connected
connector of `/dev/dri/card0` (*Display path*); its modes are read from DRM
(libdrm). An explicit `QT_SCALE_FACTOR` in the
environment wins over the scale, and a KMS configuration given in the
environment (`QT_QPA_KMS_CONFIG`, `QT_QPA_EGLFS_KMS_CONFIG`) over the choice,
which is then not offered. *Safe area* scales the interface to 97, 94 or 91 % for
displays that crop their edges.

A board's image may cap the display: `MUN_DISPLAY_MAX=1920x1080@60` in the
unit's environment (a drop-in of the board's profile; the QEMU image sets
none, and Automatic is then the display's own mode). The cap bounds what
the player is offered as well: no resolution wider or taller than it is in
Settings, whatever the display lists, and a choice above it saved earlier
falls back to Automatic.

A board may offer more than it starts in: `MUN_DISPLAY_OFFER=2560x1440@60`
names the largest size to offer and the rate each size is offered at. A
size is then in Settings only where the display lists it at that rate (60,
or 60/1.001 Hz), and the player's choice is asked for as that mode, not as
the first of its size. No image sets it today: MUN Dev's profile keeps to
its cap, so it offers 720p and 1080p and no 1440p.

Under Automatic the shell starts in, from the modes the display lists:

1. the cap's size at its rate, 60.000 Hz before 59.940 Hz (the television
   rate, 60/1.001), then the preferred mode, then the list's order;
2. the largest mode within the cap at that rate (1280×720 at 60 Hz);
3. the cap's size at a lower rate (1920×1080 at 50 Hz);
4. the largest mode within the cap at any rate up to it;
5. the display's preferred mode, above the cap, so that there is a picture.

Interlaced modes are never chosen. The mode is given to Qt as its own
modeline (the connector's timings, its clock written so that Qt's parser
reads it back exact), since a size and a whole rate would get the first
mode that matches them. Options 2 to 5 are logged as warnings. Once Qt has
opened the display, the shell reads the mode actually set and logs it
against the request:

```text
mun-shell: display: requested 1920x1080@60.000 (the cap 1920x1080@60), applied 1920x1080@60.000 on card0 HDMI-A-1
```

A difference is logged as an error. The player's own choice in Settings is
not capped.

### Color range and bits per channel

Settings › Display › Color range sets how the console sends its colours:
*Automatic* (the default), *Full* or *Limited*. A TV that expects one and
gets the other shows grey blacks, or merges its darkest shades into black.
The shell sets it before Qt opens the display (`src/displaymode.cpp`, the
rules in `src/displaydevice.*`), in the few calls for which card0 is its
own, and it stays in the display's state for Qt, which sets neither. A
connector with a `Broadcast RGB` property takes the choice there and tells
the display (Automatic follows the kernel, by the display's EDID). A
connector without one, where a bridge decides what to tell the display (the
Radxa Dragon Q6A's RA620), sends the pixels as they are, in full range,
which the displays tried on that path showed right; *Limited* is then made
by the display controller's gamma table, 0–255 into 16–235, at no cost to
the CPU or GPU. A change restarts the shell, as one of resolution does,
without a trial (every range shows a picture), and returns to the option.
Reset settings returns to Automatic. Games inherit what is set, since they
take the display as the shell leaves it.

A board's image may also cap the bits per channel on the wire:
`MUN_DISPLAY_MAX_BPC` (6 to 16) sets the connector's `max bpc`. The Q6A's
profile sets 8: its bridge turns 10-bit input into a washed-out, light grey
picture, and the shell draws 8 bits a channel anyway. The journal says what
was set:

```text
mun-shell: display: signal: at most 8 bits per channel (the board's cap); range auto: full, the pixels as they are (HDMI-A-1 has no Broadcast RGB)
```

## Settings

Seven sections in the interface before the stage, the ones the table
below describes; the stage lists nine (Display, Sound, Controllers,
Storage, Network, Appearance, Privacy, Language and time, System), with the
same options, and Storage and Privacy saying *Not available yet*. None
needs an account. An option either works (it
changes the console at once and is kept), informs (it shows the value as the
system has it), or says *Not available yet*: the console never offers what
it cannot do.

| Section | Setting | State |
| --- | --- | --- |
| Display | Resolution | Works: Automatic (default), or 720p, 1080p or 1440p where the display takes them; kept once confirmed, back to the previous one on its own otherwise (*Resolution*) |
| | Safe area | Works: 100 (default), 97, 94 or 91 %; kept |
| | Color range | Works: Automatic (default), Full or Limited; kept; a change restarts the shell (*Color range and bits per channel*) |
| | Refresh rate | Works: the rates the display lists at the size in use, under a board's cap; kept once confirmed, back to the previous one on its own otherwise (*Resolution*) |
| | HDR | Not available yet |
| Sound | System sounds | Works: On (default) or Off, the menus' sounds and the start-up's (*Sounds*); kept |
| | Game sounds on the menus | Works: On (default) or Off, a game's own menu sounds and cue (*A game's identity*); kept |
| | Output | Informs: where the sound goes, as the image declares it (`MUN_SHELL_SOUND_OUTPUT`: HDMI · TV on a board, Virtual machine in the laboratory's guests) while a sound card is there; the card's own name when the image declares nothing; None without a card |
| | Format | Informs: the format of the console's own sounds, Stereo · 48 kHz; a game plays in its own; nothing without a card |
| Appearance and accessibility | MUN Shape | Works: Full (default), Colors only or Off (*A game's identity*); kept |
| | Reduce motion | Works: Off (default) or On; Home's world and objects hold still, every transition is a fade, the start-up loses its shake, tremor and flicker; kept |
| Language and time | Language | Works: English (default) or Español; kept |
| | Time format | Works: 24-hour (default) or 12-hour; kept |
| | Time set by | Works: The internet (default: a time client asks a time server while a network is up) or You; the row says whether the time has been synchronized (*The clock*) |
| | Time zone | Works: chosen among tzdata's zones, by region and then city; the instant does not move (*The clock*) |
| | Day, Month, Year, Hour, Minute | Shown while the time is set by You: Left and Right change a field, A sets the time they show, in the current zone (*The clock*) |
| Network | Internet connection | Works: On or Off, the welcome's answer (*The network*); kept by `mun-network` |
| | Ethernet | Informs: not detected, off (the internet off), not connected or connected, and its address; a cable connects by itself |
| | Wi-Fi | Works, with the internet on: On (default) or Off; Network, the one joined and its address; Find networks, what a scan found, A joins one (its password asked on the keyboard on screen); Saved networks, A forgets one after asking (*The network*); kept by wpa_supplicant |
| Controllers | Bluetooth | Works: Find controllers scans for 10 s, A pairs one (Just Works) and the console says whether it did; Paired lists them, connected or not, and A disconnects one, connects it again or forgets it (*Controllers*); kept by BlueZ. No adapter: says so |
| System | Auto power off | Works: Never, or after 1, 2 (default), 3 or 6 hours without input on the menus; kept. A game in progress does not count: the shell is stopped while it runs |
| | Turn off console, About | Work |
| | Updates | Not available yet |
| | Developer mode | Informs: set by the image (on for a development build) |
| | Reset settings | Works: every setting back to its default but the language; a resolution other than Automatic restarts the shell |
| | Reset console | Works: after two confirmations, the console restarts and starts as on its first day, asking for the language: the settings, the system's history and the shell's caches go, nothing of a card ([mun-reset](../mun-reset/README.md)). Refused while a card is in the slot or a game runs |

The settings live in `/var/lib/mun-shell/settings.ini`
(`StateDirectory=mun-shell`). The file is read as untrusted input: a value
outside the allowed set reads as its default, and a damaged file reads as
the defaults until the next choice writes a valid one. Every change replaces
the file whole (QSettings writes a new file and renames it over the old
one), so a write cut short leaves the previous file as it was. The
directory is not synced after the rename: power lost within seconds of a
change may lose that change, never the file. The shell stores nothing else
in the console. Games and saves live on their cards, except where the
library is enabled ([library](../../docs/library.md)): the card service
then keeps its packages and their saves on the console.

## The clock

Settings › Language and time says who sets the time and lets the player
change it (`src/timecontrol.*`). The state is the system's, read from
`timedatectl` (systemd-timedated) every few seconds while the section is
shown: the time zone, whether the time is set from the internet, whether
the system has a time client to do so (`systemd-timesyncd`, in the image),
and whether it has synchronized. Changes go through one root helper,
`deploy/mun-time`, run with sudo under the rule that names its words
(`deploy/mun-shell.sudoers`); it checks each value before `timedatectl`
sees it:

- `zone AREA/CITY`: a name of letters, digits and `_+-/`, no `..`, that is
  a zone file under `/usr/share/zoneinfo` (its `TZif` magic). Only how the
  time is shown changes; the shell's own local time follows at once (`TZ`,
  `tzset`, and QML's `Date.timeZoneUpdated()`). The laboratory's host
  zone (`qemu-dev`, `lab-timezone`) does not replace a zone the player
  chose: it applies the host's only while the zone is still the one it set.
- `automatic on|off`: the time client on or off.
- `set YYYY-MM-DDTHH:MM`: the wall-clock time in the current zone, by hand
  only; `timedatectl` checks the calendar and refuses while the time is set
  from the internet. Years 2025 to 2099.

The time by hand is a draft shown in the fields Day, Month, Year, Hour
and Minute. Until one is changed they follow the clock. Left and Right
change a field on screen at once; A on any of them sets the time they
show (with nothing changed, A sets nothing, so a time read minutes ago is
never set back). Back with a change not set asks whether to set it
(*Set it* / *Leave it*); Back in that dialog stays, the change kept.

Run by the shell, the helper is inside the shell's sandbox (a read-only
system but `/run/mun-shell`), so it writes nothing itself: the zone, the
time and the client go through systemd-timedated, and the floor below is
kept by starting `mun-time-save.service`; both run outside the sandbox.

A board without a clock battery starts from an old time after a power cut.
The system starts from the modification time of the time client's clock
file (`/var/lib/systemd/timesync/clock`) when it is later than the image's
own; `mun-time save` keeps that file current every quarter of an hour
(`mun-time-save.timer`), as the system stops (`mun-time-stop.service`), and
after a time set by hand. So after a power cut without a network the clock
resumes from about when the console was last on, behind by the time it was
off, until it is synchronized or set again. Zones listed: `zone1970.tab`,
else `zone.tab`, by region then city; UTC on its own.

## The network

Nothing connects until the player allows it: the welcome asks, and
Network's Internet connection changes the answer. Off, Ethernet and Wi-Fi
only say so. On, a cable connects by itself (DHCP), and Network says
whether one is connected and its address; Wi-Fi joins only the networks
the player chose. The answer, its state, a scan, joining, forgetting and
Wi-Fi on or off all come from `mun-network`
([services/mun-network](../mun-network/README.md)), which the shell runs
through `sudo -n` under its exact sudoers rule (`src/networkcontrol.*`);
nothing is asked until Network is shown. Without a radio (the Q6A's needs
drivers the image does not carry yet), Wi-Fi says there is no adapter.

- **Find networks** scans and lists each network once, the one joined first,
  then by signal (Excellent, Good, Fair, Weak), saying whether it is open or
  saved; company (802.1X) and WEP networks are listed as not supported.
  A on a network joins it at once when it is open or saved, and otherwise
  asks its password. Back returns to the section, on Find networks.
- **The password** is typed on the keyboard on screen (`qml/KeyboardLayer.qml`):
  letters, digits and the symbols of printable ASCII, on two pages (`#+=`
  and `abc`), Aa for capitals, Space, Delete, and Show or Hide above the
  keys. With a controller the focus moves over the keys, A presses one, B
  erases the last character and, with nothing typed, leaves. A keyboard
  types straight in: Enter joins, Backspace erases, Escape leaves. Joining
  needs 8 to 63 characters (or the key as 64 hex digits). The password goes
  to the helper on its standard input and is cleared as the keyboard
  closes.
- **Joined**, the console says so and joins that network by itself from
  then on. A refused password says so and offers to type it again; a
  network not reached in time, or one this console cannot join, says why.
- **Saved networks** lists the networks chosen; A asks whether to forget
  one, and forgetting it removes its password too. A console reset forgets
  them all.

## Controllers

A controller on a cable needs nothing. A Bluetooth controller is paired
once and connects by itself whenever it is turned on: BlueZ keeps the
pairing and trusts it. Everything comes from
`mun-bluetooth` ([services/mun-bluetooth](../mun-bluetooth/README.md)), run
through `sudo -n` (`src/bluetoothcontrol.*`); nothing is asked until
Controllers is shown, or until the stage has nothing to drive it, and then
the controllers paired are read every 5 s.

**Without menus** (the stage, `qml/stage/Pairing.qml`): while neither a
gamepad nor a keyboard is connected (`src/controllers.h`, counted by
`src/gamepads.*`: a keyboard has letter keys and Enter), the stage takes
every key and looks for controllers in pairing mode, again and again, 10 s
at a time. Only a device that says it is a controller
(the helper's `kind`) is paired; the console then asks for A and B
held together on it, for 0.3 s, within 30 s, and keeps it; without them it
forgets it and looks again. A controller disconnected by hand is let back
here, since nothing else can drive the console: when it comes back it is
asked for A and B in the same way, and without them it is disconnected
again, not forgotten. A controller or keyboard on a cable makes the
layer go at once. At the first start it takes the whole screen, in both
languages, and shows the two ways, the cable and the controller's pairing
button. From then on it is a plate at the top, as a notice is, over what
the player left, dimmed (a game's moving world holds still under it), and comes 1.2 s later, so that a controller that connects
by itself is not asked for: with one paired it asks for that one back
(its center button) and says how to connect a new one; with none, only
how to connect one. Without Bluetooth it names only the cable. The
interface before the stage (`MUN_SHELL_DESIGN=orbital`) has only
Settings › Controllers.

- **Find controllers** looks for 10 s and lists the controllers, keyboards
  and mice it found that are not paired yet; a computer, a phone, a
  television or headphones in range are never listed. A pairs one: Just Works, as controllers ask for; a device that
  asks for a code is refused and the console says so, as it does for one
  no longer in pairing mode.
- **Paired** lists the controllers paired, connected or not; A opens what
  can be done with one: Disconnect, Forget (after asking) or Cancel.
  Disconnected by hand, a controller stays away, even switched on, until
  Connect is chosen for it here: one that is on would otherwise be back
  within seconds. A console reset forgets them all.
- Without a Bluetooth adapter, Controllers says so. The Q6A's radio needs
  the driver its profile builds into the image.

## Sounds

Moving the focus or changing a choice plays `move`, going in or running an
action `enter` (Reset settings plays `success` instead, and Play nothing),
going back or closing a dialog `back`: only when a key or the pointer
changed something. The console's own events have theirs: `game_return`
when a game's result is first shown, `shape_exit` as Shape leaves, `eject`
when a safe release is done and `warning` when it is refused, `shutdown`
as the console turns off (it goes down once the sound has played, 3.5 s,
the screen dark; at once when no sound device is open to play it, as with
System sounds off), `error` when launching, turning off or saving a choice
fails, and `controller_connect` and `controller_disconnect` when a
controller comes or goes while the shell runs. Only the earlier designs play
the game's insertion cue (*MUN Shape*). All of them follow
Settings › Sound › System sounds. The start-up sound, `startup` (5 s),
plays once per boot with the start-up (*Motion*), at the level it was
mastered at rather than the others' 3/4; skipping the start-up fades it
out in 0.1 s. It is read from the file the image carries, not compiled in,
and is not covered by the Apache License (`NAME-AND-LOGO.txt`). The
others are MUN's own, compiled in from `sounds/`; all are in one chosen
format: PCM, 16-bit, 48 kHz, stereo, and the compiled-in ones hold only
the format and the samples (no metadata chunks), the menus' under a second
each, the events' under 3.5 (`tests/test_os.py` checks all of that, and
that every one is used). The shell asks ALSA for that format and lets it convert
when a device plays another; it has been heard only through the virtual
console's sound device, and physical outputs are tested on the chosen board.

While a card with its own sounds is active and *Game sounds on the
menus* is on, the menus play the game's `move`, `enter` and `back` instead,
and, in the earlier designs only, its `insert` once when the card arrives
(*A game's identity*).

`src/systemsounds.*` plays them through ALSA's default device, the one the
games use: the unit adds the `audio` group. A worker thread mixes up to
four at once at 3/4 of their level, so quick moves overlap rather than cut
each other, with about 40 ms buffered ahead. The device is opened on the
first sound, fed silence between sounds so that it never runs dry (the
laboratory's virtual device, played through the Mac's CoreAudio, did not
resume a stream that had: the first sound played, later ones failed with an
I/O error). That silence is a noise far below hearing (at most 2 of 32768)
rather than exact zeros. While the menus are shown with their sounds on,
dimmed too, the device stays open, at about one percent of a core on a
board: an HDMI display may need a moment to hear a stream that starts
again, and the first move after a pause would be lost in it. For the same
reason, it is opened as the shell starts, before the interface loads:
at the first start of a boot before the start-up (*Motion*), and at every
start after a game before its result is shown, whose sound would otherwise
begin a stream the display has not yet heard. Otherwise it
is let go after three seconds of silence; the shell holds none of it while
a game runs (the launcher stops the shell first). After a change of the
display's mode (a resolution, a rate, a colour range, or a reset that undid
one), the display's link retrains and the device fails once about half a
second after it opened: for ten seconds after such a start a device that
fails is tried again every quarter of a second, not every five, and past
that window it goes back to five. Asked to stop (SIGTERM,
as a game starts), the shell fades out whatever it is playing over 0.3 s
and then ends, so Play's sound does not click off; a second SIGTERM ends it
at once. A device that
fails is opened afresh at once; no device, or one that fails again, means
silence and one line in the journal, after ALSA's own lines about that
failure. It is tried again after five seconds, by the next sound or, while
the menus are shown with their sounds on, by itself, and those tries say
nothing, ALSA's lines included, until a device plays: a console without a
sound card does not write to its journal every five seconds. Settings › Sound › System
sounds turns them off. In the laboratory the guest's sound device
is silent unless it plays to the Mac (`--window`, or `--audio coreaudio`)
or records to `audio.wav` (`--audio wav`).

## Languages

English is the default and Spanish the other choice; every string is
written in both where it is used (`I18n.t("…", "…")`). The console's
services say what happened with a stable code and, for the journal, a
sentence of their own. The shell words the code in the player's language
(`I18n.qml`: card errors and launch refusals in `errorTexts`, session
results by their reason, the notes of a session's saves in `saveNote`) and
never shows the service's sentence. A code it does not know reads as a
generic line in that language ("The card could not be used.", "The console
could not do that.", "The session ended."). `tests/test_error_codes.py`
holds these tables against the codes the services send.

## Card states on Home

| State | Status line | The card entry and its panel |
| --- | --- | --- |
| Reader unavailable | "Reader unavailable" | "No reader"; the panel says the console cannot reach its card reader and reconnects on its own. Shown while the socket is down, never confused with "no card" |
| Absent | "Slot empty" | "Empty"; "Insert a card with a game…" |
| Reading | "Reading the card…" | "Reading…"; the rest of the UI stays usable |
| Valid | The title, the slot's light in the LED's white | The title; the crescent fills; options *Play* (a game with an entry and a reachable, idle launcher) and *Eject safely*. While the launcher does not answer both say "Unavailable", with a note: the console cannot do it right now and, if that does not pass by itself, to turn the console off and on again to play, or off before taking the card out |
| Invalid | "Card not valid" | "Not valid"; the panel gives the reason; *Details* opens the code, the service's detail and what to do |
| Released | "Remove the card" | "Remove it"; "You can remove the card" |
| Another card waiting | — | The panel adds that another card is waiting: it will be read when the current one is removed |

The table gives the entry's words in the previous design (*Card*). In
the orbital design the same entry, also *Card*, says "Insert a card" with
the slot empty, and so does its panel; the other states keep the words
above.

Universe (My games in the previous design) lists the games the console has
in front of it: today the card in the slot. The console itself holds
no games, and says so ("Nothing here yet.").

## Playing

For the default stage see [the stage](#the-stage) and
[what the player is told](../../docs/saves.md#what-the-player-is-told).
The dialog on every return described below belongs to the earlier designs.

*Play* sends one request; the hand-over screen ("Starting MUN Collect…")
covers Home and input waits. The launcher stops the shell, runs the game as
`mun-game` on the same display, and starts the shell again when the session
ends for any reason. The shell then comes back straight to Home, never
through the start-up (it plays once per boot), with the session's result in
a dialog (A or B acknowledges it): "Session ended", "The game closed
unexpectedly", "The card was removed", "The card reader was lost", "The
game has no valid program", "The game could not start", "The session
was interrupted", with what happened to the progress ("Progress saved on the
card.", "Progress after HH:MM was not saved on the card." when the
card left with changes it does not hold, "The latest progress was not saved
on the card."; each from a note of the result, in either language,
[docs/saves.md](../../docs/saves.md#what-the-player-is-told)). The result may arrive
a moment after the shell starts (the launcher records it on its next poll);
the dialog then opens over whatever is shown. A refused launch is said
under the panel's options. Wording is the console's; nothing in these
dialogs comes from the game.

### Safe eject

*Eject safely* asks the launcher for a safe release (`{"type": "release"}`
on its socket): refused with a visible reason while a session uses the card,
otherwise the card service flushes, unmounts and publishes `released`, and
Home says "You can remove the card". The shell never touches the device.

A release the card service refuses because the medium is still in use
(`card_busy`) is worded from the `cause` and `pending` it sends
([mun-cardd](../mun-cardd/README.md)), never from its sentence, on Home and
on the stage alike:

| The card service says | Shown (English) | Shown (Spanish) |
| --- | --- | --- |
| `cause: "reading"`, `pending: true` | The console is still reading the card. Wait for confirmation before removing it. | La consola sigue leyendo la tarjeta. Espera a que te avise antes de retirarla. |
| `cause: "close_failed"` | The card couldn’t be ejected. Do not remove it. Try again in a moment. | No se pudo expulsar la tarjeta. No la retires. Vuelve a intentarlo en un momento. |
| no cause, or one the shell does not know | The card is still in use. Do not remove it. | La tarjeta sigue en uso. No la retires. |
| `game_busy` (a game of the library), whatever the cause | The game is still in use. | El juego sigue en uso. |

Only the card's `released` state says that it can be taken out. The
storage a game package is on has the same lines with its own words
(`busyTexts` in `qml/I18n.qml`). An answer about an insertion that is no
longer the card on screen (taken out, and another put in before the answer
came) changes nothing on screen.

A release that goes on by itself (`pending: true`) is shown as a wait: on
the stage under the title "Ejecting…", for a game of the library under
"The game is still open". The card's record says how it ends, and the
wait, while it is still shown, gives way to it:

- The same insertion `released`: "You can remove the card." on Home; on
  the stage, "You can remove the card" with "The console is done with it.",
  as the card's own panel says it, and the eject sound.
- Its `release_failed` for that attempt or a later one: the refusal, as
  if the release had been answered so (`close_failed`'s words, or
  `unmount_failed`'s), also where nothing else is shown.
- The card taken out or replaced: the wait goes, and nothing is said of it.

The record may say how the release ended before the answer that it goes on
arrives through the launcher: the answer then shows that end, not a wait.
Only the wait is ever replaced, never another line or dialog.

## Controls

| Input | Action |
| --- | --- |
| Up / Down | Move within the arc or the options, wrapping |
| Left / Right | Change a choice backwards or forwards; nothing elsewhere |
| A, Enter, Return, Space | Enter, run the option, or answer a dialog |
| B, Esc, Backspace | Back one level, or close the dialog; inside a game, the game decides (MUN Collect exits) |
| Pointer | A click on an entry focuses it, or enters it when it has the focus; on an option runs it; on a dialog's answer chooses it; the wheel moves (a convenience of the laboratory's window) |

In a dialog, Up, Down, Left and Right move between its answers. Back from
the Settings arc returns to Settings on the main arc.

Controllers (`src/gamepads.*`, rules in `src/gamepadmap.*`): every pad
Linux's input layer reports with a gamepad's south button drives the menus
as the keyboard does. Its directional pad and left stick are Up, Down, Left
and Right; the bottom face button (the kernel's south) is Return and the
right one (east) Escape, delivered to the window as those keys, so waking,
a key held and the sounds behave the same. A pad that presents itself as
Nintendo's (vendor 057e) keeps Nintendo's layout: A, on the right, is
Return and B, at the bottom, Escape. A direction held repeats after
400 ms, then every 80 ms; the stick counts once pushed past 60 % of its
travel and until it is back within 40 %, and diagonally the axis pushed
further counts. Pads are found as they connect and let go of when they
disconnect, nothing held after. When the kernel drops a pad's events, the
rest of that report is ignored and the shell resumes from the pad's state,
read from its node: no stale event acts, and Accept or Back is never
pressed by it; a button or direction pressed meanwhile acts once let go and
pressed again, and a direction held since before keeps acting, taking over
from one let go. The shell reads `/dev/input` through its `input` group;
nothing goes back through the kernel.

Tested: GameSir Nova Lite over Bluetooth, on a laboratory board, in its
Android mode (kernel `hid-generic`) and its Switch mode (a Pro Controller to
the kernel, `hid-nintendo`); and a DualShock 4-type pad over Bluetooth on
the MUN Dev board, in the menus and in a game. Planned, not tested:
DualSense (`hid-playstation`), Xbox controllers (`xpad`, `hid-microsoft`)
and Nintendo's own (`hid-nintendo`), which the kernel reports with the same
codes.
Pairing is BlueZ's; the shell asks for it through
[`mun-bluetooth`](../mun-bluetooth/README.md).

## Build and run

The image build compiles the shell with `deploy/build.sh` (Debian 13, Qt 6.8)
and installs it with `deploy/stage.sh`; `./mun dev build` runs both (see
[vm/README.md](../../vm/README.md)). In a running guest:

```sh
./mun vm shell-log                          # journal of the shell service
./mun vm run -- systemctl restart mun-shell
```

For UI iteration, `MUN_SHELL_QML_DIR=/path/to/qml` makes the binary load
`Main.qml` from disk instead of its compiled-in module. Types compiled into
the binary take precedence over files of the same name in that directory,
so other changed components only take effect under different names (or in
a new build).

Under a desktop session (X11/Wayland) the same binary runs in a window: unset
`QT_QPA_PLATFORM` and keep `QT_QUICK_BACKEND=software` if no GPU is available.

## Recovery

- The unit treats exit status 1 as success: Qt's framebuffer VT handler exits
  with 1 after SIGTERM, which is how the launcher stops the shell for a game.
  Status 75 is the shell asking to be started again (a new resolution).
  Status 69 (no usable display) and 70 (the interface did not load) are
  failures, restarted after 5 seconds without a limit; `./mun vm shell-log`
  shows the shell's own account of each.
- A shell that reaches its memory ceiling (`MemoryMax=2G`) is killed alone,
  with the result `oom-kill`, and started again like any failure. The
  decoding markers stay, so if a card's image was being read, that
  insertion is skipped from then on (*A game's identity*).
- A resolution that leaves the screen dark goes back by itself after 15
  seconds, and a restart or power cut before it is kept does the same. The
  choice is `display/resolution` in the settings file; removing the line
  returns to Automatic.
- qemu-ga keeps answering regardless of the shell: `./mun vm run -- …`.
- If the launcher dies mid-session, systemd starts the shell when the game unit
  stops (the session's cleanup unit), and the launcher's restart adopts a running game; see
  `services/mun-launchd/README.md`.
- `sudo systemctl stop mun-shell && sudo systemctl start getty@tty1` returns
  a text login on the console display.
- `sudo systemctl disable mun-shell && sudo systemctl enable getty@tty1`
  makes that permanent.
- The serial console (`.local/mun/guests/<name>/console.log`) still receives
  kernel and systemd messages; the shell owns only tty1.

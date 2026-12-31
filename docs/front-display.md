# The front display, 3MB1

**Experimental.** 3MB1 is an optional 256 × 64 yellow OLED with 16 grey
levels. The image includes [mun-displayd](../services/mun-displayd/README.md)
and the console's own scenes. The service starts only when
`/dev/spidev12.0` is present. The Q6A image enables SPI 12 on the 40-pin
header for it: an overlay of the board's device tree, applied when the
image is built
([front-display.dts](../os/mkosi/mkosi.profiles/q6a-dev/front-display.dts)),
that every boot entry starts with. It reserves pins 19, 21, 23 and 24 of
the header for the panel, at chip select 0, which nothing else may share.
SPI cannot tell whether a panel answers, so the device is there on every
Q6A and says nothing about the panel: a Q6A without it boots and plays the
same, the service runs, and what it sends reaches nothing.

## What the console shows on its own

Every scene with words is in the console's language, English or Spanish
(Settings › Language), from the start on: MUN Shell tells the display's
service the language when it starts and whenever the player changes it,
and the service keeps it, so the next start's "Warming up" is already in
it. A console that has never told it, its first start included, shows the
English scenes until it does. The MUN mark has no words.

| Scene | English | Spanish |
| --- | --- | --- |
| Starting | Warming up | Calentando motores |
| The dashboard | Hello! | ¡Hola! |
| A game | Here we go! | ¡Allá vamos! |
| Leaving a game that ended well | Good game! | ¡Buena partida! |
| Leaving a game any other way | See you next time! | ¡Hasta la próxima! |
| Turning off | See you soon! | ¡Nos vemos pronto! |

- **Starting:** "Warming up" from the moment the display's service is up
  until the dashboard is on the TV. A start that never reaches the
  dashboard goes dark after two minutes.
- **The dashboard:** the first time in a boot, the MUN mark, then
  "Hello!" for eight seconds; then the panel goes dark.
- **A game:** "Here we go!" as the launch is accepted. How it ends depends on
  whether the console can see the game's first picture
  ([runtime](runtime.md#first-picture)):
  - `linux-arm64-gl-v0` and `linux-arm64-wayland-v0`, a first picture the console sees: "Here we go!"
    repeats until that picture is up, and ends then. Where the console
    cannot tell that picture, it ends as the game starts.
  - `linux-arm64-v0`, no first picture the console can see: "Here we go!" plays
    once and ends by itself, however long the game takes to show something.
- **Leaving a game:** once, whatever the result: "Good game!" when the
  game ended well (it exited, or the player closed it with the system
  button), "See you next time!" when it failed, crashed or did not start,
  or its launch was cancelled. Nothing when the console is turning off.
- **Turning off:** "See you soon!", then a sweep wipes it to dark, once
  the console's other services have stopped. It also shows on a panel that
  had gone to sleep. It plays for six seconds at most; the display's
  service, asked whether the console is shutting down, waits up to one
  second for the answer, and systemd stops it after ten seconds whatever it
  is doing. A restart of the display's service alone shows nothing.
- **Sleep:** two minutes after the player's last action the sweep crosses
  the panel and leaves it dark: it wipes away what is shown, and a panel
  that is already dark lights up for the sweep alone, unless a game is
  played. The panel then stays dark until the player's next action, but
  for panel care's sweep below.
- **Panel care:** every 30 minutes, when no game is played and no scene is
  playing, a sweep crosses the panel from left to right. A dark panel
  lights up for it and goes dark again; a picture that stays comes back
  behind it. A game is played from the moment its launch is accepted until
  its session ends, whether or not it draws on the panel, so the sweep never
  lights the panel during a game, also once "Here we go!" is over. A game that
  starts stops a sweep under way.

The player's Off in Settings keeps all of these dark.

## Games

A game can send completed frames during its session. The game draws text
and graphics. The console controls brightness, dimming, pixel shifting
and sleep. Players can turn the panel off in Settings. Gameplay must remain
fully functional on the TV when the display is off or unavailable.

## Declaring it

A game names the API it speaks in its manifest
([card format](game-cards.md#the-front-display)):

```toml
[front_display]
api = "mun-display/1"
```

`mun-card create --front-display` writes it. A game without the table gets
nothing; a version the console does not know is played as without the panel.

## The session's endpoint

When the game starts, `MUN_DISPLAY_SOCKET` ([runtime](runtime.md#environment))
names a socket of its session's own: `AF_UNIX`, `SOCK_SEQPACKET`, one datagram
a message, one connection at a time, from the game's user only. It is absent
when the console gives none (no service, no panel path, a game that did not
declare it); a game must play the same without it. It goes when the session
ends, and what the game sent goes with it. It also goes if the front
display's service restarts during the session: the game's next frame finds
it gone (the reference client answers absent) and the game plays on without
the panel until its next session.

## Messages, version 1

Every message is a 16-byte header, little-endian, and its payload:

| Field | Size | Value |
| --- | --- | --- |
| magic | 4 bytes | `MUND` |
| version | u8 | 1 |
| kind | u8 | 1 hello, 2 frame, 3 clear |
| flags | u16 | 0 |
| expiry | u32 | a frame's: milliseconds it may stay up without a newer one, at most 600,000; 0 until replaced |
| spare | u32 | 0 |

- **hello** has no payload. The console answers with a hello whose payload is
  the panel's width (u16, 256), height (u16, 64), depth (u8, 4 bits) and rate
  (u8, frames a second it shows), then a spare u16.
- **frame** carries the picture: 256 × 64 pixels of levels 0–15, two a byte,
  the left one in the high nibble, rows from the top: 8,192 bytes.
- **clear** has no payload: the game's picture goes.

Nothing else is answered: a frame is never acknowledged, and nothing says
whether it was seen. The rate the hello gave holds for the whole session:
its first picture is up at once, and each later one waits for its turn, one
every 1 / rate seconds, the newest frame then; nothing queues, and a frame
replaced before its turn is never shown. A clear takes the picture off at
once, and so does an expiry; neither gives the next frame an earlier turn,
and a frame cleared or expired before its turn never appears. A game that sends much faster
finds its socket full, and should drop that frame rather than wait. A message that is malformed, of another version or of
the wrong length is dropped.

[`examples/front-display`](../examples/front-display/README.md) is a
reference client in C, with a sample that shows the panel's 16 levels.

## What is shown

- The game's newest frame, while it sends them, at the player's brightness:
  a game has no say in brightness, and the player's Off keeps the panel dark.
- Panel care applies as to the console's own scenes: a picture that stays the
  same moves by a pixel every 30 seconds, bright regions that stay are dimmed,
  and the panel sleeps two minutes after the player's last action. The
  console has no resting scene for a still picture to give way to.
- Sleep and the player's Off do not replace the game's frame: at the
  player's next action, or when the player turns the panel on again, the
  frame standing then (one whose expiry has not passed) is up again without
  the game sending it anew.
- The console's loading picture ends first; the game's frame then takes the
  panel. When the frame goes (the session ends, the game clears it, its expiry
  passes) the panel shows what the console has then, without playing the
  start-up again.

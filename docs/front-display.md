# The front display, 3MB1

**Experimental.** 3MB1 is an optional 256 × 64 yellow OLED with 16 grey
levels. The image includes [mun-displayd](../services/mun-displayd/README.md).
The service starts only when `/dev/spidev12.0` is present. The Q6A image
enables SPI 12 on the 40-pin header for it: an overlay of the board's
device tree, applied when the image is built
([front-display.dts](../os/mkosi/mkosi.profiles/q6a-dev/front-display.dts)),
that every boot entry starts with. A Q6A without the panel boots and plays
the same: the service runs, and what it sends reaches nothing.
The Q6A build does not include built-in scenes.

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
ends, and what the game sent goes with it.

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
whether it was seen. The newest frame wins and nothing queues; a game that
sends faster than the panel shows finds its socket full, and should drop that
frame rather than wait. A message that is malformed, of another version or of
the wrong length is dropped.

[`examples/front-display`](../examples/front-display/README.md) is a
reference client in C, with a sample that shows the panel's 16 levels.

## What is shown

- The game's newest frame, while it sends them, at the player's brightness:
  a game has no say in brightness, and the player's Off keeps the panel dark.
- Panel care applies as to the console's own scenes: a picture that stays the
  same gives way to the console's resting scene, bright regions that stay are
  dimmed, and the panel sleeps two minutes after the player's last action.
- The console's loading picture ends first; the game's frame then takes the
  panel. When the frame goes (the session ends, the game clears it, its expiry
  passes) the panel shows what the console has then, without playing the
  start-up again.

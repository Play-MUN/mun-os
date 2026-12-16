# Front display: a reference client

A client of the front display's contract, `mun-display/1`
([docs/front-display.md](../../docs/front-display.md)), in C11 with no
dependencies, and a sample that uses it. It is the contract's reference: a
game can take it as it is, or speak the same messages its own way.

| File | What it is |
| --- | --- |
| `mun_display.h`, `mun_display.c` | The client: open the session's endpoint (`MUN_DISPLAY_SOCKET`), send a packed frame or an 8-bit picture, clear, close |
| `ramp.c` | The sample: the panel's 16 levels as bands, for ten seconds |
| `tests/test_client.c` | Host-side checks: the packing, and every call without an endpoint |

Every call is valid whether or not the console gave an endpoint: without
one, a frame is dropped and the game goes on, and nothing says whether a
frame was seen. Only a Linux console has the endpoint; elsewhere every call
answers that there is none.

```sh
make test                  # the host-side checks, any C11 compiler
make ramp                  # the sample, built inside the console guest as MUN Collect is
```

A game that uses it declares the API in its manifest (`mun-card create
--front-display`, [the card format](../../docs/game-cards.md#the-front-display)).

# Saves on the card

Saves live on the card and travel with it: a player can continue on
another console with nothing but the card. The console writes them; a game
never writes to the card itself. A game on a `mount`-access card reads its
content through a read-only mount ([runtime.md](runtime.md#content-during-play));
saves never go through it. This document is the save
contract as MUN™ OS implements it. The card format is in
[game-cards.md](game-cards.md), the game's side of a session in
[runtime.md](runtime.md).

There are two ways a game's progress reaches the card:

- **Single-object saves.** The game asks the console to save one JSON object
  (MUN Collect).
- **Directory saves.** The game writes its own files, unmodified, and the
  console copies declared files to the card at moments it can verify.

Both are stored the same way.

## Storage

A card's save is `<saves.location>/<card.id>/save.json`, for example
`saves/mun.collect/save.json`: a JSON envelope written by the console.

```json
{"format": "mun-save/1", "game": "mun.collect", "content_version": "0.1.0",
 "schema": 1, "saved_at": "2026-09-19T16:40:12Z", "session": "s…", "insertion": "…",
 "payload": { … }}
```

- `format` is the card's generation: `mun-save/1`, or `neptune-save/1` on a
  card of the earlier generation ([game-cards.md](game-cards.md#naming-generations)).
- `content_version` is the game version from the manifest; `schema` is the
  save schema the game declares. They are independent: the game decides which
  schemas it can read.
- A directory save's envelope also carries `"payload_kind": "files"` and a
  payload listing each file with its size, SHA-256 and base64 data.

Next to it the console keeps `save.json.prev`, the previous envelope, and
moves a file it cannot parse aside as `save.json.damaged-<time>` instead of
deleting it. If the card has no `saves.location` directory, the console
makes it, and the game's directory in it, at the first save.

The envelope of a single-object save is at most 112 KiB on the card: the
game's 64 KiB as the console spaces them out, and the envelope's own fields.
The console measures the bytes it is about to write against the bound it
reads with, so a save it confirms is one it reads back whole; a larger file
under that name is treated as a damaged save by the console and by
`mun-card`.

### What "saved" means

A save is confirmed only after the new envelope was written to a temporary
file and synced, the previous `save.json` got its second name
`save.json.prev`, the temporary file was renamed onto `save.json` in one
operation, the directory was synced and the card was remounted read-only,
which flushes the journal and marks the file system clean. At every step the
card still holds a loadable save: the old one until the final rename, the new
one after it.

The kernel refuses that last remount while a file removed from the card is
still open, and a save removes one, the previous copy it replaces; a game on
a `mount`-access card can hold it open through its own view of the card.
The save is then answered `sync_failed`, "La partida se escribió, pero la
tarjeta no pudo cerrarse; no la retires todavía": the bytes are on the card,
but a card pulled while writable is one the console would refuse. The
console does not leave it so: it tries the remount again every 5 s and before
any safe removal, which answers `card_busy` for as long as the card is still
writable (`game_busy` for a game of the library, which cannot be taken out),
with `cause: "close_failed"` and `pending: false`: the release is called off,
the card must not be pulled, and the release may be asked again.

The writer reaches the save directory one component at a time without
following links; a link or a component of the wrong type anywhere on the way
is `save_path_unsafe` and nothing is written. Nothing existing is opened for
writing, and a pipe, device or socket left under a save name can never make
the console wait.

### Restore

When a game is started, the card service copies the current `save.json` into
the session's working directory. If `save.json` is missing or is not a
regular file while `save.json.prev` is a valid envelope of the card's
generation, the previous save is handed out instead, marked as recovered; for
a directory-save card, an envelope whose files do not match their own hashes
counts as unusable too. A single-object `save.json` that does not parse as an
envelope is still handed to the game, which reports it, and is not
overwritten until the player saves on purpose.

A save envelope of the other naming generation is not restored: a valid
`save.json.prev` of the card's own generation is used instead, otherwise the
game starts without a save and the session result says the card's save was
not used. The file stays on the card.

## Single-object saves

The console gives the game two environment variables ([runtime.md](runtime.md)):

- `MUN_SAVE_FILE`: the current save, copied into the working directory
  (`work/save.json`); absent file means a new game.
- `MUN_SAVE_SOCKET`: a UNIX socket that only this session's game can reach,
  open only while the session is running.

To save, the game connects, sends one line and reads one line:

```json
{"type":"save","schema":1,"data":{ … the game's own object … }}
{"type":"saved","ok":true,"bytes":196}
{"type":"saved","ok":false,"error":{"code":"no_space","message":"…"}}
```

- `schema` is a positive integer; `data` is a JSON object of at most 64 KiB,
  stored verbatim and never interpreted by the console. The 64 KiB are
  measured as compact JSON in UTF-8, no space between values and every
  character as itself, however the line spells it: a character sent as a
  `\uXXXX` escape counts as its UTF-8 bytes. A larger object is
  `save_too_large`. Text that UTF-8 cannot carry (half of a surrogate pair,
  which JSON can spell) is `save_invalid`: the card would not keep what the
  game sent.
- The line itself may take up to 388 KiB (six times the bound, the most an
  escaped object needs, and 4 KiB of framing); a longer one is answered
  `save_too_large`. A line that is not a JSON object, is not UTF-8 or nests
  arrays and objects more than 64 levels deep is not a request and gets no
  answer.
- One request per connection, sent within 10 s of connecting: a connection
  that has not asked by then is closed, and anything after the request line
  is ignored. The socket holds eight connections; a ninth takes the place of
  the one that has kept silent longest, never of one waiting for its answer.
- One save at a time per session (`save_busy`). A reply arrives only after the
  card holds the save, or with the reason it does not: `no_space`,
  `card_removed`, `card_mismatch`, `save_path_unsafe`, `save_too_large`,
  `save_invalid`, `sync_failed`, `write_failed`, `save_failed`, `no_session`,
  `reader_unavailable`, `card_unavailable`.
  `save_timeout` is neither: the request reached the card service and no
  answer came back within 20 s, so the save may or may not be written. A
  game shows it as unconfirmed, not as lost, and may ask again.
- A save is bound to the session and the insertion it was started from; a
  late reply for a session that has ended is not delivered, and a card that
  replaced the original in the same slot never receives it.
- A game should show "saved" only after `ok: true`. Without the two
  variables it can still play, but cannot save.

`examples/mun-collect` implements the game side
([README](../examples/mun-collect/README.md)).

## Directory saves

For a game that writes its own save files, the manifest declares which files
are saves:

```toml
[saves]
location = "saves"
directory = ".mygame/save"           # relative to the game's HOME, 8 folders at most
units = ["*.sav", "screen-*.zsc"]     # file name patterns in that directory, "*" the only wildcard
checks = ["zlib-xml", "zlib"]         # one completeness check per pattern
max_bytes = 8388608                   # bound on the sum of the saved files, 1 KiB to 8 MiB
```

The four fields go together or not at all, and only a `game` card may declare
them. At most eight patterns. Each file in `directory` whose name matches a
pattern is a **unit**: a file that is a complete save by itself. Nothing else
in the game's home is saved; settings and caches stay in the session's RAM.

| Check | A unit passes when |
| --- | --- |
| `zlib` | its bytes are one complete zlib stream, with nothing after its end |
| `zlib-xml` | as `zlib`, and the inflated bytes are well-formed XML once wrapped in one root element |
| `xml` | well-formed XML once wrapped in one root element |
| `any` | always; only for formats that cannot be torn |

For both XML checks one NUL at the very end is ignored; document type and
entity declarations are refused. The document is read in UTF-8, US-ASCII,
ISO-8859-1 or another single-byte encoding its declaration names; a unit in
UTF-16, in a multibyte encoding (Shift-JIS, EUC-JP, GBK) or under a name the
console does not know cannot be shown to be complete and fails its check. A
truncated in-place write fails `zlib` and `zlib-xml` by construction.

How far a unit may inflate is bounded: to 64 times the card's
`saves.max_bytes` and never beyond 64 MiB, and a `zlib-xml` unit to 16 MiB.
The units checked together (one save on the card, or one copy of the
directory) also share a budget of four times that bound: when more than four
`zlib` or `zlib-xml` units are checked at once, each may inflate to its share
of it (with 64 of them, a sixteenth of the bound each). Units checked `any`
or `xml` take no share. A unit that would inflate further fails its check. `mun-card` judges a unit
by the same rule, bounds and encodings included, when it decides whether a
card's save is one the console would restore.

### When the console copies them

The console copies units only at an instant it can show to be a save point:

1. A unit was closed after being written, or renamed into place, or the game
   has stopped. Nothing is copied because time passed.
2. The game is frozen (its whole cgroup), so no process of it runs meanwhile.
3. Every unit can be read with a read lease, which the kernel grants only
   when no process has the file open for writing or mapped shared and
   writable. A refused lease means a writer is in the middle: nothing is
   taken, the game is thawed, and the next close tries again.
4. Every unit is a regular file with one link, within the bound, and passes
   its check.

The freeze lasts milliseconds. A unit that fails its check or has vanished
keeps its last saved version (it is *carried*), so a torn file never costs
another unit's new progress; a new unit that fails is left out. Both are
reported. A unit is carried as the card holds it. While no write is in
doubt the console knows that: the save it restored or last confirmed.
After a write that was not confirmed, or whose record the console could
not keep through a restart of its launcher, it asks the card service
which units the next launch would be given, each by its SHA-256, and
carries each from a copy it keeps with that digest: its record of the
last confirmed save, or the payload of a write in doubt. A unit the card
holds and the console keeps no readable copy of is carried from nothing
else: that save is not written, the card keeps every unit it has, the
player is told, and the next save point, or the last capture when the
game stops, asks again. Once the copy can be read, or the game has the
unit whole in its directory, the save is written with every other unit
kept. A copy identical to the last one written is not written again.
After the game stops, the console accounts for every write it made, captures
once more and returns to the shell only when the card has answered.

At the start of a session the console checks the envelope (format, card id,
names, sizes, hashes and checks) and writes the units into `directory`
before the game runs; anything wrong refuses the whole envelope, and the
player is told. Directory-save games get neither `MUN_SAVE_FILE` nor
`MUN_SAVE_SOCKET`.

### What the player is told

The session result carries the outcome as notes, each a stable code, and
the shell words them under the result line in the console's language. A
session that ended as the player meant, with no note but `saved` or
`no_save_asked`, needs no answer: a notice says how long the game was
played, from a minute on. That a game saved is for the game to say. Any
other session is told in a dialog:

| Note | When | In English |
| --- | --- | --- |
| `saved` (`saved_at`) | the last save was written | "Progress saved on the card (HH:MM)." |
| `not_saved` (`error`, when a write failed) | the last attempt was refused, never left the console, or could not be checked whole | "The latest progress was not saved on the card."; with `no_space`, "The latest progress was not saved: there is no space left on the card." |
| `lost_after` (`held_at`) | the card was removed, or the reader lost, with unsaved changes and no write of them on its way; `held_at` is the time of the save the card holds | "Progress after HH:MM was not saved on the card." |
| `not_delivered` | the same, when the card holds no save | "This session's progress was not saved on the card." |
| `save_unverified` | the console could not take a read lease at all: it cannot tell whether the game is writing, and nothing is copied while the game runs | "The console could not check whether the game was writing its saves, and did not copy them during play." |
| `slot_kept_previous` | a unit was carried | "A save slot was not complete; its previous version was kept." |
| `slot_left_out` | a new unit was left out | "A new save slot was incomplete and was not saved." |
| `restored_previous` | the save was recovered from the previous copy | "The save was recovered from its previous copy." |
| `restore_damaged` | the save could not be loaded | "The save could not be loaded." |
| `save_other_generation` | the card's save belongs to another card and was kept from the game | "The save on the card was not used: it does not belong to this game. It is kept on it." |
| `not_watched` | the launcher restarted and could not watch the saves again | "This session's progress could not be saved: the console could no longer follow the game." |
| `save_unconfirmed` | the last save, the game's own or the console's write of its directory, was sent and never answered (`save_timeout`): also when the card was removed or the reader lost while it was on its way | "The console could not confirm the last save on the card." |
| `saved_earlier` (`saved_at`) | beside `save_unconfirmed` or `not_saved`: an earlier save of the session was confirmed | "An earlier save was confirmed at HH:MM." |
| `earlier_unconfirmed` | beside `not_saved`, for directory saves: the last write was refused, and one before it with other contents was never answered | "The console could not confirm an earlier save of this session." |
| `no_save_asked` | the game asked for no save | nothing |
| `unchecked` | the session ended while no launcher supervised it, or the launcher restarted and the game asked for no save afterwards | "The console could not check whether the latest progress reached the card." |

The rule is one for both contracts. Progress is said saved only when the
card service confirmed the write; a write it refused, or one that never
left the console, is `not_saved`; a write that was sent and never answered
is `save_unconfirmed`, because the card service may still complete it. An
earlier confirmed save is named as earlier, with its time, and never
stands for what came after it.

A game that asks for its saves itself (`MUN_SAVE_SOCKET`) is told of the
last save it asked for, in the order it asked: an answer belongs to the
request that caused it, so the confirmation of an earlier request never
makes a later one that was refused read as saved, whichever comes first.
A request answered `save_busy` is not counted. If the game ends, by itself
or not, while a save is still unanswered, the session waits for the answer
as long as a save may take (25 s) before the shell returns: the result
reads `save_unconfirmed` meanwhile, and what the answer says once it
comes, also after the wait was given up. The reason the game ended
(`exited`, `crashed`, …) is kept beside it. The answer is never handed to
another session.

For directory saves, a write left unanswered during the session is tried
once more when the game stops, with what the directory holds then.

Every directory save names the units it was prepared over, by their
SHA-256 (its `base`). The card service writes it only if, at its turn,
the card would still give the next launch exactly those units, and
otherwise refuses it before anything is written (`save_changed`): a
write that ended after the console asked, or one it never had an answer
for, is then on the card, and the console asks again and captures the
same save point again, also as the session's last capture. So a unit is
never written over with a version older than the one the card holds.
The card service answers the question about what the card holds only
when no write of that card is under way or waiting, and answers it with
what such a write left; the console does not send a save while its
question is out.

The card service writes one save of a card at a time and never drops the
newer one for that: a save of the same session that arrives while its
earlier one is still being written waits, one at most, and is written
when the first ends, if the card then holds what it was prepared over. It waits with the payload it was accepted with,
one payload within the card's bound: the launcher may stop waiting for
its answer meanwhile, or be restarted, and keep that file under another
name, and the save is still the session's newest. Everything else is
examined again then as if it had just been asked: a card taken out or
replaced, a release asked for meanwhile, or a session that is over (its
directory is gone with it) refuse it, so a save never reaches another
insertion, edition or session, and the card service's journal says that
it was not written and why. Nothing is
tried again by itself and the session's one deadline (25 s from the
game's stop) is not moved: what is unanswered when it passes is
`save_unconfirmed`. A save of another session, or a third while one
waits, is `save_busy`.

Until a write is confirmed after an unanswered one, the result does not
say saved. If the attempt that followed carried the same contents and was
refused, it stays `save_unconfirmed`: the first may yet be written. If it
carried newer contents and was refused, those are known not to be on the
card and the first is still not known: `not_saved` with
`earlier_unconfirmed`. The pair is said of the session's last capture and
of no earlier one: a last capture that never left the console (no payload
could be prepared for it, or it is more than a save may be) is compared
in the same way, and one that could not be compared at all, because the
game's files could not be read, leaves the result `save_unconfirmed`.
Same or newer is told by the files themselves,
their names and their bytes, never by when each was captured, and holds
across any number of launcher restarts: each adopting launcher reads the
unanswered writes back from the copies kept of them, and leaves those
copies for the launcher after it. If a copy cannot be read, or more
writes went unanswered than are kept apart (two), what the card may hold
is not known from them and nothing is said to differ from it: the result
stays `save_unconfirmed`. Where the card service has said what the card
holds and the save could not be written for want of a copy, progress of
the game's own that the card does not hold is known not saved, and is
said so. When the card service does not say what the card holds (it is
out of reach, refuses the question or does not answer in time), nothing
is written over the card's save: the result names the error
`card_unverified` ("the console could not check what the card
holds; its save was kept unchanged"), beside `not_saved` or within the
pair above, as the game's progress compares with the writes in doubt. A card removed, or a reader lost, while a write is
on its way leaves it `save_unconfirmed`; with nothing on its way, the
changes after the last confirmed save are `lost_after`. Whatever
happened, the console keeps at most four copies of a save beside its
record of the last one written.

The console skips a write when the directory holds exactly what the card
does. It knows what the card holds after restoring it and after a
confirmed write. After a write that was sent and not answered, or that
failed in the writing, it does not, and the next capture is written even
if it equals the last confirmed one: a game that goes back to an earlier
state is given that state at its next launch, not the write nobody
confirmed. A write refused before anything was written (`save_busy`), or
one that never left the console, changes nothing of what is known.

That doubt belongs to the session, not to the launcher's memory: the
payload of the write in doubt is itself kept in the session's own
directory, beside the record of the last confirmed write, and a launcher
that adopts the session after a restart finds it. Keeping it is one
rename and writes nothing new, so a directory with no room left cannot
refuse it; if the rename fails all the same, the payload stays where it
was written, which says the same. It goes only after a confirmed payload
has become the record, or when a newer payload in doubt stands in its
place; a write still in flight when the launcher stopped is a doubt as
well, and so is a confirmed write whose record could not be kept. One
such payload is kept, the newest: while the record cannot be kept, each
confirmed write takes the place of the one before, so a session leaves
one payload behind and not one for every save. A payload that cannot be
removed either is tried again at each later save; with two of them
still there no further save is prepared until they can be removed, and
the result says the last state was not saved. Unanswered writes beyond
those kept apart that could not be set aside under one name count with
them, so that neither kind grows with the number of saves or of
restarts. A launcher
that adopts a session and cannot list what its directory keeps does not
conclude that it keeps nothing: until the listing can be read whole it
captures nothing, and a session that ends first is `save_unconfirmed`.
Nor does one that cannot read its record of the last save written
conclude that nothing was saved before: a unit the game removed or left
incomplete is kept from that record, so without it no save is written,
the card keeps every unit it had, and the read is tried again until the
session ends.
With a
doubt the adopted session asks what the card holds, writes what the
directory holds at its next capture over that, and says saved only for
that write; without one it skips what the card already holds, as a
session never interrupted does.
Nothing is written when there is nothing to save and nothing was ever
confirmed: no empty save is made.

Times are seconds since the epoch, shown as the console's clock. For a game
of the library the place reads "on this console". The result also carries
`message`, the same in a Spanish sentence, for the journal: the shell does
not show it. A note the shell does not know, or a result with no notes,
reads as a plain line that claims no more than `ok` says ("The latest
progress may not have been saved on the card.").

### Limits

- Each unit is independent: there is no transaction across several files. A
  game whose save spans files that must match cannot be declared safely yet.
- Deleting a unit is not propagated; it stays on the card.
- Settings do not travel; a save made on one console is loaded from the
  game's slot list on another.

## Removal and failures

- **Safe removal** refuses while a session uses the card; otherwise no new
  writes are accepted, a write in flight completes, the card is unmounted
  strictly, and only then may it be pulled. If the unmount fails, or the card
  is still writable after a save ([What "saved" means](#what-saved-means)),
  the card stays mounted and usable and the request may be retried.
- **Unexpected removal** ends the session (`card_removed`); a write in flight
  fails and is reported; the previous save on the card is intact.
- A card pulled during a write comes back needing journal recovery, and the
  console refuses it until it is repaired elsewhere (`e2fsck`); the console
  has no in-place repair.
- A card full of data fails the write with `no_space`; the previous envelope
  stays. So does the console's disk for a game of the library, its first save
  included.
- In the laboratory a card image is never attached to two running guests at
  once; moving a card between guests is detach, then attach.

These guarantees are established in QEMU guests. What a physical card does
on power loss or an abrupt pull has not been measured.

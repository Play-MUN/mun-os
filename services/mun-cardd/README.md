# mun-cardd

Card service for the console: detects cards, checks and mounts them
read-only, validates the manifest with the shared `mun_card` package,
publishes state to the shell and the launcher over a local UNIX socket,
stages a game's entry and writes saves. Card format:
[docs/game-cards.md](../../docs/game-cards.md); saves:
[docs/saves.md](../../docs/saves.md).

## Behaviour

- Eligible devices: virtio disks whose serial starts with `NPT-` (what
  `./mun vm card-attach` assigns) and, when the image names a board's card
  reader in `MUN_CARDD_SLOTS` (sysfs paths of the reader's controller,
  separated by `:`; none by default), the whole card in that reader, named
  `NPT-sd-` and the card's CID. Only a whole disk whose sysfs path lies
  under a named controller counts: the board's other disks, its system
  eMMC among them, never do, although the device policy that lets the
  service open the reader's MMC devices also covers them. System disks and
  anything else are never inspected or mounted.
- Present at start and inserted later: udev events plus a sysfs rescan every
  5 s as a safety net. The udev monitor listens before the first scan, so a
  card put in between is not left to the next rescan; a monitor that cannot
  be opened leaves the scans alone, as on a system without udev.
- Before mounting: whole-image ext4, clean superblock, no recovery flag, no
  partition table. Mount options `ro,nosuid,nodev,noexec,errors=remount-ro`,
  with the journal loaded (see *Saves*), under `/run/mun/cards/<slot>`;
  `<slot>` is `c1`, `c2`… chosen by the service.
- Validation runs in a worker thread; results for a card removed meanwhile are
  discarded (generation counter). Invalid cards are published as such and
  then unmounted, and the journal names each one once per insertion: slot,
  device, serial, code and reason (`c1 (vdc, NPT-card01) refused:
  image_has_errors: …`).
- One active card. A second card waits unmounted with reason
  `another_card_active`; when the active card is removed, or released
  safely, the waiting one is evaluated automatically. A released card is
  still published `active` (the shell shows it until it is taken out) but
  holds nothing: when another card becomes active it is published once
  more, `active: false`, so that no client ever sees two. Nothing is
  launched, ever.
- Removal: unmount (lazy if busy), `removed` event, promotion of a waiting card.
- An unmount that cannot even start (no process to be had: the service's
  task limit, memory) leaves the mount as it is and recorded: the card is
  still published as refused or removed, the service's loop tries its
  unmount again every 5 seconds (no thread is needed for that, nor for any
  timer whose thread cannot start), and a safe release meanwhile is
  answered `unmount_failed`, never `released`, whether the card is still
  in or already gone.
- A mount that cannot even start, for the same want, refuses the card once
  (`mount_failed`, told and logged once). It never mounted and holds
  nothing: a card put in after it goes ahead, the refused one then waits as
  a second card does, and each rescan tries its mount again without telling
  anyone until one starts. A mount that ran and failed, or an invalid card,
  is not tried again.
- For a valid card, its MUN Shape package is copied to RAM for the shell
  ([MUN Shape export](#mun-shape-export)).

## Contract (protocol 1)

Socket `/run/mun/cardd.sock`, root:mun-shell 0660, one JSON object per
line, server to client only. The code of this socket and of the control
socket (framing, what each client may leave unread, how many connect, a
request line's limit) is `card_wire.py`; it holds no card state and asks
the manager in `cardd.py` for everything it says.

The files of a save (the write to a card or to the console's store, the
previous copy, the copy handed to a launch, the launcher's payload file
of a directory save) are `card_saves.py`; the manager decides when each
runs and gives it the service's `log`.

```json
{"type":"snapshot","protocol":1,"reader":"ready","cards":[<card>...]}
{"type":"card","card":<card>}
{"type":"removed","slot":"c1","insertion":"3f9a…","device":"vdc","serial":"NPT-card01"}
```

`<card>` = `{slot, insertion, device, serial, state, active, info, error, shape, release_failed}`
with `state` ∈ `reading | valid | invalid | waiting`, `info` the validated
manifest (`id, title, version, kind, arch, profile, root, entry, cover, saves,
runnable, schema`) plus `cover_data` (base64 PNG, at most 1 MiB, only
when a cover exists), `error` = `{code, message, detail}` or null. Mount points
stay inside the service's private mount namespace (systemd sandbox); no path
crosses the socket and the shell needs no access to `/run/mun/cards`. A client
that connects receives the snapshot first; a client that loses the socket
shows "reader unavailable" and reconnects.

`release_failed` is null, or how the last release of this insertion
ended when it had already told everyone who asked that it went on by
itself (`pending: true`, below) and could then not let the card go:
`{attempt, error}`, with `error` as the request would have heard it. The
card is then in use again.

`shape` is null, or the card's MUN Shape record (below); a change of it
alone is published as `{"type":"shape","slot","insertion","shape"}`, so it
never resends the cover. Consumers that do not know Shape ignore both.

`insertion` is a random token minted for that one insertion. Slots restart at
`c1` with the service and the serial is the card's own claim, so a consumer
that must know whether the card present now is the card it saw earlier (the
launcher, for a running session) compares insertions; a stage request that
names another insertion is refused with `card_mismatch`.

Framing: one line, its newline included, never exceeds `MAX_FRAME_BYTES`
(2 MiB): a 1 MiB cover is ~1.33 MiB of base64 plus metadata. The consumers
(shell, launcher) accept exactly that per line and reconnect on anything
longer, ended or not (`tests/test_frame_limits.py` holds the three to one
value and one answer). Should a frame ever
exceed the budget, the state is sent with `cover_omitted` instead of the
picture. Writes are queued per client: a peer that has not drained its socket
yet keeps its bytes queued until the socket is writable again, and only a
peer that leaves more than 8 MiB unread is dropped. A partial write therefore
never disconnects a slow shell or launcher. The service keeps at most 8
connections (its readers are the shell, the launcher and the console reset)
and at most 16 MiB unread by all of them together: past that, the client
furthest behind is dropped first (the newest of equals), and a connection
past the eighth replaces a client that leaves bytes unread, in the service
or, on Linux, in the kernel's buffers (a client that never reads a small
snapshot holds nothing in the service), or is refused when every client has
read everything. Text that UTF-8 cannot carry (a
lone surrogate in a card's file) crosses the socket, and reaches the journal,
as `?`.

## The library

Off unless the unit names locations (`MUN_CARDD_LIBRARY`, as
`console=/var/lib/mun/library`, more separated by `:`); the contract is
[docs/library.md](../../docs/library.md). With it:

- `library.py` finds the package files (`NAME.mun`, and `NAME.mundisk`, the
  earlier name; the rule is `mun_card.package`) of each location
  and of a medium of packages in a reader, and has each read once in a
  worker: a read-only loop device, the same checks and validator as a card,
  the edition (`mun_card.edition`), the cover exported to
  `/run/mun/library/` (0440, group `mun-shell`) for the shell. A cover's
  file name carries a value of its own for each run of the service: the
  shell does not read again a path it has drawn, so covers exported after
  a restart never answer to the names of the ones removed.
- The library is told in parts, `{locations, packages, generation, part,
  parts}`: rows in the order of their keys, as many to a part as fit in
  256 KiB (`LIBRARY_PART_MAX_BYTES`), every row whole and in one part. The
  snapshot carries the first part as `library` (the whole library, on most
  consoles) and the others follow as `{"type":"library","library":…}`; a
  change is told again from the first part, all as `library` messages.
  `generation` is the same in the parts of one telling and in no other: a
  reader keeps what it shows until it has parts `0` to `parts - 1` of one
  generation, in order, and drops a telling with a part missing. A library
  object that names no parts is whole. So no library, of any size, makes a
  line over the socket's limit, and the launcher is never cut off from a
  game's card by the list of the others.
- Each package is `{key, location, file, state, id, title, version, kind,
  runnable, edition, trust, cover, shape, error}`. Identifiers are never
  shortened; they are bounded by the validator and by the file's name. An
  error's `detail`, here and in a card's record, is told within 1,024
  bytes (`ERROR_DETAIL_MAX_BYTES`, cut between characters and ending `…`);
  the journal has it whole. Consumers that do not know the library ignore
  all of this.
- A message that would not fit in a line even without its covers is not
  sent (`FrameUnsendable`, said in the journal): clients keep what they
  were told, and are not made to reconnect to be told the same.
- A card in the reader does not refuse a `select`. The card is set aside
  by the path of a safe release (below) and the selection is taken up when
  it has ended: the card is then `waiting`, unmounted, `active: false`, and
  is evaluated again, as the same insertion, when the package is released.
  A card with a save in flight answers `selected {ok: false, error:
  save_pending}`, one with a copy for the launcher in flight
  `stage_pending`, one already being released `release_pending`; an
  unmount that fails
  answers with its error and leaves the card as it was. Only another
  package held answers `another_card_active`. A `release` asked while a
  card is being set aside makes it end `released`, which is never
  evaluated again.
- One title holds the console at a time, in every record published: the
  package chosen, or a card, never both. A second card that waits has its
  turn only when nothing holds the console, also when the first card is
  pulled or released while a selection waits for it; `removed` is
  published before the selection that was waiting is taken up.
- Setting a card aside is undone when the package does not come to hold
  the console. If the selection is refused after the card was unmounted
  (the package left the library meanwhile, or its file cannot be
  attached), the card is evaluated again at once, as the same insertion,
  with its saves untouched. If it is refused because the console had not
  closed the files it reads by the deadline, nothing stays pending and the
  card is never unmounted. A package that is opened and then refused
  (`invalid`, for instance `edition_changed`) keeps the console until it
  is released, which is what gives the card back. A card the player
  released, or one taken out, is never evaluated again by any of this.
- Control request `select {key}` (answered `selected`): the package
  becomes the active card, serial `NPT-lib-` and 16 digits of its key's
  digest, with `library` = `{key, location, medium, saves: "console"}` in
  its record; `medium` is the serial of the medium in the reader that
  holds the package, or null. It is staged, saved and released like any
  card; released, it is removed (its file stays). Before it is `valid`,
  its edition is read again from the mount it will be played from, and its
  trust and the place of its saves are decided from that reading, never
  from the listing. `select` may name the `edition` the player chose (the
  listed one when absent): a file that is another edition by then is
  refused as `invalid` with `edition_changed` (`detail` the edition it is
  now, `title`, `version`), given no place for saves, and read again by
  the library; choosing it again with that edition opens it, and a package
  refused a moment ago gives way to the new choice. Its saves are written
  under `MUN_CARDD_SAVE_STORE` (`/var/lib/mun/saves`), never to the
  package, with the same files and the same steps as on a card.
- Control request `world {key}` (answered `world {ok}`): the package's MUN
  Shape is copied out for the shell to draw without the package becoming a
  card ([docs/library.md](../../docs/library.md#the-game-shown)). The
  library's worker, which has one file open at a time, mounts it for the
  copy (`PackageShape`, the copy of *MUN Shape* below with a mount of its
  own) and `shape` in its row says how it went. `world_unavailable`: not
  listed, without a MUN Shape, or on a medium being released. The copy is
  up to 32 MiB of this service's memory; `stage` deletes it before it copies
  a game's executable.
- With the library on, a medium whose first partition (or whole medium) is
  an exFAT volume, told by its boot sector, is mounted
  `ro,nosuid,nodev,noexec,uid=0,gid=0,fmask=0133,dmask=0022` and can only
  be a medium of packages; without a directory `MUN` it is `invalid` with
  `medium_without_games`. With the library off nothing changes: such a
  medium is refused as before (`image_partitioned`, or not ext4).
- A card in a reader with no manifest and a directory `MUN` is a medium of
  packages: state `library`, never active. Its packages leave with it, and
  one that was the active card is removed as a card pulled out.
- Every valid card's record gains `edition` and `trust` once its edition
  has been read, off the event loop, published as `{"type":"edition",
  "slot","insertion","edition","trust"}`.

## MUN Shape export

The package contract is [docs/shape.md](../../docs/shape.md); this is what
the service does with it.

- When a card becomes `valid` (after that state is published), a worker
  thread checks its `<content.root>/mun-shape/` with `mun_card.shape`,
  copying each file the checker reads once from the card, in 256 KiB
  chunks, into `/run/mun/shape/.<insertion>.<attempt>.part/` (0700), and
  validating those bytes. It keeps only the accepted files, writes the
  normalised `shape.json` (with `insertion` and `version`), seals files
  0440, folders 0550 and the export's own folder 0750 (its owner's write
  permission lets every system rename it) with the group `mun-shell`, and,
  as its last step,
  renames the folder to `/run/mun/shape/<insertion>.<attempt>/`. Card files
  are opened one component at a time with `O_NOFOLLOW` and non-blocking;
  the event loop never reads the card for this. `<attempt>` counts copies
  within the service's lifetime: a copy started again for the same
  insertion (after a failed release) has names of its own, so the earlier
  attempt's cleanup, which runs in the background, never touches it.
- Record: `shape = {state, insertion, version, notes, path?, files?, bytes?}`
  with `state` ∈ `preparing | ready | partial | unused | none`, `notes`
  the checker's (`code, level, block, where, detail`, at most 32, with
  `notes_omitted`), `path`, `files` and `bytes` when an export exists.
  A failure of the export itself is `unused` with `shape_export_failed`.
- Cancellation (release, removal, replacement, service stop) is checked
  before every entry and between chunks, together with the card's
  generation. A result for an insertion that is no longer current, or that
  was cancelled, is deleted, never published. One copy runs at a time; a card
  that becomes valid meanwhile waits in `preparing`.
- `release` of a medium of packages with one of its games chosen releases
  that game first, by the path below: its mount is of a file on the medium.
  If the game cannot be released, neither is the medium, and the caller hears
  why. The launcher refuses the request while that game is being played.
- `release` cancels the copy and the reading of the card's edition, then
  proceeds by one path, taken again when a save in flight ends, when a
  copy for the launcher ends and when the console's own reading ends, in
  any order: the card is unmounted only when none of them is in flight.
  Waiting for a save or for the launcher's copy has no deadline (each ends
  and answers); waiting for the console's reading has one, `MUN_CARDD_SHAPE_RELEASE_WAIT` seconds (3), armed once per
  release, without blocking the loop. Past it the caller is answered
  `released {ok: false, error: card_busy}`, with `cause: "reading"` and
  `pending: true` in the error, and the release stays pending
  (no saves, stages or copies). `card_busy`, "La tarjeta sigue en uso; no
  la retires", is said only of a medium in a reader; the same refusal for
  a package of the library is `game_busy`, with no warning about removal:
  a package is a file of the console and cannot be taken out; when both have ended the card is unmounted
  strictly and published as `released`, or, if the unmount fails, is usable
  again as after any failed release and its copy starts again. Each request
  is answered once: a second one made while the first waits joins it, keeps
  the first's deadline and hears the same outcome. A card pulled while its
  release waits answers them all `card_removed`, and what ends later leaves
  it alone. A request answered `card_busy` at the deadline is not answered
  again: the card's own event says what became of it, `released`, or
  still in use with `release_failed` for that attempt. A whole card that is
  released is unmounted, so a verdict queued for it when it was released is
  discarded: it stays `released` until it is taken out (a package is removed
  on release). A released medium of packages leaves the library, its
  location and its rows, before the release is answered. At most 8
  requests wait for one card's release (`RELEASE_WAITERS_MAX`); one more
  is answered `release_pending` at once. A request whose connection closes is
  forgotten, and an answer that cannot be delivered costs no other
  request its own; the release goes on either way.
- A `release` may name the `insertion` it is for, and the shell's always
  does. It then releases that insertion only: if the card was pulled and one
  of the same serial put in before the request was handled, the answer is
  `released {ok: false, error: card_mismatch}` and the card in the reader
  keeps its mount, its state and any release of its own that waits. A
  request without `insertion` is for the card of that serial in the reader
  when it is handled. Every `released` about a card carries its `insertion`.
- The export is deleted on release, removal and replacement; everything under
  `/run/mun/shape/` is deleted at start and at stop.
- Hooks: `MUN_CARDD_SHAPE_ROOT` (default `/run/mun/shape`), and
  `MUN_CARDD_SHAPE_DELAY` (seconds, unset in the unit), a pause before each
  chunk that ends at once on cancellation, for removal and release
  experiments.

## Content grant for mount-access cards

When a staged card declares `content.access = "mount"`, the `staged` reply
also carries `content: {"device": "/dev/vdX", "root": "<content.root>"}`.
The service does not mount anything extra: the launcher has systemd mount
that device read-only inside the game unit ([content during play](../../docs/runtime.md#content-during-play)). The service's own
mount stays private; both are the same superblock, so a save's read-write
window on this side never makes the game's view writable.

## Saves

Cards mount `ro,nosuid,nodev,noexec,errors=remount-ro` with the journal
loaded: a read-only mount writes nothing (the image hash is unchanged after
mount and unmount), and a card that needs recovery is still rejected before
mounting, so nothing is ever replayed on its own. The `noload` option of
earlier versions is gone because a filesystem mounted that way cannot be
remounted read-write with journaling, and a save must be journaled.

The error policy is the console's, never the card's: without `errors=` ext4
takes it from the card's superblock, where `panic` stops the kernel at the
first damaged inode it reads, on a read-only mount too. Every mount and
remount names `errors=remount-ro` together with `nosuid,nodev,noexec`, so
what holds never depends on which options a remount keeps. In a save's
read-write window it stops every write at the first inconsistency: the save
fails and says so. A card that asks for `panic` is not refused; `mun-card
inspect` reports it.

The root-only control socket accepts, besides `stage`:

- `save {slot, insertion, serial, version, game, session, schema, payload, edition?}`:
  after checking that the active card is exactly that insertion, serial,
  version and game, and edition when the request names one and the card's
  is known (another is `card_mismatch`), and that `payload` is an object of at most 64 KiB,
  measured as compact JSON in UTF-8, with a positive integer `schema`
  (text UTF-8 cannot carry, a lone surrogate, is `save_invalid`; an
  envelope that would take more than 112 KiB on the card is
  `save_too_large` before anything is written), the service remounts the
  card `rw` and writes
  through a directory descriptor for `<saves>/<game>` obtained one component
  at a time with `O_NOFOLLOW` (a link anywhere is `save_path_unsafe`; a
  directory missing on the way, the saves location included, is made by name
  in its parent's descriptor): it
  removes any object left under `save.json.tmp` by name, creates the
  temporary exclusively, `fsync`s it, gives the current `save.json` a second
  name `save.json.prev` with a hard link (a current file that is not an
  envelope is moved aside as `save.json.damaged-<time>` instead), renames the
  temporary onto `save.json` in one operation, `fsync`s the directory and
  remounts `ro`, which flushes the journal and marks the filesystem clean.
  Only then it replies `saved {ok: true, bytes, sha256}`. Errors:
  `card_unavailable`, `card_mismatch`, `save_invalid`, `save_too_large`,
  `save_path_unsafe`, `save_busy` (one write at a time), `no_space`,
  `sync_failed`, `write_failed`, `card_removed`. A later save of the
  session whose save is being written is not `save_busy`: it waits, one at
  most, with the payload read when it was accepted; when the write ends
  it is examined again from the start (the card, its insertion, a release
  asked for meanwhile, the session's directory) and written or refused,
  with a line in the journal when refused ([saves](../../docs/saves.md)). On any error the temporary
  file is removed and the slot still holds a loadable save (the old one until
  the final rename); the card is remounted read-only whatever happened.
  The kernel refuses that remount (`EBUSY`) while a file removed from the
  card is still open, and a save removes the previous copy it replaces; a
  game with mount access can hold that file open through its own mount of
  the same device. The save is then answered `sync_failed` ("La partida se
  escribió, pero la tarjeta no pudo cerrarse; no la retires todavía"), and
  the remount is owed: the service tries it again every 5 s and before a
  release, never under a save in flight, and logs "is read-only again" when
  it succeeds.
- `stage` is refused with `save_pending` while a save is still being written
  to the card: the save of a session whose game died while writing has not
  landed, and a session prepared then would be given the save before it.
- `stage` also copies the current `save.json` (up to the bound, 112 KiB for a
  single-object save, one byte over
  so an oversized file reads as damaged) into `<dest>/work/save.json` owned by
  the game user and readable by it alone (0600), created exclusively through
  a descriptor of that `work/` directory opened without following a link
  (a name already there is removed, never opened), and reports
  `save: {present, copied, bytes, recovered}`. The
  copy is read through the same link-safe walk; only a regular file counts,
  and the type is checked by name before a non-blocking open, so a FIFO or a
  device under a save name is answered as absent instead of hanging the
  service.
  If `save.json` is missing while `save.json.prev` is a valid envelope, the
  previous save is handed out with `recovered_from` set and `recovered: true`.
- `release {serial}`: safe removal. No new writes are accepted, a write in
  flight completes, the card is unmounted strictly (a plain `umount` that
  must succeed) and published as `released` ("Puedes retirar la tarjeta"),
  then the reply says so. If the unmount fails the reply is
  `released {ok: false, error: unmount_failed}`, the card stays mounted and
  usable, and the host must not unplug; the request may be retried. Only a
  device that already vanished is cleaned up with a lazy detach. A card that
  a save left writable is closed first; while that remount is still refused
  the reply is `released {ok: false, error: card_busy}`, as it is when the
  MUN Shape copy has not closed its files in time, and the card is not
  unmounted.

  A `card_busy` or `game_busy` refusal of a release says why in two fields
  of `error`, beside `code`, `message` and `detail`, so that an interface
  can tell the player what to do without reading the sentence:

  | `cause` | `pending` | What happened | What follows |
  | --- | --- | --- | --- |
  | `reading` | `true` | The console has not closed the files it reads on the card (the MUN Shape copy, the reading of its edition) within the deadline | The release goes on and ends by itself: the card is published as `released`, or, if it can then not be closed or unmounted, published in use again with `release_failed` (`card_busy` with `close_failed`, or `unmount_failed`); this request is not answered again |
  | `close_failed` | `false` | The card could not be returned to read-only to be let go of | The release is called off; the card stays usable and must not be pulled; it may be asked again |

  Any other refusal (`unmount_failed`, `card_removed`, `card_mismatch`,
  `release_pending`, …) carries neither field; nor does a choice of a
  game of the library refused because the card in the reader could not
  be set aside. A client treats a missing or unknown `cause` as a medium
  still in use for a reason it is not told. A reply about a card in the
  reader names its insertion (`insertion`), so a client can tell an answer
  about a card taken out since from one about the card there now, and the
  release's `attempt`: a number of that insertion that grows with each
  release that starts waiting again. A `release_failed` whose `attempt` is
  that of a pending answer, or later, is how that release ended; an
  earlier one is not. Nothing else ends the wait: neither time, nor the
  connection, nor the card being taken out (`removed`), which says only
  that.

A line that is not JSON, is not a JSON object, is nested deeper than 64
levels or names no known request is answered `error {code: bad_request}`.
So is a line longer than 112 KiB with its newline
(`CONTROL_LINE_MAX_BYTES`: the bound of a single-object envelope, which
admits every save within its limit), whether it has ended or not and
however it was cut into reads; that also closes the connection, after the
requests that came before it on the same connection have been handled. A request whose handling fails unexpectedly is
answered in its own reply type with `internal_error` (a `stage` or a `save`
that fails so once its work has begun, with `stage_failed` or
`write_failed`), and the service goes on.

- Directory saves: `save {…, payload_kind: "files", payload_file,
  payload_size, payload_sha256, base}` for a card that declares `saves.directory`.
  The payload is not on the line: `payload_file` must lie under
  `/run/mun/launch/`, without `/.`, be a regular root-owned file opened
  with `O_NOFOLLOW|O_NONBLOCK`, of exactly `payload_size` bytes and that
  SHA-256; its files must be single safe names whose data match their own
  size and hash, at most 64 files and `saves.max_bytes` in total. The bounds
  come from the card: payload `4/3 × max_bytes + 64 KiB`, envelope file
  8 KiB more (without `saves.directory`, 64 KiB and 112 KiB). The envelope
  carries `payload_kind: "files"`. For such a card a single-object save is
  `save_invalid`, an envelope whose files do not match is damaged (never
  kept as `save.json.prev`, moved aside on the next write), and `stage`
  hands out `save.json.prev` as recovered when `save.json` is not intact, or
  `{present: true, copied: false, error: save_damaged}` when neither is.
  `base` names the units the save was prepared over, `{name: sha256}` as
  `save_state` gives them (`{}` for none); a save without it, or with
  another shape, is `save_invalid`. At the save's turn, before the card is
  made writable, the units the next launch would be given are compared
  with it: any other is `save_changed` and nothing is written (also when
  the card cannot be read for that comparison).
- `save_state {slot, insertion, serial, version, game, session, edition?}`: what the
  session's save holds on the card, for a card that declares
  `saves.directory`, examined as a save of it is (`card_unavailable`,
  `card_mismatch`, `save_invalid`). Answered `save_state {ok: true, units:
  {name: sha256}}`: the units the next launch would be given, read as
  `stage` reads them (the previous copy where it would stand in; `{}` when
  there is none, or when the save is damaged with no copy to fall back
  to); a save of the other naming generation is its error, and a card that
  cannot be read is `read_failed`. The card is read on a worker, counted
  as a staging is, so a release waits for it. While a write of the card is
  under way or waiting the question waits too, and is examined again and
  answered once neither is; a later question takes its place, and the
  earlier is answered `save_busy`.

`MUN_CARDD_SAVE_DELAY` (seconds, unset in the unit) is a test hook that
widens the write window for removal experiments.

## Privileges

Root for `mount`, with `CapabilityBoundingSet` limited (`CAP_SYS_ADMIN CAP_CHOWN
CAP_DAC_OVERRIDE CAP_DAC_READ_SEARCH CAP_FOWNER`; the override is what lets it
write under a `saves/` directory owned by whoever built the card), `ProtectSystem=strict`,
writes only under `/run/mun`, device access only to virtio block devices,
`NoNewPrivileges`, no network address families. Test hook
`MUN_CARDD_VALIDATION_DELAY` (seconds) is off unless set in the unit.

## Install

A MUN OS image build (`os/`) runs `deploy/stage.sh SRC CARD_PACKAGE DESTDIR`
into the image and takes the service's runtime packages from
`deploy/packages` (mirrored in `os/mkosi/mkosi.conf`) and its group from
`deploy/sysusers.conf`.

## Operate

```sh
./mun vm cardd-log        # journal
./mun vm run -- systemctl status mun-cardd
./mun vm run -- python3 /opt/mun/launchd/launchd.py cards   # the card records, as the host tools read them
```

Recovery: `systemctl restart mun-cardd`; the shell reconnects on its
own. Mount points survive a service restart only through re-detection, which
the rescan performs at start. The unit restarts the service itself however
it ends (`Restart=always`, 2 s apart) and has no start limit: a service that
ended quickly a few times would otherwise stay failed until the next boot,
and with it the console's only reader.

The unit bounds the service's memory and tasks (`MemoryHigh=384M`,
`MemoryMax=512M`, `TasksMax=64`), from the service measured in a QEMU image
guest: about 34 MiB idle, 39 MiB with a card dressed in MUN Shape motion or
eight clients that never read, 156 MiB for the largest valid save the format
allows (an 8 MiB directory save written over an earlier one) and 170 MiB with
those eight clients at once, four tasks at most. The copy of the running game's
executable is the service's memory as well, at most 192 MiB, until the session
ends. With the largest executable and the largest save together, every core
busy, it reached 362 MiB (334 MiB not reclaimable) and the kernel never slowed
it. That holds because the copy gives back the page cache of what it reads: the
same run without it met `MemoryHigh` some two hundred times at each opening.
`MemoryHigh` leaves 192 MiB beside the largest copy, so a valid save is never
slowed; past `MemoryMax` the kernel ends the service, which comes back within seconds and reads its cards again. A
save cut short that way is lost whole: the card keeps its last complete save
and the one before it (`save.json`, `save.json.prev`), as measured with the
service killed in the middle of the largest save.

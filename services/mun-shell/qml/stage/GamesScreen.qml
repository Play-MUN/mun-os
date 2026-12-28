pragma ComponentBehavior: Bound
import QtQuick
import MUN.Shell

// Games on the stage: every game the console has at hand as a grid of
// covers, a filter by where it is kept and a search by title. A enters the
// world of the game in focus (`worldOpen`): there Play starts it, the
// player is back there when its session is over, and B returns to the
// grid, on the same cover. After the last game the grid always has one
// more tile, More games, which goes to Universe (`host.openUniverse()`):
// with no game at all it is the grid's only tile.
//
// The games are the library's valid packages (CardClient.library), one for
// each edition with the console's copy first, and before them the medium in
// the reader when it is itself a game. Entering the world of one of the
// library selects it at the launcher, which makes it the card the console
// holds; leaving gives it back. The medium in the reader is held already:
// its world is entered and left here, and it can be ejected safely there, as
// can the medium that holds the package of a game.
//
// `host` is the stage: openModal(content), closeModal(), the `keyboard`,
// sound(name). `shown`: Games is the destination on screen; `active`: it
// holds the controller. The controller is on the `top` row (the search, the
// filters) or in the `grid`.
Item {
    id: root
    required property var host
    property bool shown: false
    property bool active: false

    property string area: "grid"
    property int topIndex: 1          // 0 the search, 1.. the filters
    property int index: 0             // the tile in focus: a game of `games`, or More games after them
    property int filterIndex: 0
    property string query: ""

    readonly property int columns: 3
    readonly property int visibleRows: 2
    readonly property var filters: [
        { key: "all", label: I18n.t("All", "Todos") },
        { key: "console", label: I18n.t("Console", "Consola") },
        { key: "removable", label: "microSD" }
    ]

    // A copy's place, as a filter's key. The library names the console, and
    // each medium by its slot, which does not say what kind of medium it
    // is: every medium is removable, and no more is told apart.
    function placeOf(location) {
        return location === "console" ? "console" : "removable"
    }
    // The order of one edition's copies; the first is the one shown and
    // played. The console's before removable storage's; in one place, a
    // package named NAME.mun before one named otherwise (NAME.mundisk, the
    // earlier name, is still read); then the library's own order, by
    // location and file. The order the copies arrive in never decides.
    function copyOrder(a, b) {
        const place = c => root.placeOf(c.location) === "console" ? 0 : 1
        const named = c => String(c.file).endsWith(".mun") ? 0 : 1
        return place(a) - place(b) || named(a) - named(b) || (a.key < b.key ? -1 : a.key > b.key ? 1 : 0)
    }
    function placeLabel(place) {
        return place === "console" ? I18n.t("Console", "Consola") : "microSD"
    }

    readonly property string cardMode: !CardClient.readerAvailable ? "offline"
        : ["absent", "reading", "valid", "invalid", "released"].indexOf(CardClient.state) >= 0 ? CardClient.state : "reading"
    readonly property bool fromLibrary: cardMode !== "absent" && cardMode !== "offline" && !!CardClient.card.library
    readonly property bool launcherIdle: LaunchClient.available && LaunchClient.state === "idle"

    readonly property var all: {
        const rows = [], byEdition = {}
        // A medium that is itself a game, in the reader.
        if (cardMode === "valid" && !fromLibrary && CardClient.info.kind === "game")
            rows.push({ card: true, key: "card:" + CardClient.card.serial, id: CardClient.info.id || "", title: CardClient.info.title || I18n.t("Game", "Juego"),
                        version: CardClient.info.version || "", edition: CardClient.card.edition || "",
                        shape: CardClient.card.shape || null, places: ["removable"], cover: CardClient.coverUrl !== ""
                            ? "image://stage/cover/card/" + encodeURIComponent(CardClient.arrival + CardClient.card.serial) : "" })
        const games = []
        const packages = CardClient.library
        for (let i = 0; i < packages.length; ++i) {
            const p = packages[i]
            if (p.state !== "valid" || p.kind !== "game")
                continue
            let row = byEdition[p.edition]
            if (!row) {
                row = byEdition[p.edition] = { card: false, id: p.id || "", title: p.title, version: p.version, copies: [] }
                games.push(row)
            }
            row.copies.push(p)
        }
        games.sort((a, b) => a.title.localeCompare(b.title) || a.version.localeCompare(b.version))
        for (const row of games) {
            row.copies.sort(root.copyOrder)
            const first = row.copies[0]
            row.key = first.key
            row.edition = first.edition
            row.cover = first.cover ? "image://stage/cover/file/" + encodeURIComponent(first.cover) : ""
            row.shape = first.shape || null
            row.places = row.copies.map(c => root.placeOf(c.location)).filter((v, i, list) => list.indexOf(v) === i)
            rows.push(row)
        }
        return rows
    }
    readonly property var games: {
        const place = filters[filterIndex].key
        const words = query.trim().toLowerCase()
        const shown = all.filter(g => (place === "all" || g.places.indexOf(place) >= 0)
                                      && (words === "" || g.title.toLowerCase().indexOf(words) >= 0))
        if (place === "all")
            return shown
        // Under a place, a game kept in several is that place's copy: the
        // one shown and the one played.
        return shown.map(g => {
            if (g.card)
                return g
            const copy = g.copies.find(c => root.placeOf(c.location) === place)
            return Object.assign({}, g, { key: copy.key, edition: copy.edition,
                                          cover: copy.cover ? "image://stage/cover/file/" + encodeURIComponent(copy.cover) : "" })
        })
    }
    readonly property var focused: games[index] || null
    // The grid's tiles: the games, then More games.
    readonly property int tiles: games.length + 1
    readonly property bool onMore: index === games.length
    readonly property int firstRow: {
        const row = Math.floor(index / columns)
        const last = Math.max(0, Math.ceil(tiles / columns) - visibleRows)
        return Math.max(0, Math.min(last, row - (visibleRows - 1)))
    }
    // With no game at all, More games says it alone; a filter or a search
    // that leaves none says so beside it.
    readonly property string emptyText: all.length === 0 ? ""
        : query.trim() !== "" ? I18n.t("No game with that name here.", "Ningún juego con ese nombre aquí.")
        : I18n.t("No games here.", "No hay juegos aquí.")
    readonly property string note: games.length === 0 ? emptyText : ""

    // The game in focus, by its key: when the games themselves change under
    // the player (a medium comes in or goes, a copy ends) the focus stays
    // on the game, not on whatever took its position. A filter or a search
    // is the player's own change and moves the focus as it says.
    property string focusKey: ""
    property string listed: ""
    onIndexChanged: focusKey = games[index] ? games[index].key : ""
    onGamesChanged: {
        const now = all.map(g => g.key).join("\n")
        const at = now === listed || focusKey === "" ? -1 : games.findIndex(g => g.key === focusKey)
        listed = now
        if (at >= 0)
            index = at
        else if (index >= tiles)
            index = tiles - 1
        focusKey = games[index] ? games[index].key : ""
    }

    function sound(name) { host.sound(name) }

    // --- The controller ---------------------------------------------------

    function arrive() {
        area = "grid"
    }
    // Up and down. False: the step leaves Games downwards, to the arc.
    function move(step) {
        if (worldOpen) {
            const next = Math.max(0, Math.min(worldActions.length - 1, worldIndex + step))
            if (next !== worldIndex) {
                worldIndex = next
                sound("move")
            }
            return true
        }
        if (area === "top") {
            if (step > 0) {
                area = "grid"
                sound("move")
            }
            return true
        }
        const next = index + step * columns
        if (step < 0 && next < 0) {
            area = "top"
            sound("move")
        } else if (step > 0 && Math.floor(index / columns) === Math.floor((tiles - 1) / columns)) {
            return false
        } else {
            index = Math.min(tiles - 1, next)
            sound("move")
        }
        return true
    }
    function side(step) {
        if (worldOpen) {
            move(step)
            return
        }
        if (area === "top") {
            const next = Math.max(0, Math.min(filters.length, topIndex + step))
            if (next === topIndex)
                return
            topIndex = next
            // A filter applies as the focus reaches it.
            if (next > 0)
                filterIndex = next - 1
            sound("move")
            return
        }
        const column = index % columns
        const next = index + step
        if (column + step < 0 || column + step >= columns || next >= tiles)
            return
        index = next
        sound("move")
    }
    function enter() {
        if (worldOpen) {
            const action = worldActions[worldIndex]
            if (action.key === "play")
                launch("")
            else if (action.key === "eject")
                eject()
            else
                launch(action.entry)
            return
        }
        if (area === "top") {
            if (topIndex === 0) {
                sound("enter")
                host.keyboard.open({
                    title: I18n.t("Search games", "Buscar juegos"),
                    text: I18n.t("Part of the title is enough. Leave it empty to see every game.",
                                 "Basta con parte del título. Déjalo vacío para ver todos los juegos."),
                    maxLength: 40,
                    submitLabel: I18n.t("Search", "Buscar"),
                    submit: value => { root.query = value.trim(); root.index = 0 },
                    cancel: () => {}
                })
            } else {
                area = "grid"
                sound("enter")
            }
            return
        }
        if (onMore)
            host.openUniverse()
        else if (focused)
            choose(focused)
    }
    // False: back leaves Games, to the arc.
    function back() {
        if (worldOpen) {
            leaveWorld()
            return true
        }
        if (area === "top" && query !== "") {
            query = ""
            sound("back")
            return true
        }
        return false
    }

    // --- A game's world ------------------------------------------------------

    // The medium in the reader, entered: it is held without being chosen,
    // so this is all that says its world is the one on screen.
    property bool cardWorld: false
    readonly property bool cardIsGame: cardMode === "valid" && !fromLibrary && CardClient.info.kind === "game"
    onCardIsGameChanged: if (!cardIsGame) cardWorld = false
    readonly property bool worldOpen: (cardWorld && cardIsGame) || (fromLibrary && cardMode === "valid" && pendingKey === "" && !unwanted)
    property int worldIndex: 0
    // The game whose world it is, for the panel.
    readonly property var worldGame: {
        if (!worldOpen)
            return null
        if (!fromLibrary)
            return { title: CardClient.info.title || I18n.t("Game", "Juego"), origin: placeLabel("removable"),
                     cover: CardClient.coverUrl !== ""
                         ? "image://stage/cover/card/" + encodeURIComponent(CardClient.arrival + CardClient.card.serial) : "" }
        const key = CardClient.card.library.key
        const packages = CardClient.library
        let held = null
        for (let i = 0; i < packages.length && !held; ++i)
            if (packages[i].key === key)
                held = packages[i]
        return { title: CardClient.info.title || (held ? held.title : ""), origin: held ? placeLabel(placeOf(held.location)) : "",
                 cover: held && held.cover ? "image://stage/cover/file/" + encodeURIComponent(held.cover) : "" }
    }
    readonly property bool playable: !!CardClient.info.entry && launcherIdle
    // The game's own row (docs/game-cards.md): Play, the options its card
    // declares, in its order, and Eject safely for what is in the reader: the
    // medium that is the game, or the one that holds its package.
    readonly property var ejectable: fromLibrary ? CardClient.carrier : CardClient.card
    readonly property var worldActions: {
        const waiting = playable ? "" : LaunchClient.available ? I18n.t("Busy", "Ocupada")
                                                               : I18n.t("Unavailable", "No disponible")
        const actions = [{ key: "play", label: I18n.t("Play", "Jugar"), value: waiting, icon: "play" }]
        // A list from the card service arrives as a sequence, not a JavaScript array.
        const menu = worldOpen && CardClient.info.menu ? CardClient.info.menu : []
        for (let i = 0; i < menu.length; ++i)
            actions.push({ key: "menu:" + menu[i].id, entry: menu[i].id, label: menu[i].label, value: waiting,
                           icon: menu[i].icon || "" })
        if (worldOpen && ejectable.insertion)
            actions.push({ key: "eject", label: I18n.t("Eject safely", "Retirar con seguridad"),
                           value: LaunchClient.releasePending ? I18n.t("Ejecting…", "Retirando…") : "", icon: "eject" })
        return actions
    }
    onWorldOpenChanged: {
        worldIndex = 0
        if (worldOpen) {
            sound("enter")
            host.enterWorld()
            // Asked from Home: played as soon as its world is entered, if
            // it is that game's world.
            const wanted = playKey
            playKey = ""
            if (wanted !== "" && wanted === worldKey())
                Qt.callLater(launch)
        } else {
            playKey = ""
        }
    }
    // The game Home asked to play, by its key, until its world opens or the
    // way there ends: refused, cancelled, or another game chosen instead.
    property string playKey: ""
    // Read when asked, not kept: it is compared as the world opens, before
    // anything kept from it would have followed.
    function worldKey() {
        return !worldOpen ? "" : fromLibrary ? CardClient.card.library.key : "card:" + CardClient.card.serial
    }
    function playFromHome(game) {
        choose(game)
        // Kept only if the choice is on its way.
        playKey = game.card ? (cardWorld ? game.key : "") : (pendingKey === game.key ? game.key : "")
        if (game.card && worldOpen && playKey === worldKey()) {
            playKey = ""
            launch()
        }
    }

    // The last game that got to start is kept for Home (ShellSettings):
    // noted once for each session, once the console knows what it holds.
    // Once also across shells: the launcher still says the same session to
    // a shell started later, when the game may have been given back, and
    // noting it again would forget where the game is.
    // Only some ends say that the game ran: its own (exited, crashed,
    // failed, and gpu_lost, one of those with its cause known), and the
    // player's with the system button (closed_by_player).
    // A session that ended for another reason may never have started, the
    // player's cancelled launch included, and a launch that ended with this
    // shell still here did not (LaunchClient.launchFailed). Where its saves
    // are kept (for a whole card, which one) and its edition are what the
    // launcher says of the session, never what the console holds when the
    // result is read: by then the medium may be another copy of the game,
    // or another edition of it. A result that does not say where keeps no
    // edition, and Home will ask for the game without ever taking another
    // for it.
    property string notedSession: ""
    function noteSession() {
        const result = LaunchClient.lastResult
        const session = String(result.session || "")
        if (session === "" || session === notedSession)
            return
        notedSession = session
        if (ShellSettings.sessionNoted(session))
            return
        if (["exited", "crashed", "failed", "gpu_lost", "closed_by_player"].indexOf(result.reason) < 0 || !result.title)
            return
        const where = result.where === "console" || result.where === "card" ? result.where : ""
        ShellSettings.rememberGame({ title: result.title, version: result.version || "",
                                     edition: where !== "" ? String(result.edition || "") : "", where: where,
                                     serial: where === "card" ? String(result.serial || "") : "",
                                     storage: String(result.storage || "") }, session)
    }
    // Play, or an option of the game's menu (`entry`, "" for Play), in the
    // world. It has no sound of its own: what is heard next is the game.
    function launch(entry) {
        if (!playable || LaunchClient.requestPending || LaunchClient.releasePending) {
            unavailable()
            return
        }
        LaunchClient.launch(CardClient.card.slot, CardClient.card.serial, CardClient.info.version, entry || "")
    }
    // Eject safely: the medium in the reader is let go, and its world with it.
    // `ejectCarried`: it is the medium that holds the game's package, whose
    // insertion (`ejectInsertion`) is not the one on screen; the card service
    // gives the game back first.
    property bool ejecting: false
    property bool ejectCarried: false
    property string ejectInsertion: ""
    function eject() {
        if (!launcherIdle || LaunchClient.releasePending) {
            unavailable()
            return
        }
        ejecting = true
        ejectCarried = fromLibrary
        ejectInsertion = ejectable.insertion
        LaunchClient.release(ejectable.serial, ejectable.insertion)
    }
    // Something the launcher refused, in the player's words (`text`, worded
    // from its code); nothing else changes, so it can be tried again.
    function explain(title, text, more) {
        sound("warning")
        const facts = more ? [more] : []
        host.openModal({ title: title, text: text, facts: facts,
                         actions: [{ label: I18n.t("Close", "Cerrar"), run: host.closeModal }], dismiss: host.closeModal })
    }
    // Eject safely (`ejected`), or a game given back, refused: the medium
    // is still in use, and the player is told so before taking it out. A
    // medium still in use (`card_busy`) is told why, and what to do, by
    // its cause; for anything else an ejected medium is also said to be in
    // use. `error` is the card service's or the launcher's.
    function releaseRefused(ejected, error, ofPackage) {
        explain(ejected ? I18n.t("The medium was not ejected", "El medio no se ha retirado")
                        : I18n.t("The game is still open", "El juego sigue abierto"),
                I18n.releaseError(error, ofPackage),
                ejected && error.code !== "card_busy" ? I18n.t("It is still in use. Do not take it out yet.", "Sigue en uso. No lo saques todavía.") : "")
    }
    // A safe release the card service said goes on by itself (`pending`):
    // the insertion and attempt it is for, whether a medium was ejected or
    // a game given back, whether what holds the game is a game package,
    // and the key of the dialog that asks to wait; null when none goes on.
    property var releaseWait: null
    // What became of that release, once the card's record says it: the
    // same insertion `released`, or its `release_failed` for that attempt
    // or a later one; a card taken out or replaced says nothing of it, and
    // its dialog closes. Only the dialog that asks to wait is replaced,
    // while it is open (`unseen`: about to be), and a failure also where
    // no dialog is open: the player was told to wait for an end that will
    // not come. True once settled.
    function settleRelease(unseen) {
        const wait = releaseWait
        if (!wait)
            return false
        const card = CardClient.inserted(wait.insertion)
        const shown = unseen || (!!host.modal && host.modal.releaseWait === wait.key)
        if (!card.insertion) {
            releaseWait = null
            if (shown && !unseen)
                host.closeModal()
            return true
        }
        if (card.state === "released") {
            releaseWait = null
            if (shown)
                sayRemovable()
            return true
        }
        const failed = card.release_failed
        if (failed && failed.attempt >= wait.attempt) {
            releaseWait = null
            releasedSerial = ""
            if (shown || !host.modal)
                releaseRefused(wait.ejected, failed.error, wait.ofPackage)
            return true
        }
        return false
    }
    // The medium is unmounted: said once, whatever screen it leaves behind.
    function sayRemovable() {
        sound("eject")
        host.openModal({ title: I18n.t("You can remove the card", "Puedes retirar la tarjeta"),
                         text: I18n.t("The console is done with it.", "La consola ha terminado con ella."), facts: [],
                         actions: [{ label: I18n.t("Close", "Cerrar"), run: host.closeModal }], dismiss: host.closeModal })
    }
    // B: back to the grid, on the cover the world was entered from. A game
    // of the library stops being the card the console holds.
    function leaveWorld() {
        if (!launcherIdle || LaunchClient.releasePending)
            return
        sound("back")
        area = "grid"
        if (!fromLibrary) {
            focusOn(g => g.card === true)
            cardWorld = false
            return
        }
        const key = CardClient.card.library.key
        focusOn(g => !g.card && g.copies.some(c => c.key === key))
        releasedSerial = CardClient.card.serial || ""
        LaunchClient.release(releasedSerial, CardClient.card.insertion)
    }
    // The focus on a game of the grid, with the filter and the search that
    // hide it lifted.
    function focusOn(which) {
        let at = games.findIndex(which)
        if (at < 0) {
            filterIndex = 0
            query = ""
            at = games.findIndex(which)
        }
        if (at >= 0)
            index = at
    }

    // The game of the library asked for, until its world opens or it is
    // refused.
    property string pendingKey: ""
    property string pendingTitle: ""
    // The selection this screen has already given back to the library.
    property string releasedSerial: ""

    function unavailable() {
        refuse(I18n.t("The console cannot start a game right now", "La consola no puede iniciar un juego ahora mismo"),
               I18n.t("If this does not pass by itself, turn the console off and on again.",
                      "Si no se resuelve sola, apágala y vuelve a encenderla."))
    }
    // A on a cover: into the game's world.
    function choose(game) {
        playKey = ""
        if (game.card) {
            cardWorld = true
            return
        }
        if (!launcherIdle || LaunchClient.selectPending || LaunchClient.releasePending || pendingKey !== "") {
            unavailable()
            return
        }
        pendingKey = game.key
        pendingTitle = game.title
        // The game still held from before is the one asked for again.
        if (fromLibrary && cardMode === "valid" && CardClient.card.library.key === game.key)
            follow()
        else
            LaunchClient.select(game.key, game.edition || "")
    }
    // What the selection has come to: ready, and its world opens; refused,
    // and explained; still opening, and waited for.
    property string explainedInsertion: ""
    function follow() {
        if (pendingKey === "" || !fromLibrary || CardClient.card.library.key !== pendingKey)
            return
        if (cardMode === "valid") {
            if (CardClient.info.kind === "game" && !!CardClient.info.entry) {
                pendingKey = ""
            } else {
                refuse(I18n.t("This game cannot be opened", "Este juego no se puede abrir"), "")
            }
        } else if (cardMode === "invalid") {
            // A refusal is explained once. The record of a selection
            // already refused stays until the next one answers: asked
            // again, it is not that answer.
            const refused = String(CardClient.card.insertion || "")
            if (refused !== "" && refused === explainedInsertion)
                return
            explainedInsertion = refused
            const key = pendingKey
            pendingKey = ""
            // Whatever is chosen next, the game is not played unasked: the
            // one that opens is not the one Play was pressed for.
            playKey = ""
            if (CardClient.error.code === "edition_changed") {
                const edition = CardClient.error.detail
                host.openModal({
                    title: I18n.t("This game has changed", "Este juego ha cambiado"),
                    text: I18n.t("The copy on this console is not the one you had. Nothing was opened.",
                                 "La copia que hay en esta consola no es la que tenías. No se ha abierto nada."),
                    actions: [{ label: I18n.t("Open it as it is now", "Abrirlo como es ahora"),
                                run: () => { root.host.closeModal(); root.pendingKey = key; LaunchClient.select(key, edition) } },
                              { label: I18n.t("Cancel", "Cancelar"), run: () => { root.host.closeModal(); root.giveBack() } }],
                    dismiss: () => { root.host.closeModal(); root.giveBack() }
                })
            } else {
                refuse(I18n.t("This game cannot be opened", "Este juego no se puede abrir"), I18n.packageError(CardClient.error))
            }
        }
    }
    function refuse(title, text) {
        sound("error")
        playKey = ""
        pendingKey = ""
        unwanted = true
        host.openModal({ title: title, text: text,
                         actions: [{ label: I18n.t("Close", "Cerrar"), run: () => { root.host.closeModal(); root.giveBack() } }],
                         dismiss: () => { root.host.closeModal(); root.giveBack() } })
    }
    // A game of the library that is held and whose world is not entered
    // (refused, or not valid any more, also from before a restart) goes
    // back, once: its world is the only place a held game is shown.
    property bool unwanted: false
    function giveBack() {
        if (!fromLibrary || worldOpen || pendingKey !== "" || !launcherIdle || LaunchClient.requestPending
                || LaunchClient.releasePending || LaunchClient.selectPending || host.modal)
            return
        if (!unwanted && cardMode !== "invalid")
            return
        const serial = CardClient.card.serial || ""
        if (serial === "" || serial === releasedSerial)
            return
        releasedSerial = serial
        LaunchClient.release(serial, CardClient.card.insertion)
    }
    onFromLibraryChanged: {
        if (!fromLibrary) {
            releasedSerial = ""
            unwanted = false
        }
    }
    Connections {
        target: CardClient
        function onChanged() {
            root.settleRelease(false)
            root.follow()
            root.returnToWorld()
            root.noteSession()
            Qt.callLater(root.giveBack)
        }
    }
    Connections {
        target: LaunchClient
        function onChanged() {
            root.follow()
            root.returnToWorld()
            root.noteSession()
            Qt.callLater(root.giveBack)
        }
        function onSelectFinished(ok, code, message) {
            if (ok)
                return
            root.refuse(I18n.t("This game cannot be opened", "Este juego no se puede abrir"), I18n.launchError({ code: code }, true))
        }
        // Play refused: said, with the reason; the world stays as it was,
        // Play in focus, to be pressed again.
        function onLaunchRejected(code, message) {
            root.explain(I18n.t("The game could not start", "El juego no pudo arrancar"), I18n.launchError({ code: code }, root.fromLibrary))
        }
        // Accepted, then over with this shell still here: the game never
        // started, so it is not the last one played. (What it came to is
        // said by the stage, as any session's.)
        function onLaunchFailed(reason) {
            root.notedSession = String(LaunchClient.lastResult.session || "")
        }
        // Eject safely, or a game given back, answered (releaseRefused). An
        // answer about an insertion that is no longer the card on screen
        // (taken out, another put in before the answer came) says nothing
        // of the card there now. One that says the release goes on by
        // itself (`pending`) is a wait, not a refusal, settled by the
        // card's record (settleRelease), which may have said how it ended
        // before this answer came.
        function onReleaseFinished(ok, code, message, cause, pending, insertion, attempt) {
            const ejected = root.ejecting
            root.ejecting = false
            const waiting = !ok && pending === true && !!insertion
            if (!ok && !waiting)
                root.releasedSerial = ""
            const carried = ejected && root.ejectCarried
            if (insertion && insertion !== (carried ? root.ejectInsertion : CardClient.card.insertion || ""))
                return
            root.releaseWait = null
            if (ok) {
                // A medium that held the game's package takes the game's page
                // with it: nothing left on screen would say it can go.
                if (carried)
                    root.sayRemovable()
                else if (ejected)
                    root.sound("eject")
                return
            }
            const error = { code: code, cause: cause, pending: pending }
            const ofPackage = root.fromLibrary && !carried
            if (!waiting)
                return root.releaseRefused(ejected, error, ofPackage)
            const key = insertion + "/" + attempt
            root.releaseWait = { insertion: insertion, attempt: attempt, ejected: ejected, ofPackage: ofPackage, key: key }
            if (root.settleRelease(true))
                return
            root.sound("warning")
            root.host.openModal({ title: ejected ? I18n.t("Ejecting…", "Retirando…") : I18n.t("The game is still open", "El juego sigue abierto"),
                                  text: I18n.releaseError(error, ofPackage), facts: [], releaseWait: key,
                                  actions: [{ label: I18n.t("Close", "Cerrar"), run: root.host.closeModal }],
                                  dismiss: root.host.closeModal })
        }
    }
    Connections {
        target: root.host
        function onModalChanged() { Qt.callLater(root.giveBack) }
    }
    // Back from a session of the medium in the reader: in its world, where
    // the player left, when the whole card held is the session's own, by
    // the place, the card's serial and the edition the launcher says of the
    // session as well as by its identity and version. A game of the library
    // is still held, which says it. Decided once for each session, when the
    // console knows both what the session came to and what it holds: neither
    // is known as the stage comes up.
    property string returnedSession: ""
    function returnToWorld() {
        const last = LaunchClient.lastResult
        const session = String(last.session || "")
        if (session === "" || session === returnedSession || cardMode === "offline" || cardMode === "reading")
            return
        returnedSession = session
        if (LaunchClient.hasUnacknowledgedResult && cardIsGame && last.where === "card"
                && !!last.serial && last.serial === CardClient.card.serial && !!last.edition
                && last.edition === (CardClient.card.edition || "") && !!last.card_id && last.card_id === CardClient.info.id
                && (last.version || "") === (CardClient.info.version || ""))
            cardWorld = true
    }
    Component.onCompleted: {
        returnToWorld()
        noteSession()
        Qt.callLater(giveBack)
    }

    // --- What is drawn ------------------------------------------------------

    // The search, beside the title's line.
    Rectangle {
        id: search
        objectName: "stageSearch"
        visible: !root.worldOpen
        readonly property bool focused: root.active && root.area === "top" && root.topIndex === 0
        x: Tokens.px(1002)
        y: Tokens.px(-88)
        width: Tokens.px(372)
        height: Tokens.px(44)
        radius: Tokens.px(10)
        color: Tokens.withAlpha(Tokens.night, Tokens.plate)
        border.width: Math.max(1, Tokens.px(focused ? 2 : 1.5))
        border.color: focused ? Tokens.accent : Tokens.withAlpha(Tokens.line, 0.5)
        Icon {
            x: Tokens.px(14)
            anchors.verticalCenter: parent.verticalCenter
            name: "search"
            size: 24
            colour: Tokens.origin
        }
        Label {
            x: Tokens.px(58)
            width: parent.width - x - Tokens.px(12)
            anchors.verticalCenter: parent.verticalCenter
            elide: Text.ElideRight
            text: root.query !== "" ? root.query : I18n.t("Search games", "Buscar juegos")
            size: 21
            color: root.query !== "" ? Tokens.ivory : Tokens.origin
        }
    }
    Row {
        id: tabs
        visible: !root.worldOpen
        anchors.right: parent.right
        anchors.rightMargin: Tokens.px(84)
        y: Tokens.px(-88)
        height: Tokens.px(44)
        spacing: Tokens.px(52)
        Repeater {
            model: root.filters
            Item {
                id: tab
                required property var modelData
                required property int index
                readonly property bool chosen: index === root.filterIndex
                readonly property bool focused: root.active && root.area === "top" && root.topIndex === index + 1
                width: label.implicitWidth
                height: tabs.height
                Label {
                    id: label
                    anchors.verticalCenter: parent.verticalCenter
                    text: tab.modelData.label
                    size: 23
                    weight: tab.chosen ? Tokens.semibold : Tokens.regular
                    color: tab.focused ? Tokens.accent : Tokens.ivory
                }
                Rectangle {
                    visible: tab.chosen
                    anchors.left: parent.left
                    anchors.right: parent.right
                    anchors.bottom: parent.bottom
                    height: Math.max(1, Tokens.px(2))
                    color: tab.focused ? Tokens.accent : Tokens.ivory
                }
            }
        }
    }

    // Only the rows on screen exist: their covers are the ones held.
    Repeater {
        model: root.worldOpen ? [] : root.games.slice(root.firstRow * root.columns, (root.firstRow + root.visibleRows) * root.columns)
        CoverTile {
            required property var modelData
            required property int index
            readonly property int place: root.firstRow * root.columns + index
            x: Tokens.px(82 + (index % root.columns) * 594)
            // The first row starts just under the title's line.
            y: Tokens.px(Math.floor(index / root.columns) * 356 - 26)
            z: selected ? 1 : 0
            width: Tokens.px(570)
            title: modelData.title
            origin: modelData.places.map(p => root.placeLabel(p)).join(" · ")
            cover: modelData.cover
            selected: root.active && root.area === "grid" && place === root.index
        }
    }

    // More games, after the last game, where the next one would be.
    Item {
        id: more
        objectName: "stageMoreGames"
        readonly property int place: root.games.length - root.firstRow * root.columns
        readonly property bool selected: root.active && root.area === "grid" && root.onMore
        readonly property int artHeight: Math.round(width * 258 / 570)
        visible: !root.worldOpen && place >= 0 && place < root.visibleRows * root.columns
        x: Tokens.px(82 + (place % root.columns) * 594)
        y: Tokens.px(Math.floor(place / root.columns) * 356 - 26)
        z: selected ? 1 : 0
        width: Tokens.px(570)
        height: artHeight + Tokens.px(92)
        Rectangle {
            width: more.width
            height: more.artHeight
            // As a cover in focus (CoverTile.qml).
            scale: more.selected ? 1.04 : 1
            Behavior on scale {
                NumberAnimation {
                    duration: ShellSettings.reduceMotion ? 0 : 160
                    easing.type: Easing.OutBack
                    easing.overshoot: 1.2
                }
            }
            radius: Math.round(height * 14 / 258)
            color: Tokens.withAlpha(Tokens.ivory, more.selected ? 0.08 : 0.05)
            border.width: Math.max(1, Tokens.px(1.5))
            border.color: Tokens.withAlpha(more.selected ? Tokens.accent : Tokens.line, 0.6)
            // The plus: two bars, drawn rather than an icon, about a fifth of
            // the tile's height: a sign on the tile, not a picture filling it.
            Rectangle {
                anchors.centerIn: parent
                width: Tokens.px(55)
                height: Math.max(2, Tokens.px(5))
                radius: height / 2
                color: more.selected ? Tokens.accent : Tokens.ivory
            }
            Rectangle {
                anchors.centerIn: parent
                width: Math.max(2, Tokens.px(5))
                height: Tokens.px(55)
                radius: width / 2
                color: more.selected ? Tokens.accent : Tokens.ivory
            }
        }
        Rectangle {
            visible: more.selected
            x: Tokens.px(16)
            anchors.verticalCenter: moreName.verticalCenter
            width: Tokens.px(8)
            height: Tokens.px(32)
            radius: width / 2
            color: Tokens.accent
        }
        Label {
            id: moreName
            x: Tokens.px(more.selected ? 40 : 26)
            y: more.artHeight + Tokens.px(10)
            text: I18n.t("More games", "Más juegos")
            size: more.selected ? 33 : 31
            weight: more.selected ? Tokens.semibold : Tokens.regular
        }
        Label {
            x: moreName.x
            y: more.artHeight + Tokens.px(52)
            text: I18n.t("Universe", "Universo")
            size: 23
            color: more.selected ? Tokens.ivory : Tokens.origin
        }
    }

    // Beside More games when a filter or a search leaves no game.
    Label {
        objectName: "stageGamesNote"
        x: Tokens.px(708)
        y: Tokens.px(80)
        width: root.width - x - Tokens.px(108)
        wrapMode: Text.WordWrap
        text: root.worldOpen ? "" : root.note
        size: 30
        weight: Tokens.light
        color: Tokens.muted
    }
}

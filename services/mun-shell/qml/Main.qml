pragma ComponentBehavior: Bound
// Bound: the loaded components and the delegates below read `window`,
// `canvas`, `menus`, `status` and other ids of this file; the delegates take
// their model data as required properties.
import QtQuick
import MUN.Shell

// Root of the shell: Home as the design draws it, on a 1920x1080 canvas.
// Beneath, the network of light (Backdrop) and the large object of the entry
// in focus (HeroIcon); over them, inside the safe area, the status line, the
// menu arcs leaning into the scene, the panel on the right, the path and the
// key hints; over everything, the game hand-over, dialogs and the start-up.
//
// Navigation has the design's three levels: 0 the main arc (Game Card, My
// games, Settings, Turn off), 1 the Settings arc, 2 the options of the panel
// in view. A on Turn off asks to confirm and turns the console off.
// Up and Down move within a level, wrapping; Right or A (Enter, Space) goes
// in or changes a choice; Left or B (Escape, Backspace) goes back or changes
// a choice the other way. Back from the Settings arc lands on Settings.
Window {
    id: window
    visible: true
    visibility: Window.FullScreen
    color: Theme.screen
    title: "MUN Shell"

    // The start-up plays once per boot (the binary tells, SystemInfo.firstStart);
    // the launcher restarts the shell around every game, and coming back
    // from one lands on Home with the session's result.
    readonly property bool firstStart: SystemInfo.firstStart
    // The orbital design (src/main.cpp, SystemInfo.orbital), unless
    // MUN_SHELL_DESIGN=previous asks for the previous one. The navigation,
    // the states, the sounds and Shape are the same in both.
    readonly property bool orbital: SystemInfo.orbital
    // Where the card object stands, which the transitions grow from and Play's
    // colour fills from: the orbit's centre, or the previous design's orb.
    readonly property point objectCentre: orbital ? Theme.orbitalCentre : Theme.orb
    // Input is taken once the start-up has shown, and not while the console
    // turns off or the shell restarts for a new resolution.
    property bool powered: !firstStart
    readonly property bool interactive: powered && !ShellSettings.restarting

    // ------------------------------------------------------------ the card

    // offline (no reader), absent, reading, valid, invalid, released.
    readonly property string cardMode: !CardClient.readerAvailable ? "offline"
        : ["absent", "reading", "valid", "invalid", "released"].indexOf(CardClient.state) >= 0 ? CardClient.state : "reading"
    readonly property bool cardReady: cardMode === "valid"
    readonly property bool hasGame: cardReady && CardClient.info.kind === "game"
    readonly property bool launchable: hasGame && !!CardClient.info.entry && LaunchClient.available && LaunchClient.state === "idle"
    readonly property string launchBlocker: LaunchClient.available ? I18n.t("Busy", "Ocupada") : I18n.t("Unavailable", "No disponible")
    // Asked to play and not refused yet: the launcher is taking the screen.
    readonly property bool starting: LaunchClient.requestPending || (LaunchClient.available && LaunchClient.state !== "idle")

    readonly property string cardDetail: {
        switch (cardMode) {
        case "valid": return CardClient.info.title || I18n.t("Game", "Juego")
        case "invalid": return I18n.t("Not valid", "No válida")
        case "reading": return I18n.t("Reading…", "Leyendo…")
        case "released": return I18n.t("Remove it", "Retírala")
        case "offline": return I18n.t("No reader", "Sin lector")
        }
        return orbital ? I18n.t("Insert a card", "Inserta una tarjeta") : I18n.t("Empty", "Vacía")
    }
    readonly property string slotText: {
        switch (cardMode) {
        case "valid": return CardClient.info.title || I18n.t("Game", "Juego")
        case "invalid": return I18n.t("Card not valid", "Tarjeta no válida")
        case "reading": return I18n.t("Reading the card…", "Leyendo la tarjeta…")
        case "released": return I18n.t("Remove the card", "Retira la tarjeta")
        case "offline": return I18n.t("Reader unavailable", "Lector no disponible")
        }
        // A console with a library has no slot to speak of when nothing is
        // in the reader: it says what it has to play.
        if (hasLibrary) {
            const count = libraryGames
            return count === 0 ? I18n.t("No games", "Sin juegos")
                 : count === 1 ? I18n.t("1 game", "1 juego") : I18n.t(count + " games", count + " juegos")
        }
        return I18n.t("Slot empty", "Ranura vacía")
    }
    // The games of the library, one for each edition, as its list shows them.
    readonly property int libraryGames: {
        const seen = {}
        const packages = CardClient.library
        for (let i = 0; i < packages.length; ++i)
            if (packages[i].state === "valid" && packages[i].kind === "game")
                seen[packages[i].edition] = true
        return Object.keys(seen).length
    }
    // ------------------------------------------------------------ the library

    // A console with a library (docs/library.md) has Games first on Home:
    // its packages, and, once one is chosen, that game as the active card.
    readonly property bool hasLibrary: CardClient.libraryAvailable
    // The active card is a game chosen from the library, not a medium.
    readonly property bool fromLibrary: cardMode !== "absent" && cardMode !== "offline" && !!CardClient.card.library
    // The entry whose panel is the active card's: Games on a console with a
    // library, where it takes MUN Disk's place on Home and a medium in the
    // reader is one more game of it; the card's own entry otherwise.
    readonly property string gameEntry: hasLibrary ? "library" : "card"
    // The package last chosen, so coming back to the list finds it in focus.
    property string libraryKey: ""
    // A game was just chosen: when its options come they take the focus on
    // the first, Play, wherever the focus stood in the list.
    property bool landOnPlay: false
    // Back from a game to the list: the focus returns to that game's row,
    // once. The list is built again at every move (its cover follows the
    // focus), and a row restored at each of those held the focus on the
    // last game chosen: no other game could be reached.
    property bool returnToRow: false
    // The list's cover: that of the row in focus. Apart from the panel,
    // which is what the rows come from.
    readonly property string listCover: level === 2 && focusedEntry.key === "library" && !fromLibrary
                                        && selectedOption && selectedOption.cover ? selectedOption.cover : ""
    // A game left for the list is not a medium taken out: no eject sound.
    property bool leavingGame: false
    function libraryCover(key) {
        const packages = CardClient.library
        for (let i = 0; i < packages.length; ++i)
            if (packages[i].key === key)
                return packages[i].cover || ""
        return ""
    }
    // `edition`: the edition the row showed. It goes with the choice, so
    // that a file the library re-read between the row being drawn and the
    // press is not opened as something the player did not see.
    function selectGame(key, edition) {
        if (LaunchClient.selectPending || !LaunchClient.available)
            return
        feedback = ""
        libraryKey = key
        landOnPlay = true
        LaunchClient.select(key, edition || "")
    }
    // The file chosen is no longer the game that was listed (the card
    // service found another edition as it opened it, and opened nothing):
    // the player is told what it is now and asked before it is opened.
    readonly property bool editionChanged: fromLibrary && cardMode === "invalid" && CardClient.error.code === "edition_changed"
    onEditionChangedChanged: {
        if (editionChanged && !modal)
            openModal(panels.editionChanged())
    }
    function openChangedGame() {
        const key = CardClient.card.library.key, edition = CardClient.error.detail
        modal = null
        libraryKey = key
        landOnPlay = true
        LaunchClient.select(key, edition)
    }
    function declineChangedGame() {
        modal = null
        leaveGame()
    }
    // Back from a chosen game to the list: the game stops being the card.
    function leaveGame() {
        if (!fromLibrary || LaunchClient.state !== "idle" || LaunchClient.releasePending)
            return
        libraryKey = CardClient.card.library.key
        returnToRow = true
        leavingGame = true
        LaunchClient.release(CardClient.card.serial, CardClient.card.insertion)
    }
    // A start with a chosen game already there (back from playing it) is in
    // its world, where the player left; the first press of Back returns to
    // the list.
    onFromLibraryChanged: {
        const index = mainEntries.findIndex(e => e.key === "library")
        if (fromLibrary && index >= 0 && level === 0 && !inSettings) {
            mainIndex = index
            previousLevel = 0
            level = 2
            optionIndex = firstSelectable(0, 1)
        }
    }
    Connections {
        target: LaunchClient
        function onSelectFinished(ok, code, message) {
            if (!ok) {
                window.feedback = I18n.launchError({ code: code }, true)
                window.sound("error")
            }
        }
    }

    readonly property bool online: SystemInfo.wiredConnected || SystemInfo.wifiConnected
    readonly property string networkText: SystemInfo.wiredConnected ? I18n.t("Ethernet", "Cable")
        : SystemInfo.wifiConnected ? "Wi-Fi" : I18n.t("Offline", "Sin conexión")

    // The Game Card's bands: MUN's glass in the game's plate colour under
    // the status line, the path and the hints, at the opacity its text needs
    // over any world (MUN's own set where only the game's world is drawn),
    // each taken as the transition's front reaches it. `under` is the item it
    // lies under, a sibling; `look` is what it shows (window.bandLook).
    component Band: Material {
        required property Item under
        required property var look
        visible: look.shaped
        x: under.x - 26
        y: under.y - 12
        width: under.width + 52
        height: under.height + 24
        radii: [16]
        plate: look.plate
        material: "glass"
        opacity: look.opacity
        amount: look.amount
    }
    // A band's look where the front has reached `box`: {shaped, plate,
    // opacity, amount, text}.
    function bandLook(plated, phase, kind, progress, box) {
        const reached = plated ? Shape.reach(phase, kind, progress, box) : 0
        if (reached <= 0)
            return { shaped: false, plate: Shape.plate, opacity: 1, amount: 0, text: Theme.ash, strong: Theme.moon }
        const look = Shape.blend("bands", reached)
        const text = look.game ? Shape.text : Theme.moon
        return { shaped: true, plate: look.plate, opacity: look.opacity, amount: look.amount, text: text, strong: text }
    }

    // ------------------------------------------------------------ MUN Shape

    // The active card's identity (src/shape.h): fed the card's record, the
    // player's choice and whether the card arrived while the shell watched;
    // its colours reach only the main arc, the game's panel and the bands of
    // the status line, the path and the hints.
    Binding { target: Shape; property: "card"; value: CardClient.card }
    Binding { target: Shape; property: "mode"; value: ShellSettings.shapeMode }
    Binding { target: Shape; property: "arrival"; value: CardClient.arrival }
    Binding { target: Shape; property: "orb"; value: window.objectCentre }
    // The game's menu sounds, when it has them, the player wants them, MUN
    // Shape is shown in full, its identity has come in (they stop at once as
    // it leaves) and the player is on the game's surfaces: in Settings and in
    // any dialog the sounds are MUN's, as their looks are.
    Binding {
        target: SystemSounds
        property: "gameSounds"
        value: ShellSettings.gameSounds && ShellSettings.shapeMode === "full" && !window.inSettings && !window.modal
               && (Shape.phase === "present" || (Shape.phase === "entering" && Shape.objectProgress >= 1))
    }
    // The sound device stays open while the interface is shown and its
    // sounds are on, dimmed too, so the first sound after a pause, and the
    // first move after the input that undims, is heard (src/systemsounds.h);
    // with System sounds off (every sound the shell plays follows it) it is
    // let go. During the start-up too: main.cpp opened it before the
    // interface loaded, for the start-up's sound (BootLayer.qml). Home and
    // the start-up's layer hand the screen over to each other with the one
    // that takes it said first, so that this never drops between the two: a
    // device let go and opened again there would have the next sound (turning
    // off's) start a new stream, which a display may take a moment to hear.
    Binding {
        target: SystemSounds
        property: "awake"
        value: (window.powered || boot.shown) && ShellSettings.systemSounds
    }
    readonly property string shapeSounds: JSON.stringify(Shape.sounds)
    onShapeSoundsChanged: SystemSounds.useGameSounds(Shape.sounds)

    // ------------------------------------------------------------ MUN Shape: presence

    // An identity from a package comes in with a transition and leaves with
    // one (src/shape.h, "Presence"); this runs them. It comes in once Home
    // is wholly on screen: no dialog, Settings or start-up layer over it or
    // still fading away, so that the first frame it dresses shows its plates
    // and text whole (a return from a game or a changed choice comes in at
    // once, under any dialog), its world prepared: an
    // arrival with the package's transition and its seconds, anything else
    // with a short fade; Reduce motion makes every transition a fade. A card
    // that arrived while the shell watched is greeted then by its cue, once.
    // It leaves when Shape says (the card released, removed or replaced, or
    // the choice changed): after Eject safely is confirmed with the package's
    // out transition, a little shorter than its in, otherwise quickly, the
    // way it came if it had not finished coming in.
    property bool cueDue: false
    Connections {
        target: Shape
        function onAdopted(live) { window.cueDue = live }
        function onPhaseChanged() {
            if (Shape.phase === "leaving") {
                window.sound("shape_exit")
                window.shapeLeave()
            }
            // The motion's events (docs/shape-motion.md): the identity coming
            // in after an insertion or after a game, and leaving on release.
            if (Shape.phase === "entering")
                motionScene.event(Shape.entry === "arrival" ? "arrive" : "return")
            else if (Shape.phase === "leaving" && Shape.exit === "release")
                motionScene.event("leave")
        }
    }
    // Play in focus (MUN Disk's options, on Play), and leaving it, for the
    // motion's reactions; Play pressed is its launch.
    readonly property bool playFocused: Shape.phase === "present" && level === 2 && previousLevel === 0
                                        && focusedEntry.key === gameEntry && !!selectedOption && selectedOption.sound === "launch"
    onPlayFocusedChanged: motionScene.event(playFocused ? "focus.play" : "focus.away")
    // A refused launch (onLaunchRejected, below) gives back what it changed.
    // Starting may drop for a moment as the launcher accepts (its answer
    // comes before its new state): the motion takes one launch until then.
    onStartingChanged: if (starting) motionScene.event("launch")
    readonly property bool homeOnScreen: powered && !inSettings && !modal && !starting && !boot.playing && !boot.visible
                                         && menus.mainOpacity === 1 && !modalLayer.visible && !startCover.visible
    readonly property bool shapeMayBegin: Shape.phase === "ready" && world.ready
                                          && (Object.keys(Shape.motion).length === 0 || motionScene.drawn || motionScene.failed)
                                          && (Shape.entry === "arrival" ? homeOnScreen : powered)
    onShapeMayBeginChanged: if (shapeMayBegin) Qt.callLater(shapeBegin)
    function shapeBegin() {
        if (!shapeMayBegin)
            return
        const arrival = Shape.entry === "arrival"
        const kind = arrival && !ShellSettings.reduceMotion ? Shape.transitionIn : "fade"
        const seconds = arrival ? (ShellSettings.reduceMotion ? 0.8 : Shape.seconds) : 0.6
        Shape.begin(kind)
        // The cue: the player's sounds on, the game's too, Shape in full.
        if (cueDue && ShellSettings.systemSounds && ShellSettings.gameSounds && ShellSettings.shapeMode === "full")
            SystemSounds.playGame("insert")
        cueDue = false
        shapeMotion.stop()
        shapeMotion.from = 0
        shapeMotion.to = 1
        shapeMotion.duration = Math.round(seconds * 1000)
        shapeMotion.start()
    }
    function shapeLeave() {
        const unfinished = shapeMotion.running && shapeMotion.to === 1
        shapeMotion.stop()
        const release = Shape.exit === "release"
        const kind = ShellSettings.reduceMotion ? "fade" : unfinished ? Shape.kind : Shape.transitionOut
        const seconds = release && !unfinished ? Math.min(2.4, Math.max(0.8, Shape.seconds * 0.75)) : 0.5
        Shape.leaveWith(kind)
        shapeMotion.from = Shape.progress
        shapeMotion.to = 0
        shapeMotion.duration = Math.max(1, Math.round(seconds * 1000 * Shape.progress))
        shapeMotion.start()
    }
    NumberAnimation {
        id: shapeMotion
        target: Shape
        property: "progress"
        onFinished: to === 1 ? Shape.arrived() : Shape.left()
    }
    // How the window is drawn (src/renderinfo.h): the drawing path and how
    // much motion is worth drawing follow it.
    Binding { target: RenderInfo; property: "window"; value: window }
    // Navigation first (src/framewatch.h): while a world is drawn, strain in
    // the interface's own frames or keys steps the world down one level.
    Binding { target: FrameWatch; property: "window"; value: window }
    Binding { target: FrameWatch; property: "judging"; value: world.drawn && window.powered }
    Binding { target: FrameWatch; property: "animating"; value: shapeMotion.running }
    Connections {
        target: FrameWatch
        function onStrained(why) { world.stepDown(why) }
    }
    // Each band's look where the front is (see Band).
    readonly property var statusLook: bandLook(Shape.plated, Shape.phase, Shape.kind, Shape.progress,
                                               Qt.rect(status.x - 26, status.y - 12, status.width + 52, status.height + 24))
    readonly property var pathLook: bandLook(Shape.plated, Shape.phase, Shape.kind, Shape.progress,
                                             Qt.rect(path.x - 26, path.y - 12, path.width + 52, path.height + 24))
    readonly property var hintsLook: bandLook(Shape.plated, Shape.phase, Shape.kind, Shape.progress,
                                              Qt.rect(hints.x - 26, hints.y - 12, hints.width + 52, hints.height + 24))

    // ------------------------------------------------------------ navigation

    property int level: 0
    property int previousLevel: 0
    property int mainIndex: 0
    property int settingsIndex: 0
    property int optionIndex: 0
    property var modal: null
    // The keyboard on screen (KeyboardLayer), for the behaviour harness's
    // probe: whether it is shown, its title and how much was typed.
    readonly property alias keyboardLayer: keyboard
    property int modalIndex: 0
    // A line of feedback under the options (a refused launch, a failed save);
    // cleared when the focus moves.
    property string feedback: ""
    // How far the orbital design's ring of dots is turned (degrees): a step,
    // four dots, at each move on the menus.
    property real dial: 0

    readonly property var mainEntries: (hasLibrary
        ? [{ key: "library", label: I18n.t("Games", "Juegos"), detail: libraryDetail, icon: "disk" }]
          .concat(homeEntries.filter(e => e.key !== "card"))
        : homeEntries)
    // The game in hand, or what a medium in the reader is doing.
    readonly property string libraryDetail: fromLibrary ? (CardClient.info.title || "")
        : cardMode !== "absent" && cardMode !== "offline" ? cardDetail : ""
    readonly property int settingsEntryIndex: mainEntries.findIndex(e => e.key === "settings")
    readonly property var homeEntries: [
        // The card in the reader, then what is at hand: Universe in the
        // orbital design, My games in the previous one.
        { key: "card", label: I18n.t("Card", "Tarjeta"), detail: cardDetail, icon: "disk" },
        { key: "games", label: orbital ? I18n.t("Universe", "Universo") : I18n.t("My games", "Mis juegos"), icon: "universe" },
        { key: "settings", label: I18n.t("Settings", "Configuración"), icon: "settings" },
        { key: "power", label: I18n.t("Turn off", "Apagar"), icon: "power" }
    ]
    readonly property var settingsEntries: [
        { key: "display", label: I18n.t("Display", "Pantalla"), icon: "display" },
        { key: "sound", label: I18n.t("Sound", "Sonido"), icon: "sound" },
        { key: "appearance", label: I18n.t("Appearance and accessibility", "Apariencia y accesibilidad"), icon: "appearance" },
        { key: "language", label: I18n.t("Language and time", "Idioma y hora"), icon: "language" },
        { key: "network", label: I18n.t("Network", "Red"), icon: "network" },
        { key: "controllers", label: I18n.t("Controllers", "Mandos"), icon: "controllers" },
        { key: "system", label: I18n.t("System", "Sistema"), icon: "system" }
    ]
    readonly property bool inSettings: level === 1 || (level === 2 && previousLevel === 1)
    // The orbital design's light of the section in focus (Theme.orbitalSections).
    readonly property color sectionLight: Theme.orbitalAccent(inSettings ? "settings" : mainEntries[mainIndex].key)
    readonly property var focusedEntry: inSettings ? settingsEntries[settingsIndex] : mainEntries[mainIndex]
    readonly property var panel: panels.build(focusedEntry.key)
    readonly property var options: panel.options
    readonly property var selectedOption: level === 2 ? options[optionIndex] : null
    readonly property string note: feedback !== "" ? feedback : selectedOption && selectedOption.note ? selectedOption.note : ""

    Panels { id: panels; shell: window }

    function firstSelectable(from, step) {
        const n = options.length
        for (let k = 0; k < n; ++k) {
            const j = ((from + step * k) % n + n) % n
            if (options[j].kind !== "head")
                return j
        }
        return 0
    }

    // The menus' sounds follow what the player did: "move" (the focus or a
    // choice changed), "enter" (in, or an action run; an option or a
    // dialog's answer may name its own, as Play does "launch"), "back". The
    // console's events have theirs: "game_return" when a game's result is
    // first shown, "shape_exit" as Shape leaves, "eject" when a safe release
    // is done ("warning" when it is refused), "shutdown" as the console turns
    // off, "error" when an action fails, and the controllers' (main.cpp).
    // A card arriving is greeted by the game's own cue, not by these.
    function sound(name) {
        if (ShellSettings.systemSounds)
            SystemSounds.play(name)
    }

    function move(step) {
        if (keyboard.shown) {
            keyboard.moveRow(step)
            return
        }
        if (modal) {
            const count = modal.actions.length
            modalIndex = (modalIndex + step + count) % count
            if (count > 1)
                sound("move")
            return
        }
        feedback = ""
        const before = [level, mainIndex, settingsIndex, optionIndex].join()
        if (level === 0)
            mainIndex = (mainIndex + step + mainEntries.length) % mainEntries.length
        else if (level === 1)
            settingsIndex = (settingsIndex + step + settingsEntries.length) % settingsEntries.length
        else
            optionIndex = firstSelectable(optionIndex + step, step)
        if ([level, mainIndex, settingsIndex, optionIndex].join() !== before) {
            sound("move")
            if (level < 2)
                dial += step * 12
        }
    }

    // Left and Right choose: a dialog's answer, or a choice's value. Going in
    // and back out are Accept and Back alone (A and B on a controller).
    function side(step) {
        if (keyboard.shown) {
            keyboard.moveUnit(step)
            return
        }
        if (modal) {
            move(step)
            return
        }
        const option = level === 2 ? options[optionIndex] : null
        if (option && option.kind === "choice")
            change(option, step)
    }

    function change(option, step) {
        const n = option.values.length
        option.choose((option.index + step + n) % n)
        sound("move")
    }

    // An option's or a dialog answer's sound: its own if it names one ("" for
    // none: turning off sounds by itself), else "enter".
    function enterSound(item) {
        const name = item && item.sound !== undefined ? item.sound : "enter"
        if (name !== "")
            sound(name)
    }

    function enter() {
        if (keyboard.shown) {
            keyboard.press()
            return
        }
        if (modal) {
            enterSound(modal.actions[modalIndex])
            modal.actions[modalIndex].run()
            return
        }
        feedback = ""
        if (level === 0 && focusedEntry.key === "power") {
            sound("enter")
            askPowerOff()
        } else if (level === 0 && focusedEntry.key === "settings") {
            sound("enter")
            level = 1
            settingsIndex = 0
        } else if (level < 2 && options.length > 0) {
            sound("enter")
            previousLevel = level
            level = 2
            optionIndex = firstSelectable(0, 1)
        } else if (level === 2) {
            const option = options[optionIndex]
            if (option && option.kind === "choice" && option.accept) {
                // A choice that is part of a draft: A sets the draft.
                if (option.accept())
                    sound(option.acceptSound || "enter")
            } else if (option && option.kind === "choice") {
                change(option, 1)
            } else if (option && option.run) {
                enterSound(option)
                option.run()
            }
        }
    }

    // Pointer input, as the design has it: a click on an entry focuses it,
    // or enters it when it has the focus; a click on an option chooses and
    // runs it; the wheel moves.
    function clickEntry(arc, index) {
        if (!interactive || starting || modal)
            return
        feedback = ""
        if (arc === 0) {
            level = 0
            if (mainIndex === index) enter(); else { mainIndex = index; sound("move") }
        } else {
            level = 1
            if (settingsIndex === index) enter(); else { settingsIndex = index; sound("move") }
        }
    }
    function clickOption(index) {
        if (!interactive || starting || modal)
            return
        if (level !== 2) {
            previousLevel = level
            level = 2
        }
        optionIndex = index
        enter()
    }

    function back() {
        if (keyboard.shown) {
            keyboard.back()
            return
        }
        if (modal) {
            sound("back")
            const dismiss = modal.dismiss || closeModal
            dismiss()
            return
        }
        feedback = ""
        if (level === 2 && inSettings && zonePicker !== "") {
            // Out of a region to the regions, out of the regions to the section.
            sound("back")
            focusKeyOnce = zonePicker === "regions" ? "zone" : zonePicker
            zonePicker = zonePicker === "regions" ? "" : "regions"
        } else if (level === 2 && inSettings && controllerPicker !== "") {
            // Out of the controllers found, to the section, on Find controllers.
            sound("back")
            focusKeyOnce = "find"
            controllerPicker = ""
        } else if (level === 2 && inSettings && networkPicker !== "") {
            // Out of a list of networks, to the section, on what opened it.
            sound("back")
            focusKeyOnce = networkPicker
            networkPicker = ""
        } else if (level === 2 && watchingTime && timeDraftEdited && !TimeControl.automatic) {
            // A time changed and not set: set it, or leave it.
            sound("back")
            askUnsavedTime()
        } else if (level === 2 && focusedEntry.key === "library" && fromLibrary) {
            // Out of the game's world, back to the list of games.
            sound("back")
            leaveGame()
        } else if (level === 2) {
            sound("back")
            level = previousLevel
        } else if (level === 1) {
            sound("back")
            level = 0
            mainIndex = settingsEntryIndex
        }
    }

    // A panel that loses its options (the card left) takes the focus back
    // to its arc; one whose options changed keeps it on an option.
    // Placed once the panel has settled, not in its own change: a card that
    // leaves or a game chosen rebuilds the panel several times in a row as
    // the properties it reads follow one another, and in the change handler
    // `options` and `fromLibrary` can still be the previous panel's. Read
    // there, a list of two games could look empty for an instant and send
    // the focus back to Home. Qt.callLater runs it once, after them.
    onPanelChanged: Qt.callLater(settleFocus)
    function settleFocus() {
        if (level !== 2)
            return
        if (focusKeyOnce !== "") {
            const keyed = options.findIndex(o => o.key === focusKeyOnce)
            focusKeyOnce = ""
            if (keyed >= 0) {
                optionIndex = keyed
                return
            }
        }
        if (options.length === 0) {
            // Games keeps the focus while the game chosen is being opened
            // (a moment with nothing to choose): it lands on Play.
            if (!(focusedEntry.key === "library" && (fromLibrary || LaunchClient.selectPending)))
                level = previousLevel
        } else if (focusedEntry.key === "library" && fromLibrary && (landOnPlay || !options[optionIndex])) {
            landOnPlay = false
            optionIndex = firstSelectable(0, 1)
        } else if (focusedEntry.key === "library" && !fromLibrary && returnToRow) {
            returnToRow = false
            const row = options.findIndex(o => o.key === libraryKey)
            optionIndex = row >= 0 ? row : firstSelectable(Math.min(optionIndex, options.length - 1), 1)
        } else if (optionIndex >= options.length || options[optionIndex].kind === "head")
            optionIndex = firstSelectable(Math.min(optionIndex, options.length - 1), 1)
    }
    // The card's options are for the card that was there.
    onCardModeChanged: {
        wake()
        // Games keeps the focus through a choice: its list becomes the game
        // chosen, and that game the list again.
        if (level === 2 && previousLevel === 0 && focusedEntry.key !== "library")
            level = 0
    }

    // ------------------------------------------------------------ actions

    function openModal(content) {
        modalIndex = content.initial || 0
        modal = content
    }
    function closeModal() {
        modal = null
        Qt.callLater(showResult)
    }
    // A session's result, as a key: the same result shown twice has the same
    // key; a warning that arrives after the session ended (a cleanup that
    // failed) changes it.
    function resultKey(result) {
        const copy = Object.assign({}, result)
        delete copy.acknowledged
        return JSON.stringify(copy)
    }
    property string soundedResult: ""   // the result whose return has sounded
    function showResult() {
        if (!LaunchClient.hasUnacknowledgedResult || !powered)
            return
        const result = LaunchClient.lastResult
        const key = resultKey(result)
        if (key !== soundedResult) {
            soundedResult = key
            sound("game_return")
        }
        if (!modal)
            openModal(panels.sessionResult(result, key))
        else if (modal.resultKey !== undefined && modal.resultKey !== key)
            openModal(panels.sessionResult(result, key))   // the result on screen changed: show the new one
        // Any other dialog: the result waits until it closes (closeModal).
    }
    function dismissResult() {
        // Only what the player has seen is acknowledged; a newer result is
        // shown instead of being dismissed with the old one.
        if (modal && modal.resultKey === resultKey(LaunchClient.lastResult))
            LaunchClient.acknowledge()
        closeModal()
    }
    function play() {
        if (!launchable)
            return
        feedback = ""
        LaunchClient.launch(CardClient.card.slot, CardClient.card.serial, CardClient.info.version)
    }
    function eject() {
        if (!cardReady || !LaunchClient.available || LaunchClient.state !== "idle" || LaunchClient.releasePending)
            return
        feedback = ""
        LaunchClient.release(CardClient.card.serial, CardClient.card.insertion)
    }
    // A safe release the card service said goes on by itself (`pending`):
    // the insertion and attempt it is for, whether what holds the game is
    // a game package, and the line that asks to wait; null when none goes
    // on.
    property var releaseWait: null
    // What became of that release, once the card's record says it: the
    // same insertion `released`, or its `release_failed` for that attempt
    // or a later one; a card taken out or replaced says nothing of it, and
    // its line goes. Only the line that asks to wait is replaced, while it
    // is shown (`unseen`: about to be), and a failure also where nothing
    // else is said: the player was told to wait for an end that will not
    // come. True once settled.
    function settleRelease(unseen) {
        const wait = releaseWait
        if (!wait)
            return false
        const card = CardClient.card
        const shown = unseen || feedback === wait.text
        if ((card.insertion || "") !== wait.insertion) {
            releaseWait = null
            if (shown && !unseen)
                feedback = ""
            return true
        }
        if (card.state === "released") {
            releaseWait = null
            if (shown) {
                sound("eject")
                feedback = I18n.t("You can remove the card.", "Puedes retirar la tarjeta.")
            }
            return true
        }
        const failed = card.release_failed
        if (failed && failed.attempt >= wait.attempt) {
            releaseWait = null
            if (shown || feedback === "") {
                sound("warning")
                feedback = I18n.releaseError(failed.error, wait.ofPackage)
            }
            return true
        }
        return false
    }
    // A resolution is chosen in a dialog; the shell restarts in it and asks,
    // for trialLength seconds, whether to keep it (ShellSettings).
    readonly property int trialLength: 15
    property int trialSeconds: trialLength
    function askResolution() { openModal(panels.resolution()) }
    function changeResolution(mode) {
        modal = null
        if (mode === ShellSettings.activeResolution && !ShellSettings.resolutionOnTrial)
            return
        ShellSettings.changeResolution(mode)
    }
    // ------------------------------------------------------------ the clock

    // Language and time's zone list: "" (the section), "regions", or a region.
    property string zonePicker: ""
    // An option to put the focus on once, by its key, when the list it is in
    // comes (a zone list opened, or the section back from one).
    property string focusKeyOnce: ""
    // The time being set by hand: a draft, applied as one. Left and Right
    // change its fields on screen at once; A sets it; Back with a change not
    // set asks whether to set it. Until a field is changed the draft follows
    // the clock, so A never sets back a time read minutes ago.
    property var timeDraft: draftFromNow()
    property bool timeDraftEdited: false
    function draftFromNow() {
        const now = new Date()
        return { year: Math.max(2025, Math.min(2040, now.getFullYear())), month: now.getMonth() + 1, day: now.getDate(),
                 hour: now.getHours(), minute: now.getMinutes() }
    }
    function resetTimeDraft() {
        timeDraft = draftFromNow()
        timeDraftEdited = false
    }
    // The status line's clock ticked: an untouched draft shows the time.
    function followClock() {
        if (!watchingTime || TimeControl.automatic || timeDraftEdited)
            return
        const now = draftFromNow()
        if (["year", "month", "day", "hour", "minute"].some(f => now[f] !== timeDraft[f]))
            timeDraft = now
    }
    function draftTime(field, value) {
        const draft = Object.assign({}, timeDraft)
        draft[field] = value
        timeDraft = draft
        timeDraftEdited = true
    }
    function applyTime() {
        const d = timeDraft
        const inMonth = new Date(d.year, d.month, 0).getDate()
        const pad = n => (n < 10 ? "0" : "") + n
        TimeControl.setTime(d.year + "-" + pad(d.month) + "-" + pad(Math.min(d.day, inMonth)) + "T" + pad(d.hour) + ":" + pad(d.minute))
    }
    // A on a field of the time: sets the draft, when a field was changed.
    // Returns whether it did (its sound plays only then).
    function saveTime() {
        if (!timeDraftEdited || TimeControl.busy)
            return false
        applyTime()
        return true
    }
    // Back from Language and time with a change not set.
    function askUnsavedTime() { openModal(panels.unsavedTime()) }
    function leaveTime(save) {
        if (save)
            applyTime()
        else
            resetTimeDraft()
        closeModal()
        level = previousLevel
    }
    function setAutomaticTime(on) {
        resetTimeDraft()
        TimeControl.setAutomatic(on)
    }
    function openZones() {
        focusKeyOnce = TimeControl.zone === "UTC" ? "UTC" : TimeControl.zone.split("/")[0]
        zonePicker = "regions"
    }
    function openZoneRegion(region) {
        focusKeyOnce = TimeControl.zone
        zonePicker = region
    }
    function chooseZone(zone) {
        if (zone === TimeControl.zone) {
            focusKeyOnce = "zone"
            zonePicker = ""
            return
        }
        TimeControl.setZone(zone)
    }
    // ------------------------------------------------------------ the network

    // Network's lists: "" (the section), "networks" (what a scan found) or
    // "saved" (the networks chosen). Their keys are the options that open
    // them, so Back lands there.
    property string networkPicker: ""
    // The network being joined, while it is: {ssid, name, security}.
    property var joining: null
    // Network is shown: the Wi-Fi's state is read as it opens and as a link
    // comes or goes.
    readonly property bool watchingNetwork: inSettings && level >= 1 && settingsEntries[settingsIndex].key === "network"
    onWatchingNetworkChanged: {
        if (watchingNetwork)
            NetworkControl.refresh()
        else
            networkPicker = ""
    }
    Connections {
        target: SystemInfo
        function onNetworkChanged() {
            if (window.watchingNetwork)
                NetworkControl.refresh()
        }
    }
    function openNetworks() {
        focusKeyOnce = NetworkControl.ssid
        networkPicker = "networks"
        NetworkControl.scan()
    }
    function openSaved() { networkPicker = "saved" }
    // A network the scan found, chosen: joined at once when it needs no
    // passphrase (open, or chosen before), else its passphrase is asked.
    function chooseNetwork(network) {
        if (network.security === "enterprise" || network.security === "wep") {
            openModal(panels.networkUnsupported())
            return
        }
        if (network.saved || network.security === "open" || network.security === "owe")
            joinNetwork(network, "")
        else
            askPassphrase(network)
    }
    function askPassphrase(network) {
        closeModal()
        keyboard.open(panels.passphrase(network))
    }
    function joinNetwork(network, passphrase) {
        joining = { ssid: network.ssid, name: network.name, security: network.security, saved: network.saved }
        NetworkControl.join(network.ssid, passphrase)
    }
    function askForget(network) { openModal(panels.forgetNetwork(network)) }
    function setInternet(on) { NetworkControl.setInternet(on) }
    Connections {
        target: NetworkControl
        function onFinished(ok, what, code) {
            if (what === "join") {
                const network = window.joining
                window.joining = null
                window.sound(ok ? "success" : "error")
                window.openModal(ok ? panels.joined(network) : panels.notJoined(network, code))
                if (window.networkPicker === "networks")
                    NetworkControl.scan()
            } else if (what === "forget") {
                window.closeModal()
                if (!ok) {
                    window.feedback = I18n.t("The console could not forget the network.", "La consola no pudo olvidar la red.")
                    window.sound("error")
                } else if (NetworkControl.saved.length <= 1 && window.networkPicker === "saved") {
                    window.focusKeyOnce = "networks"
                    window.networkPicker = ""
                }
            } else if (what === "wifi" && !ok) {
                window.feedback = I18n.t("The console could not change its Wi-Fi.", "La consola no pudo cambiar su Wi-Fi.")
                window.sound("error")
            } else if (what === "internet" && !ok) {
                window.feedback = I18n.t("The console could not change its internet connection.",
                                         "La consola no pudo cambiar su conexión a internet.")
                window.sound("error")
            }
        }
    }

    // ------------------------------------------------------- the controllers

    // Controllers' list: "" (the section) or "found" (what a scan found).
    property string controllerPicker: ""
    // The controller being paired, while it is: {address, name}.
    property var pairing: null
    // Controllers is shown: the controllers paired are read as it opens and
    // every few seconds, since a paired controller connects as it wakes.
    readonly property bool watchingControllers: inSettings && level >= 1 && settingsEntries[settingsIndex].key === "controllers"
    onWatchingControllersChanged: {
        if (watchingControllers)
            BluetoothControl.refresh()
        else
            controllerPicker = ""
    }
    Timer {
        interval: 5000
        repeat: true
        running: window.watchingControllers && !BluetoothControl.scanning
        onTriggered: BluetoothControl.refresh()
    }
    function openControllers() {
        controllerPicker = "found"
        BluetoothControl.scan()
    }
    function pairController(device) {
        pairing = { address: device.address, name: device.name }
        BluetoothControl.pair(device.address)
    }
    function askForgetController(device) { openModal(panels.forgetController(device)) }
    Connections {
        target: BluetoothControl
        function onFinished(ok, what, code, name) {
            if (what === "pair") {
                const device = window.pairing || { address: "", name: name }
                window.pairing = null
                window.sound(ok ? "success" : "error")
                window.openModal(ok ? panels.paired(name || device.name) : panels.notPaired(device.name, code))
                if (ok) {
                    window.focusKeyOnce = "find"
                    window.controllerPicker = ""
                }
            } else if (what === "forget") {
                window.closeModal()
                if (!ok) {
                    window.feedback = I18n.t("The console could not forget the controller.", "La consola no pudo olvidar el mando.")
                    window.sound("error")
                }
            } else if ((what === "disconnect" || what === "connect") && !ok) {
                window.feedback = what === "disconnect"
                    ? I18n.t("The console could not disconnect the controller.", "La consola no pudo desconectar el mando.")
                    : I18n.t("The console could not connect the controller.", "La consola no pudo conectar el mando.")
                window.sound("error")
            }
        }
    }

    // Language and time is shown: its clock is read every few seconds.
    readonly property bool watchingTime: inSettings && level >= 1 && settingsEntries[settingsIndex].key === "language"
    // Into the section's options (from the sections' list), the time by hand
    // starts from now: the clock went on while the player was elsewhere.
    onLevelChanged: {
        if (level === 2 && watchingTime && zonePicker === "" && !TimeControl.automatic)
            resetTimeDraft()
    }
    onWatchingTimeChanged: {
        TimeControl.setWatching(watchingTime)
        if (!watchingTime)
            zonePicker = ""
        else if (!TimeControl.automatic)
            resetTimeDraft()
    }
    Connections {
        target: status
        function onNowChanged() { window.followClock() }
    }
    Connections {
        target: TimeControl
        function onZoneApplied() {
            // The engine's idea of local time, and the status line's clock;
            // the time by hand starts again from now, in the new zone.
            Date.timeZoneUpdated()
            status.now = new Date()
            if (!TimeControl.automatic)
                window.resetTimeDraft()
        }
        function onFinished(ok, what) {
            if (!ok) {
                window.feedback = I18n.t("The console could not change its clock.", "La consola no pudo cambiar su reloj.")
                window.sound("error")
                return
            }
            if (what === "zone") {
                window.focusKeyOnce = "zone"
                window.zonePicker = ""
            } else if (what === "time") {
                status.now = new Date()
                window.resetTimeDraft()
            }
        }
    }

    // A refresh rate at the size in use, likewise in a dialog and on trial.
    function askRate() { openModal(panels.refreshRate()) }
    function changeRate(rate) {
        modal = null
        if (rate === ShellSettings.activeRate && !ShellSettings.resolutionOnTrial)
            return
        ShellSettings.changeRate(rate)
    }
    // The colour range, likewise in a dialog; no trial, since every range
    // shows a picture.
    function askColourRange() { openModal(panels.colourRange()) }
    function changeColourRange(range) {
        modal = null
        ShellSettings.changeColourRange(range)
    }
    function askKeepResolution() {
        trialSeconds = trialLength
        openModal(panels.resolutionTrial())
    }
    function keepResolution() {
        ShellSettings.keepResolution()
        closeModal()
    }
    function revertResolution() {
        modal = null
        ShellSettings.revertResolution()
    }
    Timer {
        interval: 1000
        repeat: true
        running: !!window.modal && window.modal.trial === true && !ShellSettings.restarting
        onTriggered: {
            window.trialSeconds -= 1
            if (window.trialSeconds <= 0)
                window.revertResolution()
        }
    }
    // A start that follows a change of resolution or colour range, or a reset,
    // returns to where the player was.
    // The way a player gets there, one level at a time, so each panel is
    // built for its entry before its options take the focus.
    function resumeSettings(where) {
        const key = where === "reset" ? "system" : "display"
        mainIndex = settingsEntryIndex
        settingsIndex = Math.max(0, settingsEntries.findIndex(e => e.key === key))
        level = 1
        previousLevel = 1
        level = 2
        optionIndex = where === "reset" ? options.length - 1
                    : where === "range" ? Math.max(0, options.findIndex(o => o.key === "range"))
                    : firstSelectable(0, 1)
    }
    // After the start-up, or at once: the front display hears that the
    // dashboard is on the TV (src/frontdisplay.h); the memory freed from now
    // on goes back to the system (src/memory.h); the resolution on trial asks
    // first, then a session's result.
    function afterStart() {
        FrontDisplay.dashboard()
        Memory.settle()
        if (ShellSettings.resolutionOnTrial)
            askKeepResolution()
        else
            showResult()
    }

    function showCardError() { openModal(panels.cardError()) }
    function showAbout() { openModal(panels.about()) }
    function askReset() { openModal(panels.reset()) }
    // Reset console: only with the slot empty and no game; mun-reset checks
    // again for itself.
    function askResetConsole() {
        if (cardMode === "offline")
            openModal(panels.resetConsoleRefused("reader", ""))
        else if (cardMode !== "absent" || CardClient.waitingCount > 0)
            openModal(panels.resetConsoleRefused("card", ""))
        else if (!LaunchClient.available)
            openModal(panels.resetConsoleRefused("unavailable", ""))
        else if (LaunchClient.state !== "idle")
            openModal(panels.resetConsoleRefused("busy", ""))
        else
            openModal(panels.resetConsole())
    }
    function confirmResetConsole() { openModal(panels.resetConsoleConfirm()) }
    function resetConsole() {
        modal = null
        boot.powerOff()
        powered = false
        PowerControl.resetConsole()
    }
    function askPowerOff() { openModal(panels.powerOff()) }
    // Turning off sounds "shutdown" and lets it play out (the screen dark)
    // before the system goes down. Without a sound device open there is
    // nothing to wait for: the interface's sounds on, the device is kept
    // open while Home is shown, so one that is not open now would not play.
    function powerOff() {
        modal = null
        boot.powerOff()
        powered = false
        if (ShellSettings.systemSounds && SystemSounds.deviceOpen()) {
            sound("shutdown")
            shutdownSound.start()
        } else {
            PowerControl.powerOff()
        }
    }
    Timer {
        id: shutdownSound
        interval: 3500
        onTriggered: PowerControl.powerOff()
    }

    Connections {
        target: LaunchClient
        function onLaunchRejected(code, message) {
            motionScene.event("launch.refused")
            window.sound("error")
            window.feedback = I18n.launchError({ code: code }, window.fromLibrary)
        }
        // Accepted, then it ended before the game started (the result says
        // why): what the launch changed in the motion goes back as well, and
        // Play can be pressed again.
        function onLaunchFailed(reason) {
            motionScene.event("launch.refused")
        }
        // `insertion`: the insertion the answer is about. An answer about
        // one that is no longer the card on screen (taken out, another put
        // in before the answer came) says nothing of the card there now.
        // One that says the release goes on by itself (`pending`) is a
        // wait, settled by the card's record (settleRelease), which may
        // have said how it ended before this answer came.
        function onReleaseFinished(ok, code, message, cause, pending, insertion, attempt) {
            const left = window.leavingGame
            window.leavingGame = false
            if (insertion && insertion !== (CardClient.card.insertion || ""))
                return
            window.releaseWait = null
            if (ok) {
                if (!left)
                    window.sound("eject")
                return
            }
            const said = I18n.releaseError({ code: code, cause: cause, pending: pending }, window.fromLibrary)
            if (pending === true && insertion) {
                window.releaseWait = { insertion: insertion, attempt: attempt, ofPackage: window.fromLibrary, text: said }
                if (window.settleRelease(true))
                    return
            }
            window.sound("warning")
            window.feedback = said
        }
        function onHasUnacknowledgedResultChanged() { window.showResult() }
    }
    Connections {
        target: CardClient
        function onChanged() { window.settleRelease(false) }
    }
    Connections {
        target: PowerControl
        // On success the system goes down; a failure gives the screen back.
        function onLastErrorChanged() {
            if (PowerControl.lastError === "" || PowerControl.busy)
                return
            window.powered = true
            boot.shown = false
            window.sound("error")
            window.openModal(PowerControl.lastAction === "reset"
                             ? panels.resetConsoleRefused(PowerControl.lastStatus, PowerControl.lastError)
                             : panels.powerOffFailed(PowerControl.lastError))
        }
    }
    Connections {
        target: ShellSettings
        function onLastErrorChanged() {
            if (ShellSettings.lastError === "")
                return
            window.sound("error")
            window.feedback = I18n.t("This choice could not be saved; it lasts until the console restarts.",
                                     "No se pudo guardar esta elección; dura hasta que la consola se reinicie.")
        }
    }

    // ------------------------------------------------------------ time

    // Idle: the scene keeps moving (Reduce motion holds it still). Ten
    // minutes after the last input the interface dims a little; the next
    // input only brings it back and does nothing else, and the key that did
    // it does nothing until it is let go, whatever other keys are pressed
    // meanwhile. QML timers count on the monotonic clock: setting the date or
    // time does not move them.
    property bool dimmed: false
    property int wakeKey: -1   // the key that brought the interface back, until it is let go
    Timer {
        id: dimTimer
        interval: 10 * 60 * 1000
        running: window.powered && !window.starting
        onTriggered: window.dimmed = true
    }
    // The automatic power off counts time without input on these menus;
    // while a game runs the shell is stopped, so it never counts.
    Timer {
        id: autoOff
        interval: Math.max(1, ShellSettings.autoPowerOffHours) * 3600 * 1000
        running: ShellSettings.autoPowerOffHours > 0 && window.powered && !window.starting
        onTriggered: window.powerOff()
    }
    // A key pressed (`repeated`: held down; `text`: what a keyboard typed,
    // none from a controller), as the canvas receives it; false for a key
    // the console does not use.
    function key(code, repeated, text) {
        FrameWatch.keyPressed()
        if (code === wakeKey)
            return true
        if (wake() && !boot.playing) {
            wakeKey = code
            return true
        }
        // The start-up: A (or Enter, or Space) skips it once the system is
        // ready and its hint shows; until then, and for any other key,
        // nothing.
        if (boot.playing) {
            if (!repeated && boot.canSkip && [Qt.Key_A, Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space].indexOf(code) >= 0)
                boot.skip()
            return true
        }
        if (!interactive || starting)
            return true
        if (keyboard.shown)
            return keyboard.handle(code, text)
        switch (code) {
        case Qt.Key_Up: move(-1); break
        case Qt.Key_Down: move(1); break
        case Qt.Key_Left: side(-1); break
        case Qt.Key_Right: side(1); break
        case Qt.Key_Return: case Qt.Key_Enter: case Qt.Key_Space: case Qt.Key_A: enter(); break
        case Qt.Key_Escape: case Qt.Key_Backspace: case Qt.Key_Back: case Qt.Key_B: back(); break
        default: return false
        }
        return true
    }
    // A key let go (not a repeat's release): the key that woke the
    // interface acts again from its next press.
    function keyReleased(code) {
        if (code === wakeKey)
            wakeKey = -1
    }
    // Input, or the card changing: the interface undims and the idle and
    // power-off times start again. True when it was dimmed: the input that
    // woke it is spent.
    function wake() {
        const was = dimmed
        dimmed = false
        dimTimer.restart()
        if (autoOff.running)
            autoOff.restart()
        return was
    }
    Timer {
        interval: 10000
        running: true
        repeat: true
        onTriggered: SystemInfo.refreshNetwork()
    }

    Component.onCompleted: {
        if (ShellSettings.resume !== "")
            resumeSettings(ShellSettings.resume)
        if (firstStart)
            bootDelay.start()
        else
            afterStart()
    }
    Timer { id: bootDelay; interval: 250; onTriggered: boot.start() }

    // ------------------------------------------------------------ the scene

    Item {
        id: canvas
        width: Theme.canvasWidth
        height: Theme.canvasHeight
        anchors.centerIn: parent
        focus: true

        MouseArea {
            anchors.fill: parent
            acceptedButtons: Qt.NoButton
            property real travel: 0
            onWheel: (wheel) => {
                if (window.wake()) {
                    travel = 0
                    return
                }
                travel += wheel.angleDelta.y
                if (Math.abs(travel) >= 120 && window.interactive && !window.starting) {
                    window.move(travel > 0 ? -1 : 1)
                    travel = 0
                }
            }
        }

        Keys.onPressed: (event) => { event.accepted = window.key(event.key, event.isAutoRepeat, event.text) }
        Keys.onReleased: (event) => {
            if (!event.isAutoRepeat)
                window.keyReleased(event.key)
        }

        // Each design's own pieces exist only in it (src/main.cpp): the
        // previous design's network, object and arcs; the orbital one's
        // background and menus. Neither costs the other memory or time.
        Loader {
            id: backdropLoader
            anchors.fill: parent
            active: !window.orbital
            sourceComponent: Backdrop {
                anchors.fill: parent
                // Covered by a game's world, MUN's rests and is not drawn.
                visible: !canvas.covered
                orb: Theme.orb
                hour: status.now.getHours() + status.now.getMinutes() / 60
                // A package's light and tint come with its transition; a lent or
                // read one at once.
                glowColor: Shape.phase === "ready" ? "transparent" : Shape.ambient
                tint: Shape.phase === "ready" ? "transparent" : Shape.tint
                running: window.powered && !ShellSettings.reduceMotion && !canvas.covered
            }
        }
        // The orbital design's background, its slow motion on 10 frames a
        // second; its ring of dots turns a step at each move, as a dial.
        Loader {
            id: orbitalLoader
            anchors.fill: parent
            active: window.orbital
            sourceComponent: OrbitalBackdrop {
                anchors.fill: parent
                visible: !canvas.covered
                running: window.powered && !ShellSettings.reduceMotion && !canvas.covered
                dial: ShellSettings.reduceMotion ? 0 : window.dial
                Behavior on dial {
                    enabled: !ShellSettings.reduceMotion
                    NumberAnimation { duration: 900; easing.type: Easing.OutBack; easing.overshoot: 1.1 }
                }
            }
        }
        // The game's world (src/shapeworld.h), inside the transition's front,
        // under MUN's scrim while Settings or a dialog is shown.
        ShapeWorld {
            id: world
            anchors.fill: parent
            visible: Shape.phase === "entering" || Shape.phase === "present" || Shape.phase === "leaving"
            // The v1 world, unless the package's motion plays in its place:
            // drawn after all if the motion cannot be loaded.
            world: Object.keys(Shape.motion).length === 0 || motionScene.failed ? Shape.world : ({})
            root: Shape.root
            transition: Shape.kind
            progress: Shape.progress
            orb: window.objectCentre
            dim: (window.inSettings || !!window.modal) ? 0.78 : 0
            Behavior on dim { NumberAnimation { duration: 400; easing.type: Easing.BezierSpline; easing.bezierCurve: Theme.ease } }
            scrimColour: Theme.screen
            // The layers lean with the chosen entry, by their depth.
            parallax: window.inSettings ? 0 : (window.mainIndex - 1.5) * -18
            Behavior on parallax { NumberAnimation { duration: 1200; easing.type: Easing.BezierSpline; easing.bezierCurve: Theme.settle } }
            running: window.powered
            still: ShellSettings.reduceMotion
            frontLight: Shape.glow.valid ? Shape.glow : Shape.ambient.valid ? Shape.ambient : Theme.led
            frontAccent: Shape.focus
        }
        // A package's motion (mun-shape/1.1, draft; docs/shape-motion.md),
        // played instead of its v1 world: it comes in and leaves with the
        // identity's transition, under MUN's scrim in Settings and dialogs.
        readonly property bool covered: world.covering || (motionScene.visible && Shape.phase === "present")
        MotionScene {
            id: motionScene
            anchors.fill: parent
            // One package, whole: its motion, its export and its insertion
            // (src/motionscene.h).
            source: ({ motion: Shape.motion, root: Shape.root, insertion: Shape.insertion })
            disc: window.objectCentre
            visible: drawn && (Shape.phase === "entering" || Shape.phase === "present" || Shape.phase === "leaving")
            opacity: Shape.phase === "present" ? 1 : Math.min(1, Shape.progress)
            running: window.powered && visible
            still: ShellSettings.reduceMotion
        }
        Rectangle {
            anchors.fill: motionScene
            visible: motionScene.visible
            color: Theme.screen
            opacity: (window.inSettings || !!window.modal) ? 0.78 : 0
            Behavior on opacity { NumberAnimation { duration: 400; easing.type: Easing.BezierSpline; easing.bezierCurve: Theme.ease } }
        }
        Loader {
            id: heroLoader
            active: !window.orbital
            sourceComponent: HeroIcon {
                width: 640
                height: 640
                x: Theme.orb.x - width / 2
                y: Theme.orb.y - height / 2 + bob
                icon: window.focusedEntry.key
                lit: window.cardReady ? 1 : 0.16
                running: window.powered && !ShellSettings.reduceMotion
                cardWindow: Shape.window
                cardShape: Shape.cardShape
                morph: Shape.morph
                cardGlow: Shape.glow
                cardReveal: Shape.objectProgress
                // The previous design's backdrop answers a new focus with a ripple
                // (the Loader holds it, typed only as an object).
                onIconChanged: (backdropLoader.item as Backdrop)?.ripple()
            }
        }

        Item {
            id: safe
            anchors.fill: parent
            scale: ShellSettings.safeArea / 100
            Behavior on scale { NumberAnimation { duration: 500; easing.type: Easing.BezierSpline; easing.bezierCurve: Theme.settle } }

            // The Game Card's bands (Band, above).
            Band { under: status; look: window.statusLook }
            Band { under: path; look: window.pathLook }
            Band { under: hints; look: window.hintsLook }

            StatusBar {
                id: status
                anchors.right: parent.right
                anchors.rightMargin: Theme.gutter
                y: 64
                slotText: window.slotText
                cardReady: window.cardReady
                networkText: window.networkText
                online: window.online
                onlineColour: window.orbital ? Theme.orbitalNetwork : Theme.patina
                clockFormat: ShellSettings.clockFormat
                textColour: window.statusLook.text
                clockColour: window.statusLook.strong
                socketed: window.statusLook.shaped
            }

            Loader {
                id: menus
                anchors.fill: parent
                sourceComponent: window.orbital ? orbitalMenus : arcMenus
                // The main menu's opacity: Home is whole once it has faded in.
                // Each menus' component sets it (a Binding), so it is read
                // from a typed property, not from the loaded item.
                property real mainOpacity: 0
            }
            Component {
                id: arcMenus
                Item {
                    Binding { target: menus; property: "mainOpacity"; value: mainArc.opacity }
                    ArcMenu {
                        id: mainArc
                        anchors.fill: parent
                        entries: window.mainEntries
                        current: window.mainIndex
                        radius: 340
                        spread: 24
                        dressed: true
                        hidden: window.inSettings
                        dimmed: window.level === 2 && window.previousLevel === 0
                        onActivated: (index) => { if (!window.wake()) window.clickEntry(0, index) }
                    }
                    ArcMenu {
                        anchors.fill: parent
                        entries: window.settingsEntries
                        current: window.settingsIndex
                        radius: 350
                        spread: 17
                        compact: true
                        hidden: !window.inSettings
                        dimmed: window.level === 2 && window.previousLevel === 1
                        onActivated: (index) => { if (!window.wake()) window.clickEntry(1, index) }
                    }
                }
            }
            Component {
                id: orbitalMenus
                Item {
                    Binding { target: menus; property: "mainOpacity"; value: mainOrbit.opacity }
                    OrbitalFocus {
                        icon: window.focusedEntry.icon || ""
                        tint: window.sectionLight
                        overNight: !canvas.covered
                        // The card object (docs/shape.md): the window, outline
                        // and light the card's package gives, as the
                        // transition reaches it.
                        cardWindow: Shape.window
                        cardShape: Shape.cardShape
                        morph: Shape.morph
                        cardGlow: Shape.glow
                        cardReveal: Shape.objectProgress
                    }
                    OrbitalMenu {
                        id: mainOrbit
                        anchors.fill: parent
                        entries: window.mainEntries
                        current: window.mainIndex
                        dressed: true
                        hidden: window.inSettings
                        dimmed: window.level === 2 && window.previousLevel === 0
                        onActivated: (index) => { if (!window.wake()) window.clickEntry(0, index) }
                    }
                    OrbitalMenu {
                        anchors.fill: parent
                        entries: window.settingsEntries
                        current: window.settingsIndex
                        compact: true
                        hidden: !window.inSettings
                        dimmed: window.level === 2 && window.previousLevel === 1
                        onActivated: (index) => { if (!window.wake()) window.clickEntry(1, index) }
                    }
                }
            }

            DetailPanel {
                orbital: window.orbital
                orbitalFocus: window.sectionLight
                content: window.panel
                // The game's panel: the Game Card entry's, on the main arc.
                dressed: window.focusedEntry.key === window.gameEntry && !window.inSettings
                cover: window.listCover
                // Over a game's world or its motion, on a plate.
                overWorld: (world.drawn || motionScene.visible) && !window.inSettings
                selected: window.level === 2 ? window.optionIndex : -1
                note: window.note
                onOptionClicked: (index) => { if (!window.wake()) window.clickOption(index) }
            }

            MarkText {
                id: path
                x: Theme.gutter
                anchors.bottom: parent.bottom
                anchors.bottomMargin: 66
                size: 15
                tracking: 0.24
                color: window.pathLook.text
                // The console's name, as its mark, where the trail starts.
                readonly property string home: "MUN™"
                readonly property string separator: "  ›  "
                text: window.level === 0 ? home
                    : window.inSettings ? home + separator + I18n.t("SETTINGS", "CONFIGURACIÓN")
                                          + (window.level === 2 ? separator + window.focusedEntry.label.toUpperCase() : "")
                    : home + separator + window.focusedEntry.label.toUpperCase()
            }

            Row {
                id: hints
                anchors.right: parent.right
                anchors.rightMargin: Theme.gutter
                anchors.bottom: parent.bottom
                anchors.bottomMargin: 60
                spacing: 40
                Repeater {
                    model: [["A", I18n.t("Select", "Seleccionar")], ["B", I18n.t("Back", "Atrás")]]
                    Row {
                        id: hint
                        required property var modelData
                        spacing: 12
                        Rectangle {
                            width: 36
                            height: 36
                            radius: 18
                            color: "transparent"
                            border.width: 2
                            border.color: window.hintsLook.text
                            UiText {
                                anchors.centerIn: parent
                                text: hint.modelData[0]
                                size: 17
                                weight: 700
                                color: window.hintsLook.strong
                            }
                        }
                        UiText {
                            anchors.verticalCenter: parent.verticalCenter
                            text: hint.modelData[1]
                            size: 23
                            color: window.hintsLook.text
                        }
                    }
                }
            }
        }

        // The game takes the screen: the launcher stops the shell in a moment.
        // With a game's identity on screen, the console dives into its depth
        // first: its deep colour (at the luminance of MUN's hand-over, so the
        // words keep their contrast) grows from the card object over the
        // world while the launcher prepares, and nothing waits for it.
        readonly property bool diving: Shape.phase === "present" && Shape.veil.valid
        Rectangle {
            id: dive
            readonly property real reach: 2 * Math.hypot(Math.max(window.objectCentre.x, Theme.canvasWidth - window.objectCentre.x),
                                                         Math.max(window.objectCentre.y, Theme.canvasHeight - window.objectCentre.y))
            visible: canvas.diving && scale > 0.021
            width: reach
            height: reach
            radius: reach / 2
            x: window.objectCentre.x - reach / 2
            y: window.objectCentre.y - reach / 2
            color: Shape.veil
            scale: window.starting ? 1 : 0.02
            Behavior on scale { NumberAnimation { duration: 520; easing.type: Easing.BezierSpline; easing.bezierCurve: Theme.ease } }
        }
        Rectangle {
            id: startCover
            anchors.fill: parent
            color: canvas.diving ? Shape.veil : Theme.layer
            opacity: window.starting ? 1 : 0
            visible: opacity > 0
            Behavior on opacity { NumberAnimation { duration: canvas.diving ? 700 : 500; easing.type: Easing.BezierSpline; easing.bezierCurve: Theme.ease } }
            UiText {
                anchors.centerIn: parent
                horizontalAlignment: Text.AlignHCenter
                size: 30
                cssLineHeight: 1.5
                color: Theme.dim
                text: I18n.t("Starting ", "Iniciando ") + (CardClient.info.title || I18n.t("the game", "el juego")) + "…\n"
                      + (LaunchClient.state === "preparing" ? I18n.t("Preparing the game.", "Preparando el juego.")
                                                            : I18n.t("The game takes over the screen.", "El juego toma la pantalla."))
            }
        }

        ModalLayer {
            id: modalLayer
            content: window.modal
            selected: window.modalIndex
            onChosen: (index) => {
                if (window.wake())
                    return
                if (window.modal && window.modal.actions[index]) {
                    window.modalIndex = index
                    window.modal.actions[index].run()
                }
            }
        }

        // Text the console asks for (a Wi-Fi passphrase), over a dialog.
        KeyboardLayer {
            id: keyboard
            onSound: (name) => window.sound(name)
        }

        BootLayer {
            id: boot
            shown: window.firstStart
            onFinished: {
                window.powered = true
                window.afterStart()
            }
        }

        // Idle (wake()): a veil over everything, in slowly, out quickly.
        Rectangle {
            id: idleVeil
            anchors.fill: parent
            color: "black"
            opacity: 0
            visible: opacity > 0
            states: State {
                name: "dimmed"
                when: window.dimmed
                PropertyChanges { idleVeil.opacity: Theme.idleDim }
            }
            transitions: [
                Transition {
                    to: "dimmed"
                    NumberAnimation { property: "opacity"; duration: Theme.idleDimIn; easing.type: Easing.InOutQuad }
                },
                Transition {
                    from: "dimmed"
                    NumberAnimation { property: "opacity"; duration: Theme.idleDimOut; easing.type: Easing.OutQuad }
                }
            ]
        }

        // The shell restarts in a new resolution: the scene fades out first.
        Rectangle {
            anchors.fill: parent
            color: Theme.screen
            opacity: ShellSettings.restarting ? 1 : 0
            visible: opacity > 0
            Behavior on opacity { NumberAnimation { duration: 500; easing.type: Easing.BezierSpline; easing.bezierCurve: Theme.ease } }
        }
    }
}

import QtQuick
import MUN.Shell

// The interface's stage: the night sky and the horizon behind everything,
// the top bar, the navigation arc and the button hints around the screen
// in use. Nothing here moves by itself: a frame is drawn when the
// controller, the clock or the console's state changes something.
Window {
    id: stage
    visible: true
    visibility: Window.FullScreen
    color: Tokens.night
    title: "MUN Shell"

    // The colour of the horizon's light: the console's own until a game's
    // look gives another.
    property color glow: Tokens.glow
    readonly property string destination: arc.openedKey

    // The start-up plays once per boot (SystemInfo.firstStart: the binary
    // tells); the launcher restarts the shell around every game, and coming
    // back from one lands on the stage at once. Until the start-up has
    // handed the screen over, the stage takes no input of its own.
    readonly property bool firstStart: SystemInfo.firstStart
    property bool powered: !firstStart

    Binding {
        target: Tokens
        property: "unit"
        value: stage.height / 1080
        when: stage.height > 0
    }

    // Navigation first (src/framewatch.h): this window's frames and the
    // time from each key to the frame that shows it are timed, and while a
    // game's world is drawn strain steps that world down (GameWorld).
    // Nothing is asked of the stage for it: it draws what it draws, the
    // same with the laboratory's log (MUN_SHELL_TIMING) or without.
    Binding {
        target: FrameWatch
        property: "window"
        value: stage
    }

    // The interface sounds' device is held while they are on.
    Binding {
        target: SystemSounds
        property: "awake"
        value: ShellSettings.systemSounds
    }

    Image {
        objectName: "stageBackdrop"
        anchors.fill: parent
        sourceSize: Qt.size(stage.width, stage.height)
        source: stage.width > 0 && stage.height > 0 ? "image://stage/backdrop/" + Tokens.hex(stage.glow) : ""
    }

    // Where the controller is: on the navigation arc, or in the screen above
    // it. A dialog or the keyboard, while shown, takes it from both.
    property string zone: "arc"
    property var modal: null
    property int modalIndex: 0
    readonly property alias keyboard: keyboardLayer
    readonly property alias now: bar.now
    function tick() { bar.now = new Date() }

    function sound(name) {
        if (ShellSettings.systemSounds)
            SystemSounds.play(name)
    }
    // Turning off, and restarting, sound "shutdown" and let it play out, the
    // screen dark and the keys left alone, before the system is asked to go
    // down. Without a sound device open there is nothing to wait for. A
    // refusal brings the screen back (SettingsScreen explains it).
    property bool goingDown: false
    property bool startingAgain: false
    function powerOff() { goDown(false) }
    function restart() { goDown(true) }
    function goDown(again) {
        notices.finish()
        startingAgain = again
        goingDown = true
        if (ShellSettings.systemSounds && SystemSounds.deviceOpen()) {
            sound("shutdown")
            shutdownSound.start()
        } else {
            askSystem()
        }
    }
    function askSystem() {
        if (startingAgain)
            PowerControl.restart()
        else
            PowerControl.powerOff()
    }
    Timer {
        id: shutdownSound
        interval: 3500
        onTriggered: stage.askSystem()
    }
    // A game's world is entered (GamesScreen): Games is the destination and
    // holds the controller, wherever the player was.
    function enterWorld() {
        arc.show("games")
        zone = "content"
    }
    // From Home: to Games, in its grid.
    function openGames() {
        sound("enter")
        arc.show("games")
        games.arrive()
        zone = "content"
    }
    // From a screen back to the arc, the controller on the destination open.
    function backToArc() {
        zone = "arc"
        arc.current = arc.opened
    }
    // From Games' last tile, and from Home without a game: to Universe.
    function openUniverse() {
        sound("enter")
        arc.show("universe")
        universe.arrive()
        zone = "content"
    }
    function openModal(content) {
        modalIndex = content.initial || 0
        modal = content
    }
    function closeModal() {
        modal = null
        Qt.callLater(showResult)
        Qt.callLater(showRefusal)
    }
    // The screen of the destination shown, if it has one yet.
    readonly property var screen: destination === "settings" ? settings : destination === "games" ? games
                                 : destination === "universe" ? universe : home
    // A game is being started or is running: the controller is the game's.
    readonly property bool starting: LaunchClient.requestPending || (LaunchClient.available && LaunchClient.state !== "idle")

    // How a game's session ended, once it has. One that ended as the player
    // meant it to, in a notice, or not at all when there is nothing to say
    // of it but its name; any other in a dialog, when no other dialog is,
    // and acknowledged only when the player has seen it.
    function resultKey(result) {
        const copy = Object.assign({}, result)
        delete copy.acknowledged
        return JSON.stringify(copy)
    }
    property string soundedResult: ""
    // Not during the start-up: told once it is over (afterStart()).
    function showResult() {
        if (!LaunchClient.hasUnacknowledgedResult || !powered)
            return
        const result = LaunchClient.lastResult
        const key = resultKey(result)
        if (key !== soundedResult) {
            soundedResult = key
            sound("game_return")
        }
        if (modal && (modal.resultKey === undefined || modal.resultKey === key))
            return
        if (I18n.endedWell(result)) {
            if (notices.notice && notices.notice.resultKey === key)
                return
            const played = I18n.duration(result.played), saved = I18n.saveKept(result.saves)
            if (modal)
                modal = null
            if (!saved && played === "") {
                LaunchClient.acknowledge()
                return
            }
            notices.say({ icon: "row-play", resultKey: key,
                          text: result.title + (saved ? " · " + I18n.t("Game saved", "Partida guardada") : ""),
                          detail: played !== "" ? I18n.t(played + " played", played + " de juego") : "",
                          done: () => { if (resultKey(LaunchClient.lastResult) === key) LaunchClient.acknowledge() } })
            return
        }
        // The launcher's `detail` is for its journal, which has it.
        const facts = [I18n.savesText(result.saves), I18n.platformText(result.platform)]
        openModal({ title: I18n.sessionTitle(result.reason, result.where === "console"), text: I18n.sessionText(result), facts: facts.filter(f => f !== ""),
                    actions: [{ label: I18n.t("OK", "Aceptar"), run: dismissResult }], dismiss: dismissResult, resultKey: key })
    }
    function dismissResult() {
        if (modal && modal.resultKey === resultKey(LaunchClient.lastResult))
            LaunchClient.acknowledge()
        closeModal()
    }
    Connections {
        target: LaunchClient
        function onHasUnacknowledgedResultChanged() { stage.showResult() }
    }

    // A whole card the console refused has no cover and no world: the
    // player is told why in the dialog, once for an insertion, however
    // often the card service repeats it and wherever the player is. The
    // dialog takes the keys and gives them back where they were. Another
    // dialog, the keyboard, a game starting or the start-up is not
    // interrupted: it is said when they are done, if that card is still in.
    // A game of the library that was refused is the Games screen's to
    // explain.
    readonly property string refusedInsertion: CardClient.readerAvailable && CardClient.state === "invalid"
                                               && !CardClient.card.library ? String(CardClient.card.insertion || "") : ""
    property string refusalSaid: ""
    function showRefusal() {
        if (modal && modal.refusal !== undefined && modal.refusal !== refusedInsertion) {
            closeModal()                    // the card it spoke of is gone
            return
        }
        if (refusedInsertion === "" || refusedInsertion === refusalSaid || modal || keyboard.shown || starting || goingDown
            || !powered)
            return
        refusalSaid = refusedInsertion
        sound("error")
        const error = CardClient.error
        openModal({ title: I18n.t("Card not valid", "Tarjeta no válida"), text: I18n.cardError(error),
                    facts: [I18n.t("Code: ", "Código: ") + (error.code || "—")],
                    actions: [{ label: I18n.t("Close", "Cerrar"), run: closeModal }], refusal: refusedInsertion })
    }
    onRefusedInsertionChanged: showRefusal()
    onStartingChanged: showRefusal()
    Connections {
        target: keyboardLayer
        function onShownChanged() { stage.showRefusal() }
    }

    // At rest: ten minutes after the last input the interface dims a
    // little. The next input only brings it back, and the key that did it
    // does nothing more until it is let go. The medium changing brings it
    // back too. QML timers count on the monotonic clock: setting the time
    // does not move them.
    property bool dimmed: false
    property int wakeKey: -1
    Timer {
        id: dimTimer
        interval: 10 * 60 * 1000
        running: stage.powered && !stage.starting && !stage.goingDown
        onTriggered: stage.dimmed = true
    }
    // The automatic power off counts time without input on these screens.
    // While a game starts or runs it does not count (the shell is stopped
    // while one runs), so a game in course is never turned off.
    Timer {
        id: autoOff
        interval: Math.max(1, ShellSettings.autoPowerOffHours) * 3600 * 1000
        running: ShellSettings.autoPowerOffHours > 0 && stage.powered && !stage.starting && !stage.goingDown
        onTriggered: stage.powerOff()
    }
    // True when the interface was dimmed: the input that woke it is spent.
    function wake() {
        const was = dimmed
        dimmed = false
        dimTimer.restart()
        if (autoOff.running)
            autoOff.restart()
        return was
    }
    function keyReleased(code) {
        pairing.keyReleased(code)
        if (code === wakeKey)
            wakeKey = -1
    }
    readonly property string cardMode: !CardClient.readerAvailable ? "offline" : CardClient.state
    onCardModeChanged: wake()

    // Every key, from the keyboard or a controller (src/gamepads.h); `repeated`:
    // held down. True: the key was the interface's.
    function key(code, text, repeated) {
        FrameWatch.keyObserved()
        // The start-up: A (or Enter, or Space) skips it once the system is
        // ready and its hint shows; until then, and for any other key,
        // nothing.
        if (boot.playing) {
            if (!repeated && boot.canSkip && [Qt.Key_A, Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space].indexOf(code) >= 0)
                boot.skip()
            return true
        }
        // A controller being paired takes every key: A and B held together
        // keep it (Pairing.qml), before anything else reads them.
        if (pairing.shown)
            return pairing.key(code, repeated)
        if (code === wakeKey)
            return true
        if (wake()) {
            wakeKey = code
            return true
        }
        if (!powered || ShellSettings.restarting || starting || goingDown)
            return true
        if (welcome.shown)
            return welcome.key(code, repeated)
        if (keyboardLayer.shown)
            return keyboardLayer.handle(code, text)
        const step = code === Qt.Key_Up || code === Qt.Key_Left ? -1 : code === Qt.Key_Down || code === Qt.Key_Right ? 1 : 0
        const vertical = code === Qt.Key_Up || code === Qt.Key_Down
        const accept = [Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space, Qt.Key_A].indexOf(code) >= 0
        const cancel = [Qt.Key_Escape, Qt.Key_Backspace, Qt.Key_Back, Qt.Key_B].indexOf(code) >= 0
        if (step === 0 && !accept && !cancel)
            return false
        if (modal) {
            const count = modal.actions.length
            if (step !== 0) {
                modalIndex = (modalIndex + step + count) % count
                if (count > 1)
                    sound("move")
            } else if (accept) {
                const action = modal.actions[modalIndex]
                if (action.sound !== "")
                    sound(action.sound !== undefined ? action.sound : "enter")
                action.run()
            } else {
                sound("back")
                const dismiss = modal.dismiss || closeModal
                dismiss()
            }
            return true
        }
        // On the arc, left and right only move along it; the screen shown
        // stays until A (or up) opens the destination the controller is on.
        // Power off and Restart open no screen: A asks the question. The A
        // that opens Home shows it, the next one is its first action; up
        // goes to Home's actions when it has more than one.
        if (zone === "arc") {
            if (step !== 0 && !vertical) {
                if (arc.move(step))
                    sound("move")
            } else if (accept || code === Qt.Key_Up) {
                const key = arc.currentKey
                if (key === "power" || key === "restart") {
                    if (accept) {
                        sound("enter")
                        if (key === "power")
                            settings.askPowerOff()
                        else
                            settings.askRestart()
                    }
                } else if (key === "home") {
                    if (arc.opened !== arc.current) {
                        sound("enter")
                        arc.opened = arc.current
                    } else if (accept) {
                        home.enter()
                    } else if (home.actions.length > 1) {
                        home.arrive()
                        zone = "content"
                    }
                } else {
                    sound("enter")
                    arc.opened = arc.current
                    screen.arrive()
                    zone = "content"
                }
            }
            return true
        }
        // In the screen: each has the same four answers.
        if (step !== 0 && vertical) {
            if (!screen.move(step))
                backToArc()
        } else if (step !== 0) {
            screen.side(step)
        } else if (accept) {
            screen.enter()
        } else if (!screen.back()) {
            sound("back")
            backToArc()
        }
        return true
    }

    // The network's state is read again every ten seconds, as the top bar
    // and Settings show it.
    Timer {
        interval: 10000
        running: true
        repeat: true
        onTriggered: SystemInfo.refreshNetwork()
    }

    Component.onCompleted: {
        // A restart the settings asked for comes back where the player was.
        if (ShellSettings.resume !== "") {
            arc.show("settings")
            settings.resume(ShellSettings.resume)
            zone = "content"
        }
        if (firstStart)
            bootDelay.start()
        else
            afterStart()
    }
    Timer { id: bootDelay; interval: 250; onTriggered: boot.start() }
    // After the start-up, or at once: the front display hears that the
    // dashboard is on the TV (src/frontdisplay.h); the memory freed from now
    // on goes back to the system (src/memory.h); a display mode on trial asks
    // at once whether to keep it, then a session's result and a card that
    // was already in and refused are told.
    function afterStart() {
        FrontDisplay.dashboard()
        Memory.settle()
        if (ShellSettings.resolutionOnTrial)
            settings.askKeepResolution()
        else
            showResult()
        showRefusal()
    }

    Item {
        id: keys
        anchors.fill: parent
        focus: true
        Keys.onPressed: event => { event.accepted = stage.key(event.key, event.text, event.isAutoRepeat) }
        Keys.onReleased: event => { if (!event.isAutoRepeat) stage.keyReleased(event.key) }
    }

    UniverseLight {
        objectName: "stageUniverseLight"
        anchors.fill: parent
        parts: universe.parts
        index: universe.shown ? universe.index : 0
        shown: (universe.shown || home.visible && home.mode === "empty") && !stage.starting
        pictured: universe.shown
    }
    // A game without a world of its own, in Home and in its pre-screen: its
    // cover, blurred over the sky, behind the words and the cover itself.
    Image {
        objectName: "stageRoom"
        readonly property string cover: home.visible ? (gameWorld.behind < 1 ? home.room : "")
                                        : games.worldOpen && !gameWorld.present && games.worldGame ? games.worldGame.cover : ""
        property string drawn: ""
        onCoverChanged: if (cover !== "") drawn = cover
        anchors.fill: parent
        sourceSize: Qt.size(stage.width, stage.height)
        asynchronous: true
        cache: false
        source: drawn !== "" && stage.width > 0
                ? "image://stage/room/" + Tokens.hex(stage.glow) + "/" + drawn.replace("image://stage/", "") : ""
        opacity: cover !== "" && status === Image.Ready ? 1 : 0
        visible: opacity > 0
        Behavior on opacity { NumberAnimation { duration: ShellSettings.reduceMotion ? 0 : 550 } }
    }

    GameWorld {
        id: gameWorld
        anchors.fill: parent
        // The game entered, or Home's behind Home. A medium in the reader
        // does not dress any other screen by itself.
        open: games.worldOpen
        card: games.worldOpen ? CardClient.card : home.visible ? home.identity : ({})
        // The motion's `disc` anchor: the cover tile's place, or in the
        // game's pre-screen, which draws no card object, the middle of the
        // screen between its title and its row (960, 470 of the 1920 x 1080
        // canvas, docs/shape-motion.md).
        orb: games.worldOpen ? Qt.point(width / 2, height * 470 / 1080) : Qt.point(Tokens.px(320), Tokens.px(640))
        glow: stage.glow
        playFocused: games.worldOpen && games.worldIndex === 0 && !stage.modal
        starting: stage.starting
        covered: !!stage.modal
        // Nobody can play: what is seen under the notice that asks for a
        // controller holds still until one drives the console again.
        held: pairing.plated
    }
    // Over a world behind Home: night where Home's words and the bar's are,
    // as far as the words come, and the stage's ground with its light. The
    // night ends in a curve: on a light world a straight end is an edge.
    // Once the world is whole its three parts stay as they are and are kept
    // as one picture: a moving world is drawn under one screen, not three.
    Item {
        id: homeGround
        objectName: "stageHomeGround"
        readonly property real held: Math.max(0.26, Math.min(0.7, home.reach / Math.max(1, width)))
        anchors.fill: parent
        visible: gameWorld.behind > 0
        layer.enabled: gameWorld.behind === 1
        Rectangle {
            anchors.fill: parent
            opacity: gameWorld.behind
            gradient: Gradient {
                orientation: Gradient.Horizontal
                GradientStop { position: 0; color: Tokens.withAlpha(Tokens.night, 0.88) }
                GradientStop { position: homeGround.held; color: Tokens.withAlpha(Tokens.night, 0.69) }
                GradientStop { position: homeGround.held + 0.09; color: Tokens.withAlpha(Tokens.night, 0.51) }
                GradientStop { position: homeGround.held + 0.18; color: Tokens.withAlpha(Tokens.night, 0.17) }
                GradientStop { position: homeGround.held + 0.28; color: Tokens.withAlpha(Tokens.night, 0) }
            }
        }
        // The bar's time and network are light: a world whose own words are
        // dark, or that does not say, is a light one behind them.
        Rectangle {
            objectName: "stageHomeTop"
            width: parent.width
            height: Tokens.px(240)
            opacity: gameWorld.behind
            visible: !Shape.dressed || Shape.text.hslLightness < 0.5
            gradient: Gradient {
                GradientStop { position: 0; color: Tokens.withAlpha(Tokens.night, 0.55) }
                GradientStop { position: 0.28; color: Tokens.withAlpha(Tokens.night, 0.5) }
                GradientStop { position: 0.52; color: Tokens.withAlpha(Tokens.night, 0.28) }
                GradientStop { position: 0.78; color: Tokens.withAlpha(Tokens.night, 0.07) }
                GradientStop { position: 1; color: Tokens.withAlpha(Tokens.night, 0) }
            }
        }
        Image {
            anchors.fill: parent
            sourceSize: Qt.size(stage.width, stage.height)
            asynchronous: true
            // Ahead of the world: it stands on the ground from the start.
            opacity: Math.min(1, gameWorld.behind * 4)
            source: homeGround.visible && stage.width > 0 ? "image://stage/ground/" + Tokens.hex(stage.glow) : ""
        }
    }
    Connections {
        target: LaunchClient
        function onLaunchRejected(code, message) { gameWorld.refused() }
        function onLaunchFailed(reason) { gameWorld.refused() }
    }

    // What the player reads and uses stays within the safe area of a
    // display that cuts its edges: the title, the screens, the top bar and
    // the hints draw in towards the centre. The landscape and the arc are
    // the stage and do not move.
    Item {
        id: content
        objectName: "stageContent"
        anchors.fill: parent
        scale: ShellSettings.safeArea / 100
        ScreenHeader {
            objectName: "stageHeader"
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.leftMargin: Tokens.px(160)
            // Games keeps its search and its filters beside the title, and
            // Universe the picture of the part in focus.
            anchors.rightMargin: Tokens.px(stage.destination === "games" ? 942 : stage.destination === "universe" ? 940 : 154)
            badge: stage.destination === "universe" ? I18n.t("Under construction", "En construcción") : ""
            fading: stage.destination === "universe"
            y: Tokens.px(100)
            visible: stage.destination !== "home" && !games.worldOpen
            title: I18n.t(arc.destinations[arc.opened].en, arc.destinations[arc.opened].es)
        }

        SettingsScreen {
            id: settings
            objectName: "stageSettings"
            anchors.left: parent.left
            anchors.right: parent.right
            y: Tokens.px(196)
            height: Tokens.px(660)
            host: stage
            shown: stage.destination === "settings"
            active: shown && stage.zone === "content"
            visible: shown
        }

        GamesScreen {
            id: games
            objectName: "stageGames"
            anchors.left: parent.left
            anchors.right: parent.right
            y: Tokens.px(196)
            height: Tokens.px(720)
            host: stage
            shown: stage.destination === "games"
            active: shown && stage.zone === "content"
            visible: shown
        }

        UniverseScreen {
            id: universe
            objectName: "stageUniverse"
            anchors.left: parent.left
            anchors.right: parent.right
            y: Tokens.px(196)
            height: Tokens.px(660)
            host: stage
            shown: stage.destination === "universe"
            active: shown && stage.zone === "content"
            visible: shown
        }

        HomeScreen {
            id: home
            objectName: "stageHome"
            anchors.fill: parent
            host: stage
            library: games
            parts: universe.parts
            visible: stage.destination === "home" && !games.worldOpen && !welcome.shown
            chosen: visible && stage.zone === "arc" && arc.current === arc.opened && !stage.modal
            active: visible && stage.zone === "content"
            worldShown: gameWorld.behind > 0
            worldBare: gameWorld.bare
        }

        WorldScreen {
            id: worldScreen
            objectName: "stageWorldPanel"
            anchors.fill: parent
            visible: games.worldOpen
            title: games.worldGame ? games.worldGame.title : ""
            origin: games.worldGame ? games.worldGame.origin : ""
            cover: games.worldGame ? games.worldGame.cover : ""
            actions: games.worldActions
            index: games.worldIndex
            worldShown: gameWorld.present
            bar: bar
        }

        // In the pre-screen of a game whose world is on screen the game has
        // the screen: the bar's time, network and moon move into it
        // (WorldTop), the bar keeps them. A game without a world is laid out
        // as Home lays one out, under the bar (WorldScreen).
        TopBar {
            id: bar
            objectName: "stageBar"
            visible: !games.worldOpen || !gameWorld.present
            mark: !pairing.shown || !pairing.bilingual
            anchors.left: parent.left
            anchors.right: parent.right
        }

        Hints {
            objectName: "stageHints"
            // Not over a game's world, but for a dialog over it.
            visible: !welcome.shown && (!games.worldOpen || !gameWorld.present || !!stage.modal)
            anchors.right: parent.right
            anchors.rightMargin: Tokens.px(44)
            anchors.bottom: parent.bottom
            anchors.bottomMargin: Tokens.px(40)
            // In Universe A opens nothing yet: left and right are offered.
            hints: (universe.active && !stage.modal ? [{ button: "sides", text: I18n.t("Choose", "Elegir") }] : [
                { button: "A", text: stage.modal ? I18n.t("Select", "Elegir")
                                   : stage.zone === "arc" && arc.currentKey === "power" ? I18n.t("Power off", "Apagar")
                                   : stage.zone === "arc" && arc.currentKey === "restart" ? I18n.t("Restart", "Reiniciar")
                                   : stage.zone === "arc" && arc.current !== arc.opened ? I18n.t("Open", "Abrir")
                                   : settings.active && settings.level === 2 ? I18n.t("Change", "Cambiar")
                                   : home.chosen || home.active ? home.action
                                   : games.worldOpen ? (games.worldIndex === 0 ? I18n.t("Play", "Jugar") : I18n.t("Select", "Elegir"))
                               : games.active && games.area === "grid" ? I18n.t("Open", "Abrir") : I18n.t("Select", "Elegir") }
            ]).concat([{ button: "B", text: I18n.t("Back", "Atrás") }])
        }
    }

    NavArc {
        id: arc
        objectName: "stageArc"
        // A game's pre-screen is the game's: the dashboard's arc waits
        // outside it, as it does for the welcome.
        visible: !games.worldOpen && !welcome.shown
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.bottom: parent.bottom
        active: stage.zone === "arc"
    }


    StageDialog {
        objectName: "stageDialog"
        anchors.fill: parent
        content: stage.modal
        selected: stage.modalIndex
    }

    // The on-screen keyboard is still the one of the interface before,
    // drawn for a 1920x1080 canvas: scaled to this screen.
    Item {
        width: 1920
        height: 1080
        scale: Tokens.unit
        transformOrigin: Item.TopLeft
        KeyboardLayer {
            id: keyboardLayer
            onSound: name => stage.sound(name)
        }
    }
    // Over the screens and a question, within the safe area.
    Item {
        anchors.fill: parent
        scale: ShellSettings.safeArea / 100
        Notices {
            id: notices
            objectName: "stageNotices"
            anchors.fill: parent
            library: games
            below: worldScreen.clockFoot
            visible: !pairing.plated
            ready: stage.powered && !stage.starting && !stage.goingDown && !welcome.shown && !pairing.shown
        }
    }
    // At rest: a veil over everything, in slowly, out quickly; at once
    // with Reduce motion.
    Rectangle {
        id: veil
        objectName: "stageVeil"
        anchors.fill: parent
        color: "black"
        opacity: 0
        visible: opacity > 0
        states: State {
            name: "dimmed"
            when: stage.dimmed
            PropertyChanges { veil.opacity: 0.5 }
        }
        transitions: [
            Transition {
                to: "dimmed"
                enabled: !ShellSettings.reduceMotion
                NumberAnimation { property: "opacity"; duration: 2000; easing.type: Easing.InOutQuad }
            },
            Transition {
                from: "dimmed"
                enabled: !ShellSettings.reduceMotion
                NumberAnimation { property: "opacity"; duration: 250; easing.type: Easing.OutQuad }
            }
        ]
    }
    // The welcome, at the console's first start and after a console reset;
    // then, over it and everything else but the start-up, a controller
    // paired while nothing can drive the console (src/controllers.h).
    Welcome {
        id: welcome
        anchors.fill: parent
        wanted: stage.powered && !ShellSettings.welcomed
        covered: pairing.shown
        onSound: name => stage.sound(name)
    }
    Pairing {
        id: pairing
        anchors.fill: parent
        wanted: stage.powered && Controllers.known && Controllers.pads === 0 && Controllers.keyboards === 0
        bilingual: !ShellSettings.welcomed
        below: worldScreen.clockFoot
        onSound: name => stage.sound(name)
    }

    // The console turning on (BootLayer: MUN's short intro), over
    // everything until it hands the screen over; drawn for a 1920x1080
    // canvas, as the keyboard is.
    Item {
        width: 1920
        height: 1080
        scale: Tokens.unit
        transformOrigin: Item.TopLeft
        visible: boot.visible
        BootLayer {
            id: boot
            shown: stage.firstStart
            onFinished: {
                stage.powered = true
                stage.afterStart()
            }
        }
    }
    Rectangle {
        objectName: "stageDark"
        anchors.fill: parent
        visible: stage.goingDown
        color: "black"
    }
}

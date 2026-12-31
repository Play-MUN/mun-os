pragma ComponentBehavior: Bound
import QtQuick
import MUN.Shell

// Home on the stage: the game it stands on, as HomeGame decides it, and its
// first action. Of a game played before, Continue when a save of that copy is
// known, Play when none is; of a new one, Play and a way to all the games; of
// one with several copies here and none known to be the last, the way to Games,
// to choose. With no game, what to do about it, Universe's four covers and the
// way into it.
//
// When the last game played is not here, a line at the foot says where it
// is, as far as that is certain.
//
// A on the arc, with Home chosen, is its first action. Up goes to them when
// there is another, reached with right. `library` is the Games screen, which
// knows the games at hand and starts one; `host` the stage (openGames(),
// openUniverse(), sound(name), now).
Item {
    id: root
    required property var host
    required property var library
    // Universe's parts, for its covers.
    property var parts: []
    property bool chosen: false      // the arc is on Home, open
    property bool active: false      // the controller is here
    property int index: 0

    // What the console has is known once its services have answered, or did
    // not in a while; and not while the only games there may be are read.
    property bool waited: false
    Timer { interval: 1200; running: true; onTriggered: root.waited = true }
    HomeGame {
        id: chosenGame
        games: root.library.all
        known: root.waited || (CardClient.readerAvailable && LaunchClient.available)
        reading: CardClient.library.some(row => row.state === "reading")
    }
    readonly property string mode: chosenGame.mode
    readonly property var game: chosenGame.game

    readonly property string when: {
        const record = chosenGame.record
        if (!titled || (!record && mode === "resume"))
            return ""
        if (!record)
            return I18n.t("Not played yet", "Aún sin estrenar")
        const day = I18n.dayAndTime(record.last, host.now), total = I18n.duration(record.seconds)
        return [day !== "" ? I18n.t("Last played " + day, "Última vez, " + day) : "",
                total !== "" ? I18n.t(total + " in all", total + " en total") : ""].filter(part => part !== "").join(" · ")
    }
    // Another copy of the last game is not called the last game.
    readonly property string note: {
        const title = chosenGame.last.title || "", copy = chosenGame.namesake
        if (chosenGame.missing === "microsd")
            return copy ? I18n.t("The copy you played last is on a microSD that is not inserted.",
                                 "La copia que jugaste la última vez está en una microSD que no está puesta.")
                        : I18n.t(title + ", your last game, is on a microSD that is not inserted.",
                                 title + ", tu último juego, está en una microSD que no está puesta.")
        if (chosenGame.missing === "unknown")
            return copy ? I18n.t("The copy you played last is not available.",
                                 "La copia que jugaste la última vez no está disponible.")
                        : I18n.t(title + ", your last game, is not available.",
                                 title + ", tu último juego, no está disponible.")
        return ""
    }

    readonly property var actions: mode === "resume"
        ? [{ key: "play", label: chosenGame.saved ? I18n.t("Continue", "Continuar") : I18n.t("Play", "Jugar") }]
        : mode === "new" ? [{ key: "play", label: I18n.t("Play", "Jugar") }].concat(library.all.length < 2 ? []
            : [{ key: "games", label: I18n.t("See your " + library.all.length + " games", "Ver tus " + library.all.length + " juegos") }])
        : mode === "choose" ? [{ key: "games", label: I18n.t("Choose in Games", "Elegir en Juegos") }]
        : mode === "empty" ? [{ key: "universe", label: I18n.t("Enter Universe", "Entrar en Universo") }] : []
    onActionsChanged: index = Math.max(0, Math.min(index, actions.length - 1))
    readonly property int focused: active ? index : chosen ? 0 : -1
    readonly property string action: actions.length > 0 ? actions[Math.max(0, focused)].label : ""

    function arrive() { index = 0 }
    function enter() {
        const key = actions.length > 0 ? actions[Math.max(0, focused)].key : ""
        if (key === "play")
            library.playFromHome(game)
        else if (key === "games")
            host.openGames()
        else if (key === "universe")
            host.openUniverse()
    }
    // Up stays; down goes back to the arc.
    function move(step) { return step < 0 }
    function side(step) {
        const next = Math.max(0, Math.min(actions.length - 1, index + step))
        if (next !== index) {
            index = next
            host.sound("move")
        }
    }
    function back() { return false }

    readonly property bool titled: mode === "resume" || mode === "new" || mode === "choose"

    // The game's own world, when it has one and the player wants it whole,
    // is behind Home (Stage.qml, GameWorld), and takes the cover's place.
    // `identity`: the record it is drawn from, a medium's own or, for a game
    // of the library, one made from its row, whose `shape` is copied out
    // when it is asked for (docs/library.md). `worldShown` and `worldBare`
    // come from what draws it: some of it is there; it has nothing to draw.
    property bool worldShown: false
    property bool worldBare: false
    readonly property var shape: titled && mode !== "choose" && game && ShellSettings.shapeMode === "full" ? game.shape : null
    readonly property string shapeState: shape ? shape.state || "" : ""
    readonly property bool shapeCopied: (shapeState === "ready" || shapeState === "partial") && !!shape.path
    readonly property var identity: !shapeCopied ? ({}) : game.card ? CardClient.card
        : { state: "valid", active: true, insertion: shape.insertion, info: {}, shape: shape }
    readonly property string worldAsked: visible && shapeState === "available" && LaunchClient.available
                                         && LaunchClient.state === "idle" ? game.key : ""
    onWorldAskedChanged: if (worldAsked !== "") LaunchClient.showWorld(worldAsked)
    // While it comes, Home is laid out for it; not for longer than a while.
    readonly property bool worldComing: shapeCopied || shapeState === "available" || shapeState === "preparing"
    property bool worldLate: false
    readonly property string gameKey: game ? game.key : ""
    onGameKeyChanged: worldLate = false
    Timer {
        interval: 2500
        running: root.visible && root.worldComing && !root.worldShown
        onTriggered: root.worldLate = true
    }
    readonly property bool worldly: worldShown || (worldComing && !worldLate && !worldBare)

    // The game's cover: what the stage draws behind, blurred (`room`), and
    // beside the words when no world takes its place.
    readonly property string room: titled && game ? game.cover : ""
    readonly property string cover: worldly ? "" : room
    // How far to the right the words come, for what stands behind them.
    readonly property real reach: words.x + Math.max(title.contentWidth, line.width, buttons.width, note.contentWidth)

    Column {
        id: words
        x: Tokens.px(168)
        y: Tokens.px(root.mode === "empty" ? 190 : 318)
        width: Tokens.px(880)
        visible: root.mode !== "wait"

        Label {
            objectName: "stageHomeEyebrow"
            visible: text !== ""
            bottomPadding: Tokens.px(6)
            text: root.mode === "new" ? I18n.t("New on your MUN", "Nuevo en tu MUN") : ""
            size: 24
            weight: Tokens.semibold
            color: Tokens.origin
        }
        // Large when nothing stands beside it and it fits in a line; else
        // smaller, in two at most.
        Label {
            id: title
            objectName: "stageHomeTitle"
            readonly property bool large: root.titled && root.cover === "" && measure.width <= words.width
            width: Math.min(words.width, root.titled ? words.width : even.width)
            wrapMode: large ? Text.NoWrap : Text.WordWrap
            maximumLineCount: large ? 1 : 2
            elide: Text.ElideRight
            lineHeight: large ? 1 : 0.9
            text: root.mode === "empty" ? I18n.t("Your MUN is ready to play", "Tu MUN está lista para jugar")
                : root.titled && root.game ? root.game.title : ""
            size: large ? 92 : 64
            weight: Tokens.semibold
        }
        Row {
            id: line
            visible: root.titled
            topPadding: Tokens.px(14)
            Label {
                id: place
                objectName: "stageHomePlace"
                text: root.titled && root.game ? chosenGame.places.map(p => root.library.placeLabel(p)).join(" · ") : ""
                size: 28
                color: Tokens.origin
            }
            Label {
                objectName: "stageHomeWhen"
                width: Math.min(implicitWidth, words.width - place.width)
                elide: Text.ElideRight
                text: root.when !== "" ? " · " + root.when : ""
                size: 28
            }
        }
        Column {
            visible: root.mode === "empty"
            topPadding: Tokens.px(24)
            spacing: Tokens.px(16)
            Repeater {
                model: [I18n.t("Buy your favorite game, or insert a microSD with your games.",
                               "Compra tu juego favorito o inserta una microSD con tus juegos."),
                        I18n.t("Connect, explore or create.", "Conecta, explora o crea.")]
                Row {
                    id: step
                    required property string modelData
                    required property int index
                    spacing: Tokens.px(18)
                    Rectangle {
                        anchors.verticalCenter: parent.verticalCenter
                        width: Tokens.px(40)
                        height: width
                        radius: width / 2
                        color: "transparent"
                        border.width: Math.max(1, Tokens.px(2))
                        border.color: Tokens.line
                        Label {
                            anchors.centerIn: parent
                            text: String(step.index + 1)
                            size: 20
                            weight: Tokens.semibold
                        }
                    }
                    Label {
                        anchors.verticalCenter: parent.verticalCenter
                        width: Math.min(implicitWidth, Tokens.px(802))
                        wrapMode: Text.WordWrap
                        text: step.modelData
                        size: 27
                        weight: Tokens.light
                    }
                }
            }
        }
        Row {
            id: buttons
            topPadding: Tokens.px(38)
            spacing: Tokens.px(18)
            Repeater {
                model: root.actions
                Rectangle {
                    id: button
                    required property var modelData
                    required property int index
                    readonly property bool chosen: index === root.focused
                    // The first is the one Home is for: a button; the other,
                    // words, on a faint plate when chosen.
                    readonly property bool primary: index === 0
                    objectName: "stageHome-" + modelData.key
                    width: Math.max(Tokens.px(primary ? 220 : 0), word.implicitWidth + Tokens.px(76))
                    height: Tokens.px(60)
                    radius: height / 2
                    color: chosen && primary ? Tokens.accent : chosen ? Tokens.withAlpha(Tokens.ivory, 0.14) : "transparent"
                    border.width: Math.max(1, Tokens.px(2))
                    border.color: chosen ? Tokens.accent : primary ? Tokens.withAlpha(Tokens.line, 0.5) : "transparent"
                    Label {
                        id: word
                        anchors.centerIn: parent
                        text: button.modelData.label
                        size: button.primary ? 32 : 28
                        weight: button.primary ? Tokens.semibold : Tokens.regular
                        color: button.chosen && button.primary ? Tokens.night : Tokens.ivory
                    }
                }
            }
        }
    }
    Label {
        id: note
        objectName: "stageHomeNote"
        x: words.x
        y: Tokens.px(790)
        width: Tokens.px(1000)
        elide: Text.ElideRight
        text: root.note
        size: 22
        color: Tokens.muted
    }
    TextMetrics {
        id: measure
        font.family: Tokens.family
        font.pixelSize: Tokens.px(92)
        font.variableAxes: ({ "wght": Tokens.semibold })
        text: root.titled && root.game ? root.game.title : ""
    }
    // The narrowest that keeps the lines the title takes in its room: its
    // lines come out even, in any language.
    Label {
        id: even
        visible: false
        wrapMode: Text.WordWrap
        size: 64
        weight: Tokens.semibold
        text: root.mode === "empty" ? I18n.t("Your MUN is ready to play", "Tu MUN está lista para jugar") : ""
        width: Tokens.px(700)
        function settle() {
            width = Tokens.px(700)
            const lines = lineCount
            while (lines > 1 && width > Tokens.px(300)) {
                width -= Tokens.px(20)
                if (lineCount > lines) {
                    width += Tokens.px(20)
                    break
                }
            }
        }
        onTextChanged: Qt.callLater(settle)
        onFontChanged: Qt.callLater(settle)
    }

    // The game's cover, large.
    Item {
        visible: root.cover !== "" && root.mode !== "wait"
        x: Tokens.px(1010)
        y: Tokens.px(250)
        width: Tokens.px(790)
        height: Math.round(width * 258 / 570)
        SoftShadow {
            anchors.fill: parent
            corner: 19
            down: 30
            blur: 40
            opacity: 0.6
        }
        Image {
            objectName: "stageHomeCover"
            anchors.fill: parent
            sourceSize: Qt.size(width, height)
            asynchronous: true
            cache: false
            source: parent.visible && width > 0 ? root.cover : ""
        }
    }

    // Without games, Universe's four covers, fanned.
    Item {
        objectName: "stageHomeFan"
        visible: root.mode === "empty"
        x: Tokens.px(1051)
        y: Tokens.px(303)
        Repeater {
            model: root.parts
            Item {
                id: leaf
                required property var modelData
                required property int index
                x: Tokens.px(134 * index)
                y: Tokens.px([24, 0, 3, 29][index] || 0)
                width: Tokens.px(295)
                height: width
                rotation: -14 + 8 * index
                SoftShadow {
                    anchors.fill: parent
                    corner: 10
                    down: 8
                    blur: 24
                    opacity: 0.6
                }
                Image {
                    anchors.fill: parent
                    sourceSize: Qt.size(width, height)
                    asynchronous: true
                    antialiasing: true
                    smooth: true
                    source: root.mode === "empty" && width > 0
                            ? "image://stage/universe/" + leaf.modelData.key + "/" + Tokens.px(10) : ""
                }
                Rectangle {
                    anchors.fill: parent
                    antialiasing: true
                    radius: Tokens.px(10)
                    color: "transparent"
                    border.width: Math.max(1, Tokens.px(1))
                    border.color: Qt.rgba(1, 1, 1, 0.28)
                }
            }
        }
    }
}

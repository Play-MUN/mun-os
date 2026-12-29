pragma ComponentBehavior: Bound
import QtQuick
import MUN.Shell

// Universe on the stage: what surrounds MUN beyond the console's own games,
// still being built, as the badge beside its title says. Four covers, one
// for each part; the one in focus says at the left what it is and whether it
// is here yet, and its picture opens at the right (UniverseLight.qml). Left
// and right go over them; A does nothing (there is nothing to open yet); down
// and B return to the arc. Reached from the arc, from Games' last tile and
// from Home when there is no game.
//
// `host` is the stage (sound(name)). `shown`: Universe is the destination
// on screen; `active`: it holds the controller.
Item {
    id: root
    required property var host
    property bool shown: false
    property bool active: false
    property int index: 0

    readonly property string soon: I18n.t("Coming soon", "Próximamente")
    readonly property var parts: [
        { key: "store", colour: "#7c3346", at: 0.21, title: I18n.t("Store", "Tienda"), state: soon,
          text: I18n.t("Where you will get games for your MUN.", "Donde conseguirás juegos para tu MUN.") },
        { key: "catalog", colour: "#14596a", at: 0.4, title: I18n.t("Catalog", "Catálogo"), state: soon,
          text: I18n.t("Every MUN game, with what it brings.", "Todos los juegos de MUN, con lo que trae cada uno.") },
        { key: "create", colour: "#4a3490", at: 0.6, title: I18n.t("Create", "Crear"),
          state: I18n.t("Available now", "Ya disponible") + " · playmun.com/create",
          text: I18n.t("Make your own game with the free MUN Devkit.", "Haz tu propio juego con MUN Devkit, el kit gratuito de desarrollo.") },
        { key: "community", colour: "#2f4f7d", at: 0.79, title: I18n.t("Community", "Comunidad"), state: soon,
          text: I18n.t("MUN's players and creators, together.", "Jugadores y creadores de MUN, juntos.") }
    ]
    readonly property var part: parts[index]

    function arrive() { index = 0 }
    // Up stays; down leaves Universe, to the arc.
    function move(step) { return step < 0 }
    function side(step) {
        const next = Math.max(0, Math.min(parts.length - 1, index + step))
        if (next !== index) {
            index = next
            host.sound("move")
        }
    }
    function enter() {}
    function back() { return false }

    Label {
        objectName: "stageUniverseState"
        x: Tokens.px(167)
        y: Tokens.px(51)
        width: Tokens.px(780)
        elide: Text.ElideRight
        text: root.part.state
        size: 24
        weight: Tokens.semibold
        color: Tokens.origin
    }
    Label {
        x: Tokens.px(167)
        y: Tokens.px(86)
        width: Tokens.px(780)
        // A longer word is drawn smaller, never cut.
        fontSizeMode: Text.HorizontalFit
        minimumPixelSize: Tokens.px(48)
        elide: Text.ElideRight
        text: root.part.title
        size: 91
        weight: Tokens.semibold
    }
    Label {
        objectName: "stageUniverseText"
        x: Tokens.px(167)
        y: Tokens.px(214)
        width: Tokens.px(640)
        wrapMode: Text.WordWrap
        maximumLineCount: 3
        elide: Text.ElideRight
        text: root.part.text
        size: 32
        weight: Tokens.light
    }

    Repeater {
        model: root.parts
        Item {
            id: cover
            required property var modelData
            required property int index
            readonly property bool chosen: index === root.index
            readonly property bool focused: chosen && root.active
            objectName: "stageUniverse-" + modelData.key
            x: Tokens.px(169 + 213 * index)
            y: Tokens.px(chosen ? 358 : 376)
            width: Tokens.px(182)
            height: width
            Behavior on y {
                NumberAnimation { duration: ShellSettings.reduceMotion ? 0 : 300; easing.type: Easing.OutCubic }
            }

            SoftShadow {
                anchors.fill: parent
                down: 23
                blur: 16
                corner: 12
                opacity: 0.4
            }
            Image {
                anchors.fill: parent
                sourceSize: Qt.size(width, height)
                asynchronous: true
                source: root.shown && width > 0 ? "image://stage/universe/" + cover.modelData.key + "/" + Tokens.px(12) : ""
            }
            Rectangle {
                anchors.fill: parent
                radius: Tokens.px(12)
                color: "transparent"
                border.width: Math.max(1, Tokens.px(1.5))
                border.color: Qt.rgba(1, 1, 1, 0.16)
            }
            Rectangle {
                visible: cover.focused
                anchors.fill: parent
                anchors.margins: -Tokens.px(10)
                radius: Tokens.px(21)
                color: "transparent"
                border.width: Tokens.px(5)
                border.color: Tokens.accent
            }
            Label {
                anchors.horizontalCenter: parent.horizontalCenter
                y: parent.height + Tokens.px(17)
                width: Tokens.px(205)
                horizontalAlignment: Text.AlignHCenter
                fontSizeMode: Text.HorizontalFit
                minimumPixelSize: Tokens.px(18)
                elide: Text.ElideRight
                text: cover.modelData.title
                size: 25
                weight: cover.focused ? Tokens.semibold : 500
                color: cover.focused ? Tokens.accent : Tokens.ivory
            }
        }
    }
}

pragma ComponentBehavior: Bound
import QtQuick
import MUN.Shell

// Universe on the stage: what surrounds MUN beyond the console's own games,
// none of it here yet. A line says what the section is, and four cards say
// what each part of it will be, every one marked as coming soon. Left and
// right go over them; A does nothing (there is nothing to open yet); down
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

    readonly property var parts: [
        { key: "store", title: I18n.t("Store", "Tienda"),
          text: I18n.t("Where you will get games for your MUN.", "Donde conseguirás juegos para tu MUN.") },
        { key: "games", title: I18n.t("Games", "Juegos"),
          text: I18n.t("Every MUN game, with what it brings.", "Todos los juegos de MUN, con lo que trae cada uno.") },
        { key: "create", title: I18n.t("Create", "Crear"),
          text: I18n.t("Tools to make your own games for MUN.", "Herramientas para hacer tus propios juegos para MUN.") },
        { key: "community", title: I18n.t("Community", "Comunidad"),
          text: I18n.t("MUN's players and creators, together.", "Jugadores y creadores de MUN, juntos.") }
    ]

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
        objectName: "stageUniverseIntro"
        x: Tokens.px(160)
        y: Tokens.px(10)
        width: Tokens.px(1200)
        wrapMode: Text.WordWrap
        text: I18n.t("Universe is everything around MUN: finding games, making your own and meeting other players. We are building it.",
                     "Universo es todo lo que rodea a MUN: conseguir juegos, crear los tuyos y encontrarte con otros jugadores. Lo estamos construyendo.")
        size: 30
        weight: Tokens.light
        color: Tokens.muted
    }

    Row {
        x: Tokens.px(160)
        y: Tokens.px(150)
        spacing: Tokens.px(28)
        Repeater {
            model: root.parts
            Rectangle {
                id: card
                required property var modelData
                required property int index
                readonly property bool focused: root.active && index === root.index
                objectName: "stageUniverse-" + modelData.key
                width: Tokens.px(379)
                height: Tokens.px(300)
                // As a cover in focus (CoverTile.qml).
                scale: focused ? 1.04 : 1
                Behavior on scale {
                    NumberAnimation {
                        duration: ShellSettings.reduceMotion ? 0 : 160
                        easing.type: Easing.OutBack
                        easing.overshoot: 1.2
                    }
                }
                radius: Tokens.px(18)
                color: Tokens.withAlpha(Tokens.night, focused ? Tokens.plateFocused : Tokens.plate)
                border.width: Math.max(1, Tokens.px(focused ? 3 : 1.5))
                border.color: focused ? Tokens.accent : Tokens.withAlpha(Tokens.line, 0.5)
                Label {
                    id: name
                    x: Tokens.px(32)
                    y: Tokens.px(34)
                    width: card.width - 2 * x
                    elide: Text.ElideRight
                    text: card.modelData.title
                    size: 36
                    weight: Tokens.semibold
                    color: card.focused ? Tokens.accent : Tokens.ivory
                }
                Label {
                    x: name.x
                    y: Tokens.px(96)
                    width: name.width
                    wrapMode: Text.WordWrap
                    text: card.modelData.text
                    size: 24
                    color: Tokens.muted
                }
                Label {
                    x: name.x
                    anchors.bottom: parent.bottom
                    anchors.bottomMargin: Tokens.px(30)
                    text: I18n.t("Coming soon", "Próximamente")
                    size: 20
                    weight: Tokens.semibold
                    color: Tokens.origin
                }
            }
        }
    }
}

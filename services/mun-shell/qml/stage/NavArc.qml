pragma ComponentBehavior: Bound
import QtQuick
import MUN.Shell

// The navigation: five destinations on an arc across the bottom of the
// screen. Two of them may differ: `current`, where the controller is on the
// arc, and `opened`, the destination whose screen is shown. Moving along the
// arc moves `current` only; the stage opens it on A. While the controller is
// on the arc (`active`) a short beam of the accent under the line follows
// `current` and every icon is ivory; in the screen above, the beam is gone and
// the opened destination's icon and name are in the accent.
Item {
    id: root
    property int current: 2
    property int opened: 2
    property bool active: true
    readonly property var destinations: [
        { key: "games", icon: "nav-games", en: "Games", es: "Juegos", at: 0.25 },
        { key: "universe", icon: "nav-universe", en: "Universe", es: "Universo", at: 0.373 },
        { key: "home", icon: "nav-home", en: "Home", es: "Inicio", at: 0.5 },
        { key: "settings", icon: "nav-settings", en: "Settings", es: "Configuración", at: 0.627 },
        { key: "power", icon: "nav-power", en: "Power off", es: "Apagar", at: 0.75 }
    ]
    readonly property string currentKey: destinations[current].key
    readonly property string openedKey: destinations[opened].key
    function indexOf(key) { return destinations.findIndex(d => d.key === key) }
    // Opens `key` and puts the controller's place on it.
    function show(key) {
        current = indexOf(key)
        opened = current
    }

    function move(step) {
        const next = Math.max(0, Math.min(destinations.length - 1, current + step))
        if (next === current)
            return false
        current = next
        return true
    }

    height: Tokens.px(260)

    ArcLine {
        id: arc
        anchors.fill: parent
        peak: Tokens.px(100)
        drop: Tokens.px(92)
        thickness: Math.max(1.5, 2.5 * Tokens.unit)
        line: Tokens.withAlpha(Tokens.line, 0.85)
        lit: root.active ? Tokens.accent : "transparent"
        litAt: root.width * root.destinations[root.current].at
        litReach: Tokens.px(110)
        Behavior on litAt { NumberAnimation { duration: 180; easing.type: Easing.OutCubic } }
    }

    Repeater {
        model: root.destinations
        Item {
            id: node
            required property var modelData
            required property int index
            readonly property bool chosen: index === (root.active ? root.current : root.opened)
            readonly property color colour: !root.active && index === root.opened ? Tokens.accent : Tokens.ivory
            readonly property real centre: root.width * modelData.at
            objectName: "stageNav-" + modelData.key

            x: Math.round(centre)
            // Follows the arc's own formula; the dependency on the width
            // makes the binding run again when the screen's size is known.
            y: Math.round(root.width > 0 ? arc.yAt(centre) : 0)

            Rectangle {
                anchors.centerIn: parent
                width: Tokens.px(44)
                height: width
                radius: width / 2
                color: Tokens.night
                border.width: Math.max(1, Tokens.px(2))
                border.color: node.colour
            }
            Icon {
                anchors.centerIn: parent
                name: node.modelData.icon
                colour: node.colour
                size: 26
            }
            Label {
                anchors.horizontalCenter: parent.horizontalCenter
                y: Tokens.px(32)
                text: I18n.t(node.modelData.en, node.modelData.es)
                size: 20
                weight: node.chosen ? Tokens.semibold : Tokens.regular
                color: node.colour
            }
        }
    }
}

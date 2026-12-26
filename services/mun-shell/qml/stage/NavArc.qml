pragma ComponentBehavior: Bound
import QtQuick
import MUN.Shell

// The navigation: five destinations on an arc across the bottom of the
// screen, and Restart, smaller, right beside Power off (`beside`). Restart is
// out of sight until the controller comes near: faint from Settings, clearer
// from Power off, and whole, with its name, only under the controller, the one
// place where A asks for it. Two destinations may differ: `current`, where the
// controller is on the arc, and `opened`, the one whose screen is shown. Moving
// along the arc moves `current` only; the stage opens it on A. While the controller is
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
        { key: "power", icon: "nav-power", en: "Power off", es: "Apagar", at: 0.75 },
        { key: "restart", icon: "restart", en: "Restart", es: "Reiniciar", at: 0.7802, beside: true }
    ]
    // How much of the one `beside` shows with the controller on it, one step
    // before it and two; none from farther away.
    readonly property var approach: [1, 0.6, 0.3]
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

    component Fade: NumberAnimation {
        duration: ShellSettings.reduceMotion ? 0 : 260
        easing.type: Easing.InOutQuad
    }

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
        id: nodes
        model: root.destinations
        Item {
            id: node
            required property var modelData
            required property int index
            readonly property bool chosen: index === (root.active ? root.current : root.opened)
            readonly property bool beside: !!modelData.beside
            readonly property color colour: !root.active && index === root.opened ? Tokens.accent : Tokens.ivory
            // Where this destination's name ends, for the one beside it.
            readonly property real nameEnd: x + name.x + name.width
            readonly property var before: beside ? nodes.itemAt(index - 1) : null
            readonly property real centre: root.width * modelData.at
            objectName: "stageNav-" + modelData.key

            opacity: !beside ? 1 : root.active ? root.approach[index - root.current] ?? 0 : 0
            visible: opacity > 0
            Behavior on opacity { Fade {} }

            x: Math.round(centre)
            // Follows the arc's own formula; the dependency on the width
            // makes the binding run again when the screen's size is known.
            y: Math.round(root.width > 0 ? arc.yAt(centre) : 0)

            Rectangle {
                anchors.centerIn: parent
                width: Tokens.px(node.beside ? 30 : 44)
                height: width
                radius: width / 2
                color: Tokens.night
                border.width: Math.max(1, Tokens.px(node.beside ? 1.5 : 2))
                border.color: node.colour
            }
            Icon {
                anchors.centerIn: parent
                name: node.modelData.icon
                colour: node.colour
                size: node.beside ? 18 : 26
            }
            Label {
                id: name
                // Beside another the name starts at the node, or after the
                // other's when that one is long.
                x: node.beside ? Math.max(-Tokens.px(8), (node.before ? node.before.nameEnd : 0) + Tokens.px(16) - node.x)
                               : -Math.round(width / 2)
                y: Tokens.px(node.beside ? 26.5 : 32)
                opacity: !node.beside || node.chosen ? 1 : 0
                Behavior on opacity { Fade {} }
                text: I18n.t(node.modelData.en, node.modelData.es)
                size: 20
                weight: node.chosen ? Tokens.semibold : Tokens.regular
                color: node.colour
            }
        }
    }
}

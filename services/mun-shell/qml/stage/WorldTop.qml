import QtQuick
import MUN.Shell

// The top of a game's pre-screen, as MUN Shape's layout draws it over the
// game's world: MUN's mark over the row's left end, the time large in the
// middle with tonight's moon, the moon's name and the network under it,
// and the game's name over the row's right end. The words take the game's
// own colour and stand on its glass (WorldGlass), as the row's do, so that
// they read over any world, still or moving.
Item {
    id: root
    // The stage's top bar: the time, the network and the moon are kept there.
    property var bar
    property string title
    property real rowLeft
    property real rowRight

    readonly property real phase: bar ? bar.moonPhase(bar.now) : 0
    // Where the time's glass ends: a notice stands under it.
    readonly property real clockFoot: middle.y + middle.height + Tokens.px(clockGlass.along)

    WorldGlass {
        objectName: "stageWorldMarkGlass"
        around: mark
        across: 30
        along: 22
    }
    Icon {
        id: mark
        objectName: "stageWorldMark"
        x: Math.round(root.rowLeft)
        y: Tokens.px(112)
        name: "mun-wordmark"
        size: 18
        colour: Shape.text
    }

    WorldGlass {
        id: clockGlass
        objectName: "stageWorldClockGlass"
        around: middle
        across: 44
        along: 12
    }
    Item {
        id: middle
        x: Math.round((parent.width - width) / 2)
        y: Tokens.px(100)
        width: Math.max(time.width, status.width)
        height: status.y + status.height
        Row {
            id: time
            anchors.horizontalCenter: parent.horizontalCenter
            spacing: Tokens.px(22)
            Image {
                readonly property int pixels: Tokens.px(36)
                width: pixels
                height: pixels
                sourceSize.height: pixels
                source: pixels > 0 ? "image://stage/moon/" + Math.round(root.phase * 1000) : ""
                anchors.verticalCenter: parent.verticalCenter
            }
            Label {
                objectName: "stageWorldClock"
                text: root.bar ? I18n.clock(root.bar.now, ShellSettings.clockFormat) : ""
                size: 66
                weight: Tokens.semibold
                tracking: 0.02
                color: Shape.text
                anchors.verticalCenter: parent.verticalCenter
            }
        }
        Label {
            id: status
            anchors.horizontalCenter: parent.horizontalCenter
            y: Tokens.px(96)
            text: I18n.moonName(root.phase) + " · "
                  + (root.bar && root.bar.online ? I18n.t("Online", "Conectada") : I18n.t("Offline", "Sin conexión"))
            size: 22
            weight: 500
            tracking: 0.04
            color: Shape.text
        }
    }

    WorldGlass {
        objectName: "stageWorldNameGlass"
        around: name
        across: 30
        along: 14
    }
    Label {
        id: name
        objectName: "stageWorldName"
        // Up to the clock's glass, with a gap: a longer name ends in an ellipsis.
        readonly property real room: root.rowRight - (middle.x + middle.width) - Tokens.px(44 + 30 + 24)
        x: Math.round(root.rowRight - width)
        y: Tokens.px(98)
        width: Math.min(implicitWidth, Tokens.px(640), room)
        elide: Text.ElideRight
        text: root.title
        size: 36
        weight: 800
        color: Shape.text
    }
}

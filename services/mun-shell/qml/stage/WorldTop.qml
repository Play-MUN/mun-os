import QtQuick
import MUN.Shell

// The top of a game's pre-screen, as MUN Shape's layout draws it over the
// game's world: MUN's mark over the row's left end, the time large in the
// middle with tonight's moon, the moon's name and the network under it,
// and the game's name over the row's right end. Light words with a close
// dark shade under them, so that they read on bright water as on night.
Item {
    id: root
    // The stage's top bar: the time, the network and the moon are kept there.
    property var bar
    property string title
    property real rowLeft
    property real rowRight

    component Shaded: Item {
        id: shaded
        property alias text: front.text
        property real size: 24
        property int weight: Tokens.regular
        property real tracking: 0
        implicitWidth: front.implicitWidth
        implicitHeight: front.implicitHeight
        Label {
            y: Tokens.px(2)
            text: front.text
            size: shaded.size
            weight: shaded.weight
            tracking: shaded.tracking
            color: Qt.rgba(2 / 255, 32 / 255, 46 / 255, 0.55)
        }
        Label {
            id: front
            size: shaded.size
            weight: shaded.weight
            tracking: shaded.tracking
        }
    }

    readonly property real phase: bar ? bar.moonPhase(bar.now) : 0

    Icon {
        objectName: "stageWorldMark"
        x: Math.round(root.rowLeft)
        y: Tokens.px(112)
        name: "mun-wordmark"
        size: 18
    }
    Row {
        anchors.horizontalCenter: parent.horizontalCenter
        y: Tokens.px(100)
        spacing: Tokens.px(22)
        Image {
            readonly property int pixels: Tokens.px(36)
            width: pixels
            height: pixels
            sourceSize.height: pixels
            source: pixels > 0 ? "image://stage/moon/" + Math.round(root.phase * 1000) : ""
            anchors.verticalCenter: parent.verticalCenter
        }
        Shaded {
            objectName: "stageWorldClock"
            text: root.bar ? I18n.clock(root.bar.now, ShellSettings.clockFormat) : ""
            size: 66
            weight: Tokens.semibold
            tracking: 0.02
            anchors.verticalCenter: parent.verticalCenter
        }
    }
    Shaded {
        anchors.horizontalCenter: parent.horizontalCenter
        y: Tokens.px(196)
        text: I18n.moonName(root.phase) + " · "
              + (root.bar && root.bar.online ? I18n.t("Online", "Conectada") : I18n.t("Offline", "Sin conexión"))
        size: 22
        weight: 500
        tracking: 0.04
    }
    Shaded {
        objectName: "stageWorldTitle"
        x: Math.round(root.rowRight - Math.min(width, Tokens.px(640)))
        y: Tokens.px(98)
        width: Math.min(implicitWidth, Tokens.px(640))
        clip: true
        text: root.title
        size: 36
        weight: 800
    }
}

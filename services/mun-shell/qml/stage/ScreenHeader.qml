import QtQuick
import MUN.Shell

// A screen's title: wide capitals, a badge beside them when the screen has
// something to say of itself, and a line to the right edge; `fading`: the
// line goes out before it, where a picture opens beside the title.
Item {
    id: root
    property string title
    property string badge
    property bool fading: false
    height: Tokens.px(60)

    Label {
        id: heading
        text: root.title.toUpperCase()
        size: 40
        weight: Tokens.light
        tracking: 0.32
        anchors.verticalCenter: parent.verticalCenter
    }
    Rectangle {
        id: plate
        visible: root.badge !== ""
        anchors.left: heading.right
        anchors.leftMargin: Tokens.px(10)
        anchors.verticalCenter: parent.verticalCenter
        width: word.implicitWidth + Tokens.px(32)
        height: word.implicitHeight + Tokens.px(8)
        radius: height / 2
        color: "transparent"
        border.width: Math.max(1, Tokens.px(1.5))
        border.color: Tokens.accent
        Label {
            id: word
            objectName: "stageHeaderBadge"
            anchors.centerIn: parent
            text: root.badge
            size: 22
            weight: Tokens.semibold
            color: Tokens.accent
        }
    }
    Rectangle {
        anchors.verticalCenter: parent.verticalCenter
        x: root.badge !== "" ? plate.x + plate.width + Tokens.px(25) : heading.width + Tokens.px(16)
        width: Math.max(0, root.width - x)
        height: Math.max(1, Tokens.px(1.5))
        gradient: Gradient {
            orientation: Gradient.Horizontal
            GradientStop { position: 0.0; color: Tokens.line }
            GradientStop { position: 0.6; color: Tokens.line }
            GradientStop { position: 1.0; color: Tokens.withAlpha(Tokens.line, root.fading ? 0 : 1) }
        }
    }
}

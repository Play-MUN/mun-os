import QtQuick
import MUN.Shell

// A screen's title: wide capitals and a line to the right edge.
Item {
    id: root
    property string title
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
        anchors.left: heading.right
        anchors.leftMargin: Tokens.px(16)
        anchors.right: parent.right
        anchors.verticalCenter: parent.verticalCenter
        height: Math.max(1, Tokens.px(1.5))
        color: Tokens.line
    }
}

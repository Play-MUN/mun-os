pragma ComponentBehavior: Bound
import QtQuick
import MUN.Shell

// What the controller's buttons do here: a list of { button, text }, the
// button by its letter, or "sides" for left and right.
Row {
    id: root
    property var hints: []
    spacing: Tokens.px(30)

    Repeater {
        model: root.hints
        Row {
            id: hint
            required property var modelData
            readonly property bool sides: modelData.button === "sides"
            spacing: Tokens.px(12)
            Rectangle {
                width: Tokens.px(hint.sides ? 52 : 28)
                height: Tokens.px(28)
                radius: height / 2
                color: "transparent"
                border.width: Math.max(1, Tokens.px(1.5))
                border.color: Tokens.ivory
                anchors.verticalCenter: parent.verticalCenter
                Label {
                    visible: !hint.sides
                    anchors.centerIn: parent
                    text: hint.modelData.button
                    size: 16
                }
                Row {
                    visible: hint.sides
                    anchors.centerIn: parent
                    spacing: Tokens.px(5)
                    Icon { name: "row-play"; size: 16; mirror: true }
                    Icon { name: "row-play"; size: 16 }
                }
            }
            Label {
                text: hint.modelData.text
                size: 21
                anchors.verticalCenter: parent.verticalCenter
            }
        }
    }
}

pragma ComponentBehavior: Bound
import QtQuick
import MUN.Shell

// What the controller's buttons do here: a list of { button, text }.
Row {
    id: root
    property var hints: []
    spacing: Tokens.px(30)

    Repeater {
        model: root.hints
        Row {
            id: hint
            required property var modelData
            spacing: Tokens.px(12)
            Rectangle {
                width: Tokens.px(28)
                height: width
                radius: width / 2
                color: "transparent"
                border.width: Math.max(1, Tokens.px(1.5))
                border.color: Tokens.ivory
                anchors.verticalCenter: parent.verticalCenter
                Label {
                    anchors.centerIn: parent
                    text: hint.modelData.button
                    size: 16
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

pragma ComponentBehavior: Bound
import QtQuick
import MUN.Shell

// The game's own row at the foot of its pre-screen, as MUN Shape's layout
// draws it: Play, the options the game declares (docs/game-cards.md), and
// Eject safely for a medium in the reader, one pill each, centred. The pill
// in focus is lit in cream with dark words; the others are glass in the
// world's plate colour. A word the focused action carries (busy,
// unavailable, ejecting) stands over the row.
Item {
    id: root
    property var actions: []       // [{ key, label, value, icon }]
    property int index: 0
    // The row's ends, for what stands over them (WorldTop): at least the
    // width of a full row (Play, three options and Eject: 1,374 at 1080p, as
    // the layout was drawn), so that a short row does not crowd the top.
    readonly property real rowLeft: Math.min(pills.x, Math.round(width / 2 - Tokens.px(687)))
    readonly property real rowRight: Math.max(pills.x + pills.width, Math.round(width / 2 + Tokens.px(687)))

    Label {
        objectName: "stageWorldNote"
        readonly property var focused: root.actions[root.index]
        anchors.horizontalCenter: parent.horizontalCenter
        y: Tokens.px(818)
        visible: text !== ""
        text: focused ? focused.value || "" : ""
        size: 22
        weight: Tokens.semibold
        color: Shape.text
    }
    Row {
        id: pills
        objectName: "stageWorldRow"
        x: Math.round((root.width - width) / 2)
        y: Tokens.px(878)
        spacing: Tokens.px(20)
        Repeater {
            model: root.actions
            Item {
                id: pill
                required property var modelData
                required property int index
                readonly property bool focused: index === root.index
                width: words.width + Tokens.px(60)
                height: Tokens.px(62)
                scale: focused ? 1.05 : 1
                Behavior on scale { NumberAnimation { duration: 240; easing.type: Easing.OutBack } }
                // Glass: the world's plate, a faint edge and a highlight at the top.
                Rectangle {
                    anchors.fill: parent
                    visible: !pill.focused
                    radius: height / 2
                    color: Qt.rgba(Shape.plate.r, Shape.plate.g, Shape.plate.b, 0.74)
                    border.width: Math.max(1, Tokens.px(1))
                    border.color: Qt.rgba(1, 1, 1, 0.16)
                    Rectangle {
                        anchors.fill: parent
                        anchors.margins: Math.max(1, Tokens.px(1))
                        radius: height / 2
                        gradient: Gradient {
                            GradientStop { position: 0; color: Qt.rgba(1, 1, 1, 0.12) }
                            GradientStop { position: 0.5; color: Qt.rgba(1, 1, 1, 0.02) }
                            GradientStop { position: 1; color: Qt.rgba(1, 1, 1, 0) }
                        }
                    }
                }
                // Lit: cream, ringed with white.
                Rectangle {
                    anchors.fill: parent
                    anchors.margins: -Tokens.px(2)
                    visible: pill.focused
                    radius: height / 2
                    color: Qt.rgba(1, 1, 1, 0.5)
                    Rectangle {
                        anchors.fill: parent
                        anchors.margins: Tokens.px(2)
                        radius: height / 2
                        gradient: Gradient {
                            GradientStop { position: 0; color: "#fbf3e3" }
                            GradientStop { position: 1; color: "#ecdfc4" }
                        }
                    }
                }
                Row {
                    id: words
                    anchors.centerIn: parent
                    spacing: Tokens.px(22)
                    Icon {
                        visible: name !== ""
                        name: pill.modelData.icon ? "row-" + pill.modelData.icon : ""
                        size: 34
                        colour: pill.focused ? "#121212" : Shape.text
                        anchors.verticalCenter: parent.verticalCenter
                    }
                    Label {
                        text: pill.modelData.label
                        size: 28
                        weight: pill.focused ? 800 : 700
                        color: pill.focused ? "#121212" : Shape.text
                        anchors.verticalCenter: parent.verticalCenter
                    }
                }
            }
        }
    }
}

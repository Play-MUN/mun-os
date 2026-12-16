pragma ComponentBehavior: Bound
import QtQuick
import MUN.Shell

// A question or a notice over the stage: a title, a text (a string, or a
// function when it changes while shown), lines of facts and the answers,
// one of them chosen. A question that brings an icon (turning off) is a
// moment of its own: a plate centred on the dimmed stage, lit from below as
// the horizon lights the stage, with the icon in the accent, the title and
// the text centred, and the answers side by side as the game's panel draws
// its own (WorldPanel): the first a button, filled with the accent when
// chosen; the others words, on a faint plate when chosen.
Rectangle {
    id: root
    property var content: null
    property int selected: 0
    readonly property var actions: content ? content.actions || [] : []
    readonly property bool moment: content !== null && !!content.icon

    visible: content !== null
    color: Tokens.withAlpha("#04080E", 0.86)

    Rectangle {
        visible: !root.moment
        anchors.centerIn: parent
        width: Tokens.px(820)
        height: body.height + Tokens.px(80)
        radius: Tokens.px(18)
        color: Tokens.night
        border.width: 1
        border.color: Tokens.withAlpha(Tokens.line, 0.4)

        Column {
            id: body
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.margins: Tokens.px(40)
            y: Tokens.px(40)
            spacing: Tokens.px(16)

            Label {
                objectName: "stageDialogTitle"
                width: parent.width
                wrapMode: Text.WordWrap
                text: root.content ? root.content.title || "" : ""
                size: 34
                weight: Tokens.semibold
            }
            Label {
                width: parent.width
                wrapMode: Text.WordWrap
                visible: text !== ""
                text: {
                    const line = root.content ? root.content.text : ""
                    return typeof line === "function" ? line() : line || ""
                }
                size: 24
                color: Tokens.muted
            }
            Repeater {
                model: root.content ? root.content.facts || [] : []
                Label {
                    required property string modelData
                    width: body.width
                    wrapMode: Text.WordWrap
                    text: modelData
                    size: 21
                    color: Tokens.muted
                }
            }
            Item { width: 1; height: Tokens.px(4) }
            Repeater {
                model: root.actions
                SettingRow {
                    required property var modelData
                    required property int index
                    width: body.width
                    option: ({ kind: "plain", label: modelData.label, value: modelData.value || "" })
                    selected: index === root.selected
                }
            }
        }
    }

    Rectangle {
        id: plate
        visible: root.moment
        anchors.centerIn: parent
        width: Math.max(Tokens.px(760), moment.width + Tokens.px(120))
        height: moment.height + Tokens.px(104)
        radius: Tokens.px(22)
        color: Tokens.withAlpha(Tokens.night, Tokens.plateFocused)
        border.width: 1
        border.color: Tokens.withAlpha(Tokens.ivory, 0.08)
        // The horizon's light along its lower edge, strongest in the middle.
        Rectangle {
            anchors.bottom: parent.bottom
            anchors.horizontalCenter: parent.horizontalCenter
            width: parent.width - 2 * plate.radius
            height: Math.max(1, Tokens.px(2))
            gradient: Gradient {
                orientation: Gradient.Horizontal
                GradientStop { position: 0.0; color: Tokens.withAlpha(Tokens.accent, 0) }
                GradientStop { position: 0.5; color: Tokens.withAlpha(Tokens.accent, 0.9) }
                GradientStop { position: 1.0; color: Tokens.withAlpha(Tokens.accent, 0) }
            }
        }

        Column {
            id: moment
            anchors.centerIn: parent
            spacing: Tokens.px(18)

            Icon {
                anchors.horizontalCenter: parent.horizontalCenter
                name: root.content && root.content.icon ? root.content.icon : ""
                colour: Tokens.accent
                size: 48
            }
            Label {
                objectName: "stageMomentTitle"
                anchors.horizontalCenter: parent.horizontalCenter
                text: root.moment ? root.content.title || "" : ""
                size: 42
                weight: Tokens.semibold
            }
            Label {
                anchors.horizontalCenter: parent.horizontalCenter
                visible: text !== ""
                text: {
                    const line = root.moment ? root.content.text : ""
                    return typeof line === "function" ? line() : line || ""
                }
                size: 26
                color: Tokens.muted
            }
            Item { width: 1; height: Tokens.px(10) }
            Row {
                anchors.horizontalCenter: parent.horizontalCenter
                spacing: Tokens.px(20)
                Repeater {
                    model: root.moment ? root.actions : []
                    Rectangle {
                        id: answer
                        required property var modelData
                        required property int index
                        readonly property bool chosen: index === root.selected
                        readonly property bool primary: index === 0
                        width: Math.max(Tokens.px(220), word.implicitWidth + Tokens.px(72))
                        height: Tokens.px(primary ? 60 : 56)
                        anchors.verticalCenter: parent.verticalCenter
                        radius: height / 2
                        color: chosen && primary ? Tokens.accent : chosen ? Tokens.withAlpha(Tokens.ivory, 0.14) : "transparent"
                        border.width: Math.max(1, Tokens.px(2))
                        border.color: chosen ? Tokens.accent : primary ? Tokens.withAlpha(Tokens.line, 0.5) : "transparent"
                        Label {
                            id: word
                            anchors.centerIn: parent
                            text: answer.modelData.label
                            size: answer.primary ? 32 : 28
                            weight: answer.primary ? Tokens.semibold : Tokens.regular
                            color: answer.chosen && answer.primary ? Tokens.night : Tokens.ivory
                        }
                    }
                }
            }
        }
    }
}

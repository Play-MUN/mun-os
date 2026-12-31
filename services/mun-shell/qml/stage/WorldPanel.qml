pragma ComponentBehavior: Bound
import QtQuick
import MUN.Shell

// What is read and used in a game's world: its title, where it is kept,
// and what can be done there. Over a world the game draws, the words stand
// on a plate of the night's colour; a game that draws none shows its cover.
Item {
    id: root
    property string title
    property string origin
    property string note           // a line under them, or ""
    property string cover          // image://stage/cover/... or ""
    property var actions: []       // [{ key, label, value }]
    property int index: 0
    property bool overWorld: false

    Rectangle {
        visible: root.overWorld
        x: Tokens.px(120)
        y: words.y - Tokens.px(36)
        width: Math.max(Tokens.px(560), words.width + Tokens.px(96))
        height: words.height + Tokens.px(72)
        radius: Tokens.px(18)
        color: Tokens.withAlpha(Tokens.night, Tokens.plate)
    }
    Column {
        id: words
        x: Tokens.px(168)
        y: Tokens.px(360)
        spacing: Tokens.px(14)
        // Large when it goes in its room; otherwise smaller, in two lines at
        // most, as on Home.
        Label {
            objectName: "stageWorldTitle"
            readonly property real room: Tokens.px(root.cover !== "" && !root.overWorld ? 760 : 1200)
            readonly property bool large: measure.width <= room
            visible: text !== ""
            width: large ? Math.min(implicitWidth, room) : room
            wrapMode: large ? Text.NoWrap : Text.WordWrap
            maximumLineCount: large ? 1 : 2
            elide: Text.ElideRight
            lineHeight: large ? 1 : 0.9
            text: root.title
            size: large ? 84 : 64
            weight: Tokens.semibold
        }
        Label {
            visible: text !== ""
            text: root.origin
            size: 28
            color: Tokens.origin
        }
        Label {
            visible: text !== ""
            width: Tokens.px(760)
            wrapMode: Text.WordWrap
            text: root.note
            size: 30
            weight: Tokens.light
            color: Tokens.muted
        }
        Item { width: 1; height: Tokens.px(20) }
        Repeater {
            model: root.actions
            Rectangle {
                id: action
                required property var modelData
                required property int index
                readonly property bool chosen: index === root.index
                // The first action is the one the world is entered for: a
                // button with its word in the middle; the others are words.
                readonly property bool primary: index === 0
                width: Math.max(Tokens.px(primary ? 220 : 0), row.width + Tokens.px(64))
                height: Tokens.px(primary ? 60 : 56)
                radius: height / 2
                color: chosen && primary ? Tokens.accent : chosen ? Tokens.withAlpha(Tokens.ivory, 0.14) : "transparent"
                border.width: Math.max(1, Tokens.px(2))
                border.color: chosen ? Tokens.accent : primary ? Tokens.withAlpha(Tokens.line, 0.5) : "transparent"
                Row {
                    id: row
                    x: action.primary ? Math.round((action.width - width) / 2) : Tokens.px(32)
                    anchors.verticalCenter: parent.verticalCenter
                    spacing: Tokens.px(16)
                    Label {
                        id: name
                        text: action.modelData.label
                        size: action.primary ? 32 : 28
                        weight: action.primary ? Tokens.semibold : Tokens.regular
                        color: action.chosen && action.primary ? Tokens.night : Tokens.ivory
                    }
                    Label {
                        visible: text !== ""
                        anchors.baseline: name.baseline
                        text: action.modelData.value || ""
                        size: 24
                        color: action.chosen && action.primary ? Tokens.night : Tokens.muted
                    }
                }
            }
        }
    }
    TextMetrics {
        id: measure
        font.family: Tokens.family
        font.pixelSize: Tokens.px(84)
        font.variableAxes: ({ "wght": Tokens.semibold })
        text: root.title
    }
    // A game without a world of its own: its cover, large, on the stage.
    Image {
        objectName: "stageWorldCover"
        visible: !root.overWorld && root.cover !== ""
        x: Tokens.px(1010)
        y: Tokens.px(250)
        width: Tokens.px(790)
        height: Math.round(width * 258 / 570)
        sourceSize: Qt.size(width, height)
        asynchronous: true
        cache: false
        source: visible && width > 0 ? root.cover : ""
    }
}

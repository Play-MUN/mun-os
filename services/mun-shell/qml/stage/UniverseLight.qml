pragma ComponentBehavior: Bound
import QtQuick
import MUN.Shell

// What Universe adds behind the stage's words: the light of the colour of
// the part in focus over the sky, and that part's picture, large, opening at
// the right. It is of the stage, like the landscape: it fills the screen,
// whatever the safe area. Moving to another part turns one into the other;
// nothing moves by itself. Home without games borrows the light alone.
Item {
    id: root
    // [{ key, colour, at }]: a picture's name, its colour and where across
    // the screen (0..1) its light is centred.
    property var parts: []
    property int index: 0
    property bool shown: false
    property bool pictured: true

    readonly property int change: ShellSettings.reduceMotion ? 0 : 1

    opacity: shown ? 1 : 0
    visible: opacity > 0
    Behavior on opacity { NumberAnimation { duration: 340 * root.change } }

    Repeater {
        model: root.parts
        Item {
            id: part
            required property var modelData
            required property int index
            readonly property bool chosen: index === root.index
            anchors.fill: parent

            // A gradient: made small and stretched, it is the same.
            Image {
                anchors.fill: parent
                sourceSize: Qt.size(480, 270)
                source: root.visible ? "image://stage/tint/" + Tokens.hex(Qt.color(part.modelData.colour)) + "/"
                                       + Math.round(part.modelData.at * 1000) : ""
                opacity: part.chosen ? 1 : 0
                Behavior on opacity { NumberAnimation { duration: 340 * root.change } }
            }
            // All four are ready while Universe is shown: moving over the
            // parts decodes nothing.
            Image {
                objectName: "stageScene-" + part.modelData.key
                anchors.right: parent.right
                y: Tokens.px(66)
                width: Tokens.px(870)
                height: width
                sourceSize: Qt.size(width, height)
                asynchronous: true
                cache: false
                source: root.visible && root.pictured && width > 0 ? "image://stage/scene/" + part.modelData.key : ""
                opacity: part.chosen && status === Image.Ready ? 1 : 0
                visible: opacity > 0
                Behavior on opacity { NumberAnimation { duration: 480 * root.change } }
            }
        }
    }
}

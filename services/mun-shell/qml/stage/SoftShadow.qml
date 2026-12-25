import QtQuick
import MUN.Shell

// The soft shadow of a rounded box, drawn under it: an Item the size of the
// box, `corner` its corners' radius, `down` how far below it falls and
// `blur` how soft it is, all in design units.
Item {
    id: root
    property real corner: 0
    property real down: 0
    property real blur: 16

    readonly property int soft: Tokens.px(blur)
    Image {
        anchors.fill: parent
        anchors.margins: -3 * root.soft
        anchors.topMargin: Tokens.px(root.down) - 3 * root.soft
        anchors.bottomMargin: -Tokens.px(root.down) - 3 * root.soft
        sourceSize: Qt.size(width, height)
        asynchronous: true
        source: root.width > 0 && root.height > 0 ? "image://stage/shadow/" + root.soft + "/" + Tokens.px(root.corner) : ""
    }
}

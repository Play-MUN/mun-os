import QtQuick
import MUN.Shell

// One icon of the atlas, in one colour. `size` is its height in design
// units; the width follows the icon's shape. A change of colour is a new
// picture, so colours are switched, not animated.
Image {
    id: root
    property string name
    property color colour: Tokens.ivory
    property real size: 24

    readonly property int pixels: Tokens.px(size)
    height: pixels
    width: implicitWidth
    sourceSize.height: pixels
    source: name === "" || pixels <= 0 ? "" : "image://stage/icon/" + name + "/" + Tokens.hex(colour)
}

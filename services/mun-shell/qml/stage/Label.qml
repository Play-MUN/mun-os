import QtQuick
import MUN.Shell

// Text in the interface's typeface. `size` is in design units; `tracking`
// is letter spacing in em.
Text {
    id: root
    property real size: 24
    property int weight: Tokens.regular
    property real tracking: 0

    textFormat: Text.PlainText
    color: Tokens.ivory
    font.family: Tokens.family
    font.pixelSize: Tokens.px(size)
    font.variableAxes: ({ "wght": root.weight })
    font.letterSpacing: tracking * Tokens.px(size)
}

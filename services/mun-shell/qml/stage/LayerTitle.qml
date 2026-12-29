pragma ComponentBehavior: Bound
import QtQuick
import MUN.Shell

// The words a layer over the whole screen opens with (the welcome, a
// controller to connect), centred: the first of `texts` large, the others,
// the same in other languages, under it. Long ones wrap.
Column {
    id: root
    property var texts: []
    spacing: Tokens.px(4)
    Repeater {
        model: root.texts
        Label {
            required property string modelData
            required property int index
            width: root.width
            horizontalAlignment: Text.AlignHCenter
            wrapMode: Text.WordWrap
            lineHeight: 0.88
            text: modelData
            size: index === 0 ? 72 : 38
            weight: index === 0 ? Tokens.semibold : Tokens.regular
            color: index === 0 ? Tokens.ivory : Tokens.muted
        }
    }
}

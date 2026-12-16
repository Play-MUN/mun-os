import QtQuick
import MUN.Shell

// A game in the grid: its cover, its title and where it is kept. The one in
// focus grows a little (animated), its title heavier and marked with the accent.
Item {
    id: root
    property string title
    property string origin
    // An image://stage/cover/... source, or "" for a game without a cover.
    property string cover
    property bool selected: false

    readonly property int artHeight: Math.round(width * 258 / 570)
    height: artHeight + Tokens.px(92)

    Item {
        id: frame
        width: root.width
        height: root.artHeight
        // The cover in focus grows a little, quickly and with a slight
        // overshoot as it settles; at once with Reduce motion.
        scale: root.selected ? 1.04 : 1
        Behavior on scale {
            NumberAnimation {
                duration: ShellSettings.reduceMotion ? 0 : 160
                easing.type: Easing.OutBack
                easing.overshoot: 1.2
            }
        }

        Rectangle {
            anchors.fill: parent
            radius: Math.round(parent.height * 14 / 258)
            color: Tokens.withAlpha(Tokens.ivory, 0.07)
            visible: art.status !== Image.Ready
            Label {
                anchors.centerIn: parent
                width: parent.width - Tokens.px(60)
                horizontalAlignment: Text.AlignHCenter
                elide: Text.ElideRight
                text: root.title
                size: 30
                weight: Tokens.light
                color: Tokens.muted
            }
        }
        Image {
            id: art
            anchors.fill: parent
            // Decoded off the interface's thread, at the size it is shown.
            asynchronous: true
            sourceSize: Qt.size(width, height)
            source: root.cover !== "" && width > 0 ? root.cover : ""
        }
    }

    Rectangle {
        visible: root.selected
        x: Tokens.px(16)
        anchors.verticalCenter: name.verticalCenter
        width: Tokens.px(8)
        height: Tokens.px(32)
        radius: width / 2
        color: Tokens.accent
    }
    Label {
        id: name
        x: Tokens.px(root.selected ? 40 : 26)
        y: root.artHeight + Tokens.px(10)
        width: root.width - x - Tokens.px(16)
        elide: Text.ElideRight
        text: root.title
        size: root.selected ? 33 : 31
        weight: root.selected ? Tokens.semibold : Tokens.regular
    }
    Label {
        x: name.x
        y: root.artHeight + Tokens.px(52)
        width: name.width
        elide: Text.ElideRight
        text: root.origin
        size: 23
        color: root.selected ? Tokens.ivory : Tokens.origin
    }
}

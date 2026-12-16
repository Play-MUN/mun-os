import QtQuick
import MUN.Shell

// One row of a settings list: a heading, or an option with its value. An
// option that can be changed says how: a choice shows it turns both ways,
// an action that it opens.
Item {
    id: root
    required property var option
    property bool selected: false

    readonly property bool heading: option.kind === "head"
    readonly property bool passive: option.kind === "info"

    height: Tokens.px(heading ? 52 : 72)

    Label {
        visible: root.heading
        anchors.left: parent.left
        anchors.leftMargin: Tokens.px(28)
        anchors.bottom: parent.bottom
        anchors.bottomMargin: Tokens.px(8)
        text: root.heading ? root.option.label.toUpperCase() : ""
        size: 18
        tracking: 0.14
        color: Tokens.muted
    }

    // The row in focus is a plate lit from the horizon: faintly lighter
    // than what is behind it, with the accent's light along its left edge
    // and fading along its lower one. Rows are set apart by their spacing,
    // not by lines.
    Rectangle {
        id: plate
        visible: root.selected
        x: Tokens.px(6)
        y: Tokens.px(6)
        width: parent.width - Tokens.px(12)
        height: parent.height - Tokens.px(12)
        radius: Tokens.px(14)
        color: Tokens.withAlpha(Tokens.ivory, 0.08)
        Rectangle {
            x: Tokens.px(4)
            anchors.verticalCenter: parent.verticalCenter
            width: Tokens.px(6)
            height: parent.height - Tokens.px(16)
            radius: width / 2
            gradient: Gradient {
                GradientStop { position: 0.0; color: Tokens.withAlpha(Tokens.accent, 0) }
                GradientStop { position: 0.5; color: Tokens.accent }
                GradientStop { position: 1.0; color: Tokens.withAlpha(Tokens.accent, 0) }
            }
        }
        Rectangle {
            x: plate.radius
            anchors.bottom: parent.bottom
            width: parent.width * 0.7
            height: Math.max(1, Tokens.px(2))
            gradient: Gradient {
                orientation: Gradient.Horizontal
                GradientStop { position: 0.0; color: Tokens.withAlpha(Tokens.accent, 0.9) }
                GradientStop { position: 1.0; color: Tokens.withAlpha(Tokens.accent, 0) }
            }
        }
    }

    Label {
        id: name
        visible: !root.heading
        anchors.left: parent.left
        anchors.leftMargin: Tokens.px(38)
        anchors.verticalCenter: parent.verticalCenter
        width: Math.min(implicitWidth, parent.width * 0.6)
        elide: Text.ElideRight
        text: root.heading ? "" : root.option.label
        size: 29
        weight: root.selected ? Tokens.semibold : Tokens.regular
    }
    Label {
        visible: !root.heading
        anchors.left: name.right
        anchors.leftMargin: Tokens.px(24)
        anchors.right: parent.right
        anchors.rightMargin: Tokens.px(30)
        anchors.verticalCenter: parent.verticalCenter
        horizontalAlignment: Text.AlignRight
        elide: Text.ElideLeft
        text: {
            if (root.heading)
                return ""
            const value = root.option.value || ""
            if (root.option.kind === "choice")
                return root.selected ? "‹  " + value + "  ›" : value + "   ›"
            if (root.option.kind === "action")
                return value === "" ? "›" : value + "   ›"
            return value
        }
        size: 29
        color: root.passive ? Tokens.muted : Tokens.ivory
    }
}

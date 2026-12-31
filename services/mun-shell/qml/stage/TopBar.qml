import QtQuick
import MUN.Shell

// The top of every screen: the console's name on the left; the pads
// connected (each with its number and, when the system knows it, its
// battery: Controllers.list), the network's state, tonight's moon and the
// time on the right. It changes once a minute, and when the network or the
// pads do.
Item {
    id: root
    property date now: new Date()
    // MUN's name at the left: not while a layer shows it large (Pairing.qml).
    property bool mark: true
    readonly property bool online: SystemInfo.wiredConnected || SystemInfo.wifiConnected

    // Mean synodic month from the new moon of 6 January 2000, 18:14 UTC:
    // 0 at new moon, 0.5 at full.
    function moonPhase(date) {
        const synodic = 29.530588853
        const reference = Date.UTC(2000, 0, 6, 18, 14) / 864e5
        return (((date.getTime() / 864e5 - reference) % synodic) + synodic) % synodic / synodic
    }

    height: Tokens.px(72)

    // Wakes at each change of minute, not every second.
    Timer {
        interval: 60000 - Date.now() % 60000 + 20
        running: true
        repeat: true
        onTriggered: {
            root.now = new Date()
            interval = 60000 - Date.now() % 60000 + 20
        }
    }

    Row {
        anchors.left: parent.left
        anchors.leftMargin: Tokens.px(52)
        anchors.verticalCenter: parent.verticalCenter
        spacing: Tokens.px(12)
        Icon {
            objectName: "stageBarMark"
            visible: root.mark
            name: "mun-wordmark"
            // The letters about 14 px high at 1080p, as before the new logo:
            // they fill 76 of the drawing's 82 units.
            size: 15
            anchors.verticalCenter: parent.verticalCenter
        }
    }

    Row {
        anchors.right: parent.right
        anchors.rightMargin: Tokens.px(52)
        anchors.verticalCenter: parent.verticalCenter
        spacing: Tokens.px(36)
        Row {
            objectName: "stagePads"
            visible: Controllers.list.length > 0
            anchors.verticalCenter: parent.verticalCenter
            spacing: Tokens.px(24)
            Repeater {
                model: Controllers.list
                Row {
                    id: pad
                    required property var modelData
                    required property int index
                    readonly property int battery: modelData.battery !== undefined ? modelData.battery : -1
                    anchors.verticalCenter: parent.verticalCenter
                    spacing: Tokens.px(8)
                    Icon {
                        anchors.verticalCenter: parent.verticalCenter
                        name: "set-controllers"
                        size: 28
                        colour: Tokens.ivory
                    }
                    Label {
                        anchors.verticalCenter: parent.verticalCenter
                        text: String(pad.index + 1)
                        size: 17
                        weight: Tokens.semibold
                        color: Tokens.muted
                    }
                    Label {
                        objectName: "stagePadBattery"
                        visible: pad.battery >= 0
                        anchors.verticalCenter: parent.verticalCenter
                        leftPadding: Tokens.px(4)
                        text: pad.battery + " %"
                        size: 21
                        // Low, in the accent, so that it is seen.
                        color: pad.battery <= 15 ? Tokens.accent : Tokens.ivory
                    }
                }
            }
        }
        Row {
            anchors.verticalCenter: parent.verticalCenter
            spacing: Tokens.px(14)
            Rectangle {
                width: Tokens.px(10)
                height: width
                radius: width / 2
                color: root.online ? Tokens.accent : Tokens.ivory
                anchors.verticalCenter: parent.verticalCenter
            }
            Label {
                objectName: "stageNetwork"
                text: root.online ? I18n.t("Online", "Conectada") : I18n.t("Offline", "Sin conexión")
                size: 21
                anchors.verticalCenter: parent.verticalCenter
            }
        }
        Rectangle {
            width: Math.max(1, Tokens.px(1.5))
            height: Tokens.px(26)
            color: Tokens.line
            anchors.verticalCenter: parent.verticalCenter
        }
        Image {
            objectName: "stageMoon"
            readonly property int pixels: Tokens.px(28)
            width: pixels
            height: pixels
            sourceSize.height: pixels
            source: pixels > 0 ? "image://stage/moon/" + Math.round(root.moonPhase(root.now) * 1000) : ""
            anchors.verticalCenter: parent.verticalCenter
        }
        Label {
            objectName: "stageClock"
            text: I18n.clock(root.now, ShellSettings.clockFormat)
            size: 26
            anchors.verticalCenter: parent.verticalCenter
        }
    }
}

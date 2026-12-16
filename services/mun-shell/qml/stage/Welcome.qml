pragma ComponentBehavior: Bound
import QtQuick
import MUN.Shell

// The welcome: at the console's first start and after a console reset
// (ShellSettings.welcomed, which a reset removes with the settings file).
// With nothing to drive the console, a controller is paired first
// (Pairing.qml, over this layer, in both languages); then the language is
// chosen here, left and right, A to take it; then whether the console may
// go online at all (services/mun-network: until it is allowed nothing
// connects, cable or Wi-Fi), No chosen first because MUN needs no
// connection to play. B goes back to the language. That answer ends the
// welcome; Settings → Network changes it later.
//
// Every key goes here while it is shown (Stage.key()).
Rectangle {
    id: root
    // Set by the stage: not welcomed yet, and the console on.
    property bool wanted: false
    readonly property bool shown: wanted
    readonly property var languages: [{ key: "es", name: "Español" }, { key: "en", name: "English" }]
    // "language", then "internet".
    property string step: "language"
    property int choice: ShellSettings.language === "es" ? 0 : 1
    // Yes is 0, No is 1.
    property int internetChoice: 1
    signal sound(string name)

    objectName: "stageWelcome"
    visible: shown
    onShownChanged: {
        if (shown) {
            step = "language"
            internetChoice = 1
        }
    }
    color: Tokens.withAlpha(Tokens.night, 0.97)

    function key(code, repeated) {
        const move = code === Qt.Key_Left || code === Qt.Key_Up ? -1 : code === Qt.Key_Right || code === Qt.Key_Down ? 1 : 0
        const accept = !repeated && [Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space, Qt.Key_A].indexOf(code) >= 0
        const back = !repeated && [Qt.Key_Escape, Qt.Key_Back, Qt.Key_Backspace, Qt.Key_B].indexOf(code) >= 0
        if (root.step === "language") {
            if (move !== 0) {
                const next = Math.max(0, Math.min(languages.length - 1, choice + move))
                if (next !== choice) {
                    choice = next
                    sound("move")
                }
            } else if (accept) {
                sound("enter")
                ShellSettings.language = languages[choice].key
                root.step = "internet"
                console.info("mun-shell: welcome: language " + languages[choice].key)
            }
        } else if (move !== 0) {
            const next = Math.max(0, Math.min(1, internetChoice + move))
            if (next !== internetChoice) {
                internetChoice = next
                sound("move")
            }
        } else if (back) {
            sound("back")
            root.step = "language"
        } else if (accept) {
            const yes = internetChoice === 0
            sound("enter")
            NetworkControl.setInternet(yes)
            ShellSettings.welcomed = true
            console.info("mun-shell: welcome: internet " + (yes ? "on" : "off") + "; welcomed")
        }
        return true
    }

    Column {
        anchors.centerIn: parent
        spacing: Tokens.px(26)
        visible: root.step === "language"

        Label {
            anchors.horizontalCenter: parent.horizontalCenter
            text: "Te damos la bienvenida"
            size: 48
            weight: Tokens.semibold
        }
        Label {
            anchors.horizontalCenter: parent.horizontalCenter
            text: "Welcome"
            size: 34
            color: Tokens.muted
        }
        Item { width: 1; height: Tokens.px(20) }
        Label {
            anchors.horizontalCenter: parent.horizontalCenter
            text: "Elige tu idioma · Choose your language"
            size: 26
            color: Tokens.muted
        }
        Row {
            anchors.horizontalCenter: parent.horizontalCenter
            spacing: Tokens.px(30)
            Repeater {
                model: root.languages
                Rectangle {
                    id: option
                    required property var modelData
                    required property int index
                    readonly property bool chosen: index === root.choice
                    objectName: "stageWelcome-" + modelData.key
                    width: Tokens.px(300)
                    height: Tokens.px(96)
                    radius: Tokens.px(18)
                    color: chosen ? Tokens.withAlpha(Tokens.accent, 0.16) : "transparent"
                    border.width: Math.max(1, Tokens.px(chosen ? 3 : 1.5))
                    border.color: chosen ? Tokens.accent : Tokens.withAlpha(Tokens.line, 0.5)
                    Label {
                        anchors.centerIn: parent
                        text: option.modelData.name
                        size: 32
                        weight: option.chosen ? Tokens.semibold : Tokens.regular
                        color: option.chosen ? Tokens.accent : Tokens.ivory
                    }
                }
            }
        }
    }

    Column {
        anchors.centerIn: parent
        spacing: Tokens.px(26)
        visible: root.step === "internet"

        Label {
            anchors.horizontalCenter: parent.horizontalCenter
            text: I18n.t("Do you want an internet connection?", "¿Quieres conexión a internet?")
            size: 44
            weight: Tokens.semibold
        }
        Label {
            anchors.horizontalCenter: parent.horizontalCenter
            width: Math.min(root.width - Tokens.px(160), Tokens.px(1100))
            horizontalAlignment: Text.AlignHCenter
            wrapMode: Text.WordWrap
            text: I18n.t("MUN needs no connection to play. With it, the console can use a network cable or Wi-Fi. You can change it in Settings, Network.",
                         "MUN no necesita conexión para jugar. Con ella, la consola puede usar un cable de red o el Wi-Fi. Puedes cambiarlo en Configuración, Red.")
            size: 26
            color: Tokens.muted
        }
        Item { width: 1; height: Tokens.px(20) }
        Row {
            anchors.horizontalCenter: parent.horizontalCenter
            spacing: Tokens.px(30)
            Repeater {
                model: [{ key: "yes", name: I18n.t("Yes", "Sí") }, { key: "no", name: "No" }]
                Rectangle {
                    id: answer
                    required property var modelData
                    required property int index
                    readonly property bool chosen: index === root.internetChoice
                    objectName: "stageWelcome-internet-" + modelData.key
                    width: Tokens.px(300)
                    height: Tokens.px(96)
                    radius: Tokens.px(18)
                    color: chosen ? Tokens.withAlpha(Tokens.accent, 0.16) : "transparent"
                    border.width: Math.max(1, Tokens.px(chosen ? 3 : 1.5))
                    border.color: chosen ? Tokens.accent : Tokens.withAlpha(Tokens.line, 0.5)
                    Label {
                        anchors.centerIn: parent
                        text: answer.modelData.name
                        size: 32
                        weight: answer.chosen ? Tokens.semibold : Tokens.regular
                        color: answer.chosen ? Tokens.accent : Tokens.ivory
                    }
                }
            }
        }
    }

    Hints {
        anchors.right: parent.right
        anchors.rightMargin: Tokens.px(44)
        anchors.bottom: parent.bottom
        anchors.bottomMargin: Tokens.px(40)
        hints: root.step === "language" ? [{ button: "A", text: "Elegir · Select" }]
             : [{ button: "B", text: I18n.t("Back", "Atrás") }, { button: "A", text: I18n.t("Select", "Elegir") }]
    }
}

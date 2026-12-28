pragma ComponentBehavior: Bound
import QtQuick
import MUN.Shell

// The welcome: at the console's first start and after a console reset
// (ShellSettings.welcomed, which a reset removes with the settings file).
// With nothing to drive the console, a controller is connected first
// (Pairing.qml, over this layer, in both languages); then the language is
// chosen here, left and right, A to take it; then whether the console may
// go online at all (services/mun-network: until it is allowed nothing
// connects, cable or Wi-Fi), No chosen first because MUN needs no
// connection to play; Settings → Network changes it later. The last screen
// asks nothing: after the small step of the first one (Pairing.qml), the
// giant leap, and A ends the welcome. B goes back one screen.
//
// The answer about the internet stays here until that A: only then is it
// asked of the helper, once, and the welcome is over when the console has
// kept it. An answer that did not get there is never taken for given: the
// player tries again or plays without a connection; and when it is a No that
// is not known to be kept, goes Home knowing that, to be asked again when
// the console next starts.
//
// Every key goes here while it is shown (Stage.key()).
Item {
    id: root
    // Set by the stage: not welcomed yet, and the console on; and a layer
    // over this one, which has the screen (Pairing.qml).
    property bool wanted: false
    property bool covered: false
    readonly property bool shown: wanted && !putOff
    // "language", "internet", then "ready"; "failed" when the console could
    // not keep the answer.
    property string step: "language"
    property int choice: I18n.languageIndex
    // Yes is 0, No is 1.
    property int internetChoice: 1
    // The answer is being kept; which one the last request carried (it may
    // have been given before a B); and, a No refused, the console's state is
    // being read, to know whether it holds all the same.
    property bool keeping: false
    property int askedChoice: -1
    property bool reading: false
    // Kept for longer than a blink: said on the screen.
    property bool slow: false
    // What was not kept is a No: the console may still be allowed to connect.
    property bool unconfirmed: false
    // The ways on from there, and the one in focus.
    readonly property var failedWays: ["again", unconfirmed ? "unsaved" : "without"]
    property int failedChoice: 0
    // How long the console has to keep it, in ms.
    property int patience: 15000
    // Left for Home with the answer not known to be kept: a console whose
    // network service is broken is still one to play on. The welcome is not
    // over: if the answer is kept after all it ends there, and if not the
    // next boot asks again. The shell starts anew after every game, in the
    // same boot: that is why SystemInfo keeps it.
    property bool putOff: SystemInfo.welcomeDeferred()
    signal sound(string name)

    objectName: "stageWelcome"
    visible: veil.opacity > 0
    onShownChanged: {
        if (!putOff)
            keeping = false
        if (shown) {
            step = "language"
            internetChoice = 1
        }
    }
    onKeepingChanged: slow = false

    // Asks for the answer to be kept. With an earlier request still under
    // way, its end comes back here (onFinished).
    function keep() {
        keeping = true
        reading = false
        if (NetworkControl.busy)
            return
        askedChoice = internetChoice
        NetworkControl.setInternet(internetChoice === 0)
    }
    function over() {
        keeping = false
        console.info("mun-shell: welcome: internet " + (internetChoice === 0 ? "on" : "off"))
        ShellSettings.welcomed = true
        console.info("mun-shell: welcome: over; welcomed")
    }
    function notKept(why) {
        console.warn("mun-shell: welcome: internet " + (internetChoice === 0 ? "on" : "off") + " not kept: " + why)
        keeping = false
        if (putOff)
            return
        unconfirmed = internetChoice === 1
        failedChoice = 0
        step = "failed"
        sound("error")
    }
    // To Home. Only a request still under way is followed from then on.
    function leaveUnsaved() {
        console.warn("mun-shell: welcome: put off, to be asked again at the next boot")
        SystemInfo.deferWelcome()
        putOff = true
        keeping = NetworkControl.busy
    }
    Connections {
        target: NetworkControl
        enabled: root.keeping
        function onFinished(ok, what, code) {
            if (what !== "internet" || root.askedChoice !== root.internetChoice)
                root.keep()
            else if (ok)
                root.over()
            else if (root.internetChoice === 1)
                root.reading = true
            else
                root.notKept(NetworkControl.lastError)
        }
        // What a refused No left: the console may be not allowed to connect
        // all the same, and then the answer holds.
        function onRefreshed(ok) {
            if (!root.reading)
                return
            root.reading = false
            if (ok && !NetworkControl.internet)
                root.over()
            else
                root.notKept(NetworkControl.lastError)
        }
    }
    Timer {
        interval: root.patience
        running: root.keeping && !root.putOff
        onTriggered: root.notKept("no answer in " + root.patience + " ms")
    }
    Timer {
        interval: 400
        running: root.keeping
        onTriggered: root.slow = true
    }

    function key(code, repeated) {
        const move = code === Qt.Key_Left || code === Qt.Key_Up ? -1 : code === Qt.Key_Right || code === Qt.Key_Down ? 1 : 0
        const accept = !repeated && [Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space, Qt.Key_A].indexOf(code) >= 0
        const back = !repeated && [Qt.Key_Escape, Qt.Key_Back, Qt.Key_Backspace, Qt.Key_B].indexOf(code) >= 0
        if (root.step === "language") {
            if (move !== 0) {
                const next = Math.max(0, Math.min(I18n.languages.length - 1, choice + move))
                if (next !== choice) {
                    choice = next
                    sound("move")
                }
            } else if (accept) {
                sound("enter")
                ShellSettings.language = I18n.languages[choice].key
                root.step = "internet"
                console.info("mun-shell: welcome: language " + ShellSettings.language)
            }
        } else if (root.step === "ready" || root.step === "failed") {
            // While the answer is being kept only B is taken: it goes back
            // to change it.
            if (back) {
                sound("back")
                root.keeping = false
                root.step = "internet"
            } else if (root.keeping) {
                return true
            } else if (accept) {
                sound("enter")
                const way = root.step === "failed" ? failedWays[failedChoice] : ""
                if (way === "unsaved") {
                    root.leaveUnsaved()
                    return true
                }
                if (way === "without")
                    internetChoice = 1
                root.keep()
            } else if (root.step === "failed" && move !== 0) {
                const next = Math.max(0, Math.min(1, failedChoice + move))
                if (next !== failedChoice) {
                    failedChoice = next
                    sound("move")
                }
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
            sound("enter")
            root.step = "ready"
        }
        return true
    }

    // The stage's landscape, darker where the words are.
    Rectangle {
        id: veil
        anchors.fill: parent
        opacity: root.shown ? 1 : 0
        Behavior on opacity { NumberAnimation { duration: ShellSettings.reduceMotion ? 0 : 400 } }
        gradient: Gradient {
            GradientStop { position: 0; color: Tokens.withAlpha(Tokens.night, 0.72) }
            GradientStop { position: 0.6; color: Tokens.withAlpha(Tokens.night, 0.45) }
            GradientStop { position: 0.82; color: Tokens.withAlpha(Tokens.night, 0) }
        }
    }

    // What there is to choose from, side by side and in as many rows as it
    // takes, each as wide as its name needs.
    component Options: Flow {
        id: options
        property var names: []           // { key, name }
        property int chosen: 0
        property string prefix: ""       // of each one's object name
        readonly property real most: Tokens.px(1370)
        width: Math.min(most, row.implicitWidth)
        spacing: Tokens.px(30)
        Repeater {
            id: row
            readonly property real implicitWidth: {
                let whole = 0
                for (let n = 0; n < count; ++n)
                    whole += (itemAt(n) ? itemAt(n).width : 0) + (n > 0 ? options.spacing : 0)
                return Math.ceil(whole)
            }
            model: options.names
            Rectangle {
                id: option
                required property var modelData
                required property int index
                readonly property bool chosen: index === options.chosen
                objectName: options.prefix + modelData.key
                width: Math.max(Tokens.px(320), name.implicitWidth + Tokens.px(80))
                height: Tokens.px(100)
                radius: Tokens.px(18)
                color: chosen ? Tokens.withAlpha(Tokens.accent, 0.16) : Tokens.withAlpha(Tokens.night, 0.5)
                border.width: Math.max(1, Tokens.px(chosen ? 3 : 1.5))
                border.color: chosen ? Tokens.accent : Tokens.withAlpha(Tokens.line, 0.5)
                Label {
                    id: name
                    anchors.centerIn: parent
                    text: option.modelData.name
                    size: 34
                    weight: option.chosen ? Tokens.semibold : Tokens.regular
                    color: option.chosen ? Tokens.accent : Tokens.ivory
                }
            }
        }
    }

    Column {
        anchors.horizontalCenter: parent.horizontalCenter
        y: Tokens.px(230)
        width: Tokens.px(1600)
        visible: root.shown && !root.covered && root.step === "language"
        spacing: Tokens.px(64)
        LayerTitle {
            width: parent.width
            texts: ["Choose your language", "Elige tu idioma"]
        }
        Options {
            anchors.horizontalCenter: parent.horizontalCenter
            names: I18n.languages
            chosen: root.choice
            prefix: "stageWelcome-"
        }
    }

    Column {
        anchors.horizontalCenter: parent.horizontalCenter
        y: Tokens.px(230)
        width: Tokens.px(1600)
        visible: root.shown && !root.covered && root.step === "internet"
        spacing: Tokens.px(64)
        Column {
            width: parent.width
            spacing: Tokens.px(22)
            LayerTitle {
                width: parent.width
                texts: [I18n.t("Do you want an internet connection?", "¿Quieres conexión a internet?")]
            }
            Label {
                anchors.horizontalCenter: parent.horizontalCenter
                width: Tokens.px(1060)
                horizontalAlignment: Text.AlignHCenter
                wrapMode: Text.WordWrap
                // U+2060 after the hyphen: a line never ends inside "Wi-Fi".
                text: I18n.t("MUN needs no connection to play. With it, the console can use a network cable or Wi-\u2060Fi. You can change it in Settings, Network.",
                             "MUN no necesita conexión para jugar. Con ella, la consola puede usar un cable de red o el Wi-\u2060Fi. Puedes cambiarlo en Configuración, Red.")
                size: 28
                color: Tokens.muted
            }
        }
        Options {
            anchors.horizontalCenter: parent.horizontalCenter
            names: [{ key: "yes", name: I18n.t("Yes", "Sí") }, { key: "no", name: "No" }]
            chosen: root.internetChoice
            prefix: "stageWelcome-internet-"
        }
    }

    Column {
        objectName: "stageWelcomeReady"
        anchors.horizontalCenter: parent.horizontalCenter
        y: Tokens.px(230)
        width: Tokens.px(1600)
        visible: root.shown && !root.covered && root.step === "ready"
        spacing: Tokens.px(22)
        LayerTitle {
            width: parent.width
            texts: [I18n.t("And now, the giant leap.", "Y ahora, el gran salto.")]
        }
        Label {
            width: parent.width
            horizontalAlignment: Text.AlignHCenter
            wrapMode: Text.WordWrap
            text: I18n.t("Your games are yours again. Let's go!", "Tus juegos son otra vez tuyos. ¡Vamos allá!")
            size: 38
        }
    }

    Column {
        objectName: "stageWelcomeFailed"
        anchors.horizontalCenter: parent.horizontalCenter
        y: Tokens.px(230)
        width: Tokens.px(1600)
        visible: root.shown && !root.covered && root.step === "failed"
        spacing: Tokens.px(64)
        Column {
            width: parent.width
            spacing: Tokens.px(22)
            LayerTitle {
                width: parent.width
                texts: [I18n.t("Your answer was not saved", "Tu respuesta no se ha guardado")]
            }
            Label {
                anchors.horizontalCenter: parent.horizontalCenter
                width: Tokens.px(1060)
                horizontalAlignment: Text.AlignHCenter
                wrapMode: Text.WordWrap
                text: root.unconfirmed
                    ? I18n.t("The console could not confirm that the internet is off.\nThe earlier permission may still be in force.\nYou can play all the same. It will ask you again the next time it starts.",
                             "La consola no pudo confirmar que internet esté desactivado.\nEl permiso anterior podría seguir vigente.\nPuedes jugar igualmente. Te lo volverá a preguntar la próxima vez que se encienda.")
                    : I18n.t("The console could not change its internet connection.\nMUN needs no connection to play.",
                             "La consola no pudo cambiar su conexión a internet.\nMUN no necesita conexión para jugar.")
                size: 28
                color: Tokens.muted
            }
        }
        Options {
            anchors.horizontalCenter: parent.horizontalCenter
            names: [{ key: "again", name: I18n.t("Try again", "Reintentar") },
                    root.unconfirmed ? { key: "unsaved", name: I18n.t("Go to Home without saving", "Ir a Inicio sin guardar") }
                                     : { key: "without", name: I18n.t("Play without a connection", "Jugar sin conexión") }]
            chosen: root.failedChoice
            prefix: "stageWelcome-failed-"
        }
    }

    Label {
        objectName: "stageWelcomeWait"
        anchors.horizontalCenter: parent.horizontalCenter
        y: Tokens.px(root.step === "failed" ? 640 : 480)
        visible: root.shown && !root.covered && root.slow
        text: I18n.t("One moment…", "Un momento…")
        size: 28
        color: Tokens.muted
    }

    Hints {
        visible: root.shown && !root.covered
        anchors.right: parent.right
        anchors.rightMargin: Tokens.px(44)
        anchors.bottom: parent.bottom
        anchors.bottomMargin: Tokens.px(40)
        hints: root.step === "language" ? [{ button: "A", text: "Select · Elegir" }]
             : root.slow ? [{ button: "B", text: I18n.t("Back", "Atrás") }]
             : [{ button: "B", text: I18n.t("Back", "Atrás") },
                { button: "A", text: root.step === "ready" ? I18n.t("Play", "Jugar") : I18n.t("Select", "Elegir") }]
    }
}

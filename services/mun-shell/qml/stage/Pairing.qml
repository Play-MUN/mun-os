pragma ComponentBehavior: Bound
import QtQuick
import MUN.Shell

// A controller paired without menus. While nothing can drive the console
// (`wanted`: no gamepad, no keyboard, src/controllers.h), the console looks
// for controllers in pairing mode, again and again: a device that says it is
// one (BlueZ's icon "input-gaming"; a keyboard, a phone or headphones in
// pairing mode are let be) is paired, and has to answer, held together for
// kHoldMs, A and B within kConfirmSeconds; a controller that does not is
// forgotten, and the looking goes on. A controller or keyboard by USB needs
// none of it: it is there at once, and the layer goes.
//
// A controller disconnected by hand in Settings is kept away
// (BluetoothControl.disconnectDevice). With nothing left to drive the
// console it is let back here, so that the player is never locked out; one
// that then comes back has to answer with A and B as a new one does, and
// if it does not it is disconnected again, not forgotten.
//
// At the first start it takes the screen, over the welcome, and it is the
// first thing the console says: the player has landed (MUN is the moon, and
// this landscape its ground), and a controller is the one small step to take.
// The welcome ends with the giant leap (Welcome.qml). From then on it
// is a plate at the top, as a notice is (Notices.qml), over what the player
// left, dimmed: a controller the console knows is asked back, and a new one only
// needs its cable or its pairing button.
//
// Every key goes here while the layer is shown (Stage.key()). Without
// Bluetooth (no adapter, or no answer from services/mun-bluetooth), it says
// to plug a controller or a keyboard in by USB.
Rectangle {
    id: root
    // Set by the stage: nothing can drive the console, and it is on.
    property bool wanted: false
    // In both languages, over the welcome's landscape: none has been chosen
    // yet (Welcome.qml).
    property bool bilingual: false
    // What stands in the middle of the top ends here, as for a notice.
    property real below: 0

    // "idle", "looking", "pairing", "checking" (a controller came: is it one
    // let back here?), "confirming" or "forgetting".
    property string phase: "idle"
    // The controllers let back while the layer was wanted, by address, and
    // whether the one being confirmed is one of them.
    property var released: []
    property bool known: false
    property string address: ""
    property string name: ""
    readonly property int kConfirmSeconds: 30
    readonly property int kHoldMs: 300
    property int secondsLeft: kConfirmSeconds
    property bool heldA: false
    property bool heldB: false
    // The helper has not answered: it is asked again now and then.
    readonly property bool noBluetooth: BluetoothControl.available ? !BluetoothControl.adapter : tries > 2
    property int tries: 0

    readonly property bool shown: wanted || phase === "pairing" || phase === "confirming"
    // The player is asked for a controller: none has come yet.
    readonly property bool asking: phase !== "confirming" && phase !== "pairing"
    signal sound(string name)

    objectName: "stagePairing"
    visible: shown || veil.opacity > 0
    color: "transparent"

    // A controller paired before: it comes back by itself once it is on.
    readonly property bool knows: !noBluetooth && BluetoothControl.devices.some(d => d.kind === "controller")
    // A controller that is coming back takes a moment: nothing is asked of
    // the player until it has had it.
    property bool due: false
    // The plate is there: a notice still shown gives it its place.
    readonly property bool plated: plate.up
    onShownChanged: due = false
    Timer {
        interval: 1200
        running: root.shown && !root.due
        onTriggered: root.due = true
    }

    function both(en, es) { return bilingual ? [en, es] : [I18n.t(en, es)] }

    onWantedChanged: {
        if (wanted && phase === "idle")
            look()
        else if (!wanted && phase === "looking")
            released.length > 0 ? check() : stop()
    }
    Component.onCompleted: if (wanted) look()

    function stop() {
        again.stop()
        phase = "idle"
    }
    function look() {
        again.stop()
        if (!wanted)
            return stop()
        phase = "looking"
        if (!BluetoothControl.available || !BluetoothControl.adapter) {
            // The adapter is read first; without one, read again later.
            tries += 1
            BluetoothControl.refresh()
            again.interval = BluetoothControl.available ? 10000 : 2000
            again.start()
            return
        }
        const away = BluetoothControl.devices.filter(d => d.blocked && released.indexOf(d.address) < 0)
        if (away.length > 0) {
            released = released.concat(away.map(d => d.address))
            console.info("mun-shell: pairing: nothing drives the console; letting back " + away.map(d => d.address).join(", "))
            BluetoothControl.release()
            // Its answer looks again; so does this, were it never to come.
            again.interval = 3000
            again.start()
            return
        }
        BluetoothControl.scan()
        // The helper answers one request at a time, and a search asked
        // while another runs is not started: a controller disconnected by
        // hand leaves the console without input while its disconnection is
        // still being answered. Nothing would then look again, and the
        // controller would stay away for good.
        if (!BluetoothControl.scanning) {
            again.interval = 1500
            again.start()
        }
    }
    // Something drives the console again. If it is a controller let back
    // here, it has to answer; anything else (a cable, a keyboard) is taken.
    function check() {
        again.stop()
        phase = "checking"
        checking.restart()
        BluetoothControl.refresh()
    }
    function checked() {
        if (phase !== "checking")
            return
        const back = BluetoothControl.devices.filter(d => d.connected && released.indexOf(d.address) >= 0)
        if (back.length === 0)
            return
        checking.stop()
        address = back[0].address
        name = back[0].name
        known = true
        confirm()
        console.info("mun-shell: pairing: " + address + " is back; waiting for A and B")
    }
    function confirm() {
        heldA = false
        heldB = false
        secondsLeft = kConfirmSeconds
        phase = "confirming"
        countdown.start()
    }
    Timer {
        id: checking
        interval: 4000
        onTriggered: {
            // Not one of them: what drives the console is something else.
            root.released = []
            root.phase = "idle"
            if (root.wanted)
                root.look()
        }
    }
    readonly property bool scanning: BluetoothControl.scanning
    onScanningChanged: if (!scanning && phase === "looking") choose()
    function choose() {
        if (!wanted)
            return stop()
        const found = BluetoothControl.found.filter(d => d.kind === "controller")
        if (found.length === 0) {
            again.interval = 1500
            again.start()
            return
        }
        address = found[0].address
        name = found[0].name
        phase = "pairing"
        BluetoothControl.pair(address)
    }
    Connections {
        target: BluetoothControl
        function onChanged() { root.checked() }
        function onFinished(ok, what, code, given) {
            if (what === "release" && root.phase === "looking") {
                root.look()
            } else if (what === "pair" && root.phase === "pairing") {
                if (!ok) {
                    console.info("mun-shell: pairing: " + root.address + " did not pair (" + code + "); looking again")
                    root.phase = "looking"
                    again.interval = 1500
                    again.start()
                    return
                }
                root.name = given || root.name
                root.known = false
                root.confirm()
                console.info("mun-shell: pairing: " + root.address + " paired; waiting for A and B")
            } else if ((what === "forget" || what === "disconnect") && root.phase === "forgetting") {
                root.phase = "idle"
                if (root.wanted)
                    root.look()
            }
        }
    }
    Timer {
        id: again
        interval: 1500
        onTriggered: root.look()
    }
    Timer {
        id: countdown
        interval: 1000
        repeat: true
        onTriggered: {
            root.secondsLeft -= 1
            if (root.secondsLeft <= 0)
                root.giveUp()
        }
    }
    Timer {
        id: hold
        interval: root.kHoldMs
        onTriggered: if (root.heldA && root.heldB) root.keep()
    }
    function keep() {
        countdown.stop()
        console.info("mun-shell: pairing: " + address + " kept")
        sound("enter")
        released = []
        phase = "idle"
        if (wanted)
            look()
    }
    function giveUp() {
        countdown.stop()
        hold.stop()
        console.info("mun-shell: pairing: no A and B from " + address + " within " + kConfirmSeconds + " s; "
                     + (known ? "disconnected again" : "forgotten"))
        phase = "forgetting"
        if (known) {
            // Kept away again, and let back the next time the console looks.
            released = released.filter(a => a !== address)
            BluetoothControl.disconnectDevice(address)
        } else {
            BluetoothControl.forget(address)
        }
    }

    // Keys: A (Return, Enter, A) and B (Escape, Back, B) held together.
    function isA(code) { return [Qt.Key_Return, Qt.Key_Enter, Qt.Key_A].indexOf(code) >= 0 }
    function isB(code) { return [Qt.Key_Escape, Qt.Key_Back, Qt.Key_Backspace, Qt.Key_B].indexOf(code) >= 0 }
    function key(code, repeated) {
        if (phase === "confirming" && !repeated) {
            if (isA(code))
                heldA = true
            else if (isB(code))
                heldB = true
            if (heldA && heldB && !hold.running)
                hold.start()
        }
        return true
    }
    function keyReleased(code) {
        if (isA(code))
            heldA = false
        else if (isB(code))
            heldB = false
        hold.stop()
    }

    // --- After the first start --------------------------------------------

    // What the player left is still seen, dimmed: it waits for a controller.
    Rectangle {
        id: veil
        objectName: "stagePairingVeil"
        anchors.fill: parent
        color: "#04080E"
        opacity: plate.up ? 0.55 : 0
        Behavior on opacity { NumberAnimation { duration: 400 * plate.change; easing.type: Easing.OutQuad } }
    }
    Rectangle {
        id: plate
        objectName: "stagePairingPlate"
        readonly property bool up: !root.bilingual && root.shown && (root.due || !root.asking)
        readonly property int change: ShellSettings.reduceMotion ? 0 : 1
        anchors.horizontalCenter: parent.horizontalCenter
        y: Math.max(Tokens.px(88), root.below > 0 ? root.below + Tokens.px(24) : 0) - (up ? 0 : Tokens.px(230))
        opacity: up ? 1 : 0
        visible: root.shown && opacity > 0
        Behavior on y { NumberAnimation { duration: 420 * plate.change; easing.type: Easing.OutBack; easing.overshoot: 0.8 } }
        Behavior on opacity { NumberAnimation { duration: 250 * plate.change } }
        width: said.width + Tokens.px(76)
        height: said.height + Tokens.px(40)
        radius: Tokens.px(36)
        color: Tokens.withAlpha(Tokens.night, 0.92)
        border.width: Math.max(1, Tokens.px(1.5))
        border.color: Tokens.withAlpha(Tokens.line, 0.35)

        Row {
            id: said
            anchors.centerIn: parent
            spacing: Tokens.px(26)
            Icon {
                anchors.verticalCenter: parent.verticalCenter
                name: "set-controllers"
                colour: Tokens.accent
                size: 46
            }
            Column {
                anchors.verticalCenter: parent.verticalCenter
                spacing: Tokens.px(2)
                Label {
                    objectName: "stagePairingAsk"
                    width: Math.min(implicitWidth, Tokens.px(1200))
                    elide: Text.ElideRight
                    size: 30
                    text: root.phase === "confirming" ? I18n.t("Press A and B together", "Pulsa A y B a la vez")
                        : root.phase === "pairing" ? I18n.t("Connecting…", "Conectando…")
                        : root.knows ? I18n.t("Reconnect your controller", "Vuelve a conectar tu mando")
                        : I18n.t("Connect a controller", "Conecta un mando")
                }
                Label {
                    objectName: "stagePairingHow"
                    width: Math.min(implicitWidth, Tokens.px(1200))
                    wrapMode: Text.WordWrap
                    size: 24
                    color: Tokens.muted
                    text: root.phase === "confirming"
                          ? (root.known ? I18n.t("on the controller " + root.name + ", to use it", "en el mando " + root.name + ", para usarlo")
                                        : I18n.t("on the new controller, to keep it", "en el mando nuevo, para quedártelo"))
                        : root.phase === "pairing" ? root.name
                        : root.noBluetooth ? I18n.t("Plug it in with a USB cable", "Enchúfalo con un cable USB")
                        : root.knows ? I18n.t("Press its center button, or connect a new one by USB or with its pairing button",
                                              "Pulsa su botón central, o conecta uno nuevo por USB o con su botón de emparejar")
                        : I18n.t("Plug it in with a USB cable, or hold down its pairing button",
                                 "Enchúfalo con un cable USB, o mantén pulsado su botón de emparejar")
                }
            }
            Buttons { across: 56; anchors.verticalCenter: parent.verticalCenter; leftPadding: Tokens.px(14) }
            Label {
                anchors.verticalCenter: parent.verticalCenter
                visible: root.phase === "confirming"
                width: Tokens.px(36)
                horizontalAlignment: Text.AlignRight
                text: String(root.secondsLeft)
                size: 26
                color: Tokens.muted
            }
        }
    }

    // --- At the first start ------------------------------------------------

    // MUN's name large, in place of the bar's (Stage.qml, TopBar.mark): its
    // letters in the middle, and the mark beside them.
    Icon {
        objectName: "stagePairingMark"
        visible: root.bilingual
        anchors.horizontalCenter: parent.horizontalCenter
        y: Tokens.px(118)
        name: "mun-wordmark-centred"
        size: 62
    }
    Column {
        visible: root.bilingual
        anchors.horizontalCenter: parent.horizontalCenter
        y: Tokens.px(230)
        width: Tokens.px(1600)

        LayerTitle {
            width: parent.width
            texts: root.phase === "confirming" ? root.both("Press A and B together", "Pulsa A y B a la vez")
                 : root.phase === "pairing" ? root.both("Connecting…", "Conectando…")
                 : root.both("You've landed.", "Acabas de alunizar.")
        }
        Item { width: 1; height: Tokens.px(root.asking ? 48 : 36) }
        Lines {
            objectName: "stagePairingStep"
            width: parent.width
            visible: root.asking
            size: 40
            texts: root.both("One small step: connect a controller.", "Un pequeño paso: conecta un mando.")
        }
        Item { width: 1; height: Tokens.px(64); visible: root.asking }

        // The two ways: by cable, and by Bluetooth where there is one.
        Row {
            anchors.horizontalCenter: parent.horizontalCenter
            visible: root.asking
            spacing: Tokens.px(80)
            Repeater {
                model: [{ icon: "usb", texts: root.both("Plug it in with a USB cable", "Enchúfalo con un cable USB") }].concat(root.noBluetooth ? []
                     : [{ icon: "bluetooth", texts: root.both("Or hold down its pairing button", "O mantén pulsado su botón de emparejar") }])
                Column {
                    id: way
                    required property var modelData
                    objectName: "stagePairing-" + modelData.icon
                    width: Tokens.px(560)
                    spacing: Tokens.px(8)
                    Icon {
                        anchors.horizontalCenter: parent.horizontalCenter
                        name: way.modelData.icon
                        size: 84
                    }
                    Lines {
                        width: parent.width
                        size: 30
                        texts: way.modelData.texts
                    }
                }
            }
        }
        Lines {
            width: parent.width
            visible: !root.asking
            size: 30
            color: Tokens.muted
            texts: root.phase === "confirming"
                   ? (root.known ? root.both("on the controller " + root.name + ", to use it.",
                                             "en el mando " + root.name + ", para usarlo.")
                                 : root.both("on the new controller, " + root.name + ", to keep it.",
                                             "en el mando nuevo, " + root.name + ", para quedártelo."))
                   : root.both("Pairing " + root.name + ".", "Emparejando " + root.name + ".")
        }

        // A and B, and the seconds left.
        Item { width: 1; height: Tokens.px(48); visible: root.phase === "confirming" }
        Buttons { anchors.horizontalCenter: parent.horizontalCenter }
        Label {
            objectName: "stagePairingLeft"
            anchors.horizontalCenter: parent.horizontalCenter
            topPadding: Tokens.px(30)
            visible: root.phase === "confirming"
            text: String(root.secondsLeft)
            size: 30
            color: Tokens.muted
        }
    }

    // A and B, each lit while it is held.
    component Buttons: Row {
        id: buttons
        property real across: 84
        visible: root.phase === "confirming"
        spacing: Tokens.px(across / 3)
        Repeater {
            model: [{ button: "A", held: root.heldA }, { button: "B", held: root.heldB }]
            Rectangle {
                required property var modelData
                width: Tokens.px(buttons.across)
                height: width
                radius: width / 2
                color: modelData.held ? Tokens.accent : "transparent"
                border.width: Math.max(1, Tokens.px(3))
                border.color: modelData.held ? Tokens.accent : Tokens.ivory
                Label {
                    anchors.centerIn: parent
                    text: parent.modelData.button
                    size: buttons.across * 0.48
                    weight: Tokens.semibold
                    color: parent.modelData.held ? Tokens.night : Tokens.ivory
                }
            }
        }
    }
    // A line, and under it the same in the other language when there is one.
    component Lines: Column {
        id: lines
        property var texts: []
        property real size: 24
        property color color: Tokens.ivory
        spacing: Tokens.px(4)
        Repeater {
            model: lines.texts
            Label {
                required property string modelData
                required property int index
                width: lines.width
                horizontalAlignment: Text.AlignHCenter
                wrapMode: Text.WordWrap
                text: modelData
                size: index === 0 ? lines.size : lines.size * 0.77
                color: index === 0 ? lines.color : Tokens.muted
            }
        }
    }
}

import QtQuick
import MUN.Shell

// What the console says without asking anything: a plate that comes down
// from the top, stays a few seconds and goes, the keys left where they are.
// The newest takes the place of the one shown; one that can wait (`patient`)
// comes after it. The stage says how a game was left; here are watched the
// connection, a microSD put in and a controller running low.
Item {
    id: root
    // The stage is on and nothing covers it: until then nothing is said.
    property bool ready: false
    // The Games screen, which knows the games at hand.
    property var library: null
    // What stands in the middle of the top ends here: a notice comes down
    // under it. 0: nothing does.
    property real below: 0

    // { icon, text, detail, done }: `done`, if any, is called once it has
    // been seen or another took its place.
    property var notice: null
    property var waiting: null
    readonly property bool shown: notice !== null
    readonly property int stay: 4200

    function say(next, patient) {
        if (patient && notice) {
            waiting = next
            return
        }
        finish()
        notice = next
        plate.said = next
        leave.restart()
    }
    function finish() {
        const last = notice
        notice = null
        leave.stop()
        if (last && last.done)
            last.done()
    }
    Timer {
        id: leave
        interval: root.stay
        onTriggered: {
            root.finish()
            if (root.waiting) {
                const next = root.waiting
                root.waiting = null
                root.say(next)
            }
        }
    }
    onReadyChanged: {
        if (ready) {
            lookAtPads()
            settle.restart()
        }
    }

    // --- The connection ---------------------------------------------------

    // Lost, and still lost a moment later; not when it was the player who
    // turned it off or was changing it in Settings.
    property bool online: SystemInfo.wiredConnected || SystemInfo.wifiConnected
    property double askedAt: 0
    onOnlineChanged: {
        if (online)
            lost.stop()
        else if (ready)
            lost.start()
    }
    Connections {
        target: NetworkControl
        function onChanged() { if (NetworkControl.busy) root.askedAt = Date.now() }
    }
    Timer {
        id: lost
        interval: 5000
        onTriggered: {
            SystemInfo.refreshNetwork()
            if (!root.online && root.ready && NetworkControl.internet && !NetworkControl.busy && Date.now() - root.askedAt > 20000)
                root.say({ icon: "set-network", text: I18n.t("Connection lost", "Se perdió la conexión"),
                           detail: I18n.t("You can keep playing", "Puedes seguir jugando") })
        }
    }

    // --- A microSD --------------------------------------------------------

    // Said once its packages have been read, with how many games it brings;
    // the one that was in as the shell started is not news.
    readonly property bool medium: CardClient.libraryAvailable && CardClient.libraryMedium
    readonly property bool reading: medium && CardClient.library.some(row => row.location !== "console" && row.state === "reading")
    property bool heard: false       // the card service has said what there was
    property bool arrived: false
    onMediumChanged: arrived = medium && heard
    Connections {
        target: CardClient
        function onChanged() {
            settle.restart()
            if (!CardClient.libraryAvailable)
                root.heard = false
        }
    }
    Timer {
        id: settle
        interval: 700
        onTriggered: {
            root.heard = CardClient.libraryAvailable
            if (!root.arrived || root.reading || !root.ready)
                return
            root.arrived = false
            const games = root.library.all.filter(game => !game.card && game.places.some(place => place !== "console")).length
            if (games > 0)
                root.say({ icon: "microsd", text: I18n.t("microSD ready", "microSD lista"),
                           detail: games === 1 ? I18n.t("1 game", "1 juego") : I18n.t(games + " games", games + " juegos") })
        }
    }

    // --- Controllers ------------------------------------------------------

    // Each said once as it runs low, and again only after a charge.
    readonly property int low: 15
    property var toldLow: ({})
    function lookAtPads() {
        if (!ready)
            return
        const told = {}
        Controllers.list.forEach((pad, place) => {
            const id = String(pad.address || pad.name || place)
            const battery = pad.battery !== undefined ? pad.battery : -1
            if (battery < 0 || battery > low + 5)
                return
            if (toldLow[id] || battery <= low)
                told[id] = true
            if (battery <= low && !toldLow[id])
                say({ icon: "set-controllers", text: I18n.t("Controller ", "Mando ") + (place + 1),
                      detail: I18n.t(battery + " % battery", battery + " % de batería") }, true)
        })
        toldLow = told
    }
    Connections {
        target: Controllers
        function onChanged() { root.lookAtPads() }
    }

    // --- What is drawn ----------------------------------------------------

    Rectangle {
        id: plate
        // What was said last: still read while the plate goes.
        property var said: null
        objectName: "stageNotice"
        readonly property int change: ShellSettings.reduceMotion ? 0 : 1
        anchors.horizontalCenter: parent.horizontalCenter
        y: Math.max(Tokens.px(88), root.below > 0 ? root.below + Tokens.px(24) : 0) - (root.shown ? 0 : Tokens.px(190))
        opacity: root.shown ? 1 : 0
        visible: opacity > 0
        Behavior on y { NumberAnimation { duration: 420 * plate.change; easing.type: Easing.OutBack; easing.overshoot: 0.8 } }
        Behavior on opacity { NumberAnimation { duration: 250 * plate.change } }
        width: row.width + Tokens.px(60)
        height: Tokens.px(64)
        radius: height / 2
        color: Tokens.withAlpha(Tokens.night, 0.9)
        border.width: Math.max(1, Tokens.px(1.5))
        border.color: Tokens.withAlpha(Tokens.line, 0.35)

        Row {
            id: row
            x: Tokens.px(26)
            anchors.verticalCenter: parent.verticalCenter
            spacing: Tokens.px(18)
            Icon {
                anchors.verticalCenter: parent.verticalCenter
                name: plate.said ? plate.said.icon : ""
                colour: Tokens.accent
                size: 30
            }
            Label {
                objectName: "stageNoticeText"
                anchors.verticalCenter: parent.verticalCenter
                width: Math.min(implicitWidth, Tokens.px(1000))
                elide: Text.ElideRight
                text: plate.said ? plate.said.text : ""
                size: 26
            }
            Label {
                objectName: "stageNoticeDetail"
                anchors.verticalCenter: parent.verticalCenter
                visible: text !== ""
                width: Math.min(implicitWidth, Tokens.px(560))
                elide: Text.ElideRight
                text: plate.said ? plate.said.detail || "" : ""
                size: 24
                color: Tokens.muted
            }
        }
    }
}

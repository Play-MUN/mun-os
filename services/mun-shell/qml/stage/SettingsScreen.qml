pragma ComponentBehavior: Bound
import QtQuick
import MUN.Shell

// Settings on the stage: the sections on the left, the chosen section's
// options on the right. What each section says and offers is the console's
// own state, as Panels gives it; this file is what Panels calls `shell`:
// it opens the dialogs and lists, keeps the drafts and runs the changes.
//
// `host` is the stage: openModal(content), closeModal(), the `keyboard`,
// sound(name), `now` (the top bar's clock) and tick() (read it again).
// `shown` says Settings is the destination on screen; `active`, that it
// holds the controller. `level` 1 is the list of sections, 2 the options.
Item {
    id: root
    required property var host
    property bool shown: false
    property bool active: false

    property int level: 1
    property int sectionIndex: 0
    property int optionIndex: 0
    property string feedback: ""

    readonly property var sections: [
        { key: "display", icon: "set-display", label: I18n.t("Display", "Pantalla") },
        { key: "sound", icon: "set-sound", label: I18n.t("Sound", "Sonido") },
        { key: "controllers", icon: "set-controllers", label: I18n.t("Controllers", "Mandos") },
        { key: "storage", icon: "set-storage", label: I18n.t("Storage", "Almacenamiento") },
        { key: "network", icon: "set-network", label: I18n.t("Network", "Red") },
        { key: "appearance", icon: "set-appearance", label: I18n.t("Appearance", "Apariencia") },
        { key: "privacy", icon: "set-privacy", label: I18n.t("Privacy", "Privacidad") },
        { key: "language", icon: "set-language", label: I18n.t("Language and time", "Idioma y hora") },
        { key: "system", icon: "set-system", label: I18n.t("System", "Sistema") }
    ]
    readonly property string sectionKey: sections[sectionIndex].key
    // Sections whose contents are not decided yet say so, as any option the
    // console cannot perform does.
    readonly property var panel: sectionKey === "storage" || sectionKey === "privacy"
        ? { options: [panels.info(sections[sectionIndex].label, I18n.notAvailable)] }
        : panels.build(sectionKey)
    readonly property var options: panel.options
    readonly property var selectedOption: active && level === 2 ? options[optionIndex] : null
    readonly property string note: feedback !== "" ? feedback : selectedOption && selectedOption.note ? selectedOption.note : ""

    Panels { id: panels; shell: root }

    // What Panels reads of the console's state.
    readonly property bool orbital: true
    readonly property string cardMode: !CardClient.readerAvailable ? "offline"
        : ["absent", "reading", "valid", "invalid", "released"].indexOf(CardClient.state) >= 0 ? CardClient.state : "reading"

    function openModal(content) { host.openModal(content) }
    function closeModal() { host.closeModal() }
    function sound(name) { host.sound(name) }

    // --- The controller ---------------------------------------------------

    function firstSelectable(from, step) {
        const n = options.length
        for (let k = 0; k < n; ++k) {
            const j = ((from + step * k) % n + n) % n
            if (options[j].kind !== "head")
                return j
        }
        return 0
    }
    // Arriving from the arc.
    function arrive() {
        feedback = ""
        level = 1
    }
    // Up and down. False: the step leaves Settings downwards, to the arc.
    function move(step) {
        feedback = ""
        if (level === 1) {
            const next = sectionIndex + step
            if (next >= sections.length)
                return false
            if (next >= 0 && next !== sectionIndex) {
                sectionIndex = next
                sound("move")
            }
            return true
        }
        const next = firstSelectable(optionIndex + step, step)
        if (next !== optionIndex) {
            optionIndex = next
            sound("move")
        }
        return true
    }
    function change(option, step) {
        const n = option.values.length
        option.choose((option.index + step + n) % n)
        sound("move")
    }
    function side(step) {
        if (level === 1) {
            if (step > 0)
                enter()
            return
        }
        const option = options[optionIndex]
        if (option && option.kind === "choice")
            change(option, step)
        else if (step < 0)
            back()
    }
    function enterSound(item) {
        const name = item && item.sound !== undefined ? item.sound : "enter"
        if (name !== "")
            sound(name)
    }
    function enter() {
        feedback = ""
        if (level === 1) {
            if (!options.some(o => o.kind !== "head" && o.kind !== "info"))
                return
            sound("enter")
            level = 2
            optionIndex = firstSelectable(0, 1)
            return
        }
        const option = options[optionIndex]
        if (option && option.kind === "choice" && option.accept) {
            if (option.accept())
                sound(option.acceptSound || "enter")
        } else if (option && option.kind === "choice") {
            change(option, 1)
        } else if (option && option.run) {
            enterSound(option)
            option.run()
        }
    }
    // False: back leaves Settings, to the arc.
    function back() {
        feedback = ""
        if (level === 1)
            return false
        sound("back")
        if (zonePicker !== "") {
            focusKeyOnce = zonePicker === "regions" ? "zone" : zonePicker
            zonePicker = zonePicker === "regions" ? "" : "regions"
        } else if (controllerPicker !== "") {
            focusKeyOnce = "find"
            controllerPicker = ""
        } else if (networkPicker !== "") {
            focusKeyOnce = networkPicker
            networkPicker = ""
        } else if (watchingTime && timeDraftEdited && !TimeControl.automatic) {
            askUnsavedTime()
        } else {
            level = 1
        }
        return true
    }

    // A list that changes under the focus (a picker opening, a scan's
    // results) keeps the focus on an option, the one asked for if any.
    property string focusKeyOnce: ""
    onPanelChanged: Qt.callLater(settleFocus)
    function settleFocus() {
        if (level !== 2)
            return
        if (focusKeyOnce !== "") {
            const keyed = options.findIndex(o => o.key === focusKeyOnce)
            focusKeyOnce = ""
            if (keyed >= 0) {
                optionIndex = keyed
                return
            }
        }
        if (options.length === 0)
            level = 1
        else if (optionIndex >= options.length || options[optionIndex].kind === "head")
            optionIndex = firstSelectable(Math.min(optionIndex, options.length - 1), 1)
    }
    onSectionIndexChanged: {
        zonePicker = ""
        networkPicker = ""
        controllerPicker = ""
    }

    // After a restart the settings asked for (a display change, a reset
    // declined): back where the player was.
    function resume(where) {
        sectionIndex = Math.max(0, sections.findIndex(s => s.key === (where === "reset" ? "system" : "display")))
        level = 2
        optionIndex = where === "reset" ? options.length - 1
                    : where === "range" ? Math.max(0, options.findIndex(o => o.key === "range"))
                    : firstSelectable(0, 1)
    }

    // --- Display ----------------------------------------------------------

    readonly property int trialLength: 15
    property int trialSeconds: trialLength
    function askResolution() { openModal(panels.resolution()) }
    function changeResolution(mode) {
        closeModal()
        if (mode === ShellSettings.activeResolution && !ShellSettings.resolutionOnTrial)
            return
        ShellSettings.changeResolution(mode)
    }
    function askRate() { openModal(panels.refreshRate()) }
    function changeRate(rate) {
        closeModal()
        if (rate === ShellSettings.activeRate && !ShellSettings.resolutionOnTrial)
            return
        ShellSettings.changeRate(rate)
    }
    function askColourRange() { openModal(panels.colourRange()) }
    function changeColourRange(range) {
        closeModal()
        ShellSettings.changeColourRange(range)
    }
    function askKeepResolution() {
        trialSeconds = trialLength
        openModal(panels.resolutionTrial())
    }
    function keepResolution() {
        ShellSettings.keepResolution()
        closeModal()
    }
    function revertResolution() {
        closeModal()
        ShellSettings.revertResolution()
    }
    Timer {
        interval: 1000
        repeat: true
        running: !!root.host.modal && root.host.modal.trial === true && !ShellSettings.restarting
        onTriggered: {
            root.trialSeconds -= 1
            if (root.trialSeconds <= 0)
                root.revertResolution()
        }
    }

    // --- Language and time --------------------------------------------------

    property string zonePicker: ""
    property var timeDraft: draftFromNow()
    property bool timeDraftEdited: false
    readonly property bool watchingTime: shown && sectionKey === "language"
    function draftFromNow() {
        const now = new Date()
        return { year: Math.max(2025, Math.min(2040, now.getFullYear())), month: now.getMonth() + 1, day: now.getDate(),
                 hour: now.getHours(), minute: now.getMinutes() }
    }
    function resetTimeDraft() {
        timeDraft = draftFromNow()
        timeDraftEdited = false
    }
    function followClock() {
        if (!watchingTime || TimeControl.automatic || timeDraftEdited)
            return
        const now = draftFromNow()
        if (["year", "month", "day", "hour", "minute"].some(f => now[f] !== timeDraft[f]))
            timeDraft = now
    }
    function draftTime(field, value) {
        const draft = Object.assign({}, timeDraft)
        draft[field] = value
        timeDraft = draft
        timeDraftEdited = true
    }
    function applyTime() {
        const d = timeDraft
        const inMonth = new Date(d.year, d.month, 0).getDate()
        const pad = n => (n < 10 ? "0" : "") + n
        TimeControl.setTime(d.year + "-" + pad(d.month) + "-" + pad(Math.min(d.day, inMonth)) + "T" + pad(d.hour) + ":" + pad(d.minute))
    }
    function saveTime() {
        if (!timeDraftEdited || TimeControl.busy)
            return false
        applyTime()
        return true
    }
    function askUnsavedTime() { openModal(panels.unsavedTime()) }
    function leaveTime(save) {
        if (save)
            applyTime()
        else
            resetTimeDraft()
        closeModal()
        level = 1
    }
    function setAutomaticTime(on) {
        resetTimeDraft()
        TimeControl.setAutomatic(on)
    }
    function openZones() {
        focusKeyOnce = TimeControl.zone === "UTC" ? "UTC" : TimeControl.zone.split("/")[0]
        zonePicker = "regions"
    }
    function openZoneRegion(region) {
        focusKeyOnce = TimeControl.zone
        zonePicker = region
    }
    function chooseZone(zone) {
        if (zone === TimeControl.zone) {
            focusKeyOnce = "zone"
            zonePicker = ""
            return
        }
        TimeControl.setZone(zone)
    }
    onLevelChanged: {
        if (level === 2 && watchingTime && zonePicker === "" && !TimeControl.automatic)
            resetTimeDraft()
    }
    onWatchingTimeChanged: {
        TimeControl.setWatching(watchingTime)
        if (!watchingTime)
            zonePicker = ""
        else if (!TimeControl.automatic)
            resetTimeDraft()
    }
    Connections {
        target: root.host
        function onNowChanged() { root.followClock() }
    }
    Connections {
        target: TimeControl
        function onZoneApplied() {
            Date.timeZoneUpdated()
            root.host.tick()
            if (!TimeControl.automatic)
                root.resetTimeDraft()
        }
        function onFinished(ok, what) {
            if (!ok) {
                root.feedback = I18n.t("The console could not change its clock.", "La consola no pudo cambiar su reloj.")
                root.sound("error")
                return
            }
            if (what === "zone") {
                root.focusKeyOnce = "zone"
                root.zonePicker = ""
            } else if (what === "time") {
                root.host.tick()
                root.resetTimeDraft()
            }
        }
    }

    // --- Front display ----------------------------------------------------

    // What the service holds may have changed while Settings was closed (a
    // restart of the service, a preference it could not read).
    readonly property bool watchingDisplay: shown && sectionKey === "display"
    onWatchingDisplayChanged: {
        if (watchingDisplay)
            FrontDisplay.refresh()
    }

    // --- Network ----------------------------------------------------------

    property string networkPicker: ""
    property var joining: null
    readonly property bool watchingNetwork: shown && sectionKey === "network"
    onWatchingNetworkChanged: {
        if (watchingNetwork)
            NetworkControl.refresh()
        else
            networkPicker = ""
    }
    Connections {
        target: SystemInfo
        function onNetworkChanged() {
            if (root.watchingNetwork)
                NetworkControl.refresh()
        }
    }
    function openNetworks() {
        focusKeyOnce = NetworkControl.ssid
        networkPicker = "networks"
        NetworkControl.scan()
    }
    function openSaved() { networkPicker = "saved" }
    function chooseNetwork(network) {
        if (network.security === "enterprise" || network.security === "wep") {
            openModal(panels.networkUnsupported())
            return
        }
        if (network.saved || network.security === "open" || network.security === "owe")
            joinNetwork(network, "")
        else
            askPassphrase(network)
    }
    function askPassphrase(network) {
        closeModal()
        host.keyboard.open(panels.passphrase(network))
    }
    function joinNetwork(network, passphrase) {
        joining = { ssid: network.ssid, name: network.name, security: network.security, saved: network.saved }
        NetworkControl.join(network.ssid, passphrase)
    }
    function askForget(network) { openModal(panels.forgetNetwork(network)) }
    // What this screen asked for; the welcome's answer (Welcome.qml) is not
    // answered here.
    property bool settingInternet: false
    function setInternet(on) {
        settingInternet = true
        NetworkControl.setInternet(on)
    }
    Connections {
        target: NetworkControl
        function onFinished(ok, what, code) {
            if (what === "join") {
                const network = root.joining
                root.joining = null
                root.sound(ok ? "success" : "error")
                root.openModal(ok ? panels.joined(network) : panels.notJoined(network, code))
                if (root.networkPicker === "networks")
                    NetworkControl.scan()
            } else if (what === "forget") {
                root.closeModal()
                if (!ok) {
                    root.feedback = I18n.t("The console could not forget the network.", "La consola no pudo olvidar la red.")
                    root.sound("error")
                } else if (NetworkControl.saved.length <= 1 && root.networkPicker === "saved") {
                    root.focusKeyOnce = "networks"
                    root.networkPicker = ""
                }
            } else if (what === "wifi" && !ok) {
                root.feedback = I18n.t("The console could not change its Wi-Fi.", "La consola no pudo cambiar su Wi-Fi.")
                root.sound("error")
            } else if (what === "internet" && root.settingInternet) {
                root.settingInternet = false
                if (!ok) {
                    root.feedback = I18n.t("The console could not change its internet connection.",
                                           "La consola no pudo cambiar su conexión a internet.")
                    root.sound("error")
                }
            }
        }
    }

    // --- Controllers ------------------------------------------------------

    property string controllerPicker: ""
    // What this screen asked for; a pairing or a forgetting asked by the
    // stage (Pairing.qml, a controller paired without menus) is not answered
    // here.
    property var pairing: null
    property string forgetting: ""
    readonly property bool watchingControllers: shown && sectionKey === "controllers"
    onWatchingControllersChanged: {
        if (watchingControllers)
            BluetoothControl.refresh()
        else
            controllerPicker = ""
    }
    // The one thing here that wakes by itself, and only while the section
    // is on screen: a controller that connects or goes shows without a key.
    Timer {
        interval: 5000
        repeat: true
        running: root.watchingControllers && !BluetoothControl.scanning
        onTriggered: BluetoothControl.refresh()
    }
    function openControllers() {
        controllerPicker = "found"
        BluetoothControl.scan()
    }
    function pairController(device) {
        pairing = { address: device.address, name: device.name }
        BluetoothControl.pair(device.address)
    }
    function askForgetController(device) {
        forgetting = device.address
        openModal(panels.forgetController(device))
    }
    Connections {
        target: BluetoothControl
        function onFinished(ok, what, code, name) {
            if (what === "pair" && root.pairing) {
                const device = root.pairing
                root.pairing = null
                root.sound(ok ? "success" : "error")
                root.openModal(ok ? panels.paired(name || device.name) : panels.notPaired(device.name, code))
                if (ok) {
                    root.focusKeyOnce = "find"
                    root.controllerPicker = ""
                }
            } else if (what === "forget" && root.forgetting !== "") {
                root.forgetting = ""
                root.closeModal()
                if (!ok) {
                    root.feedback = I18n.t("The console could not forget the controller.", "La consola no pudo olvidar el mando.")
                    root.sound("error")
                }
            } else if ((what === "disconnect" || what === "connect") && !ok) {
                root.feedback = what === "disconnect"
                    ? I18n.t("The console could not disconnect the controller.", "La consola no pudo desconectar el mando.")
                    : I18n.t("The console could not connect the controller.", "La consola no pudo conectar el mando.")
                root.sound("error")
            }
        }
    }

    // --- System and power ---------------------------------------------------

    function showAbout() { openModal(panels.about()) }
    function askReset() { openModal(panels.reset()) }
    function askResetConsole() {
        if (cardMode === "offline")
            openModal(panels.resetConsoleRefused("reader", ""))
        else if (cardMode !== "absent" || CardClient.waitingCount > 0)
            openModal(panels.resetConsoleRefused("card", ""))
        else if (!LaunchClient.available)
            openModal(panels.resetConsoleRefused("unavailable", ""))
        else if (LaunchClient.state !== "idle")
            openModal(panels.resetConsoleRefused("busy", ""))
        else
            openModal(panels.resetConsole())
    }
    function confirmResetConsole() { openModal(panels.resetConsoleConfirm()) }
    function resetConsole() {
        closeModal()
        PowerControl.resetConsole()
    }
    function askPowerOff() { openModal(panels.powerOff()) }
    function powerOff() {
        closeModal()
        host.powerOff()
    }
    function askRestart() { openModal(panels.restart()) }
    function restart() {
        closeModal()
        host.restart()
    }
    Connections {
        target: PowerControl
        // On success the system goes down; a failure is explained.
        function onLastErrorChanged() {
            if (PowerControl.lastError === "" || PowerControl.busy)
                return
            root.host.goingDown = false
            root.sound("error")
            root.openModal(PowerControl.lastAction === "reset"
                           ? panels.resetConsoleRefused(PowerControl.lastStatus, PowerControl.lastError)
                           : PowerControl.lastAction === "restart" ? panels.restartFailed(PowerControl.lastError)
                           : panels.powerOffFailed(PowerControl.lastError))
        }
    }
    Connections {
        target: ShellSettings
        function onLastErrorChanged() {
            if (ShellSettings.lastError === "")
                return
            root.sound("error")
            root.feedback = I18n.t("This choice could not be saved; it lasts until the console restarts.",
                                   "No se pudo guardar esta elección; dura hasta que la consola se reinicie.")
        }
    }

    // --- What is drawn ------------------------------------------------------

    Column {
        id: list
        objectName: "stageSections"
        x: Tokens.px(160)
        y: Tokens.px(8)
        Repeater {
            model: root.sections
            Item {
                id: entry
                required property var modelData
                required property int index
                readonly property bool chosen: index === root.sectionIndex
                width: Tokens.px(430)
                height: Tokens.px(58)

                // The section in focus takes the accent, as a destination
                // of the arc does; once the focus is in its options it
                // stays the chosen one, in ivory.
                readonly property color tone: entry.chosen && root.active && root.level === 1 ? Tokens.accent
                                              : entry.chosen ? Tokens.ivory : Tokens.muted
                Icon {
                    anchors.verticalCenter: parent.verticalCenter
                    x: Tokens.px(26) - width / 2
                    name: entry.modelData.icon
                    size: 40
                    colour: entry.tone
                }
                Label {
                    x: Tokens.px(94)
                    anchors.verticalCenter: parent.verticalCenter
                    text: entry.modelData.label
                    size: entry.chosen ? 33 : 29
                    weight: entry.chosen ? Tokens.semibold : Tokens.regular
                    color: entry.tone
                }
            }
        }
    }

    ListView {
        id: rows
        objectName: "stageOptions"
        x: Tokens.px(692)
        y: Tokens.px(16)
        width: root.width - x - Tokens.px(154)
        // Eight rows: the screen down to a margin above the arc.
        height: Tokens.px(72 * 8)
        clip: true
        interactive: false
        model: root.options
        currentIndex: root.optionIndex
        highlightFollowsCurrentItem: false
        // The list is made again when the console's state changes it.
        onCountChanged: positionViewAtIndex(Math.min(root.optionIndex, count - 1), ListView.Contain)
        onCurrentIndexChanged: positionViewAtIndex(currentIndex, ListView.Contain)
        delegate: SettingRow {
            required property var modelData
            required property int index
            width: rows.width
            option: modelData
            selected: root.active && root.level === 2 && index === root.optionIndex
        }
    }

    Label {
        objectName: "stageNote"
        x: rows.x + Tokens.px(38)
        y: rows.y + rows.height + Tokens.px(18)
        width: rows.width - Tokens.px(68)
        wrapMode: Text.WordWrap
        maximumLineCount: 3
        elide: Text.ElideRight
        text: root.note
        size: 22
        color: Tokens.muted
    }
}

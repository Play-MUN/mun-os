pragma ComponentBehavior: Bound
// Bound: the keys' delegates read `root`, an id of this file; they take
// their model data as required properties.
import QtQuick
import MUN.Shell

// Text the console asks the player for, a Wi-Fi passphrase today: a field
// and a keyboard on screen, over everything, as a dialog is.
//
// With a controller the focus moves over the keys (Up, Down, Left, Right),
// A presses the key in focus, B erases the last character and, with the
// field empty, leaves. A keyboard types straight into the field: Enter
// submits, Backspace erases, Escape leaves. Main routes every key here while
// it is shown (`handle`). A pointer presses a key by clicking it.
//
// `content` is {title, text, secret, submitLabel, maxLength, check, submit,
// cancel}: `check(value)` returns why a value cannot be submitted, or "";
// `submit(value)` and `cancel()` are called once the layer has closed. The
// value is cleared as it closes: it is kept nowhere here.
Rectangle {
    id: root
    property var content: null
    readonly property bool shown: content !== null
    signal sound(string name)

    property string value: ""
    property bool reveal: false
    property bool upper: false
    property bool symbols: false
    // The focus: row -1 is the field's Show/Hide, 0 to 3 the rows of ten
    // keys, 4 the bottom row; `unit` is the column, 0 to 9, which on the
    // bottom row falls on the key that covers it.
    property int row: 1
    property int unit: 0
    property string note: ""

    readonly property var letterRows: ["1234567890".split(""), "qwertyuiop".split(""), "asdfghjkl@".split(""),
                                       ["Aa", "z", "x", "c", "v", "b", "n", "m", "-", "_"]]
    readonly property var symbolRows: ["1234567890".split(""), ["!", "\"", "#", "$", "%", "&", "'", "(", ")", "*"],
                                       ["+", ",", ".", "/", ":", ";", "<", "=", ">", "?"],
                                       ["[", "\\", "]", "^", "`", "{", "|", "}", "~", "@"]]
    readonly property var rows: symbols ? symbolRows : letterRows
    readonly property var bottomKeys: [{ key: "page", from: 0, span: 2 }, { key: "space", from: 2, span: 4 },
                                   { key: "erase", from: 6, span: 2 }, { key: "submit", from: 8, span: 2 }]
    readonly property int maxLength: content && content.maxLength ? content.maxLength : 64

    function open(next) {
        value = ""
        reveal = false
        upper = false
        symbols = false
        row = 1
        unit = 0
        note = ""
        content = next
    }
    function bottomAt(u) { return bottomKeys.findIndex(b => u >= b.from && u < b.from + b.span) }
    function charOf(key) { return !symbols && upper && key.length === 1 && key >= "a" && key <= "z" ? key.toUpperCase() : key }
    function labelOf(key) {
        switch (key) {
        case "page": return symbols ? "abc" : "#+="
        case "space": return I18n.t("Space", "Espacio")
        case "erase": return I18n.t("Delete", "Borrar")
        case "submit": return content && content.submitLabel ? content.submitLabel : "OK"
        }
        return charOf(key)
    }

    function moveRow(step) {
        const next = Math.max(-1, Math.min(4, row + step))
        if (next === row)
            return
        row = next
        sound("move")
    }
    function moveUnit(step) {
        if (row === -1)
            return
        if (row === 4) {
            const at = bottomAt(unit)
            const next = Math.max(0, Math.min(bottomKeys.length - 1, at + step))
            if (next !== at) {
                unit = bottomKeys[next].from
                sound("move")
            }
            return
        }
        const next = Math.max(0, Math.min(9, unit + step))
        if (next !== unit) {
            unit = next
            sound("move")
        }
    }

    // Printable ASCII only: a Wi-Fi passphrase is made of nothing else.
    function type(text) {
        note = ""
        let refused = false
        for (const ch of text) {
            if (ch < " " || ch > "~") {
                refused = true
                continue
            }
            if (value.length >= maxLength) {
                note = I18n.t("No more characters fit.", "No caben más caracteres.")
                break
            }
            value += ch
        }
        if (refused)
            note = I18n.t("Only letters without accents, numbers and symbols.", "Solo letras sin acentos, números y símbolos.")
        sound("move")
    }
    function erase() {
        note = ""
        if (value.length === 0)
            return
        value = value.slice(0, -1)
        sound("back")
    }
    function press() {
        if (row === -1) {
            reveal = !reveal
            sound("move")
            return
        }
        if (row === 4) {
            switch (bottomKeys[bottomAt(unit)].key) {
            case "page": symbols = !symbols; sound("move"); return
            case "space": type(" "); return
            case "erase": erase(); return
            case "submit": submit(); return
            }
        }
        const key = rows[row][unit]
        if (key === "Aa") {
            upper = !upper
            sound("move")
            return
        }
        type(charOf(key))
    }
    function submit() {
        const why = content.check ? content.check(value) : ""
        if (why !== "") {
            note = why
            sound("error")
            return
        }
        const done = content.submit
        const text = value
        value = ""
        content = null
        sound("enter")
        done(text)
    }
    function cancel() {
        const done = content.cancel
        value = ""
        content = null
        sound("back")
        if (done)
            done()
    }
    // B: erase, then leave.
    function back() {
        if (value.length > 0)
            erase()
        else
            cancel()
    }

    // A key from Main: `text` is what a keyboard typed; a controller's keys
    // come without text (Gamepads), so they move and press.
    function handle(code, text) {
        if (text && text.length > 0) {
            if (text === "\r" || text === "\n") { submit(); return true }
            if (text === "\x1b") { cancel(); return true }
            if (text === "\b" || text === "\x7f") { erase(); return true }
            if (text >= " ") { type(text); return true }
        }
        switch (code) {
        case Qt.Key_Up: moveRow(-1); break
        case Qt.Key_Down: moveRow(1); break
        case Qt.Key_Left: moveUnit(-1); break
        case Qt.Key_Right: moveUnit(1); break
        case Qt.Key_Return: case Qt.Key_Enter: press(); break
        case Qt.Key_Escape: case Qt.Key_Back: back(); break
        case Qt.Key_Backspace: erase(); break
        default: return false
        }
        return true
    }
    function pressAt(r, u) {
        row = r
        unit = u
        press()
    }

    anchors.fill: parent
    color: Theme.rgba(8, 9, 11, 0.72)
    opacity: shown ? 1 : 0
    visible: opacity > 0
    Behavior on opacity { NumberAnimation { duration: 300; easing.type: Easing.BezierSpline; easing.bezierCurve: Theme.ease } }
    MouseArea { anchors.fill: parent; enabled: root.shown }
    // What it last showed stays while it fades out; the value never does.
    property var shownContent: ({ title: "", text: "", secret: true })
    onContentChanged: if (content) shownContent = content

    component KeyCap: Rectangle {
        id: cap
        property string label
        property bool on: false
        property bool lit: false
        signal pressed()
        height: 68
        radius: 10
        color: on ? Theme.alpha(Theme.accent, 0.12) : lit ? Theme.rgba(255, 255, 255, 0.10) : Theme.rgba(255, 255, 255, 0.035)
        border.width: on ? 2 : 1
        border.color: on ? Theme.accent : Theme.rgba(255, 255, 255, 0.06)
        UiText {
            anchors.centerIn: parent
            text: cap.label
            size: cap.label.length > 1 ? 24 : 28
            color: Theme.moon
        }
        MouseArea {
            anchors.fill: parent
            enabled: root.shown
            onClicked: cap.pressed()
        }
    }

    Rectangle {
        anchors.centerIn: parent
        width: 1040
        height: box.height + 96
        radius: 24
        color: Theme.dialog
        border.width: 1
        border.color: Theme.rgba(255, 255, 255, 0.08)

        Column {
            id: box
            x: 48
            y: 48
            width: parent.width - 96
            readonly property real keyWidth: (width - 9 * 10) / 10
            UiText {
                width: parent.width
                text: root.shownContent.title || ""
                size: 40
                weight: 700
                stretch: 118
                wrapMode: Text.WordWrap
            }
            Item { width: 1; height: 12 }
            UiText {
                width: parent.width
                text: root.shownContent.text || ""
                size: 24
                color: Theme.ash
                wrapMode: Text.WordWrap
            }
            Item { width: 1; height: 22 }
            Row {
                spacing: 10
                Rectangle {
                    id: field
                    width: box.width - showKey.width - 10
                    height: 68
                    radius: 12
                    color: Theme.rgba(255, 255, 255, 0.05)
                    border.width: 1
                    border.color: Theme.line
                    clip: true
                    UiText {
                        id: shownValue
                        x: Math.min(24, field.width - 24 - width - caret.width)
                        anchors.verticalCenter: parent.verticalCenter
                        text: root.reveal || !root.shownContent.secret ? root.value : "•".repeat(root.value.length)
                        size: 30
                        color: Theme.moon
                    }
                    Rectangle {
                        id: caret
                        x: shownValue.x + shownValue.width + 3
                        anchors.verticalCenter: parent.verticalCenter
                        width: 3
                        height: 34
                        color: Theme.accent
                    }
                }
                KeyCap {
                    id: showKey
                    width: 2 * box.keyWidth + 10
                    label: root.reveal ? I18n.t("Hide", "Ocultar") : I18n.t("Show", "Mostrar")
                    on: root.row === -1
                    visible: root.shownContent.secret === true
                    onPressed: root.pressAt(-1, root.unit)
                }
            }
            Item { width: 1; height: 10 }
            UiText {
                width: parent.width
                height: 30
                text: root.note
                size: 21
                color: Theme.accent
                elide: Text.ElideRight
            }
            Item { width: 1; height: 8 }
            Column {
                spacing: 10
                Repeater {
                    model: 4
                    Row {
                        id: keyRow
                        required property int index
                        spacing: 10
                        Repeater {
                            model: 10
                            KeyCap {
                                required property int index
                                width: box.keyWidth
                                label: root.labelOf(root.rows[keyRow.index][index])
                                on: root.row === keyRow.index && root.unit === index
                                lit: root.rows[keyRow.index][index] === "Aa" && root.upper
                                onPressed: root.pressAt(keyRow.index, index)
                            }
                        }
                    }
                }
                Row {
                    spacing: 10
                    Repeater {
                        model: root.bottomKeys
                        KeyCap {
                            required property var modelData
                            required property int index
                            width: modelData.span * box.keyWidth + (modelData.span - 1) * 10
                            label: root.labelOf(modelData.key)
                            on: root.row === 4 && root.bottomAt(root.unit) === index
                            lit: modelData.key === "submit"
                            onPressed: root.pressAt(4, modelData.from)
                        }
                    }
                }
            }
        }
    }
}

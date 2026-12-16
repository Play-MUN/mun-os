pragma Singleton
import QtQuick

// The interface's design values: colours, the typeface and its weights, and
// the scale. Sizes everywhere are written in the design's own units, the
// pixels of a 1920x1080 screen; `unit` is how many real pixels one of them
// takes on the screen in use (Stage.qml sets it).
QtObject {
    property real unit: 1

    readonly property color night: "#0B1420"
    readonly property color ivory: "#F3EBDD"
    readonly property color muted: "#B8B4AE"
    readonly property color accent: "#FFC000"
    readonly property color glow: "#FF9D00"
    readonly property color line: "#D8CFBC"
    // Where a game is kept, under its title: sampled from the design.
    readonly property color origin: "#E3C58E"
    // How opaque the dark plates are over the sky or a game's world (the
    // game's panel, the search field, Universe's cards): enough for their
    // text, little enough that what is behind them still shows.
    readonly property real plate: 0.5
    readonly property real plateFocused: 0.65

    readonly property string family: "Outfit"
    readonly property int light: 300
    readonly property int regular: 400
    readonly property int semibold: 600

    // Whole pixels: text and hairlines stay sharp.
    function px(units) { return Math.round(units * unit) }
    // "rrggbb", as the stage's image provider takes a colour.
    function hex(colour) { return colour.toString().slice(-6) }
    function withAlpha(colour, alpha) { return Qt.rgba(colour.r, colour.g, colour.b, alpha) }
}

import QtQuick
import MUN.Shell

// A game's pre-screen: entered, the game has the screen. A game whose MUN
// Shape brings its world in has it fill the screen (GameWorld), and over it
// only what is the game's: the time and its name at the top (WorldTop), its
// row at the foot (WorldRow). A game without a world is laid out as Home
// lays out a game (WorldPanel): its title, where it is kept and its row on
// the left, its cover on the right, under the stage's bar. Nothing of the
// dashboard's arc: B goes back there.
Item {
    id: root
    property string title
    property string origin
    property string cover          // image://stage/cover/... or ""
    property var actions: []       // [{ key, label, value, icon }]
    property int index: 0
    // The game's world is on screen, coming in or leaving (GameWorld.present).
    property bool worldShown: false
    // The stage's top bar, for the time, the network and the moon.
    property var bar

    // Where the time ends while it is in the middle of the top, or 0.
    readonly property real clockFoot: visible && worldShown ? top.clockFoot : 0

    WorldTop {
        id: top
        visible: root.worldShown
        anchors.fill: parent
        bar: root.bar
        title: root.title
        rowLeft: row.rowLeft
        rowRight: row.rowRight
    }
    WorldRow {
        id: row
        visible: root.worldShown
        anchors.fill: parent
        actions: root.actions
        index: root.index
    }
    WorldPanel {
        objectName: "stageWorldPlain"
        visible: !root.worldShown
        anchors.fill: parent
        title: root.title
        origin: root.origin
        cover: root.cover
        actions: root.actions
        index: root.index
    }
}

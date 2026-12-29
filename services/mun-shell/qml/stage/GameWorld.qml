import QtQuick
import MUN.Shell

// The world of the game chosen, behind everything the stage draws over
// its landscape: the game's MUN Shape identity comes in as its world is
// entered and leaves as it is left (src/shape.h, "Presence"). A game
// without an identity draws nothing here, and the landscape stays.
//
// `card`: the record of the game whose identity it is, as CardClient gives
// a medium's; empty, none. `open`: that game's world is entered. Without it
// the world is only shown behind a screen (Home): it comes and goes with a
// short fade, and the sounds stay MUN's. `orb`: where the identity comes in
// from, in this item.
Item {
    id: root
    property var card: ({})
    property bool open: false
    property point orb: Qt.point(width / 2, height / 2)
    // Play is in focus in the world; a game is starting; a dialog is over
    // the world. For the motion's reactions and the game's menu sounds.
    property bool playFocused: false
    property bool starting: false
    property bool covered: false
    // The world stops where it is, its last picture on screen, and goes on
    // from there: not while it comes in or leaves, which it does whole.
    property bool held: false
    readonly property bool moving: !held || Shape.phase !== "present"
    // The events given to the game's motion (docs/shape-motion.md), the
    // last one and how many: what a check reads.
    property string lastEvent: ""
    property int events: 0
    function tell(name) {
        lastEvent = name
        ++events
        motion.event(name)
    }
    // A launch refused, or over before the game started: what the launch
    // changed in the motion goes back.
    function refused() { tell("launch.refused") }
    readonly property bool focusOnPlay: playFocused && Shape.phase === "present"
    onFocusOnPlayChanged: tell(focusOnPlay ? "focus.play" : "focus.away")
    onStartingChanged: if (starting && present) tell("launch")
    // The game's menu sounds, when it has them, the player wants them, MUN
    // Shape is shown in full and its identity has come in; under a dialog
    // the sounds are MUN's.
    Binding {
        target: SystemSounds
        property: "gameSounds"
        value: root.open && ShellSettings.gameSounds && ShellSettings.shapeMode === "full" && !root.covered
               && (Shape.phase === "present" || (Shape.phase === "entering" && Shape.objectProgress >= 1))
    }
    readonly property string shapeSounds: JSON.stringify(Shape.sounds)
    onShapeSoundsChanged: SystemSounds.useGameSounds(Shape.sounds)
    // The stage's own light, which its backdrop has; a game's world brings
    // its own and draws no ground of the stage's (below).
    property color glow: Tokens.glow
    // The game's world, or its motion, is on screen.
    readonly property bool drawn: (world.visible && world.drawn) || motion.visible
    // The identity came in with its world entered, and leaves as such.
    property bool entered: false
    // How much of a world shown behind a screen is there, 0 to 1.
    readonly property real behind: entered || !drawn ? 0 : Shape.phase === "present" ? 1 : Shape.progress
    // For the journal, when the world is really seen: its first picture, the
    // faintest of its fade, and the world whole.
    readonly property bool seen: drawn && Shape.progress > 0
    readonly property bool whole: drawn && Shape.phase === "present"
    onSeenChanged: if (seen) FrameWatch.tellShown("the world's first picture")
    onWholeChanged: if (whole) FrameWatch.tellShown("the world whole")
    // The identity has nothing to draw: colours or sounds alone.
    readonly property bool bare: Shape.phase !== "none" && !hasMotion && Object.keys(Shape.world).length === 0

    Binding { target: Shape; property: "behind"; value: !root.open }
    Binding { target: Shape; property: "card"; value: root.card }
    Binding { target: Shape; property: "mode"; value: ShellSettings.shapeMode }
    Binding { target: Shape; property: "arrival"; value: CardClient.arrival }
    Binding { target: Shape; property: "orb"; value: root.orb }

    readonly property bool hasMotion: Object.keys(Shape.motion).length > 0
    readonly property bool mayBegin: Shape.phase === "ready" && world.ready
                                     && (!hasMotion || motion.drawn || motion.failed)
    onMayBeginChanged: if (mayBegin) Qt.callLater(begin)
    // In with the package's transition and its seconds, out a little
    // shorter, the way it came if it had not finished coming in; a fade
    // with Reduce motion.
    function begin() {
        if (!mayBegin)
            return
        entered = open
        Shape.begin(ShellSettings.reduceMotion || !entered ? "fade" : Shape.transitionIn)
        presence.stop()
        presence.from = 0
        presence.to = 1
        presence.duration = !entered ? behindFade : Math.round((ShellSettings.reduceMotion ? 0.8 : Shape.seconds) * 1000)
        presence.start()
    }
    readonly property int behindFade: 550
    function leave() {
        const unfinished = presence.running && presence.to === 1
        presence.stop()
        Shape.leaveWith(ShellSettings.reduceMotion || !entered ? "fade" : unfinished ? Shape.kind : Shape.transitionOut)
        presence.from = Shape.progress
        presence.to = 0
        presence.duration = Math.max(1, Math.round((!entered ? behindFade / 1000 : unfinished ? 0.5
                                                    : Math.min(2.4, Math.max(0.8, Shape.seconds * 0.75)))
                                                   * 1000 * Shape.progress))
        presence.start()
    }
    Connections {
        target: Shape
        function onPhaseChanged() {
            if (Shape.phase === "leaving") {
                if (ShellSettings.systemSounds && root.entered)
                    SystemSounds.play("shape_exit")
                root.leave()
            }
            // In after an insertion or after a game, and out.
            if (Shape.phase === "entering")
                root.tell(Shape.entry === "arrival" ? "arrive" : "return")
            else if (Shape.phase === "leaving")
                root.tell("leave")
        }
    }
    NumberAnimation {
        id: presence
        target: Shape
        property: "progress"
        onFinished: to === 1 ? Shape.arrived() : Shape.left()
    }
    // Navigation first (src/framewatch.h): while a world is drawn, keys
    // that take too long to show step the world down one level. The world
    // gives way; the stage does not change. A key during the world's own
    // transition is timed and not judged.
    Binding { target: FrameWatch; property: "judging"; value: world.drawn }
    Binding { target: FrameWatch; property: "animating"; value: presence.running }
    Connections {
        target: FrameWatch
        function onStrained(why) { world.stepDown(why) }
    }

    readonly property bool present: Shape.phase === "entering" || Shape.phase === "present" || Shape.phase === "leaving"
    ShapeWorld {
        id: world
        objectName: "stageWorld"
        anchors.fill: parent
        visible: root.present
        // The v1 world, unless the package's motion plays in its place.
        world: !root.hasMotion || motion.failed ? Shape.world : ({})
        root: Shape.root
        transition: Shape.kind
        progress: Shape.progress
        orb: root.orb
        scrimColour: Tokens.night
        running: visible && root.moving
        still: ShellSettings.reduceMotion
        frontLight: Shape.glow.valid ? Shape.glow : Shape.ambient.valid ? Shape.ambient : Tokens.glow
        frontAccent: Shape.focus
    }
    MotionScene {
        id: motion
        objectName: "stageMotion"
        anchors.fill: parent
        source: ({ motion: Shape.motion, root: Shape.root, insertion: Shape.insertion })
        disc: root.orb
        visible: drawn && root.present
        opacity: Shape.phase === "present" ? 1 : Math.min(1, Shape.progress)
        running: visible && root.moving
        still: ShellSettings.reduceMotion
    }
    // No ground of the stage's over a game's world: the world fills the
    // screen, and only the arc and its hints are drawn over it. The ground
    // and its horizon belong to the stage without a game.
}

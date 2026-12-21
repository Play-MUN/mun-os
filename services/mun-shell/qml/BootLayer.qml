pragma ComponentBehavior: Bound
// Bound: the Loader's component reads `root`, this file's id.
import QtQuick
import MUN.Shell

// The console turning on, once per boot: MUN's short intro (ShortIntro,
// src/shortintro.h), 5 s over the start-up sound; and off.
//
// One clock, t, in seconds of the sound (BootClock, src/startupclock.h). While
// the sound plays and can be trusted, t is what has been heard of it
// (SystemSounds.heard), read on every frame: the picture follows what is
// heard, even when the device is slow to start or falls behind while the
// system loads. The screen stays black while the sound waits for its device
// (up to 3 s), and the picture holds while the sound stalls (up to 2 s), then
// follows it again. A sound that does not start, does not advance from its
// start, stalls longer, goes back, runs at a wrong speed or whose device
// keeps recovering is no longer followed: t goes on alone, at real speed,
// from where it was, never back and never again from the start. With the
// interface sounds off or no device, t runs alone from the start. Every
// change of clock is one line in the journal.
//
// The system loads meanwhile. Once the card service and the launcher have
// answered (`ready`), "A Skip" shows at the bottom right, and A (or Enter,
// or Space) ends the start-up: the sound fades out in 0.1 s and Home comes
// in. Until then no key does anything. When the intro is over (its sound's
// length, ShortIntro.end), Home comes in if the system is ready; if it is
// not, the mark stays, still, until it is, or kReady after the start
// whatever it does. powerOff() brings the black back while the system shuts
// down.
//
// The start-up's sound is a file the image carries (services/mun-shell/
// startup.wav; SystemSounds reads it: src/systemsounds.h). Without it there
// is no intro: the screen stays black until the system is ready, or kReady
// after the start, and Home comes in. The intro never holds the console
// back beyond its own 5 s.
//
// Before the start-up begins the screen is black, as the intro begins (the
// picture the system shows before the shell runs is this layer's first
// frame, made at build time: deploy/standby-frame.py).
//
// The picture exists only while the layer is visible: once it has faded
// out, the loader below lets it go, its frames with it, and powerOff()
// brings it back for the black.
Rectangle {
    id: root
    // Shown: the layer covers the screen.
    property bool shown: true
    // Seconds into the start-up sound; below 0, nothing is lit yet.
    property real t: -1
    // The intro is on screen, waits for the sound device before it, or its
    // mark waits for the system after it.
    readonly property bool playing: running || waiting || warming
    property bool running: false
    property bool waiting: false
    // Before the start-up's sound, the device has to have played its
    // silence for kWarm (2 s, or what the unit gives: SystemSounds.warm): a
    // display hears a stream only a moment after it starts (on a board's
    // HDMI display, about two seconds), and the
    // sound's first notes would be lost while the picture moved. main.cpp
    // opens the device as the shell starts, so this is usually over before
    // the interface has loaded; otherwise the screen stays black. Played
    // well, not just open (SystemSounds.playingFor()). While a device is
    // expected (SystemSounds.expecting()) the start-up waits for it to come;
    // once it has (opened at least once), for it to play well, up to
    // kWarm + kWarmLimit from then. Without a device, and none expected, it
    // does not wait; for one that is open but does not play well, up to
    // kWarmLimit.
    readonly property int kWarm: SystemSounds.warm
    readonly property int kWarmLimit: 3000
    property bool warming: false
    // When start() was called (the wall clock, in milliseconds).
    property double warmFrom: 0
    property bool leaving: false
    // Standby: shown before the intro begins, the screen black (the
    // standby frame's scene grabs it: deploy/standby.qml).
    readonly property bool standby: shown && !leaving && !running && !waiting && t < 0
    property bool late: false
    readonly property bool ready: CardClient.readerAvailable && LaunchClient.available
    readonly property bool canSkip: playing && ready && !leaving
    // The image carries the start-up's sound: there is an intro.
    readonly property bool hasIntro: SystemSounds.has("startup")
    signal finished()

    readonly property int kReady: 20000

    BootClock { id: clock }

    function start() {
        late = false
        leaving = false
        waiting = false
        t = -1
        ready_.restart()
        // Before soundReady() is asked: it counts its wait for an open
        // device from here, and from zero that wait would be over already.
        warmFrom = Date.now()
        if (!hasIntro) {
            // No intro: black until the system is ready.
            waiting = true
            if (ready)
                leave()
        } else if (!ShellSettings.systemSounds) {
            running = true
            clock.begin(false, 0)
        } else if (soundReady()) {
            begin()
        } else {
            warming = true
            warm.start()
        }
    }
    // The device has played well long enough, or there is none to wait for.
    function soundReady() {
        if (SystemSounds.playingFor() * 1000 >= kWarm)
            return true
        // It came and does not play well: the start-up goes on without it.
        if (SystemSounds.sinceFirstOpen() * 1000 >= kWarm + kWarmLimit)
            return true
        if (SystemSounds.expecting())
            return false
        if (!SystemSounds.deviceOpen())
            return true
        return Date.now() - warmFrom >= kWarmLimit
    }
    function begin() {
        running = true
        clock.begin(true, SystemSounds.recoveries())
        SystemSounds.play("startup")
    }
    function tick() {
        t = clock.tick(SystemSounds.heard("startup"), SystemSounds.recoveries())
        if (t >= times.end && running && !waiting && !leaving) {
            if (ready || late) {
                leave()
            } else {
                // The mark stays, still, until the system is ready.
                waiting = true
                running = false
            }
        }
    }
    function skip() {
        if (!canSkip)
            return
        SystemSounds.stop("startup")
        leave()
    }
    function leave() {
        leaving = true
        waiting = false
        warming = false
        running = false
        warm.stop()
        ready_.stop()
        // Home takes the screen before the layer lets it go (Main.qml keeps
        // the sound device open while either has it).
        finished()
        shown = false
    }
    function powerOff() {
        running = false
        waiting = false
        warming = false
        leaving = false
        warm.stop()
        ready_.stop()
        t = -1
        shown = true
    }

    onReadyChanged: if (waiting && ready) leave()

    FrameAnimation {
        running: root.running
        onTriggered: root.tick()
    }
    // The sound device before the start-up (kWarm): checked until it has
    // played long enough, or until none is expected any more.
    Timer {
        id: warm
        interval: 50
        repeat: true
        onTriggered: {
            if (!root.soundReady())
                return
            warm.stop()
            const playing = SystemSounds.playingFor()
            console.info("mun-shell: start-up: waited " + ((Date.now() - root.warmFrom) / 1000).toFixed(2)
                         + " s for the sound device: "
                         + (playing >= 0 ? "it had played well for " + playing.toFixed(2) + " s"
                            : SystemSounds.sinceFirstOpen() >= 0 ? "it came but did not play well" : "none came"))
            root.warming = false
            root.begin()
        }
    }
    Connections {
        target: SystemSounds
        // The sound started after the picture had gone on alone (a slow
        // device): followed again.
        function onStarted(name) {
            if (name === "startup" && root.running)
                clock.started()
        }
        // No device: the picture does not wait for a sound that will not come.
        function onDropped(name) {
            if (name === "startup" && root.running)
                clock.dropped()
        }
    }
    Timer {
        id: ready_
        interval: root.kReady
        onTriggered: {
            root.late = true
            if (root.waiting)
                root.leave()
        }
    }

    anchors.fill: parent
    color: "#000000"
    opacity: shown ? 1 : 0
    visible: opacity > 0
    Behavior on opacity { NumberAnimation { duration: 500; easing.type: Easing.BezierSpline; easing.bezierCurve: Theme.ease } }

    // The intro's length, from one that never paints.
    ShortIntro { id: times; visible: false }

    Loader {
        anchors.fill: parent
        active: root.visible
        sourceComponent: Component {
            Item {
                ShortIntro {
                    objectName: "shortIntro"
                    anchors.fill: parent
                    visible: root.hasIntro
                    t: root.t
                }

                // A Skip, once the system is ready: as Home's key hints are.
                Row {
                    objectName: "skipHint"
                    anchors.right: parent.right
                    anchors.rightMargin: Theme.gutter
                    anchors.bottom: parent.bottom
                    anchors.bottomMargin: 60
                    spacing: 12
                    opacity: root.canSkip && root.hasIntro ? 1 : 0
                    visible: opacity > 0
                    Behavior on opacity { NumberAnimation { duration: 400; easing.type: Easing.BezierSpline; easing.bezierCurve: Theme.ease } }
                    Rectangle {
                        width: 36
                        height: 36
                        radius: 18
                        color: "transparent"
                        border.width: 2
                        border.color: Theme.ash
                        UiText {
                            anchors.centerIn: parent
                            text: "A"
                            size: 17
                            weight: 700
                            color: Theme.moon
                        }
                    }
                    UiText {
                        anchors.verticalCenter: parent.verticalCenter
                        text: I18n.t("Skip", "Saltar")
                        size: 23
                        color: Theme.ash
                    }
                }
            }
        }
    }
}

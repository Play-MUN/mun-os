import QtQuick
import MUN.Shell

// A scene of tests/behaviour.py: what the shell tells the front display's
// service (src/frontdisplay.h), against a stand-in on MUN_DISPLAYD_SOCKET.
// With CONFIG's "dashboard" the dashboard is told as the scene is made, as
// Stage.qml's afterStart() does on a start without the start-up. Then
// CONFIG's steps run one after another, each `wait` milliseconds after the
// one before: {"wait": ms, "set": {property: value}} changes ShellSettings.
// It prints FRONT done and quits.
Item {
    readonly property var config: CONFIG
    property int step: 0

    Component.onCompleted: {
        if (config.dashboard)
            FrontDisplay.dashboard()
        next.interval = config.steps.length ? config.steps[0].wait : 0
        next.start()
    }

    Timer {
        id: next
        onTriggered: {
            if (step < config.steps.length) {
                const set = config.steps[step].set || {}
                for (const key in set)
                    ShellSettings[key] = set[key]
                step += 1
            }
            if (step < config.steps.length) {
                interval = config.steps[step].wait
                start()
            } else {
                console.log("FRONT done")
                Qt.quit()
            }
        }
    }
}

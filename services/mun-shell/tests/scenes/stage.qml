import QtQuick
import MUN.Shell

// A scene of tests/behaviour.py: the stage (qml/stage/Stage.qml) in a window
// of CONFIG's size, driven by CONFIG.steps in order, each `wait` ms after
// the one before: `move` (a step along the navigation arc, that destination
// then opened, a shortcut), `key` (a key,
// by name, as the keyboard or a controller sends it), `probe` (a PROBE
// line: the destination, the texts, where each destination's node stands
// and how many frames the window has drawn so far), `grab` (the window to a
// PPM file, a GRAB line), `controllers` (what the console's input would
// report: known, pads, keyboards; src/controllers.h) and, after the last,
// the end. The scene is the stage itself, as a window of its own.
Stage {
    id: stage
    readonly property var config: CONFIG
    property int frames: 0
    property int next: 0
    // Every opacity Restart has had on the arc since the probe before.
    property var fades: null

    visibility: Window.Windowed
    width: config.width
    height: config.height
    onFrameSwapped: ++frames

    function find(item, name) {
        if (item.objectName === name)
            return item
        for (const child of item.children) {
            const found = stage.find(child, name)
            if (found)
                return found
        }
        return null
    }

    // The tiles on screen: each one's title and whether its cover is drawn.
    function covers(item, found) {
        found = found || []
        for (const child of item.children) {
            if (child.cover !== undefined && child.origin !== undefined) {
                let ready = false
                const look = at => {
                    for (const c of at.children) {
                        if (c.status !== undefined && c.sourceSize !== undefined && c.status === Image.Ready)
                            ready = true
                        look(c)
                    }
                }
                look(child)
                found.push({ title: child.title, origin: child.origin, selected: child.selected, drawn: ready })
            } else {
                stage.covers(child, found)
            }
        }
        return found
    }

    // The ways on the welcome shows when the answer could not be kept.
    function failedWays() {
        if (!stage.find(stage.contentItem, "stageWelcomeFailed").visible)
            return []
        return ["again", "without", "unsaved"].map(key => ({ key: key, option: stage.find(stage.contentItem, "stageWelcome-failed-" + key) }))
            .filter(way => way.option).map(way => ({ key: way.key, chosen: way.option.chosen }))
    }

    function probe(label) {
        const arc = stage.find(stage.contentItem, "stageArc")
        const nodes = {}
        for (const destination of arc.destinations) {
            const node = stage.find(arc, "stageNav-" + destination.key)
            const at = node.mapToItem(null, 0, 0)
            nodes[destination.key] = { x: at.x, y: at.y, chosen: node.chosen, shown: node.visible ? node.opacity : 0 }
        }
        const faded = stage.fades || []
        if (stage.fades === null) {
            const restart = stage.find(arc, "stageNav-restart")
            restart.opacityChanged.connect(() => stage.fades.push(restart.opacity))
        }
        stage.fades = []
        const settings = stage.find(stage.contentItem, "stageSettings")
        const games = stage.find(stage.contentItem, "stageGames")
        const option = settings.options[settings.optionIndex]
        console.log("PROBE " + JSON.stringify({
            label: label, frames: stage.frames, destination: stage.destination, unit: Tokens.unit, zone: stage.zone,
            arc: (a => ({ current: a.currentKey, opened: a.openedKey, active: a.active }))(stage.find(stage.contentItem, "stageArc")),
            // The pads in the top bar: shown at all, and each one's battery as drawn ("" when hidden).
            pads: (() => {
                const batteries = []
                const walk = item => {
                    for (const child of item.children) {
                        if (child.objectName === "stagePadBattery")
                            batteries.push(child.visible ? child.text : "")
                        walk(child)
                    }
                }
                walk(stage.contentItem)
                return { shown: stage.find(stage.contentItem, "stagePads").visible, batteries: batteries }
            })(),
            powered: stage.powered, intro: stage.find(stage.contentItem, "shortIntro") !== null,
            // `plate`: what it says after the first start, once it is asked.
            pairing: (p => ({ shown: p.shown, phase: p.phase, name: p.name, left: p.secondsLeft, address: p.address,
                              whole: p.shown && p.bilingual,
                              marks: { large: stage.find(p, "stagePairingMark").visible,
                                       bar: stage.find(stage.contentItem, "stageBarMark").visible },
                              veil: stage.find(p, "stagePairingVeil").opacity,
                              plate: stage.find(p, "stagePairingPlate").up ? [stage.find(p, "stagePairingAsk").text,
                                                                             stage.find(p, "stagePairingHow").text] : null }))(
                stage.find(stage.contentItem, "stagePairing")),
            welcome: stage.find(stage.contentItem, "stageWelcome").shown,
            welcomeStep: stage.find(stage.contentItem, "stageWelcome").step,
            internetChoice: stage.find(stage.contentItem, "stageWelcome").internetChoice === 0 ? "yes" : "no",
            // The answer being kept, the wait said, and the choice when it
            // could not be.
            keeping: stage.find(stage.contentItem, "stageWelcome").keeping,
            waiting: stage.find(stage.contentItem, "stageWelcomeWait").visible,
            failed: (stage.failedWays().find(way => way.chosen) || { key: "" }).key,
            failedWays: stage.failedWays().map(way => way.key),
            welcomed: ShellSettings.welcomed, language: ShellSettings.language, internet: NetworkControl.internet,
            header: stage.find(stage.contentItem, "stageHeader").visible
                ? stage.find(stage.contentItem, "stageHeader").title : "",
            network: stage.find(stage.contentItem, "stageNetwork").text,
            clock: stage.find(stage.contentItem, "stageClock").text,
            family: stage.find(stage.contentItem, "stageClock").fontInfo.family,
            backdrop: stage.find(stage.contentItem, "stageBackdrop").status === Image.Ready,
            moon: stage.find(stage.contentItem, "stageMoon").status === Image.Ready,
            nodes: nodes, fades: faded,
            settings: { shown: settings.visible, active: settings.active, level: settings.level, section: settings.sectionKey,
                        sections: settings.sections.map(s => s.key),
                        options: settings.options.map(o => ({ kind: o.kind, label: o.label, value: o.value || "" })),
                        option: option ? option.label : "", note: settings.note },
            dialog: stage.modal ? { title: stage.modal.title, actions: stage.modal.actions.map(a => a.label),
                                    text: stage.modal.text || "", facts: stage.modal.facts || [],
                                    selected: stage.modalIndex } : null,
            games: { shown: games.visible, active: games.active, area: games.area, top: games.topIndex,
                     filter: games.filters[games.filterIndex].key, query: games.query, note: games.note,
                     titles: games.games.map(g => g.title), places: games.games.map(g => g.places.join("+")),
                     focus: games.focused ? games.focused.title : "", firstRow: games.firstRow,
                     focusKey: games.focused ? games.focused.key : "",
                     covers: stage.covers(games),
                     more: (m => ({ shown: m.visible, selected: m.selected, place: m.place }))(
                         stage.find(games, "stageMoreGames")) },
            universe: (u => ({ shown: u.visible, active: u.active, index: u.index, parts: u.parts.map(p => p.title),
                               state: stage.find(u, "stageUniverseState").text, text: stage.find(u, "stageUniverseText").text,
                               // The pictures that show at the right, by their part.
                               pictures: u.parts.map(p => p.key)
                                   .filter(key => stage.find(stage.contentItem, "stageScene-" + key).opacity > 0) }))(
                stage.find(stage.contentItem, "stageUniverse")),
            notice: (n => n.shown ? { text: stage.find(n, "stageNoticeText").text, detail: stage.find(n, "stageNoticeDetail").text,
                                      icon: n.notice.icon } : null)(stage.find(stage.contentItem, "stageNotices")),
            // Where the notice's plate and the time in a game's world are, top and foot.
            tops: ["stageNotice", "stageWorldClockGlass"].map(name => stage.find(stage.contentItem, name)).map(
                item => (at => [at.y, at.y + item.height])(item.mapToItem(stage.contentItem, 0, 0))),
            badge: (h => h.visible ? h.badge : "")(stage.find(stage.contentItem, "stageHeader")),
            hints: stage.find(stage.contentItem, "stageHints") ? stage.find(stage.contentItem, "stageHints").hints.map(h => h.button) : [],
            starting: stage.starting,
            home: (() => {
                const home = stage.find(stage.contentItem, "stageHome")
                const words = name => (label => label.visible ? label.text : "")(stage.find(home, "stageHome" + name))
                const drawn = image => image.visible && image.opacity > 0 && image.status === Image.Ready
                return { shown: home.visible, chosen: home.chosen, active: home.active, mode: home.mode, eyebrow: words("Eyebrow"),
                         title: words("Title"), place: words("Place"), when: words("When"), note: words("Note"),
                         actions: home.actions.map(a => a.label), action: home.action, focused: home.focused,
                         cover: drawn(stage.find(home, "stageHomeCover")), fan: stage.find(home, "stageHomeFan").visible,
                         behind: stage.find(stage.contentItem, "stageWorld").parent.behind,
                         motion: (m => ({ running: m.running, ticks: m.ticks, steps: m.steps, things: m.things }))(
                             stage.find(stage.contentItem, "stageMotion")),
                         ground: drawn(stage.find(stage.contentItem, "stageHomeGround").children[2]),
                         room: drawn(stage.find(stage.contentItem, "stageRoom")), last: ShellSettings.lastGame }
            })(),
            world: (() => {
                const panel = stage.find(stage.contentItem, "stageWorldPanel")
                const cover = stage.find(panel, "stageWorldCover")
                return { open: games.worldOpen, index: games.worldIndex, title: panel.visible ? panel.title : "",
                         titleCut: stage.find(panel, "stageWorldTitle").truncated,
                         actions: games.worldOpen ? games.worldActions.map(a => a.label) : [],
                         drawn: stage.find(stage.contentItem, "stageWorld").parent.drawn, phase: Shape.phase, source: Shape.source,
                         sounds: SystemSounds.gameSounds,
                         detail: stage.find(stage.contentItem, "stageWorld").detail,
                         event: stage.find(stage.contentItem, "stageWorld").parent.lastEvent,
                         events: stage.find(stage.contentItem, "stageWorld").parent.events,
                         cover: cover.visible && cover.status === Image.Ready,
                         ground: (() => { const g = stage.find(stage.contentItem, "stageWorldGround"); return !!g && g.visible })(),
                         // The dashboard's own parts, which a game's pre-screen leaves out.
                         dashboard: ["stageArc", "stageBar", "stageHints"].filter(n => stage.find(stage.contentItem, n).visible),
                         row: stage.find(stage.contentItem, "stageWorldRow").visible,
                         // The unfocused actions share the same proof as the words above them.
                         // An extra highlight over a plain plate invalidates that proof.
                         rowPlates: (() => {
                             const result = []
                             const row = stage.find(stage.contentItem, "stageWorldRow")
                             for (const pill of row.children) {
                                 if (pill.focused !== false || !pill.visible)
                                     continue
                                 for (const glass of pill.children) {
                                     if (glass.around === pill && glass.visible)
                                         result.push({ plate: String(glass.color).slice(-6), opacity: glass.color.a * glass.opacity,
                                                       plain: !glass.gradient && !Array.from(glass.children).some(item => item.visible) })
                                 }
                             }
                             return result
                         })(),
                         // What stands on the world itself: each word, its colour, and the glass behind it.
                         words: ["Mark", "Clock", "Name", "Note"].map(key => {
                             const word = stage.find(stage.contentItem, "stageWorld" + key)
                             const glass = stage.find(stage.contentItem, "stageWorld" + key + "Glass")
                             const box = item => { const at = item.mapToItem(null, 0, 0); return [at.x, at.y, at.x + item.width, at.y + item.height] }
                             return { key: key, shown: word.visible && word.width > 0, glassShown: glass.visible,
                                      colour: String(word.colour || word.color).slice(-6), plate: String(glass.color).slice(-6),
                                      opacity: glass.color.a * glass.opacity, box: box(word), glass: box(glass) }
                         }),
                         plain: stage.find(stage.contentItem, "stageWorldPlain").visible }
            })(),
            dark: stage.goingDown,
            dimmed: stage.dimmed, veil: stage.find(stage.contentItem, "stageVeil").opacity,
            safe: (() => {
                const c = stage.find(stage.contentItem, "stageContent"), h = stage.find(stage.contentItem, "stageHints")
                const head = stage.find(stage.contentItem, "stageHeader")
                const corner = h.mapToItem(null, h.width, h.height), top = head.mapToItem(null, 0, 0)
                return { scale: c.scale, hintsRight: corner.x, hintsBottom: corner.y, headerX: top.x, headerY: top.y }
            })(),
            safeArea: ShellSettings.safeArea, language: ShellSettings.language
        }))
    }

    readonly property var keyCodes: ({ up: Qt.Key_Up, down: Qt.Key_Down, left: Qt.Key_Left, right: Qt.Key_Right,
                                       a: Qt.Key_A, b: Qt.Key_B })

    // A saturated interface thread (`load`, ms): every turn of the event
    // loop is held that long, so a key waits behind it for its frame.
    Timer {
        id: load
        property int busy: 0
        running: busy > 0
        repeat: true
        interval: 1
        onTriggered: {
            const until = Date.now() + busy
            while (Date.now() < until) {}
        }
    }

    Timer {
        id: clock
        running: true
        interval: stage.config.steps[0].wait
        onTriggered: {
            const step = stage.config.steps[stage.next++]
            if (step.move) {
                // A shortcut to a destination: along the arc, then opened,
                // as A on it opens it (without going into its screen).
                const navArc = stage.find(stage.contentItem, "stageArc")
                navArc.move(step.move)
                navArc.opened = navArc.current
            }
            if (step.key)
                stage.key(stage.keyCodes[step.key], "")
            if (step.release)
                stage.keyReleased(stage.keyCodes[step.release])
            if (step.set)
                for (const name in step.set)
                    stage[name] = step.set[name]
            // What the console's input would report (src/controllers.h).
            if (step.patience)
                stage.find(stage.contentItem, "stageWelcome").patience = step.patience
            if (step.controllers)
                for (const name in step.controllers)
                    Controllers[name] = step.controllers[name]
            // Whether the console is connected, as the notices see it.
            if (step.online !== undefined)
                stage.find(stage.contentItem, "stageNotices").online = step.online
            if (step.load !== undefined)
                load.busy = step.load
            if (step.probe)
                stage.probe(step.probe)
            if (step.grab)
                stage.contentItem.grabToImage(function (result) {
                    const path = stage.config.out + "/" + step.grab + ".ppm"
                    console.log("GRAB " + JSON.stringify({ name: step.grab, path: result.saveToFile(path) ? path : "" }))
                })
            if (stage.next >= stage.config.steps.length) {
                done.start()
                return
            }
            interval = stage.config.steps[stage.next].wait
            start()
        }
    }
    // A grab is delivered after the frame it asks for.
    Timer { id: done; interval: 400; onTriggered: Qt.quit() }
}

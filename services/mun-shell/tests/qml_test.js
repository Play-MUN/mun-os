// Host-side checks of the logic the interface keeps in its QML files: the
// functions are read out of the files as they are written and run by node
// against stand-ins for what they use (the sound player, the timers, the
// settings), on a clock the checks move. A name a stand-in lacks is an error,
// never a global. No Qt, no display, no device. Run by `make check` where
// node is installed (tests/Makefile here).
const fs = require("fs");
const path = require("path");

let passed = 0;
let failed = 0;

function check(what, ok, detail) {
    if (ok) {
        ++passed;
    } else {
        ++failed;
        console.log("FAIL " + what + (detail === undefined ? "" : ": " + detail));
    }
}

function qml(name) {
    return fs.readFileSync(path.join(__dirname, "..", "qml", name), "utf8");
}

// The text of `function name(...) { ... }` declared at `indent` spaces, the
// first one after `from`.
function functionText(source, name, indent, from = 0) {
    const pad = " ".repeat(indent);
    const at = source.indexOf("\n" + pad + "function " + name + "(", from);
    const end = source.indexOf("\n" + pad + "}\n", at);
    if (at < 0 || end < 0)
        throw new Error("no function " + name + " at " + indent + " spaces");
    // Written on one line, or over several down to its closing brace.
    const line = source.slice(at + 1, source.indexOf("\n", at + 1));
    if (line.endsWith("}"))
        return line;
    return source.slice(at + 1, end + pad.length + 2);
}

// The body of a handler written `name: { ... }` at `indent` spaces, the
// first one after `from`, as a function.
function handlerText(source, name, indent, from = 0) {
    const pad = " ".repeat(indent);
    const at = source.indexOf("\n" + pad + name + ": {\n", from);
    const end = source.indexOf("\n" + pad + "}\n", at);
    if (at < 0 || end < 0)
        throw new Error("no handler " + name + " at " + indent + " spaces");
    return "function () " + source.slice(at + 1 + pad.length + name.length + 2, end + pad.length + 2);
}

// What a property written `readonly property var name: ...` at `indent`
// spaces comes to, on one line or in a block, as a function.
function valueText(source, name, indent) {
    const start = "\n" + " ".repeat(indent) + "readonly property var " + name + ": ";
    const at = source.indexOf(start);
    const line = at < 0 ? "{" : source.slice(at + start.length, source.indexOf("\n", at + 1));
    return line === "{" ? handlerText(source, "readonly property var " + name, indent) : "function () { return " + line + " }";
}

// QML resolves a bare name on the object the code belongs to; here, on
// `scope`, and on nothing else but JavaScript's own globals.
function bind(scope, text) {
    const names = new Proxy(scope, {
        has: (target, key) => typeof key === "string",
        get: (target, key) => {
            if (key in target)
                return target[key];
            if (typeof key === "symbol")
                return undefined;
            if (key in globalThis)
                return globalThis[key];
            throw new ReferenceError("the stand-in has no " + key);
        },
        set: (target, key, value) => {
            if (!(key in target))
                throw new ReferenceError("the stand-in has no " + key);
            target[key] = value;
            return true;
        }
    });
    return new Function("names", "with (names) { return (" + text + ") }")(names);
}

function constant(source, name) {
    const found = new RegExp("property (?:int|double|real) " + name + ": (-?[0-9.]+)").exec(source);
    if (!found)
        throw new Error("no property " + name);
    return Number(found[1]);
}

// ---------------------------------------------------------------- the start-up

// A sound device as the start-up asks about it (src/systemsounds.h), in
// seconds since the shell started: until when one is expected, when it first
// opened, when it closed again, and since when it has played well.
function soundDevice(spec, time) {
    const { expectedUntil = 0, opensAt = Infinity, closesAt = Infinity, playsWellFrom = Infinity } = spec;
    return {
        playingFor: () => time() >= playsWellFrom && time() < closesAt ? time() - playsWellFrom : -1,
        sinceFirstOpen: () => time() >= opensAt ? time() - opensAt : -1,
        expecting: () => time() < expectedUntil,
        deviceOpen: () => time() >= opensAt && time() < closesAt,
        recoveries: () => 0
    };
}

// The silence the device plays before the start-up where the unit says
// nothing (src/systemsounds.h, MUN_SHELL_SOUND_WARM).
function defaultWarm() {
    const header = fs.readFileSync(path.join(__dirname, "..", "src", "systemsounds.h"), "utf8");
    return Number(/constexpr int kWarm = (\d+);/.exec(header)[1]);
}

// BootLayer.qml's start-up from start() until it begins: when it began (in
// seconds since the shell started), whether with its sound, and what it told
// the journal. `loadedAt`: when the interface has loaded and calls start().
function startUp(spec, { loadedAt = 1.0, systemSounds = true, warm = defaultWarm() } = {}) {
    const source = qml("BootLayer.qml");
    let ms = Math.round(loadedAt * 1000);
    const time = () => ms / 1000;
    const result = { begunAt: null, sound: false, journal: [] };
    const layer = {
        t: -1, shown: true, running: false, waiting: false, warming: false, leaving: false, late: false,
        hasIntro: true,
        kWarm: warm, kWarmLimit: constant(source, "kWarmLimit"),
        warmFrom: constant(source, "warmFrom"),
        ready_: { restart() {}, stop() {} },
        warm: { running: false, start() { this.running = true; }, stop() { this.running = false; } },
        clock: { begin() { result.begunAt = time(); } },
        ShellSettings: { systemSounds: systemSounds },
        SystemSounds: Object.assign(soundDevice(spec, time), { play(name) { result.sound = name === "startup"; } }),
        // The wall clock, as far from zero as a real one.
        Date: { now: () => 1794700000000 + ms },
        console: { info: (line) => result.journal.push(line) }
    };
    layer.root = layer;
    for (const name of ["start", "soundReady", "begin"])
        layer[name] = bind(layer, functionText(source, name, 4));
    const warmTriggered = bind(layer, handlerText(source, "onTriggered", 8, source.indexOf("id: warm\n")));
    const interval = Number(/id: warm\n\s+interval: (\d+)/.exec(source)[1]);

    layer.start();
    while (layer.warm.running && time() < 120) {
        ms += interval;
        warmTriggered();
    }
    result.warming = layer.warming;
    return result;
}

function near(value, wanted) {
    // The start-up looks at the device every 50 ms.
    return value !== null && value >= wanted - 1e-9 && value <= wanted + 0.05 + 1e-9;
}

function startUpChecks() {
    // The device opens as the shell starts and plays well from 0.6 s; the
    // interface has loaded at 1 s. Not expected (no MUN_SHELL_SOUND_WAIT).
    let r = startUp({ opensAt: 0.2, playsWellFrom: 0.6 });
    check("a device that has played well for 0.4 s: the start-up waits until it has for 2 s", near(r.begunAt, 2.6) && r.sound,
          "began at " + r.begunAt + " s");
    check("and the journal says how long it waited", r.journal.length === 1 && /waited 1\.6\d s for the sound device: it had played well/.test(r.journal[0]),
          JSON.stringify(r.journal));
    r = startUp({ opensAt: 0.2, playsWellFrom: 0.6 }, { loadedAt: 3.0 });
    check("a device that has played well for 2 s already: the start-up begins at once", r.begunAt === 3.0 && r.sound && r.journal.length === 0,
          "began at " + r.begunAt + " s");

    // No display to wake (MUN_SHELL_SOUND_WARM=500, the qemu-dev profile).
    r = startUp({ opensAt: 0.2, playsWellFrom: 0.6 }, { warm: 500 });
    check("where the unit asks for 0.5 s, the start-up waits until the device has played well for that", near(r.begunAt, 1.1) && r.sound,
          "began at " + r.begunAt + " s");
    r = startUp({ opensAt: 0.2 }, { warm: 500 });
    check("and still no more than 3 s for one that never does", near(r.begunAt, 3.7) && r.sound, "began at " + r.begunAt + " s");

    // A board's card, which comes after the shell (MUN_SHELL_SOUND_WAIT=30).
    r = startUp({ expectedUntil: 30, opensAt: 6.0, playsWellFrom: 6.4 });
    check("an expected device: the start-up waits for it to come and play well for 2 s", near(r.begunAt, 8.4) && r.sound,
          "began at " + r.begunAt + " s");
    r = startUp({ expectedUntil: 30 });
    check("an expected device that never comes: the start-up begins when the wait is over", near(r.begunAt, 30) && r.sound,
          "began at " + r.begunAt + " s");
    check("and the journal says none came", r.journal.length === 1 && /none came$/.test(r.journal[0]), JSON.stringify(r.journal));
    r = startUp({ expectedUntil: 30, opensAt: 6.0 });
    check("an expected device that comes and never plays well: 5 s from its first opening", near(r.begunAt, 11.0) && r.sound,
          "began at " + r.begunAt + " s");

    // No device, and none expected: nothing to wait for.
    r = startUp({});
    check("no device and none expected: the start-up begins at once", r.begunAt === 1.0 && r.sound && r.journal.length === 0,
          "began at " + r.begunAt + " s");
    r = startUp({ opensAt: 0.2, closesAt: 0.5 });
    check("a device that failed and is closed: the start-up begins at once", r.begunAt === 1.0 && r.sound,
          "began at " + r.begunAt + " s");

    // Open, and it never plays well: the start-up still begins.
    r = startUp({ opensAt: 0.2 });
    check("a device that is open and never plays well: the start-up waits for it 3 s, no more", near(r.begunAt, 4.0) && r.sound,
          "began at " + r.begunAt + " s");
    check("and the journal says it did not play well", r.journal.length === 1 && /it came but did not play well$/.test(r.journal[0]),
          JSON.stringify(r.journal));
    r = startUp({ opensAt: 0.2 }, { loadedAt: 4.5 });
    check("the same, the interface loaded late: 5 s from its first opening", near(r.begunAt, 5.2) && r.sound,
          "began at " + r.begunAt + " s");

    r = startUp({ opensAt: 0.2, playsWellFrom: 0.6 }, { systemSounds: false });
    check("System sounds off: the start-up begins at once, without its sound", r.begunAt === 1.0 && !r.sound && !r.warming,
          "began at " + r.begunAt + " s");
}

// ---------------------------------------------------------------- awake

// Main.qml keeps the sound device open while the interface is in use: a
// binding on whether Home is powered and whether the start-up's layer is
// shown. Here Main.qml's and BootLayer.qml's own functions hand the screen
// over to each other, and `seen` holds every value the binding takes as they
// write those two, one write at a time, as QML evaluates it.
function handOver({ powered, shown, systemSounds = true, deviceOpen = true }) {
    const main = qml("Main.qml");
    const layer = qml("BootLayer.qml");
    const state = { powered: powered, shown: shown };
    const seen = [];
    const calls = [];
    const note = (name) => () => { calls.push(name); };
    const window = {
        modal: "a dialog",
        ShellSettings: { systemSounds: systemSounds },
        SystemSounds: { deviceOpen: () => deviceOpen },
        PowerControl: { lastError: "it failed", busy: false, lastAction: "off", lastStatus: 0,
                        powerOff: note("PowerControl.powerOff"), resetConsole: note("PowerControl.resetConsole") },
        shutdownSound: { start: note("shutdownSound.start") },
        panels: { powerOffFailed: () => "failed", resetConsoleRefused: () => "refused" },
        sound: (name) => { calls.push("sound " + name); },
        openModal: note("openModal"),
        afterStart: note("afterStart")
    };
    const boot = {
        t: 3, running: true, waiting: false, warming: false, before: false, leaving: false, canSkip: true,
        warm: { stop() {} },
        ready_: { stop() {} },
        SystemSounds: { stop() {} }
    };
    const awake = bind(window, "function () { return " + /property: "awake"\n\s+value: ([^\n]+)\n/.exec(main)[1] + " }");
    const watched = (object, name) => Object.defineProperty(object, name, {
        enumerable: true,
        get: () => state[name],
        set: (value) => {
            if (value === state[name])
                return;
            state[name] = value;
            seen.push(awake());
        }
    });
    watched(window, "powered");
    watched(boot, "shown");
    window.window = window;
    window.boot = boot;
    boot.root = boot;
    for (const name of ["powerOff", "resetConsole"])
        window[name] = bind(window, functionText(main, name, 4));
    window.powerFailed = bind(window, functionText(main, "onLastErrorChanged", 8, main.indexOf("target: PowerControl\n")));
    for (const name of ["leave", "skip", "powerOff"])
        boot[name] = bind(boot, functionText(layer, name, 4));
    // The layer's signal, received by Main.qml's handler on it.
    boot.finished = bind(window, handlerText(main, "onFinished", 12, main.indexOf("id: boot\n")));
    return { window: window, boot: boot, seen: seen, calls: calls, awake: awake };
}

function awakeChecks() {
    const held = (seen) => seen.length > 0 && seen.every((value) => value === true);

    let h = handOver({ powered: true, shown: false });
    h.window.powerOff();
    check("turning off: the sound device is kept open across the hand-over to the dark screen", held(h.seen), JSON.stringify(h.seen));
    check("and the console turns off as before: the screen dark, no input, its sound asked for and waited for",
          h.boot.shown && !h.window.powered && h.window.modal === null && h.boot.t === -1
          && h.calls.join() === "sound shutdown,shutdownSound.start", h.calls.join());

    h = handOver({ powered: true, shown: false });
    h.window.resetConsole();
    check("resetting: the same hand-over, the device kept open", held(h.seen), JSON.stringify(h.seen));
    check("and the console resets as before", h.boot.shown && !h.window.powered && h.calls.join() === "PowerControl.resetConsole",
          h.calls.join());

    h = handOver({ powered: false, shown: true });
    h.boot.leave();
    check("the start-up ending: the device is kept open across the hand-over to Home", held(h.seen), JSON.stringify(h.seen));
    check("and Home comes in as before: powered, the layer gone, what follows the start run once",
          h.window.powered && !h.boot.shown && h.boot.leaving && !h.boot.running && h.calls.join() === "afterStart", h.calls.join());

    h = handOver({ powered: false, shown: true });
    h.boot.skip();
    check("the start-up skipped: the same", held(h.seen) && h.window.powered && !h.boot.shown, JSON.stringify(h.seen));

    h = handOver({ powered: false, shown: true });
    h.window.powerFailed();
    check("turning off failed: the device is kept open as the screen comes back", held(h.seen), JSON.stringify(h.seen));
    check("and the screen comes back as before, with its dialog", h.window.powered && !h.boot.shown
          && h.calls.join() === "sound error,openModal", h.calls.join());

    // The binding still lets the device go when it should.
    h = handOver({ powered: true, shown: false, systemSounds: false });
    h.window.powerOff();
    check("System sounds off: the device is not held, and the console turns off at once",
          h.seen.every((value) => value === false) && h.calls.join() === "PowerControl.powerOff", h.calls.join());
    h = handOver({ powered: false, shown: false });
    check("neither Home nor the start-up's layer: not awake", h.awake() === false);

    // Turning off waits for its sound only where there is a device to play it.
    h = handOver({ powered: true, shown: false, deviceOpen: false });
    h.window.powerOff();
    check("turning off with no sound device open: the console goes down at once, no sound asked for",
          h.boot.shown && !h.window.powered && h.calls.join() === "PowerControl.powerOff", h.calls.join());
}

// ---------------------------------------------------------------- what the panels say

// I18n.qml's own functions, in one of the interface's two languages.
function i18n(spanish) {
    const source = qml("I18n.qml");
    const object = { spanish: spanish, notAvailable: spanish ? "No disponible todavía" : "Not available yet",
                     ShellSettings: { clockFormat: "24h" } };
    for (const name of ["t", "clock", "errorTexts", "errorText", "cardError", "packageError", "launchError", "busyTexts", "releaseError",
                        "sessionTitle", "sessionText", "saveNote", "savesText", "platformText", "endedWell", "saveKept", "duration", "dayAndTime"])
        object[name] = bind(object, functionText(source, name, 4));
    return object;
}

// Panels.qml's own card() and games() for a valid card with a game,
// against a launcher that answers (idle or busy) or does not.
function panels({ spanish = false, launcher = "idle", orbital = true }) {
    const source = qml("Panels.qml");
    const main = qml("Main.qml");
    const LaunchClient = { available: launcher !== "down", state: launcher === "busy" ? "running" : "idle", releasePending: false };
    const I18n = i18n(spanish);
    const shell = { orbital: orbital, cardMode: "valid", hasGame: true, play() {}, eject() {}, LaunchClient: LaunchClient, I18n: I18n };
    shell.launchable = LaunchClient.available && LaunchClient.state === "idle";
    // What Main.qml says in Play's place when it cannot be pressed.
    shell.launchBlocker = bind(shell, "function () { return " + /property string launchBlocker: ([^\n]+)\n/.exec(main)[1] + " }")();
    const object = {
        shell: shell, I18n: I18n, LaunchClient: LaunchClient,
        CardClient: { info: { kind: "game", title: "MUN Collect" }, waitingCount: 0 },
        Shape: { source: "" }
    };
    for (const name of ["t", "action", "waitingText", "shapeText", "needsLauncher", "card", "games"]) {
        if (source.indexOf("\n    function " + name + "(") >= 0)
            object[name] = bind(object, functionText(source, name, 4));
    }
    return object;
}

function panelChecks() {
    for (const spanish of [false, true]) {
        const language = spanish ? "Spanish" : "English";
        const restart = spanish ? /apágala y vuelve a encenderla/ : /turn the console off and on again/;
        const off = spanish ? /apaga la consola antes de sacar la tarjeta/ : /turn the console off before taking the card out/;

        let options = panels({ spanish: spanish, launcher: "down" }).card().options;
        const [play, eject] = options;
        check(language + ": the launcher does not answer: Play says it is unavailable, and why and what to do",
              play.value === (spanish ? "No disponible" : "Unavailable") && restart.test(play.note), JSON.stringify(play));
        check(language + ": and Eject safely, which would do nothing, says so too",
              eject.value === (spanish ? "No disponible" : "Unavailable") && off.test(eject.note), JSON.stringify(eject));
        for (const orbital of [true, false]) {
            options = panels({ spanish: spanish, launcher: "down", orbital: orbital }).games().options;
            check(language + ": the same under " + (orbital ? "Universe" : "My games"),
                  options.length === 1 && options[0].value === (spanish ? "No disponible" : "Unavailable") && restart.test(options[0].note),
                  JSON.stringify(options));
        }

        options = panels({ spanish: spanish }).card().options;
        check(language + ": the launcher idle: Play and Eject safely say nothing more",
              options.length === 2 && options.every((option) => option.value === "" && option.note === ""), JSON.stringify(options));
        options = panels({ spanish: spanish, launcher: "busy" }).card().options;
        check(language + ": the launcher busy: Play says so, with no advice to restart",
              options[0].value === (spanish ? "Ocupada" : "Busy") && options[0].note === "" && options[1].note === "",
              JSON.stringify(options));
    }

    // The shell's own refusal when the launcher is lost during a safe
    // release (src/launchclient.cpp) is a code the interface words.
    const lost = /emit releaseFinished\(false, QStringLiteral\("([a-z_]+)"\), QStringLiteral\("([^"]+)"\)[,)]/
        .exec(fs.readFileSync(path.join(__dirname, "..", "src", "launchclient.cpp"), "utf8"));
    const error = { code: lost[1], message: lost[2] };
    check("English: the launcher lost during a safe release is said in English",
          /^The console lost contact with its launcher\./.test(i18n(false).launchError(error)), i18n(false).launchError(error));
    check("Spanish: and in Spanish", /^La consola perdió el contacto con su lanzador\./.test(i18n(true).launchError(error)),
          i18n(true).launchError(error));
}

// A service's error is worded from its code, in the interface's language;
// the sentence the service sends with it is for the journal and is never
// shown, whatever the language and whether the code is known or not.
function errorChecks() {
    const words = "Frase del servicio que no debe verse";
    for (const spanish of [false, true]) {
        const language = spanish ? "Spanish" : "English", say = i18n(spanish), column = spanish ? 1 : 0;
        const table = say.errorTexts();
        check(language + ": every code has a sentence of its own language, ended, and one for a game package where it has two",
              Object.values(table).every((text) => (text.length === 2 || text.length === 4)
                                                   && text.every((said, i) => i % 2 !== column || /[.]$/.test(said))));
        // What holds the game is named as it is: the card only for a whole
        // card. An entry that names the card carries what a game package of
        // the library is told, and that names no card.
        const card = spanish ? /tarjeta/i : /\bcard\b/i;
        const unpaired = Object.keys(table).filter((code) => card.test(table[code][column]) && table[code].length !== 4);
        check(language + ": every entry that names the card says what a game package is told", unpaired.length === 0, unpaired.join(", "));
        const carded = Object.keys(table).filter((code) => table[code].length === 4 && card.test(table[code][2 + column]));
        check(language + ": what a game package is told names no card", carded.length === 0, carded.join(", "));
        check(language + ": a game package's refusal reads as the package's words; a whole card's as the card's",
              say.packageError({ code: "manifest_missing", message: words }) === table.manifest_missing[2 + column]
              && say.cardError({ code: "manifest_missing", message: words }) === table.manifest_missing[column]
              && say.launchError({ code: "card_mismatch" }, true) === table.card_mismatch[2 + column]
              && say.launchError({ code: "card_mismatch" }, false) === table.card_mismatch[column]
              && say.packageError({ code: "edition_changed" }) === table.edition_changed[column]);
        check(language + ": an unknown code of a game package reads as the game's generic line",
              say.packageError({ code: "a_code_of_tomorrow", message: words }) === (spanish ? "El juego no se puede usar." : "The game could not be used."));
        const removed = { reason: "card_removed", message: words, title: "Reef" };
        check(language + ": a session of the library names no card; one of a whole card does",
              !card.test(say.sessionText(Object.assign({ where: "console" }, removed))) && !card.test(say.sessionTitle("card_removed", true))
              && card.test(say.sessionText(Object.assign({ where: "card" }, removed))) && card.test(say.sessionTitle("card_removed", false)),
              say.sessionTitle("card_removed", true) + " | " + say.sessionText(Object.assign({ where: "console" }, removed)));
        check(language + ": a known code reads as its entry, not as the service's words",
              say.launchError({ code: "busy", message: words }) === table.busy[column]
              && say.cardError({ code: "manifest_missing", message: words }) === table.manifest_missing[column]);
        const generic = spanish ? ["La tarjeta no se puede usar.", "La consola no pudo hacerlo."]
                                : ["The card could not be used.", "The console could not do that."];
        for (const unknown of [{ code: "a_code_of_tomorrow", message: words }, { message: words }, { code: "toString", message: words },
                               { code: "__proto__", message: words }, null, undefined])
            check(language + ": an unknown code reads as the generic line: " + JSON.stringify(unknown),
                  say.cardError(unknown) === generic[0] && say.launchError(unknown) === generic[1],
                  say.cardError(unknown) + " | " + say.launchError(unknown));
        const ended = { reason: "a_reason_of_tomorrow", message: words, title: "Reef" };
        check(language + ": a session ended for an unknown reason: a generic line, with its title",
              say.sessionText(ended) === "Reef · " + (spanish ? "La sesión terminó." : "The session ended."), say.sessionText(ended));
        // A preparation the card service refused ends the session with the
        // refusal's code: worded as that error, under the preparation's title.
        const busy = { reason: "card_busy", message: words, title: "Reef" };
        check(language + ": a preparation refused by the card service is worded by its code",
              say.sessionText(busy) === "Reef · " + (spanish ? "La tarjeta sigue en uso. No la retires." : "The card is still in use. Do not remove it.")
              && say.sessionTitle("card_busy") === (spanish ? "No se pudo preparar el juego" : "The game could not be prepared"),
              say.sessionTitle("card_busy") + " | " + say.sessionText(busy));
        // Why something is busy is said by what it is: only a medium that
        // can be taken out carries the warning not to.
        const waits = { save_pending: ["The last save is still being written. Try again in a moment.",
                                       "La última partida aún se está guardando. Inténtalo de nuevo en un momento."],
                        stage_pending: ["A game is still being prepared. Try again in a moment.",
                                        "Aún se está preparando un juego. Inténtalo de nuevo en un momento."],
                        release_pending: ["It is already being ejected.", "Ya se está retirando."],
                        game_busy: ["The game is still in use.", "El juego sigue en uso."] };
        for (const code of Object.keys(waits))
            check(language + ": " + code + " has its own words and no warning about removal",
                  say.cardError({ code: code, message: words }) === waits[code][spanish ? 1 : 0]
                  && say.sessionText({ reason: code, title: "Reef" }) === "Reef · " + waits[code][spanish ? 1 : 0]
                  && !/remove|retires/.test(say.cardError({ code: code })), say.cardError({ code: code }));
        for (const reason of ["a_reason_of_tomorrow", "toString", "__proto__"])
            check(language + ": a reason that is no code of the table keeps the plain title and line: " + reason,
                  say.sessionTitle(reason) === (spanish ? "Sesión finalizada" : "Session finished")
                  && say.sessionText({ reason: reason }) === (spanish ? "La sesión terminó." : "The session ended."),
                  say.sessionTitle(reason) + " | " + say.sessionText({ reason: reason }));
        check(language + ": a card not shown to be the session's edition is not told as a card taken out",
              say.sessionTitle("edition_unverified") !== say.sessionTitle("card_removed")
              && !/removed|left the slot|retiró|salió/.test(say.sessionTitle("edition_unverified") + say.sessionText({ reason: "edition_unverified" })),
              say.sessionTitle("edition_unverified") + " | " + say.sessionText({ reason: "edition_unverified" }));
        for (const reason of ["exited", "crashed", "failed", "card_removed", "reader_lost", "edition_unverified", "interrupted", "start_failed", "closed_by_player", "cancelled", "no_image",
                              "entry_not_executable", "prepare_failed", "entry_not_file", "entry_too_large"]) {
            const text = say.sessionText({ reason: reason, message: words, code: 3, signal: 9 });
            check(language + ": a session ended as " + reason + " is worded by the interface",
                  !text.includes(words) && text !== say.sessionText({ reason: "a_reason_of_tomorrow" }), text);
        }
        const pending = { ok: false, code: "cleanup_pending", message: words };
        const explanation = spanish ? "La consola no pudo borrar los archivos temporales del último juego. Vuelve a intentarlo."
                                    : "The console could not clear the last game’s temporary files. Try again.";
        check(language + ": temporary files could not be released",
              say.platformText(pending) === explanation && say.launchError(pending) === explanation);
        check(language + ": what the platform reports is the interface's line",
              say.platformText({ ok: false, code: "timeout", message: words }) === (spanish ? "La consola no cerró la sesión con normalidad."
                                                                                     : "The console did not close the session normally.")
              && say.platformText(null) === "");
    }
    check("the two languages differ for every code",
          Object.values(i18n(false).errorTexts()).every((pair) => pair[0] !== pair[1]));
}

// A safe release refused is said by what the card service sends: its
// code, and of a medium still in use the cause and whether the release
// goes on, worded here and never read from the service's sentence; the
// same in both interfaces (Main.qml's line under the options, the stage's
// dialog), in both languages. A release that goes on is a wait, settled by
// the card's record: the same insertion released (a positive confirmation
// where the wait is still shown), or its failure for that attempt. An
// answer or a record about an insertion that is no longer the card on
// screen leaves what the screen says alone, and a card taken out or
// replaced takes its wait away.
function releaseChecks() {
    const words = "Frase del servicio que no debe verse";
    // The words each case is to be told with, as given for the console.
    const told = {
        reading: ["The console is still reading the card. Wait for confirmation before removing it.",
                  "La consola sigue leyendo la tarjeta. Espera a que te avise antes de retirarla."],
        close_failed: ["The card couldn’t be ejected. Do not remove it. Try again in a moment.",
                       "No se pudo expulsar la tarjeta. No la retires. Vuelve a intentarlo en un momento."],
        unknown: ["The card is still in use. Do not remove it.", "La tarjeta sigue en uso. No la retires."],
        local: ["The game is still in use.", "El juego sigue en uso."]
    };
    const main = qml("Main.qml"), stage = qml("stage/GamesScreen.qml");
    // One console: the card on screen (CardClient's record), and the two
    // interfaces' own functions as they are written, with what they show.
    // `carrier`: the medium in the reader that holds the package of the game
    // on screen, being ejected from that game's page on the stage.
    const console_ = (spanish, card, { library = false, carrier = null } = {}) => {
        const I18n = i18n(spanish);
        const CardClient = { card: Object.assign({ insertion: "i2", state: "valid" }, card), carrier: carrier || {},
                             inserted(insertion) {
                                 return [this.card, this.carrier].find((record) => insertion && record.insertion === insertion) || {};
                             } };
        const window = { leavingGame: library, fromLibrary: library, feedback: "", sounds: [], releaseWait: null,
                         CardClient: CardClient, I18n: I18n, sound(name) { this.sounds.push(name); } };
        window.settleRelease = bind(window, functionText(main, "settleRelease", 4));
        const homeScope = { window: window, I18n: I18n, CardClient: CardClient };
        const homeAnswer = bind(homeScope, functionText(main, "onReleaseFinished", 8));
        const homeChanged = bind(homeScope, functionText(main, "onChanged", 8, main.indexOf("target: CardClient")));
        const host = { modal: null, opened: [], openModal(m) { this.modal = m; this.opened.push(m); }, closeModal() { this.modal = null; } };
        const root = { ejecting: !library || !!carrier, ejectCarried: !!carrier, ejectInsertion: CardClient.carrier.insertion || "", releasedSerial: "NPT-game", fromLibrary: library, sounds: [], releaseWait: null,
                       host: host, I18n: I18n, CardClient: CardClient, sound(name) { this.sounds.push(name); },
                       follow() {}, returnToWorld() {}, noteSession() {}, giveBack() {} };
        for (const name of ["explain", "releaseRefused", "settleRelease", "sayRemovable"])
            root[name] = bind(root, functionText(stage, name, 4));
        const stageScope = { root: root, I18n: I18n, CardClient: CardClient, Qt: { callLater() {} } };
        const stageAnswer = bind(stageScope, functionText(stage, "onReleaseFinished", 8));
        const stageChanged = bind(stageScope, functionText(stage, "onChanged", 8, stage.indexOf("target: CardClient")));
        return {
            window: window, root: root, host: host, CardClient: CardClient, I18n: I18n,
            // The launcher's answer, to both interfaces.
            answer(...args) { homeAnswer(...args); stageAnswer(...args); return this; },
            // The card service's record of the card on screen changes.
            record(card) { CardClient.card = card; homeChanged(); stageChanged(); return this; },
            // And that of the medium its package is on.
            recordCarrier(card) { CardClient.carrier = card; stageChanged(); return this; },
            // What each shows now: Home's line, and the stage's open dialog.
            home() { return window.feedback; },
            dialog() { return host.modal || {}; }
        };
    };
    const wait = (spanish) => ({ title: spanish ? "Retirando…" : "Ejecting…", text: told.reading[spanish ? 1 : 0] });
    // [code, cause, pending, a game of the library, the case it is].
    const answers = [["card_busy", "reading", true, false, "reading"],
                     ["card_busy", "close_failed", false, false, "close_failed"],
                     ["card_busy", "", false, false, "unknown"],
                     ["card_busy", "a_cause_of_tomorrow", false, false, "unknown"],
                     ["card_busy", "toString", false, false, "unknown"],
                     ["card_busy", "__proto__", false, false, "unknown"],
                     // Still read, but the release does not go on: no confirmation follows.
                     ["card_busy", "reading", false, false, "unknown"],
                     ["game_busy", "reading", true, true, "local"],
                     ["game_busy", "close_failed", false, true, "local"],
                     ["game_busy", "", false, true, "local"]];
    for (const spanish of [false, true]) {
        const language = spanish ? "Spanish" : "English", column = spanish ? 1 : 0, say = i18n(spanish);
        const removal = spanish ? /retir|saques/i : /remov|take it out/i;
        const card = spanish ? /tarjeta/i : /\bcard\b/i;
        const notEjected = say.t("The medium was not ejected", "El medio no se ha retirado");
        const stillOpen = say.t("The game is still open", "El juego sigue abierto");
        const inUse = say.t("It is still in use. Do not take it out yet.", "Sigue en uso. No lo saques todavía.");
        const removable = { title: say.t("You can remove the card", "Puedes retirar la tarjeta"),
                            text: say.t("The console is done with it.", "La consola ha terminado con ella."),
                            line: say.t("You can remove the card.", "Puedes retirar la tarjeta.") };
        const busy = say.busyTexts();
        check(language + ": each cause has a sentence of its own language, ended, and one for the storage a game package is on that names no card",
              Object.values(busy).every((text) => text.length === 4 && /[.]$/.test(text[column]) && /[.]$/.test(text[2 + column])
                                                  && !card.test(text[2 + column]) && text[column] !== text[2 + column]),
              JSON.stringify(busy));
        for (const [code, cause, pending, library, which] of answers) {
            const error = { code: code, cause: cause, pending: pending, message: words };
            const expected = told[which][column];
            const what = language + ": " + code + " " + JSON.stringify(cause) + (pending ? " pending" : "");
            check(what + " reads as " + which, say.releaseError(error, library) === expected, say.releaseError(error, library));
            const at = console_(spanish, {}, { library: library }).answer(false, code, words, cause, pending, "i2", 2);
            check(what + ": Home's line says it, with a warning sound",
                  at.home() === expected && at.window.sounds.join() === "warning", JSON.stringify(at.home()) + " " + at.window.sounds.join());
            const waiting = pending && !library;
            check(what + ": the stage's dialog says it" + (waiting ? ", as a wait" : ", and nothing that contradicts it"),
                  at.host.opened.length === 1 && at.dialog().text === expected && at.dialog().facts.length === 0
                  && at.dialog().title === (library ? stillOpen : waiting ? wait(spanish).title : notEjected)
                  && at.root.releasedSerial === (pending ? "NPT-game" : "") && !at.root.ejecting,
                  JSON.stringify(at.host.opened));
            if (which === "local")
                check(what + ": a game of the library is never told to be taken out",
                      !removal.test(at.home()) && !removal.test(at.dialog().text + at.dialog().title + at.dialog().facts.join()));
        }
        // Another refusal of an ejected medium still says it is in use.
        let at = console_(spanish, {}).answer(false, "launcher_unavailable", words, "", false, "", 0);
        check(language + ": an ejection refused for another reason is said with it, and that the medium is in use",
              at.dialog().text === say.errorTexts().launcher_unavailable[column] && at.dialog().facts.join() === inUse
              && at.home() === say.errorTexts().launcher_unavailable[column], JSON.stringify(at.host.opened));
        at = console_(spanish, {});
        bind({ root: at.root, I18n: at.I18n }, functionText(stage, "onLaunchRejected", 8))("busy", words);
        check(language + ": a launch refused on the stage is worded from its code as before",
              at.dialog().text === say.errorTexts().busy[column], JSON.stringify(at.host.opened));

        // The wait settled: the same insertion released, or its failure for
        // that attempt (or a later one), published with the card.
        const waiting = () => {
            const at = console_(spanish, {}).answer(false, "card_busy", words, "reading", true, "i2", 2);
            at.host.opened = [];
            at.window.sounds = [];
            at.root.sounds = [];
            return at;
        };
        const failed = (attempt, error) => ({ insertion: "i2", state: "valid", release_failed: { attempt: attempt, error: error } });
        const closeFailed = { code: "card_busy", cause: "close_failed", pending: false, message: words };
        const unmountFailed = { code: "unmount_failed", message: words, detail: words };
        at = waiting().record({ insertion: "i2", state: "released" });
        check(language + ": released while the wait is shown: Home says it can be removed now, with the eject sound",
              at.home() === removable.line && at.window.sounds.join() === "eject", at.home() + " " + at.window.sounds.join());
        check(language + ": and the stage's wait becomes the confirmation",
              at.dialog().title === removable.title && at.dialog().text === removable.text && at.root.sounds.join() === "eject"
              && at.host.opened.length === 1, JSON.stringify(at.host.opened));
        at = waiting().record(failed(2, closeFailed));
        check(language + ": the card could not be closed after the wait: the close_failed words, a warning, on both",
              at.home() === told.close_failed[column] && at.window.sounds.join() === "warning"
              && at.dialog().title === notEjected && at.dialog().text === told.close_failed[column] && at.dialog().facts.length === 0,
              at.home() + " | " + JSON.stringify(at.dialog()));
        at = waiting().record(failed(2, unmountFailed));
        check(language + ": an unmount that failed after the wait keeps its words, and the stage adds that it is in use",
              at.home() === say.errorTexts().unmount_failed[column] && at.dialog().text === say.errorTexts().unmount_failed[column]
              && at.dialog().facts.join() === inUse, at.home() + " | " + JSON.stringify(at.dialog()));
        for (const [how, next] of [["taken out", {}], ["replaced by another card", { insertion: "i3", state: "valid" }],
                                   ["replaced by another card, released", { insertion: "i3", state: "released" }]]) {
            at = waiting().record(next);
            check(language + ": the card " + how + " during the wait: its notice goes, and nothing else is said",
                  at.home() === "" && at.host.modal === null && at.host.opened.length === 0
                  && at.window.sounds.length + at.root.sounds.length === 0 && at.window.releaseWait === null && at.root.releaseWait === null,
                  at.home() + " | " + JSON.stringify(at.host.modal));
        }
        at = waiting().record(failed(1, closeFailed));
        check(language + ": a failure of an earlier attempt does not settle this wait",
              at.home() === told.reading[column] && at.dialog().title === wait(spanish).title && at.window.releaseWait !== null,
              at.home() + " | " + JSON.stringify(at.dialog()));
        at = waiting().record({ insertion: "i2", state: "valid", shape: { state: "ready" } });
        check(language + ": another change of the card leaves the wait as it is",
              at.home() === told.reading[column] && at.dialog().title === wait(spanish).title && at.host.opened.length === 0);
        // Tried again after a failure: a new wait, though the record still
        // holds the earlier failure, then released.
        at = waiting().record(failed(2, closeFailed));
        at.root.ejecting = true;            // Eject safely pressed again (eject() in each)
        at.window.feedback = "";
        at.answer(false, "card_busy", words, "reading", true, "i2", 3);
        check(language + ": tried again after a failure: a wait again, the earlier failure kept for its attempt",
              at.home() === told.reading[column] && at.dialog().title === wait(spanish).title, at.home() + " | " + JSON.stringify(at.dialog()));
        at.record({ insertion: "i2", state: "released", release_failed: { attempt: 2, error: closeFailed } });
        check(language + ": and then released: confirmed on both",
              at.home() === removable.line && at.dialog().title === removable.title, at.home() + " | " + JSON.stringify(at.dialog()));
        // The record came first, on the card service's own channel.
        at = console_(spanish, { state: "released" }).answer(false, "card_busy", words, "reading", true, "i2", 2);
        check(language + ": released before the wait was said: no wait, the confirmation on both",
              at.home() === removable.line && at.dialog().title === removable.title && at.host.opened.length === 1
              && at.window.sounds.join() === "eject" && at.root.sounds.join() === "eject", at.home() + " | " + JSON.stringify(at.host.opened));
        at = console_(spanish, { release_failed: { attempt: 2, error: closeFailed } }).answer(false, "card_busy", words, "reading", true, "i2", 2);
        check(language + ": failed before the wait was said: no wait, the failure on both",
              at.home() === told.close_failed[column] && at.dialog().text === told.close_failed[column] && at.host.opened.length === 1,
              at.home() + " | " + JSON.stringify(at.host.opened));
        // The medium that holds the game's package, ejected from the game's
        // page: its insertion is not the one on screen, and what is said is
        // of the medium, never that the game is still open.
        const carried = () => console_(spanish, {}, { library: true, carrier: { insertion: "i9", state: "valid" } });
        const said = (at) => at.dialog().title + " | " + at.dialog().text + " | " + at.root.sounds.join();
        at = carried().answer(true, "", "", "", false, "i9", 1);
        check(language + ": the medium of a game's package let go: it can be removed, said once",
              said(at) === [removable.title, removable.text, "eject"].join(" | ") && at.host.opened.length === 1, said(at));
        at = carried().answer(false, "card_busy", words, "close_failed", false, "i9", 1);
        check(language + ": one that could not be closed: not ejected",
              said(at) === [notEjected, told.close_failed[column], "warning"].join(" | "), said(at));
        at = carried().answer(false, "card_busy", words, "reading", true, "i9", 1);
        check(language + ": one still being read: a wait", at.dialog().title === wait(spanish).title && at.dialog().text === told.reading[column], said(at));
        at.recordCarrier({ insertion: "i9", state: "released" });
        check(language + ": and then released: it can be removed", at.dialog().title === removable.title && at.host.opened.length === 2, said(at));
        at = carried().answer(false, "card_busy", words, "reading", true, "i9", 1).recordCarrier({});
        check(language + ": or taken out during the wait: its notice goes", at.host.modal === null && at.root.releaseWait === null, said(at));
        // The wait no longer shown: a confirmation only where it was; a
        // failure where nothing else is said; never in another's place.
        at = waiting();
        at.window.feedback = "";
        at.host.modal = null;
        at.record({ insertion: "i2", state: "released" });
        check(language + ": released once the wait was put away: no confirmation in its place",
              at.home() === "" && at.host.modal === null && at.window.releaseWait === null && at.root.releaseWait === null);
        at = waiting();
        at.window.feedback = "";
        at.host.modal = null;
        at.record(failed(2, closeFailed));
        check(language + ": a failure once the wait was put away is still said, where nothing else is",
              at.home() === told.close_failed[column] && at.dialog().text === told.close_failed[column]);
        at = waiting();
        at.window.feedback = "Another line";
        const other = { title: "Another dialog" };
        at.host.modal = other;
        at.record(failed(2, closeFailed)).record({ insertion: "i2", state: "released" });
        check(language + ": what else is said, a line or a dialog, is never replaced",
              at.home() === "Another line" && at.host.modal === other && at.host.opened.length === 0);
        // A game of the library: a wait without the card's words, taken
        // away when the game is given back, and its failure as a game's.
        const local = () => {
            const at = console_(spanish, {}, { library: true }).answer(false, "game_busy", words, "reading", true, "i2", 2);
            at.host.opened = [];
            return at;
        };
        at = local().record({ insertion: "i9", state: "valid" });
        check(language + ": a game of the library given back during the wait: its notice goes",
              at.home() === "" && at.host.modal === null);
        at = local().record(failed(2, { code: "game_busy", cause: "close_failed", pending: false }));
        check(language + ": and if it stays: a game's words, no removal",
              at.home() === told.local[column] && at.dialog().text === told.local[column] && at.dialog().title === stillOpen
              && !removal.test(at.home() + at.dialog().text + at.dialog().facts.join()), at.home() + " | " + JSON.stringify(at.dialog()));

        // A late answer about an earlier insertion: the new card's notice
        // stays as it was, and nothing sounds; the request it answered is over.
        for (const [code, cause, pending, ok] of [["card_busy", "reading", true, false], ["card_busy", "close_failed", false, false],
                                                  ["card_removed", "", false, false], ["", "", false, true]]) {
            const what = language + ": a late answer (" + (ok ? "released" : code + " " + cause) + ") about the card taken out";
            at = console_(spanish, {});
            at.window.feedback = "before";
            at.answer(ok, code, words, cause, pending, "i1", 1);
            check(what + " leaves Home's line and the stage for the card put in since",
                  at.home() === "before" && at.window.sounds.length === 0 && at.host.opened.length === 0 && at.root.sounds.length === 0
                  && !at.root.ejecting && at.window.releaseWait === null && at.root.releaseWait === null, JSON.stringify(at.host.opened));
            at = console_(spanish, { insertion: "" }).answer(ok, code, words, cause, pending, "i1", 1);
            check(what + ", with no card on screen, says nothing either", at.home() === "" && at.window.sounds.length === 0
                  && at.host.opened.length === 0);
        }
        at = console_(spanish, {}).answer(true, "", "", "", false, "i2", 2);
        check(language + ": a release of the card on screen sounds as an ejection",
              at.window.sounds.join() === "eject" && at.root.sounds.join() === "eject", at.window.sounds.join());
    }
}

// A session's result says what became of the save: the launcher sends notes
// with stable codes (services/mun-launchd: launchd.py, and directory_saves.py
// for the save directory of a session) and the interface
// words them. The one figure, the time of the last save the card holds
// when it left during play, comes as seconds and is shown as a clock time.
function savesChecks() {
    const launcher = ["launchd.py", "directory_saves.py"].map((name) =>
        fs.readFileSync(path.join(__dirname, "..", "..", "mun-launchd", name), "utf8")).join("\n");
    const sent = new Set(launcher.split("\n").filter((line) => /notes(\.append\(|": \[|(: List\[dict\])? = \[|, lines = \[)/.test(line)).flatMap((line) =>
        Array.from(line.matchAll(/\{"code": (?:"([a-z_]+)"|SAVE_UNVERIFIED\["code"\])/g),
                   (found) => found[1] || /SAVE_UNVERIFIED = \{"code": "([a-z_]+)"/.exec(launcher)[1])));
    check("the launcher's notes are found in its source",
          sent.size >= 13 && sent.has("lost_after") && sent.has("not_delivered") && sent.has("save_unverified")
          && sent.has("save_unconfirmed") && sent.has("saved_earlier") && sent.has("no_save_asked"),
          Array.from(sent).join());
    const words = "Frase del lanzador que no debe verse";
    // 15:52 local time on some day: the interface shows the local clock.
    const held = new Date(2026, 11, 6, 15, 52, 0).getTime() / 1000;
    for (const spanish of [false, true]) {
        const language = spanish ? "Spanish" : "English", say = i18n(spanish);
        const unknown = say.savesText({ ok: false, message: words, notes: [{ code: "a_note_of_tomorrow" }] });
        // A game that asked for no save: the one note with nothing to say.
        check(language + ": no save asked for: nothing is said of one",
              say.savesText({ ok: true, message: "", where: "card", notes: [{ code: "no_save_asked" }] }) === "");
        for (const code of sent) {
            if (code === "no_save_asked")
                continue;
            const text = say.savesText({ ok: false, message: words, notes: [{ code: code, held_at: held, saved_at: held }] });
            check(language + ": the note " + code + " has words of its own", text !== "" && text !== unknown && !text.includes(words), text);
        }
        // A result that does not say where names no place.
        check(language + ": an unknown note: the plain line, never the launcher's words",
              unknown === (spanish ? "Puede que la última partida no se haya guardado."
                                   : "The latest progress may not have been saved."), unknown);
        const lost = say.savesText({ ok: false, message: words, where: "card", notes: [{ code: "restored_previous" }, { code: "lost_after", held_at: held }] });
        check(language + ": the changes lost after a time are said with that time, after the other lines",
              lost === (spanish ? "Partida recuperada de la copia anterior.\nLos cambios posteriores a las 15:52 no se guardaron en la tarjeta."
                                : "The save was recovered from its previous copy.\nProgress after 15:52 was not saved on the card."), lost);
        const onConsole = say.savesText({ ok: true, where: "console", synced_at: held, notes: [{ code: "saved", saved_at: held }] });
        check(language + ": a save of a game of the library names the console",
              onConsole === (spanish ? "Partida guardada en la consola (15:52)." : "Progress saved on this console (15:52)."), onConsole);
        const failed = say.savesText({ ok: false, synced_at: held, notes: [{ code: "not_saved", error: "save_timeout" }] });
        check(language + ": a save that failed: no time made up",
              failed === (spanish ? "La última partida no se guardó." : "The latest progress was not saved."), failed);
        // A game's own saves: saved only when the last one asked was
        // confirmed; an earlier one is said as earlier, with its time.
        const out = say.savesText({ ok: false, where: "console", notes: [{ code: "save_unconfirmed" }, { code: "saved_earlier", saved_at: held }] });
        check(language + ": a save still unanswered is unconfirmed, and the earlier one is earlier",
              out === (spanish ? "No se pudo confirmar el último guardado en la consola.\nAntes se confirmó una partida guardada a las 15:52."
                               : "The console could not confirm the last save on this console.\nAn earlier save was confirmed at 15:52."), out);
        const refused = say.savesText({ ok: false, where: "card", notes: [{ code: "not_saved", error: "write_failed" }, { code: "saved_earlier", saved_at: held }] });
        check(language + ": a last save refused is not saved, whatever was saved before",
              refused === (spanish ? "La última partida no se guardó en la tarjeta.\nAntes se confirmó una partida guardada a las 15:52."
                                   : "The latest progress was not saved on the card.\nAn earlier save was confirmed at 15:52."), refused);
        // Newer progress refused while an earlier write went unanswered:
        // the one is not saved, the other is not known. Two lines.
        const both = say.savesText({ ok: false, where: "card", notes: [{ code: "not_saved", error: "no_space" }, { code: "earlier_unconfirmed" }] });
        check(language + ": the last save refused and an earlier one unanswered are said apart",
              both === (spanish ? "La última partida no se guardó: no queda espacio en la tarjeta.\nNo se pudo confirmar un guardado anterior de esta sesión."
                                : "The latest progress was not saved: there is no space left on the card.\nThe console could not confirm an earlier save of this session."), both);
        const full = say.savesText({ ok: false, where: "console", notes: [{ code: "not_saved", error: "no_space" }] });
        check(language + ": a console with no space left is said as such, never as the card's",
              full === (spanish ? "La última partida no se guardó: no queda espacio en la consola."
                                : "The latest progress was not saved: there is no space left on this console."), full);
        // A result recorded by a launcher that sent no notes.
        check(language + ": no notes, saved: the plain line",
              say.savesText({ ok: true, message: words, synced_at: held }) === (spanish ? "Partida guardada." : "Progress saved."));
        check(language + ": no notes, saved on the card: the plain line names it",
              say.savesText({ ok: true, where: "card", synced_at: held }) === (spanish ? "Partida guardada en la tarjeta." : "Progress saved on the card."));
        check(language + ": no notes, not saved: the plain line", say.savesText({ ok: false, message: words }) === unknown);
        check(language + ": no save to speak of: nothing said", say.savesText(undefined) === "" && say.savesText(null) === ""
              && say.savesText({ ok: true, message: "", synced_at: null }) === "" && say.savesText({ ok: true, notes: [], synced_at: null }) === "");
    }
}

// Panels.qml's frontDisplay(): Settings' row for the front display, from
// what its service holds (src/frontdisplay.h), against a stand-in that
// records what the row asks for.
function frontDisplayRow(spanish, state) {
    const source = qml("Panels.qml");
    const asked = [];
    const FrontDisplay = Object.assign({ available: true, off: false, level: 12, known: true, kept: "",
                                         turnOff() { asked.push("off"); }, choose(level) { asked.push(level); } }, state);
    const object = { I18n: i18n(spanish), FrontDisplay: FrontDisplay };
    for (const name of ["t", "info", "choice", "frontDisplay"])
        object[name] = bind(object, functionText(source, name, 4));
    return { row: object.frontDisplay(), asked: asked };
}

function frontDisplayChecks() {
    for (const spanish of [false, true]) {
        const language = spanish ? "Spanish" : "English";
        let { row, asked } = frontDisplayRow(spanish, { available: false });
        check(language + ": no display service: the row says it is not found and offers nothing",
              row.kind === "info" && row.value === (spanish ? "No encontrada" : "Not found"), JSON.stringify(row));

        ({ row, asked } = frontDisplayRow(spanish, {}));
        check(language + ": the four choices, in order",
              JSON.stringify(row.values) === JSON.stringify(spanish ? ["Desactivada", "Noche", "Normal", "Alta"]
                                                                    : ["Off", "Night", "Normal", "High"]), JSON.stringify(row.values));
        check(language + ": level 12 reads as Normal", row.index === 2, row.index);
        row.choose(3);
        row.choose(1);
        row.choose(0);
        check(language + ": High, Night and Off ask for 20, 6 and the Off", JSON.stringify(asked) === JSON.stringify([20, 6, "off"]),
              JSON.stringify(asked));

        check(language + ": the player's Off reads as Off", frontDisplayRow(spanish, { off: true, level: 20 }).row.index === 0);
        check(language + ": a level between two reads as the nearer one (8 as Night)",
              frontDisplayRow(spanish, { level: 8 }).row.index === 1);

        const unread = frontDisplayRow(spanish, { known: false }).row;
        check(language + ": preferences that could not be read: Off, and the note says why",
              unread.index === 0 && (spanish ? /No se pudo leer tu elección anterior/ : /could not be read/).test(unread.note), unread.note);
        const boot = frontDisplayRow(spanish, { kept: "this_boot" }).row.note;
        check(language + ": a change kept until the console is turned off says so",
              (spanish ? /dura hasta que apagues la consola/ : /lasts until the console is turned off/).test(boot), boot);
        const lost = frontDisplayRow(spanish, { kept: "not_kept" }).row.note;
        check(language + ": a change not kept says it may not last", (spanish ? /puede que no dure/ : /may not last/).test(lost), lost);
        const kept = frontDisplayRow(spanish, { kept: "kept" }).row.note;
        check(language + ": a kept change says nothing about saving", !/sav|guard/i.test(kept), kept);
    }
}

// ---------------------------------------------------------------- one game, several copies

// The keys of the games shown, from the library's rows as the service sends
// them (services/mun-cardd/library.py: key "LOCATION/FILE"), by the games
// screen (GamesScreen.qml's all and games) under a place's filter...
function stageCopies(rows, place) {
    const source = qml("stage/GamesScreen.qml");
    const filters = [{ key: "all" }, { key: "console" }, { key: "removable" }];
    const screen = { cardMode: "absent", fromLibrary: false, CardClient: { library: rows }, query: "",
                     filters: filters, filterIndex: filters.findIndex((f) => f.key === place), all: null };
    screen.root = screen;
    for (const name of ["placeOf", "copyOrder"])
        screen[name] = bind(screen, functionText(source, name, 4));
    screen.all = bind(screen, handlerText(source, "readonly property var all", 4))();
    return bind(screen, handlerText(source, "readonly property var games", 4))().map((g) => g.key);
}

// ... and by the earlier designs' panel (Panels.qml's library()).
function panelCopies(rows) {
    const source = qml("Panels.qml");
    const object = { I18n: i18n(false), CardClient: { library: rows },
                     shell: { fromLibrary: false, cardMode: "absent", selectGame() {} } };
    for (const name of ["t", "action", "placeName", "copyOrder", "library"])
        object[name] = bind(object, functionText(source, name, 4));
    return object.library().options.map((option) => option.key);
}

// One edition kept more than once is one game, shown and played from one
// copy, chosen by the rule for it: the console's before removable storage's;
// in one place, a package named NAME.mun before one named otherwise (NAME.mundisk,
// the earlier name, is still read); then the earlier file in the library's
// order. A place's filter keeps that place's copy. Every case runs with the
// rows in the service's order and reversed: the order they arrive in never
// decides.
function copiesChecks() {
    const edition = "e".repeat(64);
    const row = (key, state = "valid") => ({ key: key, location: key.split("/")[0], file: key.split("/")[1], state: state,
                                             kind: "game", edition: edition, title: "Tower", version: "1.0",
                                             trust: "official", cover: "" });
    // What, the rows (a key, or a key and its state), the filter, the copy.
    const cases = [
        ["both names on the console: NAME.mun", ["console/tower.mun", "console/tower.mundisk"], "all", "console/tower.mun"],
        ["the same under the console's filter", ["console/tower.mun", "console/tower.mundisk"], "console", "console/tower.mun"],
        ["both names on removable storage: NAME.mun", ["microsd/tower.mun", "microsd/tower.mundisk"], "all", "microsd/tower.mun"],
        ["the same under removable storage's filter", ["microsd/tower.mun", "microsd/tower.mundisk"], "removable", "microsd/tower.mun"],
        ["two files of the earlier name in one place: the earlier file", ["console/a.mundisk", "console/b.mundisk"], "all",
         "console/a.mundisk"],
        ["a NAME.mun that is not valid: the copy that is", [["console/tower.mun", "invalid"], "console/tower.mundisk"], "all",
         "console/tower.mundisk"],
        ["the console's copy before removable storage's, whatever their names", ["console/tower.mundisk", "microsd/tower.mun"],
         "all", "console/tower.mundisk"],
        ["removable storage's filter keeps its own copy, NAME.mun first",
         ["console/tower.mun", "microsd/tower.mun", "microsd/tower.mundisk"], "removable", "microsd/tower.mun"],
    ];
    for (const [what, keys, place, wanted] of cases) {
        const rows = keys.map((key) => Array.isArray(key) ? row(...key) : row(key));
        for (const order of [rows, rows.slice().reverse()]) {
            const told = what + (order === rows ? "" : ", the rows reversed");
            const shown = stageCopies(order, place);
            check("games screen: " + told, JSON.stringify(shown) === JSON.stringify([wanted]), JSON.stringify(shown));
            if (place === "all") {
                const listed = panelCopies(order);
                check("earlier designs: " + told, JSON.stringify(listed) === JSON.stringify([wanted]), JSON.stringify(listed));
            }
        }
    }
}

startUpChecks();
awakeChecks();
panelChecks();
frontDisplayChecks();

// Main.qml's and Stage.qml's afterStart(), which follows the start-up (or a
// start without it): the front display hears that the dashboard is on the
// TV, once, before anything that follows can open a dialog over it
// (src/frontdisplay.h: the service ends its start-up scene and greets once a
// boot).
function dashboardChecks() {
    for (const file of ["Main.qml", "stage/Stage.qml"]) {
        for (const onTrial of [false, true]) {
            const calls = [];
            const note = (name) => () => { calls.push(name); };
            const object = {
                FrontDisplay: { dashboard: note("dashboard") },
                Memory: { settle: note("settle") },
                ShellSettings: { resolutionOnTrial: onTrial },
                askKeepResolution: note("askKeepResolution"),
                settings: { askKeepResolution: note("askKeepResolution") },
                showResult: note("showResult"),
                showRefusal: note("showRefusal")
            };
            bind(object, functionText(qml(file), "afterStart", 4))();
            check(file + (onTrial ? ", a display mode on trial" : "")
                  + ": afterStart tells the front display the dashboard is up, once and first",
                  calls.filter((name) => name === "dashboard").length === 1 && calls[0] === "dashboard", calls.join());
        }
    }
}
dashboardChecks();
errorChecks();
releaseChecks();
savesChecks();
copiesChecks();

// Home's game (stage/HomeGame.qml): the edition remembered, where it saves
// (`where`, as the launcher said of the session). A game of the library saves
// on the console; a whole card saves on itself, and is known by its serial.
// With both at hand Home takes the one that saves where the game did, whatever
// their order; with only the other, it is another copy, whose save is its own.
function homeChecks() {
    const source = qml("stage/HomeGame.qml");
    const edition = "e".repeat(64);
    const id = "studio.tower";
    const card = { card: true, id: id, key: "card:7", edition: edition, title: "Tower", places: ["removable"] };
    const packaged = { id: id, key: "console/tower.mun", edition: edition, title: "Tower", places: ["console"] };
    const renamed = { id: id, key: "removable/TOWER.mun", edition: edition, title: "Tower", places: ["removable"] };
    const another = { id: id, key: "console/fir.mun", edition: "f".repeat(64), title: "Tower", places: ["console"] };
    // What HomeGame.qml comes to, each value from the ones it reads.
    const home = (last, games, played = []) => {
        const scope = { last: last, games: games, played: played, copies: null };
        const value = (name) => bind(scope, valueText(source, name, 4))();
        scope.isCopy = bind(scope, functionText(source, "isCopy", 4));
        scope.copies = value("copies");
        return { lastHere: value("lastHere"), recent: value("recent"), unplayed: value("unplayed"), several: value("several") };
    };
    const pick = (last, games) => home(last, games).lastHere;
    const fromLibrary = { title: "Tower", edition: edition, where: "console" };
    const fromCard = { title: "Tower", edition: edition, where: "card", serial: "7" };
    for (const all of [[card, packaged], [packaged, card]]) {
        check("Home: a game of the library is taken from the library, the card at hand too", pick(fromLibrary, all) === packaged);
        check("Home: a whole card is taken from the card, the library's copy at hand too", pick(fromCard, all) === card);
    }
    check("Home: a game of the library is not taken from a whole card", pick(fromLibrary, [card]) === null);
    check("Home: a whole card is not taken from the library", pick(fromCard, [packaged]) === null);
    check("Home: the library's file elsewhere or renamed saves on the console all the same", pick(fromLibrary, [renamed]) === renamed);
    // Another card of the same edition is the same game and another copy: its
    // saves are its own. A card is not named by its serial alone either: what
    // is on it may have changed; nor by none, as a file written before the
    // serial was kept says it.
    const otherCard = Object.assign({}, card, { key: "card:9" }), changedCard = Object.assign({}, card, { edition: "f".repeat(64) });
    const unnamed = { title: "Tower", edition: edition, where: "card", serial: "" };
    check("Home: another whole card of the same edition is not taken for it", pick(fromCard, [otherCard]) === null
          && pick(fromCard, [otherCard, packaged]) === null);
    check("Home: nor is that card with another edition on it", pick(fromCard, [changedCard]) === null);
    check("Home: a whole card remembered without its serial is no card at hand",
          pick(unnamed, [card]) === null && pick(unnamed, [Object.assign({}, card, { key: "card:" })]) === null);
    check("Home: the same title of another edition is another game", pick(fromLibrary, [another]) === null);
    check("Home: a game remembered without its edition is asked for", pick({ title: "Tower", edition: "", where: "console" }, [card, packaged]) === null);
    check("Home: a game remembered without its place is asked for", pick({ title: "Tower", edition: edition, where: "" }, [card, packaged]) === null);
    check("Home: nothing remembered, nothing taken", pick({}, [card, packaged]) === null);
    // Without it, the one played last among those here, as the launcher
    // orders them; not one that is here twice, which is two saves.
    const tower = { id: "studio.tower", key: "a", places: ["console"] }, fir = { id: "studio.fir", key: "b", places: ["console"] };
    const twice = { id: "studio.fir", key: "c", places: ["removable"] }, nameless = { id: "", key: "d", places: ["console"] };
    const ids = (...names) => names.map((name) => ({ id: name }));
    check("Home: the one played last among those here", home({}, [tower, fir], ids("studio.away", "studio.fir", "studio.tower")).recent === fir);
    check("Home: a game here twice is not chosen for the player", home({}, [fir, tower, twice], ids("studio.fir", "studio.tower")).recent === tower);
    check("Home: a game without an identifier is not taken for one that was played",
          home({}, [nameless], ids("", "studio.away")).recent === null);
    check("Home: nor is one here twice offered as new, though one of them is on a microSD",
          home({}, [fir, twice, tower]).unplayed === tower && home({}, [fir, twice]).unplayed === null);
    check("Home: games without an identifier are each their own", home({}, [nameless, Object.assign({}, nameless, { key: "f" })]).unplayed === nameless);
    const both = [Object.assign({}, tower, { key: "e" }), tower, fir, twice];
    check("Home: the copies to choose from are of the one played last, or of the first",
          home({}, both, ids("studio.fir")).several.map((g) => g.key).join() === "b,c" && home({}, both).several.map((g) => g.key).join() === "e,a");
    check("Home: with no game there are none to choose from", home({}, [], ids("studio.fir")).several.length === 0);
}
homeChecks();

// What is said of a game played (I18n.qml): on Home, and as it is left.
function playedChecks() {
    const now = new Date(2026, 11, 25, 9, 30, 0), at = (...when) => new Date(...when).getTime() / 1000;
    for (const [spanish, today, yesterday] of [[false, "today, 08:05", "yesterday"], [true, "hoy a las 08:05", "ayer"]]) {
        const language = spanish ? "Spanish" : "English", say = i18n(spanish);
        check(language + ": how long: hours and minutes, and nothing under one minute",
              [0, 59, 60, 2539.6, 3600, 12300, undefined].map((s) => say.duration(s)).join("|")
              === "||1 min|42 min|1 h|3 h 25 min|", [0, 59, 60, 2539.6, 3600, 12300].map((s) => say.duration(s)).join("|"));
        check(language + ": today with its time, from midnight on", say.dayAndTime(at(2026, 11, 25, 8, 5), now) === today
              && say.dayAndTime(at(2026, 11, 25, 0, 0), now) !== yesterday, say.dayAndTime(at(2026, 11, 25, 8, 5), now));
        check(language + ": the day before is yesterday", say.dayAndTime(at(2026, 11, 24, 23, 59), now) === yesterday
              && say.dayAndTime(at(2026, 11, 24, 0, 0), now) === yesterday);
        check(language + ": a time to come, or none, is not said",
              say.dayAndTime(at(2026, 11, 25, 9, 31), now) === "" && say.dayAndTime(0, now) === "" && say.dayAndTime(undefined, now) === "");
    }
    // Which sessions need no answer: a notice, and no question.
    const say = i18n(false), ok = { title: "Tower", reason: "exited", code: 0 };
    const well = (more) => say.endedWell(Object.assign({}, ok, more));
    check("a session that ended as the player meant needs no answer",
          well({}) && well({ reason: "closed_by_player", code: 143 })
          && well({ saves: { ok: true, notes: [{ code: "saved" }, { code: "no_save_asked" }] } }));
    for (const more of [{ code: 1 }, { reason: "card_removed" }, { reason: "a_reason_of_tomorrow" }, { title: "" },
                        { saves: { ok: false, notes: [] } }, { saves: { ok: true, notes: [{ code: "save_unconfirmed" }] } },
                        { saves: { ok: true, notes: [{ code: "a_note_of_tomorrow" }] } }, { platform: { ok: false, code: "timeout", message: "words" } }])
        check("a session with something to tell is asked about: " + JSON.stringify(more), !well(more));
    check("a save is said to be kept only when a note, or its time, says so",
          say.saveKept({ ok: true, notes: [{ code: "saved" }] }) && say.saveKept({ ok: true, synced_at: 1797214000 })
          && !say.saveKept({ ok: true, notes: [{ code: "no_save_asked" }] }) && !say.saveKept({ ok: true, notes: [] }) && !say.saveKept(undefined));
}
playedChecks();

// What a session leaves for Home and for the return to a world
// (stage/GamesScreen.qml): the place and the edition the launcher says of
// the session, never what the console holds when its result is read. The
// stand-ins for noteSession() hold nothing of the medium: one it read would
// be an error. A and B are two editions of one game and version.
function sessionChecks() {
    const source = qml("stage/GamesScreen.qml");
    const a = "a".repeat(64);
    const b = "b".repeat(64);
    const ended = (more) => Object.assign({ session: "s1", reason: "exited", title: "Tower", version: "1.0.0",
                                            card_id: "studio.tower" }, more);
    const note = (result, noted) => {
        const kept = [];
        const scope = { LaunchClient: { lastResult: result }, notedSession: "",
                        ShellSettings: { sessionNoted: (s) => s === noted, rememberGame: (...args) => kept.push(args) } };
        try {
            bind(scope, functionText(source, "noteSession", 4))();
        } catch (error) {
            return "error: " + error.message;
        }
        return JSON.stringify(kept);
    };
    const kept = (edition, where, storage, serial) => JSON.stringify([[
        { title: "Tower", version: "1.0.0", edition: edition, where: where, serial: serial || "", storage: storage || "" }, "s1"]]);
    let told = note(ended({ where: "console", edition: a }));
    check("noteSession: a game of the library is kept as the launcher says: the console, its edition", told === kept(a, "console"), told);
    told = note(ended({ where: "console", storage: "removable", edition: a }));
    check("noteSession: what held its package is kept as the launcher says", told === kept(a, "console", "removable"), told);
    told = note(ended({ where: "card", serial: "NPT-game", edition: b }));
    check("noteSession: a whole card is kept as the launcher says: which card, its edition", told === kept(b, "card", "", "NPT-game"), told);
    told = note(ended({ where: "card", edition: b }));
    check("noteSession: a whole card the launcher does not name is kept without a serial", told === kept(b, "card"), told);
    told = note(ended({ where: "console", serial: "NPT-game", edition: a }));
    check("noteSession: a game of the library is on no card", told === kept(a, "console"), told);
    told = note(ended({ edition: a }));
    check("noteSession: a result that does not say where keeps the title and no edition", told === kept("", ""), told);
    told = note(ended({ where: "elsewhere", edition: a }));
    check("noteSession: a place it does not know is no place", told === kept("", ""), told);
    told = note(ended({ where: "card", edition: a }), "s1");
    check("noteSession: a session already noted, by this shell or one before, is not kept again", told === "[]", told);
    told = note(ended({ reason: "closed_by_player", where: "console", edition: a }));
    check("noteSession: a game closed with the system button is kept as one that ended by itself", told === kept(a, "console"), told);
    for (const reason of ["cancelled", "card_removed", "reader_lost", "start_failed", "prepare_failed", "no_image", "interrupted"]) {
        told = note(ended({ reason: reason, where: "card", edition: a }));
        check("noteSession: a session that may never have started is not kept: " + reason, told === "[]", told);
    }

    const back = (result, held) => {
        const scope = { LaunchClient: { lastResult: result, hasUnacknowledgedResult: true }, returnedSession: "",
                        cardMode: "valid", cardIsGame: true, cardWorld: false,
                        CardClient: { info: { id: held.id, version: held.version }, card: { edition: held.edition, serial: held.serial } } };
        bind(scope, functionText(source, "returnToWorld", 4))();
        return scope.cardWorld;
    };
    const cardA = { id: "studio.tower", version: "1.0.0", edition: a, serial: "NPT-game" };
    check("returnToWorld: back from a whole card, that card held: its world",
          back(ended({ where: "card", serial: "NPT-game", edition: a }), cardA) === true);
    check("returnToWorld: back from a whole card, another card of the same edition held: not its world",
          back(ended({ where: "card", serial: "NPT-other", edition: a }), cardA) === false);
    check("returnToWorld: a result that does not say which card: no world is taken for it",
          back(ended({ where: "card", edition: a }), cardA) === false
          && back(ended({ where: "card", edition: a }), Object.assign({}, cardA, { serial: undefined })) === false);
    check("returnToWorld: back from the library, a whole card of the same edition held: not its world",
          back(ended({ where: "console", edition: a }), cardA) === false);
    check("returnToWorld: back from a whole card, another edition of its version held: not its world",
          back(ended({ where: "card", serial: "NPT-game", edition: b }), cardA) === false);
    check("returnToWorld: a result that does not say its edition: no world is taken for it",
          back(ended({ where: "card", serial: "NPT-game" }), cardA) === false);
    check("returnToWorld: a result that does not say where: no world", back(ended({ edition: a }), cardA) === false);
}
sessionChecks();

// A question that deletes something opens on Cancel (Panels.qml, `initial`
// as Stage.openModal() reads it: the first action without it): an A pressed
// twice by habit resets nothing.
function resetChecks() {
    const source = qml("Panels.qml");
    const scope = { t: (en) => en, ShellSettings: { activeResolution: "auto" },
                    shell: { closeModal: "close", confirmResetConsole: "ask again", resetConsole: "reset" } };
    for (const name of ["reset", "resetConsole", "resetConsoleConfirm"]) {
        const content = bind(scope, functionText(source, name, 4))();
        const chosen = content.actions[content.initial || 0];
        check(name + ": opens on Cancel, which only closes it", chosen.label === "Cancel" && chosen.run === "close", chosen.label);
    }
}
resetChecks();

console.log("interface logic: " + passed + " passed, " + failed + " failed");
process.exit(failed === 0 ? 0 : 1);

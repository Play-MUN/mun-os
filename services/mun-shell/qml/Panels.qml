import QtQuick
import MUN.Shell

// What each entry's panel says and offers, from the console's real state:
// the card service, the launcher, the settings and the system. An option the
// console cannot perform yet says so ("Not available yet") instead of
// pretending; a value it can only show is shown as it is.
//
// `shell` is Main, which runs the actions.
QtObject {
    id: panels
    required property var shell

    function t(en, es) { return I18n.t(en, es) }

    function head(label) { return { kind: "head", label: label } }
    // `sound`: the one running it plays, "enter" when not given (Main.qml).
    function action(label, value, run, note, sound) {
        const option = { kind: "action", label: label, value: value || "", run: run, note: note || "" }
        if (sound !== undefined)
            option.sound = sound
        return option
    }
    function info(label, value, note) { return { kind: "info", label: label, value: value || "", note: note || "" } }
    function choice(label, values, index, choose, note) {
        return { kind: "choice", label: label, values: values, index: Math.max(0, index), value: values[Math.max(0, index)],
                 choose: choose, note: note || "" }
    }
    function unavailable(label) { return info(label, I18n.notAvailable) }
    // Play (`play`) and Eject safely need the launcher. While it does not
    // answer they do nothing: the option then says why, and what the player
    // can do if the launcher does not come back by itself.
    function needsLauncher(option, play) {
        option.play = play === true
        if (!LaunchClient.available)
            option.note = play ? t("The console cannot start a game right now. If this does not pass by itself, turn the console off and on again.",
                                   "La consola no puede iniciar un juego ahora mismo. Si no se resuelve sola, apágala y vuelve a encenderla.")
                               : t("The console cannot eject the card safely right now. If this does not pass by itself, turn the console off before taking the card out.",
                                   "La consola no puede retirar la tarjeta con seguridad ahora mismo. Si no se resuelve sola, apaga la consola antes de sacar la tarjeta.")
        return option
    }

    function build(key) {
        switch (key) {
        case "library": return library()
        case "card": return card()
        case "games": return games()
        case "settings": return settings()
        case "power": return power()
        case "display": return display()
        case "sound": return sound()
        case "appearance": return appearance()
        case "language": return languageAndTime()
        case "network": return network()
        case "controllers": return controllers()
        case "system": return system()
        }
        return { kicker: "", title: "", text: "", options: [] }
    }

    function waitingText() {
        const waiting = CardClient.waitingCount
        if (waiting === 0)
            return ""
        return " " + (waiting === 1 ? t("Another card is waiting.", "Otra tarjeta espera su turno.")
                                    : t(waiting + " more cards are waiting.", "Otras " + waiting + " tarjetas esperan su turno."))
    }

    // What the card does to the console, as it is (src/shape.h).
    function shapeText() {
        switch (Shape.source) {
        case "shape": return " " + t("The game dresses the console while its card is in.",
                                     "El juego viste la consola mientras su tarjeta está dentro.")
        case "lent": case "read": return " " + t("The console takes the card's colors.", "La consola toma los colores de la tarjeta.")
        }
        return ""
    }

    function card() {
        const kicker = t("CARD", "TARJETA")
        switch (shell.cardMode) {
        case "valid": {
            const info = CardClient.info
            const options = []
            if (info.kind === "game")
                options.push(needsLauncher(action(t("Play", "Jugar"), shell.launchable ? "" : shell.launchBlocker, shell.play, "", ""), true))
            options.push(needsLauncher(action(t("Eject safely", "Retirar con seguridad"),
                                              LaunchClient.releasePending ? t("Ejecting…", "Retirando…")
                                              : LaunchClient.available ? "" : shell.launchBlocker, shell.eject), false))
            return {
                kicker: kicker,
                title: info.title || t("Game", "Juego"),
                text: (info.kind === "game" ? t("The card is ready.", "La tarjeta está lista.") + shapeText()
                       : t("This card holds no game.", "Esta tarjeta no contiene ningún juego.")) + waitingText(),
                options: options
            }
        }
        case "invalid":
            return {
                kicker: kicker,
                title: t("Card not valid", "Tarjeta no válida"),
                text: I18n.cardError(CardClient.error) + waitingText(),
                options: [action(t("Details", "Detalles"), "", shell.showCardError)]
            }
        case "reading":
            return { kicker: kicker, title: t("Reading the game…", "Leyendo el juego…"), text: t("One moment.", "Un momento."), options: [] }
        case "released":
            return {
                kicker: kicker,
                title: t("You can remove the card", "Puedes retirar la tarjeta"),
                text: t("The console is done with it.", "La consola ha terminado con ella."),
                options: []
            }
        case "offline":
            return {
                kicker: kicker,
                title: t("Card reader unavailable", "Lector de tarjetas no disponible"),
                text: t("The console cannot reach its card reader. It reconnects on its own.",
                        "La consola no encuentra su lector de tarjetas. Se reconecta sola."),
                options: []
            }
        }
        if (shell.orbital)
            return {
                kicker: kicker,
                title: t("Insert a card", "Inserta una tarjeta"),
                text: t("Insert a card with a game to load its experience. The console will be shaped by the game while it is in.",
                        "Inserta una tarjeta con un juego para cargar su experiencia. La consola tomará la forma del juego mientras esté dentro.") + waitingText(),
                options: []
            }
        return {
            kicker: kicker,
            title: t("Slot empty", "Ranura vacía"),
            text: t("Insert a card with a game into the side of the console.",
                    "Inserta por el lateral de la consola una tarjeta con un juego.") + waitingText(),
            options: []
        }
    }

    // Games (docs/library.md): the packages of the library, one row for each
    // edition with the places it is in; or, once one is chosen, that game.
    function placeName(location) {
        return location === "console" ? t("console", "consola") : t("removable", "extraíble")
    }
    // The order of one edition's copies, the first being the one chosen: the
    // games screen's (stage/GamesScreen.qml, copyOrder).
    function copyOrder(a, b) {
        const place = c => c.location === "console" ? 0 : 1
        const named = c => String(c.file).endsWith(".mun") ? 0 : 1
        return place(a) - place(b) || named(a) - named(b) || (a.key < b.key ? -1 : a.key > b.key ? 1 : 0)
    }
    function library() {
        const kicker = t("GAMES", "JUEGOS")
        if (shell.fromLibrary) {
            const info = CardClient.info
            const trust = CardClient.card.trust === "official" ? t("Official.", "Oficial.") : t("Not from MUN's catalog.", "Ajeno al catálogo de MUN.")
            if (shell.cardMode === "valid") {
                const options = []
                if (info.kind === "game")
                    options.push(needsLauncher(action(t("Play", "Jugar"), shell.launchable ? "" : shell.launchBlocker, shell.play, "", ""), true))
                options.push(action(t("Back to games", "Volver a los juegos"), LaunchClient.releasePending ? "…" : "", shell.leaveGame, "", "back"))
                return {
                    kicker: kicker, title: info.title || "",
                    text: t("Version ", "Versión ") + (info.version || "") + ". " + trust + " "
                          + t("Its saves are kept on this console.", "Sus partidas se guardan en esta consola.") + shapeText(),
                    cover: shell.libraryCover(CardClient.card.library.key),
                    options: options
                }
            }
            if (shell.editionChanged)
                return { kicker: kicker, title: t("This game has changed", "Este juego ha cambiado"),
                         text: t("Nothing was opened.", "No se ha abierto nada."),
                         options: [action(t("Open it as it is now", "Abrirlo como es ahora"), "", shell.openChangedGame),
                                   action(t("Back to games", "Volver a los juegos"), "", shell.leaveGame, "", "back")] }
            if (shell.cardMode === "invalid")
                return { kicker: kicker, title: t("This game cannot be opened", "Este juego no se puede abrir"),
                         text: I18n.packageError(CardClient.error),
                         options: [action(t("Back to games", "Volver a los juegos"), "", shell.leaveGame, "", "back")] }
            return { kicker: kicker, title: t("Opening…", "Abriendo…"), text: t("One moment.", "Un momento."), options: [] }
        }
        // A medium in the reader that is itself a game: its own panel, as on
        // a console without a library (reading, Play, Eject safely, not
        // valid, remove it), here under Games.
        if (shell.cardMode !== "absent" && shell.cardMode !== "offline") {
            const panel = card()
            panel.kicker = kicker
            return panel
        }
        // One row for each edition, its copies' places beside it; the copy
        // chosen is the first in copyOrder.
        const rows = [], byEdition = {}
        const packages = CardClient.library
        for (let i = 0; i < packages.length; ++i) {
            const p = packages[i]
            if (p.state !== "valid" || p.kind !== "game")
                continue
            let row = byEdition[p.edition]
            if (!row) {
                row = byEdition[p.edition] = { title: p.title, version: p.version, trust: p.trust, copies: [] }
                rows.push(row)
            }
            row.copies.push(p)
        }
        for (const row of rows)
            row.copies.sort(copyOrder)
        rows.sort((a, b) => a.title.localeCompare(b.title) || a.version.localeCompare(b.version))
        const options = rows.map(row => {
            const first = row.copies[0]
            const places = row.copies.map(c => placeName(c.location)).filter((v, i, all) => all.indexOf(v) === i).join(" · ")
            const option = action(row.title, places, () => shell.selectGame(first.key, first.edition),
                                  t("Version ", "Versión ") + row.version + (row.trust === "official" ? "" : t(" · not from MUN's catalog", " · ajeno al catálogo de MUN")))
            option.key = first.key
            option.cover = first.cover
            return option
        })
        return {
            kicker: kicker,
            title: t("Games", "Juegos"),
            text: options.length === 0 ? t("No games on this console yet.", "Todavía no hay juegos en esta consola.")
                  : rows.length === 1 ? t("One game.", "Un juego.") : t(rows.length + " games.", rows.length + " juegos."),
            // The cover of the row in focus is Main's to show (listCover): read
            // here, it made this panel depend on the option chosen from it.
            options: options
        }
    }
    function games() {
        const title = CardClient.info.title || t("Game", "Juego")
        // Universe (the orbital design): what is at hand, and nothing promised.
        if (shell.orbital)
            return {
                kicker: t("UNIVERSE", "UNIVERSO"),
                title: t("Universe", "Universo"),
                text: shell.hasGame ? t("Right now you have " + title + " at hand.", "Ahora mismo tienes a mano " + title + ".")
                                    : t("Nothing here yet.", "Todavía no hay nada aquí."),
                options: shell.hasGame ? [needsLauncher(action(title, shell.launchable ? t("Play", "Jugar") : shell.launchBlocker, shell.play, "", ""), true)] : []
            }
        return {
            kicker: t("MY GAMES", "MIS JUEGOS"),
            title: t("My games", "Mis juegos"),
            text: shell.hasGame ? t("Right now you have " + title + " at hand.", "Ahora mismo tienes a mano " + title + ".")
                                : t("There are no games on the console.", "No hay ningún juego en la consola."),
            options: shell.hasGame ? [needsLauncher(action(title, shell.launchable ? t("Play", "Jugar") : shell.launchBlocker, shell.play, "", ""), true)] : []
        }
    }

    function settings() {
        return {
            kicker: t("SETTINGS", "CONFIGURACIÓN"),
            title: t("Settings", "Configuración"),
            text: t("Display, sound, appearance, language and time, network and system.",
                    "Pantalla, sonido, apariencia, idioma y hora, red y sistema."),
            options: []
        }
    }

    function power() {
        return {
            kicker: t("POWER", "ENERGÍA"),
            title: t("Turn off", "Apagar"),
            text: t("Turns the console off cleanly after you confirm. Your games and saves stay where they are.",
                    "Apaga la consola de forma segura cuando lo confirmes. Tus juegos y partidas se quedan donde están."),
            options: []
        }
    }

    // The seven sections. Each option says what it is today: one that works
    // changes the console at once (the resolution through its dialog); one
    // that only informs shows the value as the system has it; one the console
    // does not have yet says "Not available yet". Nothing here needs an
    // account.
    function display() {
        const areas = [100, 97, 94, 91]
        return {
            kicker: t("DISPLAY", "PANTALLA"),
            title: t("Display", "Pantalla"),
            text: t("What reaches your TV.", "Lo que llega a tu televisor."),
            options: [
                // Chosen in a dialog, since a change restarts the shell; only
                // shown where the display offers no choice.
                ShellSettings.resolutions.length > 0
                    ? action(t("Resolution", "Resolución"), resolutionValue(), shell.askResolution,
                             t("If the picture does not come back, the console returns to the previous one on its own.",
                               "Si la imagen no vuelve, la consola vuelve sola a la anterior."))
                    : info(t("Resolution", "Resolución"), resolutionValue()),
                choice(t("Safe area", "Zona segura"), areas.map(a => a + " %"), areas.indexOf(ShellSettings.safeArea),
                       i => ShellSettings.safeArea = areas[i],
                       t("Brings the interface in from the edges of a TV that crops them.",
                         "Aleja la interfaz de los bordes en un televisor que los recorta.")),
                // Also chosen in a dialog: a change restarts the shell.
                Object.assign(action(t("Color range", "Rango de color"), rangeName(ShellSettings.colourRange), shell.askColourRange,
                                     t("If blacks look gray, choose Full; if the darkest shades merge into black, Limited.",
                                       "Si los negros se ven grises, elige Completo; si los tonos más oscuros se funden con el negro, Limitado.")),
                              { key: "range" }),
                unavailable("HDR"),
                // The rates the display lists at the size in use: chosen in a
                // dialog, tried and kept or undone as a resolution is.
                ShellSettings.refreshRates.length > 1
                    ? action(t("Refresh rate", "Frecuencia"), rateName(ShellSettings.activeRate), shell.askRate,
                             t("The rates this display takes at " + resolutionName(ShellSettings.currentResolution) + ".",
                               "Las frecuencias que admite esta pantalla en " + resolutionName(ShellSettings.currentResolution) + "."))
                    : ShellSettings.activeRate !== "" ? info(t("Refresh rate", "Frecuencia"), rateName(ShellSettings.activeRate))
                    : unavailable(t("Refresh rate", "Frecuencia")),
                frontDisplay()
            ]
        }
    }

    // The front display's brightness, or its Off, as its service holds them
    // (FrontDisplay, services/mun-displayd). Night is also the level the
    // panel dims to when nobody plays; the service never goes past High.
    function frontDisplay() {
        const label = t("Front display", "Pantalla frontal")
        if (!FrontDisplay.available)
            return info(label, t("Not found", "No encontrada"),
                        t("The console cannot reach its front display.", "La consola no encuentra su pantalla frontal."))
        const levels = [6, 12, 20]
        let nearest = 0
        for (let i = 1; i < levels.length; ++i) {
            if (Math.abs(levels[i] - FrontDisplay.level) < Math.abs(levels[nearest] - FrontDisplay.level))
                nearest = i
        }
        const dark = FrontDisplay.off || !FrontDisplay.known
        let note = t("The small screen on the front of the console. When nobody plays, it dims to Night and then turns off.",
                     "La pequeña pantalla del frente de la consola. Cuando nadie juega, baja a Noche y luego se apaga.")
        if (!FrontDisplay.known)
            note = t("Your earlier choice could not be read: the front display stays off until you choose.",
                     "No se pudo leer tu elección anterior: la pantalla frontal sigue apagada hasta que elijas.")
        else if (FrontDisplay.kept === "this_boot")
            note = t("This choice could not be saved: it lasts until the console is turned off.",
                     "No se pudo guardar esta elección: dura hasta que apagues la consola.")
        else if (FrontDisplay.kept === "not_kept")
            note = t("This choice could not be saved, and may not last.", "No se pudo guardar esta elección y puede que no dure.")
        return choice(label, [t("Off", "Desactivada"), t("Night", "Noche"), t("Normal", "Normal"), t("High", "Alta")],
                      dark ? 0 : 1 + nearest,
                      i => i === 0 ? FrontDisplay.turnOff() : FrontDisplay.choose(levels[i - 1]), note)
    }

    function sound() {
        return {
            kicker: t("SOUND", "SONIDO"),
            title: t("Sound", "Sonido"),
            text: t("What reaches your ears.", "Lo que llega a tus oídos."),
            options: [
                choice(t("System sounds", "Sonidos del sistema"), [t("On", "Activados"), t("Off", "Desactivados")],
                       ShellSettings.systemSounds ? 0 : 1, i => ShellSettings.systemSounds = i === 0,
                       t("The menus' sounds and the start-up's.", "Los sonidos de los menús y el del arranque.")),
                choice(t("Game sounds on the menus", "Sonidos del juego en los menús"), [t("On", "Activados"), t("Off", "Desactivados")],
                       ShellSettings.gameSounds ? 0 : 1, i => ShellSettings.gameSounds = i === 0,
                       t("A game's own sounds for the menus.", "Los sonidos propios de un juego en los menús.")),
                soundOutput(),
                soundFormat()
            ]
        }
    }

    // Where the sound goes, as the image declares it (SystemInfo.soundOutput),
    // once there is a sound card to play to; without one, none. Both only
    // inform: there is one output today, and one format for the console's
    // own sounds.
    function soundOutput() {
        const label = t("Output", "Salida")
        const card = SystemInfo.soundCard()
        if (card === "")
            return info(label, t("None", "Ninguna"), t("No sound device has appeared.", "No ha aparecido ningún dispositivo de sonido."))
        switch (SystemInfo.soundOutput) {
        case "hdmi":
            return info(label, t("HDMI · TV", "HDMI · Televisor"),
                        t("Headphones and Bluetooth come later.", "Los auriculares y el Bluetooth llegarán más adelante."))
        case "virtual":
            return info(label, t("Virtual machine", "Máquina virtual"),
                        t("The sound comes out of the computer that runs it.", "El sonido sale por el ordenador que la ejecuta."))
        }
        return info(label, card, t("The system's sound card.", "La tarjeta de sonido del sistema."))
    }
    function soundFormat() {
        const label = t("Format", "Formato")
        if (SystemInfo.soundCard() === "")
            return info(label, "—")
        const channels = SystemSounds.channels
        const layout = channels === 2 ? t("Stereo", "Estéreo") : channels === 1 ? "Mono"
                     : channels + t(" channels", " canales")
        const khz = SystemSounds.rate / 1000
        const rate = Number.isInteger(khz) ? String(khz) : (I18n.spanish ? khz.toFixed(1).replace(".", ",") : khz.toFixed(1))
        return info(label, layout + " · " + rate + " kHz",
                    t("The console's own sounds; each game plays in its own.", "El de los sonidos de la consola; cada juego usa el suyo."))
    }

    function appearance() {
        return {
            kicker: t("APPEARANCE AND ACCESSIBILITY", "APARIENCIA Y ACCESIBILIDAD"),
            title: t("Appearance and accessibility", "Apariencia y accesibilidad"),
            text: t("How the console looks and moves.", "Cómo se ve y se mueve la consola."),
            options: [
                // How a game dresses the console (docs/shape.md).
                choice("MUN Shape", [t("Full", "Completo"), t("Colors only", "Solo colores"), t("Off", "Desactivado")],
                       ["full", "colours", "off"].indexOf(ShellSettings.shapeMode),
                       i => ShellSettings.shapeMode = ["full", "colours", "off"][i],
                       t("How a game dresses the console.", "Cómo viste un juego la consola.")),
                // A game's world holds still and comes in with a fade; the
                // stage's own changes are at once. The start-up is the same.
                choice(t("Reduce motion", "Reducir movimiento"), [t("Off", "Desactivado"), t("On", "Activado")],
                       ShellSettings.reduceMotion ? 1 : 0, i => ShellSettings.reduceMotion = i === 1,
                       t("The games' worlds hold still and the menus move less.",
                         "Los mundos de los juegos se quedan quietos y los menús se mueven menos."))
            ]
        }
    }

    // A zone's name as people read it: "America/Mexico_City" → "Mexico City".
    function zoneName(zone) {
        if (!zone || zone.indexOf("/") < 0)
            return zone || "UTC"
        return zone.substring(zone.indexOf("/") + 1).replace(/_/g, " ").replace(/\//g, " · ")
    }
    function two(n) { return (n < 10 ? "0" : "") + n }
    // Who sets the time, the zone and, by hand, the time itself
    // (src/timecontrol.h). A zone is chosen from a list in this same panel:
    // its regions, then a region's zones (shell.zonePicker).
    function languageAndTime() {
        const kicker = t("LANGUAGE AND TIME", "IDIOMA Y HORA")
        const title = t("Language and time", "Idioma y hora")
        if (shell.zonePicker === "regions")
            return {
                kicker: kicker, title: t("Time zone", "Zona horaria"),
                text: t("Where you are. The time does not move: it is only shown in another zone.",
                        "Dónde estás. La hora no cambia: solo se muestra en otra zona."),
                options: TimeControl.regions().map(region => {
                    const option = action(region === "UTC" ? "UTC" : region.replace(/_/g, " "),
                                          TimeControl.zone.split("/")[0] === region || (region === "UTC" && TimeControl.zone === "UTC")
                                              ? zoneName(TimeControl.zone) : "",
                                          () => shell.openZoneRegion(region))
                    option.key = region
                    return option
                })
            }
        if (shell.zonePicker !== "")
            return {
                kicker: kicker, title: shell.zonePicker.replace(/_/g, " "),
                text: t("Back returns to the regions.", "Atrás vuelve a las regiones."),
                options: TimeControl.zonesIn(shell.zonePicker).map(entry => {
                    const option = action(entry.name, entry.zone === TimeControl.zone ? t("In use", "En uso") : "",
                                          () => shell.chooseZone(entry.zone))
                    option.key = entry.zone
                    return option
                })
            }
        const options = [
            choice(t("Language", "Idioma"), I18n.languages.map(language => language.name), I18n.languageIndex,
                   i => ShellSettings.language = I18n.languages[i].key),
            choice(t("Time format", "Formato de hora"), [t("24-hour", "24 horas"), t("12-hour", "12 horas")],
                   ShellSettings.clockFormat === "12h" ? 1 : 0, i => ShellSettings.clockFormat = i === 1 ? "12h" : "24h"),
            head(t("CLOCK", "RELOJ"))
        ]
        if (!TimeControl.available) {
            options.push(info(t("Time zone", "Zona horaria"), TimeControl.zone), unavailable(t("Set time", "Ajuste de hora")))
        } else {
            // Who sets the time: said as it is, synchronized or waiting.
            const sourceNote = !TimeControl.canAutomatic
                ? t("This console has no time service: you set the time.", "Esta consola no tiene servicio de hora: la pones tú.")
                : TimeControl.automatic
                ? (TimeControl.synchronized ? t("Set from the internet.", "Puesta desde internet.")
                                            : t("Set from the internet when the console is connected; until then it keeps its own.",
                                                "Puesta desde internet cuando la consola se conecte; mientras, conserva la suya."))
                : t("Set by you. The console keeps it; a long power cut can set it back.",
                    "Puesta por ti. La consola la conserva; un corte de corriente largo puede retrasarla.")
            const source = TimeControl.canAutomatic
                ? choice(t("Time set by", "Hora puesta por"), [t("The internet", "Internet"), t("You", "Ti")],
                         TimeControl.automatic ? 0 : 1, i => shell.setAutomaticTime(i === 0), sourceNote)
                : info(t("Time set by", "Hora puesta por"), t("You", "Ti"), sourceNote)
            source.key = "source"
            const zone = action(t("Time zone", "Zona horaria"), zoneName(TimeControl.zone), shell.openZones,
                                t("Changing it does not move the time: it is shown in the new zone.",
                                  "Cambiarla no mueve la hora: se muestra en la nueva zona."))
            zone.key = "zone"
            options.push(source, zone)
            if (!TimeControl.automatic) {
                // The time by hand: a draft, applied as one.
                const d = shell.timeDraft
                const years = [], hours = [], minutes = [], days = []
                for (let y = 2025; y <= 2040; ++y) years.push(String(y))
                for (let h = 0; h < 24; ++h) hours.push(two(h))
                for (let m = 0; m < 60; ++m) minutes.push(two(m))
                const inMonth = new Date(d.year, d.month, 0).getDate()
                for (let day = 1; day <= inMonth; ++day) days.push(String(day))
                const months = []
                for (let m = 0; m < 12; ++m) months.push(Qt.locale(I18n.spanish ? "es_ES" : "en_US").standaloneMonthName(m))
                // Left and Right change a field on screen; A sets the time
                // the fields show (Main.qml: saveTime); Back with a change
                // not set asks (unsavedTime below).
                const fieldNote = TimeControl.busy
                    ? t("Setting the time…", "Poniendo la hora…")
                    : shell.timeDraftEdited
                    ? t("Not set yet: A sets this time, in " + zoneName(TimeControl.zone) + ".",
                        "Sin poner todavía: A pone esta hora, en " + zoneName(TimeControl.zone) + ".")
                    : t("Left and Right change it; A sets the time.",
                        "Izquierda y derecha la cambian; A pone la hora.")
                const field = (label, values, index, choose) => {
                    const option = choice(label, values, index, choose, fieldNote)
                    option.accept = shell.saveTime
                    option.acceptSound = "success"
                    return option
                }
                options.push(
                    field(t("Day", "Día"), days, Math.min(d.day, inMonth) - 1, i => shell.draftTime("day", i + 1)),
                    field(t("Month", "Mes"), months, d.month - 1, i => shell.draftTime("month", i + 1)),
                    field(t("Year", "Año"), years, d.year - 2025, i => shell.draftTime("year", 2025 + i)),
                    field(t("Hour", "Hora"), hours, d.hour, i => shell.draftTime("hour", i)),
                    field(t("Minute", "Minuto"), minutes, d.minute, i => shell.draftTime("minute", i)))
            }
        }
        return {
            kicker: kicker, title: title,
            text: t("The console's language and its clock.", "El idioma de la consola y su reloj."),
            options: options
        }
    }

    // "2560x1440" → "1440p", "2560 × 1440".
    function resolutionName(mode) { return mode.split("x")[1] + "p" }
    function resolutionSize(mode) { return mode.replace("x", " × ") }
    // The colour range (displaymode.h): how the console sends its colours,
    // and so how dark a TV shows its blacks.
    function rangeName(range) {
        switch (range) {
        case "full": return t("Full", "Completo")
        case "limited": return t("Limited", "Limitado")
        }
        return t("Automatic", "Automático")
    }

    // "60000" → "60 Hz", "59940" → "59.94 Hz" (in Spanish, "59,94 Hz").
    function rateName(milliHz) {
        const rate = Number(milliHz) / 1000
        const shown = Math.abs(rate - Math.round(rate)) < 0.005 ? String(Math.round(rate)) : rate.toFixed(2)
        return (I18n.spanish ? shown.replace(".", ",") : shown) + " Hz"
    }
    function resolutionValue() {
        const active = ShellSettings.activeResolution
        if (active !== "auto")
            return resolutionName(active)
        return SystemInfo.displayHeight > 0 ? t("Automatic (" + SystemInfo.displayHeight + "p)", "Automática (" + SystemInfo.displayHeight + "p)")
                                            : t("Automatic", "Automática")
    }

    // How strong a network is heard, in words: its signal in dBm.
    function signalName(dbm) {
        return dbm >= -55 ? t("Excellent", "Excelente") : dbm >= -67 ? t("Good", "Buena")
             : dbm >= -75 ? t("Fair", "Regular") : t("Weak", "Débil")
    }
    function quoted(name) { return I18n.spanish ? "«" + name + "»" : "“" + name + "”" }
    // The cable informs; Wi-Fi joins only the networks the player chose
    // (services/mun-network, through NetworkControl). Its lists open in this
    // same panel: what a scan found, and the networks chosen
    // (shell.networkPicker).
    function network() {
        const kicker = t("NETWORK", "RED")
        if (shell.networkPicker === "networks") {
            const found = NetworkControl.networks
            const again = action(t("Search again", "Buscar de nuevo"), NetworkControl.scanning ? t("Searching…", "Buscando…") : "",
                                 NetworkControl.scan)
            again.key = "rescan"
            const options = [again]
            for (const n of found) {
                const unsupported = n.security === "enterprise" || n.security === "wep"
                const open = n.security === "open" || n.security === "owe"
                const value = unsupported ? t("Not supported", "No compatible")
                            : [n.saved ? t("Saved", "Guardada") : open ? t("Open", "Abierta") : "", signalName(n.signal)]
                                  .filter(word => word !== "").join(" · ")
                const option = n.current ? info(n.name, t("Connected", "Conectada"))
                                         : action(n.name, value, () => shell.chooseNetwork(n))
                option.key = n.ssid
                options.push(option)
            }
            return {
                kicker: kicker, title: t("Wi-Fi networks", "Redes Wi-Fi"),
                text: NetworkControl.scanning && found.length === 0 ? t("Searching for networks…", "Buscando redes…")
                    : found.length === 0 ? t("No network was found.", "No se ha encontrado ninguna red.")
                    : t("A joins a network; Back returns.", "A conecta con una red; Atrás vuelve."),
                options: options
            }
        }
        if (shell.networkPicker === "saved") {
            return {
                kicker: kicker, title: t("Saved networks", "Redes guardadas"),
                text: t("The console joins them by itself. A forgets one.", "La consola se conecta a ellas sola. A olvida una."),
                options: NetworkControl.saved.map(n => {
                    const option = action(n.name, n.ssid === NetworkControl.ssid ? t("Connected", "Conectada") : "",
                                          () => shell.askForget(n))
                    option.key = n.ssid
                    return option
                })
            }
        }
        // Nothing connects, cable or Wi-Fi, until the player allows it (the
        // welcome asks; services/mun-network keeps the answer).
        const options = [head("INTERNET")]
        if (!NetworkControl.available) {
            options.push(info(t("Internet connection", "Conexión a internet"), "…"))
        } else {
            const allow = choice(t("Internet connection", "Conexión a internet"), [t("On", "Activada"), t("Off", "Desactivada")],
                                 NetworkControl.internet ? 0 : 1, i => shell.setInternet(i === 0),
                                 NetworkControl.internet ? t("The console may connect by cable or Wi-Fi.", "La consola puede conectarse por cable o Wi-Fi.")
                                                         : t("Nothing connects, by cable or Wi-Fi.", "Nada se conecta, ni por cable ni por Wi-Fi."))
            allow.key = "internet"
            options.push(allow)
        }
        const allowed = NetworkControl.internet
        const wired = !SystemInfo.wiredPresent ? t("Not detected", "No detectado")
                    : !allowed ? t("Off", "Desactivado")
                    : SystemInfo.wiredConnected ? t("Connected", "Conectado") : t("Not connected", "Sin conectar")
        const wiredAddresses = SystemInfo.addresses.filter(a => !a.startsWith("wl"))
        options.push(head(t("WIRED", "CABLE")),
                     info(t("Ethernet", "Cable"), wired,
                          !SystemInfo.wiredPresent ? t("The console has no wired network interface.", "La consola no tiene interfaz de red por cable.")
                          : !allowed ? t("Turn on the internet connection to use it.", "Activa la conexión a internet para usarlo.")
                          : wiredAddresses.length > 0 ? wiredAddresses.join(" · ")
                          : t("Plug in a network cable: it connects by itself.", "Conecta un cable de red: se conecta solo.")),
                     head("WI-FI"))
        if (!SystemInfo.wifiPresent && !NetworkControl.radio) {
            options.push(info("Wi-Fi", t("No adapter", "Sin adaptador"),
                              t("The console has no Wi-Fi adapter.", "La consola no tiene adaptador Wi-Fi.")))
        } else if (!NetworkControl.available) {
            options.push(info("Wi-Fi", "…"))
        } else if (!allowed) {
            options.push(info("Wi-Fi", t("Off", "Desactivado"),
                              t("Turn on the internet connection to use it.", "Activa la conexión a internet para usarlo.")))
        } else {
            const power = choice("Wi-Fi", [t("On", "Activado"), t("Off", "Desactivado")], NetworkControl.on ? 0 : 1,
                                 i => NetworkControl.setOn(i === 0),
                                 NetworkControl.on ? t("It joins only the networks you chose.", "Solo se conecta a las redes que tú elijas.")
                                                   : t("The console does not look for networks.", "La consola no busca redes."))
            power.key = "wifi"
            options.push(power)
            if (NetworkControl.on) {
                const wifiAddresses = SystemInfo.addresses.filter(a => a.startsWith("wl"))
                const joined = info(t("Network", "Red"), NetworkControl.name !== "" ? NetworkControl.name : t("Not connected", "Sin conectar"),
                                    shell.joining ? t("Joining " + quoted(shell.joining.name) + "…", "Conectando con " + quoted(shell.joining.name) + "…")
                                    : NetworkControl.name !== "" ? (wifiAddresses.length > 0 ? wifiAddresses.join(" · ")
                                                                    : t("Waiting for an address…", "Esperando una dirección…"))
                                    : t("Find networks to join one.", "Busca redes para conectarte a una."))
                joined.key = "joined"
                const find = action(t("Find networks", "Buscar redes"), "", shell.openNetworks)
                find.key = "networks"
                options.push(joined, find)
                if (NetworkControl.saved.length > 0) {
                    const saved = action(t("Saved networks", "Redes guardadas"), String(NetworkControl.saved.length), shell.openSaved)
                    saved.key = "saved"
                    options.push(saved)
                }
            }
        }
        return {
            kicker: kicker,
            title: t("Network", "Red"),
            text: t("MUN needs no connection to play. It only uses one if you want it to.",
                    "MUN no necesita conexión para jugar. Solo la usa si tú quieres."),
            options: options
        }
    }

    // Bluetooth controllers (services/mun-bluetooth, through
    // BluetoothControl): the ones paired, connected or not, and a scan for one
    // in pairing mode, whose list opens in this same panel
    // (shell.controllerPicker). A controller on a cable needs nothing here.
    function controllers() {
        const kicker = t("CONTROLLERS", "MANDOS")
        if (shell.controllerPicker === "found") {
            const found = BluetoothControl.found
            const again = action(t("Search again", "Buscar de nuevo"), BluetoothControl.scanning ? t("Searching…", "Buscando…") : "",
                                 BluetoothControl.scan)
            again.key = "rescan"
            const options = [again]
            for (const d of found) {
                const option = action(d.name, shell.pairing && shell.pairing.address === d.address ? t("Pairing…", "Emparejando…")
                                              : d.kind === "controller" ? t("Controller", "Mando")
                                              : d.kind === "keyboard" ? t("Keyboard", "Teclado")
                                              : d.kind === "mouse" ? t("Mouse", "Ratón") : "",
                                      () => shell.pairController(d))
                option.key = d.address
                options.push(option)
            }
            return {
                kicker: kicker, title: t("Controllers found", "Mandos encontrados"),
                text: BluetoothControl.scanning ? t("Searching for 10 seconds…", "Buscando durante 10 segundos…")
                    : found.length === 0 ? t("None was found. Is the controller in pairing mode?",
                                             "No se ha encontrado ninguno. ¿Está el mando en modo de emparejamiento?")
                    : t("A pairs one; Back returns.", "A empareja uno; Atrás vuelve."),
                options: options
            }
        }
        const options = [head("BLUETOOTH")]
        if (!BluetoothControl.available) {
            options.push(info("Bluetooth", "…"))
        } else if (!BluetoothControl.adapter) {
            options.push(info("Bluetooth", t("No adapter", "Sin adaptador"),
                              t("The console has no Bluetooth adapter.", "La consola no tiene adaptador Bluetooth.")))
        } else {
            const find = action(t("Find controllers", "Buscar mandos"), "", shell.openControllers,
                                t("Put the controller in pairing mode first.", "Pon antes el mando en modo de emparejamiento."))
            find.key = "find"
            options.push(find)
            if (BluetoothControl.devices.length > 0) {
                options.push(head(t("PAIRED", "EMPAREJADOS")))
                for (const d of BluetoothControl.devices) {
                    const option = action(d.name, d.connected ? t("Connected", "Conectado")
                                                  : d.blocked ? t("Disconnected", "Desconectado") : t("Not connected", "Sin conectar"),
                                          () => shell.openModal(controller(d)),
                                          d.blocked ? t("You disconnected it. A connects it again or forgets it.",
                                                        "Lo desconectaste. A lo vuelve a conectar o lo olvida.")
                                                    : t("It connects by itself when you turn it on. A disconnects or forgets it.",
                                                        "Se conecta solo al encenderlo. A lo desconecta o lo olvida."))
                    option.key = d.address
                    options.push(option)
                }
            }
        }
        return {
            kicker: kicker,
            title: t("Controllers", "Mandos"),
            text: t("Pair a Bluetooth controller to play without a cable.", "Empareja un mando Bluetooth para jugar sin cable."),
            options: options
        }
    }
    function paired(name) {
        return {
            title: t("Paired", "Emparejado"),
            text: t(quoted(name) + " is paired. It connects by itself whenever you turn it on.",
                    quoted(name) + " está emparejado. Se conecta solo cada vez que lo enciendas."),
            actions: [{ label: t("OK", "Aceptar"), run: shell.closeModal }]
        }
    }
    // Why a controller was not paired, by the helper's exit status
    // (services/mun-bluetooth/README.md).
    function notPaired(name, code) {
        return {
            title: t("Not paired", "Sin emparejar"),
            text: code === 66 ? t(quoted(name) + " did not accept. A device that asks for a code cannot be paired with this console.",
                                  quoted(name) + " no lo ha aceptado. Un dispositivo que pide un código no se puede emparejar con esta consola.")
                : code === 67 ? t(quoted(name) + " was not reached. Is it still in pairing mode?",
                                  "No se ha llegado a " + quoted(name) + ". ¿Sigue en modo de emparejamiento?")
                : code === 69 ? t("The console has no Bluetooth adapter.", "La consola no tiene adaptador Bluetooth.")
                : t("The console could not pair " + quoted(name) + ".", "La consola no ha podido emparejar " + quoted(name) + "."),
            actions: [{ label: t("Close", "Cerrar"), run: shell.closeModal }]
        }
    }
    // What can be done with a paired controller. Disconnected by hand it
    // stays away, on or off, until it is connected again here; with
    // nothing else to drive the console, the stage lets it back by itself
    // (stage/Pairing.qml).
    function controller(device) {
        const away = device.blocked
        return {
            title: quoted(device.name),
            text: away ? t("You disconnected this controller. Connect it to use it again; if it is off, turn it on afterwards.",
                           "Desconectaste este mando. Conéctalo para volver a usarlo; si está apagado, enciéndelo después.")
                       : t("Disconnected, it stays away until you connect it again here, even if it is on.",
                           "Desconectado, no vuelve hasta que lo conectes de nuevo aquí, aunque esté encendido."),
            actions: [away ? { label: t("Connect", "Conectar"),
                               run: () => { shell.closeModal(); BluetoothControl.connectDevice(device.address) } }
                           : { label: t("Disconnect", "Desconectar"),
                               run: () => { shell.closeModal(); BluetoothControl.disconnectDevice(device.address) } },
                      { label: t("Forget", "Olvidar"), run: () => shell.askForgetController(device) },
                      { label: t("Cancel", "Cancelar"), run: shell.closeModal }]
        }
    }
    function forgetController(device) {
        return {
            title: t("Forget " + quoted(device.name) + "?", "¿Olvidar " + quoted(device.name) + "?"),
            text: t("To use it again, it has to be paired again.", "Para volver a usarlo habrá que emparejarlo otra vez."),
            actions: [{ label: t("Forget", "Olvidar"), run: () => BluetoothControl.forget(device.address) },
                      { label: t("Cancel", "Cancelar"), run: shell.closeModal }]
        }
    }

    // ------------------------------------------------- the network's dialogs

    // The keyboard's content (KeyboardLayer) for a network's passphrase.
    function passphrase(network) {
        return {
            title: t("Password for " + quoted(network.name), "Contraseña de " + quoted(network.name)),
            text: t("To join this network. The console keeps it to join again by itself.",
                    "Para conectarte a esta red. La consola la guarda para volver a conectarse sola."),
            secret: true,
            maxLength: 64,
            submitLabel: t("Join", "Conectar"),
            check: value => value.length < 8 ? t("At least 8 characters.", "Al menos 8 caracteres.")
                          : value.length === 64 && !/^[0-9a-fA-F]{64}$/.test(value) ? t("At most 63 characters.", "Como mucho 63 caracteres.")
                          : "",
            submit: value => shell.joinNetwork(network, value),
            cancel: () => {}
        }
    }
    function joined(network) {
        return {
            title: t("Connected", "Conectada"),
            text: t("The console joined " + quoted(network.name) + ". It joins it by itself from now on.",
                    "La consola se ha conectado a " + quoted(network.name) + ". A partir de ahora se conecta sola."),
            actions: [{ label: t("OK", "Aceptar"), run: shell.closeModal }]
        }
    }
    // Why a network was not joined, by the helper's exit status
    // (services/mun-network/README.md).
    function notJoined(network, code) {
        const close = { label: t("Close", "Cerrar"), run: shell.closeModal }
        if (code === 66)
            return {
                title: t("The password is not right", "La contraseña no es correcta"),
                text: t(quoted(network.name) + " did not accept it.", quoted(network.name) + " no la ha aceptado."),
                actions: [{ label: t("Type it again", "Escribirla otra vez"), run: () => shell.askPassphrase(network) }, close]
            }
        if (code === 67)
            return {
                title: t("The network did not answer", "La red no ha respondido"),
                text: t(quoted(network.name) + " was not reached in time: it may be too far away.",
                        "No se ha llegado a " + quoted(network.name) + " a tiempo: puede que esté demasiado lejos."),
                actions: [close]
            }
        if (code === 65)
            return networkUnsupported()
        return {
            title: t("Not connected", "Sin conectar"),
            text: code === 69 ? t("Wi-Fi is off, or the console has no Wi-Fi adapter.", "El Wi-Fi está desactivado o la consola no tiene adaptador Wi-Fi.")
                              : t("The console could not join " + quoted(network.name) + ".", "La consola no ha podido conectarse a " + quoted(network.name) + "."),
            actions: [close]
        }
    }
    function networkUnsupported() {
        return {
            title: t("Network not supported", "Red no compatible"),
            text: t("The console cannot join company networks (802.1X) or WEP networks.",
                    "La consola no puede conectarse a redes de empresa (802.1X) ni a redes WEP."),
            actions: [{ label: t("Close", "Cerrar"), run: shell.closeModal }]
        }
    }
    function forgetNetwork(network) {
        return {
            title: t("Forget " + quoted(network.name) + "?", "¿Olvidar " + quoted(network.name) + "?"),
            text: t("The console stops joining it and forgets its password.",
                    "La consola deja de conectarse a ella y olvida su contraseña."),
            actions: [{ label: t("Forget", "Olvidar"), run: () => NetworkControl.forget(network.ssid) },
                      { label: t("Cancel", "Cancelar"), run: shell.closeModal }]
        }
    }

    function system() {
        const hours = [0, 1, 2, 3, 6]
        return {
            kicker: t("SYSTEM", "SISTEMA"),
            title: t("System", "Sistema"),
            text: t("Power and the console's software.", "Energía y software de la consola."),
            options: [
                head(t("POWER", "ENERGÍA")),
                choice(t("Auto power off", "Apagado automático"),
                       [t("Never", "Nunca"), t("After 1 hour", "Tras 1 hora"), t("After 2 hours", "Tras 2 horas"), t("After 3 hours", "Tras 3 horas"),
                        t("After 6 hours", "Tras 6 horas")],
                       hours.indexOf(ShellSettings.autoPowerOffHours), i => ShellSettings.autoPowerOffHours = hours[i]),
                action(t("Turn off console", "Apagar consola"), "", shell.askPowerOff),
                head("SOFTWARE"),
                unavailable(t("Updates", "Actualizaciones")),
                // Set by the image: on for a development build.
                info(t("Developer mode", "Modo desarrollador"), SystemInfo.release ? t("Off", "Desactivado") : t("On", "Activado")),
                action(t("About", "Información"), "", shell.showAbout),
                action(t("Reset settings", "Restablecer ajustes"), "", shell.askReset),
                action(t("Reset console", "Restablecer la consola"), "", shell.askResetConsole)
            ]
        }
    }

    // ---------------------------------------------------------------- dialogs

    function about() {
        SystemInfo.refresh()
        const stage = !SystemInfo.fromImage ? t("lab installation", "instalación de laboratorio")
                    : (SystemInfo.release ? t("release", "versión publicada") : t("development", "desarrollo"))
                      + (SystemInfo.environment ? " · " + SystemInfo.environment : "")
        const facts = [
            t("Machine: ", "Máquina: ") + (SystemInfo.machine || "—"),
            t("Processor: ", "Procesador: ") + SystemInfo.cpuCores + t(" cores · ", " núcleos · ") + SystemInfo.cpuName,
            t("Memory: ", "Memoria: ") + I18n.bytes(SystemInfo.memoryAvailable) + t(" free of ", " libres de ") + I18n.bytes(SystemInfo.memoryTotal),
            t("System storage: ", "Almacenamiento del sistema: ") + I18n.bytes(SystemInfo.storageFree) + t(" free of ", " libres de ") + I18n.bytes(SystemInfo.storageTotal),
            t("Display: ", "Pantalla: ") + SystemInfo.displayWidth + " × " + SystemInfo.displayHeight + " · " + SystemInfo.displayPath,
            t("Network: ", "Red: ") + (SystemInfo.addresses.length > 0 ? SystemInfo.addresses.join(" · ") : t("offline", "sin conexión")),
            t("Kernel: ", "Núcleo: ") + SystemInfo.kernel,
            t("Build: ", "Compilación: ") + SystemInfo.buildId + " · MUN Shell " + SystemInfo.shellVersion
        ]
        return {
            title: t("About this console", "Información del sistema"),
            text: SystemInfo.osTitle + " · " + stage + ".",
            facts: facts,
            actions: [{ label: t("Close", "Cerrar"), run: shell.closeModal }]
        }
    }

    // A game of the library whose file is no longer the edition chosen.
    function editionChanged() {
        const error = CardClient.error
        const now = (error.title || "") + (error.version ? " " + error.version : "")
        return {
            title: t("This game has changed", "Este juego ha cambiado"),
            text: t("The file is not the game you chose any more: it is now " + now + ". Nothing was opened. "
                    + "Its saves are kept apart: the saves of the game you had are not touched.",
                    "El archivo ya no es el juego que elegiste: ahora es " + now + ". No se ha abierto nada. "
                    + "Sus partidas se guardan aparte: las del juego que tenías no se tocan."),
            actions: [{ label: t("Open it as it is now", "Abrirlo como es ahora"), run: shell.openChangedGame },
                      { label: t("Back to games", "Volver a los juegos"), run: shell.declineChangedGame }],
            dismiss: shell.declineChangedGame,
            initial: 1
        }
    }
    function powerOff() {
        return {
            // The stage draws a question with an icon as a moment of its own
            // (StageDialog); the previous designs show it as any dialog.
            icon: "nav-power",
            title: t("Turn the console off?", "¿Apagar la consola?"),
            actions: [{ label: t("Power off", "Apagar"), run: shell.powerOff, sound: "" }, { label: t("Cancel", "Cancelar"), run: shell.closeModal }]
        }
    }
    // Beside Power off on the arc, and one press away from it: the question
    // starts on Cancel, so that a press too many restarts nothing.
    function restart() {
        return {
            icon: "restart",
            title: t("Restart the console?", "¿Reiniciar la consola?"),
            actions: [{ label: t("Restart", "Reiniciar"), run: shell.restart, sound: "" }, { label: t("Cancel", "Cancelar"), run: shell.closeModal }],
            initial: 1
        }
    }
    function restartFailed(detail) {
        return {
            title: t("The console could not restart", "La consola no pudo reiniciarse"),
            text: t("Nothing has changed. Try again in a moment.", "No ha cambiado nada. Vuelve a intentarlo en un momento."),
            facts: detail ? [detail] : [],
            actions: [{ label: t("Close", "Cerrar"), run: shell.closeModal }]
        }
    }

    function powerOffFailed(detail) {
        return {
            title: t("The console could not turn off", "La consola no pudo apagarse"),
            text: t("It is still on. Try again in a moment.", "Sigue encendida. Vuelve a intentarlo en un momento."),
            facts: detail ? [detail] : [],
            actions: [{ label: t("Close", "Cerrar"), run: shell.closeModal }]
        }
    }

    // The display's own mode first, then each mode it offers; the focus
    // starts on the one in use.
    function resolution() {
        const active = ShellSettings.activeResolution
        const own = ShellSettings.nativeResolution
        const inUse = t("In use", "En uso")
        const actions = [{ label: t("Automatic", "Automática"), value: active === "auto" ? inUse : own ? resolutionName(own) : "",
                           run: () => shell.changeResolution("auto") }]
        const modes = ShellSettings.resolutions
        for (let i = 0; i < modes.length; ++i) {
            const mode = modes[i]
            actions.push({ label: resolutionName(mode), value: mode === active ? inUse : resolutionSize(mode), run: () => shell.changeResolution(mode) })
        }
        actions.push({ label: t("Cancel", "Cancelar"), run: shell.closeModal })
        return {
            title: t("Resolution", "Resolución"),
            text: t("The screen goes dark for a moment. If the picture does not come back, the console returns to the previous resolution after "
                    + shell.trialLength + " seconds.",
                    "La pantalla se apaga un momento. Si la imagen no vuelve, la consola recupera la resolución anterior a los "
                    + shell.trialLength + " segundos."),
            actions: actions,
            initial: Math.max(0, active === "auto" ? 0 : modes.indexOf(active) + 1)
        }
    }

    // The colour range, chosen in a dialog; the shell restarts with it.
    function colourRange() {
        const active = ShellSettings.colourRange
        const ranges = ["auto", "full", "limited"]
        const actions = ranges.map(range => ({ label: rangeName(range), value: range === active ? t("In use", "En uso") : "",
                                               run: () => shell.changeColourRange(range) }))
        actions.push({ label: t("Cancel", "Cancelar"), run: shell.closeModal })
        return {
            title: t("Color range", "Rango de color"),
            text: t("Automatic suits most TVs. The screen goes dark for a moment while the console changes it.",
                    "Automático sirve en la mayoría de televisores. La pantalla se apaga un momento mientras la consola lo cambia."),
            actions: actions,
            initial: Math.max(0, ranges.indexOf(active))
        }
    }

    // The rates the display takes at the size in use, highest first; the
    // focus starts on the one in use.
    function refreshRate() {
        const active = ShellSettings.activeRate
        const rates = ShellSettings.refreshRates
        const actions = rates.map(rate => ({ label: rateName(rate), value: rate === active ? t("In use", "En uso") : "",
                                             run: () => shell.changeRate(rate) }))
        actions.push({ label: t("Cancel", "Cancelar"), run: shell.closeModal })
        return {
            title: t("Refresh rate", "Frecuencia"),
            text: t("At " + resolutionName(ShellSettings.currentResolution) + ". The screen goes dark for a moment. If the picture does not come back, the console returns to the previous rate after "
                    + shell.trialLength + " seconds.",
                    "En " + resolutionName(ShellSettings.currentResolution) + ". La pantalla se apaga un momento. Si la imagen no vuelve, la consola recupera la frecuencia anterior a los "
                    + shell.trialLength + " segundos."),
            actions: actions,
            initial: Math.max(0, rates.indexOf(active))
        }
    }

    // After a change of resolution or rate: kept only if the player says so.
    function resolutionTrial() {
        const mode = ShellSettings.currentResolution !== ""
            ? resolutionName(ShellSettings.currentResolution) + (ShellSettings.activeRate !== "" ? " · " + rateName(ShellSettings.activeRate) : "")
            : ""
        return {
            title: mode !== "" ? t("Keep " + mode + "?", "¿Mantener " + mode + "?") : t("Keep this resolution?", "¿Mantener esta resolución?"),
            text: () => t("Without an answer the console returns to the previous one in " + shell.trialSeconds + " s.",
                          "Sin respuesta, la consola vuelve a la anterior en " + shell.trialSeconds + " s."),
            actions: [{ label: t("Keep", "Mantener"), run: shell.keepResolution },
                      { label: t("Go back", "Volver a la anterior"), run: shell.revertResolution }],
            dismiss: shell.revertResolution,
            trial: true
        }
    }

    // Back from Language and time with a time changed and not set. Back in
    // the dialog stays in the section, the change kept.
    function unsavedTime() {
        const d = shell.timeDraft
        const shown = two(Math.min(d.day, new Date(d.year, d.month, 0).getDate())) + "/" + two(d.month) + "/" + d.year
                      + " " + two(d.hour) + ":" + two(d.minute)
        return {
            title: t("Set the time?", "¿Poner la hora?"),
            text: t("You changed the time to " + shown + " and did not set it.",
                    "Cambiaste la hora a " + shown + " y no la pusiste."),
            actions: [
                { label: t("Set it", "Ponerla"), run: () => shell.leaveTime(true), sound: "success" },
                { label: t("Leave it", "Descartar"), run: () => shell.leaveTime(false) }
            ]
        }
    }

    function reset() {
        return {
            title: t("Reset settings?", "¿Restablecer los ajustes?"),
            text: t("Every setting returns to its default, except the language. Your games and saves are untouched.",
                    "Todos los ajustes vuelven a su valor inicial, salvo el idioma. Tus juegos y partidas no se tocan.")
                  + (ShellSettings.activeResolution !== "auto"
                     ? t(" The screen goes dark for a moment while the resolution returns to automatic.",
                         " La pantalla se apaga un momento mientras la resolución vuelve a automática.") : ""),
            actions: [
                { label: t("Reset", "Restablecer"), run: () => { ShellSettings.resetKeepingLanguage(); shell.closeModal() }, sound: "success" },
                { label: t("Cancel", "Cancelar"), run: shell.closeModal }
            ],
            initial: 1
        }
    }

    // Reset console (services/mun-reset): two confirmations, then the
    // console restarts and resets as it boots.
    function resetConsole() {
        return {
            title: t("Reset the console?", "¿Restablecer la consola?"),
            text: t("It returns to how it was the first time it started: the settings, the language included, and the system's history go. Your games and saves are not touched.",
                    "Vuelve a como estaba la primera vez que arrancó: se borran los ajustes, también el idioma, y el historial del sistema. Tus juegos y partidas no se tocan."),
            actions: [{ label: t("Continue", "Continuar"), run: shell.confirmResetConsole },
                      { label: t("Cancel", "Cancelar"), run: shell.closeModal }],
            initial: 1
        }
    }

    function resetConsoleConfirm() {
        return {
            title: t("This cannot be undone", "No se puede deshacer"),
            text: t("The console restarts now and starts as on its first day: it asks for your language again.",
                    "La consola se reinicia ahora y arranca como el primer día: vuelve a preguntarte el idioma."),
            actions: [{ label: t("Reset the console", "Restablecer la consola"), run: shell.resetConsole },
                      { label: t("Cancel", "Cancelar"), run: shell.closeModal }],
            initial: 1
        }
    }

    // Why the console cannot reset now: what the shell sees itself
    // ("card", "reader", "busy", "unavailable"), or mun-reset's refusal
    // (its exit status).
    function resetConsoleRefused(reason, detail) {
        const card = reason === "card" || reason === 65
        const busy = reason === "busy" || reason === 66
        return {
            title: card ? t("Remove the card first", "Retira primero la tarjeta")
                   : busy ? t("A game is in progress", "Hay un juego en marcha")
                   : t("The console cannot reset now", "La consola no puede restablecerse ahora"),
            text: card ? t("The console resets only with the slot empty, so nothing on a card is ever touched. Eject it safely, take it out and try again.",
                           "La consola solo se restablece con la ranura vacía, para no tocar nunca nada de una tarjeta. Retírala con seguridad, sácala y vuelve a intentarlo.")
                  : busy ? t("Try again once it has ended.", "Vuelve a intentarlo cuando termine.")
                  : t("It is still on and nothing was deleted. Try again in a moment.",
                      "Sigue encendida y no se ha borrado nada. Vuelve a intentarlo en un momento."),
            facts: detail ? [detail] : [],
            actions: [{ label: t("Close", "Cerrar"), run: shell.closeModal }]
        }
    }

    function cardError() {
        const error = CardClient.error
        // The code, for whoever made the card; the service's detail is in
        // its journal.
        const facts = [t("Code: ", "Código: ") + (error.code || "—")]
        facts.push(t("The card was not opened and will not be used. Remove it and check it with mun-card inspect.",
                     "La tarjeta no se ha abierto ni se usará. Retírala y compruébala con mun-card inspect."))
        return {
            title: t("Card not valid", "Tarjeta no válida"),
            text: I18n.cardError(error),
            facts: facts,
            actions: [{ label: t("Close", "Cerrar"), run: shell.closeModal }]
        }
    }

    function sessionResult(result, key) {
        // The launcher's `detail` is for its journal, which has it.
        const facts = [I18n.savesText(result.saves), I18n.platformText(result.platform)]
        return {
            title: I18n.sessionTitle(result.reason, result.where === "console"),
            text: I18n.sessionText(result),
            facts: facts.filter(f => f !== ""),
            actions: [{ label: t("OK", "Aceptar"), run: shell.dismissResult }],
            dismiss: shell.dismissResult,
            resultKey: key
        }
    }
}

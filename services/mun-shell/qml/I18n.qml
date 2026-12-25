pragma Singleton
import QtQuick
import MUN.Shell

// The interface's two languages: English, the default, and Spanish, chosen
// in Settings and kept by ShellSettings. Every string is written in both at
// the place it is used, t("English", "Español"), so neither can be missing;
// bindings that call t() follow a change of language at once.
//
// The console's services word their messages in Spanish. In English the
// interface says what it knows by the message's code and shows the service's
// own words only when it has nothing better.
QtObject {
    readonly property bool spanish: ShellSettings.language === "es"
    // The languages offered, in this order, each by its own name; the
    // settings file takes no other (src/shellsettings.cpp, kLanguages).
    readonly property var languages: [{ key: "en", name: "English" }, { key: "es", name: "Español" }]
    readonly property int languageIndex: Math.max(0, languages.findIndex(language => language.key === ShellSettings.language))

    function t(en, es) { return spanish ? es : en }

    readonly property var locale: Qt.locale(spanish ? "es_ES" : "en_GB")

    function number(value, decimals) { return Number(value).toLocaleString(locale, "f", decimals) }

    // "7.8 GiB" / "7,8 GiB".
    function bytes(value) {
        const units = ["B", "KiB", "MiB", "GiB", "TiB"]
        let unit = 0
        while (value >= 1024 && unit < units.length - 1) {
            value /= 1024
            ++unit
        }
        return number(value, value < 10 && unit > 0 ? 1 : 0) + " " + units[unit]
    }

    // 24-hour "09:41"; 12-hour "9:41 AM" / "9:41 a. m.".
    function clock(date, format) {
        const h = date.getHours(), m = String(date.getMinutes()).padStart(2, "0")
        if (format !== "12h")
            return String(h).padStart(2, "0") + ":" + m
        return ((h + 11) % 12 + 1) + ":" + m + (h < 12 ? t(" AM", " a. m.") : t(" PM", " p. m."))
    }

    function moonName(phase) {
        const names = spanish
            ? ["Luna nueva", "Luna creciente", "Cuarto creciente", "Gibosa creciente", "Luna llena", "Gibosa menguante", "Cuarto menguante", "Luna menguante"]
            : ["New moon", "Waxing crescent", "First quarter", "Waxing gibbous", "Full moon", "Waning gibbous", "Last quarter", "Waning crescent"]
        return names[Math.floor((phase * 8 + 0.5) % 8)]
    }

    readonly property string notAvailable: t("Not available yet", "No disponible todavía")

    // What the services' error codes mean, one entry a code: [English,
    // Spanish], said of a whole card, and, where a card is named, then
    // [English, Spanish] said of a game package in the library: the card
    // is named only for the medium that is one. The services say a code
    // and, for their journal, a sentence of their own; the interface words
    // the code and never shows that sentence, so a code it does not know
    // reads as the caller's generic line in the player's language.
    // tests/test_error_codes.py holds this table against the codes the
    // services send.
    function errorTexts() {
        const unread = ["The card could not be read.", "La tarjeta no se pudo leer.",
                        "The game package could not be read.", "El paquete del juego no se pudo leer."]
        const unprepared = ["The game could not be prepared.", "No se pudo preparar el juego."]
        const session = ["A game session is using the card.", "Una sesión de juego está usando la tarjeta.",
                         "The game is still in use.", "El juego sigue en uso."]
        const noGame = ["The card has no game this console can run.", "La tarjeta no contiene un juego que esta consola pueda ejecutar.",
                        "The game package has no game this console can run.", "El paquete del juego no contiene un juego que esta consola pueda ejecutar."]
        const noReader = ["The card reader is not available.", "El lector de tarjetas no está disponible.",
                          "The console cannot open games right now.", "La consola no puede abrir juegos ahora mismo."]
        return {
            // The card service, of a card or a package (services/mun-cardd, tools/mun-card).
            "manifest_missing": ["The card has no manifest (mun.toml).", "La tarjeta no tiene manifiesto (mun.toml).",
                                 "The game package has no manifest (mun.toml).", "El paquete del juego no tiene manifiesto (mun.toml)."],
            "manifest_ambiguous": ["The card has both mun.toml and neptune.toml.", "La tarjeta tiene a la vez mun.toml y neptune.toml.",
                                   "The game package has both mun.toml and neptune.toml.", "El paquete del juego tiene a la vez mun.toml y neptune.toml."],
            "manifest_syntax": ["The card's manifest is not valid TOML.", "El manifiesto de la tarjeta no es TOML válido.",
                                "The game package's manifest is not valid TOML.", "El manifiesto del paquete del juego no es TOML válido."],
            "manifest_too_large": ["The card's manifest is larger than allowed.", "El manifiesto de la tarjeta supera el tamaño permitido.",
                                   "The game package's manifest is larger than allowed.", "El manifiesto del paquete del juego supera el tamaño permitido."],
            "manifest_field": ["A field of the card's manifest is missing or not valid.", "Falta un campo del manifiesto de la tarjeta o no es válido.",
                               "A field of the game package's manifest is missing or not valid.", "Falta un campo del manifiesto del paquete del juego o no es válido."],
            "schema_unsupported": ["This console does not know the card's format.", "Esta consola no conoce el formato de la tarjeta.",
                                   "This console does not know the game package's format.", "Esta consola no conoce el formato del paquete del juego."],
            "version_invalid": ["The card's content version is not valid.", "La versión del contenido de la tarjeta no es válida.",
                                "The game's content version is not valid.", "La versión del contenido del juego no es válida."],
            "version_too_long": ["This game's version is longer than this console accepts. It was not opened and its saves were not touched.",
                                 "La versión de este juego es más larga de lo que admite esta consola. No se ha abierto y sus partidas no se han tocado."],
            "id_invalid": ["The card's identifier is not valid.", "El identificador de la tarjeta no es válido.",
                           "The game's identifier is not valid.", "El identificador del juego no es válido."],
            "kind_unsupported": ["This kind of content is not supported.", "Este tipo de contenido no es compatible."],
            "arch_unsupported": ["The card's content is built for another processor.", "El contenido de la tarjeta es para otro procesador.",
                                 "The game is built for another processor.", "El juego es para otro procesador."],
            "profile_unsupported": ["This console does not provide what the game needs to run.", "Esta consola no ofrece lo que el juego necesita para funcionar."],
            "path_unsafe": ["The manifest names a path outside the card's content.", "El manifiesto nombra una ruta fuera del contenido de la tarjeta.",
                            "The manifest names a path outside the game package's content.", "El manifiesto nombra una ruta fuera del contenido del paquete del juego."],
            "path_missing": ["A file the manifest names is not on the card.", "Falta en la tarjeta un archivo que el manifiesto nombra.",
                             "A file the manifest names is not in the game package.", "Falta en el paquete del juego un archivo que el manifiesto nombra."],
            "path_symlink": ["The card uses a symbolic link where none is allowed.", "La tarjeta usa un enlace simbólico donde no se permite.",
                             "The game package uses a symbolic link where none is allowed.", "El paquete del juego usa un enlace simbólico donde no se permite."],
            "path_type": ["A path the manifest names is of the wrong type.", "Una ruta que el manifiesto nombra es de un tipo incorrecto."],
            "cover_invalid": ["The card's cover is not a valid PNG.", "La carátula de la tarjeta no es un PNG válido.",
                              "The game's cover is not a valid PNG.", "La carátula del juego no es un PNG válido."],
            "cover_too_large": ["The card's cover is larger than allowed.", "La carátula de la tarjeta supera el tamaño permitido.",
                                "The game's cover is larger than allowed.", "La carátula del juego supera el tamaño permitido."],
            "edition_too_large": ["The game holds more than this console reads.", "El juego contiene más de lo que esta consola lee."],
            "another_card_active": ["Another game is in use.", "Hay otro juego en uso."],
            "medium_without_games": ["This medium has no MUN folder with games.", "Este medio no tiene una carpeta MUN con juegos."],
            "mount_failed": ["The card could not be opened read-only.", "La tarjeta no se pudo abrir en solo lectura.",
                             "The game package could not be opened read-only.", "El paquete del juego no se pudo abrir en solo lectura."],
            "image_partitioned": ["The card has a partition table, which a game's image never has.", "La tarjeta tiene tabla de particiones, que la imagen de un juego nunca tiene.",
                                  "The game package has a partition table, which a game's image never has.", "El paquete del juego tiene tabla de particiones, que la imagen de un juego nunca tiene."],
            "entry_name": ["The card has entries whose names this console cannot tell apart.", "La tarjeta tiene entradas cuyos nombres esta consola no puede distinguir.",
                           "The game package has entries whose names this console cannot tell apart.", "El paquete del juego tiene entradas cuyos nombres esta consola no puede distinguir."],
            "image_has_errors": ["The card's file system is marked with errors.", "El sistema de archivos de la tarjeta está marcado con errores.",
                                 "The game package's file system is marked with errors.", "El sistema de archivos del paquete del juego está marcado con errores."],
            "image_needs_recovery": ["The card's file system needs recovery.", "El sistema de archivos de la tarjeta necesita recuperación.",
                                     "The game package's file system needs recovery.", "El sistema de archivos del paquete del juego necesita recuperación."],
            "card_unavailable": unread,
            "source_unreadable": unread,
            "internal_error": unread,
            "package_unavailable": ["That game is no longer in the library.", "Ese juego ya no está en la biblioteca."],
            "package_unreadable": ["The game's file could not be read.", "El archivo del juego no se pudo leer."],
            "edition_changed": ["The game changed since it was chosen.", "El juego ha cambiado desde que se eligió."],
            // Said of a medium that can be taken out, and of nothing else.
            "card_busy": ["The card is still in use. Do not remove it.", "La tarjeta sigue en uso. No la retires.",
                          "The storage the game is on is still in use. Do not remove it.",
                          "El almacenamiento donde está el juego sigue en uso. No lo retires."],
            "game_busy": ["The game is still in use.", "El juego sigue en uso."],
            "save_pending": ["The last save is still being written. Try again in a moment.",
                             "La última partida aún se está guardando. Inténtalo de nuevo en un momento."],
            "stage_pending": ["A game is still being prepared. Try again in a moment.",
                              "Aún se está preparando un juego. Inténtalo de nuevo en un momento."],
            "release_pending": ["It is already being ejected.", "Ya se está retirando."],
            "card_removed": ["The card was removed.", "Se retiró la tarjeta.",
                             "The storage the game is on was removed.", "Se retiró el almacenamiento donde está el juego."],
            "unmount_failed": ["The card could not be unmounted safely.", "No se pudo desmontar la tarjeta de forma segura.",
                               "The game package could not be closed safely.", "No se pudo cerrar el paquete del juego de forma segura."],
            "no_space": ["There is not enough space to prepare the game.", "No hay espacio suficiente para preparar el juego."],
            "stage_failed": unprepared,
            "sync_failed": unprepared,
            "bad_destination": unprepared,
            "entry_not_file": unprepared,
            "entry_too_large": unprepared,
            "entry_not_executable": noGame,
            // The launcher (services/mun-launchd), and the shell itself when it loses it.
            "in_use": session,
            "busy": ["A game is already running.", "Ya hay un juego en marcha."],
            "reader_unavailable": noReader,
            "launcher_unavailable": ["The console lost contact with its launcher. Try again in a moment.",
                                     "La consola perdió el contacto con su lanzador. Inténtalo de nuevo en un momento."],
            "launcher_error": ["The launcher could not take the request.", "El lanzador no pudo atender la petición."],
            "card_mismatch": ["The card changed. Try again.", "La tarjeta ha cambiado. Inténtalo de nuevo.",
                              "The game changed. Try again.", "El juego ha cambiado. Inténtalo de nuevo."],
            "entry_unknown": ["The game no longer offers that option. Go back and enter it again.",
                              "El juego ya no ofrece esa opción. Vuelve atrás y entra de nuevo."],
            "not_runnable": noGame,
            "prepare_failed": unprepared,
            "cleanup_pending": ["The console could not clear the last game’s temporary files. Try again.",
                                "La consola no pudo borrar los archivos temporales del último juego. Vuelve a intentarlo."],
            "start_failed": ["The game could not start.", "El juego no pudo arrancar."],
            "no_display": ["No screen is connected. Connect the console to a screen and try again.",
                           "No hay ninguna pantalla conectada. Conecta la consola a una pantalla y vuelve a intentarlo."],
            "too_hot": ["The console is too hot to start a game. Let it cool down and try again.",
                        "La consola está demasiado caliente para arrancar un juego. Déjala enfriar y vuelve a intentarlo."],
            "no_session": ["The session has already ended.", "La sesión ya terminó."],
            "profile_unavailable": ["This console cannot start this game yet.",
                                    "Esta consola todavía no puede arrancar este juego."]
        }
    }

    // `error` is a service's {code, message, detail}; `generic` the
    // [English, Spanish] line for a code this interface does not know;
    // `ofPackage` whether what holds the game is a game package in the
    // library rather than a whole card.
    function errorText(error, generic, ofPackage) {
        const code = error && error.code ? String(error.code) : ""
        const known = errorTexts()
        const text = Object.prototype.hasOwnProperty.call(known, code) ? known[code] : generic
        return text[(ofPackage && text.length === 4 ? 2 : 0) + (spanish ? 1 : 0)]
    }

    // Why the card service refused a whole card.
    function cardError(error) { return errorText(error, ["The card could not be used.", "La tarjeta no se puede usar."]) }

    // Why the card service refused a game package of the library.
    function packageError(error) {
        return errorText(error, ["The game could not be used.", "El juego no se puede usar."], true)
    }

    // Why the launcher refused to start a game or to release what holds it:
    // a game package of the library when `ofPackage`, otherwise a card.
    function launchError(error, ofPackage) {
        return errorText(error, ["The console could not do that.", "La consola no pudo hacerlo."], ofPackage)
    }

    // Why a medium is still in use, by the `cause` the card service sends
    // with `card_busy` when it refuses a safe release
    // (services/mun-cardd/README.md): [English, Spanish] said of a whole
    // card, then of the storage a game package is on, as in errorTexts.
    function busyTexts() {
        return {
            // The console is still reading it; the release goes on and
            // ends by itself, and the card then shows as one to remove.
            "reading": ["The console is still reading the card. Wait for confirmation before removing it.",
                        "La consola sigue leyendo la tarjeta. Espera a que te avise antes de retirarla.",
                        "The console is still reading the storage the game is on. Wait for confirmation before removing it.",
                        "La consola sigue leyendo el almacenamiento donde está el juego. Espera a que te avise antes de retirarlo."],
            // It could not be closed to be let go of: the release was
            // called off and may be asked for again.
            "close_failed": ["The card couldn’t be ejected. Do not remove it. Try again in a moment.",
                             "No se pudo expulsar la tarjeta. No la retires. Vuelve a intentarlo en un momento.",
                             "The storage the game is on couldn’t be ejected. Do not remove it. Try again in a moment.",
                             "No se pudo expulsar el almacenamiento donde está el juego. No lo retires. Vuelve a intentarlo en un momento."]
        }
    }

    // Why the launcher or the card service refused to release what holds
    // the game: `error` is the answer's {code, cause, pending}. A medium
    // still in use is told why by its cause, never by the service's
    // sentence, and that it is still being read only while its release
    // goes on (`pending`): only then does a confirmation follow. Any
    // other refusal, a cause this interface does not know, or none, reads
    // as launchError: a game of the library (`game_busy`) is never told to
    // be taken out, whatever its cause.
    function releaseError(error, ofPackage) {
        const cause = error && error.code === "card_busy" && error.cause ? String(error.cause) : ""
        const known = busyTexts()
        if (Object.prototype.hasOwnProperty.call(known, cause) && (cause !== "reading" || error.pending === true))
            return known[cause][(ofPackage ? 2 : 0) + (spanish ? 1 : 0)]
        return launchError(error, ofPackage)
    }

    // How a game session ended (services/mun-launchd).
    function sessionTitle(reason, ofPackage) {
        switch (reason) {
        case "exited": return t("Session ended", "Sesión terminada")
        case "card_removed": return ofPackage ? t("The game's storage was removed", "Se retiró el almacenamiento del juego")
                                              : t("The card was removed", "Se retiró la tarjeta")
        case "reader_lost": return t("The card reader was lost", "Se perdió el lector de tarjetas")
        case "edition_unverified": return t("The game could not be confirmed", "No se pudo confirmar el juego")
        case "crashed": return t("The game closed unexpectedly", "El juego se cerró de forma inesperada")
        case "failed": return t("The game ended with an error", "El juego terminó con error")
        case "start_failed": return t("The game could not start", "El juego no pudo arrancar")
        case "interrupted": return t("The session was interrupted", "La sesión se interrumpió")
        case "closed_by_player": return t("Game closed", "Juego cerrado")
        case "cancelled": return t("Start canceled", "Arranque cancelado")
        case "no_image": return t("The game showed nothing", "El juego no mostró nada")
        case "display_lost": return t("The game's screen was lost", "Se perdió la pantalla del juego")
        case "gpu_lost": return t("The graphics stopped responding", "Los gráficos dejaron de responder")
        case "entry_not_executable": return t("The game has no valid program", "El juego no contiene un ejecutable válido")
        case "prepare_failed":
        case "entry_not_file":
        case "entry_too_large": return t("The game could not be prepared", "No se pudo preparar el juego")
        // A preparation the card service refused ends the session with the
        // refusal's own code (services/mun-launchd).
        default: return Object.prototype.hasOwnProperty.call(errorTexts(), reason)
                        ? t("The game could not be prepared", "No se pudo preparar el juego")
                        : t("Session finished", "Sesión finalizada")
        }
    }

    // A session that ended as the player meant it to, with nothing to tell
    // of it but the game and its save: it needs no answer.
    function endedWell(result) {
        const saves = result.saves, notes = saves && saves.notes && typeof saves.notes.length === "number" ? saves.notes : []
        for (let n = 0; n < notes.length; ++n)
            if (notes[n].code !== "saved" && notes[n].code !== "no_save_asked")
                return false
        return (result.reason === "closed_by_player" || result.reason === "exited" && !result.code)
            && !!result.title && (!saves || saves.ok === true) && platformText(result.platform) === ""
    }
    // ... and that says of a save that was kept.
    function saveKept(saves) {
        const notes = saves && saves.notes && typeof saves.notes.length === "number" ? saves.notes : []
        for (let n = 0; n < notes.length; ++n)
            if (notes[n].code === "saved")
                return true
        return !!saves && !!saves.synced_at
    }
    // When something was, in seconds since 1970, as said on `now`: "today,
    // 18:40", "yesterday", or the day. "" for a day to come: a console
    // without a battery-backed clock may have had it wrong, or has it now.
    function dayAndTime(seconds, now) {
        const at = new Date(seconds * 1000), midnight = new Date(now.getFullYear(), now.getMonth(), now.getDate())
        if (!(seconds > 0) || at > now)
            return ""
        if (at >= midnight)
            return t("today, ", "hoy a las ") + clock(at, ShellSettings.clockFormat)
        midnight.setDate(midnight.getDate() - 1)
        if (at >= midnight)
            return t("yesterday", "ayer")
        const day = at.toLocaleDateString(locale, t("MMMM d", "d 'de' MMMM"))
        return at.getFullYear() === now.getFullYear() ? day : day + t(", ", " de ") + at.getFullYear()
    }
    // "42 min", "3 h 25 min"; "" under a minute.
    function duration(seconds) {
        const minutes = Math.floor((seconds || 0) / 60), hours = Math.floor(minutes / 60), rest = minutes % 60
        return minutes === 0 ? "" : hours === 0 ? minutes + " min" : hours + " h" + (rest ? " " + rest + " min" : "")
    }

    // What happened, by the launcher's reason; its own sentence stays in
    // the journal.
    function sessionText(result) {
        const title = result.title ? result.title + " · " : ""
        switch (result.reason) {
        case "exited": return title + (result.code ? t("The game ended with code " + result.code + ".", "El juego terminó con código " + result.code + ".")
                                                   : t("The game ended.", "El juego terminó."))
        case "crashed": return title + (result.signal ? t("The game stopped (signal " + result.signal + ").", "El juego se detuvo (señal " + result.signal + ").")
                                                      : t("The game stopped.", "El juego se detuvo."))
        case "failed": return title + t("The game reported an error as it ended.", "El juego comunicó un error al terminar.")
        case "card_removed": return title + (result.where === "console"
                                             ? t("The storage the game is on was removed during the session.",
                                                 "Se retiró durante la sesión el almacenamiento donde está el juego.")
                                             : t("The card left the slot during the session.", "La tarjeta salió de la ranura durante la sesión."))
        case "reader_lost": return title + t("The console lost contact with its card reader.", "La consola perdió el contacto con su lector de tarjetas.")
        case "edition_unverified": return title + (result.where === "console"
                                                   ? t("The console could not confirm that the game is the session's edition, and saved nothing.",
                                                       "La consola no pudo comprobar que el juego fuera la edición de la sesión, y no guardó nada.")
                                                   : t("The console could not confirm that the card in the slot is the session's edition, and saved nothing on it.",
                                                       "La consola no pudo comprobar que la tarjeta de la ranura fuera la edición de la sesión, y no guardó nada en ella."))
        case "interrupted": return title + t("The session was cut short before you left the game.", "La sesión se interrumpió antes de que salieras del juego.")
        case "start_failed": return title + t("The game did not get to start.", "El juego no llegó a arrancar.")
        case "closed_by_player": return title + t("You closed the game with the system button.", "Cerraste el juego con el botón de sistema.")
        case "cancelled": return title + t("You canceled the start with the system button.", "Cancelaste el arranque con el botón de sistema.")
        case "no_image": return title + t("It ran without showing a picture, and the console closed it.", "Estuvo en marcha sin mostrar ninguna imagen, y la consola lo cerró.")
        case "display_lost": return title + t("The console could not keep the game's screen open, and closed the game.", "La consola no pudo mantener abierta la pantalla del juego, y lo cerró.")
        case "gpu_lost": return title + t("The graphics chip failed during the game, and it closed. You can start it again.", "El chip gráfico falló durante el juego, y se cerró. Puedes volver a abrirlo.")
        case "entry_not_executable": return title + t("Its program is not one this console can run.", "Su programa no es uno que esta consola pueda ejecutar.")
        case "prepare_failed":
        case "entry_not_file":
        case "entry_too_large": return title + t("The console could not get the game ready.", "La consola no pudo dejar listo el juego.")
        // The card service's refusal of the preparation, by its code; a
        // reason this interface does not know reads as a plain line.
        default: return title + (Object.prototype.hasOwnProperty.call(errorTexts(), result.reason)
                                 ? errorText({ code: result.reason }, [], result.where === "console")
                                 : t("The session ended.", "La sesión terminó."))
        }
    }

    // What became of the session's saves: the launcher's notes, one stable
    // code each (docs/runtime.md), worded here with the place they are kept
    // (docs/library.md). A note this interface does not know, or a result
    // recorded with no notes, reads as a plain line that claims no more
    // than `ok` says; a result that does not say where names no place.
    function savesText(saves) {
        if (!saves)
            return ""
        const where = saves.where === "console" ? 0 : saves.where === "card" ? 1 : 2
        const on = [t(" on this console", " en la consola"), t(" on the card", " en la tarjeta"), ""][where]
        const reached = [t("reached this console", "llegó a la consola"), t("reached the card", "llegó a la tarjeta"),
                         t("was saved", "se guardó")][where]
        const at = (seconds) => clock(new Date(seconds * 1000), "24h")
        const plain = saves.ok ? (saves.synced_at ? t("Progress saved" + on + ".", "Partida guardada" + on + ".") : "")
                               : t("The latest progress may not have been saved" + on + ".", "Puede que la última partida no se haya guardado" + on + ".")
        // A list as the launcher's client hands it over is not always a
        // JavaScript Array: what is asked of it is a length and its items.
        const count = saves.notes && typeof saves.notes.length === "number" ? saves.notes.length : 0
        if (count === 0)
            return plain
        const lines = []
        for (let n = 0; n < count; ++n) {
            const line = saveNote(saves.notes[n], on, reached, at)
            if (line === "" && saves.notes[n] && saves.notes[n].code === "no_save_asked")
                continue
            if (line === "")
                return plain
            lines.push(line)
        }
        return lines.join("\n")
    }

    function saveNote(note, on, reached, at) {
        switch (note && note.code) {
        case "saved": return t("Progress saved" + on, "Partida guardada" + on) + (note.saved_at ? " (" + at(note.saved_at) + ")." : ".")
        case "lost_after": return t("Progress after " + at(note.held_at) + " was not saved" + on + ".",
                                    "Los cambios posteriores a las " + at(note.held_at) + " no se guardaron" + on + ".")
        case "not_delivered": return t("This session's progress was not saved" + on + ".", "Los cambios de esta sesión no se guardaron" + on + ".")
        case "save_unconfirmed": return t("The console could not confirm the last save" + on + ".",
                                          "No se pudo confirmar el último guardado" + on + ".")
        case "saved_earlier": return t("An earlier save was confirmed at " + at(note.saved_at) + ".",
                                       "Antes se confirmó una partida guardada a las " + at(note.saved_at) + ".")
        case "earlier_unconfirmed": return t("The console could not confirm an earlier save of this session.",
                                             "No se pudo confirmar un guardado anterior de esta sesión.")
        // The game asked for no save: there is nothing to say of one.
        case "no_save_asked": return ""
        case "not_saved":
            // The one reason the player can do something about.
            return note.error === "no_space"
                 ? t("The latest progress was not saved: there is no space left" + on + ".",
                     "La última partida no se guardó: no queda espacio" + on + ".")
                 : t("The latest progress was not saved" + on + ".", "La última partida no se guardó" + on + ".")
        case "unchecked": return t("The console could not check whether the latest progress " + reached + ".",
                                   "No se pudo comprobar si la última partida " + reached + ".")
        case "save_unverified": return t("The console could not check whether the game was writing its saves, and did not copy them during play.",
                                         "No se pudo comprobar si el juego estaba escribiendo sus partidas, y no se copiaron mientras se jugaba.")
        case "not_watched": return t("This session's progress could not be saved: the console could no longer follow the game.",
                                     "La partida de esta sesión no se pudo guardar: la consola ya no podía seguir el juego.")
        case "save_other_generation": return t("The save on the card was not used: it does not belong to this game. It is kept on it.",
                                               "La partida de la tarjeta no se usó: no corresponde a este juego. Se conserva en ella.")
        case "restored_previous": return t("The save was recovered from its previous copy.", "Partida recuperada de la copia anterior.")
        case "restore_damaged": return t("The save could not be loaded.", "La partida no se pudo cargar.")
        case "slot_kept_previous": return t("A save slot was not complete; its previous version was kept.",
                                            "Una ranura no estaba completa; se conservó su versión anterior.")
        case "slot_left_out": return t("A new save slot was incomplete and was not saved.", "Una ranura nueva estaba incompleta y no se guardó.")
        default: return ""
        }
    }

    function platformText(platform) {
        if (!platform || !platform.message)
            return ""
        if (platform.code === "cleanup_pending")
            return launchError(platform)
        return t("The console did not close the session normally.", "La consola no cerró la sesión con normalidad.")
    }
}

import QtQuick
import MUN.Shell

// Home on the stage: the last game that got to start, and one thing to do
// about it. With that game at hand, Play starts it again; with the card it
// was played from out, Home asks for that card and offers Games; with the
// removable storage it was played from out, for that storage; any other
// game not at hand (one the console itself held, or whose edition or place
// is not known) is said to be unavailable, with Games offered; with no game
// played yet it offers Games, and with none on the console at all,
// Universe. It says Play, not Continue: starting the game again is all it
// does.
//
// Home never holds the controller: A on the arc, with Home chosen, is its
// one action. `library` is the Games screen, which knows the games at hand
// and starts one; `host` the stage (openGames(), openUniverse()).
Item {
    id: root
    required property var host
    required property var library
    property bool chosen: false

    readonly property var last: ShellSettings.lastGame
    readonly property bool remembered: !!last.title
    // The game remembered, among those at hand: the same edition, and
    // nothing less, where it saves (`where`, as the launcher said of its
    // session). A game of the library saves on the console, from whichever
    // place its file is in and under whichever name; a whole card saves on
    // itself. The same edition the other way is another save, chosen in
    // Games and never by Home. A game of the same title is another game; a
    // game remembered without its edition or its place is asked for, never
    // guessed.
    readonly property var game: {
        if (!remembered || !last.edition || (last.where !== "console" && last.where !== "card"))
            return null
        const fromLibrary = last.where === "console"
        const all = library.all
        for (let i = 0; i < all.length; ++i) {
            const g = all[i]
            if (g.edition === last.edition && !g.card === fromLibrary)
                return g
        }
        return null
    }
    // What the player has to put in, when that is certain: its card for a
    // whole card; the storage it was opened from for a game of the library,
    // with no such storage in the reader. With one in, it may be the one
    // the game was on, and the game no longer there.
    readonly property string missing: game || !remembered || !last.edition ? ""
        : last.where === "card" ? "card"
        : last.where === "console" && last.storage === "removable" && CardClient.libraryAvailable
          && !CardClient.libraryMedium ? "storage" : ""
    readonly property string mode: game ? "play"
        : remembered ? (missing !== "" ? "insert" : "unavailable")
        : library.all.length === 0 ? "discover" : "open"
    readonly property string note: mode === "play" ? ""
        : missing === "storage" ? I18n.t("Insert the storage this game is on to play it.",
                                         "Inserta el almacenamiento donde está este juego para jugarlo.")
        : mode === "insert" ? I18n.t("Insert the card this game is on to play it.", "Inserta la tarjeta de este juego para jugarlo.")
        : mode === "unavailable" ? I18n.t("This game is not available.", "Este juego no está disponible.")
        : mode === "discover" ? I18n.t("Discover what is coming to MUN.", "Descubre lo que llega a MUN.")
        : I18n.t("Choose a game to play.", "Elige un juego para jugar.")
    readonly property string action: mode === "play" ? I18n.t("Play", "Jugar")
        : mode === "discover" ? I18n.t("Discover games", "Descubrir juegos") : I18n.t("Open Games", "Abrir Juegos")

    function enter() {
        if (mode === "play")
            library.playFromHome(game)
        else if (mode === "discover")
            host.openUniverse()
        else
            host.openGames()
    }

    WorldPanel {
        objectName: "stageHomePanel"
        anchors.fill: parent
        title: root.remembered ? root.last.title : ""
        origin: root.game ? root.game.places.map(p => root.library.placeLabel(p)).join(" · ") : ""
        note: root.note
        cover: root.game ? root.game.cover : ""
        actions: [{ key: "home", label: root.action, value: "" }]
        index: root.chosen ? 0 : -1
    }
}

import QtQml
import MUN.Shell

// Which game Home stands on (HomeScreen draws it), in one of five ways
// (`mode`):
//
// - "resume": a game played before is at hand. The last one that got to
//   start or, when it is not here, the one played last among those that are.
// - "new": there are games and none has been played: one of them.
// - "choose": every game at hand is here more than once, and none of them is
//   the last one: which copy is played is chosen in Games.
// - "empty": there is no game.
// - "wait": the console has not said yet what it has.
//
// A save belongs to an edition of a game and to where that copy saves
// (docs/library.md): the console for any game of the library, whichever place
// its file is in and under whichever name; for a whole card, that card. Copies
// that differ in either are different saves, so Home never chooses between
// them, and says that one goes on (`saved`) only of the very save the launcher
// was told was kept. The time played is the game's, whichever its copy.
QtObject {
    id: root
    required property var games      // the games at hand (GamesScreen.all)
    property bool known: false       // the console has said what it has
    property bool reading: false     // a medium is still being read
    readonly property var last: ShellSettings.lastGame
    readonly property var played: LaunchClient.played

    // The copies at hand of each game, by its `id`, in the order of `games`;
    // one without an `id` is a game of its own, under its key. What follows
    // reads this and not `games` beside it: of two values that change
    // together, one may still be the earlier when the other is read.
    readonly property var copies: {
        const found = new Map()
        for (const g of games) {
            const name = g.id !== "" ? g.id : "key:" + g.key
            if (found.has(name))
                found.get(name).push(g)
            else
                found.set(name, [g])
        }
        return found
    }
    // Whether `copy`, a game at hand, is the one that `said` names, the last
    // game or a save: the same edition where it saves, which for a whole card
    // is that card. What does not say them all names no copy.
    function isCopy(copy, said) {
        return !!said.edition && copy.edition === said.edition
            && (copy.card ? said.where === "card" && !!said.serial && copy.key === "card:" + said.serial
                          : said.where === "console")
    }
    // The game remembered, as the launcher said of its session.
    readonly property var lastHere: last.title ? games.find(g => isCopy(g, last)) || null : null
    // The one played last, by the launcher's count, of which one copy is here.
    readonly property var recent: {
        for (const past of played) {
            const here = copies.get(past.id) || []
            if (here.length === 1)
                return here[0]
        }
        return null
    }
    // Put in by the player before the console's own.
    readonly property var unplayed: {
        const single = Array.from(copies.values()).filter(here => here.length === 1).map(here => here[0])
        return single.find(g => g.places.indexOf("console") < 0) || single[0] || null
    }
    // The copies of the one to choose from, the one played last if any was.
    readonly property var several: {
        for (const past of played) {
            if (copies.has(past.id))
                return copies.get(past.id)
        }
        return copies.size > 0 ? copies.values().next().value : []
    }

    readonly property string mode: lastHere ? "resume" : !known || (games.length === 0 && reading) ? "wait"
                                 : recent ? "resume" : unplayed ? "new" : several.length > 0 ? "choose" : "empty"
    readonly property var game: lastHere || recent || unplayed || several[0] || null
    // Where it is, or its copies are.
    readonly property var places: mode !== "choose" ? (game ? game.places : [])
        : several.reduce((all, g) => all.concat(g.places), []).filter((place, i, all) => all.indexOf(place) === i)
    readonly property var record: game ? played.find(past => past.id === game.id) || null : null
    readonly property bool saved: mode === "resume" && !!record && (record.saves || []).some(save => isCopy(game, save))

    // What became of the last game when it is not here, as far as it is
    // certain: "microsd", on the one it was played from, with none in; or
    // "unknown". Nothing of one whose edition was not kept while a game of its
    // title is shown, or whose card may be the one in: it may be the same.
    readonly property string missing: {
        if (!last.title || lastHere || mode === "wait")
            return ""
        if (!last.edition)
            return namesake ? "" : "unknown"
        if (last.where === "card") {
            // The card in the reader, unless its serial says it is another.
            // Its edition is told after it is in the reader.
            const card = games.find(g => g.card && (!last.serial || g.key === "card:" + last.serial))
            return !card ? "microsd" : card.edition === "" || card.edition === last.edition ? "" : "unknown"
        }
        return last.where === "console" && last.storage === "removable"
            && CardClient.libraryAvailable && !CardClient.libraryMedium ? "microsd" : "unknown"
    }
    // The game shown is another copy of the last one.
    readonly property bool namesake: !!game && game.title === last.title
}

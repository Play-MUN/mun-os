import QtQuick
import MUN.Shell

// The glass that words over a game's world stand on: the world's plate
// colour with a faint edge. Its opacity is the design's, or more where the
// game's own colours need it for their text to hold over any world
// (Shape.wordsOpacity), so that nothing is measured while the world moves.
// It lies behind `around`, a sibling, and reaches `across` and `along`
// design units past it.
Rectangle {
    id: root
    property Item around
    property real across: 0
    property real along: 0

    x: Math.round(around.x - Tokens.px(across))
    y: Math.round(around.y - Tokens.px(along))
    width: Math.round(around.width + 2 * Tokens.px(across))
    height: Math.round(around.height + 2 * Tokens.px(along))
    visible: around.visible && around.width > 0
    radius: Math.min(height / 2, Tokens.px(38))
    color: Qt.rgba(Shape.plate.r, Shape.plate.g, Shape.plate.b, Math.max(0.74, Shape.wordsOpacity))
    border.width: Math.max(1, Tokens.px(1))
    border.color: Qt.rgba(1, 1, 1, 0.16)
}

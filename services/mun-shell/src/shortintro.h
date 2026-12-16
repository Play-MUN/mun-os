// ShortIntroPicture is MUN's start-up picture (qml/BootLayer.qml, through
// ShortIntro): the short intro, 5 s over its sound. Out of black, the pieces
// of a broken display, straight-edged slivers made of square dots, turn
// about the middle on a flattened ring, the nearer the faster, each turning
// over on its own axis (edge-on, it dims). From 0.6 s they are drawn in, the
// near ones first, and their dots leave them for their places in the MUN
// mark, laid on the display's 256 x 64 lattice. From 2.15 to 2.75 s the dots
// become the drawn mark, which holds to the end. A glow, the picture blurred
// at a quarter of its size, lies over it all, screen-blended at one half.
//
// The picture is a function of t, seconds of the sound: paint(t) gives the
// same frame for the same t, drawn at the screen's size (the design's
// 1920 x 1080 scaled with the screen's height, centred). It paints on the
// CPU so that it draws wherever the shell does (the software renderer of a
// virtual console as the board's GPU); from kSettled on, every frame is the
// same. The pieces, rings, timing and colours are the intro's design; this
// is its definition in code.
//
// Not covered by the Apache License: see NAME-AND-LOGO.txt.
#pragma once

#include <QImage>
#include <QPointF>
#include <QRect>
#include <QSize>

#include <cstdint>
#include <vector>

class ShortIntroPicture
{
public:
    // The sound's length, and when the picture stops changing.
    static constexpr double kEnd = 5.0;
    static constexpr double kSettled = 2.75;
    // Its frames a second. The design was made, and its reference plays, at
    // 30; a frame is a function of t, so at 60 the same motion is shown in
    // twice the steps.
    static constexpr int kFrameRate = 60;

    explicit ShortIntroPicture(QSize size);

    QSize size() const { return m_size; }
    // The frame at t into `out`, which is made Format_RGB32 at size() if it
    // is not already.
    void paint(double t, QImage &out) const;

    int pieceCount() const { return int(m_pieces.size()); }
    int dotCount() const { return int(m_dots.size()); }
    int cellCount() const { return m_cells; }

private:
    struct Dot {
        double dx, dy, ph;   // its place in its piece, in the design's pixels; when it leaves
        double tx, ty;       // its place in the mark, in the design's pixels
    };
    struct Piece {
        double R, a0, w, pull, ph, v, spin, flip, axis, p1, go;
        int first = 0, count = 0;   // its dots in m_dots
    };

    QPointF ring(const Piece &piece, double t) const;
    void build();
    QImage drawMark() const;
    void stamp(double x, double y, double half) const;
    void glowOver(QRgb *pixels, int stride) const;

    QSize m_size;
    double m_scale = 1, m_left = 0;   // the design's 1920 x 1080 on the screen
    std::vector<Piece> m_pieces;
    std::vector<Dot> m_dots;
    int m_cells = 0;
    QImage m_mark;   // the drawn mark at the screen's size, premultiplied

    // Scratch kept between frames (paint() is const: a frame is a function of t).
    mutable std::vector<float> m_through;     // light let through by the dots' levels so far, per pixel
    mutable std::vector<std::uint16_t> m_cover; // one level's coverage, per pixel, in 256ths, summed
    mutable std::vector<int> m_touched;        // the pixels a level covers, each as row << 16 | column
    mutable std::vector<float> m_small, m_blur; // the glow, a quarter of the screen, RGB
    mutable std::vector<int> m_lit;            // the pixels the dots light this frame, as m_touched
    std::vector<int> m_smallU, m_smallV;       // the glow's cell under each of the screen's columns, rows
    mutable std::vector<float> m_across;       // per screen column, the share of the right one of the two glow columns it lies between
    mutable std::vector<int> m_spans;          // the first screen column whose left glow column is each glow column, then the width
    QRect m_markBox;                           // where the drawn mark has anything
};

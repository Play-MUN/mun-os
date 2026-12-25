// The stage's pictures, made once and handed to Qt Quick as plain images, so
// that both renderers (a graphics API and the software one) draw them alike
// and nothing is composed again while the picture does not change.
//
//   image://stage/backdrop/<rrggbb>     the sky, the horizon's glow in that
//                                       colour (redder and darker around
//                                       it), the far and the near ground,
//                                       as one opaque picture of the size
//                                       asked for (sourceSize)
//   image://stage/ground/<rrggbb>       the same glow and grounds without
//                                       the sky, for over a game's world:
//                                       clear above, darkening into the
//                                       night towards the horizon
//   image://stage/icon/<name>/<rrggbb>  one icon of the atlas in that colour
//   image://stage/moon/<0..1000>        the moon at that phase (0 new, 500
//                                       full), in thousandths
//   image://stage/cover/file/<path>     a game's cover from a file the card
//                                       service exported (percent-encoded),
//                                       filling the size asked for, its
//                                       corners rounded
//   image://stage/cover/card/<tag>      the same from the cover of the medium
//                                       in the reader (setCardCover); the tag
//                                       only tells one medium's from the next
//   image://stage/room/<rrggbb>/<cover/...>
//                                       the whole screen for a game without
//                                       a world of its own: its cover, dim
//                                       and far out of focus, behind the
//                                       grounds and the glow of that colour,
//                                       darker where the words are; opaque
//   image://stage/universe/<name>/<r>   one of Universe's pictures (images/
//                                       stage/universe), square, its corners
//                                       rounded to r pixels
//   image://stage/scene/<name>          the same picture, large, as it opens
//                                       at the right of Universe: its edges
//                                       fading into the sky
//   image://stage/tint/<rrggbb>/<x>     that colour's light over the stage,
//                                       centred x thousandths across it
//   image://stage/shadow/<blur>/<r>     the shadow of a box with its corners
//                                       rounded to r pixels, as soft as a
//                                       Gaussian of blur pixels; three times
//                                       blur around the box is its own
//
// Threads: Qt Quick may call requestImage() from its image-loading thread
// (asynchronous images). The atlas and its index are read in the
// constructor and never changed; the reader's cover, set from the
// interface's thread, is behind a mutex.
//
// A cover is untrusted: a picture larger than kCoverMaxSide a side, or one
// that does not decode, gives a null image.
// An unknown id gives a null image: Qt Quick reports it and draws nothing.
#pragma once

#include <QHash>
#include <QImage>
#include <QByteArray>
#include <QColor>
#include <QList>
#include <QMutex>
#include <QQuickImageProvider>
#include <QRect>

#include <vector>

class StageImages : public QQuickImageProvider {
public:
    StageImages();
    QImage requestImage(const QString &id, QSize *size, const QSize &requestedSize) override;

    // The encoded picture (PNG) of the medium in the reader; empty: none.
    void setCardCover(const QByteArray &encoded);
    static constexpr int kCoverMaxSide = 1024;

    // `coverage` is 8 bits a pixel (grey or alpha); the result is
    // premultiplied ARGB of that colour.
    static QImage tinted(const QImage &coverage, QRgb colour);
    // The light the horizon's glow adds at each strength (0..255, the
    // glow picture's alpha), premultiplied, for a glow of that colour.
    static QList<QRgb> glowRamp(QRgb glow);
    // Whether the point (x, y) of a disc of radius 1 centred on the origin
    // (y down) is lit at `phase` (0 new, 0.5 full): waxing, the right side.
    static bool moonLit(double x, double y, double phase);

private:
    QImage backdrop(QRgb glow, const QSize &requestedSize, bool overWorld) const;
    // An 8-bit alpha picture smoothed by a Gaussian of `sigma` pixels, as
    // floats (0..255), row by row.
    static std::vector<float> smoothed(const QImage &alpha, double sigma);
    // The horizon's glow of `colour` (HSV) added to `out` over `where`, from
    // its smoothed alpha (smoothed(), `maskSize` pixels), stretched to fill
    // it, then pressed at each column x towards y = anchor[x] (one value per
    // column of `out`) to `press` (0..1] of its height; its strength at
    // every pixel scaled by `strength` (0..1).
    static void addGlow(QImage &out, const std::vector<float> &mask, const QSize &maskSize, const QColor &colour,
                        const QRect &where, const std::vector<float> &anchor, double press, double strength);
    QImage icon(const QString &name, QRgb colour, const QSize &requestedSize) const;
    QImage moon(double phase, const QSize &requestedSize) const;
    // The cover that `id` names ("cover/file/..." or "cover/card/..."),
    // decoded to fill `want`, or null (above, "A cover is untrusted");
    // without a size, its own.
    QImage cover(const QString &id, const QSize &want);
    static QImage decoded(class QIODevice *device, const QSize &want);
    // A cover as a tile: cut to the size, with round corners.
    static QImage tile(const QImage &picture, const QSize &requestedSize);
    QImage room(QRgb glow, const QImage &cover, const QSize &requestedSize) const;
    static QImage universe(const QString &name, int radius, const QSize &requestedSize);
    static QImage scene(const QString &name, const QSize &requestedSize);
    static QImage tint(QRgb colour, double at, const QSize &requestedSize);
    static QImage shadow(int blur, int radius, const QSize &requestedSize);

    QImage m_atlas;
    QHash<QString, QRect> m_icons;
    mutable QMutex m_cardCoverLock;
    QByteArray m_cardCover;
};

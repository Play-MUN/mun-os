// ShortIntro shows the start-up's picture (src/shortintro.h) at `t`, seconds
// of the start-up sound, over the whole item: black before 0, the intro from
// 0 to `end`, the settled mark after. Its frames are the picture's, kFrameRate
// a second (the newest drawn at or before t); it paints again only when that
// frame changes, never once the mark has settled, and draws at the item's own
// size in pixels (a new size makes the picture again).
//
// The frames are drawn on two threads of the item's own, taking turns, up to
// kAhead of the one shown, while the render thread puts the one before on
// the screen: on a console's processor a frame takes about as long to draw
// as a frame lasts at 60 a second, and copying it to the screen comes on
// top. They start when the item is first shown, so that the first frames are
// ready when the intro begins. The console starts its services meanwhile, and
// a frame now and then takes several times as long: 58 to 90 ms, one or more
// at each start of a Q6A. What is drawn ahead covers it. Once the mark has settled, or when the item
// goes before, one line in the journal says how many frames were drawn, how
// long the slowest took and how many the screen came to before they were.
//
// Not covered by the Apache License: see NAME-AND-LOGO.txt.
#pragma once

#include "shortintro.h"

#include <QImage>
#include <QQuickPaintedItem>
#include <QtQml/qqmlregistration.h>

#include <algorithm>
#include <array>
#include <atomic>
#include <cmath>
#include <condition_variable>
#include <mutex>
#include <thread>

class ShortIntro : public QQuickPaintedItem
{
    Q_OBJECT
    QML_ELEMENT
    Q_PROPERTY(double t READ t WRITE setT NOTIFY tChanged)
    Q_PROPERTY(double end READ end CONSTANT)

public:
    explicit ShortIntro(QQuickItem *parent = nullptr);
    ~ShortIntro() override;

    double t() const { return m_t; }
    void setT(double t);
    // When the sound ends: the picture is the settled mark from kSettled on.
    double end() const { return ShortIntroPicture::kEnd; }

    void paint(QPainter *painter) override;

signals:
    void tChanged();

protected:
    void geometryChange(const QRectF &newGeometry, const QRectF &oldGeometry) override;

private:
    // The frame t falls in: below 0, none (-1); then the picture's frame at
    // or before t, its time index / kFrameRate; from kSettled on, the last.
    static int frameAt(double t)
    {
        if (t < 0)
            return -1;
        return t >= ShortIntroPicture::kSettled ? kLast : int(std::floor(t * ShortIntroPicture::kFrameRate));
    }
    static double timeOf(int frame) { return std::min(double(frame) / ShortIntroPicture::kFrameRate, ShortIntroPicture::kSettled); }
    // The last frame: the first whose time reaches kSettled (kSettled * kFrameRate, rounded up).
    static constexpr int kLast = int(ShortIntroPicture::kSettled * ShortIntroPicture::kFrameRate + 0.999999);

    // A drawing thread: frames of `size` ahead of the wanted one, in turn
    // with the other, until the last.
    void draw(QSize size);
    void stopDrawing();
    // The journal's line about the frames drawn, once.
    void tell();

    double m_t = -1;
    int m_missedAt = -1;        // the last frame the screen came to before it was drawn; render thread only
    std::atomic<int> m_missed{0};   // how many frames that happened to

    // Shared with the drawing threads, under m_lock. A slot is drawn into
    // by one thread at a time and copied from while shown; two more than the
    // frames ahead keep the newest one that is due while another is shown.
    static constexpr int kDrawers = 2;
    // 133 ms of picture, 8 MB each at 1920 x 1080 while the start-up lasts.
    static constexpr int kAhead = 8;
    struct Slot {
        QImage image;
        int frame = -1;          // the frame it holds, or -1
        bool drawing = false, shown = false;
    };
    std::mutex m_lock;
    std::condition_variable m_wake;
    std::array<Slot, kAhead + 2> m_slots;
    std::array<std::thread, kDrawers> m_drawers;
    int m_wanted = -1;          // frameAt(m_t)
    int m_taken = -1;           // the newest frame a thread has begun
    int m_running = 0;          // threads still drawing
    bool m_stop = false;
    bool m_reorder = false;     // whether frames are put in the painter's byte order (see paint())
    QSize m_drawing;            // the size the threads draw at, or empty

    // Frames drawn and the slowest's time, under m_lock while the threads
    // run: said, with m_missed, by the last of them to finish, or by the
    // destructor once they have stopped.
    int m_drawn = 0;
    double m_slowest = 0;
    bool m_told = false;
};

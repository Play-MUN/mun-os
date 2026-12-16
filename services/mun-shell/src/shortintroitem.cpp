#include "shortintroitem.h"

#include <QElapsedTimer>
#include <QPainter>
#include <QSysInfo>

#include <algorithm>
#include <cmath>

namespace {

// Whether an image keeps a pixel's bytes as red, green, blue, alpha (RGB32,
// the picture's, keeps them as blue, green, red, alpha on a little-endian
// processor).
bool rgbaOrder(QImage::Format format)
{
    return format == QImage::Format_RGBX8888 || format == QImage::Format_RGBA8888 || format == QImage::Format_RGBA8888_Premultiplied;
}

// An opaque RGB32 image made RGBX8888 in place on a little-endian processor:
// the same pixels, their red and blue bytes swapped.
void toRgbx(QImage &image)
{
    for (int y = 0; y < image.height(); ++y) {
        quint32 *line = reinterpret_cast<quint32 *>(image.scanLine(y));
        for (int x = 0; x < image.width(); ++x) {
            const quint32 p = line[x];
            line[x] = (p & 0xff00ff00u) | ((p >> 16) & 0xffu) | ((p & 0xffu) << 16);
        }
    }
    image.reinterpretAsFormat(QImage::Format_RGBX8888);
}

} // namespace

ShortIntro::ShortIntro(QQuickItem *parent) : QQuickPaintedItem(parent)
{
    setOpaquePainting(true);
    setFillColor(Qt::black);
}

ShortIntro::~ShortIntro()
{
    stopDrawing();
    tell();
}

void ShortIntro::tell()
{
    if (m_told || m_drawn == 0)
        return;
    m_told = true;
    qInfo("mun-shell: start-up: the intro drew %d frames, the slowest in %.1f ms; %d were not drawn yet when the screen came to them "
          "(a frame lasts %.1f ms)",
          m_drawn, m_slowest, m_missed.load(), 1000.0 / ShortIntroPicture::kFrameRate);
}

void ShortIntro::setT(double t)
{
    if (t == m_t)
        return;
    const int frame = frameAt(t);
    const bool changes = frame != frameAt(m_t);
    m_t = t;
    emit tChanged();
    if (changes) {
        {
            std::lock_guard<std::mutex> hold(m_lock);
            m_wanted = frame;
        }
        m_wake.notify_all();
        update();
    }
}

void ShortIntro::geometryChange(const QRectF &newGeometry, const QRectF &oldGeometry)
{
    QQuickPaintedItem::geometryChange(newGeometry, oldGeometry);
    if (newGeometry.size() != oldGeometry.size()) {
        stopDrawing();
        update();
    }
}

void ShortIntro::stopDrawing()
{
    std::array<std::thread, kDrawers> drawers;
    {
        std::lock_guard<std::mutex> hold(m_lock);
        m_stop = true;
        drawers = std::move(m_drawers);
    }
    m_wake.notify_all();
    for (std::thread &drawer : drawers)
        if (drawer.joinable())
            drawer.join();
    std::lock_guard<std::mutex> hold(m_lock);
    m_stop = false;
    m_drawing = QSize();
    m_taken = -1;
    m_running = 0;
    for (Slot &slot : m_slots)
        slot = Slot();
}

void ShortIntro::draw(QSize size)
{
    // Each thread makes its own picture (its scratch is its own): making it
    // takes longer than a frame.
    const ShortIntroPicture picture(size);
    for (;;) {
        Slot *slot = nullptr;
        int frame = -1;
        bool reorder = false;
        {
            // The wanted frame first (the first ones while the intro has not
            // begun); then the next one not begun, at least one ahead of the
            // wanted one and at most kDrawers, ready when the screen comes to
            // it. A slot neither drawn into nor shown, the one with the
            // oldest frame.
            std::unique_lock<std::mutex> hold(m_lock);
            const auto next = [&] {
                if (m_taken < 0)
                    return std::max(m_wanted, 0);
                const int ahead = std::max(m_taken + 1, m_wanted + 1);
                return ahead <= std::min(kLast, m_wanted + kDrawers) ? ahead : -1;
            };
            m_wake.wait(hold, [&] { return m_stop || m_taken >= kLast || next() >= 0; });
            if (m_stop)
                return;
            if (m_taken >= kLast) {   // all begun: the last thread to finish says so
                if (--m_running == 0)
                    tell();
                return;
            }
            frame = m_taken = next();
            reorder = m_reorder;
            for (Slot &candidate : m_slots)
                if (!candidate.drawing && !candidate.shown && (!slot || candidate.frame < slot->frame))
                    slot = &candidate;
            slot->drawing = true;
            slot->frame = -1;
        }
        QElapsedTimer took;
        took.start();
        if (slot->image.format() == QImage::Format_RGBX8888)   // as the frame before left it: drawn over whole
            slot->image.reinterpretAsFormat(QImage::Format_RGB32);
        picture.paint(timeOf(frame), slot->image);
        if (reorder)
            toRgbx(slot->image);
        const double ms = took.nsecsElapsed() / 1e6;
        bool late;
        {
            std::lock_guard<std::mutex> hold(m_lock);
            slot->drawing = false;
            slot->frame = frame;
            late = frame <= m_wanted;   // the screen has come to it already: paint again
            ++m_drawn;
            m_slowest = std::max(m_slowest, ms);
        }
        m_wake.notify_all();   // the other thread may wait for the last frame to be begun
        if (late)
            QMetaObject::invokeMethod(this, [this] { update(); }, Qt::QueuedConnection);
    }
}

void ShortIntro::paint(QPainter *painter)
{
    const QSize size(int(std::lround(width())), int(std::lround(height())));
    if (size.isEmpty())
        return;
    // A device that keeps its pixels' bytes as red, green, blue, alpha (the
    // software scene graph's over a linuxfb screen in that order) would have
    // QPainter convert every pixel of a frame each time it is drawn, which
    // takes longer than drawing the frame: the drawing threads put each frame
    // in that order, and it is copied as it is.
    const QPaintDevice *device = painter->device();
    const bool reorder = QSysInfo::ByteOrder == QSysInfo::LittleEndian && device->devType() == QInternal::Image
                         && rgbaOrder(static_cast<const QImage *>(device)->format());
    // The drawing threads start once the item is shown, before the intro
    // begins: its first frames are ready when it does.
    const int wanted = frameAt(m_t);
    Slot *slot = nullptr;
    {
        std::lock_guard<std::mutex> hold(m_lock);
        m_wanted = wanted;
        m_reorder = reorder;
        if (m_drawing != size && !m_drawers[0].joinable()) {
            m_drawing = size;
            m_running = kDrawers;
            for (std::thread &drawer : m_drawers)
                drawer = std::thread(&ShortIntro::draw, this, size);
        }
        for (Slot &candidate : m_slots)   // the newest frame at or before t
            if (!candidate.drawing && candidate.frame >= 0 && candidate.frame <= wanted && candidate.image.size() == size
                && (!slot || candidate.frame > slot->frame))
                slot = &candidate;
        if (slot)
            slot->shown = true;
    }
    m_wake.notify_all();
    if (wanted >= 0 && (!slot || slot->frame < wanted) && m_missedAt != wanted) {
        m_missedAt = wanted;
        ++m_missed;
    }
    if (!slot) {   // before the intro, or none drawn yet: black, as the intro begins
        painter->fillRect(QRect(QPoint(0, 0), size), Qt::black);
        return;
    }
    painter->drawImage(QPoint(0, 0), slot->image);
    std::lock_guard<std::mutex> hold(m_lock);
    slot->shown = false;
}

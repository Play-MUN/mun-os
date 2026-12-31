#include "framewatch.h"

#include "sceneclock.h"

#include <QThread>

#include <algorithm>

namespace {

qreal percentile(std::vector<qreal> values, qreal p)
{
    if (values.empty())
        return 0;
    std::sort(values.begin(), values.end());
    const size_t index = std::min(values.size() - 1, size_t(p * (values.size() - 1) + 0.5));
    return values[index];
}

} // namespace

FrameWatch::FrameWatch(QObject *parent) : QObject(parent)
{
    m_clock.start();
    m_windowTimer.setInterval(kWindowMs);
    connect(&m_windowTimer, &QTimer::timeout, this, &FrameWatch::judge);
    m_windowTimer.start();
    m_hold.setSingleShot(true);
    m_hold.setInterval(int(kActiveMs));
    connect(&m_hold, &QTimer::timeout, this, [this] { SceneClock::instance()->demand(this, 0); });
    const QString path = qEnvironmentVariable("MUN_SHELL_TIMING");
    if (!path.isEmpty()) {
        m_log.setFileName(path);
        if (!m_log.open(QIODevice::WriteOnly | QIODevice::Append | QIODevice::Text))
            qWarning("mun-shell: timing log %s cannot be opened", qPrintable(path));
    }
}

FrameWatch::~FrameWatch()
{
    // First of all: no swap reaches onSwapped() once this is going away.
    if (m_window)
        disconnect(m_window, nullptr, this, nullptr);
    SceneClock::instance()->demand(this, 0);
}

void FrameWatch::setWindow(QQuickWindow *window)
{
    if (window == m_window)
        return;
    if (m_window)
        disconnect(m_window, nullptr, this, nullptr);
    m_window = window;
    if (m_window) {
        connect(m_window, &QQuickWindow::beforeSynchronizing, this,
                [this] { m_syncNs.store(m_clock.nsecsElapsed(), std::memory_order_relaxed); }, Qt::DirectConnection);
        connect(m_window, &QQuickWindow::frameSwapped, this, &FrameWatch::onSwapped, Qt::DirectConnection);
    }
    emit windowChanged();
}

void FrameWatch::onSwapped()
{
    // Possibly the render thread: the clock is only read, nothing else is
    // touched here. The swap follows its own frame's synchronisation.
    const qint64 at = m_clock.elapsed();
    const qint64 syncNs = m_syncNs.load(std::memory_order_relaxed);
    if (QThread::currentThread() == thread())
        onFrame(at, syncNs);
    else
        QMetaObject::invokeMethod(this, [this, at, syncNs] { onFrame(at, syncNs); }, Qt::QueuedConnection);
}

void FrameWatch::setJudging(bool judging)
{
    if (judging == m_judging)
        return;
    m_judging = judging;
    m_intervals.clear();
    m_keys.clear();
    m_shown.clear();
    emit judgingChanged();
}

void FrameWatch::setAnimating(bool animating)
{
    if (animating == m_animating)
        return;
    m_animating = animating;
    emit animatingChanged();
}

void FrameWatch::keyPressed()
{
    SceneClock::instance()->demand(this, SceneClock::kBaseRate);
    m_hold.start();
    noteKey();
}

void FrameWatch::keyObserved()
{
    // Nothing is asked of the screen: it runs as it does unwatched, with
    // a log or without one.
    m_observing = true;
    noteKey();
}

void FrameWatch::noteKey()
{
    const qint64 now = m_clock.elapsed();
    if (m_keyAt < 0)
        m_keyAt = now;
    if (m_shownKeyNs < 0) {
        m_shownKeyNs = m_clock.nsecsElapsed();
        // A gamepad's input turns into this key at once (src/gamepads.h).
        m_shownPad = m_lastPad >= 0 && now - m_lastPad < 100 ? m_lastPad : -1;
    }
    if (now >= m_activeUntil)
        m_activeSince = now;
    m_activeUntil = now + kActiveMs;
}

void FrameWatch::inputAt(qint64 monotonicMs)
{
    // m_clock counts from its start on the same monotonic clock.
    m_lastPad = monotonicMs - m_clock.msecsSinceReference();
    if (m_padAt < 0)
        m_padAt = m_lastPad;
}

void FrameWatch::mark(const QString &what)
{
    log(QStringLiteral("mark %1").arg(what));
}

void FrameWatch::tellShown(const QString &what)
{
    m_toTell.emplace_back(m_clock.nsecsElapsed(), what);
}

void FrameWatch::onFrame(qint64 now, qint64 syncNs)
{
    std::erase_if(m_toTell, [&](const std::pair<qint64, QString> &told) {
        if (syncNs < told.first)
            return false;
        qInfo("mun-shell: on screen: %s, at %.3f s", qPrintable(told.second), (m_clock.msecsSinceReference() + now) / 1000.0);
        return true;
    });
    if (m_lastFrame >= 0 && now - m_lastFrame < kIdleMs) {
        // A transition's frames, keys pressed during it included, are timed
        // apart: never judged.
        if (m_animating)
            m_transition.push_back(qreal(now - m_lastFrame));
        else if (now < m_activeUntil)
            m_intervals.push_back(qreal(now - m_lastFrame));
    } else if (m_lastFrame >= 0 && m_lastFrame >= m_activeSince && m_activeSince >= 0
               && (m_animating || now < m_activeUntil)) {
        // A stutter, not a pause: both frames fall in the motion a key
        // started. Counted for the log only.
        ++m_long;
        m_longest = std::max(m_longest, qreal(now - m_lastFrame));
    }
    m_lastFrame = now;
    // A key pressed after this frame was presented waits for the next one.
    if (m_keyAt >= 0 && now >= m_keyAt) {
        const qreal latency = qreal(now - m_keyAt);
        if (!m_animating)
            m_keys.push_back(latency);
        log(QStringLiteral("key %1%2").arg(latency, 0, 'f', 1).arg(m_animating ? QStringLiteral(" transition") : QString()));
        m_keyAt = -1;
    }
    if (m_padAt >= 0 && now >= m_padAt) {
        log(QStringLiteral("pad %1").arg(qreal(now - m_padAt), 0, 'f', 1));
        m_padAt = -1;
    }
    if (m_shownKeyNs >= 0 && syncNs >= m_shownKeyNs) {
        const qreal shown = qreal(now) - m_shownKeyNs / 1e6;
        if (!m_animating)
            m_shown.push_back(shown);
        log(QStringLiteral("shown %1").arg(shown, 0, 'f', 1));
        if (m_shownPad >= 0)
            log(QStringLiteral("pad shown %1").arg(qreal(now - m_shownPad), 0, 'f', 1));
        m_shownKeyNs = -1;
        m_shownPad = -1;
    }
}

void FrameWatch::judge()
{
    const qreal p50 = percentile(m_intervals, 0.5), p95 = percentile(m_intervals, 0.95);
    const qreal worst = m_intervals.empty() ? 0 : *std::max_element(m_intervals.begin(), m_intervals.end());
    const qreal keys = percentile(m_keys, 0.5);
    if (!m_transition.empty())
        log(QStringLiteral("transition frames %1 p50 %2 p95 %3")
                .arg(m_transition.size())
                .arg(percentile(m_transition, 0.5), 0, 'f', 1)
                .arg(percentile(m_transition, 0.95), 0, 'f', 1));
    m_transition.clear();
    if (!m_intervals.empty() || !m_keys.empty() || m_long > 0)
        log(QStringLiteral("window frames %1 p50 %2 p95 %3 max %4 keys %5 median %6 long %7 longest %8")
                .arg(m_intervals.size())
                .arg(p50, 0, 'f', 1)
                .arg(p95, 0, 'f', 1)
                .arg(worst, 0, 'f', 1)
                .arg(m_keys.size())
                .arg(keys, 0, 'f', 1)
                .arg(m_long)
                .arg(m_longest, 0, 'f', 1));
    m_long = 0;
    m_longest = 0;
    const qint64 now = m_clock.elapsed();
    if (m_judging && now >= m_calmUntil) {
        QString why;
        const qreal shown = percentile(m_shown, 0.5);
        if (m_observing) {
            if (!m_shown.empty() && shown > kKeyLimitMs)
                why = QStringLiteral("key to its frame %1 ms").arg(shown, 0, 'f', 1);
        } else if (m_intervals.size() >= size_t(kMinFrames) && p95 > kFrameLimitMs) {
            why = QStringLiteral("frames p95 %1 ms").arg(p95, 0, 'f', 1);
        } else if (!m_keys.empty() && keys > kKeyLimitMs) {
            why = QStringLiteral("key to frame %1 ms").arg(keys, 0, 'f', 1);
        }
        m_strained = why.isEmpty() ? 0 : m_strained + 1;
        if (!why.isEmpty())
            log(QStringLiteral("strain %1 (%2 in a row)").arg(why).arg(m_strained));
        if (m_strained >= kStrainedWindows) {
            m_strained = 0;
            m_calmUntil = now + kCalmMs;
            log(QStringLiteral("strained %1").arg(why));
            emit strained(why);
        }
    }
    m_intervals.clear();
    m_keys.clear();
    m_shown.clear();
}

void FrameWatch::log(const QString &line)
{
    if (!m_log.isOpen())
        return;
    m_log.write(QStringLiteral("%1 %2\n").arg(m_clock.elapsed()).arg(line).toUtf8());
    m_log.flush();
}

// FrameWatch keeps navigation first while a Game Card's world is drawn
// (docs/shape.md, "Objectives"): it times the window's frames and the time
// from a key to the next frame on screen, and when navigation suffers says
// so (`strained`), for the world to step down one level of detail.
//
// Navigation is what it protects: a frame interval counts only for kActive
// after a key (the entries and the panel move); a world's own frames at 10
// or 20 per second are not missed frames of the interface. Every kWindow it
// looks at what it gathered: with at least kMinFrames intervals, a 95th
// percentile over kFrameLimit, or a median key-to-frame time over kKeyLimit,
// is strain, and strain in kStrainedWindows windows in a row is said (one
// heavy moment, such as a large panel changing, is MUN's own and passes).
// After a step down it waits kCalm before judging again (hysteresis). A Shape transition (`animating`) is short and bounded: its
// frames are timed for the laboratory, not judged, so one transition never
// lowers a world for the rest of its insertion. The limits are the
// proposal's hypotheses, measured in the laboratory.
//
// A screen that draws only what changes (qml/stage) is watched without
// being asked for anything (keyObserved): no frame is drawn that it would
// not draw. There the span after a key holds the world's own frames too,
// at 10 or 20 a second, and nothing tells them from a late frame of the
// interface, so intervals are logged and not judged. What is judged is
// what the player feels: the median time from a key to the frame that
// shows it (`shown`, below) over kKeyLimit, in kStrainedWindows windows in
// a row. A window without a key is not strain and ends a run of it.
//
// With MUN_SHELL_TIMING set to a file path (laboratory only), every key's
// latency, and each window's frame statistics, are appended to that file.
// A key's latency as judged ends at the next frame on screen, which may be
// one already being drawn when the key came and not show it yet; the log
// also gives "shown", the time to the first frame whose scene was taken
// after the key (its synchronisation began later), the one that shows it.
// The log also counts the long frames while the interface moves (intervals of
// kIdleMs or more between two frames after the key that started the motion):
// they are stutters, shown for measurement, though not judged, so that the
// step down behaves as it always has.
//
// Threads: the object and all its state belong to the GUI thread. The
// window's frameSwapped comes from the render thread under the threaded render
// loop (a GPU's) and from the GUI thread under the basic one (the software
// renderer's); in either case the swap's time is read at once, where it is
// emitted, and only that time is handed to the GUI thread (queued when the
// emitter is another thread), so a frame is timed when it was presented, not
// when the GUI thread got round to it.
#pragma once

#include <QElapsedTimer>
#include <QFile>
#include <QObject>
#include <QPointer>
#include <QQuickWindow>
#include <QTimer>
#include <QtQml/qqmlregistration.h>

#include <atomic>
#include <utility>
#include <vector>

class FrameWatch : public QObject {
    Q_OBJECT
    QML_ELEMENT
    QML_SINGLETON
    // The window to watch, and whether strain is to be judged at all (a
    // world is drawn).
    Q_PROPERTY(QQuickWindow *window READ window WRITE setWindow NOTIFY windowChanged)
    Q_PROPERTY(bool judging READ judging WRITE setJudging NOTIFY judgingChanged)
    Q_PROPERTY(bool animating READ animating WRITE setAnimating NOTIFY animatingChanged)
    // Whether the laboratory's log is open (MUN_SHELL_TIMING): set at start.
    Q_PROPERTY(bool recording READ recording CONSTANT)

public:
    static constexpr qint64 kIdleMs = 100;
    static constexpr qint64 kActiveMs = 600;
    static constexpr int kWindowMs = 2000;
    static constexpr int kMinFrames = 20;
    static constexpr qreal kFrameLimitMs = 25;
    static constexpr qreal kKeyLimitMs = 50;
    static constexpr int kCalmMs = 6000;
    static constexpr int kStrainedWindows = 2;

    explicit FrameWatch(QObject *parent = nullptr);
    ~FrameWatch() override;

    // A key was pressed now: its latency ends at the next frame on screen.
    // Navigation comes first: for kActiveMs after it, SceneClock ticks on
    // every frame the window renders, so the motion a key starts is drawn at
    // the display's rate from its first frame even when the layers at rest
    // ask only for a few frames a second (src/sceneclock.h).
    Q_INVOKABLE void keyPressed();
    // A key was pressed now, on a screen that draws only what changes
    // (qml/stage): timed, and SceneClock is not asked for frames. From the
    // first such key on, strain is judged by the time to the frame that
    // shows a key, not by frame intervals (above).
    Q_INVOKABLE void keyObserved();
    bool recording() const { return m_log.isOpen(); }
    // A gamepad's input at its kernel time (CLOCK_MONOTONIC, ms, src/gamepads.h):
    // the time from it to the next frame on screen goes to the laboratory's
    // log ("pad"), the whole way from the kernel; not judged.
    void inputAt(qint64 monotonicMs);
    // Writes a line to the laboratory's log (if any): a mark in the timings.
    Q_INVOKABLE void mark(const QString &what);
    // Says in the journal when `what`, true of the scene from now on, was
    // given to the display: the first frame whose scene was taken after this
    // call, with the time of its swap on the console's monotonic clock (the
    // kernel's and systemd's), so that it can be set against the display's
    // own events. Swapped is not yet lit: that is the display's next refresh.
    Q_INVOKABLE void tellShown(const QString &what);

    QQuickWindow *window() const { return m_window; }
    void setWindow(QQuickWindow *window);
    bool judging() const { return m_judging; }
    void setJudging(bool judging);
    bool animating() const { return m_animating; }
    void setAnimating(bool animating);

signals:
    void windowChanged();
    void judgingChanged();
    void animatingChanged();
    void strained(const QString &why);

private:
    void onSwapped();          // the emitting thread: reads the time, hands it over
    void onFrame(qint64 at, qint64 syncNs);   // GUI thread
    void judge();
    void noteKey();            // a key's time, for its latency
    void log(const QString &line);

    QPointer<QQuickWindow> m_window;
    bool m_judging = false;
    bool m_observing = false;  // keyObserved() was used: judged by `shown`, intervals only logged
    bool m_animating = false;
    qint64 m_activeUntil = -1;
    qint64 m_activeSince = -1;   // the key that started the current motion
    // Started once in the constructor and only read afterwards, from either
    // thread (QElapsedTimer::elapsed() changes nothing).
    QElapsedTimer m_clock;
    qint64 m_lastFrame = -1;
    qint64 m_keyAt = -1;
    qint64 m_padAt = -1;          // a gamepad's input, on m_clock, until its frame
    // When the latest frame's synchronisation began (ns on m_clock): written
    // where the window emits it (the render thread under the threaded loop,
    // with the GUI thread blocked), read where the frame's swap is.
    std::atomic<qint64> m_syncNs{-1};
    qint64 m_shownKeyNs = -1;     // a key, until the first frame taken after it
    std::vector<std::pair<qint64, QString>> m_toTell;   // tellShown's, with when they were asked (ns)
    qint64 m_lastPad = -1;        // the latest gamepad input, on m_clock
    qint64 m_shownPad = -1;       // the gamepad input behind that key, if any
    int m_long = 0;             // long frames in this window (logged, not judged)
    qreal m_longest = 0;
    qint64 m_calmUntil = 0;
    int m_strained = 0;   // windows in a row with strain
    std::vector<qreal> m_intervals;     // while navigating: judged
    std::vector<qreal> m_transition;    // during a transition: logged
    std::vector<qreal> m_keys;
    std::vector<qreal> m_shown;         // key to the frame that shows it: judged where keys are observed
    QTimer m_windowTimer;
    QTimer m_hold;   // keeps SceneClock at every frame after a key
    QFile m_log;
};

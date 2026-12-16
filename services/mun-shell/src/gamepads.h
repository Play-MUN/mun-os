// Gamepads for the menus: every pad Linux's input layer reports (a
// /dev/input/event* node with a gamepad's south button) is read here and
// delivered to the window as the keys a keyboard gives for the same thing
// (Up, Down, Left, Right, Return, Escape), pressed, repeated and released,
// so the menus treat both alike: the first input wakes the interface, the
// key that woke it is spent until let go, every move sounds (qml/Main.qml).
// The rules are gamepadmap.h's.
//
// Not a virtual keyboard: nothing goes back through the kernel. An event read
// here becomes a key posted to the window in the same process and handled on
// the next turn of the event loop, as the keyboard's are; the time from the
// kernel's event to the frame that shows it is logged for the laboratory
// (FrameWatch::inputAt). Pads come and go: /dev/input is watched, a new node
// is tried again shortly after it appears (udev gives the shell's input group
// access a moment later), and a pad whose node fails (disconnected) is
// closed, what it held let go. Nodes that are not pads are not opened again
// while they exist. When the kernel drops a pad's events (SYN_DROPPED), the
// pad's current keys, hat and stick are read from its node once the dropped
// report has ended, and the mapper resumes from them (gamepadmap.h).
//
// Every look at /dev/input also counts the pads and the keyboards (nodes
// with letter keys and Enter, which are not opened again: Qt's own input
// reads them) for Controllers (src/controllers.h), so the stage knows when
// nothing can drive the console; and lists the pads with their batteries,
// read again every minute. A pad's battery is the power supply of scope
// Device whose device is the pad's own (the HID device its input node
// hangs from), as hid-playstation and other drivers give one.
//
// Threads: the GUI thread's.
#pragma once

#include <QFileSystemWatcher>
#include <QObject>
#include <QPointer>
#include <QSet>
#include <QString>
#include <QTimer>

#include <memory>
#include <vector>

#include "gamepadmap.h"

class Controllers;
class FrameWatch;
class QSocketNotifier;

class Gamepads : public QObject {
    Q_OBJECT

public:
    // `watch` (may be null) is told each input's kernel time; `controllers`
    // (may be null), how many pads and keyboards there are.
    explicit Gamepads(FrameWatch *watch, Controllers *controllers = nullptr, QObject *parent = nullptr);
    ~Gamepads() override;

signals:
    // A pad came or went while the shell ran (not the pads already there
    // when it started).
    void connected(const QString &name);
    void disconnected(const QString &name);

private:
    struct Pad {
        int fd = -1;
        QString path;
        QString name;
        QString device;   // the input node's device's device (the HID device), resolved
        QSocketNotifier *notifier = nullptr;
        gamepad::Mapper mapper;
    };

    void scan();
    void open(const QString &path);
    void read(Pad *pad);
    void close(Pad *pad, const char *why);
    void repeat();
    void deliver(const std::vector<gamepad::Event> &events);
    void schedule();
    void count();

    QPointer<FrameWatch> m_watch;
    QPointer<Controllers> m_controllers;
    QFileSystemWatcher m_devices;
    QTimer m_rescan;
    QTimer m_repeat;
    QTimer m_batteries;
    std::vector<std::unique_ptr<Pad>> m_pads;
    QSet<QString> m_notPads;
    QSet<QString> m_keyboards;   // among m_notPads
    bool m_started = false;   // the first scan is done: pads found later have come
};

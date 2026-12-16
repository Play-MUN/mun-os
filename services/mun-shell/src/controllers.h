// What can drive the console now: the gamepads and the keyboards Linux's
// input layer reports, counted by Gamepads (src/gamepads.h) each time
// /dev/input changes. The stage asks a controller to be paired while there
// is neither (qml/stage/Pairing.qml).
//
// `known` stays false until the first look at /dev/input is done: before
// it, and where there is no /dev/input at all (a test's container), the
// counts say nothing. `list` is the pads themselves, in the order they were
// opened, each with its battery when the system knows it (the top bar shows
// them). A test's scene may set every property itself, as the console's
// input would (tests/scenes/stage.qml).
//
// Threads: the GUI thread's.
#pragma once

#include <QObject>
#include <QVariantList>
#include <QtQml/qqmlregistration.h>

class Controllers : public QObject {
    Q_OBJECT
    QML_ELEMENT
    QML_SINGLETON

    Q_PROPERTY(bool known READ known WRITE setKnown NOTIFY changed)
    // Gamepads: devices with a gamepad's south button.
    Q_PROPERTY(int pads READ pads WRITE setPads NOTIFY changed)
    // Keyboards: devices with letter keys and Enter.
    Q_PROPERTY(int keyboards READ keyboards WRITE setKeyboards NOTIFY changed)
    // The pads: [{name, battery (0..100, or -1 when unknown), charging}].
    Q_PROPERTY(QVariantList list READ list WRITE setList NOTIFY changed)

public:
    explicit Controllers(QObject *parent = nullptr) : QObject(parent) {}

    bool known() const { return m_known; }
    int pads() const { return m_pads; }
    int keyboards() const { return m_keyboards; }
    QVariantList list() const { return m_list; }

    void setKnown(bool known)
    {
        if (known == m_known)
            return;
        m_known = known;
        emit changed();
    }
    void setPads(int pads)
    {
        if (pads == m_pads)
            return;
        m_pads = pads;
        emit changed();
    }
    void setKeyboards(int keyboards)
    {
        if (keyboards == m_keyboards)
            return;
        m_keyboards = keyboards;
        emit changed();
    }
    // What Gamepads found: both counts, now known.
    void setList(const QVariantList &list)
    {
        if (list == m_list)
            return;
        m_list = list;
        emit changed();
    }
    void setCounts(int pads, int keyboards)
    {
        if (m_known && pads == m_pads && keyboards == m_keyboards)
            return;
        m_known = true;
        m_pads = pads;
        m_keyboards = keyboards;
        emit changed();
    }

signals:
    void changed();

private:
    bool m_known = false;
    int m_pads = 0;
    int m_keyboards = 0;
    QVariantList m_list;
};

// BluetoothControl is Settings › Controllers: whether the console has a
// Bluetooth adapter, the controllers paired with it and which of them are
// connected, a scan for controllers in pairing mode, and the requests to
// pair one or forget one. Every answer comes from services/mun-bluetooth's
// helper, run with sudo under an exact sudoers rule
// (deploy/mun-shell.sudoers), as NetworkControl's network helper is; the
// shell itself never runs as root. A controller paired is connected again
// by BlueZ when it wakes: the shell then sees it as any other gamepad.
#pragma once

#include <QObject>
#include <QStringList>
#include <QVariantList>
#include <QtQml/qqmlregistration.h>

#include <functional>

class BluetoothControl : public QObject {
    Q_OBJECT
    QML_ELEMENT
    QML_SINGLETON

    // The helper answered at least once: the rest is the system's.
    Q_PROPERTY(bool available READ available NOTIFY changed)
    Q_PROPERTY(bool adapter READ adapter NOTIFY changed)
    // The devices paired, [{address, name, icon, kind, connected, blocked}],
    // the connected first; the last scan's, [{address, name, icon, kind}],
    // by signal. `kind` is "controller", "keyboard" or "mouse": a scan
    // lists nothing else. `blocked`: disconnected by hand and kept away
    // until it is asked back.
    Q_PROPERTY(QVariantList devices READ devices NOTIFY changed)
    Q_PROPERTY(QVariantList found READ found NOTIFY changed)
    Q_PROPERTY(bool scanning READ scanning NOTIFY changed)
    // A request (pair, forget) is under way.
    Q_PROPERTY(bool busy READ busy NOTIFY changed)
    // The last request's failure: the helper's exit status (its README
    // names them) and its own words, technical, in English; 0 and empty
    // when it succeeded.
    Q_PROPERTY(int lastCode READ lastCode NOTIFY changed)
    Q_PROPERTY(QString lastError READ lastError NOTIFY changed)

public:
    explicit BluetoothControl(QObject *parent = nullptr);

    bool available() const { return m_available; }
    bool adapter() const { return m_adapter; }
    QVariantList devices() const { return m_devices; }
    QVariantList found() const { return m_found; }
    bool scanning() const { return m_scanning; }
    bool busy() const { return m_busy; }
    int lastCode() const { return m_lastCode; }
    QString lastError() const { return m_lastError; }

    // Reads the state again (not while a request is under way: it reads it
    // when it ends).
    Q_INVOKABLE void refresh();
    Q_INVOKABLE void scan();
    Q_INVOKABLE void pair(const QString &address);
    Q_INVOKABLE void forget(const QString &address);
    // Disconnects a paired device and keeps it away: a controller that is
    // on would otherwise be back within seconds. connectDevice() lets it
    // back and calls it; release() lets back every device kept away.
    Q_INVOKABLE void disconnectDevice(const QString &address);
    Q_INVOKABLE void connectDevice(const QString &address);
    Q_INVOKABLE void release();

signals:
    void changed();
    // A request ended: ok, what it was ("pair", "forget", "disconnect",
    // "connect", "release"), the helper's exit
    // status and, for a pairing, the name the device gave.
    void finished(bool ok, const QString &what, int code, const QString &name);

private:
    void run(const QStringList &words, const QByteArray &input,
             std::function<void(int code, const QByteArray &out, const QString &err)> done);
    void request(const QString &what, const QString &address);

    bool m_available = false;
    bool m_adapter = false;
    QVariantList m_devices;
    QVariantList m_found;
    bool m_scanning = false;
    bool m_busy = false;
    bool m_reading = false;
    int m_lastCode = 0;
    QString m_lastError;
};

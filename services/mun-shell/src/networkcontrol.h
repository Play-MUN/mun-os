// NetworkControl is the Wi-Fi of Settings › Network: whether the console has
// a radio and Wi-Fi is on, the network joined, the networks the player chose,
// a scan of the networks in reach, and the requests to join one, forget one
// or turn Wi-Fi on or off. Every answer comes from services/mun-network's
// helper, run with sudo under an exact sudoers rule
// (deploy/mun-shell.sudoers), as TimeControl's clock helper is; the shell
// itself never runs as root. The cable needs nothing here: SystemInfo says
// whether one is connected.
//
// An SSID is up to 32 bytes of anything: it is held and sent back as the
// helper gives it, in hex (`ssid`), and shown by its `name`. A passphrase
// goes to the helper on its standard input and is not kept here.
#pragma once

#include <QObject>
#include <QStringList>
#include <QVariantList>
#include <QtQml/qqmlregistration.h>

#include <functional>

class QProcess;

class NetworkControl : public QObject {
    Q_OBJECT
    QML_ELEMENT
    QML_SINGLETON

    // The helper answered at least once: the rest is the system's.
    Q_PROPERTY(bool available READ available NOTIFY changed)
    // A wireless interface, Wi-Fi on (the player's choice), wpa_supplicant
    // running on it.
    Q_PROPERTY(bool radio READ radio NOTIFY changed)
    // The player allowed the console to go online (asked when it is first
    // started; nothing connects, cable or Wi-Fi, until then). It reads
    // true until the helper answers, so an older helper without the
    // question hides nothing.
    Q_PROPERTY(bool internet READ internet NOTIFY changed)
    Q_PROPERTY(bool on READ on NOTIFY changed)
    Q_PROPERTY(bool running READ running NOTIFY changed)
    // The network joined: its SSID in hex and its name; empty when none.
    Q_PROPERTY(QString ssid READ ssid NOTIFY changed)
    Q_PROPERTY(QString name READ name NOTIFY changed)
    // The networks chosen, [{ssid, name}], and the last scan's,
    // [{ssid, name, signal (dBm), security, saved, current}].
    Q_PROPERTY(QVariantList saved READ saved NOTIFY changed)
    Q_PROPERTY(QVariantList networks READ networks NOTIFY changed)
    Q_PROPERTY(bool scanning READ scanning NOTIFY changed)
    // A request (join, forget, Wi-Fi or internet on or off) is under way.
    Q_PROPERTY(bool busy READ busy NOTIFY changed)
    // The last request's failure: the helper's exit status (its README
    // names them) and its own words, technical, in English; 0 and empty
    // when it succeeded.
    Q_PROPERTY(int lastCode READ lastCode NOTIFY changed)
    Q_PROPERTY(QString lastError READ lastError NOTIFY changed)

public:
    explicit NetworkControl(QObject *parent = nullptr);

    bool available() const { return m_available; }
    bool radio() const { return m_radio; }
    bool internet() const { return m_internet; }
    bool on() const { return m_on; }
    bool running() const { return m_running; }
    QString ssid() const { return m_ssid; }
    QString name() const { return m_name; }
    QVariantList saved() const { return m_saved; }
    QVariantList networks() const { return m_networks; }
    bool scanning() const { return m_scanning; }
    bool busy() const { return m_busy; }
    int lastCode() const { return m_lastCode; }
    QString lastError() const { return m_lastError; }

    // Reads the state again (not while a request is under way: it reads it
    // when it ends). Asked for during a read, it reads once more after it.
    Q_INVOKABLE void refresh();
    Q_INVOKABLE void scan();
    // `passphrase` empty: an open network, or one already chosen.
    Q_INVOKABLE void join(const QString &ssid, const QString &passphrase);
    Q_INVOKABLE void forget(const QString &ssid);
    Q_INVOKABLE void setOn(bool on);
    // Allows or withdraws the connection to the internet.
    Q_INVOKABLE void setInternet(bool on);

signals:
    void changed();
    // A request ended: ok, what it was ("join", "forget", "wifi",
    // "internet") and the helper's exit status.
    void finished(bool ok, const QString &what, int code);
    // refresh() ended, the one that follows every request too: `ok`, the
    // properties are the system's, read after it was last called; if not,
    // the helper did not say and they are what they were.
    void refreshed(bool ok);

private:
    // Runs the helper with `words`, `input` on its standard input; `done`
    // gets its exit status (-1 when sudo or the helper could not run) and
    // what it printed on standard output, its errors apart.
    void run(const QStringList &words, const QByteArray &input,
             std::function<void(int code, const QByteArray &out, const QString &err)> done);
    void request(const QString &what, const QStringList &words, const QByteArray &input);
    // False, and nothing changed, if `json` is not a state.
    bool readState(const QByteArray &json);

    bool m_available = false;
    bool m_radio = false;
    bool m_internet = true;
    bool m_on = false;
    bool m_running = false;
    QString m_ssid;
    QString m_name;
    QVariantList m_saved;
    QVariantList m_networks;
    bool m_scanning = false;
    bool m_busy = false;
    bool m_reading = false;
    bool m_readAgain = false;
    int m_lastCode = 0;
    QString m_lastError;
};

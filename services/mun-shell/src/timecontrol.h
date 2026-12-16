// TimeControl is the clock of Settings › Language and time: who sets the
// time (the internet, or the player), the time zone, and the time by hand.
// It reads the system's state from timedatectl (systemd-timedated, no
// privileges) and asks for changes through deploy/mun-time, run with sudo
// under an exact sudoers rule (deploy/mun-shell.sudoers), as PowerControl
// asks for power actions. The shell itself never runs as root.
//
// A zone changes how the time is shown, never the instant. Once a new zone
// is in place this process's own idea of local time follows it (TZ, tzset)
// and zoneApplied() tells QML to say so to its engine (Date.timeZoneUpdated).
#pragma once

#include <QObject>
#include <QStringList>
#include <QTimer>
#include <QVariantList>
#include <QtQml/qqmlregistration.h>

class TimeControl : public QObject {
    Q_OBJECT
    QML_ELEMENT
    QML_SINGLETON

    // timedatectl answered: the rest is the system's.
    Q_PROPERTY(bool available READ available NOTIFY changed)
    Q_PROPERTY(QString zone READ zone NOTIFY changed)            // IANA name, "UTC" when none is set
    // The time is set from the internet (a time client runs, and acts while
    // a network is up), and whether it has been since the client started.
    Q_PROPERTY(bool automatic READ automatic NOTIFY changed)
    Q_PROPERTY(bool canAutomatic READ canAutomatic NOTIFY changed) // the system has a time client
    Q_PROPERTY(bool synchronized READ synchronized NOTIFY changed)
    Q_PROPERTY(bool busy READ busy NOTIFY changed)
    // The last request's failure, technical detail in English (the helper's
    // own words); empty when it succeeded.
    Q_PROPERTY(QString lastError READ lastError NOTIFY changed)

public:
    explicit TimeControl(QObject *parent = nullptr);

    bool available() const { return m_available; }
    QString zone() const { return m_zone; }
    bool automatic() const { return m_automatic; }
    bool canAutomatic() const { return m_canAutomatic; }
    bool synchronized() const { return m_synchronized; }
    bool busy() const { return m_busy; }
    QString lastError() const { return m_lastError; }

    // Reads the state again; while `watching` (Language and time is shown),
    // every few seconds by itself, since synchronizing happens on its own.
    Q_INVOKABLE void refresh();
    Q_INVOKABLE void setWatching(bool watching);
    // The zones, from tzdata's table: their regions ("America", "Europe"…,
    // and "UTC"), and a region's zones as {zone, name} ("America/Mexico_City",
    // "Mexico City"), sorted by name.
    Q_INVOKABLE QStringList regions() const;
    Q_INVOKABLE QVariantList zonesIn(const QString &region) const;
    // Requests; each answers through busy, lastError and the state.
    Q_INVOKABLE void setZone(const QString &zone);
    Q_INVOKABLE void setAutomatic(bool on);
    // The wall-clock time in the current zone, "YYYY-MM-DDTHH:MM".
    Q_INVOKABLE void setTime(const QString &localTime);

signals:
    void changed();
    // A new zone is this process's local time now.
    void zoneApplied();
    // A request finished: ok, and what it was ("zone", "automatic", "time").
    void finished(bool ok, const QString &what);

private:
    void loadZones();
    void request(const QStringList &arguments, const QString &what);

    bool m_available = false;
    QString m_zone = QStringLiteral("UTC");
    bool m_automatic = false;
    bool m_canAutomatic = false;
    bool m_synchronized = false;
    bool m_busy = false;
    bool m_reading = false;
    QString m_lastError;
    QTimer m_watch;
    QStringList m_regions;
    QHash<QString, QVariantList> m_zones;
};

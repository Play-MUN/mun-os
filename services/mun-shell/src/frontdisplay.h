// FrontDisplay is the shell's side of the front display, 3MB1
// (services/mun-displayd): the player's Off and brightness level as the
// display service holds them, the requests of Settings that change them, and
// the player's activity, which keeps the panel from dimming and going dark.
// The shell never writes to the panel: the service is its one writer.
//
// One request at a time on the service's socket: a JSON line out, its reply
// line back (services/mun-displayd/README.md). A change is followed by a
// status request, so what Settings shows is what the service holds,
// whether the change was kept included. Without the service (a console
// without the panel, a service not started yet) `available` is false and
// Settings says so; activity is then looked for at most every 30 s.
//
// Activity is a key press the shell receives, the controllers' included
// (src/gamepads.cpp posts them as keys), auto-repeat excluded, sent at most
// once a second: main.cpp installs this object as an event filter on the
// application. Which key it was never leaves the shell.
//
// The dashboard on the TV (`dashboard()`) is told once a start of the shell:
// the service ends the console's start-up scene and greets once a boot, and
// takes the rest as said. Asked while the service is not there (it starts
// late, or systemd starts it again after a failure), it is told as soon as
// the service answers any other request, and asked again on its own until it
// is heard: 2 s after the service was found absent, then twice as long each
// time up to every 30 s, with no key press. Only the language and the
// dashboard go then. The first greeting can restart the idle clock.
// The service honours Off and leaves a newer game or scene alone.
//
// The console's language (`setLanguage()`, main.cpp: at the shell's start,
// then at every change of ShellSettings' language) is told once a change:
// the service takes its scenes in it and keeps it, so its next start's
// scene is in it too. It goes before a dashboard still waiting to be sent,
// so the greeting is in it; asked while the service is not there, it is
// told, before the dashboard, as soon as the service answers any other
// request.
//
// The service's socket is /run/mun/display.sock; MUN_DISPLAYD_SOCKET
// replaces it for the tests (tests/behaviour.py), as MUN_CARDD_SOCKET does
// the card service's.
#pragma once

#include "lineframes.h"

#include <QElapsedTimer>
#include <QJsonObject>
#include <QList>
#include <QLocalSocket>
#include <QObject>
#include <QTimer>
#include <QtQml/qqmlregistration.h>

class FrontDisplay : public QObject {
    Q_OBJECT
    QML_ELEMENT
    QML_SINGLETON

    // The service answered the last request.
    Q_PROPERTY(bool available READ available NOTIFY changed)
    // The player's Off: the panel stays dark whatever the system asks it to show.
    Q_PROPERTY(bool off READ off NOTIFY changed)
    // The player's level, the controller's contrast code (night 6, normal 12,
    // high 20; the service never goes past 20).
    Q_PROPERTY(int level READ level NOTIFY changed)
    // False when the service could not read the kept preferences: the panel
    // stays dark until the player chooses.
    Q_PROPERTY(bool known READ known NOTIFY changed)
    // What the last change achieved, as the service says it: "kept",
    // "this_boot" (until the console is turned off), "not_kept"; empty
    // before any change since the service started.
    Q_PROPERTY(QString kept READ kept NOTIFY changed)

public:
    explicit FrontDisplay(QObject *parent = nullptr);
    ~FrontDisplay() override;

    bool available() const { return m_available; }
    bool off() const { return m_off; }
    int level() const { return m_level; }
    bool known() const { return m_known; }
    QString kept() const { return m_kept; }

    Q_INVOKABLE void refresh();
    // The player's level; after an Off, or preferences that could not be
    // read, it also turns the display back on.
    Q_INVOKABLE void choose(int level);
    Q_INVOKABLE void turnOff();
    // The dashboard is on the TV (afterStart() in Main.qml and Stage.qml).
    Q_INVOKABLE void dashboard();
    // The console's language, "en" or "es" (ShellSettings::language); the
    // same one again changes nothing.
    void setLanguage(const QString &language);

signals:
    void changed();

protected:
    bool eventFilter(QObject *watched, QEvent *event) override;

private:
    void ask(const QJsonObject &request);
    void sendNext();
    void readLines();
    void answered(const QJsonObject &request, const QJsonObject &reply);
    void lost();
    bool queued(const QString &op) const;
    void tellLanguage();
    void resync();

    QString m_path;
    QLocalSocket m_socket;
    LineFrames m_frames{4096};
    QList<QJsonObject> m_queue;  // the first one is in flight while m_inFlight
    bool m_inFlight = false;
    QTimer m_timeout;
    QElapsedTimer m_lastActivity;
    QElapsedTimer m_lastLoss;    // when the service was last found absent or gone
    QTimer m_resync;             // asks again for a dashboard the service has not heard (resync())
    int m_resyncMs = 0;          // the next wait of m_resync: kResyncFirstMs, doubling up to kLookMs
    // Whether this start of the shell has shown the dashboard, and whether
    // the service has heard it.
    enum class Dashboard { NotShown, Untold, Told };
    Dashboard m_dashboard = Dashboard::NotShown;
    // The console's language, and whether the service has heard it.
    QString m_language;
    bool m_languageTold = false;
    bool m_available = false;
    bool m_off = false;
    bool m_known = true;
    int m_level = 12;
    QString m_kept;
};

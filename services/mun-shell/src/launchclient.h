// LaunchClient mirrors mun-launchd for QML: whether launching is possible
// right now, the session state, and the last session's result. It also reads
// the persisted result at startup so Main can skip the splash and show what
// happened while the shell was stopped. The shell never starts processes.
#pragma once

#include "lineframes.h"

#include <QLocalSocket>
#include <QObject>
#include <QTimer>
#include <QVariantMap>
#include <QtQml/qqmlregistration.h>

class LaunchClient : public QObject {
    Q_OBJECT
    QML_ELEMENT
    QML_SINGLETON

    Q_PROPERTY(bool available READ available NOTIFY changed)          // socket connected, snapshot seen
    Q_PROPERTY(QString state READ state NOTIFY changed)                // idle | preparing | starting | running | stopping
    Q_PROPERTY(bool requestPending READ requestPending NOTIFY changed) // we asked, no answer yet
    Q_PROPERTY(QVariantMap session READ session NOTIFY changed)
    Q_PROPERTY(QVariantMap lastResult READ lastResult NOTIFY changed)
    Q_PROPERTY(bool hasUnacknowledgedResult READ hasUnacknowledgedResult NOTIFY changed)
    // The games played last, the last one first, as the launcher counts them
    // (docs/runtime.md, "Time played"): { id, seconds, sessions, last, saved }.
    Q_PROPERTY(QVariantList played READ played NOTIFY changed)
    Q_PROPERTY(QString lastError READ lastError NOTIFY changed)
    Q_PROPERTY(bool releasePending READ releasePending NOTIFY changed)   // safe removal asked, no answer yet
    Q_PROPERTY(bool selectPending READ selectPending NOTIFY changed)     // a game of the library asked for, no answer yet

public:
    explicit LaunchClient(QObject *parent = nullptr);
    ~LaunchClient() override;

    // `entry`: an option of the game's menu (docs/game-cards.md), empty for Play.
    Q_INVOKABLE void launch(const QString &slot, const QString &serial, const QString &version,
                            const QString &entry = QString());
    Q_INVOKABLE void acknowledge();
    // The console's language ("en", "es"), sent with every launch for the game to read
    // (docs/runtime.md, Environment); set from the shell's settings and kept current (main.cpp).
    void setLanguage(const QString &language) { m_language = language; }
    // Safe removal (docs/saves.md): the launcher refuses while a session uses the
    // card, otherwise the card service flushes and unmounts; the card then
    // shows as released and may be pulled. `insertion` is the insertion on
    // screen when the player asked: the request is for that one, and a card
    // of the same serial put in before it is handled is left alone.
    Q_INVOKABLE void release(const QString &serial, const QString &insertion);
    // Ask for a game of the library to become the active card
    // (docs/library.md). The card then arrives through CardClient;
    // selectFinished says whether the request was taken.
    // `edition`: the edition the player confirmed after being told the file
    // had changed; empty for the edition listed.
    Q_INVOKABLE void select(const QString &key, const QString &edition = QString());
    // Ask for the world of a game of the library to be copied out, to be
    // drawn without the game being opened. No answer comes: the game's row
    // (CardClient.library, `shape`) says what became of it.
    Q_INVOKABLE void showWorld(const QString &key);
    // Read the persisted result synchronously (startup decision: splash or not).
    static QVariantMap readPersistedResult();

    bool available() const { return m_socket.state() == QLocalSocket::ConnectedState && m_snapshotSeen; }
    QString state() const { return m_state; }
    bool requestPending() const { return m_requestPending; }
    QVariantMap session() const { return m_session; }
    QVariantMap lastResult() const { return m_lastResult; }
    QVariantList played() const { return m_played; }
    bool hasUnacknowledgedResult() const { return !m_lastResult.isEmpty() && !m_lastResult.value("acknowledged").toBool(); }
    QString lastError() const { return m_lastError; }
    bool releasePending() const { return m_releasePending; }
    bool selectPending() const { return m_selectPending; }

signals:
    void changed();
    void launchRejected(const QString &code, const QString &message);
    // A launch the launcher accepted ended while this shell still runs: the
    // game never started (its preparation failed or was cancelled; the
    // launcher stops the shell before a game starts). Said once, only for
    // the session this shell's own launch got; `reason` is its result's.
    // A result of another session (an earlier one, or the game this shell
    // was started again after) is not this.
    void launchFailed(const QString &reason);
    // A safe release, or a game of the library given back, answered.
    // `cause` and `pending`, of a medium still in use, as the card service
    // says them (services/mun-cardd/README.md): why, and whether the
    // release goes on by itself; empty and false when it says neither.
    // `insertion`: the insertion the answer is about, empty when it names
    // none; `attempt`: the card service's number for that insertion's
    // release, 0 when it names none. A release that goes on ends in the
    // card's record (CardClient): `released`, or its `release_failed` for
    // that attempt or a later one.
    void releaseFinished(bool ok, const QString &code, const QString &message, const QString &cause, bool pending,
                         const QString &insertion, int attempt);
    void selectFinished(bool ok, const QString &code, const QString &message);

private:
    void connectToService();
    void readLines();
    void handleMessage(const QJsonObject &message);
    void send(const QJsonObject &message);

    QString m_path;
    QLocalSocket m_socket;
    QTimer m_reconnect;
    LineFrames m_frames;
    bool m_snapshotSeen = false;
    bool m_requestPending = false;
    bool m_releasePending = false;
    bool m_selectPending = false;
    QString m_launchSession;   // the session this shell's accepted launch got, until it ends
    QString m_state = QStringLiteral("idle");
    QVariantMap m_session;
    QVariantMap m_lastResult;
    QVariantList m_played;
    QString m_lastError;
    QString m_language;
};

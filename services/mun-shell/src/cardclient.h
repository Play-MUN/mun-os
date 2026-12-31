// CardClient mirrors the card service's state for QML. It speaks the small
// newline-delimited JSON contract of services/mun-cardd/README.md over the local UNIX socket,
// reconnects on its own, and never touches devices or mounts: everything it
// knows arrived from mun-cardd. `readerAvailable` is false while the
// socket is down, which the UI must show differently from "no card".
// A card's `shape` (its MUN Shape record, docs/shape.md) arrives in its
// record and, when only it changes, in a message of its own.
//
// `arrival` tells an insertion that arrived while the shell was watching
// from one it found: the active card's insertion if that card was not the
// active one in this connection's snapshot (it was inserted, or took over
// from another card, since), empty otherwise. A card found active at start,
// after a game or after a reconnection is not an arrival, however long its
// check or its MUN Shape copy takes afterwards.
#pragma once

#include "lineframes.h"

#include <QLocalSocket>
#include <QObject>
#include <QSet>
#include <QTimer>
#include <QVariantList>
#include <QVariantMap>
#include <QtQml/qqmlregistration.h>

#include <functional>

class CardClient : public QObject {
    Q_OBJECT
    QML_ELEMENT
    QML_SINGLETON

    Q_PROPERTY(bool readerAvailable READ readerAvailable NOTIFY changed)
    // absent | reading | valid | invalid  (state of the active card, or absent)
    Q_PROPERTY(QString state READ state NOTIFY changed)
    Q_PROPERTY(QVariantMap card READ card NOTIFY changed)        // active card record from the service
    Q_PROPERTY(QVariantMap info READ info NOTIFY changed)        // validated manifest, empty unless valid
    Q_PROPERTY(QVariantMap error READ error NOTIFY changed)      // {code,message,detail}, empty unless invalid
    Q_PROPERTY(QString coverUrl READ coverUrl NOTIFY changed)
    Q_PROPERTY(int waitingCount READ waitingCount NOTIFY changed)
    Q_PROPERTY(QString arrival READ arrival NOTIFY changed)
    Q_PROPERTY(QString socketPath READ socketPath CONSTANT)
    // The console's library (docs/library.md): whether this console has
    // one, and its packages as the service describes them ({key, location,
    // state, id, title, version, kind, runnable, edition, trust, cover}).
    Q_PROPERTY(bool libraryAvailable READ libraryAvailable NOTIFY changed)
    Q_PROPERTY(QVariantList library READ library NOTIFY changed)
    // A medium of the library is in the reader, whatever it holds: the
    // library names a location besides the console's own.
    Q_PROPERTY(bool libraryMedium READ libraryMedium NOTIFY changed)
    // The record of the medium in the reader that holds the package of the
    // active card; empty for a whole card and for a package of the console's.
    Q_PROPERTY(QVariantMap carrier READ carrier NOTIFY changed)

public:
    explicit CardClient(QObject *parent = nullptr);
    ~CardClient() override;

    bool readerAvailable() const { return m_socket.state() == QLocalSocket::ConnectedState && m_snapshotSeen; }
    QString state() const;
    QVariantMap card() const { return m_active; }
    QVariantMap info() const { return m_active.value("info").toMap(); }
    QVariantMap error() const { return m_active.value("error").toMap(); }
    QString coverUrl() const;
    int waitingCount() const;
    QString arrival() const;
    QString socketPath() const { return m_path; }
    bool libraryAvailable() const { return readerAvailable() && m_hasLibrary; }
    QVariantList library() const { return m_library; }
    bool libraryMedium() const { return m_libraryMedium; }
    QVariantMap carrier() const;
    // The record of one insertion, whether or not it is the active card;
    // empty once it is gone.
    Q_INVOKABLE QVariantMap inserted(const QString &insertion) const;

    // Who is handed the active card's cover (its PNG bytes; empty: none)
    // each time the active card changes, before `changed` says so. The
    // interface asks its image provider for the picture as it hears
    // `changed`, from another thread: a listener of the signal could only
    // hand it over after that. Set before the interface is loaded, called
    // on the thread the client lives on; one for the process.
    static void setCoverSink(std::function<void(const QByteArray &)> sink);

signals:
    void changed();
    // Emitted when the card the UI was looking at disappears, so screens can leave.
    void activeCardRemoved(const QString &slot);

private:
    static std::function<void(const QByteArray &)> &coverSink();
    void connectToService();
    void readLines();
    void handleMessage(const QJsonObject &message);
    void recomputeActive();

    QString m_path;
    QLocalSocket m_socket;
    QTimer m_reconnect;
    LineFrames m_frames;
    bool m_snapshotSeen = false;
    QList<QVariantMap> m_cards;   // in service order
    bool m_hasLibrary = false;
    QVariantList m_library;
    bool m_libraryMedium = false;
    // The library is told in parts (the card service's library.py, parts):
    // those of one generation, in order, are one whole, shown when the last
    // has come. Until then, and if a part is missing, the list shown stays.
    void takeLibraryPart(const QJsonObject &part);
    QVariantList m_libraryComing;
    QString m_libraryGeneration;
    int m_libraryNext = -1;       // the part expected next; -1 when none is
    QSet<QString> m_found;        // the insertions active in this connection's snapshot
    QVariantMap m_active;
};

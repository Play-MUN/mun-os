#include "cardclient.h"

#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QUrl>

#include <algorithm>

CardClient::CardClient(QObject *parent) : QObject(parent)
{
    m_path = qEnvironmentVariable("MUN_CARDD_SOCKET", QStringLiteral("/run/mun/cardd.sock"));

    connect(&m_socket, &QLocalSocket::readyRead, this, &CardClient::readLines);
    connect(&m_socket, &QLocalSocket::connected, this, [this] {
        m_frames.clear();
        m_libraryComing.clear();
        m_libraryNext = -1;
        emit changed();
    });
    connect(&m_socket, &QLocalSocket::disconnected, this, [this] {
        // Losing the service means losing its truth: forget cards and say so.
        m_snapshotSeen = false;
        m_cards.clear();
        recomputeActive();
        m_reconnect.start();
    });
    connect(&m_socket, &QLocalSocket::errorOccurred, this, [this](QLocalSocket::LocalSocketError) {
        m_snapshotSeen = false;
        if (!m_reconnect.isActive())
            m_reconnect.start();
        emit changed();
    });

    // Back-off is deliberately short: the shell is the only client and the
    // service restarts in about a second.
    m_reconnect.setInterval(1500);
    m_reconnect.setSingleShot(true);
    connect(&m_reconnect, &QTimer::timeout, this, &CardClient::connectToService);
    connectToService();
}

CardClient::~CardClient()
{
    // The socket closes itself when it is destroyed and says so
    // (disconnected); being a member, that happens after the members its
    // handlers write to are gone. Stop listening to it first.
    m_socket.disconnect(this);
    m_reconnect.stop();
}

void CardClient::connectToService()
{
    if (m_socket.state() != QLocalSocket::UnconnectedState)
        return;
    m_socket.connectToServer(m_path);
}

void CardClient::readLines()
{
    const QByteArray arrived = m_socket.readAll();
    m_frames.feed(std::string_view(arrived.constData(), std::size_t(arrived.size())));
    std::string_view held;
    LineFrames::Next next;
    while ((next = m_frames.next(held)) == LineFrames::Next::Line) {
        // Copied: handling a message can end the connection, and with it
        // what the view points into.
        const QByteArray line(held.data(), qsizetype(held.size()));
        QJsonParseError parseError{};
        const QJsonDocument document = QJsonDocument::fromJson(line, &parseError);
        if (parseError.error != QJsonParseError::NoError || !document.isObject())
            continue;  // a malformed line from the service is ignored, not fatal
        handleMessage(document.object());
    }
    if (next == LineFrames::Next::TooLong) {
        // The service never sends a longer line (a 1 MiB cover as base64 plus
        // metadata fits in the budget), so this is a protocol break: do not
        // guess where the next line starts, reconnect and take a fresh snapshot.
        qWarning("%s: a line over %zu bytes; reconnecting", "cardclient", kServiceFrameMaxBytes);
        m_snapshotSeen = false;
        m_cards.clear();
        recomputeActive();
        m_socket.abort();
        m_reconnect.start();
        emit changed();
    }
}

void CardClient::handleMessage(const QJsonObject &message)
{
    const QString type = message.value("type").toString();
    if (type == QLatin1String("snapshot")) {
        m_cards.clear();
        m_found.clear();
        for (const QJsonValue &value : message.value("cards").toArray()) {
            const QVariantMap card = value.toObject().toVariantMap();
            if (card.value("active").toBool())
                m_found.insert(card.value("insertion").toString());
            m_cards.append(card);
        }
        m_snapshotSeen = true;
        // Absent from a console without a library.
        m_hasLibrary = message.contains("library");
        if (m_hasLibrary) {
            takeLibraryPart(message.value("library").toObject());
        } else {
            m_library.clear();
            m_libraryMedium = false;
        }
    } else if (type == QLatin1String("library")) {
        m_hasLibrary = true;
        takeLibraryPart(message.value("library").toObject());
    } else if (type == QLatin1String("card")) {
        const QVariantMap card = message.value("card").toObject().toVariantMap();
        const QString slot = card.value("slot").toString();
        bool replaced = false;
        for (QVariantMap &existing : m_cards) {
            if (existing.value("slot").toString() == slot) {
                // Set aside by the console for a game of the library (the
                // card service's select): it never left the reader, so
                // when it is the card again that is not an arrival.
                if (existing.value("active").toBool() && !card.value("active").toBool()
                        && card.value("state").toString() == QLatin1String("waiting")
                        && existing.value("insertion") == card.value("insertion"))
                    m_found.insert(card.value("insertion").toString());
                existing = card;
                replaced = true;
                break;
            }
        }
        if (!replaced)
            m_cards.append(card);
    } else if (type == QLatin1String("shape")) {
        // A change of a card's MUN Shape record alone (the card service sends
        // it apart so the cover is not sent again): it belongs to that slot's
        // card only while the insertion is the same.
        const QString slot = message.value("slot").toString();
        const QString insertion = message.value("insertion").toString();
        bool found = false;
        for (QVariantMap &existing : m_cards) {
            if (existing.value("slot").toString() == slot && existing.value("insertion").toString() == insertion) {
                existing.insert(QStringLiteral("shape"), message.value("shape").toVariant());
                found = true;
                break;
            }
        }
        if (!found)
            return;
    } else if (type == QLatin1String("edition")) {
        // A card's edition and trust, read off the card service's event loop
        // once the card is valid and told apart, after its record: Home
        // knows the last game by its edition. As for `shape`, it is that
        // slot's only while the insertion is the same.
        const QString slot = message.value("slot").toString();
        const QString insertion = message.value("insertion").toString();
        bool found = false;
        for (QVariantMap &existing : m_cards) {
            if (existing.value("slot").toString() == slot && existing.value("insertion").toString() == insertion) {
                existing.insert(QStringLiteral("edition"), message.value("edition").toVariant());
                existing.insert(QStringLiteral("trust"), message.value("trust").toVariant());
                found = true;
                break;
            }
        }
        if (!found)
            return;
    } else if (type == QLatin1String("removed")) {
        const QString slot = message.value("slot").toString();
        const bool wasActive = m_active.value("slot").toString() == slot;
        m_cards.erase(std::remove_if(m_cards.begin(), m_cards.end(), [&](const QVariantMap &card) {
            return card.value("slot").toString() == slot;
        }), m_cards.end());
        if (wasActive)
            emit activeCardRemoved(slot);
    } else {
        return;
    }
    recomputeActive();
}

// More rows than the card service ever lists (library.py,
// MAX_LIBRARY_PACKAGES, 1024): a telling that passes it is not the
// service's, and is not kept.
static constexpr qsizetype kLibraryRowsMax = 4096;

void CardClient::takeLibraryPart(const QJsonObject &part)
{
    // A library told whole names no parts: it is the only one.
    const int index = part.value("part").toInt(0);
    const int count = part.value("parts").toInt(1);
    const QString generation = part.value("generation").toVariant().toString();
    const QVariantList rows = part.value("packages").toArray().toVariantList();
    if (index == 0) {
        m_libraryComing = rows;
        m_libraryGeneration = generation;
        m_libraryNext = 1;
    } else if (index == m_libraryNext && generation == m_libraryGeneration) {
        m_libraryComing += rows;
        ++m_libraryNext;
    } else {
        m_libraryNext = -1;       // not the part that follows: this telling is not shown
    }
    if (m_libraryNext < 0 || m_libraryComing.size() > kLibraryRowsMax) {
        m_libraryComing.clear();
        m_libraryNext = -1;
        return;
    }
    if (m_libraryNext >= count) {
        m_library = m_libraryComing;
        // Every part names every location.
        const QJsonArray locations = part.value("locations").toArray();
        m_libraryMedium = std::any_of(locations.begin(), locations.end(),
                                      [](const QJsonValue &name) { return name.toString() != QLatin1String("console"); });
        m_libraryComing.clear();
        m_libraryNext = -1;
    }
}

void CardClient::recomputeActive()
{
    QVariantMap active;
    for (const QVariantMap &card : m_cards) {
        if (card.value("active").toBool()) {
            active = card;
            break;
        }
    }
    m_active = active;
    if (coverSink())
        coverSink()(QByteArray::fromBase64(m_active.value("info").toMap().value("cover_data").toString().toLatin1()));
    emit changed();
}

std::function<void(const QByteArray &)> &CardClient::coverSink()
{
    static std::function<void(const QByteArray &)> sink;
    return sink;
}

void CardClient::setCoverSink(std::function<void(const QByteArray &)> sink)
{
    coverSink() = std::move(sink);
}

QString CardClient::state() const
{
    if (m_active.isEmpty())
        return QStringLiteral("absent");
    return m_active.value("state").toString();
}

QString CardClient::coverUrl() const
{
    // The service ships the PNG bytes (size-checked) inside the card record;
    // Qt Quick's Image loads data URLs directly, so no file ever touches disk.
    const QString data = m_active.value("info").toMap().value("cover_data").toString();
    return data.isEmpty() ? QString() : QStringLiteral("data:image/png;base64,") + data;
}

QString CardClient::arrival() const
{
    const QString insertion = m_active.value("insertion").toString();
    return m_snapshotSeen && !insertion.isEmpty() && !m_found.contains(insertion) ? insertion : QString();
}

QVariantMap CardClient::carrier() const
{
    const QString serial = m_active.value("library").toMap().value("medium").toString();
    if (serial.isEmpty())
        return {};
    for (const QVariantMap &card : m_cards)
        if (card.value("serial").toString() == serial)
            return card;
    return {};
}

QVariantMap CardClient::inserted(const QString &insertion) const
{
    for (const QVariantMap &card : m_cards)
        if (!insertion.isEmpty() && card.value("insertion").toString() == insertion)
            return card;
    return {};
}

int CardClient::waitingCount() const
{
    int count = 0;
    for (const QVariantMap &card : m_cards)
        if (card.value("state").toString() == QLatin1String("waiting"))
            ++count;
    return count;
}

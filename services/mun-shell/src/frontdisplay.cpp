#include "frontdisplay.h"

#include <QEvent>
#include <QJsonDocument>
#include <QKeyEvent>

#include <algorithm>

namespace {
const QString kSocket = QStringLiteral("/run/mun/display.sock");
const QString kDashboard = QStringLiteral("dashboard");
const QString kLanguage = QStringLiteral("language");
constexpr int kReplyMs = 2000;     // a service that does not answer in this time is taken as gone
constexpr int kActivityMs = 1000;  // at most one activity a second
constexpr int kLookMs = 30000;     // an absent service is looked for, for activity, at most this often
constexpr int kQueueMax = 8;       // requests waiting; more are dropped (Settings asks again on its own)
// A dashboard the service has not heard is asked again on its own: first as
// long after the service was found absent as systemd takes to start it again
// after a failure (RestartSec= in mun-displayd.service), then twice as long
// each time, up to kLookMs.
constexpr int kResyncFirstMs = 2000;
}

FrontDisplay::FrontDisplay(QObject *parent)
    : QObject(parent), m_path(qEnvironmentVariable("MUN_DISPLAYD_SOCKET", kSocket))
{
    connect(&m_socket, &QLocalSocket::connected, this, [this] {
        m_frames.clear();
        sendNext();
    });
    connect(&m_socket, &QLocalSocket::readyRead, this, &FrontDisplay::readLines);
    connect(&m_socket, &QLocalSocket::disconnected, this, &FrontDisplay::lost);
    connect(&m_socket, &QLocalSocket::errorOccurred, this, [this](QLocalSocket::LocalSocketError) { lost(); });
    m_timeout.setSingleShot(true);
    m_timeout.setInterval(kReplyMs);
    connect(&m_timeout, &QTimer::timeout, this, [this] {
        qWarning("front display: no answer in %d ms; taken as gone", kReplyMs);
        m_socket.abort();
        lost();
    });
    m_resync.setSingleShot(true);
    m_resyncMs = kResyncFirstMs;
    connect(&m_resync, &QTimer::timeout, this, &FrontDisplay::resync);
    refresh();
}

FrontDisplay::~FrontDisplay()
{
    // As in LaunchClient: the socket says it closed when it is destroyed,
    // after the members its handlers use. Stop listening to it first.
    m_socket.disconnect(this);
    m_timeout.stop();
    m_resync.stop();
}

void FrontDisplay::refresh()
{
    ask({{QStringLiteral("op"), QStringLiteral("status")}});
}

void FrontDisplay::choose(int level)
{
    const bool wasDark = m_off || !m_known;
    ask({{QStringLiteral("op"), QStringLiteral("level")}, {QStringLiteral("contrast"), level}});
    if (wasDark)
        ask({{QStringLiteral("op"), QStringLiteral("enable")}});
    refresh();
}

void FrontDisplay::turnOff()
{
    ask({{QStringLiteral("op"), QStringLiteral("off")}});
    refresh();
}

void FrontDisplay::dashboard()
{
    if (m_dashboard != Dashboard::NotShown)
        return;
    m_dashboard = Dashboard::Untold;
    ask({{QStringLiteral("op"), kDashboard}});
}

void FrontDisplay::resync()
{
    // Home is on the TV and the service has not heard it (it was not there,
    // or went): asked again without a key press. Only the language and the
    // dashboard go, never activity, so a panel the player turned off, or one
    // dimmed or gone to sleep, stays as it is; and the service, which greets
    // once a boot, takes a dashboard it already had as said.
    if (m_dashboard != Dashboard::Untold || m_socket.state() != QLocalSocket::UnconnectedState)
        return;
    m_resyncMs = std::min(m_resyncMs * 2, kLookMs);
    if (!m_languageTold && !m_language.isEmpty() && !queued(kLanguage))
        tellLanguage();
    if (!queued(kDashboard))
        ask({{QStringLiteral("op"), kDashboard}});
}

void FrontDisplay::setLanguage(const QString &language)
{
    if (language.isEmpty() || language == m_language)
        return;
    m_language = language;
    m_languageTold = false;
    tellLanguage();
}

void FrontDisplay::tellLanguage()
{
    const QJsonObject request{{QStringLiteral("op"), kLanguage}, {kLanguage, m_language}};
    // Before a dashboard not sent yet (the first request is the one in
    // flight, if any), so that the greeting it starts is in the language.
    for (qsizetype i = m_inFlight ? 1 : 0; i < m_queue.size(); ++i) {
        if (m_queue.at(i).value(QStringLiteral("op")).toString() == kDashboard) {
            if (m_queue.size() < kQueueMax)
                m_queue.insert(i, request);
            return;
        }
    }
    ask(request);
}

bool FrontDisplay::queued(const QString &op) const
{
    for (const QJsonObject &request : m_queue) {
        if (request.value(QStringLiteral("op")).toString() == op)
            return true;
    }
    return false;
}

bool FrontDisplay::eventFilter(QObject *watched, QEvent *event)
{
    // One press reaches the filter more than once (the window, then the
    // item with focus): the once-a-second bound also folds those.
    if (event->type() == QEvent::KeyPress && !static_cast<QKeyEvent *>(event)->isAutoRepeat()
        && (!m_lastActivity.isValid() || m_lastActivity.elapsed() >= kActivityMs)
        && (m_available || !m_lastLoss.isValid() || m_lastLoss.elapsed() >= kLookMs)) {
        m_lastActivity.start();
        ask({{QStringLiteral("op"), QStringLiteral("activity")}});
    }
    return QObject::eventFilter(watched, event);
}

void FrontDisplay::ask(const QJsonObject &request)
{
    if (m_queue.size() >= kQueueMax)
        return;
    m_queue.append(request);
    if (m_socket.state() == QLocalSocket::UnconnectedState)
        m_socket.connectToServer(m_path);
    else
        sendNext();
}

void FrontDisplay::sendNext()
{
    if (m_inFlight || m_queue.isEmpty() || m_socket.state() != QLocalSocket::ConnectedState)
        return;
    m_inFlight = true;
    m_socket.write(QJsonDocument(m_queue.constFirst()).toJson(QJsonDocument::Compact) + '\n');
    m_timeout.start();
}

void FrontDisplay::readLines()
{
    const QByteArray arrived = m_socket.readAll();
    m_frames.feed(std::string_view(arrived.constData(), std::size_t(arrived.size())));
    std::string_view line;
    for (;;) {
        const LineFrames::Next next = m_frames.next(line);
        if (next == LineFrames::Next::Wait)
            return;
        if (next == LineFrames::Next::TooLong || !m_inFlight) {
            // A reply nobody asked for, or one past any the service writes:
            // the stream cannot be trusted to line up with the requests.
            qWarning("front display: an unexpected reply; reconnecting on the next request");
            m_socket.abort();
            lost();
            return;
        }
        const QJsonDocument document = QJsonDocument::fromJson(QByteArray(line.data(), qsizetype(line.size())));
        const QJsonObject request = m_queue.takeFirst();
        m_inFlight = false;
        m_timeout.stop();
        answered(request, document.object());
        sendNext();
    }
}

void FrontDisplay::answered(const QJsonObject &request, const QJsonObject &reply)
{
    const QString op = request.value(QStringLiteral("op")).toString();
    bool changedNow = !m_available;
    m_available = true;
    // Answered, refused included (a service that does not know it): heard,
    // the language if it is still the one asked for. Said while the service
    // was not there, or while it was gone: told now that it answers, the
    // language first.
    if (op == kLanguage) {
        if (request.value(kLanguage).toString() == m_language)
            m_languageTold = true;
    } else if (!m_languageTold && !m_language.isEmpty() && !queued(kLanguage)) {
        tellLanguage();
    }
    if (op == kDashboard) {
        m_dashboard = Dashboard::Told;
        m_resync.stop();
        m_resyncMs = kResyncFirstMs;
    } else if (m_dashboard == Dashboard::Untold && !queued(kDashboard))
        ask({{QStringLiteral("op"), kDashboard}});
    if (!reply.value(QStringLiteral("ok")).toBool()) {
        qWarning("front display: %s refused: %s", qPrintable(op),
                 qPrintable(reply.value(QStringLiteral("error")).toObject().value(QStringLiteral("code")).toString()));
    } else if (op == QLatin1String("status")) {
        const bool off = reply.value(QStringLiteral("off")).toBool();
        const int level = reply.value(QStringLiteral("level")).toInt(m_level);
        const bool known = reply.value(QStringLiteral("preferences")).toString() != QLatin1String("unknown");
        const QString kept = reply.value(QStringLiteral("kept")).toString();
        changedNow = changedNow || off != m_off || level != m_level || known != m_known || kept != m_kept;
        m_off = off;
        m_level = level;
        m_known = known;
        m_kept = kept;
    }
    if (changedNow)
        emit changed();
}

void FrontDisplay::lost()
{
    m_timeout.stop();
    m_inFlight = false;
    m_queue.clear();
    m_frames.clear();
    m_lastLoss.start();
    // A service that comes back may be another run, which could not keep the
    // language: it hears it again with its first answer.
    m_languageTold = false;
    if (m_dashboard == Dashboard::Untold && !m_resync.isActive())
        m_resync.start(m_resyncMs);
    if (m_available) {
        m_available = false;
        emit changed();
    }
}

#include "networkcontrol.h"

#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QProcess>
#include <QRegularExpression>

namespace {

const QString kNetworkHelper = QStringLiteral("/usr/local/libexec/mun-network");

// What the helper prints is read back only in the form its README gives:
// an SSID as lowercase hex of 1 to 32 bytes, a name as text.
bool isSsid(const QString &ssid)
{
    static const QRegularExpression form(QStringLiteral("^(?:[0-9a-f]{2}){1,32}$"));
    return form.match(ssid).hasMatch();
}

} // namespace

// Nothing is asked until Settings › Network is shown: a console whose
// player never opens it never runs the helper.
NetworkControl::NetworkControl(QObject *parent)
    : QObject(parent)
{
}

void NetworkControl::run(const QStringList &words, const QByteArray &input,
                         std::function<void(int, const QByteArray &, const QString &)> done)
{
    auto *process = new QProcess(this);
    process->setProgram(QStringLiteral("sudo"));
    // -n: never prompt; a missing rule fails at once instead of waiting.
    process->setArguments(QStringList{QStringLiteral("-n"), kNetworkHelper} + words);
    connect(process, &QProcess::started, process, [process, input] {
        if (!input.isEmpty())
            process->write(input);
        process->closeWriteChannel();
    });
    connect(process, &QProcess::finished, this, [process, done](int code, QProcess::ExitStatus status) {
        const QByteArray out = process->readAllStandardOutput();
        const QString err = QString::fromUtf8(process->readAllStandardError()).trimmed();
        process->deleteLater();
        done(status == QProcess::NormalExit ? code : -1, out, err);
    });
    connect(process, &QProcess::errorOccurred, this, [process, done](QProcess::ProcessError error) {
        if (error != QProcess::FailedToStart)
            return;
        const QString why = QStringLiteral("could not run sudo: %1").arg(process->errorString());
        process->deleteLater();
        done(-1, QByteArray(), why);
    });
    process->start();
}

void NetworkControl::refresh()
{
    if (m_busy)
        return;
    if (m_reading) {
        m_readAgain = true;
        return;
    }
    m_reading = true;
    run({QStringLiteral("state")}, QByteArray(), [this](int code, const QByteArray &out, const QString &) {
        m_reading = false;
        const bool ok = code == 0 && readState(out);
        // Asked for again since: what this one read may be older than what
        // the caller did, so its end is not the answer to that.
        if (m_readAgain) {
            m_readAgain = false;
            refresh();
            return;
        }
        emit refreshed(ok);
    });
}

bool NetworkControl::readState(const QByteArray &json)
{
    const QJsonObject state = QJsonDocument::fromJson(json).object();
    if (state.isEmpty())
        return false;
    QVariantList saved;
    for (const QJsonValue &value : state.value(QStringLiteral("saved")).toArray()) {
        const QJsonObject network = value.toObject();
        const QString ssid = network.value(QStringLiteral("ssid")).toString();
        if (isSsid(ssid))
            saved.append(QVariantMap{{QStringLiteral("ssid"), ssid},
                                     {QStringLiteral("name"), network.value(QStringLiteral("name")).toString()}});
    }
    const QString ssid = state.value(QStringLiteral("ssid")).toString();
    m_available = true;
    m_radio = state.value(QStringLiteral("radio")).toBool();
    m_internet = state.value(QStringLiteral("internet")).toBool(true);
    m_on = state.value(QStringLiteral("on")).toBool();
    m_running = state.value(QStringLiteral("running")).toBool();
    m_ssid = isSsid(ssid) ? ssid : QString();
    m_name = m_ssid.isEmpty() ? QString() : state.value(QStringLiteral("name")).toString();
    m_saved = saved;
    emit changed();
    return true;
}

void NetworkControl::scan()
{
    if (m_scanning || m_busy)
        return;
    m_scanning = true;
    emit changed();
    run({QStringLiteral("scan")}, QByteArray(), [this](int code, const QByteArray &out, const QString &err) {
        m_scanning = false;
        if (code == 0) {
            QVariantList networks;
            for (const QJsonValue &value : QJsonDocument::fromJson(out).array()) {
                const QJsonObject network = value.toObject();
                const QString ssid = network.value(QStringLiteral("ssid")).toString();
                if (!isSsid(ssid))
                    continue;
                networks.append(QVariantMap{
                    {QStringLiteral("ssid"), ssid},
                    {QStringLiteral("name"), network.value(QStringLiteral("name")).toString()},
                    {QStringLiteral("signal"), network.value(QStringLiteral("signal")).toInt(-100)},
                    {QStringLiteral("security"), network.value(QStringLiteral("security")).toString()},
                    {QStringLiteral("saved"), network.value(QStringLiteral("saved")).toBool()},
                    {QStringLiteral("current"), network.value(QStringLiteral("current")).toBool()}});
            }
            m_networks = networks;
        } else {
            m_networks.clear();
            qWarning("mun-shell: network: scan: status %d: %s", code, qPrintable(err));
        }
        emit changed();
        refresh();
    });
}

void NetworkControl::request(const QString &what, const QStringList &words, const QByteArray &input)
{
    if (m_busy)
        return;
    m_busy = true;
    m_lastCode = 0;
    m_lastError.clear();
    emit changed();
    run(words, input, [this, what](int code, const QByteArray &, const QString &err) {
        m_busy = false;
        const bool ok = code == 0;
        if (!ok) {
            m_lastCode = code;
            m_lastError = err.isEmpty() ? QStringLiteral("mun-network %1 exited with status %2").arg(what).arg(code) : err;
        }
        emit changed();
        emit finished(ok, what, code);
        refresh();
    });
}

void NetworkControl::join(const QString &ssid, const QString &passphrase)
{
    if (!isSsid(ssid))
        return;
    QJsonObject body{{QStringLiteral("ssid"), ssid}};
    if (!passphrase.isEmpty())
        body.insert(QStringLiteral("passphrase"), passphrase);
    request(QStringLiteral("join"), {QStringLiteral("connect")}, QJsonDocument(body).toJson(QJsonDocument::Compact));
}

void NetworkControl::forget(const QString &ssid)
{
    if (!isSsid(ssid))
        return;
    request(QStringLiteral("forget"), {QStringLiteral("forget")},
            QJsonDocument(QJsonObject{{QStringLiteral("ssid"), ssid}}).toJson(QJsonDocument::Compact));
}

void NetworkControl::setOn(bool on)
{
    request(QStringLiteral("wifi"), {QStringLiteral("wifi"), on ? QStringLiteral("on") : QStringLiteral("off")}, QByteArray());
}

void NetworkControl::setInternet(bool on)
{
    request(QStringLiteral("internet"),
            {QStringLiteral("internet"), on ? QStringLiteral("on") : QStringLiteral("off")}, QByteArray());
}

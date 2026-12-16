#include "timecontrol.h"

#include <QFile>
#include <QProcess>
#include <QRegularExpression>

#include <algorithm>
#include <ctime>

namespace {
// Installed by deploy/stage.sh; the sudoers rule names this exact path.
const QString kTimeHelper = QStringLiteral("/usr/local/libexec/mun-time");
// tzdata's tables of zones, the newer first: TAB-separated, the zone's name
// in the third column.
const QStringList kZoneTables{QStringLiteral("/usr/share/zoneinfo/zone1970.tab"),
                              QStringLiteral("/usr/share/zoneinfo/zone.tab")};
// What a zone's name may be (deploy/mun-time checks it again).
const QRegularExpression kZoneName(QStringLiteral("^[A-Za-z0-9_+-]+(/[A-Za-z0-9_+-]+)*$"));
}

TimeControl::TimeControl(QObject *parent) : QObject(parent)
{
    loadZones();
    m_watch.setInterval(5000);
    connect(&m_watch, &QTimer::timeout, this, &TimeControl::refresh);
    refresh();
}

void TimeControl::loadZones()
{
    for (const QString &path : kZoneTables) {
        QFile table(path);
        if (!table.open(QIODevice::ReadOnly | QIODevice::Text))
            continue;
        while (!table.atEnd()) {
            const QString line = QString::fromUtf8(table.readLine()).trimmed();
            if (line.isEmpty() || line.startsWith(QLatin1Char('#')))
                continue;
            const QStringList columns = line.split(QLatin1Char('\t'));
            const QString zone = columns.value(2);
            if (!kZoneName.match(zone).hasMatch() || !zone.contains(QLatin1Char('/')))
                continue;
            const QString region = zone.section(QLatin1Char('/'), 0, 0);
            QVariantList &list = m_zones[region];
            const bool known = std::any_of(list.cbegin(), list.cend(),
                                           [&](const QVariant &v) { return v.toMap().value("zone") == zone; });
            if (!known) {
                QString name = zone.section(QLatin1Char('/'), 1);
                name.replace(QLatin1Char('_'), QLatin1Char(' ')).replace(QLatin1Char('/'), QStringLiteral(" · "));
                list.append(QVariantMap{{"zone", zone}, {"name", name}});
            }
        }
        if (!m_zones.isEmpty())
            break;
    }
    for (auto it = m_zones.begin(); it != m_zones.end(); ++it) {
        std::sort(it->begin(), it->end(), [](const QVariant &a, const QVariant &b) {
            return QString::localeAwareCompare(a.toMap().value("name").toString(), b.toMap().value("name").toString()) < 0;
        });
    }
    m_regions = m_zones.keys();
    std::sort(m_regions.begin(), m_regions.end());
    m_regions.append(QStringLiteral("UTC"));
}

QStringList TimeControl::regions() const
{
    return m_regions;
}

QVariantList TimeControl::zonesIn(const QString &region) const
{
    if (region == QLatin1String("UTC"))
        return {QVariantMap{{"zone", QStringLiteral("UTC")}, {"name", QStringLiteral("UTC")}}};
    return m_zones.value(region);
}

void TimeControl::setWatching(bool watching)
{
    if (watching) {
        refresh();
        m_watch.start();
    } else {
        m_watch.stop();
    }
}

void TimeControl::refresh()
{
    if (m_reading)
        return;
    m_reading = true;
    auto *process = new QProcess(this);
    process->setProgram(QStringLiteral("timedatectl"));
    process->setArguments({QStringLiteral("show"), QStringLiteral("-p"), QStringLiteral("Timezone"), QStringLiteral("-p"),
                           QStringLiteral("NTP"), QStringLiteral("-p"), QStringLiteral("CanNTP"), QStringLiteral("-p"),
                           QStringLiteral("NTPSynchronized")});
    connect(process, &QProcess::finished, this, [this, process](int code, QProcess::ExitStatus status) {
        m_reading = false;
        const bool ok = status == QProcess::NormalExit && code == 0;
        QHash<QString, QString> values;
        for (const QString &line : QString::fromUtf8(process->readAllStandardOutput()).split(QLatin1Char('\n')))
            values.insert(line.section(QLatin1Char('='), 0, 0), line.section(QLatin1Char('='), 1));
        process->deleteLater();
        const QString zone = values.value(QStringLiteral("Timezone"));
        const bool automatic = values.value(QStringLiteral("NTP")) == QLatin1String("yes");
        const bool canAutomatic = values.value(QStringLiteral("CanNTP")) == QLatin1String("yes");
        const bool synchronized = values.value(QStringLiteral("NTPSynchronized")) == QLatin1String("yes");
        const QString shownZone = ok && !zone.isEmpty() ? zone : QStringLiteral("UTC");
        if (ok == m_available && shownZone == m_zone && automatic == m_automatic && canAutomatic == m_canAutomatic
                && synchronized == m_synchronized)
            return;
        m_available = ok;
        m_zone = shownZone;
        m_automatic = automatic;
        m_canAutomatic = canAutomatic;
        m_synchronized = synchronized;
        emit changed();
    });
    connect(process, &QProcess::errorOccurred, this, [this, process](QProcess::ProcessError error) {
        // FailedToStart only: no finished() follows it.
        if (error != QProcess::FailedToStart)
            return;
        m_reading = false;
        if (m_available) {
            m_available = false;
            emit changed();
        }
        process->deleteLater();
    });
    process->start();
}

void TimeControl::setZone(const QString &zone)
{
    if (!kZoneName.match(zone).hasMatch() || zone.size() > 64)
        return;
    request({QStringLiteral("zone"), zone}, QStringLiteral("zone"));
}

void TimeControl::setAutomatic(bool on)
{
    request({QStringLiteral("automatic"), on ? QStringLiteral("on") : QStringLiteral("off")}, QStringLiteral("automatic"));
}

void TimeControl::setTime(const QString &localTime)
{
    static const QRegularExpression format(QStringLiteral("^\\d{4}-\\d{2}-\\d{2}T\\d{2}:\\d{2}$"));
    if (!format.match(localTime).hasMatch())
        return;
    request({QStringLiteral("set"), localTime}, QStringLiteral("time"));
}

void TimeControl::request(const QStringList &arguments, const QString &what)
{
    if (m_busy)
        return;
    m_busy = true;
    m_lastError.clear();
    emit changed();
    auto *process = new QProcess(this);
    process->setProgram(QStringLiteral("sudo"));
    // -n: never prompt; a missing rule fails at once instead of waiting.
    process->setArguments(QStringList{QStringLiteral("-n"), kTimeHelper} + arguments);
    process->setProcessChannelMode(QProcess::MergedChannels);
    const QString zone = what == QLatin1String("zone") ? arguments.value(1) : QString();
    connect(process, &QProcess::finished, this, [this, process, what, zone](int code, QProcess::ExitStatus status) {
        const bool ok = status == QProcess::NormalExit && code == 0;
        if (!ok)
            m_lastError = QStringLiteral("mun-time %1 exited with status %2: %3")
                              .arg(what).arg(code).arg(QString::fromUtf8(process->readAll()).trimmed());
        process->deleteLater();
        m_busy = false;
        if (ok && !zone.isEmpty()) {
            // This process's local time follows the zone at once: glibc reads
            // /etc/localtime again only when TZ changes.
            qputenv("TZ", (QLatin1Char(':') + zone).toUtf8());
            tzset();
            m_zone = zone;
            emit zoneApplied();
        }
        emit changed();
        emit finished(ok, what);
        refresh();
    });
    connect(process, &QProcess::errorOccurred, this, [this, process, what](QProcess::ProcessError error) {
        if (error != QProcess::FailedToStart)
            return;
        m_lastError = QStringLiteral("could not run sudo: %1").arg(process->errorString());
        m_busy = false;
        process->deleteLater();
        emit changed();
        emit finished(false, what);
    });
    process->start();
}

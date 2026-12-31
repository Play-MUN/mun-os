#include "shellsettings.h"

#include "displaymode.h"

#include <QCoreApplication>
#include <QList>
#include <QStandardPaths>
#include <QStringList>
#include <QTimer>

namespace {

const QString kLanguageKey = QStringLiteral("interface/language");
const QString kClockKey = QStringLiteral("interface/clock");
const QString kSafeAreaKey = QStringLiteral("display/safe-area");
const QString kAutoOffKey = QStringLiteral("power/auto-off-hours");
const QString kSoundsKey = QStringLiteral("audio/system-sounds");
const QString kShapeKey = QStringLiteral("shape/mode");
const QString kMotionKey = QStringLiteral("display/reduce-motion");
const QString kGameSoundsKey = QStringLiteral("audio/game-sounds");
const QString kWelcomedKey = QStringLiteral("interface/welcomed");
const QString kLastTitleKey = QStringLiteral("home/last-title");
const QString kLastVersionKey = QStringLiteral("home/last-version");
const QString kLastEditionKey = QStringLiteral("home/last-edition");
const QString kLastWhereKey = QStringLiteral("home/last-where");
// Which card, when that is a whole card: a file written before it was kept
// does not say, and no card is taken for that one.
const QString kLastSerialKey = QStringLiteral("home/last-serial");
const QString kLastStorageKey = QStringLiteral("home/last-storage");
// Where a game was before `last-where`: written only for a game of the
// library, and only with its edition. Read for a file written then, and
// removed when the next game is kept.
const QString kLastKeyKey = QStringLiteral("home/last-key");
const QString kLastSessionKey = QStringLiteral("home/last-session");
constexpr int kTitleMax = 200, kFieldMax = 512;

const QStringList kLanguages{QStringLiteral("en"), QStringLiteral("es")};
const QStringList kClockFormats{QStringLiteral("24h"), QStringLiteral("12h")};
const QStringList kOnOff{QStringLiteral("on"), QStringLiteral("off")};
const QStringList kOffOn{QStringLiteral("off"), QStringLiteral("on")};
const QStringList kShapeModes{QStringLiteral("full"), QStringLiteral("colours"), QStringLiteral("off")};
const QList<int> kSafeAreas{100, 97, 94, 91};
const QList<int> kAutoOffHours{0, 1, 2, 3, 6};
// Two hours unless the player chose otherwise: long enough for a session with breaks.
constexpr int kAutoOffDefault = 2;

// Long enough for the scene to fade out before the display goes dark.
constexpr int kRestartDelayMs = 600;

// One line of text of at most `limit` characters, or "": a file anyone may
// have written is not shown or sent on as it comes.
QString readLine(const QSettings &file, const QString &key, int limit)
{
    const QString text = file.value(key).toString().trimmed();
    if (text.size() > limit)
        return {};
    for (const QChar c : text)
        if (c.category() == QChar::Other_Control)
            return {};
    return text;
}

QVariantMap readLastGame(const QSettings &file)
{
    const QString title = readLine(file, kLastTitleKey, kTitleMax);
    if (title.isEmpty())
        return {};
    const QString edition = readLine(file, kLastEditionKey, kFieldMax);
    QString where = readLine(file, kLastWhereKey, kFieldMax);
    if (!file.contains(kLastWhereKey) && !edition.isEmpty())
        where = readLine(file, kLastKeyKey, kFieldMax).isEmpty() ? QStringLiteral("card") : QStringLiteral("console");
    if (where != QLatin1String("console") && where != QLatin1String("card"))
        where.clear();
    const QString serial = where == QLatin1String("card") ? readLine(file, kLastSerialKey, kFieldMax) : QString();
    QString storage = readLine(file, kLastStorageKey, kFieldMax);
    if (storage != QLatin1String("console") && storage != QLatin1String("removable"))
        storage.clear();
    return {{QStringLiteral("title"), title},
            {QStringLiteral("version"), readLine(file, kLastVersionKey, kFieldMax)},
            {QStringLiteral("edition"), edition},
            {QStringLiteral("where"), where},
            {QStringLiteral("serial"), serial},
            {QStringLiteral("storage"), storage}};
}

QString readChoice(const QSettings &file, const QString &key, const QStringList &allowed)
{
    const QString value = file.value(key).toString();
    return allowed.contains(value) ? value : allowed.first();
}

int readNumber(const QSettings &file, const QString &key, const QList<int> &allowed, int fallback)
{
    bool ok = false;
    const int value = file.value(key).toString().toInt(&ok);
    return ok && allowed.contains(value) ? value : fallback;
}

} // namespace

QString ShellSettings::filePath()
{
    // systemd sets STATE_DIRECTORY from StateDirectory= (a colon-separated
    // list when there are several; the unit names one).
    QString directory = qEnvironmentVariable("STATE_DIRECTORY").section(QLatin1Char(':'), 0, 0);
    if (directory.isEmpty())
        directory = QStandardPaths::writableLocation(QStandardPaths::AppConfigLocation);
    return directory + QStringLiteral("/settings.ini");
}

bool ShellSettings::systemSoundsIn(const QSettings &file)
{
    return readChoice(file, kSoundsKey, kOnOff) == kOnOff.first();
}

ShellSettings::ShellSettings(QObject *parent)
    : QObject(parent), m_file(std::make_unique<QSettings>(filePath(), QSettings::IniFormat))
{
    m_resolutionOnTrial = display::plan().trial;
    m_language = readChoice(*m_file, kLanguageKey, kLanguages);
    m_clockFormat = readChoice(*m_file, kClockKey, kClockFormats);
    m_safeArea = readNumber(*m_file, kSafeAreaKey, kSafeAreas, 100);
    m_systemSounds = systemSoundsIn(*m_file);
    m_autoPowerOffHours = readNumber(*m_file, kAutoOffKey, kAutoOffHours, kAutoOffDefault);
    m_shapeMode = readChoice(*m_file, kShapeKey, kShapeModes);
    m_reduceMotion = readChoice(*m_file, kMotionKey, kOffOn) == QLatin1String("on");
    m_gameSounds = readChoice(*m_file, kGameSoundsKey, kOnOff) == kOnOff.first();
    m_welcomed = readChoice(*m_file, kWelcomedKey, kOffOn) == QLatin1String("on");
    m_lastGame = readLastGame(*m_file);
    m_lastSession = readLine(*m_file, kLastSessionKey, kFieldMax);
    if (m_file->status() == QSettings::FormatError)
        m_lastError = QStringLiteral("%1 is not a valid settings file; the defaults apply").arg(path());
}

ShellSettings::~ShellSettings() = default;

QString ShellSettings::path() const
{
    return m_file->fileName();
}

void ShellSettings::setLanguage(const QString &language)
{
    if (!kLanguages.contains(language) || language == m_language)
        return;
    m_language = language;
    store(kLanguageKey, language);
}

void ShellSettings::setClockFormat(const QString &format)
{
    if (!kClockFormats.contains(format) || format == m_clockFormat)
        return;
    m_clockFormat = format;
    store(kClockKey, format);
}

void ShellSettings::setSafeArea(int percent)
{
    if (!kSafeAreas.contains(percent) || percent == m_safeArea)
        return;
    m_safeArea = percent;
    store(kSafeAreaKey, percent);
}

void ShellSettings::setSystemSounds(bool on)
{
    if (on == m_systemSounds)
        return;
    m_systemSounds = on;
    store(kSoundsKey, on ? kOnOff.first() : kOnOff.last());
}

void ShellSettings::setShapeMode(const QString &mode)
{
    if (!kShapeModes.contains(mode) || mode == m_shapeMode)
        return;
    m_shapeMode = mode;
    store(kShapeKey, mode);
}

void ShellSettings::setReduceMotion(bool on)
{
    if (on == m_reduceMotion)
        return;
    m_reduceMotion = on;
    store(kMotionKey, on ? QStringLiteral("on") : QStringLiteral("off"));
}

void ShellSettings::setWelcomed(bool done)
{
    if (done == m_welcomed)
        return;
    m_welcomed = done;
    store(kWelcomedKey, done ? QStringLiteral("on") : QStringLiteral("off"));
}

void ShellSettings::setGameSounds(bool on)
{
    if (on == m_gameSounds)
        return;
    m_gameSounds = on;
    store(kGameSoundsKey, on ? kOnOff.first() : kOnOff.last());
}

void ShellSettings::setAutoPowerOffHours(int hours)
{
    if (!kAutoOffHours.contains(hours) || hours == m_autoPowerOffHours)
        return;
    m_autoPowerOffHours = hours;
    store(kAutoOffKey, hours);
}

QString ShellSettings::activeResolution() const
{
    return display::plan().active;
}

QStringList ShellSettings::resolutions() const
{
    return display::plan().offered;
}

QString ShellSettings::nativeResolution() const
{
    return display::plan().preferred;
}

QString ShellSettings::activeRate() const
{
    return display::plan().currentRate;
}

QStringList ShellSettings::refreshRates() const
{
    return display::plan().rates;
}

QString ShellSettings::currentResolution() const
{
    return display::plan().currentSize;
}

void ShellSettings::changeRate(const QString &milliHz)
{
    const display::Plan &plan = display::plan();
    if (m_restarting || plan.currentSize.isEmpty() || !plan.rates.contains(milliHz))
        return;
    if (milliHz == plan.currentRate && !m_resolutionOnTrial)
        return;
    if (milliHz == plan.currentRate) {
        keepResolution();
        return;
    }
    // A rate belongs to a size: under Automatic it fixes the size in use.
    m_file->setValue(display::kTrialKey, plan.currentSize + QLatin1Char('@') + milliHz);
    sync();
    if (m_lastError.isEmpty())
        restart(QStringLiteral("resolution"));
}

QString ShellSettings::colourRange() const
{
    return display::plan().range;
}

void ShellSettings::changeColourRange(const QString &range)
{
    static const QStringList ranges{QStringLiteral("auto"), QStringLiteral("full"), QStringLiteral("limited")};
    if (m_restarting || !ranges.contains(range) || range == display::plan().range)
        return;
    if (range == ranges.first())
        m_file->remove(display::kRangeKey);
    else
        m_file->setValue(display::kRangeKey, range);
    sync();
    // A choice that was not written would not survive the restart.
    if (m_lastError.isEmpty())
        restart(QStringLiteral("range"));
}

QString ShellSettings::resume() const
{
    return display::plan().resume;
}

void ShellSettings::changeResolution(const QString &resolution)
{
    const display::Plan &plan = display::plan();
    if (m_restarting || (resolution == plan.active && !m_resolutionOnTrial))
        return;
    if (resolution == plan.active) {
        keepResolution();
        return;
    }
    if (resolution == QStringLiteral("auto"))
        m_file->remove(display::kResolutionKey);
    else if (plan.offered.contains(resolution))
        m_file->setValue(display::kTrialKey, resolution);
    else
        return;
    sync();
    // A choice that was not written would not survive the restart.
    if (m_lastError.isEmpty())
        restart(QStringLiteral("resolution"));
}

void ShellSettings::keepResolution()
{
    if (!m_resolutionOnTrial)
        return;
    m_resolutionOnTrial = false;
    const display::Plan &plan = display::plan();
    store(display::kResolutionKey, plan.rate.isEmpty() ? plan.active : plan.active + QLatin1Char('@') + plan.rate);
}

void ShellSettings::revertResolution()
{
    // The trial was taken out of the file when this start began.
    if (m_resolutionOnTrial && !m_restarting)
        restart(QStringLiteral("resolution"));
}

void ShellSettings::resetKeepingLanguage()
{
    m_clockFormat = kClockFormats.first();
    m_safeArea = 100;
    m_autoPowerOffHours = kAutoOffDefault;
    m_systemSounds = true;
    m_shapeMode = kShapeModes.first();
    m_reduceMotion = false;
    m_gameSounds = true;
    m_resolutionOnTrial = false;
    m_file->remove(kClockKey);
    m_file->remove(kSafeAreaKey);
    m_file->remove(kAutoOffKey);
    m_file->remove(kSoundsKey);
    m_file->remove(kShapeKey);
    m_file->remove(kMotionKey);
    m_file->remove(kGameSoundsKey);
    m_file->remove(display::kResolutionKey);
    m_file->remove(display::kRangeKey);
    sync();
    emit changed();
    const display::Plan &plan = display::plan();
    if ((plan.active != QStringLiteral("auto") || plan.range != QStringLiteral("auto")) && m_lastError.isEmpty())
        restart(QStringLiteral("reset"));
}

void ShellSettings::restart(const QString &resume)
{
    display::setResume(resume);
    m_restarting = true;
    emit changed();
    QTimer::singleShot(kRestartDelayMs, qApp, [] { QCoreApplication::exit(display::kRestartStatus); });
}

void ShellSettings::rememberGame(const QVariantMap &game, const QString &session)
{
    const auto field = [&game](const char *name) { return game.value(QLatin1String(name)).toString().left(kFieldMax); };
    const QString name = game.value(QStringLiteral("title")).toString().trimmed();
    if (name.isEmpty() || name.size() > kTitleMax)
        return;
    m_lastSession = session.left(kFieldMax);
    m_file->setValue(kLastSessionKey, m_lastSession);
    m_file->setValue(kLastTitleKey, name);
    m_file->setValue(kLastVersionKey, field("version"));
    m_file->setValue(kLastEditionKey, field("edition"));
    const QString where = field("where");
    const bool card = where == QLatin1String("card");
    m_file->setValue(kLastWhereKey, card || where == QLatin1String("console") ? where : QString());
    m_file->setValue(kLastSerialKey, card ? field("serial") : QString());
    m_file->setValue(kLastStorageKey, field("storage"));
    m_file->remove(kLastKeyKey);
    // Read back as it will be read next time: one rule for what is kept.
    const QVariantMap kept = readLastGame(*m_file);
    sync();
    if (kept == m_lastGame)
        return;
    m_lastGame = kept;
    emit changed();
}

void ShellSettings::store(const QString &key, const QVariant &value)
{
    m_file->setValue(key, value);
    sync();
    emit changed();
}

void ShellSettings::sync()
{
    // status() keeps the first error for as long as the object lives, and
    // nothing clears it: after one failed write every later one would look
    // failed, and a choice that needs a restart would be refused until the
    // shell started again. An object that has reported an error is replaced
    // by a new one on the same file, which reports this write's own outcome.
    // The values not written yet are Qt's per file, not per object, and the
    // new object is made before the old one goes, so none is lost.
    if (m_file->status() != QSettings::NoError)
        m_file = std::make_unique<QSettings>(m_file->fileName(), QSettings::IniFormat);
    m_file->sync();
    // A format error found when reading is repaired by this write, so only
    // a failure to write counts now.
    const QString error = m_file->status() == QSettings::AccessError
                              ? QStringLiteral("could not write %1; the choice lasts until the shell restarts").arg(path())
                              : QString();
    if (error != m_lastError) {
        m_lastError = error;
        emit lastErrorChanged();
    }
}

// ShellSettings keeps the player's choices across restarts and reboots: the
// interface language, the clock format, the resolution, the colour range,
// the safe area, the
// interface sounds, the automatic power off and how a Game Card's MUN Shape
// is shown. They live in an INI file in the service's state directory
// ($STATE_DIRECTORY, /var/lib/mun-shell in the image); outside systemd, in the
// user's configuration directory. Nothing else is stored: games and saves
// live on their Game Cards.
//
// The file is input like any other: an unknown or malformed value reads as
// its default, and a choice outside the allowed set is refused. Every change
// is written at once (QSettings writes a temporary file and renames it over
// the old one); a write that fails keeps the choice for this session and
// reports it in `lastError`. GUI thread only.
//
// The resolution and the colour range apply from the next start
// (displaymode.h): choosing one restarts the shell, and a new mode stays only
// if the player keeps it.
#pragma once

#include <QObject>
#include <QSettings>
#include <QString>
#include <QStringList>
#include <QVariantMap>
#include <QtQml/qqmlregistration.h>

#include <memory>

class ShellSettings : public QObject {
    Q_OBJECT
    QML_ELEMENT
    QML_SINGLETON

    // "en" (the default) or "es".
    Q_PROPERTY(QString language READ language WRITE setLanguage NOTIFY changed)
    // "24h" (the default) or "12h".
    Q_PROPERTY(QString clockFormat READ clockFormat WRITE setClockFormat NOTIFY changed)
    // Percentage of the screen the interface uses: 100 (the default), 97, 94 or 91.
    Q_PROPERTY(int safeArea READ safeArea WRITE setSafeArea NOTIFY changed)
    // The sounds of moving, entering and going back on the menus: on (the
    // default) or off.
    Q_PROPERTY(bool systemSounds READ systemSounds WRITE setSystemSounds NOTIFY changed)
    // MUN Shape (docs/shape.md): "full" (the default), "colours" (the game's
    // colours only, no images or sounds) or "off" (MUN's look alone).
    Q_PROPERTY(QString shapeMode READ shapeMode WRITE setShapeMode NOTIFY changed)
    // Reduce motion: identities change at once instead of fading (and, from
    // the worlds of later increments, still worlds). Off by default.
    Q_PROPERTY(bool reduceMotion READ reduceMotion WRITE setReduceMotion NOTIFY changed)
    // A game's own sounds on the menus: on (the default) or off. "System
    // sounds" off silences them too.
    Q_PROPERTY(bool gameSounds READ gameSounds WRITE setGameSounds NOTIFY changed)
    // The welcome has been taken through (qml/stage/Welcome.qml): false at the
    // console's first start and after a console reset, which removes this
    // file; not a preference, so Settings' reset keeps it.
    Q_PROPERTY(bool welcomed READ welcomed WRITE setWelcomed NOTIFY changed)
    // The last game that got to start, for Home: { title, version, edition,
    // key } (edition and key empty for a medium that is itself the game),
    // or empty when there is none. Not a setting: it is kept in the same
    // file so that it goes with it when the console is reset.
    Q_PROPERTY(QVariantMap lastGame READ lastGame NOTIFY changed)
    // Hours without input on the console's menus before it turns itself off:
    // 0 (never), 1 (the default), 3 or 6. A game in progress does not count.
    Q_PROPERTY(int autoPowerOffHours READ autoPowerOffHours WRITE setAutoPowerOffHours NOTIFY changed)
    // The resolution this start asked for: "auto" (the display's own mode)
    // or a mode, "2560x1440"; the modes the display offers, smallest first
    // (none: the resolution cannot be chosen here); the display's own mode.
    Q_PROPERTY(QString activeResolution READ activeResolution CONSTANT)
    Q_PROPERTY(QStringList resolutions READ resolutions CONSTANT)
    Q_PROPERTY(QString nativeResolution READ nativeResolution CONSTANT)
    // The refresh rate in use and the ones offered at the size in use, in
    // millihertz ("60000", "59940"); empty when the display says nothing.
    Q_PROPERTY(QString activeRate READ activeRate CONSTANT)
    Q_PROPERTY(QStringList refreshRates READ refreshRates CONSTANT)
    // The size in use, the player's or Automatic's ("1920x1080").
    Q_PROPERTY(QString currentResolution READ currentResolution CONSTANT)
    // The active resolution is new and waits for keepResolution().
    Q_PROPERTY(bool resolutionOnTrial READ resolutionOnTrial NOTIFY changed)
    // The colour range this start set: "auto", "full" or "limited".
    Q_PROPERTY(QString colourRange READ colourRange CONSTANT)
    // Where the start before this one asked to return: "resolution" (a
    // change of resolution), "range" (of colour range), "reset" (settings
    // reset) or "".
    Q_PROPERTY(QString resume READ resume CONSTANT)
    // The shell is about to restart; input is over.
    Q_PROPERTY(bool restarting READ restarting NOTIFY changed)
    Q_PROPERTY(QString lastError READ lastError NOTIFY lastErrorChanged)
    Q_PROPERTY(QString path READ path CONSTANT)

public:
    explicit ShellSettings(QObject *parent = nullptr);
    ~ShellSettings() override;

    QString language() const { return m_language; }
    void setLanguage(const QString &language);
    QString clockFormat() const { return m_clockFormat; }
    void setClockFormat(const QString &format);
    int safeArea() const { return m_safeArea; }
    void setSafeArea(int percent);
    bool systemSounds() const { return m_systemSounds; }
    void setSystemSounds(bool on);
    int autoPowerOffHours() const { return m_autoPowerOffHours; }
    void setAutoPowerOffHours(int hours);
    QString shapeMode() const { return m_shapeMode; }
    void setShapeMode(const QString &mode);
    bool reduceMotion() const { return m_reduceMotion; }
    void setReduceMotion(bool on);
    bool gameSounds() const { return m_gameSounds; }
    bool welcomed() const { return m_welcomed; }
    void setWelcomed(bool done);
    QVariantMap lastGame() const { return m_lastGame; }
    // Keeps `title` as the last game; nothing changes for a title that is
    // empty or longer than a title may be. The other fields are cut to
    // what they may hold.
    // `session` is the session that says so: kept with the game, so that
    // the same session is not noted again by a shell started later, when
    // the console may no longer hold the game (sessionNoted()).
    Q_INVOKABLE void rememberGame(const QString &title, const QString &version, const QString &edition, const QString &where,
                                  const QString &storage, const QString &session);
    Q_INVOKABLE bool sessionNoted(const QString &session) const { return !session.isEmpty() && session == m_lastSession; }
    void setGameSounds(bool on);
    QString activeResolution() const;
    QStringList resolutions() const;
    QString nativeResolution() const;
    QString activeRate() const;
    QStringList refreshRates() const;
    QString currentResolution() const;
    bool resolutionOnTrial() const { return m_resolutionOnTrial; }
    QString colourRange() const;
    QString resume() const;
    bool restarting() const { return m_restarting; }
    QString lastError() const { return m_lastError; }
    QString path() const;
    // The settings file, for the display's choice before the application
    // exists (main.cpp).
    static QString filePath();
    // System sounds as `file` has them, read as the instance reads them: for
    // opening the sound device before the application exists (main.cpp).
    static bool systemSoundsIn(const QSettings &file);

    // "auto" is kept at once; a mode is tried. Either restarts the shell.
    Q_INVOKABLE void changeResolution(const QString &resolution);
    // A rate of refreshRates at the size in use, tried as a resolution is.
    Q_INVOKABLE void changeRate(const QString &milliHz);
    // The mode on trial becomes the choice.
    Q_INVOKABLE void keepResolution();
    // Restarts with the choice before the trial.
    Q_INVOKABLE void revertResolution();
    // "auto", "full" or "limited": kept and applied by a restart.
    Q_INVOKABLE void changeColourRange(const QString &range);

    // Back to the defaults, except the language: whoever resets keeps reading
    // the console in theirs. A resolution or a colour range other than
    // "auto" restarts the shell.
    Q_INVOKABLE void resetKeepingLanguage();

signals:
    void changed();
    void lastErrorChanged();

private:
    void store(const QString &key, const QVariant &value);
    void sync();
    void restart(const QString &resume);

    std::unique_ptr<QSettings> m_file;
    QString m_language;
    QString m_clockFormat;
    int m_safeArea = 100;
    bool m_systemSounds = true;
    int m_autoPowerOffHours = 2;   // kAutoOffDefault (shellsettings.cpp)
    QString m_shapeMode;
    bool m_reduceMotion = false;
    bool m_gameSounds = true;
    bool m_welcomed = false;
    QVariantMap m_lastGame;
    QString m_lastSession;   // the session the last game was noted for
    bool m_resolutionOnTrial = false;
    bool m_restarting = false;
    QString m_lastError;
};

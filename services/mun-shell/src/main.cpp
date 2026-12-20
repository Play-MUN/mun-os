// MUN Shell entry point. Platform selection (framebuffer, software
// renderer, evdev input) is decided by the environment the systemd unit sets,
// so the same binary runs under a desktop compositor for development.
#include <QDir>
#include <QFile>
#include <QFont>
#include <QFontDatabase>
#include <QGuiApplication>
#include <QQmlApplicationEngine>
#include <QQmlContext>
#include <QQuickWindow>
#include <QSettings>
#include <QSocketNotifier>
#include <QTimer>

#include "cardclient.h"
#include "displaymode.h"
#include "framewatch.h"
#include "frontdisplay.h"
#include "controllers.h"
#include "gamepads.h"
#include "launchclient.h"
#include "shellsettings.h"
#include "systemsounds.h"
#include "stageimages.h"
#include "systeminfo.h"

#include <algorithm>
#include <chrono>

#include <csignal>
#include <fcntl.h>
#include <unistd.h>

namespace {

// The standby picture the system drew while the console started
// (deploy/mun-standby) stays in the kernel's framebuffer, which the kernel
// shows again whenever no program drives the display, as between the shell
// and a game. Once the shell's own frame is on screen, the framebuffer goes
// back to black, as it was before. The picture is drawn only into a
// framebuffer of its size, 1920x1080 at 32 bits; not where Qt draws into
// the framebuffer itself (linuxfb without DRM).
void clearStandbyPicture()
{
    if (QGuiApplication::platformName() == QLatin1String("linuxfb") && !qEnvironmentVariableIsSet("QT_QPA_FB_DRM"))
        return;
    const int fd = ::open("/dev/fb0", O_WRONLY | O_CLOEXEC);
    if (fd < 0) {
        qWarning("mun-shell: the standby picture stays: cannot open the framebuffer");
        return;
    }
    const std::vector<char> black(size_t(7680) * 1080, 0);
    size_t done = 0;
    while (done < black.size()) {
        const ssize_t n = ::write(fd, black.data() + done, black.size() - done);
        if (n <= 0)
            break;
        done += size_t(n);
    }
    ::close(fd);
    if (done < black.size())
        qWarning("mun-shell: the standby picture stays: the framebuffer took %zu of %zu bytes", done, black.size());
    else
        qInfo("mun-shell: the standby picture is cleared from the framebuffer");
}

// The exit status when the interface cannot be loaded (EX_SOFTWARE): a
// failure the unit restarts and the journal shows. Not 1, which is how Qt's
// framebuffer platform ends after SIGTERM, a clean stop
// (deploy/mun-shell.service).
constexpr int kInterfaceFailedStatus = 70;

// The start-up sequence plays once per boot. The launcher stops and starts
// the shell around every game, and a return from a game must land on Home
// with the session result, never on the splash again. The runtime directory
// outlives those restarts (RuntimeDirectoryPreserve=yes in the unit) and a
// reboot clears it. Without a runtime directory the splash always plays.
bool firstStartThisBoot()
{
    const QString dir = qEnvironmentVariable("XDG_RUNTIME_DIR");
    if (dir.isEmpty())
        return true;
    QFile marker(dir + QStringLiteral("/started"));
    if (marker.exists())
        return false;
    if (marker.open(QIODevice::WriteOnly))
        marker.close();
    return true;
}

// MUN_SHELL_SOUND_WAIT: seconds within which a sound device that is not
// there yet is expected at the start of a boot (a board whose sound card
// comes up after the shell starts sets it in its unit). Unset or 0: none.
std::chrono::milliseconds expectedSoundWait()
{
    bool ok = false;
    const int seconds = qEnvironmentVariableIntValue("MUN_SHELL_SOUND_WAIT", &ok);
    return std::chrono::seconds(ok ? std::clamp(seconds, 0, 60) : 0);
}

// SIGTERM, which the launcher sends as a game starts (systemctl stop), ends
// the shell once what it is playing has faded: cut off mid-way, Play's own
// sound clicked as the game came up. The handler only writes to a pipe; the
// event loop does the rest. A second SIGTERM ends it at once.
int g_termPipe[2] = {-1, -1};
volatile std::sig_atomic_t g_terms = 0;

void onTerm(int)
{
    if (g_terms != 0)
        _exit(0);
    g_terms = 1;
    const char byte = 't';
    const ssize_t written = write(g_termPipe[1], &byte, 1);
    (void)written;
}

// After a change of the display's mode (a resolution, a rate, a colour range,
// or a reset that undid one), for this long a sound device that fails is
// tried again every kExpectRetry instead of every kRetry: the display's link
// retrains, and the device that played a moment before fails once as it
// does (on a board, about 0.6 s after it opened), which cost five seconds of
// silence. Past the window, a device that still fails goes back to kRetry.
constexpr std::chrono::seconds kAfterModeChange{10};

// How long the fade takes: short enough that the game still starts at once.
constexpr std::chrono::milliseconds kStopFade{300};

void fadeOnTerm(SystemSounds &sounds)
{
    if (pipe2(g_termPipe, O_CLOEXEC | O_NONBLOCK) != 0) {
        qWarning("mun-shell: no pipe for SIGTERM; it ends the shell at once");
        return;
    }
    auto *notifier = new QSocketNotifier(g_termPipe[0], QSocketNotifier::Read, qApp);
    QObject::connect(notifier, &QSocketNotifier::activated, qApp, [notifier, &sounds] {
        char byte;
        while (read(g_termPipe[0], &byte, 1) > 0) {
        }
        notifier->setEnabled(false);
        const std::chrono::milliseconds wait = sounds.fadeAll(kStopFade);
        qInfo("mun-shell: asked to stop; %s", wait.count() ? "fading what plays first" : "nothing plays");
        QTimer::singleShot(wait, qApp, [] { QCoreApplication::exit(0); });
    });
    struct sigaction action {};
    action.sa_handler = onTerm;
    sigemptyset(&action.sa_mask);
    action.sa_flags = SA_RESTART;
    sigaction(SIGTERM, &action, nullptr);
}

} // namespace

int main(int argc, char *argv[])
{
    // Before the application exists: they name the settings file outside
    // systemd, and the display mode must be chosen before Qt opens the
    // display (displaymode.h), with the canvas scaled to it.
    // `mun-shell --cap-display`: only the display link's cap, for the system
    // to set before anything is shown (displaymode.h, deploy/mun-standby).
    if (argc == 2 && qstrcmp(argv[1], "--cap-display") == 0)
        return display::capLink();
    QCoreApplication::setApplicationName(QStringLiteral("mun-shell"));
    QCoreApplication::setOrganizationName(QStringLiteral("MUN"));
    // A display driver can come up after the unit starts; without a display
    // the shell exits and systemd starts it again (displaymode.h).
    if (!display::awaitDisplay())
        return display::kNoDisplayStatus;
    bool soundsOn = true;
    {
        QSettings settings(ShellSettings::filePath(), QSettings::IniFormat);
        display::prepare(settings);
        soundsOn = ShellSettings::systemSoundsIn(settings);
    }
    const bool firstStart = firstStartThisBoot();
    // The sounds before the application, so that at the first start of a
    // boot the device plays its silence while the interface loads: the
    // start-up's sound must not be the first thing a display hears
    // (systemsounds.h). QML gets this instance; it outlives the engine.
    SystemSounds sounds(nullptr);
    SystemSounds::provide(&sounds);
    if (soundsOn) {
        if (firstStart) {
            sounds.expectDevice(expectedSoundWait());
            // MUN_SHELL_SOUND_READY: a file the system writes once the
            // expected device is ready (a board's route to HDMI set); until
            // then, within the wait, the device is not opened. Unset: opened
            // as soon as it is there.
            sounds.openAfter(qEnvironmentVariable("MUN_SHELL_SOUND_READY"));
        }
        // A start that follows a change of mode (display::Plan::resume).
        const QString resume = display::plan().resume;
        if (!firstStart && (resume == QLatin1String("resolution") || resume == QLatin1String("range")
                            || resume == QLatin1String("reset")))
            sounds.expectDevice(kAfterModeChange);
        // At every start, not only the first of a boot: the launcher starts
        // the shell again after each game, and the first sound then (the
        // game's result) began a new stream as the interface came up, which
        // an HDMI display took about a second to let through (heard on a
        // board, 2026-11-27). Opened here, the device plays its silence while the
        // interface loads; QML's binding on `awake` keeps it from there.
        sounds.setAwake(true);
    }
    QGuiApplication app(argc, argv);
    app.setApplicationVersion(QStringLiteral(MUN_SHELL_VERSION));
    // After the application: its platform may install a handler of its own,
    // which this one replaces; the platform still restores the console as
    // the application ends.
    fadeOnTerm(sounds);
    // Qt has set the display's mode by now.
    display::reportApplied();

    // Archivo (a variable font: width and weight axes) for everything read and
    // Michroma for the short labels are compiled in, so the interface looks
    // the same wherever it runs. Characters they lack fall back to the
    // system's fonts (the image's fonts-inter).
    for (const QString &font : {QStringLiteral(":/qt/qml/MUN/Shell/fonts/Archivo-Variable.ttf"),
                                QStringLiteral(":/qt/qml/MUN/Shell/fonts/Michroma-Regular.ttf"),
                                // The stage's typeface (qml/stage/Tokens.qml).
                                QStringLiteral(":/qt/qml/MUN/Shell/fonts/Outfit-Variable.ttf")}) {
        if (QFontDatabase::addApplicationFont(font) < 0)
            qWarning("mun-shell: could not load %s", qPrintable(font));
    }
    QFont base(QStringLiteral("Archivo"));
    base.setPixelSize(24);
    app.setFont(base);

    QQmlApplicationEngine engine;
    QObject::connect(&engine, &QQmlApplicationEngine::objectCreationFailed, &app,
                     [] { QCoreApplication::exit(kInterfaceFailedStatus); }, Qt::QueuedConnection);
    // The interface is the stage (qml/stage/Stage.qml): the night sky and the
    // horizon, the navigation arc and its screens, Home, Games and Settings.
    // MUN_SHELL_DESIGN=orbital brings back the interface before it, Home's
    // orbital design (qml/Main.qml), and MUN_SHELL_DESIGN=previous that
    // interface's previous design; both are kept as the references the
    // checks compare with. "stage" asks for the default.
    const QString design = qEnvironmentVariable("MUN_SHELL_DESIGN");
    const bool stage = design != QLatin1String("orbital") && design != QLatin1String("previous");
    const bool orbital = design != QLatin1String("previous");
    SystemInfo::setStart(firstStart, orbital);
    qInfo("mun-shell: design: %s", stage ? "stage" : orbital ? "orbital" : "previous");
    // The engine owns the provider.
    auto *stageImages = new StageImages;
    engine.addImageProvider(QStringLiteral("stage"), stageImages);

    // The stage draws the cover of the medium in the reader through its
    // image provider, which is handed the picture before the interface
    // hears that the card changed (CardClient::setCoverSink). Whatever the
    // design: a scene that shows the stage's screens is given it as well.
    CardClient::setCoverSink([stageImages](const QByteArray &png) { stageImages->setCardCover(png); });
    // Let go before the engine, declared above, takes the provider with it.
    const struct CoverSinkEnd { ~CoverSinkEnd() { CardClient::setCoverSink({}); } } coverSinkEnd;

    // Optional UI iteration path: load QML from a directory instead of the
    // compiled resources. Production deployments leave this unset.
    const QString qmlDir = qEnvironmentVariable("MUN_SHELL_QML_DIR");
    if (!qmlDir.isEmpty() && QDir(qmlDir).exists()) {
        engine.addImportPath(QDir(qmlDir).absolutePath() + QStringLiteral("/.."));
        engine.load(QUrl::fromLocalFile(QDir(qmlDir).absoluteFilePath(QStringLiteral("Main.qml"))));
    } else if (stage) {
        engine.loadFromModule("MUN.Shell", "Stage");
    } else {
        engine.loadFromModule("MUN.Shell", "Main");
    }
    if (engine.rootObjects().isEmpty())
        return kInterfaceFailedStatus;
    // At every start while the system's standby picture may still be in the
    // framebuffer: a start that ended before its first frame left it there.
    if (QFile::exists(QStringLiteral("/run/mun-standby/shown"))) {
        if (auto *window = qobject_cast<QQuickWindow *>(engine.rootObjects().constFirst()))
            QObject::connect(window, &QQuickWindow::frameSwapped, &app, &clearStandbyPicture,
                             Qt::ConnectionType(Qt::QueuedConnection | Qt::SingleShotConnection));
    }
    // Every key the shell receives, the controllers' included, is the
    // player's activity for the front display (src/frontdisplay.h).
    auto *frontDisplay = engine.singletonInstance<FrontDisplay *>("MUN.Shell", "FrontDisplay");
    app.installEventFilter(frontDisplay);
    auto *settings = engine.singletonInstance<ShellSettings *>("MUN.Shell", "ShellSettings");
    // The console's language for the front display's scenes: now, ahead of a
    // dashboard not sent yet, and at every change (src/frontdisplay.h).
    if (frontDisplay && settings) {
        frontDisplay->setLanguage(settings->language());
        QObject::connect(settings, &ShellSettings::changed, frontDisplay,
                         [frontDisplay, settings] { frontDisplay->setLanguage(settings->language()); });
    }
    // The same language goes with every launch, for the game (src/launchclient.h).
    auto *launcher = engine.singletonInstance<LaunchClient *>("MUN.Shell", "LaunchClient");
    if (launcher && settings) {
        launcher->setLanguage(settings->language());
        QObject::connect(settings, &ShellSettings::changed, launcher,
                         [launcher, settings] { launcher->setLanguage(settings->language()); });
    }
    // Gamepads drive the menus as the keyboard does (src/gamepads.h); one
    // that comes or goes sounds, with the interface sounds on. What can drive
    // the console is counted for the stage (src/controllers.h).
    Gamepads gamepads(engine.singletonInstance<FrameWatch *>("MUN.Shell", "FrameWatch"),
                      engine.singletonInstance<Controllers *>("MUN.Shell", "Controllers"));
    QObject::connect(&gamepads, &Gamepads::connected, [settings, &sounds] {
        if (settings && settings->systemSounds())
            sounds.play(QStringLiteral("controller_connect"));
    });
    QObject::connect(&gamepads, &Gamepads::disconnected, [settings, &sounds] {
        if (settings && settings->systemSounds())
            sounds.play(QStringLiteral("controller_disconnect"));
    });
    return app.exec();
}

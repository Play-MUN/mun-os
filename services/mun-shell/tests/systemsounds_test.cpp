// The sound worker and the shell's exit (src/systemsounds.*), with ALSA
// replaced by the stand-ins below, linked instead of libasound. A call the
// test holds stands for a device that keeps the worker in it: a write to a
// device that takes samples and never drains, an open of a device another
// program has, a recovery that waits for a suspended device, and each other
// call the worker makes into the device. The shell leaves without the worker
// (~SystemSounds waits a moment, then lets it go), and the object is
// destroyed. The test then lets that call return. Built with
// AddressSanitizer: a worker that went on to touch the destroyed object
// stops the test with a use after free; and any ALSA call after that call
// returned is counted, sanitizer or not.
//
// A process leaves one worker behind at most (it ends then, as the shell
// does), so each held call runs in a process of its own: this program run
// again with `--held CALL`; run without arguments it runs the other cases
// and then every held call that way.
#include "systemsounds.h"

#include <QCoreApplication>
#include <alsa/asoundlib.h>

#include <QFile>
#include <QProcess>
#include <QTemporaryDir>
#include <QVariantMap>

#include <algorithm>
#include <atomic>
#include <cerrno>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>
#include <chrono>
#include <condition_variable>
#include <cstdio>
#include <mutex>
#include <thread>

using namespace std::chrono_literals;

namespace fake {
// The worker's calls into the device, each of which the test may hold.
enum class Call { None, Open, SetParams, Write, Recover, Delay, Drop, Close };

std::mutex lock;
std::condition_variable changed;
Call holdNext = Call::None;  // the next such call waits for `release`
bool held = false;           // a call is held
bool release = false;
std::atomic<bool> returned{false};     // the held call has returned
std::atomic<int> callsAfterReturn{0};  // ALSA calls made after that
std::atomic<int> writes{0};
std::atomic<int> closes{0};
// A device that fails: the next `failWrites` writes, or every open while
// `failOpens` is set. `opens` counts the attempts and `lastWriteOk` dates
// the last write that went through.
std::atomic<int> failWrites{0};
std::atomic<bool> failOpens{false};
std::atomic<int> opens{0};
std::atomic<unsigned> latency{0};  // what the last snd_pcm_set_params asked for
std::atomic<std::chrono::steady_clock::rep> lastWriteOk{0};
// The loudest sample of each write since `listen` was set: what a fade does.
bool listen = false;
std::vector<int> peaks;
// The worker's own code, held between two calls into the device: the
// journal's line about the next failed write waits until `stallUntil` (set
// by the test, once `stalled` says the worker is there).
bool stallOnFailure = false;
bool stalled = false;
std::chrono::steady_clock::time_point stallUntil{};
// The shell's lines that say it left without the worker.
std::atomic<int> leftWarnings{0};
char device;

void note()
{
    if (returned)
        ++callsAfterReturn;
}

// Holds `call` if it is the one asked for, until the test releases it.
bool hold(Call call)
{
    std::unique_lock guard(lock);
    if (holdNext != call)
        return false;
    holdNext = Call::None;
    held = true;
    changed.notify_all();
    changed.wait(guard, [] { return release; });
    returned = true;
    return true;
}

// The shell's messages, kept out of the output: the sounds are compiled
// into the shell, not into this test, and their absence is said for each.
void message(QtMsgType, const QMessageLogContext &, const QString &text)
{
    if (text.contains(QLatin1String("leaves without it")))
        ++leftWarnings;
    if (!text.contains(QLatin1String("a write failed")))
        return;
    std::unique_lock guard(lock);
    if (!stallOnFailure)
        return;
    stallOnFailure = false;
    stalled = true;
    changed.notify_all();
    changed.wait(guard, [] { return stallUntil != std::chrono::steady_clock::time_point{}; });
    const auto until = stallUntil;
    guard.unlock();
    std::this_thread::sleep_until(until);
}
} // namespace fake

extern "C" {
int snd_pcm_open(snd_pcm_t **pcm, const char *, snd_pcm_stream_t, int)
{
    fake::note();
    ++fake::opens;
    fake::hold(fake::Call::Open);
    if (fake::failOpens)
        return -ENODEV;
    *pcm = reinterpret_cast<snd_pcm_t *>(&fake::device);
    return 0;
}

int snd_pcm_set_params(snd_pcm_t *, snd_pcm_format_t, snd_pcm_access_t, unsigned int, unsigned int, int, unsigned int latency)
{
    fake::latency = latency;
    fake::note();
    fake::hold(fake::Call::SetParams);
    return 0;
}

snd_pcm_sframes_t snd_pcm_writei(snd_pcm_t *, const void *buffer, snd_pcm_uframes_t size)
{
    fake::note();
    if (fake::failWrites > 0) {
        --fake::failWrites;
        return -EIO;
    }
    if (fake::hold(fake::Call::Write))
        return snd_pcm_sframes_t(size);
    std::unique_lock guard(fake::lock);
    ++fake::writes;
    fake::lastWriteOk = std::chrono::steady_clock::now().time_since_epoch().count();
    if (fake::listen) {
        const auto *samples = static_cast<const qint16 *>(buffer);
        int peak = 0;
        for (snd_pcm_uframes_t i = 0; i < size * 2; ++i)
            peak = std::max(peak, std::abs(int(samples[i])));
        fake::peaks.push_back(peak);
    }
    guard.unlock();
    std::this_thread::sleep_for(2ms);  // a device that plays: the write paces the worker
    return snd_pcm_sframes_t(size);
}

int snd_pcm_recover(snd_pcm_t *, int error, int)
{
    fake::note();
    fake::hold(fake::Call::Recover);
    return error;
}

int snd_pcm_drop(snd_pcm_t *)
{
    fake::note();
    fake::hold(fake::Call::Drop);
    return 0;
}

int snd_pcm_delay(snd_pcm_t *, snd_pcm_sframes_t *held)
{
    fake::note();
    fake::hold(fake::Call::Delay);
    *held = 0;
    return 0;
}

int snd_pcm_close(snd_pcm_t *)
{
    fake::note();
    ++fake::closes;
    fake::hold(fake::Call::Close);
    return 0;
}

const char *snd_strerror(int)
{
    return "stand-in error";
}

int snd_lib_error_set_handler(snd_lib_error_handler_t)
{
    return 0;
}
}

namespace {
int passed = 0;
int failed = 0;

void expect(bool ok, const std::string &what)
{
    std::printf("%s: %s\n", ok ? "ok" : "FAILED", what.c_str());
    ok ? ++passed : ++failed;
}

template <typename Ready>
bool waitFor(Ready ready, std::chrono::milliseconds limit)
{
    const auto until = std::chrono::steady_clock::now() + limit;
    while (!ready()) {
        if (std::chrono::steady_clock::now() >= until)
            return false;
        std::this_thread::sleep_for(5ms);
    }
    return true;
}

// A WAV of `seconds` of a loud square wave, PCM 16-bit, 48 kHz, stereo, with
// nothing but its format and its samples: the format the shell plays.
QByteArray squareWave(double seconds)
{
    const quint32 frames = quint32(seconds * 48000);
    QByteArray data;
    for (quint32 i = 0; i < frames; ++i) {
        const qint16 value = (i / 60) % 2 ? 20000 : -20000;
        for (int channel = 0; channel < 2; ++channel)
            data.append(reinterpret_cast<const char *>(&value), 2);
    }
    auto u32 = [](quint32 v) { return QByteArray(reinterpret_cast<const char *>(&v), 4); };
    auto u16 = [](quint16 v) { return QByteArray(reinterpret_cast<const char *>(&v), 2); };
    return "RIFF" + u32(36 + quint32(data.size())) + "WAVE" + "fmt " + u32(16) + u16(1) + u16(2) + u32(48000)
         + u32(48000 * 4) + u16(4) + u16(16) + "data" + u32(quint32(data.size())) + data;
}

double secondsSince(std::chrono::steady_clock::time_point start)
{
    return std::chrono::duration<double>(std::chrono::steady_clock::now() - start).count();
}

void arm(fake::Call call)
{
    std::lock_guard guard(fake::lock);
    fake::holdNext = call;
}

bool isHeld()
{
    std::lock_guard guard(fake::lock);
    return fake::held;
}

// Awake: the device opened and written to.
bool playing(SystemSounds *sounds)
{
    sounds->setAwake(true);
    return waitFor([] { return fake::writes >= 1; }, 5s);
}

// Where the shell, leaving, finds its worker held, and how the worker is
// brought there, each the way the shell meets it.
struct Held {
    const char *name;   // the word after --held
    const char *where;  // the call the worker is held in
    bool atExit;        // held only once the shell stops
    void (*bring)(SystemSounds *sounds);
};

const Held kHeld[] = {
    {"open", "snd_pcm_open", false, [](SystemSounds *sounds) {
         // Awake, the device is opened at once (one another program has).
         arm(fake::Call::Open);
         sounds->setAwake(true);
     }},
    {"set_params", "snd_pcm_set_params", false, [](SystemSounds *sounds) {
         arm(fake::Call::SetParams);
         sounds->setAwake(true);
     }},
    {"write", "snd_pcm_writei", false, [](SystemSounds *sounds) {
         // A device that takes samples and never drains.
         playing(sounds);
         arm(fake::Call::Write);
     }},
    {"recover", "snd_pcm_recover", false, [](SystemSounds *sounds) {
         // A write fails, and its recovery waits (a suspended device).
         playing(sounds);
         arm(fake::Call::Recover);
         fake::failWrites = 1;
     }},
    {"delay", "snd_pcm_delay", false, [](SystemSounds *sounds) {
         // Asked what it holds after the first period written.
         arm(fake::Call::Delay);
         sounds->setAwake(true);
     }},
    {"drop", "snd_pcm_drop", false, [](SystemSounds *sounds) {
         // No longer awake: let go after kIdle (3 s) of silence.
         playing(sounds);
         arm(fake::Call::Drop);
         sounds->setAwake(false);
     }},
    {"close", "snd_pcm_close", true, [](SystemSounds *sounds) {
         // The device let go as the worker ends, the stop asked.
         playing(sounds);
         arm(fake::Call::Close);
     }},
    {"between", "snd_pcm_close, entered past the shell's two seconds", true, [](SystemSounds *sounds) {
         // Between two calls into the device as the moment passes: a write
         // fails, and the worker, out of the device and on its way to close
         // it, is held in its own code (its line in the journal) until half
         // a second past ~SystemSounds' two seconds; the close then holds it.
         playing(sounds);
         arm(fake::Call::Close);
         {
             std::lock_guard guard(fake::lock);
             fake::stallOnFailure = true;
         }
         fake::failWrites = 1;
         const bool there = waitFor([] { std::lock_guard guard(fake::lock); return fake::stalled; }, 5s);
         expect(there, "a write fails, and the worker is held in its own code before it closes the device");
         {
             std::lock_guard guard(fake::lock);
             fake::stallUntil = std::chrono::steady_clock::now() + 2500ms;
         }
         fake::changed.notify_all();
     }},
};

// The shell leaves while a call into the device holds its worker: it waits
// a moment, then goes without it (~SystemSounds gives it 2 s; up to 4 s
// allows for a loaded machine), and the worker, let go once the object is
// destroyed, returns and ends touching nothing of it.
int heldCase(const Held &held)
{
    const std::string where = std::string(" in ") + held.where;
    auto *sounds = new SystemSounds(nullptr);
    held.bring(sounds);
    if (!held.atExit)
        expect(waitFor(isHeld, 10s), "the worker is held" + where);
    // A shell that would wait for ever fails here, at once.
    std::atomic<bool> left{false};
    std::thread watchdog([&left] {
        const auto until = std::chrono::steady_clock::now() + 10s;
        while (!left && std::chrono::steady_clock::now() < until)
            std::this_thread::sleep_for(10ms);
        if (!left) {
            std::printf("FAILED: the shell still waits for its worker after 10 s\n");
            std::fflush(stdout);
            std::_Exit(1);
        }
    });
    const auto start = std::chrono::steady_clock::now();
    delete sounds;
    const double waited = secondsSince(start);
    left = true;
    watchdog.join();
    if (held.atExit)
        expect(isHeld(), "the worker is held" + where + ", the stop asked");
    expect(waited > 1.5 && waited < 4.0, "the shell waits a moment for the worker, then leaves without it");
    expect(fake::leftWarnings == 1, "and says so, once");
    {
        std::lock_guard guard(fake::lock);
        fake::release = true;
    }
    fake::changed.notify_all();
    expect(waitFor([] { return fake::returned.load(); }, 2s), "the held call returns after the object is gone");
    std::this_thread::sleep_for(500ms);  // time for a worker that went on to show it
    expect(fake::callsAfterReturn == 0, "after that call the worker calls nothing more and touches nothing");
    std::printf("held%s: %d passed, %d failed\n", where.c_str(), passed, failed);
    return failed ? 1 : 0;
}
} // namespace

int main(int argc, char **argv)
{
    qInstallMessageHandler(fake::message);
    QCoreApplication app(argc, argv);
    const QStringList arguments = app.arguments();
    if (arguments.size() == 3 && arguments[1] == QLatin1String("--held")) {
        for (const Held &held : kHeld)
            if (arguments[2] == QLatin1String(held.name))
                return heldCase(held);
        std::fprintf(stderr, "no held call named %s\n", qPrintable(arguments[2]));
        return 2;
    }

    {
        // An exit with a device that plays: the worker ends and is waited for.
        auto *sounds = new SystemSounds(nullptr);
        sounds->setAwake(true);
        expect(waitFor([] { return fake::writes >= 3; }, 5s), "awake, the worker writes to the device");
        const int closes = fake::closes;
        const auto start = std::chrono::steady_clock::now();
        delete sounds;
        expect(secondsSince(start) < 1.0, "the shell leaves at once, with its worker");
        expect(fake::closes == closes + 1 && fake::leftWarnings == 0,
               "the worker lets the device go as it ends, and the shell leaves nothing behind");
    }

    {
        // Asked to stop while a sound plays (the shell, as a game starts):
        // everything fades to silence over the length asked for instead of
        // being cut, and the caller is told how long to wait.
        fake::writes = 0;
        QTemporaryDir dir;
        QVariantMap files;
        for (const char *name : {"move", "enter", "back"}) {
            QFile file(dir.filePath(QString::fromLatin1(name) + QStringLiteral(".wav")));
            file.open(QIODevice::WriteOnly);
            file.write(squareWave(0.9));
            file.close();
            files.insert(QString::fromLatin1(name), file.fileName());
        }
        auto *sounds = new SystemSounds(nullptr);
        sounds->useGameSounds(files);
        sounds->setGameSounds(true);
        sounds->setAwake(true);
        expect(waitFor([] { return fake::writes >= 3; }, 5s), "awake, the worker writes before any sound");
        expect(sounds->fadeAll(300ms).count() == 0, "nothing playing: stopping waits for nothing");
        sounds->play(QStringLiteral("move"));
        expect(waitFor([] { return fake::writes >= 8; }, 5s), "a sound plays");
        std::this_thread::sleep_for(60ms);
        {
            std::lock_guard guard(fake::lock);
            fake::peaks.clear();
            fake::listen = true;
        }
        const auto wait = sounds->fadeAll(300ms);
        expect(wait >= 300ms && wait <= 400ms, "playing: the caller waits for the fade and what the device holds");
        std::this_thread::sleep_for(wait + 150ms);
        std::vector<int> peaks;
        {
            std::lock_guard guard(fake::lock);
            fake::listen = false;
            peaks = fake::peaks;
        }
        // Writes are 10 ms each: the first few still loud, falling, and
        // silence (the worker's noise of at most 2) from 300 ms on.
        const size_t fadeWrites = 30;
        bool falls = peaks.size() > fadeWrites + 3 && peaks[0] > 8000;
        for (size_t i = 1; falls && i < fadeWrites; ++i)
            falls = peaks[i] <= peaks[i - 1] + 50;
        bool silentAfter = peaks.size() > fadeWrites + 3;
        for (size_t i = fadeWrites + 1; silentAfter && i < peaks.size(); ++i)
            silentAfter = peaks[i] <= 2;
        expect(falls, "the sound falls away, write after write, instead of stopping at once");
        expect(silentAfter, "and is silent once the fade is over, well before its own end");
        expect(peaks.size() > 12 && peaks[10] > 2000, "a tenth of a second in, it is still heard: no cut");
        delete sounds;
    }

    {
        // A device that fails once as the display's link retrains, after a
        // change of mode: within the window it is opened again after
        // kExpectRetry, not after kRetry, and plays well before kRetry.
        fake::writes = 0;
        auto *sounds = new SystemSounds(nullptr);
        sounds->expectDevice(10s);
        sounds->setAwake(true);
        expect(waitFor([] { return fake::writes >= 5; }, 5s), "after a change of mode, the device plays");
        const auto failedAt = std::chrono::steady_clock::now();
        fake::failWrites = 2;   // fails, is opened afresh, fails again: given up for a while
        expect(waitFor([] { return fake::failWrites == 0; }, 2s), "it fails twice in a row");
        const bool back = waitFor([failedAt] {
            return fake::lastWriteOk.load() > failedAt.time_since_epoch().count() + std::chrono::nanoseconds(10ms).count();
        }, 3s);
        expect(back && secondsSince(failedAt) < 1.5, "within the window it plays again in well under kRetry (5 s)");
        delete sounds;
    }

    {
        // A device that keeps failing: tried every kExpectRetry within the
        // window, then every kRetry, not without end.
        fake::opens = 0;
        fake::failOpens = true;
        auto *sounds = new SystemSounds(nullptr);
        sounds->expectDevice(1s);
        sounds->setAwake(true);
        std::this_thread::sleep_for(1s);
        const int inWindow = fake::opens;
        expect(inWindow >= 3, "within the window a missing device is tried every 250 ms or so");
        std::this_thread::sleep_for(500ms);
        const int afterWindow = fake::opens;
        std::this_thread::sleep_for(3s);
        expect(fake::opens - afterWindow <= 1, "past the window it is tried at most once in three seconds (kRetry)");
        fake::failOpens = false;
        delete sounds;
    }

    {
        // A device that opens and refuses its first writes, twice, before it
        // has played anything, and that nobody said to expect: it is
        // starting. It is expected from its first failure, so the start-up
        // waits for it, and plays well before kRetry.
        fake::writes = 0;
        fake::failWrites = 2;
        auto *sounds = new SystemSounds(nullptr);
        expect(!sounds->expecting(), "nobody said to expect a device");
        const auto from = std::chrono::steady_clock::now();
        sounds->setAwake(true);
        expect(waitFor([] { return fake::failWrites < 2; }, 2s), "the first write fails");
        expect(waitFor([sounds] { return sounds->expecting(); }, 200ms), "from then on the device is expected");
        const bool plays = waitFor([] { return fake::writes >= 7; }, 3s);
        expect(plays && secondsSince(from) < 1.5, "it plays in well under kRetry (5 s)");
        delete sounds;
    }

    {
        // What ALSA is asked to keep ahead, and the silence before the
        // start-up: the unit's (a guest's profile), within bounds, or the
        // board's 40 ms and 2 s.
        const struct { const char *buffer, *warm; int wantBuffer, wantWarm; } cases[] = {
            {nullptr, nullptr, 40, 2000}, {"100", "500", 100, 500}, {"5", "-1", 20, 0},
            {"9000", "9000", 500, 5000}, {"much", "", 40, 2000}};
        bool asked = true;
        for (const auto &c : cases) {
            c.buffer ? qputenv("MUN_SHELL_SOUND_BUFFER", c.buffer) : qunsetenv("MUN_SHELL_SOUND_BUFFER");
            c.warm ? qputenv("MUN_SHELL_SOUND_WARM", c.warm) : qunsetenv("MUN_SHELL_SOUND_WARM");
            fake::writes = 0;
            fake::latency = 0;
            auto *sounds = new SystemSounds(nullptr);
            sounds->setAwake(true);
            asked = asked && waitFor([] { return fake::writes >= 1; }, 5s) && fake::latency == unsigned(c.wantBuffer) * 1000
                && sounds->latency() == c.wantBuffer && sounds->warm() == c.wantWarm;
            delete sounds;
        }
        qunsetenv("MUN_SHELL_SOUND_BUFFER");
        qunsetenv("MUN_SHELL_SOUND_WARM");
        expect(asked, "the device keeps ahead what the unit asks, within bounds, and 40 ms otherwise");
    }

    {
        // One that never plays is not expected for ever: tried often for
        // kStarting (3 s), once, then every kRetry.
        fake::opens = 0;
        fake::failWrites = 1000000;
        auto *sounds = new SystemSounds(nullptr);
        sounds->setAwake(true);
        std::this_thread::sleep_for(1500ms);
        expect(fake::opens >= 4 && sounds->expecting(), "while it may be starting it is tried every 250 ms or so");
        std::this_thread::sleep_for(2s);
        const int afterWindow = fake::opens;
        expect(!sounds->expecting(), "after 3 s it is no longer expected");
        std::this_thread::sleep_for(3s);
        expect(fake::opens - afterWindow <= 2, "and is tried only every 5 s");
        fake::failWrites = 0;
        delete sounds;
    }

    // Each call into the device that may hold the worker, in a process of
    // its own (see above), whose lines come before its verdict here.
    for (const Held &held : kHeld) {
        std::fflush(stdout);
        QProcess child;
        child.setProcessChannelMode(QProcess::ForwardedChannels);
        const QStringList arguments{QStringLiteral("--held"), QString::fromLatin1(held.name)};
        child.start(QCoreApplication::applicationFilePath(), arguments);
        const bool ended = child.waitForFinished(30000);
        if (!ended) {
            child.kill();
            child.waitForFinished();
        }
        expect(ended && child.exitStatus() == QProcess::NormalExit && child.exitCode() == 0,
               std::string("held in ") + held.where + ": the shell leaves, and the worker ends without touching it");
    }

    std::printf("sound worker's exit: %d passed, %d failed\n", passed, failed);
    return failed ? 1 : 0;
}

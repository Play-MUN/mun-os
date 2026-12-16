// The sound worker and the shell's exit (src/systemsounds.*), with ALSA
// replaced by the stand-ins below, linked instead of libasound. A write the
// test holds stands for a device that takes samples and never drains: the
// shell leaves without the worker (~SystemSounds waits a moment, then lets
// it go), and the object is destroyed. The test then lets that write
// return. Built with AddressSanitizer: a worker that went on to touch the
// destroyed object stops the test with a use after free; and any ALSA call
// after that write returned is counted, sanitizer or not.
#include "systemsounds.h"

#include <QCoreApplication>
#include <alsa/asoundlib.h>

#include <QFile>
#include <QTemporaryDir>
#include <QVariantMap>

#include <algorithm>
#include <atomic>
#include <cerrno>
#include <cstdlib>
#include <vector>
#include <chrono>
#include <condition_variable>
#include <cstdio>
#include <mutex>
#include <thread>

using namespace std::chrono_literals;

namespace fake {
std::mutex lock;
std::condition_variable changed;
bool holdNext = false;   // the next write waits for `release`
bool held = false;       // a write is held
bool release = false;
std::atomic<bool> returned{false};     // the held write has returned
std::atomic<int> callsAfterReturn{0};  // ALSA calls made after that
std::atomic<int> writes{0};
// A device that fails: the next `failWrites` writes, or every open while
// `failOpens` is set. `opens` counts the attempts and `lastWriteOk` dates
// the last write that went through.
std::atomic<int> failWrites{0};
std::atomic<bool> failOpens{false};
std::atomic<int> opens{0};
std::atomic<std::chrono::steady_clock::rep> lastWriteOk{0};
// The loudest sample of each write since `listen` was set: what a fade does.
bool listen = false;
std::vector<int> peaks;
char device;

void note()
{
    if (returned)
        ++callsAfterReturn;
}
} // namespace fake

extern "C" {
int snd_pcm_open(snd_pcm_t **pcm, const char *, snd_pcm_stream_t, int)
{
    fake::note();
    ++fake::opens;
    if (fake::failOpens)
        return -ENODEV;
    *pcm = reinterpret_cast<snd_pcm_t *>(&fake::device);
    return 0;
}

int snd_pcm_set_params(snd_pcm_t *, snd_pcm_format_t, snd_pcm_access_t, unsigned int, unsigned int, int, unsigned int)
{
    fake::note();
    return 0;
}

snd_pcm_sframes_t snd_pcm_writei(snd_pcm_t *, const void *buffer, snd_pcm_uframes_t size)
{
    fake::note();
    if (fake::failWrites > 0) {
        --fake::failWrites;
        return -EIO;
    }
    std::unique_lock guard(fake::lock);
    ++fake::writes;
    fake::lastWriteOk = std::chrono::steady_clock::now().time_since_epoch().count();
    if (fake::holdNext) {
        fake::holdNext = false;
        fake::held = true;
        fake::changed.notify_all();
        fake::changed.wait(guard, [] { return fake::release; });
        fake::returned = true;
        return snd_pcm_sframes_t(size);
    }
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
    return error;
}

int snd_pcm_drop(snd_pcm_t *)
{
    fake::note();
    return 0;
}

int snd_pcm_delay(snd_pcm_t *, snd_pcm_sframes_t *held)
{
    fake::note();
    *held = 0;
    return 0;
}

int snd_pcm_close(snd_pcm_t *)
{
    fake::note();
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

void expect(bool ok, const char *what)
{
    std::printf("%s: %s\n", ok ? "ok" : "FAILED", what);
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
} // namespace

int main(int argc, char **argv)
{
    // The sounds are compiled into the shell, not into this test: their
    // absence is said for each, and is not what is checked here.
    qInstallMessageHandler([](QtMsgType, const QMessageLogContext &, const QString &) {});
    QCoreApplication app(argc, argv);

    {
        // An exit with a device that plays: the worker ends and is waited for.
        auto *sounds = new SystemSounds(nullptr);
        sounds->setAwake(true);
        expect(waitFor([] { return fake::writes >= 3; }, 5s), "awake, the worker writes to the device");
        const auto start = std::chrono::steady_clock::now();
        delete sounds;
        expect(secondsSince(start) < 1.0, "the shell leaves at once, with its worker");
    }

    {
        // Asked to stop while a sound plays (the shell, as a game starts):
        // everything fades to silence over the length asked for instead of
        // being cut, and the caller is told how long to wait.
        // Before the case below, which leaves a worker behind for good: the
        // shell's process ends then, and so does any later object's worker.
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
        // A write that does not return while the shell is there, and
        // returns once its object is gone.
        fake::writes = 0;
        auto *sounds = new SystemSounds(nullptr);
        sounds->setAwake(true);
        expect(waitFor([] { return fake::writes >= 1; }, 5s), "awake again, the worker writes");
        {
            std::lock_guard guard(fake::lock);
            fake::holdNext = true;
        }
        expect(waitFor([] { std::lock_guard guard(fake::lock); return fake::held; }, 5s),
               "a write is held, as a device that never drains holds it");
        const auto start = std::chrono::steady_clock::now();
        delete sounds;
        const double waited = secondsSince(start);
        expect(waited > 1.5 && waited < 4.0, "the shell waits a moment for the worker, then leaves without it");
        {
            std::lock_guard guard(fake::lock);
            fake::release = true;
        }
        fake::changed.notify_all();
        expect(waitFor([] { return fake::returned.load(); }, 2s), "the held write returns after the object is gone");
        std::this_thread::sleep_for(500ms);  // time for a worker that went on to show it
        expect(fake::callsAfterReturn == 0, "after that write the worker calls nothing more and touches nothing");
    }

    std::printf("sound worker's exit: %d passed, %d failed\n", passed, failed);
    return failed ? 1 : 0;
}

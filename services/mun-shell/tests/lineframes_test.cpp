// Host-side checks of how the shell cuts a service's stream into lines
// (src/lineframes.h): a line of exactly the limit, newline included, is
// taken and one byte more is refused, whole or still unfinished; lines come
// out the same however the stream was cut into reads, a character split
// between two reads included; a refused line takes what was held with it.
// The same cases are put to the launcher's reader in
// tests/test_frame_limits.py. Any C++20 compiler; no Qt.
// Run by `make check` (tests/Makefile here).
#include "lineframes.h"

#include <cstdio>
#include <string>
#include <vector>

namespace {

int g_passed = 0;
int g_failed = 0;

void check(const std::string &what, bool ok)
{
    if (ok) {
        ++g_passed;
    } else {
        ++g_failed;
        std::printf("FAIL %s\n", what.c_str());
    }
}

struct Read {
    std::vector<std::string> lines;
    bool broke = false;
};

// Feeds `stream` in reads of `step` bytes and takes every line as it comes.
Read read(const std::string &stream, std::size_t step, std::size_t limit)
{
    LineFrames frames(limit);
    Read out;
    for (std::size_t at = 0; at < stream.size() && !out.broke; at += step) {
        frames.feed(std::string_view(stream).substr(at, step));
        std::string_view line;
        LineFrames::Next next;
        while ((next = frames.next(line)) == LineFrames::Next::Line)
            out.lines.emplace_back(line);
        out.broke = next == LineFrames::Next::TooLong;
    }
    return out;
}

// A JSON line of exactly `bytes` bytes, newline included.
std::string message(std::size_t bytes, const std::string &text = {})
{
    const std::string head = "{\"t\":\"" + text;
    const std::string tail = "\"}\n";
    return head + std::string(bytes - head.size() - tail.size(), 'x') + tail;
}

void aroundTheLimit(std::size_t limit, const std::vector<std::size_t> &steps)
{
    for (const std::size_t step : steps) {
        const std::string at = "limit " + std::to_string(limit) + ", reads of " + std::to_string(step) + ": ";
        const std::string under = message(limit - 1), exact = message(limit), over = message(limit + 1);
        Read got = read(under, step, limit);
        check(at + "one byte under is taken", !got.broke && got.lines == std::vector<std::string>{under.substr(0, limit - 2)});
        got = read(exact, step, limit);
        check(at + "exactly the limit is taken", !got.broke && got.lines == std::vector<std::string>{exact.substr(0, limit - 1)});
        got = read(over, step, limit);
        check(at + "one byte over is refused", got.broke && got.lines.empty());
        got = read(over.substr(0, limit), step, limit);
        check(at + "an unfinished line at the limit is refused before its newline", got.broke);
        got = read(over.substr(0, limit - 1), step, limit);
        check(at + "an unfinished line under the limit waits", !got.broke && got.lines.empty());
    }
}

}  // namespace

int main()
{
    // Every way of cutting the stream, on a limit small enough to try them all.
    std::vector<std::size_t> every;
    for (std::size_t step = 1; step <= 66; ++step)
        every.push_back(step);
    aroundTheLimit(64, every);
    // The real limit, in reads the size a socket gives and in one piece.
    aroundTheLimit(kServiceFrameMaxBytes, {4096, 65536, kServiceFrameMaxBytes + 1});

    // Two messages in one read, and text whose characters take two, three
    // and four bytes, cut at every byte.
    const std::string text = "ñ€𝄞";
    const std::string first = message(40, text), second = message(24);
    for (std::size_t step = 1; step <= first.size() + second.size(); ++step) {
        const Read got = read(first + second, step, 64);
        check("two messages, reads of " + std::to_string(step),
              !got.broke && got.lines == std::vector<std::string>{first.substr(0, 39), second.substr(0, 23)});
    }
    check("the text came through whole", first.find(text) != std::string::npos);

    // Whole lines before a refused one are handed out, once each, and
    // nothing of what follows it: the same for every way of cutting the
    // stream, whether the long line has ended or not.
    const std::string after = message(30);
    for (const std::string &over : {message(65), message(65).substr(0, 64)}) {
        const std::string stream = first + second + over + after;
        for (std::size_t step = 1; step <= stream.size(); ++step) {
            const Read got = read(stream, step, 64);
            check("two lines, then one over the limit, reads of " + std::to_string(step),
                  got.broke && got.lines == std::vector<std::string>{first.substr(0, 39), second.substr(0, 23)});
        }
    }

    // An empty line is a line; what follows a refused one is not kept.
    Read got = read("\n" + message(24), 7, 64);
    check("an empty line", !got.broke && got.lines.size() == 2 && got.lines[0].empty());
    LineFrames frames(64);
    frames.feed(message(65) + message(24));
    std::string_view line;
    check("a refused line", frames.next(line) == LineFrames::Next::TooLong);
    check("nothing is held after it", frames.next(line) == LineFrames::Next::Wait);
    frames.feed(message(24));
    check("the next read starts afresh", frames.next(line) == LineFrames::Next::Line && line == message(24).substr(0, 23));

    std::printf("lineframes: %d passed, %d failed\n", g_passed, g_failed);
    return g_failed ? 1 : 0;
}

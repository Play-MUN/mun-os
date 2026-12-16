// lineframes cuts the byte stream of a service's socket into its lines, for
// the shell's two clients (cardclient, launchclient): one JSON message a
// line, as the card service and the launcher write them.
//
// The contract is the senders' (services/mun-cardd/cardd.py, encode_frame):
// a line, its newline included, is at most kServiceFrameMaxBytes. The same
// bound is held on receipt, whether the line has ended or not, so that the
// shell and the launcher's reader (services/mun-launchd/launch_frames.py,
// LineReader) refuse the same lines. A longer one is not skipped: where the
// next message starts cannot be told from a peer that does not keep the
// protocol, so the caller drops the connection and asks again.
//
// Whole lines that came before the long one are handed out first, once
// each, as LineReader hands them out with its refusal: how the stream was
// cut into reads never decides which messages are acted on. Both then
// reconnect and are told the state anew.
//
// Bytes, not text: a line is handed out as it came, and a character that
// arrives in two reads is whole again by the time its line ends.
//
// No Qt: checked on the host (tests/lineframes_test.cpp), with the cases
// the Python readers are held to (tests/test_frame_limits.py).
#pragma once

#include <cstddef>
#include <string>
#include <string_view>

// One line of the card service's or the launcher's socket, newline included:
// a 1 MiB cover as base64 and the card's metadata fit. MAX_FRAME_BYTES in
// cardd.py and launch_frames.py; tests/test_frame_limits.py holds the three
// to one value.
inline constexpr std::size_t kServiceFrameMaxBytes = 2 * 1024 * 1024;

class LineFrames
{
public:
    enum class Next {
        Line,     // `line` is the next whole line, without its newline
        Wait,     // nothing whole yet
        TooLong,  // a line over the limit: everything held is dropped
    };

    explicit LineFrames(std::size_t limit = kServiceFrameMaxBytes) : m_limit(limit) {}

    void clear()
    {
        m_buffer.clear();
        m_start = 0;
    }

    void feed(std::string_view bytes)
    {
        m_buffer.erase(0, m_start);
        m_start = 0;
        m_buffer.append(bytes);
    }

    // `line` points into what is held: it is good until the next feed() or
    // clear(), so a caller that acts on a line copies it first.
    Next next(std::string_view &line)
    {
        const std::size_t newline = m_buffer.find('\n', m_start);
        if (newline == std::string::npos) {
            // With its newline still to come, a line already at the limit
            // cannot end within it.
            if (m_buffer.size() - m_start < m_limit)
                return Next::Wait;
            clear();
            return Next::TooLong;
        }
        if (newline - m_start + 1 > m_limit) {
            clear();
            return Next::TooLong;
        }
        line = std::string_view(m_buffer).substr(m_start, newline - m_start);
        m_start = newline + 1;
        return Next::Line;
    }

private:
    std::size_t m_limit;
    std::string m_buffer;
    std::size_t m_start = 0;  // where the first line not yet handed out begins
};

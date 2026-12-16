// soundcards reads the name of the system's first sound card from the text
// of /proc/asound/cards, for Settings › Sound › Output (src/systeminfo.cpp).
//
// The kernel writes each card as a line "<index> [<id>]: <driver> - <name>",
// the index right-aligned, followed by an indented line with the card's long
// name, in the order of the indexes; with no card the file says
// "--- no soundcards ---" (sound/core/init.c). The first card listed is card
// 0 when there is one, ALSA's default device unless the system's
// configuration names another (the board's image names its only card).
//
// The name is the card's short name, at most 31 bytes in the kernel. A text
// not in this form yields no name rather than a guess, and so does a name
// longer than the longest the interface shows or with control characters.
// Pure standard C++: no Qt, no file access (tests/soundcards_test.cpp).
#pragma once

#include <cstddef>
#include <string>
#include <string_view>

namespace soundcards {

constexpr std::size_t kNameMax = 80;

inline std::string_view trimmed(std::string_view s)
{
    while (!s.empty() && (s.front() == ' ' || s.front() == '\t'))
        s.remove_prefix(1);
    while (!s.empty() && (s.back() == ' ' || s.back() == '\t' || s.back() == '\r'))
        s.remove_suffix(1);
    return s;
}

// The short name of the first card the text lists; empty when it lists none.
inline std::string firstCardName(std::string_view text)
{
    std::size_t start = 0;
    while (start < text.size()) {
        std::size_t end = text.find('\n', start);
        if (end == std::string_view::npos)
            end = text.size();
        const std::string_view line = text.substr(start, end - start);
        start = end + 1;

        // "<index> [": spaces, digits, a space, then the id's bracket.
        std::size_t i = 0;
        while (i < line.size() && line[i] == ' ')
            ++i;
        const std::size_t digits = i;
        while (i < line.size() && line[i] >= '0' && line[i] <= '9')
            ++i;
        if (i == digits || i >= line.size() || line[i] != ' ')
            continue;  // a long name's line, or not a card's
        while (i < line.size() && line[i] == ' ')
            ++i;
        if (i >= line.size() || line[i] != '[')
            continue;
        const std::size_t close = line.find("]:", i);
        if (close == std::string_view::npos)
            continue;
        const std::size_t dash = line.find(" - ", close + 2);
        if (dash == std::string_view::npos)
            continue;
        const std::string_view name = trimmed(line.substr(dash + 3));
        if (name.empty() || name.size() > kNameMax)
            return {};
        for (const char c : name)
            if (static_cast<unsigned char>(c) < 0x20 || c == 0x7f)
                return {};
        return std::string(name);
    }
    return {};
}

} // namespace soundcards

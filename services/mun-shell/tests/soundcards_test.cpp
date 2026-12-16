// Host-side checks of how the shell names the system's sound card
// (src/soundcards.h), from texts in the form /proc/asound/cards takes: the
// board's card, a virtual machine's, several cards, none, and texts that are
// not in that form. Any C++20 compiler; no Qt. Run by `make check`
// (tests/Makefile here).
#include "soundcards.h"

#include <cstdio>
#include <string>

namespace {

int g_passed = 0;
int g_failed = 0;

void check(const std::string &what, const std::string &got, const std::string &want)
{
    if (got == want) {
        ++g_passed;
    } else {
        ++g_failed;
        std::printf("FAIL %s: got \"%s\", want \"%s\"\n", what.c_str(), got.c_str(), want.c_str());
    }
}

void cardsAsTheKernelListsThem()
{
    check("the board's card, by its short name",
          soundcards::firstCardName(" 0 [QCS6490RadxaDra]: qcs6490 - QCS6490-Radxa-Dragon-Q6A\n"
                                    "                      QCS6490-Radxa-Dragon-Q6A\n"),
          "QCS6490-Radxa-Dragon-Q6A");
    check("a virtual machine's card",
          soundcards::firstCardName(" 0 [SoundCard      ]: virtio-snd - VirtIO SoundCard\n"
                                    "                      VirtIO SoundCard at 0x10000 irq 5\n"),
          "VirtIO SoundCard");
    check("with several cards, the first one listed",
          soundcards::firstCardName(" 0 [PCH            ]: HDA-Intel - HDA Intel PCH\n"
                                    "                      HDA Intel PCH at 0xf7f10000 irq 32\n"
                                    " 1 [Headset        ]: USB-Audio - USB Headset\n"
                                    "                      Logitech USB Headset at usb-0000:00:14.0-2, full speed\n"),
          "HDA Intel PCH");
    check("an index of two digits is read too",
          soundcards::firstCardName("10 [Ten            ]: drv - Tenth Card\n"), "Tenth Card");
    check("a text without its final newline",
          soundcards::firstCardName(" 0 [X]: drv - Card"), "Card");
}

void noCard()
{
    check("no card", soundcards::firstCardName("--- no soundcards ---\n"), "");
    check("an empty text, as from a file that cannot be read", soundcards::firstCardName(""), "");
}

void notInTheForm()
{
    check("a long name's line alone is not a card",
          soundcards::firstCardName("                      QCS6490-Radxa-Dragon-Q6A\n"), "");
    check("a line without the id's bracket is not a card",
          soundcards::firstCardName(" 0 QCS6490RadxaDra: qcs6490 - Card\n"), "");
    check("a line without the name's dash is not a card",
          soundcards::firstCardName(" 0 [Card]: driver\n"), "");
    check("a name too long to be a short name gives none",
          soundcards::firstCardName(" 0 [X]: drv - " + std::string(81, 'a') + "\n"), "");
    check("a name with a control character gives none",
          soundcards::firstCardName(std::string(" 0 [X]: drv - Ca\x1b[2Jrd\n")), "");
    check("a name of 80 bytes is kept whole",
          soundcards::firstCardName(" 0 [X]: drv - " + std::string(80, 'a') + "\n"), std::string(80, 'a'));
}

} // namespace

int main()
{
    cardsAsTheKernelListsThem();
    noCard();
    notInTheForm();
    std::printf("Sound card name: %d passed, %d failed\n", g_passed, g_failed);
    return g_failed == 0 ? 0 : 1;
}

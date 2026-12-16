/* Host-side checks of mun_display.c: the packing (docs/front-display.md: two pixels a byte, the left one in
 * the high nibble, an 8-bit pixel's level its value / 16) and every call without an endpoint. */
#include <stdio.h>
#include <stdlib.h>

#include "../mun_display.h"

static int failures;
#define CHECK(cond, what) do { if (!(cond)) { printf("FAIL: %s\n", what); ++failures; } } while (0)

int main(void) {
    enum { STRIDE = 300 };   /* rows wider than the panel: the stride is honoured */
    static unsigned char pixels[MUN_DISPLAY_HEIGHT * STRIDE], frame[MUN_DISPLAY_FRAME_BYTES];
    for (int y = 0; y < MUN_DISPLAY_HEIGHT; ++y)
        for (int x = 0; x < STRIDE; ++x)
            pixels[y * STRIDE + x] = (unsigned char)((x + 3 * y) & 0xff);
    mun_display_pack_gray8(pixels, STRIDE, frame);
    int wrong = 0;
    for (int y = 0; y < MUN_DISPLAY_HEIGHT; ++y)
        for (int x = 0; x < MUN_DISPLAY_WIDTH; x += 2) {
            const int left = ((x + 3 * y) & 0xff) / 16, right = ((x + 1 + 3 * y) & 0xff) / 16;
            wrong += frame[y * 128 + x / 2] != (left << 4 | right);
        }
    CHECK(wrong == 0, "each byte holds the left pixel's level high and the right one's low");

    unsetenv("MUN_DISPLAY_SOCKET");
    MunDisplay d;
    CHECK(mun_display_open(&d) == MUN_DISPLAY_ABSENT && d.fd == -1, "no endpoint given: absent");
    CHECK(mun_display_present_gray4(&d, frame, 0) == MUN_DISPLAY_ABSENT, "a frame without an endpoint is dropped");
    CHECK(mun_display_present_gray8(&d, pixels, STRIDE, 1000) == MUN_DISPLAY_ABSENT, "so is an 8-bit one");
    CHECK(mun_display_clear(&d) == MUN_DISPLAY_ABSENT, "a clear too");
    CHECK(mun_display_present_gray4(&d, frame, MUN_DISPLAY_EXPIRY_MAX_MS + 1) == MUN_DISPLAY_INVALID, "expiry bounded");
    CHECK(mun_display_present_gray8(&d, pixels, MUN_DISPLAY_WIDTH - 1, 0) == MUN_DISPLAY_INVALID, "stride at least the width");
    setenv("MUN_DISPLAY_SOCKET", "/nonexistent/display.sock", 1);
    CHECK(mun_display_open(&d) == MUN_DISPLAY_ABSENT && d.fd == -1, "an endpoint that is not there: absent");
    mun_display_close(&d);
    mun_display_close(&d);
    if (failures) return 1;
    puts("mun_display client: packing and absent endpoint OK");
    return 0;
}

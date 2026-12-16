/*
 * The front display's calibration ramp: 16 bands of 16 pixels, levels 0 to
 * 15 from left to right, for ten seconds, then cleared. A sample of
 * mun_display.h for a game that declares `mun-display/1`; without an
 * endpoint it says so and ends.
 */
#include <stdio.h>
#include <time.h>

#include "mun_display.h"

int main(void) {
    MunDisplay display;
    if (mun_display_open(&display) == MUN_DISPLAY_ABSENT) {
        puts("ramp: no front display endpoint (MUN_DISPLAY_SOCKET); nothing to show");
        return 0;
    }
    unsigned char pixels[MUN_DISPLAY_HEIGHT][MUN_DISPLAY_WIDTH];
    for (int y = 0; y < MUN_DISPLAY_HEIGHT; ++y)
        for (int x = 0; x < MUN_DISPLAY_WIDTH; ++x)
            pixels[y][x] = (unsigned char)(x / 16 * 16 + 8);   /* level x / 16 */
    printf("ramp: the panel shows %d frames a second\n", display.rate);
    /* Once a second: the frame stands two seconds, so a stopped sample leaves no picture behind. */
    for (int second = 0; second < 10; ++second) {
        mun_display_present_gray8(&display, &pixels[0][0], MUN_DISPLAY_WIDTH, 2000);
        nanosleep(&(struct timespec){1, 0}, NULL);
    }
    mun_display_clear(&display);
    mun_display_close(&display);
    return 0;
}

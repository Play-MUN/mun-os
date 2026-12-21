/*
 * mun_display: a reference client of MUN OS's front display contract,
 * `mun-display/1` (docs/front-display.md). A game that declares the API in
 * its manifest finds its session's endpoint in MUN_DISPLAY_SOCKET; this
 * client speaks the contract's messages to it.
 *
 * Every call is valid whether or not the console gave an endpoint: without
 * one, or when the endpoint is full or gone, a frame is dropped and the game
 * goes on. Nothing says whether a frame was seen. mun_display_open waits at
 * most 100 ms for the panel's answer, a signal included; every other call
 * returns at once. No
 * allocation, no signal (a gone endpoint gives no SIGPIPE). Not thread-safe:
 * one MunDisplay for each thread that uses it.
 */
#ifndef MUN_DISPLAY_H
#define MUN_DISPLAY_H

#include <stddef.h>

#define MUN_DISPLAY_WIDTH 256
#define MUN_DISPLAY_HEIGHT 64
#define MUN_DISPLAY_FRAME_BYTES (MUN_DISPLAY_WIDTH * MUN_DISPLAY_HEIGHT / 2)
#define MUN_DISPLAY_EXPIRY_MAX_MS 600000u

typedef struct {
    int fd;     /* the endpoint, or -1 */
    int rate;   /* frames a second the console shows, from its answer; 0 without one */
} MunDisplay;

typedef enum {
    MUN_DISPLAY_SENT = 0,     /* handed to the console (not a sign that it was seen) */
    MUN_DISPLAY_ABSENT = 1,   /* no endpoint: none given, or it went */
    MUN_DISPLAY_BUSY = 2,     /* the endpoint is full, or memory short for a moment: this frame is dropped, the next may go */
    MUN_DISPLAY_INVALID = 3   /* a bad argument: nothing was sent */
} MunDisplayResult;

/* Opens the session's endpoint if the console gave one, and asks the panel's rate. */
MunDisplayResult mun_display_open(MunDisplay *d);

/* A packed frame: 64 rows of 128 bytes, two pixels a byte, the left one in the
 * high nibble, levels 0..15. It stands `expiry_ms` without a newer one
 * (0: until replaced; at most MUN_DISPLAY_EXPIRY_MAX_MS). */
MunDisplayResult mun_display_present_gray4(MunDisplay *d, const unsigned char frame[MUN_DISPLAY_FRAME_BYTES],
                                           unsigned expiry_ms);

/* An 8-bit grey picture of 256 x 64, `stride` bytes from one row to the next
 * (at least 256): each pixel's level is its value / 16. */
MunDisplayResult mun_display_present_gray8(MunDisplay *d, const unsigned char *pixels, size_t stride,
                                           unsigned expiry_ms);

/* Packs an 8-bit picture as mun_display_present_gray8 does, for a game that keeps its frames packed. */
void mun_display_pack_gray8(const unsigned char *pixels, size_t stride, unsigned char frame[MUN_DISPLAY_FRAME_BYTES]);

/* The game's picture goes from the panel. */
MunDisplayResult mun_display_clear(MunDisplay *d);

void mun_display_close(MunDisplay *d);

#endif

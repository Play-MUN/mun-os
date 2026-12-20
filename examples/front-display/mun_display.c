#include "mun_display.h"

#include <string.h>

void mun_display_pack_gray8(const unsigned char *pixels, size_t stride, unsigned char frame[MUN_DISPLAY_FRAME_BYTES]) {
    for (int y = 0; y < MUN_DISPLAY_HEIGHT; ++y) {
        const unsigned char *row = pixels + (size_t)y * stride;
        unsigned char *out = frame + y * (MUN_DISPLAY_WIDTH / 2);
        for (int x = 0; x < MUN_DISPLAY_WIDTH; x += 2)
            out[x / 2] = (unsigned char)((row[x] >> 4) << 4 | row[x + 1] >> 4);
    }
}

#ifdef __linux__
#include <errno.h>
#include <poll.h>
#include <time.h>
#include <stdlib.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>

/* The header of `mun-display/1`, little-endian: MUND, version 1, kind, flags, expiry, spare. */
enum { HEADER = 16, HELLO = 1, FRAME = 2, CLEAR = 3 };

static void header(unsigned char *out, int kind, unsigned expiry_ms) {
    const unsigned char head[HEADER] = {'M', 'U', 'N', 'D', 1, (unsigned char)kind, 0, 0,
                                        (unsigned char)expiry_ms, (unsigned char)(expiry_ms >> 8),
                                        (unsigned char)(expiry_ms >> 16), (unsigned char)(expiry_ms >> 24), 0, 0, 0, 0};
    memcpy(out, head, HEADER);
}


static MunDisplayResult send_message(MunDisplay *d, const unsigned char *message, size_t length) {
    if (d->fd < 0) return MUN_DISPLAY_ABSENT;
    if (send(d->fd, message, length, MSG_NOSIGNAL | MSG_DONTWAIT) == (ssize_t)length) return MUN_DISPLAY_SENT;
    /* Full, or the system short of memory for a moment (an AF_UNIX send that cannot get a buffer fails with
     * ENOBUFS): this frame is dropped and the endpoint stays. */
    if (errno == EAGAIN || errno == EWOULDBLOCK || errno == EINTR || errno == ENOBUFS || errno == ENOMEM)
        return MUN_DISPLAY_BUSY;
    mun_display_close(d);   /* the session's endpoint went: nothing more to send to */
    return MUN_DISPLAY_ABSENT;
}

MunDisplayResult mun_display_open(MunDisplay *d) {
    d->fd = -1, d->rate = 0;
    const char *path = getenv("MUN_DISPLAY_SOCKET");
    struct sockaddr_un at = {.sun_family = AF_UNIX};
    if (!path || !*path || strlen(path) >= sizeof at.sun_path) return MUN_DISPLAY_ABSENT;
    strcpy(at.sun_path, path);
    int fd = socket(AF_UNIX, SOCK_SEQPACKET | SOCK_NONBLOCK | SOCK_CLOEXEC, 0);
    if (fd < 0) return MUN_DISPLAY_ABSENT;
    if (connect(fd, (struct sockaddr *)&at, sizeof at) != 0) {
        close(fd);
        return MUN_DISPLAY_ABSENT;
    }
    d->fd = fd;
    unsigned char hello[HEADER];
    header(hello, HELLO, 0);
    if (send_message(d, hello, sizeof hello) != MUN_DISPLAY_SENT) return d->fd < 0 ? MUN_DISPLAY_ABSENT : MUN_DISPLAY_SENT;
    /* The panel's answer: 100 ms in all. A signal that interrupts the wait does not end it early. */
    struct pollfd wait = {.fd = fd, .events = POLLIN};
    unsigned char answer[HEADER + 8];
    struct timespec start, at_now;
    clock_gettime(CLOCK_MONOTONIC, &start);
    int left = 100, ready;
    while ((ready = poll(&wait, 1, left)) < 0 && errno == EINTR) {
        clock_gettime(CLOCK_MONOTONIC, &at_now);
        left = 100 - (int)((at_now.tv_sec - start.tv_sec) * 1000 + (at_now.tv_nsec - start.tv_nsec) / 1000000);
        if (left <= 0) break;
    }
    if (ready == 1 && recv(fd, answer, sizeof answer, MSG_DONTWAIT) == (ssize_t)sizeof answer
        && memcmp(answer, "MUND", 4) == 0 && answer[4] == 1 && answer[5] == HELLO)
        d->rate = answer[HEADER + 5];
    return MUN_DISPLAY_SENT;
}

MunDisplayResult mun_display_present_gray4(MunDisplay *d, const unsigned char frame[MUN_DISPLAY_FRAME_BYTES],
                                           unsigned expiry_ms) {
    if (!frame || expiry_ms > MUN_DISPLAY_EXPIRY_MAX_MS) return MUN_DISPLAY_INVALID;
    unsigned char message[HEADER + MUN_DISPLAY_FRAME_BYTES];
    header(message, FRAME, expiry_ms);
    memcpy(message + HEADER, frame, MUN_DISPLAY_FRAME_BYTES);
    return send_message(d, message, sizeof message);
}

MunDisplayResult mun_display_clear(MunDisplay *d) {
    unsigned char message[HEADER];
    header(message, CLEAR, 0);
    return send_message(d, message, sizeof message);
}

void mun_display_close(MunDisplay *d) {
    if (d->fd >= 0) close(d->fd);
    d->fd = -1;
}

#else
/* Only a Linux console has a front display; elsewhere (trying a game on a computer) there is none. */
MunDisplayResult mun_display_open(MunDisplay *d) { d->fd = -1, d->rate = 0; return MUN_DISPLAY_ABSENT; }
MunDisplayResult mun_display_present_gray4(MunDisplay *d, const unsigned char frame[MUN_DISPLAY_FRAME_BYTES],
                                           unsigned expiry_ms) {
    (void)d;
    return !frame || expiry_ms > MUN_DISPLAY_EXPIRY_MAX_MS ? MUN_DISPLAY_INVALID : MUN_DISPLAY_ABSENT;
}
MunDisplayResult mun_display_clear(MunDisplay *d) { (void)d; return MUN_DISPLAY_ABSENT; }
void mun_display_close(MunDisplay *d) { d->fd = -1; }
#endif

MunDisplayResult mun_display_present_gray8(MunDisplay *d, const unsigned char *pixels, size_t stride,
                                           unsigned expiry_ms) {
    if (!pixels || stride < MUN_DISPLAY_WIDTH) return MUN_DISPLAY_INVALID;
    unsigned char frame[MUN_DISPLAY_FRAME_BYTES];
    mun_display_pack_gray8(pixels, stride, frame);
    return mun_display_present_gray4(d, frame, expiry_ms);
}

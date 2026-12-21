/* Host-side checks of mun_display.c: the packing (docs/front-display.md: two pixels a byte, the left one in
 * the high nibble, an 8-bit pixel's level its value / 16), every call without an endpoint and, on Linux, the
 * opening against a stand-in for the session's endpoint that answers late, never, or goes. */
#include <stdio.h>
#include <stdlib.h>

#include "../mun_display.h"

static int failures;
#define CHECK(cond, what) do { if (!(cond)) { printf("FAIL: %s\n", what); ++failures; } } while (0)

#ifdef __linux__
#include <signal.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <sys/un.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

static double ms_since(const struct timespec *start) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return (t.tv_sec - start->tv_sec) * 1e3 + (t.tv_nsec - start->tv_nsec) / 1e6;
}

/* A stand-in for the session's endpoint (docs/front-display.md): a child that accepts one connection, reads the
 * hello and answers it after `delay_ms` with the panel's size and `rate` (never, for a negative delay); then it
 * reads what comes, or closes at once when `close_after`. */
static pid_t serve(const char *path, int delay_ms, int rate, int close_after) {
    struct sockaddr_un at = {.sun_family = AF_UNIX};
    strncpy(at.sun_path, path, sizeof at.sun_path - 1);
    unlink(path);
    int listener = socket(AF_UNIX, SOCK_SEQPACKET | SOCK_CLOEXEC, 0);
    if (listener < 0 || bind(listener, (struct sockaddr *)&at, sizeof at) != 0 || listen(listener, 1) != 0) {
        perror("stand-in endpoint");
        exit(2);
    }
    pid_t pid = fork();
    if (pid == 0) {
        unsigned char message[16 + MUN_DISPLAY_FRAME_BYTES];
        int c = accept(listener, NULL, NULL);
        if (c < 0 || recv(c, message, sizeof message, 0) != 16) _exit(3);
        if (delay_ms >= 0) {
            struct timespec pause = {delay_ms / 1000, (delay_ms % 1000) * 1000000L};
            nanosleep(&pause, NULL);
            const unsigned char answer[24] = {'M', 'U', 'N', 'D', 1, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0,
                                              0, 1, 64, 0, 4, (unsigned char)rate, 0, 0};
            if (send(c, answer, sizeof answer, 0) != (ssize_t)sizeof answer) _exit(4);
        }
        if (close_after) _exit(0);
        while (recv(c, message, sizeof message, 0) > 0) {
        }
        _exit(0);
    }
    close(listener);
    return pid;
}

static void stop(pid_t pid) {
    kill(pid, SIGKILL);
    waitpid(pid, NULL, 0);
}

static void on_alarm(int signal_number) { (void)signal_number; }

static void check_openings(const unsigned char *frame) {
    char dir[] = "/tmp/mun-display-test-XXXXXX", path[64];
    if (!mkdtemp(dir)) {
        perror("mkdtemp");
        exit(2);
    }
    snprintf(path, sizeof path, "%s/display.sock", dir);
    setenv("MUN_DISPLAY_SOCKET", path, 1);
    MunDisplay d;
    struct timespec start;

    pid_t pid = serve(path, 0, 30, 0);
    CHECK(mun_display_open(&d) == MUN_DISPLAY_SENT && d.rate == 30, "an answer at once gives the panel's rate");
    CHECK(mun_display_present_gray4(&d, frame, 0) == MUN_DISPLAY_SENT, "and a frame goes");
    mun_display_close(&d);
    stop(pid);

    pid = serve(path, -1, 30, 0);
    clock_gettime(CLOCK_MONOTONIC, &start);
    MunDisplayResult opened = mun_display_open(&d);
    double waited = ms_since(&start);
    CHECK(opened == MUN_DISPLAY_SENT && d.rate == 0 && d.fd >= 0, "no answer: the endpoint kept, the rate unknown (0)");
    CHECK(waited >= 95 && waited < 1000, "no answer: open waits its 100 ms, then returns");
    CHECK(mun_display_present_gray4(&d, frame, 0) == MUN_DISPLAY_SENT, "no answer: frames still go");
    mun_display_close(&d);
    stop(pid);

    /* A signal 20 ms into the wait, an answer at 60 ms: the wait goes on after the signal and gets the rate. */
    struct sigaction quiet = {.sa_handler = on_alarm}, before;
    sigemptyset(&quiet.sa_mask);
    sigaction(SIGALRM, &quiet, &before);   /* no SA_RESTART: poll is interrupted */
    pid = serve(path, 60, 30, 0);
    struct itimerval soon = {.it_value = {.tv_usec = 20000}};
    setitimer(ITIMER_REAL, &soon, NULL);
    clock_gettime(CLOCK_MONOTONIC, &start);
    opened = mun_display_open(&d);
    waited = ms_since(&start);
    CHECK(opened == MUN_DISPLAY_SENT && d.rate == 30, "a signal during the wait does not lose the answer");
    CHECK(waited < 1000, "and open still returns within its wait");
    mun_display_close(&d);
    stop(pid);
    sigaction(SIGALRM, &before, NULL);

    pid = serve(path, 0, 30, 1);
    CHECK(mun_display_open(&d) == MUN_DISPLAY_SENT && d.rate == 30, "an endpoint that answers, then goes");
    waitpid(pid, NULL, 0);
    MunDisplayResult sent = mun_display_present_gray4(&d, frame, 0);
    CHECK(sent == MUN_DISPLAY_ABSENT && d.fd == -1, "the next frame finds it gone: absent, nothing more to send to");
    CHECK(mun_display_present_gray4(&d, frame, 0) == MUN_DISPLAY_ABSENT, "and stays absent, without a signal");
    mun_display_close(&d);

    unlink(path);
    rmdir(dir);
}
#endif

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
#ifdef __linux__
    check_openings(frame);
    if (failures) return 1;
    puts("mun_display client: packing, absent endpoint and openings OK");
#else
    if (failures) return 1;
    puts("mun_display client: packing and absent endpoint OK (openings: Linux only)");
#endif
    return 0;
}

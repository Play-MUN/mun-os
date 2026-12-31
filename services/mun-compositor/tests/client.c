/* A stand-in for a game: one window, drawn in one of several ways, that says
 * when the compositor tells IT each of its pictures was presented
 * (wp_presentation), the reference the module's report is compared with.
 *
 *   client none | bufferless | window [MS] | transparent MS
 *
 * none: connects and shows nothing. bufferless: a window that never gets a
 * picture. window: its picture after MS milliseconds. transparent: a fully
 * transparent picture at once and an opaque one after MS.
 *
 * It prints "clock N" (the clock of the times below), "presented NAME NS" and
 * "discarded NAME", and runs until it is stopped or loses the compositor. */
#define _GNU_SOURCE
#include <poll.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>
#include <wayland-client.h>

#include "presentation-time-client-protocol.h"
#include "xdg-shell-client-protocol.h"

static struct {
	struct wl_display *display;
	struct wl_compositor *compositor;
	struct wl_shm *shm;
	struct xdg_wm_base *shell;
	struct wp_presentation *presentation;
	struct wl_surface *surface;
	int32_t width, height;
	int configured;
} game = { .width = 640, .height = 480 };

static void on_ping(void *data, struct xdg_wm_base *shell, uint32_t serial)
{
	(void)data;
	xdg_wm_base_pong(shell, serial);
}

static void on_clock(void *data, struct wp_presentation *presentation, uint32_t clock)
{
	(void)data;
	(void)presentation;
	printf("clock %u\n", clock);
}

static const struct xdg_wm_base_listener shell_listener = { .ping = on_ping };
static const struct wp_presentation_listener presentation_listener = { .clock_id = on_clock };

static void on_global(void *data, struct wl_registry *registry, uint32_t name, const char *interface, uint32_t version)
{
	(void)data;
	(void)version;
	if (strcmp(interface, wl_compositor_interface.name) == 0) {
		game.compositor = wl_registry_bind(registry, name, &wl_compositor_interface, 4);
	} else if (strcmp(interface, wl_shm_interface.name) == 0) {
		game.shm = wl_registry_bind(registry, name, &wl_shm_interface, 1);
	} else if (strcmp(interface, xdg_wm_base_interface.name) == 0) {
		game.shell = wl_registry_bind(registry, name, &xdg_wm_base_interface, 1);
		xdg_wm_base_add_listener(game.shell, &shell_listener, NULL);
	} else if (strcmp(interface, wp_presentation_interface.name) == 0) {
		game.presentation = wl_registry_bind(registry, name, &wp_presentation_interface, 1);
		wp_presentation_add_listener(game.presentation, &presentation_listener, NULL);
	}
}

static void on_global_remove(void *data, struct wl_registry *registry, uint32_t name)
{
	(void)data;
	(void)registry;
	(void)name;
}

static const struct wl_registry_listener registry_listener = { on_global, on_global_remove };

static void on_configure(void *data, struct xdg_surface *surface, uint32_t serial)
{
	(void)data;
	xdg_surface_ack_configure(surface, serial);
	game.configured = 1;
}

static const struct xdg_surface_listener surface_listener = { on_configure };

static void on_size(void *data, struct xdg_toplevel *window, int32_t width, int32_t height, struct wl_array *states)
{
	(void)data;
	(void)window;
	(void)states;
	if (width > 0 && height > 0) {
		game.width = width;
		game.height = height;
	}
}

static void on_close(void *data, struct xdg_toplevel *window)
{
	(void)data;
	(void)window;
	exit(0);
}

static const struct xdg_toplevel_listener window_listener = { .configure = on_size, .close = on_close };

static void on_sync(void *data, struct wp_presentation_feedback *feedback, struct wl_output *output)
{
	(void)data;
	(void)feedback;
	(void)output;
}

static void on_presented(void *data, struct wp_presentation_feedback *feedback, uint32_t seconds_high,
			 uint32_t seconds_low, uint32_t ns, uint32_t refresh, uint32_t sequence_high,
			 uint32_t sequence_low, uint32_t flags)
{
	const uint64_t seconds = (uint64_t)seconds_high << 32 | seconds_low;

	(void)refresh;
	(void)sequence_high;
	(void)sequence_low;
	(void)flags;
	printf("presented %s %llu\n", (const char *)data, (unsigned long long)(seconds * 1000000000 + ns));
	wp_presentation_feedback_destroy(feedback);
}

static void on_discarded(void *data, struct wp_presentation_feedback *feedback)
{
	printf("discarded %s\n", (const char *)data);
	wp_presentation_feedback_destroy(feedback);
}

static const struct wp_presentation_feedback_listener feedback_listener = { on_sync, on_presented, on_discarded };

static void open_window(void)
{
	struct xdg_surface *surface;
	struct xdg_toplevel *window;

	game.surface = wl_compositor_create_surface(game.compositor);
	surface = xdg_wm_base_get_xdg_surface(game.shell, game.surface);
	xdg_surface_add_listener(surface, &surface_listener, NULL);
	window = xdg_surface_get_toplevel(surface);
	xdg_toplevel_add_listener(window, &window_listener, NULL);
	wl_surface_commit(game.surface);
	while (!game.configured && wl_display_dispatch(game.display) >= 0)
		;
}

static void draw(const char *name, uint32_t colour)
{
	const size_t pixels = (size_t)game.width * (size_t)game.height, size = pixels * 4;
	const int fd = memfd_create("picture", MFD_CLOEXEC);
	struct wl_shm_pool *pool;
	uint32_t *memory;

	if (fd < 0 || ftruncate(fd, (off_t)size) != 0)
		exit(3);
	memory = mmap(NULL, size, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
	if (memory == MAP_FAILED)
		exit(3);
	for (size_t i = 0; i < pixels; i++)
		memory[i] = colour;
	pool = wl_shm_create_pool(game.shm, fd, (int32_t)size);
	wl_surface_attach(game.surface,
			  wl_shm_pool_create_buffer(pool, 0, game.width, game.height, game.width * 4,
						    WL_SHM_FORMAT_ARGB8888), 0, 0);
	wl_surface_damage(game.surface, 0, 0, game.width, game.height);
	wp_presentation_feedback_add_listener(wp_presentation_feedback(game.presentation, game.surface),
					      &feedback_listener, (void *)name);
	wl_surface_commit(game.surface);
	wl_shm_pool_destroy(pool);
	munmap(memory, size);
	close(fd);
}

/* Serve the compositor for `ms` milliseconds, or for good when negative. */
static void run_for(int ms)
{
	struct timespec start, now;

	clock_gettime(CLOCK_MONOTONIC, &start);
	for (;;) {
		struct pollfd pending = { wl_display_get_fd(game.display), POLLIN, 0 };
		int left = -1;

		if (ms >= 0) {
			clock_gettime(CLOCK_MONOTONIC, &now);
			left = ms - (int)((now.tv_sec - start.tv_sec) * 1000 + (now.tv_nsec - start.tv_nsec) / 1000000);
			if (left <= 0)
				return;
		}
		wl_display_flush(game.display);
		if (poll(&pending, 1, left) > 0 && wl_display_dispatch(game.display) < 0)
			exit(5);
	}
}

int main(int argc, char *argv[])
{
	const char *how = argc > 1 ? argv[1] : "none";
	const int ms = argc > 2 ? atoi(argv[2]) : 0;

	setvbuf(stdout, NULL, _IOLBF, 0);
	game.display = wl_display_connect(NULL);
	if (!game.display)
		return 2;
	wl_registry_add_listener(wl_display_get_registry(game.display), &registry_listener, NULL);
	wl_display_roundtrip(game.display);
	wl_display_roundtrip(game.display);
	if (!game.compositor || !game.shm || !game.shell || !game.presentation)
		return 4;
	if (strcmp(how, "none") != 0)
		open_window();
	if (strcmp(how, "transparent") == 0)
		draw("transparent", 0x00000000);
	if (strcmp(how, "window") == 0 || strcmp(how, "transparent") == 0) {
		run_for(ms);
		draw("picture", 0xff3a6ea5);
	}
	run_for(-1);
	return 0;
}

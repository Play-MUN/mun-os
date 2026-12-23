/* The console's module for a game's compositor (Weston, kiosk shell).
 *
 * It tells the launcher two things, each once, through the session's runtime
 * directory (report.h):
 *
 *   ready        an output has presented the loading picture (the shell's
 *                background) and the socket listens: the game may start;
 *   first_image  an output has presented the first frame with a window of the
 *                game in it, and when.
 *
 * Presented means that the output finished that frame, not that the game
 * handed one over. A repaint puts a frame on its way to the display; the
 * output's `frame_time` becomes that frame's presentation time when the
 * display is done, before the next repaint. So a frame worth reporting is
 * noted as it is repainted and reported at the next repaint, which the module
 * asks for. At most one frame of an output is on its way at a time, so the
 * time read then is that frame's and no other's. A frame that is discarded, or
 * whose output goes away, is never reported: the next one is.
 *
 * Everything runs in the compositor's own thread. The module lives as long as
 * the compositor; it is never unloaded. An error in it never ends the game:
 * the launcher bounds what it is not told.
 */
#define _POSIX_C_SOURCE 200809L
#include <errno.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#include <libweston/libweston.h>
#include <libweston/version.h>
#include <weston.h>

#include "clock.h"
#include "report.h"

#if WESTON_VERSION_MAJOR != 14
#error "written against Weston 14's repaint loop: read it again before building against another"
#endif

/* An output, while something is still to be reported. */
struct watch {
	struct wl_list link; /* session.watches */
	struct weston_output *output;
	struct weston_animation after_repaint; /* the output calls it after every repaint */
	struct wl_listener destroyed;
	int (*start_repaint_loop)(struct weston_output *output); /* the backend's own */
	/* The frame on its way to the display, when it is worth reporting. */
	bool in_flight, with_game;
	struct timespec before; /* the output's frame_time as it was repainted */
};

/* One compositor per process, and the output's start_repaint_loop carries no
 * data of ours: the session is found here. */
static struct session {
	struct weston_compositor *compositor;
	struct mun_report report;
	struct wl_list watches; /* struct watch.link */
	struct wl_listener output_created;
	bool ready, first_image; /* reported */
} session;

static int64_t monotonic_ns(void)
{
	struct timespec now = { 0 };

	clock_gettime(CLOCK_MONOTONIC, &now);
	return mun_timespec_ns(&now);
}

static bool later(const struct timespec *a, const struct timespec *b)
{
	return mun_timespec_ns(a) > mun_timespec_ns(b);
}

/* A window of the game that this repaint has put on `output`. The shell's own
 * surfaces belong to no client, and a cursor or a surface without a window
 * has another role or none; a window without a buffer is not mapped. What the
 * picture shows is the game's affair: a transparent one counts. */
static bool shows_game(const struct weston_output *output)
{
	struct weston_view *view;

	wl_list_for_each(view, &session.compositor->view_list, link) {
		struct weston_surface *surface = view->surface;
		const char *role = weston_surface_get_role(surface);

		if (surface->resource && role && strcmp(role, "xdg_toplevel") == 0 &&
		    weston_surface_is_mapped(surface) && weston_surface_has_content(surface) &&
		    weston_view_is_mapped(view) && (view->output_mask & (1u << output->id)) && view->alpha > 0.0f &&
		    pixman_region32_not_empty(&view->visible))
			return true;
	}
	return false;
}

static void unwatch(struct watch *watch)
{
	wl_list_remove(&watch->link);
	wl_list_remove(&watch->after_repaint.link);
	wl_list_remove(&watch->destroyed.link);
	watch->output->start_repaint_loop = watch->start_repaint_loop;
	free(watch);
}

static bool publish(const char *name, const struct mun_picture *picture)
{
	const int error = mun_report_write(&session.report, name, picture);

	if (error != 0) {
		weston_log("mun-session: %s could not be reported: %s\n", name, strerror(-error));
		return false;
	}
	weston_log("mun-session: %s, %dx%d\n", name, picture->width, picture->height);
	return true;
}

/* The frame on its way has been presented: its time is the output's
 * frame_time. What cannot be written now is tried again with a later frame. */
static void presented(struct watch *watch)
{
	const struct weston_output *output = watch->output;
	const struct mun_picture picture = {
		.presented = mun_clock_to_monotonic(session.compositor->presentation_clock, &output->frame_time,
						    clock_gettime),
		.published_ns = monotonic_ns(),
		.width = output->current_mode->width,
		.height = output->current_mode->height,
	};

	if (!session.ready)
		session.ready = publish(MUN_REPORT_READY, &picture);
	if (watch->with_game && !session.first_image)
		session.first_image = publish(MUN_REPORT_FIRST_IMAGE, &picture);
}

/* What became of the frame on its way, if there was one: presented when the
 * output's time has moved on, discarded otherwise. */
static void settle(struct watch *watch)
{
	if (!watch->in_flight)
		return;
	watch->in_flight = false;
	if (later(&watch->output->frame_time, &watch->before))
		presented(watch);
}

static void after_repaint(struct weston_animation *animation, struct weston_output *output, const struct timespec *time)
{
	struct watch *watch = wl_container_of(animation, watch, after_repaint);

	(void)time; /* the output's frame_time, which settle() reads */
	settle(watch);
	if (session.first_image) {
		struct watch *next;

		wl_list_for_each_safe(watch, next, &session.watches, link)
			unwatch(watch);
		return;
	}
	/* A repaint that failed has put nothing on its way. */
	if (output->repaint_status != REPAINT_AWAITING_COMPLETION)
		return;
	watch->with_game = shows_game(output);
	if (session.ready && !watch->with_game)
		return;
	watch->in_flight = true;
	watch->before = output->frame_time;
	weston_output_schedule_repaint(output); /* to be here again once it is done */
}

/* The output starts repainting from rest, which gives it the time of a past
 * refresh: that is not the time of a frame on its way, so settle it first. */
static int start_repaint_loop(struct weston_output *output)
{
	struct watch *watch;

	wl_list_for_each(watch, &session.watches, link) {
		if (watch->output == output) {
			settle(watch);
			return watch->start_repaint_loop(output);
		}
	}
	return -1; /* not reached: only a watched output has this function */
}

static void output_destroyed(struct wl_listener *listener, void *data)
{
	struct watch *watch = wl_container_of(listener, watch, destroyed);

	(void)data;
	unwatch(watch); /* and the frame on its way is never reported */
}

static void output_created(struct wl_listener *listener, void *data)
{
	struct weston_output *output = data;
	struct watch *watch;

	(void)listener;
	if (session.first_image)
		return;
	watch = calloc(1, sizeof *watch);
	if (!watch) {
		weston_log("mun-session: no memory to watch output %s\n", output->name);
		return;
	}
	watch->output = output;
	watch->after_repaint.frame = after_repaint;
	watch->destroyed.notify = output_destroyed;
	watch->start_repaint_loop = output->start_repaint_loop;
	output->start_repaint_loop = start_repaint_loop;
	wl_list_insert(&session.watches, &watch->link);
	wl_list_insert(&output->animation_list, &watch->after_repaint.link);
	wl_signal_add(&output->destroy_signal, &watch->destroyed);
	weston_output_schedule_repaint(output);
}

/* Weston's own keys (screenshots, recording, debugging) are not the player's:
 * every key goes to the game. The bindings are left to the process's end. */
static void drop_key_bindings(struct weston_compositor *compositor)
{
	wl_list_init(&compositor->key_binding_list);
	wl_list_init(&compositor->modifier_binding_list);
	wl_list_init(&compositor->debug_binding_list);
}

WL_EXPORT int wet_module_init(struct weston_compositor *compositor, int *argc, char *argv[])
{
	struct weston_output *output;

	(void)argc;
	(void)argv;
	session = (struct session){ .compositor = compositor };
	session.report.directory = getenv("XDG_RUNTIME_DIR");
	session.report.session = getenv("MUN_SESSION");
	if (!session.report.directory || !mun_session_valid(session.report.session)) {
		weston_log("mun-session: XDG_RUNTIME_DIR and a valid MUN_SESSION are needed\n");
		return -1;
	}
	drop_key_bindings(compositor);
	wl_list_init(&session.watches);
	session.output_created.notify = output_created;
	wl_signal_add(&compositor->output_created_signal, &session.output_created);
	wl_list_for_each(output, &compositor->output_list, link)
		output_created(&session.output_created, output);
	return 0;
}

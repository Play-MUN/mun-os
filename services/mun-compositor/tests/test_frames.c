/* Which frame the module reports, and when: mun-session.c against outputs
 * driven here by hand, one repaint and one completion at a time, in the order
 * Weston 14 does it (libweston/compositor.c: weston_output_repaint(),
 * weston_output_finish_frame()). The few functions of Weston the module calls
 * stand below; test_session.py runs it in a real Weston. */
#define _POSIX_C_SOURCE 200809L
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#include <libweston/libweston.h>
#include <weston.h>

static int failures;

#define CHECK(condition) \
	do { \
		if (!(condition)) { \
			fprintf(stderr, "%s:%d: not true: %s\n", __FILE__, __LINE__, #condition); \
			failures++; \
		} \
	} while (0)

/* --- the Weston the module sees ------------------------------------------ */

int weston_log(const char *format, ...)
{
	(void)format;
	return 0;
}

const char *weston_surface_get_role(struct weston_surface *surface)
{
	return surface->role_name;
}

bool weston_surface_is_mapped(struct weston_surface *surface)
{
	return surface->is_mapped;
}

bool weston_surface_has_content(struct weston_surface *surface)
{
	return surface->buffer_ref.buffer != NULL;
}

bool weston_view_is_mapped(struct weston_view *view)
{
	return view->is_mapped;
}

void weston_output_schedule_repaint(struct weston_output *output)
{
	output->repaint_needed = true;
}

/* --- a console with one output and one game ------------------------------ */

static struct {
	char directory[64];
	struct weston_compositor compositor;
	struct weston_output output;
	struct weston_mode mode;
	struct weston_surface surface;
	struct weston_view view;
	int64_t clock_ms;
	int restarts;
} console;

static struct timespec at(int64_t ms)
{
	return (struct timespec){ ms / 1000, ms % 1000 * 1000000 };
}

static int backend_restart(struct weston_output *output)
{
	console.restarts++;
	/* As the DRM backend: the time of the last refresh, not of a frame. */
	output->frame_time = at(console.clock_ms);
	return 0;
}

static void plug_output(void)
{
	struct weston_output *output = &console.output;

	memset(output, 0, sizeof *output);
	output->name = (char *)"test";
	output->id = 3;
	output->current_mode = &console.mode;
	output->start_repaint_loop = backend_restart;
	wl_list_init(&output->animation_list);
	wl_signal_init(&output->destroy_signal);
	wl_list_insert(&console.compositor.output_list, &output->link);
}

static void unplug_output(void)
{
	wl_list_remove(&console.output.link);
	wl_signal_emit(&console.output.destroy_signal, &console.output);
}

static void start_console(void)
{
	struct weston_compositor *compositor = &console.compositor;

	memset(&console, 0, sizeof console);
	strcpy(console.directory, "/tmp/mun-frames-XXXXXX");
	if (!mkdtemp(console.directory))
		exit(2);
	setenv("XDG_RUNTIME_DIR", console.directory, 1);
	setenv("MUN_SESSION", "s0123456789", 1);
	console.clock_ms = 1000;
	console.mode.width = 1280;
	console.mode.height = 720;
	compositor->presentation_clock = CLOCK_MONOTONIC;
	wl_list_init(&compositor->output_list);
	wl_list_init(&compositor->view_list);
	wl_signal_init(&compositor->output_created_signal);
	plug_output();
	CHECK(wet_module_init(compositor, NULL, NULL) == 0);
}

/* The game's window, on the output from the next repaint on. */
static void show_window(void)
{
	console.surface.role_name = "xdg_toplevel";
	console.surface.resource = (struct wl_resource *)&console;
	console.surface.is_mapped = true;
	console.surface.buffer_ref.buffer = (struct weston_buffer *)&console;
	console.view.surface = &console.surface;
	console.view.is_mapped = true;
	console.view.alpha = 1.0f;
	console.view.output_mask = 1u << console.output.id;
	pixman_region32_init_rect(&console.view.visible, 0, 0, 1280, 720);
	wl_list_insert(&console.compositor.view_list, &console.view.link);
}

static void repaint(bool succeeds)
{
	struct weston_animation *animation, *next;
	struct weston_output *output = &console.output;

	output->repaint_needed = false;
	if (succeeds)
		output->repaint_status = REPAINT_AWAITING_COMPLETION;
	wl_list_for_each_safe(animation, next, &output->animation_list, link)
		animation->frame(animation, output, &output->frame_time);
	if (!succeeds)
		output->repaint_status = REPAINT_NOT_SCHEDULED;
}

/* The display is done with the frame, `ms` on the console's clock. */
static void complete(int64_t ms)
{
	console.clock_ms = ms;
	console.output.frame_time = at(ms);
	console.output.repaint_status = REPAINT_SCHEDULED;
}

/* The frame was lost after the repaint: the output rests, with no time. */
static void lose_frame(void)
{
	console.output.repaint_status = REPAINT_NOT_SCHEDULED;
}

static void restart_from_rest(int64_t ms)
{
	console.clock_ms = ms;
	console.output.repaint_status = REPAINT_AWAITING_COMPLETION;
	console.output.start_repaint_loop(&console.output);
	console.output.repaint_status = REPAINT_SCHEDULED;
}

/* The millisecond a report gives, -1 when there is none. */
static long long reported(const char *name)
{
	char path[128], text[512] = "";
	const char *value;
	FILE *file;

	snprintf(path, sizeof path, "%s/%s", console.directory, name);
	file = fopen(path, "r");
	if (!file)
		return -1;
	if (fread(text, 1, sizeof text - 1, file) == 0)
		CHECK(!"an empty report");
	fclose(file);
	value = strstr(text, "\"presented_ns\":");
	CHECK(value != NULL);
	return value ? atoll(value + strlen("\"presented_ns\":")) / 1000000 : -1;
}

static void end_console(void)
{
	char path[128];

	unplug_output(); /* as the compositor does with its outputs when it ends */
	snprintf(path, sizeof path, "%s/ready", console.directory);
	unlink(path);
	snprintf(path, sizeof path, "%s/first_image", console.directory);
	unlink(path);
	CHECK(rmdir(console.directory) == 0);
}

/* --- the cases ------------------------------------------------------------ */

static void ready_is_the_loading_picture_presented(void)
{
	start_console();
	CHECK(console.output.repaint_needed);
	repaint(true);
	CHECK(reported("ready") == -1);
	CHECK(console.output.repaint_needed);
	complete(1016);
	repaint(true);
	CHECK(reported("ready") == 1016);
	CHECK(reported("first_image") == -1);
	CHECK(!console.output.repaint_needed);
	end_console();
}

static void the_first_image_carries_its_own_frames_time(void)
{
	start_console();
	repaint(true);
	complete(1016);
	repaint(true);
	complete(1033);
	show_window();
	repaint(true); /* 1033 is the time of the frame before this one */
	CHECK(reported("first_image") == -1);
	complete(1050);
	repaint(true);
	CHECK(reported("first_image") == 1050);
	/* Nothing is left of the module on the output. */
	CHECK(wl_list_empty(&console.output.animation_list));
	CHECK(console.output.start_repaint_loop == backend_restart);
	CHECK(reported("ready") == 1016);
	end_console();
}

static void a_game_that_is_there_from_the_start_gives_both(void)
{
	start_console();
	show_window();
	repaint(true);
	complete(1016);
	repaint(true);
	CHECK(reported("ready") == 1016);
	CHECK(reported("first_image") == 1016);
	end_console();
}

static void a_discarded_frame_is_not_reported_and_the_next_one_is(void)
{
	start_console();
	repaint(true);
	complete(1016);
	show_window();
	repaint(false); /* the backend could not repaint */
	CHECK(reported("first_image") == -1);
	restart_from_rest(1100);
	repaint(true);
	lose_frame(); /* repainted, and lost on its way to the display */
	restart_from_rest(1200);
	CHECK(reported("first_image") == -1);
	repaint(true);
	CHECK(reported("first_image") == -1);
	complete(1216);
	repaint(true);
	CHECK(reported("first_image") == 1216);
	CHECK(console.restarts == 2);
	end_console();
}

static void a_frame_presented_before_the_output_rests_keeps_its_time(void)
{
	start_console();
	repaint(true);
	complete(1016);
	show_window();
	repaint(true);
	complete(1033);
	restart_from_rest(1500);
	CHECK(reported("first_image") == 1033);
	end_console();
}

static void an_output_unplugged_takes_its_frame_with_it(void)
{
	start_console();
	repaint(true);
	complete(1016);
	show_window();
	repaint(true);
	unplug_output();
	CHECK(reported("first_image") == -1);
	plug_output();
	wl_signal_emit(&console.compositor.output_created_signal, &console.output);
	repaint(true);
	complete(1300);
	repaint(true);
	CHECK(reported("first_image") == 1300);
	end_console();
}

/* One thing wrong at a time with what the output shows. */
static void only_a_visible_window_with_content_counts(void)
{
	for (int wrong = 0; wrong < 8; wrong++) {
		start_console();
		show_window();
		switch (wrong) {
		case 0: console.surface.resource = NULL; break; /* the shell's own */
		case 1: console.surface.role_name = "wl_pointer-cursor"; break;
		case 2: console.surface.role_name = NULL; break;
		case 3: console.surface.is_mapped = false; break;
		case 4: console.surface.buffer_ref.buffer = NULL; break;
		case 5: console.view.output_mask = 1u << 1; break; /* on another output */
		case 6: console.view.alpha = 0.0f; break;
		case 7: pixman_region32_clear(&console.view.visible); break; /* covered */
		}
		repaint(true);
		complete(1016);
		repaint(true);
		complete(1033);
		repaint(true);
		CHECK(reported("ready") == 1016);
		CHECK(reported("first_image") == -1);
		end_console();
	}
}

static void a_session_without_a_name_is_refused(void)
{
	struct weston_compositor compositor = { 0 };

	setenv("XDG_RUNTIME_DIR", "/tmp", 1);
	setenv("MUN_SESSION", "../s1", 1);
	CHECK(wet_module_init(&compositor, NULL, NULL) == -1);
	unsetenv("MUN_SESSION");
	CHECK(wet_module_init(&compositor, NULL, NULL) == -1);
}

int main(void)
{
	ready_is_the_loading_picture_presented();
	the_first_image_carries_its_own_frames_time();
	a_game_that_is_there_from_the_start_gives_both();
	a_discarded_frame_is_not_reported_and_the_next_one_is();
	a_frame_presented_before_the_output_rests_keeps_its_time();
	an_output_unplugged_takes_its_frame_with_it();
	only_a_visible_window_with_content_counts();
	a_session_without_a_name_is_refused();
	if (failures)
		fprintf(stderr, "%d checks failed\n", failures);
	return failures ? 1 : 0;
}

/* What the compositor tells the launcher: two small JSON files in the
 * session's runtime directory, each written whole and then given its name, so
 * that a reader never meets half of one. docs/runtime.md, "Compositor". */
#ifndef MUN_REPORT_H
#define MUN_REPORT_H

#include <stdbool.h>
#include <stdint.h>

#include "clock.h"

#define MUN_REPORT_READY "ready"
#define MUN_REPORT_FIRST_IMAGE "first_image"

struct mun_report {
	const char *directory; /* the session's runtime directory */
	const char *session;   /* its id, checked by mun_session_valid() */
};

struct mun_picture {
	struct mun_time presented;
	int64_t published_ns; /* CLOCK_MONOTONIC, before the file is written */
	int32_t width, height; /* the output's mode */
};

/* Whether `session` can be written in a report as it is: 1 to 32 lower-case
 * letters and digits. */
bool mun_session_valid(const char *session);

/* Write the report `name`: 0, or a negative errno with nothing under that
 * name (or the earlier report, if there was one). */
int mun_report_write(const struct mun_report *report, const char *name, const struct mun_picture *picture);

#endif

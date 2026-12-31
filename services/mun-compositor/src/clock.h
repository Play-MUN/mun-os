/* Presentation times in the clock the launcher reads.
 *
 * An output's presentation times are in the compositor's presentation clock,
 * which its backend chooses: CLOCK_MONOTONIC for a display (DRM), another one
 * for an output without hardware. The launcher compares them with its own
 * CLOCK_MONOTONIC, so every reported time is converted to that clock here,
 * with the error the conversion may carry.
 */
#ifndef MUN_CLOCK_H
#define MUN_CLOCK_H

#include <stdbool.h>
#include <stdint.h>
#include <time.h>

/* A time in CLOCK_MONOTONIC. `known` is false when the source clock cannot be
 * related to it; the other two fields are then 0 and mean nothing. */
struct mun_time {
	bool known;
	int64_t ns;
	int64_t error_ns; /* the true time is within ns ± error_ns */
};

/* Reads a clock: 0 on success, as clock_gettime(). Replaced in the tests. */
typedef int (*mun_clock_read)(clockid_t clock, struct timespec *now);

int64_t mun_timespec_ns(const struct timespec *time);

/* `stamp`, read from `clock` a moment ago, in CLOCK_MONOTONIC. The two clocks
 * are compared now, so call it soon after the stamp was taken. */
struct mun_time mun_clock_to_monotonic(clockid_t clock, const struct timespec *stamp, mun_clock_read read);

#endif

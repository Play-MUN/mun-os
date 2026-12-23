#define _POSIX_C_SOURCE 200809L
#include "clock.h"

/* How many times the two clocks are compared; the closest reading is kept.
 * One reading can be interrupted between its two ends, five in a row hardly. */
#define READINGS 5

/* NTP may slew CLOCK_MONOTONIC against CLOCK_MONOTONIC_RAW by up to 500 parts
 * per million (adjtimex(2)); a stamp's age adds that much uncertainty. */
#define SLEW_DIVISOR 2000

int64_t mun_timespec_ns(const struct timespec *time)
{
	return (int64_t)time->tv_sec * 1000000000 + time->tv_nsec;
}

/* Clocks that advance as CLOCK_MONOTONIC does while the console is awake. The
 * calendar clock is not one: it can be set between the stamp and now. */
static bool comparable(clockid_t clock)
{
	return clock == CLOCK_MONOTONIC || clock == CLOCK_MONOTONIC_RAW || clock == CLOCK_MONOTONIC_COARSE;
}

struct mun_time mun_clock_to_monotonic(clockid_t clock, const struct timespec *stamp, mun_clock_read read)
{
	const struct mun_time unknown = { false, 0, 0 };
	const int64_t stamp_ns = mun_timespec_ns(stamp);
	int64_t best = INT64_MAX, offset = 0, age = 0;

	if (!comparable(clock))
		return unknown;
	/* The coarse clock is CLOCK_MONOTONIC itself, read at its last tick. */
	if (clock == CLOCK_MONOTONIC || clock == CLOCK_MONOTONIC_COARSE)
		return (struct mun_time){ true, stamp_ns, 0 };

	for (int i = 0; i < READINGS; i++) {
		struct timespec before, other, after;

		if (read(CLOCK_MONOTONIC, &before) || read(clock, &other) || read(CLOCK_MONOTONIC, &after))
			return unknown;
		const int64_t start = mun_timespec_ns(&before), width = mun_timespec_ns(&after) - start;
		if (width < 0 || width >= best)
			continue;
		best = width;
		offset = start + width / 2 - mun_timespec_ns(&other);
		age = mun_timespec_ns(&other) - stamp_ns;
	}
	if (best == INT64_MAX || age < 0)
		return unknown;
	return (struct mun_time){ true, stamp_ns + offset, (best + 1) / 2 + age / SLEW_DIVISOR + 1 };
}

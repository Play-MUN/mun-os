/* Unit tests of clock.c and report.c: no compositor is needed. Expected times
 * are worked out beside each case from the readings it hands in. */
#define _POSIX_C_SOURCE 200809L
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

#include "clock.h"
#include "report.h"

static int failures;

#define CHECK(condition) \
	do { \
		if (!(condition)) { \
			fprintf(stderr, "%s:%d: not true: %s\n", __FILE__, __LINE__, #condition); \
			failures++; \
		} \
	} while (0)

/* A console whose raw clock is 7 s behind the monotonic one. Every read takes
 * `cost` ns; the reads listed in `slow` take 1 ms more. */
static struct {
	int64_t now, cost;
	int reads, fail_at, slow;
} fake;

static int fake_read(clockid_t clock, struct timespec *time)
{
	if (++fake.reads == fake.fail_at)
		return -1;
	fake.now += fake.cost + (fake.reads == fake.slow ? 1000000 : 0);
	const int64_t value = clock == CLOCK_MONOTONIC ? fake.now : fake.now - 7000000000;
	*time = (struct timespec){ value / 1000000000, value % 1000000000 };
	return 0;
}

static void start_fake(int64_t cost)
{
	memset(&fake, 0, sizeof fake);
	fake.now = 100000000000;
	fake.cost = cost;
}

static void the_launchers_own_clock_needs_no_conversion(void)
{
	const struct timespec stamp = { 12, 345 };

	start_fake(100);
	const struct mun_time time = mun_clock_to_monotonic(CLOCK_MONOTONIC, &stamp, fake_read);
	CHECK(time.known && time.ns == 12000000345 && time.error_ns == 0);
	CHECK(fake.reads == 0);
}

static void another_clock_is_converted_within_its_error(void)
{
	/* 92.99 s on the raw clock is 99.99 s on the monotonic one. */
	const struct timespec stamp = { 92, 990000000 };
	const int64_t true_ns = 99990000000;

	for (int64_t cost = 1; cost <= 100000; cost *= 10) {
		start_fake(cost);
		const struct mun_time time = mun_clock_to_monotonic(CLOCK_MONOTONIC_RAW, &stamp, fake_read);
		CHECK(time.known);
		CHECK(time.ns - time.error_ns <= true_ns && true_ns <= time.ns + time.error_ns);
		/* Half of a comparison (two reads), 500 ppm of the age (10 ms and the
		 * reads themselves), and the rounding of both. */
		CHECK(time.error_ns <= cost + (10000000 + 15 * cost) / 2000 + 2);
	}
}

static void an_interrupted_comparison_is_not_the_one_kept(void)
{
	const struct timespec stamp = { 92, 990000000 };

	start_fake(100);
	fake.slow = 2;
	const struct mun_time time = mun_clock_to_monotonic(CLOCK_MONOTONIC_RAW, &stamp, fake_read);
	CHECK(time.known && time.error_ns < 10000);
}

static void what_cannot_be_compared_is_not_known(void)
{
	const struct timespec stamp = { 92, 0 }, ahead = { 200, 0 };

	start_fake(100);
	CHECK(!mun_clock_to_monotonic(CLOCK_REALTIME, &stamp, fake_read).known);
	fake.fail_at = 2;
	CHECK(!mun_clock_to_monotonic(CLOCK_MONOTONIC_RAW, &stamp, fake_read).known);
	start_fake(100);
	CHECK(!mun_clock_to_monotonic(CLOCK_MONOTONIC_RAW, &ahead, fake_read).known);
}

static void only_the_launchers_sessions_are_named(void)
{
	CHECK(mun_session_valid("s0123456789"));
	CHECK(mun_session_valid("abcdefghijklmnopqrstuvwxyz012345"));
	CHECK(!mun_session_valid(NULL));
	CHECK(!mun_session_valid(""));
	CHECK(!mun_session_valid("abcdefghijklmnopqrstuvwxyz0123456"));
	CHECK(!mun_session_valid("s\"1"));
	CHECK(!mun_session_valid("../s1"));
}

static void expect_file(const char *directory, const char *name, const char *text)
{
	char path[256], found[512];
	FILE *file;
	size_t length;

	snprintf(path, sizeof path, "%s/%s", directory, name);
	file = fopen(path, "r");
	CHECK(file != NULL);
	if (!file)
		return;
	length = fread(found, 1, sizeof found - 1, file);
	found[length] = '\0';
	fclose(file);
	CHECK(strcmp(found, text) == 0);
}

static void a_report_is_written_whole_under_its_name(const char *directory)
{
	const struct mun_report report = { directory, "s0123456789" };
	struct mun_picture picture = { { true, 5000000001, 12 }, 5000000900, 1920, 1080 };
	char path[256];

	CHECK(mun_report_write(&report, "first_image", &picture) == 0);
	expect_file(directory, "first_image",
		    "{\"format\":1,\"session\":\"s0123456789\",\"clock\":\"monotonic\",\"presented_ns\":5000000001,"
		    "\"error_ns\":12,\"published_ns\":5000000900,\"width\":1920,\"height\":1080}\n");
	snprintf(path, sizeof path, "%s/.first_image", directory);
	CHECK(access(path, F_OK) != 0);

	picture.presented = (struct mun_time){ false, 0, 0 };
	CHECK(mun_report_write(&report, "ready", &picture) == 0);
	expect_file(directory, "ready",
		    "{\"format\":1,\"session\":\"s0123456789\",\"clock\":\"monotonic\",\"presented_ns\":null,"
		    "\"error_ns\":null,\"published_ns\":5000000900,\"width\":1920,\"height\":1080}\n");
}

static void a_report_that_cannot_be_written_leaves_nothing(const char *directory)
{
	const struct mun_picture picture = { { true, 1, 0 }, 2, 1, 1 };
	struct mun_report report = { "/nowhere/at/all", "s1" };
	char path[256];

	CHECK(mun_report_write(&report, "ready", &picture) == -ENOENT);
	/* A directory under the final name: the rename fails after the write. */
	snprintf(path, sizeof path, "%s/taken", directory);
	CHECK(mkdir(path, 0700) == 0);
	report.directory = directory;
	CHECK(mun_report_write(&report, "taken", &picture) == -EISDIR);
	rmdir(path);
	snprintf(path, sizeof path, "%s/.taken", directory);
	CHECK(access(path, F_OK) != 0);
}

int main(void)
{
	char directory[] = "/tmp/mun-report-XXXXXX";
	const char *const files[] = { "first_image", "ready" };

	if (!mkdtemp(directory))
		return 2;
	the_launchers_own_clock_needs_no_conversion();
	another_clock_is_converted_within_its_error();
	an_interrupted_comparison_is_not_the_one_kept();
	what_cannot_be_compared_is_not_known();
	only_the_launchers_sessions_are_named();
	a_report_is_written_whole_under_its_name(directory);
	a_report_that_cannot_be_written_leaves_nothing(directory);
	for (size_t i = 0; i < sizeof files / sizeof files[0]; i++) {
		char path[256];

		snprintf(path, sizeof path, "%s/%s", directory, files[i]);
		unlink(path);
	}
	rmdir(directory);
	if (failures)
		fprintf(stderr, "%d checks failed\n", failures);
	return failures ? 1 : 0;
}

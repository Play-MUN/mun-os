#define _POSIX_C_SOURCE 200809L
#include "report.h"

#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <limits.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>

/* Longer than any report: three 64-bit numbers, two 32-bit ones, a session of
 * 32 characters and the keys. */
#define REPORT_MAX 512

bool mun_session_valid(const char *session)
{
	const size_t length = session ? strlen(session) : 0;

	return length >= 1 && length <= 32 && strspn(session, "abcdefghijklmnopqrstuvwxyz0123456789") == length;
}

static int render(char *text, size_t size, const struct mun_report *report, const struct mun_picture *picture)
{
	char presented[96] = "\"presented_ns\":null,\"error_ns\":null";
	int length;

	if (picture->presented.known)
		snprintf(presented, sizeof presented, "\"presented_ns\":%" PRId64 ",\"error_ns\":%" PRId64,
			 picture->presented.ns, picture->presented.error_ns);
	length = snprintf(text, size,
			  "{\"format\":1,\"session\":\"%s\",\"clock\":\"monotonic\",%s,\"published_ns\":%" PRId64
			  ",\"width\":%" PRId32 ",\"height\":%" PRId32 "}\n",
			  report->session, presented, picture->published_ns, picture->width, picture->height);
	return length > 0 && (size_t)length < size ? length : -EOVERFLOW;
}

static int write_all(int fd, const char *text, size_t left)
{
	while (left > 0) {
		const ssize_t written = write(fd, text, left);

		if (written < 0 && errno == EINTR)
			continue;
		if (written <= 0)
			return written < 0 ? -errno : -EIO;
		text += written;
		left -= (size_t)written;
	}
	return 0;
}

int mun_report_write(const struct mun_report *report, const char *name, const struct mun_picture *picture)
{
	char text[REPORT_MAX], partial[PATH_MAX], path[PATH_MAX];
	const int length = render(text, sizeof text, report, picture);
	int fd, error;

	if (length < 0)
		return length;
	if (snprintf(partial, sizeof partial, "%s/.%s", report->directory, name) >= (int)sizeof partial ||
	    snprintf(path, sizeof path, "%s/%s", report->directory, name) >= (int)sizeof path)
		return -ENAMETOOLONG;
	fd = open(partial, O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC | O_NOFOLLOW, 0640);
	if (fd < 0)
		return -errno;
	error = write_all(fd, text, (size_t)length);
	/* Not synced: the directory is in memory and lives as long as the session. */
	if (close(fd) != 0 && error == 0)
		error = -errno;
	if (error == 0 && rename(partial, path) != 0)
		error = -errno;
	if (error != 0)
		unlink(partial);
	return error;
}

# The front display's reference client and its sample, built inside the
# console guest (Debian 13, gcc 14, aarch64), as MUN Collect is.
CC      ?= gcc
CFLAGS  ?= -O2 -std=c11 -Wall -Wextra -Wpedantic -D_GNU_SOURCE
# Host-side checks of the client: any C11 compiler.
HOSTCC  ?= cc

ramp: ramp.c mun_display.c mun_display.h
	$(CC) $(CFLAGS) -o $@ ramp.c mun_display.c

test: tests/test_client.c mun_display.c mun_display.h
	$(HOSTCC) -std=c11 -Wall -Wextra -Wpedantic -D_GNU_SOURCE -o tests/test_client tests/test_client.c mun_display.c
	./tests/test_client

clean:
	rm -f ramp tests/test_client

.PHONY: clean test

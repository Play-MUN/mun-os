# Host-side checks of the shell's display and gamepad rules, of Shape
# motion's clock and of what its sprites leave out, of the start-up's clock, of the sound device's health, of
# the scan of a PNG's chunks and of the marker that guards decoding
# (src/displaydevice.*, src/gamepadmap.*, src/motionclock.h, src/spritetrim.h,
# src/startupclock.h, src/playbackhealth.h, src/pngchunks.h,
# src/decodingmarker.h), of the name it gives the sound card (src/soundcards.h)
# and of how it cuts a service's stream into lines (src/lineframes.h):
# any C++20 compiler, no Qt, no display, no device. The image build compiles the same files into the shell.
# And of the logic the interface keeps in its QML files (qml_test.js), where
# node is installed: the files' own functions, run against stand-ins; and of
# what the sources and the units promise each other (sources_test.py).
# And of the sound worker's exit (src/systemsounds.*, systemsounds_test.cpp)
# where Qt 6 (Core, Qml) and ALSA's headers are installed: built with
# AddressSanitizer against ALSA stand-ins, so a worker that touched the
# shell's object once it was destroyed stops the test.
# A tool these need is skipped with a note when missing, unless
# MUN_REQUIRE_QT is set (tests/ci/check.sh): then its absence fails.
HOSTCXX ?= c++
CXXFLAGS = -std=c++20 -O1 -Wall -Wextra -Wpedantic -I../src
TESTS    = displaydevice_test gamepadmap_test motionclock_test spritetrim_test startupclock_test playbackhealth_test \
           pngchunks_test decodingmarker_test soundcards_test lineframes_test

test: $(TESTS)
	./displaydevice_test
	./gamepadmap_test
	./motionclock_test
	./spritetrim_test
	./startupclock_test
	./playbackhealth_test
	./pngchunks_test
	./decodingmarker_test
	./soundcards_test
	./lineframes_test
	@if command -v node >/dev/null 2>&1; then node qml_test.js; \
	elif [ -n "$(MUN_REQUIRE_QT)" ]; then echo "node is required here (MUN_REQUIRE_QT): the interface logic tests cannot run" >&2; exit 1; \
	else echo "no node: MUN Shell interface logic tests skipped"; fi
	PYTHONDONTWRITEBYTECODE=1 python3 sources_test.py
	@if [ -n "$(MOC)" ] && pkg-config --exists $(QT_PACKAGES) alsa 2>/dev/null; then \
		$(MAKE) -s systemsounds_test && ASAN_OPTIONS=detect_leaks=0 ./systemsounds_test; \
	elif [ -n "$(MUN_REQUIRE_QT)" ]; then echo "Qt 6 (moc, Qt6Core, Qt6Qml) and ALSA's headers are required here (MUN_REQUIRE_QT): the sound worker's exit test cannot run" >&2; exit 1; \
	else echo "no Qt 6 or no ALSA headers: the sound worker's exit test skipped"; fi

displaydevice_test: displaydevice_test.cpp ../src/displaydevice.cpp ../src/displaydevice.h
	$(HOSTCXX) $(CXXFLAGS) -o $@ displaydevice_test.cpp ../src/displaydevice.cpp

gamepadmap_test: gamepadmap_test.cpp ../src/gamepadmap.cpp ../src/gamepadmap.h
	$(HOSTCXX) $(CXXFLAGS) -o $@ gamepadmap_test.cpp ../src/gamepadmap.cpp

motionclock_test: motionclock_test.cpp ../src/motionclock.h
	$(HOSTCXX) $(CXXFLAGS) -o $@ motionclock_test.cpp

spritetrim_test: spritetrim_test.cpp ../src/spritetrim.h
	$(HOSTCXX) $(CXXFLAGS) -o $@ spritetrim_test.cpp

startupclock_test: startupclock_test.cpp ../src/startupclock.h
	$(HOSTCXX) $(CXXFLAGS) -o $@ startupclock_test.cpp

playbackhealth_test: playbackhealth_test.cpp ../src/playbackhealth.h
	$(HOSTCXX) $(CXXFLAGS) -o $@ playbackhealth_test.cpp

pngchunks_test: pngchunks_test.cpp ../src/pngchunks.h
	$(HOSTCXX) $(CXXFLAGS) -o $@ pngchunks_test.cpp

lineframes_test: lineframes_test.cpp ../src/lineframes.h
	$(HOSTCXX) $(CXXFLAGS) -o $@ lineframes_test.cpp

decodingmarker_test: decodingmarker_test.cpp ../src/decodingmarker.h
	$(HOSTCXX) $(CXXFLAGS) -o $@ decodingmarker_test.cpp

soundcards_test: soundcards_test.cpp ../src/soundcards.h
	$(HOSTCXX) $(CXXFLAGS) -o $@ soundcards_test.cpp

QT_PACKAGES = Qt6Core Qt6Qml
MOC ?= $(firstword $(wildcard /usr/lib/qt6/libexec/moc /usr/lib/qt6/bin/moc /usr/libexec/qt6/moc))

systemsounds_test: systemsounds_test.cpp ../src/systemsounds.cpp ../src/systemsounds.h ../src/playbackhealth.h
	$(MOC) ../src/systemsounds.h -o moc_systemsounds.cpp
	$(HOSTCXX) -std=c++20 -O1 -g -fPIC -fsanitize=address -fno-omit-frame-pointer -I../src \
		$$(pkg-config --cflags $(QT_PACKAGES) alsa) -o $@ systemsounds_test.cpp ../src/systemsounds.cpp \
		moc_systemsounds.cpp $$(pkg-config --libs $(QT_PACKAGES)) -pthread

clean:
	rm -f $(TESTS)

.PHONY: clean test

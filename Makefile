.PHONY: check check-complete test shell-check quality check-card check-services check-shell check-host

# Documentation, Python syntax and host-side regressions. This does not boot the
# guest or build the console runtime; see CONTRIBUTING.md.
PY_TOOLS := mun $(wildcard scripts/*.py scripts/equivalence_cases/*.py vm/*.py os/builder/*.py tests/test_*.py tools/mun-card/mun_card/*.py tools/vulkan/*.py examples/shape/*.py services/mun-cardd/*.py services/mun-shell/tests/*.py services/mun-launchd/*.py services/mun-reset/*.py)

check:
	python3 scripts/check_foundation.py
	@if command -v cc >/dev/null 2>&1; then $(MAKE) -s -C examples/mun-collect test; else echo "no C compiler: MUN Collect save tests skipped"; fi
	@if command -v cc >/dev/null 2>&1; then $(MAKE) -s -C examples/front-display test; else echo "no C compiler: front display client tests skipped"; fi
	@if command -v c++ >/dev/null 2>&1; then $(MAKE) -s -C services/mun-shell/tests test; else echo "no C++ compiler: MUN Shell display rule tests skipped"; fi
	python3 -c 'import ast, sys; [ast.parse(open(f).read(), f) for f in sys.argv[1:]]; print("Python syntax OK:", *sys.argv[1:])' $(PY_TOOLS)
	$(MAKE) test

# `make check` where nothing may be left out: it stops, naming it, if a tool
# the check uses is not installed, and fails if a test was skipped for one
# (scripts/check_complete.py). What a pull request and a release candidate
# are held to; `make check` stays what a working copy can always run.
check-complete:
	python3 scripts/check_complete.py tools
	$(MAKE) check TEST_RUNNER='python3 scripts/check_complete.py tests'

TEST_RUNNER ?= python3 -m unittest discover -s tests -p 'test_*.py'
test:
	PYTHONDONTWRITEBYTECODE=1 $(TEST_RUNNER)

# One component's tests, while working on it (tests/components.json says
# which module checks what; every module is in exactly one). They are the
# quick loop, not the gate: a change is held to `make check`, which runs
# them all, and an image build runs the shell's whole behaviour harness.
check-card:
	python3 scripts/check_component.py card

check-services:
	python3 scripts/check_component.py services

check-shell:
	@if command -v c++ >/dev/null 2>&1; then $(MAKE) -s -C services/mun-shell/tests test; else echo "no C++ compiler: MUN Shell display rule tests skipped"; fi
	python3 scripts/check_component.py shell

check-host:
	python3 scripts/check_foundation.py
	python3 scripts/check_component.py host

# MUN Shell built as the image builds it and exercised on the real binary
# (services/mun-shell/tests/ci/check.sh): needs Debian 13's Qt and the packages
# of services/mun-shell/tests/ci/setup.sh, or its Dockerfile.
shell-check:
	sh services/mun-shell/tests/ci/check.sh

# Development tools only. Keep check usable offline with the system Python.
QUALITY_MODULES := tools/vulkan/shader_cache.py services/mun-launchd/launch_frames.py services/mun-launchd/save_gate.py services/mun-launchd/session_compositor.py services/mun-launchd/lifeline.py services/mun-launchd/lost_games.py services/mun-launchd/play_time.py \
                   services/mun-launchd/first_image.py services/mun-launchd/game_end.py services/mun-launchd/gpu_fault.py services/mun-launchd/shell_control.py services/mun-cardd/exfat.py
# The card service brings in the modules of the card tool that run on the
# console (validation, saves, editions, Shape); mypy.ini holds the options.
QUALITY_SERVICES := services/mun-launchd/launchd.py services/mun-launchd/performance.py services/mun-launchd/card_link.py services/mun-launchd/save_units.py services/mun-launchd/directory_saves.py services/mun-launchd/display_hold.py \
                    services/mun-launchd/runtime_profiles.py services/mun-launchd/session_display.py services/mun-launchd/game_cache.py services/mun-launchd/system_button.py \
                    services/mun-cardd/cardd.py services/mun-cardd/card_saves.py services/mun-cardd/card_wire.py services/mun-cardd/library.py services/mun-network/network.py services/mun-bluetooth/bluetooth.py services/mun-bluetooth/links.py services/mun-reset/reset.py

quality:
	python3 -m ruff check mun tools/mun-card/mun-card examples os scripts services tests tools vm
	python3 -m ruff format --check $(QUALITY_MODULES) tests/test_save_gate.py
	python3 -m mypy $(QUALITY_SERVICES) $(QUALITY_MODULES)
	python3 -m mypy --strict $(QUALITY_MODULES)

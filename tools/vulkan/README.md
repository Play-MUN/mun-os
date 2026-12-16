# Vulkan shader cache for development runs

This optional worker lets a test supervisor reuse compiled graphics files
between two runs of the same build. It runs offline, outside the game. It
does not install a driver, start a game or enable a console runtime profile.

## When to reuse a snapshot

Use a trusted export. Before a run, the supervisor creates a fresh private
session home and keeps a separate private store inaccessible to the game.
Run the worker as an unprivileged POSIX user who owns both directories,
with no game or other writer active. The worker takes a nonblocking
exclusive lock on its own `vulkan-v1` directory inside the store.

The supervisor writes a six-line identity file from the inputs it verified.
Each SHA-256 is 64 lowercase hex digits. Use the Vulkan physical device's
pipeline cache UUID, 32 lowercase hex digits, with no separators.

```text
lab-vulkan-mobile-v1
<package SHA-256>
<engine executable SHA-256>
<driver library SHA-256>
device=<device name> driver=<decimal driver version>
cache_uuid=<nonzero pipeline cache UUID>
```

Use separate stores for different rendering profiles. A change to any
identity field selects a different entry. Never take the identity, result
or GPU health from game-supplied metadata.

For example, from the repository root, with absolute paths supplied by
the supervisor, try a restore before the first frame.

```sh
python3 -I -B tools/vulkan/shader_cache.py load "$session" "$identity" --store "$store"
```

A successful restore publishes `$session/graphics` in one rename. On a
miss the supervisor can create that directory for a cold start. It must
be absent before a restore. Point `MESA_SHADER_CACHE_DIR` at
`$session/graphics/mesa` and `XDG_DATA_HOME` at `$session/graphics/data`
for this process only. Keep progress on the game's normal save path.

Wait for the process and its unit to exit, verify GPU health and restore
the menu. Only then may the supervisor pass `--gpu-ok` and the observed
exit code. Skip this step on a fault, timeout, uncertain result or a
diagnostic run. Never retry a device loss to obtain a warm measurement.

```sh
python3 -I -B tools/vulkan/shader_cache.py save "$session" "$identity" \
    --store "$store" --exit-code "$game_status" --gpu-ok
```

Exit 0 reports a restore or a successful save check. Exit 2 skips the
operation, including invalid inputs, a nonzero game status, a busy store
or missing data. Treat the cache as expendable. An entry digest detects
corruption and provides no authentication. Only local, trusted stores
are suitable.

## Retention and measurement

- Keep four snapshots of at most 64 MiB each, plus one temporary write.
  The worker checks for a further 128 MiB of free space. It bounds the
  scan to 16,384 entries and 8,192 files.
- Only recognized Mesa and Godot Vulkan cache paths are eligible. Links,
  incomplete data and unexpected paths in a snapshot fail restoration.
  The worker leaves the session's settings, logs and saves out of the store.
- Unchanged bytes keep the existing file. Its age changes only if needed
  to refresh the eviction order. Measure a cold run and a separate warm
  run with the same workload and render settings. A cache hit alone
  cannot tell you how long compilation took or whether a frame was smooth.
- Keep Turnip comparisons cold. Change one option per process, such as
  `gmem` or `syncdraw`, and leave both out of normal sessions. Record the
  actual render path and exit status before comparing results.

Run the offline regressions with
`python3 -m unittest discover -s tests -p 'test_vulkan_cache.py'`.

# Developer tools

Card and packaging tools, reached through `./mun` from the repository root.
[`mun-card`](mun-card/README.md) (`./mun card`) creates, inspects and hashes
card images offline. Keep tooling outside the game's required runtime
and report machine-readable errors where automation needs them. Build,
deploy and profiling commands for games are not implemented yet.

[The Vulkan shader cache worker](vulkan/README.md) can reuse compatible
Mesa and Godot caches across trusted development runs. It runs separately
from the console launcher and requires no network connection.

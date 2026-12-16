"""Where mun-displayd's modules write: one line on standard output, which
systemd keeps in the journal. Modules call `journal.log(...)` through the
module, so a test can silence every one of them in one place."""


def log(*words: object) -> None:
    print(*words, flush=True)

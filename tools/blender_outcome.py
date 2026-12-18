from dataclasses import dataclass


@dataclass(frozen=True)
class BlenderOutcome:
    passed: int
    failures: tuple[str, ...]
    skipped: bool
    skip_reason: str | None
    ok: bool

    @property
    def failed(self) -> int:
        return len(self.failures)


def evaluate_blender_output(output: str, returncode: int | None, *, timed_out: bool = False) -> BlenderOutcome:
    passed = 0
    failures = []
    skipped = False
    skip_reason = None
    for line in output.splitlines():
        line = line.strip()
        if line.startswith("[FAIL]"):
            failures.append(line)
        elif line.startswith("[PASS]"):
            passed += 1
        elif line.startswith("[SKIP]"):
            skipped = True
            if skip_reason is None:
                skip_reason = line.removeprefix("[SKIP]").strip()

    ok = returncode == 0 and not timed_out and passed > 0 and not failures
    return BlenderOutcome(passed, tuple(failures), skipped, skip_reason, ok)

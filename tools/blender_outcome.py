"""Interpret the check markers emitted by Blender child scripts."""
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


def evaluate_blender_output(
    output: str, returncode: int | None, *, timed_out: bool = False
) -> BlenderOutcome:
    """Summarize child output and apply the common execution and check verdict."""
    passed = 0
    failures = []
    skipped = False
    skip_reason = None
    for line in output.splitlines():
        has_skip = "[SKIP]" in line
        if "[PASS]" in line:
            passed += 1
        elif "[FAIL]" in line:
            failures.append(line.strip())
        elif has_skip:
            skipped = True
        # The first skip marker supplies the reason even on a line counted as a check.
        if has_skip and skip_reason is None:
            skip_reason = line.partition("[SKIP]")[2].strip()

    ok = returncode == 0 and not timed_out and passed > 0 and not failures
    return BlenderOutcome(passed, tuple(failures), skipped, skip_reason, ok)

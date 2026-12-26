from dataclasses import dataclass


@dataclass(frozen=True)
class BlenderOutcome:
    passed: int
    failures: tuple[str, ...]
    skip_reasons: tuple[str, ...]
    completed: bool
    ok: bool

    @property
    def failed(self) -> int:
        return len(self.failures)


def evaluate_blender_output(output: str, returncode: int | None, *, script: str, timed_out: bool = False) -> BlenderOutcome:
    """Only the script's final checkpoint can distinguish success from a clean early exit."""
    passed = 0
    failures = []
    skips = []
    checkpoint = None
    final = False
    for line in output.splitlines():
        line = line.strip()
        if checkpoint is not None and line.startswith(("[PASS]", "[FAIL]", "[SKIP]")):
            final = False
        if line.startswith("[FAIL]"):
            failures.append(line)
        elif line.startswith("[PASS]"):
            passed += 1
        elif line.startswith("[SKIP]"):
            skips.append(line.removeprefix("[SKIP]").strip())
        elif line.startswith("@@ECF_COMPLETE@@"):
            final = checkpoint is None and line == f"@@ECF_COMPLETE@@ {script}"
            checkpoint = line

    completed = final
    ok = returncode == 0 and not timed_out and completed and passed > 0 and not failures and all(skips)
    return BlenderOutcome(passed, tuple(failures), tuple(skips), completed, ok)

---
name: update-attempts
description: Run the bounded Update attempt ownership check after changes to updater locks, registration, discovery, download completion, or install readiness. Interpret failures and keep the check in sync with the production owner.
---

# Update attempt ownership

Only an Update attempt in the current registration can publish install readiness. The Verified archive must retain the release selected when that attempt started, even when discovery reports another release.

If this rule breaks, a late worker can offer an install after unregister. An archive can also be paired with the wrong release and digest. See [ADR 0002](../../../docs/adr/0002-own-update-attempts.md).

## Run and read the result

From the repository root, run this command with CPython. The sync run used CPython 3.11.9 and its standard library. No install, Blender process, or network connection is needed.

```text
python -B tools/check_update_attempts.py
```

- `PASS`: The production owner satisfied the rule in all 12,870 schedules, with a readiness observation after each event.
- `FAIL`: Read `Setup` and the numbered events as one failing prefix. Compare the expected and actual Verified archives, including the pinned release and digest.
- If a setup or start assertion fails, inspect the worker prerequisites before calling it a product bug. If the prerequisites are valid, report the schedule in the code's terms. Do not relax the readiness rule to make the check pass.

## What the check covers

The [checker](../../../tools/check_update_attempts.py) uses the real lock, lifetime event, and `_UpdateOwner` methods. A controlled thread adapter delivers callbacks in the declared order. Verification success is an input, not a claim about bytes on disk.

Each schedule starts with download A and discovery B in flight. The checker exhausts every merge of these three ordered event lists:

1. A reports progress, completes verification, then exits.
2. The old discovery reports B, then exits.
3. Blender unregisters and registers again. A fresh discovery reports C. A request for C starts only after A exits. If C starts, it completes and exits.

The bound is one re-registration, three distinct releases, two download requests, and 13 scheduled events. Each owner call runs to completion before the next event, as the covered writes share `_state_lock`. The check does not cover ordering inside workers, retries, cancellation during I/O, digest computation, files, timers, or the actual Blender restart. Keep those claims separate.

## Coverage and sync

Reconstructed baseline (SHA-256 of repository bytes):

- `updater.py`: `43c82883d7e2e6b48785e57ac39b29aa368e6146b3b480950cadb1b18c54d385`
- `_release.py`: `01768e3d71b3516df4dc164ebf5aebab52a2bad7ca6699639c32fb291ba5a2ca`

| File | Covered behavior |
| --- | --- |
| `elastic_fit/updater.py` | `_UpdateOwner.start_check`, `publish_check`, `start_download`, `publish_progress`, `complete_download`, `activate`, and `shutdown`. Readback uses `ready_archive`, `get_state`, and `can_install`. |
| `elastic_fit/_release.py` | `_Release` supplies distinct immutable snapshots. Release parsing and asset selection are not checked. |

When either file changes, compare it with the baseline identified by these hashes. Match each event to the production call and confirm that lock and worker-exit assumptions still hold. If the design changes, update both the event scope and the property description. Use `/maintain-formal-verification-skill` when a change did not recheck this coverage.

Before updating the baseline hashes, run both negative controls in trusted scratch copies of `updater.py`. Pass each copy to the checker with `--updater` and its absolute path. Remove the attempt-owner guard from `complete_download` in one copy. In the other copy, construct `_VerifiedArchive` from the latest discovery before restoring `attempt.release`. Both copies must fail on the readiness rule. Run the default command again and record the result against the production revision. Do not change product code as part of these controls.

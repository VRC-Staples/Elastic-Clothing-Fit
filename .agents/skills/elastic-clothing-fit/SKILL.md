---
name: elastic-clothing-fit
description: Run project-wide formal verification for Elastic Clothing Fit. Use for changes to fitting, Preview, Saved fit, mesh or armature tools, updates, release artifacts, or the functional test gate. Distinguish bounded verification from functional tests and unverified behavior.
---

# Elastic Clothing Fit verification

Run one command across the project. Report bounded results and functional results separately. A pass does not prove the application correct for every input.

## Run from the repository root

With an existing Blender executable on `PATH` or in `BLENDER_PATH`, run:

```sh
python -B tools/check_project_contracts.py
```

If Blender is not on `PATH`, pass its absolute executable path with `--blender`. The reference run used CPython 3.11.9, Blender 5.2.4 LTS `cd5dc428cce1`, and Blender NumPy 2.3.4. A new path passed to `--log-dir` keeps full logs. Otherwise, the runner removes them with the temporary profiles. No add-on installation or `.blend` file is required.

Use only a trusted checkout and an existing Blender executable. The runner uses a disposable profile, disables auto-execution, and suppresses updater discovery, dependency installation, and optional MCP startup. It does not use the live Blender profile.

## Interpret the result

- `BOUNDED` covers every case in one named, finite domain. See [coverage and bounds](COVERAGE.md) for the property, assumptions, and covered functions.
- `FUNCTIONAL` reports the seven existing suites. Name any skips. These suites sample behavior and do not prove the bounded contracts.
- `NOT RUN` means no evidence for that group. If a group fails, use `--check fit`, `--check geometry`, `--check updater`, `--check release`, or `--check blender-suites` to rerun it.

If a check reports a failing case, report the settings, command sequence, or invalid artifact. Compare the expected behavior with the production call in the coverage map. Check that the fixture reached that call before treating the result as a product defect. If the production code violates the contract, leave the failure in place and report it. Change product code only when the user asks.

## Keep the checks in sync

Read the file and function map before editing a covered path. Compare the changed behavior with the stated scope and the recorded source revision. A matching count is not proof that the check still covers the behavior.

For an intentional behavior change, update the affected bound, independent expectation, and coverage entry. Run the corresponding scratch control. Remove the scratch change and run the full command before moving the sync record. Use `/maintain-formal-verification-skill` if a later change misses this step.

For updater interleavings, use the [Update attempt skill](../update-attempts/SKILL.md). It contains the event model and its two scratch controls.

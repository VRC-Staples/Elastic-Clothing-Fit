---
name: elastic-clothing-fit
description: Run Elastic Clothing Fit verification for changes to fitting, Preview, Saved fit, mesh or armature tools, updates, releases, models, proofs or test gates. Produce an offline HTML report. Separate model and mathematical guarantees from Blender measurements.
---

# Elastic Clothing Fit verification

Use the [feature map](COVERAGE.md) to match the change to its checks. Run from a trusted checkout. Never load a user project. The source runner uses generated meshes and disposable Blender profiles. It disables add-on updates, dependency installation, network connections through Python sockets and optional MCP startup.

## Run

Use host CPython 3.11–3.14 with compatible test dependencies. The pinned Linux CI wheels and the legacy native parity job use 3.11. On Windows, use `.\.venv\Scripts\python.exe` for `python` below. For a full report, run:

```sh
python -B tools/check_project_contracts.py --blender "PATH_TO_BLENDER"
```

Choose Blender independently of the host interpreter. CI targets 3.6.23, 4.2.19, 5.1.0 and 5.2.5. The runner uses background workers and adds `--offline-mode` on Blender 4.2 and later. Omit `--blender` if `BLENDER_PATH` or `PATH` selects it. Full runs write `index.html`, `results.json` and logs under `artifacts/verification/`. For a narrow run, repeat `--check GROUP`. Pass a new `--log-dir PATH` to keep its evidence. The runner never overwrites an earlier report.

## Prerequisites by group

Only prepare missing tools with permission. None belong in the add-on ZIP. The runner does not download them.

- `--models` selects every TLA+ model. Add `--check GROUP` for production checks. Use Java 17 on `PATH`. The runner uses `tools/tla2tools.jar` from [upstream build 49699245618](https://github.com/tlaplus/tlaplus/actions/runs/49699245618). The upstream `v1.8.0` download changes between builds. Set `TLA2TOOLS_JAR` only to an identical copy. The runner checks its SHA-256 and rejects missing or unregistered model pairs.
- `lean`: [Lean 4.24.0](https://github.com/leanprover/lean4/releases/tag/v4.24.0) with Std. Set `ECF_LEAN` to the absolute executable path or put `lean` on `PATH`. The local Windows copy under `.venv/verification/lean-4.24.0-windows/bin/` takes precedence over `PATH`.
- `properties`: Install NumPy in the host environment. Use `python -m pip install --require-hashes --only-binary=:all: -r .github/requirements-verification.txt` for Hypothesis. Build the host library with `python -B tools/build_native.py --output dist/native` using Rust 1.95 and the locked crates. Rebuild after native changes. For another trusted build, pass `--native-dir PATH` to the verification command. Never run a third-party library on the strength of its own manifest.
- `controls`, `fit`, `geometry`, `quality`, `blender-suites`: use Blender with its bundled NumPy. A full run includes Rust in the source suites. For `--check blender-suites` alone, pass `--native-dir dist/native` for Rust or omit it for Blender's fallback only. The groups `updater` and `release` need only Python.
- `host`: use pytest, PyYAML and NumPy. The runner excludes private agent CLI tests and Blender deployment entry points.
- `installation`: use Blender and the same host library as `properties`. The runner builds a temporary ZIP and installs it only in disposable profiles. Pass `--archive PATH` only for a trusted candidate from this build.

## Read the evidence

Report failures, skips and unselected groups separately. A nonzero exit blocks a pass. For failures, open the group and its log. Preserve the first failing state sequence, theorem, reduced input or measurement. Distinguish setup failures from a broken contract. The CI option `--functional-report` validates a supplied installed-package receipt instead of running the source suites. Never present imported or example results as a fresh run.

Report model states, theorems, generated examples, bounded cases and functional checks separately. For the garment, state the fixture and sample sites. Compare timing and memory only across matching scopes on the same host. Do not infer speedups or visual quality on real outfits.

## Maintain coverage

When a feature changes, update the corresponding property and its independent production check together. Use the scratch controls in the feature map. Do not adjust a limit to hide a failure. Remove disposable controls before the final run. For Update attempt changes, also read the [event model](../update-attempts/SKILL.md).

"""Compare local, trusted backends in fresh offline Blender processes, in both launch orders.

Use the project Python with -I -B. Body and garment NPZ inputs contain xyz (N, 3)
and triangle faces (M, 3). The reference wheel must match Blender's Python, not the host.
"""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def _launch(command, work, env):
    result = subprocess.run(
        command,
        cwd=work,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=300,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if result.returncode:
        raise RuntimeError(f"Blender exited with status {result.returncode}:\n{result.stdout[-5000:]}")


def run_backend(blender, name, artifact, inputs):
    from blender_runtime import offline_flags
    from build_native import native

    with TemporaryDirectory(prefix="ecf-preview-") as folder:
        work = Path(folder)
        if artifact.suffix == ".zip":
            entry = HERE / "installed_entry.py"
            config = dict(inputs, backend=name, archive=str(artifact))
        else:
            entry = ROOT / "tests/blender_suites/_offline_entry.py"
            backend = "pykdtree" if name == "pykdtree" else "rust"
            config = dict(inputs, backend=backend)
            if backend == "pykdtree":
                with ZipFile(artifact) as wheel:
                    wheel.extractall(work)
            else:
                shutil.copyfile(artifact, work / native.LIBRARIES[native.host_target()])
        (work / "run.json").write_text(json.dumps(config), encoding="utf-8")
        env = {key: value for key, value in os.environ.items() if not key.upper().startswith(("BLENDER_", "PYTHON"))}
        env.update(TEMP=folder, TMP=folder, TMPDIR=folder, PYTHONDONTWRITEBYTECODE="1")
        env.update(PIP_CONFIG_FILE=os.devnull, PIP_NO_INDEX="1", PIP_DISABLE_PIP_VERSION_CHECK="1", PIP_NO_CACHE_DIR="1", PYTHONNOUSERSITE="1")
        for key in ("CONFIG", "SCRIPTS", "DATAFILES", "EXTENSIONS"):
            path = work / key.lower()
            path.mkdir()
            env[f"BLENDER_USER_{key}"] = str(path)
        command = [
            str(blender),
            "--background",
            "--factory-startup",
            "--disable-autoexec",
            *offline_flags(blender),
            "--python-exit-code",
            "1",
            "--python",
            str(entry),
            "--",
            str(ROOT),
            str(HERE / "preview_bench.py"),
        ]
        if config.get("verify") and name == "rust":
            (work / "run.json").write_text(json.dumps(dict(config, first_install=True)), encoding="utf-8")
            _launch(command, work, env)
            (work / "run.json").write_text(json.dumps(dict(config, upgrade=True)), encoding="utf-8")
        _launch(command, work, env)
        return json.loads((work / "result.json").read_text(encoding="utf-8"))


def compare(blender, artifacts, inputs):
    from measure import timing_summary

    order = list(artifacts) + list(reversed(artifacts))
    runs = {name: [] for name in artifacts}
    references = {}
    for name in order:
        print(f"Offline Preview: {name}, pass {len(runs[name]) + 1}", file=sys.stderr, flush=True)
        options = dict(inputs, fault="missing") if artifacts[name].suffix == ".zip" and name != "rust" else inputs
        result = run_backend(blender, name, artifacts[name], options)
        digests = result.pop("digests")
        # mathutils uses a different precision and tie order. Require repeatability
        # there, and exact wheel equivalence for every accelerated candidate.
        group = "mathutils" if name == "mathutils" else "batch"
        if digests != references.setdefault(group, digests):
            raise ValueError(f"{name}: Fit or Preview coordinates differ from the first {group} run")
        runs[name].append(result)

    cases = []
    for index in range(len(inputs["garments"])):
        for k in inputs["counts"]:
            samples = {name: [row for run in passes for row in run["cases"][str(index)][str(k)]] for name, passes in runs.items()}
            cases.append(dict(case=f"garment-{index}/k={k}", **timing_summary(samples)))
    peaks = {name: [run["peak_rss_bytes"] for run in passes] for name, passes in runs.items()}
    # The first half of each sample list belongs to the forward launch order.
    result = dict(blender=runs["pykdtree"][0]["blender"], order=order, peak_rss_bytes=peaks, cases=cases)
    if "mathutils" in references:
        result["mathutils_matches_batch"] = references["mathutils"] == references["batch"]
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--blender", required=True, type=Path)
    parser.add_argument("--wheel", required=True, type=Path)
    parser.add_argument("--library", required=True, type=Path, help="Rust library from tools/build_native.py")
    parser.add_argument("--control-library", type=Path, help="Optional previous Rust build with the same ABI")
    parser.add_argument("--body", required=True, type=Path)
    parser.add_argument("--garment", required=True, type=Path, action="append")
    args = parser.parse_args()
    sys.path[:0] = [str(HERE), str(HERE.parent)]
    from measure import GARMENT_COUNTS

    inputs = dict(body=str(args.body.resolve(strict=True)), garments=[str(path.resolve(strict=True)) for path in args.garment], counts=GARMENT_COUNTS)
    artifacts = {"pykdtree": args.wheel.resolve(strict=True)}
    if args.control_library:
        artifacts["control"] = args.control_library.resolve(strict=True)
    artifacts["rust"] = args.library.resolve(strict=True)
    print(json.dumps(compare(args.blender.resolve(strict=True), artifacts, inputs), allow_nan=False))


if __name__ == "__main__":
    main()

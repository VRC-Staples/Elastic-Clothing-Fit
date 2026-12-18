"""Build one host's Preserve-follow artifact. Combine the Windows and Linux directories before deployment."""

import argparse
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]
CRATE = ROOT / "native" / "preserve_follow"


def _load_adapter():
    # Load the production file without executing Blender registration on the build host.
    spec = spec_from_file_location("_native_tree", ROOT / "elastic_fit" / "_native_tree.py")
    if spec is None or spec.loader is None:
        raise ImportError("Cannot load the Preserve-follow adapter")
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


native = _load_adapter()


def build(output: Path, sources: Path | None = None) -> Path:
    target = native.host_target()
    if not target:
        raise ValueError("Unsupported Preserve-follow build host")
    command = ["cargo"]
    lock = "--locked"
    if sources is not None:
        # Local offline installations can retain unpacked sources without the .crate files.
        import tomllib

        packages = tomllib.loads((CRATE / "Cargo.lock").read_text(encoding="utf-8"))["package"]
        paths = [(sources / f"{p['name']}-{p['version']}").resolve(strict=True).as_posix() for p in packages if "source" in p]
        command.extend(["--config", "paths=" + json.dumps(paths)])
        lock = "--frozen"
    metadata = json.loads(subprocess.check_output([*command, "metadata", lock, "--format-version", "1"], cwd=CRATE))
    notices = []
    for package in metadata["packages"]:
        folder = Path(package["manifest_path"]).parent
        if package["id"] != metadata["resolve"]["root"]:
            notices.append(f"{package['name']} {package['version']}\n" + (folder / "LICENSE-MIT").read_text(encoding="utf-8"))
    # A configured target triple changes Cargo's output path. Never package
    # a stale file from a previous build in the default release directory.
    output_lines = subprocess.check_output(
        [*command, "rustc", lock, "--release", "--lib", "--message-format=json-render-diagnostics", "--", "-Dwarnings"], cwd=CRATE
    )
    name = native.LIBRARIES[target]
    artifacts = [
        Path(filename)
        for message in map(json.loads, output_lines.splitlines())
        if message["reason"] == "compiler-artifact" and message["package_id"] == metadata["resolve"]["root"]
        for filename in message["filenames"]
        if Path(filename).name == name
    ]
    if len(artifacts) != 1:
        raise ValueError(f"Expected Cargo to build one {name} for {target}")
    binary = artifacts[0].read_bytes()
    directory = output / target
    directory.mkdir(parents=True, exist_ok=True)
    (directory / name).write_bytes(binary)
    (directory / "licenses.txt").write_text("\n".join(notices), encoding="utf-8")
    (directory / "manifest.json").write_text(json.dumps(native.manifest(target, binary), sort_keys=True), encoding="utf-8")
    return directory / name


def archive_members(directory: Path, *, host_only=False):
    """Read only verified payloads. Never include unrelated files from artifact storage."""
    if host_only and native.host_target() is None:
        raise ValueError("Unsupported Preserve-follow build host")
    targets = [native.host_target()] if host_only else native.LIBRARIES
    members = {}
    for target in targets:
        folder = directory / target
        binary, _ = native.verified_binary(folder, target)
        prefix = f"elastic_fit/native/{target}/"
        notices = (folder / "licenses.txt").read_bytes()
        if not notices.strip():
            raise ValueError(f"Missing third-party licenses for {target}")
        members[prefix + native.LIBRARIES[target]] = binary
        members[prefix + "licenses.txt"] = notices
        members[prefix + "manifest.json"] = json.dumps(native.manifest(target, binary), sort_keys=True).encode()
    return members


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--crate-sources", type=Path, help="Trusted unpacked registry for offline builds (Python 3.11+)")
    args = parser.parse_args()
    print(build(args.output, args.crate_sources))


if __name__ == "__main__":
    main()

"""Run the generated garment pilot, never an input .blend. Use a new output directory per attempt."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'tools'), str(ROOT)]
from check_project_contracts import run_blender  # noqa: E402
from tools.deploy import _find_blender  # noqa: E402

SUITES = ROOT / 'tests' / 'blender_suites'
PARTS = ('controls', 'panels', 'openings', 'motion', 'recovery', 'scale', 'reserve')


def fingerprint():
    sources = [Path(__file__), *(ROOT / 'elastic_fit').rglob('*.py'), *SUITES.glob('*.py')]
    return {path.relative_to(ROOT).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest() for path in sorted(sources)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('--blender', type=Path, help='Blender executable (defaults to BLENDER_PATH or auto-detection)')
    parser.add_argument('--native-dir', type=Path, help='Also repeat with the trusted local build')
    parser.add_argument('--part', action='append', choices=(*PARTS, 'placement', 'position', 'sleeves', 'construction',
                                                          'protected', 'attachments', 'attachment-motion', 'bindings'))
    args = parser.parse_args()
    selected = _find_blender(args.blender)
    if not selected:
        parser.error('Set BLENDER_PATH or pass --blender with the Blender executable.')
    blender = Path(selected)
    args.output.mkdir(parents=True)
    sources = fingerprint()
    metadata = dict(sources=sources, platform=platform.platform(), python=sys.version, blender=str(blender),
                    parts=args.part or PARTS, policy='pilot-v1', provenance='generated only; no external asset inputs')
    (args.output / 'freeze.json').write_text(json.dumps(metadata, indent=2), encoding='utf8')
    errors = []
    counts = dict(controls=7, panels=4, reserve=7, motion=7, scale=11, recovery=1, openings=12, placement=19, position=8,
                  sleeves=4, construction=9, protected=3, attachments=5)
    counts['attachment-motion'] = 9
    counts['bindings'] = 10
    for part in args.part or PARTS:
        for native in ([None, args.native_dir] if args.native_dir else [None]):
            key = part + ('-native' if native else '-fallback')
            dest = args.output / key
            dest.mkdir()
            if sources != fingerprint():
                raise RuntimeError('Implementation or fixture changed after freeze; start a new measurement.')
            os.environ['ECF_PILOT_PART'] = part
            try:
                with TemporaryDirectory() as temp:
                    start = perf_counter()
                    text = run_blender(blender, 'garment_pilot.py', Path(temp), dest, native_dir=native)
                    elapsed = perf_counter() - start
                payload, = [json.loads(line.removeprefix('@@PILOT@@')) for line in text.splitlines() if line.startswith('@@PILOT@@')]
                if payload['part'] != part or payload['native'] != bool(native) or len(payload['rows']) != counts[part] or sources != fingerprint():
                    raise ValueError('Incomplete receipt, source drift or wrong backend')
                payload['process_s'] = elapsed
                (dest / 'measurements.json').write_text(json.dumps(payload, allow_nan=False, indent=2), encoding='utf8')
                print(key, len(payload['rows']), round(elapsed, 2), 's', flush=True)
                if part == 'motion' and any(row['status'] != 'pass' for row in payload['rows']):
                    raise ValueError('Motion observations disagree with controls; see measurements.json')
                if part == 'openings' and any(row['after']['fit_status'] not in ('measured', 'refused')
                                              or not all(row['after']['recovery'][k] for k in ('retired', 'restored')) for row in payload['rows']):
                    raise ValueError('Opening controls or recovery failed; see measurements.json')
            except (RuntimeError, ValueError, KeyError) as exc:
                errors.append(key)
                print(key, str(exc)[-1100:], flush=True)
    if errors:
        raise SystemExit('Incomplete: ' + ', '.join(errors))


if __name__ == '__main__':
    main()

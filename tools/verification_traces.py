"""Project selected TLC paths onto states that the offline application can observe."""

import json
import re

from verify_run_all_json import verify_payload


# Each predicate selects a *successor* after Next binds every primed variable.
# Do not substitute these bounded paths for unrestricted model checking.
PATHS = {
    'preview-model': (
        'fit', 'TRUE',
        ['phase = "starting" /\\ ~cloth.preview.smooth', 'phase = "started"', 'phase = "idle"',
         'phase = "applying"', 'phase = "applied"', 'phase = "idle"',
         'phase = "starting" /\\ ~cloth.preview.smooth', 'phase = "started"', 'phase = "idle"',
         'phase = "cancelled"', 'phase = "idle"',
         'phase = "starting" /\\ ~cloth.preview.smooth', 'phase = "started"', 'phase = "idle"',
         'phase = "reopened"', 'phase = "idle"', 'phase = "recovered"', 'phase = "idle"',
         'phase = "starting" /\\ ~cloth.preview.smooth', 'phase = "started"', 'phase = "idle"',
         'phase = "applying"', 'phase = "applied"', 'phase = "idle"', 'phase = "removed"'],
        [2, 5, 8, 10, 13, 15, 17, 20, 23, 25],
        'IF cloth.preview.scene = "retired" THEN "interrupted" ELSE IF cloth.preview # NoPreview THEN "preview" '
        'ELSE IF cloth.saved # NoSaved THEN "applied" ELSE "original"',
    ),
    'controls-model': (
        'controls', '~shared', ['last = "clear"', 'last = "fit"', 'history = "undo"', 'history = "redo"'],
        [2, 3, 4], 'IF owner THEN "live" ELSE "retired"',
    ),
    'scene-model': (
        'pose', 'request.kind = "binding" /\\ request.eligible /\\ request.confirmed /\\ request.exact /\\ request.fault = "none"',
        ['phase = "reviewed"', 'selection = "original"', 'selection = "trial"', 'phase = "staged"', 'phase = "linked"', 'phase = "done"'],
        [1, 2, 3, 6], '<<selection, IF scene.copy.linked THEN 1 ELSE 0>>',
    ),
    'session-model': (
        'cli', 'TRUE', ['phase = "running" /\\ action = "save"', 'phase = "running"', 'phase = "error"', 'phase = "ready"'],
        [3, 4], '<<file, phase>>',
    ),
    'update-model': (
        'updater', 'TRUE',
        ['owner.status = "checking"', 'owner.offer.digest = "A"', 'stage = "running"', 'owner.status = "checking"',
         '~registered', 'registered', '2 \\in checks', 'owner.offer.digest = "C"', 'stage = "reported"',
         'stage = "exiting" /\\ verified = worker', 'stage = "idle"', 'stage = "running"',
         'stage = "exiting" /\\ verified = worker', 'checks = {}'],
        [4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14],
        '<<owner.status, owner.archive.release.digest>>',
    ),
}


def prepare_replay(work, module, name):
    if name == 'release-model':
        # Take one representative of each report independent of build metadata.
        content = r'''EXTENDS ReleaseGate, TLC
ReplayInit == Init /\ archive = "A" /\ notes.digest = "A" /\ notes.minimum = <<5, 2, 0>>
Step == UNCHANGED vars
Fields(r) == <<r.name, r.passed, r.failed, r.status>>
Observe == PrintT(<<"ECF",setup,Fields(rows[1]),Fields(rows[2]),header,IF Report THEN 1 ELSE 0>>)
'''
    else:
        _, initial, steps, _, observation = PATHS[name]
        cases = '\n    [] '.join(f'pc = {i} -> ({guard})' for i, guard in enumerate(steps, 1))
        content = f'''EXTENDS {module}, TLC, Naturals, Sequences
VARIABLE pc
ReplayInit == Init /\\ pc = 0 /\\ {initial}
Path == CASE {cases}
Step == pc < {len(steps)} /\\ Next /\\ pc' = pc + 1 /\\ Path'
Observe == PrintT(<<"ECF", pc, {observation}>>)
'''
    (work / 'Replay.tla').write_text('---- MODULE Replay ----\n' + content + '====\n', encoding='utf-8')
    (work / 'Replay.cfg').write_text('INIT ReplayInit\nNEXT Step\nINVARIANT Observe\n', encoding='utf-8')


def _suite(fields):
    name, passed, failed, status = fields
    return dict(name=name, passed=passed, failed=failed, failures=['failure'] * failed, timed_out=status == 'timeout',
                returncode=int(status == 'exit'), completed=status != 'incomplete', skipped=status == 'unexplained', skip_reasons=[])


def read_replay(output, name):
    if 'Model checking completed. No error has been found.' not in output:
        raise ValueError(f'Incomplete {name} replay')
    # The selected projections contain only numbers, quoted tokens and tuples.
    # TLC pretty-prints longer tuples across lines. Decode the entire nested
    # value at each marker without consuming progress messages between them.
    text = output.replace('<<', '[').replace('>>', ']')
    decoder = json.JSONDecoder()
    records = [decoder.raw_decode(text, match.start())[0] for match in re.finditer(r'(?m)^\[\s*"ECF",', text)]
    if name == 'release-model':
        cases = {(setup, tuple(first), tuple(second), header) for _, setup, first, second, header, _ in records}
        if len(cases) != 648:
            raise ValueError(f'Expected 648 distinct TLC report cases, got {len(cases)}')
        for record in records:
            _, setup, first, second, header, accepted = record
            payload = dict(setup=dict(returncode=int(setup == 'error'), timed_out=setup == 'timeout'),
                           total_passed=header, total_failed=first[2] + second[2], suites=[_suite(first), _suite(second)])
            errors = verify_payload(payload, expected_suites=2, min_checks=3, required_suite_names=['fit', 'tools'])
            if bool(errors) == bool(accepted):
                raise ValueError(f'JSON verifier disagrees with TLC on {record}: {errors}')
        return []
    _, _, steps, selected, _ = PATHS[name]
    values = {i: value for _, i, value in records}
    if set(values) != set(range(len(steps) + 1)) or any(values[i] != value for _, i, value in records):
        raise ValueError(f'Incomplete or ambiguous TLC trace for {name}: {records}')
    return [values[i] for i in selected]

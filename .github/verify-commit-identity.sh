#!/usr/bin/env bash
# Check the complete reachable graph, not only the tip or the first parent.
set -euo pipefail
exec python3 -I - "$@" <<'PY'
import re
import subprocess
import sys

APPROVED = {
    b'.Staples. <24680255+VRC-Staples@users.noreply.github.com>',
    b'GitHub <noreply@github.com>',
    b'VRC-Staples <24680255+VRC-Staples@users.noreply.github.com>',
    b'dependabot[bot] <49699333+dependabot[bot]@users.noreply.github.com>',
    b'github-actions[bot] <41898282+github-actions[bot]@users.noreply.github.com>',
}
OBJECT = re.compile(rb'[0-9a-f]{40}')
TRAILER = re.compile(rb'(?im)^[ \t]*(?:co-authored-by|signed-off-by|reviewed-by|acked-by|tested-by|reported-by|suggested-by|helped-by|authored-by|committed-by|cherry-picked-by)[ \t]*:[ \t]*([^\r\n]*)')


def require(ok):
    if not ok:
        sys.exit('::error::Identity or history check failed. Review the source privately.')


def git(*args, data=None):
    result = subprocess.run(['git', '--no-replace-objects', *args], input=data,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=False)
    require(result.returncode == 0)
    return result.stdout


def metadata(raw, roles):
    header, separator, message = raw.partition(b'\n\n')
    require(separator and b'\x00' not in raw)
    entries = [line.partition(b' ') for line in header.splitlines()]
    for role in roles:
        fields = [value for key, _, value in entries if key == role]
        require(len(fields) == 1)
        identity, timestamp, zone = fields[0].rsplit(b' ', 2)
        require(identity in APPROVED and timestamp.isdigit() and re.fullmatch(rb'[+-]\d{4}', zone))
    require(all(m[1].strip() in APPROVED for m in TRAILER.finditer(message)))
    require(b'noreply@anthropic.com' not in message.lower())


def validate():
    require(len(sys.argv) in (3, 4))
    base, head = (v.encode('ascii') for v in sys.argv[1:3])
    require(OBJECT.fullmatch(head) and head != b'0' * 40)
    require(git('rev-parse', '--is-shallow-repository').strip() == b'false')
    if base not in (b'', b'0' * 40):
        require(OBJECT.fullmatch(base) and git('cat-file', '-t', base.decode()).strip() == b'commit')
    tips = [head]
    if len(sys.argv) == 4:
        require(sys.argv[3] == '--tags')
        tips.extend(git('for-each-ref', '--format=%(objectname)', 'refs/tags/').splitlines())
    roots = set()
    seen = set()
    for tip in tips:
        while tip not in seen:
            require(OBJECT.fullmatch(tip))
            seen.add(tip)
            kind = git('cat-file', '-t', tip.decode()).strip()
            if kind == b'commit':
                roots.add(tip)
                break
            require(kind == b'tag')
            tag = git('cat-file', 'tag', tip.decode())
            metadata(tag, (b'tagger',))
            require(tag.startswith(b'object '))
            tip = tag.split(b'\n', 1)[0][7:]
    commits = git('rev-list', '--stdin', data=b'\n'.join(sorted(roots)) + b'\n')
    require(commits)
    batch = git('cat-file', '--batch', data=commits)
    pos = 0
    for oid in commits.splitlines():
        end = batch.index(b'\n', pos)
        actual, kind, size = batch[pos:end].split()
        require(oid == actual and kind == b'commit')
        pos = end + 1 + int(size)
        require(batch[pos:pos+1] == b'\n')
        metadata(batch[end+1:pos], (b'author', b'committer'))
        pos += 1
    require(pos == len(batch))


try:
    validate()
except (OSError, ValueError):
    require(False)
print('Commit identity guard passed.')
PY

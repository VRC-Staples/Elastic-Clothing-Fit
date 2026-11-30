"""Display-only credential handling. Never apply this to an authentication request."""
import re

_KEY = (r'(?:[A-Za-z0-9_-]{1,64}[_-])?(?:password|passwd|api[_-]?key|access[_-]?token|'
        r'refresh[_-]?token|auth[_-]?token|authorization|client[_-]?secret|secret|token)')
_VALUE = r'''("(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|(?:Bearer|Basic)\s+[^\s,;"']+|[^\s,;"']+)'''
_ASSIGNMENT = re.compile(r'''(["']?\b''' + _KEY + r'''\b["']?\s*[:=]\s*)''' + _VALUE, re.I)
_FLAG = re.compile(r'(--?' + _KEY + r'(?:\s+|=))' + _VALUE, re.I)
_FIELD = re.compile(_KEY, re.I)


def _redact_plain(value):
    def hide(match):
        original = match[2]
        quote = original[0] if original.startswith(('"', "'")) else ''
        return match[1] + quote + '[REDACTED]' + quote

    value = re.sub(r'(https?://)[^\s/?#]*@', r'\1[REDACTED]@', value, flags=re.I)
    # Old catalogs can contain a partly redacted Basic header with its token left behind.
    value = re.sub(r'(authorization["\']?\s*[:=]\s*)\[REDACTED\]\s+[^\s,;"\']+',
                   r'\1[REDACTED]', value, flags=re.I)
    value = _ASSIGNMENT.sub(hide, value)
    value = _FLAG.sub(hide, value)
    value = re.sub(r'\b(Bearer\s+)\S+', r'\1[REDACTED]', value, flags=re.I)
    return re.sub(r'\b(?:sk-|gh[pousr]_|github_pat_)[A-Za-z0-9_-]{16,}\b', '[REDACTED]', value)


def redact_text(value):
    decoded = value
    for _ in range(3):
        decoded = re.sub(r'\\+u([0-9a-f]{4})', lambda match: chr(int(match[1], 16)),
                         decoded, flags=re.I)
        decoded = re.sub(r'''\\+(["'])''', r'\1', decoded)
    if decoded != value and _redact_plain(decoded) != decoded:
        return '[REDACTED_ENCODED_CREDENTIALS]'
    return _redact_plain(value)


def redact(value):
    if isinstance(value, dict):
        return {key: '[REDACTED]' if isinstance(key, str) and (
                    _FIELD.fullmatch(re.sub(r'[^a-z0-9]', '', key.lower())) or
                    _FIELD.fullmatch(key) or
                    re.search(r'password|api.?key|authorization|access.?token|secret', key, re.I))
                else redact(member) for key, member in value.items()}
    if isinstance(value, list):
        return [redact(member) for member in value]
    return redact_text(value) if isinstance(value, str) else value


def public_history(data, fields=('items',)):
    """Withhold unsafe old records, including their derived IDs. Leave bindings untouched."""
    result, withheld = dict(data), 0
    for field in fields:
        if field not in data:
            continue
        rows = data[field]
        safe = [row for row in rows if redact(row) == row]
        result[field] = safe
        withheld += len(rows) - len(safe)
    if withheld:
        result['credential_records_withheld'] = data.get('credential_records_withheld', 0) + withheld
    return result

"""Single locked decision allocator; history bytes are immutable except status."""
import datetime
import re
from context_sections import _STATUS

FIELDS = ('합의', '결정', '기각/보류', '이유')
_PARTIAL = re.compile(r'부분 대체됨\((.+)\)')


def _next_status(old_value, new_id, scope):
    """Status after replacement. Earlier partial-replacement markers are kept, never overwritten."""
    current = old_value.strip().rstrip('.').strip()
    if current.startswith('대체됨'):
        raise ValueError('superseded decision is already fully replaced')
    partial = _PARTIAL.fullmatch(current)
    # What a person wrote behind the word is part of the history.
    before = '' if partial or current == '유효' else '; 이전 상태: ' + current
    if scope is not None:
        piece = '→%s: %s' % (new_id, scope)
        return '부분 대체됨(%s; %s)' % (partial.group(1), piece) if partial else '부분 대체됨(%s%s)' % (piece, before)
    if partial:
        return '대체됨(→%s; 이전 부분 대체: %s)' % (new_id, partial.group(1))
    return '대체됨(→%s%s)' % (new_id, before)


def records(text, hub, shared):
    if hub:
        return [(r.id, r.header, r.body, r.stub) for r in shared.parse(text or '', 'DECISIONS.md')]
    headings = list(re.finditer(r'^## (D-\d{4})(?=[ ·:]|$)[^\n]*', text or '', re.M))
    out = []
    for i,m in enumerate(headings):
        body = text[m.end():headings[i+1].start() if i+1 < len(headings) else len(text)]
        out.append((m.group(1), m.group(0), body, '이동됨 →' in m.group(0)))
    return out


def append_decision(text, histories, payload, hub, shared):
    text = text if text is not None else '# DECISIONS\n'
    if not re.match(r'^# DECISIONS(?:[^\n]*)\n', text):
        raise ValueError('DECISIONS header required')
    if not isinstance(payload, dict) or set(payload) - {'title', 'date', 'agreement', 'decision', 'rejected', 'reason', 'supersedes'}:
        raise ValueError('invalid decision payload')
    values = {field: payload.get(key) for field,key in zip(FIELDS, ('agreement','decision','rejected','reason'))}
    for key,value in dict(values, title=payload.get('title')).items():
        if not isinstance(value, str) or not value.strip() or re.search(r'^##[ \t]', value, re.M) or re.search(_STATUS, value, re.M) or '\r' in value:
            raise ValueError('invalid decision field: ' + key)
    if '\n' in payload['title']:
        raise ValueError('title must be one line')
    date = payload.get('date', datetime.date.today().isoformat())
    if not isinstance(date, str) or datetime.date.fromisoformat(date).isoformat() != date:
        raise ValueError('invalid decision date')
    rows = records(text, hub, shared)
    all_rows = rows + [r for history in histories for r in records(history, hub, shared)]
    full = [r[0] for r in all_rows if not r[3]]
    if len(full) != len(set(full)):
        raise ValueError('ambiguous duplicate historical decision ID')
    number = max([int(r[0].rsplit('-', 1)[1]) for r in all_rows] or [0]) + 1
    if number > 9999:
        raise ValueError('decision ID space exhausted')
    new_id = ('HUB-D-' if hub else 'D-') + '%04d' % number
    supersedes = payload.get('supersedes', [])
    if not isinstance(supersedes, list):
        raise ValueError('supersedes must be a list')
    updates, seen = [], set()
    for entry in supersedes:
        if not isinstance(entry, dict) or set(entry) != {'id', 'scope'}:
            raise ValueError('supersedes requires id and scope')
        key = shared.canonical(entry['id']) if hub and isinstance(entry['id'], str) else entry['id']
        if not isinstance(key, str) or key in seen:
            raise ValueError('invalid/repeated superseded ID')
        seen.add(key)
        candidates = [r for r in rows if r[0] == key and not r[3]]
        if len(candidates) != 1:
            raise ValueError('superseded decision missing/archived/ambiguous')
        ident, head, body, _ = candidates[0]
        matches = list(re.finditer(_STATUS, body, re.M))
        match = matches[0] if len(matches) == 1 else None
        if not match:
            raise ValueError('explicit status line required for replacement')
        scope = entry['scope']
        if scope is not None and (not isinstance(scope, str) or not scope.strip() or any(ord(c)<32 for c in scope)):
            raise ValueError('invalid partial replacement scope')
        status = _next_status(match.group(1), new_id, scope)
        old_status = match.group(0)
        # Only the captured value changes, preserving bullet/label bytes.
        new_status = old_status[:match.start(1)-match.start()] + status
        block_start = text.index(head) + len(head)
        updates.append((block_start + match.start(), block_start + match.end(), new_status))
    for a,b,value in sorted(updates, reverse=True):
        text = text[:a] + value + text[b:]
    header = '## %s · %s · %s\n\n' % (new_id, date, payload['title'])
    block = header + '\n\n'.join('**%s:** %s' % (field, values[field]) for field in FIELDS) + '\n\n**상태:** 유효\n\n'
    first = re.search(r'^## ', text, re.M)
    at = first.start() if first else len(text)
    prefix = text[:at]
    if not prefix.endswith('\n\n'):
        prefix += '\n' if prefix.endswith('\n') else '\n\n'
    return prefix + block + text[at:], new_id

"""Lossless transforms over already-authorized text. No filesystem or policy."""
import datetime
import re
from context_sections import four_sections, nbytes

H2 = re.compile(r'^## [^\n]*', re.M)
ITEM = re.compile(r'^(?:- |\* )', re.M)
CHECKED = re.compile(r'^(?:- |\* )\[x\] ')
UNCHECKED = re.compile(r'^(?:- |\* )\[ \] ')
# What the forms put into an empty section. It is no item: it does not move, and once is enough.
NOTHING = ('- 없음', '* 없음')


def end_in_text(text):
    """text without the blank lines at its end. Between two parts they separate; after the last one they are what
    `git diff --check` reports. The next part brings its own."""
    cut = text.find('\n', len(text.rstrip(' \t\n')))
    return text if cut < 0 else text[:cut + 1]


def sections(text):
    heads = list(H2.finditer(text))
    return [(m.start(), heads[i+1].start() if i+1 < len(heads) else len(text),
             m.group(0), text[m.end():heads[i+1].start() if i+1 < len(heads) else len(text)])
            for i, m in enumerate(heads)]


def item_spans(body):
    heads = list(ITEM.finditer(body))
    for i, match in enumerate(heads):
        end = heads[i+1].start() if i+1 < len(heads) else len(body)
        # H3 headings or plain paragraphs end an item; never move unrelated prose.
        fragment = body[match.start():end]
        boundary = re.search(r'\n(?=### |[^\s\n*\-])', fragment)
        if boundary:
            end = match.start() + boundary.start() + 1
        yield match.start(), end, body[match.start():end]


def context_sizes(text, cfg):
    total = nbytes(text)
    four = nbytes(four_sections(text, cfg['labels']))
    return total, four, total > cfg['context_hard_bytes'] or four > cfg['context_soft_bytes']


# This many finished items stay in CONTEXT.md when the older ones go to the archive, so that the next session still sees
# what was done last. Five lines take about a tenth of the default limit: there is room for many more until the next move.
RECENT_DONE = 5


def _movable(text, labels):
    """(start, end, order) of every item that may go to the archive. The order of a finished one is higher the later it
    was done, since the tools add at the end of the done section; an item ticked in another section has None."""
    spans = []
    for start, _, head, body in sections(text):
        is_done = labels['done'] in head
        is_actions = labels['next'] in head or labels['questions'] in head or '미해결' in head
        if not is_done and not is_actions:
            continue
        for a, b, item in item_spans(body):
            first = item.splitlines()[0]
            has_unfinished_child = bool(re.search(r'^\s*[-*] \[ \] ', item, re.M))
            if not has_unfinished_child and ((is_done and not UNCHECKED.match(first)) or (is_actions and CHECKED.match(first))):
                if '.archive.md' not in first and '-archive.md' not in first and first not in NOTHING:
                    at = start + len(head)
                    spans.append((at + a, at + b, (head == '## ' + labels['done'], at + a) if is_done else None))
    return spans


def _without(text, spans):
    """text without these parts. Every section that lost one says where it went."""
    for start, end, head, body in reversed(sections(text)):
        at, kept = start + len(head), body
        for a, b, _ in reversed(spans):
            if at <= a < end:
                kept = kept[:a - at] + kept[b - at:]
        if kept != body:
            marker = '- 이관 기록: CONTEXT.archive.md 참조\n'
            if marker not in kept:
                kept = kept.rstrip('\n') + '\n' + marker
            text = text[:at] + kept + text[end:]
    return text


def rollover_context(text, cfg):
    if not context_sizes(text, cfg)[2]:
        return text, '', []
    spans = _movable(text, cfg['labels'])
    done = sorted(order for _, _, order in spans if order)
    # The last finished ones stay as far as the whole document keeps within its limit. The limit of the four sections a
    # session starts with has no say in it: finished work is in none of them.
    for stay in range(min(RECENT_DONE, len(done)), -1, -1):
        moving = [span for span in spans if span[2] not in done[len(done) - stay:]]
        result = _without(text, moving)
        if nbytes(result) <= cfg['context_hard_bytes']:
            break
    warnings = []
    if context_sizes(result, cfg)[2]:
        warnings.append('CONTEXT still exceeds soft/hard limits; unfinished content preserved')
    # Exact item bytes are present in the archive fragment, including continuations.
    return result, ''.join(text[a:b] for a, b, _ in moving), warnings


def rollover_log(text, max_lines):
    if len(text.splitlines()) <= max_lines:
        return text, '', []
    # Keep exact block bytes, including historical separators and whitespace.
    markers = list(re.finditer(r'^(?:---[ \t]*\n(?=\s*### )|###[ \t]+\d{4}-\d{2}-\d{2})', text, re.M))
    starts = []
    for match in markers:
        if starts and text[starts[-1]:match.start()].strip() == '---':
            continue
        starts.append(match.start())
    if not starts:
        return text, '', ['SESSION_LOG limit exceeded; unrecognized historical blocks retained']
    prefix = text[:starts[0]]
    blocks = [text[a:starts[i+1] if i+1 < len(starts) else len(text)] for i, a in enumerate(starts)]
    def stamp(block):
        match = re.search(r'^###[ \t]+(\d{4}-\d{2}-\d{2})(?:[ \t]+(\d{2}:\d{2}))?', block, re.M)
        if not match:
            return None
        try:
            return datetime.datetime.strptime(match.group(1) + ' ' + (match.group(2) or '00:00'), '%Y-%m-%d %H:%M')
        except ValueError:
            return None
    # The newest stands on top, so of two blocks of the same minute the lower one is the older.
    ordered = sorted((stamp(block), -i) for i, block in enumerate(blocks) if stamp(block) is not None)
    removed = set()
    for _, i in ((when, -place) for when, place in ordered):
        if len(blocks) - len(removed) <= 1 or len((prefix + ''.join(b for j,b in enumerate(blocks) if j not in removed)).splitlines()) <= max_lines:
            break
        removed.add(i)
    moved = ''.join(b for i,b in enumerate(blocks) if i in removed)
    kept = prefix + ''.join(b for i,b in enumerate(blocks) if i not in removed)
    warnings = ['SESSION_LOG still exceeds line limit; newest/unrecognized blocks retained'] if len(kept.splitlines()) > max_lines else []
    return kept, moved, warnings


def archive_append(existing, moved, title, token=None):
    if not moved:
        return existing
    existing = existing if existing is not None else '# ' + title + '\n'
    # Archive-first retries cannot remove source until its exact bytes are durable.
    marker = '<!-- sm-rollover source-sha256=%s -->\n' % token if token else ''
    if marker and marker in existing:
        return existing
    return existing + ('\n' if not existing.endswith('\n') else '') + '\n' + marker + moved


# Where a record begins: a log block with the line above it or the mark of one move; else an item; else any line.
_BEGINNINGS = tuple(re.compile(pattern, re.M) for pattern in (
    r'^(?:---[ \t]*\n\s*###[ \t]|###[ \t]|<!-- sm-rollover )', r'^[-*] ', r'^'))


def first_part(text, limit):
    """The longest beginning of text that has at most limit bytes and ends where a record does. When that is less than
    half of what fits, because a longer record follows, it ends inside that one: after an item, a line or a character.
    So each part but the last is worth a file of its own."""
    raw = text.encode('utf-8')
    if len(raw) <= limit:
        return text
    head = raw[:limit].decode('utf-8', 'ignore')  # without the character the limit runs through
    for pattern in _BEGINNINGS:
        cut = 0
        for match in pattern.finditer(text):
            if match.start() > len(head):
                break
            cut = match.start()
        if nbytes(text[:cut]) * 2 >= limit:
            return text[:cut]
    return head


def parts(text, limit):
    """text in pieces of at most limit bytes; put together they are text again."""
    out = []
    while text:
        out.append(first_part(text, limit))
        text = text[len(out[-1]):]
    return out


def format_warnings(filename, text, cfg):
    labels = cfg['labels']
    warnings = []
    if filename == 'CONTEXT.md':
        titles = [h[3:] for _, _, h, _ in sections(text)]
        required = [labels[k] for k in ('goal', 'next', 'branches', 'questions', 'done', 'last_session')]
        if any(x not in titles for x in required) or [x for x in titles if x in required] != required:
            warnings.append('R-8.1.3: required context sections/order differ')
        if not re.search(re.escape(labels['updated']) + r'\s*\d{4}-\d{2}-\d{2}', text):
            warnings.append('R-8.1.2: missing update date')
    elif filename == 'SESSION_LOG.md':
        for label in (labels['session_goal'], '**완료:**', '**미완료:**', '**결정:**', '**검증:**', labels['summary']):
            if not re.search('^' + re.escape(label), text, re.M):
                warnings.append('R-8.1.9: missing ' + label)
    return warnings


def merge_context(text, patch, cfg, agent, stamp):
    """Additive intent under lock. Replacements require a caller's exact base."""
    if text is not None and '\r' in text:
        raise ValueError('CRLF CONTEXT requires explicit normalization; source preserved')
    allowed = {'append', 'complete', 'resolve_questions', 'goal', 'last_session', 'expected'}
    if not isinstance(patch, dict) or set(patch) - allowed:
        raise ValueError('unknown context patch key')
    if text is None:
        text = '# CONTEXT\n\n> %s %s | %s\n\n' % (cfg['labels']['updated'], stamp, agent)
        for key in ('goal', 'next', 'branches', 'questions', 'done', 'last_session'):
            text += '## %s\n\n' % cfg['labels'][key]
    labels = cfg['labels']
    append = patch.get('append', {})
    expected = patch.get('expected', {})
    if not isinstance(append, dict) or set(append) - {'next', 'branches', 'questions', 'done'}:
        raise ValueError('invalid append sections')
    if not isinstance(expected, dict) or set(expected) - {'goal', 'last_session'}:
        raise ValueError('invalid expected sections')
    if any(not isinstance(items, list) for items in append.values()):
        raise ValueError('append values must be lists')
    for key in ('complete', 'resolve_questions'):
        if not isinstance(patch.get(key, []), list) or any(not isinstance(x, str) or '\n' in x for x in patch.get(key, [])):
            raise ValueError('invalid exact item selectors')
    edits, completed = [], []
    found = set()
    for a, b, head, body in sections(text):
        key = next((key for key, label in labels.items() if key in ('goal', 'next', 'branches', 'questions', 'done', 'last_session') and label == head[3:]), None)
        if key is None:
            continue
        if key in found:
            raise ValueError('ambiguous duplicate context section')
        found.add(key)
        new = body
        if key in ('goal', 'last_session') and key in patch:
            value = patch[key]
            if not isinstance(value, str) or '\r' in value or re.search(r'^## ', value, re.M):
                raise ValueError('invalid section replacement')
            if new.strip() != expected.get(key, ''):
                raise ValueError('concurrent context change: ' + key)
            new = '\n' + value.strip() + '\n\n'
        selectors = patch.get('complete' if key == 'next' else 'resolve_questions', []) if key in ('next', 'questions') else []
        for selector in selectors:
            matches = [(x,y,item) for x,y,item in item_spans(new) if item.splitlines()[0] == selector]
            if len(matches) != 1 or not UNCHECKED.match(selector):
                raise ValueError('missing/ambiguous incomplete item: ' + selector)
            x,y,item = matches[0]
            if re.search(r'\n[ \t]+[-*] \[ \] ', item):
                raise ValueError('unfinished children must remain in opening sections')
            new = new[:x] + new[y:]
            completed.append(item.replace('[ ]', '[x]', 1))
        for item in append.get(key, []):
            if not isinstance(item, str) or not item.strip() or '\r' in item or re.search(r'^## ', item, re.M):
                raise ValueError('invalid appended item')
            # What is to be done stands there once. What was done may be done again in the same words.
            if (key == 'done' and item.strip() not in NOTHING) or item.strip() not in new.splitlines():
                new = new.rstrip('\n') + '\n' + item.rstrip('\n') + '\n\n'
        if new != body:
            edits.append((a, b, head + new))
    requested = set(append) | {k for k in ('goal', 'last_session') if k in patch}
    if patch.get('complete'):
        requested.add('next')
    if patch.get('resolve_questions'):
        requested.add('questions')
    if requested - found:
        raise ValueError('missing context sections: ' + ','.join(sorted(requested - found)))
    result = text
    for a,b,new in reversed(edits):
        result = result[:a] + new + result[b:]
    if completed:
        done = next(((a,b,h,body) for a,b,h,body in sections(result) if h == '## ' + labels['done']), None)
        if not done:
            raise ValueError('missing completed section')
        a,b,h,body = done
        result = result[:a] + h + body.rstrip('\n') + '\n' + ''.join(completed) + '\n' + result[b:]
    line = '> %s %s | %s' % (labels['updated'], stamp, agent)
    update = re.compile(r'^> ' + re.escape(labels['updated']) + r'[^\n]*$', re.M)
    result = update.sub(lambda m: line, result, count=1)
    return result

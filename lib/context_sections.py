"""핸드오프 문서 섹션 추출 — opener·closer 공용 정본.

opener는 CONTEXT.md의 4섹션만 읽고, closer는 그 4섹션 크기를 재서 롤오버를 판정한다.
두 스킬이 같은 섹션 집합·같은 눈금을 봐야 하므로 구현을 여기 한 곳에만 둔다.
같은 코드를 두 문서에 따로 적어 두면 한쪽만 고쳐져 두 스킬이 서로 다른 섹션을 읽게 될 수 있다.
그래서 일치를 문서 규율이 아니라 코드 한 곳으로 강제한다.

python3.9 호환. PyYAML 등 외부 의존 없음.
"""
import re

# Label values are owned by harness_config; only parsing syntax lives here.
HEADER_SPLIT = r'^(## [^\n]*)$'


def split_sections(text):
    """(헤더줄, 본문) 튜플 리스트. 헤더줄은 '## ...' 원문 그대로."""
    parts = re.split(HEADER_SPLIT, text, flags=re.M)
    return [(parts[i], parts[i + 1]) for i in range(1, len(parts), 2)]


def _matches(header, needles):
    return any(k in header for k in needles)


def four_sections(text, labels=None):
    """First matching H2 per label, including H3 children (R-8.1.4).

    The legacy unresolved alias and warning-only transition remain bounded;
    duplicate H2 sections cannot expand the fixed opening budget.
    """
    if labels is None:
        # Labels do not depend on the hub layout; the core owns their default values.
        from harness_config import default_labels
        labels = default_labels()
    needles = [labels[k] for k in ('goal', 'next', 'branches', 'questions')]
    sec = split_sections(text)
    selected = set()
    found_questions = False
    for n, needle in enumerate(needles):
        for i, (h, _) in enumerate(sec):
            if needle in h or (n == 3 and '미해결' in h):
                selected.add(i)
                found_questions |= n == 3
                break
    kept = [h + b.rstrip() for i, (h, b) in enumerate(sec) if i in selected]
    if not found_questions:
        summary = labels['last_session']
        first = next((b for h, b in sec if summary in h), '')
        warn = [line for line in first.splitlines() if '⚠' in line]
        if warn:
            kept.append('## ' + labels['questions'] + ' (섹션 없음 — 마지막 세션 요약의 ⚠ 줄만 스캔)\n' + '\n'.join(warn))
    return '\n'.join(kept)


def section_bytes(text, needle):
    section = next((h + b.rstrip() for h, b in split_sections(text) if needle in h), '')
    return nbytes(section)


def nbytes(s):
    return len(s.encode('utf-8'))


# ─────────────────────────────────────────────────────────────
# DECISIONS.md — 유효 결정 + 본문 ⚠ 블록
# ─────────────────────────────────────────────────────────────
# Shared hub parser is injected by the harness bridge. Unit histories keep
# their own IDs and never acquire HUB aliases.
_STATUS = r'^[ \t]*(?:-[ \t]*)?\*\*상태[:：]?\*\*[:：]?[ \t]*(.+)$'


def _hub_header(record):
    header = record.header.removeprefix('## ')
    if header.startswith(record.id):
        return header
    legacy, separator, suffix = header.partition(' · ')
    return record.id + ' [' + legacy + ']' + (separator + suffix if separator else '')


# 유효로 시작하면 뒤에 설명이 붙어도 유효하다(`유효 — 2027년까지`). 다른 낱말(`유효하지 않음`, `유효기간 지남`)은 아니다.
_IN_FORCE = re.compile(r'유효(?!\w)|부분 대체됨\(')


def in_force(status):
    return _IN_FORCE.match(status) is not None


def decision_lines(text, hub_parser=None):
    """Effective decisions and warnings; retain remaining scope of partials."""
    return list_decisions(text, hub_parser)[0]


def list_decisions(text, hub_parser=None):
    """(rows of decision_lines, how many are left out by reason). Nothing is left out without being counted."""
    if hub_parser:
        records = [(_hub_header(r), r.status, r.body, r.stub)
                   for r in hub_parser(text, 'DECISIONS.md')]
    else:
        records = []
        for block in re.split(r'^## ', text, flags=re.M)[1:]:
            head = block.splitlines()[0].strip()
            m = re.search(_STATUS, block, flags=re.M)
            status = m.group(1).strip().rstrip('.') if m else None
            records.append((head, status, block, '이동됨 →' in head))
    out, left = [], {}
    for head, status, body, stub in records:
        warn = '⚠' in body and not stub
        if not stub and ((status and in_force(status)) or warn):
            out.append((head, status or '(상태 없음)', warn))
            continue
        reason = '옮겨짐' if stub else '상태 줄 없음' if not status else '대체됨' if status.startswith('대체됨') else '그 밖의 상태'
        left[reason] = left.get(reason, 0) + 1
    return out, left


# How much of a title and of a status is shown when a list would be longer than one read hands out.
SHORT = 160


def fitting_lines(rows, limit):
    """(lines of a decision list of at most limit bytes, whether some were shortened, how many rows are not shown).
    The rows stand as in the document, the newest first, so what does not fit are the oldest."""
    def lines(show):
        return ['%s — %s%s' % (show(head), show(status), ' ⚠' if warn else '') for head, status, warn in rows]
    whole = lines(str)
    if sum(nbytes(line) + 1 for line in whole) <= limit:
        return whole, False, 0
    short, used = lines(lambda text: text if len(text) <= SHORT else text[:SHORT - 1] + '…'), 0
    for number, line in enumerate(short):
        used += nbytes(line) + 1
        if used > limit:
            return short[:number], short != whole, len(short) - number
    return short, True, 0


def left_out_text(left):
    """'3건(대체됨 2 · 상태 줄 없음 1)', or '' when nothing was left out."""
    return '%d건(%s)' % (sum(left.values()), ' · '.join('%s %d' % item for item in left.items())) if left else ''

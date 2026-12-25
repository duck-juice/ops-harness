"""The lessons ledger (LESSONS.md): read every line, pick at most one proposal, mark it as asked.

Which lines exist and what they say is the agent's judgment. This module only orders them, words the
proposal and adds ` | 물음 <date>` to the chosen line; every other byte of the file stays.
"""
import datetime
import re
from pathlib import Path

from handoff_io import atomic_write, file_lock
from harness_paths import canonical, resolved

NAME = 'LESSONS.md'
MAX_BYTES = 1024 * 1024
DECISIONS = 'DECISIONS.md'
HUB = 'hub'  # the name the evidence carries for the hub's own work
DATE = r'\d{4}-\d{2}-\d{2}'
LINE = re.compile(r'- (L-\d+) \| (후보\*?|적용 ' + DATE + r'|거절(?: ' + DATE + r')?) \| (\d+)회 \| (.+?) \| (?=' + DATE + r' [^"|]+ ")(.+)\Z')
START = DATE + r' [^"|]+? "|(?:지킴|어김|물음) ' + DATE + r'|넣을 곳 '
# The text of a quote may hold quotes of its own: it ends where another part or the end of the line follows.
PART = re.compile(r'(?:(?P<date>' + DATE + r') (?P<project>[^"|]+?) "(?P<quote>.*?)"|(?P<mark>지킴|어김|물음) (?P<on>' + DATE
                  + r')|넣을 곳 (?P<place>[^|]+?))(?=\s*\Z|\s*[|/,]\s*(?:' + START + r')|\s+(?:지킴|어김|물음) ' + DATE + r')')
GAP = re.compile(r'[\s|/,]*')
TEXT = {
    'ko': {'head': '제안 %s: %s', 'evidence': '근거: ', 'place': '넣을 곳: ', 'policy': '허브 정책 "배운 규칙"',
           'ask': '넣을까요? (네 / 고쳐서 / 아니요)', 'unknown': '정하지 않음(근거의 프로젝트를 알 수 없음)',
           'which': '어느 프로젝트의 규칙인가요? (프로젝트 이름 / 아니요)', 'out': '제안 %s(빼기): %s', 'broken': '적용 %s, 어김 %s',
           'where': '있는 곳: ', 'drop': '뺄까요? (네 / 고쳐서 / 아니요)'},
    'en': {'head': 'Proposal %s: %s', 'evidence': 'Evidence: ', 'place': 'Where it goes: ', 'policy': '"Learned rules" in the hub policy',
           'ask': 'Shall I add it? (yes / with changes / no)', 'unknown': 'not decided (the project in the evidence is not known)',
           'which': 'Which project is this rule for? (project name / no)', 'out': 'Proposal %s (removal): %s', 'broken': 'applied %s, broken %s',
           'where': 'Where it is: ', 'drop': 'Shall I remove it? (yes / with changes / no)'},
}


class Lesson:
    """One well-formed line. Dates are ISO text, so they compare in order."""
    def __init__(self, index, match):
        self.index = index
        self.id, self.status, count, self.rule, rest = match.groups()
        self.evidence, self.marks, self.place = [], {'지킴': [], '어김': [], '물음': []}, None
        at = 0
        while at < len(rest):
            part = PART.match(rest, at)
            if part is None:
                raise ValueError('근거나 표시를 읽을 수 없음')
            if part['date']:
                self.evidence.append((valid_date(part['date']), part['project'], part['quote']))
            elif part['mark']:
                self.marks[part['mark']].append(valid_date(part['on']))
            else:
                self.place = part['place'].strip()
            at = GAP.match(rest, part.end()).end()
        self.applied = valid_date(self.status.split()[1]) if self.status.startswith('적용') else None
        self.times = len({(date, canonical(project)) for date, project, _ in self.evidence})
        self.projects = {canonical(project) for _, project, _ in self.evidence}
        self.count_differs = int(count) != self.times
        self.asked = max(self.marks['물음'], default='')
        self.broken = [day for day in self.marks['어김'] if self.applied and day > self.applied]

    @property
    def number(self):
        return int(self.id[2:])

    def rank(self):
        """Which kind of proposal this line could be: 0 broken rule, 1 told to keep, 2 seen again or met by a second
        project, None nothing."""
        if self.applied:
            return 0 if len(self.broken) >= 2 else 2 if self.widens() else None
        if self.status == '후보*':
            return 1
        return 2 if self.status == '후보' and self.times >= 2 else None

    def widens(self):
        """A rule kept in one project's decisions that a second project has met: the hub is asked about anew."""
        return bool(self.applied) and len(self.projects) >= 2 and (self.place or '').endswith(DECISIONS)

    def last(self):
        if self.applied and len(self.broken) >= 2 or self.applied and not self.widens():
            return max(self.broken, default='')
        return max(date for date, _, _ in self.evidence)

    def due(self):
        """Never asked, or it happened again on a later day than the last time it was asked."""
        return self.rank() is not None and self.last() > self.asked

    def unanswered(self):
        """Asked and still open. Answering changes the status or the date after it."""
        return bool(self.asked) and (self.asked > self.applied if self.applied else self.status.startswith('후보'))

    def place_for(self, projects):
        """Where an approved rule would go: (project or None, is the hub policy). (None, False): nobody can tell.

        The hub policy, which every project reads, takes a rule only on a positive sign: evidence that says `hub`,
        or two registered projects. A name that is not registered says nothing about where the rule belongs."""
        registered = {canonical(name): name for name in (self.projects - {HUB} if projects is None else projects)}
        known = [registered[name] for name in self.projects if name in registered]
        if len(known) >= 2:
            return None, True
        if any(name not in registered and name != HUB for name in self.projects):
            return None, False
        if HUB in self.projects and HUB not in registered:
            return None, True
        return known[0], False

    def project_place(self, project):
        """The place written on the line, when it is this project's decisions or one of its runbooks."""
        written = re.fullmatch(r'(.+?) (%s|runbooks/[^/]+\.md)' % re.escape(DECISIONS), self.place or '')
        return self.place if written and canonical(written[1]) == canonical(project) else project + ' ' + DECISIONS

    def proposal(self, lang, projects=None):
        """The four lines. projects: the registered names; None takes every name but `hub` in the evidence for one."""
        words = TEXT[lang]
        if self.applied and not (self.widens() and len(self.broken) < 2):
            return '\n'.join((words['out'] % (self.id, self.rule),
                              words['evidence'] + words['broken'] % (self.applied, ', '.join(self.broken)),
                              words['where'] + (self.place if self.place and len(self.projects) == 1 else words['policy']),
                              words['drop']))
        # What one project met stays with that project; the same thing in two projects belongs to the policy.
        project, policy = self.place_for(projects)
        place = words['policy'] if policy else self.project_place(project) if project else words['unknown']
        return '\n'.join((words['head'] % (self.id, self.rule),
                          words['evidence'] + ' / '.join('%s %s "%s"' % item for item in self.evidence),
                          words['place'] + place, words['ask'] if policy or project else words['which']))


def valid_date(text):
    try:
        datetime.date.fromisoformat(text)
    except ValueError:
        raise ValueError('날짜가 올바르지 않음') from None
    return text


def parse(text):
    """(lessons, notices). A line that cannot be read, or a number used twice, is reported and never picked."""
    lessons, notices = [], []
    for index, raw in enumerate(text.split('\n')):
        line = raw.strip().lstrip('\ufeff')
        if not line or line.startswith('#'):
            continue
        match = LINE.match(line)
        try:
            if match is None:
                raise ValueError('형식이 다름')
            lessons.append(Lesson(index, match))
        except ValueError as exc:
            notices.append('%d째 줄: %s' % (index + 1, exc))
    numbers = [lesson.number for lesson in lessons]
    for lesson in lessons:
        if numbers.count(lesson.number) > 1:
            notices.append('%d째 줄: 번호 %s가 겹침' % (lesson.index + 1, lesson.id))
        elif lesson.count_differs:
            notices.append('%d째 줄: %s의 횟수가 근거와 다름(근거로 세면 %d회)' % (lesson.index + 1, lesson.id, lesson.times))
    return [lesson for lesson in lessons if numbers.count(lesson.number) == 1], notices


def choose(lessons):
    """The one proposal of this closing: by kind, then what was never asked, then the lower number."""
    return min((lesson for lesson in lessons if lesson.due()),
               key=lambda lesson: (lesson.rank(), bool(lesson.asked), lesson.number), default=None)


def mark(text, lesson, today):
    """Evidence dated ahead of this clock moves the mark along, or the same evidence would ask at every closing."""
    lines = text.split('\n')
    body = lines[lesson.index]
    ending = '\r' if body.endswith('\r') else ''
    lines[lesson.index] = body[:len(body) - len(ending)] + ' | 물음 ' + max(today, lesson.last()) + ending
    return '\n'.join(lines)


class Ledger:
    def __init__(self, root, relative, timeout):
        self.root, self.relative, self.timeout = Path(root), relative, timeout
        self.path = self.root / relative

    def validate(self):
        """The file itself inside the hub: no symlink on the way, a regular file if it is there."""
        if resolved(self.path) != self.root.resolve() / self.relative:
            raise ValueError('symlink ledger refused')
        if not self.path.parent.is_dir() or (self.path.exists() and not self.path.is_file()):
            raise ValueError('ledger unavailable')

    def read(self):
        self.validate()
        if not self.path.exists():
            return ''
        if self.path.stat().st_size > MAX_BYTES:
            raise ValueError('ledger too large')
        try:
            return self.path.read_bytes().decode('utf-8')
        except UnicodeDecodeError:
            raise ValueError('ledger is not UTF-8') from None

    def propose(self, today, also=lambda lesson: None):
        """(lesson or None, notices). The mark is on disk before anything is shown; also() runs under the same lock."""
        with file_lock(self.path, self.timeout, self.validate):
            text = self.read()
            lessons, notices = parse(text)
            lesson = choose(lessons)
            if lesson:
                atomic_write(self.path, mark(text, lesson, today), self.validate)
            also(lesson)
        return lesson, notices

    def pending(self):
        lessons, notices = parse(self.read())
        return [lesson for lesson in lessons if lesson.unanswered()], notices

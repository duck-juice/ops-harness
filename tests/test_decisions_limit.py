#!/usr/bin/env python3
"""A decisions document grows past what one read hands out: adding, listing, opening and reading one decision go on."""
import concurrent.futures
import json
import os
import random
import re
import time
import unittest
from unittest.mock import patch
from record_support import Base, DEFAULT_DOCS, LIMIT
from sm_support import CANARY, DECISIONS, hub_doc, ops, output_path, registry, run, run_many, unit
from context_sections import list_decisions
from decision_writer import _next_status
from ops_runtime_core import (BodyReadFailure, BoundsExceeded, MAX_DECISIONS_BYTES, PolicyBlocked, PolicyGuard, bounded_section,
                              extract_decision, extract_section, load_hub_registry)

PAYLOAD = dict(title='배송비는 서버가 계산한 값만 보여 준다', agreement='화면에서 따로 계산하지 않는다', decision='서버 값만 쓴다', rejected='화면 계산', reason='두 값이 어긋난 적이 있다')


def decision(number, size=0, status='유효', prefix='D-'):
    text = '## %s%04d · 2031-01-01 · 결정 %d\n\n**결정:** MARK-%d- %s\n\n**상태:** %s\n\n' % (prefix, number, number, number, '%s', status)
    return text % ('가' * max(0, (size - len(text.encode()) + 2) // 3))


def document(count, size, **options):
    return '# DECISIONS\n\n' + ''.join(decision(n, size, **options) for n in range(count, 0, -1))


class Decisions(Base):
    def setUp(self):
        super().setUp()
        self.path = self.root / 'alpha/DECISIONS.md'
        self.hub_path = hub_doc(self.root, 'DECISIONS.md')

    def add(self, path=None, *options, **changes):
        return run(self.root, 'sm-decision-write', path or self.path, *options, stdin=json.dumps(dict(PAYLOAD, **changes)))

    def guard(self):
        return PolicyGuard(self.root, load_hub_registry(self.root))


class Growing(Decisions):
    def test_past_the_limit_everything_goes_on_in_a_project_and_in_the_hub(self):
        for path, source, prefix in ((self.path, ['alpha'], 'D-'), (self.hub_path, ['--hub'], 'HUB-D-')):
            with self.subTest(source=source):
                start = document(180, 1090, prefix=prefix)
                path.write_text(start)
                self.assertTrue(LIMIT - 5000 < path.stat().st_size < LIMIT, path.stat().st_size)
                results = run_many(self.root, [('sm-decision-write', [path], json.dumps(dict(PAYLOAD, title='NEW-%d-' % n))) for n in range(20)])
                self.assertEqual([r.stdout.strip() for r in results], [prefix + '%04d' % n for n in range(181, 201)], results[-1].stderr)
                self.assertGreater(path.stat().st_size, LIMIT)
                self.assertTrue(path.read_text().endswith(start.split('\n\n', 1)[1].rstrip('\n') + '\n'))  # nothing old changed
                listed = self.ok(run(self.root, 'sm-decisions', *source)).stdout.splitlines()
                self.assertEqual([line.split(' ')[0] for line in listed], [prefix + '%04d' % n for n in range(200, 0, -1)])
                brief = self.ok(run(self.root, 'sm-brief', *source)).stdout
                self.assertIn('**주요 결정:** %s0200 · %s0199' % (prefix, prefix), brief)
                self.assertIn('(유효 200건 중 최근 5)', brief)
                for number in (200, 90, 1):
                    one = self.ok(run(self.root, 'sm-read', *source, '--path', 'DECISIONS.md', '--section', prefix + '%04d' % number)).stdout
                    self.assertEqual(re.findall(r'^## (\S+)', one, re.M), [prefix + '%04d' % number])
                # The whole document is not handed out, and the refusal says what to do instead.
                whole = run(self.root, 'sm-read', *source, '--path', 'DECISIONS.md')
                self.assertEqual((whole.returncode != 0, whole.stdout), (True, ''))
                self.assertIn('E_BOUNDS_EXCEEDED', whole.stderr)
                self.assertIn('--section <decision ID>, or list them with sm-decisions', whole.stderr)
                dry = self.ok(self.add(path, '--dry-run', title='DRY'))
                self.assertIn('DRY', dry.stdout)
                self.assertNotIn('MARK-', dry.stdout)
        answer = json.loads(ops(self.root, 'read', 'alpha', 'DECISIONS.md', '--json').stdout)
        self.assertEqual(answer['error']['code'], 'E_BOUNDS_EXCEEDED')
        self.assertIn('--section <decision ID>', answer['error']['message'])
        self.assertEqual(json.loads(ops(self.root, 'read', 'alpha', 'DECISIONS.md', '--json', '--section', 'D-0090').stdout)['data']['content'], decision(90, 1090))
        entry = json.loads(ops(self.root, 'context', 'alpha', '--json').stdout)['data']['handoff_manifest'][1]
        self.assertEqual((entry['relative_path'], entry['over_limit']), ('DECISIONS.md', True))

    def test_the_new_limit_is_not_crossed(self):
        body = document(1, 2_000_000) + 'z' * 100
        for room, saved in ((3000, True), (100, False)):
            with self.subTest(room=room):
                self.path.write_text(body + 'y' * (MAX_DECISIONS_BYTES - room - len(body.encode()) - 1) + '\n')
                before = self.path.read_bytes()
                self.assertEqual(len(before), MAX_DECISIONS_BYTES - room)
                result = self.add()
                self.assertEqual((result.returncode == 0, self.path.read_bytes() == before), (saved, not saved), result.stderr)
                if not saved:
                    self.assertIn('nothing was saved, DECISIONS.md would be too long to read again (at most %d bytes)' % MAX_DECISIONS_BYTES, result.stderr)
                self.ok(run(self.root, 'sm-decisions', 'alpha'))
        # To the byte: what is read is what may be written.
        guard = self.guard()
        for size in (MAX_DECISIONS_BYTES, MAX_DECISIONS_BYTES + 1):
            self.path.write_bytes(b'x' * size)
            if size == MAX_DECISIONS_BYTES:
                self.assertEqual(len(guard.read_for_tool('alpha', 'DECISIONS.md')), size)
            else:
                with self.assertRaises(BoundsExceeded):
                    guard.read_for_tool('alpha', 'DECISIONS.md')

    def test_one_decision_is_bounded_as_every_read_is(self):
        head, end = '## D-0001 · 2031-01-01 · t\n', '\n'
        for size in (LIMIT, LIMIT + 1):
            self.path.write_text('# DECISIONS\n\n' + decision(2) + head + 'x' * (size - len(head.encode()) - 1) + end)
            answer = ops(self.root, 'read', 'alpha', 'DECISIONS.md', '--json', '--section', 'D-0001')
            self.assertEqual(answer.returncode, 0 if size == LIMIT else 5, answer.stdout[:200])

    def test_sessions_deciding_at_once(self):
        self.path.write_text(document(182, 1090))
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            results = list(pool.map(lambda n: self.add(title='NEW-%d-' % n), range(8)))
        self.assertEqual(sorted(r.stdout.strip() for r in results), ['D-%04d' % n for n in range(183, 191)], [r.stderr for r in results])
        self.assertEqual([self.path.read_text().count('NEW-%d-' % n) for n in range(8)], [1] * 8)


class Boundary(Decisions):
    """Only a registered DECISIONS.md that is a file of its own is read past the limit, and never handed out whole."""

    def test_other_documents_and_links_keep_the_old_limit(self):
        big = document(200, 1100)
        (self.root / 'alpha/notes.md').write_text(big)
        docs = ['DECISIONS.md', 'CONTEXT.md', 'SESSION_LOG.md', 'DECISIONS.archive.md', 'NOTES-DECISIONS.md']
        registry(self.root, [unit('alpha', handoff_docs=docs)])
        guard = self.guard()
        for name in docs:
            path = self.root / 'alpha' / name
            for shape in ('file', 'link', 'hard link'):
                with self.subTest(name=name, shape=shape):
                    if os.path.lexists(path):
                        path.unlink()
                    path.write_text(big) if shape == 'file' else path.symlink_to('notes.md') if shape == 'link' else os.link(path.with_name('notes.md'), path)
                    own = name == 'DECISIONS.md' and shape == 'file'
                    for call in (lambda: guard.read('alpha', name, section='D-0007')[0]['content'], lambda: guard.read_for_tool('alpha', name)):
                        if own:
                            self.assertIn('MARK-7-', call())
                        else:
                            with self.assertRaises(BoundsExceeded):
                                call()
                    with self.assertRaises(BoundsExceeded):
                        guard.read('alpha', name)

    def test_denied_unregistered_and_another_project(self):
        self.path.write_text(document(200, 1100))
        beta = self.root / 'beta'
        beta.mkdir()
        (beta / 'DECISIONS.md').write_text(CANARY)
        for units in ([unit('alpha', do_not_read=['alpha/DECISIONS.md'])], [unit('alpha', handoff_docs=['CONTEXT.md'])]):
            registry(self.root, units)
            guard = self.guard()
            for call in (lambda: guard.read('alpha', 'DECISIONS.md', section='D-0007'), lambda: guard.read_for_tool('alpha', 'DECISIONS.md')):
                with self.assertRaises(PolicyBlocked):
                    call()
            for tool in ('sm-decisions', 'sm-brief'):
                self.assertNotIn('D-0007', run(self.root, tool, 'alpha').stdout)
        registry(self.root, [unit('alpha'), unit('beta')])
        with self.assertRaises(PolicyBlocked):
            self.guard().read_for_tool('alpha', '../beta/DECISIONS.md')

    def test_high_project_keeps_the_ledger(self):
        self.path.write_text(document(200, 1100))
        registry(self.root, [unit('alpha', sensitivity='high')])
        ledger = output_path(self.root, 'high_confirm')
        guard = self.guard()
        with patch('ops_runtime_core.os.open', side_effect=AssertionError('opened')):
            for call in (lambda: guard.read_for_tool('alpha', 'DECISIONS.md'), lambda: guard.read('alpha', 'DECISIONS.md', section='D-0007')):
                with self.assertRaises(PolicyBlocked):
                    call()
        self.assertFalse(ledger.exists())
        for tool in ('sm-decisions', 'sm-brief'):
            self.assertNotEqual(run(self.root, tool, 'alpha').returncode, 0)
        self.assertFalse(ledger.exists())
        self.assertIn('D-0007', self.ok(run(self.root, 'sm-decisions', 'alpha', '--confirm-high', 'list the decisions')).stdout)
        rows = [json.loads(line) for line in ledger.read_text().splitlines()]
        self.assertEqual([(row['command'], row['paths'], row['reason']) for row in rows],
                         [('context', [], 'list the decisions'), ('read', ['DECISIONS.md'], 'list the decisions')])
        with patch.object(guard, '_ledger', side_effect=OSError), patch('ops_runtime_core.os.read', side_effect=AssertionError('read before the ledger')):
            with self.assertRaises(OSError):
                guard.read_for_tool('alpha', 'DECISIONS.md', 'list the decisions')


class OneDecision(unittest.TestCase):
    """--section D-0003 gives the decision D-0003 and not one that names it."""
    TEXT = ('# DECISIONS\n\n## D-0005 · 2031 · D-0003을 고침 — D-0001 참고\nfive\n```\n## not a heading\nstill five\n```\nend of five\n\n'
            '## D-0004 · 2031 · unclosed\n```\nfour\n\n## D-0003 · 2031 · 배송비\n**상태:** 대체됨(→D-0005)\n\n## 덧붙임\nnot a decision\n\n'
            '## D-0002: 콜론\ntwo\n\n## D-00012 · odd\nodd\n\n## D-0001\none\n')

    def section(self, asked, name='DECISIONS.md', text=None):
        return bounded_section(name, text or self.TEXT, asked)

    def test_by_its_own_number(self):
        for asked, expected in (('D-0005', 'five\n```\n## not a heading\nstill five\n```\nend of five'), ('D-0004', '```\nfour'),
                                ('D-0003', '**상태:** 대체됨(→D-0005)'), ('D-0002', 'two'), ('D-0001', 'one')):
            text = self.section(asked)
            self.assertTrue(text.startswith('## ' + asked), text)
            self.assertEqual(text.split('\n', 1)[1].strip(), expected)
        # As people write it, with the separator or the beginning of the title.
        for asked in ('D-0003 ·', ' D-0003 ', 'D-0003 · 2031 · 배송비', 'D-0003 · 배송비'):
            self.assertEqual(self.section(asked), self.section('D-0003'))
        for asked in ('D-0009', 'D-000', 'D-00', 'D-00055', 'D-0003 · 다른 제목', 'HUB-D-0003', 'D-0005x'):
            with self.subTest(asked), self.assertRaises(BodyReadFailure):
                self.section(asked)

    def test_by_words_as_before(self):
        text = self.TEXT.replace('## D-0004 · 2031 · unclosed\n```\n', '## D-0004 · 2031 · closed\n')
        self.assertTrue(self.section('배송비', text=text).startswith('## D-0003'))
        self.assertTrue(self.section('덧붙임', text=text).startswith('## 덧붙임'))
        self.assertTrue(self.section('D-0003', name='CONTEXT.md').startswith('## D-0005'))  # other documents keep their rule

    def test_two_of_one_number_are_both_given(self):
        text = '# DECISIONS\n\n## D-0014 · a\nfirst\n\n## D-0002 · b\nx\n\n## D-0014 · c\nsecond\n'
        self.assertEqual(self.section('D-0014', text=text), '## D-0014 · a\nfirst\n\n## D-0014 · c\nsecond\n')

    def test_a_heading_in_a_closed_code_block_is_text(self):
        real = '## D-0001 · 2031 · real\none\n'
        for fence, inner in (('```', ''), ('~~~', ''), ('````', '```\n'), ('```text', '')):
            close = fence.rstrip('tex')
            example = '%s\n%s## D-0001 · 날짜 · 제목\n**결정:** EXAMPLE\n%s%s\nafter the code\n' % (fence, inner, inner, close)
            text = '# DECISIONS\n\n## D-0003 · 2031 · format\n' + example + '\n## D-0002 · 2031 · x\ntwo\n\n' + real
            with self.subTest(fence=fence, inner=inner):
                self.assertEqual(self.section('D-0003', text=text), '## D-0003 · 2031 · format\n' + example + '\n')
                self.assertEqual(self.section('D-0001', text=text), real)
                self.assertEqual(self.section('D-0002', text=text), '## D-0002 · 2031 · x\ntwo\n\n')

    def test_a_forgotten_fence_hides_no_decision(self):
        """Read from the top, the fence that opens the next block would close the forgotten one."""
        def text(*forgets):
            body = lambda n: '```\ncode %d\n' % n + ('' if n in forgets else '```\nafter %d\n' % n)
            return '# DECISIONS\n\n' + ''.join('## D-%04d · 2031 · t\n%s\n' % (n, body(n)) for n in range(6, 0, -1))
        for forgets in ((), (6,), (4,), (1,)):
            for number in range(1, 7):
                with self.subTest(forgets=forgets, asked=number):
                    one = self.section('D-%04d' % number, text=text(*forgets))
                    self.assertEqual(one.count('## '), 1)
                    self.assertIn('code %d\n' % number, one)
                    self.assertEqual('after %d\n' % number in one, number not in forgets)
        # Two forgotten ones look like a pair. Then a decision may come with the ones after it, but it does come.
        for number in range(1, 7):
            self.assertIn('## D-%04d · 2031 · t\n```\ncode %d\n' % (number, number), self.section('D-%04d' % number, text=text(5, 3)))
        # An example in a block and a forgotten fence further down.
        example = '# DECISIONS\n\n## D-0009 · f\n```\n## D-0001 · 제목\n```\nafter the code\n\n'
        self.assertIn('after the code', self.section('D-0009', text=example + text(1).split('\n\n', 1)[1]))

    def test_headings_people_write(self):
        """What the title of v0.3.1 found by its own number is found: the first number of a heading is its own."""
        for heading in ('## D-0003. 배송비', '## D-0003— 배송비', '## D-0003-배송비', '## D-0003, 배송비', '## D-0003(배송비)', '## [D-0003] 배송비', '## **D-0003** 배송비', '## `D-0003` 배송비',
                        '## ✅ D-0003 배송비', '## 2026-01-01 · D-0003 · 배송비', '## (2026.1.1) D-0003 배송비', '## 결정 D-0003: 배송비', '## 배송비 (D-0003)', '## **[D-0003]** 배송비 — D-0004를 고침'):
            text = '# DECISIONS\n\n## D-0009 · D-0003을 고침\nnine\n\n%s\nthree\n\n## D-0002 · x (D-0003)\ntwo\n' % heading
            with self.subTest(heading):
                self.assertEqual(self.section('D-0003', text=text), heading + '\nthree\n\n')
                self.assertEqual(self.section('D-0003 · 배송비', text=text), heading + '\nthree\n\n')
                self.assertEqual(self.section('D-0002', text=text), '## D-0002 · x (D-0003)\ntwo\n')
                if 'D-0004' in heading:
                    with self.assertRaises(BodyReadFailure):
                        self.section('D-0004', text=text)
        text = '# DECISIONS\n\n## D-003 · 배송비\nthree\n\n## D-0003 · 다른 것\nother\n\n## [D-0003] 덧붙임\nmore\n'
        self.assertEqual(self.section('D-003', text=text), '## D-003 · 배송비\nthree\n\n')
        self.assertEqual(self.section('D-0003', text=text), '## D-0003 · 다른 것\nother\n\n')  # the plain form first

    def test_against_the_search_of_the_version_before(self):
        """Random documents. extract_section is what v0.3.1 answered every question with."""
        r, found = random.Random(5), 0
        pieces = ['## D-%04d · 제목', '## D-%04d. 제목', '## [D-%04d] 제목', '## 2031-01-01 · D-%04d', '```', '```', '````', '~~~', '```text', 'text', 'text', '## 덧붙임']
        for _ in range(4000):
            lines = [r.choice(pieces) for _ in range(r.randint(1, 14))]
            text = ''.join((line % r.randint(1, 4) if '%' in line else line) + '\n' for line in lines)
            for asked in ('D-0001', 'D-0002'):
                try:
                    before = extract_section(text, asked)
                except BodyReadFailure:
                    before = None
                try:
                    now = extract_decision(text, asked)
                except BodyReadFailure:
                    now = None
                self.assertEqual(now is not None, any(asked in line for line in text.split('\n')), text)  # and so whatever is listed
                if before is not None and text.count(asked) == 1:
                    found += 1
                    self.assertTrue(now.startswith(before.split('\n', 1)[0] + '\n'), text)
        self.assertGreater(found, 500)

    def test_a_long_document_takes_no_time(self):
        for text in (document(3600, 1100), '# DECISIONS\n\n' + '```\n## D-0002 · x\n' * 100_000 + '## D-0001 · y\n'):
            started = time.monotonic()
            self.assertIn('D-0001', self.section('D-0001', text=text))
            self.assertLess(time.monotonic() - started, 10)

    def test_hub_numbers_old_and_new(self):
        text = '# DECISIONS\n\n## HUB-D-0002 · names D-0001\ntwo\n\n## D-0001 · old form\none\n'
        for asked, body in (('HUB-D-0002', 'two'), ('D-0002', 'two'), ('HUB-D-0001', 'one'), ('D-0001', 'one')):
            self.assertEqual(extract_decision(text, asked, hub=True).split('\n')[1], body)
        with self.assertRaises(BodyReadFailure):
            extract_decision(text, 'D-0002')  # a project has numbers of its own


class Listed(Decisions):
    STATUSES = ['유효', '유효.', '유효 — 2027년까지만', '유효(일부는 D-0001)', '유효, 확인 필요', '부분 대체됨(→D-0001: 요금)', '대체됨(→D-0001)', '유효하지 않음', '유효기간 지남',
                '보류', '승인 필요', None]

    def text(self):
        return '# DECISIONS\n\n' + ''.join(decision(n, status=status or '') if status else '## D-%04d · 결정 %d\n본문\n\n' % (n, n)
                                          for n, status in zip(range(len(self.STATUSES), 0, -1), self.STATUSES))

    def test_in_force_with_a_note_is_listed_and_what_is_left_out_is_counted(self):
        self.path.write_text(self.text())
        self.hub_path.write_text(self.text().replace('## D-', '## HUB-D-'))
        for source in (['alpha'], ['--hub']):
            result = self.ok(run(self.root, 'sm-decisions', *source))
            lines = result.stdout.splitlines()
            self.assertEqual(len(lines), 6, lines)
            self.assertIn('유효 — 2027년까지만', lines[2])
            self.assertIn('목록에서 뺀 결정 6건(대체됨 1 · 그 밖의 상태 4 · 상태 줄 없음 1)', result.stderr)
            brief = next(line for line in self.ok(run(self.root, 'sm-brief', *source)).stdout.splitlines() if line.startswith('**주요 결정:**'))
            for part in ('0010 [유효 — 2027년까지만]', '(유효 6건 중 최근 5)', '뺀 결정 6건'):
                self.assertIn(part, brief)

    def test_nothing_is_said_when_nothing_is_left_out(self):
        self.path.write_text(document(3, 0))
        self.assertNotIn('뺀 결정', self.ok(run(self.root, 'sm-decisions', 'alpha')).stderr)
        self.assertNotIn('뺀 결정', self.ok(run(self.root, 'sm-brief', 'alpha')).stdout)

    def test_the_list_hands_out_no_more_than_a_read_does(self):
        long = '긴 제목 ' * 300
        shapes = {'many': [('결정 %d' % n, '유효') for n in range(1, 5001)], 'long titles': [(long, '유효')] * 900,
                  'long statuses': [('결정', '부분 대체됨(→D-0001: %s)' % long)] * 900, 'one title without an end': [('가' * 100_000, '유효'), ('결정', '유효')]}
        for name, decisions in shapes.items():
            text = '# DECISIONS\n\n' + ''.join('## D-%04d · %s\n**상태:** %s\n\n' % (n, title, status)
                                                for n, (title, status) in zip(range(len(decisions), 0, -1), decisions))
            self.path.write_text(text)
            self.hub_path.write_text(text)
            for source in (['alpha'], ['--hub']):
                with self.subTest(name, source=source):
                    result = self.ok(run(self.root, 'sm-decisions', *source))
                    self.assertLessEqual(len(result.stdout.encode()), LIMIT)
                    lines = result.stdout.splitlines()
                    self.assertEqual([re.search(r'D-[0-9]+', line).group() for line in lines], ['D-%04d' % n for n in range(len(decisions), len(decisions) - len(lines), -1)])
                    missing = len(decisions) - len(lines)
                    self.assertEqual('목록이 길어 %d건은 보이지 않음' % missing in result.stderr, missing > 0, result.stderr)
                    self.assertEqual('길이를 줄여 보임' in result.stderr, name != 'many')
                    self.assertLess(len(result.stderr.encode()), 2000)
                    self.assertGreater(len(result.stdout.encode()) if missing else LIMIT, LIMIT - 1000)
        # What fits is given as it is, whatever the length of a line.
        self.path.write_text('# DECISIONS\n\n## D-0001 · %s\n**상태:** 유효 — %s\n' % (long, long))
        result = self.ok(run(self.root, 'sm-decisions', 'alpha'))
        self.assertEqual(result.stdout, 'D-0001 · %s — 유효 — %s\n' % (long.strip(), long.strip()))
        self.assertNotIn('줄여', result.stderr)

    def test_every_decision_is_shown_or_counted(self):
        moved = '## D-0099 · 이동됨 → DECISIONS.archive.md\n\n'
        rows, left = list_decisions(self.text() + moved + '## D-0098 · 결정\n⚠ 확인\n')
        self.assertEqual((len(rows) + sum(left.values()), left['옮겨짐']), (len(self.STATUSES) + 2, 1))

    def test_a_note_survives_the_replacement(self):
        for old, scope, new in (('유효', None, '대체됨(→D-0009)'), ('유효 — 2027년까지만', None, '대체됨(→D-0009; 이전 상태: 유효 — 2027년까지만)'),
                                ('유효 — 2027년까지만', '요금', '부분 대체됨(→D-0009: 요금; 이전 상태: 유효 — 2027년까지만)'),
                                ('부분 대체됨(→D-0002: a)', None, '대체됨(→D-0009; 이전 부분 대체: →D-0002: a)'),
                                ('부분 대체됨(→D-0002: a) — 메모', None, '대체됨(→D-0009; 이전 상태: 부분 대체됨(→D-0002: a) — 메모)')):
            self.assertEqual(_next_status(old, 'D-0009', scope), new)

    def test_a_heading_written_with_a_tab_is_refused(self):
        # It would count as a decision afterwards and stop the next one with a repeated number.
        self.path.write_text(DECISIONS)
        before = self.path.read_bytes()
        self.assertNotEqual(self.add(decision='x\n##\tD-0001 · y').returncode, 0)
        self.assertEqual(self.path.read_bytes(), before)


if __name__ == '__main__':
    unittest.main(verbosity=2)

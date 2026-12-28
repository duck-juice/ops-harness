#!/usr/bin/env python3
"""When CONTEXT.md gets too long its finished items move to the archive, but the next session still sees the last ones."""
import json
import re
import unittest
from record_support import Base
from sm_support import CONTEXT, run, write_config
from context_sections import nbytes
from handoff_transform import merge_context, rollover_context, sections
from harness_config import default_labels

HARD = 12288  # the default of handoff.context_hard_bytes


def limits(soft=6144, hard=HARD):
    return dict(labels=default_labels(), context_soft_bytes=soft, context_hard_bytes=hard)


def items(text):
    return re.findall(r'^- \[x\] (W\d+)-', text, re.M)


def finished(*numbers, size=180):
    lines = ['- [x] W%03d- ' % n for n in numbers]
    return ''.join(line + 'x' * (size - len(line) - 1) + '\n' for line in lines)


def context(done, **changes):
    text = CONTEXT.replace('- [x] old done\n', done)
    for old, new in changes.values():
        text = text.replace(old, new)
    return text


class Kept(unittest.TestCase):
    def test_a_record_after_each_piece_of_work(self):
        """200 times one line of about 180 bytes: the last five are always there, everything is somewhere, once, in order."""
        cfg, text, archive, moves = limits(), context(''), '', 0
        for n in range(200):
            merged = merge_context(text, {'append': {'done': [finished(n).rstrip('\n')]}}, cfg, 'claude', '2031-01-01 10:00')
            text, moved, warnings = rollover_context(merged, cfg)
            archive, moves = archive + moved, moves + bool(moved)
            here = items(text)
            self.assertEqual(here[-5:], ['W%03d' % k for k in range(max(0, n - 4), n + 1)])
            self.assertEqual(items(archive) + here, ['W%03d' % k for k in range(n + 1)])
            self.assertLessEqual(nbytes(text), HARD)
            self.assertEqual(warnings, [])
        self.assertLess(moves, 5)  # not one move for every line from then on

    def test_as_many_as_fit_and_five_at_most(self):
        for size, stay in ((100, 5), (2000, 5), (2300, 5), (2500, 4), (4000, 2), (11000, 1), (12500, 0)):
            with self.subTest(size=size):
                count = HARD // size + 2
                original = context(finished(*range(count), size=size))
                kept, moved, _ = rollover_context(original, limits())
                self.assertEqual(items(kept), ['W%03d' % n for n in range(count - stay, count)])
                self.assertEqual(items(moved), ['W%03d' % n for n in range(count - stay)])
                self.assertLessEqual(nbytes(kept), HARD)
                if stay < 5:  # one more would have been too much
                    self.assertGreater(nbytes(kept) + size, HARD)

    def test_open_items_too_long_for_the_first_limit_do_not_take_the_last_ones_away(self):
        """The first limit is about four other sections. Moving finished work does not make those any shorter."""
        original = context(finished(*range(8)), long=('- [ ] pending\n', '- [ ] pending\n' + '- [ ] open %s\n' % ('y' * 100) * 60))
        kept, moved, warnings = rollover_context(original, limits())
        self.assertEqual((items(kept), items(moved)), (['W003', 'W004', 'W005', 'W006', 'W007'], ['W000', 'W001', 'W002']))
        self.assertTrue(warnings)
        again = rollover_context(kept, limits())
        self.assertEqual(again[:2], (kept, ''))  # and nothing happens as long as nothing is added

    def test_all_go_when_even_none_would_fit(self):
        original = context(finished(*range(8)), long=('- [ ] pending\n', '- [ ] pending\n' + '- [ ] open %s\n' % ('y' * 100) * 120))
        kept, moved, warnings = rollover_context(original, limits())
        self.assertEqual((items(kept), len(items(moved)), len(warnings)), ([], 8, 1))

    def test_everything_else_stays_as_it_was(self):
        """Only what may move is counted, and the other sections are treated as before."""
        done = (finished(0, 1) + '- not a box, finished too\n  with a second line\n' + '- [x] parent\n  - [ ] not finished below\n' + '- [ ] not finished\n'
                + '### 하위 제목\nprose stays\n' + finished(2, 3, 4) + '- 이관 기록: CONTEXT.archive.md 참조\n' + finished(5, 6))
        original = context(done, question=('- [ ] unresolved\n', '- [ ] unresolved\n- [x] answered\n'))
        kept, moved, _ = rollover_context(original, limits(soft=1))
        self.assertEqual(moved, '- [x] completed\n- [x] answered\n' + finished(0, 1) + '- not a box, finished too\n  with a second line\n')
        self.assertEqual(items(kept), ['W002', 'W003', 'W004', 'W005', 'W006'])
        for text in ('- [ ] pending\n', '- [ ] unresolved\n', '- [x] parent\n  - [ ] not finished below\n', '- [ ] not finished\n', '### 하위 제목\nprose stays\n'):
            self.assertIn(text, kept)
        self.assertEqual(kept.count('이관 기록: CONTEXT.archive.md 참조'), 3)  # one in each section something was moved from
        named = {head: body for _, _, head, body in sections(original)}
        for _, _, head, body in sections(kept):
            if head not in ('## 다음 할 일', '## 열린 질문', '## 완료된 것'):
                self.assertEqual(body, named[head])

    def test_an_older_section_of_finished_work_goes_first(self):
        for order in (('## 완료된 것\n', '## 완료된 것 (지난달)\n'), ('## 완료된 것 (지난달)\n', '## 완료된 것\n')):
            body = {'## 완료된 것\n': finished(4, 5, 6), '## 완료된 것 (지난달)\n': finished(0, 1, 2, 3)}
            original = CONTEXT.replace('## 완료된 것\n- [x] old done\n', ''.join(head + body[head] for head in order))
            kept, moved, _ = rollover_context(original, limits(soft=1))
            self.assertEqual((sorted(items(kept)), items(moved)), (['W002', 'W003', 'W004', 'W005', 'W006'], ['W000', 'W001']))


class Closing(Base):
    """The same with the tools."""

    def test_the_next_session_sees_what_was_just_done(self):
        write_config(self.root, 'handoff:\n  context_soft_bytes: 1000\n  context_hard_bytes: 2000\n')
        for n in range(24):
            result = self.ok(run(self.root, 'sm-context-write', self.context, '--agent', 'claude', stdin=json.dumps({'append': {'done': [finished(n).rstrip('\n')]}})))
            self.assertNotIn('old text stays', result.stderr)
            shown = self.ok(run(self.root, 'sm-read', 'alpha', '--path', 'CONTEXT.md')).stdout
            self.assertEqual(items(shown)[-5:], ['W%03d' % k for k in range(max(0, n - 4), n + 1)])
        archive = self.context.with_name('CONTEXT.archive.md').read_text()
        self.assertEqual(items(archive) + items(self.context.read_text()), ['W%03d' % k for k in range(24)])
        # What the tool that only archives does, it does the same way, and a second time there is nothing to do.
        before = self.context.read_text()
        self.assertIn('moved=0B', self.ok(run(self.root, 'sm-rollover', self.context, '--apply')).stdout)
        self.assertEqual(self.context.read_text(), before)


if __name__ == '__main__':
    unittest.main(verbosity=2)

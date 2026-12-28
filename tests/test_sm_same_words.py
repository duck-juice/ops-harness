#!/usr/bin/env python3
"""The same words written down again are a record of their own: as many are there as closings that said they were saved."""
import json
import os
import subprocess
import sys
import unittest
from unittest import mock
from kill_support import _STEPS, document, files
from record_support import Base, RECORD
from sm_support import child_env, CONTEXT, days_ago, ROOT, write_config
from handoff_transform import merge_context, rollover_context
from handoff_writer import ManagedTarget
from harness_config import default_labels

# The real tool, only the clock is given: "saved at this minute" decides whether two documents have the same text.
_AT = r'''
import datetime, runpy, sys
sys.dont_write_bytecode = True
tool, stamp = sys.argv[1], datetime.datetime.strptime(sys.argv.pop(), '%Y-%m-%d %H:%M')
class Clock(datetime.datetime):
    @classmethod
    def now(cls, tz=None): return stamp
datetime.datetime, sys.argv = Clock, sys.argv[1:]
runpy.run_path(tool, run_name='__main__')
'''


class SameWords(Base):
    def close(self, words, minute):
        tool, path = self.tool, self.log if self.tool == 'sm-logblock' else self.context
        stdin = RECORD.replace('tag-%03d-', words) if tool == 'sm-logblock' else json.dumps({'append': {'done': ['- [x] ' + words]}})
        done = subprocess.run([sys.executable, '-B', '-c', _AT, str(ROOT / 'bin' / tool), str(path), '--agent', 'claude', '%s 10:%02d' % (days_ago(1), minute)],
                              input=stdin, text=True, capture_output=True, timeout=60, env=child_env(self.root))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.saved[words] = self.saved.get(words, 0) + 1
        kept = ''.join(p.read_text() for p in files(path))
        self.assertEqual({one: kept.count(one) for one in self.saved}, self.saved, 'after %r in minute %d' % (words, minute))

    def closings(self, tool, text, config):
        write_config(self.root, config)
        self.tool, self.saved = tool, {}
        (self.log if tool == 'sm-logblock' else self.context).write_text(text)
        # Two sessions close in one minute, and later one more has the words of the second. Then a busy minute.
        for words, minute in (('문구 수정', 1), ('시험 통과', 1), ('시험 통과', 2), ('시험 통과', 3), ('시험 통과', 3), ('시험 통과', 3), ('문구 수정', 3), ('시험 통과', 4)):
            self.close(words, minute)

    def test_context_over_its_limit(self):
        self.closings('sm-context-write', CONTEXT, 'handoff:\n  context_soft_bytes: 100\n  context_hard_bytes: 100\n')

    def test_context_in_which_the_last_ones_stay(self):
        self.closings('sm-context-write', CONTEXT, 'handoff:\n  context_soft_bytes: 100\n  context_hard_bytes: 600\n')

    def test_context_without_the_line_that_says_when(self):
        text = CONTEXT.replace('> 마지막 업데이트: 2031-03-30 19:00 | codex\n\n', '')
        self.assertNotIn('마지막 업데이트', text)
        self.closings('sm-context-write', text, 'handoff:\n  context_soft_bytes: 100\n  context_hard_bytes: 100\n')

    def test_context_with_room(self):
        self.closings('sm-context-write', CONTEXT, 'handoff:\n  context_soft_bytes: 6144\n  context_hard_bytes: 12288\n')

    def test_log_of_one_record(self):
        self.closings('sm-logblock', '# SESSION LOG\n', 'handoff:\n  session_log_max_lines: 5\n')

    def test_a_file_with_the_number_of_the_one_before(self):
        """Linux soon gives the number of a removed file to a new one. Only the time tells then that the document was
        written since, and that the same text moving out of it again is another record."""
        moved = '- [x] 시험 통과\n'
        with mock.patch.dict(os.environ, OPS_HUB_ROOT=str(self.root)):
            target, text = ManagedTarget(self.context), self.context.read_text()
            def count():
                with target.lock():
                    target.archive(text, text, moved, 'CONTEXT ARCHIVE')
                return target.archive_path().read_text().count(moved)
            self.assertEqual((count(), count()), (1, 1))  # nothing was written in between: the same move again
            info = self.context.stat()
            os.utime(self.context, ns=(info.st_atime_ns, info.st_mtime_ns + 1_000_000))
            self.assertEqual(self.context.stat().st_ino, info.st_ino)
            self.assertEqual((count(), count()), (2, 2))

    def test_a_move_that_was_killed_and_is_done_again(self):
        """That is what the mark of a move is for: the same text out of the same file goes to the archive once."""
        for tool in ('sm-logblock', 'sm-context-write'):
            with self.subTest(tool):
                path = document(self.root, tool, False)
                rollover = lambda how, number: subprocess.run(
                    [sys.executable, '-B', '-c', _STEPS, str(ROOT / 'bin/sm-rollover'), how, str(number), 'sm-rollover', str(path), '--apply'],
                    text=True, capture_output=True, timeout=60, env=child_env(self.root))
                before = path.read_text()
                self.assertEqual(rollover('kill', self.document_step(rollover, path)).returncode, 9)
                self.assertEqual(path.read_text(), before)
                self.assertGreater(len(files(path)), 1)  # the archive has the old text already
                self.assertEqual(rollover('-', 0).returncode, 0)
                kept = ''.join(p.read_text() for p in files(path))
                self.assertEqual([kept.count('OLD-%d-' % n) for n in range(6)], [1] * 6)

    @staticmethod
    def document_step(rollover, path):
        """The number of the step at which the document gets its new text; everything is put back afterwards."""
        before = path.read_text()
        steps = rollover('-', 0).stderr.split('STEPS ')[1].split()
        for left in files(path)[1:]:
            left.unlink()
        path.write_text(before)
        return len(steps) - steps[::-1].index('replace')


class Once(unittest.TestCase):
    """Lines that say how things stand and not what was done: the same one again changes nothing."""
    LIMITS = dict(labels=default_labels(), context_soft_bytes=6144, context_hard_bytes=12288)

    def closings(self, text, count=30, **append):
        for _ in range(count):
            text = rollover_context(merge_context(text, {'append': append}, self.LIMITS, 'claude', '2031-01-01 10:00'), self.LIMITS)[0]
        return text.splitlines()

    def test_open_items(self):
        for section, line in (('next', '- [ ] 배포하기'), ('questions', '- [ ] 언제 낼까'), ('branches', '- feat/x')):
            with self.subTest(section):
                self.assertEqual(self.closings(CONTEXT, **{section: [line]}).count(line), 1)

    def test_nothing_is_no_finished_work(self):
        """The forms fill an empty section with this line. It never goes to the archive, so it must not pile up."""
        for line in ('- 없음', '* 없음'):
            for before in ('', '- [x] old done\n', line + '\n'):
                with self.subTest(line, before=before):
                    lines = self.closings(CONTEXT.replace('- [x] old done\n', before), done=[line, '- [x] 시험 통과', line + '\n'])
                    self.assertEqual((lines.count(line), lines.count('- [x] 시험 통과')), (1, 30))
                    self.assertEqual(lines.count('- [x] old done'), before.count('old done'))


if __name__ == '__main__':
    unittest.main(verbosity=2)

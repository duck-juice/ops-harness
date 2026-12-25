#!/usr/bin/env python3
"""A project registered with the defaults can be closed a hundred times and keeps a hundred records."""
import json
import unittest
from record_support import Base, closing, RECORD, tag
from sm_support import ops, run, run_many


class HundredClosings(Base):
    def close(self, count):
        self.log.write_text('# SESSION LOG\n')
        size = len((RECORD % 0).encode()) + len('---\n### 2031-01-01 10:00 | claude\n\n\n')
        self.assertTrue(640 <= size <= 700, size)
        return run_many(self.root, [closing(self.log, n) for n in range(count)])

    def test_default_registration_keeps_all_hundred(self):
        results = self.close(100)
        self.assertEqual([r.returncode for r in results], [0] * 100,
                         next((r.stderr for r in results if r.returncode), ''))
        text = json.loads(ops(self.root, 'read', 'alpha', 'SESSION_LOG.md', '--json').stdout)['data']['content']
        self.assertEqual([text.count(tag(n)) for n in range(100)], [1] * 100)
        self.assertFalse(self.log.with_name('SESSION_LOG.archive.md').exists())
        # The limit is 300 lines: before it nothing is said, after it every closing says what to register.
        self.assertNotIn('old text stays', results[0].stderr)
        self.assertIn('add "SESSION_LOG.archive.md" to handoff_docs of unit "alpha"', self.warning(results[-1]))

    def test_the_line_in_the_warning_is_enough_to_move_everything_that_waited(self):
        self.close(60)
        self.declare('SESSION_LOG.archive.md')
        result = self.ok(run(self.root, 'sm-logblock', self.log, '--agent', 'claude', stdin=RECORD % 60))
        self.assertNotIn('old text stays', result.stderr)
        text, archived = self.log.read_text(), self.log.with_name('SESSION_LOG.archive.md').read_text()
        self.assertLessEqual(len(text.splitlines()), 300)
        self.assertEqual([(text + archived).count(tag(n)) for n in range(61)], [1] * 61)

    def test_registered_archive_takes_the_old_ones(self):
        self.declare('SESSION_LOG.archive.md')
        results = self.close(100)
        self.assertEqual([r.returncode for r in results], [0] * 100)
        self.assertNotIn('old text stays', ''.join(r.stderr for r in results))
        text, archived = self.log.read_text(), self.log.with_name('SESSION_LOG.archive.md').read_text()
        self.assertLessEqual(len(text.splitlines()), 300)
        self.assertEqual([(text + archived).count(tag(n)) for n in range(100)], [1] * 100)


if __name__ == '__main__':
    unittest.main(verbosity=2)

#!/usr/bin/env python3
"""A project registered with the defaults can be closed a hundred times and keeps a hundred records."""
import json
import unittest
from record_support import Base, closing, RECORD, tag
from sm_support import days_ago, ops, run, run_many


class HundredClosings(Base):
    def close(self, count):
        self.log.write_text('# SESSION LOG\n')
        size = len((RECORD % 0).encode()) + len('---\n### 2031-01-01 10:00 | claude\n\n\n')
        self.assertTrue(640 <= size <= 700, size)
        return run_many(self.root, [closing(self.log, n) for n in range(count)])

    def read(self, name):
        return json.loads(ops(self.root, 'read', 'alpha', name, '--json').stdout)['data']['content']

    def test_all_hundred_are_kept_whether_the_archive_is_registered_or_not(self):
        for registered in ((), ('SESSION_LOG.archive.md',)):
            with self.subTest(registered=bool(registered)):
                self.declare(*registered)
                archive = self.log.with_name('SESSION_LOG.archive.md')
                if archive.exists():
                    archive.unlink()
                results = self.close(100)
                self.assertEqual([r.returncode for r in results], [0] * 100, next((r.stderr for r in results if r.returncode), ''))
                self.assertNotIn('old text stays', ''.join(r.stderr for r in results))
                text, archived = self.read('SESSION_LOG.md'), self.read('SESSION_LOG.archive.md')
                self.assertLessEqual(len(text.splitlines()), 300)
                self.assertEqual([(text + archived).count(tag(n)) for n in range(100)], [1] * 100)

    def test_what_waited_in_the_log_since_an_earlier_version_moves_with_the_next_closing(self):
        # v0.3.1 left it there and asked for a line in the registry.
        blocks = ''.join('\n---\n### %s 08:15 | codex\n\n%s' % (days_ago(70 - n), RECORD % n) for n in reversed(range(60)))
        self.log.write_text('# SESSION LOG\n' + blocks)
        result = self.ok(run(self.root, 'sm-logblock', self.log, '--agent', 'claude', stdin=RECORD % 60))
        self.assertNotIn('old text stays', result.stderr)
        text, archived = self.log.read_text(), self.log.with_name('SESSION_LOG.archive.md').read_text()
        self.assertLessEqual(len(text.splitlines()), 300)
        self.assertEqual([(text + archived).count(tag(n)) for n in range(61)], [1] * 61)


if __name__ == '__main__':
    unittest.main(verbosity=2)

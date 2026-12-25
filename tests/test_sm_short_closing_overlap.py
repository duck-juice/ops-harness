#!/usr/bin/env python3
"""Two sessions that close the same project at once: what a long closing and a short one each lose.

The last-session summary is replaced only when the caller gives the text it replaces, so of two sessions that read the
same summary one is refused and has to write again. A closing that only adds a log block has nothing to redo.
"""
import json
from pathlib import Path
import tempfile
import unittest

from sm_support import BODY, hub, run_many, unit


class ClosingsThatOverlap(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = hub(Path(self.tmp.name).resolve() / 'hub', units=[unit('alpha')])

    def together(self, runs):
        return run_many(self.root, runs)

    def test_of_two_new_summaries_from_the_same_reading_one_is_refused(self):
        context = self.root / 'alpha/CONTEXT.md'
        runs = [('sm-context-write', [context, '--agent', 'claude'],
                 json.dumps({'last_session': 'summary of %s' % who, 'expected': {'last_session': 'summary'}}))
                for who in ('first', 'second')]
        results = self.together(runs)
        self.assertEqual(sorted(r.returncode == 0 for r in results), [False, True], [r.stderr for r in results])
        text = context.read_text(encoding='utf-8')
        self.assertEqual(sum('summary of %s' % who in text for who in ('first', 'second')), 1)

    def test_two_log_blocks_are_both_kept(self):
        log = self.root / 'alpha/SESSION_LOG.md'
        results = self.together([('sm-logblock', [log, '--agent', 'claude', '--title', 'short closing %d' % n], BODY) for n in (1, 2)])
        self.assertEqual([r.returncode for r in results], [0, 0], [r.stderr for r in results])
        text = log.read_text(encoding='utf-8')
        self.assertTrue('short closing 1' in text and 'short closing 2' in text)


if __name__ == '__main__':
    unittest.main()

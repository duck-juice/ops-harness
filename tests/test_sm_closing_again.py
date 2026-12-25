#!/usr/bin/env python3
"""A closing that ended after the archive got the old records and before the document was written, and then once more."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from kill_support import _STEPS, document, files
from record_support import DEFAULT_DOCS, RECORD
from sm_support import child_env, hub, ROOT, unit

DONE = '- [x] FINISHED- ' + 'y' * 400


class ClosingAgain(unittest.TestCase):
    def close(self, root, path, tool, minute, record='FIRST-', how='-', number=0):
        if tool == 'sm-logblock':
            more, stdin = ['--at', '2031-06-01 10:%02d' % minute], (RECORD % 1).replace('tag-001-', record)
        else:
            more, stdin = [], json.dumps({'append': {'next': ['- [ ] ' + record], 'done': [DONE]}})
        return subprocess.run([sys.executable, '-B', '-c', _STEPS, str(ROOT / 'bin' / tool), how, str(number), tool, str(path), '--agent', 'claude', *more],
                              input=stdin, text=True, capture_output=True, timeout=60, env=child_env(root))

    def test_old_records_are_not_moved_twice(self):
        for tool in ('sm-logblock', 'sm-context-write'):
            for how in ('error', 'kill'):
                for full in (False, True):
                    with self.subTest(tool, how=how, full_archive=full), tempfile.TemporaryDirectory() as folder:
                        hubs = [hub(Path(folder) / name, units=[unit('alpha', handoff_docs=DEFAULT_DOCS)]) for name in ('a', 'b')]
                        whole = self.close(hubs[0], document(hubs[0], tool, full), tool, 1)
                        steps = whole.stderr.split('STEPS ')[1].split()
                        last = len(steps) - steps[::-1].index('replace')  # where the document gets its new text
                        path = document(hubs[1], tool, full)
                        before = path.read_text()
                        first = self.close(hubs[1], path, tool, 1, how=how, number=last)
                        self.assertNotEqual(first.returncode, 0)
                        self.assertEqual(path.read_text(), before)
                        self.assertIn('OLD-5-', ''.join(p.read_text() for p in files(path)[1:]))  # but the archive has it
                        again = self.close(hubs[1], path, tool, 2)
                        self.assertEqual(again.returncode, 0, again.stderr)
                        kept = ''.join(p.read_text() for p in files(path))
                        marks = ['FIRST-'] + ['OLD-%d-' % n for n in range(6)] + (['FINISHED-'] if tool != 'sm-logblock' else [])
                        self.assertEqual({mark: kept.count(mark) for mark in marks}, dict.fromkeys(marks, 1))

    def test_the_same_words_later_are_a_record_of_their_own(self):
        """An item with the same words as one in the archive, finished again on another day, is moved as well."""
        with tempfile.TemporaryDirectory() as folder:
            root = hub(Path(folder) / 'hub', units=[unit('alpha', handoff_docs=DEFAULT_DOCS)])
            path = document(root, 'sm-context-write', False)
            for number, record in enumerate(('ONE-', 'TWO-', 'THREE-')):
                self.assertEqual(self.close(root, path, 'sm-context-write', 1, record=record).returncode, 0)
                self.assertEqual(''.join(p.read_text() for p in files(path)).count('FINISHED-'), number + 1)


if __name__ == '__main__':
    unittest.main(verbosity=2)

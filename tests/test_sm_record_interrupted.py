#!/usr/bin/env python3
"""Nothing written is lost when a session is killed, the disk fails or several sessions close at once."""
import concurrent.futures
import json
import subprocess
import sys
import unittest
from record_support import ARCHIVES, Base, RECORD, tag
from sm_support import child_env, CONTEXT, days_ago, ROOT, run, write_config


# Runs one tool and stops it the way kill -9 does (no cleanup) at the numbered replace, before or after it happens.
_KILLED = r'''
import os, runpy, sys
sys.dont_write_bytecode = True
tool, when, number = sys.argv[1], sys.argv[2], int(sys.argv[3]); sys.argv = sys.argv[4:]
real, seen = os.replace, []
def replace(a, b):
    seen.append(b)
    if when == 'before' and len(seen) == number: os._exit(9)
    real(a, b)
    if when == 'after' and len(seen) == number: os._exit(9)
os.replace = replace
runpy.run_path(tool, run_name='__main__')
'''


class Interrupted(Base):
    def setUp(self):
        super().setUp()
        self.declare(*ARCHIVES)
        write_config(self.root, 'handoff:\n  session_log_max_lines: 30\n  context_soft_bytes: 100\n  context_hard_bytes: 600\n')

    def everything(self, path):
        archive = path.with_name(path.stem + '.archive.md')
        return path.read_text() + (archive.read_text() if archive.exists() else '')

    def test_killed_at_every_step_loses_nothing_and_the_next_one_works(self):
        log = '# SESSION LOG\n' + ''.join('\n---\n### %s 08:15 | codex\n\n**목표:** g\n**요약:** OLD-%d\n' % (days_ago(20 + n), n) for n in range(6))
        context = CONTEXT.replace('- [x] old done\n', ''.join('- [x] OLD-%d\n' % n for n in range(6)))
        for path, start, tool, text in ((self.log, log, 'sm-logblock', RECORD % 7),
                                        (self.context, context, 'sm-context-write', json.dumps({'append': {'next': ['- [ ] tag-007-']}}))):
            archive = path.with_name(path.stem + '.archive.md')
            for when, number in (('before', 1), ('after', 1), ('before', 2), ('after', 2)):
                with self.subTest(document=path.name, killed=when, replace=number):
                    path.write_text(start)
                    if archive.exists():
                        archive.unlink()
                    argv = [sys.executable, '-B', '-c', _KILLED, str(ROOT / 'bin' / tool), when, str(number), tool, str(path), '--agent', 'claude']
                    died = subprocess.run(argv, input=text, text=True, capture_output=True, timeout=45, env=child_env(self.root))
                    self.assertEqual((died.returncode, died.stdout), (9, ''), died.stderr)
                    kept = self.everything(path)
                    self.assertEqual([n for n in range(6) if 'OLD-%d' % n not in kept], [])
                    # The archive is written first, so only after both was the record itself on disk.
                    self.assertEqual((archive.exists(), 'tag-007-' in path.read_text()), ((when, number) != ('before', 1), (when, number) == ('after', 2)))
                    self.assertTrue(list(path.parent.glob('.*.lock')))  # left behind, and nobody deletes it
                    self.ok(run(self.root, tool, path, '--agent', 'claude', stdin=text.replace('tag-007-', 'tag-008-')))
                    kept = self.everything(path)
                    self.assertEqual([n for n in range(6) if 'OLD-%d' % n not in kept], [])
                    self.assertIn('tag-008-', path.read_text())
                    self.assertEqual(list(path.parent.glob('.*.lock')), [])

    def test_disk_error_while_moving_and_while_saving(self):
        failing = _KILLED.replace('os._exit(9)', "raise OSError(28, 'No space left on device')")
        self.log.write_text('# SESSION LOG\n' + ''.join('\n---\n### %s 08:15 | codex\n\n**목표:** g\n**요약:** OLD-%d\n' % (days_ago(20 + n), n) for n in range(6)))
        def write(number, mark):
            argv = [sys.executable, '-B', '-c', failing, str(ROOT / 'bin/sm-logblock'), 'before', str(number), 'sm-logblock', str(self.log), '--agent', 'claude']
            return subprocess.run(argv, input=RECORD % mark, text=True, capture_output=True, timeout=45, env=child_env(self.root))
        # The archive could not be written: the record is saved with everything still in the log.
        result = self.ok(write(1, 1))
        self.warning(result)
        text = self.log.read_text()
        self.assertEqual([n for n in range(6) if 'OLD-%d' % n not in text], [])
        self.assertIn(tag(1), text)
        # The log could not be written: that is not saved, and nothing old is gone.
        before = self.log.read_bytes()
        result = write(2, 2)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual((result.stdout, self.log.read_bytes()), ('', before))
        self.assertEqual(sorted(p.name for p in self.log.parent.iterdir() if p.name.startswith('.')), [])

    def test_sessions_closing_at_once_with_archiving_lose_nothing(self):
        write_config(self.root, 'handoff:\n  session_log_max_lines: 30\n  lock_timeout_seconds: 120\n')
        self.log.write_text('# SESSION LOG\n')
        def write(number):
            return run(self.root, 'sm-logblock', self.log, '--agent', 'claude', stdin=RECORD % number)
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(write, range(12)))
        self.assertEqual([r.returncode for r in results], [0] * 12, [r.stderr for r in results])
        kept = self.everything(self.log)
        self.assertEqual([kept.count(tag(n)) for n in range(12)], [1] * 12)
        self.assertTrue(self.log.with_name('SESSION_LOG.archive.md').exists())


if __name__ == '__main__':
    unittest.main(verbosity=2)

#!/usr/bin/env python3
"""kill -9 at every single step a closing tool takes on the disk: nothing old is lost and the next closing gets through."""
import concurrent.futures
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from record_support import ARCHIVES, DEFAULT_DOCS, RECORD
from sm_support import child_env, CONTEXT, days_ago, hub, ROOT, run, unit, write_config

# Runs one tool and ends it without any cleanup just before the numbered step. Step 0: run to the end, list the steps.
_STEPS = r'''
import fcntl, os, pathlib, runpy, sys  # pathlib first: it keeps the functions of os it finds
sys.dont_write_bytecode = True
tool, number = sys.argv[1], int(sys.argv[2]); sys.argv = sys.argv[3:]
seen = []
def wrap(owner, name):
    real = getattr(owner, name)
    def step(*args, **kwargs):
        if name != 'open' or args[1] & os.O_CREAT:
            seen.append(name)
            if len(seen) == number: os._exit(9)
        return real(*args, **kwargs)
    setattr(owner, name, step)
for name in ('open', 'ftruncate', 'write', 'fsync', 'chmod', 'replace', 'unlink'): wrap(os, name)
wrap(fcntl, 'flock')
try:
    runpy.run_path(tool, run_name='__main__')
finally:
    if not number: sys.stderr.write('STEPS ' + ' '.join(seen))
'''


class EveryStep(unittest.TestCase):
    def one(self, tool, number):
        """(steps or None, problems) of one hub in which the tool was killed at that step and the next closing ran."""
        with tempfile.TemporaryDirectory() as folder:
            root = hub(Path(folder) / 'hub', units=[unit('alpha', handoff_docs=DEFAULT_DOCS + ARCHIVES)])
            write_config(root, 'handoff:\n  session_log_max_lines: 30\n  context_soft_bytes: 100\n  context_hard_bytes: 600\n')
            if tool == 'sm-logblock':
                path, text = root / 'alpha/SESSION_LOG.md', RECORD % 1
                path.write_text('# SESSION LOG\n' + ''.join('\n---\n### %s 08:15 | codex\n\n**목표:** g\n**요약:** OLD-%d\n' % (days_ago(20 + n), n)
                                                           for n in range(6)))
            else:
                path, text = root / 'alpha/CONTEXT.md', json.dumps({'append': {'next': ['- [ ] tag-001-']}})
                path.write_text(CONTEXT.replace('- [x] old done\n', ''.join('- [x] OLD-%d\n' % n for n in range(6))))
            argv = [sys.executable, '-B', '-c', _STEPS, str(ROOT / 'bin' / tool), str(number), tool, str(path), '--agent', 'claude']
            died = subprocess.run(argv, input=text, text=True, capture_output=True, timeout=60, env=child_env(root))
            if not number:
                self.assertEqual(died.returncode, 0, died.stderr)
                return died.stderr.split('STEPS ')[1].split(), []
            problems = [] if died.returncode == 9 else ['not killed: ' + died.stderr[-300:]]
            after = run(root, tool, path, '--agent', 'claude', stdin=text.replace('tag-001-', 'tag-002-'))
            if after.returncode:
                problems.append('next closing failed: ' + after.stderr[-300:])
            archive = path.with_name(path.stem + '.archive.md')
            kept = path.read_text() + (archive.read_text() if archive.exists() else '')
            problems += ['lost OLD-%d' % n for n in range(6) if 'OLD-%d' % n not in kept]
            if path.read_text().count('tag-002-') != 1:
                problems.append('the next record is there %d times' % path.read_text().count('tag-002-'))
            return None, problems

    def test_nothing_is_lost_and_the_next_closing_gets_through(self):
        for tool in ('sm-logblock', 'sm-context-write'):
            steps, _ = self.one(tool, 0)
            self.assertGreaterEqual(steps.count('replace'), 2, steps)
            with concurrent.futures.ThreadPoolExecutor(4) as pool:
                found = list(pool.map(lambda number: self.one(tool, number)[1], range(1, len(steps) + 1)))
            bad = {'%d %s' % (number, steps[number - 1]): problems for number, problems in enumerate(found, 1) if problems}
            self.assertEqual(bad, {}, tool)


if __name__ == '__main__':
    unittest.main(verbosity=2)

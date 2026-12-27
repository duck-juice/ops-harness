"""Closing tools stopped at every single step they take on the disk: killed there, or told that the disk is full.

What the test_sm_killed_* and test_sm_disk_error_* suites share. Every step gets a hub of its own.
"""
import concurrent.futures
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from record_support import DEFAULT_DOCS, LIMIT, RECORD
from sm_support import child_env, CONTEXT, days_ago, hub, ops, ROOT, run, unit, write_config
from handoff_io import lock_state

TOOLS = ('sm-logblock', 'sm-context-write')
# Runs one tool. At the numbered step it ends without any cleanup, the way kill -9 does, or the step fails with a full
# disk. Step 0: it runs to the end and lists its steps. pathlib is loaded first: it keeps the functions of os it finds.
_STEPS = r'''
import fcntl, os, pathlib, runpy, sys
sys.dont_write_bytecode = True
tool, how, number = sys.argv[1], sys.argv[2], int(sys.argv[3]); sys.argv = sys.argv[4:]
seen = []
def wrap(owner, name):
    real = getattr(owner, name)
    def step(*args, **kwargs):
        if name != 'open' or args[1] & os.O_CREAT:
            seen.append(name)
            if len(seen) == number:
                if how == 'kill': os._exit(9)
                raise OSError(28, 'No space left on device')
        return real(*args, **kwargs)
    setattr(owner, name, step)
for name in ('open', 'ftruncate', 'write', 'fsync', 'chmod', 'replace', 'unlink'): wrap(os, name)
wrap(fcntl, 'flock')
try:
    runpy.run_path(tool, run_name='__main__')
finally:
    if not number: sys.stderr.write('STEPS ' + ' '.join(seen))
'''


def block(days, mark):
    return '\n---\n### %s 08:15 | codex\n\n**목표:** g\n**요약:** %s\n' % (days_ago(days), mark)


def document(root, tool, full):
    """The document with six old records in it, and with full an archive that has room for little more. Of the finished
    items in CONTEXT.md the last five stay when it is written, so the first one or two move."""
    write_config(root, 'handoff:\n  session_log_max_lines: 30\n  context_soft_bytes: 100\n  context_hard_bytes: 1700\n')
    path = root / 'alpha' / ('SESSION_LOG.md' if tool == 'sm-logblock' else 'CONTEXT.md')
    if tool == 'sm-logblock':
        path.write_text('# SESSION LOG\n' + ''.join(block(20 + n, 'OLD-%d-' % n) for n in range(6)))
    else:
        path.write_text(CONTEXT.replace('- [x] old done\n', ''.join('- [x] OLD-%d- %s\n' % (n, 'z' * 200) for n in range(6))))
    if full:
        kept = '# %s ARCHIVE\n' % path.stem.replace('_', ' ') + ''.join(block(90 + n, 'ARCHIVED-%d-' % n) for n in range(9))
        kept += '\n' + '가' * ((LIMIT - 330 - len(kept.encode())) // 3) + '\n'
        path.with_name(path.stem + '.archive.md').write_text(kept)
    return path


def text(tool, mark, longer):
    """What is written: longer makes the tool move more old text than the archive has room for."""
    if tool == 'sm-logblock':
        return (RECORD % 1).replace('tag-001-', mark) + '다음에 볼 것\n' * (12 if longer else 0)
    done = {'done': ['- [x] %s' % ('y' * 400)]} if longer else {}
    return json.dumps({'append': dict(next=['- [ ] ' + mark], **done)})


def files(path):
    """The document, then its archive and the numbered ones."""
    return [path] + sorted(p for p in path.parent.iterdir() if p.name.lower().startswith(path.stem.lower() + '.archive.'))


def stopped(tool, how, number, full):
    """(steps of a whole run or None, problems) when the tool is stopped at that step and another session closes after it."""
    with tempfile.TemporaryDirectory() as folder:
        root = hub(Path(folder) / 'hub', units=[unit('alpha', handoff_docs=DEFAULT_DOCS)])
        path = document(root, tool, full)
        argv = [sys.executable, '-B', '-c', _STEPS, str(ROOT / 'bin' / tool), how, str(number), tool, str(path), '--agent', 'claude']
        first = subprocess.run(argv, input=text(tool, 'FIRST-', full), text=True, capture_output=True, timeout=60, env=child_env(root))
        if not number:
            if first.returncode or (full and len(files(path)) != 3):
                raise AssertionError('%s %s' % ([p.name for p in files(path)], first.stderr))
            return first.stderr.split('STEPS ')[1].split(), []
        problems, saved = [], path.read_text().count('FIRST-')
        if how == 'kill' and first.returncode != 9:
            problems.append('not killed: ' + first.stderr[-300:])
        if how != 'kill' and (first.returncode == 0) != (saved == 1):
            problems.append('ended with %d, and the record is there %d times: %s' % (first.returncode, saved, first.stderr[-300:]))
        after = run(root, tool, path, '--agent', 'claude', stdin=text(tool, 'SECOND-', False))
        if after.returncode:
            problems.append('the next closing failed: ' + after.stderr[-300:])
        # A killed tool can leave its temporary file, and any one a lock, which is no obstacle to the next that needs it.
        for lock in path.parent.glob('.*.lock'):
            os.utime(lock, (time.time() - 60,) * 2)  # an empty one counts as left when it is some seconds old
        problems += ['left ' + p.name for p in path.parent.glob('.*' if how != 'kill' else '.*.lock') if lock_state(p) not in ('left', 'none')]
        kept = ''.join(p.read_text() for p in files(path))
        counts = {mark: kept.count(mark) for mark in ['SECOND-'] + ['ARCHIVED-%d-' % n for n in range(9 if full else 0)]}
        problems += ['%s is there %d times' % item for item in counts.items() if item[1] != 1]
        # Killed between the archive and the document, a few moved records can be in both. None may be gone.
        problems += ['lost OLD-%d' % n for n in range(6) if 'OLD-%d-' % n not in kept]
        if tool == 'sm-context-write':  # what was finished last is still in the document, and was never anywhere else
            problems += ['OLD-%d is not only in the document' % n for n in range(2, 6) if (path.read_text().count('OLD-%d-' % n), kept.count('OLD-%d-' % n)) != (1, 1)]
        problems += ['lost the record that was saved'] if saved and 'FIRST-' not in kept else []
        problems += ['cannot be read again: ' + p.name for p in files(path) if ops(root, 'read', 'alpha', p.name, '--json').returncode] if full else []
        return None, problems


def every_step(test, how, full, tools=TOOLS):
    for tool in tools:
        steps, _ = stopped(tool, how, 0, full)
        test.assertGreaterEqual(steps.count('replace'), 4 if full else 2, steps)
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            found = list(pool.map(lambda number: stopped(tool, how, number, full)[1], range(1, len(steps) + 1)))
        test.assertEqual({'%d %s' % (number, steps[number - 1]): problems for number, problems in enumerate(found, 1) if problems}, {}, tool)

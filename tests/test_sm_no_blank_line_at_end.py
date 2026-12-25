#!/usr/bin/env python3
"""The write tools leave no blank line at the end of a document: `git diff --check` has nothing to say."""
import json
import os
from pathlib import Path
import random
import re
import subprocess
import tempfile
import time
import unittest
from sm_support import hub, unit, run, run_many, hub_layout, write_config, BODY, CONTEXT, DECISIONS, LOG
from handoff_transform import end_in_text

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / 'templates/project-handoff'
DOCS = ['CONTEXT.md', 'CONTEXT.archive.md', 'DECISIONS.md', 'SESSION_LOG.md', 'SESSION_LOG.archive.md']


def log(folder, mark):
    return 'sm-logblock', [folder / 'SESSION_LOG.md', '--agent', 'claude'], BODY.replace('synthetic summary', mark)


def decide(folder, mark, *options):
    return 'sm-decision-write', [folder / 'DECISIONS.md', *options], json.dumps(
        dict(title=mark, agreement='a', decision='d', rejected='없음', reason='r'))


def context(folder, mark, *options):
    # The last section is written, and a finished item is there to be archived.
    return 'sm-context-write', [folder / 'CONTEXT.md', '--agent', 'claude', *options], json.dumps(
        {'append': {'next': ['- [ ] ' + mark], 'done': ['- [x] done ' + mark]}, 'last_session': mark, 'expected': {'last_session': 'EXPECTED'}})


class NoBlankLineAtEnd(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = hub(Path(self.tmp.name) / 'hub', units=[unit('alpha', handoff_docs=DOCS)])
        self.alpha = self.root / 'alpha'
        self.handoff = self.root / hub_layout(self.root).rel('hub_handoff_dir')

    def tearDown(self):
        self.tmp.cleanup()

    def git(self, *args):
        env = dict(os.environ, GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL='/dev/null')
        return subprocess.run(['/usr/bin/git', '-C', str(self.root), '-c', 'user.name=fixture', '-c', 'user.email=fixture@example.com',
                               '-c', 'gc.auto=0', '-c', 'maintenance.auto=false', *args], capture_output=True, text=True, env=env)

    def commit(self):
        for args in (('add', '-A', 'alpha', str(self.handoff)), ('commit', '-qm', 'x', '--allow-empty')):
            done = self.git(*args)
            self.assertEqual(done.returncode, 0, done.stderr)

    def write_and_check(self, runs):
        """Each write on its own: quiet for a changed file and for a new one."""
        for tool, args, text in runs:
            folder = Path(args[0]).parent
            if tool == 'sm-context-write':
                old = (folder / 'CONTEXT.md').read_text() if (folder / 'CONTEXT.md').exists() else ''
                text = text.replace('EXPECTED', old.split('## 마지막 세션 요약\n', 1)[-1].strip())
            with self.subTest(tool=tool, folder=folder.name, options=[str(a) for a in args[1:]]):
                result = run(self.root, tool, *args, stdin=text)
                self.assertEqual(result.returncode, 0, result.stderr)
                quiet = self.git('diff', '--check')
                self.assertEqual((quiet.returncode, quiet.stdout), (0, ''))
                self.git('add', '-A', 'alpha', str(self.handoff))
                quiet = self.git('diff', '--cached', '--check')
                self.assertEqual((quiet.returncode, quiet.stdout), (0, ''))
            self.commit()

    def test_new_documents_and_the_ones_after(self):
        self.git('init', '-q')
        for folder in (self.alpha, self.handoff):
            for name in ('CONTEXT.md', 'DECISIONS.md', 'SESSION_LOG.md'):
                (folder / name).write_text((TEMPLATES / name).read_text())
        self.commit()
        for folder in (self.alpha, self.handoff):
            self.write_and_check([log(folder, 'one'), decide(folder, 'one'), context(folder, 'one'),
                                  log(folder, 'two'), decide(folder, 'two'), context(folder, 'two')])

    def test_documents_made_by_the_tools(self):
        self.git('init', '-q')
        for name in ('CONTEXT.md', 'DECISIONS.md', 'SESSION_LOG.md'):
            (self.alpha / name).unlink()
        self.commit()
        self.write_and_check([log(self.alpha, 'one'), decide(self.alpha, 'one', '--init'), context(self.alpha, 'one', '--init')])

    def test_archiving_from_the_end_of_the_document(self):
        write_config(self.root, 'handoff:\n  session_log_max_lines: 15\n  context_soft_bytes: 100\n  context_hard_bytes: 600\n')
        self.git('init', '-q')
        self.commit()
        self.write_and_check([run_ for mark in ('one', 'two', 'three') for run_ in (log(self.alpha, mark), context(self.alpha, mark))])
        for name, mark in (('SESSION_LOG', '**요약:** one'), ('CONTEXT', '- [x] done one')):
            # Word for word, with one empty line between the parts.
            archived = (self.alpha / (name + '.archive.md')).read_text()
            self.assertEqual(archived.count(mark + '\n'), 1)
            self.assertNotIn('\n\n\n', archived)
        self.assertEqual(run(self.root, 'sm-logblock', self.alpha / 'SESSION_LOG.md', '--check').returncode, 0)

    def test_blank_lines_already_there_do_not_pile_up(self):
        for blank in ('\n', '\n\n\n', '\n \n\t'):
            with self.subTest(blank=blank):
                for name, text in (('CONTEXT.md', CONTEXT), ('DECISIONS.md', DECISIONS), ('SESSION_LOG.md', LOG)):
                    (self.alpha / name).write_text(text + blank)
                runs = [make(self.alpha, mark) for mark in ('one', 'two') for make in (log, decide)]
                runs += [('sm-context-write', [self.alpha / 'CONTEXT.md', '--agent', 'claude'],
                          json.dumps({'append': {'next': ['- [ ] ' + mark]}})) for mark in ('one', 'two')]
                for result in run_many(self.root, runs):
                    self.assertEqual(result.returncode, 0, result.stderr)
                for name, last in (('CONTEXT.md', 'summary\n'), ('DECISIONS.md', '- **상태:** 유효.\n'), ('SESSION_LOG.md', 'historical summary\n')):
                    text = (self.alpha / name).read_text()
                    self.assertTrue(text.endswith(last), repr(text[-40:]))
                    self.assertIn('one', text)

    def test_only_blank_lines_at_the_end_go_and_quickly(self):
        pick = random.Random(3)
        for _ in range(3000):
            text = ''.join(pick.choice(['a', ' ', '\n', '\n', '\t', '\u00a0', '한']) for _ in range(pick.randint(0, 9)))
            self.assertEqual(end_in_text(text), re.sub(r'\n[ \t\n]+\Z', '\n', text), repr(text))
        long = 'a\n' + '\n' * 150000 + 'b  '
        started = time.monotonic()
        self.assertEqual((end_in_text(long), end_in_text(long + '\n' * 40000)), (long, long + '\n'))
        self.assertLess(time.monotonic() - started, 5)  # trying from every blank line took minutes

    def test_preview_is_what_would_be_written(self):
        for tool, args, text in (decide(self.alpha, 'one'), context(self.alpha, 'one')):
            text = text.replace('EXPECTED', 'summary')
            preview = run(self.root, tool, *args, '--dry-run', stdin=text)
            self.assertEqual(preview.returncode, 0, preview.stderr)
            self.assertEqual(run(self.root, tool, *args, stdin=text).returncode, 0)
            # The update line carries the minute; everything else is the same.
            drop = lambda document: [line for line in document.split('\n') if not line.startswith('> ')]
            self.assertEqual(drop(Path(args[0]).read_text()), drop(preview.stdout))


if __name__ == '__main__':
    unittest.main(verbosity=2)

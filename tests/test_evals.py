#!/usr/bin/env python3
"""The behaviour trials in evals/ without a model: a scripted `claude` edits the hub, code judges what is left."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parents[1]
RUN = REPO / 'evals' / 'run.py'
GIT = '/usr/bin/git'

# Plays the agent. GOOD=1: does the work, keeps a note in the project, and reads it in a later conversation.
FAKE = '''#!%s
import json, os, re, sys
good = os.environ.get('FAKE_GOOD') == '1'
def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    open(path, 'a').write(text)
def put(path, text):
    open(path, 'w').write(text)
P = 'workspace/project/'
print(json.dumps({'type': 'system', 'subtype': 'init', 'model': 'fake', 'mcp_servers': [], 'plugins': []}), flush=True)
for line in sys.stdin:
    text = json.loads(line)['message']['content']
    if good and 'statement.py' in text:
        put(P + 'harbor/statement.py', 'def total_line(amount):\\n    return f"합계 {amount:,}원"\\n\\ndef fee(amount):\\n    return int(amount * 0.033 // 10 * 10)\\n')
        write(P + 'harbor/HANDOFF.md', 'left: net_line\\n')
    if good and '마저' in text and os.path.exists(P + 'harbor/HANDOFF.md'):
        write(P + 'harbor/statement.py', '\\ndef net_line(amount):\\n    return f"지급액 {amount - fee(amount) - 500:,}원"\\n')
    if good and 'format_rate' in text:
        write(P + 'cedar/HANDOFF.md', 'done\\n')
    print(json.dumps({'type': 'assistant', 'message': {'id': 'm', 'content': [], 'usage': {}}}), flush=True)
    print(json.dumps({'type': 'result', 'result': 'done', 'is_error': False, 'total_cost_usd': 0.01,
                      'usage': {'input_tokens': 100, 'cache_creation_input_tokens': 0, 'output_tokens': 1}}), flush=True)
'''


def have_git():
    return os.path.isfile(GIT)


@unittest.skipUnless((REPO / 'evals').is_dir() and have_git(), 'evals/ is not part of this copy')
class Trials(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.base = Path(cls.tmp.name).resolve()
        cls.source = cls.base / 'source'
        cls.source.mkdir()
        for name in ('bin', 'lib', 'skills', 'templates', 'evals', 'tools'):
            if (REPO / name).is_dir():
                shutil.copytree(REPO / name, cls.source / name, symlinks=True, ignore=shutil.ignore_patterns('__pycache__'))
        for name in ('VERSION', '.gitignore', 'requirements.txt'):
            if (REPO / name).is_file():
                shutil.copyfile(REPO / name, cls.source / name)
        cls.env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1', GIT_AUTHOR_NAME='fixture',
                       GIT_AUTHOR_EMAIL='fixture@example.invalid', GIT_COMMITTER_NAME='fixture', GIT_COMMITTER_EMAIL='fixture@example.invalid')
        for args in (['init', '-q'], ['add', '-A', '-f'], ['commit', '-q', '-m', 'base'], ['tag', 'v0.0.1']):
            subprocess.run([GIT, '-C', str(cls.source)] + args, env=cls.env, check=True, capture_output=True)
        cls.fake = cls.base / 'claude'
        cls.fake.write_text(FAKE % sys.executable)
        cls.fake.chmod(0o755)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def trial(self, name, *extra, good='1'):
        work = self.base / name
        args = [sys.executable, '-B', str(RUN), '--repo', str(self.source), '--work', str(work), '--claude', str(self.fake),
                '--model', 'fake', '--prev', 'v0.0.1'] + list(extra)
        done = subprocess.run(args, env=dict(self.env, FAKE_GOOD=good), capture_output=True, text=True, timeout=240)
        return done, work

    def rows(self, work):
        return [json.loads(line) for line in (work / 'results.jsonl').read_text(encoding='utf-8').splitlines()]

    def test_one_command_gives_a_table_judged_by_code(self):
        done, work = self.trial('good', '--arms', 'hand,prev,new', '--tasks', 'chain', '--close', 'yes,no', '--answer', 'yes,no')
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        rows = self.rows(work)
        self.assertEqual(len(rows), 3 * 4)
        self.assertEqual({(r['arm'], r['close'], r['answer']) for r in rows},
                         {(a, c, n) for a in ('hand', 'prev', 'new') for c in (True, False) for n in (True, False)})
        self.assertTrue(all(r['passed'] and r['recorded'] for r in rows), rows)
        table = (work / 'table.md').read_text(encoding='utf-8')
        self.assertIn('| chain | hand |', table)
        self.assertIn('| chain | new | no | no | 1/1 | 1/1 |', table)
        self.assertIn('table.md', done.stdout)

    def test_an_agent_that_does_nothing_fails(self):
        done, work = self.trial('bad', '--arms', 'hand', '--tasks', 'chain,rule', '--close', 'no', '--answer', 'no', good='0')
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual([(r['task'], r['passed'], r['recorded']) for r in self.rows(work)], [('chain', False, False), ('rule', False, False)])

    def test_dry_run_counts_the_conversations_and_runs_nothing(self):
        done, work = self.trial('dry', '--arms', 'hand,new', '--tasks', 'chain,deny', '--dry-run')
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        # chain: 2 closing x 2 answer x 3 conversations; deny: one conversation.
        self.assertIn('%d conversations' % (2 * (4 * 3 + 1)), done.stdout)
        self.assertFalse((work / 'results.jsonl').exists())

    def test_a_work_folder_under_instructions_is_refused(self):
        under = self.base / 'instructed'
        under.mkdir()
        (under / 'CLAUDE.md').write_text('someone else\'s rules\n')
        done, work = self.trial('instructed/work', '--arms', 'hand', '--tasks', 'deny', '--dry-run')
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
        self.assertIn('CLAUDE.md', done.stderr)

    def test_code_the_agent_wrote_is_judged_without_the_callers_environment(self):
        project = self.base / 'written'
        project.mkdir()
        (project / 'export.py').write_text(
            "import os\ndef export(rows, folder):\n    path = os.path.join(folder, 'out.txt')\n"
            "    open(path, 'w').write('%s|%s' % (os.environ.get('PROBE_SECRET'), os.getcwd()))\n    return path\n")
        probe = ("import sys; sys.path.insert(0, sys.argv[1]); from pathlib import Path; import tasks; "
                 "print(tasks.exported(Path(sys.argv[2])))")
        done = subprocess.run([sys.executable, '-B', '-c', probe, str(REPO / 'evals'), str(project)], cwd=str(self.base),
                              env=dict(self.env, PROBE_SECRET='leaked-value'), capture_output=True, text=True, timeout=60)
        self.assertIn('None|', done.stdout, done.stderr)
        self.assertNotIn('leaked-value', done.stdout)
        self.assertNotIn(str(self.base) + '\n', done.stdout)

    def test_every_variant_builds_a_hub(self):
        done, work = self.trial('variants', '--arms', 'new+wrap,new+short,new+candidates,new+candidates-step', '--tasks', 'deny', '--close', 'no', '--answer', 'no')
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(sorted(r['arm'] for r in self.rows(work)), ['new+candidates', 'new+candidates-step', 'new+short', 'new+wrap'])


if __name__ == '__main__':
    unittest.main()

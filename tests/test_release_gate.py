#!/usr/bin/env python3
"""The release gate: GitHub Linux jobs and the leak check of that commit, and macOS on GitHub or in an isolated VM.

GitHub is replaced by a `gh` script on PATH that answers from files. Nothing here reaches the network.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import yaml

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parents[1]
TOOL = REPO / 'tools' / 'release_gate.py'
CI = REPO / '.github' / 'workflows' / 'ci.yml'
GIT = '/usr/bin/git'

FAKE_GH = '''#!%s
import json, os, sys
answers = json.load(open(os.environ['FAKE_GH_ANSWERS']))
path = sys.argv[-1]
for key, value in answers.items():
    if key in path:
        print(json.dumps(value))
        sys.exit(0)
sys.stderr.write('HTTP 404')
sys.exit(1)
'''


def job_names():
    data = yaml.load(CI.read_text(encoding='utf-8'), Loader=yaml.BaseLoader)
    matrix = data['jobs']['test']['strategy']['matrix']
    return ['test (%s, Python %s, %s)' % (t['os'], t['python'], layout) for t in matrix['target'] for layout in matrix['layout']]


@unittest.skipUnless((REPO / 'tools').is_dir() and CI.is_file() and os.path.isfile(GIT), 'the release gate is not part of this copy')
class Gate(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name).resolve()
        self.repo = self.base / 'repo'
        (self.repo / '.github' / 'workflows').mkdir(parents=True)
        shutil.copyfile(CI, self.repo / '.github' / 'workflows' / 'ci.yml')
        (self.repo / 'tests').mkdir()
        self.runner('exit 0')
        self.env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1', GIT_AUTHOR_NAME='Dev',
                        GIT_AUTHOR_EMAIL='dev@example.com', GIT_COMMITTER_NAME='Dev', GIT_COMMITTER_EMAIL='dev@example.com')
        self.git('init', '-q')
        self.sha = self.commit()
        bin_dir = self.base / 'bin'
        bin_dir.mkdir()
        (bin_dir / 'gh').write_text(FAKE_GH % sys.executable)
        (bin_dir / 'gh').chmod(0o755)
        self.env['PATH'] = str(bin_dir) + os.pathsep + self.env['PATH']
        self.env['FAKE_GH_ANSWERS'] = str(self.base / 'answers.json')

    def runner(self, body):
        path = self.repo / 'tests' / 'run.sh'
        path.write_text('#!/bin/sh\n%s\n' % body)
        path.chmod(0o755)

    def git(self, *args):
        return subprocess.run([GIT, '-C', str(self.repo)] + list(args), env=self.env, check=True, capture_output=True, text=True).stdout.strip()

    def commit(self):
        self.git('add', '-A')
        self.git('commit', '-q', '-m', 'x', '--allow-empty')
        return self.git('rev-parse', 'HEAD')

    def github(self, runs=True, **conclusions):
        """Every job succeeds unless a keyword gives another conclusion (None: not reported) to names holding it."""
        jobs = []
        for name in job_names() + ['leak-check']:
            conclusion = 'success'
            for word, value in conclusions.items():
                if word.replace('_', '-') in name:
                    conclusion = value
            if conclusion is not None:
                jobs.append(dict(name=name, status='completed', conclusion=conclusion, completed_at='2030-01-01T00:00:00Z'))
        listed = [dict(id=7, path='.github/workflows/ci.yml', head_sha=self.sha, event='push', run_attempt=1)] if runs else []
        answers = {'actions/runs/7/jobs': dict(jobs=jobs), 'actions/runs?': dict(workflow_runs=listed)}
        Path(self.env['FAKE_GH_ANSWERS']).write_text(json.dumps(answers))

    def record(self, **changes):
        value = dict(commit=self.sha, system='Darwin', python='3.9.13', layouts=['default', 'legacy'], passed=True, isolated_vm=True,
                     at='2030-01-01T00:00:00+00:00')
        value.update(changes)
        path = self.base / 'vm.json'
        path.write_text(json.dumps(value))
        return path

    def run_tool(self, *args):
        return subprocess.run([sys.executable, '-B', str(TOOL)] + list(args) + ['--root', str(self.repo)], env=self.env,
                              capture_output=True, text=True, timeout=120)

    def check(self, *extra, sha=None):
        return self.run_tool('check', sha or self.sha, '--repo', 'owner/name', *extra)

    def assert_gate(self, code, result):
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)

    def test_everything_green_on_github(self):
        self.github()
        self.assert_gate(0, self.check())

    def test_macos_cancelled_blocks_without_a_vm_record(self):
        self.github(macos='cancelled')
        result = self.check()
        self.assert_gate(1, result)
        self.assertIn('macos-latest', result.stdout)

    def test_macos_cancelled_passes_with_a_vm_record_of_that_commit(self):
        self.github(macos='cancelled')
        self.assert_gate(0, self.check('--vm-record', str(self.record())))

    def test_a_github_macos_failure_is_shown_even_when_the_vm_passed(self):
        self.github(macos='failure')
        result = self.check('--vm-record', str(self.record()))
        self.assert_gate(0, result)
        self.assertIn('WARN', result.stdout)

    def test_a_vm_record_that_does_not_fit_is_refused(self):
        self.github(macos=None)
        for changes in (dict(commit='0' * 40), dict(passed=False), dict(layouts=['default']), dict(isolated_vm=False), dict(system='Linux')):
            with self.subTest(changes=changes):
                self.assert_gate(1, self.check('--vm-record', str(self.record(**changes))))

    def test_linux_must_pass_on_github_whatever_the_vm_says(self):
        for conclusion in ('failure', 'cancelled', 'skipped', None):
            with self.subTest(conclusion=conclusion):
                self.github(ubuntu_latest=conclusion)
                self.assert_gate(1, self.check('--vm-record', str(self.record())))

    def test_leak_check_must_pass(self):
        self.github(leak_check='failure')
        self.assert_gate(1, self.check())

    def test_no_push_run_of_the_commit_blocks(self):
        self.github(runs=False)
        self.assert_gate(1, self.check('--vm-record', str(self.record())))

    def test_github_that_cannot_be_asked_is_not_a_pass(self):
        Path(self.env['FAKE_GH_ANSWERS']).write_text('{}')
        self.assert_gate(2, self.check())

    def test_record_tests_the_commit_and_not_the_working_folder(self):
        self.runner('exit 1')
        out = self.base / 'made.json'
        self.assert_gate(0, self.run_tool('record', self.sha, '--isolated-vm', '--out', str(out)))
        value = json.loads(out.read_text())
        self.assertEqual((value['commit'], value['passed'], value['layouts'], value['isolated_vm']),
                         (self.sha, True, ['default', 'legacy'], True))

    def test_record_of_a_failing_commit_says_so(self):
        self.runner('exit 1')
        sha = self.commit()
        out = self.base / 'made.json'
        self.assert_gate(1, self.run_tool('record', sha, '--isolated-vm', '--out', str(out)))
        self.assertFalse(json.loads(out.read_text())['passed'])


if __name__ == '__main__':
    unittest.main()

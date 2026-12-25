#!/usr/bin/env python3
"""Before money is spent or a folder is emptied: the trials ask, keep to their own folder and stop when told."""
import os
import signal
import subprocess
import sys
import time
import unittest

sys.dont_write_bytecode = True
import test_evals as base  # the module, so that the loader does not collect its tests here again  # noqa: E402

SLOW = '''#!%s
import os, sys, time, json
open(os.environ['FAKE_GOOD'], 'a').write('started\\n')
time.sleep(3)
print(json.dumps({'type': 'result', 'result': 'done', 'is_error': False, 'usage': {}}), flush=True)
sys.stdin.read()
'''


@unittest.skipUnless((base.REPO / 'evals').is_dir() and base.have_git(), 'evals/ is not part of this copy')
class Consent(unittest.TestCase):
    setUpClass = base.Trials.__dict__['setUpClass']
    tearDownClass = base.Trials.__dict__['tearDownClass']

    def command(self, work, model, *extra, claude=None):
        return [sys.executable, '-B', str(base.RUN), '--repo', str(self.source), '--work', str(work), '--claude', str(claude or self.fake),
                '--model', model, '--prev', 'v0.0.1', '--arms', 'hand', '--tasks', 'deny'] + list(extra)

    def run_it(self, work, model, *extra, typed=None):
        return subprocess.run(self.command(work, model, *extra), env=self.env, input=typed, capture_output=True, text=True, timeout=120,
                              **({} if typed is not None else {'stdin': subprocess.DEVNULL}))

    def test_a_folder_with_other_files_is_left_alone(self):
        work = self.base / 'mine'
        (work / 'runs').mkdir(parents=True)
        (work / 'runs' / 'keep.txt').write_text('mine')
        os.chmod(str(work), 0o755)
        done = self.run_it(work, 'haiku', '--yes')
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
        self.assertIn('not empty', done.stderr)
        self.assertEqual((work / 'runs' / 'keep.txt').read_text(), 'mine')
        self.assertEqual(os.stat(str(work)).st_mode & 0o777, 0o755)

    def test_nothing_starts_without_a_yes(self):
        for name, typed in (('closed', None), ('piped', 'y\n')):
            done = self.run_it(self.base / name, 'opus', typed=typed)
            self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
            self.assertIn('--yes', done.stderr)
            self.assertIn('cost unknown', done.stdout)
            self.assertIn('not sandboxed', done.stdout)
            self.assertFalse((self.base / name / 'results.jsonl').exists())
        done = self.run_it(self.base / 'priced', 'claude-haiku-5-5', '--dry-run')
        self.assertIn('about $', done.stdout)

    def test_ctrl_c_starts_nothing_more(self):
        slow = self.base / 'slow-claude'
        slow.write_text(SLOW % sys.executable)
        slow.chmod(0o755)
        marks = self.base / 'starts'
        argv = self.command(self.base / 'stopped', 'fake', '--yes', '--reps', '6', '--jobs', '1', claude=slow)
        process = subprocess.Popen(argv, env=dict(self.env, FAKE_GOOD=str(marks)), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   text=True, start_new_session=True,
                                   # a suite run in the background hands down an ignored SIGINT; a terminal does not
                                   preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_DFL))
        try:
            limit = time.time() + 200
            while not marks.exists() and time.time() < limit:
                time.sleep(0.2)
            os.killpg(process.pid, signal.SIGINT)
            process.communicate(timeout=60)
        finally:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
        self.assertEqual(process.returncode, 130)
        self.assertLessEqual(len(marks.read_text().splitlines()), 2)


if __name__ == '__main__':
    unittest.main()

#!/usr/bin/env python3
"""The policy asks for a record right after a piece of work, with a command that has to run as written in a new hub."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'lib'))
HEAD = 'unit의 파일을 고치거나 만든 요청은'


@unittest.skipUnless((REPO / 'templates' / 'hub' / 'AGENTS.md').is_file() and (REPO / 'bin' / 'init').is_file(), 'not part of this copy')
class RecordAfterWork(unittest.TestCase):
    def test_the_command_in_the_policy_writes_the_record(self):
        with tempfile.TemporaryDirectory() as tmp:
            hub = Path(tmp).resolve() / 'hub'
            shutil.copytree(str(REPO), str(hub / 'core'), symlinks=True, ignore=shutil.ignore_patterns('.git', '__pycache__', 'tests'))
            env = {k: v for k, v in os.environ.items() if not k.startswith('OPS_')}
            env.update(HOME=tmp, PYTHONDONTWRITEBYTECODE='1',
                       PATH=os.pathsep.join([str(Path(sys.executable).parent), env.get('PATH', '')]))

            def run(argv, data=None):
                done = subprocess.run(argv, cwd=str(hub), env=env, input=data, capture_output=True, text=True, timeout=300)
                self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
                return done.stdout

            run([str(hub / 'core' / 'bin' / 'init')])
            unit = dict(name='alpha', primary_path='workspace/project/alpha', purpose='p', kind='project', lifecycle='active',
                        sensitivity='low', handoff_docs=['CONTEXT.md', 'DECISIONS.md', 'SESSION_LOG.md'])
            run([str(hub / 'ops'), 'add-unit', '--json', '--scaffold', '--confirmed', 'test'], json.dumps(unit))
            policy = (hub / 'AGENTS.md').read_text(encoding='utf-8')
            self.assertIn(HEAD, policy)
            command = re.search(r"`(printf '%s' [^`]*sm-context-write[^`]*)`", policy).group(1)
            command = command.replace('<unit 폴더>', 'workspace/project/alpha').replace('<이름>', 'codex')
            run(['/bin/sh', '-c', command])
            context = (hub / 'workspace' / 'project' / 'alpha' / 'CONTEXT.md').read_text(encoding='utf-8')
            self.assertIn('- [ ] 남은 일', context)
            self.assertIn('- [x] 한 일', context)
            self.assertRegex(context, r'마지막 업데이트: \d{4}-\d{2}-\d{2} \d{2}:\d{2} \| codex')
            beside = re.search(r'`(sm-decision-write) "\$PWD/', policy).group(1)
            self.assertTrue((hub / '.agents/skills/session-manager-closer').resolve().parents[1].joinpath('bin', beside).is_file())

    def test_the_re_run_follows_the_link_before_going_up(self):
        """Without PyYAML the tool runs itself again under the hub's Python: the same file, though the path it was
        called by goes up out of a linked folder."""
        import entry_guard
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            (base / 'core' / 'skills' / 'closer').mkdir(parents=True)
            (base / 'core' / 'bin').mkdir()
            (base / 'core' / 'bin' / 'tool').write_text('')
            (base / 'links').mkdir()
            (base / 'links' / 'closer').symlink_to(base / 'core' / 'skills' / 'closer')
            called = []
            with mock.patch.object(entry_guard, '_dependencies_ready', return_value=False), \
                    mock.patch.object(entry_guard, '_executor', return_value='/usr/bin/python3'), \
                    mock.patch.object(entry_guard.os, 'execv', side_effect=lambda program, argv: called.append(argv)), \
                    mock.patch.object(entry_guard.sys, 'stderr'), mock.patch.dict(os.environ, clear=False):
                os.environ.pop(entry_guard.REEXEC_ENV, None)
                with self.assertRaises(SystemExit):
                    entry_guard.ensure_runtime(str(base / 'links' / 'closer') + '/../../bin/tool', argv=[])
            self.assertEqual(called[0][2], str(base / 'core' / 'bin' / 'tool'))

    def test_the_closer_says_what_a_project_name_as_the_answer_does(self):
        for name, sentence in (('SKILL.md', 'the user answers with a project name'), ('SKILL.ko.md', '프로젝트 이름으로 답하면')):
            self.assertIn(sentence, (REPO / 'skills' / 'closer' / name).read_text(encoding='utf-8'), name)
        self.assertIn('answers with a project name',
                      (REPO / 'plugins/ops-harness-hub/skills/closer/SKILL.md').read_text(encoding='utf-8'))

    def test_the_closer_does_not_write_them_twice(self):
        for name, sentence in (('SKILL.md', 'are not written again'), ('SKILL.ko.md', '다시 적지 않고')):
            self.assertIn(sentence, (REPO / 'skills' / 'closer' / name).read_text(encoding='utf-8'), name)
        self.assertIn('are not written again', (REPO / 'plugins/ops-harness-hub/skills/closer/SKILL.md').read_text(encoding='utf-8'))


if __name__ == '__main__':
    unittest.main()

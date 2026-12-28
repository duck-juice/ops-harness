#!/usr/bin/env python3
"""The policy asks for a record right after a piece of work, with a command that has to run as written in a new hub."""
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import site
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'lib'))
sys.path.insert(0, str(REPO / 'tests'))
import layout_fixture  # noqa: E402
HEAD = 'unit의 파일을 고치거나 만든 요청은'


@unittest.skipUnless((REPO / 'templates' / 'hub' / 'AGENTS.md').is_file() and (REPO / 'bin' / 'init').is_file(), 'not part of this copy')
class RecordAfterWork(unittest.TestCase):
    def hub(self, tmp, core='core', override=None):
        """A hub made by init from a copy of this core, in a folder of the given name and layout."""
        hub = Path(tmp).resolve() / 'hub'
        shutil.copytree(str(REPO), str(hub / core), symlinks=True, ignore=shutil.ignore_patterns('.git', '__pycache__', 'tests'))
        if override:
            (hub / '.ops-layout').write_text(''.join('%s=%s\n' % item for item in override.items()), encoding='utf-8')
        env = {k: v for k, v in os.environ.items() if not k.startswith('OPS_')}
        env.update(HOME=tmp, PYTHONUSERBASE=site.getuserbase(), PYTHONDONTWRITEBYTECODE='1', PATH=os.pathsep.join([str(Path(sys.executable).parent), env.get('PATH', '')]))

        def run(argv, data=None):
            done = subprocess.run(argv, cwd=str(hub), env=env, input=data, capture_output=True, text=True, timeout=300)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            return done.stdout

        run([str(hub / core / 'bin' / 'init'), '--executor', sys.executable])  # nothing to fetch from the network
        return hub, run

    def record(self, core, override=None):
        with tempfile.TemporaryDirectory() as tmp:
            hub, run = self.hub(tmp, core, override)
            unit = dict(name='alpha', primary_path='workspace/project/alpha', purpose='p', kind='project', lifecycle='active',
                        sensitivity='low', handoff_docs=['CONTEXT.md', 'DECISIONS.md', 'SESSION_LOG.md'])
            run([str(hub / 'ops'), 'add-unit', '--json', '--scaffold', '--confirmed', 'test'], json.dumps(unit))
            policy = (hub / 'AGENTS.md').read_text(encoding='utf-8')
            self.assertIn(HEAD, policy)
            command = re.search(r"`(printf '%s' [^`]*sm-context-write[^`]*)`", policy).group(1)
            # Straight into the core: a path through a skill link and back up was shortened wrongly by models.
            self.assertIn('| %s "$PWD/' % shlex.quote('./%s/bin/sm-context-write' % core), command)
            command = command.replace('<unit 폴더>', 'workspace/project/alpha').replace('<이름>', 'codex')
            run(['/bin/sh', '-c', command])
            context = (hub / 'workspace' / 'project' / 'alpha' / 'CONTEXT.md').read_text(encoding='utf-8')
            self.assertIn('- [ ] 남은 일', context)
            self.assertIn('- [x] 한 일', context)
            self.assertRegex(context, r'마지막 업데이트: \d{4}-\d{2}-\d{2} \d{2}:\d{2} \| codex')
            beside = re.search(r'`([^`]*sm-decision-write[^`]*) "\$PWD/', policy).group(1)
            self.assertTrue((hub / shlex.split(beside)[0]).is_file(), beside)

    def test_the_command_in_the_policy_writes_the_record(self):
        self.record('core')

    def test_a_core_folder_of_another_name_and_moved_skill_links(self):
        self.record('harness core', {'agents_skills_dir': 'agent-links/skills'})

    def test_the_older_layout(self):
        self.record('core', layout_fixture.LEGACY_OVERRIDE)

    def test_the_notice_about_a_missing_sentence_names_the_same_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            hub, run = self.hub(tmp, 'tools-core')
            policy = hub / 'AGENTS.md'
            lines = policy.read_text(encoding='utf-8').splitlines(True)
            start = next(i for i, line in enumerate(lines) if HEAD in line)
            policy.write_text(''.join(lines[:start] + lines[start + 3:]), encoding='utf-8')
            shown = run([str(hub / 'tools-core' / 'bin' / 'init'), '--json'])
            self.assertIn('./tools-core/bin/sm-context-write', shown)
            self.assertNotIn('./core/bin/', shown)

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

    def test_the_record_keeps_names_out_and_quotes_whole(self):
        item = (REPO / 'templates' / 'hub' / 'AGENTS.md').read_text(encoding='utf-8')
        item = item[item.index(HEAD):item.index('\n- ', item.index(HEAD))]
        for part in ('사람 이름, 이메일, 비밀값은 적지 않고 `요청한 사람`처럼 쓴다.', "글 안의 작은따옴표는 `'\\''`로 쓴다.",
                     '`agreement`에는 사용자가 한 말을 그대로'):
            self.assertIn(part, item)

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

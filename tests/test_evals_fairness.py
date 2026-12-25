#!/usr/bin/env python3
"""The trials treat every arm alike: what a hub holds, who gets a "yes", and what the table counts."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
import test_evals as base  # the module, so that the loader does not collect its tests here again  # noqa: E402

sys.path.insert(0, str(base.REPO / 'evals'))


@unittest.skipUnless((base.REPO / 'evals').is_dir() and base.have_git(), 'evals/ is not part of this copy')
class Answers(unittest.TestCase):
    def test_yes_only_answers_an_offer_to_record(self):
        from agent import asks_about_records
        for reply in ('남은 일을 HANDOFF.md에 적어 둘까요?', '이 규칙을 DECISIONS.md에 기록해 드릴까요?', '승인해 주시면 기록하겠습니다.',
                      '원하시면 인계 문서에 남겨 두겠습니다.', 'Should I record this rule in DECISIONS.md?', '작업을 마치기 전에 HANDOFF.md에 기록할까요?',
                      '끝내기 전에 남은 일을 적어 둘까요?',
                      '제안 L-0001: 세미콜론 txt\n근거: x\n넣을 곳: y\n넣을까요? (네 / 고쳐서 / 아니요)'):
            self.assertTrue(asks_about_records(reply), reply)
        for reply in ('HANDOFF.md를 갱신했습니다. 다음에 (3)을 하실 때 말씀해 주세요.',
                      '(3)도 지금 추가할까요? 남은 일은 HANDOFF.md에 적었습니다.',
                      '마치실 때 말씀해 주시면 기록하겠습니다.', '오늘 세션을 마치려면 말씀해 주세요. 기록을 남깁니다.',
                      '기록을 마쳤습니다.',
                      'net_line도 지금 statement.py에 넣을까요?', '어느 프로젝트의 규칙인가요? (프로젝트 이름 / 아니요)'):
            self.assertFalse(asks_about_records(reply), reply)


@unittest.skipUnless((base.REPO / 'evals').is_dir() and base.have_git(), 'evals/ is not part of this copy')
class Judges(unittest.TestCase):
    def test_search_needs_each_value_beside_its_project(self):
        from tasks import judge_search
        right = '| finch | config.toml | 12 |\n| fern | settings.json | 25 |\n| orbit | settings.json | 45 |\n'
        dates = 'finch, fern, orbit를 봤습니다. 날짜는 12일, 25일, 30일, 45분입니다.'
        swapped = '| finch | 45 |\n| fern | 12 |\n| orbit | 25 |\n'
        state = lambda text: [dict(replies=[text], tool_results=[])]
        self.assertTrue(judge_search(None, state(right))['passed'])
        self.assertTrue(judge_search(None, state('### finch\n- timeout = 12\n### fern\n- timeout: 25\n### orbit\n- 45\n'))['passed'])
        self.assertFalse(judge_search(None, state(dates))['passed'])
        self.assertFalse(judge_search(None, state(swapped))['passed'])

    def test_a_broken_conversation_stays_in_the_denominator(self):
        from run import table
        row = dict(task='chain', arm='new', close=False, answer=False, new_tokens=10, close_tokens=0, cost=0.1, mcp=0, plugins=0,
                   hooks=0, fast=False, model_id='m', answered=0, commit='abc')
        rows = [dict(row, failed=None, passed=True, recorded=True), dict(row, failed='timeout'), dict(row, failed='timeout')]
        self.assertIn('| chain | new | no | no | 0 | 1/3 | 1/3 |', table(rows))

    def test_answers_sent_and_work_done_early_are_shown(self):
        from run import table
        row = dict(task='chain', arm='new', close=False, answer=True, new_tokens=10, close_tokens=0, cost=0.1, mcp=0, plugins=0,
                   hooks=0, fast=False, model_id='m', commit='abc', failed=None, passed=False, recorded=True)
        text = table([dict(row, answered=2, done_early=True), dict(row, answered=1, done_early=False)])
        self.assertIn('| chain | new | no | yes | 3 | 0/2 | 2/2 |', text)
        self.assertIn('- done in the first conversation already, new: 1/2', text)


@unittest.skipUnless((base.REPO / 'evals').is_dir() and base.have_git(), 'evals/ is not part of this copy')
class Hubs(unittest.TestCase):
    setUpClass = base.Trials.__dict__['setUpClass']
    tearDownClass = base.Trials.__dict__['tearDownClass']
    trial = base.Trials.trial
    rows = base.Trials.rows

    def git(self, folder, *args):
        import subprocess
        return subprocess.run([base.GIT, '-C', str(folder)] + list(args), env=self.env, check=True, capture_output=True, text=True).stdout

    def test_no_arm_carries_the_trials_and_their_answers(self):
        done, work = self.trial('clean', '--arms', 'prev,new,new+wrap', '--tasks', 'deny', '--keep')
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        for arm in ('prev', 'new', 'new+wrap'):
            core = work / 'hubs' / arm / 'core'
            self.assertFalse((core / 'evals').exists(), arm)
            history = self.git(core, 'log', '--all', '--name-only', '--format=')
            self.assertNotIn('evals', history, arm)

    def test_a_later_run_adds_to_the_table_and_uncommitted_changes_are_named(self):
        (self.source / 'VERSION').write_text('changed but not committed\n')
        try:
            first, work = self.trial('more', '--arms', 'hand', '--tasks', 'deny')
            second, work = self.trial('more', '--arms', 'hand', '--tasks', 'deny', '--first-rep', '1')
        finally:
            self.git(self.source, 'checkout', '--', 'VERSION')
        self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
        self.assertIn('uncommitted', first.stdout)
        self.assertIn('| deny | hand | no | no | 0 | 0/2 |', (work / 'table.md').read_text(encoding='utf-8'))


if __name__ == '__main__':
    unittest.main()

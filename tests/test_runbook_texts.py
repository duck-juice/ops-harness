"""Runbooks and incident records: what the policy asks of the agent, and the templates it points to (static checks).

The core writes no such document and lists none. Measured with a real agent in a hub of 24 projects, the policy
sentences alone were enough for a later session to find and read an earlier incident record; a listing command built
for the same purpose was used but found nothing the sentences had not, at a higher cost, and was left out.
"""
import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import layout_fixture as lf  # noqa: E402  (also puts lib/ on sys.path)

POLICY = lf.REPO / 'templates' / 'hub' / 'AGENTS.md'
TEMPLATES = lf.REPO / 'templates' / 'runbooks'
README = lf.REPO / 'README.ko.md'


def section(text, heading):
    start = text.index('\n' + heading + '\n')
    rest = text[start + len(heading) + 2:]
    end = rest.find('\n## ')
    return rest if end < 0 else rest[:end]


class RunbookTextTests(unittest.TestCase):
    def test_policy_tells_the_agent_to_look_first_record_after_and_promote_repeats(self):
        text = section(POLICY.read_text(encoding='utf-8'), '## 런북과 사고 기록')
        lines = [line for line in text.splitlines() if line.startswith('- ')]
        self.assertEqual(len(lines), 4)
        look, record, promote, form = lines
        for phrase in ('장애나 오류를 다루기 전에', '다른 unit의 `runbooks/`', '같은 증상', '먼저 따른다',
                       # The search stays inside the boundary the agent was told about.
                       '거부 영역과 민감도가 high인 unit은 뺀다'):
            with self.subTest(look=phrase):
                self.assertIn(phrase, look)
        for phrase in ('`runbooks/Incident_History.md`', '날짜', '증상(오류 문구 그대로)', '원인', '조치', '확인(명령과 결과)', '이전 건'):
            with self.subTest(record=phrase):
                self.assertIn(phrase, record)
        for phrase in ('같은 조치를 두 번', '런북으로 올린다', '복제하지 않는다', '사용자 확인이 필요한 단계'):
            with self.subTest(promote=phrase):
                self.assertIn(phrase, promote)
        self.assertIn('`templates/runbooks/`', form)

    @unittest.skipUnless(TEMPLATES.is_dir(), 'the runbook templates are not part of this copy')
    def test_templates_have_the_fields_the_policy_names(self):
        runbook = (TEMPLATES / 'RUNBOOK.md').read_text(encoding='utf-8')
        self.assertTrue(runbook.startswith('# '))
        for phrase in ('\n**언제:** ', '**마지막 검증:**', '## 전제', '## 절차', '## 확인', '## 되돌리기', '사용자 확인이 필요한 단계'):
            with self.subTest(runbook=phrase):
                self.assertIn(phrase, runbook)
        incidents = (TEMPLATES / 'Incident_History.md').read_text(encoding='utf-8')
        self.assertTrue(incidents.startswith('# '))
        for field in ('### ', '**증상:**', '**원인:**', '**조치:**', '**확인:**', '**이전 건:**', '## 반복 교훈'):
            with self.subTest(field=field):
                self.assertIn(field, incidents)

    @unittest.skipUnless(README.is_file(), 'README.ko.md is not part of this copy')
    def test_readme_says_where_they_live_and_that_the_core_lists_nothing(self):
        about = section(README.read_text(encoding='utf-8'), '## 런북과 사고 기록')
        for phrase in ('`runbooks/`', '`runbooks/Incident_History.md`', '`templates/runbooks/`', '목록도 만들지 않습니다',
                       '사용자 확인이 필요한 단계'):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, about)


if __name__ == '__main__':
    unittest.main()

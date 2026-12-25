"""0.3.1: what the user is told at the end of work. The doctor, init and add-unit cases are in their own suites."""
import re
import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import layout_fixture as lf  # noqa: E402

REPO = lf.REPO
# The sentences as they were measured.
POLICY_LINE = ('- 사용자가 "오늘은 여기까지"처럼 마치자고 하면 닫는 스킬(`session-manager-closer`)을 바로 열어 작업한 unit의 인계 '
               '문서를 묻지 않고 기록한다. 결정과 사용자가 정한 규칙은 `sm-decision-write`로 그 unit의 DECISIONS.md에 '
               '적는다. 사람 이름과 이메일은 적지 않는다. 묻는 것은 허브 전체 규칙으로 올릴 때뿐이다.')
KO_BODY = ('사용자가 마치자고 하면 작업한 프로젝트의 기록은 묻지 않고 바로 남긴다. 결정과 사용자가 정한 규칙은 '
           '`sm-decision-write`로 그 프로젝트의 DECISIONS.md에 적는다. 사람 이름과 이메일은 적지 않는다. 허브 전체 '
           '규칙으로 올릴 때만 묻는다.')
EN_BODY = ('When the user says they are done, write the records of the project you worked on right away, without asking. '
           'Write decisions and rules the user set into that project\'s DECISIONS.md with `sm-decision-write`. Do not '
           'write people\'s names or email addresses. Ask only before raising it to a hub-wide rule.')
KO_HEAD = '사용자가 마치자고 하면(`오늘은 여기까지` 등) 바로 열어 묻지 않고 기록한다.'
EN_HEAD = 'Open it at once when the user says they are done (`오늘은 여기까지`, that is all for today) and write the records without asking.'


def without_line(text):
    return ''.join(line for line in text.splitlines(True) if line.rstrip('\n') != POLICY_LINE)


class WordingTests(unittest.TestCase):
    def test_policy_template_carries_the_measured_line(self):
        lines = (REPO / 'templates' / 'hub' / 'AGENTS.md').read_text(encoding='utf-8').splitlines()
        self.assertEqual(lines.count(POLICY_LINE), 1)

    def test_closer_says_it_in_both_languages_and_in_the_plugin(self):
        for rel, head, body in (('skills/closer/SKILL.ko.md', KO_HEAD, KO_BODY),
                                ('skills/closer/SKILL.md', EN_HEAD, EN_BODY),
                                ('plugins/ops-harness-hub/skills/closer/SKILL.md', EN_HEAD, EN_BODY)):
            text = (REPO / rel).read_text(encoding='utf-8')
            description = re.search(r'(?m)^description: "(.*)"$', text).group(1)
            self.assertTrue(description.startswith(head), rel)
            self.assertIn('# session-closer\n\n' + body + '\n', text, rel)


if __name__ == '__main__':
    unittest.main()

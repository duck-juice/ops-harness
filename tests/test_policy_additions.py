"""A hub from an earlier version keeps its own policy: init and doctor name every sentence of the shipped template
that is not there, where it goes, word for word as the template has it, and change nothing."""
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'lib'))
import harness_layout  # noqa: E402
import hub_init  # noqa: E402

TEMPLATE = (REPO / 'templates' / 'hub' / harness_layout.POLICY_FILE).read_text(encoding='utf-8')
CLOSING = hub_init.closing_line(TEMPLATE)

SHIPPED = '''# hub

intro that is not a rule.

## 시작

1. 첫 문장이다. 둘째 문장이다.
2. 새 항목이다. 새 항목의 둘째 문장이다.

## 기록

- 남긴다.
'''
OLD = '''# mine

## 시작

1. 첫 문장이다.

## 기록

- 남긴다.
- 내가 더한 줄이다.
'''


class Additions(unittest.TestCase):
    def test_every_missing_sentence_is_named_with_its_place(self):
        found = hub_init.policy_additions(OLD, SHIPPED)
        self.assertEqual([(row['section'], row['where'], row['anchor'], row['text']) for row in found], [
            ('시작', 'after_sentence', '첫 문장이다.', '둘째 문장이다.'),
            ('시작', 'new_line', '첫 문장이다.', '새 항목이다. 새 항목의 둘째 문장이다.')])

    def test_the_shipped_template_lacks_nothing_and_neither_does_a_renumbered_copy(self):
        self.assertEqual(hub_init.policy_additions(TEMPLATE, TEMPLATE), [])
        self.assertEqual(hub_init.policy_additions(TEMPLATE.replace('\n3. ', '\n9. '), TEMPLATE), [])

    def test_a_closing_line_in_other_words_is_not_listed(self):
        own = TEMPLATE.replace(CLOSING, '- 마치자고 하면 묻지 않고 기록한다.')
        self.assertEqual(hub_init.policy_additions(own, TEMPLATE), [])


ITEM = ("- 고친 일은 바로 적는다. 아래 명령을 쓴다.\n"
        "  `printf '%s' '{}' | ./core/bin/sm-context-write \"$PWD/CONTEXT.md\"`\n"
        "  `next`는 남은 일이 있을 때만 넣는다.\n")
AFTER = '세션을 마칠 때 변경·검증·미완료를 기록한다.\n'
SHAPED = TEMPLATE if ITEM in TEMPLATE else TEMPLATE.replace(AFTER, AFTER + ITEM)


def earlier(*gone):
    """The shaped template as an earlier version had it: without its items of several lines and what came after."""
    text = re.sub(r'(?m)^- .*\n(?:  .*\n)+', '', SHAPED)
    text = text.replace(' 응답은 자르지 않고 끝까지 읽는다. 잘렸거나 보이는 unit 수가 `data.unit_count`보다 적으면 다시 읽는다.', '')
    return ''.join(line for line in text.splitlines(True) if not any(word in line for word in gone))


def apply(policy, rows):
    """Add each sentence or item exactly where its row says."""
    for row in rows:
        anchor, text = row['anchor'], row['text']
        if row['where'] == 'after_sentence':
            policy = policy.replace(anchor, anchor + ' ' + text, 1)
        elif row['where'] == 'before_sentence':
            policy = policy.replace(anchor, text + ' ' + anchor, 1)
        else:
            lines = policy.split('\n')
            if row['where'] == 'new_line':
                at = next(n for n, line in enumerate(lines) if anchor in line) + 1
            else:
                start = lines.index('## ' + row['section'])
                at = next((n for n in range(start + 1, len(lines)) if lines[n].startswith('## ')), len(lines))
            lines[at:at] = text.split('\n')
            policy = '\n'.join(lines)
    return policy


def rules(text):
    """The lines without blank ones and list numbers."""
    return [re.sub(r'^(?:\d+\.|-) ', '', line) for line in text.splitlines() if line.strip()]


class Items(unittest.TestCase):
    def check(self, old, count, target=SHAPED):
        rows = hub_init.policy_additions(old, SHAPED)
        self.assertEqual(len(rows), count, rows)
        self.assertIn(ITEM.rstrip('\n'), [row['text'] for row in rows])
        self.assertEqual(rules(apply(old, rows)), rules(target))

    def test_an_item_of_several_lines_is_one_addition_that_rebuilds_the_template(self):
        self.check(earlier('data.recent'), 3)  # as from v0.3.1
        self.check(earlier('data.recent', 'ops doctor', CLOSING), 4,  # as from v0.1.0
                   SHAPED.replace(CLOSING + '\n', ''))  # the closing line is told apart

    def test_an_item_that_is_there_in_part_is_replaced_whole(self):
        part = SHAPED.replace(ITEM, ITEM.splitlines(True)[0])
        rows = hub_init.policy_additions(part, SHAPED)
        self.assertEqual([(row['where'], row['anchor'], row['text']) for row in rows],
                         [('replace_item', '고친 일은 바로 적는다.', ITEM.rstrip('\n'))])
        self.assertEqual(hub_init.policy_additions(SHAPED, SHAPED), [])


class Commands(unittest.TestCase):
    def setUp(self):
        from test_doctor import DoctorTests  # the same hub the doctor tests use
        DoctorTests.setUp(self)

    def test_doctor_and_init_name_them_and_change_nothing(self):
        from v2_fixture import run_ops
        policy = self.root / harness_layout.POLICY_FILE
        text = policy.read_text(encoding='utf-8')
        lines = text.splitlines(True)
        kept = ''.join(line for line in lines if 'data.recent' not in line)
        self.assertNotEqual(kept, text)
        policy.write_text(kept, encoding='utf-8')
        done = run_ops(self.root, 'doctor', '--json')
        data = json.loads(done.stdout)['data']
        row = next(r for r in data['results'] if r['id'] == 'policy')
        self.assertEqual(row['status'], 'pass', row)
        self.assertIn('data.policy_additions', row['reason'])
        self.assertIn('data.recent', data['policy_additions'][0]['text'])
        self.assertEqual(policy.read_text(encoding='utf-8'), kept)

    def test_a_policy_in_the_users_own_words_gets_the_count_only(self):
        from v2_fixture import run_ops
        policy = self.root / harness_layout.POLICY_FILE
        required = policy.read_text(encoding='utf-8')
        rows = [dict(section='s', where='section_end', anchor=None, text='t%d.' % n) for n in range(7)]
        self.assertEqual(hub_init.additions_notice_only(rows[:6]), None)
        self.assertIn('7곳', hub_init.additions_notice_only(rows))
        self.assertIn('직접 쓴 것으로 보입니다', hub_init.additions_notice_only(rows))
        # The shipped tokens stay, so the item passes; every sentence of the template is gone.
        own = '\n'.join(line.replace('. ', ' and ').rstrip('.') for line in required.splitlines()) + '\n'
        policy.write_text(own, encoding='utf-8')
        data = json.loads(run_ops(self.root, 'doctor', '--json').stdout)['data']
        row = next(r for r in data['results'] if r['id'] == 'policy')
        self.assertNotIn('policy_additions', data)
        self.assertIn('seems to be written in your own words', row['reason'])
        self.assertIsNone(re.search('[가-힣]', row['reason'].replace('"## 인계 문서"', '').split('; ')[-1]), row['reason'])
        self.assertNotIn('data.policy_additions', row['reason'])
        self.assertEqual(policy.read_text(encoding='utf-8'), own)


if __name__ == '__main__':
    unittest.main()

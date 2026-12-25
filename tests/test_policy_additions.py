"""A hub from an earlier version keeps its own policy: init and doctor name every sentence of the shipped template
that is not there, where it goes, word for word as the template has it, and change nothing."""
import json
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


if __name__ == '__main__':
    unittest.main()

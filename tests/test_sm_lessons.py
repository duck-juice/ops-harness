#!/usr/bin/env python3
"""sm-lessons: which proposal comes, how often, what it says and what it leaves alone."""
import concurrent.futures
import datetime
import os
from pathlib import Path
import sys
import tempfile
import unittest
import layout_fixture as lf
from sm_support import hub, hub_doc, run

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'lib'))
import lessons
from handoff_io import LockTimeout, file_lock

TODAY = datetime.date.today().isoformat()
ONCE = '- L-%04d | 후보 | 1회 | rule %d | 2030-01-02 alpha "word %d"'
TWICE = '- L-%04d | 후보 | 2회 | rule %d | 2030-01-02 alpha "one" / 2030-01-03 beta "two"'


def pick(*lines):
    lesson = lessons.choose(lessons.parse('# LESSONS\n' + '\n'.join(lines) + '\n')[0])
    return lesson and lesson.id


class Choosing(unittest.TestCase):
    def test_order_of_kinds_and_numbers(self):
        broken = '- L-0009 | 적용 2030-01-05 | 2회 | kept badly | 2030-01-02 alpha "a" / 2030-01-03 beta "b" 어김 2030-01-06 어김 2030-01-07'
        star = '- L-0008 | 후보* | 1회 | always | 2030-01-02 alpha "always do it"'
        lines = [ONCE % (1, 1, 1), TWICE % (7, 7), TWICE % (6, 6), star, broken]
        self.assertEqual(pick(*lines), 'L-0009')
        self.assertEqual(pick(*lines[:4]), 'L-0008')
        self.assertEqual(pick(*lines[:3]), 'L-0006')
        self.assertIsNone(pick(lines[0]))

    def test_middle_of_a_long_ledger_is_seen(self):
        lines = [ONCE % (n, n, n) for n in range(1, 31)]
        lines[14] = TWICE % (15, 15)
        self.assertEqual(pick(*lines), 'L-0015')

    def test_same_day_and_project_count_once(self):
        self.assertIsNone(pick('- L-0001 | 후보 | 1회 | r | 2030-01-02 alpha "a" / 2030-01-02 alpha "b"'))
        self.assertEqual(pick('- L-0001 | 후보 | 2회 | r | 2030-01-02 alpha "a" / 2030-01-02 beta "b"'), 'L-0001')

    def test_asked_waits_for_a_later_day_and_never_blocks_another(self):
        asked = '- L-0001 | 후보* | 1회 | r | 2030-01-02 alpha "a" | 물음 2030-01-04'
        self.assertIsNone(pick(asked))
        self.assertEqual(pick(asked, TWICE % (2, 2)), 'L-0002')
        self.assertIsNone(pick(asked + ' / 2030-01-04 beta "same day"'))
        again = asked + ' / 2030-01-05 beta "later"'
        self.assertEqual(pick(again), 'L-0001')
        self.assertIsNone(pick(again + ' | 물음 2030-01-05'))
        # The same kind: what was never asked comes first.
        self.assertEqual(pick(again, '- L-0005 | 후보* | 1회 | r | 2030-01-02 alpha "a"'), 'L-0005')

    def test_broken_rule(self):
        rule = '- L-0001 | 적용 2030-01-05 | 1회 | r | 2030-01-02 alpha "a" | 지킴 2030-01-06 | 어김 2030-01-05 | 어김 2030-01-07'
        self.assertIsNone(pick(rule))  # one break after it was applied
        self.assertEqual(pick(rule + ', 어김 2030-01-08'), 'L-0001')
        self.assertIsNone(pick(rule + ' / 어김 2030-01-08 | 물음 2030-01-08'))
        self.assertEqual(pick(rule + ' / 어김 2030-01-08 | 물음 2030-01-08 | 어김 2030-01-09'), 'L-0001')

    def test_declined_never_comes_back(self):
        for status in ('거절', '거절 2030-01-04'):
            self.assertIsNone(pick('- L-0001 | %s | 2회 | r | 2030-01-02 alpha "a" / 2030-01-09 beta "b"' % status))

    def test_unreadable_lines_are_reported_and_not_picked(self):
        text = '\n'.join(('# LESSONS', TWICE % (1, 1), TWICE % (1, 2), '- L-0002 | candidate | 2회 | r | 2030-01-02 a "x"',
                          '- L-0003 | 후보* | 1회 | r | 2030-02-31 a "x"', '- L-0004 | 후보* | 1회 | r | 2030-01-02 a "x" extra',
                          '- L-0005 | 적용 | 1회 | r | 2030-01-02 a "x"', '- L-0006 | 후보 | 3회 | r | 2030-01-02 a "x"', 'note'))
        found, notices = lessons.parse(text)
        self.assertEqual([lesson.id for lesson in found], ['L-0006'])
        self.assertEqual([int(notice.split('째')[0]) for notice in sorted(notices)], [2, 3, 4, 5, 6, 7, 8, 9])
        self.assertIsNone(lessons.choose(found))

    def test_words_with_quotes_slashes_and_pipes(self):
        found, notices = lessons.parse('- L-0001 | 후보* | 2회 | use a | b, not c | 2030-01-02 my hub "say "x" / then" / 2030-01-03 beta "p | q"')
        self.assertEqual(notices, [])
        self.assertEqual(found[0].rule, 'use a | b, not c')
        self.assertEqual(found[0].evidence, [('2030-01-02', 'my hub', 'say "x" / then'), ('2030-01-03', 'beta', 'p | q')])

    def test_a_rule_of_one_project_goes_to_its_decisions_not_the_hub_policy(self):
        for line in (TWICE % (1, 1), '- L-0002 | 후보* | 1회 | r | 2030-01-02 alpha "a"'):
            line = line.replace(' beta "two"', ' alpha "two"')
            found = lessons.parse(line)[0][0]
            self.assertIn('\n넣을 곳: alpha DECISIONS.md\n', found.proposal('ko'))
            self.assertIn('\nWhere it goes: alpha DECISIONS.md\n', found.proposal('en'))
            self.assertNotIn('배운 규칙', found.proposal('ko'))
        # A name that is no registered project (the hub's own work) still goes to the hub policy.
        other = lessons.parse('- L-0003 | 후보* | 1회 | r | 2030-01-02 hub "a"')[0][0]
        self.assertIn('"배운 규칙"', other.proposal('ko', projects={'alpha'}))

    def test_widening_to_the_hub_is_asked_anew(self):
        applied = '- L-0001 | 적용 2030-01-04 | 1회 | r | 2030-01-02 alpha "a" | 넣을 곳 alpha DECISIONS.md'
        self.assertIsNone(pick(applied))
        again = applied.replace('"a"', '"a" / 2030-01-06 beta "b"')
        self.assertEqual(pick(again), 'L-0001')
        text = lessons.parse(again)[0][0].proposal('ko')
        self.assertIn('\n넣을 곳: 허브 정책 "배운 규칙"\n', text)
        self.assertIsNone(pick(again + ' | 물음 2030-01-06'))
        # A rule already in the hub policy is not proposed again.
        self.assertIsNone(pick('- L-0001 | 적용 2030-01-04 | 2회 | r | 2030-01-02 alpha "a" / 2030-01-06 beta "b"'))

    def test_removal_names_the_place_of_a_project_rule(self):
        rule = ('- L-0001 | 적용 2030-01-05 | 1회 | r | 2030-01-02 alpha "a" 어김 2030-01-06 어김 2030-01-07 '
                '| 넣을 곳 alpha DECISIONS.md')
        self.assertIn('\n있는 곳: alpha DECISIONS.md\n', lessons.parse(rule)[0][0].proposal('ko'))

    def test_four_lines(self):
        line = TWICE % (1, 1)
        found = lessons.parse(line)[0][0]
        self.assertEqual(found.proposal('ko'), '제안 L-0001: rule 1\n근거: 2030-01-02 alpha "one" / 2030-01-03 beta "two"\n'
                         '넣을 곳: 허브 정책 "배운 규칙"\n넣을까요? (네 / 고쳐서 / 아니요)')
        self.assertEqual(found.proposal('en'), 'Proposal L-0001: rule 1\nEvidence: 2030-01-02 alpha "one" / 2030-01-03 beta "two"\n'
                         'Where it goes: "Learned rules" in the hub policy\nShall I add it? (yes / with changes / no)')
        # A runbook of one project, until a second project meets the same thing.
        one = lessons.parse('- L-0001 | 후보 | 2회 | r | 2030-01-02 alpha "a" / 2030-01-03 alpha "b" | 넣을 곳 alpha runbooks/x.md | 물음 2030-01-03')
        self.assertIn('\n넣을 곳: alpha runbooks/x.md\n', one[0][0].proposal('ko'))
        self.assertIn('"배운 규칙"', lessons.parse(line + ' | 넣을 곳 alpha runbooks/x.md')[0][0].proposal('ko'))
        broken = lessons.parse('- L-0002 | 적용 2030-01-05 | 1회 | r | 2030-01-02 alpha "a" 어김 2030-01-06 어김 2030-01-07')[0][0]
        self.assertEqual(broken.proposal('ko'), '제안 L-0002(빼기): r\n근거: 적용 2030-01-05, 어김 2030-01-06, 2030-01-07\n'
                         '있는 곳: 허브 정책 "배운 규칙"\n뺄까요? (네 / 고쳐서 / 아니요)')


class Tool(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = hub(Path(self.tmp.name) / 'hub', config={'handoff': {'lock_timeout_seconds': 10}})
        self.ledger = hub_doc(self.root, 'LESSONS.md')

    def tool(self, *args):
        return run(self.root, 'sm-lessons', *args)

    def propose(self, lang='ko'):
        done = self.tool('propose', '--lang', lang)
        self.assertEqual(done.returncode, 0, done.stderr)
        return done

    def test_one_at_a_time_marked_and_never_repeated(self):
        # The fixture dates are ahead of the clock: the mark follows the evidence, so it does not ask again.
        text = '# LESSONS\r\n\r\n%s\r\n%s  \r\nkeep me\r\n%s' % (ONCE % (1, 1, 1), TWICE % (2, 2), TWICE % (3, 3))
        self.ledger.write_bytes(text.encode('utf-8'))
        os.chmod(self.ledger, 0o640)
        done = self.propose()
        self.assertEqual(len(done.stdout.splitlines()), 4)
        self.assertTrue(done.stdout.startswith('제안 L-0002: rule 2\n'))
        self.assertIn('5째 줄', done.stderr)
        self.assertNotIn('keep me', done.stderr)
        expected = text.replace('"two"  \r\n', '"two"   | 물음 2030-01-03\r\n')
        self.assertEqual(self.ledger.read_bytes().decode('utf-8'), expected)
        self.assertEqual(self.ledger.stat().st_mode & 0o777, 0o640)
        self.assertTrue(self.propose('en').stdout.startswith('Proposal L-0003: rule 3\n'))
        before = self.ledger.read_bytes()
        self.assertEqual(self.propose().stdout, '')
        done = self.tool('pending', '--lang', 'ko')
        self.assertEqual([block.split(':')[0] for block in done.stdout.split('\n\n')], ['제안 L-0002', '제안 L-0003'])
        self.assertEqual(self.ledger.read_bytes(), before)

    def test_the_tool_sends_only_a_registered_projects_rule_to_its_decisions(self):
        self.ledger.write_text('- L-0001 | 후보* | 1회 | r | 2030-01-02 alpha "a"\n'
                               '- L-0002 | 후보* | 1회 | r | 2030-01-02 hub "a"\n', encoding='utf-8')
        self.assertIn('\n넣을 곳: alpha DECISIONS.md\n', self.propose().stdout)
        self.assertIn('"배운 규칙"', self.propose().stdout)

    def asked(self, line, lang='ko'):
        """The last two lines the tool shows for this one line of the ledger: the place and the question."""
        self.ledger.write_text(line + '\n', encoding='utf-8')
        return self.propose(lang).stdout.splitlines()[2:]

    def assert_asks_which_project(self, line):
        self.assertEqual(self.asked(line), ['넣을 곳: 정하지 않음(근거의 프로젝트를 알 수 없음)',
                                            '어느 프로젝트의 규칙인가요? (프로젝트 이름 / 아니요)'], line)
        self.assertEqual(self.asked(line, 'en'), ['Where it goes: not decided (the project in the evidence is not known)',
                                                  'Which project is this rule for? (project name / no)'], line)

    def test_a_name_in_another_spelling_is_the_same_project(self):
        line = '- L-0001 | 후보* | 1회 | r | 2030-01-02 Alpha "a"'
        self.assertEqual(self.asked(line)[0], '넣을 곳: alpha DECISIONS.md')
        twice = '- L-0001 | 후보 | 2회 | r | 2030-01-02 alpha "a" / 2030-01-03 Alpha "b"'
        self.assertEqual(self.asked(twice)[0], '넣을 곳: alpha DECISIONS.md')

    def test_a_folder_path_is_not_taken_for_the_hub(self):
        self.assert_asks_which_project('- L-0001 | 후보* | 1회 | r | 2030-01-02 work/alpha "a"')

    def test_a_renamed_project_is_not_taken_for_the_hub(self):
        self.assert_asks_which_project('- L-0001 | 후보* | 1회 | r | 2030-01-02 former-name "a"')
        self.assert_asks_which_project('- L-0001 | 후보 | 2회 | r | 2030-01-02 alpha "a" / 2030-01-03 former-name "b"')

    def test_without_a_readable_registry_no_place_is_chosen(self):
        lf.registry_path(self.root).write_text('{broken', encoding='utf-8')
        self.assert_asks_which_project('- L-0001 | 후보* | 1회 | r | 2030-01-02 alpha "a"')
        self.assertIn('"배운 규칙"', self.asked('- L-0001 | 후보* | 1회 | r | 2030-01-02 hub "a"')[0])

    def test_one_projects_line_takes_only_its_runbook_or_decisions(self):
        line = '- L-0001 | 후보* | 1회 | r | 2030-01-02 alpha "a" | 넣을 곳 '
        for written in ('허브 정책', '허브 정책 "배운 규칙"', 'beta DECISIONS.md', 'alpha AGENTS.md', 'AGENTS.md'):
            self.assertEqual(self.asked(line + written)[0], '넣을 곳: alpha DECISIONS.md', written)
        for written in ('alpha runbooks/x.md', 'alpha DECISIONS.md'):
            self.assertEqual(self.asked(line + written)[0], '넣을 곳: ' + written)

    def test_the_mark_is_today(self):
        self.ledger.write_text('- L-0001 | 후보* | 1회 | r | 2020-01-02 alpha "a"\n', encoding='utf-8')
        self.propose()
        self.assertTrue(self.ledger.read_text(encoding='utf-8').endswith('"a" | 물음 %s\n' % TODAY))

    def test_pending_ends_with_an_answer(self):
        self.ledger.write_text('\n'.join((
            '- L-0001 | 적용 2030-01-04 | 1회 | r | 2030-01-02 alpha "a" | 물음 2030-01-04',
            '- L-0002 | 거절 | 1회 | r | 2030-01-02 alpha "a" | 물음 2030-01-04',
            '- L-0003 | 후보* | 1회 | r | 2030-01-02 alpha "a" | 물음 2030-01-04',
            '- L-0004 | 적용 2030-01-04 | 1회 | r | 2030-01-02 alpha "a" 어김 2030-01-05 어김 2030-01-06 | 물음 2030-01-06',
            '- L-0005 | 후보* | 1회 | not asked | 2030-01-02 alpha "a"')) + '\n', encoding='utf-8')
        done = self.tool('pending', '--lang', 'en')
        self.assertEqual([block.split(':')[0] for block in done.stdout.split('\n\n')], ['Proposal L-0003', 'Proposal L-0004 (removal)'])

    def test_no_ledger_is_not_made(self):
        for command in ('propose', 'pending'):
            done = self.tool(command, '--lang', 'ko')
            self.assertEqual((done.returncode, done.stdout), (0, ''), done.stderr)
        self.assertFalse(self.ledger.exists())

    def test_usage_symlink_and_lock(self):
        self.assertEqual(self.tool('propose').returncode, 2)
        self.assertEqual(self.tool('other', '--lang', 'ko').returncode, 2)
        real = Path(self.tmp.name) / 'elsewhere.md'
        real.write_text(TWICE % (1, 1) + '\n', encoding='utf-8')
        self.ledger.symlink_to(real)
        for command in ('propose', 'pending'):
            done = self.tool(command, '--lang', 'ko')
            self.assertEqual((done.returncode, done.stdout), (2, ''))
        self.assertNotIn('물음', real.read_text(encoding='utf-8'))
        self.ledger.unlink()
        self.ledger.symlink_to(self.ledger.name)  # a link to itself is not an empty ledger, on any Python
        for command in ('propose', 'pending'):
            done = self.tool(command, '--lang', 'ko')
            self.assertEqual((done.returncode, done.stdout), (2, ''))
        self.ledger.unlink()
        self.ledger.write_text(TWICE % (1, 1) + '\n', encoding='utf-8')
        with self.assertRaises(LockTimeout):
            with file_lock(self.ledger, 0):
                lessons.Ledger(self.ledger.parent.resolve(), 'LESSONS.md', 0).propose(TODAY)
        self.assertNotIn('물음', self.ledger.read_text(encoding='utf-8'))
        self.ledger.write_bytes(b'- L-0001 \xff\n')
        self.assertEqual(self.tool('propose', '--lang', 'ko').returncode, 2)

    def test_two_closings_at_once_ask_two_things(self):
        self.ledger.write_text('\n'.join(TWICE % (n, n) for n in range(1, 5)) + '\n', encoding='utf-8')
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            heads = sorted(done.stdout.split(':')[0] for done in pool.map(lambda _: self.propose(), range(4)))
        self.assertEqual(heads, ['제안 L-%04d' % n for n in range(1, 5)])
        self.assertEqual(self.ledger.read_text(encoding='utf-8').count('물음 2030-01-03'), 4)


if __name__ == '__main__':
    unittest.main()

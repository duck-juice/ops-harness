"""Deny rules in the user's own agent settings: shown first, written on their words, and all taken back."""
import json
import site
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'lib'))
import layout_fixture as lf  # noqa: E402
import hub_init  # noqa: E402
from v2_fixture import create_hub, child_env, run_ops, unit, write_registry  # noqa: E402
from test_v031_guide import POLICY_LINE  # noqa: E402

MINE = 'Read(//somewhere/of/mine)'


class DenyFixture(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name).resolve()
        self.root, self.home = base / 'hub', base / 'home'
        create_hub(self.root, [unit('alpha', do_not_read=['alpha/secret/**'])])
        (self.root / 'alpha').mkdir()
        self.settings = self.home / '.claude' / 'settings.json'
        self.settings.parent.mkdir(parents=True)
        self.settings.write_text(json.dumps({'model': 'x', 'permissions': {'deny': [MINE]}}), encoding='utf-8')

    def at_home(self):
        """The made-up home, with the caller's user site packages: PyYAML may be installed there."""
        return {'HOME': str(self.home), 'CLAUDE_CONFIG_DIR': '', 'PYTHONUSERBASE': site.getuserbase()}

    def ops(self, *args, code=0):
        done = run_ops(self.root, *args, env_overrides=self.at_home())
        self.assertEqual(done.returncode, code, done.stdout + done.stderr)
        return json.loads(done.stdout)

    def rules(self):
        return json.loads(self.settings.read_text(encoding='utf-8'))['permissions']['deny']

    def write(self):
        return self.ops('gen-deny', '--json', '--user-settings', '--confirmed', 'write them')

class DenyRemoveTests(DenyFixture):
    def test_the_preview_names_the_file_the_rules_and_the_way_back(self):
        before = self.settings.read_bytes()
        data = self.ops('gen-deny', '--json', '--user-settings', '--dry-run')['data']
        self.assertEqual(data['targets'][0]['settings_path'], str(self.settings))
        self.assertTrue(any('alpha/secret' in rule for rule in data['targets'][0]['added']))
        self.assertIn('gen-deny --remove', data['remove_with'])
        self.assertEqual(self.settings.read_bytes(), before)

    def test_writing_to_the_user_settings_needs_their_words(self):
        self.ops('gen-deny', '--json', '--user-settings', code=2)
        self.assertEqual(self.rules(), [MINE])

    def test_a_plain_run_asks_before_it_changes_the_user_settings(self):
        self.write()
        self.ops('gen-deny', '--json')  # nothing to change: success
        write_registry(self.root, [unit('alpha', do_not_read=['alpha/secret/**', 'alpha/later/**'])])
        by_hand = json.dumps({'permissions': {'deny': [MINE]}})
        for removed_by_hand in (False, True):
            if removed_by_hand:
                self.settings.write_text(by_hand, encoding='utf-8')
            before = self.settings.read_bytes()
            done = self.ops('gen-deny', '--json', code=1)
            self.assertTrue(done['data']['targets'][0]['needs_approval'])
            self.assertIn('--user-settings --dry-run', done['data']['ask'])
            self.assertEqual(self.settings.read_bytes(), before)
        self.settings.unlink()
        self.ops('gen-deny', '--json', code=1)
        self.assertFalse(self.settings.exists())
        self.write()
        self.assertTrue(any('alpha/later' in rule for rule in self.rules()))
        self.ops('gen-deny', '--json')

    def test_remove_leaves_no_rule_of_ours_and_every_rule_of_theirs(self):
        self.write()
        self.assertGreater(len(self.rules()), 1)
        self.ops('gen-deny', '--json', '--remove', code=2)
        before = self.settings.read_bytes()
        self.ops('gen-deny', '--json', '--remove', '--dry-run')
        self.assertEqual(self.settings.read_bytes(), before)
        self.ops('gen-deny', '--json', '--remove', '--confirmed', 'take them out')
        self.assertEqual(self.rules(), [MINE])
        self.assertEqual(json.loads(self.settings.read_text(encoding='utf-8'))['model'], 'x')
        ledger = json.loads(lf.output_path(self.root, 'deny_ledger').read_text(encoding='utf-8'))
        self.assertEqual(ledger['targets'], {})
        # doctor says again that nothing is written
        found = {r['id']: r for r in json.loads(run_ops(self.root, 'doctor', '--json').stdout)['data']['results']}
        self.assertEqual(found['deny-rules']['status'], 'warn')
        self.assertIn('--user-settings', found['deny-rules']['reason'])

    def test_rules_of_a_high_project_are_counted_and_not_spelled_out(self):
        write_registry(self.root, [unit('alpha', do_not_read=['alpha/secret/**']),
                                   unit('vault', 'work/zz-hidden-path', sensitivity='high',
                                        do_not_read=['work/zz-hidden-path/very-private-name/**'])])
        (self.root / 'work' / 'zz-hidden-path').mkdir(parents=True)

        def unnamed(value):
            text = json.dumps(value)
            self.assertNotIn('zz-hidden', text)
            self.assertNotIn('very-private', text)

        preview = self.ops('gen-deny', '--json', '--user-settings', '--dry-run')
        unnamed(preview)
        target = preview['data']['targets'][0]
        self.assertEqual([row['unit'] for row in target['high']], ['vault'])
        self.assertGreater(target['high'][0]['added'], 0)
        self.assertTrue(any('alpha/secret' in rule for rule in target['added']))
        unnamed(self.write())
        self.assertTrue(any('very-private' in rule for rule in self.rules()))
        unnamed(self.ops('gen-deny', '--json', '--remove', '--dry-run'))
        self.settings.write_text(json.dumps({'permissions': {'deny': [MINE]}}), encoding='utf-8')
        done = run_ops(self.root, 'self-check', '--json', env_overrides=self.at_home())
        unnamed([row for row in json.loads(done.stdout)['data']['checks'] if row['id'] == 'R-5.6.3'])

    def test_registering_a_high_project_offers_no_links(self):
        entry = unit('gamma', sensitivity='high')
        done = subprocess.run(['bash', str(REPO / 'bin' / 'ops'), 'add-unit', '--dry-run'], input=json.dumps(entry),
                              capture_output=True, text=True, env=child_env(self.root))
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        ask = json.loads(done.stdout)['data']['ask']
        self.assertEqual([row['about'] for row in ask], ['project-links'])
        self.assertNotIn('show_with', ask[0])
        self.assertIn('gamma', ask[0]['why'])

    def test_a_linked_settings_file_is_named_with_what_to_do(self):
        real = self.home / 'kept.json'
        self.settings.rename(real)
        self.settings.symlink_to(real)
        message = self.ops('gen-deny', '--json', '--user-settings', '--confirmed', 'write', code=70)['error']['message']
        self.assertIn(str(self.settings), message)
        self.assertIn('deny_targets', message)
        self.assertEqual(json.loads(real.read_text(encoding='utf-8'))['permissions']['deny'], [MINE])

    def test_one_file_under_two_names_is_written_and_cleared_once(self):
        alias = self.home / 'alias'
        alias.symlink_to(self.settings.parent)
        config = lf.hub_layout(self.root).path('config')
        configured = ('deny_targets:\n  - {runtime: claude-code, settings_path: "%s/settings.json", '
                      'adapter: claude-read}\n' % alias)
        for first in ('flag', 'config'):
            with self.subTest(first=first):
                if first == 'config':
                    config.write_text(configured, encoding='utf-8')
                    self.ops('gen-deny', '--json')
                self.write()
                config.write_text(configured, encoding='utf-8')
                self.assertEqual(len(self.ops('gen-deny', '--json')['data']['targets']), 1)
                self.assertEqual(len(self.write()['data']['targets']), 1)
                self.ops('gen-deny', '--json', '--remove', '--confirmed', 'take them out')
                self.assertEqual(self.rules(), [MINE])
                self.assertFalse(lf.output_path(self.root, 'deny_pending').exists())
                config.write_text('', encoding='utf-8')

    def test_self_check_compares_the_user_settings_too(self):
        def deny_findings():
            done = run_ops(self.root, 'self-check', '--json', env_overrides=self.at_home())
            return [row for row in json.loads(done.stdout)['data']['checks'] if row['id'] == 'R-5.6.3']

        self.write()
        self.assertEqual(deny_findings(), [])
        self.settings.write_text(json.dumps({'permissions': {'deny': [MINE]}}), encoding='utf-8')
        found = deny_findings()
        self.assertEqual([row['level'] for row in found], ['fail'])
        self.assertIn('--user-settings --dry-run', json.dumps(found))

    def test_registration_says_what_to_ask(self):
        entry = dict(unit('gamma'), do_not_read=['gamma/secret/**'])
        done = subprocess.run(['bash', str(REPO / 'bin' / 'ops'), 'add-unit', '--dry-run'], input=json.dumps(entry),
                              capture_output=True, text=True, env=child_env(self.root))
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        ask = json.loads(done.stdout)['data']['ask']
        self.assertEqual([row['about'] for row in ask], ['project-links', 'deny-rules'])
        self.assertIn('link-skills --project gamma --dry-run', ask[0]['show_with'])
        self.assertIn('gen-deny --user-settings --dry-run', ask[1]['show_with'])


# Dies right before the n-th call that changes a file, with no cleanup, as a kill does.
_KILLED_AT = '''
import os, sys
sys.path.insert(0, sys.argv[1])
left = int(sys.argv[2])
def counted(real):
    class Call:
        def __call__(self, *args, **kwargs):
            global left
            left -= 1
            if not left:
                os._exit(99)
            return real(*args, **kwargs)
    return Call()
for name in ('replace', 'mkdir', 'unlink', 'fchmod'):
    setattr(os, name, counted(getattr(os, name)))
from ops_runtime_cli import main
raise SystemExit(main(sys.argv[3:]))
'''


class KilledRunTests(DenyFixture):
    """gen-deny killed at any step: the next run goes on, and our rules never become the user's."""

    def killed(self, step, *args):
        done = subprocess.run([sys.executable, '-B', '-c', _KILLED_AT, str(REPO / 'lib'), str(step), 'gen-deny', *args],
                              capture_output=True, text=True, timeout=30,
                              env=child_env(self.root, self.at_home()))
        self.assertIn(done.returncode, (0, 99), done.stdout + done.stderr)
        return done.returncode == 99

    def reset(self):
        self.settings.write_text(json.dumps({'permissions': {'deny': [MINE]}}), encoding='utf-8')
        for kind in ('deny_ledger', 'deny_pending', 'deny_lock'):
            if lf.output_path(self.root, kind).exists():
                lf.output_path(self.root, kind).unlink()

    def assert_goes_on(self, *command, prepare=False):
        step = 0
        while True:
            step += 1
            self.reset()
            if prepare:
                self.write()
            if not self.killed(step, *command):
                break
            with self.subTest(step=step):
                self.ops('gen-deny', '--json', '--remove', '--dry-run')
                self.ops(*(['gen-deny'] + list(command)))
                self.ops('gen-deny', '--json', '--remove', '--confirmed', 'take them out')
                self.assertEqual(self.rules(), [MINE])
                self.assertFalse(lf.output_path(self.root, 'deny_pending').exists())
        self.assertGreater(step, 6)

    def test_a_write_killed_at_any_step_goes_on(self):
        self.assert_goes_on('--json', '--user-settings', '--confirmed', 'write them')

    def test_a_removal_killed_at_any_step_goes_on(self):
        self.assert_goes_on('--json', '--remove', '--confirmed', 'take them out', prepare=True)

    def test_a_settings_file_that_is_neither_before_nor_after_stops_and_says_what_to_do(self):
        step = 0
        journal = lf.output_path(self.root, 'deny_pending')
        while len(self.rules()) == 1:
            step += 1
            self.reset()
            self.assertTrue(self.killed(step, '--json', '--user-settings', '--confirmed', 'write them'))
        self.assertTrue(journal.exists())
        data = json.loads(self.settings.read_text(encoding='utf-8'))
        data['model'] = 'changed since'
        self.settings.write_text(json.dumps(data), encoding='utf-8')
        before = self.settings.read_bytes()
        for args in (('--remove', '--confirmed', 'take them out'), ('--remove', '--dry-run'), ()):
            message = self.ops('gen-deny', '--json', *args, code=70)['error']['message']
            self.assertIn(str(self.settings), message)
            self.assertIn(journal.name, message)
            self.assertIn('next_ledger', message)
        self.assertEqual(self.settings.read_bytes(), before)
        self.assertTrue(journal.exists())


class PolicyLineTests(unittest.TestCase):
    def test_the_shipped_line_word_for_word_is_there_whatever_follows(self):
        self.assertTrue(hub_init.has_closing_line('- ' + POLICY_LINE + ' 비밀값은 기록하지 않는다.'))

    def test_a_prohibition_in_another_sentence_does_not_undo_the_line(self):
        for line in ('- 마치자고 하면 묻지 않고 기록한다. 기록하면 안 되는 것은 비밀값이다.',
                     '- 작업을 끝낼 때 묻지 않고 남긴다. 이메일을 남기면 안 된다.'):
            self.assertTrue(hub_init.has_closing_line(line), line)

    def test_a_line_that_forbids_recording_without_asking_is_not_there(self):
        for line in ('- 마치자는 말에도 묻지 않고 기록하면 안 된다.', '- 마칠 때 묻지 않고 남겨서는 안 된다.'):
            self.assertFalse(hub_init.has_closing_line(line), line)


if __name__ == '__main__':
    unittest.main()

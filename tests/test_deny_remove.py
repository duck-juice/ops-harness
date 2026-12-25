"""Deny rules in the user's own agent settings: shown first, written on their words, and all taken back."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'lib'))
import layout_fixture as lf  # noqa: E402
import hub_init  # noqa: E402
from v2_fixture import create_hub, run_ops, unit, write_registry  # noqa: E402
from test_v031_guide import POLICY_LINE  # noqa: E402

MINE = 'Read(//somewhere/of/mine)'


class DenyRemoveTests(unittest.TestCase):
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

    def ops(self, *args, code=0):
        done = run_ops(self.root, *args, env_overrides={'HOME': str(self.home), 'CLAUDE_CONFIG_DIR': ''})
        self.assertEqual(done.returncode, code, done.stdout + done.stderr)
        return json.loads(done.stdout)

    def rules(self):
        return json.loads(self.settings.read_text(encoding='utf-8'))['permissions']['deny']

    def write(self):
        return self.ops('gen-deny', '--json', '--user-settings', '--confirmed', 'write them')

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

    def test_a_later_plain_run_keeps_the_user_settings_current(self):
        self.write()
        write_registry(self.root, [unit('alpha', do_not_read=['alpha/secret/**', 'alpha/later/**'])])
        self.ops('gen-deny', '--json')
        self.assertTrue(any('alpha/later' in rule for rule in self.rules()))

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

    def test_self_check_compares_the_user_settings_too(self):
        def deny_findings():
            done = run_ops(self.root, 'self-check', '--json', env_overrides={'HOME': str(self.home), 'CLAUDE_CONFIG_DIR': ''})
            return [row for row in json.loads(done.stdout)['data']['checks'] if row['id'] == 'R-5.6.3']

        self.write()
        self.assertEqual(deny_findings(), [])
        self.settings.write_text(json.dumps({'permissions': {'deny': [MINE]}}), encoding='utf-8')
        self.assertEqual([row['level'] for row in deny_findings()], ['fail'])

    def test_registration_says_what_to_ask(self):
        import subprocess
        from v2_fixture import child_env
        entry = dict(unit('gamma'), do_not_read=['gamma/secret/**'])
        done = subprocess.run(['bash', str(REPO / 'bin' / 'ops'), 'add-unit', '--dry-run'], input=json.dumps(entry),
                              capture_output=True, text=True, env=child_env(self.root))
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        ask = json.loads(done.stdout)['data']['ask']
        self.assertEqual([row['about'] for row in ask], ['project-links', 'deny-rules'])
        self.assertIn('link-skills --project gamma --dry-run', ask[0]['show_with'])
        self.assertIn('gen-deny --user-settings --dry-run', ask[1]['show_with'])


class PolicyLineTests(unittest.TestCase):
    def test_the_shipped_line_word_for_word_is_there_whatever_follows(self):
        self.assertTrue(hub_init.has_closing_line('- ' + POLICY_LINE + ' 비밀값은 기록하지 않는다.'))

    def test_a_line_that_forbids_recording_without_asking_is_not_there(self):
        for line in ('- 마치자는 말에도 묻지 않고 기록하면 안 된다.', '- 마칠 때 묻지 않고 남겨서는 안 된다.'):
            self.assertFalse(hub_init.has_closing_line(line), line)


if __name__ == '__main__':
    unittest.main()

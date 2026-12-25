"""The CI workflow stays read-only and pinned, and the suite runner's parallel setting is closed (static checks)."""
import re
import sys
import unittest
from pathlib import Path

import yaml

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'lib'))
import harness_verify  # noqa: E402
from ops_runtime_core import RuntimeFailure  # noqa: E402

WORKFLOWS = REPO / '.github' / 'workflows'


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.files = sorted(WORKFLOWS.glob('*.y*ml'))
        self.assertTrue(self.files)

    def test_token_is_read_only_and_no_secret_or_privileged_trigger(self):
        for path in self.files:
            text = path.read_text(encoding='utf-8')
            # BaseLoader keeps the key 'on' a string.
            data = yaml.load(text, Loader=yaml.BaseLoader)
            with self.subTest(path=path.name):
                self.assertEqual(data['permissions'], {'contents': 'read'})
                self.assertEqual(set(data['on']) - {'push', 'pull_request'}, set())
                self.assertIsNone(re.search(r'\$\{\{[^}]*secrets', text))
                for job in data['jobs'].values():
                    self.assertNotIn('permissions', job)

    def test_actions_are_pinned_and_checkout_keeps_no_credentials(self):
        for path in self.files:
            data = yaml.load(path.read_text(encoding='utf-8'), Loader=yaml.BaseLoader)
            for name, job in data['jobs'].items():
                for step in job['steps']:
                    with self.subTest(path=path.name, job=name, step=step.get('name') or step.get('uses')):
                        if 'uses' in step:
                            self.assertRegex(step['uses'], r'^actions/[a-z-]+@[0-9a-f]{40}$')
                        if step.get('uses', '').startswith('actions/checkout@'):
                            self.assertEqual(step['with']['persist-credentials'], 'false')
                        # Event values reach a shell only through env, never through text substitution.
                        self.assertIsNone(re.search(r'\$\{\{', step.get('run', '')))


    def test_linux_runs_the_newest_python_we_say_we_support(self):
        data = yaml.load((WORKFLOWS / 'ci.yml').read_text(encoding='utf-8'), Loader=yaml.BaseLoader)
        linux = {t['python'] for t in data['jobs']['test']['strategy']['matrix']['target'] if t['os'].startswith('ubuntu')}
        self.assertLessEqual({'3.9', '3.14'}, linux)


class SuiteJobsTests(unittest.TestCase):
    def test_setting_is_bounded(self):
        self.assertEqual(harness_verify.suite_jobs({'OPS_TEST_JOBS': '3'}), 3)
        self.assertIn(harness_verify.suite_jobs({}), range(1, 5))
        for bad in ('0', '33', '-1', 'x', '1 ', '٣'):
            with self.subTest(value=bad), self.assertRaises(RuntimeFailure):
                harness_verify.suite_jobs({'OPS_TEST_JOBS': bad})


if __name__ == '__main__':
    unittest.main()

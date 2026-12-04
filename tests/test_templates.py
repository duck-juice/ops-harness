"""Receiver templates (FIXES C1): the example registry and the hub policy pass the real loader and policy check.

The templates are written for the default layout, so these checks build a default-layout hub whatever
OPS_TEST_LAYOUT is. Paths come from harness_layout; no default directory name is spelled here.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import layout_fixture as lf  # noqa: E402  (also puts lib/ on sys.path)
import harness_layout  # noqa: E402
from harness_config import defaults_for  # noqa: E402
from harness_paths import GlobMatcher  # noqa: E402
from harness_verify import policy_content_results  # noqa: E402
from ops_runtime_core import load_hub_registry  # noqa: E402

TEMPLATES = lf.REPO / 'templates'
REGISTRY_EXAMPLE = TEMPLATES / 'registry.example.yaml'
HUB_POLICY = TEMPLATES / 'hub' / 'AGENTS.md'
HANDOFF = TEMPLATES / 'project-handoff'


class TemplateTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix='templates-')
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / 'hub'
        self.layout = lf.prepare_hub(self.root, mode='default')
        self.addCleanup(lf.clear_layout_cache)

    def install_registry(self):
        target = self.layout.path('registry')
        shutil.copyfile(REGISTRY_EXAMPLE, target)
        return target

    def test_example_registry_passes_the_closed_loader(self):
        self.install_registry()
        registry = load_hub_registry(self.root)
        names = [unit.name for unit in registry.units]
        self.assertEqual(names, ['alpha'])
        unit = registry.unit('alpha')
        # The example unit lives under the layout's projects directory, outside every reserved path.
        self.assertEqual(unit.primary_path, self.layout.rel('projects_dir') + '/alpha')
        self.assertFalse(self.layout.is_reserved(unit.primary_path))

    def test_example_registry_default_deny_covers_state_and_tmp_but_not_the_core(self):
        self.install_registry()
        registry = load_hub_registry(self.root)
        matcher = GlobMatcher(registry.effective_denies, False)
        state = self.layout.rel('state_dir')
        for key in ('state_dir', 'executor', 'ledger_dir', 'logs_dir', 'registry_report'):
            relative = self.layout.rel(key)
            with self.subTest(key=key):
                self.assertTrue(relative == state or relative.startswith(state + '/'))
                self.assertTrue(matcher.matches(relative + '/x'), relative)
        # Skill links point into the core (core/skills/...); denying the whole core could stop an agent from
        # reading files a skill refers to (docs/next-steps.md lists the platform behavior as not measured).
        core = lf.default_core_name('default')
        self.assertFalse(matcher.matches(core + '/skills/opener/SKILL.md'))
        self.assertFalse(matcher.matches(core + '/lib/x'))
        self.assertTrue(matcher.matches(self.layout.rel('tmp_dir') + '/x'))
        self.assertFalse(matcher.matches(self.layout.rel('projects_dir') + '/alpha/CONTEXT.md'))

    def test_example_registry_names_only_synthetic_units(self):
        text = REGISTRY_EXAMPLE.read_text(encoding='utf-8')
        self.install_registry()
        for unit in load_hub_registry(self.root).units:
            self.assertIn(unit.name, ('alpha', 'beta', 'gamma'))
        self.assertNotIn('/Users/', text.replace('/Users/example-user', ''))

    def test_hub_policy_satisfies_every_required_token(self):
        config = defaults_for(self.layout)
        self.assertEqual(config['policy']['required_tokens']['P7'], [self.layout.rel('hub_handoff_dir') + '/'])
        result = policy_content_results(HUB_POLICY.read_text(encoding='utf-8'), config)[0]
        self.assertEqual(result['status'], 'pass', result['reason'])

    def test_hub_policy_check_is_not_vacuous(self):
        config = defaults_for(self.layout)
        text = HUB_POLICY.read_text(encoding='utf-8')
        for key, tokens in config['policy']['required_tokens'].items():
            with self.subTest(token=key):
                stripped = text
                for token in tokens:
                    stripped = stripped.replace(token, '')
                self.assertEqual(policy_content_results(stripped, config)[0]['status'], 'fail')

    def test_handoff_templates_exist_for_hub_and_units(self):
        for name in ('AGENTS.md', 'CONTEXT.md', 'DECISIONS.md', 'SESSION_LOG.md'):
            with self.subTest(name=name):
                path = HANDOFF / name
                self.assertTrue(path.is_file())
                text = path.read_text(encoding='utf-8')
                self.assertTrue(text.strip())
                self.assertNotIn('/Users/', text.replace('/Users/example-user', ''))

    def test_handoff_templates_carry_no_example_records(self):
        decisions = (HANDOFF / 'DECISIONS.md').read_text(encoding='utf-8')
        self.assertEqual(re.findall(r'^##[ \t]', decisions, re.M), [])
        log = (HANDOFF / 'SESSION_LOG.md').read_text(encoding='utf-8')
        self.assertEqual([line for line in log.splitlines() if line.strip()], ['# SESSION LOG'])

    def test_session_tools_work_on_a_new_unit_from_the_templates(self):
        self.install_registry()
        core = lf.copy_core_tree(self.root / lf.default_core_name('default'))
        lf.link_entrypoint(self.root, mode='default')
        unit_dir = self.layout.path('projects_dir') / 'alpha'
        unit_dir.mkdir(parents=True)
        hub_dir = self.layout.path('hub_handoff_dir')
        shutil.copyfile(HUB_POLICY, self.root / harness_layout.POLICY_FILE)
        for name in ('CONTEXT.md', 'DECISIONS.md', 'SESSION_LOG.md'):
            shutil.copyfile(HANDOFF / name, hub_dir / name)
            shutil.copyfile(HANDOFF / name, unit_dir / name)
        env = dict(os.environ, OPS_HUB_ROOT=str(self.root), PYTHONDONTWRITEBYTECODE='1',
                   GIT_CONFIG_GLOBAL='/dev/null', GIT_CONFIG_NOSYSTEM='1')
        env.pop('OPS_ENTRY_REEXEC', None)

        def run(tool, *args, stdin=''):
            return subprocess.run([sys.executable, '-B', str(core / 'bin' / tool)] + [str(a) for a in args], input=stdin,
                                  capture_output=True, text=True, env=env, timeout=60)

        for label, scope, folder, first_id in (('hub', '--hub', hub_dir, 'HUB-D-0001'), ('unit', 'alpha', unit_dir, 'D-0001')):
            with self.subTest(target=label):
                log = folder / 'SESSION_LOG.md'
                done = run('sm-logblock', '--check', log)
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertIn('블록 0개', done.stderr)
                done = run('sm-decisions', scope)
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertEqual(done.stdout, '')
                self.assertIn('목록 0건', done.stderr)
                done = run('sm-brief', scope)
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertIn('**주요 결정:** 없음', done.stdout)
                payload = json.dumps(dict(title='first', date='2030-01-02', agreement='합성', decision='x', rejected='없음', reason='y'))
                done = run('sm-decision-write', folder / 'DECISIONS.md', stdin=payload)
                self.assertEqual((done.returncode, done.stdout.strip()), (0, first_id), done.stderr)
                body = '**목표:** 합성 목표.\n**완료:** 합성.\n**요약:** 합성 요약.\n'
                done = run('sm-logblock', log, '--agent', 'Codex', '--title', 'first session', stdin=body)
                self.assertEqual(done.returncode, 0, done.stderr)
                done = run('sm-logblock', '--check', log)
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertIn('블록 1개', done.stderr)
                done = run('sm-context-write', folder / 'CONTEXT.md', '--agent', 'Codex',
                           stdin=json.dumps({'append': {'next': ['- [ ] synthetic next']}}))
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertIn('synthetic next', (folder / 'CONTEXT.md').read_text(encoding='utf-8'))
                done = run('sm-decisions', scope)
                self.assertIn('목록 1건', done.stderr)
                self.assertIn(first_id, done.stdout)


if __name__ == '__main__':
    unittest.main()

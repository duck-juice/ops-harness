"""What an agent is told about the denied areas, and whether the generated platform rules can match at all.

Both gaps were found by running real agents against a hub. A rule spelled Read(/abs/path) did not block Claude Code,
which reads one leading slash as relative to the project that holds the settings file: an absolute path takes two.
And neither the policy nor the bootstrap and context responses said which paths are denied, so an agent that searched
a project got a secret file's line back without having been told to stay out.
"""
import json
import os
import re
import subprocess
import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import layout_fixture as lf  # noqa: E402  (also puts lib/ on sys.path)
import harness_layout  # noqa: E402
from test_init import InitCase  # noqa: E402

POLICY = lf.REPO / 'templates' / 'hub' / 'AGENTS.md'
README = lf.REPO / 'README.ko.md'
ONE_SLASH = re.compile(r'^Read\(/(?!/)')


def section(text, heading):
    start = text.index('\n' + heading + '\n')
    rest = text[start + len(heading) + 2:]
    end = rest.find('\n## ')
    return rest if end < 0 else rest[:end]


class DenySurfaceTests(InitCase):
    def ops(self, *args, stdin=None):
        env = {k: v for k, v in os.environ.items() if k not in ('OPS_HUB_ROOT', 'OPS_ENTRY_REEXEC')}
        env.update(GIT_CONFIG_GLOBAL='/dev/null', GIT_CONFIG_NOSYSTEM='1')
        done = subprocess.run([str(self.hub / harness_layout.ENTRY_NAME)] + list(args), env=env, cwd=str(self.hub), input=stdin,
                              capture_output=True, text=True, timeout=120)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return json.loads(done.stdout)

    def add_alpha(self):
        self.private = self.layout.rel('projects_dir') + '/alpha/customer-data/**'
        unit = dict(name='alpha', primary_path=self.layout.rel('projects_dir') + '/alpha', purpose='합성 예시 프로젝트', kind='project',
                    lifecycle='active', sensitivity='low', handoff_docs=['CONTEXT.md'], do_not_read=[self.private])
        self.ops('add-unit', '--json', '--scaffold', '--confirmed', 'alpha 등록: 시험', stdin=json.dumps(unit, ensure_ascii=False) + '\n')

    def rules(self):
        import gen_deny
        import ops_runtime_core as core
        return gen_deny.rules_for(core.load_hub_registry(str(self.hub)), str(self.hub), 'claude-code')

    def test_bootstrap_lists_the_hub_wide_denied_patterns(self):
        self.init_json()
        import ops_runtime_core as core
        declared = core.load_hub_registry(str(self.hub)).source['meta']['default_deny']
        self.assertTrue(declared)
        self.assertEqual(self.ops('bootstrap', '--json')['data']['default_deny'], declared)

    def test_context_lists_the_unit_denied_patterns(self):
        self.init_json()
        self.add_alpha()
        data = self.ops('context', 'alpha', '--json')['data']
        self.assertEqual(data['do_not_read'], [self.private])
        # The free-text restrictions stay what they were: a separate field.
        self.assertEqual(data['restrictions'], [])

    def test_generated_rules_spell_absolute_paths_with_two_slashes(self):
        self.init_json()
        self.add_alpha()
        rules = self.rules()
        self.assertTrue(rules)
        self.assertEqual([rule for rule in rules if ONE_SLASH.match(rule)], [])
        self.assertEqual([rule for rule in rules if not rule.startswith('Read(//')], [])
        self.assertIn('Read(/%s/**/.env)' % self.hub, rules)
        self.assertIn('Read(/%s/%s)' % (self.hub, self.private), rules)

    def test_gen_deny_replaces_the_rules_an_older_core_wrote_with_one_slash(self):
        self.init_json()
        self.path('config').write_text('version: 1\ndeny_targets:\n  - runtime: claude-code\n    settings_path: .claude/settings.json\n'
                                       '    adapter: claude-code\n', encoding='utf-8')
        settings = self.hub / '.claude' / 'settings.json'
        ledger = self.hub / self.layout.output_rel('deny_ledger')
        self.ops('gen-deny')
        wanted = json.loads(settings.read_text(encoding='utf-8'))['permissions']['deny']
        self.assertEqual(sorted(wanted), self.rules())
        # What the earlier generator left behind: the same rules with one leading slash, in the file and in its ledger.
        for path in (settings, ledger):
            path.write_text(path.read_text(encoding='utf-8').replace('Read(//', 'Read(/'), encoding='utf-8')
        self.assertTrue(all(ONE_SLASH.match(rule) for rule in json.loads(settings.read_text(encoding='utf-8'))['permissions']['deny']))
        self.ops('gen-deny')
        self.assertEqual(sorted(json.loads(settings.read_text(encoding='utf-8'))['permissions']['deny']), sorted(wanted))


class DenyTextTests(unittest.TestCase):
    def test_policy_says_where_the_denied_areas_are_listed_and_how_far_they_reach(self):
        boundary = section(POLICY.read_text(encoding='utf-8'), '## 읽기 경계')
        line = next(line for line in boundary.splitlines() if '`data.default_deny`' in line)
        for phrase in ('`./ops bootstrap --json`', '`./ops context <unit> --json`', '`data.do_not_read`', '읽기 도구', '검색', '셸',
                       '검색 범위에서도 뺀다', '사용자에게 묻는다'):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, line)

    @unittest.skipUnless(README.is_file(), 'README.ko.md is not part of this copy')
    def test_readme_shows_the_rule_form_and_how_to_check_it_with_an_agent(self):
        text = README.read_text(encoding='utf-8')
        rules = section(text, '## gen-deny: 절대 경로 규칙')
        for phrase in ('`Read(//', '슬래시를 하나 더', '에이전트로 확인', '거부되어야 합니다', '다시 실행'):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, rules)
        commands = section(text, '## 명령')
        self.assertIn('`data.default_deny`', next(line for line in commands.splitlines() if line.startswith('| `ops bootstrap --json`')))
        self.assertIn('`data.do_not_read`', next(line for line in commands.splitlines() if line.startswith('| `ops context <unit> --json`')))


if __name__ == '__main__':
    unittest.main()

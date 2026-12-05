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


README = lf.REPO / 'README.md'
NEXT_STEPS = lf.REPO / 'docs' / 'next-steps.md'
OPS_COMMANDS = r'(?:bootstrap|context|read|status|scan|gen-deny|self-check|verify|setup|add-unit)'
# A bare `ops <command>` (not ./ops, not <dir>/ops): with another ops on PATH it reaches a different hub.
BARE_OPS = re.compile(r'(?<![\w./-])ops ' + OPS_COMMANDS + r'\b')


def code_spans_and_blocks(text):
    """Inline code spans and lines inside fenced code blocks, in order."""
    items, fenced = [], False
    for line in text.splitlines():
        if line.startswith('```'):
            fenced = not fenced
            continue
        if fenced:
            items.append(line)
        else:
            items.extend(re.findall(r'`([^`\n]+)`', line))
    return items


def shell_lines(text):
    """Lines inside ```bash fenced blocks (the runnable examples; the layout tree is not one)."""
    lines, fenced, shell = [], False, False
    for line in text.splitlines():
        if line.startswith('```'):
            fenced, shell = not fenced, line.strip() == '```bash'
            continue
        if fenced and shell:
            lines.append(line)
    return lines


def section(text, heading):
    """Body of a '## ' section (up to the next '## ' heading)."""
    start = text.index('\n' + heading + '\n')
    rest = text[start + len(heading) + 2:]
    end = rest.find('\n## ')
    return rest if end < 0 else rest[:end]


class HubPolicyTextTests(unittest.TestCase):
    """Wording of the hub policy template that the setup flow relies on."""

    def setUp(self):
        self.text = HUB_POLICY.read_text(encoding='utf-8')
        self.start = section(self.text, '## 시작 절차')

    def test_policy_names_the_hub_root_entry_link_not_path(self):
        # CF1: an agent on a computer with another ops on PATH read a different hub.
        self.assertIn('이 문서의 `ops`는 허브 루트의 `./ops`다', self.start)
        self.assertIn('PATH에 있는 다른 `ops`를 쓰지 않는다', self.start)
        self.assertIn('`./ops bootstrap --json`', self.start)
        bare = [item for item in code_spans_and_blocks(self.text) if BARE_OPS.search(item)]
        self.assertEqual(bare, [])

    def test_policy_names_the_setup_skill_by_link_and_header_name(self):
        # CF2a: the link is session-manager-setup; agents that list skills by header name see `setup`.
        lines = [line for line in self.text.splitlines() if 'session-manager-setup' in line]
        self.assertTrue(lines)
        for line in lines:
            self.assertIn('`setup`', line)

    def test_policy_tells_the_agent_what_to_do_with_an_unreadable_setup_state(self):
        # CF5: without data.setup the policy alone gave no clue when the state file is broken.
        line = next(line for line in self.start.splitlines() if 'W_SETUP_STATE_INVALID' in line)
        self.assertIn('사용자에게 알리고', line)
        self.assertIn('세팅을 할지 묻는다', line)


class ReadmeTextTests(unittest.TestCase):
    def setUp(self):
        self.text = README.read_text(encoding='utf-8')

    def test_readme_examples_use_the_hub_root_entry_link(self):
        # CF1: runnable examples call ./ops, and the command table says what ops means.
        lines = shell_lines(self.text)
        self.assertTrue(any('./ops bootstrap --json' in line for line in lines))
        bare = [line for line in lines if BARE_OPS.search(line)]
        self.assertEqual(bare, [])
        commands = section(self.text, '## 명령')
        self.assertIn('`./ops`', commands)
        self.assertIn('PATH', commands)

    def test_readme_opens_setup_first_only_when_pending(self):
        # CF5: deferred keeps the signal but the agent does not offer setup first.
        install = section(self.text, '## 설치')
        lines = [line for line in install.splitlines() if '요청을 처리하기 전에' in line]
        self.assertTrue(lines)
        for line in lines:
            self.assertIn('`pending`', line)
            self.assertIn('`deferred`', line)
        self.assertIn('`./ops setup --later --confirmed "<사유>"`', install)
        self.assertNotIn('`ops setup --later`', self.text)
        self.assertIn('`setup`', next(line for line in install.splitlines() if 'session-manager-setup' in line))

    def test_readme_states_the_editable_registry_shape(self):
        # CD3: shape errors are not fixed by changing unit values.
        add_unit = section(self.text, '## 프로젝트 등록(add-unit)')
        for phrase in ('LF 줄 끝', '최상위 블록 매핑', '블록 목록이거나 빈 `[]`',
                       '`registry text shape is not editable`', '값을 바꿔 다시 시도하지 말고'):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, add_unit)

    def test_readme_failure_sentence_matches_the_rollback(self):
        # C2: a failure after the replace is rolled back; a failed rollback is named in the message.
        add_unit = section(self.text, '## 프로젝트 등록(add-unit)')
        self.assertNotIn('중간에 실패하면 등록부는 이전 그대로입니다', add_unit)
        self.assertIn('이전 등록부로 되돌립니다', add_unit)
        self.assertIn('되돌리지 못하면 오류 메시지가 그 사실을 알립니다', add_unit)
        self.assertIn('`--scaffold`로 만든 폴더와 문서는 남습니다', add_unit)
        self.assertIn('bootstrap 응답', add_unit)

    def test_readme_names_the_agent_families_the_handoff_tools_accept(self):
        # A4: other agents cannot write the setup session's first record or the closer record.
        tools = section(self.text, '## 세션 인계 도구와 스킬')
        rule = next(line for line in tools.splitlines() if line.startswith('**세션 라벨 규칙.**'))
        for phrase in ('정해진 에이전트 계열만', '세팅 세션의 첫 기록', 'closer 기록', '계열을 더하면',
                       '`sm-context-write`', '`sm-label --strict'):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, rule)

    def test_readme_stuck_executor_follows_init(self):
        # AF3: init rebuilds a half-made venv and replaces a broken executor file only with --executor.
        stuck = section(self.text, '## 막혔을 때')
        line = next(line for line in stuck.splitlines() if 'executor or dependencies unavailable' in line)
        for phrase in ('pip', '덮어쓰지 않고 멈춥니다', '`core/bin/init --executor <python 경로>`', '바꿉니다'):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, line)
        # init --json writes one JSON line even when it fails before the layout is known.
        self.assertIn('실패해도 JSON 한 줄', section(self.text, '## 설치'))

    def test_readme_says_where_json_goes(self):
        # AF2: --json is accepted only right after the command name (and its positional arguments).
        commands = section(self.text, '## 명령')
        line = next(line for line in commands.splitlines() if '다른 옵션보다 앞에' in line)
        self.assertIn('`--json`', line)
        self.assertIn('`E_USAGE`', line)

    def test_readme_add_unit_names_refusals_would_create_and_confirmed(self):
        # A3·A5·CF4: path refusals without --scaffold, the dry-run creation list, and the --confirmed rule.
        add_unit = section(self.text, '## 프로젝트 등록(add-unit)')
        for phrase in ('`data.scaffold.would_create`', '`E_POLICY_BLOCKED`', '폴더가 아닌 파일', '`do_not_read`',
                       '다른 unit', '1~200자', '한 줄', '`--scaffold`가 없어도'):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, add_unit)
        missing = next(line for line in add_unit.splitlines() if 'W_MISSING_ROOT' in line)
        self.assertIn('`--scaffold`도 없을 때만', missing)

    def test_readme_states_where_init_works(self):
        # init refuses an OPS_HUB_ROOT that is not the core's parent and may not promise the setup session.
        install = section(self.text, '## 설치')
        self.assertIn('코어가 허브 바로 아래에 있는 배치만', install)
        self.assertIn('아무것도 만들지 않고', install)
        self.assertIn('스킬 링크', install)


class NextStepsTextTests(unittest.TestCase):
    def setUp(self):
        self.text = NEXT_STEPS.read_text(encoding='utf-8')

    def test_add_unit_write_order_includes_scaffold(self):
        line = next(line for line in self.text.splitlines() if line.startswith('- **`ops add-unit`**'))
        order = ['`registry_lock`', '`registry.assert_unchanged()`', '`--scaffold`', '`registry_backup`',
                 '원자 교체', '`registry_changes`']
        positions = [line.find(step) for step in order]
        self.assertNotIn(-1, positions, line)
        self.assertEqual(positions, sorted(positions), line)

    def test_known_limits_name_the_left_lock_and_the_setup_state_file_shape(self):
        limits = section(self.text, '## 알려진 한계')
        self.assertIn('`registry.lock`', limits)
        self.assertIn('사람이', limits)
        self.assertIn('`ops setup --complete`', limits)
        for shape in ('심링크', '하드링크', '특수 파일'):
            with self.subTest(shape=shape):
                self.assertIn(shape, limits)

    def test_known_limits_name_the_agent_families_and_the_hub_handoff_template(self):
        # A4: unknown agents cannot write the first record or closer record.
        # AF4: init copies the project handoff templates into the hub handoff folder.
        limits = section(self.text, '## 알려진 한계')
        for phrase in ('정해진 에이전트 계열만', '세팅 세션의 첫 기록', 'closer 기록', '계열을 더하면',
                       '프로젝트용 템플릿', '허브 인계 문서'):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, limits)


if __name__ == '__main__':
    unittest.main()

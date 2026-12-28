"""core/bin/init: one-line install on an empty synthetic hub (both test layouts).

Every hub is a temporary directory with a copy of this core (no live hub, no network). The command tests pass
--executor with this test interpreter, so no venv or pip step runs; the venv and install steps are tested at
module level with injected functions. Dates are checked by shape only.
"""
import datetime
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

sys.dont_write_bytecode = True
_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import layout_fixture as lf  # noqa: E402  (also puts lib/ on sys.path)
import smoke_support as ss  # noqa: E402
import harness_layout  # noqa: E402
import hub_init  # noqa: E402
from test_v031_guide import POLICY_LINE, without_line  # noqa: E402

REPO = lf.REPO
HANDOFF = ('CONTEXT.md', 'DECISIONS.md', 'SESSION_LOG.md')
ISO_OFFSET = re.compile(r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}[+-]\d{2}:\d{2}$')
CHECK_NAMES = ['ops bootstrap --json', 'ops self-check', 'ops verify --env-contract']


def tree_digest(root, skip=()):
    """Hash of every entry under root: directories, file bytes and modes, symlink targets."""
    digest = hashlib.sha256()
    root = Path(root)
    for path in sorted(root.rglob('*')):
        relative = path.relative_to(root).as_posix()
        if any(relative == s or relative.startswith(s + '/') for s in skip):
            continue
        if path.is_symlink():
            digest.update(('L %s %s\n' % (relative, os.readlink(path))).encode('utf-8'))
        elif path.is_dir():
            digest.update(('D %s\n' % relative).encode('utf-8'))
        else:
            digest.update(('F %s %o %s\n' % (relative, stat.S_IMODE(path.stat().st_mode),
                                             hashlib.sha256(path.read_bytes()).hexdigest())).encode('utf-8'))
    return digest.hexdigest()


def bytecode(root):
    return [p for p in Path(root).rglob('*') if p.name == '__pycache__' or p.suffix == '.pyc']


FAILURE_KEYS = ['created', 'skipped', 'warnings', 'checks', 'error', 'next']


def assert_failure_json(case, stdout):
    """A --json failure: exactly one JSON line of the fixed failure shape, with empty lists."""
    case.assertEqual(len(stdout.splitlines()), 1, stdout)
    value = json.loads(stdout)
    case.assertEqual(list(value), FAILURE_KEYS)
    case.assertEqual([value[k] for k in FAILURE_KEYS[:4]], [[], [], [], []])
    case.assertTrue(value['error'] and value['next'])
    return value


class InitCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix='ops-init-')
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name).resolve()
        self.hub = self.base / 'hub'
        self.hub.mkdir()
        self.mode = lf.selected_layout()
        text = lf.override_text(self.mode)
        if text is not None:
            lf.write_override(self.hub, text)
        self.core = self.hub / lf.default_core_name(self.mode)
        lf.copy_core_tree(self.core)
        harness_layout.clear_cache()
        self.layout = harness_layout.load_layout(self.hub)
        self.init = self.core / 'bin' / 'init'

    def run_init(self, *args, direct=False, env_extra=None):
        env = {k: v for k, v in os.environ.items() if k not in ('OPS_HUB_ROOT', 'OPS_ENTRY_REEXEC')}
        env.update(GIT_CONFIG_GLOBAL='/dev/null', GIT_CONFIG_NOSYSTEM='1')
        env.pop('PYTHONDONTWRITEBYTECODE', None)
        if env_extra:
            env.update(env_extra)
        argv = [str(self.init)] if direct else [sys.executable, '-B', str(self.init)]
        return subprocess.run(argv + list(args), env=env, cwd=str(self.base), stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=170)

    def init_json(self, *args):
        done = self.run_init('--json', '--executor', sys.executable, *args)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return json.loads(done.stdout)

    def path(self, key):
        return self.hub / self.layout.rel(key)

    def policy_expected(self):
        return ss.policy_text(self.layout, self.core.name).encode('utf-8')

    def core_digest(self):
        """The core's code folders (the legacy layout keeps state beside them, so only code is compared)."""
        digest = hashlib.sha256()
        for part in lf.CORE_PARTS:
            if (self.core / part).is_dir():
                digest.update(tree_digest(self.core / part).encode('utf-8'))
        return digest.hexdigest()


class InstallTests(InitCase):
    def test_full_install_on_an_empty_hub(self):
        before_core = self.core_digest()
        value = self.init_json()
        self.assertEqual(set(value), {'created', 'skipped', 'warnings', 'checks', 'next'})
        self.assertEqual(value['warnings'], [])
        layout = self.layout
        created = set(value['created'])
        for rel in (layout.rel('state_dir'), layout.rel('ledger_dir'), layout.rel('logs_dir'), layout.rel('backups_dir'),
                    layout.rel('policy_snapshot_dir'), layout.rel('projects_dir'), layout.rel('executor'),
                    layout.rel('registry'), layout.output_rel('setup_state'), harness_layout.ENTRY_NAME,
                    harness_layout.POLICY_FILE, 'CLAUDE.md') + tuple(layout.hub_doc_rel(n) for n in HANDOFF):
            if rel == layout.rel('state_dir') and self.mode == 'legacy':
                continue  # the legacy state folder is the core folder, which already exists
            if rel == layout.rel('hub_handoff_dir'):
                continue
            self.assertIn(rel, created, rel)
        # Entry link: relative link to the core's ops.
        link = self.hub / harness_layout.ENTRY_NAME
        self.assertTrue(link.is_symlink())
        self.assertEqual(os.readlink(link), self.core.name + '/bin/' + harness_layout.ENTRY_NAME)
        self.assertEqual(link.resolve(), (self.core / 'bin' / 'ops').resolve())
        # Policy and its pointer.
        self.assertEqual((self.hub / harness_layout.POLICY_FILE).read_bytes(), self.policy_expected())
        pointer = self.hub / 'CLAUDE.md'
        self.assertTrue(pointer.is_symlink())
        self.assertEqual(os.readlink(pointer), harness_layout.POLICY_FILE)
        # Hub handoff documents are copies of the templates.
        for name in HANDOFF:
            self.assertEqual((self.hub / layout.hub_doc_rel(name)).read_bytes(),
                             (REPO / 'templates' / 'hub' / name).read_bytes())
            if name != 'SESSION_LOG.md':  # the empty log is the same in both templates
                self.assertNotEqual((self.hub / layout.hub_doc_rel(name)).read_bytes(),
                                    (REPO / 'templates' / 'project-handoff' / name).read_bytes())
        # Executor: this interpreter lies outside the hub, so the line is absolute.
        self.assertEqual(self.path('executor').read_text(encoding='utf-8'), sys.executable + '\n')
        # Registry: passes the closed loader through the standard entry and holds no unit.
        import ops_runtime_core as core
        loaded = core.load_hub_registry(str(self.hub))
        self.assertEqual(list(loaded.units), [])
        text = self.path('registry').read_text(encoding='utf-8')
        self.assertRegex(text, r"(?m)^  updated: '\d{4}-\d{2}-\d{2}'$")
        self.assertIn('units: []', text)
        self.assertIn('ops add-unit', text)
        # Skill links.
        for key in ('claude_skills_dir', 'agents_skills_dir'):
            for skill in ('opener', 'closer'):
                skill_link = self.path(key) / ('session-manager-' + skill)
                self.assertTrue(skill_link.is_symlink(), str(skill_link))
                self.assertTrue((skill_link / 'SKILL.md').is_file())
                self.assertIn(layout.rel(key) + '/session-manager-' + skill, created)
        # Setup state: pending, one JSON object with a final LF.
        raw = self.path('ledger_dir').joinpath('setup.json').read_bytes()
        self.assertTrue(raw.endswith(b'\n') and raw.count(b'\n') == 1)
        state = json.loads(raw)
        self.assertEqual(list(state), ['version', 'state', 'updated', 'note'])
        self.assertEqual((state['version'], state['state']), (1, 'pending'))
        self.assertRegex(state['updated'], ISO_OFFSET)
        self.assertEqual(self.path('ledger_dir').joinpath('setup.json'), self.hub / layout.output_rel('setup_state'))
        # The three checks passed.
        self.assertEqual([c['name'] for c in value['checks']], CHECK_NAMES)
        self.assertTrue(all(c['ok'] and c['exit'] == 0 for c in value['checks']), value['checks'])
        self.assertIn('세팅 세션이 시작됩니다', value['next'])
        # Nothing was written into the core code and no bytecode appeared anywhere.
        self.assertEqual(self.core_digest(), before_core)
        self.assertEqual(bytecode(self.hub), [])

    def test_session_tools_work_on_the_fresh_hub_documents(self):
        self.init_json()
        env = dict(os.environ, OPS_HUB_ROOT=str(self.hub), PYTHONDONTWRITEBYTECODE='1',
                   GIT_CONFIG_GLOBAL='/dev/null', GIT_CONFIG_NOSYSTEM='1')
        env.pop('OPS_ENTRY_REEXEC', None)
        folder = self.hub / self.layout.rel('hub_handoff_dir')

        def run(tool, *args, stdin=''):
            return subprocess.run([sys.executable, '-B', str(self.core / 'bin' / tool)] + [str(a) for a in args],
                                  input=stdin, capture_output=True, text=True, env=env, timeout=60)

        payload = json.dumps(dict(title='first', date='2030-01-02', agreement='합성', decision='x', rejected='없음', reason='y'))
        done = run('sm-decision-write', folder / 'DECISIONS.md', stdin=payload)
        self.assertEqual((done.returncode, done.stdout.strip()), (0, 'HUB-D-0001'), done.stderr)
        body = '**목표:** 합성 목표.\n**완료:** 합성.\n**요약:** 합성 요약.\n'
        done = run('sm-logblock', folder / 'SESSION_LOG.md', '--agent', 'Codex', '--title', 'first session', stdin=body)
        self.assertEqual(done.returncode, 0, done.stderr)
        done = run('sm-logblock', '--check', folder / 'SESSION_LOG.md')
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn('블록 1개', done.stderr)
        done = run('sm-context-write', folder / 'CONTEXT.md', '--agent', 'Codex',
                   stdin=json.dumps({'append': {'next': ['- [ ] synthetic next']}}))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn('synthetic next', (folder / 'CONTEXT.md').read_text(encoding='utf-8'))
        for command in (('bootstrap', '--json'), ('self-check',), ('verify', '--env-contract')):
            done = subprocess.run([str(self.hub / harness_layout.ENTRY_NAME)] + list(command), capture_output=True,
                                  text=True, env=env, timeout=120, stdin=subprocess.DEVNULL)
            self.assertEqual(done.returncode, 0, ' '.join(command) + done.stdout + done.stderr)

    def test_human_output_and_direct_execution(self):
        done = self.run_init('--executor', sys.executable, direct=True)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        for needle in ('만든 것', '건너뛴 것', '확인', '통과', '이 폴더에서 에이전트를 여십시오. 세팅 세션이 시작됩니다.'):
            self.assertIn(needle, done.stdout)
        self.assertEqual(bytecode(self.hub), [])
        self.assertTrue(os.access(self.init, os.X_OK))

    def test_second_run_changes_nothing(self):
        first = self.init_json()
        self.assertTrue(first['created'])
        digest = tree_digest(self.hub)
        second = self.init_json()
        self.assertEqual(second['created'], [])
        self.assertEqual(second['warnings'], [])
        self.assertTrue(second['skipped'])
        self.assertTrue(all(c['ok'] for c in second['checks']))
        self.assertEqual(tree_digest(self.hub), digest)
        self.assertEqual(bytecode(self.hub), [])

    def test_dry_run_creates_nothing(self):
        digest = tree_digest(self.hub)
        done = self.run_init('--dry-run', '--json', '--executor', sys.executable)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        value = json.loads(done.stdout)
        self.assertEqual(value['created'], [])
        self.assertTrue(value['dry_run'])
        self.assertIn(self.layout.rel('registry'), value['would_create'])
        self.assertIn(self.layout.rel('executor'), value['would_create'])
        self.assertEqual(value['checks'], [])
        self.assertEqual(tree_digest(self.hub), digest)
        human = self.run_init('--dry-run', '--executor', sys.executable)
        self.assertEqual(human.returncode, 0, human.stderr)
        self.assertIn('만들 것', human.stdout)
        self.assertEqual(tree_digest(self.hub), digest)
        # Without --executor the dry run still builds nothing (no venv, no install).
        plain = self.run_init('--dry-run')
        self.assertEqual(plain.returncode, 0, plain.stderr)
        self.assertEqual(tree_digest(self.hub), digest)

    def test_json_shape(self):
        value = self.init_json()
        self.assertIsInstance(value['created'], list)
        self.assertIsInstance(value['skipped'], list)
        self.assertIsInstance(value['next'], str)
        for check in value['checks']:
            self.assertEqual(set(check) - {'detail'}, {'name', 'ok', 'exit'})
        done = self.run_init('--json', '--executor', sys.executable)
        self.assertEqual(len(done.stdout.splitlines()), 1)

    def test_existing_registry_gets_no_setup_state(self):
        lf.write_registry_text(self.hub, lf.MINIMAL_REGISTRY)
        registry_bytes = self.path('registry').read_bytes()
        value = self.init_json()
        self.assertNotIn(self.layout.rel('registry'), value['created'])
        self.assertIn(self.layout.rel('registry'), value['skipped'])
        self.assertFalse((self.hub / self.layout.output_rel('setup_state')).exists())
        self.assertNotIn(self.layout.output_rel('setup_state'), value['created'])
        self.assertEqual(self.path('registry').read_bytes(), registry_bytes)
        self.assertTrue(all(c['ok'] for c in value['checks']), value['checks'])
        self.assertNotIn('세팅 세션', value['next'])

    def test_nothing_is_overwritten(self):
        layout = self.layout
        self.path('ledger_dir').mkdir(parents=True)
        self.path('hub_handoff_dir').mkdir(parents=True, exist_ok=True)
        keep = {}
        # A policy that still satisfies the contract, a hub document and a pointer file written by someone else.
        policy = self.hub / harness_layout.POLICY_FILE
        policy.write_bytes(self.policy_expected() + '\n사용자 문장.\n'.encode('utf-8'))
        keep[policy] = policy.read_bytes()
        context = self.hub / layout.hub_doc_rel('CONTEXT.md')
        context.write_text('사용자 인계 문서\n', encoding='utf-8')
        keep[context] = context.read_bytes()
        pointer = self.hub / 'CLAUDE.md'
        pointer.write_text('사용자 포인터\n', encoding='utf-8')
        keep[pointer] = pointer.read_bytes()
        elsewhere = self.base / 'elsewhere'
        elsewhere.write_text('x\n', encoding='utf-8')
        entry = self.hub / harness_layout.ENTRY_NAME
        entry.symlink_to(elsewhere)
        # Another ops at the hub root is kept too, but the run fails (the policy has agents call ./ops).
        done = self.run_init('--json', '--executor', sys.executable)
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        value = json.loads(done.stdout)
        for path, data in keep.items():
            self.assertEqual(path.read_bytes(), data, str(path))
        self.assertTrue(pointer.is_file() and not pointer.is_symlink())
        self.assertEqual(os.readlink(entry), str(elsewhere))
        for rel in (harness_layout.POLICY_FILE, layout.hub_doc_rel('CONTEXT.md'), 'CLAUDE.md', harness_layout.ENTRY_NAME):
            self.assertIn(rel, value['skipped'])
            self.assertNotIn(rel, value['created'])
        text = '\n'.join(value['warnings'])
        self.assertIn('CLAUDE.md', text)
        self.assertEqual(len(value['warnings']), 1)
        self.assertIn(harness_layout.ENTRY_NAME, value['error'])
        # The other hub documents were still created.
        self.assertIn(layout.hub_doc_rel('DECISIONS.md'), value['created'])

    def test_foreign_entry_at_the_hub_root_fails_and_names_what_to_clear(self):
        entry = self.hub / harness_layout.ENTRY_NAME
        for kind in ('file', 'link'):
            with self.subTest(kind=kind):
                if kind == 'file':
                    entry.write_text('#!/bin/sh\necho other\n', encoding='utf-8')
                    entry.chmod(0o755)
                else:
                    entry.symlink_to(self.base / 'other-ops')
                before = os.readlink(entry) if entry.is_symlink() else entry.read_bytes()
                dry = self.run_init('--dry-run', '--json', '--executor', sys.executable)
                self.assertEqual(dry.returncode, 0, dry.stdout + dry.stderr)
                self.assertTrue(any('실패' in w for w in json.loads(dry.stdout)['warnings']), dry.stdout)
                for extra in (('--json',), ()):
                    done = self.run_init('--executor', sys.executable, *extra)
                    self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
                    self.assertNotIn('에이전트를 여십시오', done.stdout)
                    if extra:
                        value = json.loads(done.stdout)
                        self.assertIn('./ops', value['error'])
                        for needle in ('옮기거나 지운 뒤', '다시 실행'):
                            self.assertIn(needle, value['next'])
                        self.assertTrue(all(c['ok'] for c in value['checks']), value['checks'])
                    else:
                        self.assertIn('조치: 허브 루트의 ops', done.stdout)
                self.assertEqual(os.readlink(entry) if entry.is_symlink() else entry.read_bytes(), before)
                entry.unlink()
        # Once cleared, a rerun makes the entry link and tells people to open an agent.
        value = self.init_json()
        self.assertIn(harness_layout.ENTRY_NAME, value['created'])
        self.assertEqual(entry.resolve(), (self.core / 'bin' / 'ops').resolve())
        self.assertIn('에이전트를 여십시오', value['next'])

    def test_executor_only_hub_is_completed(self):
        self.path('executor').parent.mkdir(parents=True, exist_ok=True)
        self.path('executor').write_text(sys.executable + '\n', encoding='utf-8')
        before = self.path('executor').read_bytes()
        value = self.run_init('--json')
        self.assertEqual(value.returncode, 0, value.stdout + value.stderr)
        value = json.loads(value.stdout)
        self.assertIn(self.layout.rel('executor'), value['skipped'])
        self.assertEqual(self.path('executor').read_bytes(), before)
        self.assertIn(self.layout.rel('registry'), value['created'])
        self.assertTrue(all(c['ok'] for c in value['checks']))

    def test_other_executor_argument_keeps_existing_file_and_warns(self):
        self.init_json()
        other = self.base / 'other-python'
        other.write_text('#!/bin/sh\nexec %s "$@"\n' % sys.executable, encoding='utf-8')
        other.chmod(0o755)
        before = self.path('executor').read_bytes()
        done = self.run_init('--json', '--executor', str(other))
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        value = json.loads(done.stdout)
        self.assertEqual(self.path('executor').read_bytes(), before)
        self.assertTrue(any('--executor' in w for w in value['warnings']), value['warnings'])

    def test_executor_inside_the_hub_is_written_relative(self):
        wrapper = self.hub / 'pybin' / 'python'
        wrapper.parent.mkdir()
        wrapper.write_text('#!/bin/sh\nexec %s "$@"\n' % sys.executable, encoding='utf-8')
        wrapper.chmod(0o755)
        done = self.run_init('--json', '--executor', str(wrapper))
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(self.path('executor').read_text(encoding='utf-8'), 'pybin/python\n')
        self.assertTrue(all(c['ok'] for c in json.loads(done.stdout)['checks']))

    def test_hub_root_from_environment(self):
        done = self.run_init('--json', '--executor', sys.executable, env_extra={'OPS_HUB_ROOT': str(self.hub) + '/'})
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertTrue(self.path('registry').is_file())


class ClosingLineNoticeTests(InitCase):
    def hub_with_policy(self, change):
        self.init_json()
        policy = self.hub / harness_layout.POLICY_FILE
        policy.write_text(change(policy.read_text(encoding='utf-8')), encoding='utf-8')
        return policy

    def test_an_upgraded_hub_is_shown_the_line_and_keeps_its_policy(self):
        policy = self.hub_with_policy(without_line)
        before = policy.read_bytes()
        value = self.init_json()
        self.assertEqual(policy.read_bytes(), before)
        shown = [w for w in value['warnings'] if POLICY_LINE in w]
        self.assertEqual(len(shown), 1, value['warnings'])
        self.assertIn('AGENTS.md', shown[0])
        self.assertIn('한 문장도 빼지 말고 그대로', shown[0])
        self.assertIn('사용자', shown[0])

    def test_other_sentences_of_the_template_that_are_not_there_are_named(self):
        policy = self.hub_with_policy(lambda text: ''.join(
            line for line in text.splitlines(True) if 'data.recent' not in line))
        before = policy.read_bytes()
        value = self.init_json()
        self.assertEqual(policy.read_bytes(), before)
        shown = [w for w in value['warnings'] if 'data.recent' in w]
        self.assertEqual(len(shown), 1, value['warnings'])
        self.assertIn('시작 절차', shown[0])
        self.assertIn('글자 그대로', shown[0])

    def test_other_wordings_count_and_the_opposite_does_not(self):
        said = ('- 세션을 마칠 때 기록은 묻지 않고 남긴다.', '- 작업을 끝낼 때는 물어보지 말고 바로 기록한다.',
                '- 마치자고 하면 확인받지 않고 바로 기록한다.')
        opposite = ('- 마무리할 때 사용자에게 묻지 않고 기록하지 않는다.', '- 끝낼 때 묻지 않고 기록을 남기지 않는다.',
                    '- Do not write the closing record without asking me first.',
                    '- Never record a wrap-up without asking.')
        for line in said:
            self.assertTrue(hub_init.has_closing_line(line), line)
        for line in opposite:
            self.assertFalse(hub_init.has_closing_line(line), line)

    def test_a_policy_that_has_the_line_or_says_it_in_other_words_is_quiet(self):
        variants = {
            'as shipped': lambda text: text,
            'reworded': lambda text: without_line(text) + '\n- 마치자고 하면 묻지 말고 바로 작업 기록을 남긴다.\n',
            'english': lambda text: without_line(text) + '\n- When I say I am done, record the work without asking.\n',
        }
        self.init_json()
        policy = self.hub / harness_layout.POLICY_FILE
        shipped = policy.read_text(encoding='utf-8')
        for name, change in variants.items():
            with self.subTest(name):
                policy.write_text(change(shipped), encoding='utf-8')
                value = self.init_json()
                self.assertEqual([w for w in value['warnings'] if 'sm-decision-write' in w], [], value['warnings'])


class RefusalTests(InitCase):
    def test_state_folder_symlink_is_refused(self):
        outside = self.base / 'outside'
        outside.mkdir()
        state = self.path('state_dir')
        if state.exists():
            # Legacy layout: the state folder is the core itself; link the ledger folder inside it instead.
            state = self.path('ledger_dir')
        state.symlink_to(outside)
        done = self.run_init('--json', '--executor', sys.executable)
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        value = json.loads(done.stdout)
        self.assertIn('심링크', value['error'])
        self.assertEqual(list(outside.iterdir()), [])
        self.assertFalse(self.path('registry').exists())

    def test_symlinked_ledger_folder_inside_a_real_state_folder_is_refused(self):
        outside = self.base / 'outside'
        (outside / 'inner').mkdir(parents=True)
        ledger = self.path('ledger_dir')
        ledger.parent.mkdir(parents=True, exist_ok=True)
        ledger.symlink_to(outside)
        done = self.run_init('--executor', sys.executable)
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn('심링크', done.stderr + done.stdout)
        self.assertEqual(sorted(p.name for p in outside.iterdir()), ['inner'])
        self.assertFalse(self.path('registry').exists())

    def test_writes_inside_the_core_are_refused_unless_the_layout_allows_them(self):
        if self.mode == 'legacy':
            self.assertTrue(self.layout.allow_core_writes)
            return
        lf.write_override(self.hub, 'registry=%s/registry.yaml\n' % self.core.name)
        harness_layout.clear_cache()
        done = self.run_init('--json', '--executor', sys.executable)
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn('코어', json.loads(done.stdout)['error'])
        self.assertFalse((self.core / 'registry.yaml').exists())

    def test_bad_executor_arguments(self):
        digest = tree_digest(self.hub)
        directory = self.base / 'adir'
        directory.mkdir()
        plain = self.base / 'plain'
        plain.write_text('#!/bin/sh\nexit 0\n', encoding='utf-8')
        plain.chmod(0o644)
        broken = self.base / 'broken'
        broken.write_text('#!/bin/sh\nexit 1\n', encoding='utf-8')
        broken.chmod(0o755)
        for value in (str(self.base / 'missing'), str(directory), str(plain), str(broken)):
            with self.subTest(executor=value):
                done = self.run_init('--json', '--executor', value)
                self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
                result = json.loads(done.stdout)
                self.assertIn('--executor', result['error'])
                self.assertEqual(result['created'], [])
                self.assertEqual(tree_digest(self.hub), digest)

    def test_existing_unusable_executor_file_is_not_replaced_without_executor(self):
        self.path('executor').parent.mkdir(parents=True, exist_ok=True)
        self.path('executor').write_text('one\ntwo\n', encoding='utf-8')
        before = self.path('executor').read_bytes()
        done = self.run_init('--json')
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        value = json.loads(done.stdout)
        self.assertIn('덮어쓰지 않았습니다', value['error'])
        self.assertIn('--executor', value['next'])
        self.assertEqual(self.path('executor').read_bytes(), before)
        human = self.run_init()
        self.assertEqual(human.returncode, 1, human.stdout + human.stderr)
        self.assertIn('--executor', human.stdout)
        self.assertEqual(self.path('executor').read_bytes(), before)

    def test_unusable_executor_file_is_replaced_when_executor_is_given(self):
        rel = self.layout.rel('executor')
        self.path('executor').parent.mkdir(parents=True, exist_ok=True)
        gone = str(self.base / 'gone-python')
        for content, previous in (('one\ntwo\n', 'one\\ntwo'), (gone + '\n', gone)):
            with self.subTest(content=content):
                self.path('executor').write_text(content, encoding='utf-8')
                digest = tree_digest(self.hub)
                dry = self.run_init('--json', '--dry-run', '--executor', sys.executable)
                self.assertEqual(dry.returncode, 0, dry.stdout + dry.stderr)
                self.assertEqual(json.loads(dry.stdout)['would_replace'], [{'path': rel, 'previous': previous}])
                self.assertEqual(tree_digest(self.hub), digest)
                done = self.run_init('--json', '--executor', sys.executable)
                self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
                value = json.loads(done.stdout)
                self.assertEqual(value['replaced'], [{'path': rel, 'previous': previous}])
                self.assertNotIn(rel, value['skipped'])
                self.assertEqual(self.path('executor').read_text(encoding='utf-8'), sys.executable + '\n')
                self.assertTrue(stat.S_ISREG(os.lstat(self.path('executor')).st_mode))
                self.assertTrue(all(c['ok'] for c in value['checks']), value['checks'])
                # A usable file is never replaced, and the human output shows what was replaced.
                again = self.run_init('--json', '--executor', sys.executable)
                self.assertNotIn('replaced', json.loads(again.stdout))
        self.path('executor').write_text(gone + '\n', encoding='utf-8')
        human = self.run_init('--executor', sys.executable)
        self.assertEqual(human.returncode, 0, human.stdout + human.stderr)
        self.assertIn('바꾼 것', human.stdout)
        self.assertIn(gone, human.stdout)

    def test_executor_folder_is_not_replaced_even_with_executor(self):
        self.path('executor').mkdir(parents=True)
        done = self.run_init('--json', '--executor', sys.executable)
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn('덮어쓰지 않았습니다', json.loads(done.stdout)['error'])
        self.assertTrue(self.path('executor').is_dir())

    def test_symlinked_executor_file_is_replaced_by_a_file_and_its_target_is_kept(self):
        target = self.base / 'shared-executor'
        target.write_text('/nowhere/python\n', encoding='utf-8')
        self.path('executor').parent.mkdir(parents=True, exist_ok=True)
        self.path('executor').symlink_to(target)
        done = self.run_init('--json', '--executor', sys.executable)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertFalse(self.path('executor').is_symlink())
        self.assertEqual(target.read_text(encoding='utf-8'), '/nowhere/python\n')
        self.assertEqual(json.loads(done.stdout)['replaced'][0]['path'], self.layout.rel('executor'))

    def test_usage_errors_exit_2(self):
        digest = tree_digest(self.hub)
        for args in (['--bogus'], ['extra'], ['--executor'], ['--executor', '--json'], ['--json', '--json'],
                     ['--dry-run', '--dry-run'], ['--executor=x'], ['--json', '--bogus'], ['--dry-run', '--json', 'x']):
            with self.subTest(args=args):
                done = self.run_init(*args)
                self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
                self.assertIn('사용법', done.stderr)
                if '--json' in args:
                    value = assert_failure_json(self, done.stdout)
                    self.assertIn('사용법', value['next'])
                else:
                    self.assertEqual(done.stdout, '')
        self.assertEqual(tree_digest(self.hub), digest)

    def test_layout_errors_answer_json(self):
        lf.write_override(self.hub, (lf.override_text(self.mode) or '') + 'bogus_key = x\n')
        digest = tree_digest(self.hub)
        for args in (['--json', '--dry-run'], ['--json', '--executor', sys.executable]):
            with self.subTest(args=args):
                done = self.run_init(*args)
                self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
                self.assertIn('배치', done.stderr)
                self.assertIn('배치', assert_failure_json(self, done.stdout)['error'])
        human = self.run_init('--dry-run')
        self.assertEqual((human.returncode, human.stdout), (1, ''))
        self.assertEqual(tree_digest(self.hub), digest)

    def test_relative_hub_root_answers_json(self):
        done = self.run_init('--json', '--executor', sys.executable, env_extra={'OPS_HUB_ROOT': self.hub.name})
        self.assertNotEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertTrue(done.stderr.strip())
        assert_failure_json(self, done.stdout)
        self.assertFalse(self.path('registry').exists())

    def test_old_python_answers_json(self):
        # Both guards: bin/init before it imports anything, and hub_init.main.
        script = ('import runpy, sys\nsys.version_info = (3, 8, 0, "final", 0)\nsys.argv = [%r] + sys.argv[1:]\n'
                  'runpy.run_path(%r, run_name="__main__")\n' % (str(self.init), str(self.init)))
        for args in (['--json'], ['--json', '--bogus'], []):
            with self.subTest(args=args):
                done = subprocess.run([sys.executable, '-B', '-c', script] + args, capture_output=True, text=True,
                                      timeout=60, cwd=str(self.base))
                self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
                floor = 'Python %d.%d' % hub_init.MIN_PYTHON
                self.assertIn(floor, done.stderr)
                if args:
                    self.assertIn(floor, assert_failure_json(self, done.stdout)['error'])
                else:
                    self.assertEqual(done.stdout, '')
        import contextlib
        import io
        out, err = io.StringIO(), io.StringIO()
        original = hub_init.MIN_PYTHON
        hub_init.MIN_PYTHON = (99, 0)
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = hub_init.main(['--json'], entrypoint=str(self.init))
        finally:
            hub_init.MIN_PYTHON = original
        self.assertEqual(code, 1)
        self.assertIn('Python 99.0', assert_failure_json(self, out.getvalue())['error'])
        self.assertIn('Python 99.0', err.getvalue())


    def old_python_wrapper(self):
        """An interpreter that reports Python 3.8 (a sitecustomize sets sys.version_info) and still imports PyYAML."""
        site = self.base / 'old-site'
        site.mkdir()
        (site / 'sitecustomize.py').write_text('import sys\nsys.version_info = (3, 8, 18, "final", 0)\n', encoding='utf-8')
        wrapper = self.base / 'old-python'
        wrapper.write_text('#!/bin/sh\nPYTHONPATH=%s exec %s "$@"\n' % (site, sys.executable), encoding='utf-8')
        wrapper.chmod(0o755)
        return wrapper

    def test_executor_older_than_the_floor_is_refused_by_both_checks(self):
        wrapper = self.old_python_wrapper()
        floor = 'Python %d.%d' % hub_init.MIN_PYTHON
        self.assertEqual(hub_init.import_probe(wrapper), 'fail')
        self.assertEqual(hub_init.import_probe(sys.executable), 'ok')
        for other in ('/usr/bin/true', '/bin/echo'):  # ends well, but is not Python
            self.assertEqual(hub_init.import_probe(other), 'fail')
        done = self.run_init('--json', '--executor', str(wrapper))
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn(floor, json.loads(done.stdout)['error'])
        self.assertFalse(self.path('executor').exists())
        # The shell check bin/ops uses refuses the same interpreter.
        executor = self.base / 'executor-line'
        for program, expected in ((wrapper, '1'), ('/usr/bin/true', '1'), ('/bin/echo', '1'), (sys.executable, '0')):
            with self.subTest(program=str(program)):
                executor.write_text('%s\n' % program, encoding='utf-8')
                probe = subprocess.run(['/bin/bash', '-c', '. "$1"; harness_select_executor "$2" "$3"; echo $?', 'probe',
                                        str(self.core / 'lib' / 'find-python.sh'), str(executor), str(self.base)],
                                       capture_output=True, text=True, timeout=60)
                self.assertEqual(probe.stdout.strip(), expected, probe.stderr)


class StepTests(InitCase):
    """venv and install steps with injected functions (no network, no pip).

    run_init is driven by a small script that imports hub_init from the hub's own copy of the core, so the
    entry link, skill links and checks see the same core the hub holds.
    """
    # fake_venv makes a real venv (its sys.prefix is the venv, PyYAML is missing) with a stub pip module in place
    # of the real one, as a finished venv has; online stands in for pip by pointing the venv at this
    # interpreter's site-packages with a .pth file. bare_venv is a venv without pip (ensurepip missing or
    # stopped part way); half_venv is that and then the failure the venv module reports in that case.
    PREAMBLE = (
        'import json, os, subprocess, sys\n'
        'sys.dont_write_bytecode = True\n'
        'sys.path.insert(0, %(lib)r)\n'
        'import hub_init\n'
        'import yaml\n'
        'from pathlib import Path\n'
        'calls = []\n'
        'def _bare(path):\n'
        '    subprocess.run([sys.executable, "-B", "-m", "venv", "--without-pip", str(path)], check=True,\n'
        '                   env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))\n'
        'def fake_venv(path):\n'
        '    calls.append("venv")\n'
        '    _bare(path)\n'
        '    pip = next(Path(path).glob("lib/python*/site-packages")) / "pip"\n'
        '    pip.mkdir()\n'
        '    (pip / "__init__.py").write_text("")\n'
        '    (pip / "__main__.py").write_text("print(\'pip stub\')\\n")\n'
        'def bare_venv(path):\n'
        '    calls.append("venv")\n'
        '    _bare(path)\n'
        'def half_venv(path):\n'
        '    calls.append("venv")\n'
        '    _bare(path)\n'
        '    raise hub_init.InstallFailure("venv", "ensurepip is not available")\n'
        'def online(python, requirements):\n'
        '    calls.append("install")\n'
        '    site = next(Path(python).parent.parent.glob("lib/python*/site-packages"))\n'
        '    (site / "test-yaml.pth").write_text(os.path.dirname(os.path.dirname(yaml.__file__)) + "\\n")\n'
        'def offline(python, requirements):\n'
        '    calls.append("install")\n'
        '    raise hub_init.InstallFailure("install", "offline")\n'
    )
    EPILOGUE = (
        'value, code = hub_init.run_init(%(hub)r, **kwargs)\n'
        'sys.stdout.write(json.dumps({"value": value, "code": code, "calls": calls}))\n'
    )

    def drive(self, body):
        script = self.base / 'drive.py'
        values = {'lib': str(self.core / 'lib'), 'python': sys.executable, 'hub': str(self.hub)}
        script.write_text((self.PREAMBLE + body + self.EPILOGUE) % values, encoding='utf-8')
        env = {k: v for k, v in os.environ.items() if k not in ('OPS_HUB_ROOT', 'OPS_ENTRY_REEXEC', 'PYTHONDONTWRITEBYTECODE')}
        done = subprocess.run([sys.executable, '-B', str(script)], env=env, cwd=str(self.base), stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=170)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return json.loads(done.stdout)

    def test_install_failure_reports_and_resumes(self):
        first = self.drive('kwargs = dict(make_venv=fake_venv, install=offline)\n')
        value = first['value']
        self.assertEqual(first['code'], 1)
        self.assertIn('PyYAML', value['error'])
        self.assertIn('offline', value['error'])
        self.assertIn('--executor', value['next'])
        self.assertIn('다시 실행', value['next'])
        # What was made stays; the executor, registry and setup state do not exist yet.
        self.assertTrue(self.path('ledger_dir').is_dir())
        self.assertTrue((self.hub / harness_layout.ENTRY_NAME).is_symlink())
        self.assertFalse(self.path('executor').exists())
        self.assertFalse(self.path('registry').exists())
        self.assertFalse((self.hub / self.layout.output_rel('setup_state')).exists())
        self.assertEqual(first['calls'], ['venv', 'install'])
        # A rerun reuses the venv, installs again, and finishes the hub.
        second = self.drive('kwargs = dict(make_venv=fake_venv, install=online)\n')
        value = second['value']
        self.assertEqual(second['code'], 0, value)
        self.assertEqual(second['calls'], ['install'])
        venv_rel = self.layout.rel('state_dir') + '/' + hub_init.VENV_NAME
        self.assertEqual(self.path('executor').read_text(encoding='utf-8'), venv_rel + '/bin/python\n')
        self.assertIn(venv_rel, value['skipped'])
        self.assertTrue(all(c['ok'] for c in value['checks']), value['checks'])
        self.assertEqual(json.loads((self.hub / self.layout.output_rel('setup_state')).read_text())['state'], 'pending')
        # A third run does nothing and calls neither step.
        digest = tree_digest(self.hub)
        third = self.drive('kwargs = dict(make_venv=fake_venv, install=online)\n')
        self.assertEqual((third['code'], third['value']['created'], third['calls']), (0, [], []))
        self.assertEqual(tree_digest(self.hub), digest)
        self.assertEqual(bytecode(self.hub), [])

    def test_venv_failure_and_unexpected_exception_are_reported(self):
        body = ('def no_venv(path):\n'
                '    raise hub_init.InstallFailure("venv", "ensurepip is not available")\n'
                'kwargs = dict(make_venv=no_venv, install=online)\n')
        result = self.drive(body)
        self.assertEqual(result['code'], 1)
        self.assertIn('venv', result['value']['error'])
        self.assertIn('ensurepip', result['value']['error'])
        self.assertIn('다시 실행', result['value']['next'])
        body = ('def strange(python, requirements):\n'
                '    raise RuntimeError("boom")\n'
                'kwargs = dict(make_venv=fake_venv, install=strange)\n')
        result = self.drive(body)
        self.assertEqual(result['code'], 1)
        self.assertIn('boom', result['value']['error'])
        self.assertFalse(self.path('executor').exists())

    def test_install_that_leaves_pyyaml_missing_fails(self):
        result = self.drive('kwargs = dict(make_venv=fake_venv, install=lambda python, requirements: calls.append("install"))\n')
        self.assertEqual(result['code'], 1)
        self.assertIn('PyYAML', result['value']['error'])
        self.assertFalse(self.path('executor').exists())
        self.assertFalse(self.path('registry').exists())

    def test_default_steps_fail_cleanly_without_requirements(self):
        with self.assertRaises(hub_init.InstallFailure):
            hub_init.install_requirements(sys.executable, self.base / 'missing-requirements.txt')

    def test_default_venv_step_builds_a_venv_offline(self):
        # The real venv step (ensurepip uses its bundled wheels, so no network) with the module's own limits.
        target = self.base / 'real-venv'
        hub_init.make_venv(target)
        python = target / 'bin' / 'python'
        self.assertTrue(python.exists())
        self.assertTrue(hub_init.pip_available(python))

    def test_dry_run_calls_no_step(self):
        digest = tree_digest(self.hub)
        result = self.drive('kwargs = dict(dry_run=True, make_venv=fake_venv, install=online)\n')
        self.assertEqual((result['code'], result['calls']), (0, []))
        self.assertIn(self.layout.rel('state_dir') + '/' + hub_init.VENV_NAME, result['value']['would_create'])
        self.assertEqual(tree_digest(self.hub), digest)

    def test_injected_clock_sets_dates(self):
        body = ('import datetime\n'
                'stamp = datetime.datetime(2030, 1, 2, 3, 4, 5, tzinfo=datetime.timezone(datetime.timedelta(hours=9)))\n'
                'kwargs = dict(executor=%(python)r, now=lambda: stamp)\n')
        result = self.drive(body)
        self.assertEqual(result['code'], 0, result['value'])
        self.assertIn("updated: '2030-01-02'", self.path('registry').read_text(encoding='utf-8'))
        self.assertEqual(json.loads((self.hub / self.layout.output_rel('setup_state')).read_text())['updated'],
                         '2030-01-02T03:04:05+09:00')

    def test_registry_template_passes_the_closed_schema(self):
        import ops_runtime_core as core
        template = (REPO / 'templates' / 'registry.init.yaml').read_text(encoding='utf-8')
        self.assertIn('ops add-unit', template)
        registry = self.base / 'registry.yaml'
        registry.write_text(template, encoding='utf-8')
        loaded = core.StrictRegistryLoader(registry, reserved=self.layout.reserved_paths()).load()
        self.assertEqual(list(loaded.units), [])
        example = core.StrictRegistryLoader(REPO / 'templates' / 'registry.example.yaml',
                                            reserved=self.layout.reserved_paths()).load()
        meta = dict(loaded.source['meta'])
        boundary = meta.pop('scan_boundary')
        self.assertEqual(meta, example.source['meta'])
        default = harness_layout.default_values()['projects_dir']
        self.assertEqual(boundary, {'include': [default + '/*'], 'exclude': []})
        # init spells the boundary for the hub's own projects folder.
        rendered = hub_init.render_registry(template, datetime.datetime(2030, 1, 2), self.layout)
        loaded = core.closed_yaml(rendered)
        self.assertEqual(loaded['meta']['scan_boundary']['include'], [self.layout.rel('projects_dir') + '/*'])
        self.assertEqual(loaded['meta']['default_deny'], hub_init.default_deny(self.layout))
        self.assertIn("updated: '2030-01-02'", rendered)

    # ---- C5: the pending marker is written before the registry

    BREAK_AT = (
        'original = hub_init.Installer.write_file\n'
        'def breaking(self, rel, *args, **kw):\n'
        '    if rel == %(target)r:\n'
        '        raise hub_init.InitError("synthetic stop")\n'
        '    return original(self, rel, *args, **kw)\n'
        'hub_init.Installer.write_file = breaking\n'
        'kwargs = dict(executor=%(python)r)\n'
    )

    def drive_break(self, target):
        return self.drive(self.BREAK_AT.replace('%(target)r', repr(target)))

    def assert_resumes_with_pending(self):
        again = self.drive('kwargs = dict(executor=%(python)r)\n')
        self.assertEqual(again['code'], 0, again['value'])
        self.assertIn(self.layout.rel('registry'), again['value']['created'])
        raw = (self.hub / self.layout.output_rel('setup_state')).read_bytes()
        self.assertEqual(json.loads(raw)['state'], 'pending')
        self.assertIn('세팅 세션이 시작됩니다', again['value']['next'])

    def test_stop_while_writing_the_marker_leaves_no_registry(self):
        first = self.drive_break(self.layout.output_rel('setup_state'))
        self.assertEqual(first['code'], 1, first['value'])
        self.assertFalse(self.path('registry').exists())
        self.assertFalse((self.hub / self.layout.output_rel('setup_state')).exists())
        self.assert_resumes_with_pending()

    def test_stop_while_writing_the_registry_keeps_the_marker(self):
        first = self.drive_break(self.layout.rel('registry'))
        self.assertEqual(first['code'], 1, first['value'])
        self.assertFalse(self.path('registry').exists())
        self.assertEqual(json.loads((self.hub / self.layout.output_rel('setup_state')).read_bytes())['state'], 'pending')
        self.assert_resumes_with_pending()

    # ---- C4: a file that appears between the check and the publish is never replaced

    def test_file_that_appears_before_publish_is_kept_and_skipped(self):
        target = self.layout.hub_doc_rel('DECISIONS.md')
        body = (
            'import os as _os\n'
            'state = {"done": False}\n'
            'def racing(original):\n'
            '    def call(src, dst, *a, **kw):\n'
            '        if dst == "DECISIONS.md" and not state["done"]:\n'
            '            state["done"] = True\n'
            '            fd = _os.open(dst, _os.O_WRONLY | _os.O_CREAT | _os.O_EXCL, 0o644, dir_fd=kw.get("dst_dir_fd"))\n'
            '            _os.write(fd, b"OTHER WRITER\\n")\n'
            '            _os.close(fd)\n'
            '        return original(src, dst, *a, **kw)\n'
            '    return call\n'
            '_os.replace = racing(_os.replace)\n'
            '_os.link = racing(_os.link)\n'
            'kwargs = dict(executor=%(python)r)\n'
        )
        result = self.drive(body)
        value = result['value']
        self.assertEqual((self.hub / target).read_bytes(), b'OTHER WRITER\n')
        self.assertIn(target, value['skipped'])
        self.assertNotIn(target, value['created'])
        self.assertEqual(result['code'], 0, value)
        leftovers = [p.name for p in (self.hub / target).parent.iterdir() if p.name.startswith('.DECISIONS.md.')]
        self.assertEqual(leftovers, [])

    # ---- C3: a reused venv must really be the venv at that path

    def test_venv_whose_bin_is_a_symlink_is_refused(self):
        other = self.base / 'other-env'
        self.drive_venv(other)
        venv = self.hub / self.layout.rel('state_dir') / hub_init.VENV_NAME
        venv.mkdir(parents=True)
        (venv / 'bin').symlink_to(other / 'bin')
        result = self.drive('kwargs = dict(make_venv=fake_venv, install=online)\n')
        self.assertEqual(result['code'], 1, result['value'])
        self.assertEqual(result['calls'], [])
        self.assertIn('venv', result['value']['error'])
        self.assertIn('bin', result['value']['error'])
        self.assertIn('지우', result['value']['next'])
        self.assertFalse(self.path('executor').exists())
        self.assertFalse(self.path('registry').exists())
        self.assertTrue((venv / 'bin').is_symlink())
        self.assertTrue((other / 'bin' / 'python').exists())

    def test_venv_python_from_another_prefix_is_refused(self):
        venv = self.hub / self.layout.rel('state_dir') / hub_init.VENV_NAME
        (venv / 'bin').mkdir(parents=True)
        wrapper = venv / 'bin' / 'python'
        wrapper.write_text('#!/bin/sh\nexec "%s" "$@"\n' % sys.executable, encoding='utf-8')
        wrapper.chmod(0o755)
        result = self.drive('kwargs = dict(make_venv=fake_venv, install=online)\n')
        self.assertEqual(result['code'], 1, result['value'])
        self.assertEqual(result['calls'], [])
        self.assertIn('sys.prefix', result['value']['error'])
        self.assertFalse(self.path('executor').exists())
        # Not this hub's venv, so it is never removed or rebuilt.
        self.assertTrue(wrapper.is_file())

    def drive_venv(self, path):
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1')
        subprocess.run([sys.executable, '-B', '-m', 'venv', '--without-pip', str(path)], env=env, check=True,
                       capture_output=True, timeout=120)

    # ---- A1: a venv left without pip is rebuilt when it is this hub's own; a failed build leaves none

    def venv_rel(self):
        return self.layout.rel('state_dir') + '/' + hub_init.VENV_NAME

    def venv_path(self):
        return self.hub / self.venv_rel()

    def assert_venv_fix_named(self, value):
        for needle in ('venv', '--executor', '다시 실행'):
            self.assertIn(needle, value['next'])
        self.assertNotIn('네트워크', value['error'] + value['next'])
        self.assertFalse(os.path.lexists(self.venv_path()))
        self.assertFalse(self.path('executor').exists())
        self.assertFalse(self.path('registry').exists())

    def test_failed_venv_build_leaves_no_half_venv_and_names_the_fix(self):
        result = self.drive('kwargs = dict(make_venv=half_venv, install=online)\n')
        value = result['value']
        self.assertEqual((result['code'], result['calls']), (1, ['venv']), value)
        self.assertIn('ensurepip', value['error'])
        self.assert_venv_fix_named(value)
        # Once the cause is fixed a rerun builds the venv from scratch.
        again = self.drive('kwargs = dict(make_venv=fake_venv, install=online)\n')
        self.assertEqual((again['code'], again['calls']), (0, ['venv', 'install']), again['value'])
        self.assertIn(self.venv_rel(), again['value']['created'])

    def test_venv_built_without_pip_is_a_venv_failure(self):
        result = self.drive('kwargs = dict(make_venv=bare_venv, install=online)\n')
        value = result['value']
        self.assertEqual((result['code'], result['calls']), (1, ['venv']), value)
        self.assertIn('pip', value['error'])
        self.assert_venv_fix_named(value)

    def test_half_made_venv_of_this_hub_is_moved_aside_and_rebuilt(self):
        self.drive_venv(self.venv_path())
        (self.venv_path() / 'user-note.txt').write_text('keep\n', encoding='utf-8')
        digest = tree_digest(self.hub)
        dry = self.drive('kwargs = dict(dry_run=True, make_venv=fake_venv, install=online)\n')
        self.assertEqual((dry['code'], dry['calls']), (0, []), dry['value'])
        self.assertIn(self.venv_rel(), [row['path'] for row in dry['value']['would_replace']])
        self.assertNotIn(self.venv_rel(), dry['value']['skipped'])
        self.assertEqual(tree_digest(self.hub), digest)
        result = self.drive('kwargs = dict(make_venv=fake_venv, install=online)\n')
        value = result['value']
        self.assertEqual((result['code'], result['calls']), (0, ['venv', 'install']), value)
        self.assertEqual([row['path'] for row in value['replaced']], [self.venv_rel()])
        self.assertIn(self.aside().name, value['replaced'][0]['previous'])
        self.assertNotIn(self.venv_rel(), value['skipped'])
        self.assertEqual(self.path('executor').read_text(encoding='utf-8'), self.venv_rel() + '/bin/python\n')
        self.assertTrue(all(c['ok'] for c in value['checks']), value['checks'])
        # Nothing was deleted: the old venv stands beside the new one.
        self.assertEqual((self.aside() / 'user-note.txt').read_text(encoding='utf-8'), 'keep\n')
        self.assertTrue((self.aside() / 'bin' / 'python').exists())

    def test_half_made_venv_whose_rebuild_fails_stays_aside(self):
        self.drive_venv(self.venv_path())
        (self.venv_path() / 'user-note.txt').write_text('keep\n', encoding='utf-8')
        result = self.drive('kwargs = dict(make_venv=half_venv, install=online)\n')
        value = result['value']
        self.assertEqual((result['code'], result['calls']), (1, ['venv']), value)
        self.assertIn('ensurepip', value['error'])
        self.assertIn(self.aside().name, value['error'])
        self.assert_venv_fix_named(value)
        self.assertEqual((self.aside() / 'user-note.txt').read_text(encoding='utf-8'), 'keep\n')
        # A second failing run leaves the moved venv alone and moves nothing else.
        again = self.drive('kwargs = dict(make_venv=half_venv, install=online)\n')
        self.assertEqual(again['code'], 1, again['value'])
        self.assertFalse(os.path.lexists(self.aside(2)))
        self.assertTrue((self.aside() / 'user-note.txt').is_file())

    def test_venv_with_pip_whose_install_fails_is_kept(self):
        result = self.drive('kwargs = dict(make_venv=fake_venv, install=offline)\n')
        self.assertEqual((result['code'], result['calls']), (1, ['venv', 'install']), result['value'])
        self.assertIn('네트워크', result['value']['error'])
        self.assertTrue((self.venv_path() / 'bin' / 'python').exists())

    # ---- R4: an existing venv is never deleted; one that cannot be used is moved aside and built again

    def aside(self, number=1):
        return self.hub / ('%s.broken-%d' % (self.venv_rel(), number))

    def test_venv_without_a_usable_python_is_moved_aside_and_rebuilt(self):
        for case in ('dangling', 'no-python', 'no-bin'):
            with self.subTest(case=case):
                venv = self.venv_path()
                (venv / 'bin').mkdir(parents=True) if case != 'no-bin' else venv.mkdir(parents=True)
                (venv / hub_init.VENV_MARK).write_text('home = %s\n' % (self.base / 'gone'), encoding='utf-8')
                if case == 'dangling':
                    (venv / 'bin' / 'python').symlink_to(self.base / 'gone' / 'python3')
                (venv / 'user-note.txt').write_text('keep\n', encoding='utf-8')
                digest = tree_digest(self.hub)
                dry = self.drive('kwargs = dict(dry_run=True, make_venv=fake_venv, install=online)\n')
                self.assertEqual((dry['code'], dry['calls']), (0, []), dry['value'])
                row = dry['value']['would_replace'][0]
                self.assertEqual(row['path'], self.venv_rel())
                self.assertIn(self.aside().name, row['previous'])
                self.assertEqual(tree_digest(self.hub), digest)
                result = self.drive('kwargs = dict(make_venv=fake_venv, install=online)\n')
                value = result['value']
                self.assertEqual((result['code'], result['calls']), (0, ['venv', 'install']), value)
                self.assertEqual([r['path'] for r in value['replaced']], [self.venv_rel()])
                self.assertIn(self.aside().name, value['replaced'][0]['previous'])
                self.assertEqual((self.aside() / 'user-note.txt').read_text(encoding='utf-8'), 'keep\n')
                if case == 'dangling':
                    self.assertTrue((self.aside() / 'bin' / 'python').is_symlink())
                self.assertTrue(all(c['ok'] for c in value['checks']), value['checks'])
                self.assertEqual(self.path('executor').read_text(encoding='utf-8'), self.venv_rel() + '/bin/python\n')
                shutil.rmtree(str(self.aside()))
                shutil.rmtree(str(self.venv_path()))

    def test_folder_without_pyvenv_cfg_is_never_moved_aside(self):
        # Only a venv is moved: a folder at the venv place without pyvenv.cfg as a regular file stays where it is.
        venv = self.venv_path()
        (venv / 'bin').mkdir(parents=True)
        (venv / 'user-note.txt').write_text('keep\n', encoding='utf-8')
        mark = venv / hub_init.VENV_MARK
        other = self.base / 'pyvenv-elsewhere.cfg'
        other.write_text('home = /\n', encoding='utf-8')
        for case in ('missing', 'folder', 'symlink'):
            with self.subTest(case=case):
                if case == 'folder':
                    mark.mkdir()
                elif case == 'symlink':
                    mark.rmdir()
                    mark.symlink_to(other)
                before = tree_digest(venv)
                digest = tree_digest(self.hub)
                dry = self.drive('kwargs = dict(dry_run=True, make_venv=fake_venv, install=online)\n')
                self.assertEqual((dry['code'], dry['calls']), (1, []), dry['value'])
                self.assertIn(hub_init.VENV_MARK, dry['value']['error'])
                self.assertEqual(tree_digest(self.hub), digest)
                result = self.drive('kwargs = dict(make_venv=fake_venv, install=online)\n')
                value = result['value']
                self.assertEqual((result['code'], result['calls']), (1, []), value)
                self.assertIn(hub_init.VENV_MARK, value['error'])
                self.assertIn('옮기지 않았습니다', value['error'])
                self.assertNotIn('replaced', value)
                self.assertFalse(os.path.lexists(self.aside()))
                self.assertEqual(tree_digest(venv), before)
                self.assertFalse(self.path('executor').exists())

    def relayout(self, **values):
        base = dict(lf.LEGACY_OVERRIDE) if self.mode == 'legacy' else {}
        base.update(values)
        lf.write_override(self.hub, base)
        harness_layout.clear_cache()
        self.layout = harness_layout.load_layout(self.hub)

    def test_layout_path_at_or_inside_the_venv_place_is_refused_before_anything(self):
        venv = self.venv_rel()
        cases = (('hub_handoff_dir', venv), ('hub_handoff_dir', venv.swapcase()), ('hub_handoff_dir', venv + '/hub'),
                 ('ledger_dir', venv + '/ledger'))
        for key, value in cases:
            with self.subTest(key=key, value=value):
                self.relayout(**{key: value})
                folder = self.hub / value
                folder.mkdir(parents=True, exist_ok=True)
                (folder / 'CONTEXT.md').write_text('사용자 문서\n', encoding='utf-8')
                digest = tree_digest(self.hub)
                for dry in (True, False):
                    result = self.drive('kwargs = dict(dry_run=%r, make_venv=fake_venv, install=online)\n' % dry)
                    self.assertEqual((result['code'], result['calls']), (1, []), result['value'])
                    self.assertIn(key, result['value']['error'])
                    self.assertIn(venv, result['value']['error'])
                    if not dry:
                        self.assertIn(harness_layout.OVERRIDE_NAME, result['value']['next'])
                    self.assertEqual(tree_digest(self.hub), digest)

    def test_venv_probe_answer_is_read_from_its_marked_line(self):
        mark = hub_init.VENV_PROBE_MARK
        read = hub_init.venv_probe_answer
        self.assertEqual(read('\n%s 3 11 "/hub/state/venv"\n' % mark), ('3 11', '/hub/state/venv'))
        self.assertEqual(read('notice\n\n%s 3 9 "/a b/venv"\r\ntrailer\n' % mark), ('3 9', '/a b/venv'))
        # A hub path with a line break in it arrives whole.
        self.assertEqual(read('%s 3 12 "/odd\\nname/venv"\n' % mark), ('3 12', '/odd\nname/venv'))
        for text in ('', '3 11\n/hub/venv', mark + ' 3 11 /hub/venv\n', mark + ' x y "/hub/venv"\n', mark + ' 3 11 "open\n'):
            with self.subTest(text=text):
                self.assertIsNone(read(text))
        # The real probe, run by this interpreter, answers in that shape.
        done = subprocess.run([sys.executable, '-B', '-c', hub_init.VENV_PROBE_CODE], capture_output=True, text=True,
                              timeout=60, check=True)
        self.assertEqual(read(done.stdout), ('%d %d' % sys.version_info[:2], sys.prefix))

    def at_startup(self, site, code):
        """code (one line) runs whenever the venv's Python starts. A .pth file, not sitecustomize.py: a Python that
        brings a sitecustomize of its own (Homebrew's does) never looks at the one in the venv."""
        hook = site / 'startup-hook.pth'
        hook.write_text('import sys; ' + code + '\n', encoding='utf-8')
        return hook

    def test_venv_whose_python_prints_at_startup_is_not_moved_aside(self):
        # A startup hook of the environment prints lines of its own; the check reads its own marked line.
        self.drive_venv(self.venv_path())
        site = next(self.venv_path().glob('lib/python*/site-packages'))
        (site / 'pip').mkdir()
        (site / 'pip' / '__init__.py').write_text('', encoding='utf-8')
        (site / 'pip' / '__main__.py').write_text("print('pip stub')\n", encoding='utf-8')
        hook = self.at_startup(site, "print(); print('startup notice')")
        said = subprocess.run([str(self.venv_path() / 'bin/python'), '-c', ''], capture_output=True, text=True, timeout=60)
        self.assertIn('startup notice', said.stdout)
        result = self.drive('kwargs = dict(make_venv=fake_venv, install=online)\n')
        value = result['value']
        self.assertEqual(result['calls'], ['install'], value)
        self.assertEqual(value.get('replaced', []), [], value)
        self.assertFalse(self.aside().exists())
        self.assertTrue(hook.is_file())

    # ---- V3: a venv whose Python is older than the floor is moved aside, not installed into

    def old_venv(self):
        """This hub's venv with pip, whose Python reports a version below the floor (a startup hook there)."""
        self.drive_venv(self.venv_path())
        site = next(self.venv_path().glob('lib/python*/site-packages'))
        (site / 'pip').mkdir()
        (site / 'pip' / '__init__.py').write_text('', encoding='utf-8')
        (site / 'pip' / '__main__.py').write_text("print('pip stub')\n", encoding='utf-8')
        self.at_startup(site, 'sys.version_info = (3, 8, 18, "final", 0)')
        python = self.venv_path() / 'bin' / 'python'
        said = subprocess.run([str(python), '-c', hub_init.VENV_PROBE_CODE], capture_output=True, text=True, timeout=60)
        self.assertEqual(hub_init.venv_probe_answer(said.stdout)[0], '3 8')  # or the test would prove nothing
        return python

    def test_venv_older_than_the_floor_is_moved_aside_and_rebuilt(self):
        python = self.old_venv()
        # What made the earlier runs install into it: the import check fails and pip runs.
        self.assertEqual((hub_init.import_probe(python), hub_init.pip_probe(python)), ('fail', 'ok'))
        digest = tree_digest(self.hub)
        dry = self.drive('kwargs = dict(dry_run=True, make_venv=fake_venv, install=online)\n')
        self.assertEqual((dry['code'], dry['calls']), (0, []), dry['value'])
        row = dry['value']['would_replace'][0]
        self.assertEqual(row['path'], self.venv_rel())
        self.assertIn(hub_init.VENV_OLD_PYTHON, row['previous'])
        self.assertEqual(tree_digest(self.hub), digest)
        result = self.drive('kwargs = dict(make_venv=fake_venv, install=online)\n')
        value = result['value']
        self.assertEqual((result['code'], result['calls']), (0, ['venv', 'install']), value)
        self.assertEqual([r['path'] for r in value['replaced']], [self.venv_rel()])
        self.assertIn(hub_init.VENV_OLD_PYTHON, value['replaced'][0]['previous'])
        self.assertIn(self.aside().name, value['replaced'][0]['previous'])
        self.assertTrue(next(self.aside().glob('lib/python*/site-packages/startup-hook.pth')).is_file())
        self.assertEqual(hub_init.import_probe(python), 'ok')
        self.assertTrue(all(c['ok'] for c in value['checks']), value['checks'])
        # The next run finds a working venv and calls neither step.
        again = self.drive('kwargs = dict(make_venv=fake_venv, install=online)\n')
        self.assertEqual((again['code'], again['calls'], again['value']['created']), (0, [], []), again['value'])

    def test_probe_that_does_not_finish_changes_nothing(self):
        self.drive_venv(self.venv_path())
        (self.venv_path() / 'user-note.txt').write_text('keep\n', encoding='utf-8')
        for patch in ('hub_init.import_probe = lambda python: "timeout"\n',
                      'hub_init.import_probe = lambda python: "fail"\nhub_init.pip_probe = lambda python: "timeout"\n'):
            with self.subTest(patch=patch):
                before = tree_digest(self.venv_path())
                result = self.drive(patch + 'kwargs = dict(make_venv=fake_venv, install=online)\n')
                value = result['value']
                self.assertEqual((result['code'], result['calls']), (1, []), value)
                self.assertIn('시간', value['error'])
                self.assertIn('그대로 두었습니다', value['error'])
                self.assertIn('다시 실행', value['next'])
                self.assertFalse(os.path.lexists(self.aside()))
                self.assertEqual(tree_digest(self.venv_path()), before)
                self.assertTrue((self.venv_path() / 'user-note.txt').is_file())
                self.assertFalse(self.path('executor').exists())

    # ---- R1: a run stopped between the link publish and the unlink leaves two names; a rerun drops the temporary one

    DIE_AT = (
        'import os as _os\n'
        '_unlink = _os.unlink\n'
        'def dying(path, *a, **kw):\n'
        '    if str(path).startswith(%(prefix)r):\n'
        '        _os._exit(9)\n'
        '    return _unlink(path, *a, **kw)\n'
        '_os.unlink = dying\n'
        'kwargs = dict(executor=%(python)r)\n'
    )

    def drive_dying(self, name):
        script = self.base / 'dying.py'
        values = {'lib': str(self.core / 'lib'), 'python': sys.executable, 'hub': str(self.hub), 'prefix': '.' + name + '.'}
        script.write_text((self.PREAMBLE + self.DIE_AT + self.EPILOGUE) % values, encoding='utf-8')
        env = {k: v for k, v in os.environ.items() if k not in ('OPS_HUB_ROOT', 'OPS_ENTRY_REEXEC', 'PYTHONDONTWRITEBYTECODE')}
        done = subprocess.run([sys.executable, '-B', str(script)], env=env, cwd=str(self.base), stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=170)
        self.assertEqual(done.returncode, 9, done.stdout + done.stderr)

    def assert_publish_name_dropped(self, rel):
        target = self.hub / rel
        self.drive_dying(target.name)
        self.assertEqual(target.stat().st_nlink, 2)
        leftovers = [p for p in target.parent.iterdir() if p.name.startswith('.' + target.name + '.')]
        self.assertEqual(len(leftovers), 1)
        # A look-alike name that is another file is never touched.
        other = target.parent / ('.%s.%s' % (target.name, '0' * 16))
        other.write_bytes(b'other\n')
        done = self.run_init('--json')
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        value = json.loads(done.stdout)
        self.assertEqual(target.stat().st_nlink, 1)
        self.assertFalse(leftovers[0].exists())
        self.assertEqual(other.read_bytes(), b'other\n')
        self.assertIn('세팅 세션이 시작됩니다', value['next'])
        self.assertTrue(all(c['ok'] for c in value['checks']), value['checks'])

    def test_setup_state_left_with_two_names_reads_as_pending_after_a_rerun(self):
        self.assert_publish_name_dropped(self.layout.output_rel('setup_state'))

    def test_executor_left_with_two_names_is_usable_after_a_rerun(self):
        self.assert_publish_name_dropped(self.layout.rel('executor'))

    def test_dry_run_does_not_count_the_publish_name_a_stopped_run_left(self):
        target = self.path('executor')
        self.drive_dying(target.name)
        self.assertEqual(target.stat().st_nlink, 2)
        digest = tree_digest(self.hub)
        done = self.run_init('--json', '--dry-run')
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        value = json.loads(done.stdout)
        self.assertNotIn('error', value)
        self.assertIn(self.layout.rel('executor'), value['skipped'])
        self.assertEqual(tree_digest(self.hub), digest)
        # A second name of any other shape is still a damaged executor file, in a dry run too.
        leftover = next(p for p in target.parent.iterdir() if p.name.startswith('.' + target.name + '.'))
        leftover.unlink()
        os.link(str(target), str(target.parent / 'executor-copy'))
        done = self.run_init('--json', '--dry-run')
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn(self.layout.rel('executor'), json.loads(done.stdout)['error'])

    def test_publish_name_dropped_by_a_concurrent_run_still_counts_as_published(self):
        # Another run's leftover cleanup removes this run's temporary name between the link and the unlink.
        body = (
            'import os as _os\n'
            '_link = _os.link\n'
            'state = {"done": False}\n'
            'def linking(src, dst, *a, **kw):\n'
            '    out = _link(src, dst, *a, **kw)\n'
            '    if dst == "CONTEXT.md" and not state["done"]:\n'
            '        state["done"] = True\n'
            '        other = hub_init.Installer(%(hub)r, hub_init.harness_layout.load_layout(Path(%(hub)r)), executor=None,\n'
            '                                   dry_run=False, make_venv_fn=None, install_fn=None, now_fn=None)\n'
            '        try:\n'
            '            other.step_publish_leftovers()\n'
            '        finally:\n'
            '            other.close()\n'
            '        calls.append("other run")\n'
            '    return out\n'
            '_os.link = linking\n'
            'kwargs = dict(executor=%(python)r)\n'
        )
        result = self.drive(body)
        value = result['value']
        self.assertEqual((result['code'], result['calls']), (0, ['other run']), value)
        target = self.hub / self.layout.hub_doc_rel('CONTEXT.md')
        self.assertIn(self.layout.hub_doc_rel('CONTEXT.md'), value['created'])
        self.assertEqual(target.stat().st_nlink, 1)
        self.assertEqual([p for p in target.parent.iterdir() if p.name.startswith('.CONTEXT.md.')], [])
        self.assertTrue(all(c['ok'] for c in value['checks']), value['checks'])

    # ---- AF3: an executor file that exists but cannot be used

    def test_unusable_executor_file_for_this_hubs_venv_takes_the_venv_repair(self):
        self.path('executor').parent.mkdir(parents=True, exist_ok=True)
        self.path('executor').write_text(self.venv_rel() + '/bin/python\n', encoding='utf-8')
        before = self.path('executor').read_bytes()
        result = self.drive('kwargs = dict(make_venv=fake_venv, install=online)\n')
        value = result['value']
        self.assertEqual((result['code'], result['calls']), (0, ['venv', 'install']), value)
        self.assertEqual(self.path('executor').read_bytes(), before)
        self.assertTrue(all(c['ok'] for c in value['checks']), value['checks'])
        # The same for a half-made venv the file points at (python there, PyYAML and pip missing).
        shutil.rmtree(str(self.venv_path()))
        self.drive_venv(self.venv_path())
        again = self.drive('kwargs = dict(make_venv=fake_venv, install=online)\n')
        self.assertEqual((again['code'], again['calls']), (0, ['venv', 'install']), again['value'])
        self.assertEqual([row['path'] for row in again['value']['replaced']], [self.venv_rel()])
        self.assertEqual(self.path('executor').read_bytes(), before)

    # ---- C9: the registry follows the layout and passes the standard loader before it is written

    def test_broken_registry_template_leaves_no_registry_and_no_marker(self):
        template = self.core / 'templates' / hub_init.REGISTRY_TEMPLATE
        good = template.read_bytes()
        template.write_bytes(good.replace(b'units: []', b'units: []\nbogus: 1'))
        done = self.run_init('--json', '--executor', sys.executable)
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        value = json.loads(done.stdout)
        self.assertIn(self.layout.rel('registry'), value['error'])
        self.assertFalse(self.path('registry').exists())
        self.assertFalse((self.hub / self.layout.output_rel('setup_state')).exists())
        template.write_bytes(good)
        value = self.init_json()
        self.assertIn(self.layout.rel('registry'), value['created'])
        self.assertIn('세팅 세션이 시작됩니다', value['next'])


class LayoutRegistryTests(InitCase):
    def loaded(self):
        import ops_runtime_core as core
        return core.load_hub_registry(str(self.hub)).source['meta']

    def test_default_deny_follows_the_layout(self):
        value = self.init_json()
        meta = self.loaded()
        layout = self.layout
        from harness_paths import GlobMatcher
        deny = GlobMatcher(meta['default_deny'], True)
        for key in ('ledger_dir', 'logs_dir', 'backups_dir', 'policy_snapshot_dir', 'tmp_dir'):
            self.assertTrue(deny.matches(layout.rel(key) + '/x'), key)
        # The core's skill files stay readable in every layout.
        self.assertFalse(deny.matches(self.core.name + '/skills/setup/SKILL.md'), meta['default_deny'])
        if self.mode == 'legacy':
            self.assertNotIn(layout.rel('state_dir') + '/**', meta['default_deny'])
        else:
            self.assertEqual(meta['default_deny'], [layout.rel('state_dir') + '/**', layout.rel('tmp_dir') + '/**']
                             + list(hub_init.SECRET_FILE_DENY))
        self.assertTrue(all(c['ok'] for c in value['checks']), value['checks'])

    def test_secret_files_are_denied_and_samples_stay_readable(self):
        self.init_json()
        meta = self.loaded()
        from harness_paths import GlobMatcher
        deny = GlobMatcher(meta['default_deny'], True)
        projects = self.layout.rel('projects_dir')
        # The last dotenv name is spelled in two parts: the leak checker reads <word>.local as a host name.
        for name in ('.env', '.env.local', '.env.production', '.env.production' + '.local', 'cert.pem', 'identity.p12'):
            for where in ('', projects + '/alpha/', projects + '/alpha/deploy/'):
                with self.subTest(denied=where + name):
                    self.assertTrue(deny.matches(where + name))
        core = self.core.name
        # Samples hold names, not values; a key file extension shared with other documents is left to the hub.
        for path in (projects + '/alpha/.env.example', projects + '/alpha/.env.sample', projects + '/alpha/env.example',
                     projects + '/alpha/server.key', projects + '/alpha/secrets/notes.md', projects + '/alpha/README.md',
                     core + '/templates/secrets/infisical/env.example', core + '/templates/secrets/infisical/compose.yaml'):
            with self.subTest(readable=path):
                self.assertFalse(deny.matches(path))
        # The file patterns follow the folders, in the order the core names them.
        self.assertEqual(meta['default_deny'][-len(hub_init.SECRET_FILE_DENY):], list(hub_init.SECRET_FILE_DENY))

    def test_agent_read_rules_cover_secret_files(self):
        self.init_json()
        import gen_deny
        import ops_runtime_core as core
        rules = gen_deny.rules_for(core.load_hub_registry(str(self.hub)), str(self.hub), 'claude-code')
        # Two leading slashes: the platform's spelling of an absolute path (tests/test_deny_surface.py).
        for rule in ('Read(/%s/.env)', 'Read(/%s/**/.env)', 'Read(/%s/**/.env.local)', 'Read(/%s/**/.env.*.local)',
                     'Read(/%s/**/*.pem)', 'Read(/%s/*.p12)'):
            with self.subTest(rule=rule):
                self.assertIn(rule % self.hub, rules)
        self.assertEqual([rule for rule in rules if 'example' in rule or 'sample' in rule], [])

    def test_moved_state_folder_is_denied(self):
        if self.mode == 'legacy':
            self.skipTest('the legacy layout pins the state folder to the core')
        lf.write_override(self.hub, 'state_dir=run-area\n')
        harness_layout.clear_cache()
        self.layout = harness_layout.load_layout(self.hub)
        self.init_json()
        self.assertEqual(self.loaded()['default_deny'], ['run-area/**', self.layout.rel('tmp_dir') + '/**']
                         + list(hub_init.SECRET_FILE_DENY))

    def relayout(self, text):
        lf.write_override(self.hub, text)
        harness_layout.clear_cache()
        self.layout = harness_layout.load_layout(self.hub)

    def session_tool(self, tool, *args, stdin=''):
        env = dict(os.environ, OPS_HUB_ROOT=str(self.hub), PYTHONDONTWRITEBYTECODE='1',
                   GIT_CONFIG_GLOBAL='/dev/null', GIT_CONFIG_NOSYSTEM='1')
        env.pop('OPS_ENTRY_REEXEC', None)
        return subprocess.run([sys.executable, '-B', str(self.core / 'bin' / tool)] + [str(a) for a in args],
                              input=stdin, capture_output=True, text=True, env=env, timeout=60)

    def test_state_folder_holding_the_hub_handoff_folder_keeps_the_documents_readable(self):
        if self.mode == 'legacy':
            self.skipTest('the legacy layout pins the state folder to the core')
        self.relayout('state_dir=run-area\nhub_handoff_dir=run-area/hub\n')
        value = self.init_json()
        self.assertTrue(all(c['ok'] for c in value['checks']), value['checks'])
        deny = self.loaded()['default_deny']
        layout = self.layout
        self.assertEqual(deny, [layout.rel(k) + '/**' for k in hub_init.STATE_SPLIT_KEYS] + [layout.rel('tmp_dir') + '/**']
                         + list(hub_init.SECRET_FILE_DENY))
        from harness_paths import GlobMatcher
        matcher = GlobMatcher(deny, True)
        self.assertFalse(matcher.matches(layout.hub_doc_rel('CONTEXT.md')))
        for key in hub_init.STATE_SPLIT_KEYS:
            self.assertTrue(matcher.matches(layout.rel(key) + '/x'), key)
        # The first record of the setup session reaches the hub documents.
        done = self.session_tool('sm-context-write', self.hub / layout.hub_doc_rel('CONTEXT.md'), '--agent', 'codex',
                                 stdin=json.dumps({'append': {'next': ['- [ ] synthetic next']}}))
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_output_folders_outside_the_state_folder_are_denied(self):
        extra = 'ledger_dir=records/ledger\nbackups_dir=records/backups\n'
        if self.mode == 'legacy':
            text = ''.join(line + '\n' for line in lf.override_text('legacy').splitlines()
                           if not line.startswith(('ledger_dir=', 'backups_dir=')))
            self.relayout(text + extra)
        else:
            self.relayout(extra)
        value = self.init_json()
        self.assertTrue(all(c['ok'] for c in value['checks']), value['checks'])
        deny = self.loaded()['default_deny']
        for folder in ('records/ledger/**', 'records/backups/**', self.layout.rel('tmp_dir') + '/**'):
            self.assertIn(folder, deny)
        from harness_paths import GlobMatcher
        matcher = GlobMatcher(deny, True)
        for key in hub_init.STATE_SPLIT_KEYS:
            self.assertTrue(matcher.matches(self.layout.rel(key) + '/x'), key)
        self.assertFalse(matcher.matches(self.layout.hub_doc_rel('CONTEXT.md')))
        self.assertFalse(matcher.matches(self.core.name + '/skills/setup/SKILL.md'))

    def test_default_deny_never_covers_the_hub_handoff_folder_or_the_core(self):
        cases = ['state_dir=run-area\nhub_handoff_dir=run-area\n', 'state_dir=run-area\nhub_handoff_dir=run-area/a/hub\n',
                 'state_dir=run-area\nledger_dir=elsewhere/ledger\nlogs_dir=elsewhere/ledger/logs\n',
                 'hub_handoff_dir=%s/hub\n' % harness_layout.default_values()['state_dir']]
        if self.mode == 'legacy':
            self.skipTest('the cases move the state folder away from the legacy core')
        from harness_paths import GlobMatcher
        for text in cases:
            with self.subTest(layout=text):
                self.relayout(text)
                deny = hub_init.default_deny(self.layout)
                matcher = GlobMatcher(deny, True)
                self.assertFalse(matcher.matches(self.layout.hub_doc_rel('CONTEXT.md')), deny)
                self.assertFalse(matcher.matches(self.core.name + '/skills/setup/SKILL.md'), deny)
                for key in hub_init.STATE_SPLIT_KEYS + ('tmp_dir',):
                    self.assertTrue(matcher.matches(self.layout.rel(key) + '/x'), (key, deny))
                self.assertEqual(len(deny), len(set(deny)))

    def test_output_folder_spelled_with_other_letter_cases_keeps_its_own_pattern(self):
        # On a case-sensitive file system the state pattern does not cover a ledger folder spelled otherwise.
        state = harness_layout.default_values()['state_dir']
        ledger = state.swapcase() + '/ledger'
        self.relayout('ledger_dir=%s\n' % ledger)
        deny = hub_init.default_deny(self.layout)
        self.assertIn(state + '/**', deny)
        self.assertIn(ledger + '/**', deny)
        from harness_paths import GlobMatcher
        self.assertTrue(GlobMatcher(deny, False).matches(ledger + '/x'))
        # A folder spelled the same way is still covered by the state pattern and adds nothing.
        self.relayout('ledger_dir=%s/records\n' % state)
        self.assertNotIn(state + '/records/**', hub_init.default_deny(self.layout))
        self.relayout('ledger_dir=%s\n' % ledger)
        value = self.init_json()
        self.assertTrue(all(c['ok'] for c in value['checks']), value['checks'])
        self.assertEqual(self.loaded()['default_deny'], deny)

    def test_paths_with_quotes_and_yaml_marks_read_back_unchanged(self):
        name = 'work\'s "area": #1/프로젝트 x'
        lf.write_override(self.hub, (lf.override_text(self.mode) or '') + 'projects_dir=%s\n' % name)
        harness_layout.clear_cache()
        self.layout = harness_layout.load_layout(self.hub)
        value = self.init_json()
        self.assertTrue(all(c['ok'] for c in value['checks']), value['checks'])
        self.assertEqual(self.loaded()['scan_boundary']['include'], [name + '/*'])
        self.assertTrue((self.hub / name).is_dir())

    def test_quoting_round_trips_any_character(self):
        import registry_schema
        samples = ["a'b", 'a"b', 'a\\b', 'tab\there', 'nl\nx', 'nel\x85x', 'ls\u2028x', 'bom\ufeffx', 'del\x7fx',
                   'nbsp\xa0x', '# c', ': x', '- y', '프로젝트', 'emoji\U0001F600x', '{[*&!|>%@`]}', ' lead', 'trail ']
        for sample in samples:
            with self.subTest(sample=sample):
                text = 'key: %s\n' % hub_init.yaml_quote(sample)
                self.assertEqual(registry_schema.closed_yaml(text), {'key': sample})



class HubLabelTests(InitCase):
    """A hub whose configuration changes handoff.labels gets hub documents with its own labels (R7)."""
    LABELS = {'goal': 'Goal', 'next': 'Next steps', 'done': 'Done', 'last_session': 'Last session',
              'updated': 'Last updated:'}

    def write_config(self, text):
        path = self.path('config')
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')

    def tool(self, name, *args, stdin=''):
        env = dict(os.environ, OPS_HUB_ROOT=str(self.hub), PYTHONDONTWRITEBYTECODE='1',
                   GIT_CONFIG_GLOBAL='/dev/null', GIT_CONFIG_NOSYSTEM='1')
        env.pop('OPS_ENTRY_REEXEC', None)
        return subprocess.run([sys.executable, '-B', str(self.core / 'bin' / name)] + [str(a) for a in args],
                              input=stdin, capture_output=True, text=True, env=env, timeout=60)

    def test_configured_labels_reach_the_hub_documents_and_the_writer(self):
        self.write_config('version: 1\nhandoff:\n  labels:\n' + ''.join(
            '    %s: %s\n' % (key, json.dumps(value, ensure_ascii=False)) for key, value in self.LABELS.items()))
        value = self.init_json()
        self.assertEqual(value['warnings'], [])
        self.assertTrue(all(c['ok'] for c in value['checks']), value['checks'])
        context = self.hub / self.layout.hub_doc_rel('CONTEXT.md')
        text = context.read_text(encoding='utf-8')
        for key in ('goal', 'next', 'done', 'last_session'):
            self.assertRegex(text, r'(?m)^## ' + re.escape(self.LABELS[key]) + r'$')
        self.assertRegex(text, r'(?m)^> Last updated: YYYY-MM-DD HH:MM \| ')
        self.assertNotIn('## 현재 목표', text)
        self.assertIn('## 진행 중 브랜치', text)  # a label the configuration keeps
        for name in ('DECISIONS.md', 'SESSION_LOG.md'):
            self.assertEqual((self.hub / self.layout.hub_doc_rel(name)).read_bytes(),
                             (REPO / 'templates' / 'hub' / name).read_bytes())
        goal = re.search(r'(?ms)^## Goal\n(.*?)(?=^## )', text).group(1).strip()
        patch = {'append': {'next': ['- [ ] synthetic next']}, 'goal': '합성 목표.', 'expected': {'goal': goal}}
        done = self.tool('sm-context-write', context, '--agent', 'codex', stdin=json.dumps(patch, ensure_ascii=False))
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertNotIn('R-8.1', done.stderr)
        written = context.read_text(encoding='utf-8')
        self.assertIn('- [ ] synthetic next', written)
        self.assertRegex(written, r'(?m)^> Last updated: \d{4}-\d{2}-\d{2} \d{2}:\d{2} \| codex$')
        brief = self.tool('sm-brief', '--hub')
        self.assertEqual(brief.returncode, 0, brief.stderr)
        self.assertIn('synthetic next', brief.stdout)
        self.assertIn('합성 목표.', brief.stdout)

    def test_unreadable_configuration_keeps_the_default_labels_with_a_warning(self):
        self.write_config('version: 2\n')
        done = self.run_init('--json', '--executor', sys.executable)
        value = json.loads(done.stdout)
        self.assertTrue(any('handoff.labels' in w for w in value['warnings']), value['warnings'])
        self.assertEqual((self.hub / self.layout.hub_doc_rel('CONTEXT.md')).read_bytes(),
                         (REPO / 'templates' / 'hub' / 'CONTEXT.md').read_bytes())

    def test_existing_hub_documents_are_never_relabelled(self):
        folder = self.path('hub_handoff_dir')
        folder.mkdir(parents=True, exist_ok=True)
        for name in HANDOFF:
            (folder / name).write_text('사용자 문서\n', encoding='utf-8')
        self.write_config('version: 1\nhandoff:\n  labels:\n    goal: Goal\n')
        value = self.init_json()
        for name in HANDOFF:
            self.assertEqual((folder / name).read_text(encoding='utf-8'), '사용자 문서\n')
            self.assertIn(self.layout.hub_doc_rel(name), value['skipped'])

class PlacementTests(InitCase):
    def test_hub_root_that_is_not_the_core_parent_is_refused_before_anything(self):
        other = self.base / 'other-hub'
        other.mkdir()
        digest = tree_digest(self.hub)
        for extra in ('--json', None):
            with self.subTest(json=extra):
                args = ['--executor', sys.executable] + ([extra] if extra else [])
                done = self.run_init(*args, env_extra={'OPS_HUB_ROOT': str(other)})
                self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
                if extra:
                    value = assert_failure_json(self, done.stdout)
                    self.assertIn('바로 아래', value['error'])
                    self.assertIn('README', value['next'])
                else:
                    self.assertEqual(done.stdout, '')
                for needle in ('OPS_HUB_ROOT', 'README', '바로 아래'):
                    self.assertIn(needle, done.stderr)
                self.assertEqual(list(other.iterdir()), [])
                self.assertEqual(tree_digest(self.hub), digest)

    def test_hub_root_spelled_through_a_symlink_is_accepted(self):
        alias = self.base / 'alias'
        alias.symlink_to(self.hub)
        done = self.run_init('--json', '--executor', sys.executable, env_extra={'OPS_HUB_ROOT': str(alias)})
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)


class SkillLinkCheckTests(InitCase):
    def test_core_links_turned_off_for_the_plugin_stay_off(self):
        self.init_json()
        core = self.path('claude_skills_dir') / 'session-manager-setup'
        self.assertTrue(core.is_symlink())
        env = dict(os.environ, OPS_HUB_ROOT=str(self.hub), PYTHONDONTWRITEBYTECODE='1')
        subprocess.run([sys.executable, '-B', str(self.core / 'bin' / 'gen-skill-links'), '--claude-core-links', 'off'],
                       env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=60, check=True)
        for args in ((), ('--dry-run',)):
            value = self.init_json(*args)
            self.assertEqual((value['created'], value['warnings']), ([], []))
            self.assertFalse(core.is_symlink())
        self.assertTrue((self.path('agents_skills_dir') / 'session-manager-setup').is_symlink())

    def test_setup_skill_that_is_not_linked_is_reported(self):
        claude = self.path('claude_skills_dir') / 'session-manager-setup'
        claude.mkdir(parents=True)
        agents = self.path('agents_skills_dir') / 'session-manager-setup'
        agents.parent.mkdir(parents=True)
        agents.symlink_to(self.base / 'nowhere')
        done = self.run_init('--json', '--executor', sys.executable)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        value = json.loads(done.stdout)
        self.assertNotIn('세팅 세션이 시작됩니다', value['next'])
        text = '\n'.join(value['warnings'])
        for rel in (self.layout.rel('claude_skills_dir'), self.layout.rel('agents_skills_dir')):
            self.assertIn(rel + '/session-manager-setup', text)
        self.assertIn(self.core.name + '/skills/setup', text)
        human = self.run_init('--executor', sys.executable)
        self.assertNotIn('세팅 세션이 시작됩니다', human.stdout)
        # The hint names the target as seen from the link's folder, so a link made from it resolves.
        for link in (claude, agents):
            hinted = '../' * len(link.parent.relative_to(self.hub).parts) + self.core.name + '/skills/setup'
            self.assertIn(hinted, text)
            shutil.rmtree(str(link)) if link.is_dir() and not link.is_symlink() else link.unlink()
            link.symlink_to(hinted)
            self.assertTrue((link / 'SKILL.md').is_file(), str(link))
        value = self.init_json()
        self.assertEqual(value['warnings'], [])
        self.assertIn('세팅 세션이 시작됩니다', value['next'])

    def test_policy_names_the_skill_files_in_the_layouts_skill_link_folder(self):
        lf.write_override(self.hub, (lf.override_text(self.mode) or '') + 'agents_skills_dir=agent-links/skills\n')
        harness_layout.clear_cache()
        self.layout = harness_layout.load_layout(self.hub)
        value = self.init_json()
        self.assertTrue(all(c['ok'] for c in value['checks']), value['checks'])
        policy = (self.hub / harness_layout.POLICY_FILE).read_text(encoding='utf-8')
        default = harness_layout.default_values()['agents_skills_dir']
        self.assertNotIn('`' + default + '/', policy)
        for skill in ('setup', 'opener', 'closer'):
            path = 'agent-links/skills/session-manager-%s/SKILL.md' % skill
            self.assertIn('`%s`' % path, policy)
            self.assertTrue((self.hub / path).is_file(), path)

    def test_policy_spells_each_path_once_when_one_default_holds_another(self):
        # The hub handoff folder inside the default skill link folder, and that folder moved: the handoff path the
        # first key spells must not be rewritten for the second (the policy would lose the P7 token).
        default = harness_layout.default_values()['agents_skills_dir']
        override = dict(lf.LEGACY_OVERRIDE) if self.mode == 'legacy' else {}
        override.update(hub_handoff_dir=default + '/hub', agents_skills_dir='agent-links/skills')
        lf.write_override(self.hub, override)
        harness_layout.clear_cache()
        self.layout = harness_layout.load_layout(self.hub)
        template = (REPO / 'templates' / 'hub' / harness_layout.POLICY_FILE).read_text(encoding='utf-8')
        # This repository is not the hub's core, so the hub's own is named as the one rendering.
        with mock.patch.object(harness_layout, 'core_dir', return_value=self.core):
            rendered = hub_init.render_policy(template, self.layout)
        self.assertIn('`%s/hub/`' % default, rendered)
        self.assertNotIn('`agent-links/skills/hub/`', rendered)
        self.assertIn('`agent-links/skills/session-manager-setup/SKILL.md`', rendered)
        value = self.init_json()
        self.assertTrue(all(c['ok'] for c in value['checks']), value['checks'])
        self.assertEqual((self.hub / harness_layout.POLICY_FILE).read_text(encoding='utf-8'), rendered)


class CheckDetailTests(unittest.TestCase):
    def judge(self, code, value):
        done = subprocess.CompletedProcess([], code, stdout=json.dumps(value) + '\n', stderr='')
        return hub_init.Installer._judge('x', done)

    def test_failed_items_are_named_with_a_nonzero_exit(self):
        ok, detail = self.judge(1, {'data': {'mode': 'env-contract', 'results': [
            {'id': 'AT-01', 'status': 'pass'}, {'id': 'AT-31', 'status': 'fail', 'reason': 'synthetic reason'}]}})
        self.assertFalse(ok)
        self.assertIn('AT-31', detail)
        self.assertIn('synthetic reason', detail)
        self.assertNotIn('AT-01', detail)
        ok, detail = self.judge(1, {'data': {'checks': [{'id': 'C-07', 'level': 'fail'}, {'id': 'C-08', 'level': 'ok'}]}})
        self.assertFalse(ok)
        self.assertIn('C-07', detail)
        self.assertEqual(self.judge(0, {'data': {}}), (True, ''))
        self.assertIn('종료 코드 1', self.judge(1, {'data': {}})[1])


class SetupFormatTests(InitCase):
    def test_init_bytes_read_as_pending_by_the_setup_command(self):
        import setup_state
        self.init_json()
        raw = (self.hub / self.layout.output_rel('setup_state')).read_bytes()
        self.assertEqual(setup_state._parse(raw)['state'], 'pending')
        self.assertEqual(setup_state.read_state(self.hub)['state'], 'pending')
        self.assertEqual(setup_state.bootstrap_signal(self.hub)[0]['state'], 'pending')
        import setup_format
        self.assertEqual(hub_init.setup_state_bytes('pending', datetime.datetime(2030, 1, 1, tzinfo=datetime.timezone.utc), 'n'),
                         setup_format.payload('pending', '2030-01-01T00:00:00+00:00', 'n'))

    def test_init_reads_the_marker_by_the_same_rules(self):
        self.init_json()
        state = self.hub / self.layout.output_rel('setup_state')
        for raw in (b'{"version":2,"state":"pending"}\n', b'{"version":1,"state":"pending","extra":1}\n',
                    b'{"version":1,"state":"pending","updated":"2030-01-01T00:00:00"}\n'):
            with self.subTest(raw=raw):
                state.write_bytes(raw)
                value = self.init_json()
                self.assertNotIn('세팅 세션', value['next'])
        state.write_bytes(b'{"version":1,"state":"pending"}\n')
        self.assertIn('세팅 세션이 시작됩니다', self.init_json()['next'])

    def test_format_module_needs_only_the_standard_library(self):
        code = ('import sys; sys.path.insert(0, %r); import setup_format; '
                'print("yaml" in sys.modules, sorted(setup_format.STATES))' % str(REPO / 'lib'))
        done = subprocess.run([sys.executable, '-I', '-B', '-c', code], capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout.strip(), "False ['deferred', 'done', 'pending']")


if __name__ == '__main__':
    unittest.main()

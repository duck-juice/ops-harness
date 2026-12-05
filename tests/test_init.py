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
from pathlib import Path

sys.dont_write_bytecode = True
_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import layout_fixture as lf  # noqa: E402  (also puts lib/ on sys.path)
import smoke_support as ss  # noqa: E402
import harness_layout  # noqa: E402
import hub_init  # noqa: E402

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
        return ss.policy_text(self.layout).encode('utf-8')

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
        value = self.init_json()
        for path, data in keep.items():
            self.assertEqual(path.read_bytes(), data, str(path))
        self.assertTrue(pointer.is_file() and not pointer.is_symlink())
        self.assertEqual(os.readlink(entry), str(elsewhere))
        for rel in (harness_layout.POLICY_FILE, layout.hub_doc_rel('CONTEXT.md'), 'CLAUDE.md', harness_layout.ENTRY_NAME):
            self.assertIn(rel, value['skipped'])
            self.assertNotIn(rel, value['created'])
        text = '\n'.join(value['warnings'])
        self.assertIn('CLAUDE.md', text)
        self.assertIn(harness_layout.ENTRY_NAME, text)
        self.assertEqual(len(value['warnings']), 2)
        # The other hub documents were still created.
        self.assertIn(layout.hub_doc_rel('DECISIONS.md'), value['created'])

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

    def test_half_made_venv_of_this_hub_is_rebuilt(self):
        self.drive_venv(self.venv_path())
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
        self.assertNotIn(self.venv_rel(), value['skipped'])
        self.assertEqual(self.path('executor').read_text(encoding='utf-8'), self.venv_rel() + '/bin/python\n')
        self.assertTrue(all(c['ok'] for c in value['checks']), value['checks'])

    def test_half_made_venv_whose_rebuild_fails_is_removed(self):
        self.drive_venv(self.venv_path())
        result = self.drive('kwargs = dict(make_venv=half_venv, install=online)\n')
        value = result['value']
        self.assertEqual((result['code'], result['calls']), (1, ['venv']), value)
        self.assertIn('ensurepip', value['error'])
        self.assert_venv_fix_named(value)

    def test_venv_with_pip_whose_install_fails_is_kept(self):
        result = self.drive('kwargs = dict(make_venv=fake_venv, install=offline)\n')
        self.assertEqual((result['code'], result['calls']), (1, ['venv', 'install']), result['value'])
        self.assertIn('네트워크', result['value']['error'])
        self.assertTrue((self.venv_path() / 'bin' / 'python').exists())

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
            self.assertEqual(meta['default_deny'], [layout.rel('state_dir') + '/**', layout.rel('tmp_dir') + '/**'])
        self.assertTrue(all(c['ok'] for c in value['checks']), value['checks'])

    def test_moved_state_folder_is_denied(self):
        if self.mode == 'legacy':
            self.skipTest('the legacy layout pins the state folder to the core')
        lf.write_override(self.hub, 'state_dir=run-area\n')
        harness_layout.clear_cache()
        self.layout = harness_layout.load_layout(self.hub)
        self.init_json()
        self.assertEqual(self.loaded()['default_deny'], ['run-area/**', self.layout.rel('tmp_dir') + '/**'])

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

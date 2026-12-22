"""스킬 링크 생성기(bin/gen-skill-links, lib/gen_skill_links.py) 시험.

합성 허브와 합성 스킬 디렉터리만 쓴다. HOME은 빈 임시 폴더로 바꾸고, 홈 아래에 쓰기가 0인지 본다.
OPS_TEST_LAYOUT=default|legacy가 허브 배치를 고른다(경로는 모두 layout_fixture에서 얻는다).
"""
import ast
import json
import os
import shutil
import site
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import layout_fixture as lf  # noqa: E402

REPO = lf.REPO
LEDGER_KIND = 'skill_links'
CORE_BUNDLE = 'session-manager'


def snapshot(root):
    """경로 → (종류, 내용 식별) 표. 심링크는 따라가지 않는다."""
    result = {}
    root = Path(root)
    for current, dirs, files in os.walk(root, followlinks=False):
        for name in dirs + files:
            path = Path(current) / name
            info = os.lstat(path)
            rel = str(path.relative_to(root))
            if path.is_symlink():
                result[rel] = ('link', os.readlink(path))
            elif path.is_dir():
                result[rel] = ('dir', None)
            else:
                result[rel] = ('file', info.st_size, info.st_mtime_ns)
    return result


def write_skill(directory, name='skill'):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / 'SKILL.md').write_text('---\nname: %s\ndescription: synthetic\n---\n\n본문\n' % name, encoding='utf-8')
    return directory


class SkillLinkTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(os.path.realpath(self._tmp.name))
        self.home = self.tmp / 'home'
        self.home.mkdir()
        self.hub, self.core, self.layout = self.make_hub(self.tmp / 'hub', core_inside=True)

    # --- 도우미 ---------------------------------------------------------
    def make_hub(self, hub, core_inside):
        """합성 허브. core_inside=False면 코어 사본을 허브 밖(<tmp>/code)에 둔다."""
        hub = Path(hub)
        layout = lf.prepare_hub(hub, copy_core=core_inside)
        if core_inside:
            core = lf.core_path(hub)
        else:
            core = lf.copy_core_tree(self.tmp / ('code-' + hub.name))
        # 코어 스킬은 합성 스킬로 바꾼다(opener·closer 본문과 무관하게 시험한다).
        shutil.rmtree(core / 'skills', ignore_errors=True)
        write_skill(core / 'skills' / 'opener', 'opener')
        write_skill(core / 'skills' / 'closer', 'closer')
        return hub, core, layout

    def skills_root(self, hub=None):
        return Path(hub or self.hub) / self.layout.rel('skills_dir')

    def add_bundle(self, bundle, skills, root=None):
        base = (root or self.skills_root()) / bundle / 'skills'
        for skill in skills:
            write_skill(base / skill, skill)
        return base

    def target(self, key, hub=None):
        return Path(hub or self.hub) / self.layout.rel(key)

    def ledger_path(self, hub=None):
        return Path(hub or self.hub) / self.layout.output_rel(LEDGER_KIND)

    def env(self, hub=None, with_root=True):
        env = os.environ.copy()
        for name in ('OPS_ENTRY_REEXEC', 'OPS_HUB_ROOT'):
            env.pop(name, None)
        env.update({'HOME': str(self.home), 'PYTHONUSERBASE': site.getuserbase(),
                    'PYTHONDONTWRITEBYTECODE': '1', 'GIT_CONFIG_GLOBAL': '/dev/null', 'GIT_CONFIG_NOSYSTEM': '1'})
        if with_root:
            env['OPS_HUB_ROOT'] = str(hub or self.hub)
        return env

    def run_links(self, *args, core=None, hub=None, python=None, flags=('-B',), with_root=True):
        argv = [python or sys.executable] + list(flags) + [str((core or self.core) / 'bin' / 'gen-skill-links')] + list(args)
        return subprocess.run(argv, env=self.env(hub, with_root), capture_output=True, text=True, timeout=60, cwd=str(self.tmp))

    def ok(self, *args, **kwargs):
        proc = self.run_links(*args, **kwargs)
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        return proc

    def link_names(self, key):
        path = self.target(key)
        return sorted(p.name for p in path.iterdir() if p.is_symlink()) if path.is_dir() else []

    def ledger(self):
        return json.loads(self.ledger_path().read_text(encoding='utf-8'))

    def assert_home_empty(self):
        self.assertEqual(sorted(os.listdir(self.home)), [], 'HOME 아래에 쓰기가 있었다')

    # --- Claude Code 플러그인과의 중복 -------------------------------------
    def test_claude_core_links_off_is_kept_until_turned_on(self):
        self.add_bundle('alpha', ['one'])
        self.ok()
        core = [CORE_BUNDLE + '-closer', CORE_BUNDLE + '-opener']
        before = self.ledger_path().read_bytes()
        self.assertIn('변경 2건', self.ok('--claude-core-links', 'off', '--dry-run').stdout)
        self.assertEqual(self.link_names('claude_skills_dir'), ['alpha-one'] + core)
        self.assertEqual(self.ledger_path().read_bytes(), before)
        self.assertIn('변경 2건', self.ok('--claude-core-links', 'off').stdout)
        for args in ((), ('--claude-core-links', 'off')):
            self.assertIn('변경 0건', self.ok(*args).stdout)
            self.assertEqual(self.link_names('claude_skills_dir'), ['alpha-one'])
            self.assertEqual(self.link_names('agents_skills_dir'), ['alpha-one'] + core)
            self.assertEqual(self.ledger()['claude_core_links'], 'off')
        self.assertIn('변경 2건', self.ok('--claude-core-links', 'on').stdout)
        self.assertEqual(self.ledger_path().read_bytes(), before)  # the ledger an older core knows
        self.assert_home_empty()

    def test_claude_core_links_leaves_links_of_the_user(self):
        folder = self.target('claude_skills_dir')
        folder.mkdir(parents=True)
        own = folder / (CORE_BUNDLE + '-opener')
        own.symlink_to(self.core / 'skills' / 'closer')
        self.ok('--claude-core-links', 'off')
        self.assertEqual(self.link_names('claude_skills_dir'), [own.name])

    def test_claude_core_links_usage_and_damaged_choice(self):
        for args in (('--claude-core-links',), ('--claude-core-links', 'no'),
                     ('--claude-core-links', 'on', '--claude-core-links', 'off')):
            with self.subTest(args=args):
                self.assertEqual(self.run_links(*args).returncode, 2)
        self.ok()
        data = self.ledger()
        data['claude_core_links'] = 'maybe'
        self.ledger_path().write_text(json.dumps(data), encoding='utf-8')
        proc = self.run_links()
        self.assertEqual(proc.returncode, 1)
        self.assertIn('claude_core_links', proc.stderr)

    def test_claude_core_links_off_is_refused_when_both_agents_share_a_folder(self):
        shared = dict(lf.LEGACY_OVERRIDE) if lf.selected_layout() == 'legacy' else {}
        shared['agents_skills_dir'] = self.layout.rel('claude_skills_dir')
        lf.write_override(self.hub, lf.render_override(shared))
        proc = self.run_links('--claude-core-links', 'off')
        self.assertEqual(proc.returncode, 1, proc.stdout)
        self.assertEqual(self.link_names('claude_skills_dir'), [])

    # --- 생성·멱등 -------------------------------------------------------
    def test_creates_relative_directory_links_in_both_targets(self):
        self.add_bundle('alpha', ['one', 'two'])
        proc = self.ok()
        self.assertIn('변경 8건', proc.stdout)
        expected = ['alpha-one', 'alpha-two', CORE_BUNDLE + '-closer', CORE_BUNDLE + '-opener']
        for key in ('claude_skills_dir', 'agents_skills_dir'):
            self.assertEqual(self.link_names(key), expected)
            for name in expected:
                link = self.target(key) / name
                value = os.readlink(link)
                self.assertFalse(value.startswith('/'), value)
                self.assertTrue(link.is_dir())
                self.assertTrue((link / 'SKILL.md').is_file())
        self.assertEqual(os.path.realpath(self.target('claude_skills_dir') / 'alpha-one'),
                         os.path.realpath(self.skills_root() / 'alpha' / 'skills' / 'one'))
        self.assertEqual(os.path.realpath(self.target('agents_skills_dir') / (CORE_BUNDLE + '-opener')),
                         os.path.realpath(self.core / 'skills' / 'opener'))
        self.assert_home_empty()

    def test_second_run_changes_nothing(self):
        self.add_bundle('alpha', ['one', 'two'])
        self.ok()
        before = snapshot(self.hub)
        proc = self.ok()
        self.assertIn('변경 0건', proc.stdout)
        self.assertEqual(snapshot(self.hub), before)

    def test_hub_root_is_the_cores_parent_without_env_root(self):
        self.add_bundle('alpha', ['one'])
        proc = self.run_links(with_root=False)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn('alpha-one', self.link_names('claude_skills_dir'))

    def test_ledger_has_no_absolute_path(self):
        self.add_bundle('alpha', ['one'])
        self.ok()
        text = self.ledger_path().read_text(encoding='utf-8')
        data = json.loads(text)
        self.assertEqual(data['version'], 1)
        self.assertEqual(sorted(data['targets']), sorted([self.layout.rel('claude_skills_dir'), self.layout.rel('agents_skills_dir')]))
        for entry in data['targets'].values():
            self.assertEqual(entry['links'], sorted(entry['links']))
            self.assertEqual(sorted(entry), ['links'])
        for needle in (str(self.hub), str(self.tmp), str(self.home)):
            self.assertNotIn(needle, text)

        def strings(value):
            if isinstance(value, str):
                yield value
            elif isinstance(value, dict):
                for key, item in value.items():
                    yield key
                    yield from strings(item)
            elif isinstance(value, list):
                for item in value:
                    yield from strings(item)

        for item in strings(data):
            self.assertFalse(item.startswith('/'), item)

    # --- 소유·보존 -------------------------------------------------------
    def test_owned_absolute_link_is_migrated_to_relative(self):
        self.add_bundle('alpha', ['one'])
        self.ok()
        link = self.target('claude_skills_dir') / 'alpha-one'
        absolute = os.path.realpath(self.skills_root() / 'alpha' / 'skills' / 'one')
        link.unlink()
        link.symlink_to(absolute)
        self.assertTrue(os.readlink(link).startswith('/'))
        proc = self.ok()
        self.assertIn('교체 1', proc.stdout)
        self.assertFalse(os.readlink(link).startswith('/'))
        self.assertEqual(os.path.realpath(link), absolute)
        self.assertIn('변경 0건', self.ok().stdout)

    def test_user_symlink_is_preserved_and_not_recorded(self):
        self.add_bundle('alpha', ['one'])
        target = self.target('claude_skills_dir')
        target.mkdir(parents=True)
        elsewhere = write_skill(self.tmp / 'elsewhere' / 'mine', 'mine')
        (target / 'alpha-one').symlink_to(elsewhere)
        (target / 'unrelated').symlink_to(elsewhere)
        proc = self.ok()
        self.assertIn('경고', proc.stderr)
        self.assertEqual(os.readlink(target / 'alpha-one'), str(elsewhere))
        self.assertEqual(os.readlink(target / 'unrelated'), str(elsewhere))
        claude = self.layout.rel('claude_skills_dir')
        agents = self.layout.rel('agents_skills_dir')
        data = self.ledger()['targets']
        self.assertNotIn('alpha-one', data[claude]['links'])
        self.assertNotIn('unrelated', data[claude]['links'])
        self.assertIn('alpha-one', data[agents]['links'])
        # 다음 실행과 스킬 삭제 뒤에도 사용자 링크는 그대로다.
        shutil.rmtree(self.skills_root() / 'alpha')
        self.add_bundle('beta', ['two'])
        self.ok()
        self.assertEqual(os.readlink(target / 'alpha-one'), str(elsewhere))
        self.assertEqual(os.readlink(target / 'unrelated'), str(elsewhere))
        self.assertFalse(os.path.lexists(self.target('agents_skills_dir') / 'alpha-one'))

    def test_real_directory_is_skipped_and_not_recorded(self):
        self.add_bundle('alpha', ['one', 'two'])
        target = self.target('claude_skills_dir')
        (target / 'alpha-two').mkdir(parents=True)
        (target / 'alpha-two' / 'keep.txt').write_text('mine', encoding='utf-8')
        proc = self.ok()
        self.assertIn('경고', proc.stderr)
        self.assertTrue((target / 'alpha-two').is_dir() and not (target / 'alpha-two').is_symlink())
        self.assertEqual((target / 'alpha-two' / 'keep.txt').read_text(encoding='utf-8'), 'mine')
        data = self.ledger()['targets']
        self.assertNotIn('alpha-two', data[self.layout.rel('claude_skills_dir')]['links'])
        self.assertIn('alpha-two', data[self.layout.rel('agents_skills_dir')]['links'])
        self.assertIn('alpha-one', data[self.layout.rel('claude_skills_dir')]['links'])
        # 스킬이 사라져도 대장에 없던 실제 디렉터리는 지워지지 않는다.
        shutil.rmtree(self.skills_root() / 'alpha' / 'skills' / 'two')
        self.ok()
        self.assertEqual((target / 'alpha-two' / 'keep.txt').read_text(encoding='utf-8'), 'mine')

    def test_owned_link_is_removed_when_its_skill_disappears(self):
        self.add_bundle('alpha', ['one', 'two'])
        self.ok()
        shutil.rmtree(self.skills_root() / 'alpha' / 'skills' / 'two')
        proc = self.ok()
        self.assertIn('제거 1', proc.stdout)
        for key in ('claude_skills_dir', 'agents_skills_dir'):
            self.assertNotIn('alpha-two', self.link_names(key))
            self.assertIn('alpha-one', self.link_names(key))
        for entry in self.ledger()['targets'].values():
            self.assertNotIn('alpha-two', entry['links'])

    def test_dot_directories_and_skills_without_skill_file_are_ignored(self):
        self.add_bundle('alpha', ['one', '.hidden'])
        (self.skills_root() / 'alpha' / 'skills' / 'empty').mkdir()
        write_skill(self.skills_root() / '.private' / 'skills' / 'x', 'x')
        self.ok()
        self.assertEqual(self.link_names('claude_skills_dir'),
                         ['alpha-one', CORE_BUNDLE + '-closer', CORE_BUNDLE + '-opener'])

    def test_missing_workspace_skills_still_links_core_skills(self):
        proc = self.ok()
        self.assertEqual(self.link_names('claude_skills_dir'), [CORE_BUNDLE + '-closer', CORE_BUNDLE + '-opener'])
        self.assertIn('변경 4건', proc.stdout)

    # --- 실패·무쓰기 -----------------------------------------------------
    def test_flat_name_collision_fails_before_any_write(self):
        self.add_bundle('a-b', ['c'])
        self.add_bundle('a', ['b-c'])
        before = snapshot(self.hub)
        proc = self.run_links()
        self.assertEqual(proc.returncode, 1)
        self.assertIn('충돌', proc.stderr)
        self.assertIn('a-b-c', proc.stderr)
        self.assertEqual(snapshot(self.hub), before)
        self.assertFalse(self.ledger_path().exists())
        self.assertFalse(self.target('claude_skills_dir').exists())

    def test_dry_run_writes_nothing(self):
        self.add_bundle('alpha', ['one'])
        before = snapshot(self.hub)
        proc = self.ok('--dry-run')
        self.assertIn('[dry-run]', proc.stdout)
        self.assertIn('변경 6건', proc.stdout)
        self.assertEqual(snapshot(self.hub), before)
        # 만든 뒤의 dry-run도 쓰지 않는다(제거 예정이 있어도).
        self.ok()
        shutil.rmtree(self.skills_root() / 'alpha')
        before = snapshot(self.hub)
        proc = self.ok('--dry-run')
        self.assertIn('제거 1', proc.stdout)
        self.assertEqual(snapshot(self.hub), before)
        self.assert_home_empty()

    def test_missing_state_directory_fails_without_writing(self):
        hub, core, layout = self.make_hub(self.tmp / 'nostate', core_inside=False)
        self.add_bundle('alpha', ['one'], root=Path(hub) / layout.rel('skills_dir'))
        shutil.rmtree(Path(hub) / layout.rel('state_dir'))
        before = snapshot(hub)
        for args in ((), ('--dry-run',)):
            proc = self.run_links(*args, core=core, hub=hub)
            self.assertEqual(proc.returncode, 1, proc.stdout)
            self.assertIn('상태 폴더', proc.stderr)
            self.assertNotIn('Traceback', proc.stderr)
            self.assertEqual(snapshot(hub), before)
        self.assertFalse((Path(hub) / layout.rel('claude_skills_dir')).exists())
        self.assertFalse((Path(hub) / layout.rel('agents_skills_dir')).exists())
        self.assert_home_empty()

    def test_corrupt_ledger_fails_closed(self):
        self.add_bundle('alpha', ['one'])
        self.ok()
        self.ledger_path().write_text('{not json', encoding='utf-8')
        self.add_bundle('alpha', ['two'])
        before = snapshot(self.hub)
        proc = self.run_links()
        self.assertEqual(proc.returncode, 1)
        self.assertIn('대장', proc.stderr)
        self.assertEqual(snapshot(self.hub), before)

    def test_target_symlinked_outside_the_hub_is_refused(self):
        self.add_bundle('alpha', ['one'])
        outside = self.tmp / 'outside'
        outside.mkdir()
        target = self.target('claude_skills_dir')
        target.parent.mkdir(parents=True, exist_ok=True)
        target.symlink_to(outside)
        proc = self.run_links()
        self.assertEqual(proc.returncode, 1)
        self.assertIn('허브 밖', proc.stderr)
        self.assertEqual(os.listdir(outside), [])
        self.assertFalse(self.target('agents_skills_dir').exists())

    def test_target_resolving_into_a_reserved_path_is_refused(self):
        # S5: a link folder that resolves onto or into state, ledger, hub handoff or core is refused before
        # anything is written (relative links, and an absolute link spelled in another case).
        self.add_bundle('alpha', ['one'])
        core_rel = os.path.relpath(str(self.core), str(self.hub))
        places = {'state': self.layout.rel('state_dir'), 'ledger': self.layout.rel('ledger_dir') + '/links',
                  'hub': self.layout.rel('hub_handoff_dir'), 'core': core_rel + '/links'}
        target = self.target('claude_skills_dir')
        target.parent.mkdir(parents=True, exist_ok=True)
        from harness_paths import case_insensitive_fs
        insensitive = case_insensitive_fs(self.hub) and os.path.isdir(str(self.hub).swapcase())
        for name, rel in places.items():
            destination = self.hub / rel
            destination.mkdir(parents=True, exist_ok=True)
            links = {'relative': os.path.relpath(str(destination), str(target.parent))}
            if insensitive:
                links['case-variant'] = str(destination).swapcase()
            for kind, value in links.items():
                target.symlink_to(value, target_is_directory=True)
                try:
                    with self.subTest(place=name, link=kind):
                        before = snapshot(self.hub)
                        for args in ((), ('--dry-run',)):
                            proc = self.run_links(*args)
                            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
                            self.assertIn('예약 경로', proc.stderr)
                            self.assertNotIn('Traceback', proc.stderr)
                        self.assertEqual(snapshot(self.hub), before)
                        self.assertFalse(self.target('agents_skills_dir').exists())
                finally:
                    target.unlink()
        self.assert_home_empty()

    def test_core_link_folder_follows_allow_core_writes(self):
        # S5: the core is exempt only when the layout allows core writes (same rule as layout validation).
        for allow in ('no', 'yes'):
            hub = self.tmp / ('allow-' + allow)
            layout = lf.prepare_hub(hub, copy_core=True, mode='default')
            lf.write_override(hub, 'allow_core_writes=%s\n' % allow)
            core = lf.core_path(hub, mode='default')
            shutil.rmtree(core / 'skills', ignore_errors=True)
            write_skill(core / 'skills' / 'opener', 'opener')
            destination = core / 'links'
            destination.mkdir()
            target = hub / layout.rel('claude_skills_dir')
            target.parent.mkdir(parents=True, exist_ok=True)
            target.symlink_to(os.path.relpath(str(destination), str(target.parent)), target_is_directory=True)
            proc = self.run_links(core=core, hub=hub)
            with self.subTest(allow_core_writes=allow):
                if allow == 'yes':
                    self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
                    self.assertEqual(sorted(os.listdir(destination)), ['%s-opener' % CORE_BUNDLE])
                else:
                    self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
                    self.assertIn('예약 경로', proc.stderr)
                    self.assertEqual(os.listdir(destination), [])

    def test_only_dry_run_option_exists(self):
        self.add_bundle('alpha', ['one'])
        before = snapshot(self.hub)
        for args in (('--global',), ('--repo-only',), ('extra',), ('--dry-run', '--force')):
            proc = self.run_links(*args)
            self.assertEqual(proc.returncode, 2, args)
            self.assertEqual(proc.stdout, '')
        self.assertEqual(snapshot(self.hub), before)
        self.assert_home_empty()

    # --- 허브식 배치(marketplace.json) -----------------------------------
    def test_marketplace_json_layout_links_only_listed_plugins(self):
        root = self.skills_root()
        (root / '.claude-plugin').mkdir(parents=True)
        listed = root / 'plugins' / 'gamma'
        write_skill(listed / 'skills' / 'one', 'one')
        write_skill(listed / 'skills' / 'two', 'two')
        write_skill(root / 'unlisted' / 'skills' / 'x', 'x')
        manifest = {'name': 'synthetic', 'plugins': [
            {'name': 'gamma', 'source': './plugins/gamma'},
            {'name': 'missing', 'source': './plugins/missing'},
            {'name': 'broken'},
        ]}
        (root / '.claude-plugin' / 'marketplace.json').write_text(json.dumps(manifest), encoding='utf-8')
        self.ok()
        self.assertEqual(self.link_names('agents_skills_dir'),
                         ['gamma-one', 'gamma-two', CORE_BUNDLE + '-closer', CORE_BUNDLE + '-opener'])
        link = self.target('agents_skills_dir') / 'gamma-one'
        self.assertFalse(os.readlink(link).startswith('/'))
        self.assertEqual(os.path.realpath(link), os.path.realpath(listed / 'skills' / 'one'))

    def test_marketplace_plugin_name_with_slash_is_rejected(self):
        root = self.skills_root()
        (root / '.claude-plugin').mkdir(parents=True)
        write_skill(root / 'plugins' / 'gamma' / 'skills' / 'one', 'one')
        manifest = {'plugins': [{'name': '../escape', 'source': './plugins/gamma'}]}
        (root / '.claude-plugin' / 'marketplace.json').write_text(json.dumps(manifest), encoding='utf-8')
        proc = self.run_links()
        self.assertEqual(proc.returncode, 1)
        self.assertFalse(self.target('claude_skills_dir').exists())

    # --- 홈 폴더·진입 보호 ------------------------------------------------
    def test_home_stays_empty_across_every_mode(self):
        self.add_bundle('alpha', ['one'])
        self.ok('--dry-run')
        self.ok()
        self.ok()
        self.run_links('--global')
        self.assert_home_empty()
        source = (REPO / 'lib' / 'gen_skill_links.py').read_text(encoding='utf-8')
        for needle in ('expanduser', "'~/", '"~/', 'environ'):
            self.assertNotIn(needle, source)

    def test_entry_guard_runs_before_any_core_module_import(self):
        tree = ast.parse((REPO / 'bin' / 'gen-skill-links').read_text(encoding='utf-8'))
        guard_line = None
        first_core_import = None
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == 'ensure_runtime':
                guard_line = node.lineno
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or '']
                if any(n.split('.')[0] not in ('os', 'sys', 'entry_guard') for n in names):
                    first_core_import = min(first_core_import or node.lineno, node.lineno)
        self.assertIsNotNone(guard_line)
        self.assertIsNotNone(first_core_import)
        self.assertLess(guard_line, first_core_import)
        text = (REPO / 'bin' / 'gen-skill-links').read_text(encoding='utf-8')
        self.assertTrue(text.startswith('#!/usr/bin/env python3\n'))
        self.assertIn('sys.dont_write_bytecode = True', text)
        self.assertTrue(os.access(REPO / 'bin' / 'gen-skill-links', os.X_OK))

    def test_runs_under_the_layout_executor_when_the_interpreter_lacks_pyyaml(self):
        probe = subprocess.run([sys.executable, '-B', '-S', '-c', 'import yaml'], capture_output=True)
        if probe.returncode == 0:
            self.skipTest('-S 인터프리터도 PyYAML을 불러 보호 경로가 일어나지 않는다')
        self.add_bundle('alpha', ['one'])
        proc = self.run_links(flags=('-B', '-S'))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn('alpha-one', self.link_names('claude_skills_dir'))
        self.assert_home_empty()

    def test_no_executor_and_no_pyyaml_exits_70_with_one_line(self):
        probe = subprocess.run([sys.executable, '-B', '-S', '-c', 'import yaml'], capture_output=True)
        if probe.returncode == 0:
            self.skipTest('-S 인터프리터도 PyYAML을 불러 보호 경로가 일어나지 않는다')
        self.layout.path('executor').unlink()
        before = snapshot(self.hub)
        proc = self.run_links(flags=('-B', '-S'))
        self.assertEqual(proc.returncode, 70)
        self.assertEqual(proc.stderr.strip().count('\n'), 0)
        self.assertNotIn('Traceback', proc.stderr)
        self.assertEqual(snapshot(self.hub), before)


class StaticChecks(unittest.TestCase):
    def test_layout_literal_check_passes_on_generator_files(self):
        proc = subprocess.run([sys.executable, '-B', str(REPO / 'tools' / 'check_layout_literals.py'),
                               str(REPO / 'lib' / 'gen_skill_links.py'), str(REPO / 'bin' / 'gen-skill-links')],
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_handoff_templates_carry_no_personal_or_layout_literals(self):
        folder = REPO / 'templates' / 'project-handoff'
        names = sorted(p.name for p in folder.iterdir())
        self.assertEqual(names, ['AGENTS.md', 'CONTEXT.md', 'DECISIONS.md', 'SESSION_LOG.md'])
        legacy_core = '.ops-' + 'harness'
        for path in folder.iterdir():
            text = path.read_text(encoding='utf-8')
            for needle in ('/Users/', '/home/', legacy_core, 'config.yaml'):
                self.assertNotIn(needle, text, '%s: %s' % (path.name, needle))
        agents = (folder / 'AGENTS.md').read_text(encoding='utf-8')
        self.assertIn('<허브 루트>/AGENTS.md', agents)
        self.assertNotIn('존댓말', agents)
        self.assertIn('배치의 `config` 키', (folder / 'CONTEXT.md').read_text(encoding='utf-8'))


if __name__ == '__main__':
    unittest.main()

"""S1: OPS_HUB_ROOT spelled with another case or Unicode form than the disk reads the same hub.

The reserved check, deny translation and writer routing compare paths below the hub root. When the hub
root is written differently from the disk (Finder makes NFD names; a person types NFC or another case),
those comparisons must still see one hub, and unit links into reserved paths must stay blocked.
Runs only where the variant spelling reaches the same directory (case-insensitive file systems).
"""
import json
import os
import subprocess
import sys
import tempfile
import unicodedata
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import layout_fixture as lf  # noqa: E402  (also puts lib/ on sys.path)
import harness_layout as hl  # noqa: E402
from harness_paths import case_insensitive_fs  # noqa: E402

BASH = '/bin/bash'
CORE = 'engine-s'
RESERVED = 'handoff path is reserved'
NFC_NAME = unicodedata.normalize('NFC', '허브')
NFD_NAME = unicodedata.normalize('NFD', '허브')


def registry_text(projects, units):
    lines = ['meta:', '  version: 1', '  kinds: [project]', '  lifecycles: [active]',
             '  sensitivity_levels: [low, med, high]', '  default_deny: []', 'units:']
    for name in units:
        lines += ['  - name: %s' % name, '    primary_path: %s/%s' % (projects, name), '    purpose: synthetic',
                  '    kind: project', '    lifecycle: active', '    sensitivity: low',
                  '    handoff_docs: [CONTEXT.md]', '    do_not_read: []']
    return '\n'.join(lines) + '\n'


def env_for(root):
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1', GIT_CONFIG_GLOBAL='/dev/null', GIT_CONFIG_NOSYSTEM='1',
               OPS_HUB_ROOT=str(root))
    env.pop('OPS_ENTRY_REEXEC', None)
    return env


class HubSpellingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not os.access(BASH, os.X_OK):
            raise unittest.SkipTest('/bin/bash unavailable')

    def setUp(self):
        hl.clear_cache()
        self.tmp = tempfile.TemporaryDirectory(prefix='spelling-')
        self.base = Path(self.tmp.name).resolve()

    def tearDown(self):
        hl.clear_cache()
        self.tmp.cleanup()

    def make_hub(self, name):
        """A hub with the selected layout and a copied core; unit alpha plus unit links into reserved paths."""
        root = self.base / name
        layout = lf.prepare_hub(root, copy_core=True, core_name=CORE)
        projects = layout.rel('projects_dir')
        links = {'link-state': layout.rel('state_dir'), 'link-hub': layout.rel('hub_handoff_dir'), 'link-core': CORE}
        (root / projects / 'alpha').mkdir(parents=True)
        (root / projects / 'alpha' / 'CONTEXT.md').write_text('alpha context\n', encoding='utf-8')
        depth = os.path.relpath(str(root), str(root / projects))
        for link, target in links.items():
            (root / projects / link).symlink_to(Path(depth) / target, target_is_directory=True)
        lf.write_registry_text(root, registry_text(projects, ['alpha'] + sorted(links)))
        return root, layout, sorted(links)

    def variant_or_skip(self, root, variant):
        if not case_insensitive_fs(root.parent):
            self.skipTest('case-sensitive file system: the variant names another directory')
        try:
            same = os.path.samefile(str(root), str(variant))
        except OSError:
            same = False
        if not same:
            self.skipTest('variant spelling does not reach the hub on this file system')
        self.assertNotEqual(str(root), str(variant))
        return variant

    def ops(self, root, env_root, *args):
        proc = subprocess.run([BASH, str(root / CORE / 'bin' / hl.ENTRY_NAME)] + list(args), env=env_for(env_root),
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.stderr, '')
        return proc.returncode, json.loads(proc.stdout)

    def check_variant(self, root, variant, links):
        for env_root in (root, variant):
            with self.subTest(env_root=ascii(str(env_root.name))):
                code, value = self.ops(root, env_root, 'read', 'alpha', 'CONTEXT.md', '--json')
                self.assertEqual(code, 0, value)
                self.assertEqual(value['data']['content'], 'alpha context\n')
                code, value = self.ops(root, env_root, 'context', 'alpha', '--json')
                self.assertEqual(code, 0, value)
                code, value = self.ops(root, env_root, 'status', 'show', 'alpha', '--json')
                self.assertEqual(code, 0, value)
                for link in links:
                    for args in (('read', link, 'CONTEXT.md', '--json'), ('context', link, '--json')):
                        code, value = self.ops(root, env_root, *args)
                        self.assertEqual((code, value['error']['message']), (3, RESERVED), (link, args))

    def check_guard(self, root, variant, links):
        """In-process: validation, writer routing and deny translation below a variant root."""
        from ops_runtime_core import PolicyBlocked, PolicyGuard, load_hub_registry
        # In this process the core is the repository; the copied core stands in for it (found by inode).
        patcher = mock.patch.object(hl, 'core_dir', return_value=(root / CORE).resolve())
        patcher.start()
        self.addCleanup(patcher.stop)
        hl.clear_cache()
        self.assertEqual(hl.load_layout(variant).core_rel(), CORE)
        guard = PolicyGuard(variant, load_hub_registry(variant))
        real = guard.validate_path('alpha', 'CONTEXT.md')
        self.assertTrue(os.path.samefile(str(real), str(root / hl.load_layout(root).rel('projects_dir') / 'alpha' / 'CONTEXT.md')))
        projects = guard.layout().rel('projects_dir')
        for target in (variant / projects / 'alpha' / 'CONTEXT.md', root / projects / 'alpha' / 'CONTEXT.md'):
            self.assertEqual(guard.resolve_handoff_target(target, expected_unit='alpha').unit.name, 'alpha')
        for link in links:
            with self.assertRaises(PolicyBlocked) as caught:
                guard.validate_path(link, 'CONTEXT.md')
            self.assertEqual(str(caught.exception), RESERVED)

    def test_case_variant_root(self):
        root, _, links = self.make_hub('hubcase')
        variant = self.variant_or_skip(root, root.parent / 'HUBCASE')
        self.check_variant(root, variant, links)
        self.check_guard(root, variant, links)

    def test_unicode_form_variant_root(self):
        root, _, links = self.make_hub(NFD_NAME)
        names = os.listdir(str(self.base))
        if NFD_NAME not in names:
            self.skipTest('the file system does not keep NFD names')
        variant = self.variant_or_skip(root, self.base / NFC_NAME)
        self.check_variant(root, variant, links)
        self.check_guard(root, variant, links)

    def test_variant_parent_directory(self):
        # The variant spelling may sit above the hub as well (a parent folder typed differently).
        outer = self.base / 'Outer'
        outer.mkdir()
        hub_root, _, links = self.make_hub('Outer/hub')
        variant = self.variant_or_skip(hub_root, self.base / 'oUTER' / 'hub')
        self.check_variant(hub_root, variant, links)

    def test_variant_deny_alias_still_denies(self):
        # A deny rooted at a link alias protects its resolved destination under a variant root too.
        root, layout, _ = self.make_hub('hubdeny')
        variant = self.variant_or_skip(root, root.parent / 'HUBDENY')
        projects = layout.rel('projects_dir')
        (root / projects / 'beta').mkdir()
        (root / projects / 'beta' / 'CONTEXT.md').write_text('beta context\n', encoding='utf-8')
        (root / 'alias').symlink_to(Path(projects) / 'beta', target_is_directory=True)
        text = registry_text(projects, ['alpha', 'beta']).replace('default_deny: []', 'default_deny: [alias/**]')
        lf.write_registry_text(root, text)
        for env_root in (root, variant):
            with self.subTest(env_root=env_root.name):
                code, value = self.ops(root, env_root, 'read', 'beta', 'CONTEXT.md', '--json')
                self.assertEqual((code, value['error']['message']), (3, 'handoff path is denied'))
                code, value = self.ops(root, env_root, 'read', 'alpha', 'CONTEXT.md', '--json')
                self.assertEqual(code, 0, value)

if __name__ == '__main__':
    unittest.main()

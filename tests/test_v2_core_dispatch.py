"""v2 core acceptance: the all-command dispatcher vectors (AT-03/13, AT-05/14, AT-25), split from test_v2_core.

Each vector runs every one of the eight commands through bin/ops, so these three tests take most of the
time; they live in their own suite to keep each file within the per-file time budget.
"""
import hashlib
import sys
import unicodedata
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lib'))
import layout_fixture as lf  # noqa: E402
import test_v2_core as v2core  # noqa: E402  (module import: its own tests are not collected here)
from v2_fixture import registry_document, run_ops, unit, write_registry  # noqa: E402
from ops_runtime_core import (MAX_MANIFEST, MAX_PURPOSE_CHARS, MAX_REGISTRY_BYTES, MAX_RESTRICTION_CHARS,  # noqa: E402
    MAX_UNITS, RegistryInvalid, load_hub_registry)
import yaml  # noqa: E402

COMMAND_ARGS = v2core.COMMAND_ARGS


class CoreDispatchTests(v2core.CoreBase):
    def test_AT03_AT13_closed_yaml_all_eight_commands_no_write(self):
        valid = registry_document([unit()])
        base = yaml.safe_dump(valid, sort_keys=False)
        mutations = [base.replace('sensitivity: low', 'sensitivty: low'), base + '\nextra: 1\n', base.replace('version: 1', 'version: 1\n  version: 1'), base.replace('units:', 'units: &anchor'), base.replace('units:', 'units: !!seq'), base + '\n---\n{}\n', 'meta: {}\nunits: *missing\n', '[]', 'meta: {}', base.replace('purpose: synthetic routing fixture','purpose: yes'), base.replace('purpose: synthetic routing fixture','purpose: y'), base.replace('purpose: synthetic routing fixture','purpose: 1e3'), base.replace('purpose: synthetic routing fixture','purpose: 2031-10-30')]
        for index, raw in enumerate(mutations):
            self.registry_path.write_text(raw)
            for args in COMMAND_ARGS:
                with self.subTest(mutation=index, command=args[0]):
                    before = {p.relative_to(self.root):p.read_bytes() for p in self.root.rglob('*') if p.is_file()}
                    result = self.assert_error(args, 'E_REGISTRY_INVALID', 4)
                    self.assertEqual(result['registry_revision'], 'sha256:' + hashlib.sha256(raw.encode()).hexdigest())
                    after = {p.relative_to(self.root):p.read_bytes() for p in self.root.rglob('*') if p.is_file()}
                    self.assertEqual(before, after)

    def test_AT05_AT14_bad_paths_and_normalized_duplicates(self):
        malformed = ('.', './', '/abs', '../x', 'a/../b', './a', 'a//b', 'a/', 'a\\b', 'C:/a', '~home', 'a/./b')
        # Reserved layout paths (core, state, registry, config, hub handoff directory, .ops-layout), their
        # ancestors, a child and a case variant: every one is rejected at registration.
        reserved = lf.reserved_samples(self.layout)
        self.assertTrue(reserved)
        for path in malformed + reserved:
            with self.subTest(path=path):
                write_registry(self.root, [unit(primary_path=path)])
                with self.assertRaises(RegistryInvalid):
                    load_hub_registry(self.root)
        # All eight commands for every malformed path and every reserved path itself; the remaining
        # reserved samples (ancestors, children, case variants) through the dispatcher's bootstrap.
        full = malformed + tuple(self.layout.reserved_paths())
        for path in full:
            with self.subTest(path=path, dispatch='all'):
                write_registry(self.root, [unit(primary_path=path)])
                for args in COMMAND_ARGS:
                    self.assert_error(args, 'E_REGISTRY_INVALID', 4)
        for path in reserved:
            if path in full:
                continue
            with self.subTest(path=path, dispatch='bootstrap'):
                write_registry(self.root, [unit(primary_path=path)])
                self.assert_error(('bootstrap', '--json'), 'E_REGISTRY_INVALID', 4)
        for field in ('name','primary_path'):
            for left,right in (('alpha','ALPHA'), ('café',unicodedata.normalize('NFD','café'))):
                units = [unit('one'),unit('two')]
                units[0][field], units[1][field] = left,right
                write_registry(self.root, units)
                with self.assertRaises(RegistryInvalid):
                    self.load()

    def test_AT25_load_bounds_priority_and_all_commands(self):
        variants = [('purpose',MAX_PURPOSE_CHARS),('restrictions',MAX_RESTRICTION_CHARS),('handoff_docs',MAX_MANIFEST),('units',MAX_UNITS)]
        for field,limit in variants:
            for delta in (0,1):
                u=unit()
                if field=='purpose': u[field]='x'*(limit+delta)
                if field=='restrictions': u[field]=['x'*(limit+delta)]
                if field=='handoff_docs': u[field]=['doc%d.md'%i for i in range(limit+delta)]
                units=[unit('u%d'%i,handoff_docs=[]) for i in range(limit+delta)] if field=='units' else [u]
                write_registry(self.root,units)
                with self.subTest(field=field,delta=delta):
                    if delta:
                        for args in COMMAND_ARGS: self.assert_error(args,'E_BOUNDS_EXCEEDED',5)
                    else:
                        self.assertEqual(len(self.load().units),len(units))
                        for args in COMMAND_ARGS:
                            r=run_ops(self.root,*args)
                            self.assertNotEqual(r.returncode,5,r.stdout+r.stderr)
        write_registry(self.root,[unit()])
        raw=self.registry_path.read_bytes()
        self.registry_path.write_bytes(raw+b'#'+b'x'*(MAX_REGISTRY_BYTES-len(raw)-1))
        self.load()
        self.registry_path.write_bytes(self.registry_path.read_bytes()+b'x')
        for args in COMMAND_ARGS: self.assert_error(args,'E_BOUNDS_EXCEEDED',5)
        # Schema errors outrank semantic bounds across the whole registry.
        write_registry(self.root,[unit(purpose='x'*(MAX_PURPOSE_CHARS+1)),unit('bad',needs_review='yes')])
        self.assert_error(('bootstrap','--json'),'E_REGISTRY_INVALID',4)


# Actual unittest outcomes are attached by harness_verify, never inferred from names.
CoreDispatchTests.test_AT03_AT13_closed_yaml_all_eight_commands_no_write.at_cases = [(at,cmd[0]) for at in ('AT-03','AT-13') for cmd in COMMAND_ARGS]
CoreDispatchTests.test_AT05_AT14_bad_paths_and_normalized_duplicates.at_cases = [(at,cmd[0]) for at in ('AT-05','AT-14') for cmd in COMMAND_ARGS]
CoreDispatchTests.test_AT25_load_bounds_priority_and_all_commands.at_cases = [('AT-25',cmd[0]) for cmd in COMMAND_ARGS]

if __name__ == '__main__':
    unittest.main(verbosity=2)

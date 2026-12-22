"""core_check: a missing, empty or broken part of the core is a problem, and `ops doctor` says so."""
import json
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'lib'))
import core_check  # noqa: E402
from plugin_support import PluginCase  # noqa: E402
from v2_fixture import run_ops  # noqa: E402


class CoreListTests(unittest.TestCase):
    def test_lists_name_what_the_core_ships(self):
        files = lambda folder, pattern='*': sorted(p.name for p in (REPO / folder).glob(pattern) if p.is_file())
        self.assertEqual(list(core_check.TOOLS), files('bin'))
        self.assertEqual([name + '.py' for name in core_check.MODULES], files('lib', '*.py'))
        self.assertEqual(list(core_check.SHELL_PARTS), files('lib', '*.sh'))
        self.assertEqual(list(core_check.SKILLS), sorted(p.parent.name for p in (REPO / 'skills').glob('*/SKILL.md')))
        for path in core_check.DATA:
            self.assertTrue((REPO / path).is_file(), path)

    def test_this_core_is_whole(self):
        self.assertEqual(core_check.problems(), [])


class BrokenCoreTests(PluginCase):
    def core_item(self, core):
        """doctor's core item, from the hub whose core is broken; it never fails to answer."""
        done = run_ops(core.parent, 'doctor', '--json', source=core)
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        item, = (r for r in json.loads(done.stdout)['data']['results'] if r['id'] == 'core')
        self.assertEqual(item['status'], 'fail', item)
        return item['reason']

    def broken(self, core, path, body, expected):
        """Replace (or with None remove) one file, ask doctor, put it back."""
        path = core / path
        kept, mode = path.read_bytes(), path.stat().st_mode
        path.unlink()
        if body is not None:
            path.write_bytes(body)
            path.chmod(mode)
        try:
            with self.subTest(path=path.name, body=body):
                self.assertIn(expected, self.core_item(core))
        finally:
            path.write_bytes(kept)
            path.chmod(mode)

    def test_doctor_reports_a_broken_core(self):
        _, core = self.second_hub()
        shutil.copy(str(REPO / 'requirements.txt'), str(core / 'requirements.txt'))
        done = run_ops(core.parent, 'doctor', '--json', source=core)
        found = {r['id']: r['status'] for r in json.loads(done.stdout)['data']['results']}
        self.assertEqual(found['core'], 'pass', done.stdout)
        for path, body, expected in (
                ('bin/sm-brief', None, 'missing: bin/sm-brief'),
                ('bin/init', b'', 'bin/init (empty)'),
                ('bin/sm-read', b'#!/usr/bin/env python3\ndef (\n', 'bin/sm-read (syntax)'),
                ('bin/sm-session-start', b'#!/bin/bash\nif\n', 'bin/sm-session-start (syntax)'),
                ('lib/context_sections.py', b'', 'lib/context_sections.py (empty)'),
                ('lib/context_sections.py', b'# cut\n', 'needs context_sections.'),
                ('lib/portfolio_status.py', b'x = 1\n', 'no run for ops status'),
                ('lib/scan_registry.py', b'import nothing_like_this\n', 'lib/scan_registry.py (ModuleNotFoundError)'),
                ('lib/core_check.py', None, 'did not finish'),
                ('skills/closer/SKILL.md', None, 'missing: skills/closer/SKILL.md'),
                # Without these Python cannot answer, so bin/ops does.
                ('lib/hub_doctor.py', None, 'did not answer'),
                ('lib/hub_doctor.py', b'raise SystemExit(0)\n', 'did not answer'),
                ('lib/ops_runtime_core.py', b'', 'did not answer'),
                ('lib/ops_runtime_cli.py', None, 'unavailable'),
                ('lib/find-python.sh', b'', 'unavailable'),
                ('lib/layout.sh', b'if\n', 'unavailable'),
                ('lib/layout.defaults', None, 'unavailable')):
            self.broken(core, path, body, expected)
        os.chmod(str(core / 'bin' / 'sm-read'), 0o644)
        self.assertIn('bin/sm-read (not an executable script)', self.core_item(core))

    def test_every_session_tool_gone(self):
        _, core = self.second_hub()
        for path in list((core / 'bin').glob('sm-*')) + [core / 'bin' / 'init', core / 'bin' / 'gen-skill-links']:
            path.unlink()
        reason = self.core_item(core)
        self.assertIn('bin/sm-brief', reason)
        self.assertIn('bin/init', reason)

    def test_check_writes_nothing_and_runs_no_tool(self):
        _, core = self.second_hub()
        (core / 'bin' / 'sm-read').write_text('#!/usr/bin/env python3\nopen(%r, "w")\n' % str(self.temp / 'ran'))
        before = sorted((str(p), p.lstat().st_mtime_ns) for p in core.rglob('*'))
        subprocess.run([sys.executable, '-B', str(core / 'lib' / 'core_check.py')], capture_output=True, check=True)
        self.assertEqual(sorted((str(p), p.lstat().st_mtime_ns) for p in core.rglob('*')), before)
        self.assertFalse((self.temp / 'ran').exists())


if __name__ == '__main__':
    unittest.main()

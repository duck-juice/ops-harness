"""Child fixtures must never discover a live hub or an implicit platform."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import yaml
from v2_fixture import create_hub, unit, child_env, core_path, hub_layout

ROOT = Path(__file__).resolve().parents[1]


class HarnessIsolation(unittest.TestCase):
    def test_platform_default_off_never_calls_hostile_sentinel(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = create_hub(Path(tmp) / 'hub', [unit()], copy_code=True)
            (root / 'alpha').mkdir()
            sentinel = Path(tmp) / 'tools'
            sentinel.mkdir()
            marker = Path(tmp) / 'called'
            observer = sentinel / 'synthetic-observer'
            observer.write_text('#!/bin/sh\nprintf called > "' + str(marker) + '"\nexit 91\n')
            observer.chmod(0o700)
            # The observer is configured, but the registry never opts in (meta.observe_platform is absent).
            hub_layout(root).path('config').write_text(yaml.safe_dump({'version': 1, 'observe': {'platform_command': [observer.name]}}))
            env = child_env(root, {'PATH': str(sentinel) + os.pathsep + os.environ['PATH']})
            for command in ['scan', 'status', 'gen-deny']:
                with self.subTest(command=command):
                    result = subprocess.run(['bash', str(core_path(root) / 'bin/ops'), command, '--json'],
                                            capture_output=True, text=True, env=env)
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertFalse(marker.exists())

    def test_fixture_root_guard_rejects_missing_relative_real_hub(self):
        sys.path.insert(0, str(ROOT / 'lib'))
        from harness_verify import fixture_guard
        from ops_runtime_core import RuntimeFailure
        for path in [None, 'relative', '/nonexistent/hub', '/tmp']:
            with self.subTest(path=path), self.assertRaises(RuntimeFailure):
                fixture_guard(path)
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(fixture_guard(tmp), Path(tmp).resolve())


if __name__ == '__main__':
    unittest.main()

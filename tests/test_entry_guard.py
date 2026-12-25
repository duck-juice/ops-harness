"""진입 실행기 보호(entry_guard) 시험: PyYAML이 없는 인터프리터에서 배치 실행기로 한 번만 다시 실행한다."""
import ast
import json
import os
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
import harness_layout as hl  # noqa: E402
import entry_guard  # noqa: E402

FAILURE = entry_guard.FAILURE + '\n'
PROBE = '''import json, os, sys
sys.dont_write_bytecode = True
sys.path.insert(0, {lib!r})
import entry_guard
entry_guard.ensure_runtime(__file__)
import yaml
print(json.dumps({{"no_site": sys.flags.no_site, "no_bytecode": sys.flags.dont_write_bytecode,
                  "argv": sys.argv[1:], "marker": os.environ.get("OPS_ENTRY_REEXEC")}}))
'''


def _imports(path, top_level=False):
    tree = ast.parse(Path(path).read_text(encoding='utf-8'))
    names = set()
    for node in (tree.body if top_level else ast.walk(tree)):
        if isinstance(node, ast.Import):
            names.update(a.name.split('.')[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            names.add((node.module or '').split('.')[0])
    return names


def _python_ok(*flags):
    proc = subprocess.run([sys.executable, '-B'] + list(flags) + ['-c', 'import yaml'], capture_output=True, timeout=30)
    return proc.returncode == 0


class EntryGuardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not _python_ok():
            raise unittest.SkipTest('executor interpreter cannot import yaml')
        if _python_ok('-S'):
            raise unittest.SkipTest('yaml importable without site; cannot simulate a bare interpreter')

    def setUp(self):
        hl.clear_cache()
        self.tmp = tempfile.TemporaryDirectory(prefix='entry-guard-')
        self.base = Path(self.tmp.name).resolve()
        self.root = self.base / 'hub'
        self.layout = lf.prepare_hub(self.root)
        self.executor = self.layout.path('executor')
        self.script = self.root / 'probe.py'
        self.script.write_text(PROBE.format(lib=str(lf.LIB)), encoding='utf-8')
        self.counter = self.base / 'count.log'

    def tearDown(self):
        hl.clear_cache()
        self.tmp.cleanup()

    def env(self, **extra):
        env = dict(os.environ, OPS_HUB_ROOT=str(self.root), PYTHONDONTWRITEBYTECODE='1')
        env.pop('OPS_ENTRY_REEXEC', None)
        env.update(extra)
        return env

    def run_probe(self, *args, flags=('-S',), env=None, script=None):
        argv = [sys.executable] + list(flags) + [str(script or self.script)] + list(args)
        return subprocess.run(argv, env=env or self.env(), capture_output=True, text=True, timeout=60)

    def assert_unavailable(self, proc):
        self.assertEqual(proc.returncode, 70, proc.stderr)
        self.assertEqual(proc.stderr, FAILURE)
        self.assertEqual(proc.stdout, '')
        self.assertNotIn('Traceback', proc.stderr)

    def wrapper(self, extra_flags='-S'):
        """An executor that logs each start and runs the interpreter (without yaml when -S)."""
        path = self.base / 'wrapped-python'
        path.write_text('#!/bin/sh\nprintf "start\\n" >> "%s"\nexec "%s" %s "$@"\n' % (self.counter, sys.executable, extra_flags))
        path.chmod(0o755)
        return path

    def starts(self):
        return len(self.counter.read_text().splitlines()) if self.counter.exists() else 0

    def test_ready_interpreter_returns_without_reexec(self):
        proc = self.run_probe('x', flags=('-B',), env=self.env(OPS_ENTRY_REEXEC='1'))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(data['no_site'], 0)
        self.assertEqual(data['argv'], ['x'])
        # A ready interpreter clears the marker so its children get their own allowance.
        self.assertIsNone(data['marker'])

    def test_bare_interpreter_reexecs_layout_executor(self):
        args = ['a b', '--flag', 'ü', '']
        proc = self.run_probe(*args)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(data['no_site'], 0)          # re-run without -S
        self.assertEqual(data['no_bytecode'], 1)      # re-run with -B
        self.assertEqual(data['argv'], args)
        self.assertIsNone(data['marker'])
        self.assertEqual(proc.stderr, '')
        self.assertEqual(list(self.root.rglob('__pycache__')), [])

    def test_executor_comes_from_the_layout(self):
        self.executor.write_text(str(self.wrapper(extra_flags='')) + '\n')
        proc = self.run_probe()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.starts(), 1)
        self.assertEqual(json.loads(proc.stdout)['no_site'], 0)

    def test_relative_executor_line_is_hub_relative(self):
        # A wrapper script, not a symlink or copy: a venv interpreter reached through a link loses its venv.
        wrapper = self.root / 'py-wrapper'
        wrapper.write_text('#!/bin/sh\nexec "%s" "$@"\n' % sys.executable)
        wrapper.chmod(0o755)
        self.executor.write_text('py-wrapper\n')
        proc = self.run_probe()
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_hub_root_from_script_location(self):
        core_bin = self.root / 'engine' / 'bin'
        core_bin.mkdir(parents=True)
        script = core_bin / 'probe-tool'
        script.write_text(PROBE.format(lib=str(lf.LIB)), encoding='utf-8')
        env = self.env()
        env.pop('OPS_HUB_ROOT')
        proc = self.run_probe(script=script, env=env)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.executor.unlink()
        self.assert_unavailable(self.run_probe(script=script, env=env))

    def test_missing_executor_exits_70_with_one_line(self):
        self.executor.unlink()
        self.assert_unavailable(self.run_probe('a'))

    def test_invalid_executor_files_exit_70(self):
        target = self.base / 'outside-target'
        target.write_text(sys.executable + '\n')
        plain = self.base / 'not-executable'
        plain.write_text('#!/bin/sh\n')
        plain.chmod(0o644)
        cases = {
            'empty': b'',
            'blank': b'\n',
            'two-lines': (sys.executable + '\n' + sys.executable + '\n').encode(),
            'extra-blank-line': (sys.executable + '\n\n').encode(),
            'cr': (sys.executable + '\r\n').encode(),
            'nul': (sys.executable + '\x00\n').encode(),
            'missing-target': str(self.base / 'no-python').encode() + b'\n',
            'not-executable': str(plain).encode() + b'\n',
            'directory': str(self.base).encode() + b'\n',
        }
        for name, data in cases.items():
            with self.subTest(case=name):
                self.executor.write_bytes(data)
                self.assert_unavailable(self.run_probe())
        self.executor.unlink()
        self.executor.symlink_to(target)
        self.assert_unavailable(self.run_probe())
        self.executor.unlink()
        os.link(target, self.executor)
        self.assert_unavailable(self.run_probe())

    def test_symlinked_executor_parent_exits_70(self):
        real = self.base / 'real-exec-dir'
        real.mkdir()
        (real / 'executor').write_text(sys.executable + '\n')
        parent = self.executor.parent
        self.executor.unlink()
        if parent == self.layout.path('state_dir'):
            moved = self.base / 'moved-state'
            parent.rename(moved)
            parent.symlink_to(real)
        else:
            parent.rmdir()
            parent.symlink_to(real)
        self.assert_unavailable(self.run_probe())

    def old_site(self, first_start_only):
        """A sitecustomize that makes the interpreter report Python 3.8 (PyYAML still imports); with
        first_start_only, a re-executed start (the guard's marker set) reports its real version."""
        site = self.base / ('old-site-first' if first_start_only else 'old-site-all')
        site.mkdir()
        guard = 'if os.environ.get("OPS_ENTRY_REEXEC") != "1":\n    ' if first_start_only else ''
        (site / 'sitecustomize.py').write_text('import os, sys\n' + guard + 'sys.version_info = (3, 8, 18, "final", 0)\n')
        return site

    def test_interpreter_below_the_floor_reexecs_even_with_yaml(self):
        self.executor.write_text(str(self.wrapper('')) + '\n')
        proc = self.run_probe('x', flags=('-B',), env=self.env(PYTHONPATH=str(self.old_site(True))))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.starts(), 1)
        data = json.loads(proc.stdout)
        self.assertEqual(data['argv'], ['x'])
        self.assertIsNone(data['marker'])
        # An executor below the floor as well: one re-exec, then 70.
        self.counter.unlink()
        self.assert_unavailable(self.run_probe(flags=('-B',), env=self.env(PYTHONPATH=str(self.old_site(False)))))
        self.assertEqual(self.starts(), 1)

    def test_reexec_happens_at_most_once(self):
        self.executor.write_text(str(self.wrapper('-S')) + '\n')
        self.assert_unavailable(self.run_probe())
        self.assertEqual(self.starts(), 1)

    def test_preset_marker_blocks_reexec(self):
        self.executor.write_text(str(self.wrapper('')) + '\n')
        self.assert_unavailable(self.run_probe(env=self.env(OPS_ENTRY_REEXEC='1')))
        self.assertEqual(self.starts(), 0)

    def test_invalid_layout_or_root_exits_70(self):
        lf.write_override(self.root, 'bogus=x\n')
        self.assert_unavailable(self.run_probe())
        (self.root / hl.OVERRIDE_NAME).unlink()
        self.assert_unavailable(self.run_probe(env=self.env(OPS_HUB_ROOT='relative/hub')))

    def test_guard_imports_only_stdlib_and_layout(self):
        stdlib = {'errno', 'os', 'stat', 'sys', 're', 'types', 'dataclasses', 'pathlib', 'typing', 'unicodedata'}
        self.assertEqual(_imports(lf.LIB / 'entry_guard.py', top_level=True) - stdlib, {'harness_layout'})
        # The only other import is the PyYAML probe inside the guard.
        self.assertEqual(_imports(lf.LIB / 'entry_guard.py') - stdlib, {'harness_layout', 'yaml'})
        self.assertEqual(_imports(lf.LIB / 'harness_layout.py') - stdlib, {'harness_paths'})
        self.assertEqual(_imports(lf.LIB / 'harness_paths.py') - stdlib, set())
        proc = subprocess.run([sys.executable, '-B', '-S', '-c', 'import sys; sys.path.insert(0, sys.argv[1]); import entry_guard',
                               str(lf.LIB)], capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)


if __name__ == '__main__':
    unittest.main()

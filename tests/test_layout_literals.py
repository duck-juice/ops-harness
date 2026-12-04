"""Static layout checks over the whole core: no default directory literal and no loader without reserved.

tools/check_layout_literals.py builds its patterns from lib/layout.defaults; this suite runs it over every
file under lib/ and bin/ (its default targets) and expects zero findings.
"""
import ast
import re
import subprocess
import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parents[1]
TOOL = REPO / 'tools' / 'check_layout_literals.py'
LOADER = 'StrictRegistryLoader'


def core_files():
    for name in ('lib', 'bin'):
        for path in sorted((REPO / name).rglob('*')):
            if path.is_file() and '__pycache__' not in path.parts and path.suffix != '.pyc':
                yield path


def python_sources():
    """Every .py file and every Python bin script of the core (tests and tools included)."""
    for name in ('lib', 'bin', 'tests', 'tools'):
        base = REPO / name
        if not base.is_dir():
            continue
        for path in sorted(base.rglob('*')):
            if not path.is_file() or '__pycache__' in path.parts or path.suffix == '.pyc':
                continue
            if path.suffix == '.py':
                yield path
            elif path.suffix == '':
                first = path.read_bytes().split(b'\n', 1)[0]
                if first.startswith(b'#!') and b'python' in first:
                    yield path


class LayoutLiteralTests(unittest.TestCase):
    def test_lib_and_bin_have_no_layout_literals(self):
        self.assertTrue(TOOL.is_file(), 'tools/check_layout_literals.py is part of the core')
        done = subprocess.run([sys.executable, '-B', str(TOOL)], capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(done.stdout, '')

    def test_tool_actually_scans_lib_and_bin(self):
        # A seeded literal in a temporary copy must be found, so a clean run above is not an empty scan.
        import tempfile
        import shutil
        with tempfile.TemporaryDirectory(prefix='literal-check-') as directory:
            copy = Path(directory) / 'core'
            for name in ('lib', 'bin', 'tools'):
                shutil.copytree(REPO / name, copy / name, ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
            sys.path.insert(0, str(REPO / 'lib'))
            try:
                import harness_layout
                registry = harness_layout.default_values()['registry']
            finally:
                sys.path.remove(str(REPO / 'lib'))
            (copy / 'lib' / 'seeded.py').write_text(
                'from pathlib import Path\nroot = Path(".")\nvalue = root / %r\nloader = %s(value)\n' % (registry, LOADER),
                encoding='utf-8')
            done = subprocess.run([sys.executable, '-B', str(copy / 'tools' / 'check_layout_literals.py')],
                                  capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn('seeded.py:3: default-literal', done.stdout)
        self.assertIn('seeded.py:4: loader-without-reserved', done.stdout)

    def test_empty_reserved_literals_are_findings(self):
        # S4: reserved=() and friends pass the keyword check but open the closed default.
        import tempfile
        empty = ('()', '( )', '[]', '{}', 'set()', 'tuple()', 'frozenset()', 'list()', 'dict()', 'set( )')
        lines = ['x%d = %s(path, reserved=%s)' % (n, LOADER, form) for n, form in enumerate(empty)]
        lines += ['y = validate_registry(source, reserved = ())',
                  'z = %s(path,\n    reserved=[\n    ])' % LOADER]
        fine = ['ok1 = %s(path, reserved=layout.reserved_paths())' % LOADER,
                "ok2 = %s(path, reserved=('state',))" % LOADER,
                'ok3 = validate_registry(source, reserved=set(items))',
                'ok4 = reserved == ()',
                'def ok5(reserved=None):', '    pass']
        with tempfile.TemporaryDirectory(prefix='literal-empty-') as directory:
            seeded = Path(directory) / 'seeded.py'
            seeded.write_text('\n'.join(lines + fine) + '\n', encoding='utf-8')
            done = subprocess.run([sys.executable, '-B', str(TOOL), str(seeded)], capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        found = [line for line in done.stdout.splitlines() if ': empty-reserved: ' in line]
        self.assertEqual(len(found), len(empty) + 2, done.stdout)
        flagged = {int(line.split(':')[-3]) for line in found}
        # The multi-line call is reported at the line holding 'reserved='.
        self.assertEqual(flagged, set(range(1, len(empty) + 2)) | {len(empty) + 3}, done.stdout)
        # Non-empty sets, comparisons and None defaults are not findings of any rule.
        self.assertEqual(len(done.stdout.splitlines()), len(found), done.stdout)

    def test_every_registry_loader_call_passes_reserved(self):
        calls = 0
        for path in core_files():
            try:
                text = path.read_text(encoding='utf-8')
            except UnicodeDecodeError:
                continue
            for match in re.finditer(r'\b' + LOADER + r'\s*\(', text):
                line_start = text.rfind('\n', 0, match.start()) + 1
                if re.match(r'\s*class\s', text[line_start:match.start()]):
                    continue
                depth, index = 0, match.end() - 1
                while index < len(text):
                    depth += {'(': 1, ')': -1}.get(text[index], 0)
                    if depth == 0:
                        break
                    index += 1
                calls += 1
                self.assertRegex(text[match.end():index], r'\breserved\s*=', '%s:%d' % (path.relative_to(REPO), text.count('\n', 0, match.start()) + 1))
        self.assertGreater(calls, 0)

    def test_sources_parse_as_python_3_9(self):
        files = list(python_sources())
        self.assertGreater(len(files), 40)
        for path in files:
            with self.subTest(path=str(path.relative_to(REPO))):
                ast.parse(path.read_text(encoding='utf-8'), filename=str(path), feature_version=(3, 9))


if __name__ == '__main__':
    unittest.main()

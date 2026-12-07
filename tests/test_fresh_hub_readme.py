"""README install block on an empty hub (FIXES C3).

The bash block under the README's install section runs as written with HOME set to a temporary directory,
in both languages (README.ko.md is the source, README.md its translation).
Only two lines are replaced: `git clone` becomes a copy of this core, and the PyYAML `pip install` becomes a
.pth file pointing at the PyYAML this test interpreter already imports (no network). The block's last four
commands (bootstrap, scan --log, self-check, verify --env-contract) must all exit 0.
"""
import hashlib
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
REPO = Path(__file__).resolve().parents[1]
README = REPO / 'README.md'
READMES = ((README, '## Install (manual)'), (REPO / 'README.ko.md', '## 설치(수동)'))
CLONE = re.compile(r'^git clone \S+ core$')
PIP = re.compile(r'^state/venv/bin/python -m pip install -r core/requirements\.txt$')
FIRST_COMMANDS = ('./ops bootstrap --json', './ops scan --log', './ops self-check', './ops verify --env-contract')
IGNORED = shutil.ignore_patterns('.git', '__pycache__', '*.pyc', '.DS_Store')


def install_block(text, section):
    start = text.index(section)
    fence = text.index('```bash\n', start) + len('```bash\n')
    return text[fence:text.index('\n```', fence)] + '\n'


def tree_digest(root):
    digest = hashlib.sha256()
    for path in sorted(Path(root).rglob('*')):
        relative = path.relative_to(root).as_posix()
        if path.is_symlink():
            digest.update(('L %s %s\n' % (relative, os.readlink(path))).encode('utf-8'))
        elif path.is_file():
            digest.update(('F %s %s\n' % (relative, hashlib.sha256(path.read_bytes()).hexdigest())).encode('utf-8'))
    return digest.hexdigest()


def pyyaml_directory():
    import yaml
    return str(Path(yaml.__file__).resolve().parents[1])


@unittest.skipUnless(README.is_file(), 'README.md is not part of this copy')
class FreshHubReadmeTests(unittest.TestCase):
    def test_readme_block_is_the_documented_sequence(self):
        for readme, section in READMES:
            with self.subTest(readme=readme.name):
                block = install_block(readme.read_text(encoding='utf-8'), section)
                lines = [line.strip() for line in block.splitlines() if line.strip() and not line.strip().startswith('#')]
                self.assertEqual(sum(bool(CLONE.match(line)) for line in lines), 1)
                self.assertEqual(sum(bool(PIP.match(line)) for line in lines), 1)
                self.assertEqual(lines[-4:], list(FIRST_COMMANDS))
                for needed in ('python3 -m venv state/venv', 'core/templates/registry.example.yaml',
                               'core/templates/hub/AGENTS.md', 'ln -s AGENTS.md CLAUDE.md'):
                    self.assertIn(needed, block)

    def test_readme_install_block_on_an_empty_hub(self):
        self.install_on_an_empty_hub(*READMES[0])

    def test_korean_readme_install_block_on_an_empty_hub(self):
        self.install_on_an_empty_hub(*READMES[1])

    def install_on_an_empty_hub(self, readme, section):
        block = install_block(readme.read_text(encoding='utf-8'), section)
        with tempfile.TemporaryDirectory(prefix='ops-readme-') as directory:
            base = Path(directory)
            home, source, tools = base / 'home', base / 'core-source', base / 'bin'
            home.mkdir()
            tools.mkdir()
            shutil.copytree(REPO, source, symlinks=True, ignore=IGNORED)
            source_digest = tree_digest(source)
            # `python3` in the block is this test's interpreter.
            (tools / 'python3').symlink_to(sys.executable)
            replaced = []
            for line in block.splitlines():
                if CLONE.match(line.strip()):
                    replaced.append('cp -R "$OPS_TEST_CORE_SOURCE" core')
                elif PIP.match(line.strip()):
                    replaced.append('for site in state/venv/lib/python*/site-packages; do '
                                    'printf \'%s\\n\' "$OPS_TEST_PYYAML" > "$site/ops-test-pyyaml.pth"; done')
                else:
                    replaced.append(line)
            script = 'set -euo pipefail\n' + '\n'.join(replaced) + '\n'
            env = {
                'HOME': str(home), 'PATH': str(tools) + os.pathsep + '/usr/bin:/bin', 'LANG': 'C.UTF-8',
                'TMPDIR': str(base), 'GIT_CONFIG_GLOBAL': '/dev/null', 'GIT_CONFIG_NOSYSTEM': '1',
                'OPS_TEST_CORE_SOURCE': str(source), 'OPS_TEST_PYYAML': pyyaml_directory(),
            }
            done = subprocess.run(['/bin/bash', '-c', script], cwd=str(base), env=env, stdin=subprocess.DEVNULL,
                                  capture_output=True, text=True, timeout=110)
            self.assertEqual(done.returncode, 0, done.stdout[-4000:] + done.stderr[-4000:])
            outputs = [json.loads(line) for line in done.stdout.splitlines() if line.startswith('{')]
            self.assertEqual([value['command'] for value in outputs], ['bootstrap', 'scan', 'self-check', 'verify'])
            for value in outputs:
                self.assertNotIn('error', value, value)
            self.assertEqual([u['name'] for u in outputs[0]['data']['units']], ['alpha'])
            self.assertEqual([c for c in outputs[2]['data']['checks'] if c['level'] == 'fail'], [])
            self.assertEqual({r['id']: r['status'] for r in outputs[3]['data']['results']}, {'AT-31': 'pass', 'AT-32': 'pass'})
            hub = home / 'ops-harness'
            # The pointer is a relative symlink to the policy, so both names carry the same bytes.
            pointer = hub / 'CLAUDE.md'
            self.assertTrue(pointer.is_symlink())
            self.assertEqual(os.readlink(pointer), 'AGENTS.md')
            self.assertEqual(pointer.read_bytes(), (hub / 'AGENTS.md').read_bytes())
            self.assertEqual(outputs[1]['data']['root_stray'], [])
            # The executor is the venv; its yaml comes only from the replaced PyYAML step.
            python = str(hub / 'state/venv/bin/python')
            probe = 'import yaml, sys; sys.stdout.write(yaml.__file__)'
            found = subprocess.run([python, '-c', probe], env=env, capture_output=True, text=True)
            self.assertEqual(found.returncode, 0, found.stderr)
            self.assertTrue(found.stdout.startswith(pyyaml_directory() + os.sep), found.stdout)
            pth = list((hub / 'state/venv/lib').glob('python*/site-packages/ops-test-pyyaml.pth'))
            self.assertEqual(len(pth), 1)
            moved = pth[0].with_suffix('.off')
            pth[0].rename(moved)
            try:
                self.assertNotEqual(subprocess.run([python, '-c', 'import yaml'], env=env, capture_output=True).returncode, 0)
            finally:
                moved.rename(pth[0])
            # The core is untouched (no bytecode, no state).
            self.assertEqual(tree_digest(hub / 'core'), source_digest)
            self.assertEqual([p for p in (hub / 'core').rglob('*') if p.name == '__pycache__' or p.suffix == '.pyc'], [])
            # HOME holds the hub and, at most, the interpreter's own standard-library bytecode cache
            # (the macOS system Python keeps it under Library/Caches when `python3 -m venv` runs).
            self.assertIn('ops-harness', [p.name for p in home.iterdir()])
            for path in home.rglob('*'):
                relative = path.relative_to(home).as_posix()
                if relative.split('/')[0] == 'ops-harness' or path.is_dir():
                    continue
                self.assertTrue(relative.startswith('Library/Caches/') and relative.endswith('.pyc'), relative)


if __name__ == '__main__':
    unittest.main()

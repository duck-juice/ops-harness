"""`ops doctor`: one broken part is reported, the others are still checked, and nothing is written."""
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'lib'))
import layout_fixture as lf  # noqa: E402
import hub_doctor  # noqa: E402
import hub_init  # noqa: E402
from v2_fixture import child_env, run_ops, unit, write_registry  # noqa: E402


def tree(root):
    """Every path under root with its type, target or hash, and modification time."""
    out = {}
    for path in sorted(root.rglob('*')):
        info = path.lstat()
        body = os.readlink(path) if path.is_symlink() else hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else ''
        out[str(path.relative_to(root))] = (info.st_mode, info.st_mtime_ns, body)
    return out


class DoctorTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / 'hub'
        # The core stays outside the hub: a copy per test would make macOS check every new program again.
        self.layout = lf.prepare_hub(self.root)
        (self.root / 'ops').symlink_to(REPO / 'bin' / 'ops')
        for key in hub_doctor.STATE_KEYS:
            self.layout.path(key).mkdir(parents=True, exist_ok=True)
        write_registry(self.root, [unit()])
        policy = (REPO / 'templates' / 'hub' / 'AGENTS.md').read_text(encoding='utf-8')
        policy = policy.replace(lf.harness_layout.default_values()['hub_handoff_dir'] + '/',
                                self.layout.rel('hub_handoff_dir') + '/')
        (self.root / 'AGENTS.md').write_text(policy, encoding='utf-8')
        (self.root / 'CLAUDE.md').symlink_to('AGENTS.md')
        done = subprocess.run([sys.executable, '-B', str(REPO / 'bin' / 'gen-skill-links')], capture_output=True,
                              text=True, env=child_env(self.root))
        self.assertEqual(done.returncode, 0, done.stderr)

    def doctor(self, code, **kw):
        before = tree(self.root)
        done = run_ops(self.root, 'doctor', '--json', **kw)
        self.assertEqual(tree(self.root), before)
        self.assertEqual(done.returncode, code, done.stdout + done.stderr)
        value = json.loads(done.stdout)
        self.assertEqual((value['schema_version'], value['command'], value['warnings']), ('2.0', 'doctor', []))
        results = value['data']['results']
        self.assertEqual(tuple(r['id'] for r in results), hub_doctor.ITEMS)
        self.assertTrue(all(set(r) == {'id', 'status', 'reason'} for r in results))
        return {r['id']: (r['status'], r['reason']) for r in results}

    def only(self, found, name, status):
        """name has the status and every other item still passes."""
        self.assertEqual({k: v[0] for k, v in found.items() if v[0] != 'pass'}, {name: status}, found)

    def test_healthy_hub_passes_every_item(self):
        found = self.doctor(0)
        self.assertEqual({v[0] for v in found.values()}, {'pass'}, found)
        self.assertEqual(found['version'][1], (REPO / 'VERSION').read_text().strip())

    def test_shell_and_python_name_the_same_items(self):
        text = (REPO / 'bin' / 'ops').read_text(encoding='utf-8')
        self.assertEqual(tuple(re.search(r'for id in ([a-z -]+); do', text).group(1).split()), hub_doctor.ITEMS)

    def test_options_are_closed(self):
        for args in (['doctor', '--all'], ['doctor', 'alpha'], ['doctor', '--json', '--json']):
            for dispatcher in (True, False):
                with self.subTest(args=args, dispatcher=dispatcher):
                    done = run_ops(self.root, *args, dispatcher=dispatcher)
                    self.assertEqual(done.returncode, 2, done.stdout)

    def test_broken_executor_is_reported_without_python(self):
        path = self.layout.path('executor')
        good = path.read_bytes()
        for body in (b'/nonexistent/python\n', b'a\nb\n', b''):
            with self.subTest(body=body):
                path.write_bytes(body)
                found = self.doctor(1)
                self.assertEqual(found['executor'][0], 'fail')
                self.assertEqual({v[0] for k, v in found.items() if k != 'executor'}, {'not_run'})
        path.unlink()
        self.assertEqual(self.doctor(1)['executor'][0], 'fail')
        path.write_bytes(good)

    def test_broken_layout_from_the_shell_and_from_python(self):
        override = self.root / '.ops-layout'
        before = override.read_bytes() if override.exists() else b''
        override.write_bytes(before + b'unknown_key=x\n')
        self.assertEqual(self.doctor(1)['layout'][0], 'fail')
        # Only Python sees this overlap: tmp_dir above the hub handoff folder.
        above = self.layout.rel('hub_handoff_dir')
        override.write_bytes(before + b'tmp_dir=' + above.encode() + b'\n')
        found = self.doctor(1)
        self.assertEqual(found['layout'][0], 'fail')
        self.assertIn('tmp_dir', found['layout'][1])
        if self.layout.rel('state_dir') != above:  # the shell sees the overlap when both are one folder
            self.assertEqual((found['registry'][0], found['entry'][0], found['version'][0]), ('not_run', 'pass', 'pass'))

    def test_broken_registry_does_not_hide_the_rest_or_quote_the_file(self):
        write_registry(self.root, [unit(primary_path='../CANARY')])
        self.only(self.doctor(1), 'registry', 'fail')
        self.layout.path('registry').write_text('meta: [CANARY\n')
        found = self.doctor(1)
        self.only(found, 'registry', 'fail')
        self.assertNotIn('CANARY', str(found))
        self.layout.path('registry').unlink()
        self.only(self.doctor(1), 'registry', 'fail')

    def test_config_and_policy(self):
        self.layout.path('config').write_text('version: 9\n')
        found = self.doctor(1)
        self.assertEqual((found['config'][0], found['policy'][0], found['registry'][0]), ('fail', 'not_run', 'pass'))
        self.layout.path('config').unlink()
        (self.root / 'AGENTS.md').write_text('empty\n')
        self.only(self.doctor(1), 'policy', 'fail')
        (self.root / 'AGENTS.md').unlink()
        found = self.doctor(1)
        self.assertEqual((found['policy'][0], found['entry'][0]), ('fail', 'warn'))

    def test_state_folders(self):
        logs = self.layout.path('logs_dir')
        logs.rmdir()
        self.only(self.doctor(0), 'state', 'warn')
        logs.symlink_to(self.root)
        self.only(self.doctor(1), 'state', 'fail')

    def test_entry_link(self):
        entry = self.root / 'ops'
        entry.unlink()
        self.only(self.doctor(1), 'entry', 'fail')
        entry.symlink_to('/usr/bin/true')
        self.only(self.doctor(1), 'entry', 'fail')
        entry.unlink()
        entry.symlink_to(REPO / 'bin' / 'ops')
        (self.root / 'CLAUDE.md').unlink()
        self.only(self.doctor(0), 'entry', 'warn')

    def test_skill_links(self):
        folder = self.layout.path('claude_skills_dir')
        link = sorted(folder.iterdir())[0]
        target = os.readlink(link)
        link.unlink()
        self.assertIn('missing', self.doctor(0)['skill-links'][1])
        link.symlink_to('nowhere')
        self.assertIn('broken', self.doctor(0)['skill-links'][1])
        link.unlink()
        link.symlink_to(target)
        lf.output_path(self.root, 'skill_links').write_text('{')
        self.only(self.doctor(1), 'skill-links', 'fail')

    def test_unfinished_deny_run_and_missing_version(self):
        lf.output_path(self.root, 'deny_pending').write_text('{}')
        self.only(self.doctor(1), 'deny-journal', 'fail')
        lf.output_path(self.root, 'deny_pending').unlink()
        with patch.object(hub_doctor, 'core_version', return_value=None):
            data, code = hub_doctor.diagnose(self.root)
        self.assertEqual((code, data['results'][-1]['status']), (0, 'warn'))

    def test_version_file_is_one_release_number(self):
        self.assertRegex((REPO / 'VERSION').read_text(encoding='ascii'), r'\A[0-9]+\.[0-9]+\.[0-9]+\n\Z')
        self.assertEqual(hub_init.MIN_PYTHON, (3, 9))


if __name__ == '__main__':
    unittest.main()

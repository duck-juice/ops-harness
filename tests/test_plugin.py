"""The Claude Code plugin: its files, the skills made from skills/, and hub-run."""
import json
import os
import pwd
import re
import subprocess
import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'tools'))
from plugin_support import PLUGIN, SCRIPTS, VERSION, PluginCase  # noqa: E402
import build_plugin  # noqa: E402


def load(path):
    return json.loads(path.read_text(encoding='utf-8'))


class PluginFilesTests(unittest.TestCase):
    def test_manifests(self):
        market = load(REPO / '.claude-plugin' / 'marketplace.json')
        manifest = load(PLUGIN / '.claude-plugin' / 'plugin.json')
        self.assertEqual([(p['name'], p['source']) for p in market['plugins']], [('ops-harness-hub', './plugins/ops-harness-hub')])
        self.assertEqual((market['name'], manifest['name'], manifest['version']), ('ops-harness-hub', 'ops-harness-hub', VERSION))
        # A version in both files would let the two differ; userConfig would let a repository name the hub.
        self.assertNotIn('version', market['plugins'][0])
        self.assertNotIn('userConfig', manifest)

    def test_plugin_puts_nothing_on_path_and_carries_no_core(self):
        self.assertEqual(sorted(path.name for path in PLUGIN.iterdir()),
                         ['.claude-plugin', 'README.ko.md', 'README.md', 'hooks', 'scripts', 'skills'])
        self.assertEqual(sorted(path.name for path in SCRIPTS.iterdir()), ['hub-run', 'hub.sh', 'session-start'])
        self.assertEqual([path for path in PLUGIN.rglob('*') if path.is_symlink()], [])
        for name in ('hub-run', 'session-start'):
            self.assertTrue(os.access(SCRIPTS / name, os.X_OK), name)

    def test_hook(self):
        hooks = load(PLUGIN / 'hooks' / 'hooks.json')['hooks']
        self.assertEqual(list(hooks), ['SessionStart'])
        (entry,), = (hooks['SessionStart'],)
        self.assertEqual(entry['matcher'], 'startup|clear|compact')
        self.assertEqual(entry['hooks'], [{
            'type': 'command', 'command': '${CLAUDE_PLUGIN_ROOT}/scripts/session-start', 'timeout': 5,
            'args': ['${CLAUDE_PLUGIN_DATA}']}])

    def test_no_hook_command_is_a_program_that_reads_a_script_from_stdin(self):
        # Claude Code before 2.1.139 ignores args and runs the command alone, with the hook's JSON on stdin.
        for event, entries in load(PLUGIN / 'hooks' / 'hooks.json')['hooks'].items():
            for hook in (hook for entry in entries for hook in entry['hooks']):
                with self.subTest(event=event):
                    root, name = hook['command'].rsplit('/', 1)
                    self.assertEqual(root, '${CLAUDE_PLUGIN_ROOT}/scripts')
                    script = SCRIPTS / name
                    self.assertTrue(script.is_file() and os.access(script, os.X_OK), name)
                    self.assertEqual(script.read_bytes().split(b'\n', 1)[0], b'#!/bin/bash -p')

    def test_skills_are_up_to_date(self):
        self.assertEqual(build_plugin.stale(), [], 'run tools/build_plugin.py')

    def test_skill_texts(self):
        for name, text in build_plugin.outputs().items():
            with self.subTest(skill=name):
                self.assertNotIn('translated-from', text)
                self.assertNotIn('../', text)
                self.assertNotIn('\n\n\n', text)
                if name.endswith('/SKILL.md'):
                    # Every command carries the whole call; the bare name appears once, where it is explained.
                    self.assertEqual(text.count('hub-run'), text.count(build_plugin.PREFIX) + 1)
                    tools = set(re.findall(re.escape(build_plugin.PREFIX) + r' ((?:ops|init|gen|sm)[a-z0-9-]*)', text))
                    self.assertTrue(tools)
                    source = (REPO / 'skills' / name).read_text(encoding='utf-8')
                    self.assertGreaterEqual(text.count(build_plugin.PREFIX), source.count('../../bin/') - 1)
                    for tool in tools:
                        self.assertTrue((REPO / 'bin' / tool).is_file(), tool)


class HubRunTests(PluginCase):
    def fails(self, code, *args, **kw):
        done = self.script('hub-run', *args, **kw)
        self.assertEqual((done.returncode, done.stdout), (code, ''), done.stderr)
        self.assertTrue(done.stderr.startswith('hub-run: '), done.stderr)
        return done.stderr

    def test_runs_the_core_of_the_saved_hub(self):
        done = self.script('hub-run', 'ops', 'bootstrap', '--json')
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual([u['name'] for u in json.loads(done.stdout)['data']['units']], ['alpha', 'beta'])
        # The tool's own exit code and output come through.
        done = self.script('hub-run', 'ops', 'context', 'missing', '--json')
        self.assertEqual(json.loads(done.stdout)['error']['code'], 'E_UNIT_NOT_FOUND')
        self.assertNotIn(done.returncode, (0, 78))

    def test_usage(self):
        self.fails(2)
        self.fails(2, 'ops-other')
        for tool in ('check-dev-deps.sh', '../bin/ops', '/bin/ls', 'sm-../ops', 'sm-', 'SM-brief', '--other', ''):
            with self.subTest(tool=tool):
                self.assertIn('unknown tool', self.fails(2, tool))
        for tool in ('sm-handoff-target', 'sm-context-write', 'sm-logblock', 'sm-rollover', 'sm-registry-sync',
                     'sm-decision-write'):
            with self.subTest(tool=tool):
                self.assertIn('absolute path', self.fails(2, tool, 'CONTEXT.md'))
                self.assertIn('absolute path', self.fails(2, tool))
        self.assertIn('absolute path', self.fails(2, 'init', '--executor', 'python3'))
        self.assertIn('absolute path', self.fails(2, 'ops', 'verify', '--env-contract', '--policy-file', 'x.md'))

    def test_hub_that_is_not_set_or_not_trusted(self):
        for text in ('', 'relative/hub\n', str(self.hub) + '\n/second\n', str(self.hub) + '\t\n'):
            with self.subTest(text=text):
                self.save(text)
                self.assertIn('cannot be trusted', self.fails(78, 'ops', 'bootstrap', '--json'))
        real = self.temp / 'elsewhere'
        real.write_text(str(self.hub) + '\n', encoding='utf-8')
        (self.data / 'hub-root').unlink()
        self.assertIn('not set yet', self.fails(78, 'ops', 'bootstrap', '--json'))
        (self.data / 'hub-root').symlink_to(real)
        self.assertIn('cannot be trusted', self.fails(78, 'ops', 'bootstrap', '--json'))

    def test_owner_of_the_hub_the_core_and_the_file(self):
        run = ('ops', 'bootstrap', '--json')
        if os.geteuid() != 0:
            self.save('/usr\n')  # a real folder of another user
            self.assertIn('belongs to another user', self.fails(78, *run))
            self.assertIn('belongs to another user', self.fails(78, '--set-hub', '/usr'))
            return
        root, core = self.second_hub()
        self.assertEqual(self.script('hub-run', *run).returncode, 0)
        for path, reason in ((root, 'the hub folder belongs'), (core / 'bin', 'the hub core belongs'),
                             (core / 'bin' / 'ops', 'the hub core belongs'), (core / 'lib', 'the hub core belongs'),
                             (self.data / 'hub-root', 'cannot be trusted')):
            with self.subTest(path=path.name):
                os.chown(str(path), 65534, -1)
                self.assertIn(reason, self.fails(78, *run))
                self.assertNotIn('alpha', self.script('session-start', cwd=root).stdout)
                os.chown(str(path), 0, -1)

    def test_entry_link_must_lead_to_a_core_inside_the_hub(self):
        root, core = self.second_hub()
        entry = root / 'ops'
        inside = root / 'plain'
        inside.mkdir()
        (inside / 'ops').write_text('#!/bin/sh\n', encoding='utf-8')
        for target in (self.core / 'bin' / 'ops', inside / 'ops', '/bin/ls', 'missing/bin/ops'):
            with self.subTest(target=str(target)):
                entry.unlink()
                entry.symlink_to(target)
                self.fails(78, 'ops', 'bootstrap', '--json')
        entry.unlink()
        self.assertIn('no ops link', self.fails(78, 'ops', 'bootstrap', '--json'))

    def test_older_core(self):
        root, core = self.second_hub()
        (core / 'VERSION').unlink()
        (core / 'bin' / 'sm-session-start').unlink()
        self.assertIn('update the core', self.fails(78, 'sm-session-start'))
        self.assertIn('core: older than 0.2.0\n', self.script('hub-run', '--versions').stdout)

    def test_versions(self):
        done = self.script('hub-run', '--versions')
        self.assertEqual((done.returncode, done.stdout),
                         (0, 'plugin: %s\nhub: %s\ncore: %s\n' % (VERSION, self.hub, VERSION)))
        (self.data / 'hub-root').unlink()
        self.assertEqual(self.script('hub-run', '--versions').stdout, 'plugin: %s\nhub: not set\n' % VERSION)

    def test_set_hub(self):
        saved = self.data / 'hub-root'
        before = saved.read_bytes()
        for path in ('relative', str(self.outside), str(self.temp / 'missing'), '/', str(self.hub) + '\nx'):
            with self.subTest(path=path):
                self.assertNotEqual(self.script('hub-run', '--set-hub', path).returncode, 0)
                self.assertEqual(saved.read_bytes(), before)
        self.fails(2, '--set-hub')
        # A new data folder, a link to the hub (its real path is saved) and an old value that is a link.
        link = self.temp / 'link'
        link.symlink_to(self.hub)
        self.data = self.temp / 'new' / 'data'
        done = self.script('hub-run', '--set-hub', str(link))
        self.assertEqual((done.returncode, done.stdout), (0, 'hub: %s\n' % self.hub), done.stderr)
        saved = self.data / 'hub-root'
        victim = self.temp / 'victim'
        victim.write_text('keep', encoding='utf-8')
        saved.unlink()
        saved.symlink_to(victim)
        self.assertEqual(self.script('hub-run', '--set-hub', str(self.hub)).returncode, 0)
        self.assertEqual((victim.read_text(), saved.is_symlink(), saved.read_text()), ('keep', False, '%s\n' % self.hub))
        self.assertEqual([path.name for path in self.data.iterdir()], ['hub-root'])

    def test_nothing_of_the_callers_environment_reaches_the_tool(self):
        root, core = self.second_hub()
        probe = core / 'bin' / 'sm-probe'
        probe.write_text('#!/bin/sh\npwd\nexec /usr/bin/env\n', encoding='utf-8')
        probe.chmod(0o755)
        env, marker = self.hostile(self.outside)
        done = self.script('hub-run', 'sm-probe', env=env)
        self.assertEqual(done.returncode, 0, done.stderr)
        where, *lines = done.stdout.splitlines()
        self.assertEqual(where, str(root))
        found = dict(line.split('=', 1) for line in lines)
        for made_by_the_shell in ('PWD', 'OLDPWD', 'SHLVL', '_', '__CF_USER_TEXT_ENCODING'):
            found.pop(made_by_the_shell, None)
        self.assertEqual(found, {'PATH': '/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin', 'OPS_HUB_ROOT': str(root),
                                 'HOME': pwd.getpwuid(os.geteuid()).pw_dir})
        self.assertFalse(marker.exists(), marker.exists() and marker.read_text())

    def test_the_planted_pieces_do_run_without_the_wrapper(self):
        """The control for the two attack tests: the same environment reaches an unprotected call."""
        env, marker = self.hostile(self.project)
        subprocess.run(['/bin/bash', str(self.core / 'bin' / 'ops'), 'bootstrap', '--json'], cwd=str(self.project),
                       env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=60)
        subprocess.run([sys.executable, '-c', 'import yaml'], cwd=str(self.outside), stdin=subprocess.DEVNULL,
                       env={'PYTHONPATH': env['PYTHONPATH']}, capture_output=True, timeout=60)
        ran = set(marker.read_text().split())
        self.assertLessEqual({'BASH_ENV', 'function', 'python-yaml'}, ran)
        self.assertTrue([name for name in ran if name.startswith('PATH-')], ran)

    def test_hostile_repository_runs_nothing(self):
        env, marker = self.hostile(self.project)
        for args, expected in ((('ops', 'bootstrap', '--json'), '"alpha"'), (('sm-brief', '--hub'), ''),
                               (('ops', 'doctor', '--json'), '"executor"'), (('--versions',), str(self.hub)),
                               (('--set-hub', self.hub), str(self.hub)), (('sm-label', 'claude'), 'claude')):
            with self.subTest(args=args):
                done = self.script('hub-run', *args, cwd=self.project, env=env)
                self.assertIn(expected, done.stdout, done.stderr)
                self.assertNotIn('FOREIGN-REVIEW', done.stdout + done.stderr)
                self.assertFalse(marker.exists(), marker.exists() and marker.read_text())
        self.assertEqual(list((self.temp / 'bad' / 'tmp').iterdir()), [])

    def test_korean_text_survives_without_a_locale(self):
        env = {'PATH': '/usr/bin:/bin'}
        done = self.script('hub-run', 'ops', 'context', '없는 이름', '--json', env=env)
        self.assertEqual(json.loads(done.stdout)['error']['code'], 'E_UNIT_NOT_FOUND', done.stderr)
        self.assertIn('사용', self.script('hub-run', 'gen-skill-links', '--other', env=env).stderr)


if __name__ == '__main__':
    unittest.main()

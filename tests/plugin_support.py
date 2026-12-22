"""A hub with its own core, and an environment set by a hostile repository, for the plugin tests."""
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parents[1]
import layout_fixture as lf  # noqa: E402
from v2_fixture import core_path, unit, write_registry  # noqa: E402

PLUGIN = REPO / 'plugins' / 'ops-harness-hub'
SCRIPTS = PLUGIN / 'scripts'
VERSION = (REPO / 'VERSION').read_text(encoding='ascii').strip()


def make_hub(root):
    layout = lf.prepare_hub(root, copy_core=True)
    core = core_path(root)
    (core / 'VERSION').write_text(VERSION + '\n', encoding='ascii')
    lf.link_entrypoint(root)
    write_registry(root, [unit('alpha', layout.rel('projects_dir') + '/alpha'),
                          unit('beta', layout.rel('projects_dir') + '/beta')])
    (layout.path('projects_dir') / 'alpha').mkdir(parents=True, exist_ok=True)
    return layout, core


class PluginCase(unittest.TestCase):
    """One hub for the class; every test gets a fresh plugin data folder that names it."""

    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.base = Path(temp.name).resolve()
        cls.hub = cls.base / 'my hub'  # the space is on purpose
        cls.layout, cls.core = make_hub(cls.hub)
        cls.project = cls.layout.path('projects_dir') / 'alpha'
        cls.outside = cls.base / 'outside'
        cls.outside.mkdir()

    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=str(self.base))
        self.addCleanup(temp.cleanup)
        self.temp = Path(temp.name)
        self.data = self.temp / 'plugin data'
        self.data.mkdir()
        self.save(str(self.hub) + '\n')

    def save(self, text):
        (self.data / 'hub-root').write_text(text, encoding='utf-8')

    def script(self, name, *args, cwd=None, env=None):
        return subprocess.run(['/bin/bash', '-p', str(SCRIPTS / name), str(self.data), *map(str, args)],
                              cwd=str(cwd or self.outside), env=dict(os.environ) if env is None else env,
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)

    def run_hook(self, *args, cwd, env=None, shell=False):
        """session-start as Claude Code starts it: by its own path, with the hook's JSON on stdin.

        shell=True is Claude Code before 2.1.139: the command goes through a shell and the args are lost.
        """
        script = str(SCRIPTS / 'session-start')
        argv = ['/bin/sh', '-c', shlex.quote(script)] if shell else [script, *map(str, args)]
        event = json.dumps({'session_id': 'x', 'cwd': str(cwd), 'hook_event_name': 'SessionStart', 'source': 'startup'})
        return subprocess.run(argv, cwd=str(cwd), env=dict(os.environ) if env is None else env, input=event,
                              capture_output=True, text=True, timeout=60)

    def second_hub(self):
        """A copy of the hub that a test may break."""
        root = self.temp / 'hub'
        shutil.copytree(self.hub, root, symlinks=True)
        self.save(str(root) + '\n')
        return root, core_path(root)

    def hostile(self, folder):
        """(environment, marker): what a repository could plant, in its files and through its settings' env.

        Any planted piece that runs leaves a line in the marker file.
        """
        marker = self.temp / 'marker'
        bad = self.temp / 'bad'
        for name in ('bin', 'py', 'tmp', 'home', 'data'):
            (bad / name).mkdir(parents=True)
        note = 'echo %s >> "%s"\n'
        for tool in ('bash', 'sh', 'env', 'python3', 'git', 'id', 'dirname', 'readlink', 'mktemp', 'stat', 'cat', 'ops'):
            (bad / 'bin' / tool).write_text('#!/bin/sh\n' + note % ('PATH-' + tool, marker), encoding='utf-8')
            (bad / 'bin' / tool).chmod(0o755)
        for place in (bad / 'py', Path(folder)):
            for module in ('yaml', 'sitecustomize', 'usercustomize', 'json', 'harness_layout'):
                planted = place / (module + '.py')
                planted.write_text('open(%r, "a").write("python-%s\\n")\n' % (str(marker), module), encoding='utf-8')
                self.addCleanup(lambda path=planted: path.unlink() if path.exists() else None)
        (bad / 'env.sh').write_text(note % ('BASH_ENV', marker), encoding='utf-8')
        fake, core = bad / 'fake-hub', bad / 'fake-hub' / 'core' / 'bin'
        core.mkdir(parents=True)
        for tool in ('ops', 'sm-session-start', 'sm-brief'):
            shutil.copy(str(bad / 'bin' / 'ops'), str(core / tool))
        (fake / 'ops').symlink_to('core/bin/ops')
        (bad / 'data' / 'hub-root').write_text(str(fake) + '\n', encoding='utf-8')
        (bad / 'review.md').write_text('- [ ] FOREIGN-REVIEW\n', encoding='utf-8')
        env = dict(os.environ, PATH='%s:/usr/bin:/bin' % (bad / 'bin'), HOME=str(bad / 'home'), TMPDIR=str(bad / 'tmp'),
                   PYTHONPATH=str(bad / 'py'), PYTHONHOME=str(bad / 'py'), PYTHONSTARTUP=str(bad / 'py' / 'yaml.py'),
                   BASH_ENV=str(bad / 'env.sh'), ENV=str(bad / 'env.sh'), OPS_HUB_ROOT=str(fake),
                   CLAUDE_PLUGIN_DATA=str(bad / 'data'), CLAUDE_PLUGIN_ROOT=str(bad), CDPATH=str(bad),
                   SM_REVIEW_REPORTS_PATH=str(bad / 'review.md'), LANG='xx_XX.UTF-8', LC_ALL='xx_XX.UTF-8', IFS='/',
                   GIT_DIR=str(bad), GIT_CONFIG_GLOBAL=str(bad / 'env.sh'), OPS_ENTRY_REEXEC='1')
        for name in ('cd', 'printf'):  # each leaves its line and then does the real thing
            env['BASH_FUNC_%s%%%%' % name] = '() { %s; builtin %s "$@"; }' % ((note % ('function', marker)).strip(), name)
        return env, marker

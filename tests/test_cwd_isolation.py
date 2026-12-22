"""Commands run from a folder that holds planted modules must not run them.

`python -c` and `python -m` put the current folder first on sys.path, and a PYTHONPATH entry that is empty or
relative means the same folder, read even before the first line of Python runs. So a yaml.py, json.py, hashlib.py,
fcntl.py, pip.py or venv.py (or an os.py through PYTHONPATH) in the folder a command is run from would run as part of
`ops`, `init` or the probes behind them. Every planted module writes a marker file and then raises; the verdict is
the marker file, never the output, because the probes throw their output away.

Not covered, and not coverable from inside Python: the Python entry points (`init`, `sm-*`, `gen-skill-links`) start
under the caller's own `python3`, so a PYTHONPATH that already holds an empty or relative entry is read before any
code of ours runs. Their script folder, not the current one, is what Python puts on sys.path.
"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import layout_fixture as lf  # noqa: E402  (also puts lib/ on sys.path)
import harness_layout  # noqa: E402
import hub_init  # noqa: E402

REPO = lf.REPO
PLANTED_MODULES = ('yaml', 'json', 'hashlib', 'fcntl', 'pip', 'venv')
FIND_PYTHON = REPO / 'lib' / 'find-python.sh'


def plant(folder, marks, names):
    """A folder with one module per name: it writes a marker file (builtin open only, so it also works while the
    interpreter is still starting up) and raises."""
    folder.mkdir()
    marks.mkdir(exist_ok=True)
    for name in names:
        source = 'open(%r, "a").close()\nraise ImportError("planted %s")\n' % (str(marks / name), name)
        (folder / (name + '.py')).write_text(source, encoding='utf-8')


def clean_env(**extra):
    env = {k: v for k, v in os.environ.items() if k not in ('OPS_HUB_ROOT', 'OPS_ENTRY_REEXEC', 'PYTHONPATH')}
    env.update(GIT_CONFIG_GLOBAL='/dev/null', GIT_CONFIG_NOSYSTEM='1', PYTHONDONTWRITEBYTECODE='1')
    env.update(extra)
    return env


def run_in(folder, argv, timeout=120, **env):
    return subprocess.run([str(a) for a in argv], cwd=str(folder), env=clean_env(**env), stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=timeout)


def copy_hub(base, name):
    """(hub folder, core folder) of a hub made of a copy of this core, in the test layout."""
    hub = base / name
    hub.mkdir()
    mode = lf.selected_layout()
    text = lf.override_text(mode)
    if text is not None:
        lf.write_override(hub, text)
    core = hub / lf.default_core_name(mode)
    lf.copy_core_tree(core)
    return hub, core


class PlantedCase(unittest.TestCase):
    """One hub built once for the class (its init runs from a neutral folder); every test starts without markers."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix='ops-cwd-')
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.base = Path(cls._tmp.name).resolve()
        cls.neutral = cls.base / 'neutral'
        cls.neutral.mkdir()
        cls.marks = cls.base / 'marks'
        cls.planted = cls.base / 'planted'
        plant(cls.planted, cls.marks, PLANTED_MODULES)
        cls.planted_os = cls.base / 'planted-os'
        plant(cls.planted_os, cls.marks, ('os',))
        cls.hub, cls.core = copy_hub(cls.base, 'hub')
        harness_layout.clear_cache()
        # The hub is built by running init from the planted folder: that run is the first thing under test, and
        # the tests that need a hub use its result (one init serves both, which keeps this file fast).
        cls.init_done = run_in(cls.planted, [sys.executable, '-B', cls.core / 'bin' / 'init', '--json', '--executor',
                                             sys.executable], timeout=170)
        cls.init_marks = sorted(path.name for path in cls.marks.iterdir())
        cls.entry = cls.hub / harness_layout.ENTRY_NAME

    def setUp(self):
        for path in self.marks.iterdir():
            path.unlink()

    def assert_nothing_ran(self, what):
        ran = sorted(path.name for path in self.marks.iterdir())
        self.assertEqual(ran, [], '%s ran planted modules from the current folder: %s' % (what, ran))


class PlantedModuleTests(PlantedCase):
    def need_hub(self):
        self.assertEqual(self.init_done.returncode, 0, 'the fixture hub was not built: '
                         + self.init_done.stdout + self.init_done.stderr)

    def test_init_probes_do_not_import_from_the_current_folder(self):
        self.assertEqual(self.init_marks, [], 'bin/init ran planted modules from the current folder: %s'
                         % self.init_marks)
        self.need_hub()

    def test_ops_does_not_import_from_the_current_folder(self):
        # The three commands init itself runs as its checks: each passes in a fresh hub.
        self.need_hub()
        for command in (('bootstrap', '--json'), ('self-check',), ('verify', '--env-contract')):
            with self.subTest(command=' '.join(command)):
                done = run_in(self.planted, [self.entry, *command], OPS_HUB_ROOT=str(self.hub))
                self.assert_nothing_ran('ops ' + ' '.join(command))
                self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_venv_and_pip_steps_do_not_run_from_the_current_folder(self):
        # make_venv, pip_probe and install_requirements start `python -m venv`, `-m pip` and (inside ensurepip) a
        # `python -c`; each looks in the folder it is started from, so the driver changes into the planted folder.
        requirements = self.base / 'requirements.txt'
        requirements.write_text('', encoding='utf-8')
        target = self.base / 'made-venv'
        driver = self.base / 'drive.py'
        driver.write_text(
            'import os, sys\n'
            'sys.path.insert(0, %r)\n'
            'import hub_init\n'
            'os.chdir(%r)\n'
            'hub_init.make_venv(%r)\n'
            'python = os.path.join(%r, "bin", "python")\n'
            'assert os.path.exists(python), "no venv was made"\n'
            'hub_init.pip_probe(python)\n'
            'hub_init.import_probe(python)\n'
            'try:\n'
            '    hub_init.install_requirements(python, %r)\n'
            'except hub_init.InstallFailure:\n'
            '    pass\n' % (str(REPO / 'lib'), str(self.planted), str(target), str(target), str(requirements)),
            encoding='utf-8')
        done = run_in(self.neutral, [sys.executable, '-B', driver], timeout=170)
        self.assert_nothing_ran('hub_init venv and pip steps')
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        shutil.rmtree(target, ignore_errors=True)

    def test_probe_code_does_not_import_from_the_current_folder(self):
        # The probe strings themselves, run the way a caller that does not change folders would run them.
        done = run_in(self.planted, [sys.executable, '-c', hub_init.IMPORT_PROBE])
        self.assert_nothing_ran('hub_init.IMPORT_PROBE')
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        done = run_in(self.planted, [sys.executable, '-B', '-c', hub_init.VENV_PROBE_CODE])
        self.assert_nothing_ran('hub_init.VENV_PROBE_CODE')
        self.assertIn(hub_init.VENV_PROBE_MARK, done.stdout, done.stderr)

    def test_dev_dependency_check_does_not_import_from_the_current_folder(self):
        done = run_in(self.planted, ['/bin/bash', self.core / 'bin' / 'check-dev-deps.sh'], PYTHON=sys.executable)
        self.assert_nothing_ran('bin/check-dev-deps.sh')
        self.assertTrue(done.stdout.startswith('PASS: PyYAML '), done.stdout + done.stderr)

    def test_python_entry_points_do_not_import_from_the_current_folder(self):
        # Guards against a later `-c`, `-m` or sys.path edit: these run as scripts, so Python puts the script's
        # own folder (bin/) first, never the current one.
        scripts = sorted(path for path in (self.core / 'bin').iterdir()
                         if path.name.startswith('sm-') or path.name == 'gen-skill-links')
        self.assertGreaterEqual(len(scripts), 14)
        for script in scripts:
            with self.subTest(script=script.name):
                run_in(self.planted, [sys.executable, '-B', script, '--help'], timeout=60, OPS_HUB_ROOT=str(self.hub))
                self.assert_nothing_ran(script.name)


    # An empty or relative PYTHONPATH entry is read at interpreter start. bin/ops and the dev check drop them before
    # they start any interpreter; the planted os.py would otherwise run as the interpreter starts.
    def test_ops_drops_empty_and_relative_pythonpath_entries(self):
        self.need_hub()
        for value in (':', '.', 'relative/entry', ':/absolute/entry:', '/absolute/entry::.'):
            with self.subTest(pythonpath=value):
                done = run_in(self.planted_os, [self.entry, 'bootstrap', '--json'], OPS_HUB_ROOT=str(self.hub),
                              PYTHONPATH=value)
                self.assert_nothing_ran('ops with PYTHONPATH=%r' % value)
                self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_dev_dependency_check_drops_empty_and_relative_pythonpath_entries(self):
        for value in (':', '.'):
            with self.subTest(pythonpath=value):
                done = run_in(self.planted_os, ['/bin/bash', self.core / 'bin' / 'check-dev-deps.sh'],
                              PYTHON=sys.executable, PYTHONPATH=value)
                self.assert_nothing_ran('check-dev-deps.sh with PYTHONPATH=%r' % value)
                self.assertTrue(done.stdout.startswith('PASS: PyYAML '), done.stdout + done.stderr)

    def test_clean_pythonpath_keeps_exactly_the_absolute_entries(self):
        script = ('set -u\n. "$1"\n'
                  'if [[ -n "${PYTHONPATH+x}" ]]; then echo "set:$PYTHONPATH"; else echo unset; fi\n'
                  'harness_clean_pythonpath\n'
                  'if [[ -n "${PYTHONPATH+x}" ]]; then echo "set:$PYTHONPATH"; else echo unset; fi\n')
        cases = {
            '/a:/b': 'set:/a:/b',
            '/a::rel:/b:.:': 'set:/a:/b',
            ':': 'unset',
            '': 'unset',
            '.': 'unset',
            'rel/entry:/x': 'set:/x',
            '/with space/entry': 'set:/with space/entry',
        }
        for value, expected in cases.items():
            with self.subTest(pythonpath=value):
                done = run_in(self.neutral, ['/bin/bash', '-c', script, 'probe', FIND_PYTHON], PYTHONPATH=value)
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertEqual(done.stdout.split('\n')[1], expected, done.stdout)
        with self.subTest(pythonpath='(not set)'):
            done = run_in(self.neutral, ['/bin/bash', '-c', script, 'probe', FIND_PYTHON])
            self.assertEqual(done.stdout.split('\n')[:2], ['unset', 'unset'], done.stdout)


if __name__ == '__main__':
    unittest.main()

"""Execution-backed acceptance ledger, isolated core, explicit opt-in modes."""
import importlib.util
import json
import os
from pathlib import Path
import plistlib
import re
import shutil
import subprocess
import stat
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor

from ops_runtime_core import PolicyBlocked, UsageError, RuntimeFailure, requires_confirmation, hub_layout
from hub_observations import json_bytes
from harness_layout import OVERRIDE_NAME, LayoutError, load_layout
from harness_paths import STRIP_CWD_FROM_SYS_PATH

HARNESS = Path(__file__).resolve().parents[1]
# Parts of the core copied for an isolated run; absent optional parts are skipped.
CORE_COPY_PARTS = ('lib', 'bin', 'tests', 'skills', 'templates', 'tools', 'evals', 'docs', 'plugins', '.claude-plugin', '.github')
# Public root files the suites check (README install block in both languages, the license, ignore rules, requirements);
# absent ones are skipped.
CORE_COPY_FILES = ('README.md', 'README.ko.md', 'LICENSE', 'VERSION', '.gitignore', 'requirements.txt', 'requirements-dev.txt')
SUITE_TIMEOUT_SECONDS = 300
# Test children never read the caller's git configuration.
CHILD_GIT_ENV = {'GIT_CONFIG_GLOBAL': '/dev/null', 'GIT_CONFIG_NOSYSTEM': '1'}
POLICY_INPUT_NAMES = ('AGENTS.md', 'AGENTS.good.md', 'AGENTS.bad.md')
# Required command parts from R-7.1.2--7.1.7. Absence is a failure, not a skip.
AT_PARTS = {
    1:{'context'}, 2:{'context','read'}, 4:{'context','read'}, 6:{'context'},
    7:{'matcher','read','gen-deny'}, 8:{'context'}, 9:{'context'},
    10:{'context','read'}, 11:{'context','read'}, 12:{'read'}, 15:{'scan'},
    16:{'status','scan'},17:{'status'},18:{'status'},19:{'gen-deny'},
    20:{'status','scan'},21:{'scan'},22:{'context','read'},23:{'context'},24:{'context'},
    26:{'context','read','status'},27:{'read'},28:{'status'},29:{'self-check'},
    30:{'verify'},31:{'bootstrap'},32:{'verify'},33:set(),
    34:{'status','scan'},35:{'context','scan'},36:{'context','read'},
    37:{'bootstrap','context','read','gen-deny','self-check'},38:{'scan'},39:{'bootstrap'},
    40:{'self-check'},41:{'status'},42:{'bootstrap','context'},43:{'scan','gen-deny'},
    44:{'read'},45:{'status','scan'},46:{'schedule'},47:{'self-check'},
    48:{'status','self-check','bootstrap'},
}
for _number in [3,5,13,14,25]:
    AT_PARTS[_number] = {'bootstrap','context','read','status','scan','gen-deny','self-check','verify'}
AT_PARTS = dict(sorted(AT_PARTS.items()))


def at(*cases):
    """Attach asserted AT command parts to executable unittest methods."""
    def attach(function):
        function.at_cases = list(cases)
        return function
    return attach


def fixture_guard(value):
    if not value or not Path(value).is_absolute():
        raise RuntimeFailure('test child OPS_HUB_ROOT must be an absolute temporary fixture')
    path = Path(value).resolve()
    roots = {Path(tempfile.gettempdir()).resolve(), Path('/private/tmp').resolve(), Path('/tmp').resolve()}
    if not any(path != root and root in path.parents for root in roots):
        raise RuntimeFailure('test child OPS_HUB_ROOT outside temporary directory')
    return path


class TraceResult(unittest.TextTestResult):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.traces = []
        self.failed_subtests = set()
    def _record(self, test, status, reason):
        method = getattr(test, test._testMethodName, None)
        cases = getattr(method, 'at_cases', [])
        for case in cases:
            ident, part = case
            for command_part in part.split('/'):
                self.traces.append(dict(id=ident, part=command_part, status=status, reason=test.id() + ': ' + reason))
    def addSuccess(self, test):
        super().addSuccess(test)
        self._record(test, 'pass', 'all assertions passed')
    def addFailure(self, test, err):
        super().addFailure(test, err)
        self._record(test, 'fail', self._exc_info_to_string(err, test))
    def addError(self, test, err):
        super().addError(test, err)
        self._record(test, 'fail', self._exc_info_to_string(err, test))
    def addSubTest(self, test, subtest, err):
        super().addSubTest(test, subtest, err)
        if err:
            self._record(test, 'fail', str(subtest) + ': ' + self._exc_info_to_string(err, test))
    def addSkip(self, test, reason):
        super().addSkip(test, reason)
        cases = getattr(getattr(test, test._testMethodName, None), 'at_cases', [])
        permitted = (str(reason).startswith('FS_CONDITION:') and bool(cases)
            and all(ident in {'AT-04','AT-07'} for ident,part in cases)
            and all(('AT04 variant' in str(reason)) if ident == 'AT-04' else any(marker in str(reason) for marker in ['V16','V17','V18']) for ident,part in cases))
        self._record(test, 'not_run' if permitted else 'fail', reason)


def execute_suite(filename, output):
    fixture_guard(os.environ.get('OPS_HUB_ROOT'))
    path = HARNESS / 'tests' / filename
    if path.parent != HARNESS / 'tests' or not path.is_file():
        raise RuntimeFailure('invalid suite path')
    sys.path.insert(0, str(path.parent))
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[path.stem] = module
    spec.loader.exec_module(module)
    suite = unittest.defaultTestLoader.loadTestsFromModule(module)
    result = unittest.TextTestRunner(verbosity=1, resultclass=TraceResult).run(suite)
    good = result.wasSuccessful() and result.testsRun > 0 and not any(t['status']=='fail' for t in result.traces)
    Path(output).write_bytes(json_bytes(dict(ok=good, tests=result.testsRun, traces=result.traces)))
    return 0 if good else 1


def _test_layout_override(source):
    """Text of <hub>/.ops-layout for OPS_TEST_LAYOUT, from the copied tests' layout fixture (None: default layout)."""
    path = source / 'tests' / 'layout_fixture.py'
    saved = list(sys.path)
    try:
        spec = importlib.util.spec_from_file_location('_ops_verify_layout_fixture', path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module.override_text(module.selected_layout())
    except (OSError, ImportError, ValueError, AttributeError) as exc:
        raise RuntimeFailure('test layout fixture unavailable') from exc
    finally:
        sys.path[:] = saved


def _fixture_hub(directory, override):
    """An empty hub in the test layout: only its override (if any) and its state directory."""
    fixture = Path(directory) / 'hub'
    fixture.mkdir(parents=True)
    if override is not None:
        (fixture / OVERRIDE_NAME).write_text(override, encoding='utf-8')
    try:
        load_layout(fixture).path('state_dir').mkdir(parents=True, exist_ok=True)
    except LayoutError as exc:
        raise RuntimeFailure('test layout is invalid') from exc
    return fixture


def suite_jobs(environ=None):
    """How many suites run at once: OPS_TEST_JOBS (1 to 32), else half the processors, at most 4."""
    value = (os.environ if environ is None else environ).get('OPS_TEST_JOBS', '')
    if not value:
        return max(1, min(4, (os.cpu_count() or 1) // 2))
    if not re.fullmatch(r'[0-9]{1,2}', value) or not 1 <= int(value) <= 32:
        raise RuntimeFailure('OPS_TEST_JOBS must be 1 to 32')
    return int(value)


def _run_suite(source, override, filename):
    """(trace value, failure or None) of one suite file, run in its own process against its own temporary hub."""
    def failed(reason):
        return dict(id='AT-30', part='suite:' + filename, status='fail', reason=reason)
    with tempfile.TemporaryDirectory(prefix='ops-core-') as directory:
        fixture = _fixture_hub(directory, override)
        fixture_guard(str(fixture))
        output = Path(directory) / 'trace.json'
        env = dict(os.environ)
        env.update(CHILD_GIT_ENV)
        env.update(OPS_HUB_ROOT=str(fixture), OPS_CORE_CHILD='1', PYTHONDONTWRITEBYTECODE='1')
        try:
            child = subprocess.run([sys.executable, '-B', str(source / 'lib/harness_verify.py'), '--suite', filename, str(output)],
                  env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=SUITE_TIMEOUT_SECONDS)
            value = json.loads(output.read_text()) if output.exists() else {}
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            return {}, failed(repr(exc))
        if child.returncode or not value.get('ok'):
            return value, failed((child.stderr or child.stdout or 'no executable tests')[-10000:])
        return value, None


def _core_at_source(source, *, suites=None):
    if os.environ.get('OPS_CORE_CHILD') == '1':
        raise RuntimeFailure('core recursion rejected')
    suites = suites or sorted(p.name for p in (source / 'tests').glob('test_*.py'))
    override = _test_layout_override(source)
    traces, failures, tests_run = [], [], 0
    # Each suite has its own process and temporary hub, so suites may run side by side. Results keep file order.
    with ThreadPoolExecutor(max_workers=suite_jobs()) as pool:
        for value, failure in pool.map(lambda filename: _run_suite(source, override, filename), suites):
            traces.extend(value.get('traces', []))
            tests_run += value.get('tests', 0)
            if failure is not None:
                failures.append(failure)
    results = []
    for number, parts in AT_PARTS.items():
        ident = 'AT-%02d' % number
        for part in sorted(parts):
            evidence = [t for t in traces if t['id'] == ident and t.get('part') == part]
            if not evidence:
                results.append(dict(id=ident, part=part, status='fail', reason='no executed assertion evidence'))
            else:
                status = 'fail' if any(t['status']=='fail' for t in evidence) else ('not_run' if any(t['status']=='not_run' for t in evidence) else 'pass')
                results.append(dict(id=ident, part=part, status=status, reason='; '.join(t['reason'] for t in evidence)))
    results.extend(failures)
    # This suite execution used only the arbitrary copied source tree.
    portable_ok = not failures and not any(r['status']=='fail' for r in results if r['id'] != 'AT-30')
    results = [r for r in results if not (r['id']=='AT-30' and r.get('part')=='verify')]
    results.append(dict(id='AT-30', part='verify', status='pass' if portable_ok else 'fail',
        reason=str(tests_run) + ' tests in ' + str(len(suites)) + ' suites executed from an arbitrary temporary code copy; optional integrations are not selected (AT-33 and the AT-34 writer part)'))
    return dict(mode='core', results=results), [], int(any(r['status']=='fail' for r in results))


def core(*, suites=None):
    if os.environ.get('OPS_CORE_CHILD') == '1':
        raise RuntimeFailure('core recursion rejected')
    with tempfile.TemporaryDirectory(prefix='ops-portable-core-') as directory:
        # The copy's directory name is arbitrary: nothing may depend on the core's own name.
        source = Path(directory) / 'arbitrary' / 'portable-core'
        source.mkdir(parents=True)
        for name in CORE_COPY_PARTS:
            if (HARNESS / name).is_dir():
                shutil.copytree(HARNESS / name, source / name, ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
        for name in CORE_COPY_FILES:
            if (HARNESS / name).is_file() and not (HARNESS / name).is_symlink():
                shutil.copyfile(HARNESS / name, source / name)
        return _core_at_source(source, suites=suites)


def policy_content_results(text, config):
    """Pure policy-token checks; caller supplies an already authorized body."""
    missing = [key for key,tokens in config['policy']['required_tokens'].items() if any(token not in text for token in tokens)]
    forbidden = [(i+1, pattern) for i,line in enumerate(text.splitlines()) if '않는다' not in line for pattern in config['policy']['forbidden_patterns'] if re.search(pattern, line)]
    return [dict(id='AT-32', part='policy-content', status='fail' if missing or forbidden else 'pass',
                 reason=json.dumps(dict(missing=missing, forbidden=forbidden), ensure_ascii=False))]


def policy_results(root, config, filename=POLICY_INPUT_NAMES[0], registry=None):
    # Until a parent-approved CLI input contract exists, a filename/env flag
    # cannot prove synthetic ownership. Do not open an arbitrary candidate.
    if registry is None:
        raise PolicyBlocked('policy file input has no approved protected-reader provenance')
    if filename not in POLICY_INPUT_NAMES:
        raise PolicyBlocked('policy-file must be an exact root policy basename from the approved set')
    from ops_runtime_core import read_hub_text
    text = read_hub_text(root, registry, filename, policy=True, policy_paths=POLICY_INPUT_NAMES)
    if text is None:
        return [dict(id='AT-32', part='policy-content', status='fail', reason='policy file missing')]
    return policy_content_results(text, config)


def schedule_result(root, payload, executor, entry=None):
    """AT-46: the schedule runs the hub's core entrypoint (layout.core_entry()) with scan --log."""
    argv = payload.get('ProgramArguments')
    env = payload.get('EnvironmentVariables', {})
    expected = [str(entry or load_layout(Path(root)).core_entry()), 'scan', '--log']
    good = (argv == expected and env.get('OPS_HUB_ROOT') == str(root) and isinstance(env.get('PATH'), str)
            and bool(env['PATH']) and Path(executor).is_absolute())
    return dict(id='AT-46', part='schedule', status='pass' if good else 'fail',
                reason='definition argv/root/PATH/executor checked; no scheduler executed')


def run(hub_root, registry, config, options):
    mode = options.get('mode', 'core')
    root = Path(hub_root)
    if mode in ('core', 'all'):
        return core()
    if mode in ('env-contract', 'env-contract-policy'):
        if options.get('policy_file'):
            results = policy_results(root, config, options['policy_file'], registry)
        else:
            from ops_runtime_core import read_canonical_root_policy
            text = read_canonical_root_policy(root)
            results = policy_content_results(text, config) if text is not None else [dict(id='AT-32', part='policy-content', status='fail', reason='canonical policy missing')]
        if not options.get('policy_file'):
            selected = None
            try:
                from ops_runtime_core import read_harness_input_bytes
                raw_executor = read_harness_input_bytes(root, 'executor')
                if raw_executor is None:
                    raise RuntimeFailure('executor missing')
                executor = raw_executor.decode('utf-8', errors='strict').strip()
                selected = Path(executor) if Path(executor).is_absolute() else root / executor
                # `-c` puts the folder `ops verify` runs in on sys.path; the probe takes it off before importing.
                child = subprocess.run([str(selected), '-c', STRIP_CWD_FROM_SYS_PATH + 'import yaml'],
                                       capture_output=True, timeout=10)
                from ops_runtime_cli import resolve_hub_root
                resolved = resolve_hub_root(entrypoint=HARNESS / 'bin/ops', environ={})
                good = child.returncode == 0 and resolved.resolve() == root.resolve()
                results.append(dict(id='AT-31', part='env-contract', status='pass' if good else 'fail', reason='executor and dependency probe'))
            except (OSError, RuntimeFailure, subprocess.SubprocessError) as exc:
                results.append(dict(id='AT-31', part='env-contract', status='fail', reason=repr(exc)))
            from ops_runtime_core import read_harness_input_bytes
            raw_schedule = read_harness_input_bytes(root, 'schedule')
            if raw_schedule is not None:
                try:
                    payload = plistlib.loads(raw_schedule)
                    results.append(schedule_result(root, payload, str(selected) if selected is not None else ''))
                except Exception as exc:
                    results.append(dict(id='AT-46', part='schedule', status='fail', reason=repr(exc)))
        return dict(mode=mode, results=results), [], int(any(r['status']=='fail' for r in results))
    if mode in ('scan', 'project') and not options.get('confirmed'):
        raise UsageError('explicit --confirmed target and action required')
    if mode == 'scan':
        from scan_registry import run as scan
        before = registry.revision
        report = root / hub_layout(root).output_rel('registry_report')
        scan(root, registry, config, {})
        first = report.read_bytes()
        scan(root, registry, config, {})
        good = first == report.read_bytes()
        registry.assert_unchanged()
        return dict(mode=mode, results=[dict(id='AT-15', part='scan', status='pass' if good else 'fail', reason='two scans: identical output and registry=' + before)]), [], int(not good)
    if mode == 'project':
        name = options.get('project')
        unit = registry.unit(name)
        if requires_confirmation(registry.applied_sensitivity(name)):
            raise PolicyBlocked('high project verification blocked')
        from ops_runtime_core import PolicyGuard
        guard = PolicyGuard(root, registry)
        canonical_cwd = guard.validate_path(name, '.')
        argv = config['verify']['projects'].get(name)
        if not argv or not canonical_cwd.is_dir():
            return dict(mode=mode, results=[dict(id='AT-30', part='project', status='fail', reason='project command or target unavailable')]), [], 1
        try:
            with guard.pin_unit_directory(name) as (canonical_cwd, directory_fd):
                if options.get('_before_project_exec'):
                    options['_before_project_exec']()  # direct Python DI only
                guard.revalidate_unit_directory(name, canonical_cwd, directory_fd)
                child = subprocess.run(argv, pass_fds=(directory_fd,),
                    preexec_fn=lambda: os.fchdir(directory_fd),
                    stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=180)
                result = dict(id='AT-30', part='project', status='pass' if child.returncode == 0 else 'fail', reason='exit=' + str(child.returncode))
        except (OSError, subprocess.SubprocessError) as exc:
            result = dict(id='AT-30', part='project', status='fail', reason=repr(exc))
        return dict(mode=mode, results=[result]), [], int(result['status']=='fail')
    raise UsageError('unknown verification mode')


if __name__ == '__main__':
    if len(sys.argv) == 4 and sys.argv[1] == '--suite':
        raise SystemExit(execute_suite(sys.argv[2], sys.argv[3]))
    if sys.argv[1:] == ['--core-run']:
        data, _, code = core()
        print(json.dumps(data, ensure_ascii=False, indent=2))
        raise SystemExit(code)
    raise SystemExit(2)

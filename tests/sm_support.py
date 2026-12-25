"""Synthetic session-manager hubs on the real core. Never run commands against an operational hub.

The core under test is this repository (tests/..). Hub paths come from layout_fixture, so
OPS_TEST_LAYOUT=default|legacy picks the layout. Fixed fixture dates are synthetic (2030s); SESSION_LOG
block dates are relative to today because log rollover and the hub basis pick blocks by date.
"""
import datetime
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

sys.dont_write_bytecode = True
_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import layout_fixture as lf  # noqa: E402  (also puts lib/ on sys.path)
import yaml  # noqa: E402

ROOT = lf.REPO
CANARY = 'SM_SYNTHETIC_PROTECTED_CANARY'
# Test children never read the caller's git configuration; HOME stays as it is.
CHILD_ENV = {'GIT_CONFIG_GLOBAL': '/dev/null', 'GIT_CONFIG_NOSYSTEM': '1', 'PYTHONDONTWRITEBYTECODE': '1'}
COPY_NAME = 'synthetic-core'
CONTEXT = '''# CONTEXT

> 마지막 업데이트: 2031-03-30 19:00 | codex

## 현재 목표
safe goal
### 하위 제목
nested
## 다음 할 일
- [ ] pending
- [x] completed
## 진행 중 브랜치
- main
## 열린 질문
- [ ] unresolved
## 완료된 것
- [x] old done
## 마지막 세션 요약
summary
'''
DECISIONS = '''# DECISIONS

## D-0003 · 2031-03-30 · partial
**합의:** fixture
**결정:** keep remaining scope
**기각/보류:** 없음
**이유:** fixture
**상태:** 부분 대체됨(→D-0004: only one range)

## D-0002 · 2031-03-29 · superseded
- **상태:** 대체됨(→D-0003)

## D-0001 · 2031-03-28 · historical valid
- **합의:** fixture
- **결정:** preserved bytes
- **상태:** 유효.
'''


def days_ago(days):
    """A SESSION_LOG date relative to the real clock (never in the future)."""
    return (datetime.date.today() - datetime.timedelta(days=days)).isoformat()


LOG_DATE = days_ago(5)
LOG = '# SESSION LOG\n\n---\n### ' + LOG_DATE + ' 12:00 | codex\n\n**목표:** old\n**요약:** historical summary\n'
BODY = '**목표:** synthetic\n**완료:** fixture only\n**미완료:** production\n**결정:** none\n**검증:** 격리 fixture\n**요약:** synthetic summary\n'
HANDOFF = (('CONTEXT.md', CONTEXT), ('DECISIONS.md', DECISIONS), ('SESSION_LOG.md', LOG))

hub_layout = lf.hub_layout
registry_path = lf.registry_path
hub_doc = lf.hub_doc
output_path = lf.output_path


def unit(name, path=None, **overrides):
    value = dict(name=name, primary_path=path or name, purpose='synthetic fixture',
                 kind='project', lifecycle='active', sensitivity='low',
                 handoff_docs=['AGENTS.md', 'CONTEXT.md', 'DECISIONS.md', 'SESSION_LOG.md'],
                 do_not_read=[], git={'repo': False}, instructions='owner', restrictions=[])
    value.update(overrides)
    return value


def registry(root, units, **meta):
    metadata = dict(version=1, kinds=['project'], lifecycles=['active', 'archived', 'reference', 'hazardous'],
                    sensitivity_levels=['low', 'med', 'high'], default_deny=[])
    metadata.update(meta)
    text = yaml.safe_dump(dict(meta=metadata, units=units), allow_unicode=True, sort_keys=False)
    return lf.write_registry_text(root, text)


def config_path(root):
    return hub_layout(root).path('config')


def write_config(root, text):
    path = config_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def hub(root, units=None, config=None, **meta):
    """A hub in the selected layout: executor, root policy, config, registry, unit and hub handoff documents."""
    root = Path(root)
    layout = lf.prepare_hub(root)
    (root / 'AGENTS.md').write_text('# Synthetic root policy\n')
    write_config(root, yaml.safe_dump(config or {'version': 1, 'deny_targets': []}))
    units = units if units is not None else [unit('alpha')]
    registry(root, units, **meta)
    for item in units:
        directory = root / item['primary_path']
        directory.mkdir(parents=True, exist_ok=True)
        (directory / 'AGENTS.md').write_text('# synthetic unit rules\n')
        for name, body in HANDOFF:
            (directory / name).write_text(body)
    for name, body in HANDOFF:
        (root / layout.hub_doc_rel(name)).write_text(body)
    return root


def copy_core(root, name=COPY_NAME):
    """The whole core (lib, bin, skills, templates) copied to <hub>/<name>; tools run from it use its bin/ops."""
    return lf.copy_core_tree(Path(root) / name)


def child_env(root, env=None):
    proc_env = dict(os.environ, OPS_HUB_ROOT=str(root), **CHILD_ENV)
    if env:
        proc_env.update(env)
    return proc_env


def run(root, tool, *args, stdin=None, env=None, core=None):
    source = Path(core) if core is not None else ROOT
    return subprocess.run([sys.executable, str(source / 'bin' / tool), *map(str, args)],
                          input=stdin, text=True, capture_output=True, timeout=45, env=child_env(root, env))


# Runs sm-* tools one after another in a single process: every run executes the tool's file from the start, and the
# `ops` calls it makes are answered by the core's own CLI in this process. Nothing is left out but the start of
# four interpreters per run, so a test can close a session a hundred times. stdin: a JSON list of runs.
_RUN_MANY = r'''
import contextlib, io, json, os, runpy, subprocess, sys, types
sys.dont_write_bytecode = True
source = sys.argv[1]
sys.path.insert(0, source + '/lib')
import harness_bridge, ops_runtime_cli
def answer(argv, env, **_):
    assert os.path.basename(argv[0]) == 'ops' and env['OPS_HUB_ROOT'] == os.environ['OPS_HUB_ROOT'], argv
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = ops_runtime_cli.main(argv[1:])
    return types.SimpleNamespace(returncode=code, stdout=out.getvalue(), stderr='')
harness_bridge.subprocess = types.SimpleNamespace(run=answer, TimeoutExpired=subprocess.TimeoutExpired)
class Input(io.TextIOWrapper):
    def isatty(self): return False
results = []
for tool, args, text in json.load(sys.stdin):
    out, err, code = io.StringIO(), io.StringIO(), 0
    sys.argv, sys.stdin = [tool] + args, Input(io.BytesIO(text.encode('utf-8')), encoding='utf-8')
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            runpy.run_path(source + '/bin/' + tool, run_name='__main__')
        except SystemExit as exc:
            code = exc.code or 0
    results.append([code, out.getvalue(), err.getvalue()])
sys.__stdout__.write(json.dumps(results))
'''


def run_many(root, runs, env=None, core=None):
    """runs: (tool, args, stdin text or None) in order; returns a CompletedProcess for each."""
    source = Path(core) if core is not None else ROOT
    runs = [(tool, [str(a) for a in args], stdin or '') for tool, args, stdin in runs]
    done = subprocess.run([sys.executable, '-B', '-c', _RUN_MANY, str(source)], input=json.dumps(runs), text=True,
                          capture_output=True, timeout=300, env=child_env(root, env))
    if done.returncode:
        raise AssertionError('the tools could not be run: ' + done.stderr[-2000:])
    return [subprocess.CompletedProcess([tool] + args, *result)
            for (tool, args, _), result in zip(runs, json.loads(done.stdout))]


def ops(root, *args, core=None):
    source = Path(core) if core is not None else ROOT
    return subprocess.run([str(source / 'bin' / 'ops'), *args], text=True, capture_output=True, timeout=45,
                          env=child_env(root))


def snapshot(paths):
    return {str(p): (hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mtime_ns) for p in paths}

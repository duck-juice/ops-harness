"""Portable synthetic fixture builder; no live registry or service is consulted.

Every hub path comes from layout_fixture (OPS_TEST_LAYOUT=default|legacy picks the layout).
"""
import os
import subprocess
import sys
from pathlib import Path

sys.dont_write_bytecode = True
_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import layout_fixture as lf  # noqa: E402  (also puts lib/ on sys.path)
import yaml  # noqa: E402

HARNESS = lf.REPO
CANARY = 'SYNTHETIC_PROTECTED_CANARY_V2'
# Test children never read the caller's git configuration (E4); HOME stays as it is.
CHILD_ENV = {'GIT_CONFIG_GLOBAL': '/dev/null', 'GIT_CONFIG_NOSYSTEM': '1', 'PYTHONDONTWRITEBYTECODE': '1'}

# Layout helpers shared with tests that need a hub path.
hub_layout = lf.hub_layout
registry_path = lf.registry_path
hub_doc = lf.hub_doc
output_path = lf.output_path
input_path = lf.input_path
core_path = lf.core_path


def unit(name='alpha', primary_path=None, **overrides):
    value = dict(name=name, primary_path=primary_path or name, purpose='synthetic routing fixture', kind='project', lifecycle='active', sensitivity='low', handoff_docs=['AGENTS.md', 'CONTEXT.md', 'SESSION_LOG.md'], do_not_read=[])
    value.update(overrides)
    return value


def registry_document(units=(), **meta):
    metadata = dict(version=1, kinds=['project'], lifecycles=['inbox', 'active', 'maintenance', 'reference', 'archived', 'hazardous'], sensitivity_levels=['low', 'med', 'high'], default_deny=[])
    metadata.update(meta)
    return dict(meta=metadata, units=list(units))


def write_registry(root, units=(), **meta):
    raw = yaml.safe_dump(registry_document(units, **meta), allow_unicode=True, sort_keys=False).encode('utf-8')
    lf.write_registry_text(root, raw)
    return raw


def create_hub(root, units=(), copy_code=False, **meta):
    """A synthetic hub in the selected layout: executor, state and hub handoff directories, registry.

    copy_code copies the core (lib, bin, skills, templates) to the layout's default core name under root.
    """
    root = Path(root)
    lf.prepare_hub(root, copy_core=copy_code)
    write_registry(root, units, **meta)
    return root


def write_body(root, path, text='synthetic safe body'):
    target = Path(root) / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding='utf-8')
    return target


def child_env(root=None, env_overrides=None):
    env = os.environ.copy()
    env.update(CHILD_ENV)
    if root is not None:
        env['OPS_HUB_ROOT'] = str(root)
    if env_overrides:
        env.update(env_overrides)
    return env


def run_ops(root, *args, dispatcher=True, env_overrides=None, source=HARNESS):
    env = child_env(root, env_overrides)
    argv = ['bash', str(Path(source) / 'bin/ops')] if dispatcher else [sys.executable, '-B', str(Path(source) / 'lib/ops_runtime_cli.py')]
    return subprocess.run(argv + list(args), env=env, capture_output=True, text=True, timeout=30, check=False)


def ledger_rows(root):
    return lf.ledger_rows(root)

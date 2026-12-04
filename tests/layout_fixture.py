"""Synthetic hub layouts for tests. OPS_TEST_LAYOUT=default|legacy picks the layout; no yaml, no live hub.

default: <hub>/<core>(이름 'core') + layout.defaults 경로(등록부·상태는 코어 밖).
legacy : <hub>/.ops-layout = LEGACY_OVERRIDE. 코어 자리(.ops-harness)에 등록부·실행기·상태가 들어간다.
All paths come from harness_layout; directory names of the default layout are never spelled here.
"""
import json
import os
import shutil
import sys
from pathlib import Path

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parents[1]
LIB = REPO / 'lib'
if str(LIB) not in sys.path:
    sys.path.insert(0, str(LIB))

import harness_layout  # noqa: E402
from harness_layout import OVERRIDE_NAME, ENTRY_NAME, load_layout  # noqa: E402

LAYOUTS = ('default', 'legacy')
DEFAULT_CORE_NAME = 'core'
LEGACY_CORE_NAME = '.ops-harness'
CORE_PARTS = ('lib', 'bin', 'skills', 'templates')
# Same keys as the hub-style example in the layout contract; the schedule label is synthetic.
LEGACY_OVERRIDE = {
    'registry': LEGACY_CORE_NAME + '/registry.yaml',
    'config': LEGACY_CORE_NAME + '/config.yaml',
    'executor': LEGACY_CORE_NAME + '/executor',
    'hub_handoff_dir': LEGACY_CORE_NAME,
    'state_dir': LEGACY_CORE_NAME,
    'ledger_dir': LEGACY_CORE_NAME + '/ledger',
    'logs_dir': LEGACY_CORE_NAME + '/logs',
    'backups_dir': LEGACY_CORE_NAME + '/backups',
    'policy_snapshot_dir': LEGACY_CORE_NAME + '/policy-snapshot',
    'registry_report': LEGACY_CORE_NAME + '/REGISTRY.md',
    'schedule': LEGACY_CORE_NAME + '/launchd/com.example.ops-scan.plist',
    'allow_core_writes': 'yes',
}
MINIMAL_REGISTRY = (
    'meta:\n  version: 1\n  kinds: [project]\n'
    '  lifecycles: [inbox, active, maintenance, reference, archived, hazardous]\n'
    '  sensitivity_levels: [low, med, high]\n  default_deny: []\nunits: []\n'
)


def selected_layout(environ=None):
    env = os.environ if environ is None else environ
    mode = env.get('OPS_TEST_LAYOUT', 'default') or 'default'
    if mode not in LAYOUTS:
        raise ValueError('OPS_TEST_LAYOUT must be one of: ' + ', '.join(LAYOUTS))
    return mode


def render_override(mapping):
    return ''.join('%s=%s\n' % (key, value) for key, value in mapping.items())


def override_text(mode=None):
    """Text of <hub>/.ops-layout for the layout, or None when the layout writes no override."""
    mode = mode or selected_layout()
    return render_override(LEGACY_OVERRIDE) if mode == 'legacy' else None


def default_core_name(mode=None):
    return LEGACY_CORE_NAME if (mode or selected_layout()) == 'legacy' else DEFAULT_CORE_NAME


def write_override(root, content):
    """Write <root>/.ops-layout from text, bytes or a key->value mapping."""
    if isinstance(content, dict):
        content = render_override(content)
    data = content.encode('utf-8') if isinstance(content, str) else bytes(content)
    path = Path(root) / OVERRIDE_NAME
    path.write_bytes(data)
    return path


def copy_core_tree(destination):
    """Copy the core's lib, bin, skills and templates (no bytecode) to destination."""
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=True)
    ignore = shutil.ignore_patterns('__pycache__', '*.pyc')
    for part in CORE_PARTS:
        source = REPO / part
        if source.is_dir():
            shutil.copytree(source, destination / part, ignore=ignore, symlinks=True, dirs_exist_ok=True)
    return destination


def link_entrypoint(root, core_name=None, mode=None):
    """<root>/ops -> <core>/bin/ops (relative link), the way a receiver's hub calls the core."""
    link = Path(root) / ENTRY_NAME
    link.symlink_to(Path(core_name or default_core_name(mode)) / 'bin' / ENTRY_NAME)
    return link


def prepare_hub(root, copy_core=False, core_name=None, *, mode=None, executor=None, registry_text=None):
    """Lay out a synthetic hub and return its Layout.

    executor: interpreter line for the layout's executor file (default sys.executable, False skips).
    registry_text: when given, written to the layout's registry path.
    """
    root = Path(root)
    mode = mode or selected_layout()
    root.mkdir(parents=True, exist_ok=True)
    text = override_text(mode)
    if text is not None:
        write_override(root, text)
    name = core_name or default_core_name(mode)
    if copy_core:
        copy_core_tree(root / name)
    layout = load_layout(root)
    for key in ('registry', 'executor'):
        layout.path(key).parent.mkdir(parents=True, exist_ok=True)
    for key in ('state_dir', 'hub_handoff_dir'):
        layout.path(key).mkdir(parents=True, exist_ok=True)
    if executor is not False:
        layout.path('executor').write_text((executor or sys.executable) + '\n', encoding='utf-8')
    if registry_text is not None:
        write_registry_text(root, registry_text)
    return layout


def write_registry_text(root, text):
    path = registry_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = text.encode('utf-8') if isinstance(text, str) else bytes(text)
    path.write_bytes(data)
    return path


def hub_layout(root):
    return load_layout(Path(root))


def core_path(root, core_name=None, mode=None):
    return Path(root) / (core_name or default_core_name(mode))


def registry_path(root):
    return hub_layout(root).path('registry')


def hub_doc(root, name):
    return Path(root) / hub_layout(root).hub_doc_rel(name)


def output_path(root, kind):
    return Path(root) / hub_layout(root).output_rel(kind)


def input_path(root, kind):
    return Path(root) / hub_layout(root).input_rel(kind)


def ledger_rows(root):
    path = output_path(root, 'high_confirm')
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def reserved_samples(layout):
    """Unit paths that registration must reject: each reserved path, its ancestors, a child, a case variant."""
    samples = []
    for item in layout.reserved_paths():
        parts = item.split('/')
        candidates = ['/'.join(parts[:n]) for n in range(1, len(parts))]
        candidates += [item, item + '/x', item.swapcase()]
        for candidate in candidates:
            if candidate not in samples:
                samples.append(candidate)
    return tuple(samples)


def clear_layout_cache():
    harness_layout.clear_cache()

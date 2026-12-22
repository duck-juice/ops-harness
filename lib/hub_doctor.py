"""`ops doctor`: a read-only diagnosis of the hub. It writes nothing, starts no scan and never prints a document body.

Every item is {id, status, reason}; status is pass, warn, fail or not_run. One failed part does not hide the
others: an item that needs a broken part is not_run. bin/ops answers with the same shape before Python starts
when the layout or the executor is unusable, so ITEMS must match the list there (tests/test_doctor.py compares).
"""
import sys
sys.dont_write_bytecode = True
import os  # noqa: E402
import re  # noqa: E402
import stat  # noqa: E402
import subprocess  # noqa: E402

import entry_guard  # noqa: E402
import gen_skill_links  # noqa: E402
import harness_layout  # noqa: E402
from harness_config import config_missing, load_config  # noqa: E402
from harness_verify import policy_content_results  # noqa: E402
from hub_init import IMPORT_PROBE  # noqa: E402
from ops_runtime_core import (RuntimeFailure, hub_layout, load_hub_registry, read_canonical_root_policy,  # noqa: E402
                              read_harness_input_bytes)

ITEMS = ('executor', 'layout', 'registry', 'config', 'policy', 'state', 'entry', 'skill-links', 'deny-journal',
         'version')
VERSION_RE = re.compile(r'[0-9]+\.[0-9]+\.[0-9]+')
PROBE_SECONDS = 10
MAX_REASON = 600
STATE_KEYS = ('state_dir', 'ledger_dir', 'logs_dir', 'backups_dir', 'policy_snapshot_dir', 'hub_handoff_dir',
              'projects_dir')


def core_version():
    """The version in the core's VERSION file, or None (cores before 0.2.0 have no such file)."""
    try:
        text = (harness_layout.core_dir() / 'VERSION').read_text(encoding='ascii').strip()
    except (OSError, UnicodeError):
        return None
    return text if VERSION_RE.fullmatch(text) else None


def _cause(exc):
    """One printable line about a failure: the message, and the schema's own reason when it is a plain ValueError.

    A YAML error quotes the file, so only its class name is shown.
    """
    text = str(exc) or type(exc).__name__
    cause = exc.__cause__
    if cause is not None:
        text += ': ' + (str(cause) if type(cause) is ValueError else type(cause).__name__)
    return text


def _executor(root, layout):
    line = entry_guard._read_executor_line(str(layout.path('executor')))
    program = line if os.path.isabs(line) else os.path.join(str(root), line)
    if not os.path.isfile(program) or not os.access(program, os.X_OK):
        return 'fail', 'the executor file names a program that cannot run; run init again'
    # From the root folder: python -c puts the current folder on the import path.
    done = subprocess.run([program, '-B', '-c', IMPORT_PROBE], cwd='/', stdin=subprocess.DEVNULL,
                          capture_output=True, timeout=PROBE_SECONDS)
    if done.returncode:
        return 'fail', 'the executor is older than Python 3.9 or cannot import yaml; run init again'
    return 'pass', 'Python 3.9 or newer with every import the core needs'


def _policy(root, config):
    text = read_canonical_root_policy(root)
    if text is None:
        return 'fail', harness_layout.POLICY_FILE + ' is missing from the hub root'
    result = policy_content_results(text, config)[0]
    return ('pass', 'required tokens present') if result['status'] == 'pass' else ('fail', result['reason'])


def _state(root, layout):
    missing, bad = [], []
    for key in STATE_KEYS:
        path = str(root)
        for part in layout.rel(key).split('/'):
            path = os.path.join(path, part)
            try:
                mode = os.lstat(path).st_mode
            except FileNotFoundError:
                missing.append(layout.rel(key))
                break
            if not stat.S_ISDIR(mode):
                bad.append(layout.rel(key))
                break
    if bad:
        return 'fail', 'not a real folder (a symlink or a file): ' + ', '.join(bad)
    if layout.rel('state_dir') in missing:
        return 'fail', 'missing: ' + ', '.join(missing) + '; run init again'
    if missing:
        return 'warn', 'missing: ' + ', '.join(missing) + '; run init again'
    return 'pass', 'folders present'


def _entry(root):
    link = root / harness_layout.ENTRY_NAME
    own = harness_layout.core_dir() / 'bin' / harness_layout.ENTRY_NAME
    if not os.path.lexists(link):
        return 'fail', 'the entry link ops is missing from the hub root; run init again'
    if not link.is_symlink() or not link.exists() or not os.path.samefile(link, own):
        return 'fail', 'ops in the hub root does not lead to this core'
    pointer, policy = root / harness_layout.POINTER_FILE, root / harness_layout.POLICY_FILE
    if not pointer.exists() or not policy.exists() or not os.path.samefile(pointer, policy):
        return 'warn', '%s does not lead to %s, so Claude Code may not read the hub policy' % (
            harness_layout.POINTER_FILE, harness_layout.POLICY_FILE)
    return 'pass', 'ops leads to this core and the policy pointer is in place'


def _skill_links(root, layout):
    owned = gen_skill_links.parse_ledger(read_harness_input_bytes(str(root), gen_skill_links.LEDGER_KIND))
    problems = gen_skill_links.link_problems(root, layout, owned)
    if problems:
        return 'warn', '; '.join(problems) + '; run gen-skill-links'
    return 'pass', 'links match the ledger'


def _deny_journal(root, layout):
    if os.path.lexists(root / layout.output_rel('deny_pending')):
        return 'fail', 'an unfinished gen-deny run left its journal; run ops gen-deny again'
    return 'pass', 'no unfinished gen-deny run'


def _version():
    version = core_version()
    return ('pass', version) if version else ('warn', 'the core has no readable VERSION file')


def _guarded(check, *args):
    try:
        status, reason = check(*args)
    except Exception as exc:  # noqa: BLE001 - one broken part must not hide the others
        status, reason = 'fail', _cause(exc)
    reason = ''.join(c if c.isprintable() else ' ' for c in str(reason))
    return status, reason if len(reason) <= MAX_REASON else reason[:MAX_REASON - 3] + '...'


def diagnose(root):
    """(data, exit code) for the hub root; never raises for a broken hub."""
    found = {}
    layout = config = None

    def record(name, check, *args, needs=True):
        found[name] = _guarded(check, *args) if needs else ('not_run', 'needs a part that failed')

    def read_layout():
        nonlocal layout
        try:
            layout = harness_layout.load_layout(root)
        except harness_layout.LayoutError as exc:
            return 'fail', str(exc)
        hub_layout(root)
        return 'pass', 'defaults and .ops-layout' if layout.overridden else 'defaults'

    def read_registry():
        if not layout.path('registry').is_file():
            return 'fail', 'no registry at %s; is this the hub root?' % layout.rel('registry')
        registry = load_hub_registry(root)
        return 'pass', '%d projects' % len(registry.units)

    def read_config():
        nonlocal config
        config = load_config(root)
        return 'pass', 'no config file; shared defaults' if config_missing(root) else 'config file is valid'

    record('layout', read_layout)
    ready = layout is not None
    record('executor', lambda: _executor(root, layout), needs=ready)
    record('registry', read_registry, needs=ready)
    record('config', read_config, needs=ready)
    record('policy', lambda: _policy(root, config), needs=config is not None)
    record('state', lambda: _state(root, layout), needs=ready)
    record('entry', _entry, root)
    record('skill-links', lambda: _skill_links(root, layout), needs=ready)
    record('deny-journal', lambda: _deny_journal(root, layout), needs=ready)
    record('version', _version)
    results = [dict(id=name, status=found[name][0], reason=found[name][1]) for name in ITEMS]
    return dict(results=results), int(any(r['status'] == 'fail' for r in results))


def run(hub_root, registry, config, options):
    data, code = diagnose(harness_layout.Path(hub_root))
    return data, [], code



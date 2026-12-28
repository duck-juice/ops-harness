"""SM's only adapter to the harness. Registry/config/policy stay core-owned.

Core modules are imported from this file's own directory (the flattened core lib). Hub root and every
hub path come from harness_layout: OPS_HUB_ROOT or the core's parent, no PATH lookup, no upward search.
In-process core symbols used here: hub_layout, load_hub_registry, read_hub_text, read_hub_bytes, PolicyGuard,
archive_of, is_decisions, bounded_section, harness_config.load_config, harness_decisions.parse,
portfolio_status.parse_session_log.
"""
import argparse
import hashlib
import importlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

import harness_layout
from harness_layout import LayoutError, POLICY_FILE
from harness_paths import canonical

CORE_LIB = Path(__file__).resolve().parent
CORE_DIR = CORE_LIB.parent


class ConsumerFailure(Exception):
    pass


def hub_root():
    """Same resolution as the ops CLI, then the layout's registry file must exist. No fallback."""
    explicit = 'OPS_HUB_ROOT' in os.environ
    if Path(harness_layout.__file__).resolve().parent != CORE_LIB:
        raise ConsumerFailure('E_INTERNAL: core provenance mismatch')
    try:
        root = harness_layout.hub_root(os.environ)
    except LayoutError as exc:
        if explicit:
            raise ConsumerFailure('E_REGISTRY_INVALID: invalid OPS_HUB_ROOT; no fallback') from exc
        raise ConsumerFailure('E_REGISTRY_INVALID: hub root unavailable') from exc
    try:
        harness_layout.load_defaults()
    except LayoutError as exc:
        raise ConsumerFailure('E_INTERNAL: runtime core unavailable') from exc
    try:
        layout = harness_layout.load_layout(root)
    except LayoutError as exc:
        raise ConsumerFailure('E_REGISTRY_INVALID: hub layout is invalid') from exc
    try:
        present = layout.path('registry').is_file()
    except OSError:
        present = False
    if not present:
        raise ConsumerFailure('E_REGISTRY_INVALID: invalid OPS_HUB_ROOT; no fallback' if explicit
                              else 'E_REGISTRY_INVALID: hub root unavailable')
    return root


def session_folder(root, path, registry, layout):
    """The folder a tool was pointed at, whatever name the hub was opened under. The path of a document in it does
    as well. Names decide, those in the registry included, never the disk: asking whether it is a folder would tell
    a denied folder that is there from one that is not."""
    folder = harness_layout.under_root(root, path)
    if folder.suffix != '.md':
        return folder
    folders = [root, root / layout.rel('hub_handoff_dir')] + [root / unit.primary_path for unit in registry.units]
    if canonical(folder) in map(canonical, folders) or (folder.parent == root and folder.name not in harness_layout.ROOT_FILES):
        return folder
    return folder.parent


def _core_module(name):
    if not (CORE_LIB / 'ops_runtime_core.py').is_file():
        raise ConsumerFailure('E_INTERNAL: harness core unavailable; no local policy fallback')
    if str(CORE_LIB) not in sys.path:
        sys.path.insert(0, str(CORE_LIB))
    try:
        module = importlib.import_module(name)
    except ImportError as exc:
        raise ConsumerFailure('E_INTERNAL: shared harness dependency unavailable') from exc
    # A long-running Python consumer must not silently reuse another core's modules.
    if Path(module.__file__).resolve().parent != CORE_LIB:
        raise ConsumerFailure('E_INTERNAL: core provenance mismatch')
    return module


def core_modules(root=None):
    """(ops_runtime_core, harness_config, harness_decisions) from this core; root is accepted for callers."""
    return _core_module('ops_runtime_core'), _core_module('harness_config'), _core_module('harness_decisions')


def configuration(root=None):
    root = root or hub_root()
    return core_modules(root)[1].load_config(root)


ERROR_CODES = frozenset(('E_USAGE','E_UNIT_NOT_FOUND','E_POLICY_BLOCKED','E_BODY_READ_ERROR',
                         'E_REGISTRY_INVALID','E_CONFIG_INVALID','E_BOUNDS_EXCEEDED','E_INTERNAL'))


class OpsClient:
    def __init__(self, root=None):
        self.root = root or hub_root()
        self.revision = None
        self.warnings = []

    def call(self, command, *positional, confirm_high=None, section=None):
        argv = [str(CORE_DIR / 'bin' / harness_layout.ENTRY_NAME), command, *positional, '--json']
        if confirm_high is not None:
            argv += ['--confirm-high', confirm_high]
        if section is not None:
            argv += ['--section', section]
        try:
            result = subprocess.run(argv, env=dict(os.environ, OPS_HUB_ROOT=str(self.root)),
                                    capture_output=True, text=True, timeout=60)
        except (OSError, subprocess.TimeoutExpired, UnicodeError) as exc:
            raise ConsumerFailure('ops %s unavailable: %s' % (command, type(exc).__name__)) from exc
        try:
            # The producer owes exactly one JSON line. Never display failed stdout.
            # Only LF ends it: JSON strings may carry U+2028 and the other separators raw, and
            # str.splitlines would cut the line there.
            lines = result.stdout.split('\n')
            if lines and lines[-1] == '':
                lines.pop()
            if len(lines) != 1:
                raise ValueError('not a single JSON line')
            envelope = json.loads(lines[0])
            if not isinstance(envelope, dict):
                raise ValueError('not an object')
            version = envelope.get('schema_version')
            if not isinstance(version, str) or not re.fullmatch(r'2\.\d+', version):
                raise ValueError('unsupported schema major')
            if envelope.get('command') != command:
                raise ValueError('command mismatch')
            if result.returncode != 0 or 'error' in envelope:
                error = envelope.get('error')
                code = error.get('code') if isinstance(error, dict) else None
                code = code if isinstance(code, str) and code in ERROR_CODES else 'invalid error code'
                raise ConsumerFailure('ops %s failed: exit=%d %s' % (command, result.returncode, code))
            revision = envelope.get('registry_revision')
            if not isinstance(revision, str) or not re.fullmatch(r'sha256:[0-9a-f]{64}', revision):
                raise ValueError('invalid registry revision')
            if self.revision is not None and revision != self.revision:
                raise ValueError('registry changed between calls')
            data, warnings = envelope['data'], envelope['warnings']
            if not isinstance(data, dict) or not isinstance(warnings, list):
                raise ValueError('invalid success data')
            if any(not isinstance(w, dict) or not isinstance(w.get('code'), str)
                   or not isinstance(w.get('message'), str) for w in warnings):
                raise ValueError('invalid warnings')
        except (ValueError, KeyError, TypeError) as exc:
            raise ConsumerFailure('ops %s invalid response: %s' % (command, exc)) from exc
        self.revision = revision
        self.warnings.extend(warnings)
        return data


class HandoffSource:
    """A unit goes bootstrap -> exact context -> read. The hub handoff (Q4) is separate."""
    def __init__(self, target=None, hub=False, confirm_high=None):
        self.root = hub_root()
        self.client = OpsClient(self.root)
        projection = self.client.call('bootstrap').get('units')
        if not isinstance(projection, list) or any(not isinstance(u, dict) or
                not isinstance(u.get('name'), str) for u in projection):
            raise ConsumerFailure('bootstrap has invalid units')
        self.hub = hub
        self.target = target
        self.reason = confirm_high
        self.context = None
        self.high = False
        if hub:
            if confirm_high is not None or target is not None:
                raise ConsumerFailure('--hub is exclusive with unit/confirmation')
            core = core_modules(self.root)[0]
            self.layout = core.hub_layout(self.root)
            self.directory = self.root / self.layout.rel('hub_handoff_dir')
            self.registry = core.load_hub_registry(self.root)
            if self.registry.revision != self.client.revision:
                raise ConsumerFailure('registry changed before hub read')
        else:
            if target not in [u['name'] for u in projection]:
                raise ConsumerFailure('E_UNIT_NOT_FOUND: exact unit required')
            context = self.client.call('context', target, confirm_high=confirm_high)
            if context.get('unit', {}).get('name') != target:
                raise ConsumerFailure('context unit mismatch')
            if context.get('context_status') not in ('available', 'none', 'missing_root'):
                raise ConsumerFailure('invalid context status')
            restrictions = context.get('restrictions')
            if not isinstance(restrictions, list) or any(not isinstance(x, str) for x in restrictions) or context.get('instructions') not in ('owner','external'):
                raise ConsumerFailure('invalid context restrictions/instructions')
            manifest = context.get('handoff_manifest')
            if not isinstance(manifest, list) or any(not isinstance(x, dict) or
                    not isinstance(x.get('relative_path'), str) or type(x.get('exists')) is not bool or
                    type(x.get('over_limit')) is not bool or type(x.get('size_bytes')) is not int for x in manifest):
                raise ConsumerFailure('invalid handoff manifest')
            self.context = context
            self.directory = Path(context['unit_root']) if 'unit_root' in context else None
            if self.directory is not None and not self.directory.is_absolute():
                raise ConsumerFailure('invalid context unit_root')
            self.high = context['unit'].get('applied_sensitivity', context['unit'].get('sensitivity')) == 'high'
        self.config = configuration(self.root)

    def read(self, filename, optional=False, section=None):
        core = core_modules(self.root)[0]
        one_decision = section and core.is_decisions(filename)  # the part is bounded, not the document
        if self.hub:
            text = self._read_hub(filename, optional, one_decision)
            return core.bounded_section(filename, text, section, hub=True) if section and text is not None else text
        entry = self._entry(filename, optional)
        if entry is None:
            return None
        if entry['over_limit'] and not one_decision:
            raise ConsumerFailure('E_BOUNDS_EXCEEDED: handoff over_limit' + (
                core.READ_ONE_DECISION if core.is_decisions(filename) else ''))
        data = self.client.call('read', self.target, filename, confirm_high=self.reason, section=section)
        if data.get('unit', {}).get('name') != self.target or data.get('relative_path') != filename:
            raise ConsumerFailure('read identity mismatch')
        content = data.get('content')
        if not isinstance(content, str) or type(data.get('size_bytes')) is not int:
            raise ConsumerFailure('invalid read content')
        return content

    def decisions(self, optional=False):
        """All of DECISIONS.md, however long it has become, for a tool that lists decisions. Never print it whole."""
        if self.hub:
            return self._read_hub('DECISIONS.md', optional, True)
        if self._entry('DECISIONS.md', optional) is None:
            return None
        core = core_modules(self.root)[0]
        registry = core.load_hub_registry(self.root)
        if registry.revision != self.client.revision:
            raise ConsumerFailure('registry changed between calls')
        return core.PolicyGuard(self.root, registry).read_for_tool(self.target, 'DECISIONS.md', self.reason)

    def _read_hub(self, filename, optional, for_tool):
        core = core_modules(self.root)[0]
        self.registry.assert_unchanged()
        guard, relative = core.PolicyGuard(self.root, self.registry), self.layout.hub_doc_rel(filename)
        try:
            text = guard.read_hub_for_tool(relative) if for_tool else guard.read_hub(relative)
        except core.BoundsExceeded as exc:
            if for_tool or not core.is_decisions(filename):
                raise
            failure = ConsumerFailure('E_BOUNDS_EXCEEDED: handoff over_limit' + core.READ_ONE_DECISION)
            failure.exit_code = exc.exit_code  # as every other document of the hub that is too long
            raise failure from exc
        if text is None and not optional:
            raise ConsumerFailure('hub handoff missing: ' + filename)
        return text

    def _entry(self, filename, optional):
        """The manifest's line about a document that is there; None for an optional one that is not."""
        if self.context['context_status'] == 'missing_root':
            if optional:
                return None
            raise ConsumerFailure('missing_root: body unavailable')
        manifest = {x['relative_path']: x for x in self.context['handoff_manifest']}
        entry = manifest.get(filename)
        archive = core_modules(self.root)[0].archive_of(filename)
        if entry is None and not optional and archive and archive[0] in manifest:
            return dict(exists=True, over_limit=False)  # not among the listed archives; ops read says why, or reads it
        if entry is None:
            if optional:
                return None
            raise ConsumerFailure('undeclared handoff; no direct/archive fallback: ' + filename)
        if not entry['exists']:
            if optional:
                return None
            raise ConsumerFailure('handoff missing: ' + filename)
        return entry

    def basis(self):
        core = core_modules(self.root)[0]
        policy = core.read_hub_bytes(self.root, self.registry, POLICY_FILE, policy=True)
        if policy is None:
            raise ConsumerFailure('basis policy missing')
        digest = hashlib.sha256(policy).hexdigest()
        return 'registry_revision=%s; policy=sha256:%s' % (self.client.revision, digest)

    def basis_status(self, log):
        labels = self.config['handoff']['labels']
        parser = _core_module('portfolio_status').parse_session_log
        session = parser(reader=lambda: log, labels=labels)
        basis = next((line.strip() for line in session['block'].splitlines()
                      if line.strip().startswith(labels['basis'])), None)
        expected = labels['basis'] + ' ' + self.basis()
        return '없음(정보)' if basis is None else ('일치' if basis == expected else '불일치(경고)')


def source_arguments(parser):
    parser.add_argument('unit', nargs='?', help='exact registered unit; paths are not routing names')
    parser.add_argument('--hub', action='store_true', help='hub handoff documents only')
    parser.add_argument('--confirm-high', help='user-confirmed target/action only; record scope in session log')


def source_from_args(args):
    if not args.hub and args.unit is None:
        raise ConsumerFailure('exact unit or --hub required')
    return HandoffSource(args.unit, hub=args.hub, confirm_high=args.confirm_high)


def error_text(exc):
    # Core failures carry codes, but content/secret-bearing tracebacks never leak.
    if type(exc).__name__ == 'LockTimeout':
        return 'LockTimeout: ' + str(exc)  # the path of the lock file and what to do about it, nothing of its content
    return str(exc) if isinstance(exc, (ConsumerFailure, ValueError)) else getattr(exc, 'error_code', type(exc).__name__)


def cli_error(exc):
    print('오류: ' + error_text(exc), file=sys.stderr)
    return getattr(exc, 'exit_code', 2)

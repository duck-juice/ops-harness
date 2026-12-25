"""Command parser, error priority and JSON envelope owner."""
from __future__ import annotations
import sys
sys.dont_write_bytecode = True
import importlib  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
try:
    import harness_layout
    from harness_layout import LayoutError
    from ops_runtime_core import (BoundsExceeded, MAX_BOOTSTRAP_BYTES, PolicyBlocked, PolicyGuard,
        RegistryInvalid, RoutingProjection, RuntimeFailure, SCHEMA_VERSION, StrictRegistryLoader,
        UsageError, hub_layout, validate_confirmation)
except ImportError:
    known = {'bootstrap','context','read','status','scan','gen-deny','self-check','verify','setup','add-unit','link-skills','doctor'}
    command = sys.argv[1] if len(sys.argv) > 1 and sys.argv[1] in known else None
    sys.stdout.write(json.dumps({'schema_version':'2.0','command':command,'error':{'code':'E_INTERNAL','message':'runtime core or dependencies unavailable'}}, separators=(',',':'))+'\n')
    raise SystemExit(70)

COMMANDS = {'bootstrap', 'context', 'read', 'status', 'scan', 'gen-deny', 'self-check', 'verify', 'setup', 'add-unit', 'link-skills', 'doctor'}
# A blank --confirmed is judged by ASCII whitespace only, the same rule bin/ops applies before Python starts.
ASCII_SPACE = ' \t\n\v\f\r'
HANDLERS = {'status':'portfolio_status', 'scan':'scan_registry', 'gen-deny':'gen_deny', 'self-check':'harness_checks', 'verify':'harness_verify',
            'setup':'setup_state', 'add-unit':'registry_add', 'link-skills':'project_links',
            'doctor':'hub_doctor'}


def _error(command, code, message, revision=None, data=None):
    value = {'schema_version':SCHEMA_VERSION, 'command':command, 'error':{'code':code, 'message':message}}
    if revision is not None:
        value['registry_revision'] = revision
    if data is not None:
        value['data'] = data
    return value


def _success(command, revision, data, warnings=()):
    value = {'schema_version':SCHEMA_VERSION, 'command':command}
    if revision is not None:
        value['registry_revision'] = revision
    value.update(data=data, warnings=list(warnings))
    return value


def _emit(value):
    sys.stdout.write(json.dumps(value, ensure_ascii=False, separators=(',', ':')) + '\n')


def parse_args(argv):
    if not argv or argv[0] not in COMMANDS:
        raise UsageError('unknown command')
    command, args = argv[0], list(argv[1:])
    result = {'json':False}
    positional = {'bootstrap':0, 'context':1, 'read':2, 'status':0, 'scan':0, 'gen-deny':0, 'self-check':0, 'verify':0,
                  'setup':0, 'add-unit':0, 'link-skills':0, 'doctor':0}[command]
    if command == 'status':
        result['view'] = 'list'
        if args and args[0] == 'show':
            result['view'], positional = 'show', 1
            args.pop(0)
    values = []
    for _ in range(positional):
        if not args or args[0].startswith('--'):
            raise UsageError('missing positional argument')
        values.append(args.pop(0))
    if values:
        result['unit'] = values[0]
    if command == 'read':
        result['relative_path'] = values[1]
    if args and args[0] == '--json':
        result['json'] = True
        args.pop(0)
    if command in ('bootstrap', 'context', 'read') and not result['json']:
        raise UsageError('--json is required')
    allowed = {
        'bootstrap':{}, 'context':{'--confirm-high':1},
        'read':{'--confirm-high':1, '--section':1},
        'status':{'--confirm-high':1, '--summary':0} if result.get('view') == 'show' else {'--all':0},
        'scan':{'--log':0}, 'gen-deny':{'--dry-run':0, '--remove':0, '--user-settings':0, '--confirmed':1}, 'self-check':{'--record-policy-snapshot':1},
        'verify':{'--core':0, '--all':0, '--env-contract':0, '--policy-file':1, '--project':1, '--scan':0, '--confirmed':1},
        'setup':{'--complete':0, '--later':0, '--confirmed':1},
        'add-unit':{'--confirmed':1, '--dry-run':0, '--scaffold':0},
        'link-skills':{'--project':1, '--all':0, '--remove':0, '--dry-run':0, '--confirmed':1},
        'doctor':{},
    }[command]
    seen = set()
    while args:
        option = args.pop(0)
        if option not in allowed or option in seen:
            raise UsageError('unknown, misplaced or repeated option')
        seen.add(option)
        if allowed[option]:
            if not args or args[0].startswith('--'):
                raise UsageError('option requires a value')
            value = args.pop(0)
        else:
            value = True
        result[option[2:].replace('-', '_')] = value
    if command == 'verify':
        if sum(bool(result.get(k)) for k in ('core', 'all', 'env_contract', 'project', 'scan')) > 1:
            raise UsageError('verify modes are mutually exclusive')
        if result.get('policy_file') and not result.get('env_contract'):
            raise UsageError('policy-file requires env-contract')
        if result.get('confirmed') and not (result.get('project') or result.get('scan')):
            raise UsageError('confirmed requires a write or project mode')
        if result.get('project') or result.get('scan'):
            if _confirmed_blank(result):
                raise UsageError('this verify mode requires --confirmed')
        result['mode'] = 'project' if result.get('project') else 'scan' if result.get('scan') else 'env-contract' if result.get('env_contract') else 'all' if result.get('all') else 'core'
        if result['mode'] == 'env-contract' and result.get('policy_file'):
            result['mode'] = 'env-contract-policy'
    if command == 'setup':
        if result.get('complete') and result.get('later'):
            raise UsageError('setup modes are mutually exclusive')
        mode = 'complete' if result.get('complete') else 'later' if result.get('later') else 'show'
        if mode != 'show' and _confirmed_blank(result):
            raise UsageError('this setup mode requires --confirmed')
        if mode == 'show' and 'confirmed' in result:
            raise UsageError('confirmed requires complete or later')
        result['mode'] = mode
    if command == 'add-unit' and not result.get('dry_run') and _confirmed_blank(result):
        raise UsageError('add-unit requires --confirmed')
    if command == 'link-skills':
        if result.get('all') and (result.get('project') or not result.get('remove')):
            raise UsageError('--all goes with --remove and no --project')
        if not result.get('dry_run'):
            if _confirmed_blank(result):
                raise UsageError('link-skills requires --confirmed')
            if not (result.get('project') or result.get('all')):
                raise UsageError('link-skills requires --project (or --remove --all)')
    if command == 'gen-deny':
        if result.get('remove') and result.get('user_settings'):
            raise UsageError('--remove and --user-settings are mutually exclusive')
        outside = result.get('remove') or result.get('user_settings')
        if outside and not result.get('dry_run') and _confirmed_blank(result):
            raise UsageError('this gen-deny mode requires --confirmed')
    # The whole --confirmed rule (setup_state.check_confirmed) runs here, before the hub or registry is read,
    # so a bad value is a usage error (2) whatever else is wrong. bin/ops filters only part of it first.
    if command in ('setup', 'add-unit', 'link-skills', 'gen-deny') and 'confirmed' in result:
        from setup_state import check_confirmed  # only these two commands load the setup modules
        result['confirmed'] = check_confirmed(result['confirmed'])
    return command, result


def _confirmed_blank(result):
    return not result.get('confirmed', '').strip(ASCII_SPACE)


def resolve_hub_root(entrypoint=None, environ=None):
    """OPS_HUB_ROOT (absolute, lexical) or the core's parent, then the layout's registry must be a file.

    Same rule as bin/ops; there is no upward search.
    """
    env = os.environ if environ is None else environ
    try:
        root = harness_layout.hub_root(env, entrypoint)
    except LayoutError as exc:
        raise RegistryInvalid(str(exc)) from exc
    registry = hub_layout(root).path('registry')
    try:
        present = registry.is_file()
    except OSError:
        present = False
    if not present:
        raise RegistryInvalid('OPS_HUB_ROOT has no registry' if 'OPS_HUB_ROOT' in env else 'hub root cannot be determined')
    return root


def _context_data(result):
    value = {'unit':result.unit.projection(), 'context_status':result.context_status}
    if result.block_reason is not None:
        value['block_reason'] = result.block_reason
    value['handoff_manifest'] = list(result.manifest)
    if result.unit_root is not None:
        value['unit_root'] = result.unit_root
    if result.context_status != 'blocked':
        value['restrictions'] = list(result.restrictions)
        # The unit's denied globs (its own and the ones it takes from its origin): an agent cannot keep out of
        # a path nobody told it about.
        value['do_not_read'] = list(result.unit.effective_do_not_read)
        value['instructions'] = result.instructions
    return value


def _setup_signal(root):
    """First-run setup that is still pending or deferred; an absent or finished setup adds nothing."""
    try:
        from setup_state import bootstrap_signal
    except ImportError as exc:
        raise RuntimeFailure('command handler is unavailable') from exc
    signal, warnings = bootstrap_signal(root)
    if (signal is not None and type(signal) is not dict) or type(warnings) is not list:
        raise RuntimeFailure('command handler returned an invalid result')
    return signal, warnings


def _call_handler(command, root, registry, config, options):
    try:
        handler = importlib.import_module(HANDLERS[command])
        run = handler.run
    except (ImportError, AttributeError) as exc:
        raise RuntimeFailure('command handler is unavailable') from exc
    data, warnings, exit_code = run(root, registry, config, options)
    if type(data) is not dict or type(warnings) is not list or type(exit_code) is not int or exit_code not in (0, 1):
        raise RuntimeFailure('command handler returned an invalid result')
    return data, warnings, exit_code


def _run(argv):
    command = argv[0] if argv and argv[0] in COMMANDS else None
    registry, unit = None, None
    try:
        command, options = parse_args(argv)
        # Parent-approved non-registry verify modes: no invented or cached revision.
        if command == 'verify' and options['mode'] in ('core', 'all', 'env-contract'):
            root = harness_layout.core_dir()
            config = None
            if options['mode'] == 'env-contract':
                root = resolve_hub_root()
                from harness_config import load_config
                config = load_config(root)
            data, warnings, exit_code = _call_handler(command, root, None, config, options)
            data['mode'] = options['mode']
            _emit(_success(command, None, data, warnings))
            return exit_code
        if command == 'doctor':
            # A broken layout or registry is what doctor reports, so neither is read before it.
            try:
                root = harness_layout.hub_root()
            except LayoutError as exc:
                raise RegistryInvalid(str(exc)) from exc
            data, warnings, exit_code = _call_handler(command, root, None, None, options)
            _emit(_success(command, None, data, warnings))
            return exit_code
        root = resolve_hub_root()
        layout = hub_layout(root)
        registry = StrictRegistryLoader(layout.path('registry'), reserved=layout.reserved_paths()).load()
        config = None
        if command in HANDLERS:
            from harness_config import load_config
            config = load_config(root)
        if 'unit' in options:
            unit = registry.unit(options['unit'])
            validate_confirmation(registry, unit, options.get('confirm_high'))
        elif command == 'verify' and options.get('project'):
            unit = registry.unit(options['project'])
        if command == 'bootstrap':
            units = RoutingProjection.units(registry)
            value = _success(command, registry.revision, {'units':units, 'default_deny':list(registry.source['meta']['default_deny'])})
            # The cap is checked before the short head and the setup signal are added: neither ever fails bootstrap.
            if len(json.dumps(value, ensure_ascii=False, separators=(',', ':')).encode('utf-8')) > MAX_BOOTSTRAP_BYTES:
                raise BoundsExceeded('bootstrap JSON exceeds byte limit')
            # The denied globs come first, so the agent knows them before it reads or searches anything, even when it
            # cuts the response off.
            from bootstrap_head import head  # only this command loads it
            data = value['data'] = dict(head(root, registry), units=units)
            signal, signal_warnings = _setup_signal(root)
            if signal is not None:
                data['setup'] = signal
            value['warnings'] = list(signal_warnings)
            _emit(value)
            return 0
        if command == 'context':
            result = PolicyGuard(root, registry).context(unit.name, options.get('confirm_high'))
            data = _context_data(result)
            if result.context_status == 'blocked':
                _emit(_error(command, 'E_POLICY_BLOCKED', 'confirmation required', registry.revision, data))
                return 3
            _emit(_success(command, registry.revision, data, result.warnings))
            return 0
        if command == 'read':
            data, warnings = PolicyGuard(root, registry).read(unit.name, options['relative_path'], options.get('confirm_high'), options.get('section'))
            _emit(_success(command, registry.revision, data, warnings))
            return 0
        data, warnings, exit_code = _call_handler(command, root, registry, config, options)
        _emit(_success(command, registry.revision, data, warnings))
        return exit_code
    except RuntimeFailure as exc:
        revision = registry.revision if registry is not None else exc.revision
        data = None
        if isinstance(exc, PolicyBlocked) and unit is not None:
            data = {'unit':unit.projection(), 'block_reason':exc.block_reason}
            if command == 'context':
                data.update(context_status='blocked', handoff_manifest=[])
        _emit(_error(command, exc.error_code, str(exc), revision, data))
        return exc.exit_code
    except Exception:
        _emit(_error(command, 'E_INTERNAL', 'unexpected internal failure', registry.revision if registry else None))
        return 70


def main(argv=None):
    return _run(sys.argv[1:] if argv is None else argv)


if __name__ == '__main__':
    raise SystemExit(main())

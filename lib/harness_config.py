"""E1 configuration: one default source per layout, closed validation, no operational calls."""
import copy
import re
from pathlib import Path
from registry_schema import closed_yaml, closed_keys, strings
from harness_paths import validate_relative
from agent_label import agents_policy
import harness_layout

POLICY_TOKEN_HUB_DIR = 'P7'
_BASE_DEFAULTS = {
    'version': 1, 'stale_days': 14,
    'observe': {'git_timeout_seconds': 30, 'platform_command': [], 'platform_timeout_seconds': 10, 'high_dirty': False},
    'scan': {'root_allow': []}, 'deny_targets': [],
    'policy': {
        'pointers': [], 'instruction_files': [harness_layout.POLICY_FILE],
        # P7 (the hub handoff directory) is filled from the layout by defaults_for().
        'required_tokens': {'P1': ['ops bootstrap --json'], 'P2': ['purpose'], 'P3': ['ops context', 'ops read'], 'P4': ['E_UNIT_NOT_FOUND'], 'P5': ['confirmation_required', '--confirm-high', 'policy_blocked'], 'P6': ['셸'], POLICY_TOKEN_HUB_DIR: []},
        'forbidden_patterns': [r'registry\.yaml.{0,20}(읽|열|cat)', r'REGISTRY\.md.{0,20}(읽|열)', r'후보.{0,40}본문.{0,20}(읽|열|스캔)', r'(cat|head|less|sed)\s.*(CONTEXT|SESSION_LOG|DECISIONS)\.md'],
    },
    'handoff': {
        'labels': {'goal': '현재 목표', 'next': '다음 할 일', 'branches': '진행 중 브랜치', 'questions': '열린 질문', 'done': '완료된 것', 'last_session': '마지막 세션 요약', 'updated': '마지막 업데이트:', 'summary': '**요약:**', 'session_goal': '**목표:**', 'basis': '**기준:**'},
        'context_soft_bytes': 6144, 'context_hard_bytes': 12288, 'session_log_max_lines': 300, 'lock_timeout_seconds': 10,
        # Agent labels the handoff writers accept (agent_label.agents_policy checks the value).
        'agents': {'policy': 'open', 'families': []},
    },
    'verify': {'projects': {}},
}


def _defaults_with_hub_dir(hub_handoff_dir):
    value = copy.deepcopy(_BASE_DEFAULTS)
    value['policy']['required_tokens'][POLICY_TOKEN_HUB_DIR] = [hub_handoff_dir + '/']
    return value


def defaults_for(layout):
    """Configuration defaults for a hub layout: the P7 token is that layout's hub_handoff_dir + '/'."""
    return _defaults_with_hub_dir(layout.rel('hub_handoff_dir'))


def default_labels():
    """Handoff section labels. They do not depend on the layout, so readers without a hub root use this."""
    return copy.deepcopy(_BASE_DEFAULTS['handoff']['labels'])


# Defaults of the default layout (no .ops-layout). Hub-specific code uses defaults_for(layout) or load_config.
DEFAULTS = _defaults_with_hub_dir(harness_layout.default_values()['hub_handoff_dir'])


def _merge(value, defaults):
    closed_keys(value, defaults)
    result = copy.deepcopy(defaults)
    for key, item in value.items():
        template = defaults[key]
        if isinstance(template, dict) and template:
            result[key] = _merge(item, template)
        else:
            if type(item) is not type(template):
                raise ValueError('invalid config type: ' + key)
            result[key] = item
    return result


def validate_config(value, defaults=None):
    cfg = _merge(value, DEFAULTS if defaults is None else defaults)
    if cfg['version'] != 1:
        raise ValueError('config version must be integer 1')
    for item in (cfg['stale_days'], cfg['observe']['git_timeout_seconds'], cfg['observe']['platform_timeout_seconds'], *(v for k,v in cfg['handoff'].items() if k not in ('labels', 'agents'))):
        if type(item) is not int or item < 0:
            raise ValueError('config counts must be nonnegative integers')
    if cfg['observe']['git_timeout_seconds'] == 0 or cfg['observe']['platform_timeout_seconds'] == 0 or cfg['handoff']['lock_timeout_seconds'] == 0:
        raise ValueError('timeouts must be positive')
    if cfg['handoff']['context_soft_bytes'] > cfg['handoff']['context_hard_bytes']:
        raise ValueError('soft size exceeds hard size')
    for values in (cfg['observe']['platform_command'], cfg['scan']['root_allow'], cfg['policy']['pointers'], cfg['policy']['instruction_files'], cfg['policy']['forbidden_patterns']):
        strings(values, True)
    for value in cfg['scan']['root_allow'] + cfg['policy']['instruction_files']:
        validate_relative(value)
        if '/' in value:
            raise ValueError('expected a single filename')
    for value in cfg['policy']['pointers']:
        validate_relative(value)
    for values in cfg['policy']['required_tokens'].values():
        strings(values, True)
    for pattern in cfg['policy']['forbidden_patterns']:
        re.compile(pattern)
    for value in cfg['handoff']['labels'].values():
        if not value:
            raise ValueError('empty handoff label')
        # One line: no break str.splitlines() sees (U+0085, U+2028 and the like included); a label marks a line.
        if value.splitlines() != [value]:
            raise ValueError('handoff label spans lines')
    agents_policy(cfg['handoff']['agents'])
    for target in cfg['deny_targets']:
        closed_keys(target, {'runtime', 'settings_path', 'adapter'}, {'runtime', 'settings_path', 'adapter'})
        if any(type(v) is not str or not v or '\x00' in v for v in target.values()):
            raise ValueError('invalid deny target')
        # '~/' names the user's home, where a settings file reaches sessions opened in any folder.
        if target['settings_path'].startswith('~/'):
            validate_relative(target['settings_path'][2:])
        elif not Path(target['settings_path']).is_absolute():
            validate_relative(target['settings_path'])
    for name, argv in cfg['verify']['projects'].items():
        if type(name) is not str or not name:
            raise ValueError('invalid project name')
        strings(argv, True)
        if not argv:
            raise ValueError('empty project argv')
    return cfg


def config_missing(hub_root):
    from ops_runtime_core import hub_layout
    return not hub_layout(hub_root).path('config').exists()


def load_config(hub_root):
    """The layout's config file merged over the layout's defaults; a missing file is the defaults."""
    from ops_runtime_core import ConfigInvalid, hub_layout, read_harness_input_bytes
    # Layout errors keep their own envelope (E_REGISTRY_INVALID) instead of becoming config errors.
    defaults = defaults_for(hub_layout(hub_root))
    try:
        raw = read_harness_input_bytes(hub_root, 'config')
        if raw is None:
            return defaults
        return validate_config(closed_yaml(raw), defaults)
    except Exception as exc:
        raise ConfigInvalid('harness configuration is invalid') from exc

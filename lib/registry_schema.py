"""Closed YAML and registry schema; no filesystem access."""
import datetime
import re
import yaml
from yaml.events import AliasEvent
from yaml.nodes import ScalarNode
from harness_paths import validate_relative, validate_pattern, canonical, GlobMatcher

ENUM_FIELDS = (('kind', 'kinds'), ('lifecycle', 'lifecycles'), ('sensitivity', 'sensitivity_levels'))
VOCABULARIES = {
    'kinds': frozenset(('project', 'infra-wiki', 'automation-app', 'product-app', 'app-repo', 'mcp-server', 'ai-skill', 'runtime-state', 'production-workspace', 'reference', 'private', 'archive')),
    'lifecycles': frozenset(('inbox', 'active', 'maintenance', 'reference', 'archived', 'hazardous')),
    'sensitivity_levels': frozenset(('low', 'med', 'high')),
}
META_KEYS = {'version', 'kinds', 'lifecycles', 'sensitivity_levels', 'scan_boundary', 'default_deny', 'observe_platform', 'updated'}
UNIT_KEYS = {'name', 'primary_path', 'purpose', 'kind', 'lifecycle', 'sensitivity', 'handoff_docs', 'do_not_read', 'keywords', 'git', 'state_path', 'needs_review', 'owner', 'audience', 'aliases', 'derived_from', 'judgment_ref', 'restrictions', 'instructions'}
REQUIRED_UNIT_FIELDS = ('name', 'primary_path', 'purpose', 'kind', 'lifecycle', 'sensitivity')
_PLAIN_NON_STRING = re.compile(r'^(?:y|yes|n|no|on|off|true|false|null|~|[-+]?(?:0[xob][0-9a-f_]+|[0-9][0-9_]*(?::[0-9]+)*(?:\.[0-9_]*)?(?:e[-+]?[0-9]+)?|\.[0-9]+(?:e[-+]?[0-9]+)?|\.inf|\.nan)|[0-9]{4}-[0-9]{2}-[0-9]{2}|\*)$', re.I)


class ClosedLoader(yaml.SafeLoader):
    def construct_yaml_bool(self, node):
        value = self.construct_scalar(node)
        if value.lower() in ('y', 'n'):
            return value.lower() == 'y'
        return super().construct_yaml_bool(node)

    def compose_node(self, parent, index):
        if self.check_event(AliasEvent):
            raise ValueError('YAML aliases are forbidden')
        event = self.peek_event()
        if getattr(event, 'anchor', None) is not None or getattr(event, 'tag', None) is not None:
            raise ValueError('YAML anchors and explicit tags are forbidden')
        node = super().compose_node(parent, index)
        if isinstance(node, ScalarNode) and node.style is None and node.tag == 'tag:yaml.org,2002:str' and _PLAIN_NON_STRING.fullmatch(node.value):
            node.tag = 'tag:yaml.org,2002:bool'
        return node

    def construct_mapping(self, node, deep=False):
        result = {}
        for kn, vn in node.value:
            key = self.construct_object(kn, deep=deep)
            if type(key) is not str or key in result:
                raise ValueError('YAML mapping keys must be unique strings')
            result[key] = self.construct_object(vn, deep=deep)
        return result


ClosedLoader.add_constructor('tag:yaml.org,2002:bool', ClosedLoader.construct_yaml_bool)


def closed_yaml(raw):
    try:
        value = yaml.load(raw.decode('utf-8') if isinstance(raw, bytes) else raw, Loader=ClosedLoader)
    except (yaml.YAMLError, UnicodeError, KeyError, TypeError) as exc:
        raise ValueError('invalid closed YAML') from exc
    if type(value) is not dict:
        raise ValueError('YAML document must be a mapping')
    return value


def closed_keys(value, allowed, required=()):
    if type(value) is not dict or set(value) - set(allowed) or set(required) - set(value):
        raise ValueError('unknown or missing mapping keys')


def strings(value, nonempty=False):
    if type(value) is not list or any(type(x) is not str or (nonempty and not x) for x in value):
        raise ValueError('expected a string list')


def validate_enums(reg):
    closed_keys(reg, {'meta', 'units'}, {'meta', 'units'})
    meta = reg['meta']
    closed_keys(meta, META_KEYS, {'version', 'kinds', 'lifecycles', 'sensitivity_levels', 'default_deny'})
    if type(meta['version']) is not int or meta['version'] != 1 or type(reg['units']) is not list:
        raise ValueError('registry version must be integer 1 and units a list')
    for field, metakey in ENUM_FIELDS:
        vocab = meta[metakey]
        strings(vocab, True)
        if not vocab or not set(vocab) <= VOCABULARIES[metakey]:
            raise ValueError('unsupported vocabulary')
        for unit in reg['units']:
            if type(unit) is not dict or type(unit.get(field)) is not str or unit[field] not in vocab:
                raise ValueError('unsupported unit enum')


def closed_reserved(reserved):
    """Closed check of the layout's reserved set: a non-string collection of strings, never omitted."""
    if reserved is None or isinstance(reserved, (str, bytes)):
        raise TypeError('reserved paths are required')
    try:
        values = tuple(reserved)
    except TypeError as exc:
        raise TypeError('reserved paths must be a collection of strings') from exc
    if any(type(item) is not str for item in values):
        raise TypeError('reserved paths must be a collection of strings')
    return values


def validate_registry(reg, *, reserved):
    """reserved: the hub layout's reserved paths (Layout.reserved_paths()); required, no default."""
    reserved = closed_reserved(reserved)
    validate_enums(reg)
    meta = reg['meta']
    strings(meta['default_deny'])
    for p in meta['default_deny']:
        validate_pattern(p)
    if 'observe_platform' in meta and type(meta['observe_platform']) is not bool:
        raise ValueError('observe_platform must be bool')
    if 'updated' in meta:
        value = meta['updated']
        if type(value) is not str or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
            raise ValueError('updated must be quoted calendar date')
        datetime.date.fromisoformat(value)
    if 'scan_boundary' in meta:
        boundary = meta['scan_boundary']
        closed_keys(boundary, {'include', 'exclude'}, {'include', 'exclude'})
        for key, values in boundary.items():
            strings(values)
            for value in values:
                if key == 'include' and value == '*':
                    continue
                validate_relative(value[:-2] if key == 'include' and value.endswith('/*') else value)
    names, paths, by_name = set(), set(), {}
    for u in reg['units']:
        closed_keys(u, UNIT_KEYS, REQUIRED_UNIT_FIELDS)
        for key in REQUIRED_UNIT_FIELDS:
            if type(u[key]) is not str or not u[key]:
                raise ValueError('required strings must be nonempty')
        validate_relative(u['primary_path'], primary=True, reserved=reserved)
        for field, values in (('name', names), ('primary_path', paths)):
            norm = canonical(u[field])
            if norm in values:
                raise ValueError('duplicate normalized ' + field)
            values.add(norm)
        by_name[u['name']] = u
        for key in ('handoff_docs', 'do_not_read', 'keywords', 'audience', 'aliases', 'restrictions'):
            if key in u:
                strings(u[key])
        for value in u.get('handoff_docs', []):
            validate_relative(value)
        for value in u.get('do_not_read', []):
            validate_pattern(value)
        if 'git' in u:
            closed_keys(u['git'], {'repo'}, {'repo'})
            if type(u['git']['repo']) is not bool:
                raise ValueError('git.repo must be bool')
        if 'needs_review' in u and type(u['needs_review']) is not bool:
            raise ValueError('needs_review must be bool')
        for key in ('owner', 'derived_from', 'judgment_ref'):
            if key in u and type(u[key]) is not str:
                raise ValueError(key + ' must be string')
        if 'state_path' in u and u['state_path'] is not None:
            validate_relative(u['state_path'])
        if 'judgment_ref' in u and not re.fullmatch(r'HUB-D-\d{4}', u['judgment_ref']):
            raise ValueError('invalid judgment_ref')
        if u.get('instructions', 'owner') not in ('owner', 'external'):
            raise ValueError('invalid instructions')
        if GlobMatcher(meta['default_deny'], True).matches(u['primary_path']):
            raise ValueError('unit primary path is default denied')
    for u in reg['units']:
        origin = by_name.get(u.get('derived_from'))
        if 'derived_from' in u and (origin is None or origin is u or 'derived_from' in origin):
            raise ValueError('invalid derived_from')
        external = u.get('instructions', 'owner') == 'external' or (origin is not None and origin.get('instructions') == 'external')
        if external and any(p.split('/')[-1] == 'AGENTS.md' for p in u.get('handoff_docs', [])):
            raise ValueError('external instructions cannot declare AGENTS.md')
    return reg

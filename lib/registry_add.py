"""ops add-unit: one confirmed unit appended to the registry as text, never re-serialized.

The new entry is spliced into the current registry text (comments, blank lines and existing entries keep
their bytes). The spliced document must pass the same closed schema and bounds as the standard loader and
read back as the old registry plus exactly the new unit before anything is written. The write runs under
the registry lock, keeps a backup, replaces the file atomically (mode kept), rereads it through the
standard entry and logs one whole change line. When any step from the replace on fails or is interrupted
and the registry holds this run's bytes, the previous bytes are put back; an error that cannot do so says
the registry still holds the new unit.
"""
import sys
sys.dont_write_bytecode = True
import copy  # noqa: E402
import datetime  # noqa: E402
import errno  # noqa: E402
import fcntl  # noqa: E402
import hashlib  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import signal  # noqa: E402
import stat  # noqa: E402
import threading  # noqa: E402
from pathlib import Path  # noqa: E402

import yaml  # noqa: E402
from yaml.nodes import MappingNode, ScalarNode, SequenceNode  # noqa: E402

import handoff_templates  # noqa: E402
import harness_config  # noqa: E402
import harness_layout  # noqa: E402
import project_links  # noqa: E402
from harness_paths import contains, overlaps  # noqa: E402
from ops_runtime_core import (BoundsExceeded, FixedHarnessOutput, LoadedRegistry, MAX_BOOTSTRAP_BYTES,  # noqa: E402
    MAX_MANIFEST, MAX_PURPOSE_CHARS, MAX_REGISTRY_BYTES, MAX_RESTRICTION_CHARS, MAX_UNITS, PolicyBlocked,
    PolicyGuard, RegistryInvalid, RoutingProjection, RuntimeFailure, SCHEMA_VERSION, UsageError, _materialize,
    hub_layout, load_hub_registry, read_regular_bytes, requires_confirmation, write_harness_output)
from registry_schema import ClosedLoader, REQUIRED_UNIT_FIELDS, UNIT_KEYS, closed_yaml, validate_registry  # noqa: E402
from setup_state import check_confirmed  # noqa: E402  (the --confirmed rule shared with ops setup)

MAX_INPUT_BYTES = 64 * 1024
# Bootstrap room kept free of units for the setup signal and warnings riding on the same response.
BOOTSTRAP_HEADROOM = 1024
# Registry text this module cannot splice: told apart from value errors by this message prefix.
SHAPE_PREFIX = 'registry text shape is not editable: '
# Outputs add-unit writes itself; none may be the registry file.
OWN_OUTPUTS = ('registry_lock', 'registry_changes', 'registry_backup')
MAX_VALUE_DEPTH = 4
TEMPLATE_PARTS = ('templates', 'project-handoff')
# YAML line breaks: a value holding one is refused rather than folded.
LINE_BREAKS = frozenset(('\n', '\r', chr(0x85), chr(0x2028), chr(0x2029)))
_ESCAPES = {'"': '\\"', '\\': '\\\\', '\t': '\\t', '\0': '\\0'}


# --- input -----------------------------------------------------------------------------------------

def _no_duplicates(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate JSON key')
        result[key] = value
    return result


def _reject_constant(name):
    raise ValueError('non-finite JSON number')


def read_input(options):
    """The unit as a JSON object from stdin (options['_stdin'] in tests): bounded, closed keys."""
    raw = options.get('_stdin')
    if raw is None:
        stream = getattr(sys.stdin, 'buffer', None)
        if stream is None:
            raise UsageError('unit JSON is required on stdin')
        raw = stream.read(MAX_INPUT_BYTES + 1)
    if len(raw) > MAX_INPUT_BYTES:
        raise BoundsExceeded('unit JSON exceeds byte limit')
    try:
        text = raw.decode('utf-8')
    except UnicodeDecodeError as exc:
        raise UsageError('unit JSON must be UTF-8') from exc
    if not text.strip():
        raise UsageError('unit JSON is required on stdin')
    try:
        value = json.loads(text, object_pairs_hook=_no_duplicates, parse_constant=_reject_constant)
    except (ValueError, RecursionError) as exc:
        raise UsageError('unit input is not a valid JSON object') from exc
    if type(value) is not dict:
        raise UsageError('unit input must be one JSON object')
    if set(value) - UNIT_KEYS:
        raise UsageError('unit input has unknown keys: ' + ', '.join(sorted(set(value) - UNIT_KEYS)))
    missing = [k for k in REQUIRED_UNIT_FIELDS if k not in value]
    if missing:
        raise UsageError('unit input misses required keys: ' + ', '.join(missing))
    _check_strings(value)
    return value


def _check_strings(value):
    if type(value) is str:
        if any(c in LINE_BREAKS for c in value):
            raise UsageError('unit values must be single-line')
        if any(0xD800 <= ord(c) <= 0xDFFF for c in value):
            raise UsageError('unit values must be valid Unicode')
    elif type(value) is list:
        for item in value:
            _check_strings(item)
    elif type(value) is dict:
        for key, item in value.items():
            _check_strings(key)
            _check_strings(item)


# --- serialization ---------------------------------------------------------------------------------

def _literal(char):
    code = ord(char)
    if 0x20 <= code <= 0x7E:
        return True
    return (0xA0 <= code <= 0xD7FF or 0xE000 <= code <= 0xFFFD or 0x10000 <= code <= 0x10FFFF) and code != 0xFEFF


def quote(value):
    """A double-quoted YAML scalar the closed loader reads back as exactly this string."""
    out = []
    for char in value:
        if char in _ESCAPES:
            out.append(_ESCAPES[char])
        elif _literal(char):
            out.append(char)
        else:
            code = ord(char)
            out.append('\\x%02x' % code if code < 0x100 else '\\u%04x' % code if code < 0x10000 else '\\U%08x' % code)
    return '"' + ''.join(out) + '"'


def flow_value(value, depth=0):
    """Strings always quoted; nested values in flow style so no indentation is guessed."""
    if depth > MAX_VALUE_DEPTH:
        raise RegistryInvalid('unit value is nested too deeply')
    if type(value) is str:
        return quote(value)
    if type(value) is bool:
        return 'true' if value else 'false'
    if type(value) is list:
        return '[' + ', '.join(flow_value(item, depth + 1) for item in value) + ']'
    if type(value) is dict:
        return '{' + ', '.join(quote(k) + ': ' + flow_value(v, depth + 1) for k, v in value.items()) + '}'
    raise RegistryInvalid('unit value type is not accepted by the registry schema')


def entry_text(unit, dash_col, key_col):
    keys = list(REQUIRED_UNIT_FIELDS) + [k for k in unit if k not in REQUIRED_UNIT_FIELDS]
    lines = []
    for index, key in enumerate(keys):
        prefix = ' ' * dash_col + '-' + ' ' * (key_col - dash_col - 1) if index == 0 else ' ' * key_col
        lines.append(prefix + key + ': ' + flow_value(unit[key]) + '\n')
    return ''.join(lines)


# --- text splice -----------------------------------------------------------------------------------

def _shape(detail):
    return RegistryInvalid(SHAPE_PREFIX + detail)


def _children(node):
    if isinstance(node, SequenceNode):
        return list(node.value)
    if isinstance(node, MappingNode):
        return [part for pair in node.value for part in pair]
    return []


def _content_end(node):
    """End mark of the last scalar or flow collection under node (block end marks run past comments)."""
    if isinstance(node, ScalarNode) or node.flow_style is True:
        return node.end_mark
    ends = [_content_end(child) for child in _children(node)]
    return max(ends, key=lambda mark: mark.index)


def _top_level(text):
    try:
        root = yaml.compose(text, Loader=ClosedLoader)
    except (yaml.YAMLError, ValueError) as exc:
        raise _shape('registry text cannot be parsed for editing') from exc
    if not isinstance(root, MappingNode) or root.flow_style is True:
        raise _shape('top level must be a block mapping')
    keys = {}
    for key, value in root.value:
        if not isinstance(key, ScalarNode) or key.start_mark.column != 0:
            raise _shape('top-level keys must start at column 0')
        keys[key.value] = (key, value)
    if 'meta' not in keys or 'units' not in keys:
        raise _shape('meta and units must both be present')
    return keys


def _line_bounds(text, index):
    start = text.rfind('\n', 0, index) + 1
    end = text.find('\n', index)
    return start, len(text) if end < 0 else end


def splice(text, unit, today):
    """(new registry text, inserted entry); any shape not handled exactly is a SHAPE_PREFIX RegistryInvalid."""
    if '\r' in text:
        raise _shape('line endings must be LF, not CR')
    keys = _top_level(text)
    meta_key, meta = keys['meta']
    units_key, units = keys['units']
    edits = []
    if isinstance(meta, MappingNode):
        for key, value in meta.value:
            if isinstance(key, ScalarNode) and key.value == 'updated':
                if not isinstance(value, ScalarNode) or value.style not in ("'", '"'):
                    raise _shape('meta.updated must be a quoted date')
                if value.start_mark.line != value.end_mark.line:
                    raise _shape('meta.updated must be on one line')
                edits.append((value.start_mark.index, value.end_mark.index, value.style + today + value.style))
    if not isinstance(units, SequenceNode):
        raise _shape('units must be a list')
    if units.flow_style is True:
        if units.value:
            raise _shape('units must be a block list or an empty [] (a non-empty flow list cannot be edited)')
        if not (units_key.start_mark.line == units.start_mark.line == units.end_mark.line):
            raise _shape('an empty units list must sit on the units line')
        indent = 2
        if isinstance(meta, MappingNode) and meta.flow_style is not True and meta.value:
            indent = meta.value[0][0].start_mark.column or 2
        entry = entry_text(unit, indent, indent + 2)
        line_start, line_end = _line_bounds(text, units.start_mark.index)
        before = text[line_start:units.start_mark.index].rstrip(' ')
        after = text[units.end_mark.index:line_end]
        if after.strip():
            if not after.lstrip(' \t').startswith('#'):
                raise _shape('only a comment may follow the empty units list')
            if after[0] not in ' \t':
                after = ' ' + after  # a comment glued to ']' needs a space once the brackets are gone
        line = before + (after if after.strip() else '')
        newline = '\n' if line_end < len(text) else ''
        edits.append((line_start, line_end + len(newline), line + '\n' + entry))
    else:
        if not units.value:
            raise _shape('units list cannot be edited')
        dash_col = units.start_mark.column
        first = units.value[0]
        key_col = first.start_mark.column if isinstance(first, MappingNode) and first.flow_style is not True else dash_col + 2
        if key_col < dash_col + 2:
            raise _shape('units indentation cannot be edited')
        entry = entry_text(unit, dash_col, key_col)
        end = _content_end(units.value[-1])
        if end.column == 0:
            edits.append((end.index, end.index, entry))
        else:
            _, line_end = _line_bounds(text, end.index)
            if line_end < len(text):
                edits.append((line_end + 1, line_end + 1, entry))
            else:
                edits.append((line_end, line_end, '\n' + entry))
    result = text
    for start, end, replacement in sorted(edits, key=lambda e: e[0], reverse=True):
        result = result[:start] + replacement + result[end:]
    return result, entry


# --- synthetic registry ----------------------------------------------------------------------------

def load_synthetic(raw, layout):
    """The standard loader's checks on in-memory bytes: size, closed YAML, schema, bounds."""
    if len(raw) > MAX_REGISTRY_BYTES:
        raise BoundsExceeded('registry would exceed byte limit')
    try:
        source = validate_registry(closed_yaml(raw), reserved=layout.reserved_paths())
    except (ValueError, TypeError, RecursionError) as exc:
        raise RegistryInvalid('unit is rejected by the registry schema: ' + str(exc)) from exc
    units = source['units']
    if len(units) > MAX_UNITS:
        raise BoundsExceeded('registry unit count exceeds limit')
    for u in units:
        if len(u['purpose']) > MAX_PURPOSE_CHARS or len(u.get('handoff_docs', [])) > MAX_MANIFEST or any(len(r) > MAX_RESTRICTION_CHARS for r in u.get('restrictions', [])):
            raise BoundsExceeded('registry field exceeds limit')
    materialized = _materialize(source)
    denies = list(source['meta']['default_deny'])
    for u in materialized:
        denies.extend(u.effective_do_not_read)
    revision = 'sha256:' + hashlib.sha256(raw).hexdigest()
    return LoadedRegistry(revision, materialized, source, None, tuple(dict.fromkeys(denies)), len(raw))


def _same_shape(before, after, unit, today):
    meta = dict(before['meta'])
    if 'updated' in meta:
        meta['updated'] = today
    return after['meta'] == meta and after['units'] == list(before['units']) + [unit]


def check_bootstrap_room(synthetic):
    """The bootstrap response for the synthetic registry, less BOOTSTRAP_HEADROOM, must fit its cap."""
    value = {'schema_version': SCHEMA_VERSION, 'command': 'bootstrap', 'registry_revision': synthetic.revision,
             'data': {'units': RoutingProjection.units(synthetic)}, 'warnings': []}
    size = len(json.dumps(value, ensure_ascii=False, separators=(',', ':')).encode('utf-8'))
    if size + BOOTSTRAP_HEADROOM > MAX_BOOTSTRAP_BYTES:
        raise BoundsExceeded('bootstrap JSON would exceed byte limit with the new unit')


def check_outputs_apart(hub_root, layout, registry_path):
    """The lock, change log and backup are never the registry: not by path, not by file identity."""
    try:
        info = os.stat(registry_path)
        identity = (info.st_dev, info.st_ino)
    except OSError:
        identity = None
    for kind in OWN_OUTPUTS:
        relative = layout.output_rel(kind)
        if overlaps(relative, layout.rel('registry')):
            raise PolicyBlocked('registry path is shared with fixed output ' + kind)
        try:
            other = os.stat(Path(hub_root) / relative)
        except OSError:
            continue
        if identity is not None and (other.st_dev, other.st_ino) == identity:
            raise PolicyBlocked('registry file is the same file as fixed output ' + kind)


# --- registry file ---------------------------------------------------------------------------------

class RegistryOutput(FixedHarnessOutput):
    """FixedHarnessOutput's descriptor-anchored replace aimed at the layout's registry file.

    The registry is not one of the layout's fixed outputs, so the parent chain is the registry's own;
    parents are never created and the file must already be a regular single-link file.
    """
    def __init__(self, hub_root):
        super().__init__(hub_root, 'registry_backup', create_parents=False)
        self.parts = hub_layout(hub_root).rel('registry').split('/')

    def __enter__(self):
        output = super().__enter__()
        if self.before is None:
            self.close()
            raise RuntimeFailure('registry file is missing')
        return output


def _digest(raw):
    return hashlib.sha256(raw).hexdigest()


def _current_digest(registry_path):
    return _digest(read_regular_bytes(registry_path, MAX_REGISTRY_BYTES))


def replace_registry(hub_root, registry_path, payload, expected_digest, hook=None):
    """Atomic same-directory replace, only while the file still holds expected_digest; mode kept."""
    def before_replace():
        if hook is not None:
            hook()
        if _current_digest(registry_path) != expected_digest:
            raise RuntimeFailure('registry changed during write')
    with RegistryOutput(hub_root) as output:
        output.atomic(payload, before_replace=before_replace)


class ChangeLog(FixedHarnessOutput):
    """The registry change log: each line is written whole by one write and synced, or taken back.

    A line never continues a partial line left by an earlier run. `left` is set from the write on and
    cleared only when the line was taken back: while it is set, a line of this run may be in the log
    (written, or interrupted before it could be taken back).
    """
    def __init__(self, hub_root):
        super().__init__(hub_root, 'registry_changes')
        self.left = False

    def append_line(self, payload):
        fd = None
        try:
            self.validate_parents()
            self._unchanged_target()
            fd = os.open(self.parts[-1], os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600,
                         dir_fd=self.parent_fd)
            opened = os.fstat(fd)
            if not stat.S_ISREG(opened.st_mode) or opened.st_nlink != 1:
                raise RuntimeFailure('registry change log is not a single-link regular file')
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.validate_parents()
            current = self._target()
            pinned = os.fstat(fd)
            if current is None or pinned.st_nlink != 1 or (current.st_dev, current.st_ino) != (pinned.st_dev, pinned.st_ino):
                raise RuntimeFailure('registry change log changed after lock')
            size = pinned.st_size
            if size and os.pread(fd, 1, size - 1) != b'\n':
                payload = b'\n' + payload
            self.left = True
            try:
                if os.write(fd, payload) != len(payload):
                    raise RuntimeFailure('short registry change log write')
                os.fsync(fd)
            except BaseException:
                # The file size, not the write's return value, says whether bytes landed: an interrupt can
                # arrive after the write and before its result is kept.
                try:
                    if os.fstat(fd).st_size != size:
                        os.ftruncate(fd, size)
                        try:
                            os.fsync(fd)
                        except OSError:
                            pass
                    self.left = False
                except OSError:
                    pass
                raise
            self.before = self._target()
        except (OSError, ValueError) as exc:
            raise RuntimeFailure('registry change log append failed') from exc
        finally:
            if fd is not None:
                os.close(fd)


# --- scaffold --------------------------------------------------------------------------------------

def _templates():
    directory = harness_layout.core_dir().joinpath(*TEMPLATE_PARTS)
    names = {}
    try:
        entries = list(os.scandir(directory))
    except OSError:
        return names
    for entry in entries:
        if entry.is_file(follow_symlinks=False):
            names[entry.name] = Path(entry.path)
    return names


def _check_creatable(real_root):
    """The nearest existing part of the resolved unit root must be a directory, so the root can be made."""
    probe = real_root
    while True:
        try:
            info = os.lstat(probe)
        except FileNotFoundError:
            if probe.parent == probe:
                raise PolicyBlocked('scaffold directory cannot be created')
            probe = probe.parent
            continue
        except OSError as exc:
            if exc.errno == errno.ENOTDIR:
                raise PolicyBlocked('scaffold directory cannot be created: a path part is not a directory') from exc
            raise PolicyBlocked('scaffold directory cannot be checked') from exc
        if not stat.S_ISDIR(info.st_mode):
            raise PolicyBlocked('scaffold directory cannot be created: a path part is not a directory')
        return probe == real_root


def _overlapping_unit(guard, synthetic, unit, real_root):
    """The name of another unit the new root resolves into (or around) but does not nest with by name.

    Other units are compared by resolved path only: a unit whose own root is broken (a link out of the hub,
    a file) is not this unit's problem. One whose path cannot be resolved at all (a link loop) is named in a
    PolicyBlocked: the guard's checks of the new unit would fail on it anyway.
    """
    insensitive = guard.insensitive
    for other in synthetic.units:
        if other.name == unit['name']:
            continue
        try:
            other_real = guard._resolve(guard.ops_root / other.primary_path)
        except PolicyBlocked as exc:
            # The guard resolves every unit for any path it judges, so reads fail the same way; the
            # message names the unit to fix.
            raise PolicyBlocked('path resolution failed: root of unit ' + other.name + ' cannot be resolved') from exc
        lexical = (contains(other.primary_path, unit['primary_path'], True), contains(unit['primary_path'], other.primary_path, True))
        real = (contains(other_real, real_root, insensitive), contains(real_root, other_real, insensitive))
        if (real[0] and not lexical[0]) or (real[1] and not lexical[1]):
            return other.name
    return None


def _refuse_links(guard, relative):
    """--scaffold never makes anything through a link: no part of the hub-relative path may be a symlink,
    dangling or not (the sm-* writers refuse a document reached through one). Checking stops at the first
    missing part."""
    path = guard.ops_root
    for part in relative.split('/'):
        path = path / part
        try:
            info = os.lstat(path)
        except FileNotFoundError:
            return
        except OSError as exc:
            if exc.errno == errno.ENOTDIR:
                return  # a part that is not a directory is refused by the other checks
            raise PolicyBlocked('scaffold path cannot be checked') from exc
        if stat.S_ISLNK(info.st_mode):
            raise PolicyBlocked('scaffold path is a symlink: ' + relative)


def _check_existing_doc(guard, real_path):
    """A declared document that exists must be a regular file, as the read commands require; missing is fine."""
    guard._stat_target(real_path, missing_ok=True)


class Plan:
    """What check_unit found: the guard, the resolved root, whether it exists, the template per declared
    document (None: not made) and, for --scaffold, the hub-relative paths a write would create."""
    def __init__(self, guard, real_root, root_exists, docs, would_create):
        self.guard, self.real_root, self.root_exists = guard, real_root, root_exists
        self.docs, self.would_create = docs, would_create


def archive_docs(hub_root, synthetic, name, declared):
    """(to add, left out): the archive beside each declared CONTEXT.md and SESSION_LOG.md, which the closing
    tools move old records into. They refuse an archive that is not declared, and the wrap-up then fails.
    One the guard would not let a new unit declare is left out rather than failing the registration."""
    add, left = [], []
    guard = PolicyGuard(hub_root, synthetic)
    for document in declared:
        head, slash, base = document.rpartition('/')
        if base not in ('CONTEXT.md', 'SESSION_LOG.md'):
            continue
        archive = head + slash + base[:-len('.md')] + '.archive.md'
        if archive in declared or archive in add:
            continue
        try:
            _check_existing_doc(guard, guard.validate_path(name, archive, force_high=True))
        except RuntimeFailure:
            left.append(archive)
            continue
        if len(declared) + len(add) >= MAX_MANIFEST:
            left.append(archive)
            continue
        add.append(archive)
    return add, left


def check_unit(hub_root, synthetic, unit, scaffold):
    """The new unit's paths through the guard, with or without --scaffold; every check runs before anything
    is made. The root may not resolve out of the hub, onto a reserved path or into another unit, and may not
    be (or sit under) a file; no declared document may be denied or exist as anything but a regular file.
    --scaffold adds the writer's checks and refuses a symlink on the root's path or a document it makes."""
    guard = PolicyGuard(hub_root, synthetic)
    name, primary = unit['name'], unit['primary_path']
    # Resolved first so a link into another unit is named before the guard's own (unnamed) refusal.
    guard._unit_fs(synthetic.unit(name))
    other = _overlapping_unit(guard, synthetic, unit, guard._resolve(guard.ops_root / primary))
    if other is not None:
        raise PolicyBlocked('unit root resolves into another unit: ' + other)
    real_root = guard.validate_path(name, '.', force_high=True)
    root_exists = _check_creatable(real_root)
    if scaffold:
        _refuse_links(guard, primary)
    high = requires_confirmation(synthetic.applied_sensitivity(name))
    templates = _templates() if scaffold else {}
    docs = []
    would_create = [] if root_exists else [primary]
    for doc in unit.get('handoff_docs', []):
        # Denied, escaping or reserved documents are refused whether or not this run makes them, and so is
        # one that exists but is not a regular file (a folder, a FIFO): the read commands would refuse it.
        target_path = guard.validate_path(name, doc, force_high=True)
        _check_existing_doc(guard, target_path)
        if doc.rsplit('/', 1)[-1] in harness_layout.ARCHIVE_DOCS and not os.path.lexists(target_path):
            continue  # nothing to make or to report until old records move there
        if not scaffold or high or doc not in templates:
            docs.append((doc, None))
            continue
        _refuse_links(guard, primary + '/' + doc)
        if root_exists:
            # The writer's check: the target can be (or already is) a regular file. A root still to be
            # made holds nothing yet.
            if guard.validate_write_path(name, doc).exists:
                docs.append((doc, templates[doc]))
                continue
        would_create.append(primary + '/' + doc)
        docs.append((doc, templates[doc]))
    return Plan(guard, real_root, root_exists, docs, would_create if scaffold else [])


def _open_real_dir(real_path, create, made=None):
    """Walk a resolved directory from '/' without following links, making missing parts when asked.

    Each directory made is recorded in made as ('dir', path, identity).
    """
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open('/', flags)
    current = Path('/')
    made_here = False
    try:
        for part in real_path.parts[1:]:
            current = current / part
            try:
                child = os.open(part, flags, dir_fd=fd)
            except FileNotFoundError:
                if not create:
                    raise
                os.mkdir(part, 0o777, dir_fd=fd)
                made_here = True
                info = os.stat(part, dir_fd=fd, follow_symlinks=False)
                if made is not None:
                    made.append(('dir', current, (info.st_dev, info.st_ino)))
                child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        return fd, made_here
    except OSError:
        os.close(fd)
        raise


def _same_as_made(path, body, finished, dir_fd=None):
    """The file still holds what this run wrote: all of it after a finished write, or the start of it for a
    write cut short (a finished document cut back by its user is not this run's any more).
    With dir_fd, path is a name under that open folder."""
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dir_fd)
    try:
        chunks, size = [], 0
        while size <= len(body):
            chunk = os.read(fd, len(body) + 1 - size)
            if not chunk:
                break
            chunks.append(chunk)
            size += len(chunk)
        current = b''.join(chunks)
    finally:
        os.close(fd)
    if finished:
        return current == body
    return len(current) <= len(body) and body.startswith(current)


def _undo(made):
    """Remove what this run made, newest first. A file is removed only while it holds what this run wrote,
    a folder only while it is empty; anything replaced since is not this run's. Returns the paths this run
    made that stay (changed or filled since)."""
    kept = []
    for kind, path, identity, *written in reversed(made):
        try:
            info = os.lstat(path)
            if (info.st_dev, info.st_ino) != identity:
                continue
            if kind == 'file':
                if not _same_as_made(path, *written):
                    kept.append(path)
                    continue
                os.unlink(path)
            else:
                os.rmdir(path)
        except FileNotFoundError:
            pass
        except OSError:
            kept.append(path)
    return kept


def _with_note(failure, note):
    """The same failure (class, code, fields) with note added to its message."""
    noted = copy.copy(failure)
    noted.args = (str(failure) + note,)
    return noted


def _kept_note(hub_root, kept):
    """'; kept …' naming what _undo left, hub-relative where it can be; '' when nothing was left."""
    if not kept:
        return ''
    real_hub = Path(hub_root).resolve()
    names = []
    for path in kept:
        try:
            names.append(Path(path).relative_to(real_hub).as_posix())
        except ValueError:
            names.append(str(path))
    return '; kept what changed since this run made it: ' + ', '.join(names)


def scaffold(hub_root, synthetic, unit, plan, made=None, labels=None):
    """Make the unit root and template documents; on failure, take back what this run made.

    made (a list) collects what was made, so a caller can take it back when a later step fails.
    labels (the hub's handoff.labels) spells the template documents with the hub's own section labels,
    so the writers that look sections up by label find them; None keeps the templates as they are.
    """
    made = [] if made is None else made
    try:
        return _scaffold(hub_root, synthetic, unit, plan, made, labels)
    except BaseException as exc:
        note = _kept_note(hub_root, _undo(made))
        if note and isinstance(exc, RuntimeFailure):
            raise _with_note(exc, note) from exc
        raise


def _scaffold(hub_root, synthetic, unit, plan, made, labels=None):
    guard, real_root, docs = plan.guard, plan.real_root, plan.docs
    primary = unit['primary_path']
    created, skipped = [], []
    try:
        fd, made_root = _open_real_dir(real_root, create=True, made=made)
    except OSError as exc:
        raise PolicyBlocked('scaffold directory cannot be created without following links') from exc
    try:
        (created if made_root else skipped).append(primary)
        # The made directory must still be the validated unit root.
        if guard.validate_path(unit['name'], '.', force_high=True) != real_root:
            raise PolicyBlocked('scaffold directory changed while it was made')
        pinned = os.fstat(fd)

        def root_is_pinned():
            # The open descriptor must still be the folder at the validated path: a root moved or replaced
            # since would take the documents somewhere the registry does not name.
            try:
                current = os.stat(real_root, follow_symlinks=False)
            except OSError:
                return False
            return stat.S_ISDIR(current.st_mode) and (current.st_dev, current.st_ino) == (pinned.st_dev, pinned.st_ino)

        def root_is_validated():
            # Every part of the path is resolved again: a parent swapped for a link changes the answer even
            # when the last part still names the pinned folder.
            try:
                return root_is_pinned() and guard.validate_path(unit['name'], '.', force_high=True) == real_root
            except PolicyBlocked:
                return False

        if not root_is_pinned():
            raise PolicyBlocked('scaffold directory changed while it was made')
        for doc, template in docs:
            label = primary + '/' + doc
            if template is None:
                skipped.append(label)
                continue
            writer = PolicyGuard(hub_root, synthetic)
            _refuse_links(writer, label)
            target = writer.validate_write_path(unit['name'], doc)
            if target.exists:
                skipped.append(label)
                continue
            # A document that became a link after the check resolves elsewhere: nothing is made there.
            if target.resolved_path != real_root / doc:
                raise PolicyBlocked('scaffold path changed while it was made: ' + label)
            body = read_regular_bytes(template)
            if labels is not None:
                try:
                    body = handoff_templates.apply_labels(body.decode('utf-8'), harness_config.default_labels(),
                                                          labels).encode('utf-8')
                except ValueError as exc:  # UnicodeDecodeError included: the template is not usable text
                    raise RuntimeFailure('handoff template cannot take the configured labels') from exc
            # Made under the validated root's descriptor, by the declared name, never through a link.
            # Checked just before and again once the file exists (below): the root is still where it was.
            if not root_is_validated():
                raise PolicyBlocked('scaffold directory changed while it was made')
            try:
                out = os.open(doc, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o666, dir_fd=fd)
            except FileExistsError:
                skipped.append(label)
                continue
            info = os.fstat(out)
            entry = ('file', real_root / doc, (info.st_dev, info.st_ino), body)
            index = len(made)
            made.append(entry + (False,))
            with os.fdopen(out, 'wb') as stream:
                stream.write(body)
                stream.flush()
                os.fsync(stream.fileno())
            made[index] = entry + (True,)          # written in full: from now on only the whole body is this run's
            if not root_is_validated():
                # The root went elsewhere while the document was written: take it back through the descriptor,
                # but only while it is the same file and still holds exactly what this run wrote.
                try:
                    now = os.stat(doc, dir_fd=fd, follow_symlinks=False)
                    if (now.st_dev, now.st_ino) == (info.st_dev, info.st_ino) and _same_as_made(doc, body, True, dir_fd=fd):
                        os.unlink(doc, dir_fd=fd)
                except OSError:
                    pass
                raise PolicyBlocked('scaffold directory changed while it was made')
            created.append(label)
    except OSError as exc:
        raise PolicyBlocked('scaffold file cannot be created safely') from exc
    finally:
        os.close(fd)
    return {'created': created, 'skipped': skipped}


# --- what is left to ask ---------------------------------------------------------------------------

def follow_up(registry, unit):
    """Things that write outside the hub and so are the user's to decide; each names the command that shows them.
    A high project gets no links, so it is only named, with the reason."""
    if project_links.is_high(registry, unit['name']):
        ask = [{'about': 'project-links', 'why': '%s: %s' % (unit['name'], project_links.NOT_FOR_HIGH)}]
    else:
        ask = [{'about': 'project-links', 'show_with': project_links.show_with(unit['name']),
                'why': 'an agent opened in the project folder may not see the hub skills, so a wrap-up there is lost'}]
    if unit.get('do_not_read'):
        ask.append({'about': 'deny-rules', 'show_with': 'ops gen-deny --user-settings --dry-run',
                    'why': 'the paths are refused by ops, but not by the agent\'s own reading and search tools until '
                           'deny rules are written'})
    return ask


# --- command ---------------------------------------------------------------------------------------

def _hook(options, name):
    hook = options.get(name)
    if hook is not None:
        hook()


def _registry_state(registry_path, before_digest, after_digest):
    """'before', 'after' (this run's bytes), 'other' or 'unreadable'."""
    try:
        current = _current_digest(registry_path)
    except (OSError, RuntimeFailure):
        return 'unreadable'
    return 'before' if current == before_digest else 'after' if current == after_digest else 'other'


def _changes_line(action, unit, confirmed, before_digest, after_digest, now):
    entry = {'ts': now, 'action': action, 'name': unit['name'], 'primary_path': unit['primary_path'],
             'confirmed': confirmed, 'before_sha256': before_digest, 'after_sha256': after_digest}
    return (json.dumps(entry, ensure_ascii=False, separators=(',', ':')) + '\n').encode('utf-8')


def _now(options):
    return options.get('_now') or datetime.datetime.now().astimezone().isoformat()


class _HeldInterrupts:
    """Hold SIGINT while the recovery runs; on leaving, the previous handler is back and a held SIGINT goes
    to it. Off the main thread (where no handler can be set) the handler is left as it is."""

    def __enter__(self):
        self.previous, self.held = None, False
        if threading.current_thread() is threading.main_thread():
            previous = signal.getsignal(signal.SIGINT)
            if previous is not None:            # None: a handler not set from Python, left as it is
                self.previous = previous
                signal.signal(signal.SIGINT, self._hold)
        return self

    def _hold(self, signum, frame):
        self.held = True

    def __exit__(self, *exc_info):
        if self.previous is not None:
            signal.signal(signal.SIGINT, self.previous)
            if self.held:
                signal.raise_signal(signal.SIGINT)
        return False


def _recover(hub_root, layout, registry_path, original, before_digest, after_digest, unit, confirmed, options, log):
    """After a failed update: put this run's registry bytes back, note it in the log, and say what is left.

    Returns (error, state): state is the registry's final state ('before' means this run left no unit).
    """
    _hook(options, '_during_recover')
    backup = layout.output_rel('registry_backup')
    state = _registry_state(registry_path, before_digest, after_digest)
    if state == 'after':
        try:
            replace_registry(hub_root, registry_path, original, after_digest)
        except (OSError, RuntimeFailure):
            pass
        # A restore may fail after its own replace, so the file decides.
        state = _registry_state(registry_path, before_digest, after_digest)
        if state == 'before':
            message = 'registry update could not be verified; previous registry restored'
            if log.left:
                try:
                    with ChangeLog(hub_root) as changes:
                        changes.append_line(_changes_line('revert-add-unit', unit, confirmed, after_digest,
                                                          before_digest, _now(options)))
                except RuntimeFailure:
                    message += '; the change log still lists the unit as added'
            return RuntimeFailure(message), state
    if state == 'after':
        return RuntimeFailure('registry update failed and could not be undone; registry still holds the new unit; '
                              'previous registry at ' + backup), state
    if state == 'before':
        return RuntimeFailure('registry update failed; registry unchanged'), state
    if state == 'other':
        return RuntimeFailure('registry changed during write; registry left as the other writer made it'), state
    return RuntimeFailure('registry update failed and the registry cannot be read; it may hold the new unit; '
                          'previous registry at ' + backup), state


def read_backup(hub_root):
    """The backup's bytes before this run (None when there is none), read through the pinned output parents.

    Parents are not created: a missing backup folder means there is no backup yet.
    """
    try:
        output = FixedHarnessOutput(hub_root, 'registry_backup', create_parents=False).__enter__()
    except RuntimeFailure as exc:
        if isinstance(exc.__cause__, FileNotFoundError):
            return None
        raise
    fd = None
    try:
        if output.before is None:
            return None
        fd = os.open(output.parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=output.parent_fd)
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                or (info.st_dev, info.st_ino) != (output.before.st_dev, output.before.st_ino)):
            raise RuntimeFailure('registry backup changed while it was read')
        chunks, size = [], 0
        while True:
            chunk = os.read(fd, 1 << 16)
            if not chunk:
                break
            size += len(chunk)
            if size > MAX_REGISTRY_BYTES:
                raise RuntimeFailure('registry backup exceeds byte limit')
            chunks.append(chunk)
        return b''.join(chunks)
    except OSError as exc:
        raise RuntimeFailure('registry backup cannot be read') from exc
    finally:
        if fd is not None:
            os.close(fd)
        output.close()


def restore_backup(hub_root, previous):
    """Put the backup back as it was before this run (removed when there was none). Best effort: True when done."""
    try:
        if previous is None:
            with FixedHarnessOutput(hub_root, 'registry_backup', create_parents=False) as output:
                output.remove()
        else:
            write_harness_output(hub_root, 'registry_backup', previous)
        return True
    except RuntimeFailure as exc:
        return previous is None and isinstance(exc.__cause__, FileNotFoundError)
    except OSError:
        return False


def run(hub_root, registry, config, options):
    layout = hub_layout(hub_root)
    unit = read_input(options)
    today = options.get('_today') or datetime.date.today().isoformat()
    registry_path = registry.registry_path
    original = read_regular_bytes(registry_path, MAX_REGISTRY_BYTES)
    if 'sha256:' + _digest(original) != registry.revision:
        raise RuntimeFailure('registry changed during run', registry.revision)
    check_outputs_apart(hub_root, layout, registry_path)
    try:
        text = original.decode('utf-8')
    except UnicodeDecodeError as exc:
        raise _shape('registry is not UTF-8') from exc
    new_text, entry = splice(text, unit, today)
    payload = new_text.encode('utf-8')
    synthetic = load_synthetic(payload, layout)
    if not _same_shape(registry.source, synthetic.source, unit, today):
        raise _shape('registry text cannot be extended without changing existing entries')
    written = synthetic.source['units'][-1]
    added, left_out = archive_docs(hub_root, synthetic, written['name'], written.get('handoff_docs', []))
    if added:
        unit = dict(unit, handoff_docs=unit['handoff_docs'] + added)
        new_text, entry = splice(text, unit, today)
        payload = new_text.encode('utf-8')
        synthetic = load_synthetic(payload, layout)
        if not _same_shape(registry.source, synthetic.source, unit, today):
            raise _shape('registry text cannot be extended without changing existing entries')
        written = synthetic.source['units'][-1]
    check_bootstrap_room(synthetic)
    make = bool(options.get('scaffold'))
    plan = check_unit(hub_root, synthetic, written, make)
    data = {'unit': written, 'written': False, 'entry': entry, 'registry_revision_after': None, 'backup': None,
            'scaffold': {'created': [], 'skipped': []}}
    # The root is missing and nothing in this run makes it.
    warnings = [] if plan.root_exists or make else [{'code': 'W_MISSING_ROOT', 'message': 'unit root is missing'}]
    warnings += [{'code': 'W_ARCHIVE_NOT_DECLARED', 'message': 'not declared, so records cannot move there: ' + path}
                 for path in left_out]
    data['ask'] = follow_up(synthetic, written)
    if options.get('dry_run'):
        data['scaffold']['would_create'] = plan.would_create
        return data, warnings, 0
    confirmed = check_confirmed(options.get('confirmed'), 'add-unit requires --confirmed')
    before_digest, after_digest = _digest(original), _digest(payload)
    # Built and encoded before the lock: nothing in the write can fail on the line's text.
    line = _changes_line('add-unit', written, confirmed, before_digest, after_digest, _now(options))
    _hook(options, '_before_lock')
    # A kernel lock: a lock file left by a killed run does not block; only a live writer holding it does.
    with FixedHarnessOutput(hub_root, 'registry_lock') as lock:
        with lock.held('registry lock is held by another writer'):
            registry.assert_unchanged()
            previous_backup = read_backup(hub_root)
            made = []
            log = ChangeLog(hub_root)
            if make:
                data['scaffold'] = scaffold(hub_root, synthetic, written, plan, made,
                                            labels=config['handoff']['labels'] if config else None)
            try:
                # Inside the recovery block: the backup and the replace can each fail after their bytes landed.
                write_harness_output(hub_root, 'registry_backup', original)
                replace_registry(hub_root, registry_path, payload, before_digest, options.get('_before_replace'))
                _hook(options, '_after_replace')
                reloaded = load_hub_registry(hub_root)
                if reloaded.revision != 'sha256:' + after_digest or written not in reloaded.source['units']:
                    raise RuntimeFailure('registry reread does not show the new unit')
                with log:
                    log.append_line(line)
            except BaseException as exc:
                # An interrupt (Ctrl+C, SystemExit) takes the same recovery as a failure; only a kill or a power
                # loss can leave the registry replaced without its change line. A Ctrl+C during the recovery
                # waits for it to end and then goes to the previous handler.
                with _HeldInterrupts():
                    failure, state = _recover(hub_root, layout, registry_path, original, before_digest,
                                              after_digest, written, confirmed, options, log)
                    if not isinstance(exc, Exception):
                        failure = RuntimeFailure('registry update was interrupted; ' + str(failure))
                    if state == 'before':
                        # No unit was added: the previous backup and the tree go back as they were, except what
                        # changed since this run made it.
                        if not restore_backup(hub_root, previous_backup):
                            failure = RuntimeFailure(str(failure) + '; the previous backup could not be put back')
                        failure = _with_note(failure, _kept_note(hub_root, _undo(made)))
                    raise failure from exc
    data.update(written=True, registry_revision_after='sha256:' + after_digest,
                backup=layout.output_rel('registry_backup'))
    return data, warnings, 0


if __name__ == '__main__':
    from ops_runtime_cli import main
    raise SystemExit(main(['add-unit'] + sys.argv[1:]))

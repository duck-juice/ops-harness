"""Fail-closed Ops v2 runtime, shared by all eight commands."""
from __future__ import annotations

import datetime
import fcntl
import hashlib
import json
import os
import re
import stat
import secrets
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path, PurePosixPath
from typing import Any, Dict, Optional, Sequence

import harness_layout
from harness_layout import POLICY_FILE, LayoutError, load_layout
from harness_paths import (GlobMatcher, Places, actual_name, canonical, case_insensitive_fs, resolved,
                           contains, validate_relative)
from registry_schema import closed_reserved, closed_yaml, validate_registry, REQUIRED_UNIT_FIELDS

SCHEMA_VERSION = '2.0'
MAX_REGISTRY_BYTES = 1024 * 1024
MAX_UNITS = 256
MAX_MANIFEST = 32
MAX_PURPOSE_CHARS = 512
MAX_RESTRICTION_CHARS = 200
MAX_BOOTSTRAP_BYTES = 512 * 1024
MAX_BODY_BYTES = 200_000
# Bytes one read hands out are at most MAX_BODY_BYTES. A decisions document only grows, so the tools that find, list
# and add decisions read up to this much of it.
MAX_DECISIONS_BYTES = 4 * 1024 * 1024
MAX_LISTED_ARCHIVES = 16  # per document, the newest ones
MAX_CONFIRM_CHARS = 200
SENSITIVITY_RANK = {'low': 0, 'med': 1, 'high': 2}
SENSITIVITY_BEHAVIOR = {'low': {'confirmation_required': False}, 'med': {'confirmation_required': False}, 'high': {'confirmation_required': True}}


class RuntimeFailure(Exception):
    error_code, exit_code = 'E_INTERNAL', 70
    def __init__(self, message, revision=None):
        super().__init__(message)
        self.revision = revision


class UsageError(RuntimeFailure):
    error_code, exit_code = 'E_USAGE', 2


class RegistryInvalid(RuntimeFailure):
    error_code, exit_code = 'E_REGISTRY_INVALID', 4


class ConfigInvalid(RuntimeFailure):
    error_code, exit_code = 'E_CONFIG_INVALID', 4


class BoundsExceeded(RuntimeFailure):
    error_code, exit_code = 'E_BOUNDS_EXCEEDED', 5


class PolicyBlocked(RuntimeFailure):
    error_code, exit_code = 'E_POLICY_BLOCKED', 3
    def __init__(self, message, revision=None, block_reason='policy_blocked'):
        super().__init__(message, revision)
        self.block_reason = block_reason


class BodyReadFailure(RuntimeFailure):
    error_code, exit_code = 'E_BODY_READ_ERROR', 3


class UnitNotFound(RuntimeFailure):
    error_code, exit_code = 'E_UNIT_NOT_FOUND', 2


def requires_confirmation(sensitivity):
    return SENSITIVITY_BEHAVIOR[sensitivity]['confirmation_required']


def hub_layout(hub_root):
    """The hub's layout; unusable core defaults are internal (70), a bad .ops-layout is E_REGISTRY_INVALID (4)."""
    try:
        harness_layout.load_defaults()
    except LayoutError as exc:
        raise RuntimeFailure('runtime core unavailable') from exc
    root = Path(str(hub_root))
    try:
        # An absolute root stays lexical (same path the dispatcher checked); a relative one is anchored.
        return load_layout(root if root.is_absolute() else Path(os.path.abspath(str(root))))
    except LayoutError as exc:
        raise RegistryInvalid('hub layout is invalid') from exc


@dataclass(frozen=True)
class Unit:
    name: str
    primary_path: str
    purpose: str
    kind: str
    lifecycle: str
    sensitivity: str
    handoff_docs: Sequence[str] = ()
    do_not_read: Sequence[str] = ()
    keywords: Optional[Sequence[str]] = None
    restrictions: Sequence[str] = ()
    instructions: str = 'owner'
    derived_from: Optional[str] = None
    judgment_ref: Optional[str] = None
    applied_sensitivity: Optional[str] = None
    effective_do_not_read: Sequence[str] = ()

    def projection(self):
        value = {key: getattr(self, key) for key in ('name', 'purpose', 'kind', 'lifecycle', 'sensitivity')}
        if self.applied_sensitivity is not None and self.applied_sensitivity != self.sensitivity:
            value['applied_sensitivity'] = self.applied_sensitivity
        if self.keywords is not None:
            value['keywords'] = list(self.keywords)
        return value


@dataclass(frozen=True)
class LoadedRegistry:
    revision: str
    units: Sequence[Unit]
    source: Optional[Dict[str, Any]] = None
    registry_path: Optional[Path] = None
    effective_denies: Sequence[str] = ()
    raw_size_bytes: int = 0

    def applied_sensitivity(self, unit_or_name):
        unit = self.unit(unit_or_name) if isinstance(unit_or_name, str) else unit_or_name
        return unit.applied_sensitivity or unit.sensitivity

    def unit(self, name):
        for unit in self.units:
            if unit.name == name:
                return unit
        raise UnitNotFound('exact unit was not found')

    def assert_unchanged(self):
        try:
            raw = read_regular_bytes(self.registry_path, MAX_REGISTRY_BYTES)
            revision = 'sha256:' + hashlib.sha256(raw).hexdigest()
        except Exception as exc:
            raise RuntimeFailure('registry changed during run', self.revision) from exc
        if revision != self.revision:
            raise RuntimeFailure('registry changed during run', self.revision)


@dataclass(frozen=True)
class ContextResult:
    unit: Unit
    context_status: str
    manifest: Sequence[Dict[str, Any]]
    unit_root: Optional[str] = None
    block_reason: Optional[str] = None
    restrictions: Sequence[str] = ()
    instructions: str = 'owner'
    warnings: Sequence[Dict[str, str]] = ()


@dataclass(frozen=True)
class WriteTarget:
    unit: Optional[Unit]
    relative_path: str
    lexical_path: Path
    resolved_path: Path
    exists: bool
    hub: bool = False


_ARCHIVE_NAME = re.compile(r'(?:CONTEXT|SESSION_LOG)\.archive\.md|' + harness_layout.NUMBERED_ARCHIVE)


def archive_of(relative_path):
    """(document, newest archive) when the path is where the closing tools move old text of a CONTEXT.md or
    SESSION_LOG.md beside it: its .archive.md and .archive.001.md to .archive.999.md. None for every other name."""
    head, slash, name = str(relative_path).rpartition('/')
    if _ARCHIVE_NAME.fullmatch(name) is None:
        return None
    document = head + slash + name.split('.')[0]
    return document + '.md', document + '.archive.md'


def is_handoff(unit, relative_path):
    """Whether the path is a registered document of the unit or an archive of one."""
    archive = archive_of(relative_path)
    return relative_path in unit.handoff_docs or (archive is not None and archive[0] in unit.handoff_docs)


def _safe_relative_path(value, label='path', allow_glob=False):
    from harness_paths import validate_pattern
    try:
        return validate_pattern(value) if allow_glob else validate_relative(value)
    except ValueError as exc:
        raise RegistryInvalid(label + ' is invalid') from exc


def _materialize(source):
    raw = source['units']
    by_name = {u['name']: u for u in raw}
    applied = {u['name']: u['sensitivity'] for u in raw}
    # Monotone finite lattice handles ancestor/origin dependencies without recursion.
    for _ in range(len(raw) * len(SENSITIVITY_RANK) + 1):
        changed = False
        for u in raw:
            grades = [u['sensitivity']]
            if 'derived_from' in u:
                grades.append(applied[u['derived_from']])
            grades.extend(applied[a['name']] for a in raw if a is not u and contains(canonical(a['primary_path']), canonical(u['primary_path'])))
            grade = max(grades, key=SENSITIVITY_RANK.__getitem__)
            if grade != applied[u['name']]:
                applied[u['name']] = grade
                changed = True
        if not changed:
            break
    result = []
    for u in raw:
        origin = by_name.get(u.get('derived_from'))
        denies, restrictions = list(u.get('do_not_read', [])), []
        instructions = u.get('instructions', 'owner')
        if origin is not None:
            prefix = origin['primary_path']
            for pattern in origin.get('do_not_read', []):
                if canonical(pattern) == canonical(prefix) or canonical(pattern).startswith(canonical(prefix) + '/'):
                    suffix = '/'.join(pattern.split('/')[len(prefix.split('/')):])
                    pattern = u['primary_path'] + ('/' + suffix if suffix else '')
                denies.append(pattern)
            restrictions.extend(origin.get('restrictions', []))
            if origin.get('instructions') == 'external':
                instructions = 'external'
        restrictions.extend(u.get('restrictions', []))
        result.append(Unit(**{k:u[k] for k in REQUIRED_UNIT_FIELDS},
                           handoff_docs=tuple(u.get('handoff_docs', [])), do_not_read=tuple(u.get('do_not_read', [])),
                           keywords=None if 'keywords' not in u else tuple(u['keywords']),
                           restrictions=tuple(dict.fromkeys(restrictions)), instructions=instructions,
                           derived_from=u.get('derived_from'), judgment_ref=u.get('judgment_ref'),
                           applied_sensitivity=applied[u['name']], effective_do_not_read=tuple(dict.fromkeys(denies))))
    return tuple(result)


class StrictRegistryLoader:
    """Closed registry loader. reserved is required: the layout's reserved paths no unit may overlap."""
    def __init__(self, registry_path, *, reserved):
        self.registry_path = Path(registry_path)
        self.reserved = closed_reserved(reserved)

    def load(self):
        revision = None
        try:
            try:
                raw = read_regular_bytes(self.registry_path, MAX_REGISTRY_BYTES)
            except BoundsExceeded:
                raise
            except Exception as exc:
                raise RegistryInvalid('registry cannot be read') from exc
            revision = 'sha256:' + hashlib.sha256(raw).hexdigest()
            try:
                source = validate_registry(closed_yaml(raw), reserved=self.reserved)
            except (ValueError, TypeError, RecursionError) as exc:
                raise RegistryInvalid('registry YAML or schema is invalid') from exc
            raw_units = source['units']
            if len(raw_units) > MAX_UNITS:
                raise BoundsExceeded('registry unit count exceeds limit')
            for u in raw_units:
                if len(u['purpose']) > MAX_PURPOSE_CHARS or len(u.get('handoff_docs', [])) > MAX_MANIFEST or any(len(r) > MAX_RESTRICTION_CHARS for r in u.get('restrictions', [])):
                    raise BoundsExceeded('registry field exceeds limit')
            units = _materialize(source)
            denies = list(source['meta']['default_deny'])
            for u in units:
                denies.extend(u.effective_do_not_read)
            return LoadedRegistry(revision, units, source, self.registry_path, tuple(dict.fromkeys(denies)), len(raw))
        except RuntimeFailure as exc:
            exc.revision = revision
            raise


def load_hub_registry(hub_root):
    """Standard entry: the layout's registry file, checked against the layout's reserved paths."""
    layout = hub_layout(hub_root)
    return StrictRegistryLoader(layout.path('registry'), reserved=layout.reserved_paths()).load()


class RoutingProjection:
    @staticmethod
    def units(registry):
        return [u.projection() for u in registry.units]


def _contains(root, candidate):
    return contains(root, candidate)


def _relative_within(root, path):
    """Path of path below root by component count; callers have checked contains(root, path) first.

    os.path.relpath compares spellings, so a root spelled with another case or Unicode form than the
    disk gives '../<disk name>/...'. contains() compares canonical forms segment by segment, so the
    first len(root.parts) components of path are root's (S1).
    """
    rest = Path(path).parts[len(Path(root).parts):]
    return '/'.join(rest) if rest else '.'


def validate_confirmation(registry, unit, reason):
    if reason is None:
        return None
    if not requires_confirmation(registry.applied_sensitivity(unit)) or type(reason) is not str or not 1 <= len(reason.strip()) <= MAX_CONFIRM_CHARS:
        raise UsageError('confirm-high requires an applied high unit and a nonempty reason of at most 200 codepoints')
    return reason.strip()


class PolicyGuard:
    def __init__(self, ops_root, registry, *, fs_hook=None, after_validate=None, after_first_read=None):
        self.ops_root = Path(os.path.abspath(str(ops_root)))
        self.registry = registry
        self.units = {u.name:u for u in registry.units} if registry is not None else {}
        self.fs_hook = fs_hook
        self.after_validate = after_validate
        self.after_first_read = after_first_read
        self.real_ops_root = None
        self.insensitive = None
        self._hub_insensitive = None
        self._layout = None
        self._reserved_real = None
        self._disk_ops_root = None
        self._deny_matchers = {}

    def layout(self):
        """The hub layout, loaded on first use (never before the high gate)."""
        if self._layout is None:
            self._layout = hub_layout(self.ops_root)
        return self._layout

    def _fs(self, op, path):
        if self.fs_hook is not None:
            self.fs_hook(op, Path(path))

    def _ensure_fs(self):
        if self.real_ops_root is not None:
            return
        layout = self.layout()
        self._fs('resolve', self.ops_root)
        try:
            # The probe is the registry's first segment, which exists whenever the registry does.
            probe = layout.probe_name()
            self._fs('case_probe', self.ops_root / probe)
            insensitive = case_insensitive_fs(self.ops_root, probe)
            # S1: the disk spelling of the hub root. Every resolved path (see _resolve) starts with it,
            # whatever case or Unicode form OPS_HUB_ROOT was written in.
            disk_root = actual_name(self.ops_root, insensitive)
            real_root = disk_root.resolve()
        except (OSError, RuntimeError, ValueError) as exc:
            raise PolicyBlocked('hub root cannot be resolved') from exc
        self._disk_ops_root = disk_root
        self.insensitive = self._hub_insensitive = insensitive
        self.real_ops_root = real_root

    def _grade(self, unit, force_high=False):
        if requires_confirmation(self.registry.applied_sensitivity(unit)) and not force_high:
            raise PolicyBlocked('confirmation required', block_reason='confirmation_required')

    def _unit_fs(self, unit):
        """Choose comparison rules for the unit's volume after the high gate."""
        self._ensure_fs()
        root = self.ops_root / unit.primary_path
        self._fs('stat', root)
        try:
            root_dev = root.stat().st_dev
            hub_dev = self.ops_root.stat().st_dev
        except OSError:
            self.insensitive = self._hub_insensitive
            return
        if root_dev != hub_dev:
            self._fs('case_probe', root)
            self.insensitive = case_insensitive_fs(root)
        else:
            self.insensitive = self._hub_insensitive

    def _lexical(self, unit, relative_path):
        if relative_path != '.':
            try:
                validate_relative(relative_path)
            except ValueError as exc:
                raise PolicyBlocked('handoff path is invalid') from exc
        root = self.ops_root / unit.primary_path
        candidate = root if relative_path == '.' else root / relative_path
        relative = candidate.relative_to(self.ops_root).as_posix()
        # Conservative lexical comparison before any root existence lookup.
        insensitive = self.insensitive if self.insensitive is not None else True
        if self._denies(insensitive).matches(relative):
            raise PolicyBlocked('handoff path is denied')
        for owner in self.registry.units:
            if owner.name != unit.name and contains(owner.primary_path, relative, insensitive) and not (owner.primary_path != unit.primary_path and contains(owner.primary_path, unit.primary_path, insensitive)):
                raise PolicyBlocked('handoff belongs to another registered unit')
        return root, candidate

    def _denies(self, insensitive):
        """The matcher for every denied pattern of this registry, which does not change while the guard lives."""
        if insensitive not in self._deny_matchers:
            self._deny_matchers[insensitive] = GlobMatcher(self.registry.effective_denies, insensitive)
        return self._deny_matchers[insensitive]

    def _unit_hint(self, path):
        """' for unit <name>' when path lies in a registered folder; '' when a unit around it needs confirmation."""
        if self.registry is None:
            return ''
        try:
            relative = Path(path).relative_to(self.ops_root).as_posix()
        except ValueError:
            return ''
        owners = [u for u in self.registry.units if contains(u.primary_path, relative, True)]
        if not owners or any(requires_confirmation(self.registry.applied_sensitivity(u.name)) for u in owners):
            return ''
        return ' for unit ' + max(owners, key=lambda u: len(u.primary_path)).name

    def _resolve(self, path, places=None):
        """Where path really is. Paths that belong to one judgement share its Places, which answers in plain strings."""
        self._fs('resolve', path)
        lexical = path
        try:
            path, root = str(path), str(self.ops_root)
            if self._disk_ops_root is not None and (path == root or path.startswith(root + '/')):
                # S1: the hub-root prefix takes the disk spelling even when the unit's own volume is
                # case-sensitive, so resolved paths and real_ops_root always share one spelling.
                path = str(self._disk_ops_root) + path[len(root):]
            if places is not None:
                return places.find(path)
            return resolved(actual_name(path, self.insensitive))
        except (OSError, RuntimeError, ValueError) as exc:
            raise PolicyBlocked('path resolution failed' + self._unit_hint(lexical)) from exc

    def _is_denied(self, unit, lexical_path, real_path, places=None):
        places = places or Places(self.insensitive)
        for path, root in ((lexical_path, self.ops_root), (real_path, self.real_ops_root)):
            if not contains(root, path, self.insensitive):
                raise PolicyBlocked('handoff path escapes hub')
            relative = _relative_within(root, path)
            if self._denies(self.insensitive).matches(relative):
                return True
        # A deny rooted at a link alias also protects its resolved destination.
        for pattern in self.registry.effective_denies:
            parts = pattern.split('/')
            split = next((i for i,p in enumerate(parts) if '*' in p or '?' in p), len(parts))
            prefix = self._resolve(os.path.join(str(self.ops_root), *parts[:split]), places)
            if contains(self.real_ops_root, prefix, self.insensitive):
                rel = _relative_within(self.real_ops_root, prefix)
                translated = '/'.join(([] if rel == '.' else [rel]) + parts[split:])
                # A pattern that is spelled the same after its prefix was resolved was already asked above.
                if translated and translated != pattern and GlobMatcher([translated], self.insensitive).matches(
                        _relative_within(self.real_ops_root, real_path)):
                    return True
        return False

    def validate_path(self, exact_unit, relative_path, force_high=False):
        unit = self.registry.unit(exact_unit)
        self._grade(unit, force_high)
        self._unit_fs(unit)
        root, candidate = self._lexical(unit, relative_path)
        places = Places(self.insensitive)  # for this judgement only: the next one looks at the disk again
        real_root, real_path = Path(self._resolve(root, places)), Path(self._resolve(candidate, places))
        if not contains(self.real_ops_root, real_root, self.insensitive) or not contains(real_root, real_path, self.insensitive):
            raise PolicyBlocked('handoff path escapes unit')
        self._reject_reserved(real_root, real_path)
        if self._is_denied(unit, candidate, real_path, places):
            raise PolicyBlocked('handoff path is denied')
        self._fs('stat', root)
        try:
            info = real_root.stat()
            if not stat.S_ISDIR(info.st_mode):
                raise PolicyBlocked('unit root must be a directory')
        except FileNotFoundError:
            pass
        except OSError as exc:
            raise PolicyBlocked('unit root metadata cannot be read') from exc
        insensitive = self.insensitive
        for owner in self.registry.units:
            owner_lexical = os.path.join(str(self.ops_root), owner.primary_path)
            owner_real = self._resolve(owner_lexical, places)
            lex_owner = contains(owner_lexical, candidate, insensitive)
            real_owner = contains(owner_real, real_path, insensitive)
            if not (lex_owner or real_owner):
                continue
            if owner.name != unit.name:
                lex_ancestor = not contains(root, owner_lexical, insensitive) and contains(owner_lexical, root, insensitive)
                real_ancestor = not contains(real_root, owner_real, insensitive) and contains(owner_real, real_root, insensitive)
                if (lex_owner and not lex_ancestor) or (real_owner and not real_ancestor):
                    raise PolicyBlocked('handoff belongs to another registered unit')
                if requires_confirmation(self.registry.applied_sensitivity(owner)) and not force_high:
                    raise PolicyBlocked('confirmation required', block_reason='confirmation_required')
        return real_path

    def _reserved_real_paths(self):
        """Resolved locations of the layout's reserved paths, compared with hub-volume rules."""
        if self._reserved_real is None:
            saved = self.insensitive
            self.insensitive = self._hub_insensitive
            try:
                self._reserved_real = tuple(self._resolve(self.ops_root / item) for item in self.layout().reserved_paths())
            finally:
                self.insensitive = saved
        return self._reserved_real

    def _reject_reserved(self, real_root, real_path):
        """A unit root that resolves onto, into or above a reserved path (core, state, registry, hub
        handoff directory, .ops-layout, the hub root itself) is never read or written through."""
        layout = self.layout()
        def relative(path):
            return _relative_within(self.real_ops_root, path)
        if layout.is_reserved(relative(real_root), ancestors=True) or layout.is_reserved(relative(real_path), ancestors=False):
            raise PolicyBlocked('handoff path is reserved')
        insensitive = self.insensitive
        for item in self._reserved_real_paths():
            if contains(item, real_root, insensitive) or contains(real_root, item, insensitive) or contains(item, real_path, insensitive):
                raise PolicyBlocked('handoff path is reserved')

    def _stat_target(self, real_path, missing_ok=False):
        self._fs('stat', real_path)
        try:
            info = real_path.stat()
        except FileNotFoundError as exc:
            if missing_ok:
                return None
            raise BodyReadFailure('handoff is missing') from exc
        except OSError as exc:
            raise PolicyBlocked('handoff metadata cannot be read') from exc
        self._validate_file(info, None)
        return info

    @staticmethod
    def _validate_file(info, max_bytes=MAX_BODY_BYTES):
        if not stat.S_ISREG(info.st_mode):
            raise PolicyBlocked('handoff must be a regular file')
        if max_bytes is not None and info.st_size > max_bytes:
            raise BoundsExceeded('handoff body exceeds byte limit')

    def context(self, exact_unit, confirm_high=None):
        unit = self.registry.unit(exact_unit)
        reason = validate_confirmation(self.registry, unit, confirm_high)
        if requires_confirmation(self.registry.applied_sensitivity(unit)) and reason is None:
            return ContextResult(unit, 'blocked', [], block_reason='confirmation_required')
        # All lexical entries checked before missing-root handling.
        self._unit_fs(unit)
        self._lexical(unit, '.')
        for path in unit.handoff_docs:
            self._lexical(unit, path)
        real_root = self.validate_path(unit.name, '.', reason is not None)
        self._fs('stat', real_root)
        try:
            root_info = real_root.stat()
        except FileNotFoundError:
            warnings = [{'code':'W_MISSING_ROOT', 'message':'unit root is missing'}]
            if reason is not None:
                self._ledger(unit, [], reason, 'context')
                warnings += self._confirmed_warning()
            return ContextResult(unit, 'missing_root', [], restrictions=unit.restrictions, instructions=unit.instructions, warnings=warnings)
        if not stat.S_ISDIR(root_info.st_mode):
            raise PolicyBlocked('unit root must be a directory')
        manifest = []
        for path in unit.handoff_docs:
            real_path = self.validate_path(unit.name, path, reason is not None)
            info = self._stat_target(real_path, missing_ok=True)
            manifest.append({'relative_path':path, 'exists':info is not None, 'size_bytes':info.st_size if info else 0, 'over_limit':bool(info and info.st_size > MAX_BODY_BYTES)})
        for path, size in self._archives(unit, reason is not None):
            manifest.append({'relative_path':path, 'exists':True, 'size_bytes':size, 'over_limit':size > MAX_BODY_BYTES})
        warnings = []
        if reason is not None:
            self._ledger(unit, [], reason, 'context')
            warnings = self._confirmed_warning()
        return ContextResult(unit, 'available' if manifest else 'none', manifest, str(self.ops_root / unit.primary_path), restrictions=unit.restrictions, instructions=unit.instructions, warnings=warnings)

    @staticmethod
    def _confirmed_warning():
        return [{'code':'W_HIGH_CONFIRMED', 'message':'applied high access confirmed'}]

    def revalidate_unit_directory(self, name, canonical_path, directory_fd, *, force_high=False):
        path = self.validate_path(name, '.', force_high=force_high)
        try:
            current, pinned = path.stat(), os.fstat(directory_fd)
        except OSError as exc:
            raise PolicyBlocked('unit directory became unavailable') from exc
        if path != canonical_path or not stat.S_ISDIR(pinned.st_mode) or (current.st_dev,current.st_ino) != (pinned.st_dev,pinned.st_ino):
            raise PolicyBlocked('unit directory changed before execution')
        return path

    @contextmanager
    def pin_unit_directory(self, name, *, force_high=False):
        path = self.validate_path(name, '.', force_high=force_high)
        directory_fd = None
        try:
            try:
                before = path.stat()
                directory_fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
                pinned = os.fstat(directory_fd)
            except OSError as exc:
                raise PolicyBlocked('unit directory cannot be pinned') from exc
            if not stat.S_ISDIR(pinned.st_mode) or (before.st_dev,before.st_ino) != (pinned.st_dev,pinned.st_ino):
                raise PolicyBlocked('unit directory changed before pinning')
            self.revalidate_unit_directory(name, path, directory_fd, force_high=force_high)
            yield path, directory_fd
        finally:
            if directory_fd is not None:
                os.close(directory_fd)

    def _ledger(self, unit, paths, reason, command):
        entry = {'ts':datetime.datetime.now().astimezone().isoformat(), 'command':command, 'unit':unit.name, 'paths':list(paths), 'reason':reason}
        raw = (json.dumps(entry, ensure_ascii=False, separators=(',', ':')) + '\n').encode('utf-8')
        try:
            with FixedHarnessOutput(self.ops_root, 'high_confirm') as output:
                output.append(raw)
        except (OSError, ValueError, RuntimeFailure) as exc:
            raise RuntimeFailure('high confirmation ledger cannot be written') from exc

    def _read_prevalidated(self, unit, relative_path, real_path, before, force_high, max_bytes, single_link=False):
        if self.after_validate is not None:
            self.after_validate(real_path)
        self._fs('open', real_path)
        raw = _read_verified_regular(real_path, before, max_bytes,
                lambda: self.validate_path(unit.name, relative_path, force_high), self.after_first_read, single_link)
        try:
            return raw.decode('utf-8', errors='strict')
        except UnicodeError as exc:
            raise BodyReadFailure('handoff is not valid UTF-8') from exc

    def read_text(self, exact_unit, relative_path, force_high=False, max_bytes=MAX_BODY_BYTES):
        unit = self.registry.unit(exact_unit)
        real_path = self.validate_path(exact_unit, relative_path, force_high)
        before = self._stat_target(real_path, missing_ok=True)
        if before is None:
            return None
        return self._read_prevalidated(unit, relative_path, real_path, before, force_high, max_bytes)

    def _plain_entry(self, unit, relative_path):
        """Metadata of the name itself when it is a regular file with no second name, else None."""
        path = self.ops_root / unit.primary_path / relative_path
        self._fs('lstat', path)
        try:
            info = path.lstat()
        except OSError:
            return None
        return info if stat.S_ISREG(info.st_mode) and info.st_nlink == 1 else None

    def _archive_path(self, unit, relative_path, force_high):
        """Resolved path of an archive that goes with a registered document and is not registered itself.

        It holds old text of that document. So whatever closes the document or its newest archive closes it too, and
        only a file of its own opens: behind a link could be any other file of the project. The checks run in the
        order in which nothing is said about a denied file, not even whether it is there.
        """
        archive = archive_of(relative_path)
        if archive is None or archive[0] not in unit.handoff_docs:
            raise PolicyBlocked('read path is not declared')
        for path in dict.fromkeys(archive + (relative_path,)):
            real_path = self.validate_path(unit.name, path, force_high)
        if self._plain_entry(unit, relative_path) is None:
            if os.path.lexists(self.ops_root / unit.primary_path / relative_path):
                raise PolicyBlocked('read path is not declared')
            raise BodyReadFailure('handoff is missing')
        return real_path

    def _archives(self, unit, force_high):
        """(path, size) of the archives there are of the unit's registered documents, which context has just validated.
        Registered ones are in the manifest already; one that _archive_path would not open is left out silently."""
        found = []
        for document in unit.handoff_docs:
            head, slash, name = document.rpartition('/')
            if name not in ('CONTEXT.md', 'SESSION_LOG.md'):
                continue
            try:
                names = os.listdir(self.ops_root / unit.primary_path / head)
            except OSError:
                continue
            paths = sorted((path for path in (head + slash + name for name in names)
                            if (archive_of(path) or ('',))[0] == document and path not in unit.handoff_docs), key=lambda path: (len(path), path))
            newest = document[:-len('.md')] + '.archive.md'
            try:
                if paths:
                    self.validate_path(unit.name, newest, force_high)
            except RuntimeFailure:
                continue
            # The newest one and the highest numbers. The first lines of an archive name the one before it.
            for path in paths[:1] + paths[1:][-MAX_LISTED_ARCHIVES:]:
                try:
                    if path != newest:
                        self.validate_path(unit.name, path, force_high)
                except RuntimeFailure:
                    continue
                entry = self._plain_entry(unit, path)
                if entry is not None:
                    found.append((path, entry.st_size))
        return found

    def _open_document(self, unit, relative_path, reason, max_bytes, plain_bytes):
        """(metadata, text) of a registered document or an archive of one, after the ledger line of a high unit.

        max_bytes bounds what is read; plain_bytes does instead for a DECISIONS.md or archive that is a file of its own.
        """
        registered = relative_path in unit.handoff_docs
        if registered:
            real_path = self.validate_path(unit.name, relative_path, reason is not None)
        else:
            real_path = self._archive_path(unit, relative_path, reason is not None)
        before = self._stat_target(real_path)
        entry = self._plain_entry(unit, relative_path)
        plain = (entry is not None and (entry.st_dev, entry.st_ino) == (before.st_dev, before.st_ino)
                 and (is_decisions(relative_path) or archive_of(relative_path) is not None))
        if reason is not None:
            self._ledger(unit, [relative_path], reason, 'read')
        return before, self._read_prevalidated(unit, relative_path, real_path, before, reason is not None,
                                               plain_bytes if plain else max_bytes, single_link=plain or not registered)

    def read(self, exact_unit, relative_path, confirm_high=None, section=None):
        unit = self.registry.unit(exact_unit)
        reason = validate_confirmation(self.registry, unit, confirm_high)
        self._grade(unit, reason is not None)
        if not is_handoff(unit, relative_path):
            raise PolicyBlocked('read path is not declared')
        decisions = is_decisions(relative_path)
        try:
            before, content = self._open_document(unit, relative_path, reason, MAX_BODY_BYTES,
                                                  MAX_DECISIONS_BYTES if decisions and section is not None else MAX_BODY_BYTES)
        except BoundsExceeded as exc:
            raise BoundsExceeded('handoff body exceeds byte limit' + (READ_ONE_DECISION if decisions and section is None else '')) from exc
        if section is not None:
            content = bounded_section(relative_path, content, section)
        return {'unit':unit.projection(), 'relative_path':relative_path, 'size_bytes':before.st_size, 'content':content}, self._confirmed_warning() if reason else []

    def read_for_tool(self, exact_unit, relative_path, confirm_high=None):
        """Text of a DECISIONS.md or an archive, up to MAX_DECISIONS_BYTES, for the tools that list, find, add and move
        records. The checks and the ledger line are those of read. No command hands this text out whole."""
        unit = self.registry.unit(exact_unit)
        reason = validate_confirmation(self.registry, unit, confirm_high)
        self._grade(unit, reason is not None)
        if not is_handoff(unit, relative_path):
            raise PolicyBlocked('read path is not declared')
        return self._open_document(unit, relative_path, reason, MAX_BODY_BYTES, MAX_DECISIONS_BYTES)[1]

    def read_many(self, exact_unit, paths, confirm_high=None, command='status show'):
        unit = self.registry.unit(exact_unit)
        reason = validate_confirmation(self.registry, unit, confirm_high)
        self._grade(unit, reason is not None)
        prepared, result = {}, {}
        for path in dict.fromkeys(paths):
            try:
                real_path = self.validate_path(unit.name, path, reason is not None)
                before = self._stat_target(real_path, missing_ok=True)
                if before is None:
                    result[path] = None
                else:
                    prepared[path] = (real_path, before)
            except RuntimeFailure as exc:
                result[path] = exc
        if reason is not None and prepared:
            self._ledger(unit, list(prepared), reason, command)
        for path, (real_path, before) in prepared.items():
            try:
                result[path] = self._read_prevalidated(unit, path, real_path, before, reason is not None, MAX_BODY_BYTES)
            except RuntimeFailure as exc:
                result[path] = exc
        return result, self._confirmed_warning() if reason and prepared else []

    def validate_write_path(self, exact_unit, relative_path):
        """Metadata-only writer check. High writing has no approval mechanism in v2."""
        unit = self.registry.unit(exact_unit)
        if requires_confirmation(self.registry.applied_sensitivity(unit)):
            raise PolicyBlocked('high handoff writing is unsupported')
        real_path = self.validate_path(exact_unit, relative_path)
        lexical_path = self.ops_root / unit.primary_path / relative_path
        self._validate_write_kind(real_path)
        return WriteTarget(unit, relative_path, lexical_path, real_path, real_path.exists())

    def _fixed_target(self, relative_path, missing_ok=True, single_link=False):
        try:
            validate_relative(relative_path)
        except ValueError as exc:
            raise PolicyBlocked('fixed input path is invalid') from exc
        self._ensure_fs()
        self.insensitive = self._hub_insensitive
        lexical = self.ops_root / relative_path
        parts = relative_path.split('/')
        for depth in range(1, len(parts)):
            parent = self.ops_root.joinpath(*parts[:depth])
            self._fs('lstat', parent)
            try:
                info = parent.lstat()
            except FileNotFoundError:
                if missing_ok:
                    return lexical, None
                raise BodyReadFailure('fixed input parent is missing')
            except OSError as exc:
                raise BodyReadFailure('fixed input parent is unavailable') from exc
            if not stat.S_ISDIR(info.st_mode) or stat.S_ISLNK(info.st_mode):
                raise PolicyBlocked('fixed input parent must be a real directory')
        self._fs('lstat', lexical)
        try:
            info = lexical.lstat()
        except FileNotFoundError:
            info = None
        except OSError as exc:
            raise BodyReadFailure('fixed input metadata is unavailable') from exc
        if info is not None and stat.S_ISLNK(info.st_mode):
            raise PolicyBlocked('fixed input symlinks are forbidden')
        if single_link and info is not None and info.st_nlink != 1:
            raise PolicyBlocked('policy input hardlinks are forbidden')
        real_path = self._resolve(lexical)
        if not contains(self.real_ops_root, real_path, self.insensitive):
            raise PolicyBlocked('fixed input escapes hub')
        if info is None:
            if missing_ok:
                return real_path, None
            raise BodyReadFailure('fixed input is missing')
        self._validate_file(info, None)
        return real_path, info

    def _hub_target(self, relative_path, policy=False, missing_ok=True, policy_paths=()):
        if type(policy_paths) not in (tuple, list):
            raise PolicyBlocked('policy paths must be a validated list')
        try:
            validate_relative(relative_path)
            policy_allowed = {POLICY_FILE} | {validate_relative(p) for p in policy_paths}
        except (ValueError, TypeError) as exc:
            raise PolicyBlocked('policy paths are invalid') from exc
        if policy and relative_path not in policy_allowed:
            raise PolicyBlocked('hub input is not in the exact allowed set')
        # Hub handoff documents: pattern, location and writer prefix all come from hub_handoff_dir.
        layout = self.layout()
        if not policy and not layout.hub_handoff_pattern().fullmatch(relative_path):
            raise PolicyBlocked('hub input is not in the exact allowed set')
        if self.registry is None:
            if not policy or relative_path != POLICY_FILE or policy_paths:
                raise PolicyBlocked('registry-free policy is canonical ' + POLICY_FILE + ' only')
        elif policy and any(contains(u.primary_path, relative_path, True) for u in self.registry.units):
            raise PolicyBlocked('policy input belongs to a registered unit')
        numbered = not policy and re.fullmatch(harness_layout.NUMBERED_ARCHIVE, PurePosixPath(relative_path).name) is not None
        real_path, info = self._fixed_target(relative_path, missing_ok, single_link=policy or numbered)
        lexical = self.ops_root / relative_path
        if not policy and not contains(self._resolve(layout.path('hub_handoff_dir')), real_path, self.insensitive):
            raise PolicyBlocked('hub handoff escapes harness')
        if self.registry is not None:
            if self._is_denied(None, lexical, real_path):
                raise PolicyBlocked('hub input is denied')
            for name in archive_of(relative_path) if numbered else ():  # what closes the document closes its old text
                if self._is_denied(None, self.ops_root / name, self._resolve(self.ops_root / name)):
                    raise PolicyBlocked('hub input is denied')
            if policy:
                for unit in self.registry.units:
                    owner_root = self._resolve(self.ops_root / unit.primary_path)
                    if contains(owner_root, real_path, self.insensitive):
                        raise PolicyBlocked('policy input belongs to a resolved unit')
        return real_path, info

    def read_hub_bytes(self, relative_path, *, policy=False, policy_paths=(), max_bytes=MAX_BODY_BYTES):
        real_path, before = self._hub_target(relative_path, policy, policy_paths=policy_paths)
        if before is None:
            return None
        if self.after_validate is not None:
            self.after_validate(real_path)
        self._fs('open', real_path)
        return _read_verified_regular(real_path, before, max_bytes,
            lambda: self._hub_target(relative_path, policy, False, policy_paths)[0], self.after_first_read,
            single_link=policy)

    def read_hub(self, relative_path, *, policy=False, policy_paths=(), max_bytes=MAX_BODY_BYTES):
        raw = self.read_hub_bytes(relative_path, policy=policy, policy_paths=policy_paths, max_bytes=max_bytes)
        if raw is None:
            return None
        try:
            return raw.decode('utf-8', errors='strict')
        except UnicodeError as exc:
            raise BodyReadFailure('hub input is not valid UTF-8') from exc

    def read_hub_for_tool(self, relative_path):
        """read_for_tool for the hub's own documents; None when there is no such file."""
        _, before = self._hub_target(relative_path)
        if before is None:
            return None
        plain = before.st_nlink == 1 and (is_decisions(relative_path) or archive_of(relative_path) is not None)
        return self.read_hub(relative_path, max_bytes=MAX_DECISIONS_BYTES if plain else MAX_BODY_BYTES)

    def _validate_write_kind(self, path):
        self._fs('stat', path.parent)
        try:
            if not stat.S_ISDIR(path.parent.stat().st_mode):
                raise PolicyBlocked('write parent is not a directory')
            self._fs('stat', path)
            try:
                info = path.stat()
            except FileNotFoundError:
                return
            self._validate_file(info, None)
        except OSError as exc:
            raise PolicyBlocked('write parent or target is unavailable') from exc

    def resolve_handoff_target(self, target, *, expected_unit=None):
        """Metadata-only deepest resolved writer ownership, rechecked after locks."""
        value = str(target)
        if not value or '\\' in value or '\x00' in value or '..' in value.split('/'):
            raise PolicyBlocked('write target is not normalized')
        path = Path(value)
        if not path.is_absolute():
            try:
                validate_relative(value)
            except ValueError as exc:
                raise PolicyBlocked('write target is not normalized') from exc
            path = self.ops_root / path
        lexical_inside = contains(self.ops_root, path, True)
        relative = _relative_within(self.ops_root, path) if lexical_inside else None
        lexical_owners = [u for u in self.registry.units if relative is not None and contains(u.primary_path, relative, True)]
        for owner in lexical_owners:
            if requires_confirmation(self.registry.applied_sensitivity(owner)):
                raise PolicyBlocked('high handoff writing is unsupported')
        self._ensure_fs()
        self.insensitive = self._hub_insensitive
        if not contains(self.ops_root, path, self.insensitive):
            # An OS canonical hub name (/private/var vs /var) is accepted, but an
            # arbitrary external symlink into the hub is not a routing entrypoint.
            if not contains(self.real_ops_root, path, self.insensitive):
                os_root_alias = None
                for ancestor in path.parents:
                    if self._resolve(ancestor) == self.real_ops_root and not ancestor.is_symlink():
                        os_root_alias = ancestor
                        break
                if os_root_alias is None:
                    raise PolicyBlocked('write target escapes hub')
                relative = _relative_within(os_root_alias, path)
            else:
                relative = _relative_within(self.real_ops_root, path)
            lexical_policy_path = self.ops_root / relative
        else:
            relative = _relative_within(self.ops_root, path)
            lexical_policy_path = path
        if relative.startswith(self.layout().rel('hub_handoff_dir') + '/'):
            real_path, info = self._hub_target(relative)
            if expected_unit is not None:
                raise PolicyBlocked('hub handoff is not a unit')
            self._validate_write_kind(real_path)
            return WriteTarget(None, relative, path, real_path, info is not None, True)
        real_path = self._resolve(path)
        if not contains(self.real_ops_root, real_path, self.insensitive):
            raise PolicyBlocked('write target escapes resolved hub')
        if self._is_denied(None, lexical_policy_path, real_path):
            raise PolicyBlocked('write target is denied')
        candidates = []
        for owner in self.registry.units:
            owner_root = self._resolve(self.ops_root / owner.primary_path)
            if contains(owner_root, real_path, self.insensitive):
                candidates.append((len(owner_root.parts), owner, owner_root))
        if candidates:
            depth = max(item[0] for item in candidates)
            deepest = [item for item in candidates if item[0] == depth]
            if len(deepest) != 1:
                raise PolicyBlocked('write target has ambiguous resolved ownership')
            _, owner, owner_root = deepest[0]
            if expected_unit is not None and owner.name != expected_unit:
                raise PolicyBlocked('write target belongs to another unit')
            for lex_owner in self.registry.units:
                if contains(lex_owner.primary_path, relative, self.insensitive) and lex_owner.name != owner.name:
                    if not (lex_owner.primary_path != owner.primary_path and contains(lex_owner.primary_path, owner.primary_path, self.insensitive)):
                        raise PolicyBlocked('write target crosses another lexical unit')
            suffix = _relative_within(owner_root, real_path)
            if suffix == '.':
                raise PolicyBlocked('write target is a unit directory')
            checked = self.validate_write_path(owner.name, suffix)
            return replace(checked, lexical_path=path)
        if expected_unit is not None:
            raise PolicyBlocked('write target has no registered owner')
        raise PolicyBlocked('write target has no registered owner')


def resolve_handoff_target(hub_root, registry, target, *, expected_unit=None):
    return PolicyGuard(hub_root, registry).resolve_handoff_target(target, expected_unit=expected_unit)


def read_hub_text(hub_root, registry, relative_path, *, policy=False, policy_paths=(), max_bytes=MAX_BODY_BYTES):
    return PolicyGuard(hub_root, registry).read_hub(relative_path, policy=policy, policy_paths=policy_paths, max_bytes=max_bytes)


def read_hub_bytes(hub_root, registry, relative_path, *, policy=False, policy_paths=(), max_bytes=MAX_BODY_BYTES):
    return PolicyGuard(hub_root, registry).read_hub_bytes(relative_path, policy=policy, policy_paths=policy_paths, max_bytes=max_bytes)


def read_canonical_root_policy(hub_root):
    """Explicit full-env exception: no registry, no candidate path, canonical only."""
    return PolicyGuard(hub_root, None).read_hub(POLICY_FILE, policy=True)


class FixedHarnessOutput:
    """Descriptor-anchored exact outputs at the layout's output paths; no symlink parents or shared file inode.

    The first path segment (for example the state directory) is never created here.
    """
    def __init__(self, hub_root, kind, *, create_parents=True):
        if kind not in harness_layout.OUTPUTS:
            raise RuntimeFailure('unknown fixed harness output')
        relative = hub_layout(hub_root).output_rel(kind)
        self.root = Path(hub_root).resolve()
        self.parts = relative.split('/')
        self.create_parents = create_parents
        self.descriptors = []
        self.chain = []
        self.parent_fd = None
        self.before = None

    def __enter__(self):
        try:
            initial = self.root.stat()
            root_fd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            self.descriptors.append(root_fd)
            opened = os.fstat(root_fd)
            if (initial.st_dev,initial.st_ino) != (opened.st_dev,opened.st_ino):
                raise RuntimeFailure('hub output root changed')
            self.root_identity = opened.st_dev,opened.st_ino
            parent_fd = root_fd
            for index, part in enumerate(self.parts[:-1]):
                try:
                    fd = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent_fd)
                except FileNotFoundError:
                    if not self.create_parents or index == 0:
                        raise
                    os.mkdir(part, 0o700, dir_fd=parent_fd)
                    fd = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent_fd)
                self.descriptors.append(fd)
                self.chain.append((parent_fd,part,fd))
                parent_fd = fd
            self.parent_fd = parent_fd
            self.before = self._target()
            self.validate_parents()
            return self
        except (OSError, RuntimeFailure) as exc:
            self.close()
            raise RuntimeFailure('fixed harness output is unsafe or unavailable') from exc

    def close(self):
        for fd in reversed(self.descriptors):
            os.close(fd)
        self.descriptors = []

    def __exit__(self, *args):
        self.close()

    def validate_parents(self):
        current = self.root.stat()
        if (current.st_dev,current.st_ino) != self.root_identity:
            raise RuntimeFailure('hub output root changed')
        for parent_fd,part,fd in self.chain:
            current = os.stat(part, dir_fd=parent_fd, follow_symlinks=False)
            pinned = os.fstat(fd)
            if not stat.S_ISDIR(current.st_mode) or (current.st_dev,current.st_ino) != (pinned.st_dev,pinned.st_ino):
                raise RuntimeFailure('harness output parent changed')

    def _target(self):
        try:
            info = os.stat(self.parts[-1], dir_fd=self.parent_fd, follow_symlinks=False)
        except FileNotFoundError:
            return None
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise RuntimeFailure('harness output must be a regular single-link file')
        return info

    def _unchanged_target(self):
        current = self._target()
        before = self.before
        if (current is None) != (before is None):
            raise RuntimeFailure('harness output changed concurrently')
        if current is not None and (current.st_dev,current.st_ino,current.st_size,current.st_mtime_ns) != (before.st_dev,before.st_ino,before.st_size,before.st_mtime_ns):
            raise RuntimeFailure('harness output changed concurrently')

    def atomic(self, payload, *, before_replace=lambda: None, mode=None):
        temporary = None
        temp_identity = None
        try:
            self.validate_parents()
            self._unchanged_target()
            temporary = '.' + self.parts[-1] + '.' + secrets.token_hex(12)
            fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=self.parent_fd)
            with os.fdopen(fd,'wb') as stream:
                temp_identity = os.fstat(stream.fileno())
                os.fchmod(stream.fileno(), mode if mode is not None else (stat.S_IMODE(self.before.st_mode) if self.before else 0o600))
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            before_replace()
            self.validate_parents()
            self._unchanged_target()
            committed_temp = os.stat(temporary,dir_fd=self.parent_fd,follow_symlinks=False)
            if not stat.S_ISREG(committed_temp.st_mode) or committed_temp.st_nlink != 1 or (committed_temp.st_dev,committed_temp.st_ino) != (temp_identity.st_dev,temp_identity.st_ino):
                raise RuntimeFailure('harness temporary output changed before commit')
            os.replace(temporary,self.parts[-1],src_dir_fd=self.parent_fd,dst_dir_fd=self.parent_fd)
            temporary = None
            os.fsync(self.parent_fd)
            self.before = self._target()
        except (OSError, ValueError) as exc:
            raise RuntimeFailure('fixed harness output cannot be atomically replaced') from exc
        finally:
            if temporary is not None:
                try:
                    remaining = os.stat(temporary,dir_fd=self.parent_fd,follow_symlinks=False)
                    if temp_identity is not None and (remaining.st_dev,remaining.st_ino) == (temp_identity.st_dev,temp_identity.st_ino):
                        os.unlink(temporary,dir_fd=self.parent_fd)
                except FileNotFoundError: pass

    def append(self, payload):
        fd = None
        try:
            self.validate_parents()
            self._unchanged_target()
            fd = os.open(self.parts[-1],os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK,0o600,dir_fd=self.parent_fd)
            opened = os.fstat(fd)
            if not stat.S_ISREG(opened.st_mode) or opened.st_nlink != 1:
                raise RuntimeFailure('harness append target is not a single-link regular file')
            fcntl.flock(fd,fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.validate_parents()
            current = self._target()
            pinned = os.fstat(fd)
            if current is None or pinned.st_nlink != 1 or (current.st_dev,current.st_ino) != (pinned.st_dev,pinned.st_ino):
                raise RuntimeFailure('harness append target changed after lock')
            if os.write(fd,payload) != len(payload):
                raise RuntimeFailure('short harness append')
            os.fsync(fd)
            self.before = self._target()
        except (OSError, ValueError) as exc:
            raise RuntimeFailure('fixed harness append failed') from exc
        finally:
            if fd is not None: os.close(fd)

    @contextmanager
    def exclusive(self, _payload=None):
        """The output file as a lock: held while it is there, removed at the end, taken over from a killed program.

        A lock already taken raises RuntimeFailure at once. _payload is ignored; the lock says itself whose it is.
        """
        import handoff_io
        name, own = self.parts[-1], None
        try:
            self.validate_parents()
            self._target()  # a link or a folder at the name is refused
            own = handoff_io.OwnedLock.take(name, self.parent_fd)
            if own is None:
                raise RuntimeFailure('harness ownership lock is busy: %s: %s' % (
                    '/'.join(self.parts), handoff_io.lock_advice(name, self.parent_fd)))
            self.validate_parents()
            yield
        except (OSError, ValueError) as exc:
            raise RuntimeFailure('fixed harness ownership lock unavailable') from exc
        finally:
            if own is not None:
                own.release()

    def _pinned_entry(self, fd):
        opened = os.fstat(fd)
        if not stat.S_ISREG(opened.st_mode) or opened.st_nlink != 1:
            raise RuntimeFailure('harness lock is not a single-link regular file')
        current = self._target()
        if current is None or (current.st_dev,current.st_ino) != (opened.st_dev,opened.st_ino):
            raise RuntimeFailure('harness lock changed while it was opened')

    @contextmanager
    def held(self, busy='harness lock is held by another writer'):
        """Kernel lock (flock) on the output file for the body of the with-block.

        The file is created when absent (0o600) and never removed; its bytes mean nothing. The kernel drops the
        lock when the descriptor closes, process death included, so a left file never blocks a later run.
        A lock already taken raises RuntimeFailure(busy).
        """
        fd = None
        try:
            try:
                self.validate_parents()
                fd = os.open(self.parts[-1], os.O_RDONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600,
                             dir_fd=self.parent_fd)
                self._pinned_entry(fd)
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    raise RuntimeFailure(busy) from None
                self.validate_parents()
                self._pinned_entry(fd)
            except (OSError, ValueError) as exc:
                raise RuntimeFailure('fixed harness lock unavailable') from exc
            yield
        finally:
            if fd is not None: os.close(fd)

    def remove(self):
        self.validate_parents()
        self._unchanged_target()
        if self.before is not None:
            os.unlink(self.parts[-1],dir_fd=self.parent_fd)
            os.fsync(self.parent_fd)
            self.before = None


def write_harness_output(hub_root, kind, payload, *, before_replace=lambda: None, mode=None):
    with FixedHarnessOutput(hub_root,kind) as output:
        output.atomic(payload,before_replace=before_replace,mode=mode)


def read_harness_input_bytes(hub_root, kind, max_bytes=MAX_BODY_BYTES):
    if kind not in harness_layout.INPUTS:
        raise PolicyBlocked('unknown fixed harness input')
    guard = PolicyGuard(hub_root, None)
    relative = guard.layout().input_rel(kind)
    path, before = guard._fixed_target(relative, single_link=True)
    if before is None:
        return None
    return _read_verified_regular(path, before, max_bytes,
        lambda: guard._fixed_target(relative, False, True)[0], single_link=True)


READ_ONE_DECISION = '; read one decision with --section <decision ID>, or list them with sm-decisions'


def is_decisions(relative_path):
    return PurePosixPath(str(relative_path)).name == 'DECISIONS.md'


def document_limit(relative_path):
    """Bytes a handoff document may have before the tools that write it stop."""
    return MAX_DECISIONS_BYTES if is_decisions(relative_path) else MAX_BODY_BYTES


def bounded_section(relative_path, content, section, hub=False):
    """The asked part of a document, never more than one read hands out."""
    name = PurePosixPath(str(relative_path)).name
    asked = _DECISION_ASKED.match(section.strip()) if name.startswith('DECISIONS') else None
    text = (extract_decision(content, asked.group(1), section.strip()[asked.end():], hub) if asked
            else extract_section(content, section))
    if len(text.encode('utf-8')) > MAX_BODY_BYTES:
        raise BoundsExceeded('requested section exceeds byte limit')
    return text


_DECISION_ASKED = re.compile(r'((?:HUB-)?D-[0-9]+)(?=[ \t\u00b7:]|$)')
_DECISION_HEAD = re.compile(r'##[ \t]+((?:HUB-)?D-[0-9]{4})(?=[ \t\u00b7:]|$)')
# A heading a person wrote in another form: `## [D-0003] x`, `## 2026-01-01 \u00b7 D-0003`. The first number is its own.
_DECISION_FIRST = re.compile(r'##[ \t][^\n]*?(?<![A-Za-z0-9])((?:HUB-)?D-[0-9]+)(?![0-9])')
_FENCE = re.compile(r' {0,3}(`{3,}(?=[^`\n]*$)|~{3,})([^\n]*)')


def _in_code(lines):
    """For every line whether it is text in a code block. A block that nobody closed ends at the next decision.

    One forgotten fence turns every later block inside out for a reader that only counts them. So of all ways to read
    the document the one with the fewest forgotten fences is taken, then the one with the fewest decision headings
    inside blocks. Kept is only the best way for each fence that may be open, so the time goes with the length.
    """
    ways = {None: (0, 0, None)}  # open fence: (forgotten, headings inside, (line, the fence open from there, way before))
    for number, line in enumerate(lines):
        fence = _FENCE.match(line)
        if not fence and (len(ways) == 1 and None in ways or not _DECISION_HEAD.match(line)):
            continue
        after = {}
        for opened, (forgotten, inside, way) in ways.items():
            if not fence:
                steps = [(opened, (forgotten, inside + (opened is not None), way))]
                if opened:
                    steps.append((None, (forgotten + 1, inside, (number, None, way))))
            elif not opened:
                steps = [(fence.group(1), (forgotten, inside, (number, fence.group(1), way)))]
            elif fence.group(1).startswith(opened) and not fence.group(2).strip():
                steps = [(None, (forgotten, inside, (number + 1, None, way)))]
            else:
                steps = [(opened, (forgotten, inside, way))]
            for state, reading in steps:
                if state not in after or reading[:2] < after[state][:2]:
                    after[state] = reading
        ways = after
    _, _, way = min(((forgotten + (opened is not None), inside, way) for opened, (forgotten, inside, way) in ways.items()),
                    key=lambda one: one[:2])
    code, end = [False] * len(lines), len(lines)
    while way:
        start, opened, way = way
        code[start:end] = [opened is not None] * (end - start)
        end = start
    return code


def extract_decision(content, number, rest='', hub=False):
    """The decision whose own number this is, and not one that only names it in its title. rest is what was asked for
    after the number and has to be in the title. Two decisions of one number are both given: nothing is hidden. In the
    hub's own document D-0001 is the old form of HUB-D-0001.

    A decision ends at the next decision or the next section. A heading in a code block is text. Only when the number
    is nowhere else does such a heading count: the tools that number and list decisions count it as well, and what is
    listed can be read.
    """
    own = (lambda name: name if name.startswith('HUB-') else 'HUB-' + name) if hub else str
    lines = re.findall(r'[^\n]*\n|[^\n]+', content)
    code = _in_code(lines)
    sections = [n for n, line in enumerate(lines) if line.startswith(('## ', '##\t')) and not code[n]]
    for starts in (sections, sorted(sections + [n for n, line in enumerate(lines) if code[n] and _DECISION_FIRST.match(line)])):
        for form in (_DECISION_HEAD, _DECISION_FIRST):
            heads = {n: form.match(lines[n]) for n in starts}
            found = [''.join(lines[n:end]) for n, end in zip(starts, starts[1:] + [len(lines)])
                     if heads[n] and own(heads[n].group(1)) == own(number) and rest.strip(' \t\u00b7:') in lines[n]]
            if found:
                return ''.join(found)
    raise BodyReadFailure('requested section is missing')


def extract_section(content, title):
    lines = content.splitlines(keepends=True)
    start = None
    fence = None
    for index, line in enumerate(lines):
        marker = re.match(r'^\s{0,3}(`{3,}|~{3,})', line)
        if marker:
            value = marker.group(1)
            if fence is None:
                fence = value[0]
            elif fence == value[0]:
                fence = None
            continue
        if fence is None and line.startswith('## '):
            if start is not None:
                return ''.join(lines[start:index])
            if title in line[3:].strip():
                start = index
    if start is None:
        raise BodyReadFailure('requested section is missing')
    return ''.join(lines[start:])


def _signature(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _read_verified_regular(real_path, before, max_bytes, validator=None, after_first_read=None, single_link=False):
    descriptors = []
    try:
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        fd = os.open('/', flags)
        descriptors.append(fd)
        for component in real_path.parts[1:-1]:
            fd = os.open(component, flags, dir_fd=fd)
            descriptors.append(fd)
        body_fd = os.open(real_path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        descriptors.append(body_fd)
        opened = os.fstat(body_fd)
        if single_link and opened.st_nlink != 1:
            raise BodyReadFailure('policy input link count changed before open')
        if not stat.S_ISREG(opened.st_mode) or (before.st_dev, before.st_ino) != (opened.st_dev, opened.st_ino):
            raise BodyReadFailure('handoff changed before open')
        if opened.st_size > max_bytes:
            raise BoundsExceeded('handoff body exceeds byte limit')
        if validator is not None and validator() != real_path:
            raise BodyReadFailure('handoff routing changed before read')
        if _signature(before) != _signature(opened) or _signature(real_path.stat()) != _signature(opened):
            raise BodyReadFailure('handoff changed before read')
        chunks, total, first = [], 0, True
        while total <= max_bytes:
            chunk = os.read(body_fd, min(65536, max_bytes + 1 - total))
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
            if first and after_first_read is not None:
                after_first_read(real_path)
            first = False
        after = os.fstat(body_fd)
        if single_link and (after.st_nlink != 1 or after.st_nlink != opened.st_nlink):
            raise BodyReadFailure('policy input link count changed during read')
        if _signature(opened) != _signature(after):
            raise BodyReadFailure('handoff changed during read')
        if validator is not None and validator() != real_path:
            raise BodyReadFailure('handoff routing changed during read')
        if _signature(real_path.stat()) != _signature(opened):
            raise BodyReadFailure('handoff path changed during read')
        if total > max_bytes:
            raise BoundsExceeded('handoff body exceeds byte limit')
        return b''.join(chunks)
    except BoundsExceeded:
        raise
    except (OSError, PolicyBlocked, ValueError, RuntimeError) as exc:
        raise BodyReadFailure('handoff descriptor read or revalidation failed') from exc
    finally:
        for fd in reversed(descriptors):
            os.close(fd)


def read_regular_bytes(path, max_bytes=MAX_BODY_BYTES):
    try:
        real_path = Path(path).resolve()
        before = real_path.stat()
    except (OSError, RuntimeError) as exc:
        raise BodyReadFailure('regular file cannot be resolved') from exc
    PolicyGuard._validate_file(before, max_bytes)
    return _read_verified_regular(real_path, before, max_bytes)


def read_regular_text(path, max_bytes=MAX_BODY_BYTES):
    try:
        return read_regular_bytes(path, max_bytes).decode('utf-8', errors='strict')
    except UnicodeError as exc:
        raise BodyReadFailure('regular file is not valid UTF-8') from exc

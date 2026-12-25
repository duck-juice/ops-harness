"""The read boundary as v0.3.1 judged it, kept so that a later version can be compared with it.

test_read_boundary.py asks this guard and the current one the same questions about the same hubs. The functions and
methods below are v0.3.1's, word for word: do not improve, speed up or tidy them. When a release means to change which
reads are allowed, change them here in the same commit and say why there.
"""
import errno
import os
import re
import stat
import unicodedata
from pathlib import Path

from ops_runtime_core import PolicyBlocked, PolicyGuard, hub_layout, requires_confirmation


def canonical(value):
    return unicodedata.normalize('NFC', str(value)).casefold()


def overlaps(first, second):
    """True when two hub-relative paths are equal or one is an ancestor of the other (canonical)."""
    first, second = canonical(first), canonical(second)
    return first == second or first.startswith(second + '/') or second.startswith(first + '/')


def validate_relative(value, primary=False, reserved=None):
    if type(value) is not str or not value or value.startswith(('/', '~')) or re.match(r'^[A-Za-z]:', value) or any(c in value for c in '\\*?[]{}\x00') or any(p in ('', '.', '..') for p in value.split('/')):
        raise ValueError('path must be a normalized literal relative path')
    if primary:
        # Closed default: a unit path is never accepted without the layout's reserved set.
        if reserved is None or isinstance(reserved, (str, bytes)):
            raise TypeError('reserved paths are required for unit paths')
        if any(overlaps(value, item) for item in reserved):
            raise ValueError('harness cannot be a unit')
    return value


def validate_pattern(value):
    if type(value) is not str or not value or value.startswith(('/', '~', '!')) or re.match(r'^[A-Za-z]:', value) or any(c in value for c in '\\[]{}\x00'):
        raise ValueError('invalid deny pattern')
    parts = value.split('/')
    if any(p in ('', '.', '..') for p in parts) or value == '**' or (len(parts) == 1 and any(c in value for c in '*?')):
        raise ValueError('invalid deny pattern')
    if any('**' in p and p != '**' for p in parts) or any(a == b == '**' for a, b in zip(parts, parts[1:])):
        raise ValueError('invalid recursive wildcard')
    return value


def _compile(pattern):
    result = '^'
    parts = pattern.split('/')
    for i, part in enumerate(parts):
        if part == '**':
            result += '(?:[^/]+/)*' if i < len(parts)-1 else '.*'
        else:
            result += ''.join('[^/]*' if c == '*' else '[^/]' if c == '?' else re.escape(c) for c in part)
            if i < len(parts)-1:
                result += '/'
    return re.compile(result + '$')


class GlobMatcher:
    def __init__(self, patterns, case_insensitive=False):
        self.case_insensitive = case_insensitive
        self.patterns = tuple(validate_pattern(p) for p in patterns)
        self.regexes = tuple(_compile(canonical(p) if case_insensitive else p) for p in self.patterns)

    def matches(self, relative_path):
        path = canonical(relative_path) if self.case_insensitive else str(relative_path)
        parts = path.split('/')
        ancestors = ['/'.join(parts[:n]) for n in range(1, len(parts)+1)]
        for pattern, regex in zip(self.patterns, self.regexes):
            pattern = canonical(pattern) if self.case_insensitive else pattern
            if pattern.endswith('/**') and pattern[:-3] in ancestors:
                return True
            if any(regex.fullmatch(candidate) for candidate in ancestors):
                return True
        return False


def contains(root, path, case_insensitive=False):
    root, path = str(root).rstrip('/'), str(path).rstrip('/')
    if case_insensitive:
        root, path = canonical(root), canonical(path)
    return path == root or path.startswith(root + '/')


def case_insensitive_fs(path, probe_name=None):
    candidate = Path(path) / probe_name if probe_name else Path(path)
    altered = candidate.with_name(candidate.name.swapcase())
    if altered == candidate:
        return True
    try:
        before = candidate.stat()
        try:
            after = altered.stat()
        except FileNotFoundError:
            return False
        return (before.st_dev, before.st_ino) == (after.st_dev, after.st_ino)
    except OSError:
        return True


def resolved(path):
    """path.resolve(), failing on a symlink loop. Up to Python 3.12 resolve() itself failed; since 3.13 it returns
    the path with the loop still in it, which names no place and must not be judged as one."""
    real = Path(path).resolve()
    try:
        real.stat()
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise
    return real


def actual_name(path, insensitive):
    path = Path(path)
    if not insensitive:
        return path
    current = Path(path.anchor)
    for part in path.parts[1:]:
        try:
            matches = [entry.name for entry in os.scandir(current) if canonical(entry.name) == canonical(part)]
        except OSError:
            matches = []
        if len(matches) > 1:
            raise ValueError('ambiguous filesystem name')
        current /= matches[0] if matches else part
    return current


def _relative_within(root, path):
    """Path of path below root by component count; callers have checked contains(root, path) first.

    os.path.relpath compares spellings, so a root spelled with another case or Unicode form than the
    disk gives '../<disk name>/...'. contains() compares canonical forms segment by segment, so the
    first len(root.parts) components of path are root's (S1).
    """
    rest = Path(path).parts[len(Path(root).parts):]
    return '/'.join(rest) if rest else '.'


class ReferenceGuard(PolicyGuard):
    """PolicyGuard with every judgement as v0.3.1 made it; opening and reading the file stay the current ones."""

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
        if GlobMatcher(self.registry.effective_denies, insensitive).matches(relative):
            raise PolicyBlocked('handoff path is denied')
        for owner in self.registry.units:
            if owner.name != unit.name and contains(owner.primary_path, relative, insensitive) and not (owner.primary_path != unit.primary_path and contains(owner.primary_path, unit.primary_path, insensitive)):
                raise PolicyBlocked('handoff belongs to another registered unit')
        return root, candidate

    def _resolve(self, path):
        self._fs('resolve', path)
        try:
            path = Path(path)
            if self._disk_ops_root is not None:
                # S1: the hub-root prefix takes the disk spelling even when the unit's own volume is
                # case-sensitive, so resolved paths and real_ops_root always share one spelling.
                try:
                    path = self._disk_ops_root / path.relative_to(self.ops_root)
                except ValueError:
                    pass
            return resolved(actual_name(path, self.insensitive))
        except (OSError, RuntimeError, ValueError) as exc:
            raise PolicyBlocked('path resolution failed') from exc

    def _is_denied(self, unit, lexical_path, real_path):
        for path, root in ((lexical_path, self.ops_root), (real_path, self.real_ops_root)):
            if not contains(root, path, self.insensitive):
                raise PolicyBlocked('handoff path escapes hub')
            relative = _relative_within(root, path)
            if GlobMatcher(self.registry.effective_denies, self.insensitive).matches(relative):
                return True
        # A deny rooted at a link alias also protects its resolved destination.
        for pattern in self.registry.effective_denies:
            parts = pattern.split('/')
            split = next((i for i,p in enumerate(parts) if '*' in p or '?' in p), len(parts))
            prefix = self._resolve(self.ops_root.joinpath(*parts[:split]))
            if contains(self.real_ops_root, prefix, self.insensitive):
                rel = _relative_within(self.real_ops_root, prefix)
                translated = '/'.join(([] if rel == '.' else [rel]) + parts[split:])
                if translated and GlobMatcher([translated], self.insensitive).matches(_relative_within(self.real_ops_root, real_path)):
                    return True
        return False

    def validate_path(self, exact_unit, relative_path, force_high=False):
        unit = self.registry.unit(exact_unit)
        self._grade(unit, force_high)
        self._unit_fs(unit)
        root, candidate = self._lexical(unit, relative_path)
        real_root, real_path = self._resolve(root), self._resolve(candidate)
        if not contains(self.real_ops_root, real_root, self.insensitive) or not contains(real_root, real_path, self.insensitive):
            raise PolicyBlocked('handoff path escapes unit')
        self._reject_reserved(real_root, real_path)
        if self._is_denied(unit, candidate, real_path):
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
            owner_lexical = self.ops_root / owner.primary_path
            owner_real = self._resolve(owner_lexical)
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

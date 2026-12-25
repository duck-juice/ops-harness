"""Shared root-anchored deny dialect and filesystem comparison helpers."""
import errno
import os
import re
import unicodedata
from pathlib import Path


# Start of every `python -c` probe the core runs: `-c` puts the current folder first on sys.path, so a yaml.py,
# hashlib.py or json.py in the folder a command is run from would be imported (and run) by the probe. Taking the
# empty entries off before the first import closes that. lib/find-python.sh and bin/check-dev-deps.sh spell the same.
STRIP_CWD_FROM_SYS_PATH = 'import sys; sys.path[:] = [p for p in sys.path if p]; '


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

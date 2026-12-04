"""Shared observations: absence, failure and a successful empty result differ."""
from dataclasses import dataclass
import datetime
import json
import os
from pathlib import Path
from ops_runtime_core import RuntimeFailure, read_regular_text
import re
import subprocess


@dataclass(frozen=True)
class GitObservation:
    repo: object
    dirty: object
    error: object = None

    @property
    def status(self):
        return 'unknown' if self.error else 'observed'

    def legacy_tuple(self):
        return self.repo, self.dirty, self.error


def observe_git(path, *, timeout=30, high=False, high_dirty=False, directory_fd=None, before_run=None):
    marker = os.path.join(path, '.git')
    try:
        try:
            os.lstat(marker)
        except FileNotFoundError:
            return GitObservation(False, False)
        if high and not high_dirty:
            return GitObservation(True, None)
        if before_run is not None:
            before_run()
        kwargs = {'stdin': subprocess.DEVNULL, 'capture_output':True, 'text':True, 'timeout':timeout}
        if directory_fd is not None:
            kwargs.update(pass_fds=(directory_fd,), preexec_fn=lambda: os.fchdir(directory_fd))
        result = subprocess.run(['git', '--no-optional-locks', '-C', '.' if directory_fd is not None else str(path), 'status', '--porcelain'], **kwargs)
        if result.returncode != 0:
            return GitObservation(None, None, f'git exit {result.returncode}')
        lines = result.stdout.splitlines()
        if any(len(line) < 4 or line[2] != ' ' or any(c not in ' MADRCU?!' for c in line[:2]) or line[:2] == '  ' for line in lines):
            return GitObservation(None, None, 'invalid git porcelain response')
        return GitObservation(True, bool(lines))
    except (OSError, subprocess.SubprocessError, UnicodeError) as exc:
        return GitObservation(None, None, type(exc).__name__)


@dataclass(frozen=True)
class PlatformObservation:
    """Result of the opt-in platform observer: registered names, or an error (unknown)."""
    paths: object
    error: object = None

    @property
    def status(self):
        return 'unknown' if self.error else 'observed'


@dataclass(frozen=True)
class DateObservation:
    status: str
    date: object = None
    age_days: object = None


def observe_date(value, today=None):
    if not value:
        return DateObservation('missing-date')
    try:
        date = datetime.date.fromisoformat(value)
    except (ValueError, TypeError):
        return DateObservation('invalid-date')
    age = ((today or datetime.date.today()) - date).days
    return DateObservation('future-date' if age < 0 else 'observed', date, age)


def observe_header(path, pattern, max_bytes=200000):
    try:
        os.lstat(path)
    except FileNotFoundError:
        return DateObservation('missing-file')
    except OSError:
        return DateObservation('read-error')
    try:
        # Infrastructure handoff freshness has a bounded standalone reader;
        # portfolio unit bodies use PolicyGuard.read_text instead.
        text = read_regular_text(Path(path), max_bytes)
    except FileNotFoundError:
        return DateObservation('missing-file')
    except (OSError, ValueError, RuntimeFailure):
        return DateObservation('read-error')
    match = re.search(pattern, text)
    return observe_date(match.group(1) if match else None)


def drift_record(unit_name, field, declared, observed):
    return dict(unit_name=unit_name, field=field, declared=declared, observed=observed)


def render_drift(record):
    if isinstance(record, str):
        return record
    name, field = record['unit_name'], record['field']
    if field == 'exists':
        return f"registry에만 있음 (디스크 부재): {name} → {record['declared']}"
    if field == 'registration':
        return f"디스크에만 있음 (registry 미등록): {name} → 등록 또는 병합 검토 (needs_review)"
    return f"{field} 불일치: {name} (yaml={record['declared']}, 실측={record['observed']})"


def observe_platform(command, timeout=10):
    """Opt-in argv observer. Never invokes a shell or accepts partial results."""
    if not command:
        return PlatformObservation(None, 'observer not configured')
    try:
        result = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True,
                                text=True, timeout=timeout)
        value = json.loads(result.stdout)
        if result.returncode or not isinstance(value, dict) or set(value) != {'registered'}:
            return PlatformObservation(None, 'invalid observer response')
        names = value['registered']
        if not isinstance(names, list) or any(not isinstance(n, str) for n in names):
            return PlatformObservation(None, 'invalid registered names')
        return PlatformObservation(set(names))
    except (OSError, subprocess.SubprocessError, ValueError, UnicodeError) as exc:
        return PlatformObservation(None, type(exc).__name__)


def atomic_bytes(path, payload, before_replace=lambda: None, mode=None):
    """Exclusive same-directory temporary file, fsync, reread guard, replace."""
    import stat
    import tempfile
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if mode is None:
        try:
            mode = stat.S_IMODE(path.stat().st_mode)
        except FileNotFoundError:
            mode = 0o600
    fd, tmp = tempfile.mkstemp(prefix='.' + path.name + '.', dir=str(path.parent))
    try:
        with os.fdopen(fd, 'wb') as stream:
            os.fchmod(stream.fileno(), mode)
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        before_replace()
        os.replace(tmp, path)
        directory = os.open(str(path.parent), os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if os.path.lexists(tmp):
            os.unlink(tmp)


def json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, indent=2) + '\n').encode('utf-8')

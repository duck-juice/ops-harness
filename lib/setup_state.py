"""First-run setup state: the state file, the bootstrap signal and the `ops setup` command.

The file lives at the layout's 'setup_state' output (JSON object, UTF-8, LF): version, state
(pending, deferred, done), updated (ISO time with offset) and note (one line). A missing file is
'absent'; a file that cannot be trusted is 'invalid'. Reads and writes use the fixed harness tools only;
writes hold the layout's 'setup_lock' output.
"""
import sys
sys.dont_write_bytecode = True
import datetime  # noqa: E402
import os  # noqa: E402

from ops_runtime_core import (FixedHarnessOutput, MAX_CONFIRM_CHARS, RuntimeFailure, UsageError,  # noqa: E402
                              hub_layout, read_harness_input_bytes)
# The file format (bytes written and rules read) is shared with bin/init, which runs without PyYAML.
from setup_format import (MAX_STATE_BYTES, StateUnreadable, one_line as _one_line, parse as _parse,  # noqa: E402,F401
                          payload as _payload)

KIND = 'setup_state'
LOCK = 'setup_lock'
SKILL = 'session-manager-setup'
INVALID_WARNING = {'code': 'W_SETUP_STATE_INVALID', 'message': 'setup state is unreadable'}


def _now():
    return datetime.datetime.now(datetime.timezone.utc).astimezone().isoformat(timespec='seconds')


def read_state(hub_root):
    """The record ({'state', optional 'updated' and 'note'}), or None when the file is absent.

    Raises StateUnreadable for symlinks, hard links, special files, unsafe parents and bad content.
    """
    try:
        raw = read_harness_input_bytes(hub_root, KIND, max_bytes=MAX_STATE_BYTES)
    except (RuntimeFailure, OSError) as exc:
        raise StateUnreadable('setup state cannot be read') from exc
    return None if raw is None else _parse(raw)


def bootstrap_signal(hub_root):
    """(signal, warnings) for ops bootstrap. Never raises: an unreadable state only adds a warning."""
    try:
        record = read_state(hub_root)
    except Exception:  # noqa: BLE001 - bootstrap must not fail because of the setup marker
        return None, [dict(INVALID_WARNING)]
    if record is not None and record['state'] in ('pending', 'deferred'):
        return {'state': record['state'], 'skill': SKILL}, []
    return None, []


def check_confirmed(value, missing='this setup mode requires --confirmed'):
    """The --confirmed rule shared by setup and add-unit: the stripped value, 1 to MAX_CONFIRM_CHARS
    characters, one printable line, no surrogates (an undecodable argument byte); UsageError otherwise."""
    if type(value) is not str:
        raise UsageError(missing)
    value = value.strip()
    if not 1 <= len(value) <= MAX_CONFIRM_CHARS:
        raise UsageError('confirmed must be 1 to %d characters' % MAX_CONFIRM_CHARS)
    if any(0xD800 <= ord(char) <= 0xDFFF for char in value) or not _one_line(value, MAX_CONFIRM_CHARS):
        raise UsageError('confirmed must be a single printable line')
    return value


def _write(hub_root, mode, note):
    state = 'done' if mode == 'complete' else 'deferred'
    # Missing parent folders are made like the other ledger outputs, all but the first path segment (the
    # FixedHarnessOutput rule): a hub installed by hand has no ledger folder yet, and a missing state folder fails.
    # Read, decision and replace run under the setup lock (a kernel lock the kernel drops when this process ends,
    # however it ends), so concurrent runs apply one after another and --later never replaces a done it did not
    # see. A run that finds the lock taken fails and leaves the state file alone. Writers that skip this lock
    # (init's pending marker, which never replaces an existing file) still make atomic() refuse a file that
    # changed since it was read.
    with FixedHarnessOutput(hub_root, LOCK) as lock, \
            lock.held('setup state is being written by another run'):
        with FixedHarnessOutput(hub_root, KIND) as output:
            try:
                current = read_state(hub_root)
            except StateUnreadable:
                current = None  # an unreadable file is replaced
            if mode == 'later' and current is not None and current['state'] == 'done':
                raise UsageError('setup is already done')
            updated = _now()
            output.atomic(_payload(state, updated, note))
    return {'state': state, 'updated': updated, 'note': note}


def run(hub_root, registry, config, options):
    mode = options.get('mode', 'show')
    if mode not in ('show', 'complete', 'later'):
        raise UsageError('unknown setup mode')
    layout = hub_layout(hub_root)
    where = {'hub_root': os.path.abspath(str(hub_root)), 'projects_dir': layout.rel('projects_dir')}
    if mode == 'show':
        try:
            record = read_state(hub_root)
        except StateUnreadable:
            record = {'state': 'invalid'}
        data = record if record is not None else {'state': 'absent'}
    else:
        data = _write(hub_root, mode, check_confirmed(options.get('confirmed')))
    data.update(where)
    return data, [], 0

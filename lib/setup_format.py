"""Setup state file format: the one place for its bytes (write) and its rules (read). Standard library only.

bin/init writes the file before PyYAML exists, and setup_state reads and writes it inside the runtime; both
use payload() and parse() from here so the two never drift. Format: one JSON object, UTF-8, final LF,
keys version (1), state (pending, deferred, done), updated (ISO time with offset), note (one printable line).
Anything else is unreadable.
"""
import datetime
import json
import re

VERSION = 1
STATES = ('pending', 'deferred', 'done')
KEYS = frozenset(('version', 'state', 'updated', 'note'))
MAX_STATE_BYTES = 16 * 1024
MAX_READ_NOTE_CHARS = 500
_TIME = re.compile(r'(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.\d{1,6})?(?:Z|([+-])(\d{2}):(\d{2}))', re.ASCII)


class StateUnreadable(Exception):
    """The state file exists but cannot be read or does not follow the format."""


def valid_time(value):
    match = _TIME.fullmatch(value) if type(value) is str else None
    if match is None:
        return False
    year, month, day, hour, minute, second = (int(match.group(i)) for i in range(1, 7))
    offset = datetime.timedelta()
    if match.group(7) is not None:
        offset = datetime.timedelta(hours=int(match.group(8)), minutes=int(match.group(9)))
        if match.group(7) == '-':
            offset = -offset
    try:
        datetime.datetime(year, month, day, hour, minute, second, tzinfo=datetime.timezone(offset))
    except ValueError:
        return False
    return True


def one_line(value, limit):
    return type(value) is str and len(value) <= limit and all(char.isprintable() for char in value)


def _no_duplicates(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError('duplicate key')
        value[key] = item
    return value


def _reject_constant(_name):
    raise ValueError('non-finite number')


def payload(state, updated, note):
    """The file bytes for one record (keys in a fixed order, compact separators, final LF)."""
    record = {'version': VERSION, 'state': state, 'updated': updated, 'note': note}
    return (json.dumps(record, ensure_ascii=False, separators=(',', ':')) + '\n').encode('utf-8')


def parse(raw):
    """The checked record ({'state', optional 'updated' and 'note'}) from file bytes; StateUnreadable otherwise."""
    if len(raw) > MAX_STATE_BYTES:
        raise StateUnreadable('setup state is too large')
    try:
        value = json.loads(raw.decode('utf-8'), object_pairs_hook=_no_duplicates, parse_constant=_reject_constant)
    except (UnicodeError, ValueError, RecursionError) as exc:
        raise StateUnreadable('setup state is not valid JSON') from exc
    if type(value) is not dict or not {'version', 'state'} <= set(value) <= KEYS:
        raise StateUnreadable('setup state has unknown or missing keys')
    if type(value['version']) is not int or value['version'] != VERSION or value['state'] not in STATES:
        raise StateUnreadable('setup state has an unknown version or state')
    if 'updated' in value and not valid_time(value['updated']):
        raise StateUnreadable('setup state has an invalid time')
    if 'note' in value and not one_line(value['note'], MAX_READ_NOTE_CHARS):
        raise StateUnreadable('setup state has an invalid note')
    return {key: value[key] for key in ('state', 'updated', 'note') if key in value}

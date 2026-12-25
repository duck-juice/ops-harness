"""The short part of `ops bootstrap` in front of its list of projects: denied paths and the projects last worked on.

Agents often read only the first thousands of bytes of a long response, so what every session needs stands first and
stays short. A high project shows no more here than its line in the list does: no date, and no folder name, not even
inside another project's denied pattern.
"""
import datetime
import json
import os
import re
import time

from harness_paths import _compile, canonical
from ops_runtime_core import PolicyGuard, requires_confirmation

MAX_DENIED_BYTES = 1500  # of the JSON list; what does not fit is counted, and `ops context` lists it
RECENT = 3
MAX_OPENED = 30  # projects whose documents are read for it; each costs some milliseconds
MAX_NAME = 200  # characters; a longer name would push the rest out of the first bytes
DATED = ('CONTEXT.md', 'SESSION_LOG.md')
PUT_AWAY = ('reference', 'archived')  # as in `ops status`: nothing is expected to go on there
STAMP = r'(\d{4}-\d{2}-\d{2})(?:[ \t]+(\d{2}:\d{2}))?'
ENTRY = re.compile(r'^###[ \t]*' + STAMP, re.M)


def _high(registry, unit):
    return requires_confirmation(registry.applied_sensitivity(unit))


def _names(pattern, folders):
    """Whether pattern spells out one of folders, in full or in part: a wildcard on its own tells no name."""
    parts = canonical(pattern).split('/')
    for count, part in enumerate(parts, 1):
        if part.strip('*') and any(_compile('/'.join(parts[:count])).fullmatch(folder) for folder in folders):
            return True
    return False


def denied(registry):
    """(patterns, how many are not among them): what single projects deny beyond the hub-wide list."""
    hub_wide = registry.source['meta']['default_deny']
    folders = [canonical(unit.primary_path) for unit in registry.units if _high(registry, unit)]
    every = dict.fromkeys(pattern for unit in registry.units for pattern in unit.effective_do_not_read if pattern not in hub_wide)
    open_to_all = {pattern for unit in registry.units if not _high(registry, unit) for pattern in unit.effective_do_not_read}
    listed, size = [], 2
    for pattern in every:
        try:
            size_with = size + len(json.dumps(pattern, ensure_ascii=False).encode('utf-8')) + 1
        except UnicodeEncodeError:  # half a surrogate pair: no response can carry it
            continue
        if pattern in open_to_all and size_with <= MAX_DENIED_BYTES and not _names(pattern, folders):
            listed.append(pattern)
            size = size_with
    return listed, len(every) - len(listed)


def _updated(root):
    """Finds the update line of a CONTEXT.md by the hub's own label, or by the default one if the config is broken."""
    from harness_config import default_labels, load_config
    try:
        label = load_config(root)['handoff']['labels']['updated']
    except Exception:  # noqa: BLE001 - bootstrap answers whatever state the config is in
        label = default_labels()['updated']
    return re.compile(re.escape(label) + r'[ \t]*' + STAMP)


def _latest(matches, today):
    """The latest 'YYYY-MM-DD HH:MM' (or date alone) that exists and is not in the future, or ''."""
    stamps = ['']
    for date, clock in matches:
        try:
            if datetime.date.fromisoformat(date) <= today:
                stamps.append(date + ' ' + clock if clock and clock < '24:00' and clock[3:] < '60' else date)
        except ValueError:
            continue
    return max(stamps)


def _written(guard, unit, name):
    """When a document was last written, or 0. What lies behind a link is looked at only if it may be read."""
    path = str(guard.ops_root)
    try:
        for part in unit.primary_path.split('/') + [name]:
            path = os.path.join(path, part)
            if os.path.islink(path):
                path = guard.validate_path(unit.name, name)
                break
        return os.stat(path).st_mtime
    except Exception:  # noqa: BLE001 - missing or not to be read: it tells no time
        return 0


def _recent(root, registry):
    updated, today, guard = _updated(root), datetime.date.today(), PolicyGuard(root, registry)
    waiting = []
    for unit in registry.units:
        names = [name for name in DATED if name in unit.handoff_docs]
        if not names or unit.lifecycle in PUT_AWAY or len(unit.name) > MAX_NAME or _high(registry, unit):
            continue
        written = max(_written(guard, unit, name) for name in names)
        if written:
            waiting.append((written, unit, names))
    waiting.sort(key=lambda item: item[0], reverse=True)
    found = []
    for opened, (written, unit, names) in enumerate(waiting):
        # A document cannot tell of a time after it was last written, so a date later than that stands before every
        # project from here on. After a clone all files are equally new and settle nothing: a small hub is read in
        # full then, and a large one lists only what is settled, since a wrong first entry is worse than none.
        limit = time.strftime('%Y-%m-%d %H:%M', time.localtime(written))
        settled = sum(stamp > limit for stamp, _, _ in found)
        if settled >= RECENT or opened == MAX_OPENED:
            found = found[:settled]
            break
        stamps = ['']
        for name in names:
            try:
                text = guard.read_text(unit.name, name) or ''
            except Exception:  # noqa: BLE001 - a document that may not or cannot be read tells no date
                continue
            stamps.append(_latest(ENTRY.findall(text) if name == 'SESSION_LOG.md' else updated.findall(text)[:1], today))
        if max(stamps):
            found.append((max(stamps), written, unit.name))
            found.sort(key=lambda item: item[:2], reverse=True)
    return [{'name': name, 'date': stamp[:10]} for stamp, _, name in found[:RECENT]]


def recent(root, registry):
    """The projects last worked on, newest first, by the dates in their own documents. Never raises."""
    try:
        return _recent(root, registry)
    except Exception:  # noqa: BLE001 - a hint, not a reason for bootstrap to fail
        return []


def head(root, registry):
    listed, unlisted = denied(registry)
    value = {'unit_count': len(registry.units), 'default_deny': list(registry.source['meta']['default_deny']), 'do_not_read': listed}
    if unlisted:
        value['do_not_read_unlisted'] = unlisted
    value['recent'] = recent(root, registry)
    return value

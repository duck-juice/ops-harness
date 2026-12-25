"""Owned, recoverable deny generation. Never adopts pre-existing manual rules.

이 규칙은 플랫폼의 파일 읽기 도구만 막는다. 셸 명령, 검색 도구, 인터프리터는 막지 않는다.
"""
import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import stat
from types import SimpleNamespace

import harness_layout
from hub_observations import atomic_bytes, json_bytes
from ops_runtime_core import (RuntimeFailure, read_regular_bytes, read_harness_input_bytes, FixedHarnessOutput,
    write_harness_output, hub_layout, requires_confirmation)

NOTICE = '이 규칙은 플랫폼의 파일 읽기 도구만 막는다. 셸 명령, 검색 도구, 인터프리터는 막지 않는다'
SUPPORTED = {'claude-read', 'claude', 'claude-code'}
# The way back, said wherever rules are shown or written to the user's own settings.
REMOVE_WITH = 'ops gen-deny --remove --confirmed "<the user\'s words>"'
# Marks a ledger entry written with --user-settings: later runs keep it current without a config entry.
USER_FLAG = 'user_settings'
# The user's own settings are written only on their words: what a run without them answers when rules differ.
ASK = ('rules in the user\'s own settings would change and were not written: show them with '
       'ops gen-deny --user-settings --dry-run and, on a yes, run ops gen-deny --user-settings --confirmed '
       '"<the user\'s words>"')


def user_settings_path():
    """The settings file that reaches Claude Code sessions opened in any folder."""
    folder = os.environ.get('CLAUDE_CONFIG_DIR')
    if folder:
        return os.path.join(os.path.abspath(folder), os.path.basename(harness_layout.CLAUDE_SETTINGS[0]))
    return '~/' + harness_layout.CLAUDE_SETTINGS[0]


def target_path(root, settings_path):
    """A target's settings file: '~/' is the user's home (HOME), a relative path is under the hub, an absolute one as is."""
    if settings_path.startswith('~/'):
        return Path.home() / settings_path[2:]
    path = Path(settings_path)
    return path if path.is_absolute() else Path(root) / path


def rules_for(registry, root, adapter):
    if adapter not in SUPPORTED:
        return None
    rules = set()
    for pattern in registry.effective_denies:
        variants = {pattern}
        # Platform ** can require >=1 segment; expand every depth-zero choice.
        while True:
            expanded = variants | {p[:m.start()] + p[m.end():] for p in variants for m in re.finditer(r'\*\*/', p)}
            if expanded == variants:
                break
            variants = expanded
        for pattern in variants:
            # Claude Code reads one leading slash as relative to the project that holds the settings file, so an
            # absolute path takes two. Measured with Claude Code 2.1.337: Read(/abs/path) did not block a read.
            absolute = '/' + str(Path(root) / pattern)
            rules.add('Read(' + absolute + ')')
            if pattern.endswith('/**'):
                rules.add('Read(' + absolute[:-3] + ')')
            else:
                # The shared matcher denies descendants of any matching ancestor,
                # including glob-matched directories, not only literal prefixes.
                rules.add('Read(' + absolute + '/**)')
    return sorted(rules)


def shown(registry, root, rules):
    """(rules that may be spelled out, {high unit: how many of its rules}): a rule of a high unit names its folder
    or the paths refused inside it, so only its number is said."""
    owners = {}
    for unit in registry.units:
        if not requires_confirmation(registry.applied_sensitivity(unit.name)):
            continue
        folder = 'Read(/' + str(Path(root) / unit.primary_path)
        own = set(rules_for(SimpleNamespace(effective_denies=unit.effective_do_not_read), root, 'claude'))
        for rule in rules:
            if rule not in owners and (rule in own or rule.startswith((folder + '/', folder + ')'))):
                owners[rule] = unit.name
    counts = {}
    for name in owners.values():
        counts[name] = counts.get(name, 0) + 1
    return [rule for rule in rules if rule not in owners], counts


def _read_json(path, default):
    if path.is_symlink():
        raise RuntimeFailure('deny state must not be a symlink')
    if not path.exists():
        return default
    try:
        return json.loads(read_regular_bytes(path, 4 * 1024 * 1024))
    except (OSError, ValueError, RuntimeFailure) as exc:
        raise RuntimeFailure('cannot read deny state: ' + str(path)) from exc


def _digest(path):
    return hashlib.sha256(read_regular_bytes(path, 4 * 1024 * 1024)).hexdigest() if path.exists() else None


def _read_ledger(root):
    raw = read_harness_input_bytes(root, 'deny_ledger', max_bytes=4 * 1024 * 1024)
    ledger = json.loads(raw) if raw is not None else dict(version=1, targets={})
    if (not isinstance(ledger, dict) or ledger.get('version') != 1 or not isinstance(ledger.get('targets'), dict)
            or not all(isinstance(entry, dict) for entry in ledger['targets'].values())):
        raise RuntimeFailure('deny ownership ledger invalid')
    return ledger


def _settled_ledger(journal):
    """What the ledger is after an interrupted run, judged from each settings file as it is now.

    A file as the run meant to leave it takes its new entry; an untouched one keeps its old entry. Anything else
    stops the run, naming both files, because ownership cannot be told there.
    """
    receipt = _read_json(journal, {})
    try:
        if receipt['version'] != 1:
            raise ValueError
        old, new = receipt['old_ledger']['targets'], receipt['next_ledger']['targets']
        rows = [(str(row['path']), row['before'], row['after']) for row in receipt['files']]
    except (KeyError, TypeError, ValueError) as exc:
        raise RuntimeFailure('cannot read the journal of an unfinished gen-deny run: %s; compare the settings file '
                             'with it by hand, then delete it' % journal) from exc
    targets = dict(old)
    for key, before, after in rows:
        now = _digest(Path(key))
        if now == after:
            if key in new:
                targets[key] = new[key]
            else:
                targets.pop(key, None)
        elif now != before:
            raise RuntimeFailure(
                '%s was changed after an unfinished gen-deny run, so which rules are ours cannot be told. Remove from '
                'its permissions.deny the rules listed for it under next_ledger owned in %s that you did not add '
                'yourself, delete that journal, and run ops gen-deny again' % (key, journal))
    return dict(version=1, targets=targets)


def same_file(a, b):
    """True when two spellings name one settings file (a linked folder, another case)."""
    try:
        return os.path.samefile(a, b)
    except OSError:
        return os.path.realpath(a) == os.path.realpath(b)


def targets_for(root, config, ledger, options):
    """(path, runtime, adapter, from --user-settings) for this run. A removal works from the ledger alone, so a
    target since taken out of the configuration is cleared too."""
    if options.get('remove'):
        rows = []
        for key, entry in ledger['targets'].items():
            if not any(same_file(key, row[0]) for row in rows):
                rows.append((Path(key), str(entry.get('runtime', '')), 'claude', False))
        return rows
    rows = []
    for target in config['deny_targets']:
        path = target_path(root, target['settings_path'])
        if any(same_file(path, row[0]) for row in rows):
            raise RuntimeFailure('duplicate deny target: two deny_targets entries name one file: %s' % path)
        rows.append((path, target['runtime'], target['adapter'], False))
    more = [(Path(key), 'claude-code') for key, entry in ledger['targets'].items() if entry.get(USER_FLAG)]
    if options.get('user_settings'):
        more.append((target_path(root, user_settings_path()), 'claude-code'))
    for path, runtime in more:
        if not any(same_file(path, row[0]) for row in rows):
            rows.append((path, runtime, 'claude', True))
    return rows


def run(hub_root, registry, config, options):
    root = Path(hub_root)
    remove, dry_run = bool(options.get('remove')), bool(options.get('dry_run'))
    # With nothing configured there may still be a settings file written with --user-settings, or the journal of a
    # run that was writing one: only then is the ledger read before the lock.
    if not (config['deny_targets'] or remove or options.get('user_settings')
            or any(entry.get(USER_FLAG) for entry in _read_ledger(root)['targets'].values())
            or os.path.lexists(root / hub_layout(root).output_rel('deny_pending'))):
        return dict(targets=[], notice=NOTICE), [], 0
    # Ownership ledger and pending journal live at the layout's fixed outputs.
    journal = root / hub_layout(root).output_rel('deny_pending')
    results, plans, unasked = [], [], False
    # Registry change hook occurs before any generator-owned output is touched.
    if options.get('_before_write'):
        options['_before_write']()
    registry.assert_unchanged()
    lock = (contextlib.nullcontext() if dry_run else FixedHarnessOutput(root, 'deny_lock'))
    with lock as lock_output, (contextlib.nullcontext() if dry_run
                               else lock_output.exclusive(json_bytes(dict(pid=os.getpid())))):
        if os.path.lexists(journal):
            ledger = _settled_ledger(journal)
            if not dry_run:
                write_harness_output(root, 'deny_ledger', json_bytes(ledger), before_replace=registry.assert_unchanged)
                with FixedHarnessOutput(root, 'deny_pending', create_parents=False) as pending_output:
                    pending_output.remove()
        else:
            ledger = _read_ledger(root)
        new_ledger = dict(version=1, targets={} if remove else dict(ledger['targets']))
        for path, runtime, adapter, from_flag in targets_for(root, config, ledger, options):
            key = str(path.absolute())
            desired = [] if remove else rules_for(registry, root, adapter)
            result = dict(runtime=runtime, settings_path=key, enforcement='none' if desired is None else 'supported', added=[], removed=[], kept_manual=0)
            results.append(result)
            if desired is None:
                continue
            if path.is_symlink():
                raise RuntimeFailure('%s is a link, and nothing is written through it: put the file itself there, or '
                                     'name the file it points to in deny_targets of the hub config' % path)
            before = _digest(path)
            if remove and before is None:
                continue  # the file is gone, and our rules with it
            settings = _read_json(path, {})
            if not isinstance(settings, dict) or ('permissions' in settings and not isinstance(settings['permissions'], dict)):
                raise RuntimeFailure('invalid settings object')
            permissions = dict(settings.get('permissions', {}))
            current = permissions.get('deny', [])
            if not isinstance(current, list) or any(not isinstance(x, str) for x in current):
                raise RuntimeFailure('invalid permissions.deny')
            # One file may be recorded under another spelling too: what is ours there is all of it together.
            aliases = [k for k in ledger['targets'] if k == key or same_file(k, path)]
            owned, flagged = [], False
            for alias in aliases:
                entry = ledger['targets'][alias]
                flagged = flagged or bool(entry.get(USER_FLAG))
                part = entry.get('owned', [])
                if not isinstance(part, list) or any(not isinstance(x, str) for x in part):
                    raise RuntimeFailure('invalid ownership entry')
                owned += part
            # Same-valued duplicate entries are ownership-ambiguous; preserve all.
            owned = {x for x in owned if current.count(x) == 1}
            manual = [x for x in current if x not in owned]
            added = [x for x in desired if x not in manual]
            merged = manual + added
            permissions['deny'] = merged
            if remove and not merged:
                del permissions['deny']
            settings = dict(settings, permissions=permissions)
            if remove and not permissions:
                del settings['permissions']
            # Without the user's words their own settings file is left alone, whatever would change in it.
            ask_first = from_flag and not (remove or dry_run or options.get('confirmed'))
            payload = json_bytes(settings)
            added_rules, added_high = shown(registry, root, sorted(set(merged) - set(current)))
            removed_rules, removed_high = shown(registry, root, sorted(set(current) - set(merged)))
            result.update(added=added_rules, removed=removed_rules, kept_manual=len(manual))
            if added_high or removed_high:
                result['high'] = [dict(unit=name, added=added_high.get(name, 0), removed=removed_high.get(name, 0))
                                  for name in sorted(set(added_high) | set(removed_high))]
            if ask_first:
                if set(merged) != set(current):
                    result['needs_approval'] = unasked = True
                continue  # the ledger keeps the entry of what is in the file
            if not remove:
                record = dict(runtime=runtime, owned=added, settings_sha256=hashlib.sha256(payload).hexdigest())
                if from_flag or flagged:
                    record[USER_FLAG] = True
                for alias in aliases:
                    new_ledger['targets'].pop(alias, None)
                new_ledger['targets'][key] = record
            if not remove or set(current) != set(merged):
                plans.append((path, payload, before))
        data = dict(targets=results, notice=NOTICE)
        if dry_run or options.get('user_settings'):
            data['remove_with'] = REMOVE_WITH
        warnings, code = [], 0
        if unasked:
            data['ask'], code = ASK, 1
            warnings = [dict(code='W_NEEDS_APPROVAL', message=ASK)]
        registry.assert_unchanged()
        if dry_run or (not plans and new_ledger == ledger):
            return data, warnings, code
        # Durable intent contains old ownership and intended hashes, no settings values.
        # A run that stops partway leaves this journal, and the next one settles the ledger from it.
        receipt = dict(version=1, registry_revision=registry.revision, old_ledger=ledger,
                       next_ledger=new_ledger, files=[dict(path=str(p), before=h,
                          after=hashlib.sha256(b).hexdigest()) for p,b,h in plans])
        write_harness_output(root, 'deny_pending', json_bytes(receipt), before_replace=registry.assert_unchanged)
        for path, payload, before in plans:
            def guard(path=path, before=before):
                registry.assert_unchanged()
                if _digest(path) != before:
                    raise RuntimeFailure('deny target changed concurrently')
            guard()
            atomic_bytes(path, payload, guard)
            if options.get('_after_target'):
                options['_after_target'](path)
        write_harness_output(root, 'deny_ledger', json_bytes(new_ledger), before_replace=registry.assert_unchanged)
        with FixedHarnessOutput(root, 'deny_pending', create_parents=False) as pending_output:
            pending_output.remove()
    return data, warnings, code


if __name__ == '__main__':
    from ops_runtime_cli import main
    raise SystemExit(main(['gen-deny'] + __import__('sys').argv[1:]))

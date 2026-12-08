"""Owned, recoverable deny generation. Never adopts pre-existing manual rules.

이 규칙은 플랫폼의 파일 읽기 도구만 막는다. 셸 명령, 검색 도구, 인터프리터는 막지 않는다.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import stat

from hub_observations import atomic_bytes, json_bytes
from ops_runtime_core import (RuntimeFailure, read_regular_bytes, read_harness_input_bytes, FixedHarnessOutput,
    write_harness_output, hub_layout)

NOTICE = '이 규칙은 플랫폼의 파일 읽기 도구만 막는다. 셸 명령, 검색 도구, 인터프리터는 막지 않는다'
SUPPORTED = {'claude-read', 'claude', 'claude-code'}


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


def run(hub_root, registry, config, options):
    root = Path(hub_root)
    targets = config['deny_targets']
    if not targets:
        return dict(targets=[], notice=NOTICE), [], 0
    # Ownership ledger and pending journal live at the layout's fixed outputs.
    journal = root / hub_layout(root).output_rel('deny_pending')
    results, plans = [], []
    # Registry change hook occurs before any generator-owned output is touched.
    if options.get('_before_write'):
        options['_before_write']()
    registry.assert_unchanged()
    with FixedHarnessOutput(root, 'deny_lock') as lock_output, lock_output.exclusive(json_bytes(dict(pid=os.getpid()))):
        if journal.exists():
            raise RuntimeFailure('incomplete deny transaction: preserve pending journal and recover explicitly')
        raw_ledger = read_harness_input_bytes(root, 'deny_ledger', max_bytes=4 * 1024 * 1024)
        ledger = json.loads(raw_ledger) if raw_ledger is not None else dict(version=1, targets={})
        if not isinstance(ledger, dict) or ledger.get('version') != 1 or not isinstance(ledger.get('targets'), dict):
            raise RuntimeFailure('deny ownership ledger invalid')
        new_ledger = dict(version=1, targets=dict(ledger['targets']))
        seen = set()
        for target in targets:
            path = target_path(root, target['settings_path'])
            key = str(path.absolute())
            if key in seen:
                raise RuntimeFailure('duplicate deny target')
            seen.add(key)
            desired = rules_for(registry, root, target['adapter'])
            result = dict(runtime=target['runtime'], settings_path=key, enforcement='none' if desired is None else 'supported', added=[], removed=[], kept_manual=0)
            results.append(result)
            if desired is None:
                continue
            before = _digest(path)
            settings = _read_json(path, {})
            if not isinstance(settings, dict) or ('permissions' in settings and not isinstance(settings['permissions'], dict)):
                raise RuntimeFailure('invalid settings object')
            permissions = dict(settings.get('permissions', {}))
            current = permissions.get('deny', [])
            if not isinstance(current, list) or any(not isinstance(x, str) for x in current):
                raise RuntimeFailure('invalid permissions.deny')
            entry = ledger['targets'].get(key, {})
            owned = entry.get('owned', [])
            if not isinstance(owned, list) or any(not isinstance(x, str) for x in owned):
                raise RuntimeFailure('invalid ownership entry')
            # Same-valued duplicate entries are ownership-ambiguous; preserve all.
            owned = {x for x in owned if current.count(x) == 1}
            manual = [x for x in current if x not in owned]
            added = [x for x in desired if x not in manual]
            merged = manual + added
            permissions['deny'] = merged
            settings = dict(settings, permissions=permissions)
            payload = json_bytes(settings)
            result.update(added=sorted(set(merged) - set(current)), removed=sorted(set(current) - set(merged)), kept_manual=len(manual))
            new_ledger['targets'][key] = dict(runtime=target['runtime'], owned=added,
                                             settings_sha256=hashlib.sha256(payload).hexdigest())
            plans.append((path, payload, before))
        registry.assert_unchanged()
        if not plans:
            return dict(targets=results, notice=NOTICE), [], 0
        # Durable intent contains old ownership and intended hashes, no settings values.
        # A partial failure leaves this journal, blocks future removal, and preserves
        # the old ledger for operator reconciliation. No automatic uncertain adoption.
        receipt = dict(version=1, registry_revision=registry.revision, old_ledger=ledger,
                       next_ledger=new_ledger, files=[dict(path=str(p), before=h,
                          after=hashlib.sha256(b).hexdigest()) for p,b,h in plans])
        write_harness_output(root, 'deny_pending', json_bytes(receipt), before_replace=registry.assert_unchanged)
        try:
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
        except Exception:
            # Explicit recovery required; old ledger and journal remain usable.
            raise
        with FixedHarnessOutput(root, 'deny_pending', create_parents=False) as pending_output:
            pending_output.remove()
    return dict(targets=results, notice=NOTICE), [], 0


if __name__ == '__main__':
    from ops_runtime_cli import main
    raise SystemExit(main(['gen-deny'] + __import__('sys').argv[1:]))

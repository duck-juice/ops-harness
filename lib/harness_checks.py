"""v2 self-check and policy hash snapshot; default never writes or scans out."""
import hashlib
import json
from pathlib import Path
import re

from ops_runtime_core import (RuntimeFailure,
    UsageError, requires_confirmation, read_hub_text, read_hub_bytes, read_harness_input_bytes, write_harness_output, MAX_REGISTRY_BYTES, MAX_UNITS, MAX_MANIFEST, MAX_PURPOSE_CHARS,
    MAX_RESTRICTION_CHARS, hub_layout)
from harness_layout import POLICY_FILE
from harness_config import config_missing
from harness_paths import GlobMatcher, case_insensitive_fs
from hub_observations import json_bytes
from portfolio_status import parse_context, parse_session_log, date_basis
from harness_decisions import HubDecisions
from scan_registry import collect
from gen_deny import ASK, rules_for, shown, targets_for, _read_json, NOTICE

HUB_HANDOFF_DOCS = ('CONTEXT', 'DECISIONS', 'SESSION_LOG')


def _hash(root, registry, relative, policy_paths=()):
    raw = read_hub_bytes(root, registry, relative, policy=True, policy_paths=policy_paths, max_bytes=4 * 1024 * 1024)
    return hashlib.sha256(raw).hexdigest() if raw is not None else None


def policy_files(root, registry, config):
    return [dict(path=p, sha256=_hash(root, registry, p, config['policy']['pointers']))
            for p in sorted(set([POLICY_FILE] + config['policy']['pointers']))]


def approved_pointers(layout):
    """Exact root pointer texts: the minimal form, linking to the layout's hub handoff document."""
    pointers = {}
    for name in HUB_HANDOFF_DOCS:
        target = layout.hub_doc_rel(name + '.md')
        pointers[name + '.md'] = ('# ' + name + ' 포인터\n\n허브 정본: [' + target + '](' + target + ').\n',)
    return pointers


def is_canonical_pointer(text, filename, layout):
    # Only the exact approved pointer text passes; unknown text remains a warning and links are never followed.
    return text in approved_pointers(layout).get(filename, ())


def run(hub_root, registry, config, options):
    root = Path(hub_root)
    layout = hub_layout(root)
    checks = []
    def add(number, level, message, detail=None):
        checks.append(dict(id='R-5.6.' + str(number), level=level, message=message, detail=detail))
    try:
        decisions = HubDecisions(root, registry)
    except (OSError, ValueError, RuntimeFailure) as exc:
        decisions = None
        add(6, 'warn', '허브 결정 기록 판독 불가', type(exc).__name__)
    if decisions and decisions.duplicates:
        add(6, 'warn', '허브 결정 ID 중복', sorted(decisions.duplicates))
    record = options.get('record_policy_snapshot')
    if record and (not re.fullmatch(r'HUB-D-\d{4}', record) or not decisions or not decisions.resolve(record)):
        raise UsageError('snapshot decision ID missing or ambiguous')
    files = policy_files(root, registry, config)
    if record:
        registry.assert_unchanged()
        write_harness_output(root, 'policy_snapshot', json_bytes(dict(decision=record, files=files)), before_replace=registry.assert_unchanged)
    labels = config['handoff']['labels']
    try:
        ctx = parse_context(reader=lambda: read_hub_text(root, registry, layout.hub_doc_rel('CONTEXT.md'), max_bytes=4 * 1024 * 1024), labels=labels)
        session = parse_session_log(reader=lambda: read_hub_text(root, registry, layout.hub_doc_rel('SESSION_LOG.md'), max_bytes=4 * 1024 * 1024), labels=labels)
        observed, signals = date_basis(ctx, session)
        if signals or observed.age_days is None or observed.age_days > config['stale_days']:
            add(2, 'warn', '허브 handoff 신선도 확인 필요', dict(date=observed.date.isoformat() if observed.date else None, signals=signals, age_days=observed.age_days))
    except (OSError, ValueError, RuntimeFailure) as exc:
        session = {}
        add(2, 'warn', '허브 handoff 판독 실패', type(exc).__name__)
    try:
        raw_ledger = read_harness_input_bytes(root, 'deny_ledger', max_bytes=4 * 1024 * 1024)
        ledger = json.loads(raw_ledger) if raw_ledger is not None else {'targets':{}}
        # The configured targets and the ones written with --user-settings, exactly as gen-deny would write them.
        for path, runtime, adapter, from_flag in targets_for(root, config, dict(targets=ledger.get('targets', {})), {}):
            desired = rules_for(registry, root, adapter)
            if desired is None:
                continue
            settings = _read_json(path, {})
            current = settings.get('permissions', {}).get('deny', [])
            if not isinstance(current, list):
                raise ValueError('invalid deny list')
            missing = sorted(set(desired) - set(current))
            owned = ledger.get('targets', {}).get(str(path.absolute()), {}).get('owned', [])
            stale = sorted(set(owned) - set(desired))
            next_step = dict(next=ASK) if from_flag and (missing or stale) else {}
            if missing:
                missing, high = shown(registry, root, missing)
                add(3, 'fail', '거부 규칙 누락', dict(runtime=runtime, settings_path=str(path), missing=missing,
                                                 high=high, **next_step))
            if stale:
                stale, high = shown(registry, root, stale)
                add(3, 'warn', '생성기 소유의 과거 규칙', dict(settings_path=str(path), stale=stale, high=high, **next_step))
        if (root / layout.output_rel('deny_pending')).exists():
            add(3, 'fail', '미완료 deny transaction 복구 필요')
    except (OSError, ValueError, AttributeError, RuntimeFailure) as exc:
        add(3, 'fail', '거부 규칙 동기화 판독 불가', type(exc).__name__)
    try:
        raw_report = read_harness_input_bytes(root, 'registry_report')
        generated = raw_report.decode('utf-8', errors='strict') if raw_report is not None else ''
        match = re.search(r'registry_revision: (sha256:[0-9a-f]{64})', generated.split('\n', 1)[0])
        if not match or match.group(1) != registry.revision:
            add(4, 'warn', 'REGISTRY.md revision 불일치', dict(recorded=match.group(1) if match else None, current=registry.revision))
    except (OSError, UnicodeError, RuntimeFailure) as exc:
        add(4, 'warn', 'REGISTRY.md 판독 불가', type(exc).__name__)
    do_not_read = [p for unit in registry.units for p in unit.effective_do_not_read]
    matcher = GlobMatcher(do_not_read, case_insensitive=case_insensitive_fs(root, layout.probe_name()))
    for unit in registry.units:
        if requires_confirmation(registry.applied_sensitivity(unit.name)) and not matcher.matches(unit.primary_path) and not unit.judgment_ref:
            add(5, 'warn', 'high unit 전체 경로 금지 또는 판단 근거 없음', unit.name)
        if unit.judgment_ref:
            resolved = decisions.resolve(unit.judgment_ref) if decisions else None
            if not resolved:
                add(6, 'warn', 'judgment_ref 결정 없음 또는 중복', dict(unit=unit.name, decision=unit.judgment_ref))
            elif resolved.status and resolved.status.startswith('대체됨'):
                add(15, 'warn', 'judgment_ref 결정 대체됨', dict(unit=unit.name, decision=unit.judgment_ref, status=resolved.status))
        unexpected = sorted(path for path in unit.handoff_docs if Path(path).name in config['policy']['instruction_files']) if unit.instructions == 'external' else []
        if unexpected:
            add(17, 'warn', 'external unit 지침 파일 선언', dict(unit=unit.name, files=unexpected))
    if not registry.source['meta']['default_deny']:
        add(7, 'warn', '기본 거부 영역 비어 있음')
    limits = [('registry_bytes', registry.raw_size_bytes, MAX_REGISTRY_BYTES),
              ('units', len(registry.units), MAX_UNITS)]
    for unit in registry.units:
        limits.extend([(unit.name + ':purpose', len(unit.purpose), MAX_PURPOSE_CHARS),
                       (unit.name + ':handoff_docs', len(unit.handoff_docs), MAX_MANIFEST)])
        limits.extend((unit.name + ':restriction', len(value), MAX_RESTRICTION_CHARS) for value in unit.restrictions)
    for name, count, limit in limits:
        if count > limit * .8:
            add(8, 'warn', 'registry 한도 80% 초과', dict(field=name, count=count, limit=limit))
    root_docs = [name + '.md' for name in HUB_HANDOFF_DOCS]
    for filename in root_docs:
        try:
            text = read_hub_text(root, registry, filename, policy=True, policy_paths=root_docs, max_bytes=4 * 1024 * 1024)
            if text is not None and not is_canonical_pointer(text, filename, layout):
                add(9, 'warn', '루트 중복 handoff 또는 미승인 포인터', filename)
        except (OSError, RuntimeFailure):
            add(9, 'warn', '루트 handoff 판독 불가', filename)
    drift, _, _, _ = collect(root, registry, config)
    if drift['drift'] or drift['observation_incomplete']:
        add(10, 'warn', '메모리 drift 관측', dict(drift=drift['drift'], observation_incomplete=drift['observation_incomplete']))
    add(11, 'info', NOTICE, [dict(runtime=t['runtime'], enforcement='supported' if rules_for(registry, root, t['adapter']) is not None else 'none') for t in config['deny_targets']] or '코드 강제 없음(정책 지시만)')
    try:
        raw_snapshot = read_harness_input_bytes(root, 'policy_snapshot', max_bytes=4 * 1024 * 1024)
        snapshot = json.loads(raw_snapshot) if raw_snapshot is not None else None
        current = {row['path']:row['sha256'] for row in files}
        if snapshot is None:
            add(12, 'warn', '정책 스냅샷 없음')
        elif not isinstance(snapshot, dict) or set(snapshot) != {'decision', 'files'} or not isinstance(snapshot['files'], list):
            add(12, 'warn', 'v2 정책 스냅샷 형식 아님; legacy 복원 snapshot과 별개')
        else:
            recorded = {row['path']:row['sha256'] for row in snapshot['files']}
            diffs = [dict(path=p, recorded=recorded.get(p), current=current.get(p)) for p in sorted(set(recorded) | set(current)) if recorded.get(p) != current.get(p) or p not in recorded or p not in current]
            if diffs:
                add(12, 'warn', '정책 스냅샷 해시 불일치', diffs)
            if not decisions or not decisions.resolve(snapshot['decision']):
                add(12, 'warn', '정책 스냅샷 결정 없음', snapshot['decision'])
    except (OSError, ValueError, KeyError, TypeError, RuntimeFailure) as exc:
        add(12, 'warn', '정책 스냅샷 판독 불가', type(exc).__name__)
    basis = next((line.strip() for line in session.get('block', '').splitlines() if line.strip().startswith(labels['basis'])), None)
    expected = labels['basis'] + ' registry_revision=' + registry.revision + '; policy=sha256:' + str(_hash(root, registry, POLICY_FILE))
    if basis is None:
        add(14, 'info', '최신 세션 기준 줄 없음')
    elif basis != expected:
        add(14, 'warn', '기록 공백', dict(recorded=basis, current=expected))
    if config_missing(root):
        add(16, 'warn', '설정 파일 없음; 공용 기본값 사용')
    checks.sort(key=lambda c: int(c['id'].rsplit('.', 1)[1]))
    return dict(checks=checks), [], int(any(c['level'] == 'fail' for c in checks))

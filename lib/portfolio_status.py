"""Read-only v2 portfolio. Unit bodies only enter through PolicyGuard."""
import datetime
from pathlib import Path
import re

from ops_runtime_core import PolicyGuard, PolicyBlocked, RuntimeFailure, requires_confirmation
from hub_observations import observe_date
from scan_registry import collect

SECTION_RE = re.compile(r'^##[ \t]+(.+?)[ \t]*$', re.M)
SESSION_DATE_RE = re.compile(r'^###[ \t]*(\d{4}-\d{2}-\d{2})[^\n]*', re.M)
UNCHECKED_RE = re.compile(r'^[ \t]*[-*] \[ \] (.+)$', re.M)
NON_ACTIONABLE_LIFECYCLES = frozenset({'reference', 'archived'})
HIDDEN_LIFECYCLES = frozenset({'reference', 'archived', 'maintenance'})


def _truncate(value, n=80):
    return re.sub(r'\s+', ' ', (value or '').strip())[:n]


def _section(raw, title):
    headings = list(SECTION_RE.finditer(raw))
    for i, match in enumerate(headings):
        if title in match.group(1):
            return raw[match.end():headings[i + 1].start() if i + 1 < len(headings) else len(raw)]
    return None


def _parse_section_body(raw, title):
    return _section(raw, title) or ''


def _labels(labels):
    if labels is None:
        # One source for defaults (harness_config); never a private duplicate label table.
        from harness_config import default_labels
        labels = default_labels()
    return labels


def parse_context(path=None, reader=None, labels=None):
    if reader is None:
        raise PolicyBlocked('parse_context requires an authorized reader')
    labels = _labels(labels)
    raw = reader()
    if raw is None:
        return dict(header_date=None, goal=None, holding=None, next_items=[], has_warn=False, parse_ok=False, missing=True)
    match = re.search(re.escape(labels['updated']) + r'\s*(\d{4}-\d{2}-\d{2})', raw)
    goal_body = _section(raw, labels['goal']) or ''
    goal = next((line.strip() for line in goal_body.splitlines() if line.strip()), None)
    next_body = _section(raw, labels['next'])
    items = [m.group(1).strip() for m in UNCHECKED_RE.finditer(next_body or '')]
    return dict(header_date=match.group(1) if match else None, goal=goal,
                holding=items[0] if items else ('none' if next_body is not None else 'unrecognized'),
                next_items=items, has_warn='⚠' in raw, parse_ok=True, missing=False)


def parse_session_log(path=None, summary_lines=5, reader=None, labels=None):
    if reader is None:
        raise PolicyBlocked('parse_session_log requires an authorized reader')
    labels = _labels(labels)
    raw = reader()
    matches = list(SESSION_DATE_RE.finditer(raw or ''))
    valid = [m for m in matches if observe_date(m.group(1)).status != 'invalid-date']
    date = max((m.group(1) for m in valid), default=None)
    chosen = next((m for m in valid if m.group(1) == date), None)
    block = ''
    if chosen:
        i = matches.index(chosen)
        block = raw[chosen.end():matches[i + 1].start() if i + 1 < len(matches) else len(raw)]
    summary = None
    for label in [labels['summary'], labels['session_goal']]:
        summary = next((line.strip()[len(label):].strip() for line in block.splitlines() if line.strip().startswith(label)), None)
        if summary is not None:
            break
    return dict(date=date, summary=summary, lines=[line.strip() for line in block.splitlines() if line.strip()][:summary_lines],
                missing=raw is None, invalid=any(observe_date(m.group(1)).status == 'invalid-date' for m in matches), block=block)


def date_basis(context, session, today=None):
    header = observe_date(context.get('header_date'), today)
    value = session.get('date') or (context.get('header_date') if header.status != 'invalid-date' else None)
    observed = observe_date(value, today)
    signals = []
    if session.get('invalid') or header.status == 'invalid-date':
        signals.append('invalid-date')
    if observed.status in ('missing-date', 'future-date'):
        signals.append(observed.status)
    return observed, signals


def _signal(code):
    return dict(code=code, level='warn' if code in {'invalid-date', 'future-date', 'missing-date', 'warn-mark', 'body-blocked', 'read-error', 'vcs-unknown', 'platform-unknown'} else 'info')


def _evaluate(root, registry, config, row, drift, *, confirm=None, detail=False, guard=None):
    unit = row['unit']
    high = requires_confirmation(registry.applied_sensitivity(unit.name))
    allow = not high or bool(confirm)
    guard = guard or PolicyGuard(Path(root), registry)
    body, warnings, signals = {}, [], []
    if not row['exists']:
        signals.append('missing')
    if row['git'] and row['git'].error:
        signals.append('vcs-unknown')
    if row['git'] and row['git'].dirty:
        signals.append('dirty')
    if row['platform_error']:
        signals.append('platform-unknown')
    if drift:
        signals.append('drift')
    source = next(u for u in registry.source['units'] if u['name'] == unit.name)
    if source.get('needs_review'):
        signals.append('review')
    if unit.lifecycle == 'inbox':
        signals.append('inbox')
    if high:
        signals.append('high')
    if allow and row['exists']:
        if detail:
            body, warnings = guard.read_many(unit.name, ['CONTEXT.md', 'SESSION_LOG.md'], confirm_high=confirm, command='status show')
        else:
            for filename in ['CONTEXT.md', 'SESSION_LOG.md']:
                try:
                    body[filename] = guard.read_text(unit.name, filename)
                except RuntimeFailure as exc:
                    body[filename] = exc
        for filename, value in list(body.items()):
            if isinstance(value, RuntimeFailure):
                signals.append('body-blocked' if value.error_code == 'E_POLICY_BLOCKED' else 'read-error')
                body[filename] = None
    elif allow:
        body = {'CONTEXT.md': None, 'SESSION_LOG.md': None}
    if row['exists'] and 'CONTEXT.md' not in row['docs']:
        signals.append('no-context')
    ctx = parse_context(reader=lambda: body.get('CONTEXT.md'), labels=config['handoff']['labels'])
    session = parse_session_log(reader=lambda: body.get('SESSION_LOG.md'), labels=config['handoff']['labels'])
    actionable = unit.lifecycle not in NON_ACTIONABLE_LIFECYCLES
    # High dates/holding are never inferred, even from explicitly displayed bodies.
    if not high and row['exists'] and not any(s in signals for s in ('body-blocked', 'read-error')):
        observed, dates = date_basis(ctx, session)
        signals.extend(dates)
        if actionable and observed.age_days is not None and observed.age_days > config['stale_days']:
            signals.append('stale')
    if ctx['has_warn']:
        signals.append('warn-mark')
    if not high and actionable and ctx.get('holding') not in (None, 'none', 'unrecognized'):
        signals.append('holding')
    signals = [_signal(s) for s in dict.fromkeys(signals)]
    item = dict(name=unit.name, kind=unit.kind, lifecycle=unit.lifecycle, sensitivity=unit.sensitivity)
    if registry.applied_sensitivity(unit.name) != unit.sensitivity:
        item['applied_sensitivity'] = registry.applied_sensitivity(unit.name)
    item.update(signals=signals, holding=_truncate(ctx['holding']) if not high and actionable and ctx['holding'] is not None else None,
                excerpt=None if high else dict(goal=_truncate(ctx['goal'], 120) or None,
                  next_actions=ctx['next_items'][:5], session_summary=_truncate(session['summary'], 120) or None))
    return item, body, warnings


def run(hub_root, registry, config, options):
    if options.get('view') == 'show' and options.get('summary'):
        from project_status import read_summary
        return read_summary(hub_root, registry, config, options)
    data, rows, _, _ = collect(hub_root, registry, config, discover=False)
    if options.get('stale') is not None:
        config = dict(config, stale_days=options['stale'])
    if options.get('view', 'list') == 'show':
        row = next(r for r in rows if r['unit'].name == options['unit'])
        unit = row['unit']
        drift = [d for d in data['drift'] if d['unit'] == unit.name]
        item, body, warnings = _evaluate(hub_root, registry, config, row, drift,
                                         confirm=options.get('confirm_high'), detail=True)
        high = requires_confirmation(registry.applied_sensitivity(unit.name))
        out = dict(view='show', unit=unit.projection(), signals=item['signals'], drift=drift)
        if not high or options.get('confirm_high'):
            out['unit_root'] = str(Path(hub_root) / unit.primary_path)
            out['body'] = body
        return out, warnings, 0
    items = []
    for row in rows:
        unit = row['unit']
        drift = [d for d in data['drift'] if d['unit'] == unit.name]
        item, _, _ = _evaluate(hub_root, registry, config, row, drift)
        codes = {s['code'] for s in item['signals']}
        if not options.get('all') and unit.lifecycle in HIDDEN_LIFECYCLES and not codes:
            continue
        if options.get('dirty') and not codes.intersection({'dirty', 'drift'}):
            continue
        if options.get('stale') is not None and 'stale' not in codes:
            continue
        items.append(item)
    return dict(view='list', units=items), [], 0


if __name__ == '__main__':
    from ops_runtime_cli import main
    raise SystemExit(main(['status'] + __import__('sys').argv[1:]))

"""Opt-in, bounded public projection of one authorized CONTEXT; no log/VCS scan."""
import datetime
import json
import re

from ops_runtime_core import PolicyGuard, PolicyBlocked, RuntimeFailure

MARKER = '<!-- ops:project-status:v1 '


def empty_status():
    return dict(state=None, verified_at=None, evidence=[], next=None)


def _short(value, limit):
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError('invalid public string')
    if any(ord(c) < 32 for c in value):
        raise ValueError('multiline public string')
    return value.strip()


def parse_summary(raw, labels):
    """Only an explicit publication marker opts the two existing sections in."""
    result = empty_status()
    if raw is None or MARKER not in raw:
        return result, []
    try:
        # Fenced examples are not a publication instruction or a section.
        visible, fence = [], None
        for line in raw.splitlines(keepends=True):
            match = re.match(r'^[ \t]{0,3}(`{3,}|~{3,})(.*)$', line.rstrip('\n'))
            if match:
                ticks, suffix = match.groups()
                if fence is None:
                    fence = ticks
                elif ticks[0] == fence[0] and len(ticks) >= len(fence) and not suffix.strip():
                    fence = None
                continue
            if fence is None:
                visible.append(line)
        raw = ''.join(visible)
        if MARKER not in raw:
            return result, []
        heads = list(re.finditer(r'^##[ \t]+(.+?)[ \t]*$', raw, re.M))
        sections = {}
        for i, head in enumerate(heads):
            name = head.group(1)
            if name in (labels['goal'], labels['next']):
                if name in sections:
                    raise ValueError('duplicate section')
                sections[name] = raw[head.end():heads[i+1].start() if i+1 < len(heads) else len(raw)]
        goal = sections.get(labels['goal'], '')
        markers = [line for line in goal.splitlines() if line.startswith(MARKER)]
        if raw.count(MARKER) != 1 or len(markers) != 1 or not markers[0].endswith(' -->'):
            raise ValueError('ambiguous publication marker')
        def unique_pairs(pairs):
            out = {}
            for k, v in pairs:
                if k in out:
                    raise ValueError('duplicate metadata')
                out[k] = v
            return out
        meta = json.loads(markers[0][len(MARKER):-4], object_pairs_hook=unique_pairs)
        if not isinstance(meta, dict) or set(meta) != {'verified_at', 'evidence'}:
            raise ValueError('invalid publication metadata')
        date = meta['verified_at']
        if date is not None:
            if not isinstance(date, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', date):
                raise ValueError('invalid date')
            if datetime.date.fromisoformat(date) > datetime.date.today():
                raise ValueError('future date')
        evidence = meta['evidence']
        if not isinstance(evidence, list) or len(evidence) > 8:
            raise ValueError('invalid evidence')
        evidence = [_short(link, 300) for link in evidence]
        if any(link is None for link in evidence):
            raise ValueError('empty evidence')
        lines = [line.strip() for line in goal.splitlines() if line.strip()]
        state = _short(lines[0], 500) if lines and not lines[0].startswith('<!--') else None
        next_items = re.findall(r'^[-*] \[ \] (.+)$', sections.get(labels['next'], ''), re.M)
        result.update(state=state, verified_at=date, evidence=evidence,
                      next=_short(next_items[0], 500) if next_items else None)
        return result, []
    except (ValueError, TypeError):
        return empty_status(), [{'code':'W_PROJECT_STATUS_INVALID', 'message':'public status format is invalid'}]


def read_summary(root, registry, config, options):
    unit = registry.unit(options['unit'])
    guard = PolicyGuard(root, registry)
    # Reuse exact ownership and lexical/realpath protection before any body read.
    guard.validate_path(unit.name, '.', force_high=bool(options.get('confirm_high')))
    if 'CONTEXT.md' not in unit.handoff_docs:
        raise PolicyBlocked('summary CONTEXT.md is not declared')
    bodies, warnings = guard.read_many(unit.name, ['CONTEXT.md'],
        confirm_high=options.get('confirm_high'), command='status show --summary')
    raw = bodies['CONTEXT.md']
    if isinstance(raw, RuntimeFailure):
        raise raw
    summary, parse_warnings = parse_summary(raw, config['handoff']['labels'])
    return dict(view='show', unit=unit.projection(), project_status=summary), warnings + parse_warnings, 0

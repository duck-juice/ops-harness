"""Metadata-only registry observations and deterministic E4 generation."""
import datetime
import json
import os
import stat
from pathlib import Path
import subprocess  # compatibility: existing isolated mocks patch this shared module
import unicodedata

from hub_observations import observe_git, observe_platform, GitObservation
from ops_runtime_core import RuntimeFailure, PolicyGuard, requires_confirmation, FixedHarnessOutput, hub_layout
from harness_layout import ARCHIVE_DOCS, PATH_KEYS, REPORT_HEADER
from harness_paths import GlobMatcher, canonical, case_insensitive_fs

HANDOFF_NAMES = ['AGENTS.md', 'CONTEXT.md', 'DECISIONS.md', 'README.md', 'SESSION_LOG.md']
DRIFT_ORDER = ['exists', 'git.repo', 'handoff_docs', 'platform', 'registration']


def git_state(path):
    result = observe_git(path)
    return (True, False, result.error) if result.error else result.legacy_tuple()


def _inside(path, prefix):
    return path == prefix or path.startswith(prefix + '/')


def _layout_directory(layout, rel):
    """Layout structure is never a registration candidate: root entries, reserved paths
    (with their ancestors and contents) and the containers of every layout path."""
    folded = canonical(rel)
    if folded in {canonical(name) for name in layout.root_entries()} or layout.is_reserved(rel):
        return True
    return any(_inside(canonical(layout.rel(key)), folded) for key in PATH_KEYS)


def collect(root, registry, config, *, discover=True):
    """No unit body reads, including unregistered/default-deny candidates."""
    root = Path(root)
    layout = hub_layout(root)
    observation = config['observe']
    platform_on = registry.source['meta'].get('observe_platform', False)
    platform = observe_platform(observation['platform_command'], observation['platform_timeout_seconds']) if platform_on else None
    incomplete = bool(platform and platform.error)
    missing = ['platform'] if incomplete else []
    rows, drift, notes, warnings = [], [], [], []
    guard = PolicyGuard(root, registry)
    for unit in registry.units:
        source = next(u for u in registry.source['units'] if u['name'] == unit.name)
        path = root / unit.primary_path
        exists = path.is_dir()
        high = requires_confirmation(registry.applied_sensitivity(unit.name))
        git = None
        if exists:
            try:
                with guard.pin_unit_directory(unit.name, force_high=True) as (canonical_path, directory_fd):
                    git = observe_git(canonical_path, timeout=observation['git_timeout_seconds'], high=high,
                        high_dirty=observation['high_dirty'], directory_fd=directory_fd,
                        before_run=lambda: guard.revalidate_unit_directory(unit.name, canonical_path, directory_fd, force_high=True))
            except RuntimeFailure:
                metadata = observe_git(path, high=True, high_dirty=False)
                git = GitObservation(metadata.repo, None, 'policy-blocked VCS observation')
        conventional = [n for n in HANDOFF_NAMES if not (n == 'AGENTS.md' and unit.instructions == 'external')]
        docs = [n for n in conventional if (path / n).is_file()] if exists else []
        row = dict(unit=unit, exists=exists, git=git, docs=docs, platform=None,
                   platform_error=platform.error if platform else None)
        if not exists:
            drift.append(dict(kind='exists', unit=unit.name, path=unit.primary_path,
                              declared=True, observed=False))
        else:
            if git.error:
                incomplete = True
                missing.append('git:' + unit.name)
            elif source.get('git', {}).get('repo') is not None and source['git']['repo'] != git.repo:
                drift.append(dict(kind='git.repo', unit=unit.name,
                                  declared=source['git']['repo'], observed=git.repo))
            declared = set(unit.handoff_docs)
            for filename in sorted(set(docs) - declared):
                drift.append(dict(kind='handoff_docs', unit=unit.name, path=filename, state='undeclared_present'))
            for filename in sorted(declared):
                if filename.rsplit('/', 1)[-1] in ARCHIVE_DOCS and not os.path.lexists(path / filename):
                    continue
                if (filename in conventional and filename not in docs) or (filename not in conventional and not (path / filename).is_file()):
                    drift.append(dict(kind='handoff_docs', unit=unit.name, path=filename, state='declared_missing'))
        if platform and not platform.error:
            actual = unit.name in platform.paths
            row['platform'] = actual
            expected = True
            if expected is not None and expected != actual:
                drift.append(dict(kind='platform', unit=unit.name, declared=expected, observed=actual))
        rows.append(row)

    if discover and platform and not platform.error:
        for name in sorted(platform.paths - {u.name for u in registry.units}):
            drift.append(dict(kind='platform', unit=None, declared=False, observed=name))
    meta = registry.source['meta']
    registered = {u.primary_path for u in registry.units}
    boundary = meta.get('scan_boundary')
    denied = set()
    if discover and boundary is None:
        notes.append('scan_boundary 없음: registration 관측 안 함')
    elif discover:
        candidates = set()
        for include in boundary['include']:
            if include == '*' or include.endswith('/*'):
                base = root if include == '*' else root / include[:-2]
                if not base.is_dir():
                    warnings.append(dict(code='W_INCLUDE_MISSING', message='include directory missing: ' + include))
                    continue
                candidates.update(p.relative_to(root).as_posix() for p in base.iterdir() if p.is_dir())
            elif (root / include).is_dir():
                candidates.add(include)
            else:
                warnings.append(dict(code='W_INCLUDE_MISSING', message='include directory missing: ' + include))
        default_matcher = GlobMatcher(meta['default_deny'], case_insensitive=case_insensitive_fs(root, layout.probe_name()))
        for rel in sorted(candidates):
            if default_matcher.matches(rel):
                denied.add(rel)
                continue
            if any(part.startswith('.') for part in Path(rel).parts):
                continue
            if _layout_directory(layout, rel):
                continue
            if any(_inside(rel, p) for p in boundary['exclude']):
                continue
            if any(_inside(rel, p) or _inside(p, rel) for p in registered):
                continue
            entry = dict(kind='registration', unit=None, path=rel, declared=False, observed=True)
            copies = sorted(u.name for u in registry.units if Path(u.primary_path).name == Path(rel).name)
            if copies:
                entry['copy_candidate_of'] = copies[0]
            drift.append(entry)
    allow = set(layout.root_entries())  # ROOT_FILES are part of the root entries
    allow.update(Path(p).parts[0] for p in registered)
    for pattern in meta['default_deny']:
        first = pattern.split('/')[0]
        if not any(c in first for c in '*?['):
            allow.add(first)
    allow.update(Path(p).parts[0] for p in config['policy']['pointers'])
    allow.update(config['scan']['root_allow'])
    stray = sorted(p.name for p in root.iterdir() if p.name not in allow)
    drift.sort(key=lambda d: (DRIFT_ORDER.index(d['kind']), d['unit'] or '', d.get('path', '')))
    data = dict(output=layout.output_rel('registry_report'), drift=drift, default_deny_dirs=sorted(denied),
                root_stray=stray, notes=notes, observation_incomplete=incomplete)
    return data, rows, warnings, sorted(set(missing))


def render(registry, data, rows, layout):
    def value(v):
        return 'unknown' if v is None else ('yes' if v else 'no')
    def cell(v):
        return str(v).replace('|', '\\|').replace('\n', ' ')
    out = [layout.report_header_prefix() + registry.revision + ' -->', '', '## Units', '']
    for lifecycle in registry.source['meta']['lifecycles']:
        members = [r for r in rows if r['unit'].lifecycle == lifecycle]
        if not members:
            continue
        out += ['### ' + lifecycle, '', '| name | kind | sensitivity | primary_path | repo | dirty | handoff | platform |', '|---|---|---|---|---|---|---|---|']
        for row in sorted(members, key=lambda r: unicodedata.normalize('NFC', r['unit'].name)):
            unit, git = row['unit'], row['git']
            repo = value(git.repo) if git else '-'
            dirty = ('-' if git.dirty is None and not git.error else value(git.dirty)) if git else '-'
            platform = value(row['platform']) if registry.source['meta'].get('observe_platform') else '-'
            out.append('| ' + ' | '.join(map(cell, [unit.name, unit.kind, unit.sensitivity, unit.primary_path, repo, dirty, ', '.join(row['docs']) or '-', platform])) + ' |')
        out.append('')
    out += ['## Drift', '']
    for d in data['drift']:
        state = d.get('state', str(d.get('declared')) + '→' + str(d.get('observed')))
        line = '- ' + ' | '.join(map(cell, [d['kind'], d['unit'] or '-', d.get('path', '-'), state]))
        if 'copy_candidate_of' in d:
            line += ' | copy_candidate_of=' + cell(d['copy_candidate_of'])
        out.append(line)
    if not data['drift']:
        out.append('- 없음')
    for title, key in [('기본 거부 영역', 'default_deny_dirs'), ('루트 이물', 'root_stray')]:
        out += ['', '## ' + title, ''] + ['- ' + cell(p) for p in data[key]]
        if not data[key]:
            out.append('- 없음')
    return ('\n'.join(out).rstrip() + '\n').encode('utf-8')


def require_generated_report(output):
    """A file already at the report path is replaced only when it is a report a scan wrote: its first bytes are
    the generated header. Anything else there (a hub document, a file someone keeps) fails the scan unwritten."""
    if output.before is None:
        return
    marker = REPORT_HEADER.encode('utf-8')
    fd = None
    try:
        fd = os.open(output.parts[-1], os.O_RDONLY | os.O_NOFOLLOW | getattr(os, 'O_NONBLOCK', 0), dir_fd=output.parent_fd)
        opened = os.fstat(fd)
        if not stat.S_ISREG(opened.st_mode) or (opened.st_dev, opened.st_ino) != (output.before.st_dev, output.before.st_ino):
            raise RuntimeFailure('registry report changed while it was checked')
        head = os.read(fd, len(marker))
    except OSError as exc:
        raise RuntimeFailure('registry report cannot be checked') from exc
    finally:
        if fd is not None:
            os.close(fd)
    if head != marker:
        raise RuntimeFailure('registry report path holds a file that is not a generated report')


def run(hub_root, registry, config, options):
    data, rows, warnings, missing = collect(hub_root, registry, config)
    payload = render(registry, data, rows, hub_layout(hub_root))
    hook = options.get('_before_write')  # direct Python DI only; no CLI/env activation
    if hook:
        hook()
    registry.assert_unchanged()
    with FixedHarnessOutput(hub_root, 'registry_report') as report_output:
        require_generated_report(report_output)
        if options.get('log'):
            with FixedHarnessOutput(hub_root, 'scan_log') as log_output:
                record = dict(ts=datetime.datetime.now().astimezone().isoformat(), exit=0,
                    registry_revision=registry.revision, observation_incomplete=data['observation_incomplete'], missing_observers=missing)
                registry.assert_unchanged()
                report_output.atomic(payload, before_replace=registry.assert_unchanged, mode=0o644)
                registry.assert_unchanged()
                log_output.append((json.dumps(record, ensure_ascii=False) + '\n').encode('utf-8'))
        else:
            report_output.atomic(payload, before_replace=registry.assert_unchanged, mode=0o644)
    return data, warnings, 0

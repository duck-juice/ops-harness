"""`ops link-skills`: the opening and closing skills, linked into a registered project's own folder.

An agent that reads skills from the folder it was opened in (Codex in a project that is its own git repository)
does not see the hub's skill folders, so a wrap-up there leaves no record. Only two links are made, under
<project>/.agents/skills, and one line in that repository's .git/info/exclude keeps them out of its commits.
No tracked file and nothing already there is touched. A ledger in the hub says what was made, so it can all be
taken back. No document of the project is opened.
"""
import sys
sys.dont_write_bytecode = True
import json  # noqa: E402
import os  # noqa: E402
import shlex  # noqa: E402
import stat  # noqa: E402
import subprocess  # noqa: E402
from pathlib import Path  # noqa: E402

import harness_layout  # noqa: E402
from harness_paths import GlobMatcher, case_insensitive_fs  # noqa: E402
from hub_observations import atomic_bytes, json_bytes  # noqa: E402
from ops_runtime_core import (FixedHarnessOutput, PolicyGuard, RuntimeFailure, read_harness_input_bytes,  # noqa: E402
                              hub_layout, read_regular_bytes, requires_confirmation, write_harness_output)

SKILLS = {'session-manager-opener': 'opener', 'session-manager-closer': 'closer'}
# Where Codex looks inside a folder: the same path as the hub's default, whatever the hub's own layout says.
FOLDER = harness_layout.default_values()['agents_skills_dir']
PARTS = tuple(FOLDER.split('/'))
# Matches the two link names and nothing shorter; used only while both are this tool's.
BOTH = 'session-manager-*er'
LEDGER = 'project_links'
MAX_BYTES = 4 * 1024 * 1024
GIT_SECONDS = 20
REMOVE_WITH = 'ops link-skills --all --remove --confirmed "<the user\'s words>"'


class Refused(Exception):
    """This project is left as it is; the message says why."""


def read_ledger(root):
    """{unit name: entry}. A damaged ledger is an error: what this tool made could no longer be told apart."""
    raw = read_harness_input_bytes(str(root), LEDGER, max_bytes=MAX_BYTES)
    if raw is None:
        return {}
    try:
        value = json.loads(raw.decode('utf-8'))
        projects = value['projects']
        if value['version'] != 1 or type(projects) is not dict:
            raise ValueError
        for entry in projects.values():
            if (type(entry['path']) is not str or type(entry['links']) is not dict
                    or not set(entry['links']) <= set(SKILLS) or type(entry['exclude']) is not list
                    or not set(entry['folders']) <= {PARTS[0], FOLDER}):
                raise ValueError
    except (UnicodeDecodeError, ValueError, KeyError, TypeError) as exc:
        raise RuntimeFailure('the project link ledger is damaged: project-links.json') from exc
    return projects


def _write_ledger(root, projects):
    write_harness_output(str(root), LEDGER, json_bytes(dict(version=1, projects=projects)))


# --- the project's repository -----------------------------------------------------------------------

def _git(folder, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
    env['GIT_NO_LAZY_FETCH'] = '1'  # a partial clone must not go to its remote, which can name a program
    # The repository is not ours: its configuration must not start a program (core.fsmonitor does on ls-files).
    try:
        return subprocess.run(['git', '-C', str(folder), '-c', 'core.fsmonitor=false', *args], env=env,
                              stdin=subprocess.DEVNULL, capture_output=True, timeout=GIT_SECONDS)
    except (OSError, subprocess.SubprocessError) as exc:
        raise Refused('git could not be run, so tracked files cannot be told apart') from exc


def _repository(real_root):
    """(top folder, info/exclude path) of the repository holding real_root; None when no folder has a .git."""
    if not any(os.path.lexists(folder / '.git') for folder in (real_root, *real_root.parents)):
        return None
    done = _git(real_root, 'rev-parse', '--show-toplevel', '--git-path', 'info/exclude')
    lines = done.stdout.decode('utf-8', 'surrogateescape').splitlines()
    if done.returncode or len(lines) != 2:
        raise Refused('git does not answer for this folder, so tracked files cannot be told apart')
    exclude = Path(lines[1]) if os.path.isabs(lines[1]) else real_root / lines[1]
    # git answers in the disk's own spelling, the registry may not: the folders are told apart as files.
    for folder in (real_root, *real_root.parents):
        if os.path.samefile(folder, lines[0]):
            return folder, Path(os.path.normpath(exclude))
    raise Refused('the repository of this folder does not hold it')


def _tracked(real_root, relative):
    done = _git(real_root, 'ls-files', '--error-unmatch', '--', relative)
    if done.returncode not in (0, 1):
        raise Refused('git cannot say whether a path is tracked')
    return done.returncode == 0


def _escape(text):
    return ''.join('\\' + c if c in '*?[\\' else c for c in text)


def _exclude_lines(repository, real_root, names):
    """The lines that keep this tool's links out of git, spelled from the top of the repository."""
    prefix = real_root.relative_to(repository[0]).as_posix()
    head = '/' + ('' if prefix == '.' else _escape(prefix) + '/') + FOLDER + '/'
    if len(names) == len(SKILLS):
        return [head + BOTH]
    return [head + name for name in sorted(names)]


def _exclude_bytes(path):
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise Refused('.git/info/exclude is not a plain file')
    return read_regular_bytes(path, MAX_BYTES) if path.exists() else b''


def _rewrite_exclude(path, drop, add):
    """Take out one copy of each line this tool added and add the ones that are not there; returns those added."""
    before = _exclude_bytes(path)
    lines = before.splitlines(True)
    for text in drop:
        for index, line in enumerate(lines):
            if line.rstrip(b'\r\n') == text.encode('utf-8', 'surrogateescape'):
                del lines[index]
                break
    present = {line.rstrip(b'\r\n') for line in lines}
    added = [text for text in add if text.encode('utf-8', 'surrogateescape') not in present]
    body = b''.join(lines)
    if added:
        if body and not body.endswith(b'\n'):
            body += b'\n'
        body += b''.join(text.encode('utf-8', 'surrogateescape') + b'\n' for text in added)
    if body != before:
        path.parent.mkdir(parents=True, exist_ok=True)

        def unchanged():
            if _exclude_bytes(path) != before:
                raise RuntimeFailure('.git/info/exclude changed during the write')
        atomic_bytes(path, body, unchanged)
    return added


# --- one project ------------------------------------------------------------------------------------

def _project_root(root, registry, name, primary):
    try:
        real = PolicyGuard(root, registry).validate_path(name, '.', force_high=True)
    except RuntimeFailure as exc:
        raise Refused('the project folder cannot be used: ' + str(exc)) from exc
    if not os.path.isdir(real):
        raise Refused('the project folder is missing: ' + primary)
    return real


def _check_folders(real_root):
    """The folders to be made, after refusing a linked or odd one: nothing is written through a link."""
    missing = []
    path = real_root
    for index, part in enumerate(PARTS):
        path = path / part
        try:
            mode = os.lstat(path).st_mode
        except FileNotFoundError:
            missing.append('/'.join(PARTS[:index + 1]))
            continue
        if not stat.S_ISDIR(mode):
            raise Refused('/'.join(PARTS[:index + 1]) + ' is a link or a file, and nothing is written through it')
    return missing


def _target(real_root, skill):
    return os.path.relpath(harness_layout.core_dir() / 'skills' / skill, real_root / FOLDER)


def _plan(real_root, entry, refused):
    """(links to make, links already right, [(name, why not)]) for one project."""
    repository = _repository(real_root)
    make, kept, skipped = {}, {}, []
    owned = (entry or {}).get('links', {})
    for name, skill in sorted(SKILLS.items()):
        path = real_root / FOLDER / name
        text = _target(real_root, skill)
        if refused(name):
            skipped.append((name, 'the registry refuses reading there, so nothing is put there'))
        elif repository is not None and _tracked(real_root, FOLDER + '/' + name):
            skipped.append((name, 'tracked by the repository'))
        elif not os.path.lexists(path):
            make[name] = text
        elif path.is_symlink() and os.readlink(path) == text:
            kept[name] = text  # reads as this tool would make it, so it is taken as its own
        elif path.is_symlink() and os.readlink(path) == owned.get(name):
            make[name] = text  # this tool's own link, out of date since (the hub or the project moved)
        else:
            skipped.append((name, 'something is already there'))
    return repository, make, kept, skipped


def is_high(registry, name):
    """True for a registered high unit: its folder is not named and no links are made in it."""
    return _registered(registry, name) is not None and requires_confirmation(registry.applied_sensitivity(name))


NOT_FOR_HIGH = 'not linked: a high project, whose documents the wrap-up tool refuses'


def _label(primary, name):
    return primary + '/' + FOLDER + '/' + name


def _link(root, registry, name, projects, dry_run):
    unit = registry.unit(name)
    primary = unit.primary_path
    done = dict(unit=name, skipped=[])
    created = 'would_create' if dry_run else 'created'
    excluded = 'would_add_exclude' if dry_run else 'added_exclude'
    done.update({created: [], 'kept': [], excluded: []})
    if is_high(registry, name):
        done['skipped'].append(dict(reason=NOT_FOR_HIGH))
        return done
    try:
        real_root = _project_root(root, registry, name, primary)
        folders = _check_folders(real_root)
        entry = projects.get(name)
        # A ledger folder that is no longer there was moved: the links are followed to where the registry has it.
        if entry is not None and entry['path'] != primary and os.path.isdir(Path(root) / entry['path']):
            raise Refused('the ledger made links at %s; remove them first' % entry['path'])
        denied = GlobMatcher(registry.effective_denies, case_insensitive_fs(root, hub_layout(root).probe_name()))
        repository, make, kept, skipped = _plan(real_root, entry, lambda link: denied.matches(_label(primary, link)))
        done['skipped'] = [dict(path=_label(primary, n), reason=why) for n, why in skipped]
        done['kept'] = [_label(primary, n) for n in kept]
        ours = dict(kept, **make)
        # Links found in place but not recorded: their exclude lines were written with them.
        adopted = bool(set(kept) - set((entry or {}).get('links', {})))
        old = (entry or {}).get('exclude', [])
        lines = _exclude_lines(repository, real_root, ours) if repository is not None and ours else []
        if dry_run:
            done[created] = [_label(primary, n) for n in sorted(make, reverse=True)]
            present = _exclude_bytes(repository[1]).decode('utf-8', 'surrogateescape').splitlines() if lines else []
            done[excluded] = [line for line in lines if line not in present]
            done['would_create_folders'] = [primary + '/' + folder for folder in folders] if make else []
            if done[excluded]:
                done['exclude_file'] = str(repository[1])
            return done
        if not ours:
            return done
        # Recorded before anything is made: an interrupted run can still be taken back.
        entry = dict(path=primary, links=ours, folders=sorted(set((entry or {}).get('folders', [])) | set(folders)),
                     exclude=sorted(set(old) | set(lines)))
        projects[name] = entry
        _write_ledger(root, projects)
        if repository is not None:
            keep = [line for line in old if line in lines]
            added = _rewrite_exclude(repository[1], [line for line in old if line not in lines], lines)
            done[excluded] = added
            # Only lines this tool wrote are its to take out again.
            entry['exclude'] = sorted(set(lines) if adopted else set(keep) | set(added))
            _write_ledger(root, projects)
        for folder in folders:
            os.mkdir(real_root / folder)
        for link, text in sorted(make.items(), reverse=True):
            path = real_root / FOLDER / link
            if path.is_symlink():
                os.unlink(path)
            os.symlink(text, path)
            done[created].append(_label(primary, link))
    except Refused as exc:
        done['skipped'].append(dict(path=primary, reason=str(exc)))
    except OSError as exc:
        done['skipped'].append(dict(path=primary, reason='could not be written: ' + (exc.strerror or 'error')))
    return done


def _registered(registry, name):
    return next((unit.primary_path for unit in registry.units if unit.name == name), None)


def _unrecorded(root, registry, name):
    """An entry for links that are in a project's folder and read as this tool would make them, though the ledger
    does not have them; None when there are none."""
    primary = _registered(registry, name)
    try:
        real_root = _project_root(root, registry, name, primary)
        _check_folders(real_root)
        repository = _repository(real_root)
        links = {}
        for link, skill in SKILLS.items():
            path = real_root / FOLDER / link
            if path.is_symlink() and os.readlink(path) == _target(real_root, skill):
                if repository is None or not _tracked(real_root, FOLDER + '/' + link):  # the repository's own stays
                    links[link] = os.readlink(path)
        if not links:
            return None
        lines = _exclude_lines(repository, real_root, links) if repository is not None else []
    except (Refused, OSError):
        return None
    return dict(path=primary, links=links, folders=[], exclude=lines)


def _unlink_at(real_root, label, entry, done, removed, dry_run):
    _check_folders(real_root)
    for link, text in sorted(entry['links'].items()):
        path = real_root / FOLDER / link
        if path.is_symlink() and os.readlink(path) in (text, _target(real_root, SKILLS[link])):
            if not dry_run:
                os.unlink(path)
            done[removed].append(_label(label, link))
        elif os.path.lexists(path):
            done['skipped'].append(dict(path=_label(label, link), reason='changed since it was made'))
    if not dry_run:
        for folder in sorted(entry['folders'], reverse=True):
            try:
                os.rmdir(real_root / folder)
            except OSError:  # not empty, or gone
                pass
    repository = _repository(real_root) if entry['exclude'] else None
    if repository is not None and not dry_run:
        _rewrite_exclude(repository[1], entry['exclude'], [])


def _unlink(root, registry, name, projects, entry, dry_run):
    primary, now = entry['path'], _registered(registry, name)
    removed = 'would_remove' if dry_run else 'removed'
    done = dict(unit=name, skipped=[])
    done.update({removed: [], 'exclude_lines': list(entry['exclude'])})
    try:
        places = []
        if os.path.isdir(Path(root) / primary):
            places.append((primary, (Path(root) / primary).resolve()))
        if now not in (None, primary):
            try:
                places.append((now, _project_root(root, registry, name, now)))
            except Refused:
                pass
        for label, real_root in places:
            _unlink_at(real_root, label, entry, done, removed, dry_run)
    except (Refused, OSError) as exc:
        done['skipped'].append(dict(path=primary, reason=str(exc)))
        return done  # kept in the ledger, to be tried again
    # Forgotten only once the folder the registry names was seen: links in a folder moved elsewhere stay recorded.
    if not any(now in (None, label) for label, _ in places):
        done['skipped'].append(dict(path=now or primary, reason='the project folder is not there; if it was moved, '
                                    'give its new place in the registry and run this again'))
    elif not dry_run and name in projects:
        del projects[name]
        _write_ledger(root, projects)
    return done


def _unnamed(name, done, removed):
    """A removal's answer for a high unit: what was taken back by link name, and no folder."""
    done[removed] = [os.path.basename(path) for path in done[removed]]
    done['exclude_lines'] = []
    done['skipped'] = [dict(path=name, reason=row['reason'] if '/' not in row['reason'] else 'could not be taken back')
                       for row in done['skipped']]
    return done


def problems(root, registry):
    """What differs from the ledger, one line each; reads only (ops doctor). A folder is named only for a unit
    known not to be high."""
    found = []
    for name, entry in sorted(read_ledger(root).items()):
        hidden = registry is None or is_high(registry, name)
        before = len(found)
        for link, text in sorted(entry['links'].items()):
            label = _label(entry['path'], link)
            path = os.path.join(str(root), label)
            if not os.path.lexists(path):
                found.append((name, 'missing ' + label))
            elif not os.path.exists(path):
                found.append((name, 'broken ' + label))
            elif not os.path.islink(path) or os.readlink(path) != text:
                found.append((name, label + ' was changed'))
        if hidden and len(found) > before:
            found[before:] = [(name, 'the links of %s differ from the ledger' % name)]
    return found


def show_with(name):
    return 'ops link-skills --project %s --dry-run' % shlex.quote(name)


def run(hub_root, registry, config, options):
    root = Path(hub_root)
    name, remove, dry_run = options.get('project'), options.get('remove'), bool(options.get('dry_run'))
    if name is not None and not remove:
        registry.unit(name)  # an unregistered name is refused before anything is read

    def work():
        projects = read_ledger(root)
        if remove:
            names = [name] if name is not None else sorted(set(projects) | {unit.name for unit in registry.units})
            found = [(n, projects.get(n) or _unrecorded(root, registry, n)) for n in names]
            removed = 'would_remove' if dry_run else 'removed'
            rows = [(n, _unlink(root, registry, n, projects, entry, dry_run)) for n, entry in found if entry]
            return [_unnamed(n, row, removed) if is_high(registry, n) else row for n, row in rows]
        names = [name] if name is not None else [unit.name for unit in registry.units]
        return [_link(root, registry, n, projects, dry_run) for n in names]

    if dry_run:
        rows = work()
    else:
        with FixedHarnessOutput(root, 'project_links_lock') as lock:
            with lock.held('another link-skills run holds the lock'):
                rows = work()
    data = dict(projects=rows)
    if not remove:
        data['remove_with'] = REMOVE_WITH
    return data, [], 0

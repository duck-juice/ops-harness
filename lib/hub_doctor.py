"""`ops doctor`: a read-only diagnosis of the hub. It writes nothing, starts no scan and never prints a document body.

Every item is {id, status, reason}; status is pass, warn, fail or not_run. One failed part does not hide the
others: an item that needs a broken part is not_run. bin/ops answers with the same shape before Python starts
when the layout, the executor or the core itself is unusable, so ITEMS must match the list there (tests/test_doctor.py compares).
"""
import sys
sys.dont_write_bytecode = True
import json  # noqa: E402
import os  # noqa: E402
import re  # noqa: E402
import stat  # noqa: E402
import subprocess  # noqa: E402

import entry_guard  # noqa: E402
import gen_deny  # noqa: E402
import gen_skill_links  # noqa: E402
import handoff_io  # noqa: E402
import harness_layout  # noqa: E402
import lessons  # noqa: E402
import project_links  # noqa: E402
import setup_state  # noqa: E402
from core_version import core_version  # noqa: E402
from harness_config import config_missing, load_config  # noqa: E402
from harness_verify import policy_content_results  # noqa: E402
from hub_init import (IMPORT_PROBE, PROBE_ANSWER, additions_notice_only, closing_line, has_closing_line, policy_additions,  # noqa: E402
                      render_policy)
from ops_runtime_core import (PolicyGuard, RuntimeFailure, document_limit, hub_layout, is_decisions, requires_confirmation, load_hub_registry, read_canonical_root_policy,  # noqa: E402
                              read_harness_input_bytes)

ITEMS = ('executor', 'layout', 'core', 'registry', 'config', 'policy', 'state', 'setup', 'projects', 'handoff', 'doc-size',
         'locks',
         'entry',
         'skill-links', 'deny-journal', 'deny-rules', 'settings', 'version')
PROBE_SECONDS = 10
CORE_SECONDS = 60
MAX_NAMES = 10
MAX_SETTINGS_BYTES = 4 * 1024 * 1024
MAX_REASON = 600
STATE_KEYS = ('state_dir', 'ledger_dir', 'logs_dir', 'backups_dir', 'policy_snapshot_dir', 'hub_handoff_dir',
              'projects_dir')
# The tools write into these; the last two only when a handoff document or a project is written.
WRITTEN_KEYS = STATE_KEYS[:5]


def _cause(exc):
    """One printable line about a failure: the message, and the schema's own reason when it is a plain ValueError.

    A YAML error quotes the file, so only its class name is shown.
    """
    text = str(exc) or type(exc).__name__
    cause = exc.__cause__
    if cause is not None:
        text += ': ' + (str(cause) if type(cause) is ValueError else type(cause).__name__)
    return text


def _executor(root, layout):
    line = entry_guard._read_executor_line(str(layout.path('executor')))
    program = line if os.path.isabs(line) else os.path.join(str(root), line)
    if not os.path.isfile(program) or not os.access(program, os.X_OK):
        return 'fail', 'the executor file names a program that cannot run; run init again'
    # From the root folder: python -c puts the current folder on the import path.
    done = subprocess.run([program, '-B', '-c', IMPORT_PROBE], cwd='/', stdin=subprocess.DEVNULL,
                          capture_output=True, timeout=PROBE_SECONDS)
    if done.returncode or not done.stdout.endswith(PROBE_ANSWER):
        return 'fail', 'the executor is not Python, is older than Python 3.9 or cannot import yaml; run init again'
    return 'pass', 'Python 3.9 or newer with every import the core needs'


def _core():
    done = subprocess.run([sys.executable, '-B', str(harness_layout.core_dir() / 'lib' / 'core_check.py')], cwd='/',
                          stdin=subprocess.DEVNULL, capture_output=True, timeout=CORE_SECONDS)
    try:
        found = json.loads(done.stdout.decode('utf-8').rstrip('\n').rsplit('\n', 1)[-1])
    except ValueError:
        found = None
    if done.returncode or type(found) is not list:
        return 'fail', 'the check of the core files did not finish, so the core cannot be trusted; restore the core files'
    if found:
        return 'fail', '; '.join(found) + '; restore the core files'
    return 'pass', 'every tool and module is there and loads'


def _shipped_policy():
    return (harness_layout.core_dir() / 'templates' / 'hub' / harness_layout.POLICY_FILE).read_text(encoding='utf-8')


def _additions(root, layout):
    """Sentences of the shipped policy the hub's does not have; none when either cannot be read."""
    try:
        text = read_canonical_root_policy(root)
        return [] if text is None else policy_additions(text, render_policy(_shipped_policy(), layout))
    except Exception:  # noqa: BLE001 - a notice; the policy item reports what is wrong with the file
        return []


def _policy(root, config, additions=()):
    text = read_canonical_root_policy(root)
    if text is None:
        return 'fail', harness_layout.POLICY_FILE + ' is missing from the hub root'
    result = policy_content_results(text, config)[0]
    if result['status'] != 'pass':
        return 'fail', result['reason']
    notice = ('; %d place(s) lack sentences of the shipped template (a notice, your own wording is fine): show each '
              'entry of data.policy_additions and add it word for word only on a yes' % len(additions)) if additions else ''
    if additions_notice_only(additions):
        notice = ('; %d place(s) lack sentences of the shipped template. The policy seems to be written in your own '
                  'words' % len(additions))
    if not has_closing_line(text):
        return 'warn', 'no line has the work recorded at the end without asking. Show this line to the user and, on a ' \
            'yes, add it word for word, dropping no sentence, under "## 인계 문서" in %s: %s%s' % (
                harness_layout.POLICY_FILE, closing_line(_shipped_policy()), notice)
    return 'pass', 'required tokens present' + notice


def _state(root, layout):
    missing, bad = [], []
    for key in STATE_KEYS:
        path = str(root)
        for part in layout.rel(key).split('/'):
            path = os.path.join(path, part)
            try:
                mode = os.lstat(path).st_mode
            except FileNotFoundError:
                missing.append(layout.rel(key))
                break
            if not stat.S_ISDIR(mode):
                bad.append(layout.rel(key))
                break
    if bad:
        return 'fail', 'not a real folder (a symlink or a file): ' + ', '.join(bad)
    if layout.rel('state_dir') in missing:
        return 'fail', 'missing: ' + ', '.join(missing) + '; run init again'
    # Asked, not tried: nothing is written.
    locked = [key for key in STATE_KEYS if layout.rel(key) not in missing
              and not os.access(str(layout.path(key)), os.W_OK | os.X_OK)]
    names = ', '.join(layout.rel(key) for key in locked)
    if any(key in WRITTEN_KEYS for key in locked):
        return 'fail', 'this user cannot write to: ' + names
    if missing:
        return 'warn', 'missing: ' + ', '.join(missing) + '; run init again'
    if locked:
        return 'warn', 'this user cannot write to: ' + names
    return 'pass', 'folders present and writable'


def _setup(root):
    try:
        record = setup_state.read_state(str(root))
    except setup_state.StateUnreadable as exc:
        return 'fail', '%s; ops setup --complete or --later writes it anew' % exc
    if record is None:
        return 'pass', 'no setup state; nothing is waiting'
    if record['state'] == 'pending':
        return 'warn', 'the first setup is not finished; open the setup skill'
    return 'pass', 'setup is done' if record['state'] == 'done' else 'setup was put off by the user'


def _names(names):
    """Registry names in quotes, the first few."""
    shown = ', '.join(json.dumps(name, ensure_ascii=False) for name in names[:MAX_NAMES])
    return shown + (' and %d more' % (len(names) - MAX_NAMES) if len(names) > MAX_NAMES else '')


def _projects(root, registry):
    lost = [unit.name for unit in registry.units if not os.path.isdir(os.path.join(str(root), unit.primary_path))]
    if lost:
        return 'warn', 'registered projects without a folder: ' + _names(lost)
    return 'pass', 'every registered project has its folder'


def _handoff(root, layout):
    lost = []
    for name in harness_layout.HUB_HANDOFF_DOCS:
        try:
            if stat.S_ISREG(os.lstat(root / layout.hub_doc_rel(name)).st_mode):
                continue
        except (FileNotFoundError, NotADirectoryError):
            pass
        lost.append(layout.hub_doc_rel(name))
    if lost:
        return 'warn', 'missing or not a plain file: ' + ', '.join(lost) + '; run init again for a missing one'
    return 'pass', 'the hub handoff documents are there'


def _document_size(root, layout, registry):
    """Handoff documents over 80% of the size the tools accept for each. Sizes only: no body is opened. Archives are
    left out: a full one is put aside under a number and the tools go on."""
    found = []  # (is a decisions document, label)

    def look(path, label):
        if re.search(r'[.-]archive[.-]', os.path.basename(label)):
            return
        try:
            info = os.stat(path)
        except OSError:
            return
        limit = document_limit(label)
        if stat.S_ISREG(info.st_mode) and info.st_size * 5 > limit * 4:
            found.append((is_decisions(label), '%s (%d%%)' % (label, info.st_size * 100 // limit)))

    for name in harness_layout.HUB_HANDOFF_DOCS:
        relative = layout.hub_doc_rel(name)
        look(str(root / relative), relative)
    if registry is not None:
        guard = PolicyGuard(root, registry)
        for unit in registry.units:
            if requires_confirmation(registry.applied_sensitivity(unit.name)):
                continue  # as ops context does without a confirmation: neither names nor sizes
            for document in unit.handoff_docs:
                try:
                    path = guard.validate_path(unit.name, document)
                except RuntimeFailure:  # denied or outside the unit: not looked at
                    continue
                look(str(path), unit.primary_path + '/' + document)
    if not found:
        return 'pass', 'every handoff document looked at is within 80% of its size limit'
    found.sort(key=lambda row: not row[0])
    shown = ', '.join(label for _, label in found[:MAX_NAMES])
    if len(found) > MAX_NAMES:
        shown += ' and %d more' % (len(found) - MAX_NAMES)
    # What it means comes first: a long reason is cut at the end.
    full = 'Once a decisions document is full no more decisions can be written (no tool moves them out); ' if found[0][0] else ''
    return 'warn', '%sdocuments over 80%% of their size limit: %s' % (full, shown)


def _locks(root, layout, registry):
    """Lock files that are still there. Only the file names are used: each is looked at, none is changed.

    A left one is taken over by the next run that needs it; the states a person has to act on are a warning.
    High units are skipped as in doc-size (no tool writes their documents).
    """
    locks = []  # (path, label)

    def look(path, label):
        lock = handoff_io.lock_path(path)
        if os.path.lexists(lock):
            locks.append((lock, os.path.join(os.path.dirname(label), lock.name)))

    for name in harness_layout.HUB_HANDOFF_DOCS + harness_layout.ARCHIVE_DOCS + (lessons.NAME,):
        look(root / layout.hub_doc_rel(name), layout.hub_doc_rel(name))
    if registry is not None:
        guard = PolicyGuard(root, registry)
        for unit in registry.units:
            if requires_confirmation(registry.applied_sensitivity(unit.name)):
                continue
            for document in unit.handoff_docs:
                try:
                    path = guard.validate_path(unit.name, document)
                except RuntimeFailure:
                    continue
                look(path, unit.primary_path + '/' + document)
                # The tools also lock the archive beside a record, registered or not.
                head, slash, last = document.rpartition('/')
                if last not in ('CONTEXT.md', 'SESSION_LOG.md'):
                    continue
                archive = head + slash + last[:-len('.md')] + '.archive.md'
                if archive not in unit.handoff_docs:
                    try:
                        path = guard.validate_path(unit.name, archive)
                    except RuntimeFailure:
                        continue
                    look(path, unit.primary_path + '/' + archive)
    deny = layout.output_rel('deny_lock')
    if os.path.lexists(root / deny):
        locks.append((root / deny, deny))
    stuck, left = [], []
    for lock, label in locks:
        state = handoff_io.lock_state(lock)
        if state == 'left':
            left.append(label)
        elif state not in ('none', 'held'):
            stuck.append('%s (%s)' % (label, handoff_io.LOCK_ADVICE[state]))
    if stuck:
        # The number comes first: a long reason is cut at the end.
        return 'warn', '%d lock file%s a person: %s' % (len(stuck), ' needs' if len(stuck) == 1 else 's need', '; '.join(stuck[:MAX_NAMES]))
    if left:
        return 'pass', ('%d left by a program that ended, and taken over by the next run that needs them: %s'
                        % (len(left), ', '.join(left[:MAX_NAMES])))
    return 'pass', 'no lock file needs a person'


def _deny_rules(root, registry, config):
    targets = config['deny_targets']
    unsupported = [t for t in targets if t['adapter'] not in gen_deny.SUPPORTED]
    supported = len(targets) - len(unsupported)
    wanted = [unit.name for unit in registry.units if unit.do_not_read]
    said = []  # what to do about it comes first: a long reason is cut at the end
    raw = read_harness_input_bytes(str(root), 'deny_ledger', max_bytes=MAX_SETTINGS_BYTES) if wanted else None
    if wanted and (raw is None or not json.loads(raw).get('targets')):
        how = 'run ops gen-deny' if supported else (
            'show the user what ops gen-deny --user-settings --dry-run would write and, on a yes, run it with '
            '--confirmed (or name a %sdeny_targets entry in the config)' % ('Claude Code ' if targets else ''))
        said.append('no deny rules %s for the agent, although these projects list paths that must not be read: %s; %s'
                    % ('were ever written' if raw is None else 'are written', _names(wanted), how))
    if unsupported:
        said.append('no deny rules can be made for these deny_targets (Codex is not supported; only Claude Code is), '
                    'so nothing there is blocked: ' + _names(['%s (%s)' % (t['runtime'], t['adapter'])
                                                              for t in unsupported]))
    if said:
        return 'warn', '. '.join(said)
    if not wanted:
        return 'pass', 'no project lists paths that must not be read'
    return 'pass', 'gen-deny has written rules; ops self-check compares them with the registry'


def _settings(root):
    """Claude Code skips a settings file it cannot parse, and the deny rules in it with it."""
    seen, bad = 0, []
    for name in harness_layout.CLAUDE_SETTINGS:
        path = root / name
        if not os.path.lexists(path):
            continue
        seen += 1
        try:
            if not path.is_file() or path.stat().st_size > MAX_SETTINGS_BYTES:
                raise ValueError
            if type(json.loads(path.read_bytes().decode('utf-8'))) is not dict:
                raise ValueError
        except (OSError, ValueError, RecursionError):
            bad.append(name)
    if bad:
        return 'fail', 'not a JSON object, so Claude Code does not use it: ' + ', '.join(bad)
    return 'pass', 'the Claude Code settings are valid JSON' if seen else 'no Claude Code settings in the hub root'


def _entry(root):
    link = root / harness_layout.ENTRY_NAME
    own = harness_layout.core_dir() / 'bin' / harness_layout.ENTRY_NAME
    if not os.path.lexists(link):
        return 'fail', 'the entry link ops is missing from the hub root; run init again'
    if not link.is_symlink() or not link.exists() or not os.path.samefile(link, own):
        return 'fail', 'ops in the hub root does not lead to this core'
    pointer, policy = root / harness_layout.POINTER_FILE, root / harness_layout.POLICY_FILE
    if not pointer.exists() or not policy.exists() or not os.path.samefile(pointer, policy):
        return 'warn', '%s does not lead to %s, so Claude Code may not read the hub policy' % (
            harness_layout.POINTER_FILE, harness_layout.POLICY_FILE)
    return 'pass', 'ops leads to this core and the policy pointer is in place'


def _skill_links(root, layout, registry):
    """The hub's own links and the ones made in project folders (ops link-skills): one item for both."""
    raw = read_harness_input_bytes(str(root), gen_skill_links.LEDGER_KIND)
    problems = gen_skill_links.link_problems(root, layout, gen_skill_links.parse_ledger(raw),
                                             gen_skill_links.parse_core_links_off(raw))
    said = ['; '.join(problems) + '; run gen-skill-links'] if problems else []
    found = project_links.problems(root, registry)
    if found:
        said.append('show what would be made with %s and, on a yes, make it again with --confirmed: %s' % (
            project_links.show_with(found[0][0]), '; '.join(line for _, line in found[:MAX_NAMES])))
    if said:
        return 'warn', '. '.join(said)
    linked = project_links.read_ledger(root)
    own = [u.name for u in registry.units if u.name not in linked and not project_links.is_high(registry, u.name)
           and os.path.lexists(os.path.join(str(root), u.primary_path, '.git'))] if registry is not None else []
    if own:
        return 'pass', ('links match the ledger; projects with their own git repository and no links (Codex opened '
                        'there records nothing; ops link-skills --dry-run shows what would be made): ' + _names(own))
    return 'pass', 'links match the ledger'


def _deny_journal(root, layout):
    if os.path.lexists(root / layout.output_rel('deny_pending')):
        return 'fail', ('an unfinished gen-deny run left its journal; running ops gen-deny again finishes it, or names the '
                        'settings file that was changed since and what to do')
    return 'pass', 'no unfinished gen-deny run'


def _version():
    version = core_version()
    return ('pass', version) if version else ('warn', 'the core has no readable VERSION file')


def _guarded(check, *args):
    try:
        status, reason = check(*args)
    except Exception as exc:  # noqa: BLE001 - one broken part must not hide the others
        status, reason = 'fail', _cause(exc)
    reason = ''.join(c if c.isprintable() else ' ' for c in str(reason))
    return status, reason if len(reason) <= MAX_REASON else reason[:MAX_REASON - 3] + '...'


def diagnose(root):
    """(data, exit code) for the hub root; never raises for a broken hub."""
    found = {}
    layout = config = registry = None

    def record(name, check, *args, needs=True):
        found[name] = _guarded(check, *args) if needs else ('not_run', 'needs a part that failed')

    def read_layout():
        nonlocal layout
        try:
            layout = harness_layout.load_layout(root)
        except harness_layout.LayoutError as exc:
            return 'fail', str(exc)
        hub_layout(root)
        return 'pass', 'defaults and .ops-layout' if layout.overridden else 'defaults'

    def read_registry():
        nonlocal registry
        if not layout.path('registry').is_file():
            return 'fail', 'no registry at %s; is this the hub root?' % layout.rel('registry')
        registry = load_hub_registry(root)
        return 'pass', '%d projects' % len(registry.units)

    def read_config():
        nonlocal config
        config = load_config(root)
        return 'pass', 'no config file; shared defaults' if config_missing(root) else 'config file is valid'

    record('layout', read_layout)
    ready = layout is not None
    record('executor', lambda: _executor(root, layout), needs=ready)
    record('core', _core)
    record('registry', read_registry, needs=ready)
    record('config', read_config, needs=ready)
    additions = _additions(root, layout) if layout is not None else []
    record('policy', lambda: _policy(root, config, additions), needs=config is not None)
    record('state', lambda: _state(root, layout), needs=ready)
    record('setup', lambda: _setup(root), needs=ready)
    record('projects', lambda: _projects(root, registry), needs=registry is not None)
    record('handoff', lambda: _handoff(root, layout), needs=ready)
    record('doc-size', lambda: _document_size(root, layout, registry), needs=ready)
    record('locks', lambda: _locks(root, layout, registry), needs=ready)
    record('entry', _entry, root)
    record('skill-links', lambda: _skill_links(root, layout, registry), needs=ready)
    record('deny-journal', lambda: _deny_journal(root, layout), needs=ready)
    record('deny-rules', lambda: _deny_rules(root, registry, config), needs=registry is not None and config is not None)
    record('settings', _settings, root)
    record('version', _version)
    results = [dict(id=name, status=found[name][0], reason=found[name][1]) for name in ITEMS]
    data = dict(results=results)
    if additions and not additions_notice_only(additions):
        data['policy_additions'] = additions
    return data, int(any(r['status'] == 'fail' for r in results))


def run(hub_root, registry, config, options):
    data, code = diagnose(harness_layout.Path(hub_root))
    return data, [], code



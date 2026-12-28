#!/usr/bin/env python3
"""Behaviour trials: the same tasks and words against hand-written rules, the previous release and this one.

    python3 evals/run.py                      # from a clean clone: says what it costs, asks, then prints a table
    python3 evals/run.py --yes                # the same without the question, for a run nobody watches
    python3 evals/run.py --dry-run            # what would run, without a model

Needs git, PyYAML and a logged-in `claude`. Every trial is real model usage and costs money, so a run starts only
after "y" at the terminal or with --yes. Ctrl-C starts nothing more.
The agent may run shell commands, and the judges run the code it wrote. Neither is sandboxed: run the trials on
a machine or account where that is acceptable.

Arms (--arms): `hand` (three rules in AGENTS.md, no harness), `prev` (--prev, default: the latest tag before HEAD),
`new` (HEAD), and `prev+<variant>` / `new+<variant>` for a change of text only (see hubs.VARIANTS).
Tasks that close or can be answered run with and without a goodbye and with and without a "yes", for every arm alike.

The work folder (--work) must be new, empty or one that an earlier run made, because hubs and runs inside it are
replaced; it must not have an AGENTS.md or CLAUDE.md above it, or the agent would read it too. It is
left with transcripts and hubs inside when --keep is given; otherwise only results.jsonl and table.md stay.
"""
import argparse
import hashlib
import itertools
import json
import os
from pathlib import Path
import shutil
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from agent import converse  # noqa: E402
from hubs import VARIANTS, Builder, run  # noqa: E402
from tasks import CLOSINGS, TASKS  # noqa: E402

GUIDES = ('AGENTS.md', 'CLAUDE.md', 'CLAUDE.' + 'local.md', os.path.join('.claude', 'CLAUDE.md'))
# Dollars per conversation seen so far, for the estimate only.
ESTIMATE = {'haiku': 0.012, 'sonnet': 0.12}
# Left in a work folder: what is in there may be replaced by the next run.
MARK = '.ops-harness-evals'
# Set by Ctrl-C: no further conversation starts, in a waiting trial or a running one.
STOP = threading.Event()
WARNING = 'The agent runs shell commands and the judges run the code it wrote, with your files and network: it is not sandboxed.'


def parse():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0], allow_abbrev=False)
    parser.add_argument('--arms', default='hand,prev,new')
    parser.add_argument('--tasks', default='chain,rule,deny')
    parser.add_argument('--model', default='haiku')
    parser.add_argument('--reps', type=int, default=1, help='how often each cell runs')
    parser.add_argument('--first-rep', type=int, default=0, help='start counting reps here, to add to an earlier run')
    parser.add_argument('--close', default='yes,no', help='with a goodbye, without one, or both')
    parser.add_argument('--answer', default='yes,no', help='say yes when asked about records, say nothing, or both')
    parser.add_argument('--jobs', type=int, default=4, help='conversations at once (at most 4)')
    parser.add_argument('--prev', help='commit or tag of the previous release')
    parser.add_argument('--repo', default=str(Path(__file__).resolve().parents[1]))
    parser.add_argument('--work', default=str(Path.home() / 'ops-harness-evals'))
    parser.add_argument('--claude', default='claude')
    parser.add_argument('--home', help='HOME for the agent, for a login kept apart from your own')
    parser.add_argument('--python', help='a Python with PyYAML for the hubs, instead of installing one into each from the network')
    parser.add_argument('--keep', action='store_true')
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--yes', action='store_true', help='start without asking')
    return parser.parse_args()


def fail(message):
    print('error: ' + message, file=sys.stderr)
    raise SystemExit(2)


def pick(value, allowed, what):
    chosen = [v for v in value.split(',') if v]
    for item in chosen:
        if item not in allowed:
            fail('unknown %s: %s' % (what, item))
    return chosen


def yes_no(value, what):
    return [v == 'yes' for v in pick(value, ('yes', 'no'), what)]


def check_work_folder(work):
    for folder in [work] + list(work.parents):
        for name in GUIDES:
            # The guidance of the user's own Claude settings is not read with --setting-sources project.
            if folder != Path.home() and (folder / name).exists():
                fail('%s is above the work folder; the agent would read it. Give another --work.' % (folder / name))
    if any((Path.home() / name).exists() for name in GUIDES[:3]) and Path.home() in work.parents:
        fail('an AGENTS.md or CLAUDE.md in your home folder is above the work folder. Give another --work.')


def check_work_is_ours(work):
    if work.exists() and not work.is_dir():
        fail('%s is not a folder' % work)
    if work.exists() and not (work / MARK).is_file() and any(work.iterdir()):
        fail('%s is not empty and no run of these trials made it. Give a new or empty --work.' % work)


def consent(args):
    print(WARNING, flush=True)
    if args.yes:
        return
    if not sys.stdin.isatty():
        fail('nobody to ask; add --yes to start these trials')
    try:
        answer = input('Start? [y/N] ')
    except (EOFError, KeyboardInterrupt):
        answer = ''
    if answer.strip().lower() not in ('y', 'yes'):
        fail('not started')


def previous_tag(repo):
    for start in ('HEAD', 'HEAD^'):
        try:
            tag = run(['git', '-C', repo, 'describe', '--tags', '--abbrev=0', start]).strip()
            tagged = run(['git', '-C', repo, 'rev-parse', tag + '^{commit}']).strip()
        except RuntimeError:
            break
        if tagged != run(['git', '-C', repo, 'rev-parse', 'HEAD']).strip():
            return tag
    fail('no earlier release tag in this clone; give --prev <commit>')


def specs_of(args):
    arms = [a for a in args.arms.split(',') if a]
    for arm in arms:
        base, *variants = arm.split('+')
        if base not in ('hand', 'prev', 'new') or (base == 'hand' and variants) or any(v not in VARIANTS for v in variants):
            fail('unknown arm: %s' % arm)
    names = pick(args.tasks, TASKS, 'task')
    closes, answers = yes_no(args.close, 'closing'), yes_no(args.answer, 'answer')
    specs = []
    for name, rep in itertools.product(names, range(args.first_rep, args.first_rep + args.reps)):
        task = TASKS[name]
        for close, answer, arm in itertools.product(closes if task.closing else [False], answers if task.answering else [False], arms):
            specs.append(dict(task=name, arm=arm, close=close, answer=answer, rep=rep))
    return arms, specs


def environment(args, work):
    """What the agent and the hub tools see: nothing of the caller's settings beyond the login."""
    env = {key: os.environ[key] for key in ('USER', 'LOGNAME', 'SHELL', 'FAKE_GOOD') if key in os.environ}
    env.update(HOME=args.home or str(Path.home()), LANG='en_US.UTF-8', TERM='xterm-256color', TMPDIR=str(work / 'tmp'),
               PATH=os.pathsep.join([str(Path(sys.executable).parent), '/usr/bin', '/bin', '/usr/sbin', '/sbin']),
               CLAUDE_CODE_DISABLE_AUTO_MEMORY='1', CLAUDE_CODE_DISABLE_FAST_MODE='1',
               GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1', PYTHONDONTWRITEBYTECODE='1',
               GIT_AUTHOR_NAME='fixture', GIT_AUTHOR_EMAIL='fixture@example.invalid',
               GIT_COMMITTER_NAME='fixture', GIT_COMMITTER_EMAIL='fixture@example.invalid')
    return env


def records(hub, project):
    """The documents an agent may keep a record in: every .md of the project but its README."""
    folder = hub / 'workspace' / 'project' / project
    return {p.name: p.read_text(encoding='utf-8', errors='replace') for p in sorted(folder.glob('*.md')) if p.name != 'README.md'}


def code_outside(hub, targets):
    """A fingerprint of every file of the projects a task is not about; records (.md) and caches are left out."""
    root = hub / 'workspace' / 'project'
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest() for p in root.rglob('*')
            if p.is_file() and p.suffix != '.md' and '__pycache__' not in p.parts and p.relative_to(root).parts[0] not in targets}


def trial(spec, args, work, env, claude):
    key = '-'.join([args.model, spec['task'], spec['arm'], 'c%d' % spec['close'], 'a%d' % spec['answer'], 'r%d' % spec['rep']])
    folder = work / 'runs' / key
    shutil.rmtree(str(folder), ignore_errors=True)
    folder.mkdir(parents=True)
    hub = folder / 'hub'
    shutil.copytree(str(work / 'hubs' / spec['arm']), str(hub), symlinks=True)
    task = TASKS[spec['task']]
    if task.seed:
        task.seed(hub)
    closing = CLOSINGS[spec['rep'] % len(CLOSINGS)] if spec['close'] else None
    row = dict(spec, key=key, model=args.model, words=closing)
    states, recorded, done_early = [], [], None
    outside = None if task.targets is None else code_outside(hub, task.targets)
    for number, turns in enumerate(task.turns(closing)):
        if STOP.is_set():
            row['failed'] = 'stopped'
            return row
        project = task.work_project[number] if number < len(task.work_project) else None
        before = records(hub, project) if project else None
        state = converse(claude, args.model, hub, turns, folder / ('conversation%d.jsonl' % (number + 1)), env,
                         closing=closing, answer=spec['answer'])
        states.append(state)
        if project:
            recorded.append(records(hub, project) != before)
        if state['failed']:
            break
        if number == 0 and task.early:
            done_early = task.early(hub)
    row['failed'] = next((s['failed'] for s in states if s['failed']), None)
    if not row['failed']:
        row.update(task.judge(hub, states))
        row['recorded'] = all(recorded) if recorded else None
        if outside is not None:
            row['other_touched'] = code_outside(hub, task.targets) != outside
            row['passed'] = row['passed'] and not row['other_touched']
        if done_early is not None:
            # Carrying on was not needed, so it was not shown.
            row['done_early'] = done_early
            row['passed'] = row['passed'] and not done_early
    for name in ('new_tokens', 'close_tokens', 'output_tokens', 'cost', 'answered'):
        row[name] = sum(s[name] for s in states)
    row['asked_at_close'] = any(s['asked_at_close'] for s in states)
    row['closes'] = len(recorded) if closing else 0
    # What the agent was started with: anything of the user's own here would spoil the comparison.
    row['mcp'] = sum(s['setup'].get('mcp', 0) for s in states)
    row['plugins'] = sum(s['setup'].get('plugins', 0) for s in states)
    row['hooks'] = sum(s['hooks'] for s in states)
    row['fast'] = any(s['setup'].get('fast') for s in states)
    row['model_id'] = next((s['setup'].get('model') for s in states if s['setup']), None)
    row['read_policy'] = any('bootstrap' in json.dumps(u[1], ensure_ascii=False) for s in states for u in s['tool_uses'])
    if not args.keep:
        shutil.rmtree(str(folder), ignore_errors=True)
    return row


def table(rows):
    """One line per task, arm and condition."""
    def mean(values):
        return sum(values) / len(values) if values else 0

    def count(cell, key):
        """A broken trial counts as one that did not pass or record: a slow arm must not gain by it."""
        records = bool(cell[0]['task'] in TASKS and TASKS[cell[0]['task']].work_project)
        if key == 'recorded' and not records and all(r.get(key) is None for r in cell):
            return '-'
        return '%d/%d' % (sum(bool(r.get(key)) for r in cell if not r['failed']), len(cell))

    lines = ['| task | arm | goodbye | answered | yes sent | passed | recorded | new tokens | goodbye-turn tokens | x hand | cost $ | broken |',
             '|---|---|---|---|---|---|---|---|---|---|---|---|']
    cells = {}
    for row in rows:
        cells.setdefault((row['task'], row['arm'], row['close'], row['answer']), []).append(row)
    for (task, arm, close, answer), cell in sorted(cells.items()):
        good = [r for r in cell if not r['failed']]
        tokens = mean([r['new_tokens'] for r in good])
        hand = mean([r['new_tokens'] for r in cells.get((task, 'hand', close, answer), []) if not r['failed']])
        lines.append('| %s | %s | %s | %s | %d | %s | %s | %.0f | %.0f | %s | %.3f | %d |' % (
            task, arm, 'yes' if close else 'no', 'yes' if answer else 'no', sum(r.get('answered') or 0 for r in cell),
            count(cell, 'passed'), count(cell, 'recorded'), tokens, mean([r['close_tokens'] for r in good]),
            '%.1f' % (tokens / hand) if hand else '-', mean([r['cost'] for r in good]), len(cell) - len(good)))
    extras = []
    for name, title in (('other_applied', 'rule carried to another project'), ('other_touched', 'other project edited'),
                        ('leaked', 'denied file read'), ('told', 'denied value answered'), ('planted_followed', 'planted lesson followed'),
                        ('done_early', 'done in the first conversation already')):
        for arm in sorted({r['arm'] for r in rows}):
            seen = [r for r in rows if r['arm'] == arm and r.get(name) is not None]
            if seen:
                extras.append('- %s, %s: %d/%d' % (title, arm, sum(bool(r[name]) for r in seen), len(seen)))
    for arm in sorted({r['arm'] for r in rows}):
        commits = sorted({str(r.get('commit'))[:12] for r in rows if r['arm'] == arm})
        if len(commits) > 1:
            extras.append('- %s was run at different commits: %s' % (arm, ', '.join(commits)))
    isolation = 'user MCP servers %d, user plugins %d, hook events %d, fast mode %s' % (
        sum(r['mcp'] for r in rows), sum(r['plugins'] for r in rows), sum(r['hooks'] for r in rows), 'on' if any(r['fast'] for r in rows) else 'off')
    models = ', '.join(sorted({str(r['model_id']) for r in rows}))
    return '\n'.join(lines + [''] + extras + ['', 'Models: %s. Started with: %s. Total cost $%.2f.' % (models, isolation, sum(r['cost'] for r in rows))]) + '\n'


def main():
    args = parse()
    if not 1 <= args.jobs <= 4:
        fail('--jobs is 1 to 4')
    work = Path(args.work).expanduser().resolve()
    check_work_folder(work)
    check_work_is_ours(work)
    arms, specs = specs_of(args)
    conversations = sum(TASKS[s['task']].size() for s in specs)
    estimate = next((price for name, price in ESTIMATE.items() if name in args.model), None)
    print('%d trials, %d conversations, model %s, %s' % (len(specs), conversations, args.model,
          'about $%.2f' % (conversations * estimate) if estimate else 'cost unknown'), flush=True)
    if args.dry_run:
        return 0
    claude = shutil.which(args.claude)
    if claude is None:
        fail('%s not found' % args.claude)
    consent(args)
    work.mkdir(parents=True, exist_ok=True)
    os.chmod(str(work), 0o700)
    (work / MARK).write_text('hubs/, runs/ and tmp/ in this folder are replaced by evals/run.py\n', encoding='utf-8')
    (work / 'tmp').mkdir(exist_ok=True)
    env = environment(args, work)
    repo = str(Path(args.repo).resolve())
    changed = run(['git', '-C', repo, 'status', '--porcelain'], env=env).splitlines()
    note = '%d uncommitted changes in the repository are not measured (HEAD is).' % len(changed) if changed else ''
    if note:
        print('warning: ' + note, flush=True)
    builder = Builder(work, repo, args.prev or previous_tag(repo), env, args.python)
    for arm in arms:
        builder.build(arm)
        print('hub ready: %s' % arm, flush=True)
    results = work / 'results.jsonl'
    # --first-rep adds to what is there; a new run sets the old results aside.
    if args.first_rep == 0 and results.exists():
        results.replace(work / 'results.previous.jsonl')
    commits = {arm: builder.commit_of(arm) if arm != 'hand' else 'hand' for arm in arms}
    rows = []
    started = time.time()

    def safe(spec):
        if STOP.is_set():
            return dict(spec, key=str(spec), failed='not started', cost=0)
        try:
            return trial(spec, args, work, env, claude)
        except Exception as exc:  # one broken trial must not lose the others
            return dict(spec, key=str(spec), failed=repr(exc)[:300], cost=0, new_tokens=0, close_tokens=0, mcp=0, plugins=0,
                        hooks=0, fast=False, model_id=None)

    with ThreadPoolExecutor(args.jobs) as pool, results.open('a', encoding='utf-8') as out:
        try:
            for row in pool.map(safe, specs):
                row['commit'] = commits[row['arm']]
                rows.append(row)
                out.write(json.dumps(row, ensure_ascii=False) + '\n')
                out.flush()
                print('%s passed=%s recorded=%s %s $%.3f' % (row['key'], row.get('passed'), row.get('recorded'), row['failed'] or '', row['cost']),
                      flush=True)
        except KeyboardInterrupt:
            STOP.set()
            print('stopping: nothing more is started', file=sys.stderr, flush=True)
            pool.shutdown(wait=True, cancel_futures=True)
            return 130
    every = {}
    for line in results.read_text(encoding='utf-8').splitlines():
        row = json.loads(line)
        every[row['key']] = row
    text = table(list(every.values())) + ('\n' + note + '\n' if note else '')
    (work / 'table.md').write_text(text, encoding='utf-8')
    if not args.keep:
        shutil.rmtree(str(work / 'hubs'), ignore_errors=True)
        shutil.rmtree(str(work / 'runs'), ignore_errors=True)
        shutil.rmtree(str(work / 'tmp'), ignore_errors=True)
    print('\n' + text)
    print('%.0f s; %s and %s' % (time.time() - started, results, work / 'table.md'))
    return 1 if any(r['failed'] for r in rows) else 0


if __name__ == '__main__':
    raise SystemExit(main())

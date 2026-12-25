#!/usr/bin/env python3
"""May this commit be released? Reads GitHub only; it tags and publishes nothing.

    release_gate.py check <commit> [--vm-record FILE] [--repo owner/name]
    release_gate.py record <commit> --isolated-vm --out FILE

A commit passes when, in the push run of the CI workflow for that very commit, every Linux test job and the leak
check succeeded, and macOS passed either there or in an isolated virtual machine (the record written by `record`,
run inside that machine). The jobs asked for come from the workflow file of the commit itself, so a job GitHub has
not reported yet counts as not passed.

Exit: 0 release, 1 blocked, 2 cannot tell.
"""
import argparse
import datetime
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import tempfile

WORKFLOW = '.github/workflows/ci.yml'
LAYOUTS = ['default', 'legacy']


class CannotTell(Exception):
    pass


def run(argv, **options):
    try:
        done = subprocess.run(argv, capture_output=True, stdin=subprocess.DEVNULL, **options)
    except (OSError, subprocess.SubprocessError) as exc:
        raise CannotTell('%s could not run: %s' % (argv[0], exc))
    if done.returncode:
        raise CannotTell('%s failed: %s' % (' '.join(argv[:3]), done.stderr.decode('utf-8', 'replace').strip()[:300]))
    return done.stdout


def git(root, *args):
    return run(['git', '-C', str(root)] + list(args))


def full_commit(root, name):
    return git(root, 'rev-parse', '--verify', name + '^{commit}').decode().strip()


def repository(root):
    url = git(root, 'remote', 'get-url', 'origin').decode().strip()
    found = re.search(r'github\.com[:/]([\w.-]+/[\w.-]+?)(?:\.git)?/?$', url)
    if not found:
        raise CannotTell('origin is not a GitHub repository; give --repo owner/name')
    return found.group(1)


def api(path):
    try:
        return json.loads(run(['gh', 'api', path], timeout=60))
    except ValueError:
        raise CannotTell('gh did not answer with JSON')


def required_jobs(root, commit):
    """(Linux job names, {macOS job name: its Python}, other job names) the workflow of this commit promises."""
    import yaml  # only `check` reads the workflow; `record` runs in a fresh machine that may lack it
    data = yaml.load(git(root, 'show', '%s:%s' % (commit, WORKFLOW)), Loader=yaml.BaseLoader)
    linux, mac, other = [], {}, []
    try:
        for key, job in data['jobs'].items():
            matrix = job.get('strategy', {}).get('matrix')
            if matrix is None:
                other.append(job.get('name', key))
                continue
            for target in matrix['target']:
                for layout in matrix['layout']:
                    name = 'test (%s, Python %s, %s)' % (target['os'], target['python'], layout)
                    if target['os'].startswith('macos'):
                        mac[name] = target['python']
                    else:
                        linux.append(name)
    except (KeyError, TypeError, AttributeError):
        raise CannotTell('the workflow of this commit has a form this tool does not know')
    if not linux or not mac or 'leak-check' not in other:
        raise CannotTell('the workflow of this commit lacks Linux, macOS or leak-check jobs')
    return linux, mac, other


def fewer_jobs_than_before(root, commit, count):
    """A warning when this commit asks for fewer jobs than the last tag before it, or None."""
    try:
        tag = git(root, 'describe', '--tags', '--abbrev=0', commit + '^').decode().strip()
    except CannotTell:
        return None  # no tag before this commit
    try:
        before = sum(len(jobs) for jobs in required_jobs(root, full_commit(root, tag)))
    except CannotTell:
        return 'WARN the jobs of %s cannot be read, so they are not compared' % tag
    return 'WARN %d jobs asked for, %s asked for %d' % (count, tag, before) if count < before else None


def github_results(repo, commit):
    """{job name: (conclusion, completed_at)} of the latest push run of the CI workflow for this commit.

    Jobs that share a name count as one that succeeded only when every one of them did."""
    runs = api('repos/%s/actions/runs?head_sha=%s&event=push&per_page=100' % (repo, commit))['workflow_runs']
    runs = [r for r in runs if r.get('path') == WORKFLOW and r.get('head_sha') == commit and r.get('event') == 'push']
    if not runs:
        return {}
    latest = max(runs, key=lambda r: r['id'])
    jobs = api('repos/%s/actions/runs/%d/jobs?filter=latest&per_page=100' % (repo, latest['id']))['jobs']
    results = {}
    for job in jobs:
        conclusion = job['conclusion'] or job['status']
        known = results.get(job['name'])
        if known is None or known[0] == 'success':
            results[job['name']] = (conclusion, job.get('completed_at'))
    return results


def minor(version):
    return str(version).split('.')[:2]


def vm_problem(path, commit, pythons):
    """(why this record does not show a macOS pass of the commit or None, the record when it does).

    pythons: the Python versions of the macOS jobs that did not pass on GitHub."""
    if path is None:
        return 'no VM record given', None
    try:
        value = json.loads(Path(path).read_text(encoding='utf-8'))
        checks = (('commit', value['commit'] == commit, 'is of another commit'),
                  ('passed', value['passed'] is True, 'says the tests failed'),
                  ('layouts', sorted(value['layouts']) == LAYOUTS, 'does not cover both layouts'),
                  ('system', value['system'] == 'Darwin', 'was not made on macOS'),
                  ('isolated_vm', value['isolated_vm'] is True, 'was not made in an isolated VM'),
                  ('python', all(minor(value['python']) == minor(wanted) for wanted in pythons),
                   'was made with Python %s, the macOS job uses %s' % (value['python'], ', '.join(sorted(set(pythons))))))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return 'VM record cannot be read (%s)' % type(exc).__name__, None
    problem = next(('VM record ' + why for _, good, why in checks if not good), None)
    return problem, None if problem else value


def described(record):
    """What a record says about itself, to be read by the person who releases."""
    try:
        counts = ', '.join('%d %s' % (record['tests'][layout], layout) for layout in LAYOUTS)
    except (KeyError, TypeError, ValueError):
        counts = 'unknown'
    return 'recorded %s, Python %s, tests %s' % (record.get('at', 'at an unknown time'), record['python'], counts)


def check(root, args):
    commit = full_commit(root, args.commit)
    repo = args.repo or repository(root)
    linux, mac, other = required_jobs(root, commit)
    results = github_results(repo, commit)
    warning = fewer_jobs_than_before(root, commit, len(linux) + len(mac) + len(other))
    if warning:
        print(warning)
    blocked = []
    for name in linux + other:
        conclusion = results.get(name, ('not reported', None))[0]
        if conclusion != 'success':
            blocked.append('%s: %s' % (name, conclusion))
    red = ['%s: %s' % (n, results.get(n, ('not reported', None))[0]) for n in mac if results.get(n, ('',))[0] != 'success']
    if not red:
        print('macOS: passed on GitHub')
    else:
        pythons = [python for name, python in mac.items() if results.get(name, ('',))[0] != 'success']
        problem, record_value = vm_problem(args.vm_record, commit, pythons)
        if problem is None:
            print('macOS: passed in the isolated VM (%s)' % described(record_value))
            for line in red:
                print('WARN GitHub %s' % line)
        else:
            blocked += red + [problem]
    for line in blocked:
        print('BLOCKED %s' % line)
    if blocked:
        return 1
    finished = sorted(r[1] for r in results.values() if r[1])
    print('PASS %s: release after %s' % (commit, finished[-1] if finished else 'now'))
    return 0


def run_suite(copy, env):
    """(passed, {layout: tests run}) of tests/run.sh, whose output is shown as it comes."""
    tests, layout = {}, None
    with subprocess.Popen(['./tests/run.sh'], cwd=str(copy), env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE) as suite:
        for raw in suite.stdout:
            sys.stdout.buffer.write(raw)
            sys.stdout.flush()
            text = raw.decode('utf-8', 'replace')
            started = re.match(r'== layout: (\w+)', text)
            counted = re.search(r'(\d+) tests in \d+ suites', text)
            if started:
                layout = started.group(1)
            elif counted and layout:
                tests.setdefault(layout, int(counted.group(1)))
    return suite.returncode == 0, tests


def record(root, args):
    """Run the whole suite on a clean copy of the commit and write what happened."""
    commit = full_commit(root, args.commit)
    python = os.environ.get('OPS_TEST_PYTHON', 'python3')
    version = run([python, '-c', 'import platform; print(platform.python_version())']).decode().strip()
    with tempfile.TemporaryDirectory(prefix='gate-') as directory:
        copy = Path(directory) / 'core'
        copy.mkdir()
        archive = git(root, 'archive', '--format=tar', commit)
        done = subprocess.run(['tar', '-x', '-C', str(copy)], input=archive, capture_output=True)
        if done.returncode:
            raise CannotTell('the commit could not be unpacked')
        env = dict(os.environ, OPS_TEST_LAYOUTS=' '.join(LAYOUTS), OPS_TEST_PYTHON=python)
        passed, tests = run_suite(copy, env)
    value = dict(commit=commit, system=platform.system(), python=version, layouts=LAYOUTS, passed=passed, tests=tests,
                 isolated_vm=args.isolated_vm,
                 at=datetime.datetime.now().astimezone().isoformat(timespec='seconds'))
    Path(args.out).write_text(json.dumps(value, indent=2) + '\n', encoding='utf-8')
    print('%s %s' % ('PASS' if passed else 'FAIL', args.out))
    return 0 if passed else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    commands = parser.add_subparsers(dest='command', required=True)
    one = commands.add_parser('check')
    one.add_argument('--repo')
    one.add_argument('--vm-record')
    two = commands.add_parser('record')
    two.add_argument('--out', required=True)
    two.add_argument('--isolated-vm', action='store_true', help='say that this machine is an isolated virtual machine')
    for command in (one, two):
        command.add_argument('commit')
        command.add_argument('--root', default=str(Path(__file__).resolve().parents[1]), help=argparse.SUPPRESS)
    args = parser.parse_args()
    try:
        return (check if args.command == 'check' else record)(Path(args.root), args)
    except CannotTell as exc:
        print('CANNOT TELL %s' % exc, file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())

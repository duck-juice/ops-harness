#!/usr/bin/env python3
"""Several programs at one lock, some of them killed while they hold it: never two inside, and no record is lost."""
import concurrent.futures
import json
import os
from pathlib import Path
import random
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from record_support import Base, RECORD, tag
from sm_support import child_env, ROOT, run, write_config

# Takes the lock again and again for some seconds. A marker file made inside with O_EXCL shows whether anybody else
# is inside. argv: lib, kind of lock, folder, seconds, how often (of 1000) it dies inside, seed.
_RACE = r'''
import errno, json, os, random, sys, time
from pathlib import Path
sys.dont_write_bytecode = True
lib, kind, folder, seconds, dying, seed = sys.argv[1:7]
sys.path.insert(0, lib)
import fcntl
import handoff_io
r, end, seen = random.Random(int(seed)), time.time() + float(seconds), dict(inside=0, busy=0, shared=0)
marker = folder + '/inside'
class Left(Exception): pass
def refuse(fd, how): raise OSError(errno.ENOTSUP, 'no kernel locks here')
if kind == 'file-without-kernel-locks': fcntl.flock = refuse
def inside():
    seen['inside'] += 1
    try:
        os.close(os.open(marker, os.O_CREAT | os.O_EXCL))
    except FileExistsError:
        seen['shared'] += 1
    else:
        time.sleep(r.uniform(0, .002)); os.unlink(marker)
    if r.randrange(1000) < int(dying):
        print(json.dumps(seen), flush=True); os._exit(9)
if kind == 'gen-deny':
    # Whatever lock gen-deny takes: its first read under the lock is where this program stands inside.
    import gen_deny, ops_runtime_core as core
    from harness_config import load_config
    registry, config = core.load_hub_registry(folder), dict(load_config(folder), deny_targets=[dict(runtime='claude-code', settings_path='settings.json', adapter='claude-read')])
    def first_read(*a, **k): inside(); raise Left
    gen_deny.read_harness_input_bytes = first_read
while time.time() < end:
    try:
        if kind == 'gen-deny':
            gen_deny.run(folder, registry, config, {})
        else:
            with handoff_io.file_lock(Path(folder) / 'DOC.md', 1): inside()
    except Left: pass
    except (handoff_io.LockTimeout if kind != 'gen-deny' else core.RuntimeFailure): seen['busy'] += 1
print(json.dumps(seen), flush=True)
'''

# Adds one line to a document under its lock, six times. The journal gets the line only after the document has it.
_ADD = r'''
import os, random, sys, time
from pathlib import Path
sys.dont_write_bytecode = True
sys.path.insert(0, sys.argv[1])
from handoff_io import atomic_write, file_lock
document, journal = Path(sys.argv[2]), open(sys.argv[2] + '.journal', 'a')
for number in range(6):
    with file_lock(document, 20):
        old = document.read_text() if document.exists() else ''
        time.sleep(random.uniform(0, .01))
        line = '%d-%d\n' % (os.getpid(), number)
        atomic_write(document, old + line)
        journal.write(line); journal.flush()
'''


class Race(unittest.TestCase):
    PROGRAMS = 5
    SECONDS = 3

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name).resolve()

    def tearDown(self):
        self.tmp.cleanup()

    def race(self, kind, folder, dying=0):
        """PROGRAMS at once; one that died is followed by a new one. Returns the counts of all of them."""
        end, seeds = time.time() + self.SECONDS, iter(range(10 ** 6))
        def line(_):
            total = dict(inside=0, busy=0, shared=0, died=0)
            while end - time.time() > 0.2:
                done = subprocess.run([sys.executable, '-B', '-c', _RACE, str(ROOT / 'lib'), kind, str(folder),
                                       str(end - time.time()), str(dying), str(next(seeds))],
                                      capture_output=True, text=True, timeout=120, env=child_env(folder))
                self.assertIn(done.returncode, (0, 9), done.stderr[-800:])
                for key, value in json.loads(done.stdout).items():
                    total[key] += value
                total['died'] += done.returncode == 9
            return total
        with concurrent.futures.ThreadPoolExecutor(self.PROGRAMS) as pool:
            totals = list(pool.map(line, range(self.PROGRAMS)))
        return {key: sum(total[key] for total in totals) for key in totals[0]}

    def test_never_two_inside(self):
        for kind in ('file', 'file-without-kernel-locks'):
            with self.subTest(kind):
                seen = self.race(kind, self.folder)
                self.assertGreater(seen['inside'], 20, seen)
                self.assertEqual(seen['shared'], 0, seen)
                self.assertEqual([p.name for p in self.folder.iterdir()], [])

    def test_never_two_inside_while_holders_die(self):
        seen = self.race('file', self.folder, dying=40)
        self.assertGreater(seen['died'], 0, seen)
        self.assertGreater(seen['inside'], 20, seen)
        self.assertEqual(seen['shared'], 0, seen)


class GenDenyRace(Base, Race):
    """The lock of gen-deny is not waited for: whoever finds it taken gives up and must leave it as it is."""
    setUp, tearDown = Base.setUp, Base.tearDown

    def test_never_two_inside(self):
        seen = self.race('gen-deny', self.root.resolve())
        self.assertGreater(seen['inside'], 20, seen)
        self.assertGreater(seen['busy'], 50, seen)
        self.assertEqual(seen['shared'], 0, seen)

    def test_never_two_inside_while_holders_die(self):
        seen = self.race('gen-deny', self.root.resolve(), dying=40)
        self.assertGreater(seen['died'], 0, seen)
        self.assertGreater(seen['inside'], 20, seen)
        self.assertEqual(seen['shared'], 0, seen)


class KilledAnywhere(unittest.TestCase):
    def test_no_line_is_lost_or_doubled_and_no_lock_stays(self):
        with tempfile.TemporaryDirectory() as folder:
            document = Path(folder).resolve() / 'DOC.md'
            r, live, killed, failed = random.Random(4), [], 0, []
            def start():
                return subprocess.Popen([sys.executable, '-B', '-c', _ADD, str(ROOT / 'lib'), str(document)],
                                        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
            def reap(process):
                _, err = process.communicate(timeout=60)
                if process.returncode not in (0, -signal.SIGKILL):
                    failed.append(err[-300:])
            end = time.time() + 8
            while time.time() < end:
                for process in [p for p in live if p.poll() is not None]:
                    live.remove(process)
                    reap(process)
                while len(live) < 4:
                    live.append(start())
                time.sleep(r.uniform(.02, .12))
                if r.random() < .6:
                    r.choice(live).kill()
                    killed += 1
            for process in live:
                reap(process)
            live.append(start())  # whatever the last one left behind, the next one gets through
            reap(live[-1])
            self.assertEqual((live[-1].returncode, failed), (0, []))
            self.assertGreater(killed, 3)
            lines = document.read_text().splitlines()
            journal = Path(str(document) + '.journal').read_text().splitlines()
            self.assertEqual(sorted(set(journal) - set(lines)), [])
            self.assertEqual(len(lines), len(set(lines)))
            self.assertEqual([p.name for p in document.parent.glob('.*.lock')], [])


class SessionsKilled(Base):
    def test_real_records_of_sessions_some_of_which_are_killed(self):
        write_config(self.root, 'handoff:\n  lock_timeout_seconds: 300\n')
        self.log.write_text('# SESSION LOG\n')
        r = random.Random(5)
        def close(number):
            process = subprocess.Popen([sys.executable, '-B', str(ROOT / 'bin/sm-logblock'), str(self.log), '--agent', 'claude'],
                                       stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
                                       env=child_env(self.root), start_new_session=True)
            process.stdin.write(RECORD % number)
            process.stdin.close()
            process.stdin = None
            if number % 3 == 1:
                try:
                    process.wait(timeout=r.uniform(.2, 1.5))
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
            _, err = process.communicate(timeout=400)
            return process.returncode, err
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            results = list(pool.map(close, range(18)))
        self.assertEqual([err for code, err in results if code not in (0, -signal.SIGKILL)], [])
        self.ok(run(self.root, 'sm-logblock', self.log, '--agent', 'claude', stdin=RECORD % 99))
        text = self.log.read_text()
        saved = [number for number, (code, _) in enumerate(results) if code == 0] + [99]
        self.assertEqual([text.count(tag(number)) for number in saved], [1] * len(saved))
        self.assertGreaterEqual(len(saved), 13)
        self.assertEqual([p.name for p in self.log.parent.glob('.*.lock')], [])


if __name__ == '__main__':
    unittest.main(verbosity=2)

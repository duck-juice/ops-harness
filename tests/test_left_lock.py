#!/usr/bin/env python3
"""Who may take over the lock file a killed program left, and what a lock that cannot be made leaves behind."""
import errno
import fcntl
import json
import os
from pathlib import Path
import select
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import lock_support  # noqa: E402  (its LIB is this core's lib/)
import layout_fixture  # noqa: E402,F401  (also puts lib/ on sys.path)
import handoff_io  # noqa: E402
from handoff_io import LOCK_ADVICE, LockTimeout, file_lock, lock_path, lock_state  # noqa: E402
from record_support import ARCHIVES, Base as Records, RECORD, tag  # noqa: E402
from sm_support import child_env, days_ago, LOG, ops, output_path, ROOT, run, write_config  # noqa: E402

HOST = socket.gethostname()
WAIT = 0.3


def ended_pid():
    child = subprocess.Popen([sys.executable, '-c', ''])
    child.wait()
    return child.pid


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name).resolve()
        self.path = self.folder / 'DOC.md'
        self.lock = self.folder / '.DOC.md.lock'

    def tearDown(self):
        self.tmp.cleanup()

    def owner(self, **fields):
        """What v0.3 wrote into a lock file, with fields changed or (None) left out."""
        value = dict(dict(pid=ended_pid(), host=HOST, ts='2031-03-30T00:00:00+00:00'), **fields)
        return json.dumps({k: v for k, v in value.items() if v is not None}) + '\n'

    def this_version(self, **fields):
        """What this version writes, taken from a lock it holds, with fields changed."""
        with file_lock(self.folder / 'OTHER.md', 1):
            value = json.loads((self.folder / '.OTHER.md.lock').read_text())
        value.update(fields)
        return json.dumps(value) + '\n'

    def leave(self, text, age=90):
        self.lock.write_bytes(text if isinstance(text, bytes) else text.encode())
        os.utime(self.lock, (time.time() - age,) * 2)

    def assert_taken_over(self):
        with file_lock(self.path, 2):
            self.assertEqual(json.loads(self.lock.read_text())['pid'], os.getpid())
        self.assertFalse(os.path.lexists(self.lock))

    def assert_left_alone(self, wait=WAIT):
        before = os.lstat(self.lock)
        body = self.lock.read_bytes() if self.lock.is_file() else None
        with self.assertRaises(LockTimeout) as caught:
            with file_lock(self.path, wait):
                self.fail('the body ran under a lock of somebody else')
        self.assertIn(str(self.lock), str(caught.exception))
        after = os.lstat(self.lock)
        self.assertEqual((after.st_ino, after.st_mtime_ns), (before.st_ino, before.st_mtime_ns))
        self.assertEqual(self.lock.read_bytes() if self.lock.is_file() else None, body)
        return str(caught.exception)


class TakenOver(Base):
    def test_program_of_this_computer_has_ended(self):
        for name, text in (('v0.3', self.owner()), ('this version', self.this_version(pid=ended_pid()))):
            with self.subTest(written_by=name):
                self.leave(text)
                self.assert_taken_over()

    def test_this_version_just_now(self):
        self.leave(self.this_version(pid=ended_pid()), age=0)
        self.assert_taken_over()

    def test_killed_between_making_and_filling_the_file(self):
        for name, text in (('empty', b''), ('zeros after a power cut', b'\0' * 90)):
            with self.subTest(name):
                self.leave(text, age=60)
                self.assert_taken_over()

    def test_number_of_the_ended_program_is_in_use_again(self):
        # Programs of this version hold a kernel lock while they live. Without one the number says nothing.
        self.leave(self.this_version(pid=os.getppid()))
        self.assert_taken_over()

    @unittest.skipUnless(sys.platform == 'darwin', 'a Mac takes its name from the network')
    def test_this_computer_got_another_name(self):
        with mock.patch.object(socket, 'gethostname', return_value='name-in-the-other-network'):
            text = self.this_version(pid=ended_pid())
        self.assertNotIn(HOST, text)
        self.leave(text)
        self.assert_taken_over()

    def test_shorter_name_than_the_one_before(self):
        self.leave(self.owner(note='x' * 500))
        with file_lock(self.path, 2):
            self.assertEqual(len(self.lock.read_text().splitlines()), 1)
            json.loads(self.lock.read_text())


class LeftAlone(Base):
    def test_program_is_running(self):
        for name, pid in (('this user', os.getpid()), ('another user', 1)):
            with self.subTest(name):
                self.leave(self.owner(pid=pid))
                self.assert_left_alone()

    def test_kernel_lock_is_held_whatever_the_number_says(self):
        self.leave(self.this_version(pid=ended_pid()))
        with lock_support.hold(self.lock):
            self.assert_left_alone()
        self.assert_taken_over()

    def test_another_computer_or_container(self):
        # Two computers can have the same name, and a container that of its host. The name alone does not make it ours.
        texts = [('v0.3', self.owner(host='elsewhere')), ('no computer named', self.owner(host=None)),
                 ('same name, another computer', self.this_version(pid=ended_pid(), computer='0123456789abcdef', kernel='0123456789abcdef'))]
        for name, text in texts:
            with self.subTest(name):
                self.leave(text)
                self.assertIn('delete', self.assert_left_alone())

    def test_just_made(self):
        # v0.3 wrote no more than its number and the name of the computer. In a sandbox with program numbers of its own
        # a running program looks from outside like one that has ended, and the other way round.
        for name, text, ages in (('empty', b'', (0, 3)), ('v0.3', self.owner(), (0, 1, 50))):
            for age in ages:
                with self.subTest(name, age=age):
                    self.leave(text, age)
                    self.assertIn('try again in a moment', self.assert_left_alone())

    def test_date_in_the_future(self):
        """The clock was set back since. By its date such a file stays new for hours or years, and nobody takes it over:
        a person is told to look, not to wait."""
        for name, text in (('empty', b''), ('v0.3', self.owner())):
            with self.subTest(name):
                self.leave(text, age=-3)  # the clocks of a network disk and of this computer
                self.assertIn('try again in a moment', self.assert_left_alone())
                self.leave(text, age=-3600)
                self.assertIn('delete that file', self.assert_left_alone())

    def test_old_by_its_date_but_the_owner_is_at_work(self):
        """The clock jumped or the computer slept while a v0.3 program that cannot be seen from here had the lock."""
        self.leave(self.owner(), age=3600)
        def finish():
            time.sleep(0.2)
            self.path.write_text('WRITTEN BY v0.3\n')
            self.lock.unlink()
        owner = threading.Thread(target=finish)
        owner.start()
        try:
            with file_lock(self.path, 5):
                self.assertTrue(self.path.exists())
        finally:
            owner.join()

    def test_not_a_lock_of_these_tools(self):
        pid = ended_pid()
        for text in ('{"pid": 12', 'FOREIGN', '[1]', '7', self.owner(pid=str(pid)), self.owner(pid=0), self.owner(pid=-pid),
                     self.owner(pid=10 ** 30), self.owner(pid=True), self.owner(pid=None), b'\xff\xfe'):
            with self.subTest(text=text):
                self.leave(text, age=60)
                self.assert_left_alone(0.1)

    def test_not_a_plain_file(self):
        target = self.folder / 'target'
        target.write_text(self.owner())
        for name, make in (('symlink', lambda: self.lock.symlink_to(target)), ('hard link', lambda: os.link(target, self.lock)),
                           ('fifo', lambda: os.mkfifo(self.lock)), ('folder', self.lock.mkdir)):
            with self.subTest(name):
                make()
                if name == 'folder' or name == 'fifo':
                    with self.assertRaises(LockTimeout):
                        with file_lock(self.path, 0.1):
                            self.fail('the body ran')
                    self.lock.rmdir() if name == 'folder' else self.lock.unlink()
                else:
                    self.assert_left_alone(0.1)
                    self.lock.unlink()


# Makes the lock file, then stands still before it takes the kernel lock until a line arrives on stdin.
_SLOW = r'''
import fcntl
from pathlib import Path
from handoff_io import file_lock
real, seen = fcntl.flock, []
def slow(fd, how):
    if not seen:
        seen.append(1); print('ready', flush=True); sys.stdin.readline()
    return real(fd, how)
fcntl.flock = slow
with file_lock(Path(sys.argv[1]), 20):
    print('inside', flush=True)
'''


class SameKernel(Base):
    """Containers and sandboxes of one Linux count programs and may name the computer each for itself, but their kernel
    is one, and it knows whether the owner still holds its kernel lock."""

    def leave_from(self, kernel, **fields):
        with mock.patch.object(handoff_io, '_kernel', return_value=kernel):
            text = self.this_version(**dict(dict(pid=os.getpid(), computer='another container'), **fields))
        self.leave(text, age=0)

    def here(self, kernel='one'):
        return mock.patch.object(handoff_io, '_kernel', return_value=kernel)

    def test_program_in_another_container_has_ended(self):
        self.leave_from('one')
        with self.here():
            self.assertEqual(lock_state(self.lock), 'left')
            self.assert_taken_over()

    def test_program_in_another_container_is_running(self):
        self.leave_from('one')
        with self.here(), lock_support.hold(self.lock):
            self.assertEqual(lock_state(self.lock), 'held')
            self.assertIn('try again in a moment', self.assert_left_alone())

    def test_another_kernel_or_none_that_is_known(self):
        for there, here in (('one', 'two'), ('one', None), (None, 'one'), (None, None)):
            with self.subTest(there=there, here=here):
                self.leave_from(there)
                with self.here(here):
                    self.assertEqual(lock_state(self.lock), 'elsewhere')
                    self.assert_left_alone(0.1)

    def test_owner_without_a_kernel_lock(self):
        self.leave_from('one', kernel_lock=False)
        with self.here():
            self.assertEqual(lock_state(self.lock), 'elsewhere')
        # Without kernel locks only the number is left, and that of another container says nothing: not "has ended".
        self.leave_from('one', pid=ended_pid())
        with self.here(), mock.patch.object(fcntl, 'flock', side_effect=OSError(errno.ENOTSUP, 'no')):
            self.assertEqual(lock_state(self.lock), 'unclear')

    @unittest.skipUnless(sys.platform.startswith('linux'), 'the number of a start of the kernel is Linux')
    def test_kernel_is_known_on_linux_and_not_written_out(self):
        text = self.this_version()
        self.assertEqual(len(json.loads(text)['kernel']), 16)
        self.assertNotIn(Path('/proc/sys/kernel/random/boot_id').read_text().strip(), text)
        # The same document reached through another mount: the kernel may keep the locks of the two apart.
        here, there = os.open(self.folder, os.O_RDONLY), os.open('/proc', os.O_RDONLY)
        self.addCleanup(os.close, here), self.addCleanup(os.close, there)
        self.assertNotEqual(handoff_io._kernel(here), handoff_io._kernel(there))


class StoodStill(Base):
    def test_maker_that_stood_still_does_not_join_the_one_who_took_its_file(self):
        # A computer that slept or a very slow disk: the file is empty for seconds although its maker lives.
        for done_already in (False, True):
            with self.subTest(taker_done_and_another_one_inside=done_already), lock_support.run_holding(_SLOW, self.path) as maker:
                os.utime(self.lock, (time.time() - 60,) * 2)
                if done_already:
                    with file_lock(self.path, 5):
                        pass
                with file_lock(self.path, 5):
                    maker.process.stdin.write('\n')
                    maker.process.stdin.flush()
                    time.sleep(0.5)
                    self.assertEqual(json.loads(self.lock.read_text())['pid'], os.getpid())
                    self.assertEqual(select.select([maker.process.stdout], [], [], 0)[0], [])  # not inside yet
                self.assertEqual(maker.process.stdout.readline().strip(), 'inside')
                self.assertEqual(maker.process.wait(timeout=lock_support.TIMEOUT), 0)
            self.assertFalse(self.lock.exists())


class DiskWithoutKernelLocks(Base):
    """Some network disks refuse flock: there a lock works as it did in v0.3, and nothing is taken over."""

    def refusing(self, code=errno.ENOTSUP):
        return mock.patch.object(fcntl, 'flock', side_effect=OSError(code, os.strerror(code)))

    def test_works_as_before(self):
        for code in (errno.ENOTSUP, errno.ENOLCK, errno.ENOSYS, errno.EINVAL, errno.EIO):
            with self.subTest(errno.errorcode[code]), self.refusing(code):
                with file_lock(self.path, 1):
                    owner = json.loads(self.lock.read_text())
                    self.assertEqual((owner['pid'], owner['host']), (os.getpid(), HOST))
                    with self.assertRaises(LockTimeout):
                        with file_lock(self.path, 0.1):
                            self.fail('two at once')
                self.assertFalse(self.lock.exists())

    def test_nothing_is_taken_over(self):
        for name, text in (('v0.3', self.owner()), ('this version', self.this_version(pid=ended_pid())), ('empty', b'')):
            with self.subTest(name), self.refusing():
                self.leave(text, age=60)
                self.assertIn('delete', self.assert_left_alone())

    def test_program_on_such_a_disk_is_not_robbed_by_one_that_can_lock(self):
        with self.refusing():
            holder = file_lock(self.path, 1)
            holder.__enter__()
        self.assert_left_alone()
        holder.__exit__(None, None, None)
        self.assertFalse(self.lock.exists())


class NothingLeftBehind(Base):
    """Whoever fails while locking removes the file it made or took over, and no other."""

    def test_failing_at_every_step(self):
        full = OSError(errno.ENOSPC, 'No space left on device')
        steps = {'writing its name': mock.patch('os.write', side_effect=full),
                 'flushing its name': mock.patch('os.fsync', side_effect=full),
                 'stopped while locking': mock.patch.object(fcntl, 'flock', side_effect=KeyboardInterrupt)}
        for name, broken in steps.items():
            for left in (None, self.this_version(pid=ended_pid())):
                if left and name == 'stopped while locking':
                    continue
                with self.subTest(name, took_over=bool(left)):
                    if left:
                        self.leave(left)
                    with broken, self.assertRaises((OSError, KeyboardInterrupt)):
                        with file_lock(self.path, 1):
                            self.fail('the body ran')
                    self.assertFalse(os.path.lexists(self.lock))
                    with file_lock(self.path, 1):
                        pass

    def test_refused_after_the_wait(self):
        for left in (None, self.this_version(pid=ended_pid())):
            with self.subTest(took_over=bool(left)):
                if left:
                    self.leave(left)
                calls = []
                def validate():
                    calls.append(1)
                    if len(calls) == 2:
                        raise ValueError('the registry changed')
                with self.assertRaises(ValueError):
                    with file_lock(self.path, 1, validate):
                        self.fail('the body ran')
                self.assertFalse(self.lock.exists())

    def test_whoever_gives_up_leaves_the_file_of_the_holder(self):
        with lock_support.run_holding(_HOLD, self.path):
            before = self.lock.read_bytes()
            for _ in range(20):
                with self.assertRaises(LockTimeout):
                    with file_lock(self.path, 0):
                        self.fail('two at once')
            self.assertEqual(self.lock.read_bytes(), before)
        self.assert_taken_over()  # the holder was killed

    def test_file_that_is_not_ours_any_more_stays(self):
        with file_lock(self.path, 1):
            self.lock.unlink()  # a person deleted it, and somebody else made a new one
            self.lock.write_text('SOMEBODY ELSE')
        self.assertEqual(self.lock.read_text(), 'SOMEBODY ELSE')


class State(Base):
    """lock_state tells what a lock file is, for a tool that only looks (ops doctor), and changes nothing."""

    def test_every_state(self):
        ended = self.this_version(pid=ended_pid())
        for expected, text, age in (('left', self.owner(), 90), ('held', self.owner(), 1), ('unclear', self.owner(), -3600),
                                    ('left', ended, 0), ('left', b'', 60), ('held', b'', 0), ('unclear', b'', -3600),
                                    ('held', self.owner(pid=os.getpid()), 0), ('unclear', self.owner(pid=os.getpid()), 3600),
                                    ('elsewhere', self.owner(host='elsewhere'), 0), ('unclear', 'FOREIGN', 0)):
            with self.subTest(expected, text=text):
                self.leave(text, age)
                before = (self.lock.read_bytes(), os.lstat(self.lock).st_mtime_ns)
                self.assertEqual(lock_state(self.lock), expected)
                self.assertEqual((self.lock.read_bytes(), os.lstat(self.lock).st_mtime_ns), before)
        self.leave(ended)
        with mock.patch.object(fcntl, 'flock', side_effect=OSError(errno.ENOTSUP, 'no')):
            self.assertEqual(lock_state(self.lock), 'stuck')
        with lock_support.hold(self.lock):
            self.assertEqual(lock_state(self.lock), 'held')
        self.lock.unlink()
        self.assertEqual(lock_state(self.lock), 'none')
        self.lock.symlink_to(self.path)
        self.assertEqual(lock_state(self.lock), 'unclear')
        self.assertEqual(lock_path(self.path), self.lock)
        # What a person is told exists for every state in which the next writer does not get through by itself.
        self.assertEqual(set(LOCK_ADVICE), {'held', 'stuck', 'elsewhere', 'unclear'})


class GenDeny(Records):
    """The lock of ops gen-deny, which is not waited for."""

    def setUp(self):
        super().setUp()
        write_config(self.root, 'deny_targets:\n  - {runtime: claude-code, settings_path: settings.json, adapter: claude-read}\n')
        self.lock = output_path(self.root, 'deny_lock')
        self.lock.parent.mkdir(parents=True, exist_ok=True)

    def error(self):
        done = ops(self.root, 'gen-deny')
        self.assertEqual(done.returncode, 70, done.stdout)
        return json.loads(done.stdout)['error']['message']

    def test_killed_run_does_not_stop_the_next_one(self):
        killed = subprocess.run([sys.executable, '-B', '-c', _KILLED_GEN_DENY, str(ROOT / 'lib'), str(self.root)],
                                capture_output=True, text=True, timeout=45, env=child_env(self.root))
        self.assertEqual(killed.returncode, 9, killed.stderr)
        self.assertTrue(self.lock.exists())
        done = ops(self.root, 'gen-deny')
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertFalse(self.lock.exists())

    def test_one_that_cannot_be_judged_is_named_and_left(self):
        # v0.3 wrote only a number, not on which computer.
        self.lock.write_text('{"pid": %d}\n' % ended_pid())
        message = self.error()
        self.assertIn('/'.join(self.lock.relative_to(self.root).parts), message)
        self.assertIn('delete that file', message)
        self.assertTrue(self.lock.exists())


_KILLED_GEN_DENY = r'''
import os, sys
sys.path.insert(0, sys.argv[1])
import gen_deny, ops_runtime_core as core
from harness_config import load_config
gen_deny.read_harness_input_bytes = lambda *a, **k: os._exit(9)
gen_deny.run(sys.argv[2], core.load_hub_registry(sys.argv[2]), load_config(sys.argv[2]), {})
'''


class Closing(Records):
    """The same through the tool a session closes with."""

    def test_left_lock_of_the_document_and_of_its_archive(self):
        self.declare(*ARCHIVES)
        write_config(self.root, 'handoff:\n  session_log_max_lines: 15\n  lock_timeout_seconds: 40\n')
        self.log.write_text(LOG + ''.join('\n---\n### %s 08:15 | codex\n\n**목표:** OLD-%d\n**요약:** old\n' % (days_ago(20 + n), n)
                                          for n in range(3)))
        archive = self.log.with_name('SESSION_LOG.archive.md')
        for path in (self.log, archive):
            lock_path(path).write_text(json.dumps(dict(pid=ended_pid(), host=HOST, ts='2031-03-30T00:00:00+00:00')))
            os.utime(lock_path(path), (time.time() - 90,) * 2)
        started = time.monotonic()
        result = self.ok(run(self.root, 'sm-logblock', self.log, '--agent', 'claude', stdin=RECORD % 1))
        self.assertLess(time.monotonic() - started, 40)  # not after a wait
        self.assertNotIn('old text stays', result.stderr)
        self.assertIn(tag(1), self.log.read_text())
        self.assertIn('OLD-2', archive.read_text())
        self.assertEqual([p.name for p in self.log.parent.glob('.*.lock')], [])

    def test_error_names_the_file_and_what_to_do(self):
        write_config(self.root, 'handoff:\n  lock_timeout_seconds: 1\n')
        lock = lock_path(self.log)
        lock.write_text(json.dumps(dict(pid=ended_pid(), host='CANARY-ELSEWHERE', ts='2031-03-30T00:00:00+00:00')))
        result = run(self.root, 'sm-logblock', self.log, '--agent', 'claude', stdin=RECORD % 1)
        self.assertEqual((result.returncode, result.stdout), (2, ''))
        for part in ('LockTimeout', str(lock), 'another computer', 'delete that file'):
            self.assertIn(part, result.stderr)
        self.assertNotIn('CANARY', result.stderr)  # what stands in the file is not passed on


_HOLD = r'''
from pathlib import Path
from handoff_io import file_lock
with file_lock(Path(sys.argv[1]), 5):
    print('ready', flush=True)
    sys.stdin.read()
'''


if __name__ == '__main__':
    unittest.main(verbosity=2)

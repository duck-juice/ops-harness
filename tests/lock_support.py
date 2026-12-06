"""Kernel (flock) locks held or probed from a separate process, for the lock tests of add-unit and setup.

flock belongs to an open file description: a second open in the same process would conflict with the first,
and a forked child would share it. Every hold and probe here is therefore its own Python process.
"""
import os
import signal
import subprocess
import sys
from pathlib import Path

sys.dont_write_bytecode = True
LIB = Path(__file__).resolve().parents[1] / 'lib'
READY = 'ready'
TIMEOUT = 30

# Takes the lock on argv[1] (created when absent), says ready, keeps it until stdin closes.
_HOLD = r'''
import fcntl, os, sys
fd = os.open(sys.argv[1], os.O_RDONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600)
fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
print('ready', flush=True)
sys.stdin.read()
'''
# Exit 0 when the lock on argv[1] can be taken at once, 3 when another holder has it. Never creates the file.
_PROBE = r'''
import fcntl, os, sys
fd = os.open(sys.argv[1], os.O_RDONLY | os.O_NOFOLLOW)
try:
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
except BlockingIOError:
    sys.exit(3)
'''


class Child:
    """A child process that holds a lock once it printed READY. release() lets it end; kill() sends SIGKILL."""

    def __init__(self, argv, env=None):
        self.process = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                        env=env, text=True)
        line = self.process.stdout.readline().strip()
        if line != READY:
            self.process.kill()
            _, err = self.process.communicate(timeout=TIMEOUT)
            raise AssertionError('lock holder did not start: %r %s' % (line, err[-500:]))

    def release(self):
        if self.process.poll() is None:
            self.process.stdin.close()
            self.process.wait(timeout=TIMEOUT)
        self._close()

    def kill(self):
        if self.process.poll() is None:
            os.kill(self.process.pid, signal.SIGKILL)
            self.process.wait(timeout=TIMEOUT)
        self._close()
        return self.process.returncode

    def _close(self):
        for stream in (self.process.stdin, self.process.stdout, self.process.stderr):
            if stream is not None and not stream.closed:
                stream.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.kill()


def hold(path):
    """A separate process holding the flock on path (the file is created when absent)."""
    return Child([sys.executable, '-B', '-c', _HOLD, str(path)])


def run_holding(script, *args, env=None):
    """A separate process running script (lib/ on sys.path) that prints READY while it holds a lock."""
    code = 'import sys\nsys.path.insert(0, %r)\n' % str(LIB) + script
    return Child([sys.executable, '-B', '-c', code] + [str(a) for a in args], env=env)


def is_free(path):
    """True when another process could take the lock on path right now (path must exist)."""
    done = subprocess.run([sys.executable, '-B', '-c', _PROBE, str(path)], capture_output=True, text=True,
                          timeout=TIMEOUT, check=False)
    if done.returncode not in (0, 3):
        raise AssertionError('lock probe failed: %s' % done.stderr[-500:])
    return done.returncode == 0

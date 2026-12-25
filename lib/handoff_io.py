"""R-8.5 file transactions. No policy decisions live in this module."""
import contextlib
import ctypes
import datetime
import errno
import fcntl
import hashlib
import json
import os
from pathlib import Path
import socket
import stat
import tempfile
import time


# A lock file is made with O_EXCL: while it is there, nobody else goes in. That is how every version locks. The program
# that made it holds a kernel lock (flock) on it as well, which the kernel drops when the program ends, killed or not.
# So the next one can tell a left file from a held one and take it over instead of waiting for a person to delete it.

# A lock file with nothing in it: its maker was killed before it wrote its name. Writing takes microseconds.
EMPTY_SECONDS = 5
# A lock of v0.3, which took no kernel lock and held a file for seconds. Its program number says nothing in a sandbox
# or a container that counts programs by itself under the same computer name: there a running one looks ended.
V03_SECONDS = 60
# In both cases only the date tells that nobody has the lock, and a date is wrong after the computer slept or its clock
# was set. So the file has to stay as it is for this long as well: an owner that lives goes on and removes it.
STILL_SECONDS = 0.5
# Clocks of a computer and of its network disk differ by less than this. A date further ahead was set back since.
CLOCK_SECONDS = 60
# These tools hold a lock for seconds. After this long a running program with the number of the owner may be another one.
LONG_SECONDS = 600


class LockTimeout(Exception):
    pass


def lock_path(path):
    path = Path(path)
    return path.with_name('.' + path.name + '.lock')


class _TimeSpec(ctypes.Structure):
    _fields_ = [('seconds', ctypes.c_long), ('nanoseconds', ctypes.c_long)]


def _computer():
    """Where a program number means this program: the computer and, on Linux, the container. Two computers can have the
    same name, and a Mac changes its name with the network, so the name counts only where there is nothing better."""
    parts = []
    try:
        number = ctypes.create_string_buffer(16)
        if ctypes.CDLL(None).gethostuuid(number, ctypes.byref(_TimeSpec(1, 0))) == 0:  # macOS
            parts.append(number.raw.hex())
    except (AttributeError, OSError):
        parts.append(socket.gethostname())
        for read in (lambda: Path('/etc/machine-id').read_text().strip(), lambda: os.readlink('/proc/self/ns/pid')):
            try:
                parts.append(read())
            except (OSError, ValueError):
                pass
    # The number of the machine itself does not go into the file.
    return hashlib.sha256('\n'.join(parts or [socket.gethostname()]).encode('utf-8', 'surrogateescape')).hexdigest()[:16]


def _kernel(fd):
    """Which kernel keeps the kernel lock of this file, None where that cannot be told. The containers and sandboxes of
    one Linux share it, though a program number of one means nothing in another. Two mounts of one folder may keep
    their locks apart, so the mount counts too. A Mac has one kernel and one way of counting programs."""
    try:
        start = Path('/proc/sys/kernel/random/boot_id').read_text().strip()
    except (OSError, ValueError):
        return None
    return hashlib.sha256(('%s\n%d' % (start, os.fstat(fd).st_dev)).encode()).hexdigest()[:16] if start else None


def _kernel_lock(fd):
    """True when taken, False when somebody holds it, None on a disk that has none."""
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError as exc:
        return False if exc.errno in (errno.EAGAIN, errno.EWOULDBLOCK, errno.EACCES) else None


def _running(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except (OSError, OverflowError):  # another user's, or no number a program can have
        return True
    return True


def _named(lock, fd, dir_fd):
    """Whether the open file is still the one at that name."""
    try:
        named = os.stat(str(lock), dir_fd=dir_fd, follow_symlinks=False)
    except FileNotFoundError:
        return False
    opened = os.fstat(fd)
    return (named.st_dev, named.st_ino) == (opened.st_dev, opened.st_ino)


def _too_new(age):
    """The state of a lock file that is not old enough to be a left one. When its date lies ahead, waiting until it is
    old may take years, so a person is asked to look."""
    return 'held' if age > -CLOCK_SECONDS else 'unclear'


def _judge(fd):
    """(state, whether the kernel lock on fd was taken) of an open lock file; the states are those of lock_state.

    The kernel lock is asked for only when the rest says that the owner is gone, so looking at a held lock never
    gets in the way of its owner.
    """
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        return 'unclear', False
    age = time.time() - info.st_mtime
    raw = os.pread(fd, 4096, 0)
    by_date = empty = not raw.strip(b'\0')  # zeros: what a power cut can leave of it
    ended = False
    if empty:
        if age < EMPTY_SECONDS:
            return _too_new(age), False
    else:
        try:
            owner = json.loads(raw.decode('utf-8'))
        except (ValueError, RecursionError):
            return 'unclear', False
        if type(owner) is not dict or type(owner.get('pid')) is not int or owner['pid'] <= 0 or type(owner.get('host')) is not str:
            return 'unclear', False
        # v0.3 wrote none of computer, kernel_lock and kernel.
        by_date, locked, kernel = 'computer' not in owner, owner.get('kernel_lock') is True, _kernel(fd)
        here = owner['host'] == socket.gethostname() if by_date else owner['computer'] == _computer()
        if not here and not (locked and kernel and owner.get('kernel') == kernel):
            return 'elsewhere', False
        ended = here and not _running(owner['pid'])
        # A program that took the kernel lock is judged by that alone: its number may be in use again, or be that of
        # another program in this container.
        if not ended and not locked:
            return 'unclear' if age > LONG_SECONDS else 'held', False
        if by_date and age < V03_SECONDS:
            return _too_new(age), False
    taken = _kernel_lock(fd)
    if taken is None:
        return 'stuck' if ended else 'unclear', False
    if taken and by_date:
        time.sleep(STILL_SECONDS)
    # What was judged is what is there now that nobody else can take it over.
    if not taken or os.pread(fd, 4096, 0) != raw:
        return 'held', taken
    return 'left', True


def _open_lock(lock, dir_fd):
    return os.open(str(lock), os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dir_fd)


def lock_state(lock, dir_fd=None):
    """What a lock file is, without changing it.

    none       there is no such file
    held       a running program has it
    left       its program has ended; the next one that needs the lock takes it over
    stuck      its program has ended, but this disk has no kernel locks, so a person has to delete it
    elsewhere  made on another computer or in another container: nobody here can tell
    unclear    it does not say whose it is, or cannot be opened
    """
    try:
        fd = _open_lock(lock, dir_fd)
    except FileNotFoundError:
        return 'none'
    except OSError:
        return 'unclear'
    try:
        return _judge(fd)[0]
    except OSError:
        return 'unclear'
    finally:
        os.close(fd)


LOCK_ADVICE = {
    'held': 'another session is writing; try again in a moment',
    'stuck': 'its session has ended, and this disk has no file locks to take it over with; delete that file',
    'elsewhere': 'made on another computer or in a container; if no session there is writing, delete that file',
    'unclear': 'it does not tell whose it is; if no session on any computer is writing, delete that file',
}


def lock_advice(lock, dir_fd=None):
    return LOCK_ADVICE.get(lock_state(lock, dir_fd), LOCK_ADVICE['held'])


class OwnedLock:
    """A lock file of this program. take() returns one, or None while somebody else has it."""

    def __init__(self, lock, dir_fd, fd):
        self.lock, self.dir_fd, self.fd, self.signed = lock, dir_fd, fd, False

    @classmethod
    def take(cls, lock, dir_fd=None):
        try:
            fd = os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_RDWR | os.O_NOFOLLOW, 0o600, dir_fd=dir_fd)
        except FileExistsError:
            return cls._take_over(lock, dir_fd)
        own, kernel = cls(lock, dir_fd, fd), None
        try:
            kernel = _kernel_lock(fd)
            # When this program stood still right here, another one may have taken the empty file for a left one: it
            # holds the kernel lock, or is done and has removed the file, or was killed and left its name in it.
            if kernel is False or not _named(lock, fd, dir_fd) or (kernel is None and os.fstat(fd).st_size):
                os.close(fd)
                return None
            own._sign(kernel)
        except BaseException:
            if kernel or not os.fstat(fd).st_size or own.signed:
                own.release()
            else:
                os.close(fd)
            raise
        return own

    @classmethod
    def _take_over(cls, lock, dir_fd):
        try:
            fd = _open_lock(lock, dir_fd)
        except OSError:
            return None
        try:
            # Still at its name: the owner may have finished and removed it while this looked at it.
            mine = _judge(fd)[0] == 'left' and _named(lock, fd, dir_fd)
        except OSError:
            mine = False
        except BaseException:
            os.close(fd)
            raise
        if not mine:
            os.close(fd)
            return None
        own = cls(lock, dir_fd, fd)
        try:
            own._sign(True)
        except BaseException:
            own.release()
            raise
        return own

    def _sign(self, kernel):
        payload = {'pid': os.getpid(), 'host': socket.gethostname(),
                   'ts': datetime.datetime.now().astimezone().isoformat(),
                   'computer': _computer(), 'kernel_lock': bool(kernel), 'kernel': _kernel(self.fd)}
        self.signed = True
        os.ftruncate(self.fd, 0)
        os.write(self.fd, (json.dumps(payload, ensure_ascii=False) + '\n').encode('utf-8'))
        os.fsync(self.fd)

    def release(self):
        """Remove the file, if it is still this one, before the kernel lock goes. A file that cannot be removed does
        not turn what was done under the lock into a failure: it is a left one, and the next program says so."""
        try:
            if _named(self.lock, self.fd, self.dir_fd):
                os.unlink(str(self.lock), dir_fd=self.dir_fd)
        except OSError:
            pass
        finally:
            os.close(self.fd)


@contextlib.contextmanager
def file_lock(path, timeout, validate=lambda: None):
    """The lock of one document, waited for at most timeout seconds. A lock that a killed program left is taken over."""
    lock = lock_path(path)
    deadline = time.monotonic() + timeout
    validate()  # Denied destinations must not even get a lock file.
    while True:
        own = OwnedLock.take(lock)
        if own is not None:
            break
        if time.monotonic() >= deadline:
            raise LockTimeout('%s: %s' % (lock, lock_advice(lock)))
        time.sleep(min(0.025, max(0, deadline - time.monotonic())))
    try:
        validate()  # Registry and path can have changed while waiting.
        yield
    finally:
        own.release()


@contextlib.contextmanager
def file_locks(paths, timeout, validate=lambda p: None):
    paths = sorted(set(map(Path, paths)), key=str)
    for path in paths:
        validate(path)
    deadline = time.monotonic() + timeout
    with contextlib.ExitStack() as stack:
        for path in paths:
            stack.enter_context(file_lock(path, max(0, deadline - time.monotonic()),
                                          lambda p=path: validate(p)))
        yield


def atomic_write(path, content, validate=lambda: None, mode=0o600):
    """Same-directory unique temp + fsync + replacement; never truncate source. mode is for a file that is new."""
    path = Path(path)
    validate()
    if path.is_symlink():
        raise ValueError('symlink write refused: ' + str(path))
    info = path.stat() if path.exists() else None
    if info and not stat.S_ISREG(info.st_mode):
        raise ValueError('non-regular write refused: ' + str(path))
    fd, tmp = tempfile.mkstemp(prefix='.' + path.name + '.', dir=str(path.parent))
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(tmp, stat.S_IMODE(info.st_mode) if info else mode)
        validate()
        os.replace(tmp, str(path))
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)

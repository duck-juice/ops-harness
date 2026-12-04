"""R-8.5 file transactions. No policy decisions live in this module."""
import contextlib
import datetime
import json
import os
from pathlib import Path
import socket
import stat
import tempfile
import time


class LockTimeout(Exception):
    pass


@contextlib.contextmanager
def file_lock(path, timeout, validate=lambda: None):
    """O_EXCL, bounded wait, remove only the inode this invocation acquired."""
    path = Path(path)
    lock = path.with_name('.' + path.name + '.lock')
    deadline = time.monotonic() + timeout
    validate()  # Denied destinations must not even get a lock file.
    while True:
        try:
            fd = os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            break
        except FileExistsError:
            if time.monotonic() >= deadline:
                raise LockTimeout('lock timeout: ' + str(lock))
            time.sleep(min(0.025, max(0, deadline - time.monotonic())))
    owned = os.fstat(fd)
    try:
        payload = {'pid': os.getpid(), 'host': socket.gethostname(),
                   'ts': datetime.datetime.now().astimezone().isoformat()}
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            stream.write(json.dumps(payload, ensure_ascii=False) + '\n')
            stream.flush()
            os.fsync(stream.fileno())
        validate()  # Registry and path can have changed while waiting.
        yield
    finally:
        try:
            current = lock.lstat()
            if (current.st_dev, current.st_ino) == (owned.st_dev, owned.st_ino):
                lock.unlink()
        except FileNotFoundError:
            pass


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


def atomic_write(path, content, validate=lambda: None):
    """Same-directory unique temp + fsync + replacement; never truncate source."""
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
        os.chmod(tmp, stat.S_IMODE(info.st_mode) if info else 0o600)
        validate()
        os.replace(tmp, str(path))
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)

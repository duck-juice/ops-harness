"""Entry guard for Python entrypoints (sm-*, gen-skill-links): re-run under the layout executor.

Call ensure_runtime(__file__) before importing any core module. Imports only the standard
library and harness_layout, so it works in an interpreter without PyYAML.
"""
import os
import stat
import sys

sys.dont_write_bytecode = True

from harness_layout import hub_root, load_layout  # noqa: E402

REEXEC_ENV = 'OPS_ENTRY_REEXEC'
FAILURE = 'E_INTERNAL executor or dependencies unavailable'
MAX_EXECUTOR_BYTES = 4096
# The same floor as hub_init.MIN_PYTHON and lib/find-python.sh: an older interpreter takes the re-exec rule too.
MIN_PYTHON = (3, 9)


class _Unavailable(Exception):
    pass


def _fail():
    try:
        sys.stderr.write(FAILURE + '\n')
        sys.stderr.flush()
    except Exception:
        pass
    raise SystemExit(70)


def _dependencies_ready():
    if sys.version_info < MIN_PYTHON:
        return False
    try:
        import yaml  # noqa: F401
    except Exception:
        return False
    return True


def _read_executor_line(path):
    """Same checks as find-python.sh: regular, no symlink (file or parent), one link, exactly one line, no CR."""
    try:
        info = os.lstat(path)
        if not stat.S_ISREG(info.st_mode) or os.path.islink(os.path.dirname(path)) or info.st_nlink != 1:
            raise _Unavailable()
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | getattr(os, 'O_NONBLOCK', 0))
        try:
            opened = os.fstat(fd)
            if (opened.st_dev, opened.st_ino) != (info.st_dev, info.st_ino) or not stat.S_ISREG(opened.st_mode):
                raise _Unavailable()
            data = os.read(fd, MAX_EXECUTOR_BYTES + 1)
        finally:
            os.close(fd)
    except OSError as exc:
        raise _Unavailable() from exc
    if len(data) > MAX_EXECUTOR_BYTES:
        raise _Unavailable()
    if data.endswith(b'\n'):
        data = data[:-1]
    if not data or b'\n' in data or b'\r' in data or b'\x00' in data:
        raise _Unavailable()
    return os.fsdecode(data)


def _executor(script):
    # OPS_HUB_ROOT wins; otherwise the hub is the parent of the script's real core (<core>/bin/<name>).
    layout = load_layout(hub_root(entrypoint=script))
    line = _read_executor_line(str(layout.path('executor')))
    program = line if os.path.isabs(line) else os.path.join(str(layout.root), line)
    if not os.path.isfile(program) or not os.access(program, os.X_OK):
        raise _Unavailable()
    return program


def ensure_runtime(script_path, argv=None):
    """Return when the interpreter is new enough and PyYAML imports; otherwise exec the layout executor once, or
    exit 70 with one line."""
    if _dependencies_ready():
        # Children started from here get their own single re-exec allowance.
        os.environ.pop(REEXEC_ENV, None)
        return
    if os.environ.get(REEXEC_ENV) == '1':
        _fail()
    try:
        # realpath, not abspath: a ".." behind a linked skill folder has to go up from where the link leads.
        script = os.path.realpath(str(script_path))
        arguments = [str(a) for a in (sys.argv[1:] if argv is None else argv)]
        program = _executor(script)
        os.environ[REEXEC_ENV] = '1'
        sys.stdout.flush()
        sys.stderr.flush()
        os.execv(program, [program, '-B', script] + arguments)
    except Exception:
        os.environ.pop(REEXEC_ENV, None)
    _fail()

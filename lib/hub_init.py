"""One-line install: build a hub around this core (bin/init). Standard library only; no PyYAML needed.

The state files are written here with descriptor-anchored, no-follow operations of the same kind as
FixedHarnessOutput, because ops_runtime_core needs PyYAML and PyYAML is what this command installs.
Every path comes from harness_layout; nothing here spells a directory name of the default layout.
Rerunning is safe: what exists is kept (never overwritten) and reported as skipped.
"""
import datetime
import json
import os
import re
import secrets
import shutil
import shlex
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True

import handoff_templates  # noqa: E402
import harness_layout  # noqa: E402
import setup_format  # noqa: E402
from harness_layout import ENTRY_NAME, OVERRIDE_NAME, POLICY_FILE, LayoutError  # noqa: E402
from harness_paths import STRIP_CWD_FROM_SYS_PATH, canonical  # noqa: E402

MIN_PYTHON = (3, 9)
PROBE_FAILED = '%%s 이 Python %d.%d 이상이 아니거나 yaml, hashlib, json, fcntl 을 불러오지 못합니다' % MIN_PYTHON
VENV_NAME = 'venv'
# The same check as lib/find-python.sh: the current folder off sys.path, the version floor, then the imports (exit 1
# when either fails). The answer at the end is computed, so a program that is not Python (/usr/bin/true) cannot give it.
IMPORT_PROBE = (STRIP_CWD_FROM_SYS_PATH
                + 'sys.version_info >= (%d, %d) or sys.exit(1); import yaml, hashlib, json, fcntl; '
                'sys.stdout.write("ops-%%d" %% sys.version_info[0])' % MIN_PYTHON)
PROBE_ANSWER = b'ops-3'
CLAUDE_POINTER = 'CLAUDE.md'
REGISTRY_TEMPLATE = 'registry.init.yaml'
HANDOFF_NAMES = ('CONTEXT.md', 'DECISIONS.md', 'SESSION_LOG.md')
SETUP_NOTE = 'created by init'
SETUP_SKILL = 'setup'
SETUP_SKILL_LINK = 'session-manager-' + SETUP_SKILL
# Layout paths the hub policy template spells with their default values (render_policy).
POLICY_PATH_KEYS = ('hub_handoff_dir', 'agents_skills_dir')
TOOL_PATH = re.compile(r'\./core/bin/([a-z0-9-]+)')
STATE_SPLIT_KEYS = ('ledger_dir', 'logs_dir', 'backups_dir', 'policy_snapshot_dir')
# Files that usually hold secret values, denied wherever they sit in the hub. Samples (.env.example and the like)
# hold names only and stay readable; a hub adds its own patterns to the registry when it needs more.
SECRET_FILE_DENY = ('**/.env', '**/.env.local', '**/.env.*.local', '**/.env.production', '**/*.pem', '**/*.p12')
MAX_TEMPLATE_BYTES = 256 * 1024
MAX_STATE_BYTES = 4096
PROBE_TIMEOUT = 60
CHECK_TIMEOUT = 180
VENV_TIMEOUT = 300
PIP_TIMEOUT = 900
USAGE = '사용법: init [--executor <python 경로>] [--dry-run] [--json]\n'
# The policy line that has the work recorded at the end without asking (added in 0.3.1). A hub keeps its own policy,
# so init and doctor show the line instead of writing it. The same rule said in other words counts: one line that
# speaks of ending the work, of recording and of not asking.
CLOSING_SAID = tuple(re.compile(pattern, re.IGNORECASE) for pattern in (
    r'마치|마칠|마무리|여기까지|끝|닫|\bdone\b|wrap|clos',
    r'기록|남긴|남겨|남기|적는|적어|record|write',
    r'(?:묻지|물어\s*보?지|확인(?:을)?\s*받지)\s*(?:않|말)|without asking|(?:do not|don\'t) ask'))
# A line that turns the rule around. Only recording is looked at: the shipped line says itself not to write names.
CLOSING_DENIED = re.compile(r'(?:기록(?:을|를)?\s*(?:하지|남기지)|남기지)\s*(?:않|말)|'
                            r'(?:기록하면|남기면|기록해서는?|남겨서는?)\s*안|'
                            r'(?:never|do not|don\'t)\s+(?:record|write)\b[^.]*without asking', re.IGNORECASE)
CLOSING_MISSING = ('%s 에 마치자는 말에 묻지 않고 기록하는 줄이 없습니다. 정책은 바꾸지 않았습니다. 사용자에게 이 줄을 보여 주고 '
                   '승인받으면 「## 인계 문서」 절에 한 문장도 빼지 말고 그대로 더하십시오: %s')
NEXT_SETUP = '이 폴더에서 에이전트를 여십시오. 세팅 세션이 시작됩니다.'
NEXT_PLAIN = '이 폴더에서 에이전트를 여십시오.'
NEXT_SKILL_MISSING = ('이 폴더에서 에이전트를 여십시오. 다만 세팅 스킬 링크가 없거나 다른 곳을 가리켜, 경고의 경로를 '
                      '고치기 전에는 세팅 세션이 열리지 않습니다. 고친 뒤 init 을 다시 실행하면 확인합니다.')
PLACEMENT_ERROR = ('오류: init 은 코어가 허브 루트 바로 아래에 있는 배치만 지원합니다.\n'
                   '  허브 루트(OPS_HUB_ROOT): %s\n  코어의 부모 폴더: %s\n'
                   '이 배치에서는 에이전트가 OPS_HUB_ROOT 없이 허브를 찾지 못합니다. 아무것도 만들지 않았습니다.\n'
                   '대안: 코어를 허브 폴더 바로 아래로 옮기고 OPS_HUB_ROOT 없이 다시 실행하거나, '
                   'README 의 수동 설치 절차를 따르십시오.\n')
VENV_FIX_HINT = ('%s 폴더를 다른 이름으로 옮기거나 지우고 다시 실행하면 새로 만듭니다. 이미 PyYAML 이 설치된 Python 이 있으면 '
                 '`init --executor <python 경로>` 로 주십시오.')
# Run by the executor: the rendered registry through the standard loader with the layout's reserved paths,
# then the layout-derived values read back. Exit 3 when they differ from what init meant to write.
REGISTRY_PROBE = r'''
import json, os, sys, tempfile
sys.dont_write_bytecode = True
sys.path.insert(0, sys.argv[1])
from pathlib import Path
import harness_layout
from ops_runtime_core import StrictRegistryLoader
layout = harness_layout.load_layout(Path(sys.argv[2]))
expected = json.loads(sys.argv[3])
raw = sys.stdin.buffer.read()
with tempfile.TemporaryDirectory() as folder:
    path = os.path.join(folder, 'registry.yaml')
    with open(path, 'wb') as stream:
        stream.write(raw)
    try:
        meta = StrictRegistryLoader(path, reserved=layout.reserved_paths()).load().source['meta']
    except Exception as exc:
        sys.stderr.write('%s: %s' % (type(exc).__name__, exc) + chr(10))
        raise SystemExit(1)
found = {'default_deny': meta.get('default_deny'), 'include': meta.get('scan_boundary', {}).get('include')}
if found != expected:
    sys.stderr.write('layout values read back differently' + chr(10))
    raise SystemExit(3)
'''
ENTRY_FOREIGN = ('허브 루트의 %s 가 이 코어의 진입점으로 가는 링크가 아니어서 바꾸지 않았습니다. 정책은 에이전트에게 '
                 '허브 루트의 ./ops 를 부르게 하므로, 이대로 에이전트를 열면 다른 프로그램이 실행됩니다.')
ENTRY_FIX = ('허브 루트의 %s 를 다른 곳으로 옮기거나 지운 뒤 다시 실행하십시오. init 이 그 자리에 코어의 bin/%s 로 가는 '
             '상대 심링크를 만듭니다.')
# Run by the executor: the default handoff labels and the hub's own (handoff.labels of the configuration).
LABELS_PROBE = r'''
import json, sys
sys.dont_write_bytecode = True
sys.path.insert(0, sys.argv[1])
import harness_config
labels = harness_config.load_config(sys.argv[2])['handoff']['labels']
sys.stdout.write(json.dumps({'defaults': harness_config.default_labels(), 'labels': labels}))
'''
LABELS_UNREAD = ('설정(%s)의 handoff.labels 를 읽지 못해 허브 인계 문서를 기본 제목으로 만들었습니다. 설정을 고친 뒤 '
                 '제목이 다르면 인계 문서의 제목을 설정과 맞추십시오.')
NEXT_DRY = '--dry-run 이므로 아무것도 만들지 않았습니다. 같은 명령에서 --dry-run 을 빼고 실행하십시오.'
RETRY_HINT = '원인을 고친 뒤 다시 실행하면 이어서 진행합니다.'
# Only for a failed install step: that is the step that needs the network.
INSTALL_HINT = ('다시 실행하면 이어서 진행합니다. 네트워크 없이 진행하려면 PyYAML 이 설치된 Python 을 '
                '`init --executor <python 경로>` 로 주십시오.')
VENV_BUILD_HINT = ('Python 의 venv 모듈이나 ensurepip 가 없을 때 이렇게 됩니다. 배포판의 venv 패키지(예: python3-venv)를 '
                   '설치한 뒤 다시 실행하거나, PyYAML 이 설치된 Python 을 `init --executor <python 경로>` 로 주십시오.')
EXECUTOR_BAD_HINT = ('그 파일을 고치거나 지우고 다시 실행하십시오. `init --executor <새 Python 경로>` 로 다시 실행하면 '
                     '실행기 파일을 그 경로로 바꿉니다.')
HALF_VENV = 'PyYAML 도 pip 도 없는 venv'
VENV_NO_PYTHON = 'bin/python 이 없거나 끊어진 링크인 venv'
VENV_NOT_RUNNING = 'Python 이 실행되지 않는 venv'
VENV_OLD_PYTHON = 'Python %d.%d 미만으로 만든 venv' % MIN_PYTHON
VENV_MARK = 'pyvenv.cfg'
VENV_ASIDE = '%s, %s 로 옮겨 둠'
VENV_ASIDE_PREVIEW = '%s, %s 로 옮길 것'
MAX_ASIDE = 99
VENV_PROBE_MARK = 'ops-init-venv-probe'
VENV_PROBE_CODE = (STRIP_CWD_FROM_SYS_PATH + 'import json; sys.stdout.write("\\n%s %%d %%d %%s\\n" %% '
                   '(sys.version_info[0], sys.version_info[1], json.dumps(sys.prefix)))' % VENV_PROBE_MARK)
VENV_PROBE_STUCK = 'venv 의 Python 확인이 시간 안에 끝나지 않아 기존 venv 는 그대로 두었습니다: %s'
VENV_PROBE_STUCK_HINT = '잠시 뒤 다시 실행하십시오. 계속되면 그 Python 이 멈추는 원인을 확인하십시오.'
MAX_PREVIOUS_CHARS = 200
LAYOUT_ERROR = '허브 배치를 정하지 못했습니다. OPS_HUB_ROOT 와 .ops-layout 을 확인하십시오.'
PLACEMENT_SHORT = ('init 은 코어가 허브 루트 바로 아래에 있는 배치만 지원합니다(허브 루트: %s, 코어의 부모 폴더: %s). '
                   '아무것도 만들지 않았습니다.')
PLACEMENT_NEXT = ('코어를 허브 폴더 바로 아래로 옮기고 OPS_HUB_ROOT 없이 다시 실행하거나, '
                  'README 의 수동 설치 절차를 따르십시오.')
CHECKS = (
    ('ops bootstrap --json', ('bootstrap', '--json')),
    ('ops self-check', ('self-check',)),
    ('ops verify --env-contract', ('verify', '--env-contract')),
)


class InitError(Exception):
    """A step failed; message is Korean and user facing, hint says how to continue."""

    def __init__(self, message, hint=None):
        Exception.__init__(self, message)
        self.message = message
        self.hint = hint


class InstallFailure(Exception):
    """Raised by a venv or install step; step is 'venv' or 'install', detail is a short tail of the output."""

    def __init__(self, step, detail=''):
        Exception.__init__(self, '%s: %s' % (step, detail))
        self.step = step
        self.detail = detail


def _tail(text, lines=3):
    rows = [row.strip() for row in (text or '').splitlines() if row.strip()]
    errors = [row for row in rows if row.startswith('ERROR')]
    rows = errors or rows
    return ' / '.join(rows[-lines:])[:400]


def venv_probe_answer(stdout):
    """('<major> <minor>', sys.prefix) from VENV_PROBE_CODE's output, or None when it holds no answer.

    The answer is the last marked line. A startup hook of that environment may print lines of its own, and the
    prefix is a JSON string, so a hub path with a line break in it still fits one line.
    """
    answer = None
    for line in stdout.split('\n'):
        found = re.fullmatch(re.escape(VENV_PROBE_MARK) + r' ([0-9]+) ([0-9]+) (".*")', line.rstrip('\r'))
        if found:
            try:
                where = json.loads(found.group(3))
            except ValueError:
                continue
            if type(where) is str:
                answer = (found.group(1) + ' ' + found.group(2), where)
    return answer


def _child_env(root=None):
    env = dict(os.environ)
    env['PYTHONDONTWRITEBYTECODE'] = '1'
    env.pop('OPS_ENTRY_REEXEC', None)
    if root is not None:
        env['OPS_HUB_ROOT'] = str(root)
    return env


def _run_in_empty_folder(argv, **kwargs):
    """subprocess.run with a private empty folder as the working directory. `python -m` puts the working directory
    first on sys.path, and the ensurepip step of a venv starts its own `python -c` without isolation, so a pip.py,
    venv.py, json.py or hashlib.py in the folder init was started from would run as part of init. Paths in argv are
    made absolute first, because the child no longer starts where init did."""
    argv = list(argv)
    if os.sep in argv[0]:
        argv[0] = os.path.abspath(argv[0])
    with tempfile.TemporaryDirectory(prefix='ops-init-') as folder:
        return subprocess.run(argv, cwd=folder, **kwargs)


def _probe(argv, answer=b''):
    """'ok', 'fail' or 'timeout' for one probe run of an interpreter whose output must end with answer."""
    try:
        done = _run_in_empty_folder(argv, env=_child_env(), stdin=subprocess.DEVNULL, capture_output=True,
                                    timeout=PROBE_TIMEOUT, check=False)
    except subprocess.TimeoutExpired:
        return 'timeout'
    except (OSError, subprocess.SubprocessError):
        return 'fail'
    return 'ok' if done.returncode == 0 and done.stdout.endswith(answer) else 'fail'


def import_probe(python):
    """Whether the interpreter is new enough and can import everything the core needs: 'ok', 'fail', 'timeout'."""
    return _probe([str(python), '-c', IMPORT_PROBE], PROBE_ANSWER)


def pip_probe(python):
    """Whether the interpreter can run pip (a venv whose ensurepip step never ran has none): 'ok', 'fail', 'timeout'."""
    return _probe([str(python), '-B', '-m', 'pip', '--version'])


def python_works(python):
    """True when the interpreter is new enough and can import everything the core needs."""
    return import_probe(python) == 'ok'


def pip_available(python):
    """True when the interpreter can run pip."""
    return pip_probe(python) == 'ok'


def make_venv(path):
    """Default venv step: create a virtual environment at path with the running interpreter."""
    if not sys.executable:
        raise InstallFailure('venv', 'no running interpreter')
    try:
        done = _run_in_empty_folder([sys.executable, '-B', '-m', 'venv', os.path.abspath(str(path))], env=_child_env(),
                                    stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=VENV_TIMEOUT,
                                    check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        raise InstallFailure('venv', str(exc)) from exc
    if done.returncode != 0:
        raise InstallFailure('venv', _tail(done.stderr or done.stdout))


def install_requirements(python, requirements):
    """Default install step: pip install the core's requirements into the venv (needs the network)."""
    if not os.path.isfile(str(requirements)):
        raise InstallFailure('install', 'requirements file is missing')
    argv = [str(python), '-B', '-m', 'pip', 'install', '--disable-pip-version-check', '--no-compile',
            '--retries', '2', '--timeout', '20', '-r', os.path.abspath(str(requirements))]
    try:
        done = _run_in_empty_folder(argv, env=_child_env(), stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                    timeout=PIP_TIMEOUT, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        raise InstallFailure('install', str(exc)) from exc
    if done.returncode != 0:
        raise InstallFailure('install', _tail(done.stderr or done.stdout))


def _default_now():
    return datetime.datetime.now().astimezone()


def yaml_quote(value):
    """A YAML scalar the closed loader reads back as exactly value: single quotes when every character is
    printable, otherwise double quotes with escapes for anything that is not."""
    def plain(ch):
        code = ord(ch)
        return 0x20 <= code < 0x7f or (code >= 0xa0 and ch.isprintable())
    if all(plain(ch) for ch in value):
        return "'" + value.replace("'", "''") + "'"
    out = []
    for ch in value:
        code = ord(ch)
        if ch in '"\\':
            out.append('\\' + ch)
        elif plain(ch):
            out.append(ch)
        elif code <= 0xff:
            out.append('\\x%02x' % code)
        elif code <= 0xffff:
            out.append('\\u%04x' % code)
        else:
            out.append('\\U%08x' % code)
    return '"' + ''.join(out) + '"'


PUBLISH_SUFFIX_CHARS = 16
_PUBLISH_NAME = re.compile(r'\..+\.[0-9a-f]{%d}' % PUBLISH_SUFFIX_CHARS, re.S)


def _publish_name(name):
    """The temporary name write_file publishes from: '.<name>.<16 hex digits>' in the target's folder."""
    return '.' + name + '.' + secrets.token_hex(PUBLISH_SUFFIX_CHARS // 2)


def _covers(rel, inner):
    """True when rel is inner or one of its parents."""
    return inner is not None and (canonical(inner) == canonical(rel) or canonical(inner).startswith(canonical(rel) + '/'))


def _covers_as_spelled(rel, inner):
    """_covers by the exact characters: on a case-sensitive file system only the same spelling is the same folder."""
    return inner == rel or inner.startswith(rel + '/')


def default_deny(layout):
    """Default deny patterns for this layout, from the real paths: the state folder, the ledger, logs, backups
    and policy snapshot folders wherever they are, and the tmp folder. The secret file patterns follow them.

    A state folder that is, or holds, the core or the hub handoff folder is replaced by those four folders, so
    the core's skill files and the hub handoff documents stay readable. A folder already under another pattern
    spelled with the same characters adds nothing (one spelled with other letter cases may not cover it on a
    case-sensitive file system), and a folder that still covers the core or the hub handoff folder is left out.
    """
    core = layout.core_rel()
    hub = layout.rel('hub_handoff_dir')
    state = layout.rel('state_dir')
    split = [layout.rel(key) for key in STATE_SPLIT_KEYS]
    folders = split if _covers(state, core) or _covers(state, hub) else [state] + split
    folders.append(layout.rel('tmp_dir'))
    kept = []
    for rel in folders:
        if _covers(rel, core) or _covers(rel, hub) or any(_covers_as_spelled(other, rel) for other in kept):
            continue
        kept.append(rel)
    return [rel + '/**' for rel in kept] + list(SECRET_FILE_DENY)


def scan_include(layout):
    return [layout.rel('projects_dir') + '/*']


def render_registry(template_text, now, layout=None):
    """The initial registry: meta.updated set to the creation date (quoted, as the schema needs) and, for a
    layout, the default deny list and the scan boundary's projects folder spelled for it (always quoted)."""
    stamp = now.strftime('%Y-%m-%d')
    text = re.sub(r"(?m)^(\s*updated:\s*)'[^'\n]*'[ \t]*$", lambda m: m.group(1) + "'" + stamp + "'", template_text, count=1)
    if layout is not None:
        deny = ''.join('    - %s\n' % yaml_quote(item) for item in default_deny(layout))
        text = re.sub(r'(?m)^(  default_deny:)[ \t]*\n(?:    - [^\n]*\n)+', lambda m: m.group(1) + '\n' + deny, text, count=1)
        include = ', '.join(yaml_quote(item) for item in scan_include(layout))
        text = re.sub(r'(?m)^(    include:)[ \t]*\[[^\n]*\][ \t]*$', lambda m: m.group(1) + ' [' + include + ']', text, count=1)
    return text


def closing_line(template_text):
    """The line of the shipped policy template that a hub from an earlier version does not have."""
    return next(line for line in template_text.splitlines() if 'session-manager-closer`)' in line and '묻지 않고' in line)


def has_closing_line(policy_text):
    # The shipped sentences word for word are there whatever is written before or after them.
    template = harness_layout.core_dir() / 'templates' / 'hub' / harness_layout.POLICY_FILE
    try:
        shipped = closing_line(template.read_text(encoding='utf-8')).lstrip('- ')
    except (OSError, UnicodeDecodeError, StopIteration):
        shipped = None
    if shipped is not None and shipped in policy_text:
        return True
    return any(all(part.search(line) for part in CLOSING_SAID)
               # Only the sentence that says "without asking" can turn it around.
               and not any(CLOSING_DENIED.search(sentence) for sentence in re.split(r'(?<=[.!?])\s+', line)
                           if CLOSING_SAID[2].search(sentence))
               for line in policy_text.splitlines())


MANY_ADDITIONS = 6


def _policy_lines(text):
    """(section heading, [sentences], block) for each item of the rules, that is from the first "## " heading on; a
    list number or bullet is not part of a sentence, so a renumbered policy reads the same. Indented lines belong to
    the item above them; block is that item as written, None for an item of one line."""
    section, item = None, []
    for line in text.splitlines() + ['']:
        if item and line[:1].isspace() and line.strip():
            item.append(line.rstrip())
            continue
        if item:
            sentences = [part for row in item
                         for part in re.split(r'(?<=[.!?]) ', re.sub(r'^(?:\d+\.|[-*]) ', '', ' '.join(row.split())))]
            yield section, sentences, '\n'.join(item) if len(item) > 1 else None
            item = []
        if line.startswith('## '):
            section = ' '.join(line.split())[3:]
        elif section is not None and line.strip() and not line.lstrip().startswith('#'):
            item = [line.rstrip()]


def additions_notice_only(rows):
    """What to say instead of the sentences when more of them are missing than an upgrade can explain; None while
    they are few enough to show one by one. Nothing remembers a no, so a long list would come back every time."""
    if len(rows) <= MANY_ADDITIONS:
        return None
    return '정책 양식의 문장 %d곳이 없습니다. 정책을 직접 쓴 것으로 보입니다.' % len(rows)


def policy_additions(policy_text, template_text):
    """The sentences of the shipped template that the policy does not have word for word, each with its place:
    [{section, where, anchor, text}]. where is after_sentence or before_sentence (in the line that has the anchor),
    new_line (after that line) or section_end (no anchor). An item of several lines is one row, its text as written:
    a rule must not arrive without its command. replace_item: part of it is there, in the item that has the anchor. The closing line is judged by has_closing_line: a hub
    that says it in its own words is not told about it here, and one that does not say it is told elsewhere."""
    have = ' '.join(policy_text.split())
    try:
        closing = next(iter(_policy_lines('## x\n' + closing_line(template_text))))[1]
    except StopIteration:  # a template without that line
        closing = None
    rows, section, last = [], None, None
    for name, sentences, block in _policy_lines(template_text):
        if name != section:
            section, last = name, None
        if closing and sentences == closing and (closing[0] not in have or not has_closing_line(policy_text)):
            continue
        there = [sentence in have for sentence in sentences]
        if block is not None:
            found = [sentence for sentence, present in zip(sentences, there) if present]
            if ' '.join(re.sub(r'^(?:\d+\.|[-*]) ', '', block).split()) not in have:
                where = 'replace_item' if found else 'new_line' if last else 'section_end'
                rows.append(dict(section=name, where=where, anchor=found[0] if found else last, text=block))
            if found:
                last = sentences[-1]
            continue
        if not any(there):
            rows.append(dict(section=name, where='new_line' if last else 'section_end', anchor=last,
                             text=' '.join(sentences)))
            continue
        index = 0
        while index < len(sentences):
            end = index
            while end < len(sentences) and not there[end]:
                end += 1
            if end > index:
                where, anchor = (('after_sentence', sentences[index - 1]) if index
                                 else ('before_sentence', sentences[end]))
                rows.append(dict(section=name, where=where, anchor=anchor, text=' '.join(sentences[index:end])))
            index = end + 1
        last = [sentence for sentence, found in zip(sentences, there) if found][-1]
    return rows


ADDITION_PLACE = {'after_sentence': '「%s」 문장 바로 뒤에', 'before_sentence': '「%s」 문장 바로 앞에',
                  'new_line': '「%s」 문장이 있는 줄 다음에 새 줄로', 'section_end': '절 끝에 새 줄로',
                  'replace_item': '「%s」 문장이 있는 항목을 다음 글 전체로 바꾸기'}
ADDITION_NOTICE = ('안내: %s 에 정책 양식의 권장 문장이 없습니다. 정책은 바꾸지 않았고, 같은 뜻을 이미 적어 두었으면 '
                   '그대로 두어도 됩니다. 넣으려면 사용자에게 보여 주고 승인받아 글자 그대로 더하십시오. ')


def _core_from_hub(root):
    """The core folder as a command run at the hub root names it: its own name directly below the root, `core` where
    a link of that name leads to it, and otherwise the way there (a core installed by hand may lie anywhere)."""
    core = harness_layout.core_dir()
    real, hub = os.path.realpath(str(core)), os.path.realpath(str(root))
    if os.path.dirname(real) == hub:
        return './' + core.name
    if os.path.realpath(os.path.join(str(root), 'core')) == real:
        return './core'
    way = os.path.relpath(real, hub)
    return way if way.startswith('..' + os.sep) else './' + way


def render_policy(template_text, layout):
    """The hub policy: the template with the P7 token (hub handoff folder), the skill link paths and the tool paths
    spelled for this hub (a quoted path that starts with the default value starts with the layout's value instead;
    `./core/bin/` names the folder this core really has, seen from the hub root)."""
    defaults = harness_layout.default_values()
    spelled = {'`%s/' % defaults[key]: '`%s/' % layout.rel(key) for key in POLICY_PATH_KEYS}
    # One pass over the template: a path already spelled for the layout is never rewritten for another key.
    pattern = re.compile('|'.join(re.escape(old) for old in sorted(spelled, key=len, reverse=True)))
    text = pattern.sub(lambda match: spelled[match.group(0)], template_text)
    core = _core_from_hub(layout.root)
    return TOOL_PATH.sub(lambda match: shlex.quote('%s/bin/%s' % (core, match.group(1))), text)


def setup_state_bytes(state, now, note):
    return setup_format.payload(state, now.isoformat(timespec='seconds'), note)


def parse_args(argv):
    """-> (executor or None, dry_run, json_out); ValueError on bad usage."""
    executor, dry_run, json_out = None, False, False
    seen = set()
    items = list(argv)
    while items:
        option = items.pop(0)
        if option not in ('--executor', '--dry-run', '--json') or option in seen:
            raise ValueError('알 수 없거나 반복된 인자입니다: %s' % option)
        seen.add(option)
        if option == '--executor':
            if not items or items[0].startswith('--') or not items[0]:
                raise ValueError('--executor 에 Python 경로가 필요합니다')
            executor = items.pop(0)
        elif option == '--dry-run':
            dry_run = True
        else:
            json_out = True
    return executor, dry_run, json_out


class Installer:
    def __init__(self, root, layout, *, executor, dry_run, make_venv_fn, install_fn, now_fn):
        self.root = Path(root)
        self.real = Path(os.path.realpath(str(root)))
        self.layout = layout
        self.executor_arg = executor
        self.dry = dry_run
        self.make_venv = make_venv_fn
        self.install = install_fn
        self.now = now_fn
        self.created = []
        self.replaced = []  # {'path', 'previous'}: what this run replaced (or, in a dry run, would replace)
        self.skipped = []
        self.warnings = []
        self.checks = []
        self.setup_skill_ok = True
        self.entry_ok = True
        self.python = None
        self._dirs = set()
        self._root_fd = None

    # ---- paths and guards

    def _abs(self, rel):
        return self.real / rel

    def _core_rel(self):
        return self.layout.core_rel()

    def _guard(self, rel):
        core = self._core_rel()
        if core is None or self.layout.allow_core_writes:
            return
        if canonical(rel) == canonical(core) or canonical(rel).startswith(canonical(core) + '/'):
            raise InitError('코어 폴더 안에는 쓰지 않습니다: %s' % rel,
                            '코어 폴더 밖으로 배치를 바꾸거나 배치 파일에서 코어 안 쓰기를 허용하십시오.')

    def _check_chain(self, rel, final_dir):
        """Refuse a path whose existing directory part (or, for directories, the end) is a symlink or a non-directory."""
        parts = rel.split('/')
        for index in range(1, len(parts) + 1):
            prefix = '/'.join(parts[:index])
            try:
                info = os.lstat(str(self._abs(prefix)))
            except FileNotFoundError:
                return
            except OSError as exc:
                raise InitError('경로를 확인하지 못했습니다: %s' % prefix) from exc
            last = index == len(parts)
            if stat.S_ISLNK(info.st_mode):
                if last and not final_dir:
                    return
                raise InitError('심링크 경로에는 만들지 않습니다: %s' % prefix,
                                '심링크 대신 실제 폴더를 쓰십시오. 폴더를 옮기려면 허브 전체를 옮기십시오.')
            if not last or final_dir:
                if not stat.S_ISDIR(info.st_mode):
                    raise InitError('폴더여야 하는 경로가 폴더가 아닙니다: %s' % prefix)

    def _exists(self, rel):
        try:
            return os.lstat(str(self._abs(rel)))
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise InitError('경로를 확인하지 못했습니다: %s' % rel) from exc

    def directories(self):
        layout = self.layout
        return [layout.rel(key) for key in ('state_dir', 'ledger_dir', 'logs_dir', 'backups_dir',
                                            'policy_snapshot_dir', 'hub_handoff_dir', 'projects_dir')]

    def file_targets(self):
        layout = self.layout
        targets = [layout.rel('executor'), layout.rel('registry'), layout.output_rel('setup_state'),
                   POLICY_FILE, CLAUDE_POINTER, ENTRY_NAME]
        targets += [layout.hub_doc_rel(name) for name in HANDOFF_NAMES]
        return targets

    def preflight(self):
        if not os.path.isdir(str(self.real)):
            raise InitError('허브 폴더가 없습니다: %s' % self.root)
        for rel in self.directories():
            self._guard(rel)
            self._check_chain(rel, True)
        for rel in self.file_targets():
            self._guard(rel)
            self._check_chain(rel, False)
        self.check_venv_place()

    def check_venv_place(self):
        """The default venv folder is init's own: a layout path that is that folder or lies inside it would be
        moved aside with an unusable venv, so such a layout is refused before anything is written. The state
        folder and the folders above it hold the venv by design and are not compared."""
        venv = canonical(self._venv_rel())
        for key in harness_layout.PATH_KEYS:
            value = canonical(self.layout.rel(key))
            if value == venv or value.startswith(venv + '/'):
                raise InitError('배치의 %s(%s)가 Python 환경(venv) 자리 %s 와 같거나 그 안이어서 아무것도 만들지 '
                                '않았습니다.' % (key, self.layout.rel(key), self._venv_rel()),
                                '.ops-layout 에서 %s 를 %s 밖으로 옮긴 뒤 다시 실행하십시오.' % (key, self._venv_rel()))

    # ---- descriptor-anchored writes

    def _open_root(self):
        if self._root_fd is None:
            self._root_fd = os.open(str(self.real), os.O_RDONLY | os.O_DIRECTORY)
        return self._root_fd

    def close(self):
        if self._root_fd is not None:
            os.close(self._root_fd)
            self._root_fd = None

    def _walk(self, parts):
        """Open the directory chain without following symlinks; new fd."""
        fd = os.dup(self._open_root())
        try:
            for part in parts:
                nxt = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                os.close(fd)
                fd = nxt
        except OSError as exc:
            os.close(fd)
            raise InitError('폴더를 열지 못했습니다(심링크이거나 바뀌었을 수 있습니다): %s' % '/'.join(parts)) from exc
        return fd

    def ensure_dir(self, rel, report=True):
        """Create the directory chain; report=True also lists an already existing target as skipped."""
        if rel in self._dirs:
            return
        self._dirs.add(rel)
        parts = rel.split('/')
        missing = None
        for index in range(1, len(parts) + 1):
            if self._exists('/'.join(parts[:index])) is None:
                missing = index
                break
        if missing is None:
            if report:
                self.skipped.append(rel)
            return
        for index in range(missing, len(parts) + 1):
            prefix = '/'.join(parts[:index])
            if prefix not in self.created:
                if not self.dry:
                    fd = self._walk(parts[:index - 1])
                    try:
                        os.mkdir(parts[index - 1], 0o777, dir_fd=fd)
                    except OSError as exc:
                        raise InitError('폴더를 만들지 못했습니다: %s' % prefix) from exc
                    finally:
                        os.close(fd)
                self.created.append(prefix)

    def write_file(self, rel, data, mode=0o644):
        """Create rel from data when absent; never replaces. True when written, False when it already existed.

        The bytes go to a temporary file that is published with a hard link: the kernel refuses an existing
        target, so a file that appears after the existence check is kept and reported as skipped.
        """
        self._guard(rel)
        info = self._exists(rel)
        if info is not None:
            if not self.dry and stat.S_ISREG(info.st_mode) and info.st_nlink > 1:
                self._drop_publish_names(rel, info)
            self.skipped.append(rel)
            return False
        if self.dry:
            if rel not in self.created:
                self.created.append(rel)
            return True
        parts = rel.split('/')
        if len(parts) > 1:
            self.ensure_dir('/'.join(parts[:-1]), report=False)
        fd = self._walk(parts[:-1])
        temporary = _publish_name(parts[-1])
        made = False
        try:
            handle = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode, dir_fd=fd)
            made = True
            with os.fdopen(handle, 'wb') as stream:
                os.fchmod(stream.fileno(), mode)
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            try:
                os.link(temporary, parts[-1], src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)
            except FileExistsError:
                self.skipped.append(rel)
                return False
            try:
                os.unlink(temporary, dir_fd=fd)
            except FileNotFoundError:
                pass  # a concurrent run already dropped this second name of the published file (_drop_publish_names)
            made = False
            os.fsync(fd)
        except OSError as exc:
            raise InitError('파일을 쓰지 못했습니다: %s' % rel) from exc
        finally:
            if made:
                try:
                    os.unlink(temporary, dir_fd=fd)
                except OSError:
                    pass
            os.close(fd)
        if rel not in self.created:
            self.created.append(rel)
        return True

    def _drop_publish_names(self, rel, info):
        """A run stopped between the link publish and the unlink leaves the target with a second name: the
        temporary name of write_file. Only such names (same folder, that name shape, the target's inode) are
        removed, so the target is left with one link; anything else in the folder is never touched."""
        self._publish_names(rel, info, remove=True)

    def _publish_names(self, rel, info, remove=False):
        """How many such temporary names the target has (each removed first when remove is True)."""
        parts = rel.split('/')
        try:
            fd = self._walk(parts[:-1])
        except InitError:
            return 0
        found = 0
        try:
            for name in os.listdir(fd):
                if not _PUBLISH_NAME.fullmatch(name) or name[1:-PUBLISH_SUFFIX_CHARS - 1] != parts[-1]:
                    continue
                try:
                    other = os.stat(name, dir_fd=fd, follow_symlinks=False)
                    if stat.S_ISREG(other.st_mode) and (other.st_dev, other.st_ino) == (info.st_dev, info.st_ino):
                        if remove:
                            os.unlink(name, dir_fd=fd)
                        found += 1
                except OSError:
                    continue
        except OSError:
            pass
        finally:
            os.close(fd)
        return found

    def replace_file(self, rel, data, previous, mode=0o644):
        """Replace the regular file or symlink at rel with data (a symlink is replaced, never followed)."""
        self._guard(rel)
        if self.dry:
            self.replaced.append({'path': rel, 'previous': previous})
            return
        parts = rel.split('/')
        fd = self._walk(parts[:-1])
        temporary = _publish_name(parts[-1])
        made = False
        try:
            handle = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode, dir_fd=fd)
            made = True
            with os.fdopen(handle, 'wb') as stream:
                os.fchmod(stream.fileno(), mode)
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            info = os.stat(parts[-1], dir_fd=fd, follow_symlinks=False)
            if not (stat.S_ISREG(info.st_mode) or stat.S_ISLNK(info.st_mode)):
                raise InitError('파일이 아닌 것은 바꾸지 않습니다: %s' % rel, '그 자리를 비우고 다시 실행하십시오.')
            os.replace(temporary, parts[-1], src_dir_fd=fd, dst_dir_fd=fd)
            made = False
            os.fsync(fd)
        except OSError as exc:
            raise InitError('파일을 쓰지 못했습니다: %s' % rel) from exc
        finally:
            if made:
                try:
                    os.unlink(temporary, dir_fd=fd)
                except OSError:
                    pass
            os.close(fd)
        self.replaced.append({'path': rel, 'previous': previous})

    def make_link(self, rel, target):
        if self._exists(rel) is not None:
            return False
        self.created.append(rel)
        if self.dry:
            return True
        fd = self._walk(rel.split('/')[:-1])
        try:
            os.symlink(target, rel.split('/')[-1], dir_fd=fd)
        except OSError as exc:
            raise InitError('링크를 만들지 못했습니다: %s' % rel) from exc
        finally:
            os.close(fd)
        return True

    # ---- templates

    def _template(self, *names):
        core = self.layout.core_entry().parent.parent
        path = core.joinpath('templates', *names)
        try:
            with open(str(path), 'rb') as stream:
                data = stream.read(MAX_TEMPLATE_BYTES + 1)
        except OSError as exc:
            raise InitError('템플릿을 읽지 못했습니다: %s' % '/'.join(names)) from exc
        if len(data) > MAX_TEMPLATE_BYTES:
            raise InitError('템플릿이 너무 큽니다: %s' % '/'.join(names))
        try:
            return data.decode('utf-8')
        except UnicodeDecodeError as exc:
            raise InitError('템플릿이 UTF-8이 아닙니다: %s' % '/'.join(names)) from exc

    # ---- steps

    def step_dirs(self):
        for rel in self.directories():
            self.ensure_dir(rel)

    def step_entry_link(self):
        entry = self.layout.core_entry()
        if self._core_rel() is not None:
            target = self._core_rel() + '/bin/' + ENTRY_NAME
        else:
            target = os.path.relpath(os.path.realpath(str(entry)), str(self.real))
        info = self._exists(ENTRY_NAME)
        if info is None:
            self.make_link(ENTRY_NAME, target)
            return
        self.skipped.append(ENTRY_NAME)
        same = False
        if stat.S_ISLNK(info.st_mode):
            same = os.path.realpath(str(self._abs(ENTRY_NAME))) == os.path.realpath(str(entry))
        if not same:
            # The policy has agents call ./ops, so another program there would answer them: never replaced
            # here, and the run fails (a dry run warns) instead of telling people to open an agent.
            self.entry_ok = False
            if self.dry:
                self.warnings.append(ENTRY_FOREIGN % ENTRY_NAME + ' 이대로 실행하면 init 이 실패합니다. ' + ENTRY_FIX % (ENTRY_NAME, ENTRY_NAME))

    def _executor_line(self, python):
        """Hub-relative line when the interpreter sits inside the hub, absolute otherwise."""
        raw = os.path.abspath(python)
        variants = [raw, os.path.join(os.path.realpath(os.path.dirname(raw)), os.path.basename(raw))]
        for base in (str(self.root), str(self.real)):
            base = os.path.abspath(base)
            for candidate in variants:
                if candidate.startswith(base.rstrip('/') + '/'):
                    return candidate[len(base.rstrip('/')) + 1:]
        return raw

    def _resolve_line(self, line):
        return line if os.path.isabs(line) else os.path.join(str(self.real), line)

    def _existing_executor(self):
        """('absent'|'ok'|'bad', line, reason) with the same file rules as lib/find-python.sh."""
        rel = self.layout.rel('executor')
        info = self._exists(rel)
        if info is None:
            return 'absent', None, None
        path = str(self._abs(rel))
        links = info.st_nlink
        if self.dry and stat.S_ISREG(info.st_mode) and links > 1:
            # A dry run leaves the temporary names of a stopped publish in place; the real run drops them first
            # (step_publish_leftovers), so they are not counted here either.
            links -= self._publish_names(rel, info)
        if not stat.S_ISREG(info.st_mode) or links != 1:
            return 'bad', None, '일반 파일이 아니거나 링크 수가 1이 아닙니다'
        try:
            with open(path, 'rb') as stream:
                data = stream.read(MAX_STATE_BYTES + 1)
        except OSError:
            return 'bad', None, '읽을 수 없습니다'
        text = data.decode('utf-8', 'replace')
        line = text[:-1] if text.endswith('\n') else text
        if len(data) > MAX_STATE_BYTES or not line or '\n' in line or '\r' in line or '\x00' in line:
            return 'bad', None, '한 줄이 아닙니다'
        program = self._resolve_line(line)
        if not (os.path.isfile(program) and os.access(program, os.X_OK)):
            return 'bad', line, '가리키는 Python 이 없거나 실행할 수 없습니다'
        if not python_works(program):
            return 'bad', line, PROBE_FAILED % '가리키는 Python'
        return 'ok', line, None

    def check_given_executor(self):
        """Validate --executor before anything is created."""
        value = self.executor_arg
        if value is None:
            return
        python = os.path.abspath(value)
        if '\n' in python or '\r' in python or '\x00' in python:
            raise InitError('--executor 경로가 올바르지 않습니다.')
        if not (os.path.isfile(python) and os.access(python, os.X_OK)):
            raise InitError('--executor 로 받은 Python 을 실행할 수 없습니다: %s' % value,
                            '실행 가능한 Python 파일의 경로를 주십시오.')
        if not python_works(python):
            raise InitError('%s: %s' % (PROBE_FAILED % '--executor 로 받은 Python', value),
                            'PyYAML 이 설치된 Python 을 주거나, --executor 없이 실행해 Python 환경을 새로 만드십시오.')
        self.python = python

    def _venv_rel(self):
        return self.layout.rel('state_dir') + '/' + VENV_NAME

    def _points_at_venv(self, line):
        """True when an executor line names this hub's default venv interpreter."""
        venv_line = self._venv_rel() + '/bin/python'
        if line == venv_line:
            return True
        program = os.path.abspath(self._resolve_line(line))
        return program in (os.path.abspath(str(self.root / venv_line)), os.path.abspath(str(self.real / venv_line)))

    def _previous_text(self, rel):
        """What the file at rel holds, for the report of a replacement: one line, escaped, shortened."""
        path = str(self._abs(rel))
        try:
            if os.path.islink(path):
                return '심링크: %s' % os.readlink(path)
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | getattr(os, 'O_NONBLOCK', 0))
            with os.fdopen(fd, 'rb') as stream:
                data = stream.read(MAX_STATE_BYTES + 1)
        except OSError:
            return '(읽을 수 없음)'
        text = data.decode('utf-8', 'replace')
        if text.endswith('\n'):
            text = text[:-1]
        shown = json.dumps(text, ensure_ascii=False)[1:-1]
        return shown if len(shown) <= MAX_PREVIOUS_CHARS else shown[:MAX_PREVIOUS_CHARS] + '…'

    def step_executor(self):
        rel = self.layout.rel('executor')
        status, line, reason = self._existing_executor()
        if status == 'ok':
            self.skipped.append(rel)
            self.python = self._resolve_line(line)
            if self.executor_arg is not None and self._executor_line(self.python_arg()) != line:
                self.warnings.append('실행기 파일이 이미 있어 --executor 값은 쓰지 않았습니다: %s' % rel)
            return
        if status == 'bad':
            info = self._exists(rel)
            if info is not None and not (stat.S_ISREG(info.st_mode) or stat.S_ISLNK(info.st_mode)):
                raise InitError('실행기 파일 자리에 파일이 아닌 것이 있어 덮어쓰지 않았습니다: %s' % rel,
                                '그 자리를 비우고 다시 실행하십시오.')
            if self.executor_arg is not None:
                # Asked for by name: the unusable file is replaced, and its old content is reported.
                python = self.python_arg()
                self.python = python
                self.replace_file(rel, (self._executor_line(python) + '\n').encode('utf-8'), self._previous_text(rel))
                return
            if line is None or not self._points_at_venv(line):
                raise InitError('실행기 파일이 있으나 쓸 수 없어 덮어쓰지 않았습니다(%s): %s' % (reason, rel),
                                EXECUTOR_BAD_HINT)
            # The file names this hub's venv, which is missing or broken: repair the venv, keep the file.
            self.python = self.build_venv()
            self.skipped.append(rel)
            return
        if self.executor_arg is not None:
            python = self.python_arg()
            self.python = python
            self.write_file(rel, (self._executor_line(python) + '\n').encode('utf-8'))
            return
        self.python = self.build_venv()
        self.write_file(rel, (self._venv_rel() + '/bin/python\n').encode('utf-8'))

    def _venv_state(self, venv_rel, python):
        """(state, reason) of the venv folder at venv_rel. state is 'absent', 'works', 'install' (a new enough
        Python with pip but no PyYAML: completed in place) or 'unusable' (moved aside and built again); reason says
        why it is unusable.

        InitError, with nothing changed, when it is not this hub's venv (bin is a link or a file, or its Python
        reports another sys.prefix) or when a check does not finish in time.
        """
        if self._exists(venv_rel) is None:
            return 'absent', None
        self._check_chain(venv_rel, True)
        self._check_venv_bin(venv_rel)
        if not os.path.isfile(python):
            return 'unusable', VENV_NO_PYTHON
        reason = self._check_venv_python(python, venv_rel)
        if reason is not None:
            return 'unusable', reason
        found = import_probe(python)
        if found == 'ok':
            return 'works', None
        pip = pip_probe(python) if found == 'fail' else 'timeout'
        if pip == 'timeout':
            raise InitError(VENV_PROBE_STUCK % venv_rel, VENV_PROBE_STUCK_HINT)
        return ('install', None) if pip == 'ok' else ('unusable', HALF_VENV)

    def _aside_name(self, venv_rel):
        """The first free '<venv>.broken-<n>' beside venv_rel."""
        for number in range(1, MAX_ASIDE + 1):
            candidate = '%s.broken-%d' % (venv_rel, number)
            if self._exists(candidate) is None:
                return candidate
        raise InitError('쓸 수 없는 Python 환경을 옮길 이름이 남지 않았습니다: %s.broken-*' % venv_rel,
                        '필요 없는 %s.broken-* 폴더를 정리한 뒤 다시 실행하십시오.' % venv_rel)

    def _require_venv(self, venv_rel):
        """Only a venv is moved aside: the folder must hold pyvenv.cfg as a regular file. InitError otherwise, with
        nothing moved (the folder may be something else the hub keeps)."""
        info = self._exists(venv_rel + '/' + VENV_MARK)
        if info is None or not stat.S_ISREG(info.st_mode):
            raise InitError('%s 에 %s 가 일반 파일로 없어 Python 환경(venv)으로 보지 않았고 옮기지 않았습니다.'
                            % (venv_rel, VENV_MARK),
                            '그 폴더가 무엇인지 확인하고 다른 곳으로 옮긴 뒤 다시 실행하십시오. 이미 PyYAML 이 설치된 '
                            'Python 이 있으면 `init --executor <python 경로>` 로 주십시오.')

    def _move_venv_aside(self, venv_rel):
        """Rename the unusable venv to '<venv>.broken-<n>' in the same folder (nothing is deleted); its new path."""
        self._require_venv(venv_rel)
        target = self._aside_name(venv_rel)
        parts = venv_rel.split('/')
        fd = self._walk(parts[:-1])
        try:
            os.rename(parts[-1], target.split('/')[-1], src_dir_fd=fd, dst_dir_fd=fd)
        except OSError as exc:
            raise InitError('쓸 수 없는 Python 환경을 옮기지 못했습니다: %s (%s)' % (venv_rel, exc),
                            VENV_FIX_HINT % venv_rel) from exc
        finally:
            os.close(fd)
        return target

    def _remove_venv(self, venv_rel):
        """Remove the venv folder this run built (its path was checked to hold no symlink). True when removed."""
        path = str(self._abs(venv_rel))
        if not os.path.lexists(path):
            return False
        self._check_chain(venv_rel, True)
        try:
            shutil.rmtree(path)
        except OSError as exc:
            raise InitError('만들다 멈춘 Python 환경을 지우지 못했습니다: %s (%s)' % (venv_rel, exc),
                            VENV_FIX_HINT % venv_rel) from exc
        return True

    def build_venv(self):
        """The default executor: the venv under the state folder, built or completed; returns its interpreter.

        A venv this run builds is removed again when the build fails. An existing venv is never deleted: one that
        cannot be used (no bin/python or a broken link there, a Python that does not run or is older than
        MIN_PYTHON, or neither PyYAML nor pip) is renamed to '<venv>.broken-<n>' beside it and a new one is built;
        the move is reported. A folder without pyvenv.cfg is not a venv and is never moved (InitError).
        """
        venv_rel = self._venv_rel()
        python = str(self._abs(venv_rel + '/bin/python'))
        self._guard(venv_rel)
        state, reason = self._venv_state(venv_rel, python)
        if self.dry:
            if state == 'absent':
                self.created.append(venv_rel)
            elif state == 'unusable':
                self._require_venv(venv_rel)
                self.replaced.append({'path': venv_rel, 'previous': VENV_ASIDE_PREVIEW % (reason, self._aside_name(venv_rel))})
            else:
                self.skipped.append(venv_rel)
            return python
        moved = None
        if state == 'unusable':
            moved = self._move_venv_aside(venv_rel)
            self.replaced.append({'path': venv_rel, 'previous': VENV_ASIDE % (reason, moved)})
        step, built, failed = 'venv', False, None
        try:
            if state in ('absent', 'unusable'):
                self.ensure_dir(self.layout.rel('state_dir'), report=False)
                built = True
                self.make_venv(self._abs(venv_rel))
            self._check_venv_bin(venv_rel)
            if self._check_venv_python(python, venv_rel) is not None:
                raise InstallFailure('venv', 'the new venv has no runnable Python %d.%d or later' % MIN_PYTHON)
            if not python_works(python):
                if built and not pip_available(python):
                    raise InstallFailure('venv', 'the new venv has no pip (ensurepip did not run)')
                step = 'install'
                requirements = self.layout.core_entry().parent.parent / 'requirements.txt'
                self.install(Path(python), requirements)
                if not python_works(python):
                    raise InstallFailure('install', 'PyYAML cannot be imported after the install')
        except InstallFailure as exc:
            failed = exc
        except InitError:
            raise
        except Exception as exc:  # an injected step may raise anything; report it the same way
            failed = InstallFailure(step, str(exc))
        detail = ' 원인: %s' % failed.detail if failed is not None and failed.detail else ''
        aside = ' 쓸 수 없던 이전 venv 는 %s 로 옮겨 두었습니다.' % moved if moved else ''
        if failed is None or failed.step == 'install':
            # The venv stands (with pip); a failed install is resumed by the next run.
            if state == 'absent':
                self.created.append(venv_rel)
            elif state != 'unusable':
                self.skipped.append(venv_rel)
            if failed is None:
                return python
            raise InitError('Python 환경에 PyYAML 을 설치하지 못했습니다(네트워크 연결이 필요합니다).' + detail + aside,
                            INSTALL_HINT)
        removed = built and self._remove_venv(venv_rel)
        note = ' 이번에 만들다 멈춘 %s 는 지웠습니다.' % venv_rel if removed else ''
        raise InitError('Python 환경(venv)을 만들지 못했습니다.' + detail + note + aside, VENV_BUILD_HINT)

    def python_arg(self):
        return os.path.abspath(self.executor_arg)

    def _check_venv_bin(self, venv_rel):
        """The venv's bin must be a real folder of this venv, not a link to another environment."""
        info = self._exists(venv_rel + '/bin')
        if info is not None and not stat.S_ISDIR(info.st_mode):
            raise InitError('venv 의 bin 이 실제 폴더가 아닙니다(심링크이거나 파일입니다): %s/bin' % venv_rel,
                            VENV_FIX_HINT % venv_rel)

    def _check_venv_python(self, python, venv_rel):
        """None when the interpreter in the venv runs, reports this venv as its sys.prefix and is new enough;
        otherwise why the venv cannot be used: VENV_NOT_RUNNING, or VENV_OLD_PYTHON (an install into it would not
        help). InitError when it reports another environment or does not finish in time (nothing is changed)."""
        # The answer is one marked line: a startup hook of that environment may print lines of its own.
        probe = VENV_PROBE_CODE
        try:
            done = _run_in_empty_folder([python, '-B', '-c', probe], env=_child_env(), stdin=subprocess.DEVNULL,
                                        capture_output=True, text=True, timeout=PROBE_TIMEOUT, check=False)
        except subprocess.TimeoutExpired as exc:
            raise InitError(VENV_PROBE_STUCK % venv_rel, VENV_PROBE_STUCK_HINT) from exc
        except (OSError, subprocess.SubprocessError):
            return VENV_NOT_RUNNING
        answer = venv_probe_answer(done.stdout)
        if done.returncode != 0 or answer is None:
            return VENV_NOT_RUNNING
        version, prefix = answer
        if os.path.realpath(prefix) != os.path.realpath(str(self._abs(venv_rel))):
            raise InitError('venv 의 Python 이 이 venv 의 것이 아닙니다(sys.prefix 가 %s): %s/bin/python'
                            % (prefix, venv_rel), VENV_FIX_HINT % venv_rel)
        if tuple(int(part) for part in version.split()) < MIN_PYTHON:
            return VENV_OLD_PYTHON
        return None

    def step_registry(self):
        """A new registry, checked first; the pending setup marker goes in before it (only when the hub had no
        registry), so a run stopped in between still ends with both after a rerun."""
        rel = self.layout.rel('registry')
        info = self._exists(rel)
        if info is not None:
            self.skipped.append(rel)
            if not stat.S_ISREG(info.st_mode):
                self.warnings.append('%s 가 일반 파일이 아닙니다. 확인하십시오.' % rel)
            return
        data = render_registry(self._template(REGISTRY_TEMPLATE), self.now(), self.layout).encode('utf-8')
        if not self.dry:
            self.check_registry(rel, data)
        self.write_file(self.layout.output_rel('setup_state'), setup_state_bytes('pending', self.now(), SETUP_NOTE),
                        mode=0o600)
        if not self.write_file(rel, data) and not stat.S_ISREG(self._exists(rel).st_mode):
            self.warnings.append('%s 가 일반 파일이 아닙니다. 확인하십시오.' % rel)

    def check_registry(self, rel, data):
        """The rendered registry must pass the executor's standard loader and read back the layout's values."""
        lib = str(self.layout.core_entry().parent.parent / 'lib')
        expected = json.dumps({'default_deny': default_deny(self.layout), 'include': scan_include(self.layout)})
        try:
            done = subprocess.run([self.python, '-B', '-c', REGISTRY_PROBE, lib, str(self.real), expected], input=data,
                                  env=_child_env(), cwd=lib, capture_output=True, timeout=CHECK_TIMEOUT, check=False)
        except (OSError, subprocess.SubprocessError) as exc:
            raise InitError('등록부를 검증하지 못해 쓰지 않았습니다: %s (%s)' % (rel, exc), RETRY_HINT) from exc
        if done.returncode != 0:
            detail = _tail(done.stderr.decode('utf-8', 'replace')) or '종료 코드 %d' % done.returncode
            raise InitError('만들 등록부가 표준 검증을 통과하지 못해 쓰지 않았습니다: %s (%s)' % (rel, detail),
                            '코어의 templates/%s 와 허브의 %s 를 확인한 뒤 다시 실행하십시오.' % (REGISTRY_TEMPLATE, OVERRIDE_NAME))

    def _show_closing_line(self, template_text):
        """A policy that was already there is only read; one that cannot be read safely is left to ops doctor."""
        try:
            fd = os.open(str(self._abs(POLICY_FILE)), os.O_RDONLY | os.O_NOFOLLOW | getattr(os, 'O_NONBLOCK', 0))
            with os.fdopen(fd, 'rb') as stream:
                if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                    return
                text = stream.read(MAX_TEMPLATE_BYTES).decode('utf-8')
        except (OSError, UnicodeDecodeError):
            return
        if not has_closing_line(text):
            self.warnings.append(CLOSING_MISSING % (POLICY_FILE, closing_line(template_text)))
        rows = policy_additions(text, render_policy(template_text, self.layout))
        only = additions_notice_only(rows)
        if only:
            self.warnings.append('안내: %s 에 %s' % (POLICY_FILE, only))
        for row in [] if only else rows:
            place = ADDITION_PLACE[row['where']]
            self.warnings.append(ADDITION_NOTICE % POLICY_FILE + '「## %s」 절, %s: %s' % (
                row['section'], place % row['anchor'] if row['anchor'] else place, row['text']))

    def step_policy(self):
        template = self._template('hub', POLICY_FILE)
        data = render_policy(template, self.layout).encode('utf-8')
        if self._exists(POLICY_FILE) is not None:
            self._show_closing_line(template)
        self.write_file(POLICY_FILE, data)
        info = self._exists(CLAUDE_POINTER)
        if info is None:
            self.make_link(CLAUDE_POINTER, POLICY_FILE)
        else:
            self.skipped.append(CLAUDE_POINTER)
            if not (stat.S_ISLNK(info.st_mode) and os.readlink(str(self._abs(CLAUDE_POINTER))) == POLICY_FILE):
                self.warnings.append('%s 가 이미 있고 %s 로 가는 링크가 아니어서 바꾸지 않았습니다. '
                                     'Claude Code 가 허브 정책을 받으려면 이 파일을 %s 로 가는 상대 심링크로 바꾸십시오.'
                                     % (CLAUDE_POINTER, POLICY_FILE, POLICY_FILE))

    def step_hub_docs(self):
        missing = [name for name in HANDOFF_NAMES if self._exists(self.layout.hub_doc_rel(name)) is None]
        labels = self.hub_labels() if missing and not self.dry else None
        for name in HANDOFF_NAMES:
            text = self._template('hub', name)
            if labels is not None:
                text = handoff_templates.apply_labels(text, *labels)
            self.write_file(self.layout.hub_doc_rel(name), text.encode('utf-8'))

    def hub_labels(self):
        """(default labels, the hub's labels) from the executor, which reads the configuration with PyYAML; None
        (the templates stay as they are, with a warning) when the configuration cannot be read."""
        if self._exists(self.layout.rel('config')) is None:
            return None  # no configuration: the default labels, which the templates already carry
        lib = str(self.layout.core_entry().parent.parent / 'lib')
        try:
            done = subprocess.run([self.python, '-B', '-c', LABELS_PROBE, lib, str(self.real)], env=_child_env(),
                                  cwd=lib, stdin=subprocess.DEVNULL, capture_output=True, timeout=CHECK_TIMEOUT,
                                  check=False)
            value = json.loads(done.stdout.decode('utf-8')) if done.returncode == 0 else None
            defaults, labels = value['defaults'], value['labels']
            handoff_templates.apply_labels('', defaults, labels)
        except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError, UnicodeDecodeError):
            self.warnings.append(LABELS_UNREAD % self.layout.rel('config'))
            return None
        return defaults, labels

    def _skill_links(self):
        found = {}
        for key in ('claude_skills_dir', 'agents_skills_dir'):
            rel = self.layout.rel(key)
            names = set()
            try:
                names = set(os.listdir(str(self._abs(rel))))
            except OSError:
                pass
            found[rel] = names
        return found

    def step_skill_links(self):
        script = self.layout.core_entry().parent / 'gen-skill-links'
        if self.dry:
            # A rough preview: a target already holding a link per core skill folder is reported as kept.
            core_skills = self.layout.core_entry().parent.parent / 'skills'
            try:
                wanted = {'session-manager-' + entry.name for entry in os.scandir(str(core_skills))
                          if entry.is_dir(follow_symlinks=False) and os.path.isfile(os.path.join(entry.path, 'SKILL.md'))}
            except OSError:
                wanted = set()
            for rel, names in self._skill_links().items():
                complete = wanted <= names or self._claude_core_links_off(rel)
                (self.skipped if wanted and complete else self.created).append(rel)
            return
        before = self._skill_links()
        try:
            done = subprocess.run([self.python, '-B', str(script)], env=_child_env(self.real), cwd=str(self.real),
                                  stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=CHECK_TIMEOUT, check=False)
        except (OSError, subprocess.SubprocessError) as exc:
            raise InitError('스킬 링크를 만들지 못했습니다: %s' % exc, RETRY_HINT) from exc
        if done.returncode != 0:
            raise InitError('스킬 링크를 만들지 못했습니다: %s' % (_tail(done.stderr or done.stdout) or '종료 코드 %d' % done.returncode),
                            '원인을 고친 뒤 다시 실행하십시오.')
        for line in done.stderr.splitlines():
            if line.strip().startswith('경고'):
                self.warnings.append('스킬 링크: ' + line.strip())
        after = self._skill_links()
        for rel, names in after.items():
            new = sorted(names - before.get(rel, set()))
            for name in new:
                self.created.append(rel + '/' + name)
            if not new:
                self.skipped.append(rel)
        self.check_setup_skill()

    def _claude_core_links_off(self, rel):
        """Whether gen-skill-links was told to leave the core skills out of this folder (a Claude Code plugin has them)."""
        if rel != self.layout.rel('claude_skills_dir'):
            return False
        try:
            with open(str(self._abs(self.layout.output_rel('skill_links'))), encoding='utf-8') as handle:
                return json.load(handle).get('claude_core_links') == 'off'
        except (OSError, ValueError, AttributeError):
            return False

    def check_setup_skill(self):
        """Both skill folders must link the setup skill to this core's skills/setup, or no session will open.

        A folder the user turned off for the plugin is left out: the plugin brings its own setup skill.
        """
        skill = self.layout.core_entry().parent.parent / 'skills' / SETUP_SKILL
        wanted = os.path.realpath(str(skill))
        core = self._core_rel()
        for key in ('claude_skills_dir', 'agents_skills_dir'):
            if self._claude_core_links_off(self.layout.rel(key)):
                continue
            rel = self.layout.rel(key) + '/' + SETUP_SKILL_LINK
            if os.path.realpath(str(self._abs(rel))) != wanted or not os.path.isfile(os.path.join(wanted, 'SKILL.md')):
                self.setup_skill_ok = False
                # A link target is read from the link's own folder, so the hint is relative to that folder.
                folder = self.layout.rel(key)
                if core is not None:
                    target = os.path.relpath(core + '/skills/' + SETUP_SKILL, folder)
                else:
                    target = wanted
                self.warnings.append('세팅 스킬 링크가 코어의 세팅 스킬을 가리키지 않습니다: %s. 그 자리를 비우고 다시 '
                                     '실행하거나, 그 폴더(%s)에서 본 상대 경로 %s 로 가는 심링크로 직접 고치십시오.'
                                     % (rel, folder, target))

    def _run_ops(self, args):
        entry = str(self.layout.core_entry())
        return subprocess.run(['bash', entry] + list(args), env=_child_env(self.real), cwd=str(self.real),
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=CHECK_TIMEOUT, check=False)

    @staticmethod
    def _judge(name, done):
        """(ok, detail) from one ops run: exit code, an error envelope, and the command's own verdicts."""
        try:
            # Only LF separates lines here: a JSON string may carry U+2028 raw, where splitlines would cut.
            value = json.loads(done.stdout.strip().split('\n')[-1]) if done.stdout.strip() else None
        except ValueError:
            value = None
        if not isinstance(value, dict):
            return False, '응답이 JSON 이 아닙니다 (종료 코드 %d)' % done.returncode
        error = value.get('error')
        if isinstance(error, dict):
            return False, '%s: %s' % (error.get('code'), error.get('message'))
        data = value.get('data') if isinstance(value.get('data'), dict) else {}
        checks = data.get('checks') if isinstance(data.get('checks'), list) else []
        results = data.get('results') if isinstance(data.get('results'), list) else []
        bad = [str(c.get('id') or c.get('name')) for c in checks if isinstance(c, dict) and c.get('level') == 'fail']
        for row in results:
            if isinstance(row, dict) and row.get('status') not in (None, 'pass'):
                reason = str(row.get('reason') or '')[:160]
                bad.append('%s%s' % (row.get('id'), ' (%s)' % reason if reason else ''))
        code = ' (종료 코드 %d)' % done.returncode if done.returncode != 0 else ''
        if bad:
            return False, '통과하지 못한 항목: %s%s' % (', '.join(bad), code)
        if done.returncode != 0:
            return False, '종료 코드 %d' % done.returncode
        return True, ''

    def step_checks(self):
        for name, args in CHECKS:
            try:
                done = self._run_ops(args)
            except (OSError, subprocess.SubprocessError) as exc:
                self.checks.append({'name': name, 'ok': False, 'exit': None, 'detail': str(exc)})
                continue
            ok, detail = self._judge(name, done)
            row = {'name': name, 'ok': ok, 'exit': done.returncode}
            if detail:
                row['detail'] = detail
            self.checks.append(row)

    def setup_pending(self):
        """True when the setup state file says pending (this run or an earlier one), by the same format rules
        as the setup command (setup_format.parse)."""
        rel = self.layout.output_rel('setup_state')
        info = self._exists(rel)
        if info is None or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            return False
        try:
            fd = os.open(str(self._abs(rel)), os.O_RDONLY | os.O_NOFOLLOW | getattr(os, 'O_NONBLOCK', 0))
            with os.fdopen(fd, 'rb') as stream:
                raw = stream.read(setup_format.MAX_STATE_BYTES + 1)
            return setup_format.parse(raw)['state'] == 'pending'
        except (OSError, setup_format.StateUnreadable):
            return False

    def step_publish_leftovers(self):
        """Files an earlier run published but could not finish (two names) get their temporary name removed
        before anything reads them, so the executor, registry, policy and setup state have one link again."""
        if self.dry:
            return
        for rel in self.file_targets():
            info = self._exists(rel)
            if info is not None and stat.S_ISREG(info.st_mode) and info.st_nlink > 1:
                self._drop_publish_names(rel, info)

    def run(self):
        self.preflight()
        self.check_given_executor()
        try:
            self.step_publish_leftovers()
            self.step_dirs()
            self.step_entry_link()
            self.step_executor()
            self.step_registry()
            self.step_policy()
            self.step_hub_docs()
            self.step_skill_links()
            if not self.dry:
                self.step_checks()
        finally:
            self.close()


def _result(installer, error=None, hint=None, dry_run=False):
    failed = [c for c in installer.checks if not c['ok']]
    if error is None and not dry_run and not installer.entry_ok:
        error = ENTRY_FOREIGN % ENTRY_NAME
        hint = ENTRY_FIX % (ENTRY_NAME, ENTRY_NAME)
    if error is None and failed:
        error = '확인 단계가 통과하지 못했습니다: ' + ', '.join(c['name'] for c in failed)
        hint = '위 항목의 원인을 고친 뒤 다시 실행하십시오. 이미 만든 것은 그대로 두고 이어서 확인합니다.'
    if dry_run:
        nxt = NEXT_DRY
    elif error is not None:
        nxt = hint or '원인을 고친 뒤 다시 실행하십시오.'
    else:
        nxt = NEXT_PLAIN
        if installer.setup_pending():
            nxt = NEXT_SETUP if installer.setup_skill_ok else NEXT_SKILL_MISSING
    value = {'created': [] if dry_run else list(installer.created)}
    if dry_run:
        value['would_create'] = list(installer.created)
        value['dry_run'] = True
    if installer.replaced:
        value['would_replace' if dry_run else 'replaced'] = [dict(row) for row in installer.replaced]
    value.update(skipped=list(installer.skipped), warnings=list(installer.warnings),
                 checks=list(installer.checks), next=nxt)
    if error is not None:
        value['error'] = error
    return value


def format_human(value, root):
    rows = ['허브 폴더: %s' % root]
    created = value.get('would_create') if value.get('dry_run') else value['created']
    rows.append('%s (%d)' % ('만들 것' if value.get('dry_run') else '만든 것', len(created)))
    rows += ['  - %s' % item for item in created]
    replaced = value.get('would_replace' if value.get('dry_run') else 'replaced') or []
    if replaced:
        rows.append('%s (%d)' % ('바꿀 것' if value.get('dry_run') else '바꾼 것', len(replaced)))
        rows += ['  - %s (이전: %s)' % (row['path'], row['previous']) for row in replaced]
    rows.append('건너뛴 것(이미 있음) (%d)' % len(value['skipped']))
    rows += ['  - %s' % item for item in value['skipped']]
    if value['warnings']:
        rows.append('경고')
        rows += ['  - %s' % item for item in value['warnings']]
    if value['checks']:
        rows.append('확인')
        for check in value['checks']:
            rows.append('  - %s: %s%s' % (check['name'], '통과' if check['ok'] else '실패',
                                         ' (%s)' % check['detail'] if check.get('detail') else ''))
    elif value.get('dry_run'):
        rows.append('확인: --dry-run 에서는 건너뜁니다.')
    if value.get('error'):
        rows.append('오류: %s' % value['error'])
    rows.append(('다음: ' if not value.get('error') else '조치: ') + value['next'])
    return '\n'.join(rows) + '\n'


def run_init(root, *, executor=None, dry_run=False, make_venv=make_venv, install=install_requirements, now=_default_now):
    """Install into the hub at root. Returns (result dict, exit code); never raises for expected failures."""
    layout = harness_layout.load_layout(Path(root))
    installer = Installer(root, layout, executor=executor, dry_run=dry_run, make_venv_fn=make_venv,
                          install_fn=install, now_fn=now)
    try:
        installer.run()
    except InitError as exc:
        return _result(installer, exc.message, exc.hint, dry_run), 1
    value = _result(installer, dry_run=dry_run)
    return value, (1 if value.get('error') else 0)


def same_directory(first, second):
    """True when both paths name the same existing directory (symlinks followed)."""
    try:
        one, two = os.stat(str(first)), os.stat(str(second))
    except OSError:
        return False
    return stat.S_ISDIR(one.st_mode) and (one.st_dev, one.st_ino) == (two.st_dev, two.st_ino)


def failure_value(error, nxt):
    """The --json answer of a run that stopped before any step: the result shape with nothing in it."""
    return {'created': [], 'skipped': [], 'warnings': [], 'checks': [], 'error': error, 'next': nxt}


def _write_failure(json_out, error, nxt):
    if json_out:
        sys.stdout.write(json.dumps(failure_value(error, nxt), ensure_ascii=False, separators=(',', ':')) + '\n')


def main(argv, entrypoint=None, **injected):
    """Command entry. injected: make_venv, install, now (for tests of the steps).

    With --json every outcome, usage errors included, writes one JSON line to stdout; the message for people
    still goes to stderr.
    """
    json_out = '--json' in argv
    try:
        executor, dry_run, json_out = parse_args(argv)
    except ValueError as exc:
        sys.stderr.write(USAGE)
        _write_failure(json_out, '사용법이 올바르지 않습니다(%s).' % exc, USAGE.strip())
        return 2
    if sys.version_info < MIN_PYTHON:
        message = 'Python %d.%d 이상이 필요합니다.' % MIN_PYTHON
        sys.stderr.write('오류: %s\n' % message)
        _write_failure(json_out, message, 'Python %d.%d 이상으로 다시 실행하십시오.' % MIN_PYTHON)
        return 1
    try:
        root = harness_layout.hub_root(entrypoint=entrypoint)
        core_parent = (Path(entrypoint).resolve().parents[1] if entrypoint else harness_layout.core_dir()).parent
        if not same_directory(root, core_parent):
            sys.stderr.write(PLACEMENT_ERROR % (root, core_parent))
            _write_failure(json_out, PLACEMENT_SHORT % (root, core_parent), PLACEMENT_NEXT)
            return 2
        value, code = run_init(root, executor=executor, dry_run=dry_run, **injected)
    except LayoutError:
        sys.stderr.write('오류: %s\n' % LAYOUT_ERROR)
        _write_failure(json_out, LAYOUT_ERROR, '.ops-layout 과 OPS_HUB_ROOT 를 고친 뒤 다시 실행하십시오.')
        return 1
    except Exception as exc:
        if not json_out:
            raise
        import traceback
        traceback.print_exc()
        _write_failure(json_out, '예상하지 못한 실패: %s: %s' % (type(exc).__name__, exc),
                       'stderr 의 오류 내용을 확인하고 원인을 고친 뒤 다시 실행하십시오.')
        return 1
    if json_out:
        sys.stdout.write(json.dumps(value, ensure_ascii=False, separators=(',', ':')) + '\n')
    else:
        sys.stdout.write(format_human(value, root))
    return code

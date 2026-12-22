#!/usr/bin/env python3
"""공개 저장소 유출 검사기. 표준 라이브러리만 쓰고 Python 3.9에서 돈다.

사용법:
  leak_check.py --tree DIR [옵션]     작업 트리를 검사한다(비공개 기록과 .git/은 건너뛴다).
  leak_check.py --git DIR [옵션]      git이 추적하는 파일과 커밋 메타데이터를 검사한다.

옵션:
  --blocklist PATH        저장소 밖 차단 목록(환경 변수 OPS_LEAK_BLOCKLIST도 같다).
  --require-blocklist     차단 목록이 없으면 종료 코드 3으로 끝낸다.
  --allow-no-blocklist    차단 목록 없이 모양 규칙만 돌리겠다고 밝힌다(경고는 계속 낸다).
  --allow-file PATH       허용 목록(기본: 이 스크립트 옆의 leak_allow.txt).
  --git-bin PATH          git 실행 파일(기본 /usr/bin/git).
  --owner HANDLE          공개 계정 핸들. 작성자 noreply 주소, 원격 URL, 핸들과 정확히 같은
                          작성자·커미터 이름, 파일 본문의 'github.com/<핸들>/' 에서만 예외로 둔다
                          (커밋 메시지와 그 밖의 본문 자리는 예외가 아니다).
  --public                원격 URL 소유자가 차단 목록에 걸리면 WARN 대신 FAIL로 본다.
  --json                  결과를 JSON 한 덩어리로 낸다.

종료 코드: 0 FAIL 없음, 1 FAIL 있음, 2 사용법·입출력 오류, 3 차단 목록이 필요한데 없음.

저장소에는 '모양' 규칙과 합성 값 허용 목록만 둔다. 실제 개인 값은 저장소 밖 차단 목록에만 둔다.
차단 목록 형식은 한 줄에 값 하나이고 '#'는 주석이다. 'ctx:' 접두 값은 일반 단어와 겹치는 값이라
경로 세그먼트, 따옴표 안 단독 값, 식별자 위치(name:, unit=, --unit, context, read, show 뒤)에서만 일치시킨다.
나머지 값은 대소문자를 무시하고 [A-Za-z0-9_-]가 아닌 곳을 경계로 일치시키며 NFC와 NFD를 모두 본다.
보고할 때 값은 첫 글자, 끝 글자, 길이만 보이게 가린다.

UTF-8 글이 아닌 파일은 모두 FAIL이다. 허용 목록에 정확한 경로와 내용의 SHA-256을 함께 적은 파일만 통과하고,
통과한 파일도 바이트 안의 글자에는 차단 목록을, GIF의 글자 블록에는 모든 규칙을 적용한다. 화면에 그려진 글자는 보지 못한다.
"""
import argparse
import fnmatch
import hashlib
import ipaddress
import json
import os
import re
import shutil
import subprocess
import sys
import unicodedata
from collections import namedtuple
from pathlib import Path

sys.dont_write_bytecode = True

HERE = Path(__file__).resolve().parent
DEFAULT_ALLOW = HERE / 'leak_allow.txt'
DEFAULTS_FILE = HERE.parent / 'lib' / 'layout.defaults'
DEFAULT_GIT = '/usr/bin/git'
BLOCKLIST_ENV = 'OPS_LEAK_BLOCKLIST'

# digest는 허용 목록 대조용 지문(주소 또는 글이 아닌 파일의 내용)이다. 가린 값이 드러나지 않게 출력에는 넣지 않는다.
Finding = namedtuple('Finding', 'level rule path line sample digest', defaults=('',))
ALLOW_EMAIL = re.compile(r'email=[0-9a-f]{32}')
ALLOW_BINARY = re.compile(r'binary=[0-9a-f]{32}-[0-9a-f]{32}')
BINARY_RULE = 'binary-or-non-utf8'
# GIF 반복 재생 블록. 글자를 담지 않는다.
GIF_LOOPS = (b'NETSCAPE2.0', b'ANIMEXTS1.0')

SYNTHETIC_HASHES = frozenset(('0123abc', 'deadbeef', 'cafe123', 'abc1234', '1234567'))
EXAMPLE_DOMAINS = ('example.com', 'example.org', 'example.net')
NOREPLY_DOMAIN = 'users.noreply.github.com'
# What GitHub's merge button leaves as the committer. It names nobody, but as an author it would hide who wrote.
GITHUB_COMMITTER = ('GitHub', 'noreply@' + 'github.com')
DOC_NETWORKS = tuple(ipaddress.ip_network(n) for n in ('192.0.2.0/24', '198.51.100.0/24', '203.0.113.0/24'))
DOC_V6 = ipaddress.ip_network('2001:db8::/32')
ALLOWED_HOME_NAMES = frozenset(('example-user', 'user'))
ALLOWED_LAYOUT_NAMES = frozenset(('alpha', 'beta', 'gamma'))
FORBIDDEN_DIRS = frozenset(('evidence', '__pycache__'))
FORBIDDEN_NAMES = frozenset(('labels_observed.json', 'labels_oracle.json', '.DS_Store'))
FORBIDDEN_SUFFIXES = ('.plist', '.pyc')
ROOT_RECORD = re.compile(r'(?:AGENTS\.md|(?:CONTEXT|DECISIONS|SESSION_LOG)[^/]*\.md)')
ROOT_RECORD_DIRS = frozenset(('_private',))
OVERRIDE_FILE = '.ops-layout'
# 호스트 접미사처럼 보이지만 코드의 속성 접근인 앞 이름(self.<이름> 등)은 호스트가 아니다.
ATTRIBUTE_OWNERS = frozenset(('self', 'cls', 'os', 'path', 'pathlib', 'threading', 'sys', 'args', 'opts', 'ns', 'layout', 'cfg', 'config', 'ctx', 'env', 'this'))


class UsageProblem(Exception):
    """사용법·입출력 오류(종료 코드 2)."""


class BlocklistRequired(Exception):
    """차단 목록이 필요한데 없다(종료 코드 3)."""


def mask(value, limit=40):
    """값 전체를 보이지 않게 가린다: 첫 글자, 끝 글자, 길이만 남긴다."""
    text = str(value)
    size = len(text)
    if size <= 2:
        return '*' * size + '(%d)' % size
    return text[0] + '*' * min(size - 2, limit) + text[-1] + '(%d)' % size


def email_digest(address):
    return hashlib.sha256(address.encode('utf-8')).hexdigest()[:32]


def binary_digest(data):
    """내용 전체의 sha256. 허용 목록도 검사를 받으므로 긴 해시 규칙에 걸리지 않게 32자리씩 나눠 적는다."""
    digest = hashlib.sha256(data).hexdigest()
    return digest[:32] + '-' + digest[32:]


def gif_texts(data):
    """GIF의 주석, 글자, 응용 프로그램 블록 내용(글자를 담지 못하는 표시 시간과 반복 재생 블록 제외). 구조가 어긋나면 ValueError."""
    texts = []

    def table(flags):
        return 3 * (2 << (flags & 7)) if flags & 0x80 else 0

    def blocks(at):
        parts = []
        while data[at]:
            size = data[at]
            parts.append(data[at + 1:at + 1 + size])
            at += 1 + size
        return parts, at + 1
    try:
        at = 13 + table(data[10])
        while data[at] != 0x3B:
            if data[at] == 0x2C:
                _, at = blocks(at + 11 + table(data[at + 9]))
            elif data[at] == 0x21:
                kind = data[at + 1]
                parts, at = blocks(at + 2)
                timing = kind == 0xF9 and [len(part) for part in parts] == [4]
                loop = kind == 0xFF and len(parts) == 2 and parts[0] in GIF_LOOPS and len(parts[1]) == 3
                if not timing and not loop:
                    # 이어 붙인 것과 조각을 모두 본다. 앞 조각은 고정 머리말일 수 있어 뺀 것도 본다.
                    texts.extend([b''.join(parts), b''.join(parts[1:])] + parts)
            else:
                raise ValueError('unknown block')
    except IndexError:
        raise ValueError('cut short')
    texts.append(data[at + 1:])
    return texts


def read_defaults(path=None):
    """layout.defaults의 key=value 쌍. 기본 디렉터리 이름은 이 파일에서만 가져온다."""
    path = Path(path) if path else DEFAULTS_FILE
    try:
        text = path.read_text(encoding='utf-8')
    except OSError as exc:
        raise UsageProblem('layout.defaults를 읽을 수 없습니다: %s' % exc.__class__.__name__)
    values = {}
    for line in text.split('\n'):
        if not line or line.startswith('#') or '=' not in line:
            continue
        key, value = line.split('=', 1)
        values[key] = value
    return values


def layout_derived(defaults):
    """layout.defaults에서 만든 이름들: 루트 금지 파일, 상태 폴더, 실제 배치 경로 패턴 재료."""
    def get(key):
        return defaults.get(key, '')
    names = set()
    for key in ('registry', 'config', 'executor'):
        value = get(key).replace('{state_dir}', get('state_dir'))
        if value:
            names.add(value.rsplit('/', 1)[-1])
    paths = set()
    for key in ('registry', 'config'):
        if get(key):
            paths.add(get(key))
    dirs = set()
    if get('state_dir'):
        dirs.add(get('state_dir').split('/')[0])
    parts = []
    for key in ('projects_dir', 'vault_dir'):
        value = get(key)
        if '/' in value:
            parts.append(value)
    if '/' in get('projects_dir'):
        parts.append(get('projects_dir').rsplit('/', 1)[0] + '/_private')
    return {'root_names': names, 'root_paths': paths, 'root_dirs': dirs, 'layout_dirs': tuple(parts)}


class Rules:
    """모양 규칙. 패턴은 이 파일에 적힌 모양과 layout.defaults에서 만든 경로뿐이다."""

    def __init__(self, defaults):
        derived = layout_derived(defaults)
        self.root_names = frozenset(derived['root_names'])
        self.root_paths = frozenset(derived['root_paths'])
        self.root_dirs = frozenset(derived['root_dirs'])
        dirs = '|'.join(re.escape(d) for d in sorted(derived['layout_dirs'])) or '(?!)'
        self.layout_path = re.compile(r'(?<![A-Za-z0-9_.\-])(?:' + dirs + r')/([^\s/\'"`)\]>,;:]+)')
        self.home = re.compile(r'(?:/Users|/home)/([A-Za-z0-9_.\-]+)')
        self.library = re.compile(r'/Library/(?:Logs|LaunchAgents|Application Support)/[A-Za-z0-9_.\-]+')
        self.email = re.compile(r'([A-Za-z0-9._%+\-]+)@((?:[A-Za-z0-9\-]+\.)+[A-Za-z]{2,})')
        self.ipv4 = re.compile(r'(?<![\w.])(\d{1,3}(?:\.\d{1,3}){3})(?!\w|\.\d)')
        self.ipv6 = re.compile(r'(?<![0-9A-Za-z:.])(?:[0-9A-Fa-f]{0,4}:){2,7}[0-9A-Fa-f]{0,4}(?![0-9A-Za-z:])')
        self.mac = re.compile(r'(?<![0-9A-Fa-f:])(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}(?![0-9A-Fa-f:])')
        self.host = re.compile(r'\b([A-Za-z0-9][A-Za-z0-9\-]*)\.(?:local|lan|home|internal)\b(?![\w(\-])|\.ts\.net\b|\btail(?:net|scale)\b', re.I)
        self.label = re.compile(r'(?<![\w.\-])com\.(?!example\.|apple\.)[a-z0-9][a-z0-9\-]*\.[a-z0-9][a-z0-9.\-]*')
        self.secret = re.compile(
            r'\b(?:sk-[A-Za-z0-9_\-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|xox[abprs]-[A-Za-z0-9\-]{10,}'
            r'|AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_\-]{30,}|eyJ[A-Za-z0-9_\-]{10,}\.eyJ[A-Za-z0-9_\-]{10,})|-----BEGIN [A-Z ]*PRIVATE KEY-----')
        self.long_hex = re.compile(r'\b[0-9A-Fa-f]{40,64}\b')
        self.orch = re.compile(r'\b(?:(?:task|ctx|ses|dispatch|run)_[0-9a-f]{8,}|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\b')
        self.short_hash = re.compile(r'(?:\bgit:\s*|\bcommit\s+|@)([0-9a-fA-F]{7,12})\b')
        self.date = re.compile(r'(?<!\d)20(?:2[5-9])[-_.](?:0[1-9]|1[0-2])[-_.](?:0[1-9]|[12]\d|3[01])(?!\d)')
        self.decision = re.compile(r'\bHUB-D-(\d{4})\b')
        self.chat_id = re.compile(r'\b(?=[0-9A-Z]*\d)[CUWDGT][0-9A-Z]{8,11}\b')
        self.spec_no = re.compile(r'\bR-\d+\.\d+\.\d+\b')

    def fail_hits(self, line):
        """(규칙, 일치 텍스트) 목록. 한 줄에서 규칙마다 여러 번 나올 수 있다."""
        hits = []
        for m in self.home.finditer(line):
            if m.group(1) not in ALLOWED_HOME_NAMES:
                hits.append(('home_path', m.group(0)))
        for m in self.library.finditer(line):
            hits.append(('user_library_path', m.group(0)))
        for m in self.email.finditer(line):
            if not email_domain_allowed(m.group(2)):
                hits.append(('email', m.group(0)))
        for m in self.ipv4.finditer(line):
            if ipv4_leaks(m.group(1)):
                hits.append(('ipv4', m.group(1)))
        for m in self.ipv6.finditer(line):
            if ipv6_leaks(m.group(0)):
                hits.append(('ipv6_mac', m.group(0)))
        for m in self.mac.finditer(line):
            if not m.group(0).lower().startswith('00:00:5e:00:53:'):
                hits.append(('ipv6_mac', m.group(0)))
        for m in self.host.finditer(line):
            if m.group(1) is None or m.group(1).lower() not in ATTRIBUTE_OWNERS:
                hits.append(('host_shape', m.group(0)))
        for m in self.label.finditer(line):
            hits.append(('launchd_label', m.group(0)))
        for m in self.secret.finditer(line):
            hits.append(('secret', m.group(0)))
        for m in self.long_hex.finditer(line):
            hits.append(('long_hex', m.group(0)))
        for m in self.orch.finditer(line):
            hits.append(('orchestration_id', m.group(0)))
        for m in self.short_hash.finditer(line):
            value = m.group(1)
            needs_digit = m.group(0).lower().startswith('commit')
            if value.lower() in SYNTHETIC_HASHES or (needs_digit and not re.search(r'\d', value)):
                continue
            hits.append(('short_hash', m.group(0)))
        for m in self.decision.finditer(line):
            number = m.group(1)
            if not ('0001' <= number <= '0009' or number == '9999'):
                hits.append(('real_decision_id', m.group(0)))
        for m in self.layout_path.finditer(line):
            name = m.group(1)
            if name in ALLOWED_LAYOUT_NAMES or name[0] in '<*${':
                continue
            hits.append(('real_layout_path', m.group(0)))
        return hits

    def warn_hits(self, line):
        hits = []
        for m in self.date.finditer(line):
            hits.append(('real_date', m.group(0)))
        for m in self.chat_id.finditer(line):
            hits.append(('chat_id_shape', m.group(0)))
        for m in self.spec_no.finditer(line):
            hits.append(('spec_number', m.group(0)))
        return hits


def email_domain_allowed(domain):
    domain = domain.lower()
    if domain.endswith('.invalid'):
        return True
    return any(domain == d or domain.endswith('.' + d) for d in EXAMPLE_DOMAINS)


def ipv4_leaks(text):
    try:
        address = ipaddress.IPv4Address(text)
    except ValueError:
        return False
    if str(address) in ('127.0.0.1', '0.0.0.0'):
        return False
    return not any(address in net for net in DOC_NETWORKS)


def ipv6_leaks(text):
    try:
        address = ipaddress.IPv6Address(text)
    except ValueError:
        return False
    if address.is_loopback or address.is_unspecified:
        return False
    return address not in DOC_V6


class Blocklist:
    """저장소 밖 차단 목록. 값은 메모리에만 있고 출력할 때는 가린다."""

    def __init__(self, path):
        self.path = Path(path)
        plain, ctx = [], []
        text = self.path.read_text(encoding='utf-8')
        for raw in text.split('\n'):
            line = raw.strip()
            if not line or line.startswith('#'):
                continue
            if line.startswith('ctx:'):
                value = line[4:].strip()
                if value:
                    ctx.append(value)
            else:
                plain.append(line)
        self.count = len(plain) + len(ctx)
        self._plain = {form: self._plain_regex(plain, form) for form in ('NFC', 'NFD')}
        self._ctx = {form: self._ctx_regex(ctx, form) for form in ('NFC', 'NFD')}

    @staticmethod
    def _alternation(values, form):
        forms = sorted({unicodedata.normalize(form, v) for v in values}, key=lambda v: (-len(v), v))
        return '|'.join(re.escape(v) for v in forms)

    def _plain_regex(self, values, form):
        if not values:
            return None
        return re.compile(r'(?<![A-Za-z0-9_\-])(?:' + self._alternation(values, form) + r')(?![A-Za-z0-9_\-])', re.I)

    def _ctx_regex(self, values, form):
        if not values:
            return None
        v = '(?:' + self._alternation(values, form) + ')'
        segment = r'(?:(?<=/)' + v + r'(?![A-Za-z0-9_.\-])|(?<![A-Za-z0-9_.\-])' + v + r'(?=/))'
        quoted = r'(?<=["\'])' + v + r'(?=["\'])'
        ident = (r'(?:\b(?:name|unit|units|project|primary_path|ref|target)\s*[:=]\s*|\b(?:context|read|show)\s+|--unit[= ]\s*)'
                 + v + r'(?![A-Za-z0-9_\-])')
        return re.compile('|'.join((segment, quoted, ident)), re.I)

    def matches(self, line):
        """일치한 원문 조각 목록(중복 없음)."""
        found = []
        for form in ('NFC', 'NFD'):
            text = unicodedata.normalize(form, line)
            for regex in (self._plain[form], self._ctx[form]):
                if regex is not None:
                    for m in regex.finditer(text):
                        value = m.group(0)
                        if form == 'NFD':
                            value = unicodedata.normalize('NFC', value)
                        if value not in found:
                            found.append(value)
        return found


def load_allow(path):
    """허용 목록: '상대경로<TAB>규칙<TAB>이유'. 경로는 fnmatch 패턴이고 규칙은 이름 또는 '*'다.

    규칙 자리의 'email=<지문>'은 그 주소 하나만, 'binary=<지문>'은 내용이 그대로인 그 파일만 허용한다.
    이때 경로는 패턴이 아니라 정확한 파일 경로다. 글이 아닌 파일은 지문 없이 허용할 수 없다.
    """
    entries = []
    try:
        text = Path(path).read_text(encoding='utf-8')
    except OSError as exc:
        raise UsageProblem('허용 목록을 읽을 수 없습니다: %s' % exc.__class__.__name__)
    for number, raw in enumerate(text.split('\n'), 1):
        if not raw.strip() or raw.lstrip().startswith('#'):
            continue
        fields = raw.split('\t')
        if len(fields) != 3 or not all(f.strip() for f in fields):
            raise UsageProblem('허용 목록 %d줄: 경로<TAB>규칙<TAB>이유 형식이 아닙니다' % number)
        path_field, rule = fields[0].strip(), fields[1].strip()
        if rule == BINARY_RULE:
            raise UsageProblem('허용 목록 %d줄: 글이 아닌 파일은 binary=<sha256>으로만 허용합니다' % number)
        if '=' in rule and (not (ALLOW_EMAIL.fullmatch(rule) or ALLOW_BINARY.fullmatch(rule)) or re.search(r'[*?\[]', path_field)):
            raise UsageProblem('허용 목록 %d줄: 정확한 경로와 email=<sha256 앞 32자리> 또는 binary=<sha256 앞 32자리>-<뒤 32자리>만 쓸 수 있습니다' % number)
        entries.append((path_field, rule))
    return entries


def is_allowed(finding, allow):
    if finding.rule == BINARY_RULE:
        return (finding.path, 'binary=' + finding.digest) in allow
    names = {'*', finding.rule}
    if finding.rule == 'email':
        names.add('email=' + finding.digest)
    return any(fnmatch.fnmatchcase(finding.path, path) and rule in names for path, rule in allow)


def strip_owner_repo_url(text, owner):
    """파일 본문에서 공개 계정의 저장소 주소 'github.com/<핸들>/' 의 핸들만 지운다."""
    if not owner:
        return text
    return re.sub(r'(?<![A-Za-z0-9_\-.])(github\.com/)' + re.escape(owner) + r'(?=/)', r'\1', text, flags=re.I)


class Scanner:
    def __init__(self, rules, blocklist, owner=None):
        self.rules = rules
        self.blocklist = blocklist
        self.owner = owner

    def scan_text(self, path, text, base_line=1, decoded=False, owner_urls=False):
        findings = []
        for offset, line in enumerate(text.split('\n')):
            number = 0 if decoded else base_line + offset
            for rule, value in self.rules.fail_hits(line):
                digest = email_digest(value) if rule == 'email' else ''
                findings.append(Finding('FAIL', rule, path, number, mask(value), digest))
            if self.blocklist is not None:
                checked = strip_owner_repo_url(line, self.owner) if owner_urls else line
                for value in self.blocklist.matches(checked):
                    findings.append(Finding('FAIL', 'blocklist', path, number, mask(value)))
            for rule, value in self.rules.warn_hits(line):
                findings.append(Finding('WARN', rule, path, number, mask(value)))
        return findings

    def scan_json_values(self, path, raw_text, seen):
        """JSON을 디코드해 키와 문자열 값을 다시 검사한다(\\uXXXX 우회 차단)."""
        try:
            data = json.loads(raw_text)
        except ValueError:
            return []
        findings = []
        stack = [data]
        while stack:
            item = stack.pop()
            if isinstance(item, dict):
                for key, value in item.items():
                    stack.append(key)
                    stack.append(value)
            elif isinstance(item, list):
                stack.extend(item)
            elif isinstance(item, str):
                for found in self.scan_text(path, item, decoded=True):
                    if (found.rule, found.sample, found.digest) not in seen:
                        seen.add((found.rule, found.sample, found.digest))
                        findings.append(found)
        return findings

    def scan_file(self, path, data):
        try:
            text = data.decode('utf-8')
        except UnicodeDecodeError:
            return [Finding('FAIL', BINARY_RULE, path, 0, '-', binary_digest(data))] + self.scan_binary(path, data)
        findings = self.scan_text(path, text, owner_urls=True)
        if path.lower().endswith('.json'):
            seen = {(f.rule, f.sample, f.digest) for f in findings}
            findings.extend(self.scan_json_values(path, text, seen))
        return findings

    def scan_binary(self, path, data):
        """글이 아닌 파일 안의 글자. 허용된 파일에도 적용한다.

        바이트 전체에는 차단 목록만 쓴다(압축된 그림에서는 모양 규칙이 우연히 맞는다).
        """
        findings = []
        if self.blocklist is not None:
            text = strip_owner_repo_url(data.decode('utf-8', errors='replace'), self.owner)
            findings.extend(Finding('FAIL', 'blocklist', path, 0, mask(value)) for value in self.blocklist.matches(text))
        if data[:6] in (b'GIF87a', b'GIF89a'):
            try:
                for block in gif_texts(data):
                    findings.extend(self.scan_text(path, block.decode('utf-8', errors='replace'), decoded=True, owner_urls=True))
            except ValueError:
                findings.append(Finding('FAIL', 'gif_structure', path, 0, '-'))
        return findings

    def scan_path(self, path):
        return self.scan_text(path, path, decoded=True)


def path_rules(rules, relative):
    """경로 모양으로 판정하는 forbidden_file 규칙(루트 기록은 --tree가 미리 건너뛴다)."""
    parts = relative.split('/')
    name = parts[-1]
    found = []
    if len(parts) == 1 and (ROOT_RECORD.fullmatch(name) or name in rules.root_names or name == OVERRIDE_FILE):
        found.append('root file')
    if len(parts) > 1 and (parts[0] in ROOT_RECORD_DIRS or parts[0] in rules.root_dirs):
        found.append('root dir')
    if relative in rules.root_paths:
        found.append('hub data path')
    if any(p in FORBIDDEN_DIRS for p in parts):
        found.append('forbidden dir')
    if name in FORBIDDEN_NAMES or name.endswith(FORBIDDEN_SUFFIXES):
        found.append('forbidden name')
    return [Finding('FAIL', 'forbidden_file', relative, 0, why) for why in found]


def symlink_findings(scanner, relative, target):
    out = [Finding('FAIL', 'symlink', relative, 0, 'link')]
    if os.path.isabs(target):
        out.append(Finding('FAIL', 'symlink', relative, 0, 'absolute target'))
    for found in scanner.scan_text(relative, target, decoded=True):
        out.append(found._replace(rule='symlink_target:' + found.rule))
    return out


def walk_tree(root, scanner, rules):
    """(경로 목록 findings, 파일 수). 루트의 비공개 기록과 .git/은 건너뛴다."""
    findings = []
    count = 0
    for current, dirs, files in os.walk(root, followlinks=False):
        base = Path(current)
        rel_dir = base.relative_to(root).as_posix()
        at_root = rel_dir == '.'
        keep = []
        for name in sorted(dirs):
            relative = name if at_root else rel_dir + '/' + name
            full = base / name
            if name == '.git':
                continue
            if at_root and name in ROOT_RECORD_DIRS:
                continue
            if at_root and name in rules.root_dirs:
                findings.append(Finding('FAIL', 'forbidden_file', relative, 0, 'root dir'))
                continue
            if full.is_symlink():
                findings.extend(symlink_findings(scanner, relative, os.readlink(full)))
                findings.extend(scanner.scan_path(relative))
                continue
            if name in FORBIDDEN_DIRS:
                findings.append(Finding('FAIL', 'forbidden_file', relative, 0, 'forbidden dir'))
                continue
            keep.append(name)
        dirs[:] = keep
        for name in sorted(files):
            relative = name if at_root else rel_dir + '/' + name
            if at_root and ROOT_RECORD.fullmatch(name):
                continue
            full = base / name
            count += 1
            findings.extend(scanner.scan_path(relative))
            if full.is_symlink():
                findings.extend(symlink_findings(scanner, relative, os.readlink(full)))
                continue
            findings.extend(path_rules(rules, relative))
            try:
                data = full.read_bytes()
            except OSError as exc:
                raise UsageProblem('파일을 읽을 수 없습니다: %s (%s)' % (relative, exc.__class__.__name__))
            findings.extend(scanner.scan_file(relative, data))
    return findings, count


def run_git(git_bin, directory, *args, binary=False, ok=(0,)):
    try:
        done = subprocess.run([git_bin, '-C', str(directory)] + list(args), capture_output=True,
                              env=dict(os.environ, GIT_TERMINAL_PROMPT='0', GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull),
                              stdin=subprocess.DEVNULL, timeout=120)
    except (OSError, subprocess.SubprocessError) as exc:
        raise UsageProblem('git을 실행할 수 없습니다: %s' % exc.__class__.__name__)
    if done.returncode not in ok:
        raise UsageProblem('git 명령이 실패했습니다: %s' % ' '.join(args[:2]))
    return done.stdout if binary else done.stdout.decode('utf-8', errors='replace')


def strip_owner(text, owner):
    if not owner:
        return text
    return re.sub(r'(?<![A-Za-z0-9_\-])' + re.escape(owner) + r'(?![A-Za-z0-9_\-])', '', text, flags=re.I)


def git_email_findings(scanner, label, email, owner):
    out = []
    domain = email.rsplit('@', 1)[-1].lower() if '@' in email else ''
    if domain != NOREPLY_DOMAIN and not email_domain_allowed(domain):
        out.append(Finding('FAIL', 'git_email', label, 0, mask(email)))
    local = strip_owner(email.rsplit('@', 1)[0], owner) if '@' in email else email
    if scanner.blocklist is not None:
        for value in scanner.blocklist.matches(local):
            out.append(Finding('FAIL', 'blocklist', label, 0, mask(value)))
    return out


def git_scan(directory, scanner, rules, git_bin, owner, public):
    findings = []
    listing = run_git(git_bin, directory, 'ls-files', '-s', '-z', binary=True).split(b'\0')
    count = 0
    for entry in listing:
        if not entry:
            continue
        meta, _, raw_path = entry.partition(b'\t')
        mode, sha = meta.split()[0].decode(), meta.split()[1].decode()
        relative = raw_path.decode('utf-8', errors='replace')
        count += 1
        findings.extend(scanner.scan_path(relative))
        findings.extend(path_rules(rules, relative))
        if mode == '160000':
            findings.append(Finding('WARN', 'gitlink', relative, 0, 'submodule'))
            continue
        data = run_git(git_bin, directory, 'cat-file', 'blob', sha, binary=True)
        if mode == '120000':
            findings.extend(symlink_findings(scanner, relative, data.decode('utf-8', errors='replace')))
            continue
        findings.extend(scanner.scan_file(relative, data))
    log = run_git(git_bin, directory, 'log', '--all', '--format=%H%x1f%an%x1f%ae%x1f%cn%x1f%ce%x1f%B%x1e', ok=(0, 128))
    commits = [c for c in log.split('\x1e') if c.strip()]
    for index, commit in enumerate(commits, 1):
        fields = commit.strip('\n').split('\x1f')
        if len(fields) < 6:
            continue
        _, an, ae, cn, ce, message = fields[:6]
        label = 'commit#%d' % index
        for who, name, email in (('author', an, ae), ('committer', cn, ce)):
            # The public handle may be the commit identity itself; anything beyond an exact match is still scanned.
            if not (owner and name.strip().casefold() == owner.casefold()):
                findings.extend(scanner.scan_text('%s:%s-name' % (label, who), name, decoded=True))
            if not (who == 'committer' and (name, email) == GITHUB_COMMITTER):
                findings.extend(git_email_findings(scanner, '%s:%s-email' % (label, who), email, owner))
        findings.extend(scanner.scan_text('%s:message' % label, message))
    refs = run_git(git_bin, directory, 'for-each-ref', '--format=%(refname)').split('\n')
    for ref in refs:
        if ref:
            findings.extend(scanner.scan_text('ref', ref, decoded=True))
    urls = run_git(git_bin, directory, 'config', '--get-regexp', r'^remote\..*\.(push)?url$', ok=(0, 1))
    for line in urls.split('\n'):
        if not line.strip():
            continue
        url = line.split(None, 1)[-1]
        cleaned = strip_owner(url, owner)
        shape_only = Scanner(scanner.rules, None)
        findings.extend(f._replace(path='remote') for f in shape_only.scan_text('remote', cleaned, decoded=True))
        if scanner.blocklist is not None:
            for value in scanner.blocklist.matches(cleaned):
                findings.append(Finding('FAIL' if public else 'WARN', 'remote_owner', 'remote', 0, mask(value)))
    total = len(commits)
    findings.append(Finding('INFO', 'commit_count', '-', 0, str(total)))
    if total != 1:
        findings.append(Finding('WARN', 'commit_count', '-', 0, '첫 푸시는 커밋 1개를 기대합니다(현재 %d개)' % total))
    return findings, count


def format_line(f):
    where = f.path if not f.line else '%s:%d' % (f.path, f.line)
    return '%s %s %s %s' % (f.level, f.rule, where, f.sample)


def build_parser():
    parser = argparse.ArgumentParser(prog='leak_check.py', description='공개 저장소 유출 검사')
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--tree', metavar='DIR')
    mode.add_argument('--git', metavar='DIR')
    parser.add_argument('--blocklist', metavar='PATH')
    parser.add_argument('--require-blocklist', action='store_true')
    parser.add_argument('--allow-no-blocklist', action='store_true')
    parser.add_argument('--allow-file', metavar='PATH')
    parser.add_argument('--git-bin', metavar='PATH', default=DEFAULT_GIT)
    parser.add_argument('--owner', metavar='HANDLE')
    parser.add_argument('--public', action='store_true')
    parser.add_argument('--json', action='store_true')
    return parser


def inside(path, root):
    path, root = os.path.realpath(path), os.path.realpath(root)
    return path == root or path.startswith(root.rstrip('/') + '/')


def execute(args):
    target = Path(args.tree or args.git)
    if not target.is_dir():
        raise UsageProblem('검사 대상 폴더가 없습니다')
    if args.require_blocklist and args.allow_no_blocklist:
        raise UsageProblem('--require-blocklist와 --allow-no-blocklist는 함께 쓸 수 없습니다')
    defaults = read_defaults()
    rules = Rules(defaults)
    blocklist_path = args.blocklist or os.environ.get(BLOCKLIST_ENV)
    blocklist = None
    if blocklist_path and Path(blocklist_path).is_file():
        if inside(blocklist_path, target):
            raise UsageProblem('차단 목록이 검사 대상 트리 안에 있습니다. 저장소 밖에 두십시오')
        try:
            blocklist = Blocklist(blocklist_path)
        except (OSError, UnicodeDecodeError) as exc:
            raise UsageProblem('차단 목록을 읽을 수 없습니다: %s' % exc.__class__.__name__)
    if blocklist is None:
        if args.require_blocklist:
            raise BlocklistRequired('차단 목록이 필요하지만 없습니다')
        sys.stderr.write('경고: 개인 차단 목록 미적용(모양 규칙만 검사합니다)\n')
    allow = load_allow(args.allow_file or DEFAULT_ALLOW)
    scanner = Scanner(rules, blocklist, args.owner)
    if args.git:
        git_bin = args.git_bin if os.path.isfile(args.git_bin) else (shutil.which('git') or args.git_bin)
        raw, files = git_scan(target, scanner, rules, git_bin, args.owner, args.public)
    else:
        raw, files = walk_tree(target, scanner, rules)
    findings, allowed = [], 0
    for f in sorted(set(raw), key=lambda f: (f.path, f.line, f.rule, f.level, f.sample)):
        if f.level in ('FAIL', 'WARN') and is_allowed(f, allow):
            allowed += 1
        else:
            findings.append(f)
    return findings, files, allowed, blocklist


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        findings, files, allowed, blocklist = execute(args)
    except BlocklistRequired as exc:
        sys.stderr.write('%s\n' % exc)
        return 3
    except UsageProblem as exc:
        sys.stderr.write('leak_check: %s\n' % exc)
        return 2
    fails = sum(1 for f in findings if f.level == 'FAIL')
    warns = sum(1 for f in findings if f.level == 'WARN')
    applied = 'applied(%d)' % blocklist.count if blocklist is not None else 'not-applied'
    summary = dict(fail=fails, warn=warns, files=files, allowed=allowed, blocklist=applied, mode='git' if args.git else 'tree')
    if args.json:
        sys.stdout.write(json.dumps(dict(summary=summary, findings=[{k: v for k, v in f._asdict().items() if k != 'digest'} for f in findings]), ensure_ascii=False) + '\n')
    else:
        for f in findings:
            sys.stdout.write(format_line(f) + '\n')
        sys.stdout.write('요약: FAIL %d, WARN %d, 파일 %d, 허용 %d, 차단 목록 %s\n' % (fails, warns, files, allowed, applied))
    return 1 if fails else 0


if __name__ == '__main__':
    sys.exit(main())

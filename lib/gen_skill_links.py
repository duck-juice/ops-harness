#!/usr/bin/env python3
# lib/gen_skill_links.py — 허브의 스킬을 허브 안 스킬 루트에 상대 디렉터리 심링크로 노출한다
#   (bin/gen-skill-links 본체).
#
# 원칙:
#  - 허브 루트·스킬 루트·링크 대상은 인자가 아니라 배치(harness_layout)에서 구한다.
#    대상은 claude_skills_dir, agents_skills_dir 두 곳이고, 홈 폴더에는 아무것도 쓰지 않는다.
#  - 발견: <skills_dir>/.claude-plugin/marketplace.json이 있으면 거기 적힌 묶음만, 없으면
#    <skills_dir>/<묶음>/skills/<스킬>/SKILL.md를 스캔한다. 여기에 <코어>/skills/<스킬>을
#    묶음 'session-manager'로 더한다. 스킬 원본은 읽기만 한다.
#  - 링크는 스킬 디렉터리째로 만든다(디렉터리 안 SKILL.md만 링크하면 Codex가 그 스킬을 버린다).
#    링크 값은 상대 경로이고 링크 이름은 <묶음>-<스킬>이다.
#  - 대장(ledger_dir 아래 skill-links.json)에 적힌 링크만 교체·제거한다. 대장에 없는 사용자
#    링크와 실제 디렉터리는 경고 후 건너뛰고 대장에 넣지 않는다. 멱등: 2회째는 변경 0건.
#  - --claude-core-links off는 claude_skills_dir에서 코어 스킬 링크만 뺀다(Claude Code 플러그인이 같은 스킬을 줄 때
#    중복을 없앤다). 선택은 대장에 남아 다음 실행과 init이 링크를 되살리지 않는다. on으로 되돌린다.
#  - 링크를 건드리기 전에 대장 출력부터 연다. 상태 디렉터리가 없으면 아무것도 쓰지 않고 실패한다.
import json
import os
import re
import secrets
import sys

import harness_layout
from harness_paths import canonical
from ops_runtime_core import FixedHarnessOutput, RuntimeFailure, hub_layout, read_harness_input_bytes

CORE_BUNDLE = 'session-manager'
LEDGER_KIND = 'skill_links'
LEDGER_VERSION = 1
TARGET_KEYS = ('claude_skills_dir', 'agents_skills_dir')
NAME_RE = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]*')
CLAUDE_KEY = 'claude_skills_dir'
CHOICE_KEY = 'claude_core_links'  # ledger key; absent means on, so older ledgers and cores agree
USAGE = '사용법: gen-skill-links [--dry-run] [--claude-core-links on|off]\n'


class GenError(Exception):
    pass


def _check_name(value, what):
    if type(value) is not str or not NAME_RE.fullmatch(value):
        raise GenError('%s 이름이 올바르지 않다: %r' % (what, value))
    return value


def load_plugins(skills_root):
    """marketplace.json에서 (plugin_name, plugin_dir) 목록을 뽑는다."""
    mp = os.path.join(skills_root, '.claude-plugin', 'marketplace.json')
    try:
        with open(mp, 'r', encoding='utf-8') as f:
            data = json.load(f)
    except OSError as e:
        raise GenError('marketplace.json을 읽지 못했다: %s' % e.strerror)
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        raise GenError('marketplace.json 파싱 실패: %s' % e)
    if not isinstance(data, dict) or not isinstance(data.get('plugins'), list):
        raise GenError('marketplace.json에 plugins 배열이 없다.')

    out = []
    for p in data['plugins']:
        if not isinstance(p, dict):
            continue
        name = (p.get('name') or '').strip() if isinstance(p.get('name'), str) else ''
        src = (p.get('source') or '').strip() if isinstance(p.get('source'), str) else ''
        if not name or not src:
            continue
        pdir = os.path.normpath(os.path.join(skills_root, src))
        if not os.path.isdir(pdir):
            continue
        out.append((_check_name(name, '묶음'), pdir))
    return out


def scan_bundles(skills_root):
    """marketplace.json이 없을 때: <skills_root>/<묶음> 디렉터리를 (이름, 경로)로 센다. 점 디렉터리는 뺀다."""
    if not os.path.isdir(skills_root):
        return []
    out = []
    for name in sorted(os.listdir(skills_root)):
        if name.startswith('.'):
            continue
        path = os.path.join(skills_root, name)
        if not os.path.isdir(path):
            continue
        if not NAME_RE.fullmatch(name):
            sys.stderr.write('  경고: 묶음 이름이 올바르지 않아 건너뜀: %r\n' % name)
            continue
        out.append((name, path))
    return out


def _skills_in(bundle, bundle_dir, skills_subdir):
    items = []
    if not os.path.isdir(skills_subdir):
        return items
    for skill in sorted(os.listdir(skills_subdir)):
        if skill.startswith('.'):
            continue
        d = os.path.join(skills_subdir, skill)
        if not os.path.isdir(d) or not os.path.isfile(os.path.join(d, 'SKILL.md')):
            continue
        if not NAME_RE.fullmatch(skill):
            sys.stderr.write('  경고: 스킬 이름이 올바르지 않아 건너뜀: %s/%r\n' % (bundle, skill))
            continue
        items.append((bundle, skill, os.path.realpath(d)))
    return items


def discover(skills_root, core_dir):
    """링크 대상 [(묶음, 스킬, 스킬 디렉터리 실경로)]를 결정적 순서로 만든다."""
    marketplace = os.path.join(skills_root, '.claude-plugin', 'marketplace.json')
    bundles = load_plugins(skills_root) if os.path.exists(marketplace) else scan_bundles(skills_root)
    items = []
    for name, pdir in bundles:
        items.extend(_skills_in(name, pdir, os.path.join(pdir, 'skills')))
    items.extend(_skills_in(CORE_BUNDLE, str(core_dir), os.path.join(str(core_dir), 'skills')))
    items.sort()
    return items


def target_dirs(layout):
    """링크를 만드는 폴더(허브 상대 경로). 두 키가 같은 폴더면 한 번만 센다."""
    return list(dict.fromkeys(layout.rel(key) for key in TARGET_KEYS))


def flat_name(bundle, skill):
    return '%s-%s' % (bundle, skill)


def check_collisions(items):
    """평면 이름이 같은 두 스킬이 있으면 쓰기 전에 오류로 끝낸다."""
    seen = {}
    for bundle, skill, src in items:
        name = flat_name(bundle, skill)
        if name in seen:
            other = seen[name]
            raise GenError('링크 이름 충돌: %s  (%s/%s 와 %s/%s)' % (name, other[0], other[1], bundle, skill))
        seen[name] = (bundle, skill)


def _reaches(path, places, spelled):
    """path의 실경로나 그 조상이 places 중 하나인가: 같은 inode, spelled면 대소문자·NFC/NFD만 다른 실경로도."""
    marks = set()
    for place in places:
        real = os.path.realpath(place)
        marks.add(canonical(real) if spelled else real)
        if os.path.exists(real):
            marks.add((os.stat(real).st_dev, os.stat(real).st_ino))
    path = os.path.realpath(path)
    while True:
        info = os.stat(path) if os.path.exists(path) else None
        if (canonical(path) if spelled else path) in marks or (info is not None and (info.st_dev, info.st_ino) in marks):
            return True
        if os.path.dirname(path) == path:
            return False
        path = os.path.dirname(path)


def _inside(parent, child):
    # 허브 루트를 디스크와 다른 철자로 받아도 같은 폴더(inode)면 안이다. 철자만으로 넓히지는 않는다.
    return _reaches(child, [parent], spelled=False)


def _reserved_target(root_real, layout, target):
    """S5: 링크를 만들 폴더의 실경로가 예약 경로(코어·상태·등록부 등)이거나 그 안이면 True.

    코어는 allow_core_writes=yes일 때만 빠진다(배치 검증의 코어 쓰기 예외와 같은 규칙).
    """
    items = [layout.rel(k) for k in harness_layout.RESERVED_KEYS] + [harness_layout.OVERRIDE_NAME]
    if layout.core_rel() is not None and not layout.allow_core_writes:
        items.append(layout.core_rel())
    return _reaches(target, [os.path.join(root_real, item) for item in items], spelled=True)


def _ledger_names(value, where):
    if not isinstance(value, list):
        raise GenError('대장 형식이 올바르지 않다: %s' % where)
    names = []
    for item in value:
        if type(item) is not str or not NAME_RE.fullmatch(item):
            raise GenError('대장 형식이 올바르지 않다: %s' % where)
        names.append(item)
    return names


def parse_ledger(raw):
    """대장 바이트 → {대상: [링크 이름]}. 없으면 빈 값, 손상이면 오류(소유 정보를 잃지 않으려고)."""
    if raw is None:
        return {}
    try:
        data = json.loads(raw.decode('utf-8'))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise GenError('대장이 손상됐다: skill-links.json을 확인하라.')
    if not isinstance(data, dict) or data.get('version') != LEDGER_VERSION or not isinstance(data.get('targets'), dict):
        raise GenError('대장 형식이 올바르지 않다: version 또는 targets')
    out = {}
    for target, entry in data['targets'].items():
        if type(target) is not str or not isinstance(entry, dict):
            raise GenError('대장 형식이 올바르지 않다: targets')
        out[target] = _ledger_names(entry.get('links'), target)
    return out


def parse_core_links_off(raw):
    """대장에 남은 선택: claude_skills_dir에 코어 스킬 링크를 만들지 않으면 True."""
    if raw is None:
        return False
    value = json.loads(raw.decode('utf-8')).get(CHOICE_KEY, 'on')
    if value not in ('on', 'off'):
        raise GenError('대장 형식이 올바르지 않다: %s' % CHOICE_KEY)
    return value == 'off'


def items_for(rel, items, layout, core_off):
    """한 대상 폴더에 링크할 스킬. 코어 스킬은 off일 때 claude_skills_dir에서만 빠진다."""
    if core_off and rel == layout.rel(CLAUDE_KEY):
        return [item for item in items if item[0] != CORE_BUNDLE]
    return items


def render_ledger(owned, core_off=False):
    targets = {t: {'links': sorted(set(names))} for t, names in sorted(owned.items())}
    value = {'version': LEDGER_VERSION, 'targets': targets}
    if core_off:
        value[CHOICE_KEY] = 'off'
    text = json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True)
    return (text + '\n').encode('utf-8')


def _relative_link(src_real, parent_real):
    return os.path.relpath(src_real, parent_real)


def _replace_link(link, expected):
    """같은 디렉터리에 임시 링크를 만들어 rename으로 바꾼다. 중간 상태가 보이지 않는다."""
    tmp = os.path.join(os.path.dirname(link), '.%s.tmp-%s' % (os.path.basename(link), secrets.token_hex(6)))
    os.symlink(expected, tmp)
    try:
        os.replace(tmp, link)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def sync_target(target_dir, items, owned_before, dry_run):
    """한 대상 폴더를 items에 맞춘다. (created, updated, removed, kept, owned_after) 반환.

    owned_after는 이번 실행 뒤 이 도구가 소유한다고 확신하는 링크 이름이다(건너뛴 항목은 넣지 않는다).
    """
    created, updated, removed, kept = [], [], [], []
    owned_after = set()
    parent_real = os.path.realpath(target_dir)
    want = {flat_name(b, s): src for b, s, src in items}

    for name, src in sorted(want.items()):
        link = os.path.join(target_dir, name)
        expected = _relative_link(src, parent_real)
        if os.path.islink(link):
            current = os.readlink(link)
            if current == expected:
                kept.append(name)
                owned_after.add(name)
                continue
            if name in owned_before:
                if not dry_run:
                    _replace_link(link, expected)
                updated.append(name)
                owned_after.add(name)
                continue
            sys.stderr.write('  경고: %s 는 이 도구가 만든 링크가 아니다 — 건너뜀\n' % link)
            continue
        if os.path.lexists(link):
            sys.stderr.write('  경고: %s 는 심링크가 아니다 — 건너뜀\n' % link)
            continue
        if not dry_run:
            os.makedirs(target_dir, exist_ok=True)
            os.symlink(expected, link)
        created.append(name)
        owned_after.add(name)

    # 대장에 있으나 이번 목록에 없는 링크만 제거한다. 손으로 넣은 것은 대장에 없다.
    for name in sorted(owned_before - set(want)):
        link = os.path.join(target_dir, name)
        if os.path.islink(link):
            if not dry_run:
                os.unlink(link)
            removed.append(name)
        elif os.path.lexists(link):
            sys.stderr.write('  경고: %s 는 심링크가 아니다 — 대장에서만 뺀다\n' % link)
    return created, updated, removed, kept, owned_after


def link_problems(root, layout, owned, core_off=False):
    """원장과 실제 링크가 다른 점을 한 줄씩 돌려준다. 읽기만 한다(doctor가 쓴다)."""
    items = discover(str(layout.path('skills_dir')), harness_layout.core_dir())
    problems = []
    for rel in target_dirs(layout):
        want = {flat_name(b, s): src for b, s, src in items_for(rel, items, layout, core_off)}
        folder = os.path.join(str(root), rel)
        for name in sorted(set(want) | set(owned.get(rel, ()))):
            link = os.path.join(folder, name)
            if not os.path.lexists(link):
                problems.append('missing %s/%s' % (rel, name))
            elif os.path.islink(link) and not os.path.exists(link):
                problems.append('broken %s/%s' % (rel, name))
            elif name not in want:
                problems.append('stale %s/%s' % (rel, name))
            elif os.path.realpath(link) != want[name]:
                problems.append('%s/%s leads elsewhere' % (rel, name))
    return problems


def _open_ledger(root, layout, dry_run):
    """대장 출력을 연다. 상태 폴더(경로의 첫 세그먼트)가 없으면 실패한다. dry-run은 만들지 않는다."""
    first = layout.output_rel(LEDGER_KIND).split('/')[0]
    if not os.path.isdir(os.path.join(str(root), first)):
        raise GenError('상태 폴더가 없다: %s — 먼저 만들어야 한다.' % first)
    try:
        output = FixedHarnessOutput(str(root), LEDGER_KIND, create_parents=not dry_run)
        output.__enter__()
    except RuntimeFailure as exc:
        if dry_run and not os.path.lexists(os.path.join(str(root), layout.rel('ledger_dir'))):
            return None
        raise GenError('대장 위치를 쓸 수 없다: %s' % exc)
    return output


def _read_ledger(root):
    try:
        return read_harness_input_bytes(str(root), LEDGER_KIND)
    except RuntimeFailure as exc:
        raise GenError('대장을 읽지 못했다: %s' % exc)


def run(root, dry_run, choice=None):
    layout = hub_layout(root)
    root_real = os.path.realpath(str(root))
    core_dir = harness_layout.core_dir()

    targets = target_dirs(layout)
    if choice == 'off' and len(targets) < len(TARGET_KEYS):
        raise GenError('이 배치는 두 에이전트가 같은 스킬 폴더를 쓴다: 코어 스킬 링크를 빼면 다른 에이전트도 잃는다.')
    for rel in targets:
        if not _inside(root_real, os.path.join(root_real, rel)):
            raise GenError('스킬 대상이 허브 밖으로 빠진다: %s' % rel)
        if _reserved_target(root_real, layout, os.path.join(root_real, rel)):
            raise GenError('스킬 대상이 예약 경로(코어·상태·등록부 등) 안으로 풀린다: %s' % rel)

    items = discover(str(layout.path('skills_dir')), core_dir)
    if not items:
        raise GenError('링크할 스킬을 찾지 못했다.')
    check_collisions(items)

    tag = '[dry-run] ' if dry_run else ''
    output = _open_ledger(root, layout, dry_run)
    try:
        raw = _read_ledger(root)
        owned = parse_ledger(raw)
        was_off = parse_core_links_off(raw)
        core_off = was_off if choice is None else choice == 'off'
        before_bytes = render_ledger(owned, was_off) if owned else None
        print('%s스킬 링크 %d개 · 대상 %d곳' % (tag, len(items), len(targets)))
        for bundle, skill, src in items:
            print('  %s/%s  ←  %s' % (bundle, skill, os.path.relpath(src, root_real)))

        total = 0
        try:
            for rel in targets:
                c, u, r, k, after = sync_target(os.path.join(root_real, rel), items_for(rel, items, layout, core_off),
                                               set(owned.get(rel, ())), dry_run)
                owned[rel] = sorted(after)
                total += len(c) + len(u) + len(r)
                parts = ['유지 %d' % len(k)]
                if c:
                    parts.append('생성 %d' % len(c))
                if u:
                    parts.append('교체 %d' % len(u))
                if r:
                    parts.append('제거 %d' % len(r))
                print('%s%-18s —  %s' % (tag, rel, ' · '.join(parts)))
                for n in c:
                    print('    + %s' % n)
                for n in u:
                    print('    ~ %s' % n)
                for n in r:
                    print('    - %s' % n)
        finally:
            # 중간에 실패해도 이미 만든 링크는 대장에 남긴다(다음 실행이 소유로 알아본다).
            if not dry_run and output is not None:
                payload = render_ledger(owned, core_off)
                if payload != before_bytes:
                    output.atomic(payload)
        if core_off:
            print('%s%s에는 코어 스킬을 링크하지 않는다(--claude-core-links on으로 되돌린다)' % (tag, layout.rel(CLAUDE_KEY)))
        print('%s변경 %d건' % (tag, total))
    finally:
        if output is not None:
            output.__exit__(None, None, None)
    return 0


def main(argv):
    args = list(argv[1:])
    dry_run = False
    choice = None
    while args:
        arg = args.pop(0)
        if arg == '--dry-run':
            dry_run = True
        elif arg == '--claude-core-links' and choice is None and args and args[0] in ('on', 'off'):
            choice = args.pop(0)
        else:
            sys.stderr.write(USAGE)
            return 2
    try:
        root = harness_layout.hub_root(entrypoint=argv[0] if argv and argv[0] else None)
        return run(root, dry_run, choice)
    except GenError as exc:
        sys.stderr.write('오류: %s\n' % exc)
        return 1
    except (RuntimeFailure, harness_layout.LayoutError, OSError) as exc:
        sys.stderr.write('오류: %s\n' % exc)
        return 1


if __name__ == '__main__':
    sys.exit(main(sys.argv))

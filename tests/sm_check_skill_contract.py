#!/usr/bin/env python3
"""opener·closer SKILL.md 정적 계약 점검(직접 실행형, test_sm_check_skill_contract.py가 감싼다).

- 실행 파일은 스킬 디렉터리 실제 경로 기준 `../../bin/`으로만 부른다. 그 경로의 파일이 실제로 있다.
- 인자를 붙인 ops·sm-* 호출(코드 스팬·코드 블록)은 모두 그 접두를 쓴다. 코어 폴더 이름을 적지 않는다.
- 스캔은 소비만 하고, 허브 기록 위치는 sm-handoff-target 출력을 따른다.
- v2 보호 읽기·쓰기 계약 문구가 남아 있다.

실행: python3 -B tests/sm_check_skill_contract.py
"""
from pathlib import Path
import re
import sys

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parents[1]
SKILLS = REPO / 'skills'
PREFIX = '../../bin/'
RULE = '이 SKILL.md가 있는 스킬 디렉터리의 실제 경로(심링크를 해제한 경로) 기준'
COMMAND = re.compile(r'^(?:ops|sm-[a-z0-9-]+)(?:\s|$)')
SPAN = re.compile(r'`([^`\n]+)`')
PASS = 0
FAIL = 0


def check(name, ok, detail=''):
    global PASS, FAIL
    if ok:
        PASS += 1
    else:
        FAIL += 1
        print('FAIL %s %s' % (name, detail))


def invocations(text):
    """Command-like strings: inline code spans and lines inside fenced code blocks."""
    items = []
    fenced = False
    for line in text.splitlines():
        if line.startswith('```'):
            fenced = not fenced
            continue
        if fenced:
            items.append(line.strip())
        else:
            items.extend(match.group(1).strip() for match in SPAN.finditer(line))
    return items


def bin_contract(name, text, skill_dir):
    check(name + ': ../../bin 규칙 문장', RULE in text)
    check(name + ': 코어 폴더 이름 없음', '.ops-' + 'harness' not in text)
    bare = [item for item in invocations(text) if COMMAND.match(item) and ' ' in item]
    check(name + ': 인자 있는 ops·sm-* 호출은 접두 사용', not bare, repr(bare[:3]))
    stray = [m.start() for m in re.finditer(r'bin/', text) if text[max(0, m.start() - len('../../')):m.start()] != '../../']
    check(name + ': ../../bin/ 밖의 bin/ 언급 없음', not stray, repr(stray[:3]))
    tools = sorted(set(re.findall(re.escape(PREFIX) + r'((?:ops|sm-[a-z0-9-]+))\b', text)))
    check(name + ': 접두 호출 존재', bool(tools))
    for tool in tools:
        # Resolve from the skill directory's real path, as the agent is told to.
        target = (skill_dir.resolve() / PREFIX / tool).resolve()
        check('%s: %s%s 실재' % (name, PREFIX, tool), target.is_file() and target.parent == (REPO / 'bin').resolve())
    return tools


opener_path = SKILLS / 'opener' / 'SKILL.md'
closer_path = SKILLS / 'closer' / 'SKILL.md'
opener = opener_path.read_text(encoding='utf-8')
closer = closer_path.read_text(encoding='utf-8')

opener_tools = bin_contract('opener', opener, opener_path.parent)
closer_tools = bin_contract('closer', closer, closer_path.parent)
for tool in ('ops', 'sm-ctx4', 'sm-decisions', 'sm-read', 'sm-hub-signals', 'sm-brief', 'sm-handoff-target'):
    check('opener: %s 호출' % tool, tool in opener_tools)
for tool in ('sm-handoff-target', 'sm-context-write', 'sm-decision-write', 'sm-logblock', 'sm-rollover',
             'sm-ctx-size', 'sm-registry-sync', 'sm-label'):
    check('closer: %s 호출' % tool, tool in closer_tools)

# 스캔은 소비만 한다. 정기 실행 방식·시각을 문서가 약속하지 않는다.
for phrase in ('### 6단계 — 레지스트리 스캔 기록', '`REGISTRY.md`', '스캔을 실행하지 않는다',
               '현재 registry revision과 다르거나 형식이 불명이면 unknown'):
    check('opener 스캔 문구 %r' % phrase, phrase in opener)
check('opener: 고정 실행 시각 없음', re.search(r'\b\d{1,2}:\d{2}\b', opener) is None)
check('closer: ops scan 자동 실행 안 함', 'ops scan을 자동 실행하지 않는다' in closer)
check('closer: 등록부·보고서 무수정', '등록부(registry.yaml)와 스캔 보고서(REGISTRY.md)를 수정하지 않는다' in closer)

# 허브 기록 위치는 배치가 정하고 sm-handoff-target이 알려 준다. 루트 포인터 개념은 없다.
for name, text in (('opener', opener), ('closer', closer)):
    check(name + ': 허브 인계 위치 = sm-handoff-target --hub 출력', PREFIX + 'sm-handoff-target <허브 루트> --hub' in text)
    check(name + ': 허브 루트 규칙', 'OPS_HUB_ROOT' in text and '코어 디렉터리의 부모' in text)
    check(name + ': 루트 포인터 문구 없음', '포인터다' not in text)
check('closer: ## 기록 위치 확정', '## 기록 위치 확정' in closer)
check('closer: 커밋은 선택·git 밖이면 하지 않음', '커밋은 선택 단계다' in closer and 'git 저장소가 아니면 커밋하지 않고' in closer)
check('opener: 허브 필수 필드 9개', '8개다' in opener and '9개다' in opener)
check('opener: 검토 큐는 덮어쓰기 경로만', 'SM_REVIEW_REPORTS_PATH' in opener and '코어 안에 두지 않는다' in opener)

# v2 entry, protected bodies, write gating, shared labels, no implicit fallback.
for phrase in ('ops read', 'schema 주 번호 2', 'missing_root', 'over_limit',
               '실패 후 registry 직조회', 'manifest는 읽기 권한이 아니다'):
    check('opener v2 %r' % phrase, phrase in opener)
for phrase in ('O_EXCL', 'lock_timeout_seconds', 'max+1', 'CONTEXT.archive.md',
               'high handoff 쓰기를 항상 차단', '쓰기 0', 'registry_revision'):
    check('closer v2 %r' % phrase, phrase in closer)

print('skill_contract: PASS %d / FAIL %d' % (PASS, FAIL))
sys.exit(1 if FAIL else 0)

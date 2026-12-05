#!/usr/bin/env python3
"""opener·closer·setup SKILL.md 정적 계약 점검(직접 실행형, test_sm_check_skill_contract.py가 감싼다).

- 실행 파일은 스킬 디렉터리 실제 경로 기준 `../../bin/`으로만 부른다. 그 경로의 파일이 실제로 있다.
- 인자를 붙인 ops·sm-* 호출(코드 스팬·코드 블록)은 모두 그 접두를 쓴다. 코어 폴더 이름을 적지 않는다.
- 스캔은 소비만 하고, 허브 기록 위치는 sm-handoff-target 출력을 따른다.
- v2 보호 읽기·쓰기 계약 문구가 남아 있다.
- setup은 등록을 add-unit 하나로 하고, 건별 확인·본문 무열람·세팅 상태 기록 문구를 담는다.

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

# 세팅 스킬: 같은 실행 파일 규칙, 등록은 add-unit 하나, 건별 확인, 본문 무열람, 상태 기록 명령.
setup_path = SKILLS / 'setup' / 'SKILL.md'
setup = setup_path.read_text(encoding='utf-8')
check('setup: 머리말 name', re.search(r'\A---\nname: setup\ndescription: "[^"\n]+"\n---\n', setup) is not None)
setup_tools = bin_contract('setup', setup, setup_path.parent)
for tool in ('ops', 'sm-handoff-target', 'sm-context-write', 'sm-logblock'):
    check('setup: %s 호출' % tool, tool in setup_tools)
check('setup: 허브 루트 규칙', 'OPS_HUB_ROOT' in setup and '코어 디렉터리의 부모' in setup)
for phrase in ('ops bootstrap --json', 'data.setup.state', 'pending', 'deferred',
               PREFIX + 'ops setup --later --confirmed', PREFIX + 'ops setup --complete --confirmed',
               PREFIX + 'ops self-check', PREFIX + 'ops verify --env-contract', PREFIX + 'gen-skill-links --dry-run',
               PREFIX + 'ops add-unit --json --dry-run', '--scaffold --confirmed', PREFIX + 'ops scan',
               'data.hub_root', 'data.projects_dir', '질문은 한 번에 하나', '건별로 확인',
               '프로젝트 파일 내용을 읽지 않는다', '등록부 파일을 직접 열거나 고치지 않는다', '우회하지 않는다',
               '지우지 않는다', '덮어쓰거나 합치지 않는다', '허브 루트', 'W_MISSING_ROOT'):
    check('setup 문구 %r' % phrase, phrase in setup)
for level in ('`low`', '`med`', '`high`'):
    check('setup: 민감도 %s 설명' % level, re.search(r'^- %s: \S' % re.escape(level), setup, re.M) is not None)
check('setup: 고정 날짜 없음', re.search(r'\b\d{4}-\d{2}-\d{2}\b', setup) is None)
check('opener: 세팅 신호가 브리핑보다 먼저', 'data.setup.state' in opener and 'session-manager-setup' in opener)
# CF2a: 링크 이름과 머리말 이름을 함께 적는다(머리말 name으로 스킬을 보는 에이전트가 있다).
for line in [line for line in opener.splitlines() if 'session-manager-setup' in line]:
    check('opener: 세팅 스킬 두 이름', '`setup`' in line, line[:80])

# CF4: 등록 이름과 경로는 따로 다룬다. 스캔 후보는 그 path를 그대로 쓰고, scaffold의 폴더 생성은 확인한다.
step4 = setup[setup.index('### 4. 등록'):setup.index('### 5. 첫 기록')]
for phrase in ('`primary_path`는 스캔 후보의 `path` 그대로', '등록 이름과 무관', '옮긴 위치',
               '`--scaffold`는 폴더가 없을 때 새 폴더를 만든다', '`data.scaffold.created`',
               '의도한 것인지 사용자에게 확인'):
    check('setup 등록 경로 %r' % phrase, phrase in step4)
check('setup: 경로를 이름으로 만들라는 문장 없음', '경로는 `<projects_dir>/<이름>`이다' not in setup)

# C11: 같은 디스크 확인, 목적지가 없을 때만 mv -n, 옮긴 뒤 확인.
step3 = setup[setup.index('### 3. 프로젝트 모으기'):setup.index('### 4. 등록')]
for phrase in ('같은 디스크', 'stat -c %d', 'stat -f %d', 'mv -n', '복사 뒤 원본 삭제', '이번에는 옮기지 않',
               '원래 위치가 없어지고 새 위치가 생겼는지'):
    check('setup 이동 %r' % phrase, phrase in step3)
check('setup: 확인 없는 mv 없음', re.search(r'(?<![\w-])mv (?!-n)', setup) is None)

# CF3: scan의 보고서 쓰기는 확인 없이 한다.
rules = setup[setup.index('## 규칙'):setup.index('## 중간에 끊겼을 때')]
check('setup: scan 보고서 쓰기는 확인 없이',
      re.search(r'`\.\./\.\./bin/ops scan`이 상태 폴더의 보고서를 새로 쓰는 것은 확인 없이 해도 된다', rules) is not None)

# CD3·C2: 편집할 수 있는 등록부 모양과 그 오류의 안내, bootstrap 상한.
for phrase in ('`registry text shape is not editable`', 'LF 줄 끝', '최상위 블록 매핑', '블록 목록이거나 빈 `[]`',
               '값을 바꿔 다시 시도하지 않고 사용자에게 알린다', 'bootstrap 응답'):
    check('setup 등록 오류 %r' % phrase, phrase in step4)

# A4: 기록 도구는 정해진 에이전트 계열만 받는다. 첫 기록 전에 라벨을 확인하고, 거부되면 알리고 건너뛴다.
step5 = setup[setup.index('### 5. 첫 기록'):setup.index('### 6. 완료 표시')]
label_check = step5.find(PREFIX + 'sm-label --strict')
check('setup: 첫 기록 전 sm-label --strict 확인', 0 <= label_check < step5.find(PREFIX + 'sm-context-write'))
for phrase in ('사실대로 알리', '첫 기록을 건너뛰고', '완료 표시', '첫 기록 없이도', '`--dry-run`'):
    check('setup 첫 기록 라벨 %r' % phrase, phrase in step5)
force = [line for line in setup.splitlines() if '--force-unknown' in line]
check('setup: --force-unknown은 쓰지 않는다고만 적음', all('쓰지 않는다' in line for line in force), repr(force[:2]))
report = setup[setup.index('## 완료 보고'):]
for phrase in ('첫 기록은 남기지 못했고', '계열을 더해야 한다', '세션 라벨 규칙'):
    check('setup 완료 보고 %r' % phrase, phrase in report)

# AF4: 등록으로 등록부가 바뀌므로 완료 표시 전에 보고서를 다시 만든다.
step6 = setup[setup.index('### 6. 완료 표시'):setup.index('### 7. 매일 쓰는 법')]
rescan = step6.find(PREFIX + 'ops scan --json')
check('setup: 완료 표시 전 scan 재실행', 0 <= rescan < step6.find(PREFIX + 'ops setup --complete'))

# AF5·A3·A5: 등록 오류 표가 막히는 경우와 대처를 적는다.
blocked = next((line for line in step4.splitlines() if line.startswith('| `E_POLICY_BLOCKED`')), '')
for phrase in ('`do_not_read`', '폴더가 아닌 파일', '하위 폴더로 좁히', '다른 경로'):
    check('setup E_POLICY_BLOCKED %r' % phrase, phrase in blocked)
usage = next((line for line in step4.splitlines() if line.startswith('| `E_USAGE`')), '')
check('setup E_USAGE: --confirmed 길이·한 줄', '200자' in usage and '한 줄' in usage)

# CF4 후속: dry-run이 만들 것은 data.scaffold.would_create로 본다. W_MISSING_ROOT는 --scaffold가 없을 때만.
would = [line for line in step4.splitlines() if '`data.scaffold.would_create`' in line]
check('setup: dry-run 생성 목록 would_create', bool(would))
check('setup: would_create 문장에 W_MISSING_ROOT 없음', all('W_MISSING_ROOT' not in line for line in would))
missing = [line for line in step4.splitlines() if 'W_MISSING_ROOT' in line]
check('setup: W_MISSING_ROOT는 --scaffold가 없을 때만',
      bool(missing) and all('`--scaffold`를 뺀' in line or '`--scaffold`도 없' in line for line in missing),
      repr([line[:60] for line in missing]))

# AF3: 실행기 오류 안내는 init의 반쯤 만든 venv 재생성과 --executor 교체를 따른다.
executor = next((line for line in setup.splitlines() if line.startswith('| `E_INTERNAL executor')), '')
for phrase in ('pip', '덮어쓰지 않고 멈춘다', PREFIX + 'init --executor <python 경로>', '바꾼다'):
    check('setup 실행기 안내 %r' % phrase, phrase in executor)

print('skill_contract: PASS %d / FAIL %d' % (PASS, FAIL))
sys.exit(1 if FAIL else 0)

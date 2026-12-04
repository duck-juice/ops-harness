#!/usr/bin/env python3
"""agent_label 특성화 점검(직접 실행형, test_sm_check_agent_label.py가 감싼다).

합격선:
  - 합성 라벨 oracle 정확 일치 >= 90% (현재 목표는 전부 일치)
  - 오분류(독립 규칙과 다른 family) 0건  ← unknown 은 규칙도 unknown 일 때만 허용
  - 같은 에이전트의 다른 표기가 같은 라벨로 수렴 (수렴 불변식)

oracle 의 기대 라벨은 사람이 문서화된 파싱 계약(lib/agent_label.py 머리말)만 보고 적었다.
구현 출력에서 만들지 않는다 — 그러면 틀린 동작이 정답으로 굳는다. family 는 아래
rule_family()가 구현과 독립으로 다시 도출해 교차 확인한다. 라벨은 모두 합성 값이다.

실행: python3 -B tests/sm_check_agent_label.py
"""
import pathlib
import re
import sys
import unicodedata

sys.dont_write_bytecode = True
HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'lib'))
import agent_label as al  # noqa: E402

PASS = 0
FAIL = 0


def check(name, got, want):
    global PASS, FAIL
    if got == want:
        PASS += 1
    else:
        FAIL += 1
        print('FAIL %s\n     got=%r\n    want=%r' % (name, got, want))


# ─────────────────────────────────────────────────────────────────
# 독립 규칙: 구현 코드를 쓰지 않고 문서화된 계약만으로 family 를 정한다.
#   1. 최초의 em/en dash 또는 공백으로 둘러싸인 하이픈 뒤(세션 요약 꼬리)를 버린다.
#   2. 남은 부분의 유니코드 단어 토큰을 본다(부분 문자열은 보지 않는다).
#   3. antigravity·agy·gemini 토큰이 있으면 하네스 family antigravity 다.
#   4. 아니면 hermes → claude → codex → grok → openai 순서로 첫 토큰의 family 다.
#   5. 어느 것도 없으면 unknown 이다(bare GPT 처럼 주체를 판정할 수 없는 경우 포함).
# ─────────────────────────────────────────────────────────────────
RULE_HARNESS = ('antigravity', 'agy', 'gemini')
RULE_ORDER = ('hermes', 'claude', 'codex', 'grok', 'openai')


def rule_family(raw):
    if raw is None:
        return 'unknown'
    text = unicodedata.normalize('NFKC', str(raw)).strip()
    head = re.split(r'\s*[—–]\s*|\s+-\s+', text, maxsplit=1)[0].strip() or text
    words = set(re.findall(r'\w+', head.lower()))
    if words & set(RULE_HARNESS):
        return 'antigravity'
    for family in RULE_ORDER:
        if family in words:
            return family
    return 'unknown'


# ─────────────────────────────────────────────────────────────────
# 1. 합성 oracle — 원문마다 기대 라벨을 명시한다(모델 번호는 가상 값).
# ─────────────────────────────────────────────────────────────────
ORACLE = {
    # 계열만 (모델 표기 없음)
    'Claude': 'claude',
    'Codex': 'codex',
    'Hermes': 'hermes',
    'Hermes Agent': 'hermes',
    'Grok': 'grok',
    # gemini 는 family 가 아니다 — agy(antigravity) 아래의 모델로만 다룬다
    'Gemini': 'antigravity/gemini',

    # 모델 표기 — 괄호 밖
    'Claude Opus 9.2': 'claude/opus-9.2',
    'Claude Sonnet 9': 'claude/sonnet-9',
    'Codex GPT-9.1': 'codex/gpt-9.1',
    # bare GPT 는 주체 판정 불가 → 추측 귀속하지 않는다
    'GPT-9.1': 'unknown/gpt-9.1',
    'OpenAI GPT-9.1': 'openai/gpt-9.1',
    'Hermes Qwen9.1-70B-A5B': 'hermes/qwen-9.1-70b-a5b',   # 숫자 직결 모델

    # 모델 표기 — 괄호 안
    'Claude (Opus 9.2)': 'claude/opus-9.2',
    'Claude (Opus)': 'claude/opus',
    'Claude (Opus 9.2 Thinking)': 'claude/opus-9.2',       # thinking 은 모드
    'Claude Opus 9.2 (Thinking)': 'claude/opus-9.2',       # ↑ 와 같은 라벨로 수렴해야 한다

    # 하네스(agy) — 표기 순서 무관하게 family 고정, 내부 provider 는 모델 접두로 보존
    'Antigravity (Claude Opus 9.2)': 'antigravity/claude-opus-9.2',
    'Antigravity (Gemini 9.1 Pro)': 'antigravity/gemini-9.1-pro',
    'Gemini (Antigravity)': 'antigravity/gemini',
    'Gemini 3.6 Flash': 'antigravity/gemini-3.6-flash',    # 기록 허용 라이브 모델
    'Gemini 9.1 Pro (High)': 'antigravity/gemini-9.1-pro',

    # 역할 표기는 모델이 아니다
    'Claude (coordinator)': 'claude',
    'Grok (세션 중 기록)': 'grok',
    'Claude (orchestration coordinator': 'claude',         # 괄호 미종결

    # 세션 요약 꼬리 절단
    'Codex — 합성 작업 A 정리': 'codex',
    'Codex - 하이픈 꼬리 예시': 'codex',
    'Claude (Opus 9.2) — 예시 문서 다듬기': 'claude/opus-9.2',
    'Claude — 단계 1 구현(가상 메모) + 단계': 'claude',
    'Claude (Opus 9) + Codex 보조': 'claude/opus-9',

    # 에이전트가 아닌 것
    '(초기화)': 'unknown/초기화',
}
UNDECIDABLE = ('GPT-9.1',)
# oracle 밖의 합성 잡음: 부분 문자열·경계 함정과 미상 표기
NOISE = ('NotClaudeAtAll', 'codexterity', 'declaudify', 'hermesish', 'grokish', '가gemini나',
         'bagytest', 'mystery', 'novel-agent', '|||', 'Agent 47')

check('합성 oracle 종수 20~30', 20 <= len(ORACLE) <= 30, True)
for raw, want in ORACLE.items():
    check('oracle[%r]' % raw[:34], al.label_of(raw), want)
    # oracle 자체가 독립 규칙과 맞는지(사람이 쓴 기대값의 family 오타를 잡는다)
    check('oracle family 규칙 일치 %r' % raw[:28], want.split('/')[0], rule_family(raw))

# ─────────────────────────────────────────────────────────────────
# 2. 오분류 0건 — 합성 코퍼스 전부에서 구현 family 가 독립 규칙 family 와 같아야 한다
# ─────────────────────────────────────────────────────────────────
corpus = list(ORACLE) + list(NOISE)
conflict = []
outside = []
for raw in corpus:
    family, _ = al.normalize(raw)
    if family != 'unknown' and family not in al.FAMILIES:
        outside.append((raw, family))
    if family != rule_family(raw):
        conflict.append((raw, family, rule_family(raw)))
check('오분류(FAMILIES 밖) 0건', outside, [])
check('독립 규칙 vs 구현 family 불일치 0건 (실제 %d건)' % len(conflict), conflict, [])

mismatch = [(raw, al.label_of(raw), want) for raw, want in ORACLE.items() if al.label_of(raw) != want]
coverage = (len(ORACLE) - len(mismatch)) / len(ORACLE)
check('정확 일치 >= 90%%  (실제 %.0f%%, %d/%d)' % (coverage * 100, len(ORACLE) - len(mismatch), len(ORACLE)),
      coverage >= 0.90, True)

# 판정 불가 항목은 반드시 unknown 이어야 한다 — 추측 귀속 금지
for raw in UNDECIDABLE:
    check('판정불가는 unknown %r' % raw, al.label_of(raw).startswith('unknown/'), True)

# ── 회귀 자물쇠 ───────────────────────────────────────────────────
# family 부분문자열 매칭 (`alias in low`) → 미등록 주체를 정상 family 로 승인하던 결함
for x in ('NotClaudeAtAll', 'codexterity', 'declaudify', 'hermesish', 'grokish'):
    check('단어경계 음성 %r' % x, al.is_valid(al.label_of(x)), False)
check('유니코드 경계 음성', al.label_of('가gemini나').startswith('unknown'), True)
check('agy 부분문자열 음성', al.label_of('bagytest').startswith('unknown'), True)

check('명시 OpenAI → openai', al.label_of('OpenAI GPT-9.1'), 'openai/gpt-9.1')
check('Codex GPT → codex', al.label_of('Codex GPT-9.1'), 'codex/gpt-9.1')

# agy 정책: 라이브 모델은 Gemini 3.6 Flash, 표기 순서와 무관
for x in ('Gemini 3.6 Flash', 'Antigravity (Gemini 3.6 Flash)',
          'agy (Gemini 3.6 Flash)', 'Agy Gemini 3.6 Flash'):
    check('agy 라이브 %r' % x[:26], al.label_of(x), 'antigravity/gemini-3.6-flash')
check('agy 내부 provider 대칭 (claude)',
      al.label_of('Antigravity (Claude Opus 9.2 Thinking)'), 'antigravity/claude-opus-9.2')
check('agy 내부 provider 대칭 (gemini)',
      al.label_of('Antigravity (Gemini 9.1 Pro)'), 'antigravity/gemini-9.1-pro')
check('gemini 는 family 가 아니다', 'gemini' in al.FAMILIES, False)

# ─────────────────────────────────────────────────────────────────
# 3. 수렴 불변식 — 같은 에이전트의 다른 표기는 같은 라벨이어야 한다
# ─────────────────────────────────────────────────────────────────
CONVERGE = [
    ('Claude Opus 9.2', 'Claude (Opus 9.2)', 'Claude (Opus 9.2) — 예시 문서 다듬기'),
    ('Claude (Opus 9.2 Thinking)', 'Claude Opus 9.2 (Thinking)'),
    ('Codex — 합성 작업 A 정리', 'Codex - 하이픈 꼬리 예시', 'Codex'),
    ('Antigravity (Claude Opus 9.2)', 'Antigravity (Claude Opus 9.2 Thinking)'),
]
for group in CONVERGE:
    labels = {al.label_of(x) for x in group}
    check('수렴 %r' % (group[0][:28],), len(labels), 1)

# ─────────────────────────────────────────────────────────────────
# 4. 라운드트립 · 계약
# ─────────────────────────────────────────────────────────────────
for raw in ORACLE:
    lab = al.label_of(raw)
    if lab.startswith('unknown'):
        continue
    check('라운드트립 %r' % raw[:28], al.is_valid(lab), True)

check('is_valid: unknown 거부', al.is_valid('unknown'), False)
check('is_valid: unknown/x 거부', al.is_valid('unknown/x'), False)
check('is_valid: 슬래시 2개 거부', al.is_valid('claude/opus/5'), False)
check('is_valid: 대문자 거부', al.is_valid('Claude'), False)
check('is_valid: 빈 문자열 거부', al.is_valid(''), False)
check('is_valid: None 거부', al.is_valid(None), False)
check('is_valid: 정상', al.is_valid('claude/opus-9.2'), True)
check('is_valid: 모델 없음 정상', al.is_valid('codex'), True)

# 예외를 던지지 않는다 — closer 를 막으면 안 된다
for weird in [None, '', '   ', '|||', '###', 'ﬀ', '🙂', 'a' * 500]:
    try:
        al.label_of(weird)
        PASS += 1
    except Exception as exc:  # noqa: BLE001
        FAIL += 1
        print('FAIL 예외 발생 %r → %r' % (weird, exc))

check('format: model None', al.format('claude', None), 'claude')
check('format: 공백 정리', al.format(' Claude ', ' Opus-9 '), 'claude/opus-9')
check('format: family None', al.format(None), 'unknown')

print()
print('agent_label: PASS %d / FAIL %d' % (PASS, FAIL))
sys.exit(1 if FAIL else 0)

"""에이전트 라벨 정규화 — 자유 텍스트 AI명을 고정 enum으로 좁힌다.

배경: SESSION_LOG 블록 헤더 `### {날짜} | {AI명}` 의 AI명이 자유 텍스트면 같은
에이전트가 `Claude` · `Claude Opus 4.8` · `Claude (Opus 4.8)` · `Claude — 작업 메모` 처럼
여러 표기로 갈려 귀속·집계·필터가 불가능해진다.

출력 계약: `{family}` 또는 `{family}/{model}`. 소문자, 슬래시 최대 1개.

파싱 순서가 계약이다:
  1. 세션 요약 꼬리 절단 — 최초의 em dash 또는 ' - ' 이후를 버린다.
     '(' 는 절단자가 아니다. `Antigravity (Gemini 3.1 Pro)` 의 모델을 살려야 한다.
  2. 괄호 내용은 보존해 모델 후보로 판정한다.
  3. 괄호가 역할 표기면 모델로 쓰지 않고 버린다 (_ROLE_WORDS).
  4. 남은 문자열을 family 사전과 대조. 실패하면 ('unknown', 슬러그).

예외를 던지지 않는다 — closer 를 막으면 안 된다. 미상은 unknown 으로 흘린다.
"""

import re
import unicodedata

# gemini 는 family 가 아니다 — Gemini 는 Antigravity(agy) 하네스를 통해 돌아가는 것으로
# 보고 antigravity family 아래의 **모델**로만 다룬다.
# 덕분에 하네스 내부 provider 처리가 대칭이 된다: antigravity/claude-* · antigravity/gemini-*
FAMILIES = ('claude', 'codex', 'hermes', 'antigravity', 'grok', 'openai')

# 절단자: em/en dash 또는 공백으로 둘러싸인 하이픈. '(' 는 넣지 않는다.
_TAIL = re.compile(r'\s*[—–]\s*|\s+-\s+')

# 역할·메모 어휘는 별도 목록을 두지 않는다. _MODEL_PAT 이 base 토큰을 요구하므로
# 'coordinator' · 'orchestration' · '세션 중 기록' · 'Thinking' · 'High' 는
# 애초에 매치되지 않는다. 목록으로 괄호 전체를 버리면
# `Antigravity (Claude Opus 4.6 Thinking)` 처럼 역할어와 모델이 섞인 경우 모델을 잃는다.

# family 별칭 → canonical family. 긴 것부터 대조한다.
#
# bare `GPT-x` 는 의도적으로 넣지 않는다 — `GPT-5.5` 만으로는 어느 도구(Codex 인지,
# 다른 클라이언트인지)가 썼는지 판정할 근거가 없다. 거짓 귀속보다
# `unknown/gpt-5.5` 가 안전하다(원칙: 오분류보다 미분류가 싸다).
# 명시적으로 `OpenAI GPT-5.5` 라 쓰면 openai 로 잡힌다.
_FAMILY_ALIASES = (
    ('hermes agent', 'hermes'),
    ('hermes', 'hermes'),
    ('claude', 'claude'),
    ('codex', 'codex'),
    ('grok', 'grok'),
    ('openai', 'openai'),
)

# Antigravity(agy) 는 하네스다. 표기 순서가 `Antigravity (Gemini 3.1 Pro)` 와
# `Gemini (Antigravity)` 양쪽으로 관측되므로 위치와 무관하게 family 를 antigravity 로
# 고정하고 나머지를 모델로 본다. `gemini`·`agy` 단독 표기도 여기로 들어온다.
#
# 운용 정책(기록 쪽은 sm-logblock 의 AGY_LIVE_MODELS 가 강제한다):
#   - agy 로 새로 기록하는 라이브 모델은 **Gemini 3.6 Flash 하나**다.
#   - `antigravity/claude-*` 는 역사 기록 전용이다.
#   - 그래도 파싱은 유지한다 — 옛 SESSION_LOG 블록이 정확히 정규화돼야 한다.
_HARNESS = 'antigravity'
_HARNESS_TRIGGERS = ('antigravity', 'agy', 'gemini')


def _word_hit(token, low):
    """토큰 경계 대조. `in` 부분문자열은 `bagytest`→agy 를 만들고, ASCII 경계는
    `가gemini나`→gemini 를 만든다. 유니코드 word 경계를 쓴다."""
    return re.search(r'(?<!\w)%s(?!\w)' % re.escape(token), low) is not None

# 하네스 아래에서는 내부 provider 이름을 모델 접두로 보존한다.
# 그러지 않으면 `Antigravity (Claude Opus 4.6)` 가 `antigravity/opus-4.6` 이 되어
# 어느 provider 의 Opus 인지 사라지고, gemini 는 보존되는 비대칭이 생긴다.
# 'claude' 는 위 정책상 역사 기록 전용이지만 목록에서 빼지 않는다(옛 블록 파싱).
_INNER_PROVIDERS = ('claude', 'gemini')

# 모델 토큰으로 인정하는 형태: opus 5 / opus 4.8 / sonnet 4.6 / fable 5 /
# gpt-5.5 / gpt-5.6-sol / gemini 3.1 pro / 3.5 flash / qwen-35b …
#
# suffix 에 'thinking'·'high' 를 넣지 않는다 — 그것은 모델 정체성이 아니라 런타임 모드다.
# 넣으면 `Claude (Opus 4.6 Thinking)` 와 `Claude Opus 4.6 (Thinking)` 가 서로 다른
# 라벨로 갈려 정규화의 목적(같은 에이전트는 같은 라벨)이 깨진다.
#
# 숫자부는 영숫자 꼬리를 포함한다 — `Qwen-35B` 가 `qwen-35` 로 잘리면 실재하는
# 다른 모델과 충돌한다.
# 뒤 경계가 \b 면 'Qwen3.6' 에서 n→3 사이에 경계가 없어 매치 자체가 안 된다.
# (?![a-z]) 로 바꿔 숫자 직결 표기를 허용하되 'qwenx' 같은 오매치는 막는다.
_MODEL_PAT = re.compile(
    r'(?<![a-z0-9])('
    r'opus|sonnet|haiku|fable|gemini|gpt|qwen|flash|pro|mini|luna|sol|terra'
    r')(?![a-z])[\s\-]*([0-9][0-9a-z.\-]*)?(?:\s*(pro|flash|mini))?',
    re.I,
)

# 단독으로는 모델이 될 수 없는 base 토큰 — 숫자 없이 나오면 역할·수식어다.
# `Claude (coordinator mini)` 가 `claude/mini` 로 굳는 것을 막는다.
_SUFFIX_ONLY = frozenset(('pro', 'mini', 'flash'))

# 유니코드 word 문자를 남긴다 — `(초기화)` 같은 미상 라벨에서 "무엇이 미상이었나"를
# 지우지 않기 위함이다. 한글이 섞인 슬러그는 is_valid 가 어차피 거부하므로
# (모델부는 [a-z0-9][a-z0-9.\-]* 강제) 유효 라벨 계약은 깨지지 않는다.
_SLUG_STRIP = re.compile(r'[^\w.]+', re.UNICODE)


def _slug(text):
    """모델·미상 라벨용 슬러그. 소문자화 후 word 문자·점만 남기고 하이픈으로 잇는다."""
    text = unicodedata.normalize('NFKC', text).lower()
    parts = [p for p in _SLUG_STRIP.split(text) if p]
    return '-'.join(parts)


def _find_family(text):
    """단어 경계로 대조한다.

    `alias in low` 부분문자열 매칭을 쓰면 `NotClaudeAtAll` → claude,
    `codexterity` → codex 로 승인되고 `--strict` CI 게이트까지 통과한다.
    """
    low = unicodedata.normalize('NFKC', text).lower()
    for alias, family in _FAMILY_ALIASES:
        if re.search(r'(?<!\w)%s(?!\w)' % re.escape(alias), low):
            return family
    return None


def _find_model(text, family):
    """텍스트에서 모델 토큰을 뽑는다. 없으면 None."""
    # 하네스·잡음어는 항상 뺀다
    stripped = re.sub(r'\b(antigravity|agy|agent)\b', ' ', text, flags=re.I)
    if family == _HARNESS:
        # 하네스 아래에서는 내부 provider(claude·gemini)를 모델 접두로 살린다
        pass
    else:
        # 그 밖에는 family 자기 이름을 뺀다 ('Claude' 만 있으면 model 없음)
        stripped = re.sub(r'\b(claude|codex|hermes)\b', ' ', stripped, flags=re.I)
    model = None
    for m in _MODEL_PAT.finditer(stripped):
        base, num, suffix = m.group(1), m.group(2), m.group(3)
        # suffix 성 토큰이 숫자 없이 단독이면 역할·수식어다 — 다음 후보로 넘어간다
        if base.lower() in _SUFFIX_ONLY and not num:
            continue
        tokens = []
        if base.lower() != family:          # family 접두 중복 제거
            tokens.append(base)
        if num:
            tokens.append(num.strip('-.'))
        if suffix and suffix.lower() != base.lower():
            tokens.append(suffix)
        model = _slug(' '.join(t for t in tokens if t)) or None
        if model:
            break
    if not model:
        return None

    # 하네스 아래에서는 내부 provider 접두를 붙인다. `claude` 는 _MODEL_PAT 의 base
    # 토큰이 아니라 정규식이 `opus` 부터 잡으므로, 여기서 별도로 살려야
    # `antigravity/claude-opus-4.6` 이 되고 gemini 와 대칭이 맞는다.
    if family == _HARNESS:
        low = text.lower()
        for prov in _INNER_PROVIDERS:
            if _word_hit(prov, low) and not model.startswith(prov):
                model = '%s-%s' % (prov, model)
                break
    return model


def normalize(raw):
    """자유 텍스트 AI명 → (family, model|None).

    미상은 ('unknown', 슬러그). 슬러그도 못 만들면 ('unknown', None).
    """
    if raw is None:
        return ('unknown', None)
    # 길이 상한을 라이브러리 경계에 둔다 — CLI cap 만으로는 직접 호출 경로가
    # 1MB 입력을 그대로 증폭시킨다.
    text = unicodedata.normalize('NFKC', str(raw)[:500]).strip()
    if not text:
        return ('unknown', None)

    # 1. 세션 요약 꼬리 절단
    head = _TAIL.split(text, 1)[0].strip()
    if not head:
        head = text.strip()

    # 2. 괄호 분리 — 내용은 버리지 않고 모델 후보로 남긴다
    parens = [p for p in re.findall(r'\(([^)]*)\)', head) if p.strip()]
    outside = re.sub(r'\([^)]*\)', ' ', head).strip()

    # 3. 하네스 우선 — 표기 순서와 무관하게 antigravity 가 family 를 차지한다.
    #    gemini 단독 표기도 여기로 들어온다 (gemini 는 family 가 아니다).
    low = unicodedata.normalize('NFKC', head).lower()
    if any(_word_hit(t, low) for t in _HARNESS_TRIGGERS):
        family = _HARNESS
        sources = [outside] + parens
    else:
        # 4. family 판정 — 괄호 밖 우선, 없으면 괄호 안
        family = _find_family(outside) or _find_family(head)
        if family is None:
            slug = _slug(head)
            return ('unknown', slug or None)
        sources = [outside] + parens

    # 모델 판정 — 괄호 밖 먼저('Claude Opus 4.8'), 없으면 괄호 안('Claude (Opus 4.8)')
    for src in sources:
        model = _find_model(src, family)
        if model:
            return (family, model)
    return (family, None)


def format(family, model=None):  # noqa: A001 - 내장 format 을 가리지만 모듈 내 전용이다
    """(family, model) → 라벨 문자열.

    model 은 슬러그화한다 — `format('claude', 'Opus 5')` 가 validator 가 거부하는
    `claude/opus 5` 를 만들면 public formatter 와 is_valid 계약이 어긋난다.
    """
    family = (family or 'unknown').strip().lower()
    if family != 'unknown' and family not in FAMILIES:
        family = 'unknown'
    if not model:
        return family
    slug = _slug(str(model))
    return '%s/%s' % (family, slug) if slug else family


def is_valid(label):
    """고정 enum 계약을 만족하는가. unknown 은 유효하지 않다."""
    if not label or not isinstance(label, str):
        return False
    parts = label.split('/')
    if len(parts) > 2:
        return False
    if parts[0] not in FAMILIES:
        return False
    if len(parts) == 2 and not re.fullmatch(r'[a-z0-9][a-z0-9.\-]*', parts[1]):
        return False
    return True


def label_of(raw):
    """편의 함수: 원문 → 라벨 문자열."""
    return format(*normalize(raw))

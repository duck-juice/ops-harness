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

허브 정책(설정 `handoff.agents`)을 받는 판정은 `label_for`·`is_valid_for` 다. 판정 순서가 계약이다:
  1. 원문(NFKC·양끝 공백 제거·소문자)이 정규형 `계열` 또는 `계열/모델` 과 전체 일치하면 추론하지 않는다.
     계열이 내장 계열 이름이거나 설정의 families 에 있으면 글자 그대로다(모든 정책). 계열이 `unknown` 이면
     미상이다. 계열 이름이 아닌 내장 낱말(gemini·agy·별칭)이면 2번으로 간다. 그 밖의 이름은 정책이
     open 이면 글자 그대로, closed 면 그 자리에서 미상이다.
  2. 아니면 위의 기존 규칙이다. families 의 계열이 괄호 밖에 하이픈까지 이어 본 낱말로 적혀 있으면
     그 계열이다(그 자리를 가린 나머지에 하네스 이름 antigravity·agy 가 따로 있으면 하네스).
     괄호 안에만 있으면 하네스 방아쇠, 내장 별칭 다음에 families 를 같은 경계로 찾는다. families 가 없으면 기존 규칙 그대로다.
  3. 그래도 계열이 없으면 미상이다.
정책 없이 부르는 normalize·format·is_valid·label_of 는 내장 계열만 안다(정규형도 자유 표기로 읽는다).
"""

import collections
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
# 옛 SESSION_LOG 블록(`Antigravity (Claude …)` 같은 표기)도 같은 규칙으로 정규화한다.
_HARNESS = 'antigravity'
_HARNESS_TRIGGERS = ('antigravity', 'agy', 'gemini')
# 하네스 자기 이름. `gemini` 는 모델 이름이기도 해서 따로 본다(_normalize 3번).
_HARNESS_NAMES = ('antigravity', 'agy')


def _word_hit(token, low):
    """토큰 경계 대조. `in` 부분문자열은 `bagytest`→agy 를 만들고, ASCII 경계는
    `가gemini나`→gemini 를 만든다. 유니코드 word 경계를 쓴다."""
    return re.search(r'(?<!\w)%s(?!\w)' % re.escape(token), low) is not None

# 하네스 아래에서는 내부 provider 이름을 모델 접두로 보존한다.
# 그러지 않으면 `Antigravity (Claude Opus 4.6)` 가 `antigravity/opus-4.6` 이 되어
# 어느 provider 의 Opus 인지 사라지고, gemini 는 보존되는 비대칭이 생긴다.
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


def _find_family(text, extra=()):
    """단어 경계로 대조한다. extra 는 허브 설정의 계열 이름이다(이름이 곧 별칭, 내장 별칭 뒤).

    `alias in low` 부분문자열 매칭을 쓰면 `NotClaudeAtAll` → claude,
    `codexterity` → codex 로 승인되고 `--strict` CI 게이트까지 통과한다.
    설정의 계열은 하이픈까지 이어 본다(_find_configured) — `cursor-pro` 는 `cursor` 가 아니다.
    """
    low = unicodedata.normalize('NFKC', text).lower()
    for alias, family in _FAMILY_ALIASES:
        if re.search(r'(?<!\w)%s(?!\w)' % re.escape(alias), low):
            return family
    return _find_configured(text, extra)


def _configured_pattern(name):
    """허브 설정의 계열 이름 대조. 하이픈도 이름의 일부로 본다 — `claude-code` 안의 `claude`,
    `claude-code-x` 안의 `claude-code` 는 그 이름이 아니다."""
    return r'(?<![\w-])%s(?![\w-])' % re.escape(name)


def _find_configured(text, extra):
    """text 에 적힌 허브 설정의 계열(설정 순서로 첫 것). 없으면 None."""
    low = unicodedata.normalize('NFKC', text).lower()
    for name in extra:
        if re.search(_configured_pattern(name), low):
            return name
    return None


def _find_model(text, family):
    """텍스트에서 모델 토큰을 뽑는다. 없으면 None."""
    stripped = text
    if family not in FAMILIES:
        # 허브 설정의 계열은 자기 이름이 모델이 아니다. 내장 낱말을 빼기 전에 이름 전체를 뺀다
        # (`claude-code` 에서 `claude` 를 먼저 빼면 이름이 조각난다).
        stripped = re.sub(_configured_pattern(family), ' ', stripped, flags=re.I)
        stripped = re.sub(r'(?<!\w)%s(?!\w)' % re.escape(family), ' ', stripped, flags=re.I)
    # 하네스·잡음어는 항상 뺀다
    stripped = re.sub(r'\b(antigravity|agy|agent)\b', ' ', stripped, flags=re.I)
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
    return _normalize(raw, ())


def _normalize(raw, extra):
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

    # 3. 허브 설정의 계열이 괄호 밖에 하이픈까지 이어 본 낱말로 적혀 있으면 그 계열이다 — 하네스 방아쇠와
    #    내장 별칭보다 먼저다(`Claude-Code (Opus 9.2)` → claude-code/opus-9.2,
    #    `Cursor (Gemini 9.1 Pro)` → cursor/gemini-9.1-pro). 그 자리를 가린 나머지에 하네스 이름
    #    (antigravity·agy)이 따로 적혀 있으면 하네스다. extra 가 없으면 이 단계는 없다.
    # 4. 하네스 우선 — 표기 순서와 무관하게 antigravity 가 family 를 차지한다.
    #    gemini 단독 표기도 여기로 들어온다 (gemini 는 family 가 아니다).
    low = unicodedata.normalize('NFKC', head).lower()
    configured = _find_configured(outside, extra)
    if configured is not None:
        rest = re.sub(_configured_pattern(configured), ' ', low)
        if any(_word_hit(t, rest) for t in _HARNESS_NAMES):
            configured = None
    if configured is not None:
        family = configured
        sources = [outside] + parens
    elif any(_word_hit(t, low) for t in _HARNESS_TRIGGERS):
        family = _HARNESS
        sources = [outside] + parens
    else:
        # 5. family 판정 — 괄호 밖 우선, 없으면 괄호 안(내장 별칭 다음에 설정의 계열)
        family = _find_family(outside, extra) or _find_family(head, extra)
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


# ── 허브 정책(설정 `handoff.agents`)을 받는 판정 ─────────────────────────────
POLICIES = ('open', 'closed')
DEFAULT_AGENTS = {'policy': 'open', 'families': []}
MAX_FAMILIES = 64
_FAMILY_NAME = r'[a-z][a-z0-9-]{1,31}'
_MODEL_NAME = r'[a-z0-9][a-z0-9.\-]*'
_CANONICAL = re.compile(r'(%s)(?:/(%s))?' % (_FAMILY_NAME, _MODEL_NAME))
# 글자 그대로 받지 않는 계열 이름: 내장 계열·별칭·하네스 방아쇠는 기존 규칙(2번)으로 간다.
RESERVED = frozenset(('unknown',) + FAMILIES + tuple(a for a, _ in _FAMILY_ALIASES) + _HARNESS_TRIGGERS)


# open: 정책이 open 인가. families: 설정 순서의 중복 없는 계열 이름(예약어는 효과가 없어 뺀다).
AgentPolicy = collections.namedtuple('AgentPolicy', 'open families')


def agents_policy(value=None):
    """설정 `handoff.agents` 값 → AgentPolicy. None 은 기본값(open, families 없음). 잘못되면 ValueError."""
    if value is None:
        value = DEFAULT_AGENTS
    if type(value) is not dict or set(value) != {'policy', 'families'}:
        raise ValueError('handoff.agents requires policy and families')
    policy, families = value['policy'], value['families']
    if type(policy) is not str or policy not in POLICIES:
        raise ValueError('handoff.agents.policy must be open or closed')
    if type(families) not in (list, tuple) or len(families) > MAX_FAMILIES:
        raise ValueError('handoff.agents.families must be a list of at most %d names' % MAX_FAMILIES)
    kept = []
    for name in families:
        if type(name) is not str or not re.fullmatch(_FAMILY_NAME, name) or name == 'unknown':
            raise ValueError('invalid handoff.agents.families name')
        if name not in RESERVED and name not in kept:
            kept.append(name)
    return AgentPolicy(policy == 'open', tuple(kept))


def _policy(policy):
    return policy if isinstance(policy, AgentPolicy) else agents_policy(policy)


def normalize_for(raw, policy=None):
    """정책을 받는 판정 → (family, model|None). 미상은 normalize 와 같은 모양이다.

    명시한 정규형은 모델 낱말로 계열을 추론하지 않는다(머리말 1번).
    """
    return _judge(raw, _policy(policy))[:2]


def _judge(raw, policy):
    """(family, model|None, 글자 그대로 받았는가). 셋째는 머리말 1번에서 정규형을 그대로 받았을 때만 참이다."""
    if raw is not None:
        text = unicodedata.normalize('NFKC', str(raw)[:500]).strip().lower()
        m = _CANONICAL.fullmatch(text)
        if m:
            family, model = m.group(1), m.group(2)
            if family in FAMILIES or family in policy.families:
                return (family, model, True)
            if family == 'unknown':
                return ('unknown', _slug(text) or None, False)
            if family not in RESERVED:
                # 예약어가 아닌 이름: open 이면 그대로, closed 면 그 자리에서 미상이다
                return (family, model, True) if policy.open else ('unknown', _slug(text) or None, False)
            # 계열 이름이 아닌 내장 낱말(gemini·agy·별칭)은 자유 표기 규칙으로 간다
    return _normalize(raw, policy.families) + (False,)


def label_for(raw, policy=None):
    """정책을 받는 판정 → 라벨 문자열. 미상은 `unknown` 또는 `unknown/<슬러그>`.

    글자 그대로 받은 정규형은 글자 그대로 잇는다 — 슬러그를 다시 하면 `codex/o3--mini-` 가 `codex/o3-mini` 가 된다.
    """
    family, model, literal = _judge(raw, _policy(policy))
    if not literal and (family == 'unknown' or family in FAMILIES):
        return format(family, model)            # 내장 계열·미상은 label_of 와 같은 모양
    return '%s/%s' % (family, model) if model else family


def is_valid_for(label, policy=None):
    """정책을 받는 유효성. 내장·families 계열은 유효, open 이면 unknown 아닌 정규형 계열 전부가 유효."""
    policy = _policy(policy)
    if not label or not isinstance(label, str):
        return False
    parts = label.split('/')
    if len(parts) > 2 or parts[0] == 'unknown':
        return False
    if parts[0] not in FAMILIES and parts[0] not in policy.families:
        if not (policy.open and re.fullmatch(_FAMILY_NAME, parts[0])):
            return False
    if len(parts) == 2 and not re.fullmatch(_MODEL_NAME, parts[1]):
        return False
    return True


def family_pattern(policy=None):
    """SESSION_LOG 헤더의 계열 부분 정규식(그룹 없음). is_valid_for 와 같은 계열을 받는다."""
    policy = _policy(policy)
    if policy.open:
        return r'(?!unknown(?![a-z0-9-]))%s' % _FAMILY_NAME
    return '(?:%s)' % '|'.join(re.escape(name) for name in FAMILIES + policy.families)

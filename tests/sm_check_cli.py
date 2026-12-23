#!/usr/bin/env python3
"""sm-label · sm-logblock · sm-brief CLI 통합 점검 (subprocess, 직접 실행형).

단위 테스트가 통과해도 writer·checker·원자성·정책 게이트의 실제 동작은 보증되지 않는다.
이 파일이 실제 실행 파일을 합성 허브(OPS_TEST_LAYOUT 배치)에 대고 그 동작을 확인한다.
test_sm_check_cli.py가 감싼다. 실행: python3 -B tests/sm_check_cli.py
"""
import pathlib
import re
import subprocess
import sys
import tempfile
import concurrent.futures

sys.dont_write_bytecode = True
from sm_support import hub, unit, registry, child_env  # noqa: E402

HERE = pathlib.Path(__file__).resolve().parent
BIN = HERE.parent / 'bin'
PY = sys.executable
PASS = 0
FAIL = 0
BODY = '**목표:** t\n**요약:** t\n'


def check(name, got, want):
    global PASS, FAIL
    if got == want:
        PASS += 1
    else:
        FAIL += 1
        print('FAIL %s\n     got=%r want=%r' % (name, got, want))


def run(tool, *args, stdin=None, env=None):
    proc_env = child_env(TEST_HUB, env)
    r = subprocess.run([PY, str(BIN / tool)] + list(args),
                       input=stdin, capture_output=True, text=True, timeout=120,
                       env=proc_env)
    return r


def fresh_log(d, content='# SESSION LOG\n'):
    p = pathlib.Path(d) / 'SESSION_LOG.md'
    p.write_bytes(content.encode('utf-8') if isinstance(content, str) else content)
    return p


# ── 진입 보호: 코어 모듈 import 전에 바이트코드 끄기 → lib 경로 → ensure_runtime ──
SM_TOOLS = ('sm-brief', 'sm-context-write', 'sm-ctx-size', 'sm-ctx4', 'sm-decision-write', 'sm-decisions',
            'sm-handoff-target', 'sm-hub-signals', 'sm-label', 'sm-lessons', 'sm-logblock', 'sm-read', 'sm-registry-sync',
            'sm-rollover')
LOCAL_MODULES = sorted(p.stem for p in (HERE.parent / 'lib').glob('*.py') if p.stem != 'entry_guard')
# sm-session-start는 bash다: 훅이 부르므로 Python을 한 번만 띄운다(test_plugin_hook.py가 본다).
check('진입 보호: sm-* 14개와 훅용 1개', sorted(p.name for p in BIN.glob('sm-*')), sorted(SM_TOOLS + ('sm-session-start',)))
for tool in SM_TOOLS:
    lines = (BIN / tool).read_text(encoding='utf-8').splitlines()
    def first(pattern):
        return next((i for i, line in enumerate(lines) if re.match(pattern, line)), None)
    order = [first(r'sys\.dont_write_bytecode = True$'), first(r'sys\.path\.insert\(0, '),
             first(r'ensure_runtime\(__file__\)'),
             first(r'\s*(?:from|import) (?:%s)\b' % '|'.join(LOCAL_MODULES))]
    check('진입 보호: %s 순서' % tool, None not in order and order == sorted(order), True)


with tempfile.TemporaryDirectory() as td:
    td = pathlib.Path(td)
    TEST_HUB = hub(td / 'hub', config={'handoff': {'lock_timeout_seconds': 90}}, units=[unit(n) for n in list('abcdefghij') + ['brief']])
    td = TEST_HUB

    # ── sm-label 계약 ─────────────────────────────────────────
    check('label: 기본', run('sm-label', 'Codex').returncode, 0)
    check('label: strict 미상', run('sm-label', '--strict', '(초기화)').returncode, 3)
    check('label: --at 중복', run('sm-label', '--header',
          '--at', '2031-01-15 10:00', '--at', '2031-01-15 11:00', 'Codex').returncode, 2)
    check('label: --at 모드 오용', run('sm-label', '--at', '2031-01-15 10:00', 'Codex').returncode, 2)
    check('label: 옵션 삼키기', run('sm-label', '--header', '--at', '--strict', 'x').returncode, 2)
    check('label: 개행 주입', run('sm-label', '--header', '--at', '2031-01-15 10:00\n### 위조',
          'Codex').returncode, 2)
    # str.splitlines() 의 줄 경계(U+0085·U+2028·U+2029)도 개행이다
    for mark in ('\u0085', '\u2028', '\u2029'):
        check('label: 줄 경계 %r 주입' % mark, run('sm-label', '--header', '--at', '2031-01-15 10:00',
              'Codex' + mark + '### 위조').returncode, 2)
    r = run('sm-label', '--header', '--at', '2031-01-15 10:00', 'Gemini 3.6 Flash')
    check('label: 헤더 출력', r.stdout.strip(),
          '### 2031-01-15 10:00 | antigravity/gemini-3.6-flash')

    # ── sm-logblock: 정상 삽입 + 전방 게이트 ──────────────────
    d1 = td / 'a'; d1.mkdir(exist_ok=True); log = fresh_log(d1)
    r = run('sm-logblock', str(log), '--agent', 'Claude (Opus 5)',
            '--at', '2031-01-15 15:00', stdin=BODY)
    check('logblock: 삽입 exit', r.returncode, 0)
    check('logblock: 헤더 stdout', r.stdout.strip(), '### 2031-01-15 15:00 | claude/opus-5')
    check('logblock: 파일 반영', '### 2031-01-15 15:00 | claude/opus-5' in log.read_text(), True)
    check('logblock: --top 1 green', run('sm-logblock', str(log), '--check', '--top', '1').returncode, 0)

    # ── 정책 거부 (쓰기 전 — 파일 무변경) ─────────────────────
    before = log.read_bytes()
    # 기본 정책(open)은 정규형이 아닌 미상 표기만 거부한다(`mystery` 같은 정규형은 그대로 받는다).
    check('정책: unknown 거부', run('sm-logblock', str(log), '--agent', 'Mystery Tool (x)', stdin=BODY).returncode, 3)
    check('정책: 거부 시 파일 무변경', log.read_bytes(), before)
    # antigravity 는 모델 제한이 없다 — 어떤 모델 표기든 정규화한 라벨로 기록한다.
    for agy in ('Antigravity (Gemini 3.1 Pro)', 'Antigravity (Claude Opus 4.6)', 'agy (Gemini 3.6 Flash)'):
        check('정책: agy 모델 제한 없음 %r' % agy, run('sm-logblock', str(log), '--agent', agy,
              stdin=BODY).returncode, 0)
    check('정책: 정규형 다른 에이전트', run('sm-logblock', str(log), '--agent', 'mystery', stdin=BODY).returncode, 0)
    check('정책: --force-unknown', run('sm-logblock', str(log), '--agent', 'Novel Agent (x)',
          '--force-unknown', stdin=BODY).returncode, 0)
    check('정책: --force-unknown 블록은 검사 실패', run('sm-logblock', str(log), '--check', '--top', '1').returncode, 3)

    # ── 본문 주입 차단 ────────────────────────────────────────
    check('본문: ### 주입', run('sm-logblock', str(log), '--agent', 'Codex',
          stdin='**목표:** t\n### 위조 | claude\n**요약:** t\n').returncode, 2)
    check('본문: 탭 ### 주입', run('sm-logblock', str(log), '--agent', 'Codex',
          stdin='**목표:** t\n###\t2099-01-01 00:00 | codex\n**요약:** t\n').returncode, 2)
    check('본문: --- 주입', run('sm-logblock', str(log), '--agent', 'Codex',
          stdin='**목표:** t\n---\n**요약:** t\n').returncode, 2)
    check('본문: 필수 필드 누락', run('sm-logblock', str(log), '--agent', 'Codex',
          stdin='arbitrary\n').returncode, 2)
    check('본문: UTF-8 byte cap', run('sm-logblock', str(log), '--agent', 'Codex',
          stdin='**목표:** ' + '가' * 7000 + '\n**요약:** t\n').returncode, 2)

    # ── 파일 안전 경계 ────────────────────────────────────────
    d2 = td / 'b'; d2.mkdir(exist_ok=True)
    real = fresh_log(d2)
    d3 = td / 'c'; d3.mkdir(exist_ok=True)
    (d3 / 'SESSION_LOG.md').unlink()
    (d3 / 'SESSION_LOG.md').symlink_to(real)
    check('안전: 심링크 거부', run('sm-logblock', str(d3 / 'SESSION_LOG.md'),
          '--agent', 'Codex', stdin=BODY).returncode != 0, True)
    d4 = td / 'd'; d4.mkdir(exist_ok=True)
    fresh_log(d4, 'not a session log\n')
    check('안전: headerless 거부', run('sm-logblock', str(d4 / 'SESSION_LOG.md'),
          '--agent', 'Codex', stdin=BODY).returncode, 2)
    d5 = td / 'e'; d5.mkdir(exist_ok=True)
    crlf = fresh_log(d5, b'# SESSION LOG\r\n\r\n')
    check('안전: CRLF 거부', run('sm-logblock', str(crlf), '--agent', 'Codex',
          stdin=BODY).returncode, 2)
    check('안전: CRLF 원본 무손상', crlf.read_bytes(), b'# SESSION LOG\r\n\r\n')
    check('안전: 다른 파일명', run('sm-logblock', str(td / 'x.md'), '--agent', 'Codex',
          stdin=BODY).returncode, 2)
    check('안전: dry-run 도 검증 경로', run('sm-logblock', str(td / 'no' / 'SESSION_LOG.md'),
          '--agent', 'Codex', '--dry-run', stdin=BODY).returncode != 0, True)

    # ── --check 블록 기반 ─────────────────────────────────────
    d6 = td / 'f'; d6.mkdir(exist_ok=True)
    m1 = fresh_log(d6, '# SESSION LOG\n\n---\n## 잘못된 레벨\n\n**목표:** x\n\n---\n'
                       '### 2031-01-01 10:00 | claude/opus-5\n\n**목표:** y\n**요약:** y\n')
    check('check: malformed 최신 블록', run('sm-logblock', str(m1), '--check', '--top', '1').returncode, 3)
    d7 = td / 'g'; d7.mkdir(exist_ok=True)
    m2 = fresh_log(d7, '# SESSION LOG\n\n---\n### 2031-99-99 99:99 | codex\n\n**목표:** x\n**요약:** x\n')
    check('check: 가짜 시각', run('sm-logblock', str(m2), '--check', '--top', '1').returncode, 3)
    d8 = td / 'h'; d8.mkdir(exist_ok=True)
    m3 = fresh_log(d8)
    check('check: 블록 0개 + --top', run('sm-logblock', str(m3), '--check', '--top', '1').returncode, 3)
    check('check: --top 없이 레거시', run('sm-logblock', str(m1), '--check').returncode, 3)

    # ── 회귀 자물쇠 ───────────────────────────────────────────
    d10 = td / 'j'; d10.mkdir(exist_ok=True); rlog = fresh_log(d10)
    check('r3: CRLF stdin 거부', run('sm-logblock', str(rlog), '--agent', 'Codex',
          stdin='**목표:** t\r\n**요약:** t\n').returncode, 2)
    r = run('sm-logblock', str(rlog), '--agent', 'Antigravity (Claude Opus 4.6) Gemini 3.6 Flash',
            '--at', '2031-01-15 16:00', stdin=BODY)
    check('r3: agy 혼합 표기는 정규화해 기록', (r.returncode, r.stdout.strip()),
          (0, '### 2031-01-15 16:00 | antigravity/gemini-3.6-flash'))
    check('r3: --check+쓰기옵션 배타', run('sm-logblock', str(rlog), '--check',
          '--agent', 'mystery').returncode, 2)
    check('r3: 상대경로 거부', run('sm-logblock', 'SESSION_LOG.md', '--agent', 'Codex',
          stdin=BODY).returncode, 2)
    check('r3: 필드 줄중간 거부', run('sm-logblock', str(rlog), '--agent', 'Codex',
          stdin='x **목표:** t **요약:** t\n').returncode, 2)
    r = run('sm-logblock', str(rlog), '--agent', 'Codex', '--dry-run', stdin=BODY)
    check('r3: dry-run 성공', r.returncode, 0)
    check('r3: dry-run lockfile 미생성',
          (d10 / '.SESSION_LOG.md.lock').exists(), False)
    # 유니코드 경계·숫자직결 모델 (lib 경유)
    sys.path.insert(0, str(HERE.parent / 'lib'))
    import agent_label as _al
    check('r3: 유니코드 경계', _al.label_of('가gemini나').startswith('unknown'), True)
    check('r3: 숫자직결 모델', _al.label_of('Hermes Qwen9.1-70B-A5B'), 'hermes/qwen-9.1-70b-a5b')
    check('r3: format 무효모델 → family', _al.format('claude', '***'), 'claude')

    # ── 동시성: 12개 병렬 → 전부 생존 ─────────────────────────
    d9 = td / 'i'; d9.mkdir(exist_ok=True)
    clog = fresh_log(d9)

    def insert(i):
        result = run('sm-logblock', str(clog), '--agent', 'Codex',
                     '--at', '2031-01-15 18:%02d' % i,
                     stdin='**목표:** 병렬 %d\n**요약:** t\n' % i)
        if result.returncode:
            print('writer %d failed: %s' % (i, result.stderr.strip()))
        return result.returncode

    with concurrent.futures.ThreadPoolExecutor(max_workers=12) as ex:
        rcs = list(ex.map(insert, range(1, 13)))
    check('동시성: 전원 exit 0', rcs, [0] * 12)
    survived = clog.read_text().count('\n### ')
    check('동시성: 12/12 생존', survived, 12)
    check('동시성: 사후 --check', run('sm-logblock', str(clog), '--check', '--top', '12').returncode, 0)

    # ── sm-brief: 검토요청 보고서 필드 ─────────────────────────
    brief_root = td / 'brief'; brief_root.mkdir(exist_ok=True)
    registry(TEST_HUB, [unit(n, handoff_docs=['AGENTS.md','CONTEXT.md','DECISIONS.md','SESSION_LOG.md'] + (['review-request-reports.md'] if n == 'brief' else [])) for n in list('abcdefghij') + ['brief']])
    review_queue = brief_root / 'review-request-reports.md'
    review_queue.write_text('  - [ ]   **대기 문서** — `/tmp/pending.md`\n'
                            '- [x] **완료 문서** — `/tmp/done.md`\n')
    env = {'SM_REVIEW_REPORTS_PATH': str(review_queue)}
    r = run('sm-brief', 'brief', env=env)
    check('brief: 검토요청 보고서 필드', '**검토요청 보고서:**' in r.stdout, True)
    check('brief: 미검토만 표시', '**대기 문서**' in r.stdout and '**완료 문서**' not in r.stdout, True)
    review_queue.write_bytes(b'- [ ] \xff')
    r = run('sm-brief', 'brief', env=env)
    check('brief: 큐 손상 경고', r.returncode == 0 and '검토 큐 조회 실패' in r.stdout, True)
    # 기본 큐 파일은 없다(코어 안에 상태 파일을 두지 않는다): 덮어쓰기가 없으면 '없음'.
    r = run('sm-brief', 'brief', env={'SM_REVIEW_REPORTS_PATH': ''})
    check('brief: 덮어쓰기 없음 → 없음', r.returncode == 0 and '**검토요청 보고서:**\n- 없음\n' in r.stdout, True)
    check('brief: unit 필수 필드 8개', '필수 필드 8개' in r.stderr, True)
    r = run('sm-brief', '--hub')
    check('brief: 허브 exit', r.returncode, 0)
    check('brief: 허브 필수 필드 9개', '필수 필드 9개' in r.stderr, True)
    check('brief: 허브 장비 점검 자리 없음', '점검' in r.stdout, False)

print()
print('sm_cli: PASS %d / FAIL %d' % (PASS, FAIL))
sys.exit(1 if FAIL else 0)

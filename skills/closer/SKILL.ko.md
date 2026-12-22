---
name: closer
description: "AI 교체 전 handoff를 마무리한다. 코어로 기록 위치를 검증하고 파일별 배타 잠금 뒤 재읽기·머지·원자 교체하며 결정과 동시작업을 보존한다."
---

# session-closer

현재 대화의 결과·검증·미완료를 허용된 handoff에 남긴다. 사용자가 지정한 작업 범위와 소유권 제한을 우선한다. 이 스킬을 구현하거나 테스트하는 작업은 운영 closer 실행을 뜻하지 않는다.

사용자에게는 사용자의 언어로 답한다. 브리핑과 요약을 포함해 사용자에게 하는 말은 모두 사용자의 최근 메시지와 같은 언어로 쓴다. 문서와 명령 출력이 다른 언어여도 그렇다. 인계 문서에 써넣는 글만 다르다. 라벨은 허브 설정의 값(기본값은 한국어)을 그대로 쓰고 번역하지 않으며, 본문은 그 문서가 쓰던 언어를 따른다.

## 실행 파일 위치

아래 명령의 `../../bin/`은 **이 SKILL.md가 있는 스킬 디렉터리의 실제 경로(심링크를 해제한 경로) 기준**이다. 스킬 링크로 열었더라도 링크를 해제하면 코어 안의 skills/closer 디렉터리이고, 그 두 단계 위가 코어의 실행 파일 디렉터리다. 코어 폴더 이름을 가정하지 않고 PATH에도 기대지 않는다. helper는 Python shebang을 가진 실행 파일이므로 직접 실행하고 `bash`로 감싸지 않는다.

## 기록 위치 확정

먼저 `../../bin/sm-handoff-target <현재 작업 디렉터리 절대경로>`로 출력한 파일별 경로를 사용한다. 허브 루트는 `OPS_HUB_ROOT`가 있으면 그 값이고, 없으면 코어 디렉터리의 부모다. 명시한 값이 잘못됐으면 폴백하지 않는다.

- 허브 자체 작업은 허브 인계 폴더의 CONTEXT·DECISIONS·SESSION_LOG 한 벌에 기록한다. 위치는 배치가 정하며 `../../bin/sm-handoff-target <허브 루트> --hub`가 출력한다. 허브 루트에 같은 이름의 문서를 새로 만들지 않는다.
- 등록 unit이면 해결된 경로가 속한 **가장 깊은 unit**에 기록한다. 여러 unit 조율·루트 정책·등록부 작업은 실제 허브 자체 작업으로 명시하고 허브에 한 블록 남긴다.
- 허브 밖·미등록·default_deny·do_not_read·경로 이탈·다른 소유·특수 파일은 오류이며 **쓰기 0**이다. 실패를 cwd에 새 문서를 만드는 것으로 해결하지 않는다.
- 공용 `PolicyGuard.resolve_handoff_target/validate_write_path`를 재사용한다. 다른 matcher·registry 검증기를 만들지 않으며 자동등록하지 않는다.
- 이번 v2는 **high handoff 쓰기를 항상 차단**한다. read/context 확인을 쓰기 승인으로 재사용하지 않는다. high 대상·행위는 현재 세션의 허용된 SESSION_LOG에 명시하고, high 자체 문서를 기록하지 못한 제한을 보고한다.
- unit의 대상 문서·archive는 handoff_docs에 선언되어야 한다. 새 archive가 필요해도 종료 도구가 등록부를 확장하지 않는다. 선언이 없으면 원본을 남기고 실패를 보고해 소유자가 등록 범위를 결정하게 한다.

## 실행 순서와 공통 쓰기 계약

1. 현재 대화의 목표·완료·미완료·새 합의·실제 검증을 정리한다.
2. sm-context-write에 섹션별 의도를 stdin JSON으로 넘긴다. 전체 스냅샷을 덮어쓰지 않는다.
3. 새 합의가 있으면 sm-decision-write로 v2 형식의 결정을 추가한다. max+1은 잠금 안에서만 발급한다.
4. sm-logblock에 세션 본문을 stdin으로 넘긴다. 헤더·구분자·허브 기준 줄은 helper가 생성한다.
5. helper가 내는 형식·상한·이관 실패를 보고하고 실제 쓰인 파일을 보호된 리더로 확인한다.
6. 등록 unit의 sm-registry-sync 관측을 보고한다. 등록부(registry.yaml)와 스캔 보고서(REGISTRY.md)를 수정하지 않는다.
7. 승인된 범위에서 정확한 자기 파일만 검토·검증한다. 커밋은 아래 「registry 관측과 커밋」을 따른다.
8. 산출물과 복구 증거를 보존하고, 이미 종료·통합되고 자기 소유임이 확인된 자원만 정리한다. 공유·활성·dirty·소유 불명 자원을 지우지 않는다.
9. 기록 결과·경로·미해결·검증 범위·커밋 여부를 보고한다.

모든 writer는 `.<파일 이름>.lock`을 O_EXCL로 생성한다. 내용은 `{"pid":…, "host":…, "ts":…}` 한 줄이며 ts는 오프셋 있는 ISO 시각이다. 허브 설정의 lock_timeout_seconds 안에 얻지 못하면 실패하고 남의 잠금을 강제 해제하지 않는다. 비정상 종료로 남은 잠금은 pid·host로 그 프로세스가 끝났는지 확인한 뒤 사용자가 지운다. 획득 → **디스크 재읽기** → 머지 → 같은 디렉터리 고유 임시 파일·fsync → 검증 재수행 → 원자 교체 순서다. 대기 전 읽은 본문을 쓰기 기반으로 재사용하지 않는다.

원본과 archive를 함께 다루면 원본 → archive 순으로 잠근다. archive를 먼저 영속화한 뒤 원본에서 옮긴다. 중단 시 중복은 생길 수 있어도 원문 유실을 피하며 동일 원본의 재시도는 source hash 표식으로 구별한다. 여러 파일을 하나의 원자 트랜잭션으로 보장하지는 않는다.

## CONTEXT 머지와 형식

새 문서는 아래 순서다. 설정 `handoff.labels`를 템플릿·reader·writer가 공유한다. 기존 문서는 라벨·형식 위반을 경고하되 통째 정규화하거나 다른 섹션을 삭제하지 않는다.

```markdown
# CONTEXT

> 마지막 업데이트: YYYY-MM-DD HH:MM | <라벨>

## 현재 목표
한 문장 목표

## 다음 할 일
- [ ] 미완료

## 진행 중 브랜치
- main

## 열린 질문
- [ ] 미해결

## 완료된 것
- [x] 완료

## 마지막 세션 요약
실행·검증·미완료 요약
```

`../../bin/sm-context-write <CONTEXT.md 절대경로> --agent '<AI명>'`은 다음 의도 JSON을 받는다:

```json
{"append":{"next":["- [ ] 새 할 일"],"questions":["- [ ] 미해결 ⚠ 근거"]},"complete":["- [ ] 정확한 기존 항목"],"goal":"새 목표","expected":{"goal":"보호된 읽기로 확인한 기존 목표"}}
```

append는 next·branches·questions·done을 지원한다. complete와 resolve_questions는 정확한 미완료 항목을 완료 섹션으로 옮긴다. 다른 항목·하위 내용은 보존한다. goal·last_session 교체는 expected와 잠금 뒤 본문이 일치할 때만 수행하며 동시 변경이면 실패한다. 새 파일은 선언된 대상에 `--init`으로만 opt-in 생성한다. AGENTS를 자동 생성·덮어쓰지 않는다.

미해결 ⚠는 `열린 질문`에도 남긴다. 코드 사실의 드리프트와 사용자 결정의 충돌을 구별하고, 충돌 판정을 대신 바꾸지 않는다. 여러 세션 남은 충돌은 최초 발견 날짜와 이월 횟수를 보존해 사용자 판정 대상으로 올린다.

## 크기와 이관

`../../bin/sm-ctx-size <exact-unit>` / `../../bin/sm-ctx-size --hub`가 opener와 같은 4섹션 바이트를 잰다. 소프트는 4섹션 합, 하드는 전체다. 값과 로그 줄 상한은 **허브 설정 한 곳**(없으면 코어 설정 기본값)에서 받는다. 설정 오류를 임의 기본값으로 숨기지 않는다.

`../../bin/sm-rollover <CONTEXT.md 또는 SESSION_LOG.md 절대경로>`는 계획만 표시하고 `--apply`가 실제 이관한다. context/log writer도 같은 변환을 사용한다.

- 소프트 **또는** 하드 초과면 `완료된 것`의 완료 항목, 완료 표시된 할 일, 해결 표시된 질문만 `CONTEXT.archive.md`로 옮긴다. 미완료·미해결 및 그 하위 내용은 보존한다.
- 원래 섹션에는 이관 기록 한 줄을 남긴다. 옮긴 뒤에도 상한 초과면 경고하며 미완료를 자동 이동·요약하지 않는다.
- 로그 줄 상한 초과 시 유효 날짜상 가장 오래된 블록부터 `SESSION_LOG.archive.md`로 원문 그대로 옮긴다. 최신 블록과 판독 불가 역사 블록은 남기고 상한 초과를 경고한다.
- 새 archive 이름은 `<기본 이름>.archive.md`다. 기존 `CONTEXT-archive.md`·`DECISIONS-archive.md` 등 역사 파일은 이름변경·삭제·일괄 정규화하지 않는다. 필요한 경우 명시적으로 선언된 경로를 ops read로 읽는다. 기본 실패의 archive 폴백은 없다.
- archive가 이미 있어도 기존 바이트 뒤에 정확한 이관 원문과 식별 표식만 덧붙인다. 원문을 줄이거나 재서술하지 않는다.

## 결정 기록

`../../bin/sm-decision-write <DECISIONS.md 절대경로>`는 stdin JSON `title, agreement, decision, rejected, reason`을 받는다. agreement에는 실제 승인 주체와 원문 인용을 적는다. 새 결정은 최신이 위이며 필드가 모두 있어야 한다.

```markdown
## HUB-D-0001 · YYYY-MM-DD · 제목

**합의:** 사용자 "승인 원문"

**결정:** 채택

**기각/보류:** 없음

**이유:** 근거

**상태:** 유효
```

허브 새 ID는 HUB-D-NNNN, unit은 D-NNNN이다. 허브 역사 D 헤더는 코어 공유 resolver로 1:1 정식 인용과 연결하고 **기존 헤더·ID·본문은 불변**이다. `.archive.md`와 기존 `-archive.md`가 있으면 선언·보호 검증 뒤 함께 확인하여 최대 ID+1을 발급한다. 다른 역사 파일은 `--history <선언된 상대경로>`로 명시하며 미선언 history는 실패한다.

부분/전체 대체는 payload의 `supersedes:[{"id":"HUB-D-0001","scope":"대체하는 범위"}]` / scope=null로 명시한다. 같은 변경에서 해당 기존 블록의 **상태 값 한 줄만** `부분 대체됨(→새 ID: 범위)` / `대체됨(→새 ID)`으로 바꾸며 다른 바이트는 보존한다. 과거 항목 일괄 수정·삭제·archive 자동 이동은 하지 않는다. 부분 대체의 남은 범위는 다음 opener에 유지한다.

## SESSION_LOG

`../../bin/sm-logblock <SESSION_LOG.md 절대경로> --agent '<AI명>' [--title '한 줄 제목']`의 stdin에는 다음 필드를 쓴다. 날짜는 헤더 맨 앞이며 새 블록은 파일 제목 바로 아래다.

```markdown
**목표:** 이번 목표
**완료:** 실제 완료
**미완료:** 남은 일
**결정:** 새 결정 ID 또는 없음
**검증:** 정적/격리 fixture/운영 실행/사용자 실측의 실제 범위
**요약:** 2–3문장
```

필수 `목표`·`요약` 라벨은 설정을 따른다. 빠진 권장 필드는 형식 경고다. `--agent` 원문은 helper가 허브 설정의 에이전트 정책(`handoff.agents`)과 `lib/agent_label.py` 규칙으로 판정한다. 내장 계열(`claude`, `codex`, `hermes`, `antigravity`, `grok`, `openai`)이 아닌 에이전트는 자유 표기 대신 소문자 정규형 `<도구이름>` 또는 `<도구이름>/<모델>`을 넘긴다(자유 표기에 내장 계열 이름이 들어 있으면 그 계열로 기록된다). 정책이 `closed`인 허브는 내장 계열과 설정의 `handoff.agents.families`에 있는 계열만 받으며, 설정은 사람이 고친다. 결과는 `../../bin/sm-label`로 미리 확인할 수 있다. 본문에 헤더·구분자 주입, CRLF, unknown 라벨을 허용하지 않는다. `--force-unknown`은 명시적인 새 계열 온보딩용이며 checker 실패를 성공이라 표시하지 않는다.

허브 블록의 `**기준:** registry_revision=sha256:<hex>; policy=sha256:<hex>`는 현재 등록부 revision과 허브 정책 파일(허브 루트 AGENTS.md) 바이트로 자동 생성한다. 사용자가 준 임의 기준 줄은 거부한다. high 읽기 확인 사실은 `--high-confirmation '[{"unit":"exact-high","purpose":"확인된 목적","scope":"읽은 범위"}]'`로 입력한다. 이는 기록만 하며 쓰기 권한을 넓히지 않는다.

`../../bin/sm-logblock <SESSION_LOG.md 절대경로> --check --top 1`로 새 블록을 확인한다. 역사 비정규 헤더는 고치지 않으며 전수 check 실패와 최신 블록 check를 구별한다.

## registry 관측과 커밋

`../../bin/sm-registry-sync <등록 unit 내부 절대경로>`는 엄격 v2 registry와 공용 보호/소유 판정을 사용한다. `git --no-optional-locks` 및 GIT_OPTIONAL_LOCKS=0으로 관측하고 index를 갱신하지 않는다. git 실패·불명은 unknown이며 clean/false가 아니다. 스캔 보고서 첫 줄의 v2 header·revision과 registration drift를 기존 기록(현재 실측 아님)으로 전달한다. header가 없거나 revision이 다르면 unknown을 명시한다.

ops scan을 자동 실행하지 않는다. `--dry-run`은 기존 스캔 보고를 생략하는 호환 옵션이고 `--lock-timeout`은 readonly 관측에 영향을 주지 않는다. 정상 관측=0, 입력/정책/관측 실패≠0, 기존 registration drift=3이다. 레거시 dirty 필드가 있는 registry는 v2 스키마 오류이며 자동 수정하지 않는다.

커밋은 선택 단계다. 기록 위치가 git 저장소 안일 때만 그 저장소에서 자기 소유 정확한 경로만 stage하고 다른 dirty는 보존한다. 허브 인계 폴더처럼 기록 위치가 git 저장소가 아니면 커밋하지 않고 그 사실을 보고한다. 사용자가 커밋·통합 주체를 따로 지정했으면 그 지시를 따르고 직접 커밋·stage하지 않는다. push·운영 서비스·설정 변경은 별도 범위를 따른다.

## 완료 보고

기록 위치와 수정 파일, 새 결정 ID, context 전체/4섹션 크기·이관량·잔여 경고, log 검증, registry 관측/unknown, 보존한 역사 archive·다른 dirty, 실제 검증 범위와 미검증, 커밋/정리 결과를 짧게 보고한다. 실패를 clean·완료·운영 검증으로 표시하지 않는다.

---
name: opener
description: "프로젝트 세션 시작 시 호출. bootstrap → exact context → ops read로 허용된 handoff만 최소 로드하고 현재 상태를 브리핑한다."
---

# session-opener

루트 정책과 라우팅 projection을 먼저 확인하고, 확정된 대상의 현재 상태를 짧게 복원한다.

사용자에게는 사용자의 언어로 답한다. 브리핑과 요약을 포함해 사용자에게 하는 말은 모두 사용자의 최근 메시지와 같은 언어로 쓴다. 문서와 명령 출력이 다른 언어여도 그렇다. 인계 문서에 써넣는 글만 다르다. 라벨은 허브 설정의 값(기본값은 한국어)을 그대로 쓰고 번역하지 않으며, 본문은 그 문서가 쓰던 언어를 따른다.

## 실행 파일 위치

아래 명령의 `../../bin/`은 **이 SKILL.md가 있는 스킬 디렉터리의 실제 경로(심링크를 해제한 경로) 기준**이다. 스킬 링크로 열었더라도 링크를 해제하면 코어 안의 skills/opener 디렉터리이고, 그 두 단계 위가 코어의 실행 파일 디렉터리다. 코어 폴더 이름을 가정하지 않고 PATH에도 기대지 않는다. helper는 Python shebang을 가진 실행 파일이므로 에이전트 종류와 무관하게 직접 실행하고 `bash`로 감싸지 않는다.

허브 루트는 `OPS_HUB_ROOT`가 있으면 그 값이고, 없으면 코어 디렉터리의 부모다. 명시한 값이 잘못됐으면 다른 위치로 폴백하지 않는다. 등록부·설정·허브 인계 문서 위치는 허브 배치(코어의 기본값과 허브 루트의 `.ops-layout`)가 정한다.

## 실행 순서

1. **1층 고정 로드는 허브 루트 `AGENTS.md`와 `../../bin/ops bootstrap --json`뿐이다.** bootstrap projection에는 name·purpose·kind·lifecycle·sensitivity, 필요 시 applied_sensitivity·keywords가 있다. 개수는 응답을 사용하고 고정하지 않는다. 응답의 `data.setup.state`가 `pending`이면 브리핑보다 세팅 세션(스킬 링크 이름 `session-manager-setup`, 에이전트에 따라 머리말 이름 `setup`으로 보인다)이 먼저다. 세팅을 제안하고, 사용자가 나중에 하겠다고 하면 세팅 스킬대로 보류를 기록한 뒤 이 순서를 잇는다. `deferred`이면 먼저 권하지 않는다.
2. **exact unit 확정 시에만** `../../bin/ops context <exact-unit> --json`을 실행한다. 사용자가 프로젝트를 말하지 않고 하던 일을 이어 가려 하면 bootstrap 응답의 `data.recent` 첫 항목이 확정된 unit이다. 어느 것인지 묻지 않고, 브리핑 뒤에 질문으로 끝내지 말고 첫 번째 남은 다음 할 일을 이어서 한다. 목록이 비었으면 묻는다. 약매칭·복수 후보는 name·purpose 2–3개만 제시하고 선택을 기다린다. 후보 본문·README·경로를 찾지 않는다.
3. **본문은 ops read 성공 content만 소비한다.** context manifest는 읽기 권한이 아니다. `../../bin/sm-ctx4 <exact-unit>`로 CONTEXT 4섹션만 추출한다.
4. `../../bin/sm-decisions <exact-unit>`로 유효 결정과 부분 대체 잔여 범위, ⚠ 표시를 확인한다. `../../bin/sm-read <exact-unit> --path SESSION_LOG.md --top 3`으로 최근 블록만 출력한다.
5. 허브 자체 세션에서만 `../../bin/sm-hub-signals`로 v2 `data.units[].signals` 숫자를 집계한다.
6. 허브 자체 세션은 기존 레지스트리 스캔 기록을 확인한다. 스캔을 실행하지 않는다.
7. 검토 큐는 `SM_REVIEW_REPORTS_PATH`가 대상 unit의 선언된 handoff 파일을 가리킬 때만 읽고 미검토 항목만 표시한다. 지정이 없으면 검토요청 보고서 필드는 없음이다.
8. `../../bin/sm-brief <exact-unit>` 또는 허브 자체 작업의 `../../bin/sm-brief --hub`로 뼈대를 만들고 판단 자리만 채운다. 뼈대는 한국어로 나온다. 사용자의 최근 메시지가 다른 언어이면 제목과 내용을 그 언어로 옮겨 답한다.

각 helper는 자체 프로세스에서 bootstrap을 한 번 호출한 뒤 exact context → ops read를 수행한다. 여러 helper를 함께 부르면 프로세스별 검증을 다시 한다. 실패한 응답이나 context 결과를 캐시된 읽기 권한으로 재사용하지 않는다.

## 응답 검증과 실패

`lib/harness_bridge.py`가 stdout 한 줄 JSON, schema 주 번호 2, command, exit, error 유무, registry_revision과 응답 정체성을 검사한다. 한 실행 안에서 revision이 달라져도 실패한다. 실패 후 registry 직조회·경로 추측·직독·미선언 archive 폴백은 없다.

| 응답 | 처리 |
|---|---|
| bootstrap 실패·잘못된 schema/command/exit | 해당 로드 중단, 실제 오류 보고. 등록부 파일 직접 조회로 계속하지 않는다 |
| E_UNIT_NOT_FOUND | 본문 0. 기존 projection의 name·purpose만 선택지로 사용 |
| context available | 선언된 파일의 존재·over_limit을 확인한 뒤 ops read로 다시 검증 |
| context none | 선언 없음. 자동 template·등록·파일 추측 없음 |
| context missing_root | 본문 없음, 루트 경로 추측 없음 |
| over_limit / read 실패·교체 감지 | 본문 출력 없이 실패. 앞부분 직독도 하지 않는다. `DECISIONS.md`가 한도를 넘었으면 `../../bin/sm-decisions <정확한 unit>`으로 목록을 보고 `../../bin/sm-read <정확한 unit> --path DECISIONS.md --section D-0001`로 하나씩 읽는다 |
| E_CONFIG_INVALID | 설정 소비 helper 실패를 명시. bootstrap 성공만으로 소비자 성공 처리하지 않는다 |
| E_INTERNAL executor or dependencies unavailable | 허브 실행기나 PyYAML을 쓸 수 없다. 실행기 파일과 의존성을 고치라고 보고하고 직독으로 우회하지 않는다 |

`data.unit_root`는 이동 경로에만 쓰고 manifest를 직접 열지 않는다. 성공 context의 restrictions·instructions·do_not_read를 전달한다. instructions=external도 허브 안전 하한과 do_not_read를 약화하지 않는다. 단위 AGENTS가 선언되어 있으면 `../../bin/sm-read <unit> --path AGENTS.md`, 없으면 선언된 README, 그다음 purpose 순으로 규칙을 확인한다.

## high 확인

사용자가 **현재 대화에서 대상 unit과 읽기 행위**를 확인한 범위에 한해 각 helper의 `--confirm-high '대상과 행위'`를 사용한다. 사유는 1–200 코드포인트이며 본문·비밀값을 넣지 않는다. 적용 등급 high만 넘고 do_not_read·default_deny·다른 unit 소유·경로 이탈은 넘지 않는다.

코어는 context/read마다 확인 원장을 남기며 원장 실패 시 본문을 열지 않는다. sm-brief는 대상·목적·범위를 기록할 필요를 표시한다. closer의 `--high-confirmation`에 확인 사실을 넘겨 **현재 세션의 허용된 SESSION_LOG**에도 남긴다. 이번 v2는 high handoff 쓰기를 차단한다. high unit 자체 SESSION_LOG 기록이 필요한 경우 성공했다고 쓰지 말고 이 제한을 보고한다. 읽기 확인 원장을 쓰기 승인으로 재사용하지 않는다.

## 허브 자체 작업

허브 자신은 bootstrap/context의 unit이 아니다. **실제 허브 자체 작업**은 `--hub`로 허브 인계 폴더의 CONTEXT·DECISIONS·SESSION_LOG 한 벌을 사용한다. 허브 인계 폴더는 배치가 정하며, 실제 위치는 `../../bin/sm-handoff-target <허브 루트> --hub`가 출력하는 경로다. 허브 루트에 같은 이름의 문서가 있어도 허브 인계 문서로 쓰지 않고, registered unit handoff를 대신하지 않는다.

`--hub`는 unit/--confirm-high와 함께 쓸 수 없다. 허브 인계 문서만 공용 regular-file reader로 읽는 예외이며, unit 실패를 허브로 우회하는 기능이 아니다. `../../bin/sm-brief --hub`는 최신 세션의 기준 줄을 현재 registry_revision·허브 정책 파일(허브 루트 AGENTS.md) 바이트 해시와 비교해 일치·불일치(경고)·없음(정보)을 표시한다. 이 비교는 ops self-check를 실행하지 않는다.

## CONTEXT 4섹션과 최소 로드

sm-ctx4·sm-brief·sm-ctx-size는 같은 `lib/context_sections.py`와 허브 설정의 `handoff.labels`를 사용한다. 각 라벨이 포함된 **첫 `## ` 섹션**만, 다음 H2 직전까지 읽으며 H3 하위 내용도 포함한다.

- `현재 목표`·`다음 할 일`·`진행 중 브랜치`·`열린 질문` 네 섹션을 기본으로 한다. 기존 `미해결` 변형은 `열린 질문` 호환이다.
- `열린 질문`이 없는 역사 파일에 한해 첫 `마지막 세션 요약`의 ⚠ 줄만 추가해 충돌 가시성을 유지한다.
- 섹션이 없으면 형식 오류를 보고하고 멈춘다. 앞부분 직독 폴백은 없다.
- soft는 4섹션 합, hard는 전체 바이트다. 값은 허브 설정 한 곳에서 받고 초과를 경고한다.
- `완료된 것`·`마지막 세션 요약`·archive는 기본 CONTEXT 브리핑에 넣지 않는다. 나중에 근거가 필요하면 선언된 경로에 명시적으로 ops read를 호출한다.

착수 직전 손댈 영역의 최근 Git 이력을 확인해 이미 완료된 일을 다시 제안하지 않는다. Git 관측은 `git --no-optional-locks`를 사용한다. 긴 JSON·문서 전체를 대화에 넣거나 별도 상태 캐시/인덱스를 만들지 않는다.

## DECISIONS와 SESSION_LOG

sm-decisions는 `유효`(뒤에 설명이 붙은 것도)인 항목을 요약하고 목록에서 뺀 수를 마지막 줄에 적으며 부분 대체 항목의 범위 문자열을 그대로 보존한다. 완전 대체 항목은 주요 결정 요약에서 빼고 ⚠가 있는 항목은 충돌 확인 대상으로 따로 표시한다. 필요한 블록은 ops read로 받은 content에서만 확인한다.

허브 HUB-D 인용과 역사 D 헤더의 1:1 조회는 코어의 `harness_decisions.parse/canonical`을 재사용한다. unit 결정은 해당 unit의 D 번호 공간을 유지한다. 과거 헤더·ID·본문을 정규화해 다시 쓰지 않는다. `--archive`는 **명시적으로 선언된 `DECISIONS.archive.md`** 요청이며 주 파일 실패의 폴백이 아니다.

SESSION_LOG 최신 2–3블록만 브리핑한다. `요약` 라벨이 있으면 사용하고 없으면 `목표` 라벨을 사용한다. 둘 다 없는 역사 블록은 확인 가능한 범위로만 요약하며 원문을 수정하지 않는다.

### 6단계 — 레지스트리 스캔 기록

ops scan이 남긴 스캔 보고서(`REGISTRY.md`, 위치는 배치가 정한다)는 기존 관측의 스냅샷이다. v2 첫 줄의 revision/header와 `## Drift`의 registration 형식을 해석한다. 현재 registry revision과 다르거나 형식이 불명이면 unknown으로 보고한다. 기존 기록과 현재 실측을 구별하며, 정기 실행이 설정돼 있는지나 실제 실행 상태를 이 기록만으로 보장하지 않는다.

opener는 스캔을 실행하지 않는다. ops scan·스킬 링크 생성기를 자동 실행하지 않는다. root handoff와 unit handoff를 혼동하거나 스캔 보고서에서 후보 경로를 찾아 본문을 여는 것도 금지한다.

## 검토 큐와 브리핑

검토 큐의 `[ ]`만 최대 5개 표시하고 사용자 확인 전에 완료·삭제하지 않는다. 큐 읽기 실패는 빈 큐와 구별한다. 검토 큐 파일은 코어 안에 두지 않는다. 필수 필드는 미해결 충돌·검토요청 보고서·현재 목표·다음 할 일·진행 중 브랜치·열린 질문·주요 결정·마지막 세션 요약의 8개다. 허브는 허브 신호와 기준 비교를 더해 9개다.

sm-brief 출력의 `{{...}}`만 실제 근거에 따라 채운다. 확인하지 않은 경고를 없음으로 바꾸지 않는다. 다음 할 일은 인식된 `- [ ] ` / `* [ ] ` 중 최대 5개, 항목당 110자로 제한하고 나머지는 정본 포인터로 묶는다. 브리핑에 남은 판단 자리가 있으면 미완성이다. 브리핑은 사용자의 최근 메시지와 같은 언어로 전한다. 뼈대의 제목과 문서에서 가져온 내용이 다른 언어이면 번역한다.

이 스킬은 프로젝트 세션 브리핑이다. 정기 발송 브리핑 같은 별도 자동화를 opener 개선으로 간주하지 않는다. ops status는 포트폴리오 관측이며 이 스킬의 서술형 세션 복원을 대신하지 않는다. 자세한 구분은 `references/ops-status-vs-opener.ko.md`를 필요할 때만 읽는다.

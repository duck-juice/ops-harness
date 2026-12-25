# 허브 AGENTS.md (예시)

`init`이 허브 루트에 `AGENTS.md`로 복사하는 정책 예시다(손으로 설치할 때는 직접 복사한다). 코어의 `verify --env-contract`는 이 파일에 필수 문구(P1~P7)가 모두 있는지, 금지 패턴이 없는지 검사한다. 문구는 한국어로 고정돼 있다. 고쳐 쓸 때 아래 필수 문구를 지우지 않는다.

## 시작 절차

이 문서의 `ops`는 허브 루트의 `./ops`다(코어의 실행 파일로 가는 진입 링크). PATH에 있는 다른 `ops`를 쓰지 않는다. 다른 `ops`는 다른 허브를 읽는다.

1. 에이전트는 허브 루트(이 파일이 있는 폴더)에서 연다. 프로젝트 폴더에서 열면 에이전트에 따라 이 정책과 스킬을 받지 못한다.
2. 세션을 시작하면 허브 루트에서 `./ops bootstrap --json`으로 허브의 등록 현황과 라우팅 정보를 받는다. 응답은 자르지 않고 끝까지 읽는다. 잘렸거나 보이는 unit 수가 `data.unit_count`보다 적으면 다시 읽는다.
3. 사용자가 프로젝트를 말하지 않고 하던 일을 이어 달라고 하면 `data.recent`의 첫 항목부터 시작한다. 그 unit의 인계 문서에서 남은 일을 찾아, 어느 것인지나 할지를 묻지 않고 바로 한다. 목록이 비었으면 묻는다. 이 목록에는 민감도가 high인 unit이 나오지 않는다. 그런 unit이 `data.units`에 하나라도 있으면, 시작하기 전과 마지막 답에 어느 unit을 이어 했는지와 high unit의 일은 목록에 없다는 것을 한 문장으로 알린다.
4. 응답의 `data.setup.state`가 `pending`이면 요청을 처리하기 전에 세팅 세션(스킬 링크 이름 `session-manager-setup`, 에이전트에 따라 머리말 이름 `setup`으로 보인다)을 연다. 사용자가 나중에 하겠다고 하면 그 뜻을 기록하고 원래 요청으로 돌아간다. `deferred`이면 먼저 권하지 않고 사용자가 세팅을 요청할 때만 연다. `data.setup`이 없으면 세팅 신호는 없다.
5. bootstrap 응답에 `W_SETUP_STATE_INVALID` 경고가 있으면 세팅 상태를 읽을 수 없다는 뜻이다. 사용자에게 알리고 세팅을 할지 묻는다.
6. 작업할 unit이 정해지면 정확한 이름으로 `./ops context <unit> --json`을 부른다. 응답의 `purpose`와 선언된 인계 문서 목록으로 범위를 확인한다.
7. 선언된 인계 문서 본문은 `./ops read <unit> <상대경로> --json`으로만 읽는다. 등록되지 않은 이름은 `E_UNIT_NOT_FOUND`로 거절된다. 이름을 추측하거나 비슷한 이름으로 대체하지 않는다.

스킬 목록에 세팅 스킬(`session-manager-setup` 또는 `setup`)이 보이지 않으면 허브 루트의 `.agents/skills/session-manager-setup/SKILL.md`를 직접 읽고 그대로 따른다. 세션을 여는 스킬과 닫는 스킬도 같은 방식으로 `.agents/skills/session-manager-opener/SKILL.md`와 `.agents/skills/session-manager-closer/SKILL.md`를 읽는다.

허브 명령이 오류로 끝나 원인을 모르거나 사용자가 허브 점검을 요청하면 `./ops doctor --json`으로 진단한다. 이 명령은 아무것도 쓰지 않는다. 고치는 순서는 진단 스킬(`session-manager-doctor` 또는 `doctor`)을 따른다.

## 읽기 경계

- 등록부, 생성된 등록부 보고서, 인계 문서를 셸 명령(cat, head, less, sed 등)으로 직접 열지 않는다. 같은 정보는 `./ops` 명령이 경계를 지켜 돌려준다.
- 거부 영역(등록부의 기본 거부와 unit별 읽기 금지)은 읽지 않는다. 경계 판정에 걸리면 `policy_blocked`로 응답하며, 우회하지 않는다.
- 거부 영역이 어디인지는 `./ops bootstrap --json`의 `data.default_deny`(허브 전체)와 `./ops context <unit> --json`의 `data.do_not_read`(그 unit)에 글롭으로 나온다. 거기에 맞는 경로는 읽기 도구, 검색 도구, 셸 명령 어느 것으로도 열지 않으며 검색 범위에서도 뺀다. 그 안의 값이 필요하면 사용자에게 묻는다.
- 민감도가 high인 unit은 `confirmation_required`가 돌아온다. 사용자가 대상과 목적을 승인한 뒤에만 `--confirm-high "<대상·목적·범위>"`를 붙여 다시 부른다. 승인 없이 붙이지 않는다.

## 인계 문서

- 허브 단위 인계 문서(CONTEXT.md, DECISIONS.md, SESSION_LOG.md)는 `workspace/hub/` 아래에 둔다.
- unit의 인계 문서는 그 unit 폴더 안에 둔다. 세션을 마칠 때 변경·검증·미완료를 기록한다.
- unit의 파일을 고치거나 만든 요청은 한 줄만 고쳤어도 **마지막 답을 쓰기 전에** 그 unit의 CONTEXT.md에 적는다. 마치자는 말을 기다리지 않는다. 파일을 고치지 않고 답만 한 대화에는 적지 않고, 민감도가 high인 unit은 제외한다. 문서를 편집 도구로 직접 고치지 않고 허브 루트에서 아래 명령을 쓴다(`--agent`에는 `claude`, `codex`처럼 자신의 도구 이름).
  `printf '%s' '{"append":{"done":["- [x] 한 일"],"next":["- [ ] 남은 일"]}}' | ./.agents/skills/session-manager-closer/../../bin/sm-context-write "$PWD/<unit 폴더>/CONTEXT.md" --agent <이름>`
  `next`는 남은 일이 있을 때만 넣고, 사용자가 준 조건(숫자, 형식, 문구)을 말한 그대로 적는다. `다음 할 일`에 있던 것을 끝냈으면 `done` 대신 `"complete":["- [ ] 원래 줄 그대로"]`를 넣는다(`append` 안이 아니라 바깥이다). 사용자가 앞으로의 규칙이나 결정을 말했으면 같은 때 같은 폴더의 `sm-decision-write "$PWD/<unit 폴더>/DECISIONS.md"`에도 적는다(표준 입력 JSON의 `title`, `agreement`, `decision`, `rejected`, `reason`).
- 사용자가 "오늘은 여기까지"처럼 마치자고 하면 닫는 스킬(`session-manager-closer`)을 바로 열어 작업한 unit의 인계 문서를 묻지 않고 기록한다. 결정과 사용자가 정한 규칙은 `sm-decision-write`로 그 unit의 DECISIONS.md에 적는다. 사람 이름과 이메일은 적지 않는다. 묻는 것은 허브 전체 규칙으로 올릴 때뿐이다.
- 기록을 지우거나 되돌리지 않는다. 번복은 새 결정으로 남긴다.

## 런북과 사고 기록

- 장애나 오류를 다루기 전에 그 unit의 `runbooks/` 폴더와 다른 unit의 `runbooks/` 폴더에서 같은 증상의 사고 기록과 런북을 찾아 먼저 따른다. 찾을 때 거부 영역과 민감도가 high인 unit은 뺀다.
- 문제를 해결했으면 그 unit의 `runbooks/Incident_History.md`에 날짜, 증상(오류 문구 그대로), 원인, 조치, 확인(명령과 결과)을 적는다. 전에 있던 일이면 이전 건을 가리킨다.
- 같은 조치를 두 번 했으면 런북으로 올린다. 런북에 장비 주소와 비밀값을 복제하지 않는다. 정본의 이름과 위치를 가리키고, 사용자 확인이 필요한 단계를 표시한다.
- 양식은 코어의 `templates/runbooks/`를 따른다.

## 승인이 필요한 일

- 외부 발신, 비밀 값 접근, 되돌릴 수 없는 삭제는 사용자 확인 뒤에 한다.
- 프로젝트 등록은 `./ops add-unit`으로만 하고 프로젝트마다 사용자 확인을 받는다. 등록부 파일을 손으로 고치지 않는다.
- 허브 밖의 폴더를 허브로 옮기는 일은 폴더마다 사용자 확인을 받는다. 옮길 자리에 같은 이름이 있으면 멈추고, 지우거나 덮어쓰지 않는다.
- 이 허브의 보호·승인 경계를 낮추는 변경(정책 문구 삭제, 거부 규칙 제거)은 사용자 지시 없이 하지 않는다.

## 응답

- 답은 짧고 구체적으로 쓴다. 확인하지 못한 것은 확인하지 않았다고 쓴다.

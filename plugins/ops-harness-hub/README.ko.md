# ops-harness-hub 플러그인

[English](README.md) | [한국어](README.ko.md)

여러 프로젝트를 한 허브에서 운영하는 [ops-harness](https://github.com/duck-juice/ops-harness)의 Claude Code 플러그인입니다. 세션을 열고, 닫고, 허브를 세팅하고, 진단하는 스킬과 세션 시작 안내를 더합니다. 플러그인에는 코어가 들어 있지 않습니다. 언제나 사용자의 허브 안에 있는 코어를 부릅니다.

## 설치

```bash
claude plugin marketplace add duck-juice/ops-harness
claude plugin install ops-harness-hub@ops-harness-hub
```

Claude Code 2.1.139 이상이 필요합니다. 그보다 오래된 버전에서는 세션 시작 안내가 나오지 않습니다.

설치한 뒤 Claude Code에 "허브를 세팅해 줘"라고 말하십시오. 허브가 이미 있으면 위치를 묻고, 없으면 만드는 명령을 보여 준 뒤 확인을 받아 실행합니다.

## 들어 있는 것

| 이름 | 하는 일 |
|---|---|
| `ops-harness-hub:setup` | 허브 위치 연결, 허브 세팅, 프로젝트 등록 |
| `ops-harness-hub:opener` | 프로젝트의 현재 상태 브리핑 |
| `ops-harness-hub:closer` | 다음 세션을 위한 인계 기록 |
| `ops-harness-hub:doctor` | 읽기 전용 진단과 확인받은 수리 |
| 세션 시작 훅 | 허브 안에서 연 세션에만 프로젝트 이름과 할 일을 몇 줄로 알림 |

## 알아 둘 점

- 훅은 허브 밖에서 아무것도 출력하지 않고, 무엇이 실패해도 세션을 막지 않습니다. 용도 문구와 문서 본문은 싣지 않습니다.
- 허브 위치는 플러그인 데이터 폴더의 `hub-root` 파일 한 줄에 저장합니다. 플러그인을 지우면 함께 지워지므로 다시 설치하면 다시 연결합니다. 허브 자체는 지워지지 않습니다.
- 훅과 스킬의 명령은 셸의 환경 변수를 코어에 넘기지 않습니다. 연 저장소의 설정이 허브 위치, `PATH`, 임시 폴더를 바꾸지 못하게 하기 위해서입니다. 그래서 `SM_REVIEW_REPORTS_PATH`로 지정하는 검토 큐와 셸의 프록시 설정은 플러그인에서 쓸 수 없습니다.
- 허브와 코어, `hub-root` 파일의 소유자가 현재 사용자가 아니면 실행하지 않습니다.
- 신뢰한 저장소는 자기 훅을 직접 등록할 수 있습니다. 그것은 Claude Code의 신뢰 경계이고 이 플러그인이 막지 못합니다.
- 같은 이유로, 신뢰한 저장소에 `.claude/commands/ops-harness-hub/opener.md`나 `.claude/skills/ops-harness-hub:closer/`가 있으면 Claude Code가 이 플러그인의 스킬 대신 그것을 엽니다(2.1.355에서 확인). 남의 저장소를 허브에 넣을 때는 신뢰하기 전에 `.claude/` 폴더를 살펴보십시오.
- 플러그인과 코어는 서로를 갱신하지 않습니다. 버전의 앞 두 자리가 다르면 세션 시작 때 알리고, 고치는 법은 `ops-harness-hub:doctor`가 보여 줍니다.

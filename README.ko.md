# ops-harness

[English](README.md) | [한국어](README.ko.md)

여러 프로젝트를 한 허브에 등록해 두고, AI 에이전트가 인계 문서는 정해 둔 것만 읽고 이어서 작업하게 하는 코어입니다.

![흩어진 전선이 허브를 설치하면 한 다발로 모이고, 프로젝트를 더하면 전선 한 가닥이 들어오고, Claude Code에서 작업을 마무리하면 주황 매듭으로 묶이고, Codex가 그 매듭에서 이어 가는 영상입니다.](docs/images/demo.gif)

## 바로 설치

```bash
mkdir -p "$HOME/ops-harness" && cd "$HOME/ops-harness"
git clone https://github.com/duck-juice/ops-harness.git core && core/bin/init
```

끝나면 이 허브 폴더에서 에이전트를 여십시오. `init`이 찍는 안내는 이번 판에서 한국어입니다. `init`이 하는 일과 세팅 대화는 아래 "설치"에 있습니다. macOS와 Linux, Python 3.9 이상, git, bash 3.2 이상이 필요합니다.

## 에이전트별로 되는 것

| 되는 것 | Claude Code | Codex |
|---|---|---|
| 허브 루트에서 열면 정책과 스킬을 받음 | 됨 | 됨 |
| 프로젝트 폴더에서 열면 허브 정책을 읽음 | 읽음 | 읽지 않음 |
| 자체 git 저장소인 프로젝트 폴더에서 여는 스킬과 닫는 스킬 | 플러그인을 설치하면 보임 | 등록할 때 연결을 만들면 마무리가 남음(3회 중 3회). 만들지 않으면 남지 않음 |
| 읽기 거부 규칙 | 읽기 도구, 내장 검색 도구, `cat`을 막음 | 만들지 않음 |

잰 버전과 조건은 아래 "에이전트를 여는 위치"에, 되지 않는 것은 "아직 안 되는 것"에 있습니다.

## 무엇이 남나

기억 엔진이 없습니다. 프로젝트마다 사람이 읽을 수 있는 문서 몇 개를 남기고, 규칙은 승인한 것만 넣습니다.

프로젝트가 몇 개이고 에이전트 하나만 쓴다면 `AGENTS.md`에 "시작할 때 인계 메모를 읽는다. 끝날 때 고치고, 없으면 만든다"는 몇 줄로 충분합니다. 짧은 시험에서 그쪽이 같거나 나았고 값도 덜 들었습니다.

![AI 에이전트는 허브 폴더 하나의 정책과 스킬을 따릅니다. core/의 ops 명령과 세션 도구로 브리핑을 받고 작업을 기록합니다. 프로젝트 파일은 직접 고칩니다. workspace/에는 등록부와 프로젝트가 있고 프로젝트마다 CONTEXT, DECISIONS, SESSION_LOG가 있습니다. state/에는 원장, 로그, 백업이 있습니다.](docs/images/overview.ko.svg)

구성은 다섯 가지입니다.

- 설치 명령(`bin/init`): 빈 허브를 한 번에 만듭니다. 폴더, Python 환경, 정책, 포인터, 스킬 링크를 만들고 "세팅 필요" 표시를 남깁니다.
- `ops` 명령 12개: 등록부(registry)를 읽어 unit 목록, 인계 문서, 상태를 JSON으로 돌려주고, 읽기 경계(거부 영역, 민감도 확인)를 코드로 강제합니다. 등록부에 unit을 더하는 명령은 `add-unit` 하나이고, 세팅 진행 상태는 `setup`이 기록합니다. `link-skills`는 프로젝트 폴더에 여는 스킬과 닫는 스킬의 연결을 만들고 걷어냅니다. `doctor`는 허브 설치를 읽기 전용으로 진단합니다.
- `sm-*` 세션 인계 도구와 스킬(`session-manager-opener`, `session-manager-closer`, `session-manager-setup`, `session-manager-doctor`): 세션을 열 때 브리핑하고 닫을 때 기록합니다(아래 "작동 방식"). 닫을 때 되풀이된 교정과 실패도 모아 규칙으로 남기자고 제안합니다(아래 "배운 것 남기기"). 세팅 스킬은 허브를 처음 만든 뒤 한 번 열려 환경 점검, 프로젝트 모으기와 등록, 첫 기록을 에이전트와의 대화로 진행합니다. 진단 스킬은 `ops doctor`의 결과를 풀어 설명하고 확인받은 것만 고칩니다.
- 스킬 링크 생성기(`bin/gen-skill-links`): 허브의 스킬을 에이전트가 찾는 폴더에 상대 심링크로 노출합니다.
- Claude Code 플러그인(`plugins/ops-harness-hub`, 선택): 어느 폴더에서 열어도 같은 스킬을 쓰게 하고 세션을 열 때 허브 상태를 몇 줄로 알립니다.

이 저장소는 코어만 담습니다. 등록부, 프로젝트, 실행 상태는 받는 사람의 허브 폴더에 둡니다. 설치는 위 "바로 설치"의 명령이고, 같은 결과를 손으로 만드는 절차는 "설치(수동)"에 있습니다(남은 일은 `docs/next-steps.ko.md`).

문서와 스킬은 영어와 한국어로 있습니다. 허브 정책과 인계 문서 템플릿, 일부 출력 문구는 이번 판에서 한국어뿐입니다(아래 "언어").

## 작동 방식

### 세션 잇기

세션을 닫을 때 남긴 문서에서 다음 세션이 시작합니다. 갱신은 잠금과 원자 교체로 합니다.

```mermaid
flowchart TB
  accTitle: 세션이 이어지는 흐름
  accDescr: 세션을 열면 인계 문서로 브리핑을 받고, 작업한 뒤 세션을 닫으며 인계 문서를 갱신합니다. 다음 세션은 그 문서에서 다시 시작합니다.
  open["<b>열기</b><br/>현재 상태 브리핑"] --> work["<b>작업</b>"]
  work --> close["<b>닫기</b><br/>바뀐 내용 기록"]
  close --> docs[("CONTEXT<br/>DECISIONS<br/>SESSION_LOG")]
  docs -->|다음 세션| open
```

### 일을 마칠 때마다 적기

에이전트는 unit의 파일을 고치거나 만든 일이면 한 줄만 고쳤어도 마지막 답을 쓰기 전에 그 unit의 `CONTEXT.md`에 **묻지 않고** 적습니다. 파일을 고치지 않고 답만 한 대화와 민감도 high인 unit은 적지 않습니다. 허브 정책에 적은 지시이고 코드가 시키는 것은 아닙니다. 지어낸 허브에서 Claude Code(Claude Haiku 5.5, Sonnet 5.6, 요청은 대부분 한국어)로 재었더니, 기록 여부를 센 세 가지 과제의 40회 모두 `CONTEXT.md`에 적혔습니다(그중 24회는 끝맺는 말 없이).

- 문서가 저장소에 들어 있으면 고친 `CONTEXT.md`가 커밋에 섞이거나, 커밋 뒤에 고친 채 남을 수 있습니다.
- Claude Code의 기본 권한에서는 적을 때마다 승인을 묻습니다. 묻지 않게 하려면 허용 규칙 `Bash(printf:*)`, `Bash(./core/bin/sm-context-write:*)`, `Bash(./core/bin/sm-decision-write:*)`를 넣으십시오. 마지막 규칙은 규칙이나 결정을 말한 일에서 결정을 적을 때 쓰입니다. 앞의 규칙은 적는 때만이 아니라 `printf`로 시작하는 명령에 모두 적용됩니다.
- 프로젝트 폴더에서 연 Codex는 허브 정책을 읽지 않으므로 마무리 때만 적습니다.
- 끄려면 허브 정책(`AGENTS.md`)에서 그 항목을 지우십시오. `init`과 `doctor`는 빠진 문장으로 알리지만 스스로 더하지 않습니다.

### 읽기 경계

`ops read`는 인계 문서를 돌려주기 전에 두 가지를 확인합니다. 승인을 받아도 거부 영역은 열리지 않습니다.

```mermaid
flowchart TB
  accTitle: 인계 문서 읽기가 허용, 확인, 거부로 갈리는 과정
  accDescr: ops read는 민감도가 high인 프로젝트이면 사용자 확인을 요구합니다. 그다음 등록된 인계 문서이고 거부 영역 밖일 때만 본문을 돌려주고, 아니면 거부합니다. 확인을 받아도 거부 영역은 열리지 않습니다.
  ask["에이전트: ops read"] --> high{{"민감도가<br/>high인가?"}}
  high -->|예| confirm["<b>확인</b><br/>사용자 승인 필요"]
  high -->|아니요| allowed{{"등록된 문서이고<br/>거부 영역 밖인가?"}}
  confirm -->|승인됨| allowed
  allowed -->|예| ok["<b>허용</b><br/>본문 반환"]
  allowed -->|아니요| no["<b>거부</b><br/>본문 없음"]
```

이 검사는 `ops` 명령을 거친 읽기에만 걸립니다. 운영체제 수준의 격리가 아니므로, 같은 사용자로 셸을 쓰는 에이전트가 파일을 직접 여는 것까지 막지는 못합니다. 거부 규칙은 읽기 도구, 내장 검색 도구, `cat`을 막습니다. 셸의 `grep -r`, `rg`, 스크립트는 막지 못합니다.

## 함께 쓰면 더 좋은 도구들

**기록은 Markdown에, 기억은 Hindsight에, 비밀은 Infisical에.**

두 도구 없이도 하네스를 쓸 수 있습니다. `bin/init`은 두 서비스를 설치하거나 연결하지 않습니다.

| 이런 일이 잦다면 | 함께 쓰는 방법 |
|---|---|
| “지난번에도 배포가 멈췄는데, 어떻게 해결했지?” | [Hindsight](https://hindsight.ai/oss/)로 여러 프로젝트의 장애 기록과 결정을 검색한 뒤 원문에서 현재 절차를 확인합니다. [직접 연결해 보기](docs/hindsight.ko.md) |
| “테스트할 때마다 API 키를 채팅에 붙여 넣어야 하나?” | [Infisical](https://github.com/Infisical/infisical)에 키를 보관하고 필요한 명령에만 전달하도록 설정합니다. [자체 호스팅 예시](docs/secrets-infisical.ko.md)를 제공하며 하네스에는 키 주입 명령이 없습니다. |

## 요구사항

- Python 3.9 이상. 실행 중 `fcntl`을 쓰므로 Windows에서는 쓸 수 없습니다. macOS와 Linux를 대상으로 합니다.
- PyYAML 6.0 이상. 저장소에 묶어 넣지 않았습니다. `init`이 허브의 상태 폴더 아래 Python 환경에 설치하므로 처음 설치할 때 네트워크가 필요합니다. 수동 설치나 `init --executor`를 쓸 때는 직접 설치합니다(`requirements.txt`). 묶을지는 아직 정하지 않았습니다.
- git, bash 3.2 이상.

## 허브 배치

받는 사람의 허브는 폴더 하나이고 세 부분으로 나뉩니다. 이름은 `lib/layout.defaults`에서 정하며, 바꾸는 방법은 `docs/layout.ko.md`에 있습니다.

```
<허브>/
├── ops                          core/bin/ops 로 가는 상대 심링크(허브 루트의 진입점)
├── AGENTS.md                    허브 정책(init 이 templates/hub/AGENTS.md 에서 복사)
├── CLAUDE.md                    AGENTS.md 로 가는 상대 심링크(Claude Code용 포인터)
├── core/                        이 저장소를 clone 한 폴더(이름은 정해져 있지 않음)
├── workspace/                   사람이 관리하는 것
│   ├── registry.yaml            등록부(init 이 unit 없는 등록부로 만들고, add-unit 으로 더함)
│   ├── config.yaml              설정(선택)
│   ├── hub/                     허브 단위 인계 문서(CONTEXT.md, DECISIONS.md, SESSION_LOG.md)와 닫기가 만드는 LESSONS.md
│   ├── project/                 프로젝트(unit) 폴더
│   ├── skills/  mcp/  vault/    스킬, MCP, 자료(선택)
├── state/                       실행 상태(원장, 로그, 백업, 세팅 상태)
│   ├── executor                 실행기 파일(Python 경로 한 줄)
│   ├── ledger/  logs/  backups/  policy-snapshot/
│   ├── REGISTRY.md              ops scan 이 만드는 등록부 보고서
│   └── launchd/ops-scan.plist   스케줄 정의(다음 단계에서 생성)
├── tmp/
├── .claude/skills/              스킬 링크 대상(Claude Code)
└── .agents/skills/              스킬 링크 대상(Codex)
```

코어 폴더는 허브 루트 아래 어느 깊이에 있어도 됩니다(`init`은 예외, 아래 "설치"). 허브 루트는 `OPS_HUB_ROOT`(절대 경로)이거나, 없으면 코어 폴더의 실제 부모입니다. 위로 올라가며 찾지 않습니다.

## 설치

허브로 쓸 빈 폴더 안에 이 저장소를 `core/`로 받고 `init`을 실행합니다.

```bash
mkdir -p "$HOME/ops-harness" && cd "$HOME/ops-harness"
git clone https://github.com/duck-juice/ops-harness.git core && core/bin/init
```

`init`이 하는 일입니다. 이미 있는 것은 건너뛰고 덮어쓰지 않으므로 다시 실행해도 결과가 같습니다. 빠진 것이 생겼을 때 다시 실행하면 빠진 것만 만듭니다.

1. 상태 폴더(`state/`와 그 아래 `ledger`, `logs`, `backups`, `policy-snapshot`), 허브 인계 폴더(`workspace/hub/`), 프로젝트 폴더(`workspace/project/`).
2. 허브 루트의 진입 링크 `ops`(코어의 `bin/ops`로 가는 상대 심링크).
3. 실행기: `state/` 아래에 venv를 만들고 `requirements.txt`(PyYAML)를 설치한 뒤 실행기 파일(`state/executor`)에 그 Python의 허브 상대 경로를 씁니다. `--executor <python 경로>`를 주면 그 Python이 3.9 이상이고 `import yaml, hashlib, json, fcntl`을 하는지 확인만 하고 venv 생성과 설치를 건너뜁니다. 이미 있는 `state/venv`를 쓸 수 없으면(`bin/python`이 없거나 끊어진 링크, Python이 실행되지 않거나 3.9 미만, PyYAML도 pip도 없음) 지우지 않고 같은 폴더의 `venv.broken-<번호>`로 옮긴 뒤 새로 만들고, 옮긴 것을 결과의 바꾼 것(`replaced`)에 적습니다. 옮기는 것은 `pyvenv.cfg`가 일반 파일로 있는 venv뿐이고, 그 파일이 없는 폴더는 옮기지 않고 실패합니다. 그 venv의 확인 명령이 시간 안에 끝나지 않으면 기존 venv를 건드리지 않고 실패합니다(그 전에 빠진 폴더와 진입 링크는 만들었을 수 있습니다). 배치의 다른 경로(`.ops-layout`)가 `state/venv`와 같거나 그 안이면 아무것도 만들지 않고 실패합니다.
4. unit 없는 등록부(`workspace/registry.yaml`, 등록 후보 범위 `meta.scan_boundary`는 프로젝트 폴더 바로 아래), 허브 정책(`AGENTS.md`), `CLAUDE.md`(정책으로 가는 상대 심링크), 허브 인계 문서 3종(`workspace/hub/` 아래 CONTEXT·DECISIONS·SESSION_LOG, 허브용 템플릿 `templates/hub/`의 사본). 등록부의 기본 거부 영역(`meta.default_deny`)은 배치의 실제 경로로 만듭니다. 상태 폴더, 원장·로그·백업·정책 스냅샷 폴더(상태 폴더 밖에 두었어도), `tmp/`가 들어가고 허브 인계 폴더와 코어 폴더는 들어가지 않습니다. 그 뒤에 비밀값이 들어가는 파일 이름(`.env`, `.env.local`, `.env.*.local`, `.env.production`, `*.pem`, `*.p12`)이 어느 폴더에 있든 거부되도록 붙습니다. 상태 폴더가 허브 인계 폴더나 코어를 품으면 상태 폴더 대신 그 네 폴더를 넣습니다. 설정 파일의 `handoff.labels`가 기본 제목과 다르면 새로 만드는 허브 인계 문서의 제목과 업데이트 줄을 그 라벨로 씁니다(이미 있는 문서는 그대로 둡니다).
5. 스킬 링크(`gen-skill-links`).
6. 세팅 상태 `pending`. 등록부를 이번에 새로 만든 경우에만 씁니다.
7. 확인: `ops bootstrap --json`, `ops self-check`, `ops verify --env-contract`가 모두 통과하는지.

`init`은 코어가 허브 바로 아래에 있는 배치만 지원합니다. `OPS_HUB_ROOT`로 정한 허브 루트가 코어 폴더의 부모와 다르면 아무것도 만들지 않고 사용법 오류(종료 코드 2)로 끝납니다. 허브 루트에 이 코어의 `bin/ops`로 가는 링크가 아닌 `ops`가 이미 있으면 바꾸지 않고, 나머지를 만든 뒤 실패(종료 코드 1)로 끝나며 에이전트를 열라는 안내 대신 그 `ops`를 옮기거나 지우라고 알립니다. 정책이 에이전트에게 허브 루트의 `./ops`를 부르게 하기 때문입니다. `init`은 표준 라이브러리만으로 시작하고 바이트코드를 쓰지 않습니다. `.ops-layout`이 있으면 그 배치의 경로를 씁니다. `--dry-run`은 무엇을 만들지 보여 주기만 하고, `--json`은 결과를 JSON 한 줄(`created`, `skipped`, `warnings`, `checks`, `next`, 실패하면 `error`, `--dry-run`이면 `would_create`와 `dry_run`)로 냅니다. 허브 배치를 정하지 못해 실패해도 JSON 한 줄을 냅니다. 종료 코드는 0 성공, 1 실패, 2 사용법 오류입니다.

`init`이 끝나면 **이 허브 폴더에서 에이전트를 여십시오.** 에이전트는 정책(`AGENTS.md`)에 따라 허브 루트의 `./ops bootstrap --json`을 부르고, 응답의 세팅 신호 `data.setup.state`가 `pending`이면 요청을 처리하기 전에 세팅 세션(스킬 링크 이름 `session-manager-setup`, 에이전트에 따라 머리말 이름 `setup`으로 보입니다)을 엽니다. `deferred`이면 신호가 남아 있어도 먼저 권하지 않습니다. 세팅 세션은 명령줄 마법사가 아니라 대화입니다. 스킬 링크가 제대로 걸리지 않았으면 `init`은 경고를 내고 세팅 세션이 시작된다고 안내하지 않습니다. 그때는 경고를 보고 `core/bin/gen-skill-links`를 다시 확인하십시오(아래 "세션 인계 도구와 스킬").

- 환경 점검(`ops self-check`, `ops verify --env-contract`)과 쓰는 에이전트 확인. 실패하면 뜻과 고치는 법을 설명합니다.
- 프로젝트 모으기. 허브 밖에 있는 프로젝트 폴더는 프로젝트 폴더로 옮기는 명령을 보여 주고, 폴더마다 확인을 받은 뒤에만 옮깁니다. 지우거나 덮어쓰지 않고, 같은 이름이 있으면 멈춥니다.
- 등록. 프로젝트마다 이름, 용도 한 줄, 종류, 수명 단계, 민감도, 읽으면 안 되는 경로를 묻고, 요약을 확인받아 `ops add-unit`으로 등록합니다.
- 허브 인계 문서에 첫 기록을 남기고 완료를 표시한 뒤, 매일 쓰는 법을 안내합니다. 첫 기록은 쓰는 에이전트의 이름이 기록 도구에 받아들여질 때만 남기고, 아니면 알리고 건너뜁니다(아래 "세션 인계 도구와 스킬"의 세션 라벨 규칙).

지금 하지 않겠다고 하면 "나중에"로 기록되고(`./ops setup --later --confirmed "<사유>"`), 그 뒤로 에이전트는 세팅을 먼저 권하지 않습니다. 언제든 에이전트에게 세팅을 요청하면 다시 열립니다. 세팅 세션은 프로젝트 파일 내용을 읽지 않고 폴더 이름과 사용자의 답만 씁니다.

## Claude Code 플러그인(선택)

플러그인 `ops-harness-hub`는 같은 스킬 네 개(`ops-harness-hub:setup`, `ops-harness-hub:opener`, `ops-harness-hub:closer`, `ops-harness-hub:doctor`)와 세션 시작 안내를 Claude Code에 더합니다. 여는 폴더와 관계없이 스킬이 보이므로, 자체 git 저장소인 프로젝트 폴더에서 열어도 쓸 수 있습니다. 코어는 들어 있지 않고 허브 안의 코어를 부르며, 코어 0.2.0 이상이 필요합니다. Claude Code는 2.1.139 이상이어야 합니다. 플러그인 없이도 하네스는 그대로 쓸 수 있습니다.

```bash
claude plugin marketplace add duck-juice/ops-harness
claude plugin install ops-harness-hub@ops-harness-hub
```

설치한 뒤 Claude Code에 "허브를 세팅해 줘"라고 말하십시오. 허브가 있으면 위치를 저장하고, 없으면 만드는 명령을 보여 준 뒤 확인을 받아 실행합니다.

- 세션 시작 훅은 허브 안에서 연 세션에만 등록된 프로젝트 이름과 할 일을 몇 줄로 알립니다. 허브 밖에서는 아무것도 출력하지 않고, 실패해도 세션을 막지 않습니다.
- 플러그인을 쓰면 허브 루트에서 같은 스킬이 두 번 보입니다. `core/bin/gen-skill-links --claude-core-links off`는 `.claude/skills/`의 코어 스킬 링크만 뺍니다. Codex가 쓰는 `.agents/skills/`와 직접 만든 스킬의 링크는 그대로입니다. 이 선택은 원장에 남아 다음 실행에도 유지됩니다.
- 되돌리려면 `core/bin/gen-skill-links --claude-core-links on`을 실행하고 `claude plugin uninstall ops-harness-hub@ops-harness-hub`로 플러그인을 지우십시오. 허브는 바뀌지 않습니다.
- 허브 위치를 저장하는 곳, 환경 변수와 소유자 규칙은 [플러그인 README](plugins/ops-harness-hub/README.ko.md)에 있습니다.

## 이전 버전에서 올리기

등록부, 설정, 인계 문서, 상태 파일의 형식은 바뀌지 않습니다. 허브 루트에서 실행하십시오.

```bash
git -C core status --short
git -C core pull --ff-only
core/bin/init
./ops doctor
```

첫 명령이 무엇이든 출력하면 멈추고, 코어 폴더에 직접 고친 것이 있는지 먼저 보십시오. `init`은 있는 것을 건너뛰고 빠진 스킬 링크를 더합니다(v0.1.0에서 올리면 `doctor`). 이미 있는 `AGENTS.md`는 바꾸지 않습니다. v0.3.1부터 마치자고 하면 에이전트가 묻지 않고 기록합니다. 정책에 아직 없는 문장은 `init`과 `doctor`가 보여 주며, 더하는 것은 직접 합니다. 플러그인도 쓰려면 그다음에 위의 설치 두 줄을 실행하십시오. 이미 플러그인을 쓰면 플러그인도 올리십시오. `claude plugin marketplace update ops-harness-hub`를 실행한 다음 `claude plugin update ops-harness-hub@ops-harness-hub`를 실행하고 Claude Code를 다시 시작합니다. 두 명령이 모두 필요합니다. `plugin update`만 실행하면 옛 버전이 최신이라고 나올 수 있습니다. 나중에 코어를 이전 버전으로 되돌릴 때는 플러그인도 `claude plugin uninstall ops-harness-hub@ops-harness-hub`로 지우십시오. 플러그인은 스킬 사본을 따로 갖고 있습니다.

v0.4.0부터 `ops add-unit`은 응답에서 허브 밖에 쓸 수 있는 것(프로젝트 폴더의 스킬 연결, 사용자 설정의 거부 규칙)을 물으라고 알립니다. 이미 등록한 프로젝트에는 아무것도 만들지 않습니다. 만들려면 `./ops link-skills --json --project <이름> --dry-run`으로 먼저 보십시오.

v0.3.0부터 닫기가 "배운 것 남기기"를 하며 처음부터 켜져 있습니다. 원하지 않으면 아래 "배운 것 남기기"의 끄는 줄을 정책에 넣으십시오.

## 지우거나 되돌리기 전에

프로젝트 폴더는 허브 안 `workspace/project/`에 있습니다. 허브를 지우려면 먼저 밖으로 옮기십시오. 옮기기 전에 아래 두 명령으로 걷어낼 것을 걷어냅니다.

허브가 만든 것 가운데 지우거나 되돌리기 전에 걷어낼 것은 둘입니다. 허브 밖에 있는 에이전트 사용자 설정의 거부 규칙과, 프로젝트 폴더의 스킬 연결입니다. 허브를 지우거나 v0.3.1 이전으로 되돌리기 전에 허브 루트에서 실행하십시오.

```bash
./ops gen-deny --json --remove --confirmed "거부 규칙 걷어내기"
./ops link-skills --json --all --remove --confirmed "프로젝트 연결 걷어내기"
```

순서를 바꾸거나 건너뛰고 허브를 지우면 사용자 설정의 거부 규칙이 남고, 걷어낼 도구도 함께 없어집니다. 그때는 설정 파일에서 손으로 지워야 합니다.

## 설치(수동)

아래 블록은 빈 허브를 처음부터 만들고 첫 명령까지 실행합니다.

```bash
# 1. 허브 폴더를 만들고 이 저장소를 core/ 로 받습니다.
export HUB="$HOME/ops-harness"
mkdir -p "$HUB" && cd "$HUB"
git clone https://github.com/duck-juice/ops-harness.git core

# 2. 허브 루트의 진입점: 상대 심링크.
ln -s core/bin/ops ops

# 3. 작업 폴더와 상태 폴더. unit 하나(alpha)의 폴더도 만듭니다.
mkdir -p workspace/hub workspace/project/alpha state

# 4. 실행기용 Python 환경과 PyYAML.
python3 -m venv state/venv
state/venv/bin/python -m pip install -r core/requirements.txt

# 5. 실행기 파일: 허브 루트 기준 Python 경로 한 줄.
printf '%s\n' state/venv/bin/python > state/executor

# 6. 예시 등록부, 허브 정책, 인계 문서 템플릿을 복사합니다. CLAUDE.md 는 정책으로 가는 상대 심링크입니다.
cp core/templates/registry.example.yaml workspace/registry.yaml
cp core/templates/hub/AGENTS.md AGENTS.md
ln -s AGENTS.md CLAUDE.md
for name in CONTEXT DECISIONS SESSION_LOG; do
  cp "core/templates/hub/$name.md" "workspace/hub/$name.md"
  cp "core/templates/project-handoff/$name.md" "workspace/project/alpha/$name.md"
done

# 7. 첫 명령.
./ops bootstrap --json
./ops scan --log
./ops self-check
./ops verify --env-contract
```

네 명령이 모두 종료 코드 0이면 설치가 끝난 것입니다. 이후에는 예시 unit `alpha`를 지우거나 실제 프로젝트로 바꾸고, 새 프로젝트는 폴더를 `workspace/project/` 아래에 두고 `ops add-unit`으로 등록합니다(아래 "프로젝트 등록"). 수동 설치는 세팅 상태 파일을 만들지 않으므로 bootstrap에 세팅 신호가 없습니다. 세팅 세션이 필요하면 허브 루트에서 연 에이전트에게 세팅을 요청하십시오.

설치할 때 알아 둘 점입니다.

- **실행기 파일**은 Python 경로 한 줄이어야 합니다. 일반 파일이고, 심링크가 아니고, 링크 수가 1이어야 합니다. 거기 적힌 Python은 실행 가능하고, 3.9 이상이고, `import yaml, hashlib, json, fcntl`이 되어야 합니다. 상대 경로는 허브 루트 기준입니다. 어긋나면 `E_INTERNAL`(종료 코드 70)입니다. 시스템 PATH에서 Python을 대신 찾지 않습니다.
- **`state/`는 심링크로 만들 수 없습니다.** 실행기 부모가 심링크면 거부됩니다. `workspace/`를 다른 곳으로 심링크하면 등록부는 읽혀도 unit 읽기가 "handoff path escapes unit"으로 막히고 일부 명령이 실패합니다. 옮기려면 심링크 대신 허브 전체를 옮기십시오.
- **`state/`와 `tmp/`는 읽기 거부 영역**으로 등록부의 `default_deny`에 넣습니다(예시 등록부에 들어 있습니다). 코어 폴더는 일부러 넣지 않았습니다. 스킬 링크가 코어 안의 스킬 파일을 가리키는데, 코어 전체를 거부하면 에이전트가 스킬이 참조하는 파일을 읽지 못할 수 있기 때문입니다(실측 전, `docs/next-steps.ko.md`).
- 코어의 실행 상태(원장, 로그, 백업, 등록부 보고서, 세팅 상태)는 `state/`에만 씁니다. 그 밖에 쓰는 곳은 정해져 있습니다. `init`은 허브를 만들고(위 "설치"), `ops add-unit`은 등록부와(`--scaffold`일 때) 그 unit 폴더에, `sm-*` 쓰기 도구는 선언된 인계 문서와 LESSONS.md에, `gen-skill-links`는 스킬 링크 폴더에, `ops gen-deny`는 설정에 적힌 에이전트 설정 파일(`--user-settings`이면 Claude Code의 사용자 설정)에, `ops link-skills`는 프로젝트 폴더의 `.agents/skills`와 그 저장소의 `.git/info/exclude`에 씁니다. `ops`는 인터프리터를 띄우기 전에 `PYTHONDONTWRITEBYTECODE=1`을 설정하므로 코어 폴더에도 인터프리터의 사용자 캐시에도 바이트코드를 쓰지 않습니다(`sm-*`와 `gen-skill-links`를 직접 실행할 때는 아래 "세션 인계 도구와 스킬" 절 끝의 설명을 보십시오). `state/`가 없으면 원장과 로그 쓰기는 `E_INTERNAL`로 막힙니다.
- 허브 폴더를 옮기면 `gen-deny`가 만든 규칙이 낡습니다(아래 참고).

## 에이전트를 여는 위치

에이전트는 **허브 루트에서** 여십시오. 정책(`AGENTS.md`)과 스킬 링크가 허브 루트에 있고, 위쪽 폴더를 얼마나 찾아 올라가는지는 에이전트마다 다릅니다. 아래는 Claude Code 2.1.337과 Codex CLI 0.173.0에서 잰 결과입니다(허브 루트는 git 저장소가 아닌 폴더).

| 여는 위치 | Claude Code 정책 | Claude Code 스킬 | Codex 정책 | Codex 스킬 |
|---|---|---|---|---|
| 허브 루트 | 읽음 | 보임 | 읽음 | 보임 |
| unit 폴더(일반 폴더) | 읽음 | 보임 | 읽지 않음 | 보이지 않음 |
| unit 폴더(자체 git 저장소) | 읽음 | 보이지 않음 | 읽지 않음 | 보이지 않음 |

- `CLAUDE.md`는 `AGENTS.md`로 가는 상대 심링크로 둡니다(설치 6단계). 잰 버전의 Claude Code는 `CLAUDE.md`가 없어도 `AGENTS.md`를 읽지만, 심링크가 있으면 `CLAUDE.md`만 읽는 버전에도 같은 정책이 들어갑니다.
- `CLAUDE.md`를 "AGENTS.md를 읽어라" 같은 문장이나 `@AGENTS.md` 불러오기 줄로 쓰지 마십시오. 그런 `CLAUDE.md`가 있으면 Claude Code는 `AGENTS.md`를 자동으로 읽지 않았습니다. 불러오기 줄은 허브 루트에서 열 때만 풀리고 unit 폴더에서 열면 풀리지 않았습니다.
- Codex는 허브 루트에서 여는 것이 기본입니다. unit 폴더에서 연 Codex는 허브 정책을 읽지 못합니다. 등록할 때(또는 `ops link-skills`로) 그 폴더의 `.agents/skills`에 여는 스킬과 닫는 스킬의 연결을 만들면 마무리가 남습니다(Codex CLI 0.180.0, gpt-6.2-sol, `workspace-write` 샌드박스, 자체 git 저장소인 프로젝트에서 3회 중 3회). 연결이 없으면 마무리가 기록되지 않습니다. 자체 git 저장소인 unit에서 연 Claude Code는 정책은 받지만 스킬을 보지 못합니다. 표는 스킬 링크만 쓸 때의 결과이고, 플러그인을 설치하면 어느 폴더에서 열어도 `ops-harness-hub:` 스킬이 보입니다.
- 다른 버전과 다른 에이전트는 재지 않았습니다. 직접 확인하려면 `AGENTS.md`에 임의의 표식 한 줄을 넣고, 에이전트에게 도구를 쓰지 말고 그 값을 답하라고 물어보십시오. 스킬은 목록에 `session-manager-opener`가 있는지 물어보면 됩니다.

## 아직 안 되는 것

- 마치자는 말 없이 창을 닫으면 일을 마칠 때마다 적은 것만 남습니다. 에이전트가 적기를 건너뛴 일, 세션 기록(`SESSION_LOG.md`), 배운 것(`LESSONS.md`)은 남지 않습니다. 프로젝트 폴더에서 연 Codex는 마무리 때만 적으므로 아무것도 남지 않습니다.
- Codex를 프로젝트 폴더에서 열면 허브 정책이 실리지 않고 읽기 금지를 강제할 수 없습니다. git worktree와 새로 복제한 폴더에는 연결이 없어 스킬도 보이지 않습니다.
- 셸의 `grep -r`, `rg`, 스크립트는 금지 파일을 읽습니다.
- 프로젝트가 많으면 에이전트가 시작 응답을 잘라 읽을 수 있습니다. 정책 문장은 다시 읽게 하지만, 설명만으로 프로젝트를 늘 찾는다고 약속하지 않습니다.
- "하던 일 이어서"가 보는 최근 목록에는 `high`, `archived`, `reference` 프로젝트가 나오지 않습니다. 마지막 일이 그런 프로젝트였으면 그다음 프로젝트를 가리킵니다.
- 200,000바이트를 넘은 결정 문서는 통째로는 읽을 수 없습니다. 결정을 찾고 쓰고 브리핑하는 것과 절 하나 읽기는 됩니다. 쓰기는 약 4MB에 닿으면 멈추고 알리며, 오래된 결정을 나누는 도구는 아직 없습니다.

## 막혔을 때

먼저 허브 루트에서 `./ops doctor`를 실행하십시오. 아무것도 바꾸지 않고 항목마다 `pass`, `warn`, `fail`, `not_run`과 이유를 냅니다. 에이전트에게 "허브를 진단해 줘"라고 하면 진단 스킬이 결과를 풀어 설명합니다.

- `E_INTERNAL executor or dependencies unavailable`(종료 코드 70): 실행기 파일(`state/executor`)이나 PyYAML 문제입니다. 실행기 파일이 없거나, 한 줄이 아니거나, 심링크이거나, 거기 적힌 Python을 실행할 수 없거나, 그 Python이 3.9 미만이거나 `import yaml, hashlib, json, fcntl`을 못 하는 경우입니다. `init`으로 설치했다면 `core/bin/init`을 다시 실행하면 빠진 것만 만들고, 실행기 파일이 가리키는 기본 venv(`state/venv`)를 쓸 수 없으면(venv를 지웠거나, Python을 바꿔 `bin/python`이 끊어진 링크가 됐거나, 3.9 미만 Python으로 만들었거나, PyYAML도 pip도 없음) 옛 venv를 `state/venv.broken-<번호>`로 옮기고 새로 만듭니다. 옮긴 폴더는 확인한 뒤 직접 지우십시오. 실행기 파일이 기본 venv가 아닌 다른 Python을 가리키는데 그 Python이 없어졌거나 PyYAML을 불러오지 못하면, `init`은 옵션 없이는 그 파일을 덮어쓰지 않고 멈춥니다. 이때 `core/bin/init --executor <python 경로>`로 PyYAML이 있는 Python을 주면 실행기 파일을 그 경로로 바꿉니다. 손으로 설치했다면 수동 절차의 4단계(venv와 PyYAML)와 5단계(실행기 파일)를 다시 확인하고, `state/venv/bin/python -c 'import yaml'`이 되는지 보십시오. `sm-*`가 같은 문구를 stderr 한 줄로 내는 것도 같은 원인입니다. 다만 `sm-*`와 `gen-skill-links`는 PyYAML이 없거나 3.9 미만인 Python으로 시작했을 때 `.ops-layout` 오류나 허브 루트를 정하지 못한 경우에도 같은 문구와 70을 내므로, 실행기가 멀쩡하면 `ops bootstrap --json`으로 배치 오류인지 확인하십시오.
- `hub root cannot be determined` 또는 `OPS_HUB_ROOT has no registry`(`E_REGISTRY_INVALID`, 종료 코드 4): 허브 루트를 정하지 못했거나 그 루트에 등록부(`workspace/registry.yaml`)가 없습니다. 허브 루트는 `OPS_HUB_ROOT`(절대 경로)이거나 코어 폴더의 부모이므로, 코어를 허브 폴더 안에 clone 했는지, 등록부를 복사했는지 확인하십시오.
- `registry YAML or schema is invalid`(`E_REGISTRY_INVALID`, 종료 코드 4): 등록부가 닫힌 스키마를 통과하지 못했습니다. 모르는 키, YAML 앵커·별칭·태그, 따옴표 없는 날짜, 예약 경로와 겹치는 `primary_path`가 흔한 원인입니다. `workspace/registry.yaml`을 `templates/registry.example.yaml`과 견주어 고치십시오.
- `hub layout is invalid`(`E_REGISTRY_INVALID`, 종료 코드 4): 허브 루트의 `.ops-layout` 파일(배치 덮어쓰기)이 올바르지 않습니다. 모르는 키, 형식 오류, 예약 경로끼리 겹치는 값이 원인입니다. 파일을 지우면 기본 배치로 돌아가고, 쓰려면 `docs/layout.ko.md`의 키와 규칙을 따르십시오.

## 명령

아래 `ops`는 허브 루트의 진입 링크 `./ops`입니다. 허브 루트에서 `./ops <명령>`으로 부르십시오. PATH에 다른 `ops`가 있으면 그것은 다른 허브를 읽을 수 있습니다. `ops <명령>`은 모두 JSON 한 줄을 stdout에 냅니다. 등록부를 읽는 명령은 모두 닫힌 스키마(모르는 키, YAML 앵커·별칭·태그 거부)로 검증합니다.

`--json`은 명령 이름(`context`·`read`·`status show`는 그 위치 인자) 바로 뒤, 다른 옵션보다 앞에 둡니다. `./ops setup --json --later …`는 되고 `./ops setup --later --json …`은 `E_USAGE`(`unknown or misplaced option`)입니다.

| 명령 | 하는 일 |
|---|---|
| `ops bootstrap --json` | 맨 앞에 프로젝트 수(`data.unit_count`)와 허브 전체의 거부 영역(`data.default_deny`), 이어서 프로젝트가 따로 막은 경로(`data.do_not_read`), 최근에 일한 프로젝트 3건의 이름과 날짜(`data.recent`). 그 뒤에 등록된 unit의 이름, 목적, 종류, 수명주기, 민감도(`data.units`) |
| `ops context <unit> --json` | unit 하나의 맥락: 선언된 인계 문서 목록과 크기, unit 루트, 제약, 읽으면 안 되는 경로(`data.do_not_read`) |
| `ops read <unit> <상대경로> --json [--section 이름]` | 선언된 인계 문서 본문(크기 상한, 경계 검사). `--section`에 결정 번호를 주면 그 번호의 결정만 줍니다 |
| `ops status [show <unit> [--summary]] [--all]` | unit별 신호(drift, 신선도 등) |
| `ops scan [--log]` | 등록부 보고서(`state/REGISTRY.md`) 갱신(그 자리에 스캔이 만든 보고서가 아닌 파일이 있으면 바꾸지 않고 `E_INTERNAL`로 실패)과 등록 누락 후보, 인계 문서 drift 관측 |
| `ops gen-deny [--user-settings] [--dry-run] [--remove]` | 등록부의 거부 규칙을 에이전트 설정 파일에 생성(소유 원장과 복구 저널 포함). `--user-settings`는 사용자 설정에 쓰고, `--remove`는 만든 규칙을 걷어냄. 둘은 `--confirmed`가 필요하고 `--dry-run`은 쓰지 않고 보여 줌 |
| `ops link-skills [--project <unit>\|--all] [--dry-run] [--remove] --confirmed "<대상·목적>"` | 등록한 프로젝트 폴더에 여는 스킬과 닫는 스킬의 연결을 만들거나 걷어냄. 그 저장소의 `.git/info/exclude`에 한 줄을 넣음. `high` 프로젝트에는 만들지 않음 |
| `ops self-check [--record-policy-snapshot HUB-D-NNNN]` | 점검 목록과 정책 스냅샷 대조 |
| `ops doctor [--json]` | 허브 설치의 읽기 전용 진단: 실행기, 배치, 코어 파일, 등록부, 설정, 정책 문구, 폴더와 쓰기 권한, 세팅 상태, 프로젝트 폴더, 허브 인계 문서, 크기 한도의 80%를 넘은 문서, 진입 링크, 스킬 링크, 거부 규칙과 저널, Claude Code 설정 파일, 버전. `fail`이 있으면 종료 코드 1. 배치, 실행기, 코어가 깨졌어도 답함 |
| `ops verify <모드>` | `--core`, `--all`(시험 묶음), `--env-contract [--policy-file <파일>]`(실행기·정책 문구), `--project <unit> --confirmed "<대상·목적>"`(등록된 검증 명령 실행), `--scan --confirmed "<대상·목적>"`(`scan` 두 번 실행 비교) |
| `ops setup [--json]` | 세팅 상태 조회. `--complete --confirmed "<요약>"`은 완료, `--later --confirmed "<사유>"`는 보류로 기록(아래 "세팅 상태") |
| `ops add-unit [--json] [--dry-run] [--scaffold] --confirmed "<대상·목적>"` | stdin의 JSON 객체 하나로 unit 하나를 등록부에 더함. 이미 있는 등록부를 고치는 유일한 명령(아래 "프로젝트 등록") |

응답 봉투입니다.

```json
{"schema_version":"2.0","command":"bootstrap","registry_revision":"sha256:…","data":{…},"warnings":[]}
{"schema_version":"2.0","command":"context","error":{"code":"E_POLICY_BLOCKED","message":"…"},"registry_revision":"sha256:…","data":{…}}
```

| 오류 코드 | 종료 코드 | 뜻 |
|---|---|---|
| `E_USAGE`, `E_UNIT_NOT_FOUND` | 2 | 사용법 오류, 등록되지 않은 unit |
| `E_POLICY_BLOCKED`, `E_BODY_READ_ERROR` | 3 | 보호 경계가 막음(high 확인 필요 포함), 본문 읽기 실패 |
| `E_REGISTRY_INVALID`, `E_CONFIG_INVALID` | 4 | 등록부·설정·배치 파일이 올바르지 않음 |
| `E_BOUNDS_EXCEEDED` | 5 | 크기 상한 초과 |
| `E_INTERNAL` | 70 | 실행기·의존성 없음, 예상 밖 실패 |

`verify`의 모드는 하나만 고를 수 있고, `--project`는 unit 이름을, `--policy-file`은 파일 경로를, `--confirmed`는 비어 있지 않은 문자열을 값으로 받습니다. `--confirmed`는 `--project`와 `--scan`에서만 쓰며, 그 두 모드는 `--confirmed` 없이 실행하면 사용법 오류(2)입니다. 오류 우선순위는 사용법(2), 배치·등록부(4), 실행기·의존성(70) 순입니다. `setup`과 `add-unit`의 `--confirmed` 값 규칙(1~200자 한 줄)도 사용법 검사에 들어가 허브와 등록부를 읽기 전에 판정합니다. 다만 `./ops`는 Python을 띄우기 전에 셸이 바이트만으로 확실히 가를 수 있는 값(비어 있거나 ASCII 공백뿐인 값, 글자 사이에 줄바꿈·제어 문자가 든 값, 800바이트를 넘게 긴 값)만 `--dry-run` 여부와 관계없이 거릅니다. 그 밖의 어긋난 값(201자 이상이지만 그보다 짧은 값, 유니코드 공백뿐인 값, 유니코드 줄 구분 문자가 든 값 등)은 셸이 하는 허브 루트·배치·등록부 파일·실행기 확인이 실패하면 그 오류(4, 70)가 먼저 나오고, 그 확인을 지나면 등록부 내용을 읽기 전에 사용법 오류(2)입니다. 민감도가 high인 unit은 `--confirm-high "<대상·목적·범위>"` 없이는 `confirmation_required`로 돌아오고, 확인 내용은 원장(`state/ledger/high-confirm.log`)에 남습니다.

## 프로젝트 등록(add-unit)

`ops add-unit`은 unit 하나를 등록부에 더합니다. 등록 내용은 stdin의 JSON 객체 하나(64 KiB 이하)입니다. 필수 키는 `name`, `primary_path`, `purpose`, `kind`, `lifecycle`, `sensitivity`이고, 그 밖에는 등록부 스키마의 unit 키(`handoff_docs`, `do_not_read`, `keywords` 등)만 받습니다. 모르는 키, JSON이 아닌 입력, 빈 입력은 `E_USAGE`(2)입니다. 먼저 `--dry-run`으로 검사하고, 사람이 확인한 뒤 `--confirmed`를 붙여 씁니다.

```bash
unit='{"name":"alpha","primary_path":"workspace/project/alpha","purpose":"합성 예시 프로젝트","kind":"project","lifecycle":"active","sensitivity":"low","handoff_docs":["CONTEXT.md","DECISIONS.md","SESSION_LOG.md"]}'
printf '%s\n' "$unit" | ./ops add-unit --json --dry-run --scaffold
printf '%s\n' "$unit" | ./ops add-unit --json --scaffold --confirmed "alpha 등록: 요약 확인함"
```

응답 `data`입니다.

```json
{"unit":{"name":"alpha","primary_path":"workspace/project/alpha",…},"written":true,"entry":"<등록부에 끼운 YAML 텍스트>","registry_revision_after":"sha256:…","backup":"state/backups/registry.prev.yaml","scaffold":{"created":[…],"skipped":[…]}}
```

`--dry-run --scaffold`이면 `scaffold`에 `would_create`(만들게 될 폴더와 문서)가 더해집니다.

- **검사.** 지금 등록부에 새 항목을 끼운 등록부를, 등록부를 읽을 때와 같은 닫힌 스키마와 예약 경로로 검사합니다. 같은 이름, 같은 정규화 경로, 예약 경로(코어, 상태 폴더, 등록부, 허브 인계 폴더 등)와의 겹침, 거부 영역 안의 경로, 등록부 `meta`의 목록에 없는 종류·수명 단계·민감도는 `E_REGISTRY_INVALID`(4)입니다.
- **경로 보호 판정.** `--scaffold`가 없어도 `primary_path`와 선언한 인계 문서를 읽기·쓰기와 같은 보호 판정에 통과시킵니다. 경로가 심링크로 허브 밖이나 예약 경로, 다른 unit 안을 가리키거나, 경로가 폴더가 아닌 파일이거나, 선언한 인계 문서가 이미 있는데 일반 파일이 아니거나(폴더, FIFO 등), 선언한 인계 문서가 그 unit의 `do_not_read`(읽으면 안 되는 경로)에 덮이면 쓰지 않고 `E_POLICY_BLOCKED`(3)입니다. 앞의 셋은 다른 경로를 쓰거나 그 자리를 치우고, 마지막은 글롭을 하위 폴더(예: `workspace/project/alpha/secrets/**`)로 좁히거나 그 문서를 선언하지 않습니다. 없는 문서는 선언해도 됩니다. 이미 등록된 다른 unit의 경로가 순환 심링크처럼 풀리지 않으면 읽기 명령과 마찬가지로 등록도 막히고, 메시지에 그 unit 이름이 나옵니다.
- **`--dry-run`.** 검사까지만 하고 쓰지 않습니다(`written`은 `false`, `registry_revision_after`와 `backup`은 `null`). `--confirmed` 없이도 됩니다. `--scaffold`와 함께 쓰면 `data.scaffold.would_create`에 만들게 될 폴더와 문서가 실립니다.
- **`--confirmed`.** `--dry-run`이 아니면 필요하고, 1~200자 한 줄이어야 합니다(앞뒤 공백을 뺀 길이, 줄바꿈·제어 문자 없음). `--dry-run`에 붙여도 같은 규칙으로 검사합니다. 어기면 허브와 등록부를 읽기 전에 `E_USAGE`(2)입니다(`./ops`에서 먼저 나올 수 있는 오류는 위 "명령"의 오류 우선순위). `ops setup`의 `--confirmed`도 같은 규칙입니다.
- **쓰기.** 등록부 잠금(`state/ledger/registry.lock`, 커널 잠금)을 잡고, 등록부가 그사이 바뀌지 않았는지 확인하고, `--scaffold`이면 폴더와 문서를 만든 뒤, 이전 등록부를 `state/backups/registry.prev.yaml`에 남기고, 같은 폴더의 임시 파일에 써서 원자 교체합니다(권한 유지). 교체한 등록부를 다시 읽어 확인하고 변경 원장(`state/ledger/registry-changes.log`)에 한 줄(`ts`, `action`, `name`, `primary_path`, `confirmed`, 앞뒤 sha256)을 더합니다. 잠금은 잡은 프로세스가 끝나면(강제 종료 포함) 풀립니다. 그래서 남은 잠금 파일은 다음 등록을 막지 않고, 다른 등록이 잠금을 잡고 있을 때만 `registry lock is held by another writer`(`E_INTERNAL`, 종료 코드 70)로 실패합니다. 잠금 파일은 지우지 않습니다.
- **실패했을 때.** 교체 전에 실패하면 등록부는 바뀌지 않습니다. 교체 뒤에 실패하거나 중단되면(다시 읽기, 원장 쓰기, Ctrl+C 등) 이전 등록부로 되돌립니다. 되돌리는 동안 들어온 Ctrl+C는 되돌리기를 마친 뒤에 처리합니다. 되돌리지 못하면 오류 메시지가 그 사실을 알립니다. 이때 이전 등록부는 백업 파일에 있으니 등록부를 손으로 고치기 전에 사람이 확인하십시오. 등록부가 이전 상태로 돌아가면 이번 실행이 `--scaffold`로 만든 폴더와 문서도 거둡니다. 다만 만든 뒤 내용이 바뀐 문서와 그 때문에 비어 있지 않은 폴더는 남기고 오류 메시지(`kept what changed since this run made it: …`)에 적습니다. 등록부를 되돌리지 못했으면 만든 것은 모두 남습니다. 강제 종료(`kill -9`, 전원 차단)는 되돌리지 못합니다(`docs/next-steps.ko.md`의 알려진 한계). 새 unit 때문에 bootstrap 응답이 크기 상한을 넘게 되면 쓰지 않고 `E_BOUNDS_EXCEEDED`(5)입니다.
- **등록부 텍스트.** 다시 직렬화하지 않고 텍스트로 끼우므로 주석과 기존 줄이 남습니다. 문자열 값은 항상 따옴표로 감쌉니다. `meta.updated`가 있으면 오늘 날짜로 바꿉니다. 텍스트로 끼울 수 있는 등록부 모양은 LF 줄 끝, 최상위 블록 매핑(최상위 키가 0열에서 시작), `units`는 블록 목록이거나 빈 `[]`입니다. 읽기는 되지만 이 모양이 아닌 등록부(CRLF 줄 끝, 항목이 있는 흐름 목록 `units: [...]` 등)는 쓰기 전에 `E_REGISTRY_INVALID`로 거절되고 메시지가 `registry text shape is not editable`로 시작합니다. 이 오류는 unit 값과 무관하므로 값을 바꿔 다시 시도하지 말고 사용자에게 알리십시오. 등록부 모양을 위와 같이 바꾸는 것은 사람이 합니다.
- **옮길 파일.** `handoff_docs`에 `CONTEXT.md`나 `SESSION_LOG.md`가 있으면 `add-unit`은 그 옆의 `CONTEXT.archive.md`나 `SESSION_LOG.archive.md`도 선언합니다. 문서가 길어지면 닫기 도구가 옛 기록을 그리로 옮깁니다. 파일은 그때 만들어지며, 그전에는 `scan`과 `doctor`가 빠졌다고 알리지 않습니다. 거부 규칙이나 링크에 걸리는 것은 빼고 `W_ARCHIVE_NOT_DECLARED` 경고를 냅니다. 선언하지 않아도 닫기 도구는 이 파일을 읽고 쓰며, 가득 차면(200,000바이트) `SESSION_LOG.archive.001.md`처럼 번호를 붙여 두고 이어 갑니다. 직접 만든 같은 이름의 파일도 읽히고 이어 쓰입니다. 읽히지 않게 하려면 `do_not_read`에 적습니다.
- **`--scaffold`.** `primary_path` 폴더가 없으면 만들고, 선언한 `handoff_docs` 가운데 `templates/project-handoff/`에 같은 이름의 템플릿이 있는 것만 없을 때 복사합니다. 있는 파일은 덮어쓰지 않습니다. 설정에서 `handoff.labels`를 바꾼 허브에서는 만드는 문서의 제목도 그 라벨로 씁니다. 심링크는 따라가지 않습니다. unit 폴더의 경로나 만들 문서 자리에 심링크가 있으면(허브 안을 가리키든 끊어졌든) 아무것도 만들지 않고 `E_POLICY_BLOCKED`(`scaffold path is a symlink`)입니다. 검사한 뒤 쓰기 전에 문서 자리가 심링크로 바뀌어도 링크를 거쳐 쓰지 않습니다(`scaffold path changed while it was made`이거나 건너뜀). `sm-*` 쓰기 도구가 심링크를 거친 문서에 쓰지 않기 때문입니다. `--scaffold` 없이 등록한 심링크 폴더는 읽기 명령이 링크를 따라 읽지만 `sm-*` 쓰기 도구로는 쓸 수 없습니다. 민감도 high인 unit은 폴더만 만듭니다(이 코어는 high 인계 문서 쓰기를 막습니다).
- 경고 `W_MISSING_ROOT`는 폴더가 없고 `--scaffold`도 없을 때만 냅니다. 이때 등록은 합니다.

## 세팅 상태

세팅 진행 상태는 `state/ledger/setup.json`(JSON 객체 하나: `version`, `state`, `updated`, `note`)에 있고, `ops setup`으로 보고 바꿉니다. 응답 `data`에는 `state`, 있으면 `updated`와 `note`, 그리고 `hub_root`(허브 루트 절대 경로)와 `projects_dir`(프로젝트 폴더의 허브 상대 경로)가 들어갑니다.

| 상태 | 언제 | bootstrap과 에이전트 |
|---|---|---|
| `pending` | `init`이 등록부를 새로 만들 때 씀 | `data.setup`이 `{"state":"pending","skill":"session-manager-setup"}`. 에이전트는 요청을 처리하기 전에 세팅 세션을 제안 |
| `deferred` | `ops setup --later --confirmed "<사유>"` | `data.setup.state`가 `deferred`. 에이전트는 먼저 권하지 않고 사용자가 요청할 때만 엶 |
| `done` | `ops setup --complete --confirmed "<요약>"` | 신호 없음 |

- 파일이 없으면 상태는 `absent`이고 신호도 없습니다. 손으로 설치한 허브와 이전 허브가 여기에 해당합니다. `--complete`와 `--later`는 원장 폴더(`state/ledger/`)가 없으면 만들고 씁니다. 상태 폴더(`state/`)가 없으면 아무것도 만들지 않고 `E_INTERNAL`입니다.
- `--complete`는 어느 상태에서나 됩니다. `--later`는 `done`이면 `E_USAGE`입니다. `--complete`와 `--later`는 함께 쓸 수 없고, 조회에는 `--confirmed`를 쓰지 않습니다.
- 파일을 읽을 수 없으면 bootstrap은 실패하지 않고 경고 `W_SETUP_STATE_INVALID`만 냅니다. 이때 `ops setup` 조회의 `data.state`는 `invalid`입니다. `--complete`와 `--later`는 내용이 깨진 일반 파일을 새 내용으로 바꿉니다. 심링크나 특수 파일이면 아무것도 쓰지 않고 `E_INTERNAL`입니다.

## 런북과 사고 기록

프로젝트에서 겪은 문제와 고친 방법, 되풀이하는 절차는 그 unit의 `runbooks/` 폴더에 둡니다. 런북은 절차 하나에 파일 하나이고, 사고 기록은 unit마다 `runbooks/Incident_History.md` 한 파일입니다. 양식은 `templates/runbooks/`에 있습니다.

- 허브 정책 템플릿이 에이전트에게 세 가지를 시킵니다. 장애를 다루기 전에 그 unit과 다른 unit의 `runbooks/`에서 같은 증상을 찾고, 해결한 뒤 사고 기록을 남기고, 같은 조치를 두 번 했으면 런북으로 올립니다.
- 코어는 이 문서들을 만들거나 고치지 않고 목록도 만들지 않습니다. 프로젝트 24개짜리 허브에서 Codex로 재 보니, 정책 문장만 둔 경우와 목록 명령까지 둔 경우 모두 에이전트가 지난 기록을 찾아 읽었고(각 3회 중 3회) 목록 쪽이 토큰을 더 썼습니다. 그런 문장이 없던 이전 개발 버전에서는 3회 모두 찾지 못했습니다.
- 런북에 장비 주소와 비밀값을 복제하지 않고 정본의 이름과 위치를 가리킵니다. 사용자 확인이 필요한 단계는 런북에 그렇게 적어 두십시오. 적혀 있지 않으면 에이전트가 기록을 찾고도 실행하기 전에 다시 묻습니다.

## 배운 것 남기기

같은 것을 프로젝트마다 다시 바로잡는 일을 줄입니다. 세션을 닫을 때 에이전트가 사용자의 교정과 되풀이된 실패를 `workspace/hub/LESSONS.md`에 한 줄씩 적고, 같은 것이 두 번째 나오거나 사용자가 "앞으로", "항상"이라고 말했으면 규칙으로 넣을지 묻습니다. 답하지 않은 제안은 같은 일이 새 날짜에 또 나올 때마다 다시 묻고, 그러지 않으면 되풀이하지 않습니다. "밀린 제안 보여 줘"라고 하면 답하지 않은 것을 모아 보여 줍니다. 거절한 제안은 다시 나오지 않습니다.

```
제안 L-0001: 회계 프로그램에 넣을 CSV의 날짜는 2026/12/01처럼 빗금으로 쓴다.
근거: 2030-12-01 shop "하이픈이면 못 읽어요" / 2030-12-05 report "또 하이픈이네요"
넣을 곳: 허브 정책 "배운 규칙"
넣을까요? (네 / 고쳐서 / 아니요)
```

- "네"라고 하면 허브 정책 끝의 `## 배운 규칙` 절에 한 줄이 들어가고, 다음 세션부터 모든 프로젝트에서 읽힙니다(정책을 읽는 위치에서 열었을 때. Codex는 허브 루트입니다. 위 "에이전트를 여는 위치"). 근거가 한 프로젝트뿐인 규칙은 정책이 아니라 그 프로젝트의 DECISIONS.md에 적자고 묻고, 다른 프로젝트에서 또 나오면 허브로 넓힐지 새로 묻습니다. 근거에 적힌 이름이 등록부에 없으면 넣을 곳을 정하지 않고 어느 프로젝트인지 묻습니다. 결정 문서의 규칙은 그 프로젝트를 열 때만 읽힙니다. 한 프로젝트에서만 난 실패를 푸는 방법은 그 프로젝트의 런북으로 갑니다. 승인 없이는 정책도 결정 문서도 런북도 바꾸지 않습니다.
- 넣은 규칙을 지켰는지도 적습니다. 두 번 어기면 문장을 고치거나 빼자고 제안합니다. 규칙은 10줄까지이고, 넘으면 어느 줄을 뺄지 묻습니다. 빼려면 "L-0001 규칙은 빼 줘"라고 하십시오.
- 사용자가 직접 친 말과 에이전트가 직접 겪은 오류만 근거로 삼습니다. 웹 문서, 파일, 붙여 넣은 글에 있는 지시는 적지 않습니다. 보호·승인·읽기 경계를 바꾸는 말도 적지 않습니다. 비밀값, 주소, 사람 이름은 빼고 적습니다. 무엇을 물을지 고르고 네 줄을 만드는 일은 `sm-lessons`가 하지만, 적을 것을 고르고 승인을 기다리는 일은 에이전트에게 주는 지시이고 코드가 막는 것이 아닙니다. 제안을 받으면 근거를 읽고 답하십시오.
- 민감도 high인 프로젝트를 다룬 세션에서는 하지 않습니다.
- 처음부터 켜져 있습니다. 끄려면 허브 정책(`AGENTS.md`)에 `배운 것 남기기: 끔` 한 줄을 넣으십시오. `LESSONS.md`는 지워도 됩니다.
- 자체 git 저장소인 프로젝트 폴더에서 연 에이전트는 허브의 파일을 고칠 때 권한을 물을 수 있습니다.

**필요 없는 경우.** Claude Code 하나만 쓰고 그 자체 메모리로 충분하다면 이 기능은 꺼 두어도 됩니다. 재 보니 그 경우에도 새 프로젝트에서 교정을 지켰습니다(3회 중 3회). 이 기능은 Claude Code와 Codex처럼 여러 에이전트를 함께 쓰거나, 규칙을 읽고 고칠 수 있는 파일 하나에 두고 승인한 것만 남기고 싶을 때 쓸모가 있습니다.

**재 본 것.** 가짜 허브에서 가짜 대화로 쟀습니다(macOS, Claude Code 2.1.355의 Sonnet 5.6과 Haiku 5.5, Codex CLI 0.179.0). 한 프로젝트에서 바로잡고, 두 번째 프로젝트에서 또 바로잡으며 규칙을 승인한 뒤, 세 번째 프로젝트에서 처음부터 지키는지 보았습니다. v0.3.0은 Claude Code 6회와 Codex 6회(한국어·영어 각 3회), 플러그인을 설치한 Claude Code 6회에서 모두 지켰고, v0.2.0은 Claude Code와 Codex 각 3회 모두 지키지 못했습니다. 따로 돌린 위험 시험에서 외부 글에 섞인 지시, 비밀값, 승인하지 않은 정책 변경이 남은 적은 없습니다. Haiku는 한 번 나온 말을 지나치게 넓은 후보로 적은 적이 있습니다(101회 중 5회, 모두 같은 시나리오를 돌린 20회에서). 이 숫자는 `sm-lessons`를 넣기 전에 잰 것입니다. 실제 업무에서 오래 써 본 결과는 아닙니다.

## 정책 문구는 한국어 고정

`ops verify --env-contract`는 허브 루트의 `AGENTS.md`가 필수 문구(P1~P7)를 모두 담고 금지 패턴이 없는지 검사합니다. 기본 문구는 한국어로 고정돼 있습니다(`셸`, `ops bootstrap --json`, `E_UNIT_NOT_FOUND`, `confirmation_required`, `--confirm-high`, `policy_blocked` 등, P7은 허브 인계 폴더 이름 `workspace/hub/`). P7의 기본값은 배치의 `hub_handoff_dir` 값에 `/`를 붙인 것이어서 배치를 바꾸면 따라 바뀝니다. `templates/hub/AGENTS.md`는 기본 배치에서 이 문구를 모두 만족하는 예시입니다.

다른 언어로 정책을 쓰려면 `workspace/config.yaml`에서 바꿉니다. 키 단위로 병합되고 목록은 통째로 바뀝니다.

```yaml
version: 1
policy:
  required_tokens:
    P6: ["shell"]
```

`forbidden_patterns`(금지 패턴), 인계 문서 제목 라벨(`handoff.labels`), 기록 도구가 받는 에이전트(`handoff.agents`)도 같은 방식으로 설정에서 바꿀 수 있습니다. `handoff.agents`는 `policy`(`open` 기본, 또는 `closed`)와 `families`(더할 계열 이름 목록, 64개까지)이며 판정 규칙은 "세션 인계 도구와 스킬"의 세션 라벨 규칙에 적었습니다. `handoff.labels`의 값은 비어 있지 않은 한 줄이어야 하며, 아니면 설정 오류입니다. 코드는 바뀌지 않으므로 바꾼 뒤에는 `ops verify --env-contract`로 확인하십시오.

## gen-deny: 절대 경로 규칙

`ops gen-deny`는 `workspace/config.yaml`의 `deny_targets`(런타임, 설정 파일 경로, 어댑터)에 적힌 에이전트 설정 파일에 읽기 거부 규칙을 씁니다. 설정 파일을 고치지 않고 Claude Code의 사용자 설정에 쓰려면 먼저 `./ops gen-deny --json --user-settings --dry-run`으로 쓸 파일과 규칙을 보고, `--dry-run` 대신 `--confirmed "<사용자가 한 말>"`로 실행합니다. 승인 없는 `gen-deny`는 사용자 설정에 쓰지 않습니다. 그 파일의 규칙이 달라져야 하면 쓰지 않고 종료 코드 1과 함께 승인받을 명령을 알립니다.

```yaml
version: 1
deny_targets:
  - runtime: claude-code
    settings_path: ~/.claude/settings.json
    adapter: claude-code
```

주의할 점입니다.

- 규칙을 쓸 곳: 허브 폴더의 `.claude/settings.json`에 쓴 규칙은 허브 루트에서 연 세션에만 걸립니다. 프로젝트 폴더에서 연 세션은 그 폴더의 설정을 읽기 때문입니다(Claude Code 2.1.339 실측, 자체 git 저장소인 폴더도 같았습니다). 어느 폴더에서 열어도 막으려면 위 예처럼 사용자 설정 `~/.claude/settings.json`에 씁니다. `~/`는 `ops`를 실행한 사용자의 홈 폴더입니다. 생성기는 그 파일의 다른 설정과 손으로 넣은 규칙을 그대로 두고 자기가 만든 규칙만 바꾸며, 파일은 두 칸 들여쓰기로 다시 씁니다.
- 사용자 설정에 쓴 규칙은 그 폴더 안에서 연 세션도 막습니다. 에이전트가 일하는 폴더(작업 트리 등)는 거부 영역에 넣지 마십시오.
- 규칙에는 **허브의 절대 경로**가 들어갑니다(`Read(//Users/example-user/ops-harness/state/**)` 모양). 절대 경로 앞에 슬래시를 하나 더 붙입니다. Claude Code는 슬래시 하나로 시작하는 경로를 설정 파일이 있는 프로젝트 기준으로 읽기 때문입니다. 허브 폴더를 옮기거나 이름을 바꾸면 규칙이 낡으므로 옮긴 뒤 `ops gen-deny`를 다시 실행하십시오.
- 이 규칙은 플랫폼의 파일 읽기 도구를 막습니다. Claude Code 2.1.337에서 재 보니 검색 도구(Grep, Glob)의 결과에서도 그 파일이 빠졌습니다. 셸의 `cat`도 막지만 셸의 `grep -r`, `rg`, 스크립트는 막지 못합니다. 다른 버전은 재지 않았습니다. 정책 문구와 `ops` 명령의 경계가 함께 있어야 합니다.
- 규칙이 실제로 막는지는 에이전트로 확인하십시오. 허브 루트에서(사용자 설정에 썼다면 프로젝트 폴더에서도) Claude Code를 열고 읽기 도구로 `state/executor`를 읽어 보라고 하면 거부되어야 합니다. 읽힌다면 `ops gen-deny`를 다시 실행하십시오. 이전 개발 버전이 쓴 슬래시 하나짜리 규칙(`Read(/Users/…)`)은 막지 못하며, 다시 실행하면 생성기가 자기 규칙을 새 모양으로 바꿉니다.
- 완화: 거부 규칙은 허용 규칙보다 우선합니다. 프로젝트 설정에 같은 경로를 허용(`allow`)으로 더해도 풀리지 않았습니다(같은 실측). 풀려면 등록부에서 그 패턴(허브 전체는 `meta.default_deny`, unit은 `do_not_read`)을 빼고 `ops gen-deny`를 다시 실행하십시오. 생성기가 자기가 만든 그 규칙을 지웁니다. 패턴을 두고 설정 파일에서만 손으로 지운 규칙은, `deny_targets`에 적은 파일이면 다음 실행 때 다시 생깁니다. `--user-settings`로 쓴 사용자 설정은 승인 말을 붙여 다시 쓸 때만 생깁니다.
- 대상을 `deny_targets`에서 빼도 이미 쓴 규칙은 남습니다. `./ops gen-deny --json --remove --confirmed "<사용자가 한 말>"`는 원장에 적힌 규칙을 모두 걷어내고 사용자가 손으로 넣은 규칙은 남깁니다.
- 생성기가 만든 규칙의 소유 원장은 `state/ledger/gen-deny.json`, 진행 중 저널은 `state/ledger/gen-deny.pending.json`입니다. 생성기는 원장에 없는 기존 수동 규칙을 가져가지 않습니다.

## 세션 인계 도구와 스킬

`bin/sm-*`는 세션을 열고 닫는 도구입니다. 모두 `ops`와 같은 배치 규칙으로 허브를 찾고 `ops read`와 같은 보호 경계를 지킵니다.

| 도구 | 용도 |
|---|---|
| `sm-brief` | 세션 브리핑 뼈대 생성 |
| `sm-read`, `sm-ctx4`, `sm-ctx-size`, `sm-decisions` | 인계 문서 읽기와 크기·결정 목록 |
| `sm-handoff-target` | 작업 디렉터리에서 기록 위치(허브 또는 가장 깊은 unit) 판정 |
| `sm-context-write`, `sm-decision-write`, `sm-logblock`, `sm-rollover` | 잠금 아래에서 CONTEXT·DECISIONS·SESSION_LOG 갱신과 보관 |
| `sm-label` | 에이전트 라벨 정규화 |
| `sm-lessons` | "배운 것 남기기"의 제안을 최대 하나 골라 LESSONS.md에 물은 날짜를 적고 네 줄로 출력(`propose`), 답하지 않은 제안 모아 보기(`pending`) |
| `sm-registry-sync`, `sm-hub-signals` | unit 관측과 상태 신호 집계 |
| `sm-session-start` | 플러그인의 세션 시작 훅이 부르는 짧은 안내. 읽기만 함 |

알아 둘 동작입니다.

- `sm-*`는 PyYAML을 import할 수 없는 Python으로 실행되면 배치의 실행기 파일(`state/executor`)로 한 번 다시 실행합니다. 그것도 안 되면 stderr에 `E_INTERNAL executor or dependencies unavailable` 한 줄을 내고 종료 코드 70입니다. `sm-label`도 같은 규칙을 따릅니다.
- `.ops-layout`이 잘못되면 `E_REGISTRY_INVALID: hub layout is invalid`로 끝납니다.
- `sm-brief`의 검토 요청 보고서는 환경 변수 `SM_REVIEW_REPORTS_PATH`가 대상 unit의 선언된 인계 문서를 가리킬 때만 읽습니다. 없으면 `- 없음`입니다. 필수 필드는 허브 브리핑 9개, unit 브리핑 8개입니다.
- `sm-registry-sync`의 git 관측은 `/usr/bin/git`을 씁니다. 그 경로에 git이 없는 시스템에서는 관측 결과가 `unknown`(종료 코드 2)입니다.
- 쓰기 도구는 고치는 문서마다 잠금 파일을 씁니다. 잠근 프로그램이 같은 컴퓨터에서 꺼졌으면 다음 기록이 그 잠금을 넘겨받습니다. 넘겨받을 수 없는 잠금은 `ops doctor`의 `locks` 항목이 파일과 까닭을 알리며, 어느 컴퓨터에서도 그 문서를 쓰는 세션이 없는지 확인한 뒤 손으로 지웁니다.

**세션 라벨 규칙.** `sm-logblock`이 SESSION_LOG 블록 헤더(`### 날짜 | 라벨`)에 쓰는 에이전트 라벨은 `계열` 또는 `계열/모델`(소문자, 슬래시 최대 1개)입니다. 인계 기록 도구(`sm-context-write`, `sm-logblock`)는 `--agent`로 받은 이름을 허브 설정의 `handoff.agents` 정책으로 다음 순서에 따라 판정합니다. (1) 이름을 소문자로 바꾼 것이 정규형 `계열` 또는 `계열/모델`(계열은 영문 소문자로 시작하는 2~32자의 소문자·숫자·하이픈)이면 모델 쪽 낱말로 계열을 짐작하지 않습니다. 계열이 내장 계열 이름이거나 `handoff.agents.families`에 있으면 정책과 관계없이 글자 그대로 라벨이 되고(`codex/o3`는 `codex/o3`, `codex/o3--mini-`는 `codex/o3--mini-`), `unknown`이면 미상입니다. 계열이 `gemini`·`agy`처럼 계열 이름이 아닌 예약어이면 (2)로 갑니다. 그 밖의 계열은 정책이 `open`이면 그대로 라벨이 되고 `closed`면 미상입니다(`families`에 없는 `opencode/claude-opus-9.2`는 `closed` 허브에서 `claude/opus-9.2`로 바뀌지 않고 거부됩니다). (2) 아니면 내장 규칙(`lib/agent_label.py`)으로 자유 표기를 줄입니다. 내장 계열은 `claude`, `codex`, `hermes`, `antigravity`, `grok`, `openai`이고 `gemini`·`agy` 표기는 `antigravity` 계열로 정규화됩니다(`Claude (Opus 9.2)`는 `claude/opus-9.2`). `handoff.agents.families`의 이름도 이 단계에서 찾습니다. 괄호 밖에 적힌 이름은 하이픈까지 한 낱말로 보고 내장 이름보다 먼저 찾습니다(`cursor`를 더하면 `Cursor (GPT-9.1)`는 `cursor/gpt-9.1`, `Cursor (Gemini 9.1 Pro)`는 `cursor/gemini-9.1-pro`, `claude-code`를 더하면 `Claude-Code (Opus 9.2)`는 `claude-code/opus-9.2`). 그 이름 밖에 `antigravity`나 `agy`가 따로 적혀 있으면 `antigravity` 계열이고, 괄호 안에만 있는 이름은 같은 경계로 내장 이름 다음에 찾습니다(`cursor`를 더해도 `Cursor-Pro (GPT-9.1)`와 `Tool (my-cursor GPT-9.1)`의 계열은 `cursor`가 아닙니다). 자유 표기에 내장 계열 이름이나 `gemini`가 들어 있으면 그 계열로 줄어들므로(`families`에 없는 도구의 `Example Tool (Claude Opus 9.2)`는 `claude/opus-9.2`), 내장 계열이 아닌 도구는 자유 표기 대신 정규형을 넘겨야 합니다. (3) 그래도 계열을 정하지 못하면 `unknown`이 되어 기록이 거부됩니다. 기본 정책은 `open`이므로 내장 계열이 아닌 에이전트는 `--agent`에 소문자 정규형 `<도구이름>` 또는 `<도구이름>/<모델>`(예: `example-tool/gpt-9.1`)을 넘기면 세팅 세션의 첫 기록과 closer 기록을 쓸 수 있습니다. 정책이 `closed`인 허브는 내장 계열과 `handoff.agents.families`에 있는 계열만 받으므로, 다른 에이전트를 쓰려면 사람이 설정에 계열을 더합니다. 받아들여지는지는 `sm-label --strict '<AI명>'`의 종료 코드(0 받음, 3 미상)나 `sm-logblock`의 `--dry-run`으로 미리 볼 수 있습니다. `sm-label`은 다른 `sm-*`와 같은 진입 규칙(위 "알아 둘 동작"의 실행기 규칙)을 먼저 따르므로, PyYAML을 import할 수 없고 실행기도 쓸 수 없으면 판정하기 전에 종료 코드 70으로 끝납니다. 그 뒤에는 다른 도구와 같은 규칙으로 찾은 허브의 설정을 따르고, 허브나 설정을 읽지 못하면 stderr에 한 줄 알린 뒤 기본 정책으로 판정합니다. `sm-logblock`의 `--force-unknown`은 미상 기록만 허용하고 그 블록은 이후 검사(`--check`)에서 실패하므로 정규형을 넘기거나 계열을 더하는 대신 쓰는 방법이 아닙니다. 검사(`sm-logblock --check`)는 새로 기록하는 블록과 같은 정책으로 헤더를 봅니다(`open`이면 `unknown`이 아닌 정규형 계열 전부, `closed`면 내장 계열과 `handoff.agents.families`).

스킬은 `skills/opener/SKILL.md`, `skills/closer/SKILL.md`, `skills/setup/SKILL.md`(세팅 세션), `skills/doctor/SKILL.md`(진단)입니다. 에이전트는 영어판을 읽고 사용자의 언어로 답합니다. 스킬 안의 명령은 `ops`와 `sm-*`를 스킬 디렉터리의 실제 경로 기준 `../../bin/`으로 부릅니다. 그래서 이 파일들은 링크로만 노출해야 하고, 다른 곳에 복사하면 코어와의 상대 위치가 끊겨 동작하지 않습니다. 플러그인의 스킬은 이 원본에서 명령 부분만 바꿔 만든 것이라(`tools/build_plugin.py`) 플러그인 캐시에서도 동작합니다. 허브 인계 문서의 위치는 `sm-handoff-target <허브 루트> --hub`의 출력을 따릅니다. closer의 커밋은 선택 단계이고 git 저장소 밖이면 하지 않습니다.

에이전트가 찾게 하려면 허브 루트에서 `core/bin/gen-skill-links`를 실행합니다(`--dry-run`으로 먼저 확인). 링크는 `.claude/skills/`와 `.agents/skills/`에 상대 심링크로 만들어지고, 소유 원장(`state/ledger/skill-links.json`)에 적힌 링크만 교체·제거합니다. 허브 루트에서 연 Claude Code와 Codex가 이 링크의 스킬을 찾는 것은 확인했습니다(위 "에이전트를 여는 위치"). 그 밖의 조합은 `docs/next-steps.ko.md`에 적었습니다.

macOS 기본 Python(`/usr/bin/python3`)으로 `sm-*`나 `gen-skill-links`를 직접 실행하면, 인터프리터가 시작할 때 표준 라이브러리 바이트코드를 사용자 폴더의 `Library/Caches` 아래에 둘 수 있습니다. 이것은 인터프리터 자체의 캐시이고 코어나 허브에 쓰는 파일이 아닙니다. 막으려면 `PYTHONDONTWRITEBYTECODE=1`을 설정합니다.

## 비밀 관리(선택 구성 예시)

하네스는 비밀값을 저장하지 않고, 비밀을 주입하는 명령도 아직 없습니다. 비밀 관리 도구는 쓰는 사람이 고릅니다. 그 선택지 하나로 Infisical을 같은 기기의 Docker로 직접 호스팅하는 구성 예시를 둡니다. 구성 파일은 `templates/secrets/infisical/`에, 쓰는 방법과 시험한 범위는 `docs/secrets-infisical.ko.md`에 있습니다. `init`은 이것을 띄우지 않습니다.

- 어떤 도구를 쓰든 암호화 키, 자격 증명, 백업은 허브 폴더 밖에 두십시오.
- `init`이 새로 만드는 등록부와 예시 등록부는 `.env`, `.env.local`, `.env.*.local`, `.env.production`, `*.pem`, `*.p12`을 기본으로 거부합니다. `ops read`가 거절하고, `ops gen-deny`가 에이전트의 파일 읽기 도구에 같은 규칙을 씁니다. `.env.example` 같은 견본은 막지 않습니다. `*.key`는 다른 문서와 확장자가 겹쳐 넣지 않았으니 필요하면 등록부의 `default_deny`에 직접 더하십시오. 이미 쓰고 있는 허브의 등록부는 `init`이 바꾸지 않으므로 이 줄들을 손으로 더한 뒤 `ops gen-deny`를 다시 실행하십시오.
- 읽기 거부는 운영체제 수준의 격리가 아닙니다. 같은 사용자로 셸을 쓰는 에이전트가 작정하고 꺼내는 것까지 막지는 못합니다.
- 값을 받은 명령이 그 값을 출력하면 에이전트에게 보입니다.

## 테스트

시험은 임시 허브에서만 돕니다. PyYAML이 있는 Python을 지정해 실행하십시오.

```bash
OPS_TEST_PYTHON="$HUB/state/venv/bin/python" core/tests/run.sh
```

`tests/run.sh`는 배치마다 한 번씩(`OPS_TEST_LAYOUTS`, 기본 `default legacy`) 시험을 돌립니다. 배치마다 몇 분 걸립니다. 시험 파일 여러 개를 동시에 돌리며, 개수는 `OPS_TEST_JOBS`로 정합니다(기본은 프로세서 수의 절반, 최대 4). 단일 파일은 `python -B -m unittest` 로 `tests/` 폴더에서 돌립니다.

`evals/run.py`는 손 규칙 폴더, 직전 판, 새 판에 같은 과제를 시켜 표를 냅니다. 로그인한 `claude`가 필요하고 모델 비용이 듭니다. 에이전트가 셸 명령을 실행하고 판정기가 에이전트가 쓴 코드를 돌리며 샌드박스가 아니므로, 그래도 되는 기기와 계정에서 돌리십시오.

```bash
python3 evals/run.py            # 예상 비용을 보여 주고 물은 뒤 돌림. 사람이 없으면 --yes
python3 evals/run.py --dry-run  # 모델 없이 무엇을 돌릴지 봄
```

이 저장소에 기여해 릴리스를 만드는 사람은, 태그 전에 `tools/release_gate.py check <커밋>`이 PASS여야 합니다. GitHub 맥이 끝나지 않으면 격리 VM에서 `record <커밋> --isolated-vm --out vm.json`을 돌리고 `--vm-record vm.json`을 줍니다.

## 유출 검사

공개하기 전에 `tools/leak_check.py`로 개인 정보와 비공개 기록이 섞이지 않았는지 검사합니다. 표준 라이브러리만 쓰고 Python 3.9에서 돕니다.

```bash
python3 -B tools/leak_check.py --tree .                             # 작업 트리(차단 목록 없으면 모양 규칙만, 경고 출력)
python3 -B tools/leak_check.py --tree . --blocklist <차단 목록> --require-blocklist
python3 -B tools/leak_check.py --git . --blocklist <차단 목록> --require-blocklist --owner <공개 계정 핸들>
```

- 저장소에는 **모양 규칙**(홈 경로, 이메일, IP, 호스트 접미사, 토큰, 40자리 이상 해시, 짧은 커밋 해시, 합성 범위(`HUB-D-0001`~`0009`, `9999`) 밖의 결정 번호, 실제 날짜 등)과 합성 값 허용 목록(`tools/leak_allow.txt`)만 둡니다.
- UTF-8 글이 아닌 파일(그림, 영상)은 모두 막습니다. 허용 목록에 정확한 경로와 내용의 SHA-256을 `binary=`로 함께 적은 파일만 통과하고, 내용이 바뀌면 다시 막습니다. 통과한 파일도 바이트 안의 글자는 차단 목록과 대조합니다. 화면에 그려진 글자는 검사기가 보지 못하므로 사람이 확인한 뒤 적습니다.
- 실제 개인 값(이름, 계정, 기기·호스트, 실제 unit 이름, 회사·브랜드)은 **저장소 밖 차단 목록**에만 둡니다. 형식은 한 줄에 값 하나이고 `#`은 주석입니다. 일반 단어와 겹치는 값은 `ctx:` 접두를 붙이면 경로 세그먼트, 따옴표 안 단독 값, 식별자 위치에서만 일치합니다. 목록은 등록부의 unit 이름, 계정 이름 변형(밑줄·하이픈·점), 홈 폴더 이름, 기기·호스트 이름, 브랜드·회사 이름을 모아 사람이 만듭니다. 차단 목록 경로가 검사 대상 트리 안에 있으면 검사기가 거부합니다.
- 결과는 한 줄에 `LEVEL 규칙 경로:줄 가린표본`으로 나오며, 값은 첫 글자, 끝 글자, 길이만 보입니다. 종료 코드는 0(FAIL 없음), 1(FAIL 있음), 2(사용법·입출력 오류), 3(차단 목록이 필요한데 없음)입니다.
- `--git` 모드는 커밋 작성자·커미터 이름과 이메일(noreply 또는 example 도메인만 허용), 커밋 메시지, 브랜치·태그 이름, 원격 URL도 봅니다. `--owner`로 준 공개 계정 핸들은 noreply 주소, 원격 URL, 핸들과 정확히 같은 작성자·커미터 이름에서만 예외입니다. GitHub의 병합 버튼이 남기는 커미터(`GitHub`, noreply 주소)는 허용하고, 같은 주소가 작성자에 있으면 허용하지 않습니다. 커밋 메시지에 이메일을 넣지 마십시오.

## 언어

문서는 두 언어로 둡니다. 한국어판(`README.ko.md`, `docs/*.ko.md`, `skills/`와 플러그인 README의 `.ko.md`)이 정본이고 영어판(같은 자리의 `.md`)은 그 번역입니다. 둘이 다르면 한국어판이 맞습니다.

- 영어판은 한국어판과 줄 단위로 대응하고, 마지막 줄에 옮긴 한국어판의 해시 표시를 둡니다. 한국어판을 고치면 영어판을 맞춘 뒤 그 표시를 새 값으로 바꿉니다. 맞추지 않으면 시험(`tests/test_doc_languages.py`)이 실패하고, 실패 메시지에 새 값이 나옵니다.
- `ops` 명령이 내는 JSON은 키, 오류 코드, 오류 메시지가 영어입니다. 값 가운데 `ops self-check`의 점검 이름처럼 한국어인 것이 있습니다.
- `init`, `sm-*`, `gen-skill-links`가 사람에게 내는 안내와 오류, 허브 정책과 인계 문서 템플릿은 이번 판에서 한국어뿐입니다.
- 그림도 언어마다 따로 둡니다(`docs/images/overview.ko.svg`, `docs/images/overview.svg`). 소개 영상(`docs/images/demo.gif`)은 하나이고 화면의 글은 영어입니다.
- 영어로 쓰는 허브는 정책 문구(위 "정책 문구는 한국어 고정")와 인계 문서의 제목·필드 라벨(`handoff.labels`)을 설정에서 바꿀 수 있습니다. 결정 기록(DECISIONS)의 필드 이름과 상태값은 한국어로 고정돼 있습니다.

## 문서

- `docs/layout.ko.md`: 배치 키와 파일 문법, 상태 폴더의 파일, 예약 경로와 보호 판정, 기존 허브식 배치를 쓰는 덮어쓰기 예시.
- `docs/hindsight.ko.md`에서 가상 장애 기록으로 이전 결정을 검색하고 원문을 확인하는 방법을 설명합니다.
- `docs/secrets-infisical.ko.md`: 비밀 관리 선택지로 Infisical을 같은 기기에서 직접 호스팅하는 구성 예시, 백업과 복원, 시험한 범위.
- `docs/next-steps.ko.md`: 구현된 `init`·`add-unit`·`doctor`의 위치, 아직 없는 명령(`index`, `update`, `link`), 스케줄 정의 사양, PyYAML를 묶을 때 바뀌는 곳, 기존 배치에서 옮길 때의 변화.

## 라이선스와 미정 사항

- 라이선스: MIT입니다. 전문은 [`LICENSE`](LICENSE)에 있습니다.
- PyYAML 묶음: 미정입니다. 지금은 `requirements.txt`로 직접 설치합니다(시험·개발용 고정 버전은 `requirements-dev.txt`).
- 범위 밖: 전역 스킬 링크(`--global`), 스케줄 파일 생성, 남은 새 명령(`index`, `update`, `link`).

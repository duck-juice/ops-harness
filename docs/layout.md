# 배치(layout)

코어가 허브 안에서 쓰는 폴더와 파일 이름은 코드에 박혀 있지 않고 배치 파일에서 옵니다. 파일은 둘입니다.

- `lib/layout.defaults`: 기본 배치. 기본 디렉터리 이름이 적힌 유일한 곳입니다.
- `<허브 루트>/.ops-layout`: 선택. 기본값 중 일부 키만 덮어씁니다.

코드와 시험은 이름을 직접 쓰지 않고 `lib/harness_layout.py`(Python)와 `lib/layout.sh`(`bin/ops`용 bash 판독기)를 부릅니다. `tools/check_layout_literals.py`가 `lib/`와 `bin/`에 기본 이름 리터럴이 새는지 검사합니다.

## 키

값은 모두 허브 루트 기준 상대 경로입니다. 아래 기본값은 `lib/layout.defaults`와 같아야 하며 시험이 대조합니다.

| 키 | 기본값 | 뜻 |
|---|---|---|
| `registry` | `workspace/registry.yaml` | 등록부(파일) |
| `config` | `workspace/config.yaml` | 설정(파일, 선택) |
| `hub_handoff_dir` | `workspace/hub` | 허브 단위 인계 문서 폴더 |
| `projects_dir` | `workspace/project` | 프로젝트(unit) 폴더 |
| `skills_dir` | `workspace/skills` | 스킬 원본 |
| `mcp_dir` | `workspace/mcp` | MCP 서버 정의 |
| `vault_dir` | `workspace/vault` | 자료 |
| `state_dir` | `state` | 실행 상태 폴더. 코어가 쓰는 곳 |
| `executor` | `state/executor` | 실행기 파일(파일, `state_dir` 아래) |
| `ledger_dir` | `state/ledger` | 원장(확인 기록, 거부 규칙 소유, 스킬 링크, 세팅 상태, 등록부 변경과 잠금) |
| `logs_dir` | `state/logs` | 로그 |
| `backups_dir` | `state/backups` | 백업(`ops add-unit` 직전의 등록부) |
| `policy_snapshot_dir` | `state/policy-snapshot` | 정책 스냅샷 |
| `registry_report` | `state/REGISTRY.md` | `ops scan`이 만드는 등록부 보고서(파일) |
| `schedule` | `state/launchd/ops-scan.plist` | 스케줄 정의 파일(파일, 다음 단계에서 생성) |
| `tmp_dir` | `tmp` | 임시 폴더 |
| `claude_skills_dir` | `.claude/skills` | 스킬 링크 대상(Claude Code) |
| `agents_skills_dir` | `.agents/skills` | 스킬 링크 대상(Codex) |
| `allow_core_writes` | `no` | 코어 폴더 안에 쓰는 배치를 허용할지(`yes` 또는 `no`) |

`lib/layout.defaults`에서 `state_dir` 아래 키는 `{state_dir}/…` 형태로 적혀 있습니다. 이 참조는 `layout.defaults` 안에서만, 값의 첫 세그먼트로만 쓸 수 있습니다. 그래서 `.ops-layout`에 `state_dir=run`만 적어도 `executor`, `ledger_dir`, `logs_dir`, `backups_dir`, `policy_snapshot_dir`, `registry_report`, `schedule`이 `run/…`으로 따라갑니다.

## 상태 폴더의 파일

코어가 상태 폴더에 쓰는 파일은 종류마다 위치가 정해져 있습니다(`lib/harness_layout.py`의 `OUTPUTS`). 위치는 배치 키 아래의 고정 파일 이름이라 `ledger_dir`이나 `backups_dir`을 옮기면 따라갑니다. 쓰기는 `FixedHarnessOutput`으로만 하고, 코드는 `layout.output_rel(<종류>)`로 경로를 구합니다.

| 종류 | 기본 위치 | 쓰는 것 |
|---|---|---|
| `registry_report` | `state/REGISTRY.md` | `ops scan`의 등록부 보고서 |
| `scan_log` | `state/logs/scan.log` | `ops scan --log`의 실행 기록 |
| `policy_snapshot` | `state/policy-snapshot/snapshot.json` | `ops self-check --record-policy-snapshot` |
| `high_confirm` | `state/ledger/high-confirm.log` | high unit 읽기 확인 원장 |
| `deny_ledger`, `deny_pending`, `deny_lock` | `state/ledger/gen-deny.json`, `gen-deny.pending.json`, `gen-deny.lock` | `ops gen-deny`의 소유 원장, 진행 중 저널, 잠금 |
| `skill_links` | `state/ledger/skill-links.json` | `gen-skill-links`의 링크 소유 원장 |
| `setup_state` | `state/ledger/setup.json` | 세팅 상태(`pending`, `deferred`, `done`). `init`이 등록부를 새로 만들 때 `pending`을 쓰고, `ops setup --complete`·`--later`가 바꿉니다. 없으면 세팅 신호가 없습니다 |
| `registry_lock` | `state/ledger/registry.lock` | `ops add-unit`이 등록부를 바꾸는 동안 잡는 잠금. 강제 종료로 남으면 코어가 치우지 않으므로 사람이 확인하고 지웁니다(`docs/next-steps.md`의 "알려진 한계") |
| `registry_changes` | `state/ledger/registry-changes.log` | `ops add-unit`의 변경 원장. 등록 한 건마다 JSON 한 줄(`ts`, `action`, `name`, `primary_path`, `confirmed`, `before_sha256`, `after_sha256`) |
| `registry_backup` | `state/backups/registry.prev.yaml` | `ops add-unit`이 쓰기 직전의 등록부. 다음 등록 때 새것으로 바뀝니다 |

등록부 자체(`registry` 키)는 상태 폴더 밖이고, 코어에서 등록부를 쓰는 것은 `ops add-unit`뿐입니다. 세팅 상태 파일은 `init`도 쓰는데, `init`은 PyYAML 없이 돌아야 해서 같은 형식을 직접 씁니다.

## 파일 문법

`lib/layout.defaults`와 `.ops-layout`은 같은 문법입니다.

- UTF-8, 8 KiB 이하, 줄 끝은 LF입니다. CR과 NUL은 금지입니다.
- 빈 줄과 `#`으로 시작하는 줄은 무시합니다. 나머지는 `key=value`이고 key는 `[a-z_]+`, value는 첫 `=` 뒤부터 줄 끝까지입니다. value는 앞뒤 공백이 없어야 하고 비어 있으면 안 됩니다.
- 같은 키가 두 번 나오거나 모르는 키가 있으면 오류입니다.
- 경로 값은 정규화된 리터럴 상대 경로여야 합니다. 절대 경로, `~`, 드라이브 문자, `.`·`..`·빈 세그먼트, 백슬래시, 글롭 문자(`*?[]{}`), 끝의 `/`가 있으면 오류입니다.
- 플래그 값은 `yes` 또는 `no`입니다.
- `layout.defaults`는 모든 키를 가져야 합니다. `.ops-layout`은 일부만 적고 값에 중괄호를 쓸 수 없습니다.
- `.ops-layout`은 일반 파일이어야 합니다. 심링크이거나 링크 수가 1이 아니면 오류입니다. 덮어쓰기 파일 위치를 바꾸는 환경 변수는 없습니다.

`bin/ops`는 실행기를 찾기 전에 `lib/layout.sh`로 같은 문법을 모든 키에 대해 검사합니다. 배치 오류는 `E_REGISTRY_INVALID`(4, "hub layout is invalid")이고, 실행기를 쓸 수 없는 것은 `E_INTERNAL`(70)입니다. 오류 우선순위는 사용법(2), 배치·등록부(4), 실행기·의존성(70)입니다.

`lib/layout.sh`는 실행기를 고르기 전에 `state_dir`과 `executor`가 unit이 놓일 수 있는 경로 키(`projects_dir`, `skills_dir`, `mcp_dir`, `vault_dir`, `tmp_dir`, `claude_skills_dir`, `agents_skills_dir`)와 같거나 조상·자손인지도 봅니다. 비교는 어휘 비교에 ASCII 대소문자 접기이고, 걸리면 실행기가 있든 없든 4입니다(등록부 없이 도는 `verify --core`와 `--all`만 배치 오류를 70으로 냅니다). Python의 같은 검사와 결과가 같습니다.

Python만 하는 검사는 실행기가 있을 때 4로 끝나고, 실행기가 없으면 이 검사까지 도달하지 못해 70입니다. 해당하는 것은 UTF-8이 아닌 파일, 위 키와 `state_dir`·`executor` 사이가 아닌 예약 경로 겹침(예: `tmp_dir`이 `hub_handoff_dir`의 조상, 코어 폴더가 `projects_dir` 아래), 비ASCII 대소문자나 NFC/NFD만 다른 `state_dir` 겹침, 파일 키 규칙, `allow_core_writes` 위반입니다.

**실행기는 등록부 검사보다 먼저 실행됩니다.** `bin/ops`의 의존성 탐침과 `sm-*`·`gen-skill-links`의 재실행은 등록부를 읽기 전에 `<state_dir>/executor`가 가리키는 프로그램을 실행합니다. 그래서 `state_dir`은 unit이 될 수 있는 폴더(외부에서 받은 clone 등)를 가리키면 안 됩니다. 위 경로 키와의 겹침은 bash가 막지만, 그 키들 밖에 등록한 unit 폴더(예: `apps/alpha`)를 `state_dir`로 지정한 경우는 등록부를 읽어야 알 수 있어서 실행기가 먼저 돈 뒤 등록부 검사가 4로 거부합니다. 비ASCII 대소문자나 NFC/NFD만 다르게 적어 위 경로 키와 겹치게 한 `state_dir`도 bash가 잡지 못하므로, `bin/ops`에서는 실행기가 먼저 돈 뒤 Python 검사가 4로 거부합니다.

## 허브 루트와 코어

- 코어 폴더는 진입 스크립트의 심링크를 끝까지 푼 실제 경로에서 `bin/`의 부모입니다. 이름은 보지 않습니다.
- 허브 루트는 `OPS_HUB_ROOT`(절대 경로, 끝의 `/` 하나는 떼고 그대로 씀)이거나, 없으면 코어 폴더의 실제 부모입니다. 위로 올라가며 찾지 않고 `PATH`에서 `ops`를 찾지도 않습니다.
- `<허브 루트>/<registry>`가 일반 파일이어야 합니다. 아니면 `E_REGISTRY_INVALID`(`OPS_HUB_ROOT`가 있으면 "OPS_HUB_ROOT has no registry", 없으면 "hub root cannot be determined")입니다.
- 코어가 허브 루트 아래 어느 깊이에 있어도 됩니다. 판정은 경로 문자열이 아니라 파일 식별(장치·inode)로 하므로 대소문자만 다른 경로로 열어도 같은 코어로 봅니다. 코어가 허브 루트 밖이면 코어 예약과 코어 안 쓰기 검사는 걸리지 않습니다. 허브 루트가 코어 폴더 자체이면 오류입니다.
- 개발용 코어 checkout을 unit 폴더 안에 두고 `OPS_HUB_ROOT`로 그 허브를 가리키면 막힙니다. `projects_dir` 같은 unit 경로 키 아래이면 4("hub layout is invalid", 실행기가 없으면 70), 그 키들 밖에 등록한 unit 폴더 아래이면 4("registry YAML or schema is invalid")입니다. 개발용 checkout은 허브 밖에 두십시오.
- `OPS_HUB_ROOT`를 디스크의 이름과 대소문자나 유니코드 정규형(NFC/NFD)만 다르게 적어도 같은 허브로 봅니다. 대소문자를 구분하지 않는 파일시스템에서는 허브 루트 아래 상대 경로를 디스크 철자 기준으로 계산합니다.
- 실행기는 `<허브 루트>/<executor>`이고 `state_dir` **아래**여야 합니다(`state_dir` 자체는 안 됩니다). 실행기를 고르기 전에는 Python이 아직 돌지 않으므로 bash와 Python이 같은 규칙을 강제합니다.
- `verify --core`와 `--all`은 등록부가 필요 없습니다. 코어 폴더의 부모를 허브 루트로 보고 그 위치의 배치에서 실행기를 읽습니다(`OPS_HUB_ROOT`는 무시).

## 예약 경로와 보호 판정

**예약 경로**는 다음 값입니다. 다른 항목의 하위는 접어서 정렬합니다.

- 예약 키 11개의 값: `registry`, `config`, `executor`, `schedule`, `hub_handoff_dir`, `state_dir`, `ledger_dir`, `logs_dir`, `backups_dir`, `policy_snapshot_dir`, `registry_report`
- 코어 폴더(허브 루트 아래에 있을 때 그 상대 경로)
- `.ops-layout`

기본 배치에서는 코어 폴더(`core` 등), `state`, `workspace/registry.yaml`, `workspace/config.yaml`, `workspace/hub`, `.ops-layout`입니다. 그래서 `workspace`, `state`, 코어 폴더는 unit이 될 수 없고 `workspace/project/alpha`는 될 수 있습니다.

보호는 세 겹입니다.

1. **등록 시점.** `StrictRegistryLoader(path, *, reserved)`와 `validate_registry(source, *, reserved)`의 `reserved`는 기본값 없는 필수 키워드 인자입니다. 빠뜨리거나 `None`·문자열을 주면 `TypeError`로 닫힙니다. unit의 `primary_path`가 예약 경로와 같거나 조상·자손이면(NFC와 대소문자 접기 비교) "harness cannot be a unit"으로 `E_REGISTRY_INVALID`(4)입니다. 허브 루트 자체(`.`)로 풀리는 경로도 거부합니다. 표준 진입은 `load_hub_registry(hub_root)`입니다.
2. **읽기·쓰기 시점.** `PolicyGuard.validate_path`가 해석된 unit 루트를 예약 경로와 조상까지 비교하고, 대상은 자신과 자손만 비교합니다. 예약 경로의 해석된 실경로와 같거나 그 안이거나 그 위여도 막습니다. 걸리면 `PolicyBlocked`("handoff path is reserved")입니다. unit 폴더를 심링크로 `state`나 코어로 이어 우회하는 길을 막습니다.
3. **허브 인계 문서.** 위 검사 밖의 별도 분기로만 읽습니다. 상대 경로가 `hub_handoff_dir/` 뒤에 `CONTEXT`, `DECISIONS`, `SESSION_LOG`(와 `.archive`·`-archive-…` 변형) `.md` 이름 패턴에 맞아야 하고, 실경로가 `<허브 루트>/<hub_handoff_dir>` 안이어야 합니다.

그 밖의 보호는 그대로입니다.

- 거부 규칙(`meta.default_deny`와 unit의 `do_not_read`)은 배치와 무관합니다. 그래서 `registry_revision`과 `gen-deny` 규칙은 배치를 바꿔도 같습니다.
- 대소문자 탐침(파일시스템이 대소문자를 구분하는지 보는 검사)은 `registry` 값의 첫 세그먼트로 합니다.
- 출력 파일(원장, 로그, 정책 스냅샷, 등록부 보고서)은 첫 세그먼트를 새로 만들지 않습니다. `state_dir`가 없으면 쓰기는 `E_INTERNAL`로 막힙니다. 심링크 부모는 금지이고 `O_NOFOLLOW`로 엽니다.
- `bin/ops`는 인터프리터를 처음 띄우는 실행기 의존성 탐침보다 먼저 `PYTHONDONTWRITEBYTECODE=1`을 내보냅니다. 그래서 코어 폴더에도, 인터프리터의 사용자 캐시(macOS 기본 Python의 `~/Library/Caches/com.apple.python`)에도 바이트코드가 생기지 않습니다.

## 검증 규칙

`.ops-layout`을 읽을 때 코어는 다음을 검사해 하나라도 어기면 오류로 닫습니다.

- 모든 경로 값의 형식.
- `executor`는 `state_dir` 아래입니다.
- 코어가 허브 루트 아래에 있을 때, 쓰기 키(`state_dir`, `ledger_dir`, `logs_dir`, `backups_dir`, `policy_snapshot_dir`, `registry_report`, `hub_handoff_dir`, `claude_skills_dir`, `agents_skills_dir`, `tmp_dir`)의 값이 코어 폴더와 같거나 그 아래이면 `allow_core_writes=yes`가 필요합니다.
- 예약 키가 아닌 모든 경로 키(`projects_dir`, `skills_dir`, `mcp_dir`, `vault_dir`, `tmp_dir`, `claude_skills_dir`, `agents_skills_dir`)는 예약 경로와 같거나 조상·자손이면 안 됩니다.
- 파일 키(`registry`, `config`, `executor`, `schedule`, `registry_report`)는 다른 경로 키와 같거나 그 조상이면 안 됩니다.

## allow_core_writes

기본값 `no`에서는 코어 폴더 안에 상태를 쓰는 배치를 만들 수 없습니다. 코어를 `git clone`한 폴더라서 상태 파일이 clone 안에 섞이면 안 되기 때문입니다. 코어 폴더 안에 등록부와 상태를 두던 기존 배치를 그대로 쓰려면 `yes`로 두고 코어 안에 생기는 파일은 `.gitignore`가 막습니다(이 저장소의 `.gitignore`가 그 목록을 담고 있습니다).

## 허브 루트 영역과 scan 허용 집합

`ops scan`은 허브 루트의 알 수 없는 항목을 이물 후보로 보고합니다. 허용 집합은 모든 경로 키 값의 첫 세그먼트, 코어 폴더, `ops`, `.ops-layout`, 루트 정책·인계 파일(`AGENTS.md`, `CLAUDE.md`, `CONTEXT.md`, `DECISIONS.md`, `SESSION_LOG.md`)에 설정의 `scan.root_allow`를 더한 것입니다.

## 허브식 덮어쓰기 예시

코어를 `<허브>/.ops-harness`에 두고 등록부, 설정, 실행기, 인계 문서, 상태가 모두 그 안에 있는 허브가 있습니다. `<허브>/.ops-layout`을 다음처럼 쓰면 이 배치를 그대로 표현합니다. 코어 이름은 적지 않습니다(진입 경로에서 구합니다).

```
registry=.ops-harness/registry.yaml
config=.ops-harness/config.yaml
executor=.ops-harness/executor
hub_handoff_dir=.ops-harness
state_dir=.ops-harness
ledger_dir=.ops-harness/ledger
logs_dir=.ops-harness/logs
backups_dir=.ops-harness/backups
policy_snapshot_dir=.ops-harness/policy-snapshot
registry_report=.ops-harness/REGISTRY.md
schedule=.ops-harness/launchd/com.example.ops-scan.plist
allow_core_writes=yes
```

`projects_dir`와 `skills_dir`은 기본값과 같아서 적지 않았습니다. `schedule`의 라벨은 자기 것으로 바꿉니다. 이 배치에서는 `.ops-harness` 하나가 예약 경로이고 허브 인계 문서도 그 안에 있습니다. 그래서 등록부의 `default_deny`에 `.ops-harness/**` 전체를 넣으면 허브 인계 문서 읽기와 쓰기도 거부됩니다(이전 코어와 같은 동작). 이 배치에서는 `.ops-harness/ledger/**`, `.ops-harness/logs/**`처럼 상태 하위 폴더를 따로 적으십시오. 같은 허브를 `state_dir`만 옮기는 식으로 일부만 바꾸려면 필요한 키만 적습니다.

```
state_dir=run
```

이렇게 하면 `run/executor`, `run/ledger`, `run/REGISTRY.md` 등이 됩니다.

## 심링크 금지의 영향

- `state_dir`(와 그 아래 실행기 부모)는 심링크일 수 없습니다. 실행기 검사가 파일과 부모의 심링크를 거부하므로 `E_INTERNAL`(70)이 됩니다.
- `workspace`를 다른 곳으로 심링크하면 등록부는 읽혀도 unit 읽기가 "handoff path escapes unit"으로 막히고, 설정 읽기도 실패합니다. unit 폴더, 인계 문서, 등록부, 설정, 실행기, `.ops-layout`은 심링크가 아닌 실제 파일·폴더여야 합니다.
- 허브를 다른 디스크로 옮기려면 심링크 대신 폴더째 옮기십시오. 옮긴 뒤에는 `ops gen-deny`가 만든 규칙(허브 절대 경로 포함)을 다시 생성합니다.
- 스킬 링크(`.claude/skills`, `.agents/skills` 아래 링크)는 이 금지의 예외입니다. 생성기가 만드는 상대 심링크이고, 소유 원장에 적힌 것만 생성기가 바꿉니다. 링크를 만들 폴더의 실경로가 허브 밖이거나 예약 경로(코어, 상태, 등록부, 허브 인계 문서 폴더 등)와 같거나 그 안이면 생성기는 아무것도 쓰지 않고 거부합니다. 코어는 `allow_core_writes=yes`일 때만 이 거부에서 빠집니다.

## 시험용 배치

시험은 `OPS_TEST_LAYOUT=default|legacy`로 배치를 고릅니다. `default`는 위 기본 배치, `legacy`는 위 허브식 예시와 같은 키의 `.ops-layout`(스케줄 라벨은 합성 이름)입니다. `tests/run.sh`는 두 배치를 모두 돌립니다. 시험 코드는 `tests/layout_fixture.py`의 헬퍼로 경로를 얻고 디렉터리 이름을 직접 쓰지 않습니다.

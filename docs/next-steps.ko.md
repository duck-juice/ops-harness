# 다음 단계

[English](next-steps.md) | [한국어](next-steps.ko.md)

이 문서는 구현된 설치·등록 명령이 어디에 있는지, 아직 없는 기능의 사양 초안과 끼울 자리, 그리고 기존 배치를 쓰던 허브가 옮길 때 알아 둘 변화를 적습니다. 아직 없는 기능(`index`, `update`, `link`, 전역 스킬 링크)의 구현은 이 저장소의 범위 밖입니다.

## 새 명령을 끼울 자리

명령 하나를 더하려면 두 곳을 같이 고칩니다. 두 곳의 목록이 어긋나면 `bin/ops`가 먼저 사용법 오류(2)로 막습니다.

1. `bin/ops`: 의존성 없는 사용법 검사입니다.
   - 명령 허용 목록(`case "${1:-}" in bootstrap|context|…`, 10줄 근처).
   - 위치 인자 개수 표(`case "$cmd" in context) count=1 …`, 17~25줄 근처).
   - 옵션 표(`case "$cmd:$view:$opt" in …`, 48~51줄 근처): 값을 받는 옵션과 받지 않는 옵션을 나눠 적습니다.
2. `lib/ops_runtime_cli.py`: `COMMANDS`(명령 집합), `HANDLERS`(명령 → 핸들러 모듈), `parse_args`(위치 인자 수 표 `positional`, 옵션 표 `allowed`), `_run`(등록부를 읽는 일반 경로). 핸들러 모듈은 `run(hub_root, registry, config, options)`가 `(data, warnings, exit_code)`를 돌려주고 `exit_code`는 0 또는 1입니다.

새 명령이 `state/`에 쓰면 `FixedHarnessOutput`(`OUTPUTS` 표에 종류를 더함)을 쓰고, 등록부를 쓰는 명령은 아래 구현된 `add-unit`의 규칙(잠금, 변경 감지, 백업, 원자 교체, 변경 원장)을 따릅니다. `lib/layout.defaults` 밖의 어떤 곳에도 기본 디렉터리 이름을 적지 않습니다(`tools/check_layout_literals.py`가 검사).

## 구현된 것: init, add-unit, setup, doctor, 플러그인

앞의 네 항목은 처음 쓰는 사람의 순서(`init` 한 줄 → 허브 루트에서 에이전트를 열면 세팅 세션)를 이루는 부분입니다. 사용법과 응답은 README의 "설치", "프로젝트 등록(add-unit)", "세팅 상태"에 있습니다.

- **`init`**: `bin/init`(얇은 진입점)과 `lib/hub_init.py`. 표준 라이브러리만으로 시작하고 바이트코드를 쓰지 않습니다. 경로는 전부 `harness_layout.load_layout(root)`에서 구하고, 있는 것은 건너뛰며 덮어쓰지 않습니다(멱등). 상태 폴더나 그 부모가 심링크면 거부하고, 배치가 허용하지 않으면 코어 폴더 안에 쓰지 않습니다. PyYAML 없이 돌아야 하므로 `setup_state`를 import하지 않고 세팅 상태 파일을 같은 형식으로 직접 씁니다. 등록부를 새로 만든 경우에만 `pending`을 씁니다. 파일은 같은 폴더의 임시 이름(`.<이름>.<16진수 16자>`)에 쓴 뒤 하드링크로 게시하고 임시 이름을 지웁니다. 그 사이에서 멈춰 링크 수가 2로 남은 파일은 다음 실행이 같은 inode를 가리키는 그 모양의 임시 이름만 지워 고칩니다(`--dry-run`은 지우지 않고 그 이름을 링크 수에서 빼고 판정하며, 동시에 돈 다른 실행이 자기 임시 이름을 먼저 지웠으면 게시한 것으로 봅니다). 등록부의 `default_deny`는 배치의 실제 경로로 만듭니다(허브 인계 폴더와 코어 폴더는 넣지 않고, 원장·로그·백업·정책 스냅샷 폴더는 상태 폴더 밖에 있어도 넣습니다). 그 뒤에 비밀 파일 이름 패턴(`hub_init.SECRET_FILE_DENY`)을 붙입니다. 설정의 `handoff.labels`가 기본과 다르면 실행기로 설정을 읽어 새로 만드는 허브 인계 문서의 제목을 바꿉니다(`lib/handoff_templates.py`). 이미 있는 venv는 지우지 않고, 쓸 수 없으면(3.9 미만 Python의 venv 포함) `venv.broken-<번호>`로 옮긴 뒤 새로 만듭니다. 옮기는 것은 `pyvenv.cfg`가 일반 파일로 있는 폴더뿐이고, 배치의 경로 키가 venv 자리와 같거나 그 안이면 아무것도 쓰기 전에 거부합니다. 허브 루트에 이 코어로 가는 링크가 아닌 `ops`가 있으면 바꾸지 않고 실패합니다.
- **`ops add-unit`**: `lib/registry_add.py`. 이미 있는 등록부를 고치는 유일한 명령입니다. 등록부가 없을 때 unit 없는 등록부를 새로 만드는 것은 `init`이고, `ops setup`은 등록부가 아니라 세팅 상태 파일만 씁니다. 합성한 새 등록부를 `validate_registry(..., reserved=layout.reserved_paths())`로 검사하고, `registry_lock` 잠금 → `registry.assert_unchanged()` → (`--scaffold`이면) 폴더와 인계 문서 만들기 → `registry_backup` → 같은 폴더 임시 파일과 원자 교체 → 다시 읽어 새 unit 확인 → `registry_changes` 한 줄 → 잠금 해제 순서로 씁니다. 교체 뒤에 실패하거나 중단되면(`KeyboardInterrupt`, `SystemExit` 포함) 이전 등록부로 되돌리고, 되돌리지 못하면 오류 메시지에 그 사실을 적습니다. 되돌리는 동안 들어온 SIGINT는 주 스레드에서 미뤄 두었다가 되돌리기를 마친 뒤 원래 처리기로 넘깁니다. 등록부가 이전 상태로 돌아가면 이번 실행의 scaffold 생성물도 거두되, 만든 뒤 내용이 바뀐 문서와 비어 있지 않은 폴더는 남기고 오류 메시지에 적습니다. 주석을 잃지 않도록 다시 직렬화하지 않고 텍스트로 끼웁니다. `--scaffold`의 쓰기 경로 검사는 `PolicyGuard`를 재사용합니다.
- **`ops setup`**: `lib/setup_state.py`. 세팅 상태 파일(`setup_state`)을 읽고 쓰며, `bootstrap`은 `bootstrap_signal`로 `data.setup`을 싣습니다. 상태 파일을 읽지 못해도 bootstrap은 실패하지 않고 경고만 냅니다.
- **세팅 세션**: `skills/setup/SKILL.md`(링크 이름 `session-manager-setup`)와 허브 정책 템플릿의 시작 절차. 에이전트가 등록부에 쓰는 길은 `ops add-unit` 하나이고 프로젝트마다 사용자 확인을 받습니다. 허브 밖 폴더는 옮기는 명령을 제안하고 확인받은 것만 옮기며 지우지 않습니다.
- **`ops doctor`**: `lib/hub_doctor.py`. 읽기 전용 진단입니다. 항목마다 `{id, status, reason}`을 돌려주고 `fail`이 있으면 종료 코드 1입니다. 한 항목이 깨져도 나머지를 계속 보고, 깨진 항목에 기대는 것은 `not_run`입니다. 도구와 모듈은 `lib/core_check.py`를 자식 프로세스로 띄워 봅니다(도구는 실행하지 않고 읽기만 합니다). 새 도구나 모듈을 더하면 그 파일의 목록에도 더합니다(`tests/test_core_check.py`가 비교). 배치, 실행기, 코어가 깨져 Python이 답할 수 없으면 `bin/ops`가 같은 모양으로 직접 답하므로, 항목 목록은 두 곳이 같아야 합니다(`tests/test_doctor.py`가 비교).
- **Claude Code 플러그인**: `plugins/ops-harness-hub`와 `.claude-plugin/marketplace.json`. 스킬은 `skills/*/SKILL.md`에서 `tools/build_plugin.py`로 만들므로 손으로 고치지 않습니다. 훅과 스킬은 `scripts/hub-run`과 `scripts/session-start`를 거쳐 허브의 코어를 부르고, 호출자의 환경 변수를 넘기지 않습니다. 훅은 코어의 `bin/sm-session-start`(`lib/session_brief.py`)를 부릅니다.
- **배운 것 남기기**: 닫기 스킬의 한 절(`skills/closer/SKILL.ko.md`)과 도구 하나(`bin/sm-lessons`, `lib/lessons.py`)입니다. 에이전트가 파일 도구로 허브 인계 폴더의 `LESSONS.md`를 고치고, 승인받은 규칙만 허브 정책에 넣습니다. 도구는 원장 전체를 읽어 물을 것을 최대 하나 고르고 네 줄을 출력하며, 물은 날짜(`물음 <날짜>`)를 적어 같은 근거로 다시 묻지 않습니다. 문장만 두고 실제 대화로 시험했을 때 원장 일부만 읽거나, 같은 제안을 되풀이하거나, 네 줄을 바꿔 쓰는 일이 있어서 이 부분만 코드로 옮겼습니다. 적을 것이 없는 닫기에서도 도구를 부르는 줄을 빼지 마십시오. 기록까지 맡는 명령(`sm-lesson`)도 만들어 재 봤는데, 제때 제안한 횟수가 문장만 둔 경우보다 적어(18회 중 14회 대 18회) 넣지 않았습니다. 절을 스킬 끝에만 두면 건너뛰는 에이전트가 있어서 번호가 있는 실행 순서에서 부릅니다. 이 자리를 옮기지 마십시오.

## index, update

둘 다 코어 폴더를 기준으로 합니다. 코어 폴더는 `harness_layout.core_dir()`이고 허브 상대 경로에 기대지 않습니다.

- `update`: 코어의 작업 트리가 깨끗한지 확인하고(`git status`가 비어 있어야 함) fast-forward만 허용해 가져온 뒤 `verify --core`를 돌립니다. 가져오기에 실패하거나 시험이 실패하면 이전 커밋으로 되돌리지 않고 상태를 보고만 합니다.
- `index`: unit별 인계 문서 목록·크기를 `state/` 아래 색인으로 만듭니다. 읽기 전용 관측이고 `scan`과 같은 경계를 지킵니다. 런북과 사고 기록의 목록을 돌려주는 형태로 한 번 만들어 재 봤는데, 프로젝트 24개 규모에서는 정책 문장만 둔 경우와 결과가 같고 토큰을 더 써서 넣지 않았습니다(README의 "런북과 사고 기록").

## link

`bin/gen-skill-links`를 `ops link`로 올립니다(`--dry-run`은 그대로).

- `--global`: 사용자 전역 에이전트 스킬 폴더에도 링크를 만드는 선택 사항입니다. 허브 밖에 쓰므로 명시적 승인(`--confirmed`)이 필요하고, 전역 대상과 원장은 허브의 원장과 따로 둡니다. 1단계에서는 빠져 있습니다.
- 끼울 자리는 위 두 곳과 `lib/gen_skill_links.py`(`TARGET_KEYS`)입니다.

## 스케줄 정의 사양

스케줄 파일 생성은 이 저장소에 없습니다. 만든다면 다음 사양을 따릅니다(`verify --env-contract`의 스케줄 검사가 이 모양을 기대합니다).

- 위치: 배치의 `schedule` 키(기본 `state/launchd/ops-scan.plist`). 라벨은 일반 역도메인 형식이며 받는 사람이 정합니다(예: `com.example.ops-harness.scan`). 개인 계정 이름을 넣지 않습니다.
- `ProgramArguments`: 첫 항목은 `layout.core_entry()`, 곧 `<허브>/<코어>/bin/ops`입니다. 이어서 `scan`, `--log`. 허브 루트의 `ops` 심링크가 아닙니다. 검사(AT-46)의 기대값과 같아야 합니다.
- `EnvironmentVariables`: `OPS_HUB_ROOT`는 허브 루트의 절대 경로, `PATH`는 비어 있지 않은 최소 값(예: `/usr/bin:/bin`).
- 로그(`StandardOutPath`, `StandardErrorPath`)는 `state/logs/` 아래입니다. 사용자 폴더의 시스템 로그 위치에 쓰지 않습니다.
- 시각은 `StartCalendarInterval`로 받는 사람이 정합니다.
- 코어는 파일을 쓰기만 하고 `launchctl`을 호출하지 않습니다. 등록은 사람이 합니다.

```xml
<plist version="1.0">
<dict>
  <key>Label</key><string>com.example.ops-harness.scan</string>
  <key>ProgramArguments</key>
  <array>
    <string>/Users/example-user/ops-harness/core/bin/ops</string>
    <string>scan</string>
    <string>--log</string>
  </array>
  <key>EnvironmentVariables</key>
  <dict>
    <key>OPS_HUB_ROOT</key><string>/Users/example-user/ops-harness</string>
    <key>PATH</key><string>/usr/bin:/bin</string>
  </dict>
  <key>StandardOutPath</key><string>/Users/example-user/ops-harness/state/logs/scan.out</string>
  <key>StandardErrorPath</key><string>/Users/example-user/ops-harness/state/logs/scan.err</string>
</dict>
</plist>
```

## PyYAML를 묶을 때 바뀌는 곳

지금은 `import yaml` 그대로이고 묶지 않았습니다. 코어 안에 묶기로 하면 다음이 바뀝니다.

- `lib/registry_schema.py`: `yaml` import와 `ClosedLoader`(`yaml.SafeLoader` 상속). 묶은 사본을 먼저 import 경로에 올려야 합니다.
- `lib/entry_guard.py`: `import yaml` 탐침과 재실행(`ensure_runtime`). 묶으면 탐침이 필요 없어지거나 묶은 경로를 확인하는 것으로 바뀝니다.
- `lib/find-python.sh`와 `lib/harness_verify.py`의 실행기 검사: `import yaml, hashlib, json, fcntl`에서 `yaml`을 뺄지 정합니다. 묶으면 실행기는 표준 라이브러리만 있으면 됩니다.
- `bin/check-dev-deps.sh`, `requirements.txt`, `requirements-dev.txt`, README와 이 문서의 설치 단계(venv·pip 단계가 사라짐).
- 시험: `import yaml`을 직접 쓰는 `tests/*.py`(등록부를 만드는 헬퍼). 묶은 사본으로 import하게 맞춥니다. `-S` 인터프리터로 보호 경로를 시험하는 항목은 전제가 바뀝니다.
- 라이선스 고지: 묶은 PyYAML의 라이선스 문구를 함께 둡니다. 코어의 라이선스는 MIT이며 저장소 루트의 `LICENSE`에 있습니다.
- `tools/leak_check.py`: 묶은 외부 코드가 모양 규칙(이메일, 긴 해시 등)에 걸릴 수 있으므로 허용 목록(`tools/leak_allow.txt`)에 사유를 적어 둡니다.

## 기존 배치를 쓰던 허브가 옮길 때

이 저장소의 코어는 위로 올라가며 허브를 찾지 않고, 이름이 정해진 코어 폴더를 가정하지 않으며, 실행 상태를 `state/` 밖에 쓰지 않는 쪽으로 정리돼 있습니다. 코어 폴더 안에 등록부와 상태를 두던 허브는 `.ops-layout`으로 같은 배치를 표현할 수 있습니다(`docs/layout.ko.md`의 예시). 옮길 때 달라지는 점입니다.

- **스킬 링크 원장.** 생성기는 `ledger_dir/skill-links.json`에 적힌 링크만 바꾸거나 지웁니다. 이전 생성기가 원장을 다른 위치나 다른 형식으로 두었다면 새 위치로 옮기거나 형식을 맞추기 전까지 기존 링크를 "사용자 링크"로 보고 경고 후 건너뜁니다. 대상 폴더마다 `.ops-skill-links.json` 원장과 절대 경로 링크를 두던 이전 생성기의 링크가 이 경우입니다. 새 생성기는 그 원장을 읽지 않으므로, 옛 링크와 옛 원장을 지운 뒤 다시 실행하십시오. 먼저 `--dry-run`으로 확인하십시오.
- **스킬 링크 대상.** 링크는 허브 안의 두 곳(`claude_skills_dir`, `agents_skills_dir`)에만 만듭니다. 사용자 홈의 전역 스킬 폴더와 다른 에이전트 전용 폴더에 만들던 링크는 1단계에서 빠졌습니다(`--global`은 위 `link` 절). 옛 전역 링크는 생성기가 관리하지 않으므로 손으로 정리하십시오.
- **`reserved`는 필수 인자.** `StrictRegistryLoader`, `validate_registry`, `validate_relative(primary=True)`를 직접 부르는 옛 스크립트는 `reserved`를 넘기지 않으면 `TypeError`로 닫힙니다. 등록부를 읽는 표준 진입 `load_hub_registry(hub_root)`로 바꾸십시오.
- **루트 포인터 승인 문구.** 허브 루트의 `CONTEXT.md`, `DECISIONS.md`, `SESSION_LOG.md`가 허브 정본을 가리키는 포인터인 경우, 자체 점검이 승인하는 문구는 최소형(제목과 정본 링크 한 줄)만 남았습니다. 이력을 덧붙인 긴 포인터 문구는 경고(`루트 중복 handoff 또는 미승인 포인터`)가 됩니다. 문구를 최소형으로 줄이십시오.
- **scan 루트 허용 집합.** 허브 루트에서 이물로 보지 않는 항목이 배치에서 계산됩니다. 임시 폴더, 에이전트 스킬 폴더 두 곳, `ops` 진입 링크, `.ops-layout`이 허용 집합에 더해졌으므로 이전에 이물로 보고되던 것이 사라질 수 있고, 반대로 허용하던 다른 이름은 설정의 `scan.root_allow`에 적어야 합니다. 등록 누락 후보에서도 배치 구조(루트 허용 항목, 예약 경로와 그 조상·자손, 배치 경로 키의 상위 폴더)가 빠집니다.
- **scan 옛 진입 삭제.** `python scan_registry.py <허브>`처럼 모듈을 직접 실행하던 옛 스케줄러 진입은 없어졌습니다. 정기 실행은 `ops scan --log`(위 스케줄 정의 사양)로 부르십시오.
- **`find-python.sh` 비함수 모드 삭제.** 이전에는 파일을 인자 없이 실행하거나 source 하면 `OPS_HUB_ROOT` 기준으로 실행기를 직접 골랐습니다. 이제는 함수 `harness_select_executor <실행기 파일> <기준 폴더>`만 있습니다. 이 파일을 직접 부르던 래퍼 스크립트는 `bin/ops` 호출로 바꾸십시오.
- **`verify --core`·`--all`의 실행기.** 이전에는 `<코어>/executor`를 읽었습니다. 이제는 코어 폴더의 부모를 허브 루트로 보고 그 배치의 `executor` 키(기본 `state/executor`)를 읽습니다. 허브식 배치에서는 같은 파일입니다.
- **없어진 공개 상수.** `ops_runtime_core.HUB_HANDOFF_PATTERN`과 `HARNESS_OUTPUT_PATHS`는 없습니다. 바깥 스크립트는 `harness_layout.load_layout(<허브>)`의 `hub_handoff_pattern()`과 `output_rel(<종류>)`를 쓰십시오.
- **코어 clone 안의 추적되지 않은 파일.** `verify --core`와 `--all`은 코어 폴더의 `lib`, `bin`, `tests`, `skills`, `templates`, `tools`, `docs`, `plugins`, `.claude-plugin`, `.github`와 루트 공개 파일(`README.md`, `README.ko.md`, `LICENSE`, `VERSION`, `.gitignore`, `requirements*.txt`)을 임시 위치로 복사해 시험합니다. 이 폴더들 안에 추적되지 않은 파일(로컬 메모, 편집기 임시 파일, 옛 상태 파일)이 있으면 복사본에 끼어 시험 결과를 흐리거나 유출 검사에 걸립니다. 깨끗한 clone에서 돌리거나 `git status`가 비었는지 먼저 확인하십시오.
- **세션 인계 도구의 변화.** 스킬은 `ops`와 `sm-*`를 스킬 디렉터리 기준 `../../bin/`으로 부릅니다. `sm-brief`는 코어 안의 기본 검토 큐 파일을 더는 읽지 않고 `SM_REVIEW_REPORTS_PATH`만 읽습니다. 허브 브리핑의 장비 점검 자리와 opener의 장비 점검 단계가 빠져 필수 필드는 허브 9개, unit 8개이고 opener는 8단계입니다. closer의 커밋은 선택 단계가 됐습니다. `sm-handoff-target --hub`의 오류 문구는 "--hub requires the actual hub root or hub handoff directory"입니다.
- **플러그인 캐시 설치 정리.** `skills/`의 파일을 에이전트의 플러그인 캐시로 직접 복사해 설치하는 방식은 지원하지 않습니다(스킬이 `../../bin/`으로 코어를 찾으므로 복사본에서는 끊깁니다). Claude Code에서는 `ops-harness-hub` 플러그인을 쓰십시오(README의 "Claude Code 플러그인"). 그렇게 쓰던 허브는 같은 이름의 스킬이 캐시와 `gen-skill-links` 링크에서 두 번 보일 수 있으니, 옛 캐시 설치를 제거하십시오.
- **허브 안 코어 쓰기.** 코어 폴더 안에 상태를 두는 배치는 `allow_core_writes=yes`가 필요하고, 바이트코드는 만들지 않습니다.
- **예약 경로로 가는 unit 심링크.** 예약 경로(코어, 상태 폴더, 등록부 등)나 허브 루트로 풀리는 unit 폴더(심링크)는 이제 읽기에서 `handoff path is reserved`로 막힙니다. 그런 unit이 있으면 `scan`의 `observation_incomplete`가 `true`가 됩니다. 옛 허브에 그런 unit이 있으면 등록부에서 지우거나 실제 폴더로 바꾸십시오.
- **예약 경로로 풀리는 스킬 링크 폴더.** `claude_skills_dir`이나 `agents_skills_dir`을 코어, 상태 폴더, 등록부 같은 예약 경로 안으로 가는 심링크로 두었다면 `gen-skill-links`가 아무것도 쓰지 않고 종료 코드 1로 거부합니다(코어 안은 `allow_core_writes=yes`일 때만 허용).

## 알려진 한계

- **`OPS_HUB_ROOT` 철자 변형과 쓰기 도구.** `OPS_HUB_ROOT`를 디스크의 이름과 대소문자나 유니코드 정규형만 다르게 적으면 읽기 명령은 정상이지만, 쓰기 도구(`sm-context-write`, `sm-decision-write`, `sm-logblock`)는 거부(종료 코드 2)하고 `verify --env-contract`의 AT-31은 fail입니다. 디스크에 있는 철자 그대로 적으십시오.
- **하드링크.** unit 안의 인계 문서를 unit 밖의 파일에 하드링크하면 그 내용이 읽힙니다. 보호 판정이 경로 기준이라 같은 inode의 다른 이름을 잡지 못합니다. unit 폴더는 신뢰할 수 있는 사람이 만든 것이어야 합니다.
- **등록부·세팅 잠금이 지키는 범위.** `ops add-unit`과 `ops setup --complete`·`--later`는 `ledger_dir`의 `registry.lock`·`setup.lock`에 커널 잠금(`flock`)을 걸고 씁니다. 잠금은 잡은 프로세스가 끝나면(강제 종료 포함) 풀리므로 남은 잠금 파일은 다음 실행을 막지 않고, 코어는 잠금 파일을 지우지 않습니다. 같은 허브를 네트워크 파일 시스템으로 여러 기기에서 함께 쓰면 `flock`이 기기 사이에서 지켜진다고 보장하지 않습니다. 그런 허브는 한 번에 한 기기에서만 쓰도록 사람이 맞추십시오. `init`이 세팅 상태 `pending`을 쓸 때는 이 잠금을 잡지 않지만, 이미 있는 상태 파일은 덮지 않습니다.
- **등록 도중 강제 종료.** `ops add-unit`이 등록부를 교체한 뒤 변경 원장에 한 줄을 쓰기 전에 강제 종료(`kill -9`, 전원 차단)되면 되돌릴 수 없습니다. 이때 등록부의 새 unit은 유효하고 원장에만 그 줄이 없습니다. 백업 파일(`registry_backup`)은 새 unit을 더하기 전의 등록부이며, 다음 `ops add-unit`이 백업을 그때의 등록부로 바꿉니다. 원장과 등록부를 맞춰 보려면 다음 등록 전에 사람이 백업과 비교하십시오.
- **세팅 상태 파일의 모양.** 세팅 상태 파일(`setup_state`)이 심링크·하드링크(링크 수 2 이상)·특수 파일이면 `ops setup --complete`·`--later` 쓰기는 아무것도 쓰지 않고 실패(`E_INTERNAL`)합니다. bootstrap은 실패하지 않고 경고만 냅니다. 그 파일을 일반 파일로 바꾸거나 치우는 것은 사람이 합니다.
- **기록 도구가 받는 에이전트.** 내장 계열이 아닌 에이전트의 자유 표기(`Cursor (GPT-9.1)` 같은 것)는 그 계열을 설정의 `handoff.agents.families`에 더했을 때만 정규화되고, 그 밖에는 미상으로 거부됩니다. 그런 에이전트는 `--agent`에 소문자 정규형 `<도구이름>` 또는 `<도구이름>/<모델>`을 넘겨야 합니다(README의 세션 라벨 규칙). 자유 표기에 내장 계열 이름이나 `gemini`가 들어 있으면 미상이 아니라 그 계열의 라벨로 기록됩니다(`Example Tool (Claude Opus 9.2)`는 `claude/opus-9.2`). 정규형으로 넘긴 이름은 모델 쪽 낱말 때문에 다른 계열이 되지 않습니다(`closed` 허브에서 `families`에 없는 계열의 정규형은 거부됩니다). 정책이 `open`이면 정규형 계열 이름을 모두 받으므로 같은 에이전트를 다른 이름으로 넘기면 라벨이 갈립니다. 정책이 `closed`인 허브에서는 사람이 설정에 계열을 더하기 전까지 다른 에이전트가 세팅 세션의 첫 기록과 closer 기록을 쓰지 못하며, 세팅 스킬은 이 경우 사용자에게 알리고 첫 기록 없이 완료로 넘어갑니다.
- **`state_dir`과 `default_deny`.** 등록부의 `default_deny`가 `state_dir`을 덮지 않아도 `self-check`는 경고하지 않습니다. 예시 등록부(`templates/registry.example.yaml`)는 `state/**`를 덮습니다. `.ops-layout`으로 `state_dir`을 바꾸면 `default_deny`도 같이 바꾸십시오. `init`은 등록부를 새로 만들 때만 배치에 맞춘 `default_deny`를 쓰고, 이미 있는 등록부는 바꾸지 않습니다. 원장·로그·백업·정책 스냅샷 폴더 자체가 허브 인계 폴더나 코어 폴더를 품는 배치에서는 그 폴더가 `init`의 기본 거부에서 빠지므로 손으로 적어야 합니다.

## 실측하지 않은 것

- **플랫폼 Read 거부 규칙이 심링크를 거친 스킬 파일 읽기에 미치는 영향.** 예시 등록부는 코어 폴더를 `default_deny`에 넣지 않습니다. 스킬 링크(`.claude/skills/…`, `.agents/skills/…`)가 `core/skills/…`를 가리키므로, `gen-deny`가 `Read(/<허브>/core/**)` 규칙을 만들면 에이전트가 스킬이 참조하는 파일을 읽지 못할 수 있습니다. 코어 폴더를 거부 영역에 넣은 허브에서 스킬 파일을 읽을 수 있는지 에이전트별로 확인하지 않았습니다.
- **거부 규칙의 문법(Claude Code 2.1.337만 실측).** 생성한 규칙이 읽기 도구를 막고 검색 도구의 결과에서 파일을 빼는 것은 그 버전에서만 쟀습니다(README의 gen-deny 절). 다른 버전과 다른 에이전트가 같은 문법을 받는지는 확인하지 않았습니다.
- **에이전트별 정책·스킬 발견(일부만 실측).** Claude Code 2.1.337과 Codex CLI 0.173.0에서 잰 결과는 README의 "에이전트를 여는 위치"에 있습니다. 재지 않은 것은 다른 버전, 다른 에이전트(사용자 전역 폴더만 읽는 에이전트 포함), Linux입니다. unit이 자체 git 저장소이면 두 에이전트 모두 허브의 스킬 링크를 보지 못했습니다. Claude Code에서는 `ops-harness-hub` 플러그인으로 풀립니다. Codex에서 푸는 방법(전역 링크 `--global`, unit별 링크)은 정하지 않았습니다. `gen-skill-links`는 두 폴더에 링크를 만들 뿐 발견 여부를 보장하지 않습니다.
- bash 3.2 외의 bash로 `bin/ops` 패리티를 실측하지 않았습니다.
- 전체 시험은 macOS와 Linux(Debian 컨테이너)에서 돌렸습니다. 다른 배포판은 확인하지 않았습니다. 플러그인을 실제 Claude Code 세션에서 써 본 것은 macOS뿐입니다.

## 범위 밖으로 둔 것

전역 스킬 링크와 사용자 전역 에이전트 폴더 쓰기, 스케줄 파일 생성과 `launchctl` 호출, 허브 전용 보조 기능, PyYAML 묶음입니다.

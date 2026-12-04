# opener와 ops status의 역할 구분

## 핵심 차이

| 항목 | opener | `ops status` |
|---|---|---|
| 목적 | 현재 세션의 프로젝트 맥락 복원 | 전체 ops 포트폴리오의 주의 신호 탐색 |
| 범위 | 현재 작업 디렉토리 또는 허브 인계 문서 | registry의 전체 unit |
| 근거 | AGENTS, CONTEXT, DECISIONS, 최근 SESSION_LOG | registry와 unit의 실측 git·handoff·CONTEXT/SESSION 신호 |
| 결과 | 목표·완료·다음 할 일·결정·최근 흐름 | dirty·stale·drift·no-context·경고·holding 요약 |
| 다음 행동 | 세션 작업을 시작 | 상세가 필요한 unit을 골라 opener/show로 진입 |

## 호출 원칙

- 본체는 코어의 ops status 명령이다(이 파일이 아니라 opener 스킬 디렉터리의 실제 경로 기준 `../../bin/ops status`). 읽기 전용 CLI 상태판이며 파일이나 스캔 보고서를 수정하지 않는다.
- AI가 ops status 요청을 받으면 이 CLI를 실행한 뒤 원문 전체가 아니라 핵심 신호를 요약한다.
- 현재 CLI 실행을 별도 AI 스킬, TUI, 또는 이미 연결된 외부 알림 자동화라고 표현하지 않는다. `--json` 출력을 다른 도구가 소비하는 것은 별도 연결 작업이다. **자동화·연동의 존재 여부는 현재 설정과 실제 실행 대상을 확인한 뒤에만 말한다.**
- 추천 흐름: ops status로 우선순위를 고른 뒤 해당 unit에서 opener 또는 `../../bin/ops status show <unit>`로 깊게 들어간다.

## 출력 가독성 원칙

- 기본 출력은 좁은 터미널과 메시지 복사를 고려한 compact 그룹형이어야 한다.
- 기본 브리핑에는 전체 unit 표를 넣지 말고 `dirty`, `stale`, `drift`, `no-context`, 경고 수와 주요 unit 이름을 먼저 보여준다.
- 긴 holding은 전부 나열하지 말고 상위 몇 개만 표시하며, 나머지는 `show <unit>`으로 안내한다.
- 전체 unit을 보는 `--all` 조회는 표 형식이 적합하다.
- `show <unit>`은 목표·다음 할 일·최근 세션을 포함한 상세 형식으로 유지한다.
- JSON 출력은 사람이 읽는 기본 형식과 분리하고, 소비자 연동용 계약으로 취급한다.

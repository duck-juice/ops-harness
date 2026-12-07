# 비밀 관리 선택지: Infisical을 이 기기에서 직접 호스팅하기

[English](secrets-infisical.md) | [한국어](secrets-infisical.ko.md)

이 문서는 선택 구성 예시입니다. 하네스는 비밀값을 저장하지 않고, 비밀을 주입하는 명령도 아직 없습니다. 비밀 관리 도구는 쓰는 사람이 고릅니다. 여기서는 그 선택지 하나로, 공개 도구 [Infisical](https://infisical.com)을 같은 기기의 Docker로 띄워 쓰는 방법을 적습니다. `init`은 이것을 띄우지 않습니다. 필요한 사람만 아래 순서를 따릅니다.

구성 파일은 `templates/secrets/infisical/`에 있습니다.

- `compose.yaml`: 서버, PostgreSQL, Redis 세 컨테이너의 정의입니다. 값은 들어 있지 않습니다.
- `env.example`: 환경 파일의 견본입니다. 값은 들어 있지 않습니다.

이 예시는 Apple Silicon Mac의 Docker Desktop에서 `infisical/infisical:v0.167.23`, `postgres:16-alpine`, `redis:7-alpine`, Infisical CLI 0.45.15로 시험했습니다. 무엇을 시험했고 무엇을 시험하지 않았는지는 끝에 적었습니다.

## 먼저 알아 둘 것

**막아 주는 것과 막지 못하는 것.** 비밀을 `.env` 파일로 프로젝트 폴더에 두지 않게 되므로, 에이전트가 파일을 읽거나 검색하거나 커밋하다가 값이 새는 일이 줄어듭니다. 에이전트는 이름으로 일하고, 값은 실행하는 명령에만 들어갑니다. 반면 같은 사용자로 셸을 쓰는 에이전트가 작정하고 꺼내는 것은 막지 못합니다. Docker를 돌리는 사용자는 `docker exec`와 `docker inspect`로 서버의 암호화 키와 DB에 닿을 수 있습니다. 하네스의 읽기 거부도 운영체제 수준의 격리가 아닙니다.

**값의 자리는 허브 폴더 밖입니다.** 암호화 키가 든 환경 파일, DB 백업, 기기 아이덴티티의 자격 증명을 허브 폴더나 git 저장소 안에 두지 마십시오. 새 등록부는 `.env`와 `*.pem` 같은 이름을 기본으로 거부하지만(README의 비밀 관리 절), 그것은 실수로 읽는 일을 줄이는 장치이지 보관 장소가 아닙니다. 이 예시는 DB를 Docker 볼륨에, 환경 파일을 홈 폴더 아래에 둡니다.

**상시 켜 둔 다른 기기가 있으면 서버는 그쪽이 낫습니다.** 같은 구성 파일을 그 기기에서 띄우면 됩니다. 에이전트 쪽에서 달라지는 것은 서버 주소뿐입니다. 다른 기기에서 접속하게 하려면 TLS를 붙인 뒤 포트 설정을 바꾸십시오. 이 예시는 이 기기 안에서만 접속하도록 `127.0.0.1`에 묶여 있습니다.

## 필요한 것

- Docker와 Compose v2(macOS는 Docker Desktop), `openssl`, [Infisical CLI](https://infisical.com/docs/cli/overview).
- 메모리 여유. 시험에서 서버 컨테이너가 0.8~0.9GB, DB가 0.15~0.24GB, Redis가 0.02GB쯤 썼습니다. Docker에 배정한 메모리가 4GB이고 다른 컨테이너가 이미 2GB 넘게 쓰고 있던 기기에서는 Docker의 스왑이 거의 가득 찼습니다. Docker에 1.5GB 이상 여유가 있는지 먼저 보십시오.
- 비어 있는 포트 하나. 기본은 8080이고 환경 파일의 `INFISICAL_PORT`로 바꿉니다.

아래 명령의 `<코어>`는 이 저장소를 받은 폴더입니다.

## 1. 환경 파일 만들기

```bash
mkdir -p ~/.config/ops-infisical && chmod 700 ~/.config/ops-infisical
( umask 077
  {
    printf 'ENCRYPTION_KEY=%s\n' "$(openssl rand -base64 32)"
    printf 'AUTH_SECRET=%s\n' "$(openssl rand -base64 32)"
    printf 'POSTGRES_PASSWORD=%s\n' "$(openssl rand -hex 32)"
    printf 'INFISICAL_PORT=8080\n'
  } > ~/.config/ops-infisical/env )
```

`ENCRYPTION_KEY`는 모든 비밀을 푸는 키입니다. 처음 띄우기 전에 정하고 그 뒤에는 바꾸지 마십시오. 이 키를 잃으면 DB 백업이 있어도 비밀을 복구할 수 없습니다. 이 기기 밖의 안전한 곳에 한 벌 더 보관하십시오. DB 암호를 hex로 만드는 것은 `/`가 들어가면 DB 접속 주소가 깨지기 때문입니다.

## 2. 띄우기

```bash
dc() { docker compose --env-file ~/.config/ops-infisical/env -f <코어>/templates/secrets/infisical/compose.yaml "$@"; }
dc up -d
curl -s http://127.0.0.1:8080/api/status
```

`dc`는 뒤의 명령을 짧게 적으려고 만든 함수입니다. 새 터미널에서는 다시 정의하십시오.

응답에 `"message":"Ok"`가 나오면 떠 있는 것입니다. 시험에서는 15~25초가 걸렸습니다. 환경 파일을 주지 않거나 세 값 가운데 하나라도 비어 있으면 Compose가 띄우기를 거부합니다.

이 구성은 사용 통계 전송과 새 버전 확인을 끕니다(`TELEMETRY_ENABLED`, `DISABLE_UPDATE_CHECK`).

## 3. 관리자 만들기

브라우저로 `http://localhost:8080`을 열어 첫 계정을 만들거나, CLI로 만듭니다.

```bash
infisical bootstrap --domain http://127.0.0.1:8080 --email <관리자 주소> --password <암호> --organization <조직 이름> --output json
```

CLI의 출력에는 관리자 권한의 토큰이 들어 있습니다. 화면에 남기거나 파일로 허브 폴더에 두지 마십시오. 암호를 명령 인자로 주면 셸 기록에 남는다는 점도 감안하십시오. 메일 서버를 설정하지 않았으므로 메일 초대와 메일 인증은 동작하지 않습니다.

## 4. 프로젝트, 비밀, 기기 아이덴티티

웹 화면에서 다음을 만듭니다. 화면의 위치는 [공식 문서](https://infisical.com/docs/documentation/platform/identities/universal-auth)를 따르십시오.

1. 프로젝트 하나. 환경은 기본으로 `dev`, `staging`, `prod`가 생깁니다.
2. 비밀을 발급한 서비스별 폴더(예: `/router`)와 그 안의 비밀.
3. 에이전트가 쓸 기기 아이덴티티(Machine Identity). 인증 방식은 Universal Auth로 하고 Client Secret을 발급합니다.
4. 그 아이덴티티를 프로젝트에 읽기 전용 역할(`viewer`)로 더합니다.

Client ID와 Client Secret은 허브 폴더 밖에 보관합니다(macOS라면 키체인).

## 5. 명령에 비밀 넣기

```bash
export INFISICAL_API_URL=http://127.0.0.1:8080/api
TOKEN=$(infisical login --method=universal-auth --client-id "$CLIENT_ID" --client-secret "$CLIENT_SECRET" \
  --domain http://127.0.0.1:8080 --silent --plain)
[ -n "$TOKEN" ] || { echo '로그인 실패' >&2; exit 1; }
INFISICAL_TOKEN="$TOKEN" infisical run --domain http://127.0.0.1:8080 \
  --projectId <프로젝트 ID> --env prod --path /router -- <실행할 명령>
```

`--path`로 준 폴더의 비밀만 그 명령의 환경 변수로 들어갑니다. 에이전트에게는 값을 묻거나 출력하지 말고 이 형태로 실행하라고 정책에 적어 두십시오.

조심할 점이 셋 있습니다.

- **토큰이 없으면 실패하지 않고 멈춥니다.** `INFISICAL_TOKEN` 없이 `infisical run`을 부르면 브라우저 로그인을 띄우고 기다립니다. 입력을 닫아도 끝나지 않았습니다. 에이전트가 부르는 스크립트는 위처럼 토큰을 먼저 확인하고, 없으면 바로 끝내야 합니다.
- **서버 주소를 환경 변수로도 고정하십시오.** 시험에서 위의 브라우저 로그인은 `--domain`으로 준 주소가 아니라 `INFISICAL_API_URL` 환경 변수에 있던 주소로 향했습니다. 이 변수도 `--domain`도 없으면 CLI의 기본 주소는 Infisical의 클라우드입니다(공식 문서 기준).
- **값을 받은 명령이 그 값을 출력하면 에이전트에게 보입니다.** 이것은 어떤 주입 방식으로도 막지 못합니다.

## 6. 백업과 복원

Docker 볼륨은 Docker를 초기화하거나 볼륨을 지우면 사라집니다. 주기적으로 DB를 덤프해 허브 폴더 밖에 두십시오.

```bash
dc exec -T db pg_dump -U infisical -Fc infisical > ~/Backups/infisical.dump
```

복원은 빈 볼륨에서 DB와 Redis만 먼저 띄우고, 덤프를 넣은 다음, 서버를 띄웁니다.

```bash
dc up -d db redis
dc exec -T db pg_restore -U infisical -d infisical < ~/Backups/infisical.dump
dc up -d
```

시험에서 컨테이너와 볼륨을 모두 지운 뒤 이 순서로 복원했고, 같은 `ENCRYPTION_KEY`로 띄우자 전에 만든 기기 아이덴티티로 로그인해 같은 비밀을 받았습니다. `ENCRYPTION_KEY`만 다른 값으로 바꿔 띄우면 서버가 "configured encryption key … does not decrypt" 오류를 내며 뜨지 않았습니다. 덤프와 키는 한 벌로 보관해야 하고, 서로 다른 곳에 두는 편이 안전합니다.

## 7. 멈추기와 지우기

```bash
# 멈춤(데이터는 남습니다)
dc down
# 데이터까지 지움(되돌릴 수 없습니다)
dc down -v
```

## 8. 버전 올리기

구성 파일은 버전을 고정해 두었습니다. 올릴 때는 먼저 덤프를 받고, `compose.yaml`의 이미지 태그를 바꾼 뒤 다시 띄웁니다. 서버는 뜰 때 DB 구조를 새 버전에 맞게 스스로 바꾸며, 이전 버전으로 되돌리는 길은 올리기 전 덤프를 복원하는 것뿐입니다. 올리기 전에 [공식 업그레이드 안내](https://infisical.com/docs/self-hosting/guides/upgrading-infisical)를 읽으십시오. Infisical은 릴리스가 잦으므로 태그를 `latest`로 두지 마십시오.

## 시험한 것과 시험하지 않은 것

시험한 것:

- 환경 파일이 없거나 값이 비면 Compose가 거부하는 것.
- 띄우기, 상태 확인, CLI로 관리자 만들기.
- API로 프로젝트, 폴더, 비밀, 읽기 전용 기기 아이덴티티를 만든 뒤 CLI로 로그인하고 명령에 비밀을 넣는 것.
- 지정한 폴더의 비밀만 들어오고 다른 폴더의 비밀은 들어오지 않는 것.
- 읽기 전용 아이덴티티로 비밀을 쓰려 하면 403으로 거절되는 것.
- 덤프, 전체 삭제, 복원, 복원 뒤 같은 비밀을 받는 것. 키가 다르면 서버가 뜨지 않는 것.

시험하지 않은 것:

- 웹 화면으로 하는 4번의 절차(시험에서는 같은 일을 API로 했습니다).
- Linux, Docker Desktop이 아닌 런타임, 버전 올리기, 여러 날에 걸친 운영, 재부팅이나 로그아웃 뒤의 자동 기동.
- 이 기기 밖에서의 접속과 TLS.

그 밖에 알아 둘 것:

- 라이선스 키 없이 직접 호스팅하면 감사 로그나 아이덴티티의 접속 IP 제한 같은 기능은 꺼져 있습니다(해당 버전의 공개 소스 기준이며 직접 시험하지 않았습니다). 필요한 기능이 있으면 [공식 문서](https://infisical.com/docs/self-hosting/overview)에서 확인하십시오.
- 이 저장소는 Infisical을 담거나 다시 배포하지 않습니다. 구성 예시만 둡니다. Infisical의 라이선스는 그쪽 저장소를 따릅니다.
- CLI도 사용 통계를 보냅니다. 끄려면 `INFISICAL_DISABLE_TELEMETRY=1`을 둡니다.

# A secret management option: self-hosting Infisical on this machine

[English](secrets-infisical.md) | [한국어](secrets-infisical.ko.md)

This document is an optional example setup. The harness stores no secret values and has no command that injects secrets yet. The secret management tool is your choice. As one option, this describes how to run the open tool [Infisical](https://infisical.com) with Docker on the same machine. `init` does not start it. Follow the steps below only if you need it.

The setup files are in `templates/secrets/infisical/`.

- `compose.yaml`: the definition of the three containers: the server, PostgreSQL and Redis. It holds no values.
- `env.example`: a sample of the environment file. It holds no values.

This example was tested on Docker Desktop on an Apple Silicon Mac with `infisical/infisical:v0.167.23`, `postgres:16-alpine`, `redis:7-alpine` and Infisical CLI 0.45.15. What was tested and what was not is listed at the end.

## Know this first

**What it prevents and what it does not.** Secrets no longer sit in the project folder as `.env` files, so values leak less often while an agent reads, searches or commits files. The agent works with names, and values go only into the command being run. It does not stop an agent that uses a shell as the same user from deliberately taking a value out. The user who runs Docker can reach the server's encryption key and the DB with `docker exec` and `docker inspect`. The harness's read-deny is not isolation at the operating-system level either.

**Values belong outside the hub folder.** Do not keep the environment file that holds the encryption key, DB backups or the machine identity's credentials inside the hub folder or a git repository. A new registry denies names such as `.env` and `*.pem` by default (the secret management section of the README), but that is a guard against reading them by accident, not a place to store them. This example keeps the DB in a Docker volume and the environment file under your home folder.

**If you have another machine that is always on, the server is better there.** Start the same setup files on that machine. The only thing that changes on the agent's side is the server address. To allow connections from other machines, add TLS and then change the port setting. This example is bound to `127.0.0.1` so that it is reachable only from this machine.

## What you need

- Docker and Compose v2 (Docker Desktop on macOS), `openssl` and the [Infisical CLI](https://infisical.com/docs/cli/overview).
- Free memory. In the test the server container used 0.8 to 0.9GB, the DB 0.15 to 0.24GB and Redis about 0.02GB. On a machine with 4GB assigned to Docker where other containers already used more than 2GB, Docker's swap became almost full. Check first that Docker has 1.5GB or more to spare.
- One free port. The default is 8080, and `INFISICAL_PORT` in the environment file changes it.

In the commands below, `<core>` is the folder this repository was cloned into.

## 1. Make the environment file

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

`ENCRYPTION_KEY` is the key that unlocks every secret. Set it before the first start and do not change it afterwards. If you lose this key, the secrets cannot be recovered even with a DB backup. Keep one more copy in a safe place outside this machine. The DB password is made as hex because a `/` in it would break the DB connection address.

## 2. Start it

```bash
dc() { docker compose --env-file ~/.config/ops-infisical/env -f <core>/templates/secrets/infisical/compose.yaml "$@"; }
dc up -d
curl -s http://127.0.0.1:8080/api/status
```

`dc` is a function made to keep the later commands short. Define it again in a new terminal.

When the response contains `"message":"Ok"`, it is up. In the test this took 15 to 25 seconds. Without the environment file, or with any of the three values empty, Compose refuses to start.

This setup turns off sending usage statistics and checking for new versions (`TELEMETRY_ENABLED`, `DISABLE_UPDATE_CHECK`).

## 3. Make the administrator

Open `http://localhost:8080` in a browser and make the first account, or make it with the CLI.

```bash
infisical bootstrap --domain http://127.0.0.1:8080 --email <admin address> --password <password> --organization <organization name> --output json
```

The CLI's output contains a token with administrator rights. Do not leave it on the screen or keep it as a file in the hub folder. Bear in mind too that a password given as a command argument stays in the shell history. No mail server is configured, so email invitations and email verification do not work.

## 4. Project, secrets, machine identity

Make the following in the web UI. For where things are on screen, follow the [official documentation](https://infisical.com/docs/documentation/platform/identities/universal-auth).

1. One project. The environments `dev`, `staging` and `prod` are made by default.
2. A folder per service that issued the secrets (for example `/router`) and the secrets inside it.
3. A Machine Identity for the agent to use. Choose Universal Auth as the authentication method and issue a Client Secret.
4. Add that identity to the project with the read-only role (`viewer`).

Keep the Client ID and Client Secret outside the hub folder (in the Keychain on macOS).

## 5. Put secrets into a command

```bash
export INFISICAL_API_URL=http://127.0.0.1:8080/api
TOKEN=$(infisical login --method=universal-auth --client-id "$CLIENT_ID" --client-secret "$CLIENT_SECRET" \
  --domain http://127.0.0.1:8080 --silent --plain)
[ -n "$TOKEN" ] || { echo 'login failed' >&2; exit 1; }
INFISICAL_TOKEN="$TOKEN" infisical run --domain http://127.0.0.1:8080 \
  --projectId <project ID> --env prod --path /router -- <command to run>
```

Only the secrets of the folder given with `--path` go into that command's environment variables. Write in your policy that the agent must run commands in this form and must not ask for or print values.

There are three things to be careful about.

- **Without a token it hangs instead of failing.** Calling `infisical run` without `INFISICAL_TOKEN` opens a browser login and waits. It did not end even with its input closed. A script that an agent calls has to check the token first, as above, and end at once when there is none.
- **Pin the server address in the environment variable too.** In the test, the browser login above went to the address in the `INFISICAL_API_URL` environment variable, not to the one given with `--domain`. With neither this variable nor `--domain`, the CLI's default address is Infisical's cloud (according to the official documentation).
- **If a command that received a value prints it, the agent sees it.** No way of injecting can prevent this.

## 6. Backup and restore

A Docker volume is gone when Docker is reset or the volume is removed. Dump the DB regularly and keep the dump outside the hub folder.

```bash
dc exec -T db pg_dump -U infisical -Fc infisical > ~/Backups/infisical.dump
```

To restore, start only the DB and Redis on empty volumes, load the dump, and then start the server.

```bash
dc up -d db redis
dc exec -T db pg_restore -U infisical -d infisical < ~/Backups/infisical.dump
dc up -d
```

In the test, all containers and volumes were removed and then restored in this order; started with the same `ENCRYPTION_KEY`, the server accepted a login with the machine identity made earlier and returned the same secrets. Started with only `ENCRYPTION_KEY` changed to another value, the server did not come up and gave the error "configured encryption key … does not decrypt". The dump and the key have to be kept as a matching pair, and it is safer to store the two in different places.

## 7. Stop and remove

```bash
# stop (the data stays)
dc down
# remove the data too (this cannot be undone)
dc down -v
```

## 8. Upgrade

The setup files pin the versions. To upgrade, take a dump first, change the image tag in `compose.yaml` and start again. When it starts, the server changes the DB structure to fit the new version by itself, and the only way back to the earlier version is to restore the dump taken before the upgrade. Read the [official upgrade guide](https://infisical.com/docs/self-hosting/guides/upgrading-infisical) before upgrading. Infisical releases often, so do not leave the tag at `latest`.

## What was tested and what was not

Tested:

- Compose refusing when the environment file is missing or a value is empty.
- Starting, the status check, making the administrator with the CLI.
- Making a project, a folder, secrets and a read-only machine identity through the API, then logging in with the CLI and putting secrets into a command.
- Only the secrets of the given folder coming in, and none from other folders.
- A write of a secret with the read-only identity being refused with 403.
- Dump, full removal, restore, and getting the same secrets after the restore. The server not starting with a different key.

Not tested:

- The procedure of step 4 through the web UI (the test did the same things through the API).
- Linux, runtimes other than Docker Desktop, upgrading, running over several days, automatic start after a reboot or logout.
- Connections from outside this machine, and TLS.

Also worth knowing:

- Self-hosted without a license key, features such as audit logs and restricting an identity's source IPs are off (this is from the public source of that version and was not tested directly). If you need a particular feature, check the [official documentation](https://infisical.com/docs/self-hosting/overview).
- This repository neither contains nor redistributes Infisical. It holds only an example setup. Infisical's license is the one in its own repository.
- The CLI sends usage statistics too. Set `INFISICAL_DISABLE_TELEMETRY=1` to turn that off.

<!-- translated-from: secrets-infisical.ko.md sha256:21677a7d784596d8 -->

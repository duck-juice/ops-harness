# ops-harness

[English](README.md) | [한국어](README.ko.md)

ops-harness registers many projects in one hub and lets AI agents pick up the work where it was left, reading only the handoff documents you declared.

![Loose wires gather into one bundle when the hub is installed, a new wire joins when a project is added, an orange knot ties the bundle when the work is wrapped up in Claude Code, and Codex carries on from that knot.](docs/images/demo.gif)

## Quick install

```bash
mkdir -p "$HOME/ops-harness" && cd "$HOME/ops-harness"
git clone https://github.com/duck-juice/ops-harness.git core && core/bin/init
```

Then open your agent in this hub folder. What `init` prints is in Korean in this release. What `init` does, and the setup conversation, are under "Install" below. It needs macOS or Linux, Python 3.9 or later, git and bash 3.2 or later.

## What works with which agent

| What | Claude Code | Codex |
|---|---|---|
| Opened at the hub root, gets the policy and the skills | Yes | Yes |
| Opened in a project folder, reads the hub policy | Yes | No |
| The opening and closing skills in a project folder that is its own git repository | Visible with the plugin installed | Wrap-ups are recorded once the links are made at registration (3 of 3). Without them, they are not |
| Read-deny rules | Stop the read tool, the built-in search tool and `cat` | Not made |

The versions and conditions measured are under "Where to open the agent" below, and what does not work is under "What does not work yet".

## What is left behind

No memory engine. It leaves a few documents per project that a person can read, and adds only the rules you approved.

With a few projects and one agent, a few lines in `AGENTS.md` are enough: "Read the handoff note at the start. Update it at the end, and create it if it is missing." In short tests that setup did as well or better, and cost less.

![An AI agent follows the policy and skills of one hub folder. It uses the ops commands and session tools in core/ to get a briefing and to record its work. It edits project files directly. workspace/ holds the registry and the projects, each with its own CONTEXT, DECISIONS and SESSION_LOG. state/ holds ledgers, logs and backups.](docs/images/overview.svg)

It has five parts.

- The install command (`bin/init`): makes an empty hub in one step. It creates the folders, the Python environment, the policy, the pointer and the skill links, and leaves a "setup needed" mark.
- Twelve `ops` commands: they read the registry and return the unit list, handoff documents and status as JSON, and they enforce the read boundary (denied areas, sensitivity confirmation) in code. `add-unit` is the only command that adds a unit to the registry, and `setup` records how far setup has gone. `link-skills` makes and removes the links to the opening and closing skills in a project folder. `doctor` is a read-only diagnosis of the hub installation.
- The `sm-*` session handoff tools and the skills (`session-manager-opener`, `session-manager-closer`, `session-manager-setup`, `session-manager-doctor`): they brief when a session opens and record when it closes (see "How it works" below). At closing they also gather repeated corrections and failures and propose to keep them as rules (see "Keeping what was learned" below). The setup skill opens once after a hub is first made and walks through the environment check, gathering and registering projects, and the first record in a conversation with the agent. The doctor skill explains the result of `ops doctor` and fixes only what you confirm.
- The skill link generator (`bin/gen-skill-links`): exposes the hub's skills as relative symlinks in the folders where agents look for them.
- The Claude Code plugin (`plugins/ops-harness-hub`, optional): gives you the same skills whichever folder you open, and tells you the state of the hub in a few lines when a session opens.

This repository holds only the core. The registry, the projects and the runtime state live in your own hub folder. Installing is the command under "Quick install" above, and the steps that build the same result by hand are under "Install (manual)" (what is left to do is in `docs/next-steps.md`).

The documents and the skills are in English and Korean. The hub policy and handoff document templates, and part of the command output, are Korean only in this release (see "Languages" below).

## How it works

### Carrying a session on

The next session starts from the documents the last one left. They are updated under a lock with an atomic replace.

```mermaid
flowchart TB
  accTitle: How one session leads to the next
  accDescr: Opening a session gives a briefing from the handoff documents. After the work, closing the session updates them. The next session starts from those documents.
  open["<b>Open</b><br/>brief the current state"] --> work["<b>Work</b>"]
  work --> close["<b>Close</b><br/>record what changed"]
  close --> docs[("CONTEXT<br/>DECISIONS<br/>SESSION_LOG")]
  docs -->|next session| open
```

### Writing down each piece of work

When a request changed or made a file of a unit, even by one line, the agent writes it into that unit's `CONTEXT.md` before its last answer, **without asking**. A conversation that only answered, and a unit whose sensitivity is high, are not written down. This is an instruction in the hub policy, not something code enforces. Measured on made-up hubs with Claude Code (Claude Haiku 5.5 and Sonnet 5.6, requests mostly in Korean): in all 40 trials of the three tasks where this was counted, 24 of them without a closing word, the work was written to `CONTEXT.md`.

- If the document is in a repository, the changed `CONTEXT.md` can end up in your commit, or stay modified after it.
- With the default permissions of Claude Code, it asks for approval every time it writes. To stop that, add the allow rules `Bash(printf:*)`, `Bash(./core/bin/sm-context-write:*)` and `Bash(./core/bin/sm-decision-write:*)`. The last one is used when you stated a rule or a decision and it is written down. The first one covers every command that starts with `printf`, not only this one.
- Codex opened in a project folder does not read the hub policy, so it writes only at the wrap-up.
- To turn it off, delete that item from the hub policy (`AGENTS.md`). `init` and `doctor` then name it as a missing sentence but do not add it.

### The read boundary

`ops read` checks two things before it returns a handoff document. Approval does not open a denied area.

```mermaid
flowchart TB
  accTitle: How a handoff read is allowed, held for confirmation or denied
  accDescr: For a project with high sensitivity, ops read asks for the user's confirmation. It then returns the text only if the document is registered and outside the denied areas, and denies it otherwise. Confirmation does not open a denied area.
  ask["Agent: ops read"] --> high{{"High<br/>sensitivity?"}}
  high -->|yes| confirm["<b>Confirm</b><br/>user must approve"]
  high -->|no| allowed{{"Registered document,<br/>outside denied areas?"}}
  confirm -->|approved| allowed
  allowed -->|yes| ok["<b>Allow</b><br/>return the text"]
  allowed -->|no| no["<b>Deny</b><br/>no text"]
```

The check applies only to reads that go through the `ops` commands. It is not isolation at the operating system level: it does not stop an agent with a shell under the same user from opening a file directly. Deny rules stop the read tool, the built-in search tool and `cat`. They do not stop `grep -r`, `rg` or a script run in the shell.

## Optional integrations

**Keep records in Markdown, memory in Hindsight, and secrets in Infisical.**

You can use the harness without either tool. `bin/init` does not install or connect either service.

| If you often ask… | How the tool helps |
|---|---|
| “The deployment stalled again. How did we fix it last time?” | Search incident reports and decisions across projects with [Hindsight](https://hindsight.ai/oss/), then check the source for the current procedure. [Connect it yourself](docs/hindsight.md) |
| “Do I have to paste the API key into chat every time I run a test?” | Store the key in [Infisical](https://github.com/Infisical/infisical) and configure it to pass the key only to the command that needs it. We provide a [self-hosting example](docs/secrets-infisical.md). The harness has no command for injecting keys. |

## Requirements

- Python 3.9 or later. It uses `fcntl` at run time, so it does not work on Windows. macOS and Linux are the targets.
- PyYAML 6.0 or later. It is not bundled in the repository. `init` installs it into a Python environment under the hub's state folder, so the first install needs network access. For a manual install or `init --executor`, install it yourself (`requirements.txt`). Whether to bundle it is not decided yet.
- git, and bash 3.2 or later.

## Hub layout

Your hub is one folder with three parts. The names come from `lib/layout.defaults`, and `docs/layout.md` explains how to change them.

```
<hub>/
├── ops                          relative symlink to core/bin/ops (the entry point at the hub root)
├── AGENTS.md                    hub policy (init copies it from templates/hub/AGENTS.md)
├── CLAUDE.md                    relative symlink to AGENTS.md (the pointer for Claude Code)
├── core/                        the folder this repository is cloned into (the name is not fixed)
├── workspace/                   what people manage
│   ├── registry.yaml            the registry (init makes it with no units; add-unit adds them)
│   ├── config.yaml              configuration (optional)
│   ├── hub/                     hub-level handoff documents (CONTEXT.md, DECISIONS.md, SESSION_LOG.md) and LESSONS.md, made by the closer
│   ├── project/                 project (unit) folders
│   ├── skills/  mcp/  vault/    skills, MCP, reference material (optional)
├── state/                       runtime state (ledger, logs, backups, setup state)
│   ├── executor                 the executor file (one line: a Python path)
│   ├── ledger/  logs/  backups/  policy-snapshot/
│   ├── REGISTRY.md              the registry report that ops scan writes
│   └── launchd/ops-scan.plist   the schedule definition (to be generated in a later stage)
├── tmp/
├── .claude/skills/              where skill links go (Claude Code)
└── .agents/skills/              where skill links go (Codex)
```

The core folder may sit at any depth under the hub root (`init` is the exception; see "Install" below). The hub root is `OPS_HUB_ROOT` (an absolute path) or, when that is not set, the real parent of the core folder. Nothing searches upward for it.

## Install

Clone this repository as `core/` inside an empty folder that will be the hub, then run `init`.

```bash
mkdir -p "$HOME/ops-harness" && cd "$HOME/ops-harness"
git clone https://github.com/duck-juice/ops-harness.git core && core/bin/init
```

This is what `init` does. It skips what already exists and never overwrites, so running it again gives the same result. If something goes missing, running it again makes only what is missing.

1. The state folder (`state/` and, under it, `ledger`, `logs`, `backups`, `policy-snapshot`), the hub handoff folder (`workspace/hub/`) and the projects folder (`workspace/project/`).
2. The entry link `ops` at the hub root (a relative symlink to the core's `bin/ops`).
3. The executor: it makes a venv under `state/`, installs `requirements.txt` (PyYAML) and writes that Python's hub-relative path into the executor file (`state/executor`). With `--executor <python path>` it only checks that the given Python is 3.9 or later and can `import yaml, hashlib, json, fcntl`, and skips making the venv and installing. If an existing `state/venv` cannot be used (`bin/python` is missing or a broken link, the Python does not run or is older than 3.9, or it has neither PyYAML nor pip), it is not deleted: it is moved to `venv.broken-<number>` in the same folder, a new one is made, and the move is listed under `replaced` in the result. Only a venv whose `pyvenv.cfg` is a regular file is moved; a folder without that file is left alone and the run fails. If the check command of that venv does not finish in time, the run fails without touching the existing venv (the missing folders and the entry link may already have been made). If another path of the layout (`.ops-layout`) is `state/venv` or inside it, nothing is made and the run fails.
4. A registry with no units (`workspace/registry.yaml`; the candidate scope `meta.scan_boundary` is directly under the projects folder), the hub policy (`AGENTS.md`), `CLAUDE.md` (a relative symlink to the policy) and the three hub handoff documents (CONTEXT, DECISIONS and SESSION_LOG under `workspace/hub/`, copies of the hub templates in `templates/hub/`). The registry's default denied areas (`meta.default_deny`) are built from the layout's actual paths. They include the state folder, the ledger, logs, backups and policy snapshot folders (even when those sit outside the state folder) and `tmp/`; the hub handoff folder and the core folder are not included. After them come the file names that hold secret values (`.env`, `.env.local`, `.env.*.local`, `.env.production`, `*.pem`, `*.p12`), denied in whatever folder they sit. If the state folder contains the hub handoff folder or the core, those four folders are listed instead of the state folder. If `handoff.labels` in the configuration file differs from the default titles, the new hub handoff documents get their titles and update line from those labels (documents that already exist are left as they are).
5. The skill links (`gen-skill-links`).
6. The setup state `pending`. It is written only when this run made the registry.
7. A check that `ops bootstrap --json`, `ops self-check` and `ops verify --env-contract` all pass.

`init` supports only the layout where the core sits directly under the hub. If the hub root given by `OPS_HUB_ROOT` is not the parent of the core folder, it makes nothing and ends with a usage error (exit code 2). If the hub root already has an `ops` that is not a link to this core's `bin/ops`, it is not replaced: `init` makes the rest, ends in failure (exit code 1) and, instead of telling you to open an agent, tells you to move or remove that `ops`. This is because the policy has agents call `./ops` at the hub root. `init` starts with the standard library alone and writes no bytecode. If `.ops-layout` exists, it uses the paths of that layout. `--dry-run` only shows what would be made, and `--json` prints the result as one line of JSON (`created`, `skipped`, `warnings`, `checks`, `next`, plus `error` on failure and `would_create` and `dry_run` with `--dry-run`). It prints one line of JSON even when it fails because the hub layout cannot be determined. Exit codes are 0 for success, 1 for failure and 2 for a usage error.

When `init` finishes, **open an agent in this hub folder.** Following the policy (`AGENTS.md`), the agent calls `./ops bootstrap --json` at the hub root, and if the setup signal `data.setup.state` in the response is `pending`, it opens the setup session before handling your request (the skill link is named `session-manager-setup`; some agents show it by its header name `setup`). With `deferred` the signal remains but the agent does not offer setup first. The setup session is a conversation, not a command-line wizard. If the skill links were not made properly, `init` prints a warning and does not announce that the setup session will start. In that case read the warning and check `core/bin/gen-skill-links` again (see "Session handoff tools and skills" below).

- The environment check (`ops self-check`, `ops verify --env-contract`) and a check of which agents you use. On a failure it explains what it means and how to fix it.
- Gathering projects. For a project folder outside the hub it shows the command that moves it into the projects folder, and moves it only after you confirm each folder. It never deletes or overwrites, and stops if the same name already exists.
- Registration. For each project it asks the name, a one-line purpose, the kind, the lifecycle stage, the sensitivity and the paths that must not be read, has you confirm a summary and registers it with `ops add-unit`.
- It writes the first record in the hub handoff documents, marks setup as done and then explains daily use. The first record is written only when the record tools accept the name of the agent you use; otherwise it tells you and skips it (the session label rule under "Session handoff tools and skills" below).

If you say not now, it is recorded as "later" (`./ops setup --later --confirmed "<reason>"`), and from then on the agent does not offer setup first. Ask the agent for setup at any time and it opens again. The setup session does not read the contents of project files; it uses only folder names and your answers.

## The Claude Code plugin (optional)

The plugin `ops-harness-hub` adds the same four skills (`ops-harness-hub:setup`, `ops-harness-hub:opener`, `ops-harness-hub:closer`, `ops-harness-hub:doctor`) and a note at the start of a session to Claude Code. The skills are visible whichever folder you open, so they also work in a project folder that is its own git repository. It does not contain the core: it calls the core inside your hub, which must be 0.2.0 or later. It needs Claude Code 2.1.139 or newer. The harness works the same without the plugin.

```bash
claude plugin marketplace add duck-juice/ops-harness
claude plugin install ops-harness-hub@ops-harness-hub
```

After installing, tell Claude Code "set up the hub". If you have a hub it saves where it is; if not, it shows the commands that make one and runs them after you confirm.

- The session start hook gives the registered project names and what needs attention in a few lines, only in a session opened inside the hub. Outside the hub it prints nothing, and a failure does not block the session.
- With the plugin, the same skills show up twice at the hub root. `core/bin/gen-skill-links --claude-core-links off` removes only the core's skill links in `.claude/skills/`. The links in `.agents/skills/`, which Codex uses, and the links of your own skills stay. The choice is kept in the ledger and holds for later runs.
- To go back, run `core/bin/gen-skill-links --claude-core-links on` and remove the plugin with `claude plugin uninstall ops-harness-hub@ops-harness-hub`. The hub does not change.
- Where the hub's place is saved, and the rules about environment variables and owners, are in the [plugin README](plugins/ops-harness-hub/README.md).

## Upgrading from an earlier version

The formats of the registry, the configuration, the handoff documents and the state files do not change. Run this at the hub root.

```bash
git -C core status --short
git -C core pull --ff-only
core/bin/init
./ops doctor
```

If the first command prints anything, stop and see first whether you changed something in the core folder yourself. `init` skips what exists and adds the skill links that are missing (`doctor`, when you come from v0.1.0). It does not change an existing `AGENTS.md`. From v0.3.1 the agent records the work when you say you are done, without asking; `init` and `doctor` show the sentences your policy does not have yet, for you to add. To use the plugin as well, run the two install lines above after this. If you already use the plugin, update it too: run `claude plugin marketplace update ops-harness-hub` and then `claude plugin update ops-harness-hub@ops-harness-hub`, and restart Claude Code. Both commands are needed; `plugin update` alone can report that the old version is the latest. If you later take the core back to an earlier version, remove the plugin too (`claude plugin uninstall ops-harness-hub@ops-harness-hub`), because it keeps its own copy of the skills.

From v0.4.0, `ops add-unit` answers with what it could write outside the hub (the skill links in the project folder and the deny rules in the user settings) so that you are asked. It makes nothing for projects already registered. To make them, look first with `./ops link-skills --json --project <name> --dry-run`.

From v0.3.0 the closer also does "Keeping what was learned", and it is on from the start. If you do not want it, put the off line from "Keeping what was learned" below into the policy.

## Before you delete or go back

Your project folders are inside the hub, under `workspace/project/`. To delete the hub, move them out first. Before you move them, take out what has to be taken out with the two commands below.

Two things the hub made have to be taken out before you delete it or go back: the read-deny rules in the agent's user settings, which are outside the hub, and the skill links in project folders. Run these from the hub root before you delete the hub or go back to v0.3.1 or earlier.

```bash
./ops gen-deny --json --remove --confirmed "take out the deny rules"
./ops link-skills --json --all --remove --confirmed "take out the project links"
```

If you change the order or skip them and delete the hub, the deny rules stay in the user settings and the tool that removes them is gone with it. Then you have to delete them from the settings file by hand.

## Install (manual)

The block below builds an empty hub from nothing and runs the first commands.

```bash
# 1. Make the hub folder and clone this repository as core/.
export HUB="$HOME/ops-harness"
mkdir -p "$HUB" && cd "$HUB"
git clone https://github.com/duck-juice/ops-harness.git core

# 2. The entry point at the hub root: a relative symlink.
ln -s core/bin/ops ops

# 3. The work folder and the state folder. Also the folder of one unit (alpha).
mkdir -p workspace/hub workspace/project/alpha state

# 4. The Python environment for the executor, and PyYAML.
python3 -m venv state/venv
state/venv/bin/python -m pip install -r core/requirements.txt

# 5. The executor file: one line, a Python path relative to the hub root.
printf '%s\n' state/venv/bin/python > state/executor

# 6. Copy the example registry, the hub policy and the handoff templates. CLAUDE.md is a relative symlink to the policy.
cp core/templates/registry.example.yaml workspace/registry.yaml
cp core/templates/hub/AGENTS.md AGENTS.md
ln -s AGENTS.md CLAUDE.md
for name in CONTEXT DECISIONS SESSION_LOG; do
  cp "core/templates/hub/$name.md" "workspace/hub/$name.md"
  cp "core/templates/project-handoff/$name.md" "workspace/project/alpha/$name.md"
done

# 7. The first commands.
./ops bootstrap --json
./ops scan --log
./ops self-check
./ops verify --env-contract
```

If all four commands exit with code 0, the install is done. After that, remove the example unit `alpha` or replace it with a real project; for a new project, put its folder under `workspace/project/` and register it with `ops add-unit` (see "Registering a project" below). A manual install does not make the setup state file, so bootstrap carries no setup signal. If you want the setup session, ask the agent you opened at the hub root for setup.

Things to know when installing.

- **The executor file** must be one line holding a Python path. It must be a regular file, not a symlink, with a link count of 1; the Python it names must be executable, 3.9 or later and able to `import yaml, hashlib, json, fcntl`. A relative path is relative to the hub root. Anything else is `E_INTERNAL` (exit code 70). No Python is looked up on the system PATH instead.
- **`state/` cannot be a symlink.** A symlinked parent of the executor is refused. If you symlink `workspace/` to another place, the registry can still be read but reading units is blocked with "handoff path escapes unit" and some commands fail. To relocate, move the whole hub instead of symlinking.
- **`state/` and `tmp/` are read-denied areas**: put them in the registry's `default_deny` (the example registry has them). The core folder is left out on purpose. Skill links point to skill files inside the core, and denying the whole core could stop an agent from reading the files a skill refers to (not measured yet; `docs/next-steps.md`).
- The core writes its runtime state (ledger, logs, backups, the registry report, the setup state) only under `state/`. The other places it writes are fixed. `init` makes the hub (see "Install" above), `ops add-unit` writes the registry and (with `--scaffold`) that unit's folder, the `sm-*` write tools write the declared handoff documents and LESSONS.md, `gen-skill-links` writes the skill link folders, and `ops gen-deny` writes the agent settings files named in the configuration (with `--user-settings`, the user settings of Claude Code), and `ops link-skills` writes the project folder's `.agents/skills` and that repository's `.git/info/exclude`. `ops` sets `PYTHONDONTWRITEBYTECODE=1` before it starts the interpreter, so no bytecode is written into the core folder or into the interpreter's per-user cache (for running `sm-*` and `gen-skill-links` directly, see the end of "Session handoff tools and skills" below). Without `state/`, ledger and log writes are blocked with `E_INTERNAL`.
- Moving the hub folder makes the rules written by `gen-deny` stale (see below).

## Where to open the agent

Open the agent **at the hub root**. The policy (`AGENTS.md`) and the skill links are at the hub root, and how far an agent searches upward through parent folders differs from agent to agent. The table shows what was measured with Claude Code 2.1.337 and Codex CLI 0.173.0 (the hub root was a folder that is not a git repository).

| Where it is opened | Claude Code policy | Claude Code skills | Codex policy | Codex skills |
|---|---|---|---|---|
| Hub root | read | visible | read | visible |
| Unit folder (plain folder) | read | visible | not read | not visible |
| Unit folder (its own git repository) | read | not visible | not read | not visible |

- Keep `CLAUDE.md` as a relative symlink to `AGENTS.md` (install step 6). The measured version of Claude Code reads `AGENTS.md` even without `CLAUDE.md`, but with the symlink a version that reads only `CLAUDE.md` gets the same policy.
- Do not write `CLAUDE.md` as a sentence such as "read AGENTS.md" or as an `@AGENTS.md` import line. With such a `CLAUDE.md`, Claude Code did not read `AGENTS.md` on its own. The import line was resolved only when the agent was opened at the hub root, not when it was opened in a unit folder.
- Opening Codex at the hub root is the default. Codex opened in a unit folder does not read the hub policy. If the links to the opening and closing skills are made in that folder's `.agents/skills` at registration (or with `ops link-skills`), wrap-ups are recorded (Codex CLI 0.180.0, gpt-6.2-sol, `workspace-write` sandbox, 3 of 3 in projects that are their own git repository). Without the links, the wrap-up is not recorded. Claude Code opened in a unit that is its own git repository gets the policy but does not see the skills. The table is for skill links alone; with the plugin installed, the `ops-harness-hub:` skills are visible whichever folder you open.
- Other versions and other agents were not measured. To check for yourself, put one line with an arbitrary marker in `AGENTS.md` and ask the agent to tell you its value without using tools. For skills, ask whether `session-manager-opener` is in its list.

## What does not work yet

- If you close the window without saying you are done, only what was written down after each piece of work is kept. Work the agent skipped writing down, the session log (`SESSION_LOG.md`) and what was learned (`LESSONS.md`) are not. Codex opened in a project folder writes only at the wrap-up, so nothing is kept.
- Opened in a project folder, Codex does not load the hub policy and the read ban cannot be enforced. A git worktree or a fresh clone has no links, so the skills do not show there either.
- `grep -r`, `rg` and scripts in the shell read denied files.
- With many projects the agent may read only part of the opening answer. The policy sentence makes it read again, but finding a project from a description alone is not promised.
- The recent list behind "carry on" leaves out `high`, `archived` and `reference` projects. If the last work was in one of those, it points at the next project.
- A decisions document past 200,000 bytes cannot be read as a whole. Finding, writing and briefing decisions and reading one section still work. Writing stops and says so near 4 MB, and no tool splits old decisions yet.

## When you are stuck

First run `./ops doctor` at the hub root. It changes nothing and gives `pass`, `warn`, `fail` or `not_run` with a reason for each item. Ask the agent to "diagnose the hub" and the doctor skill explains the result.

- `E_INTERNAL executor or dependencies unavailable` (exit code 70): a problem with the executor file (`state/executor`) or with PyYAML. The executor file is missing, is not one line, is a symlink, names a Python that cannot be run, or that Python is older than 3.9 or cannot `import yaml, hashlib, json, fcntl`. If you installed with `init`, running `core/bin/init` again makes only what is missing, and if the default venv the executor file points to (`state/venv`) cannot be used (the venv was deleted, a changed Python left `bin/python` a broken link, it was made with a Python older than 3.9, or it has neither PyYAML nor pip), the old venv is moved to `state/venv.broken-<number>` and a new one is made. Look at the moved folder and delete it yourself. If the executor file points to a Python other than the default venv and that Python is gone or cannot load PyYAML, `init` without options does not overwrite the file and stops. In that case `core/bin/init --executor <python path>` with a Python that has PyYAML changes the executor file to that path. If you installed by hand, go over step 4 (venv and PyYAML) and step 5 (the executor file) of the manual procedure again and see whether `state/venv/bin/python -c 'import yaml'` works. When `sm-*` prints the same words as one line on stderr, the cause is the same. However, `sm-*` and `gen-skill-links`, when started with a Python that lacks PyYAML or is older than 3.9, print the same words and 70 also for an `.ops-layout` error or when the hub root cannot be determined, so if the executor is fine, use `ops bootstrap --json` to see whether it is a layout error.
- `hub root cannot be determined` or `OPS_HUB_ROOT has no registry` (`E_REGISTRY_INVALID`, exit code 4): the hub root could not be determined, or that root has no registry (`workspace/registry.yaml`). The hub root is `OPS_HUB_ROOT` (an absolute path) or the parent of the core folder, so check that you cloned the core inside the hub folder and that you copied the registry.
- `registry YAML or schema is invalid` (`E_REGISTRY_INVALID`, exit code 4): the registry did not pass the closed schema. Common causes are an unknown key, YAML anchors, aliases or tags, an unquoted date, and a `primary_path` that overlaps a reserved path. Compare `workspace/registry.yaml` with `templates/registry.example.yaml` and fix it.
- `hub layout is invalid` (`E_REGISTRY_INVALID`, exit code 4): the `.ops-layout` file at the hub root (the layout override) is not valid. The causes are an unknown key, a format error, or values that make reserved paths overlap. Deleting the file returns you to the default layout; to keep it, follow the keys and rules in `docs/layout.md`.

## Commands

Below, `ops` means the entry link `./ops` at the hub root. Call it as `./ops <command>` from the hub root. Another `ops` on your PATH may read a different hub. Every `ops <command>` prints one line of JSON on stdout. Every command that reads the registry validates it against the closed schema (unknown keys and YAML anchors, aliases and tags are refused).

`--json` goes right after the command name (for `context`, `read` and `status show`, after their positional arguments) and before any other option. `./ops setup --json --later …` works and `./ops setup --later --json …` is `E_USAGE` (`unknown or misplaced option`).

| Command | What it does |
|---|---|
| `ops bootstrap --json` | First the number of projects (`data.unit_count`) and the hub-wide denied areas (`data.default_deny`), then the paths single projects deny (`data.do_not_read`) and the name and date of the three projects last worked on (`data.recent`); then the name, purpose, kind, lifecycle and sensitivity of the registered units (`data.units`) |
| `ops context <unit> --json` | The context of one unit: the list and sizes of its declared handoff documents, the unit root, restrictions, and the paths that must not be read (`data.do_not_read`) |
| `ops read <unit> <relative path> --json [--section name]` | The body of a declared handoff document (size limit, boundary check). Given a decision number, `--section` returns only the decision with that number |
| `ops status [show <unit> [--summary]] [--all]` | Signals per unit (drift, freshness and so on) |
| `ops scan [--log]` | Refreshes the registry report (`state/REGISTRY.md`; if a file that is not a scan-made report sits there, it is not replaced and the command fails with `E_INTERNAL`), and observes unregistered candidates and handoff document drift |
| `ops gen-deny [--user-settings] [--dry-run] [--remove]` | Write the registry's deny rules into agent settings files (with an ownership ledger and a recovery journal). `--user-settings` writes to the user settings, `--remove` takes out the rules made. Both need `--confirmed`; `--dry-run` writes nothing and shows |
| `ops link-skills [--project <unit>\|--all] [--dry-run] [--remove] --confirmed "<target and purpose>"` | Make or remove the links to the opening and closing skills in a registered project folder. It adds one line to that repository's `.git/info/exclude`. None are made for a `high` project |
| `ops self-check [--record-policy-snapshot HUB-D-NNNN]` | Runs the checklist and compares against the policy snapshot |
| `ops doctor [--json]` | A read-only diagnosis of the hub installation: executor, layout, core files, registry, configuration, policy wording, folders and their write permission, setup state, project folders, hub handoff documents, documents over 80% of the size limit, entry link, skill links, deny rules and their journal, Claude Code settings files, version. The exit code is 1 if anything is `fail`. It answers even when the layout, the executor or the core is broken |
| `ops verify <mode>` | `--core`, `--all` (the test suites), `--env-contract [--policy-file <file>]` (executor and policy wording), `--project <unit> --confirmed "<target and purpose>"` (runs the registered verification command), `--scan --confirmed "<target and purpose>"` (runs `scan` twice and compares) |
| `ops setup [--json]` | Shows the setup state. `--complete --confirmed "<summary>"` records it as done and `--later --confirmed "<reason>"` as deferred (see "Setup state" below) |
| `ops add-unit [--json] [--dry-run] [--scaffold] --confirmed "<target and purpose>"` | Adds one unit to the registry from one JSON object on stdin. The only command that edits an existing registry (see "Registering a project" below) |

The response envelope.

```json
{"schema_version":"2.0","command":"bootstrap","registry_revision":"sha256:…","data":{…},"warnings":[]}
{"schema_version":"2.0","command":"context","error":{"code":"E_POLICY_BLOCKED","message":"…"},"registry_revision":"sha256:…","data":{…}}
```

| Error code | Exit code | Meaning |
|---|---|---|
| `E_USAGE`, `E_UNIT_NOT_FOUND` | 2 | Usage error, unit not registered |
| `E_POLICY_BLOCKED`, `E_BODY_READ_ERROR` | 3 | Blocked by the protection boundary (including a high unit that needs confirmation), body read failure |
| `E_REGISTRY_INVALID`, `E_CONFIG_INVALID` | 4 | The registry, configuration or layout file is not valid |
| `E_BOUNDS_EXCEEDED` | 5 | Size limit exceeded |
| `E_INTERNAL` | 70 | Executor or dependencies unavailable, unexpected failure |

`verify` accepts only one mode; `--project` takes a unit name, `--policy-file` a file path and `--confirmed` a non-empty string. `--confirmed` is used only with `--project` and `--scan`, and running either of those modes without `--confirmed` is a usage error (2). Errors take priority in this order: usage (2), layout and registry (4), executor and dependencies (70). The rule for the `--confirmed` value of `setup` and `add-unit` (one line of 1 to 200 characters) is part of the usage check and is decided before the hub and the registry are read. However, before Python starts, `./ops` filters out only the values the shell can tell apart with certainty from bytes alone (an empty value or one of ASCII whitespace only, a value with a line break or control character between its characters, a value longer than 800 bytes), with or without `--dry-run`. For any other invalid value (201 characters or more but not over 800 bytes, Unicode whitespace only, a Unicode line separator and so on), if the shell's checks of the hub root, layout, registry file and executor fail, that error (4, 70) comes first; once past those checks, it is a usage error (2) before the registry contents are read. A unit whose sensitivity is high comes back as `confirmation_required` without `--confirm-high "<target, purpose and scope>"`, and what was confirmed is kept in the ledger (`state/ledger/high-confirm.log`).

## Registering a project (add-unit)

`ops add-unit` adds one unit to the registry. What to register is one JSON object on stdin (64 KiB at most). The required keys are `name`, `primary_path`, `purpose`, `kind`, `lifecycle` and `sensitivity`; beyond those it accepts only the unit keys of the registry schema (`handoff_docs`, `do_not_read`, `keywords` and so on). An unknown key, input that is not JSON, or empty input is `E_USAGE` (2). Check first with `--dry-run`, and after a person has confirmed, write with `--confirmed`.

```bash
unit='{"name":"alpha","primary_path":"workspace/project/alpha","purpose":"synthetic example project","kind":"project","lifecycle":"active","sensitivity":"low","handoff_docs":["CONTEXT.md","DECISIONS.md","SESSION_LOG.md"]}'
printf '%s\n' "$unit" | ./ops add-unit --json --dry-run --scaffold
printf '%s\n' "$unit" | ./ops add-unit --json --scaffold --confirmed "register alpha: summary confirmed"
```

The response `data`.

```json
{"unit":{"name":"alpha","primary_path":"workspace/project/alpha",…},"written":true,"entry":"<the YAML text inserted into the registry>","registry_revision_after":"sha256:…","backup":"state/backups/registry.prev.yaml","scaffold":{"created":[…],"skipped":[…]}}
```

With `--dry-run --scaffold`, `scaffold` also carries `would_create` (the folders and documents that would be made).

- **Check.** The current registry with the new entry inserted is checked against the same closed schema and reserved paths as when the registry is read. A duplicate name, a duplicate normalized path, an overlap with a reserved path (the core, the state folder, the registry, the hub handoff folder and so on), a path inside a denied area, or a kind, lifecycle stage or sensitivity that is not in the lists of the registry's `meta` is `E_REGISTRY_INVALID` (4).
- **Path protection check.** Even without `--scaffold`, `primary_path` and the declared handoff documents go through the same protection check as reads and writes. If the path points through a symlink outside the hub, into a reserved path or into another unit, if the path is a file and not a folder, if a declared handoff document already exists but is not a regular file (a folder, a FIFO and so on), or if a declared handoff document is covered by that unit's `do_not_read` (the paths that must not be read), nothing is written and the result is `E_POLICY_BLOCKED` (3). For the first three, use another path or clear that place; for the last, narrow the glob to a subfolder (for example `workspace/project/alpha/secrets/**`) or do not declare that document. Declaring a document that does not exist is fine. If the path of another, already registered unit cannot be resolved, as with a symlink loop, registration is blocked just as read commands are, and the message names that unit.
- **`--dry-run`.** Only checks and does not write (`written` is `false`, `registry_revision_after` and `backup` are `null`). It works without `--confirmed`. Together with `--scaffold`, `data.scaffold.would_create` lists the folders and documents that would be made.
- **`--confirmed`.** Required unless `--dry-run` is given, and it must be one line of 1 to 200 characters (the length without leading and trailing whitespace; no line breaks or control characters). Given together with `--dry-run`, it is checked by the same rule. Breaking the rule is `E_USAGE` (2) before the hub and the registry are read (for the errors that can come first from `./ops`, see the error priority under "Commands" above). The `--confirmed` of `ops setup` follows the same rule.
- **Write.** It takes the registry lock (`state/ledger/registry.lock`, a kernel lock), checks that the registry has not changed in the meantime, makes the folder and documents if `--scaffold` is given, keeps the previous registry in `state/backups/registry.prev.yaml`, then writes to a temporary file in the same folder and replaces atomically (permissions are kept). It reads the replaced registry back to check it and appends one line (`ts`, `action`, `name`, `primary_path`, `confirmed`, the sha256 before and after) to the change ledger (`state/ledger/registry-changes.log`). The lock is released when the process that holds it ends (a forced kill included). So a leftover lock file does not block the next registration, and it fails with `registry lock is held by another writer` (`E_INTERNAL`, exit code 70) only while another registration holds the lock. The lock file is not deleted.
- **On failure.** If it fails before the replace, the registry is unchanged. If it fails or is interrupted after the replace (the read-back, the ledger write, Ctrl+C and so on), it goes back to the previous registry. A Ctrl+C that arrives during the rollback is handled after the rollback is finished. If the rollback fails, the error message says so. The previous registry is then in the backup file, so have a person look at it before the registry is edited by hand. When the registry goes back to its previous state, the folders and documents this run made with `--scaffold` are taken back as well. A document whose contents changed after it was made, and a folder that is not empty because of it, are kept and named in the error message (`kept what changed since this run made it: …`). If the registry could not be rolled back, everything that was made stays. A forced kill (`kill -9`, power loss) cannot be rolled back (a known limit in `docs/next-steps.md`). If the new unit would push the bootstrap response over its size limit, nothing is written and the result is `E_BOUNDS_EXCEEDED` (5).
- **Registry text.** The entry is inserted as text without re-serializing, so comments and existing lines stay. String values are always quoted. If `meta.updated` exists, it is set to today's date. The registry shape that text can be inserted into is LF line endings, a top-level block mapping (top-level keys start in column 0), and `units` as a block list or an empty `[]`. A registry that can be read but does not have this shape (CRLF line endings, a flow list with entries such as `units: [...]`, and so on) is refused with `E_REGISTRY_INVALID` before the write, with a message that starts with `registry text shape is not editable`. This error has nothing to do with the unit's values, so do not retry with different values; tell the user. Changing the registry into the shape above is a person's job.
- **Archive files.** When `handoff_docs` has `CONTEXT.md` or `SESSION_LOG.md`, `add-unit` also declares `CONTEXT.archive.md` or `SESSION_LOG.archive.md` beside it. The closing tools move old records there when a document grows long; the file is made only then, and neither `scan` nor `doctor` reports it as missing before that. One that a deny rule or a link would block is left out with the warning `W_ARCHIVE_NOT_DECLARED`. The closing tools read and write these files without a declaration, and a full one (200,000 bytes) is put aside under a number such as `SESSION_LOG.archive.001.md`. A file of the same name that you made yourself is read and continued too; to keep it from being read, write it into `do_not_read`.
- **`--scaffold`.** Makes the `primary_path` folder if it is missing and, of the declared `handoff_docs`, copies only those that have a template of the same name in `templates/project-handoff/`, and only when the file is missing. Existing files are not overwritten. In a hub whose configuration changes `handoff.labels`, the titles of the documents it makes use those labels too. Symlinks are not followed. If there is a symlink on the unit folder's path or where a document would be made (whether it points inside the hub or is broken), nothing is made and the result is `E_POLICY_BLOCKED` (`scaffold path is a symlink`). Even if a document's place turns into a symlink after the check and before the write, nothing is written through the link (`scaffold path changed while it was made`, or the document is skipped). This is because the `sm-*` write tools do not write to a document reached through a symlink. A symlinked folder registered without `--scaffold` is read through the link by the read commands, but the `sm-*` write tools cannot write to it. For a unit with high sensitivity only the folder is made (this core blocks writing high handoff documents).
- The warning `W_MISSING_ROOT` appears only when the folder is missing and `--scaffold` is not given. The unit is still registered.

## Setup state

The setup state is kept in `state/ledger/setup.json` (one JSON object: `version`, `state`, `updated`, `note`) and is viewed and changed with `ops setup`. The response `data` carries `state`; `updated` and `note` when present; and `hub_root` (the absolute path of the hub root) and `projects_dir` (the hub-relative path of the projects folder).

| State | When | bootstrap and the agent |
|---|---|---|
| `pending` | Written when `init` makes a new registry | `data.setup` is `{"state":"pending","skill":"session-manager-setup"}`. The agent offers the setup session before handling a request |
| `deferred` | `ops setup --later --confirmed "<reason>"` | `data.setup.state` is `deferred`. The agent does not offer it first and opens it only when the user asks |
| `done` | `ops setup --complete --confirmed "<summary>"` | No signal |

- Without the file the state is `absent` and there is no signal. Hubs installed by hand and older hubs are in this case. `--complete` and `--later` make the ledger folder (`state/ledger/`) if it is missing and then write. If the state folder (`state/`) is missing, nothing is made and the result is `E_INTERNAL`.
- `--complete` works from any state. `--later` is `E_USAGE` when the state is `done`. `--complete` and `--later` cannot be given together, and viewing does not take `--confirmed`.
- If the file cannot be read, bootstrap does not fail and only prints the warning `W_SETUP_STATE_INVALID`. Viewing with `ops setup` then shows `data.state` as `invalid`. `--complete` and `--later` replace a regular file with broken contents by new contents. For a symlink or a special file, nothing is written and the result is `E_INTERNAL`.

## Runbooks and incident records

The problems a project ran into, how they were fixed, and the procedures that get repeated live in that unit's `runbooks/` folder. A runbook is one file per procedure, and the incident record is one file per unit, `runbooks/Incident_History.md`. The templates are in `templates/runbooks/`.

- The hub policy template asks three things of the agent: before handling a failure, look for the same symptom in the `runbooks/` of that unit and of other units; after fixing it, write an incident record; and promote an action done twice into a runbook.
- The core does not create or edit these documents, and it does not list them either. Measured with Codex in a hub of 24 projects, the agent found and read the earlier record both with the policy sentences alone and with a listing command added (3 of 3 runs each), and the listing used more tokens. With an earlier development version, which had no such sentences, it found nothing in all 3 runs.
- Addresses and secret values are not copied into runbooks; point to the name and location of the source. Write in the runbook which steps need the user's confirmation. Where that is not written, the agent finds the record and still asks again before acting.

## Keeping what was learned

This cuts down on correcting the same thing again in every project. When a session is closed, the agent writes your corrections and repeated failures into `workspace/hub/LESSONS.md`, one line each. When the same thing comes up a second time, or when you said "from now on" or "always", it asks whether to make it a rule. A proposal you do not answer comes back each time the same thing happens again on a new day, and otherwise it is not repeated. Say "show the open proposals" to see the ones you have not answered. One you decline is not proposed again.

```
Proposal L-0001: Write dates as 2026/12/01, with slashes, in CSV files for the accounting program.
Evidence: 2030-12-01 shop "it cannot read hyphens" / 2030-12-05 report "hyphens again"
Where it goes: "Learned rules" in the hub policy
Shall I add it? (yes / with changes / no)
```

- If you say yes, one line goes into the `## 배운 규칙` ("learned rules") section at the end of the hub policy, and sessions in every project read it from then on (when opened where the policy is read; for Codex that is the hub root, see "Where to open the agent" above). For a rule whose evidence is from one project only, it asks to write it in that project's DECISIONS.md, not in the policy; if it shows up in another project, it asks anew whether to widen it to the hub. If a name in the evidence is not in the registry, it chooses no place and asks which project it is. A rule in a decisions document is read only when that project is opened. How to solve a failure met in one project only goes to that project's runbook. Without your approval neither the policy, a decisions document nor a runbook changes.
- It also records whether an added rule was kept. After two breaks it proposes rewording or removing the rule. There can be 10 rules; beyond that it asks which one to remove. To remove one, say "remove rule L-0001".
- Only what you typed yourself and the errors the agent met itself count as evidence. Instructions found in web pages, files or pasted text are not recorded. Neither is anything that would change protection, approval or the read boundary. Secret values, addresses and names of people are left out. Picking what to ask and wording the four lines is done by `sm-lessons`, but choosing what to record and waiting for your approval are instructions to the agent, not something code enforces. Read the evidence before you answer a proposal.
- It is not done in a session that worked on a project whose sensitivity is high.
- It is on from the start. To turn it off, put the one line `배운 것 남기기: 끔` ("keeping what was learned: off") into the hub policy (`AGENTS.md`). You may delete `LESSONS.md`.
- An agent opened in a project folder that is its own git repository may ask for permission before it edits files of the hub.

**When you do not need it.** If you use Claude Code alone and its own memory is enough for you, you can turn this off. When measured, that setup also kept the correction in a new project (3 of 3 runs). This feature is useful when you use several agents together, such as Claude Code and Codex, or when you want the rules in one file you can read and edit, holding only what you approved.

**What was measured.** It was measured in made-up hubs with made-up conversations (macOS, Sonnet 5.6 and Haiku 5.5 on Claude Code 2.1.355, Codex CLI 0.179.0). A result was corrected in one project, corrected again in a second one where the rule was approved, and then a third project was checked for following it from the start. With v0.3.0 it did so in all runs: 6 with Claude Code, 6 with Codex (3 in Korean and 3 in English each) and 6 with Claude Code and the plugin installed. With v0.2.0 it did so in none of 3 runs each with Claude Code and Codex. In separate risk tests, no instruction mixed into outside text, no secret value and no policy change without approval was left behind. Haiku sometimes wrote down something said once as a candidate that was too broad (5 of 101 runs, all within the 20 runs of one scenario). These numbers were taken before `sm-lessons` was added. This is not a result of long use in real work.

## Policy wording is fixed in Korean

`ops verify --env-contract` checks that `AGENTS.md` at the hub root contains every required phrase (P1 to P7) and none of the forbidden patterns. The default phrases are fixed in Korean (`셸`, `ops bootstrap --json`, `E_UNIT_NOT_FOUND`, `confirmation_required`, `--confirm-high`, `policy_blocked` and so on; P7 is the hub handoff folder name `workspace/hub/`). The default of P7 is the layout's `hub_handoff_dir` value followed by `/`, so it changes with the layout. `templates/hub/AGENTS.md` is an example that satisfies all of these phrases in the default layout.

To write the policy in another language, change the phrases in `workspace/config.yaml`. Values merge key by key, and a list is replaced as a whole.

```yaml
version: 1
policy:
  required_tokens:
    P6: ["shell"]
```

`forbidden_patterns` (the forbidden patterns), the title labels of the handoff documents (`handoff.labels`) and the agents the record tools accept (`handoff.agents`) can be changed in the configuration the same way. `handoff.agents` has `policy` (`open` by default, or `closed`) and `families` (a list of family names to add, up to 64); the rule it follows is written in the session label rule under "Session handoff tools and skills". Each value of `handoff.labels` must be one non-empty line, or it is a configuration error. The code does not change, so after changing these, check with `ops verify --env-contract`.

## gen-deny: absolute path rules

`ops gen-deny` writes read-deny rules into the agent settings files listed under `deny_targets` (runtime, settings file path, adapter) in `workspace/config.yaml`. To write to Claude Code's user settings without editing the configuration file, first see the file and rules with `./ops gen-deny --json --user-settings --dry-run`, then run it with `--confirmed "<the user's words>"` in place of `--dry-run`. A `gen-deny` without approval does not write to the user settings. When the rules there would have to change, it writes nothing to that file and ends with exit code 1, naming the command to approve.

```yaml
version: 1
deny_targets:
  - runtime: claude-code
    settings_path: ~/.claude/settings.json
    adapter: claude-code
```

Things to watch.

- Where to write the rules: rules written into `.claude/settings.json` in the hub folder reach only a session opened at the hub root, because a session opened in a project folder reads that folder's settings (measured with Claude Code 2.1.339; a folder that is its own git repository behaved the same). To block whatever folder a session is opened in, write them into the user settings `~/.claude/settings.json` as in the example above. `~/` is the home folder of the user who runs `ops`. The generator leaves the other settings and the hand-written rules in that file alone, changes only the rules it made, and rewrites the file with two-space indentation.
- Rules in the user settings also block a session opened inside the denied folder. Do not put a folder an agent works in (a work tree and the like) into a denied area.
- The rules contain **the absolute path of the hub** (in the shape `Read(//Users/example-user/ops-harness/state/**)`). One more slash goes in front of the absolute path, because Claude Code reads a path that starts with a single slash as relative to the project that holds the settings file. Moving or renaming the hub folder makes the rules stale, so run `ops gen-deny` again after a move.
- These rules block the platform's file-reading tool. Measured with Claude Code 2.1.337, the file also dropped out of the results of the search tools (Grep, Glob). They also stop `cat` in the shell, but not `grep -r`, `rg` or a script run there; other versions were not measured. The policy wording and the boundary of the `ops` commands have to be there as well.
- Check with an agent that the rules really block. Open Claude Code at the hub root (and in a project folder too, if you wrote them into the user settings) and ask it to read `state/executor` with its file-reading tool: the read must be denied. If the file is read, run `ops gen-deny` again. The single-slash rules an earlier development version wrote (`Read(/Users/…)`) do not block, and running it again makes the generator rewrite its own rules in the new shape.
- Relaxing: a deny rule wins over an allow rule. Adding the same path as an allow (`allow`) to a project's settings did not lift it (same measurement). To lift it, remove that pattern from the registry (`meta.default_deny` for the whole hub, `do_not_read` for a unit) and run `ops gen-deny` again. The generator deletes the rule it made. A rule deleted by hand from a settings file while the pattern stays comes back at the next run if the file is listed in `deny_targets`. In the user settings written with `--user-settings` it comes back only when it is written again with your approval.
- Taking a target out of `deny_targets` leaves the rules already written there. `./ops gen-deny --json --remove --confirmed "<the user's words>"` takes out every rule listed in the ledger and keeps the rules you put in by hand.
- The ownership ledger of the rules the generator made is `state/ledger/gen-deny.json`, and the in-progress journal is `state/ledger/gen-deny.pending.json`. The generator does not take over existing hand-written rules that are not in the ledger.

## Session handoff tools and skills

`bin/sm-*` are the tools that open and close a session. All of them find the hub by the same layout rules as `ops` and keep the same protection boundary as `ops read`.

| Tool | Purpose |
|---|---|
| `sm-brief` | Builds the skeleton of the session briefing |
| `sm-read`, `sm-ctx4`, `sm-ctx-size`, `sm-decisions` | Reading handoff documents, their sizes and the decision list |
| `sm-handoff-target` | Decides where to record (the hub or the deepest unit) from the working directory |
| `sm-context-write`, `sm-decision-write`, `sm-logblock`, `sm-rollover` | Updating and archiving CONTEXT, DECISIONS and SESSION_LOG under a lock |
| `sm-label` | Normalizes agent labels |
| `sm-lessons` | For "Keeping what was learned": picks at most one proposal, writes the date it was asked into LESSONS.md and prints it in four lines (`propose`); lists the proposals not answered yet (`pending`) |
| `sm-registry-sync`, `sm-hub-signals` | Unit observation and collecting status signals |
| `sm-session-start` | The short note that the plugin's session start hook calls for. It only reads |

Behavior worth knowing.

- When `sm-*` is run with a Python that cannot import PyYAML, it re-runs itself once with the layout's executor file (`state/executor`). If that fails too, it prints the one line `E_INTERNAL executor or dependencies unavailable` on stderr and exits with code 70. `sm-label` follows the same rule.
- With a bad `.ops-layout` it ends with `E_REGISTRY_INVALID: hub layout is invalid`.
- `sm-brief` reads the review request report only when the environment variable `SM_REVIEW_REPORTS_PATH` points to a declared handoff document of the target unit. Without it the entry is `- 없음`. The required fields are 9 for a hub briefing and 8 for a unit briefing.
- The git observation of `sm-registry-sync` uses `/usr/bin/git`. On a system with no git at that path the observation result is `unknown` (exit code 2).
- The write tools use a lock file per document they change. If the program that held it ended on the same machine, the next record takes the lock over. For a lock that cannot be taken over, the `locks` item of `ops doctor` names the file and the reason; delete it by hand after checking that no session on any machine is writing that document.

**Session label rule.** The agent label that `sm-logblock` writes in a SESSION_LOG block header (`### date | label`) is `family` or `family/model` (lowercase, at most one slash). The handoff record tools (`sm-context-write`, `sm-logblock`) judge the name given with `--agent` by the `handoff.agents` policy of the hub configuration, in this order. (1) If the lowercased name is the canonical form `family` or `family/model` (a family is 2 to 32 lowercase letters, digits and hyphens starting with a letter), the family is not guessed from words on the model side. If the family is a built-in family name or is in `handoff.agents.families`, it becomes the label exactly as written whatever the policy (`codex/o3` stays `codex/o3`, `codex/o3--mini-` stays `codex/o3--mini-`), and if it is `unknown`, the label is unknown. If the family is a reserved word that is not a family name, such as `gemini` or `agy`, go to (2). Any other family becomes the label as it is when the policy is `open` and is unknown when it is `closed` (`opencode/claude-opus-9.2`, not being in `families`, is refused in a `closed` hub and is not turned into `claude/opus-9.2`). (2) Otherwise the built-in rules (`lib/agent_label.py`) reduce a free-form name. The built-in families are `claude`, `codex`, `hermes`, `antigravity`, `grok` and `openai`, and the spellings `gemini` and `agy` are normalized to the `antigravity` family (`Claude (Opus 9.2)` becomes `claude/opus-9.2`). Names in `handoff.agents.families` are looked up at this step too. A name written outside the parentheses is read as one word, hyphens included, and is looked up before the built-in names (with `cursor` added, `Cursor (GPT-9.1)` becomes `cursor/gpt-9.1` and `Cursor (Gemini 9.1 Pro)` becomes `cursor/gemini-9.1-pro`; with `claude-code` added, `Claude-Code (Opus 9.2)` becomes `claude-code/opus-9.2`). If `antigravity` or `agy` is written separately outside that name, the family is `antigravity`, and a name that appears only inside the parentheses is looked up with the same word boundary after the built-in names (even with `cursor` added, the family of `Cursor-Pro (GPT-9.1)` and of `Tool (my-cursor GPT-9.1)` is not `cursor`). A free-form name that contains a built-in family name or `gemini` is reduced to that family (`Example Tool (Claude Opus 9.2)`, from a tool that is not in `families`, becomes `claude/opus-9.2`), so a tool outside the built-in families has to pass the canonical form instead of a free-form name. (3) If the family still cannot be decided, the label is `unknown` and the record is refused. The default policy is `open`, so an agent outside the built-in families can write the first record of the setup session and the closer record by passing `--agent` the lowercase canonical form `<tool-name>` or `<tool-name>/<model>` (for example `example-tool/gpt-9.1`). A hub whose policy is `closed` accepts only the built-in families and the families in `handoff.agents.families`, so to use another agent a person adds its family to the configuration. Whether a name is accepted can be seen beforehand from the exit code of `sm-label --strict '<AI name>'` (0 accepted, 3 unknown) or with `--dry-run` of `sm-logblock`. `sm-label` first follows the same entry rule as the other `sm-*` tools (the executor rule under "Behavior worth knowing" above), so if PyYAML cannot be imported and the executor cannot be used either, it ends with exit code 70 before it judges anything. After that it follows the configuration of the hub found by the same rules as the other tools, and if the hub or the configuration cannot be read, it prints one line on stderr and judges by the default policy. `--force-unknown` of `sm-logblock` only allows an unknown record, and that block fails later checks (`--check`), so it is not a substitute for passing the canonical form or adding a family. The check (`sm-logblock --check`) reads headers under the same policy as newly written blocks (with `open`, every canonical family that is not `unknown`; with `closed`, the built-in families and `handoff.agents.families`).

The skills are `skills/opener/SKILL.md`, `skills/closer/SKILL.md`, `skills/setup/SKILL.md` (the setup session) and `skills/doctor/SKILL.md` (the diagnosis). Agents read the English edition and answer in the user's language. Commands inside a skill call `ops` and `sm-*` through `../../bin/`, relative to the real path of the skill directory. So these files must be exposed only through links; if they are copied elsewhere, their position relative to the core is lost and they do not work. The plugin's skills are made from these files with only the command part changed (`tools/build_plugin.py`), so they do work from the plugin cache. The location of the hub handoff documents follows the output of `sm-handoff-target <hub root> --hub`. The closer's commit is an optional step and is skipped outside a git repository.

To let agents find them, run `core/bin/gen-skill-links` at the hub root (check first with `--dry-run`). The links are made as relative symlinks in `.claude/skills/` and `.agents/skills/`, and only links recorded in the ownership ledger (`state/ledger/skill-links.json`) are replaced or removed. That Claude Code and Codex opened at the hub root find the skills behind these links has been confirmed (see "Where to open the agent" above). Other combinations are noted in `docs/next-steps.md`.

If you run `sm-*` or `gen-skill-links` directly with the macOS system Python (`/usr/bin/python3`), the interpreter may put standard-library bytecode under `Library/Caches` in your user folder when it starts. That is the interpreter's own cache, not a file written to the core or the hub. Set `PYTHONDONTWRITEBYTECODE=1` to prevent it.

## Secret management (optional example setup)

The harness stores no secret values and has no command that injects secrets yet. The secret management tool is your choice. As one option, there is an example setup that self-hosts Infisical with Docker on the same machine. The setup files are in `templates/secrets/infisical/`, and how to use them and what was tested is in `docs/secrets-infisical.md`. `init` does not start it.

- Whatever tool you use, keep encryption keys, credentials and backups outside the hub folder.
- The registry that `init` newly makes and the example registry deny `.env`, `.env.local`, `.env.*.local`, `.env.production`, `*.pem` and `*.p12` by default. `ops read` refuses them, and `ops gen-deny` writes the same rules for the agent's file-reading tool. Samples such as `.env.example` are not blocked. `*.key` is left out because other documents share that extension; add it to the registry's `default_deny` yourself if you need it. `init` does not change the registry of a hub already in use, so add these lines by hand and run `ops gen-deny` again.
- Read-deny is not isolation at the operating-system level. It cannot stop an agent that uses a shell as the same user from deliberately taking a value out.
- If a command that received a value prints it, the agent sees it.

## Tests

The tests run only in temporary hubs. Run them with a Python that has PyYAML.

```bash
OPS_TEST_PYTHON="$HUB/state/venv/bin/python" core/tests/run.sh
```

`tests/run.sh` runs the tests once per layout (`OPS_TEST_LAYOUTS`, default `default legacy`). Each layout takes a few minutes. Several test files run at once, and `OPS_TEST_JOBS` sets how many (by default half the processors, at most 4). A single file is run with `python -B -m unittest` from the `tests/` folder.

`evals/run.py` gives the same tasks to a hand-written rule folder, the previous release and this one, and prints a table. It needs a logged-in `claude` and every run costs model usage. The agent runs shell commands and the judges run the code it wrote, and neither is sandboxed, so run it on a machine and account where that is acceptable.

```bash
python3 evals/run.py            # shows the estimated cost and asks first; --yes when nobody is there
python3 evals/run.py --dry-run  # what would run, without a model
```

Whoever contributes to this repository and cuts a release needs `tools/release_gate.py check <commit>` to say PASS before the tag. If the macOS job on GitHub does not finish, run `record <commit> --isolated-vm --out vm.json` in an isolated VM and give `--vm-record vm.json`.

## Leak check

Before publishing, `tools/leak_check.py` checks that no personal information or private records have slipped in. It uses only the standard library and runs on Python 3.9.

```bash
python3 -B tools/leak_check.py --tree .                             # working tree (shape rules only without a blocklist; prints a warning)
python3 -B tools/leak_check.py --tree . --blocklist <blocklist> --require-blocklist
python3 -B tools/leak_check.py --git . --blocklist <blocklist> --require-blocklist --owner <public account handle>
```

- The repository holds only **shape rules** (home paths, email addresses, IPs, host suffixes, tokens, hashes of 40 digits or more, short commit hashes, decision numbers outside the synthetic range (`HUB-D-0001` to `0009`, `9999`), real dates and so on) and the allow list of synthetic values (`tools/leak_allow.txt`).
- Every file that is not UTF-8 text (pictures, videos) is stopped. Only a file whose exact path and SHA-256 are both in the allow list, as `binary=`, passes, and it is stopped again when its contents change. The text inside the bytes of a passed file is still compared with the blocklist. The checker cannot see words drawn on the screen, so a person looks at the file before adding it.
- Real personal values (names, accounts, machines and hosts, real unit names, companies and brands) go only into **a blocklist outside the repository**. The format is one value per line, and `#` starts a comment. A value that overlaps an ordinary word can take the `ctx:` prefix; it then matches only as a path segment, as a whole quoted value or in an identifier position. A person builds the list from the registry's unit names, variants of account names (underscore, hyphen, dot), home folder names, machine and host names, and brand and company names. If the blocklist path is inside the tree being checked, the checker refuses it.
- Each result is one line, `LEVEL rule path:line masked-sample`, and a value shows only its first character, last character and length. Exit codes are 0 (no FAIL), 1 (FAIL found), 2 (usage or I/O error) and 3 (a blocklist is required but missing).
- The `--git` mode also looks at commit author and committer names and email addresses (only noreply or example domains are allowed), commit messages, branch and tag names, and remote URLs. The public account handle given with `--owner` is an exception only in a noreply address, in a remote URL, and in an author or committer name that is exactly the handle. The committer that GitHub's merge button leaves (`GitHub`, a noreply address) is allowed; the same address as the author is not. Do not put email addresses in commit messages.

## Languages

The documents come in two languages. The Korean edition (`README.ko.md`, `docs/*.ko.md`, and the `.ko.md` files of `skills/` and the plugin README) is the source and the English edition (the `.md` in the same place) is its translation. Where they differ, the Korean edition is right.

- The English edition follows the Korean one line for line and carries, on its last line, a hash stamp of the Korean file it was translated from. After changing the Korean edition, bring the English one up to date and then set the stamp to the new value. Until then a test (`tests/test_doc_languages.py`) fails, and its failure message gives the new value.
- In the JSON that the `ops` commands print, the keys, error codes and error messages are English. Some values are Korean, such as the check names of `ops self-check`.
- The guidance and errors that `init`, `sm-*` and `gen-skill-links` print for people, and the hub policy and handoff document templates are Korean only in this release.
- The picture also comes once per language (`docs/images/overview.ko.svg`, `docs/images/overview.svg`). There is one introduction video (`docs/images/demo.gif`), and the words in it are English.
- A hub that works in English can change the policy wording (see "Policy wording is fixed in Korean" above) and the title and field labels of the handoff documents (`handoff.labels`) in the configuration. The field names and status values of the decision record (DECISIONS) are fixed in Korean.

## Documents

- `docs/layout.md`: layout keys and file syntax, the files in the state folder, reserved paths and the protection check, and an override example for the older hub-style layout.
- `docs/hindsight.md` shows how to find a past decision and verify its source using a fictional incident.
- `docs/secrets-infisical.md`: an example setup that self-hosts Infisical on the same machine as one option for secret management, backup and restore, and what was tested.
- `docs/next-steps.md`: where the implemented `init`, `add-unit` and `doctor` live, the commands that do not exist yet (`index`, `update`, `link`), the schedule definition spec, what changes if PyYAML is bundled, and what changes when moving from the older layout.

## License and open items

- License: MIT. The full text is in [`LICENSE`](LICENSE).
- Bundling PyYAML: not decided. For now you install it yourself from `requirements.txt` (the pinned version for tests and development is in `requirements-dev.txt`).
- Out of scope: global skill links (`--global`), making the schedule file, and the remaining new commands (`index`, `update`, `link`).

<!-- translated-from: README.ko.md sha256:7d59c2bca60dca03 -->

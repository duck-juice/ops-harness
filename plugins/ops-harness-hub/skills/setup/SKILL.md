---
name: setup
description: "Use once after a hub is first made, or when the user asks to set up the hub or register a project. A conversation that checks the environment, asks which agents are used, gathers and registers projects, writes the first record and marks setup as done."
---

# session-setup

This is the conversation that turns a hub just made by `init` into one that can really be used. The other side is someone seeing this system for the first time. Explain each term (unit, registry, handoff documents, sensitivity) in one line when it first comes up, and say "project" to the user instead of unit. Do not paste command output (JSON); tell the user what it means.

Answer the user in the user's language. Everything you say to the user, briefings and summaries included, is in the language of the user's latest message, even when the documents and the command output are in another language. Only the text you write into the handoff documents is different: use the labels as the hub configuration gives them (the defaults are Korean) without translating them, and write the body in the language the document already uses.

## Where the programs are

This skill comes from the Claude Code plugin. The programs are in the core of the user's hub, not in the plugin and not on PATH. Every command below goes through the plugin's script `hub-run`, which finds the hub saved for this plugin and runs the program there. Run each command as it is written, with both paths in full: do not put the paths into a shell variable, a function or an alias. Run one command per Bash call instead of joining several; a changed or joined command may be refused or ask the user for permission.

The program runs from the hub root and gets nothing from the shell's environment, so give files as absolute paths. The shell's `OPS_HUB_ROOT` and `SM_REVIEW_REPORTS_PATH` have no effect here: the hub is the one saved for this plugin, and there is no review queue. `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" --versions` prints the plugin's version, the saved hub and the core's version. Exit code 78 means the hub is not set or cannot be used; see the next section.

## Connect the plugin to the hub

Do this first, whenever `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" --versions` prints `hub: not set`, or when the user wants another hub.

1. Ask whether the user already has a hub (a folder with an `ops` link, `AGENTS.md` and the core inside). Do not search the disk for one.
2. If there is a hub, ask for its absolute path.
3. If there is none, ask where to make it (suggest `ops-harness` in the user's home folder), show the two commands below with the absolute path filled in (keep the single quotes; if the path has a quote, `$`, a backtick, a backslash or a control character, stop and ask for another place), say that they download the core from GitHub and make a new hub there, and run them only after confirmation. If the folder already exists and is not empty, stop and ask for another place.

```bash
mkdir -p '<hub root>' && git clone https://github.com/duck-juice/ops-harness.git '<hub root>/core'
'<hub root>/core/bin/init'
```

4. Show the path once more and, after confirmation, save it with `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" --set-hub '<hub root>'`. It is saved in the plugin's own data folder; removing the plugin removes it.
5. The hub also links the core's skills for Claude Code (`session-manager-*`), so a session at the hub root would list every skill twice. Show what `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" gen-skill-links --claude-core-links off --dry-run` would change, explain that Codex and other agents keep their links, and after confirmation run it without `--dry-run`. `--claude-core-links on` brings them back.
6. Go on with "When to open it" below. The hub's own state decides whether the rest of setup is still to be done.

## When to open it

- If `data.setup.state` in the response of `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" ops bootstrap --json` is `pending`, offer this session **before handling the user's request**.
- If `data.setup.state` is `deferred`, do not offer it first. Open it only when the user asks for setup (or to register a project).
- If there is no `data.setup` (setup is done, or the hub was installed by hand), open it only when the user asks. Then do only the steps that are needed. For a user who wants to register one more project, for example, do only steps 3 and 4.
- If the response has the warning `W_SETUP_STATE_INVALID`, the setup state file cannot be read. Tell the user and ask whether to go on with setup. Do not fix the state file by hand (recording done or later makes the setup command write it anew).

## Start

1. Check the current state, `hub_root` and `projects_dir` with `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" ops setup --json`. `data.state` is one of `pending`, `deferred`, `done`, `absent` (no state file) and `invalid` (the state file cannot be read).
2. Say in three or four lines what is going to happen. For example:
   - Check that this hub is installed properly.
   - Gather the projects you have now into the hub's projects folder, settle a name, a purpose and a sensitivity for each, and register them.
   - Leave the first record and explain daily use. I ask first every time something is written or moved.
3. Ask whether to do it now. If the user wants to do it later, record it with `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" ops setup --later --confirmed "<the reason the user gave>"` and go back to the original request. Say in one line that asking "set up the hub" opens it again. If it is already `done`, `--later` is a usage error (`E_USAGE`), so do not use it.

## Steps

### 1. Environment check

Run `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" ops self-check` and `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" ops verify --env-contract`. If both end with exit code 0 and there is no `fail`, just say "no problems in the items checked". Put each warning (`warn`) in plain words, and say whether it stops setup or not.

Explain a failure in plain words, with its cause and how to fix it. If the user wants it, show the fixing command and run it after confirmation.

| What you see | What it means and what to say |
|---|---|
| `E_INTERNAL executor or dependencies unavailable`, or an AT-31 fail | The Python environment the hub uses (the executor) or PyYAML is missing. Running `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" init` again makes only what is missing. If the executor file points to the hub's default Python environment (the venv in the state folder) and that environment has become unusable (neither PyYAML nor pip can be confirmed, or the program is missing or a broken link), `init` does not delete that folder: it moves it to another name in the same folder and makes a new one. The moved folder is listed in the output of `init`, so pass that on to the user. If the check command times out, `init` ends with an error without touching the existing venv, so run it again. Before that it may already have made missing folders and the entry link. If the executor file points to an external Python and that Python is gone or cannot load PyYAML, `init` without options stops instead of overwriting that file. In that case ask the user for the path of a Python that has PyYAML and run `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" init --executor <python path>`, which changes the executor file to that path. Do not delete or edit the executor file by hand |
| AT-32 fail (`missing`) | The hub policy file (`AGENTS.md` at the hub root) lacks a required phrase. Undo what the user changed, or compare it with the core's `templates/hub/AGENTS.md`. Do not edit the policy file without the user's confirmation |
| AT-32 fail (`forbidden`) | The policy file has a forbidden instruction (such as a sentence telling the agent to open the registry or handoff documents directly from the shell). Show the user that line and ask whether to delete it |
| `E_REGISTRY_INVALID` | The hub root was not found, or the registry or the layout file is not valid. Stop setup and pass on the error text as it is. Do not open the registry and fix it yourself |
| A warning about how fresh the hub handoff documents are | It appears on a new hub because there is no record yet. It does not stop setup. Check again after the first record in step 5 |
| The warning `REGISTRY.md revision 불일치` (the revision does not match) | The registry report has not been made yet, or the registry changed after it. It does not stop setup. The scan in step 3 (`/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" ops scan --json`) writes the report anew, and after registration step 6 writes it again |
| The warning `정책 스냅샷 없음` (no policy snapshot) | The reference hash of the policy file has not been recorded yet. It does not stop setup. Recording it (`--record-policy-snapshot`) needs a decision number, so do not do it during setup |
| The warning `설정 파일 없음` (no configuration file) | The hub uses the shared defaults without a configuration file. This is normal on a new hub |
| The warning `메모리 drift 관측` (drift observed) | The registry and the disk differ. During setup this is usually a folder in the projects folder that is not registered yet (a candidate for step 3). It does not stop setup |

### 2. The agents in use and where to open them

1. Ask which agents the user uses (Claude Code, Codex and so on).
2. Say "always open the agent at the hub root (`data.hub_root`)". Opened in a project folder, some agents do not get the hub policy and the skills ("Where to open the agent" in the core README).
3. See whether the skill links are already right with `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" gen-skill-links --dry-run`. If there are 0 changes, leave them. If something would change, show what changes and, after confirmation, run it without `--dry-run`.
4. Claude Code reads the policy through `CLAUDE.md` at the hub root (a link to the policy). Tell the user not to replace `CLAUDE.md` with a sentence like "read AGENTS.md".
5. If the user has an agent other than Claude Code and Codex, say two things. The core has not measured anything beyond these two agents.
   - How to check that it reads the hub policy: the user puts one line with a marker of their choice in `AGENTS.md` and asks the agent to answer with that value without using tools. After checking, the user deletes the line. For the skills, ask the agent whether `session-manager-opener` is in its skill list ("Where to open the agent" in the core README). The agent does not edit the policy file.
   - The `--agent` of a handoff record is passed in the lowercase normal form `<tool-name>` or `<tool-name>/<model>` (step 5). Ask now for the tool name that agent uses, and use it as it is in step 5.

### 3. Gathering projects

1. Ask which projects there are and where each one is. Take only the paths; do not open files in the folders or skim their contents.
2. A folder that is already under the hub's projects folder (`<hub_root>/<projects_dir>`) but not registered is found through the entries (`path`) whose `kind` is `registration` in `data.drift` of the `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" ops scan --json` response. This command only writes the registry report in the state folder anew. It does not change project files and does not pass their contents to the agent (what it observes is in the rules below). The registry made by `init` takes what is directly under the projects folder as the candidate scope (`meta.scan_boundary`). If the response `notes` contain `scan_boundary 없음` (no candidate scope, as on a hub installed by hand), the scan does not look for candidates. In that case show only the list of folder names directly under the projects folder and ask which ones to register. After moving or registering folders in steps 3 and 4, scanning again shows the candidates that are left. Say that a folder the user decides not to register stays a candidate and shows up in checks as the warning `메모리 drift 관측` (drift observed).
3. For a folder outside the hub, show the command that moves it. **For each folder**, say the original place and the new place and run it only after confirmation. The new place is `<hub_root>/<projects_dir>/<folder name>`, and the folder name is the original one by default (it does not have to match the registered name of step 4). Do the four steps below in order, and stop if any of them differs from what is expected. First take the trailing `/` off both paths the user gave. With a trailing `/`, `test -L` and the rename look at the folder a symlink points to instead of the symlink itself (on macOS `os.rename("link/", …)` moves the folder it points to, not the link, and leaves the link broken). `<original place>` and `<new place>` in the commands below are absolute paths with the trailing `/` taken off. A folder name is text that goes into a shell, so look at both paths before making any command. If either one has a single quote, a double quote, `$`, a backtick, a backslash, a newline or another control character, the shell could run part of the name as a command: **put it into no command and stop**. Tell the user that name, and go on after the user has renamed the folder, or skip that project. Do not register a folder with such a name either, even if it is already inside the hub. Put every other path in single quotes as below and do not change them to double quotes.

   1. First check that the original place is a real folder. If it is a symlink or a file, do not move it.

```bash
test -d '<original place>' && test ! -L '<original place>' && echo folder
```

   If `folder` does not come out, do not move it this time and tell the user. Moving a symlink moves the link itself, not the folder it points to, and breaks a relative link. Ask the user where the real folder is, or skip that project.

   2. Check that the original place and the hub are on the same disk. They are on the same disk only if the two numbers are equal.

```bash
stat -c %d '<original place>' 2>/dev/null || stat -f %d '<original place>'
stat -c %d '<hub_root>/<projects_dir>' 2>/dev/null || stat -f %d '<hub_root>/<projects_dir>'
```

   If the numbers differ or either one does not come out, do not move it this time and tell the user. Between different disks `mv` is not a rename; it copies and then deletes the original. Skip that project this time.

   3. Move it by renaming, only when the new place does not exist. Do not use `mv`. When the new place is already a folder, `mv -n` puts the original inside it and still ends in success.

```bash
test ! -e '<new place>' && test ! -L '<new place>' && python3 -c 'import os,sys; os.rename(sys.argv[1], sys.argv[2])' '<original place>' '<new place>'
```

   The rename makes the new place itself the place of the original. If the new place is a non-empty folder or a file, or on another disk, it stops with an error and the original stays as it was. If an empty folder appeared at the new place after the check, the original takes its place and does not go inside it. Nothing is lost in either case. If there is an error, do not do number 4; pass on the error as it is.

   4. After the move, check that the original place is gone and the new place is there. If `moved` does not come out, tell the user what is at the original place and the new place, and ask before trying again.

```bash
test ! -e '<original place>' && test ! -L '<original place>' && test -d '<new place>' && test ! -L '<new place>' && echo moved
```

- Before moving, see whether the same name already exists at the new place. If it does, stop and ask for another name. Do not overwrite or merge. The rename fails if there is a non-empty folder or a file. It takes the place of an empty folder that appeared after the check, but does not go inside it, and nothing is lost.
- Do not delete. Do not copy and then delete the original either. If the move fails, pass on the error as it is and ask before trying again.
- Do not move a folder that is the hub itself, that contains the hub, or that is a reserved path of the hub (the core, the state folder, the hub handoff folder).
- Say beforehand that a move can break other tools that pointed to the folder (an editor's recent list, absolute paths in scripts, running programs). If the user wants to leave it where it is, do not move it. A folder outside the hub cannot be registered, so skip that project this time.

### 4. Registration

For each project, ask the items below **one at a time**. If the user does not know, suggest the default in parentheses.

| Item | Registry key | How to ask |
|---|---|---|
| Name | `name` | The short name to use with the agent. Lowercase letters, digits and hyphens are recommended (default: the folder name) |
| One-line purpose | `purpose` | What this project is, in one sentence. The agent looks at this sentence when it picks a project |
| Kind | `kind` | Usually `project` (a project you work on) or `reference` (reference material). The allowed list is set by `meta.kinds` in the registry |
| Lifecycle stage | `lifecycle` | `active` (being worked on now), `inbox` (just arrived, not sorted yet), `maintenance` (touched now and then), `reference` (for reference only), `archived` (finished), `hazardous` (dangerous if touched wrongly, so handled with care). Default `active` |
| Sensitivity | `sensitivity` | See the explanation below |
| Paths that must not be read | `do_not_read` | Subfolders or files the agent must never read (secret keys, private material). Write them as globs relative to the hub root. For example: `<projects_dir>/alpha/secrets/**`. Leave it out if there are none |

Explain sensitivity like this.

- `low`: it does not matter much if someone else sees it. The agent reads the handoff documents without asking.
- `med`: it would be a problem outside, but the agent may read it in everyday work. For now it is read the same way as `low` and is told apart in lists and reports.
- `high`: private information, money, secrets and the like. Every time the agent reads it, it gets the user's confirmation of what it reads and why. This core does not write handoff records (CONTEXT and so on) for a `high` project.

By default, declare three handoff documents (`handoff_docs`): `CONTEXT.md`, `DECISIONS.md` and `SESSION_LOG.md`. Explain that these are the files the agent reads and writes when a session opens and closes. `add-unit` also declares the archive files beside `CONTEXT.md` and `SESSION_LOG.md` (`CONTEXT.archive.md`, `SESSION_LOG.archive.md`); they are made only when a document grows long and old records move out. If the user says the project already has a file of rules for agents (`AGENTS.md`), declare that too.

Settle the path (`primary_path`) separately from the name.

- For a project that was already under the projects folder (a scan candidate of step 3), `primary_path` is the candidate's `path` as it is and has nothing to do with the registered name. For example, even if the candidate `<projects_dir>/alpha app` is registered under the name `alpha`, the path is `<projects_dir>/alpha app`.
- For a project moved in step 3 it is the place it was moved to (the path of the new place relative to the hub).
- Only a new project that has no folder yet gets a new path. The default is `<projects_dir>/<name>`.

When you have all the answers, show a summary. Then check first with that same JSON. The registration is one JSON object on stdin.

```bash
printf '%s\n' '{"name":"alpha","primary_path":"<projects_dir>/alpha","purpose":"A synthetic example project","kind":"project","lifecycle":"active","sensitivity":"low","handoff_docs":["CONTEXT.md","DECISIONS.md","SESSION_LOG.md"]}' | /bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" ops add-unit --json --dry-run --scaffold
```

Replace `<projects_dir>` with the value in the `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" ops setup --json` response. If a value contains a single quote, pass it with a heredoc in the form `<<'EOF'` instead of `printf`. Put only keys the registry knows into the JSON. An unknown key, empty input or input that is not JSON is `E_USAGE`.

For a new project that has no folder yet, first show what would be made with `--dry-run --scaffold`, and after confirmation register it with `--scaffold`. This is the default way. Tell the user that `--scaffold` makes a new folder when there is none. `data.scaffold.would_create` in the `--dry-run --scaffold` response lists the folders and documents that would be made. If the `primary_path` folder itself is in that list, there is no folder at that path and a new one would be made. If you meant to register a project that already exists, the path is wrong, so check with the user whether making a new folder is intended.

When the check passes, show `data.entry` from the response (the line that goes into the registry) and ask "shall I register it like this?". Only after confirmation, take off `--dry-run`, add `--confirmed` and run it.

```bash
printf '%s\n' '<the same JSON as above>' | /bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" ops add-unit --json --scaffold --confirmed "register alpha: the user confirmed the summary"
```

- `--scaffold` makes the project folder if there is none, and of the declared handoff documents makes only those that have a template and do not exist. It does not overwrite existing files. For a `high` project it makes only the folder. Pass on the result from `data.scaffold.created` and `skipped`.
- If `data.written` in the response is `true`, it is registered. Say that the previous registry is kept at `data.backup`.
- The warning `W_MISSING_ROOT` comes only when there is no folder and no `--scaffold` either, and means it was registered without a folder. Until the folder exists, the tools that write that project's handoff documents refuse with `E_POLICY_BLOCKED`. `add-unit --scaffold` cannot be run again with the same name (`duplicate normalized name`). What to do and what not to do then:
  - What you can do: the user makes the folder at the registered path, or an existing folder is moved to that path with the move of step 3. Leave the registration as it is. Once the folder exists, make a declared handoff document that is missing only with the record tools (`CONTEXT.md` with `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" sm-context-write <absolute path of CONTEXT.md> --agent '<AI name>' --init`). The agent does not make the folder for the user; if a command is needed, it only shows it.
  - What you do not do: do not edit the registry directly. Do not register it again under another name. Do not make handoff documents from the shell.

If an error comes, do not work around it; explain what it means.

| Response | Common causes and what to say |
|---|---|
| `E_REGISTRY_INVALID` (the message starts with `registry text shape is not editable`) | The entry cannot be inserted because of the text shape of the registry file, not because of the unit's values. The editable shape is LF line ends, a block mapping at the top level, and `units` as a block list or an empty `[]`. Do not change values and try again; tell the user. A person fixes the shape of the registry |
| `E_REGISTRY_INVALID` (anything else) | The same name or path already exists, the path overlaps a reserved path (the core, the state folder and so on), the path is in a denied area (if the default deny list covers the project folder, `unit primary path is default denied`), or a kind, lifecycle stage or sensitivity is not in the allowed list. With the user, change the doubtful values one at a time and run `--dry-run` again |
| `E_USAGE` | The shape or a key of the JSON is wrong, a value has a line break, or `--confirmed` is missing or not a single line of 1–200 characters. Fix the command and check again |
| `E_BOUNDS_EXCEEDED` | The input JSON (limit 64 KiB) or the registry goes over a size or count limit, or adding the new project takes the bootstrap response over its limit. Shorten the values. If the number of projects is the cause, tell the user |
| `E_POLICY_BLOCKED` | Even without `--scaffold`, registration needs the path and the declared handoff documents to pass the protection checks. There are three common causes. (1) The path leads outside the hub, into a reserved path or into another project, through a symlink for example. (2) The path is a file, not a folder. In these two cases, do not use that path; settle on another path with the user. (3) A path that must not be read (`do_not_read`) or the registry's default deny list covers the project folder or a declared handoff document. Only the case where the default deny list covers the project folder itself ends with `E_REGISTRY_INVALID` (`unit primary path is default denied`) instead of this row. In the other cases (`do_not_read` covers the folder or a document, or the default deny list covers only documents) the error text is the same, `handoff path is denied`, so the text does not tell them apart. In the same JSON, change only `handoff_docs` to `[]` and run `--dry-run` again (this does not register). If it passes, only a document is blocked. Narrow the glob to a subfolder (for example `<projects_dir>/alpha/secrets/**`), or do not declare that document as handoff. If it is blocked again with the same text, the project folder itself is in the denied range (for example `<projects_dir>/alpha/**`), and leaving documents out does not help. Narrow the glob to a subfolder, or settle on another path with the user |
| `E_INTERNAL` | Tell the cases apart by the error text. `registry lock is held by another writer` means another registration is running now (a leftover lock file alone does not cause it). `registry changed …` means the registry changed in the meantime. If the check after changing the registry fails, the previous registry is put back, and if it could not be put back the message says so. In that case stop setup and tell the user (the previous registry is in the backup file). Anything else is an executor or unexpected failure, so go back to the check in step 1 |

If it failed because the registry changed in the meantime, get the current list again with `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" ops bootstrap --json` and start over from `--dry-run`. For a lock error, try again after a moment. If it repeats, another run that holds the lock is still alive, so do not delete the lock file (`registry.lock` in the ledger of the state folder); tell the user. The same goes when marking done (`/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" ops setup --complete`) or later (`--later`) in step 6 fails with `setup state is being written by another run`.

What the registration response lists under `data.ask` writes outside the hub, so the user decides. For an item without `show_with`, only tell its `why`. For each of the others run its `show_with` command first (prefix `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" `, `--json` before the other options) and tell the user what would be written where; on a yes run it again with `--confirmed "<the user's words>"` in place of `--dry-run`. If the user declines, do not ask again.

- `project-links`: links the opening and closing skills into the project's `.agents/skills` and adds one line to that repository's `.git/info/exclude`. Without these links a wrap-up by an agent opened in that folder (Codex) may leave no record. They are not made for a `high` project.
- `deny-rules`: writes read-deny rules into the agent's user settings. They stop the read tool, the built-in search tool and `cat`, not `grep -r`, `rg` or a script run in the shell. Say too that `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" ops gen-deny --json --remove --confirmed "<the user's words>"` takes them out. A `gen-deny` without approval does not write to the user settings, so after adding a project or a path that must not be read, show it the same way and ask again. Run through the plugin, the tool is not given `CLAUDE_CONFIG_DIR`, so before writing check that the settings file in the preview belongs to the settings folder the user uses.

Use the same `deny-rules` steps when the user only said what must not be read and the path is settled after `add-unit` has run.

### 5. The first record

Leave the result of setup in the hub handoff documents with the same tools as the closer. The place is the path for each file that `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" sm-handoff-target <hub root> --hub` prints.

The record tools judge `--agent` by the agent policy of the hub configuration (`handoff.agents`) (the session label rule in the core README).

- An agent of a built-in family (`claude`, `codex`, `hermes`, `antigravity`, `grok`, `openai`) may pass its usual name as it is. Any other agent passes the lowercase normal form `<tool-name>` or `<tool-name>/<model>` to `--agent` (for example `example-tool/gpt-9.1`). If another tool passes free text such as `Example Tool (Claude Opus 9.2)`, it is wrongly recorded as the family in the parentheses, so always use the normal form. Use the same value in numbers 1 and 2 below.
- Before writing, run the command of number 2 with `--dry-run` and the same body to see whether it is accepted (`/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" sm-logblock <absolute path of SESSION_LOG.md> --agent '<AI name>' --title 'First setup' --dry-run`; the file does not change). If the exit code is 0, go on from number 1. If the error text points to the lowercase normal form, the value you passed is not in that form, so fix it and check again.
- If the exit code is 3 and the error text points to `handoff.agents.families`, this hub has closed its families (`handoff.agents.policy: closed`). Tell the user the facts and ask them to add this family to `handoff.agents.families` in the hub configuration. A person edits the configuration file; the agent does not. Skip the first record and go on to step 6 (marking done). Setup can be completed without the first record. Do not use the record tools' bypass options (`--force-unknown` and the like). A block written that way fails later checks.

1. Pass the intent JSON to `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" sm-context-write <absolute path of CONTEXT.md> --agent '<AI name>'`. Add the registered projects as done and the next steps the user mentioned as next. Replace the goal only when you follow the closer's `expected` rule.

```json
{"append":{"done":["- [x] First setup: registered 2 projects (alpha, beta)"],"next":["- [ ] Continue the work on alpha"]}}
```

2. Pass the session body to `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" sm-logblock <absolute path of SESSION_LOG.md> --agent '<AI name>' --title 'First setup'`. The fields are the same as the closer's (`목표` goal, `완료` done, `미완료` not done, `결정` decisions, `검증` checks, `요약` summary). Under `검증` write the result of the check in step 1, and under `미완료` the skipped projects and why.
3. Check the new block with `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" sm-logblock <absolute path of SESSION_LOG.md> --check --top 1`.

Before writing, show what will be recorded and get confirmation. If an error says the hub handoff documents are missing, do not make them yourself; suggest running `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" init` again (it skips existing files and makes only what is missing).

### 6. Marking done

1. Run `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" ops scan --json` again to write the registry report anew. The registration in step 4 changed the registry, so the report from step 3 is out of date (left as it is, checks keep the warning `REGISTRY.md revision 불일치`, a revision mismatch). It writes only the report in the state folder, so do it without asking. If no project was registered in this setup, you may skip this step.
2. Record that setup is finished with `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" ops setup --complete --confirmed "<one-line summary>"`. The summary is one line of 200 characters or fewer. Put only the number of registered projects and the check result in it, no secret values or document text. After this, bootstrap no longer carries the setup signal.

### 7. Daily use

Explain it in three lines and finish.

1. Open the agent in the hub folder (`data.hub_root`).
2. Say what you want to do. If you name a project, the agent finds that project's records and carries on.
3. When you are done, say "wrap up", and the agent leaves a record for the next session.

## Rules

- Ask only one question at a time. Do not go on to the next question before you have the answer.
- Get confirmation for each write and each move. Do not reuse one confirmation for another project or another action.
- `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" ops scan` may write its report in the state folder without asking (it does not touch project files).
- During setup, do not read the contents of project files. Use only folder names and what the user told you.
- `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" ops scan` does not pass file contents to the agent either. It looks only at folder names, whether the declared handoff documents exist and whether a registered git project has changes. For the changes, git checks the state of the work tree (`git status`) and does not change files. For a `high` project this check runs only when the hub configuration turns it on. If the user asks, explain it just like this.
- Do not open or edit the registry file directly. Register only with `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" ops add-unit`, and see the current list with `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" ops bootstrap --json`.
- When an error response comes, do not work around it. Do not do the same thing through another path or make files by hand; explain what the error means and what the choices are.
- If the user wants to stop partway, say briefly what has been done so far and that opening it again carries on from there. Do not change the state to `done`.

## If it was interrupted

When it is opened again, do not ask everything from the start.

1. Look at the state with `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" ops setup --json`. If it is `done`, setup is finished.
2. Check which projects are already registered in `data.units` of `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" ops bootstrap --json`.
3. Compare the registered projects with the list the user gave, show what is left, and ask where to carry on. Do not move a folder that was already moved or register a project that is already registered.

## Final report

Report briefly: the check result, the folders moved (original place → new place), the registered projects and their sensitivity, the skipped projects and why, where the record was left, and the setup state. Do not write that you did something you did not do.

If the first record was skipped in step 5 because the hub has closed its families, put this in the report: "the first record could not be written; to write handoff records with this agent, its family has to be added to `handoff.agents.families` in the hub configuration (the session label rule in the core README)". Also say that the handoff record at the end of a session (the closer) cannot be written for the same reason.

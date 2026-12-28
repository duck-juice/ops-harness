---
name: doctor
description: "Use when the hub misbehaves or after it was moved or updated. Runs the read-only ops doctor, explains in plain words what is broken, and runs only the fixes the user confirms."
---

# session-doctor

Diagnose the hub installation and settle each fix with the user, one at a time. The user may not know the terms of this system. Do not paste command output (JSON); tell the user what it means.

Answer the user in the user's language. Everything you say to the user, briefings and summaries included, is in the language of the user's latest message, even when the documents and the command output are in another language. Only the text you write into the handoff documents is different: use the labels as the hub configuration gives them (the defaults are Korean) without translating them, and write the body in the language the document already uses.

## Where the programs are

This skill comes from the Claude Code plugin. The programs are in the core of the user's hub, not in the plugin and not on PATH. Every command below goes through the plugin's script `hub-run`, which finds the hub saved for this plugin and runs the program there. Run each command as it is written, with both paths in full: do not put the paths into a shell variable, a function or an alias. Run one command per Bash call instead of joining several; a changed or joined command may be refused or ask the user for permission.

The program runs from the hub root and gets nothing from the shell's environment, so give files as absolute paths. The shell's `OPS_HUB_ROOT` and `SM_REVIEW_REPORTS_PATH` have no effect here: the hub is the one saved for this plugin, and there is no review queue. `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" --versions` prints the plugin's version, the saved hub and the core's version. Exit code 78 means the hub is not set or cannot be used; the next section covers that.

## Check the plugin first

1. Run `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" --versions`. If it prints `hub: not set`, the plugin does not know the hub (a reinstall also clears it): offer the `ops-harness-hub:setup` skill and stop. If it prints that the core cannot be used, pass on the reason in the parentheses.
2. The first two numbers of the plugin's and the core's version should match. If they differ, say which one is older. The core is updated as in "Updating the core" below; the plugin with `claude plugin marketplace update ops-harness-hub` and then `claude plugin update ops-harness-hub@ops-harness-hub`, which the user runs. Neither updates the other.
3. If the skill list shows both `ops-harness-hub:*` and `session-manager-*`, the skills are doubled. Show what `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" gen-skill-links --claude-core-links off --dry-run` would change, and after confirmation run it without `--dry-run`. Other agents keep their links.

## When to open it

- The user asks to check or diagnose the hub.
- A `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" ops` command ended with `E_INTERNAL`, `E_REGISTRY_INVALID` or `E_CONFIG_INVALID` and the cause is unclear.
- The hub was moved or the core was updated.

Do not use it for a question about the current state of a project. That is the job of the opener and `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" ops status`.

## Steps

1. Run `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" ops doctor --json`. This command writes nothing. The exit code is 1 if there is any `fail`, otherwise 0. Exit code 2 with `E_USAGE` means the core is older than 0.2.0 (see "Updating the core" below).
2. For each item in `data.results` of the response, look at `id`, `status` and `reason`. `pass` is fine, `warn` is a problem that does not stop you from using the hub, `fail` is a problem that needs fixing, and `not_run` is an item that could not be checked because of an earlier failure.
3. If every item is `pass`, say "no problems in the items checked" in one line and finish. Do not say that anything not checked is fine. If the user still has a problem, ask for the symptom and the error text. Otherwise explain what each one means and how to fix it, `fail` first and then `warn`. For `not_run`, say that it can be checked again once the item that caused it is fixed.
4. Show the fixing commands **one at a time**, say what changes, and run each only after the user confirms. Do not reuse one confirmation for another command.
5. After a fix, run `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" ops doctor --json` again, check that the item is now `pass`, and report the result as it is.

If `executor`, `layout` or `core` is `fail`, fix that first. The other items can be trusted only when those three are in order.

## What each item means

| `id` | Meaning and how to fix it |
|---|---|
| `executor` | The Python environment the hub uses cannot be used. Running `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" init` again makes only what is missing. If the executor file points to an external Python, ask the user for the path of a Python that has PyYAML and run `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" init --executor <python path>`. Do not edit or delete the executor file by hand |
| `layout` | `.ops-layout` at the hub root is not valid. Pass on the `reason`. A person fixes this file |
| `core` | A tool, module or template of the core is missing, empty or cannot be loaded. The `reason` names the files. Show the changed files with `git -C <core> status --short`, and if the user says the change was not on purpose, show the command `git -C <core> restore -- <file>` for only the files named in the `reason` and run it after confirmation. If it is `fail` although no file was changed, follow "Updating the core" |
| `registry` | The registry is missing or not valid. Pass on the `reason`. A person fixes the registry; the agent neither opens nor edits it. Say that the backups folder may hold a copy the registration tool left before a change |
| `config` | The hub configuration file is not valid. Pass on the `reason`. A person fixes this file |
| `policy` | The hub policy file (`AGENTS.md` at the hub root) lacks a required phrase or has a forbidden instruction. Compare it with the core's `templates/hub/AGENTS.md`, show the lines to fix, and after confirmation fix only those lines. A `warn` means the policy has no line that has the work recorded at the end without asking (a hub upgraded from an earlier version). Show the user the line given in `reason` and ask whether to add it. On a yes, add only that line to the `## 인계 문서` section; on a no, leave the policy as it is. `data.policy_additions`, when present, lists recommended sentences that the shipped policy template has and this hub's policy does not (a notice, whatever the status). For each entry show the `section`, the place `where` and `anchor` name, and `text` word for word, and add as it is only what the user says yes to. When `where` is `replace_item`, do not add: put the whole `text` in place of the item that holds `anchor`. A policy that already says the same in its own words is left alone. Never edit it unasked |
| `state` | If a folder is missing, run `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" init` again. If a symlink or a file sits where a folder should be, ask the user what it is. The agent does not delete it. For a folder that cannot be written, the user fixes its owner and permissions. The agent does not change permissions |
| `setup` | `warn` means the first setup is not finished: offer the setup skill. `fail` means the setup state file cannot be read. Ask the user whether setup was finished, and write it anew with `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" ops setup --complete --confirmed "<one-line summary>"` if it was, or with `--later` if not. Do not edit the file by hand |
| `projects` | The folder of a registered project is not at its place. Ask the user whether it was moved or deleted, or sits on a disk that is not connected. Do not make the folder instead. A person fixes the path in the registry |
| `handoff` | A hub handoff document is missing. Running `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" init` again makes only what is missing. If a symlink or a folder sits at that place, ask the user what it is |
| `doc-size` | A handoff document is over 80% of the size that can be read and written. Tell the user the documents named in `reason`. Say the decisions document first: once it is full no more decisions can be written, and no tool moves its records (a document written past the limit by hand cannot be opened). Do not shorten or delete a document yourself. A decisions document is named once it is over 80% of 4 MiB. Archives are not named |
| `locks` | A lock file that needs a person is still there, so writing that document fails. `reason` names the file and why. After the user confirms that no session on any computer is writing that document, the user decides whether to delete it. The agent does not delete it on its own. A `pass` that names left locks needs nothing: the next record takes them over. The same goes for `gen-deny.lock` |
| `entry` | If the `ops` link at the hub root is missing, `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" init` makes it. If something else is there, `init` does not replace it, so the user moves it and then runs it again. If `CLAUDE.md` does not lead to the policy file, say that Claude Code may not read the hub policy |
| `skill-links` | The skill links differ from the ledger. Show what would change with `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" gen-skill-links --dry-run`, and after confirmation run it without `--dry-run`. If `reason` says a link in a project folder (`link-skills`) is missing, broken or changed, show `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" ops link-skills --json --project <name> --dry-run`, and on a yes make it again with `--confirmed "<the user's words>"` in place of `--dry-run`. What the user changed is not overwritten |
| `deny-journal` | A run that was writing the read-deny rules was interrupted. Running `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" ops gen-deny` again finishes it when each settings file is still as it was before or after the interruption. If a file was changed since, it stops and names the file and what to do; pass that to the user as it is. The agent neither opens nor deletes the journal |
| `deny-rules` | Some project lists paths that must not be read, and the agent's settings hold no deny rules. The core's `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" ops read` refuses those paths; the agent's own file reading tool does not. Show the file, the rules and the way back with `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" ops gen-deny --json --user-settings --dry-run`, and on a yes run it with `--confirmed "<the user's words>"` in place of `--dry-run`. Naming the file under `deny_targets` in the hub configuration and running `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" ops gen-deny` still works. A `warn` that names a `deny_targets` entry that is not supported (Codex and the like) means nothing is blocked there; say so. A person edits the configuration |
| `settings` | A Claude Code settings file at the hub root is not a valid JSON object. Claude Code does not use that file, so the deny rules in it have no effect either. The user fixes it. Do not repeat its contents |
| `version` | The core has no version file. It is older than 0.2.0 or some of its files are missing (see "Updating the core" below) |

## Updating the core

The core does not update itself. If the user wants it, do the following in order. `<core>` is the absolute path of the core folder cloned inside the hub.

1. Check that the output of `git -C <core> status --short` is empty. If it is not, some files were changed, so stop and tell the user.
2. Show `git -C <core> pull --ff-only` and run it after confirmation. If it fails, pass on the error and stop. Do not use a reset or a force option.
3. After confirmation, run `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" init` again. It skips what exists and makes only what is missing. If its `warnings` show a line to add to the policy, ask the user and add it as for the `policy` item.
4. Check with `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" ops doctor --json`.

## Rules

- The diagnosis is read-only. Do not run a command the user has not confirmed.
- Do not edit or delete the registry, the configuration, the layout file, the executor file or files in the state folder by hand.
- Do not read the contents of project files or handoff documents. The diagnosis does not need them.
- Do not make up a cause that is not in `reason`. If you do not know, say so.
- Do not write that something was fixed when it was not fixed or not done.

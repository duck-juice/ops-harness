---
name: closer
description: "Use to wrap up a session before another AI or session takes over. Checks where to write through the core, then updates the handoff documents under a lock per file (re-read, merge, atomic replace), keeping decisions and concurrent work."
---

# session-closer

Leave the results, checks and unfinished work of this conversation in the handoff the hub allows. The scope of work and the ownership limits the user gave come first. Implementing or testing this skill does not mean running the closer for real.

Answer the user in the user's language. Everything you say to the user, briefings and summaries included, is in the language of the user's latest message, even when the documents and the command output are in another language. Only the text you write into the handoff documents is different: use the labels as the hub configuration gives them (the defaults are Korean) without translating them, and write the body in the language the document already uses.

## Where the programs are

This skill comes from the Claude Code plugin. The programs are in the core of the user's hub, not in the plugin and not on PATH. Every command below goes through the plugin's script `hub-run`, which finds the hub saved for this plugin and runs the program there. Run each command as it is written, with both paths in full: do not put the paths into a shell variable, a function or an alias. Run one command per Bash call instead of joining several; a changed or joined command may be refused or ask the user for permission.

The program runs from the hub root and gets nothing from the shell's environment, so give files as absolute paths. The shell's `OPS_HUB_ROOT` and `SM_REVIEW_REPORTS_PATH` have no effect here: the hub is the one saved for this plugin, and there is no review queue. `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" --versions` prints the plugin's version, the saved hub and the core's version. Exit code 78 means the hub is not set or cannot be used; tell the user what the message says, offer the `ops-harness-hub:setup` skill if the hub is not set, and do not look for a hub yourself.

## Settle where to write

First run `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" sm-handoff-target <absolute path of the current working directory>` and use the path it prints for each file. The hub root is the value of `OPS_HUB_ROOT` if it is set, otherwise the parent of the core directory. If the given value is wrong, do not fall back.

- Work on the hub itself goes into the one set of CONTEXT, DECISIONS and SESSION_LOG in the hub handoff folder. The layout decides the place and `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" sm-handoff-target <hub root> --hub` prints it. Do not make new documents with the same names at the hub root.
- For a registered unit, write to the **deepest unit** the resolved path belongs to. Name coordination across units, root policy and registry work as work on the hub itself, and leave one block in the hub.
- Outside the hub, unregistered, default_deny, do_not_read, an escaping path, another owner or a special file is an error with **0 writes**. Do not solve a failure by making new documents in the cwd.
- Reuse the shared `PolicyGuard.resolve_handoff_target/validate_write_path`. Do not make another matcher or registry validator, and do not register anything automatically.
- This v2 **always blocks writing high handoff**. Do not reuse a read/context confirmation as approval to write. State the high target and the action in the SESSION_LOG this session may write, and report the limit that the high unit's own documents could not be written.
- A unit's target documents and archives must be declared in handoff_docs. Even when a new archive is needed, the closing tools do not extend the registry. If it is not declared, leave the original, report the failure and let the owner decide the registered scope.

## Steps and the shared write contract

1. Sort out the goal, what is done, what is not, new agreements and the actual checks of this conversation.
2. Pass the intent for each section to sm-context-write as JSON on stdin. Do not overwrite with a whole snapshot.
3. If there is a new agreement, add a decision in the v2 format with sm-decision-write. max+1 is issued only inside the lock.
4. Pass the session body to sm-logblock on stdin. The helper makes the header, the separators and the hub basis line.
5. Report the format, limit and archiving failures the helpers give, and check the files that were really written with the protected reader.
6. For a registered unit, report the sm-registry-sync observation. Do not edit the registry (registry.yaml) or the scan report (REGISTRY.md).
7. Within the approved scope, review and check only the exact files that are yours. For commits, follow "Registry observation and commits" below.
8. Keep the outputs and the recovery evidence, and clean up only resources that are finished, merged and confirmed to be yours. Do not delete resources that are shared, active, dirty or of unknown ownership.
9. Report the result of the records, the paths, what is unresolved, how far it was checked and whether it was committed.

Every writer makes `.<file name>.lock` with O_EXCL. Its content is one line, `{"pid":…, "host":…, "ts":…}`, and ts is an ISO time with an offset. If it cannot get the lock within lock_timeout_seconds of the hub configuration it fails, and it does not break someone else's lock. A lock left by an abnormal exit is deleted by the user after checking by pid and host that the process has ended. The order is acquire → **re-read from disk** → merge → a unique temporary file in the same directory and fsync → verify again → atomic replace. Do not reuse text read before the wait as the basis for a write.

When an original and its archive are handled together, lock the original first and then the archive. Make the archive durable first, then move the text out of the original. An interruption can leave a duplicate but does not lose the original text, and a retry on the same original is told apart by its source hash mark. Several files are not guaranteed as one atomic transaction.

## Merging CONTEXT, and its format

A new document has the order below. The template, the readers and the writers share the `handoff.labels` setting. For an existing document, warn about label and format violations, but do not normalize the whole file or delete other sections.

```markdown
# CONTEXT

> 마지막 업데이트: YYYY-MM-DD HH:MM | <label>

## 현재 목표
The goal in one sentence

## 다음 할 일
- [ ] Not done yet

## 진행 중 브랜치
- main

## 열린 질문
- [ ] Unresolved

## 완료된 것
- [x] Done

## 마지막 세션 요약
A summary of what was run, checked and left undone
```

`/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" sm-context-write <absolute path of CONTEXT.md> --agent '<AI name>'` takes this intent JSON:

```json
{"append":{"next":["- [ ] A new next step"],"questions":["- [ ] Unresolved ⚠ evidence"]},"complete":["- [ ] The exact existing item"],"goal":"The new goal","expected":{"goal":"The existing goal, confirmed by a protected read"}}
```

append supports next, branches, questions and done. complete and resolve_questions move an exact open item to the done section. Other items and what is under them are kept. Replacing goal or last_session works only when expected matches the text after the lock, and fails if it changed at the same time. A new file is made only by opting in with `--init` on a declared target. Do not create or overwrite AGENTS automatically.

Also leave an unresolved ⚠ in `열린 질문` (open questions). Tell a drift of code facts apart from a conflict with a user decision, and do not change the ruling on a conflict yourself. For a conflict that has stayed over several sessions, keep the date it was first found and the number of times it was carried over, and raise it to the user for a ruling.

## Size and archiving

`/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" sm-ctx-size <exact-unit>` / `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" sm-ctx-size --hub` measures the bytes of the same 4 sections as the opener. Soft is the sum of the 4 sections, hard is the whole file. The values and the log line limit come from **one place, the hub configuration** (or the core's defaults if there is none). Do not hide a configuration error behind a default you chose.

`/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" sm-rollover <absolute path of CONTEXT.md or SESSION_LOG.md>` only shows the plan, and `--apply` does the actual archiving. The context/log writers use the same transformation.

- Over soft **or** hard, only the completed items of `완료된 것` (done), next steps marked done and questions marked resolved move to `CONTEXT.archive.md`. Unfinished and unresolved items and what is under them are kept.
- One line recording the move stays in the original section. If the file is still over the limit after the move, warn, and do not move or summarize unfinished items automatically.
- Over the log line limit, blocks move to `SESSION_LOG.archive.md` word for word, from the oldest by valid date. The latest block and historical blocks that cannot be read stay, with a warning that the limit is exceeded.
- A new archive is named `<base name>.archive.md`. Do not rename, delete or normalize in bulk historical files such as `CONTEXT-archive.md` and `DECISIONS-archive.md`. If you need one, read the explicitly declared path with ops read. There is no fallback to an archive when the default fails.
- Even when the archive already exists, only the exact moved text and an identifying mark are appended after its existing bytes. Do not shorten or rephrase the original text.

## Recording decisions

`/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" sm-decision-write <absolute path of DECISIONS.md>` takes the stdin JSON `title, agreement, decision, rejected, reason`. In agreement, write who actually approved and quote the original words. A new decision goes on top, and every field must be there.

```markdown
## HUB-D-0001 · YYYY-MM-DD · Title

**합의:** The user: "the original words of approval"

**결정:** Adopted

**기각/보류:** None

**이유:** Evidence

**상태:** 유효
```

A new hub ID is HUB-D-NNNN and a unit's is D-NNNN. Historical D headers of the hub are tied 1:1 to their formal citations by the core's shared resolver, and **existing headers, IDs and bodies do not change**. If `.archive.md` and an existing `-archive.md` are there, they are checked together after the declaration and protection checks, and the highest ID+1 is issued. Name any other historical file with `--history <declared relative path>`; an undeclared history fails.

State a partial or full supersession with `supersedes:[{"id":"HUB-D-0001","scope":"the scope it supersedes"}]` / scope=null in the payload. In the same change, **only the one line with the status value** of that existing block becomes `부분 대체됨(→새 ID: 범위)` (partly superseded: new ID and scope) / `대체됨(→새 ID)` (superseded), and every other byte is kept. There is no bulk edit, deletion or automatic archiving of past items. What remains of a partly superseded decision stays for the next opener.

## SESSION_LOG

On the stdin of `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" sm-logblock <absolute path of SESSION_LOG.md> --agent '<AI name>' [--title 'one-line title']`, write the fields below. The date comes first in the header, and a new block goes right under the title of the file.

```markdown
**목표:** The goal this time
**완료:** What was actually done
**미완료:** What is left
**결정:** New decision IDs, or none
**검증:** The actual scope: static / isolated fixture / live run / measured by the user
**요약:** 2–3 sentences
```

The required labels `목표` (goal) and `요약` (summary) follow the configuration. A missing recommended field is a format warning. The helper judges the raw `--agent` text by the agent policy of the hub configuration (`handoff.agents`) and the rules in `lib/agent_label.py`. An agent outside the built-in families (`claude`, `codex`, `hermes`, `antigravity`, `grok`, `openai`) passes the lowercase normal form `<tool-name>` or `<tool-name>/<model>` instead of free text (if free text contains the name of a built-in family, it is recorded as that family). A hub whose policy is `closed` accepts only the built-in families and those in `handoff.agents.families` of the configuration, and a person edits the configuration. You can check the result beforehand with `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" sm-label`. The body may not inject headers or separators, use CRLF or have unknown labels. `--force-unknown` is for bringing in a new family explicitly, and does not turn a checker failure into a success.

`**기준:** registry_revision=sha256:<hex>; policy=sha256:<hex>` in a hub block (the basis line) is made automatically from the current registry revision and the bytes of the hub policy file (AGENTS.md at the hub root). A basis line supplied by the user is refused. Enter the fact of a high read confirmation with `--high-confirmation '[{"unit":"exact-high","purpose":"confirmed purpose","scope":"what was read"}]'`. This only records it and does not widen permission to write.

Check the new block with `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" sm-logblock <absolute path of SESSION_LOG.md> --check --top 1`. Do not fix historical non-standard headers, and tell a failure of the full check apart from the check of the latest block.

## Registry observation and commits

`/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" sm-registry-sync <absolute path inside a registered unit>` uses the strict v2 registry and the shared protection and ownership checks. It observes with `git --no-optional-locks` and GIT_OPTIONAL_LOCKS=0 and does not refresh the index. A git failure or an unclear answer is unknown, not clean/false. It passes on the v2 header and revision on the first line of the scan report and its registration drift as an existing record (not a measurement of now). If the header is missing or the revision differs, say unknown.

Do not run ops scan automatically. `--dry-run` is a compatibility option that leaves out the existing scan report, and `--lock-timeout` has no effect on a read-only observation. A normal observation is 0, an input/policy/observation failure is non-zero, and existing registration drift is 3. A registry with the legacy dirty field is a v2 schema error and is not fixed automatically.

A commit is optional. Only when the record sits inside a git repository, stage in that repository just the exact paths that are yours and keep everything else that is dirty. If the place, such as the hub handoff folder, is not in a git repository, do not commit, and report that. If the user named someone else to commit or merge, follow that and do not commit or stage yourself. A push, live services and configuration changes follow their own scope.

## Final report

Report briefly: where you wrote and which files changed, new decision IDs, the size of the whole context and its 4 sections, how much was archived and the warnings left, the log check, the registry observation or unknown, historical archives and other dirty files you kept, what was actually checked and what was not, and the commit and cleanup result. Do not present a failure as clean, done or checked in live use.

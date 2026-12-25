---
name: opener
description: "Use at the start of a project session. Loads only the handoff the hub allows (bootstrap, then exact context, then ops read) and briefs the user on the current state."
---

# session-opener

Check the root policy and the routing projection first, then restore the current state of the confirmed target in a short briefing.

Answer the user in the user's language. Everything you say to the user, briefings and summaries included, is in the language of the user's latest message, even when the documents and the command output are in another language. Only the text you write into the handoff documents is different: use the labels as the hub configuration gives them (the defaults are Korean) without translating them, and write the body in the language the document already uses.

## Where the programs are

This skill comes from the Claude Code plugin. The programs are in the core of the user's hub, not in the plugin and not on PATH. Every command below goes through the plugin's script `hub-run`, which finds the hub saved for this plugin and runs the program there. Run each command as it is written, with both paths in full: do not put the paths into a shell variable, a function or an alias. Run one command per Bash call instead of joining several; a changed or joined command may be refused or ask the user for permission.

The program runs from the hub root and gets nothing from the shell's environment, so give files as absolute paths. The shell's `OPS_HUB_ROOT` and `SM_REVIEW_REPORTS_PATH` have no effect here: the hub is the one saved for this plugin, and there is no review queue. `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" --versions` prints the plugin's version, the saved hub and the core's version. Exit code 78 means the hub is not set or cannot be used; tell the user what the message says, offer the `ops-harness-hub:setup` skill if the hub is not set, and do not look for a hub yourself.

## Steps

1. **The fixed first layer is only `AGENTS.md` at the hub root and `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" ops bootstrap --json`.** The bootstrap projection has name, purpose, kind, lifecycle and sensitivity, plus applied_sensitivity and keywords when needed. Use the count in the response; do not fix a number. If `data.setup.state` in the response is `pending`, the setup session comes before the briefing (the `ops-harness-hub:setup` skill). Offer setup; if the user wants to do it later, record that as the setup skill says and go on with these steps. If it is `deferred`, do not offer it first.
2. **Only when the exact unit is confirmed**, run `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" ops context <exact-unit> --json`. When the user wants to go on with earlier work and names no project, the first entry of `data.recent` in the bootstrap response is the confirmed unit: do not ask which one, and after the briefing go on with its first open next step instead of ending with a question. If that list is empty, ask. For a weak match or several candidates, show only name and purpose of 2–3 of them and wait for a choice. Do not look for the candidates' documents, READMEs or paths.
3. **Use document bodies only from the content of a successful ops read.** The context manifest is not permission to read. Get just the 4 CONTEXT sections with `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" sm-ctx4 <exact-unit>`.
4. With `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" sm-decisions <exact-unit>`, check the decisions in force, what remains of partly superseded ones, and the ⚠ marks. Print only the latest blocks with `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" sm-read <exact-unit> --path SESSION_LOG.md --top 3`.
5. Only in a session about the hub itself, total the numbers in v2 `data.units[].signals` with `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" sm-hub-signals`.
6. In a session about the hub itself, check the existing registry scan record. Do not run a scan.
7. Read the review queue only when `SM_REVIEW_REPORTS_PATH` points to a declared handoff file of the target unit, and show only unreviewed items. If it is not set, the field for reports awaiting review is "none".
8. Make the skeleton with `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" sm-brief <exact-unit>`, or `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" sm-brief --hub` for work on the hub itself, and fill in only the places left for judgment. The skeleton comes out in Korean. If the user's latest message is in another language, put the headings and the content into that language in your answer: an English request gets an English briefing.

Each helper calls bootstrap once in its own process and then does exact context → ops read. Calling several helpers together repeats the check in each process. Do not reuse a failed response or a context result as cached permission to read.

## Checking responses, and failures

`lib/harness_bridge.py` checks that stdout is one line of JSON, schema major version 2, the command, the exit code, whether there is an error, the registry_revision and the identity of the response. It also fails if the revision changes within one run. After a failure there is no direct registry lookup, no guessing of paths, no direct reading and no fallback to an undeclared archive.

| Response | What to do |
|---|---|
| bootstrap fails, or a wrong schema/command/exit | Stop that load and report the actual error. Do not carry on by reading the registry file directly |
| E_UNIT_NOT_FOUND | No bodies. Use only name and purpose from the projection you already have as choices |
| context available | Check that the declared files exist and their over_limit, then let ops read verify again |
| context none | Nothing is declared. No automatic template, registration or guessing of files |
| context missing_root | No bodies, and no guessing of the root path |
| over_limit / read failure or replacement detected | Fails without printing the body. Do not read the first part directly either. For a `DECISIONS.md` over the limit, list the decisions with `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" sm-decisions <exact-unit>` and read one with `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" sm-read <exact-unit> --path DECISIONS.md --section D-0001` |
| E_CONFIG_INVALID | Say that the helper that uses the configuration failed. A successful bootstrap does not mean its consumers succeeded |
| E_INTERNAL executor or dependencies unavailable | The hub executor or PyYAML cannot be used. Report that the executor file and the dependencies need fixing, and do not get around it by reading directly |

Use `data.unit_root` only as the place to go to; do not open the manifest directly. Pass on the restrictions, instructions and do_not_read of a successful context. Even instructions=external does not weaken the hub's safety floor or do_not_read. If the unit declares AGENTS, check its rules with `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" sm-read <unit> --path AGENTS.md`; if not, use the declared README, then the purpose, in that order.

## Confirmation for high

Use each helper's `--confirm-high '<target and action>'` only within what the user confirmed **in this conversation: the target unit and the act of reading it**. The reason is 1–200 code points; put no document text or secret values in it. It passes only the applied level high. It does not pass do_not_read, default_deny, another unit's ownership or a path that escapes.

The core writes a confirmation ledger entry for every context/read, and opens no body if the ledger fails. sm-brief shows that the target, purpose and scope need to be recorded. Hand the fact of the confirmation to the closer's `--high-confirmation` so that it is also in **the SESSION_LOG this session may write**. This v2 blocks writing high handoff. If a high unit's own SESSION_LOG needs a record, do not write that it succeeded; report this limit. Do not reuse the read confirmation ledger as approval to write.

## Work on the hub itself

The hub itself is not a unit of bootstrap/context. **Work that is really on the hub itself** uses `--hub`: the one set of CONTEXT, DECISIONS and SESSION_LOG in the hub handoff folder. The layout decides that folder; its actual place is the path that `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" sm-handoff-target <hub root> --hub` prints. Even if documents with the same names sit at the hub root, do not use them as the hub handoff documents, and do not let them stand in for a registered unit's handoff.

`--hub` cannot be used together with a unit or --confirm-high. It is an exception that reads only the hub handoff documents through the shared regular-file reader, not a way to get around a unit failure through the hub. `/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}" sm-brief --hub` compares the basis line of the latest session with the current registry_revision and the byte hash of the hub policy file (AGENTS.md at the hub root) and shows match, mismatch (a warning) or none (information). This comparison does not run ops self-check.

## The 4 CONTEXT sections and the minimum load

sm-ctx4, sm-brief and sm-ctx-size use the same `lib/context_sections.py` and the `handoff.labels` of the hub configuration. They read only the **first `## ` section** that contains each label, up to the next H2, including what is under its H3 headings.

- The four default sections are `현재 목표` (current goal), `다음 할 일` (next steps), `진행 중 브랜치` (branches in progress) and `열린 질문` (open questions). The older variant `미해결` (unresolved) is accepted as `열린 질문`.
- Only for a historical file without `열린 질문`, the ⚠ lines of the first `마지막 세션 요약` (last session summary) are added, so that conflicts stay visible.
- If a section is missing, report a format error and stop. There is no fallback to reading the first part directly.
- soft is the sum of the 4 sections, hard is the whole file in bytes. The values come from one place, the hub configuration, and going over gives a warning.
- `완료된 것` (done), `마지막 세션 요약` and the archive are not part of the default CONTEXT briefing. If you need them as evidence later, call ops read explicitly on the declared path.

Right before starting work, check the recent Git history of the area you will touch, so that you do not propose something already done. For Git observations use `git --no-optional-locks`. Do not put long JSON or whole documents into the conversation, and do not make a separate state cache or index.

## DECISIONS and SESSION_LOG

sm-decisions summarizes the items that are `유효` (in force, also with a note after it), writes on its last line how many it left out, and keeps the scope text of partly superseded items as it is. Leave fully superseded items out of the summary of main decisions, and show items with ⚠ separately as conflicts to check. Check a block you need only in the content you got from ops read.

The 1:1 lookup between HUB-D citations and historical D headers of the hub reuses the core's `harness_decisions.parse/canonical`. A unit's decisions keep that unit's own D numbering. Do not rewrite past headers, IDs or bodies into a normalized form. `--archive` is a request for **an explicitly declared `DECISIONS.archive.md`**, not a fallback for a failure of the main file.

Brief only the latest 2–3 blocks of SESSION_LOG. Use the `요약` (summary) label if there is one, otherwise the `목표` (goal) label. Summarize a historical block that has neither only as far as you can verify, and do not change the original.

### Step 6 — the registry scan record

The scan report that ops scan left (`REGISTRY.md`; the layout decides where) is a snapshot of an earlier observation. Read the revision/header on its v2 first line and the registration format under `## Drift`. If it differs from the current registry revision or the format is unclear, report unknown. Keep the existing record apart from what you measure now, and do not claim from this record alone that a scheduled run is set up or actually running.

The opener does not run a scan. Do not run ops scan or the skill link generator on your own. It is also forbidden to mix up root handoff and unit handoff, or to find candidate paths in the scan report and open bodies from them.

## The review queue and the briefing

Show at most 5 `[ ]` items of the review queue, and do not complete or delete them before the user confirms. Tell a failure to read the queue apart from an empty queue. The review queue file is not kept inside the core. There are 8 required fields: unresolved conflicts, reports awaiting review, current goal, next steps, branches in progress, open questions, main decisions and last session summary. The hub adds hub signals and the basis comparison, which makes 9.

Fill in only the `{{...}}` in the sm-brief output, from actual evidence. Do not turn a warning you did not check into "none". Limit the next steps to at most 5 recognized `- [ ] ` / `* [ ] ` items of 110 characters each, and bundle the rest into a pointer to the source document. A briefing with a judgment place left open is not finished. Give the briefing in the language of the user's latest message: if the skeleton's headings and what you take from the documents are in another language, translate them.

This skill is a briefing for a project session. Do not treat separate automation, such as a briefing sent on a schedule, as an improvement of the opener. ops status observes the portfolio and does not replace the narrative session restore of this skill. Read `references/ops-status-vs-opener.md` for the details only when you need them.

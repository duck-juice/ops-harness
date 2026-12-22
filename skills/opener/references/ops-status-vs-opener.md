# How the opener and ops status divide the work

## The main differences

| Item | opener | `ops status` |
|---|---|---|
| Purpose | Restore the project context of the current session | Look for signals that need attention across the whole ops portfolio |
| Scope | The current working directory or the hub handoff documents | Every unit in the registry |
| Evidence | AGENTS, CONTEXT, DECISIONS, the latest SESSION_LOG | The registry, and git, handoff and CONTEXT/SESSION signals measured in the units |
| Result | Goal, done, next steps, decisions, recent course | A summary of dirty, stale, drift, no-context, warnings and holding |
| Next action | Start the session's work | Pick the unit that needs detail and go into it with opener/show |

## Rules for calling

- The real thing is the core's ops status command (`../../bin/ops status`, relative to the real path of the opener skill directory, not of this file). It is a read-only command-line status board and changes neither files nor the scan report.
- When an AI is asked for ops status, it runs this command and then summarizes the main signals, not the whole output.
- Do not describe the current command as a separate AI skill, a TUI or an external notification that is already connected. Having another tool consume the `--json` output is separate integration work. **Say whether automation or an integration exists only after checking the current configuration and what actually runs.**
- Recommended flow: set priorities with ops status, then go deeper into that unit with the opener or `../../bin/ops status show <unit>`.

## Rules for readable output

- The default output should be compact and grouped, with narrow terminals and copying into messages in mind.
- Do not put a table of all units in the default briefing; show `dirty`, `stale`, `drift`, `no-context`, the number of warnings and the main unit names first.
- Do not list every long holding; show only the first few and point to `show <unit>` for the rest.
- A table suits the `--all` view, which shows every unit.
- Keep `show <unit>` in a detailed form with the goal, the next steps and the recent sessions.
- Keep the JSON output apart from the default form that people read, and treat it as a contract for tools that consume it.

<!-- translated-from: ops-status-vs-opener.ko.md sha256:336db434d3bc112e -->

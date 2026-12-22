# The ops-harness-hub plugin

[English](README.md) | [한국어](README.ko.md)

The Claude Code plugin of [ops-harness](https://github.com/duck-juice/ops-harness), which runs many projects from one hub. It adds skills that open a session, wrap it up, set up the hub and diagnose it, and a short note at the start of a session. The plugin does not contain the core. It always calls the core inside your own hub.

## Install

```bash
claude plugin marketplace add duck-juice/ops-harness
claude plugin install ops-harness-hub@ops-harness-hub
```

Claude Code 2.1.139 or newer is required. In an older version the note at the start of a session does not appear.

After installing, tell Claude Code "set up the hub". If you already have a hub it asks where it is; if not, it shows the commands that make one and runs them after you confirm.

## What is in it

| Name | What it does |
|---|---|
| `ops-harness-hub:setup` | Connects the hub, sets it up, registers projects |
| `ops-harness-hub:opener` | Briefs the current state of a project |
| `ops-harness-hub:closer` | Leaves handoff records for the next session |
| `ops-harness-hub:doctor` | Read-only diagnosis, and the repairs you confirm |
| Session start hook | Only for a session opened inside the hub: the project names and what needs attention, in a few lines |

## Good to know

- The hook prints nothing outside the hub, and no failure of it blocks a session. It carries no purposes and no document text.
- The hub's place is saved as one line in the file `hub-root` in the plugin's data folder. Removing the plugin removes it too, so connect the hub again after a reinstall. The hub itself is not deleted.
- The commands of the hook and the skills pass none of the shell's environment variables to the core. This keeps the settings of a repository you opened from changing the hub, `PATH` or the temporary folder. For the same reason the review queue named by `SM_REVIEW_REPORTS_PATH` and the shell's proxy settings do not work through the plugin.
- Nothing runs unless the hub, its core and the `hub-root` file belong to the current user.
- A repository you trust can register hooks of its own. That is the trust boundary of Claude Code, and this plugin cannot block it.
- For the same reason, if a repository you trust has `.claude/commands/ops-harness-hub/opener.md` or `.claude/skills/ops-harness-hub:closer/`, Claude Code opens that instead of the skill of this plugin (seen with 2.1.355). When you put someone else's repository into the hub, look into its `.claude/` folder before you trust it.
- The plugin and the core do not update each other. If the first two numbers of their versions differ, the note at the start of a session says so, and `ops-harness-hub:doctor` shows how to fix it.

<!-- translated-from: README.ko.md sha256:c2e151cb08fca8d5 -->

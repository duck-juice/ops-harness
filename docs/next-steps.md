# Next steps

[English](next-steps.md) | [한국어](next-steps.ko.md)

This document says where the implemented install and registration commands live, gives draft specs for features that do not exist yet and where they would fit in, and lists what changes when a hub on the older layout moves over. Implementing the features that do not exist yet (`index`, `update`, `link`, global skill links) is outside the scope of this repository.

## Where a new command fits in

Adding one command means changing two places together. If the lists in the two places disagree, `bin/ops` stops first with a usage error (2).

1. `bin/ops`: the usage check that has no dependencies.
   - The list of allowed commands (`case "${1:-}" in bootstrap|context|…`, near line 10).
   - The table of positional argument counts (`case "$cmd" in context) count=1 …`, near lines 17 to 25).
   - The option table (`case "$cmd:$view:$opt" in …`, near lines 48 to 51): options that take a value and options that do not are listed separately.
2. `lib/ops_runtime_cli.py`: `COMMANDS` (the set of commands), `HANDLERS` (command to handler module), `parse_args` (the positional count table `positional`, the option table `allowed`) and `_run` (the general path that reads the registry). In a handler module, `run(hub_root, registry, config, options)` returns `(data, warnings, exit_code)`, and `exit_code` is 0 or 1.

A new command that writes under `state/` uses `FixedHarnessOutput` (add its kind to the `OUTPUTS` table), and a command that writes the registry follows the rules of the implemented `add-unit` below (lock, change detection, backup, atomic replace, change ledger). Default directory names are not written anywhere outside `lib/layout.defaults` (`tools/check_layout_literals.py` checks this).

## Implemented: init, add-unit, setup, doctor, the plugin

The first four items are the parts of a first-time user's path (the one `init` line, then the setup session when an agent is opened at the hub root). Usage and responses are in the README under "Install", "Registering a project (add-unit)" and "Setup state".

- **`init`**: `bin/init` (a thin entry point) and `lib/hub_init.py`. It starts with the standard library alone and writes no bytecode. Every path comes from `harness_layout.load_layout(root)`; what exists is skipped and never overwritten (idempotent). It refuses when the state folder or its parent is a symlink, and does not write inside the core folder unless the layout allows it. Because it has to run without PyYAML, it does not import `setup_state` and writes the setup state file directly in the same format. It writes `pending` only when it made the registry. A file is written under a temporary name in the same folder (`.<name>.<16 hex digits>`), published with a hard link, and the temporary name is then removed. A file left with a link count of 2 because a run stopped in between is repaired by the next run, which removes only temporary names of that shape that point to the same inode (`--dry-run` does not remove them; it leaves those names out of the link count when it decides, and when another run going at the same time has already removed its own temporary name, the file counts as published). The registry's `default_deny` is built from the layout's actual paths (the hub handoff folder and the core folder are left out, and the ledger, logs, backups and policy snapshot folders are included even when they sit outside the state folder). After that the secret file name patterns (`hub_init.SECRET_FILE_DENY`) are appended. If `handoff.labels` in the configuration differs from the defaults, it reads the configuration with the executor and changes the titles of the new hub handoff documents (`lib/handoff_templates.py`). An existing venv is not deleted; if it cannot be used (a venv of a Python older than 3.9 included), it is moved to `venv.broken-<number>` and a new one is made. Only a folder whose `pyvenv.cfg` is a regular file is moved, and if a path key of the layout is the venv's place or inside it, the run is refused before anything is written. If the hub root has an `ops` that is not a link to this core, it is not replaced and the run fails.
- **`ops add-unit`**: `lib/registry_add.py`. The only command that edits an existing registry. When there is no registry, `init` makes one with no units, and `ops setup` writes only the setup state file, not the registry. It checks the composed new registry with `validate_registry(..., reserved=layout.reserved_paths())` and writes in this order: the `registry_lock` lock, `registry.assert_unchanged()`, making the folder and handoff documents (with `--scaffold`), `registry_backup`, a temporary file in the same folder and an atomic replace, a read-back that confirms the new unit, one line in `registry_changes`, and releasing the lock. If it fails or is interrupted after the replace (`KeyboardInterrupt` and `SystemExit` included), it goes back to the previous registry, and if that fails, the error message says so. A SIGINT that arrives during the rollback is held back on the main thread and handed to the original handler once the rollback is finished. When the registry goes back to its previous state, what this run scaffolded is taken back too, except that a document whose contents changed after it was made and a folder that is not empty are kept and named in the error message. The entry is inserted as text without re-serializing so that comments are not lost. The write-path check of `--scaffold` reuses `PolicyGuard`.
- **`ops setup`**: `lib/setup_state.py`. It reads and writes the setup state file (`setup_state`), and `bootstrap` carries `data.setup` through `bootstrap_signal`. If the state file cannot be read, bootstrap does not fail and only warns.
- **The setup session**: `skills/setup/SKILL.md` (link name `session-manager-setup`) and the start procedure in the hub policy template. The agent's only way to write the registry is `ops add-unit`, with the user's confirmation for each project. For a folder outside the hub it proposes the command that moves it, moves only what was confirmed and deletes nothing.
- **`ops doctor`**: `lib/hub_doctor.py`. A read-only diagnosis. It returns `{id, status, reason}` for each item, and the exit code is 1 if any is `fail`. One broken item does not stop the others, and an item that relies on a broken one is `not_run`. The tools and modules are looked at by `lib/core_check.py` in a child process (the tools are read, not run). A new tool or module also goes into the lists of that file (`tests/test_core_check.py` compares them). When the layout, the executor or the core is broken and Python cannot answer, `bin/ops` answers in the same shape itself, so the list of items must be the same in both places (`tests/test_doctor.py` compares them).
- **The Claude Code plugin**: `plugins/ops-harness-hub` and `.claude-plugin/marketplace.json`. The skills are made from `skills/*/SKILL.md` by `tools/build_plugin.py`, so do not edit them by hand. The hook and the skills call the hub's core through `scripts/hub-run` and `scripts/session-start`, and pass none of the caller's environment variables. The hook calls the core's `bin/sm-session-start` (`lib/session_brief.py`).
- **Keeping what was learned**: one section of the closing skill (`skills/closer/SKILL.md`) and one tool (`bin/sm-lessons`, `lib/lessons.py`). The agent edits `LESSONS.md` in the hub handoff folder with its file tools, and only approved rules go into the hub policy. The tool reads the whole ledger, picks at most one thing to ask, prints the four lines and writes the date it was asked (`물음 <date>`), so the same evidence does not ask twice. With wording alone, a trial on real conversations saw agents read part of the ledger, repeat one proposal and reword the four lines, so only this part became code. Do not remove the line that calls the tool even in a closing with nothing to record. A command that also did the recording (`sm-lesson`) was built and measured too; it proposed in time less often than the wording alone (14 of 18 against 18 of 18), so it was left out. When the section only sat at the end of the skill, some agents skipped it, so the numbered steps call it. Do not move it out of them.

## index, update

Both work from the core folder. The core folder is `harness_layout.core_dir()` and does not rely on a hub-relative path.

- `update`: checks that the core's working tree is clean (`git status` must be empty), pulls with fast-forward only and then runs `verify --core`. If the pull fails or the tests fail, it does not go back to the previous commit; it only reports the state.
- `index`: builds an index under `state/` of each unit's handoff documents and their sizes. It is a read-only observation and keeps the same boundary as `scan`. A form that returned a listing of runbooks and incident records was built and measured once; at 24 projects the result was the same as with the policy sentences alone and it used more tokens, so it was left out (see "Runbooks and incident records" in the README).

## link

Promotes `bin/gen-skill-links` to `ops link` (`--dry-run` stays as it is).

- `--global`: an option that also makes links in the user's global agent skill folders. It writes outside the hub, so it needs explicit approval (`--confirmed`), and the global targets and their ledger are kept apart from the hub's ledger. It is left out of stage 1.
- It fits into the two places above and `lib/gen_skill_links.py` (`TARGET_KEYS`).

## Schedule definition spec

This repository does not generate the schedule file. If it is made, it follows this spec (the schedule check of `verify --env-contract` expects this shape).

- Location: the layout's `schedule` key (default `state/launchd/ops-scan.plist`). The label is in ordinary reverse-domain form and is yours to choose (for example `com.example.ops-harness.scan`). Do not put a personal account name in it.
- `ProgramArguments`: the first item is `layout.core_entry()`, that is `<hub>/<core>/bin/ops`. Then `scan` and `--log`. It is not the `ops` symlink at the hub root. It must equal the value the check (AT-46) expects.
- `EnvironmentVariables`: `OPS_HUB_ROOT` is the absolute path of the hub root, and `PATH` is a minimal non-empty value (for example `/usr/bin:/bin`).
- The logs (`StandardOutPath`, `StandardErrorPath`) go under `state/logs/`. Nothing is written to the system log location in the user folder.
- The time is yours to set with `StartCalendarInterval`.
- The core only writes the file and does not call `launchctl`. A person registers it.

```xml
<plist version="1.0">
<dict>
  <key>Label</key><string>com.example.ops-harness.scan</string>
  <key>ProgramArguments</key>
  <array>
    <string>/Users/example-user/ops-harness/core/bin/ops</string>
    <string>scan</string>
    <string>--log</string>
  </array>
  <key>EnvironmentVariables</key>
  <dict>
    <key>OPS_HUB_ROOT</key><string>/Users/example-user/ops-harness</string>
    <key>PATH</key><string>/usr/bin:/bin</string>
  </dict>
  <key>StandardOutPath</key><string>/Users/example-user/ops-harness/state/logs/scan.out</string>
  <key>StandardErrorPath</key><string>/Users/example-user/ops-harness/state/logs/scan.err</string>
</dict>
</plist>
```

## What changes if PyYAML is bundled

For now it is a plain `import yaml` and nothing is bundled. If it is bundled inside the core, the following change.

- `lib/registry_schema.py`: the `yaml` import and `ClosedLoader` (a subclass of `yaml.SafeLoader`). The bundled copy has to be put on the import path first.
- `lib/entry_guard.py`: the `import yaml` probe and the re-run (`ensure_runtime`). With bundling the probe is no longer needed, or it turns into a check of the bundled path.
- The executor checks in `lib/find-python.sh` and `lib/harness_verify.py`: decide whether to drop `yaml` from `import yaml, hashlib, json, fcntl`. With bundling the executor needs only the standard library.
- `bin/check-dev-deps.sh`, `requirements.txt`, `requirements-dev.txt`, and the install steps in the README and this document (the venv and pip steps go away).
- Tests: the `tests/*.py` that use `import yaml` directly (helpers that build registries). They are adjusted to import the bundled copy. The premise changes for the items that test protected paths with the `-S` interpreter.
- License notice: the license text of the bundled PyYAML is shipped along with it. The core's own license is MIT and is in `LICENSE` at the repository root.
- `tools/leak_check.py`: bundled outside code may trip the shape rules (email addresses, long hashes and so on), so the reason is written in the allow list (`tools/leak_allow.txt`).

## When a hub on the older layout moves over

The core in this repository is arranged so that it does not search upward for the hub, does not assume a core folder with a fixed name, and does not write runtime state outside `state/`. A hub that kept the registry and state inside the core folder can express the same layout with `.ops-layout` (the example in `docs/layout.md`). These are the differences when moving over.

- **Skill link ledger.** The generator changes or removes only the links recorded in `ledger_dir/skill-links.json`. If an earlier generator kept the ledger in another place or another format, existing links are treated as "user links" and skipped with a warning until the ledger is moved to the new place or its format is matched. This is the case for links from the earlier generator that kept a `.ops-skill-links.json` ledger and absolute-path links in each target folder. The new generator does not read that ledger, so delete the old links and the old ledger and run it again. Check first with `--dry-run`.
- **Skill link targets.** Links are made only in the two places inside the hub (`claude_skills_dir`, `agents_skills_dir`). The links that used to be made in the global skill folder in the user's home and in folders specific to other agents are left out of stage 1 (for `--global` see the `link` section above). The generator does not manage old global links, so clean them up by hand.
- **`reserved` is a required argument.** Old scripts that call `StrictRegistryLoader`, `validate_registry` or `validate_relative(primary=True)` directly fail closed with `TypeError` unless they pass `reserved`. Switch to `load_hub_registry(hub_root)`, the standard entry for reading the registry.
- **Approved wording of root pointers.** When `CONTEXT.md`, `DECISIONS.md` and `SESSION_LOG.md` at the hub root are pointers to the hub's source documents, the only wording the self-check approves is the minimal form (a title and one line linking to the source). A longer pointer with history added becomes a warning (`루트 중복 handoff 또는 미승인 포인터`). Cut the wording down to the minimal form.
- **The scan root allow set.** The entries at the hub root that are not treated as strays are computed from the layout. The temporary folder, the two agent skill folders, the `ops` entry link and `.ops-layout` were added to the allow set, so something reported as a stray before may disappear; conversely, other names that used to be allowed have to be written in `scan.root_allow` in the configuration. The layout structure (root allow entries, reserved paths with their ancestors and descendants, parent folders of the layout path keys) is also left out of the unregistered candidates.
- **The old scan entry is gone.** The old scheduler entry that ran the module directly, as in `python scan_registry.py <hub>`, no longer exists. For scheduled runs call `ops scan --log` (see the schedule definition spec above).
- **The non-function mode of `find-python.sh` is gone.** Before, running the file without arguments or sourcing it picked the executor directly, based on `OPS_HUB_ROOT`. Now there is only the function `harness_select_executor <executor file> <base folder>`. Change wrapper scripts that called this file directly to call `bin/ops`.
- **The executor of `verify --core` and `--all`.** Before, `<core>/executor` was read. Now the parent of the core folder is taken as the hub root and the `executor` key of that layout (default `state/executor`) is read. In a hub-style layout it is the same file.
- **Public constants that are gone.** `ops_runtime_core.HUB_HANDOFF_PATTERN` and `HARNESS_OUTPUT_PATHS` no longer exist. Outside scripts should use `hub_handoff_pattern()` and `output_rel(<kind>)` of `harness_layout.load_layout(<hub>)`.
- **Untracked files inside the core clone.** `verify --core` and `--all` copy `lib`, `bin`, `tests`, `skills`, `templates`, `tools`, `docs`, `plugins`, `.claude-plugin` and `.github` of the core folder and the public root files (`README.md`, `README.ko.md`, `LICENSE`, `VERSION`, `.gitignore`, `requirements*.txt`) to a temporary location and test there. Untracked files inside those folders (local notes, editor temporary files, old state files) end up in the copy and blur the test results or trip the leak check. Run from a clean clone, or check first that `git status` is empty.
- **Changes in the session handoff tools.** Skills call `ops` and `sm-*` through `../../bin/`, relative to the skill directory. `sm-brief` no longer reads the default review queue file inside the core and reads only `SM_REVIEW_REPORTS_PATH`. The device check slot of the hub briefing and the device check step of the opener were removed, so the required fields are 9 for the hub and 8 for a unit, and the opener has 8 steps. The closer's commit became an optional step. The error text of `sm-handoff-target --hub` is "--hub requires the actual hub root or hub handoff directory".
- **Cleaning up plugin cache installs.** Installing the files of `skills/` by copying them into an agent's plugin cache is not supported (the skills find the core through `../../bin/`, which breaks in a copy). In Claude Code, use the `ops-harness-hub` plugin ("The Claude Code plugin" in the README). In a hub that was used that way, a skill of the same name may show up twice, from the cache and from the `gen-skill-links` link, so remove the old cache install.
- **Writes inside a core in the hub.** A layout that keeps state inside the core folder needs `allow_core_writes=yes`, and no bytecode is made.
- **Unit symlinks into reserved paths.** A unit folder (a symlink) that resolves to a reserved path (the core, the state folder, the registry and so on) or to the hub root is now blocked on read with `handoff path is reserved`. With such a unit, `observation_incomplete` of `scan` becomes `true`. If an old hub has such a unit, remove it from the registry or replace it with a real folder.
- **Skill link folders that resolve into reserved paths.** If `claude_skills_dir` or `agents_skills_dir` is a symlink into a reserved path such as the core, the state folder or the registry, `gen-skill-links` writes nothing and refuses with exit code 1 (inside the core is allowed only with `allow_core_writes=yes`).

## Known limits

- **Spelling variants of `OPS_HUB_ROOT` and the write tools.** If `OPS_HUB_ROOT` differs from the name on disk only in case or in Unicode normalization form, read commands work normally, but the write tools (`sm-context-write`, `sm-decision-write`, `sm-logblock`) refuse (exit code 2) and AT-31 of `verify --env-contract` is fail. Write it exactly as it is spelled on disk.
- **Hard links.** If a handoff document inside a unit is hard-linked to a file outside the unit, that content is read. The protection check works on paths, so it cannot catch another name of the same inode. A unit folder has to be made by someone you trust.
- **What the registry and setup locks cover.** `ops add-unit` and `ops setup --complete` and `--later` write under a kernel lock (`flock`) on `registry.lock` and `setup.lock` in `ledger_dir`. A lock is released when the process holding it ends (a forced kill included), so a leftover lock file does not block the next run, and the core does not delete lock files. If the same hub is shared by several machines over a network file system, there is no guarantee that `flock` holds between machines. For such a hub, people have to make sure it is used from only one machine at a time. When `init` writes the setup state `pending` it does not take this lock, but it does not overwrite a state file that already exists.
- **A forced kill during registration.** If `ops add-unit` is killed by force (`kill -9`, power loss) after it replaced the registry and before it wrote its line in the change ledger, there is no rollback. The new unit in the registry is then valid and only the ledger lacks that line. The backup file (`registry_backup`) is the registry from before the new unit was added, and the next `ops add-unit` replaces the backup with the registry of that moment. To reconcile the ledger with the registry, have a person compare with the backup before the next registration.
- **The shape of the setup state file.** If the setup state file (`setup_state`) is a symlink, a hard link (a link count of 2 or more) or a special file, a write by `ops setup --complete` or `--later` writes nothing and fails (`E_INTERNAL`). bootstrap does not fail and only warns. Replacing that file with a regular file or clearing it away is a person's job.
- **The agents the record tools accept.** A free-form name of an agent outside the built-in families (something like `Cursor (GPT-9.1)`) is normalized only when that family has been added to `handoff.agents.families` in the configuration; otherwise it is refused as unknown. Such an agent has to pass `--agent` the lowercase canonical form `<tool-name>` or `<tool-name>/<model>` (the session label rule in the README). If a free-form name contains a built-in family name or `gemini`, it is recorded under that family's label, not as unknown (`Example Tool (Claude Opus 9.2)` becomes `claude/opus-9.2`). A name passed in canonical form does not turn into another family because of words on the model side (in a `closed` hub the canonical form of a family that is not in `families` is refused). With the `open` policy every canonical family name is accepted, so passing the same agent under different names splits its labels. In a hub whose policy is `closed`, other agents cannot write the first record of the setup session or the closer record until a person adds the family to the configuration; in that case the setup skill tells the user and moves on to completion without the first record.
- **`state_dir` and `default_deny`.** `self-check` does not warn when the registry's `default_deny` does not cover `state_dir`. The example registry (`templates/registry.example.yaml`) covers `state/**`. If you change `state_dir` with `.ops-layout`, change `default_deny` with it. `init` writes a `default_deny` fitted to the layout only when it makes a new registry, and does not change a registry that already exists. In a layout where a ledger, logs, backups or policy snapshot folder itself contains the hub handoff folder or the core folder, that folder is left out of the default deny that `init` writes, so list it by hand.

## Not measured

- **How the platform's Read deny rules affect reading skill files through a symlink.** The example registry does not put the core folder in `default_deny`. Skill links (`.claude/skills/…`, `.agents/skills/…`) point to `core/skills/…`, so if `gen-deny` made a `Read(/<hub>/core/**)` rule, an agent might not be able to read the files a skill refers to. Whether skill files can be read in a hub that puts the core folder in a denied area has not been checked per agent.
- **The syntax of the deny rules (measured only with Claude Code 2.1.337).** That the generated rules block the file-reading tool and drop the file from the results of the search tools was measured with that version only (the gen-deny section of the README). Whether other versions and other agents accept the same syntax has not been checked.
- **Policy and skill discovery per agent (measured only in part).** The results measured with Claude Code 2.1.337 and Codex CLI 0.173.0 are in the README under "Where to open the agent". Not measured: other versions, other agents (including agents that read only the user's global folders) and Linux. When a unit is its own git repository, neither agent saw the hub's skill links. In Claude Code the `ops-harness-hub` plugin solves this. How to solve it in Codex (global links with `--global`, links per unit) is not decided. `gen-skill-links` only makes links in the two folders and does not guarantee that they are discovered.
- The parity of `bin/ops` has not been measured with any bash other than bash 3.2.
- The full test suite was run on macOS and on Linux (a Debian container). Other distributions have not been checked. The plugin has been used in real Claude Code sessions on macOS only.

## Left out of scope

Global skill links and writes to the user's global agent folders, making the schedule file and calling `launchctl`, hub-specific helper features, and bundling PyYAML.

<!-- translated-from: next-steps.ko.md sha256:7baa21ad7b46efbd -->

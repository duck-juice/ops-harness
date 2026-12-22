#!/usr/bin/env python3
"""Make the Claude Code plugin's skills from skills/*/SKILL.md.

Usage: build_plugin.py [--check]
Without arguments plugins/ops-harness-hub/skills/ is written anew. --check writes nothing and lists what is out of date.
Exit 0 up to date, 1 out of date (--check), 2 usage error.

A plugin skill says the same as the hub's skill. Only the way to a program differs: the plugin has no core, so
`../../bin/X` becomes a call of the plugin's scripts/hub-run with X, and the section that says where the programs
are explains it. The call is spelled out every time: with a short name defined once, a real model put it into a
shell variable, which failed. Edit skills/ and this file, never the output.
"""
import re
import sys
from pathlib import Path

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parents[1]
SOURCE = REPO / 'skills'
OUTPUT = REPO / 'plugins' / 'ops-harness-hub' / 'skills'
STAMP = re.compile(r'\n<!-- translated-from: [^\n]* -->\n\Z')
HEADING = '## Where the programs are\n'
PREFIX = '/bin/bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/hub-run" "${CLAUDE_PLUGIN_DATA}"'

PROGRAMS = HEADING + """
This skill comes from the Claude Code plugin. The programs are in the core of the user's hub, not in the plugin and not on PATH. Every command below goes through the plugin's script `hub-run`, which finds the hub saved for this plugin and runs the program there. Run each command as it is written, with both paths in full: do not put the paths into a shell variable, a function or an alias. Run one command per Bash call instead of joining several; a changed or joined command may be refused or ask the user for permission.

The program runs from the hub root and gets nothing from the shell's environment, so give files as absolute paths. The shell's `OPS_HUB_ROOT` and `SM_REVIEW_REPORTS_PATH` have no effect here: the hub is the one saved for this plugin, and there is no review queue. `../../bin/--versions` prints the plugin's version, the saved hub and the core's version. Exit code 78 means the hub is not set or cannot be used%s

"""
ELSEWHERE = ('; tell the user what the message says, offer the `ops-harness-hub:setup` skill if the hub is not set, and do not '
             'look for a hub yourself.')
SETUP = """; see the next section.

## Connect the plugin to the hub

Do this first, whenever `../../bin/--versions` prints `hub: not set`, or when the user wants another hub.

1. Ask whether the user already has a hub (a folder with an `ops` link, `AGENTS.md` and the core inside). Do not search the disk for one.
2. If there is a hub, ask for its absolute path.
3. If there is none, ask where to make it (suggest `ops-harness` in the user's home folder), show the two commands below with the absolute path filled in (keep the single quotes; if the path has a quote, `$`, a backtick, a backslash or a control character, stop and ask for another place), say that they download the core from GitHub and make a new hub there, and run them only after confirmation. If the folder already exists and is not empty, stop and ask for another place.

```bash
mkdir -p '<hub root>' && git clone https://github.com/duck-juice/ops-harness.git '<hub root>/core'
'<hub root>/core/bin/init'
```

4. Show the path once more and, after confirmation, save it with `../../bin/--set-hub '<hub root>'`. It is saved in the plugin's own data folder; removing the plugin removes it.
5. The hub also links the core's skills for Claude Code (`session-manager-*`), so a session at the hub root would list every skill twice. Show what `../../bin/gen-skill-links --claude-core-links off --dry-run` would change, explain that Codex and other agents keep their links, and after confirmation run it without `--dry-run`. `--claude-core-links on` brings them back.
6. Go on with "When to open it" below. The hub's own state decides whether the rest of setup is still to be done."""
DOCTOR = """; the next section covers that.

## Check the plugin first

1. Run `../../bin/--versions`. If it prints `hub: not set`, the plugin does not know the hub (a reinstall also clears it): offer the `ops-harness-hub:setup` skill and stop. If it prints that the core cannot be used, pass on the reason in the parentheses.
2. The first two numbers of the plugin's and the core's version should match. If they differ, say which one is older. The core is updated as in "Updating the core" below; the plugin with `claude plugin marketplace update ops-harness-hub` and then `claude plugin update ops-harness-hub@ops-harness-hub`, which the user runs. Neither updates the other.
3. If the skill list shows both `ops-harness-hub:*` and `session-manager-*`, the skills are doubled. Show what `../../bin/gen-skill-links --claude-core-links off --dry-run` would change, and after confirmation run it without `--dry-run`. Other agents keep their links."""
# (file, text of the hub skill, text of the plugin skill): each must be there exactly once.
REPLACED = (
    ('opener/SKILL.md', '(the skill link is named `session-manager-setup`; some agents show it by its header name `setup`)',
     '(the `ops-harness-hub:setup` skill)'),
    ('opener/references/ops-status-vs-opener.md',
     '(`../../bin/ops status`, relative to the real path of the opener skill directory, not of this file)',
     '(`ops status`; run it the way the opener skill writes its commands)'),
    ('opener/references/ops-status-vs-opener.md', '`../../bin/ops status show <unit>`', '`ops status show <unit>`'),
)


def render(relative, text):
    """The plugin's version of one English skill text."""
    text = STAMP.sub('', text)
    for name, ours, theirs in REPLACED:
        if name == relative:
            if text.count(ours) != 1:
                raise SystemExit('%s: expected once: %s' % (relative, ours))
            text = text.replace(ours, theirs)
    if relative.endswith('/SKILL.md'):
        skill = relative.split('/')[0]
        if text.count(HEADING) != 1:
            raise SystemExit('%s: no "%s" section' % (relative, HEADING.strip()))
        start = text.index(HEADING)
        end = text.index('\n## ', start) + 1
        text = text[:start] + PROGRAMS % {'setup': SETUP, 'doctor': DOCTOR}.get(skill, ELSEWHERE) + text[end:]
    # Claude Code fills in the two variables in SKILL.md only, so no other file may hold a command.
    if not relative.endswith('/SKILL.md') and '../../bin/' in text:
        raise SystemExit('%s: a command outside SKILL.md' % relative)
    text = text.replace('../../bin/', PREFIX + ' ')
    if '../' in text:
        raise SystemExit('%s: a relative path is left' % relative)
    return text


def outputs():
    """{relative path: text} of everything under the plugin's skills folder."""
    found = {}
    for path in sorted(SOURCE.rglob('*.md')):
        if not path.name.endswith('.ko.md'):
            relative = path.relative_to(SOURCE).as_posix()
            found[relative] = render(relative, path.read_text(encoding='utf-8'))
    return found


def stale():
    """Relative paths that are missing, different or left over."""
    wanted = outputs()
    present = {path.relative_to(OUTPUT).as_posix() for path in OUTPUT.rglob('*') if not path.is_dir()}
    return sorted((set(wanted) ^ present) | {name for name in set(wanted) & present
                                             if (OUTPUT / name).read_text(encoding='utf-8') != wanted[name]})


def main(argv):
    if argv not in ([], ['--check']):
        sys.stderr.write('usage: build_plugin.py [--check]\n')
        return 2
    names = stale()
    if argv:
        for name in names:
            print('out of date: %s' % name)
        return 1 if names else 0
    wanted = outputs()
    for name in names:
        path = OUTPUT / name
        if name in wanted:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(wanted[name], encoding='utf-8')
        else:
            path.unlink()
        print('%s: %s' % ('wrote' if name in wanted else 'removed', name))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))

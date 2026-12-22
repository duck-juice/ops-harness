"""The text `sm-session-start` prints: which hub this is, its projects and what needs attention.

It goes into an agent's context as it is, so it stays short and carries names only: no purposes and no document
text. Registry names may hold any character, so control characters and angle brackets are taken out and each name
stands in quotes, with quotes inside it escaped: a name cannot pass for a sentence of this text.
"""
import sys
sys.dont_write_bytecode = True
import json  # noqa: E402
import os  # noqa: E402

try:
    import harness_layout  # noqa: E402
    import setup_state  # noqa: E402
    from core_version import VERSION_RE, core_version  # noqa: E402
    from ops_runtime_core import hub_layout, load_hub_registry  # noqa: E402
except ImportError:
    sys.stderr.write('E_INTERNAL executor or dependencies unavailable\n')
    sys.exit(70)

MAX_TEXT = 1000
MAX_NAMES = 20
MAX_NAME = 64
MAX_ROOT = 300


def plain(value, limit):
    """One printable line without angle brackets, at most limit characters."""
    text = ''.join(c if c.isprintable() and c not in '<>' else ' ' for c in str(value))
    text = ' '.join(text.split())
    return text if len(text) <= limit else text[:limit - 3] + '...'


def core_skills_linked(root, layout):
    """Whether Claude Code's skill folder also links this core's skills."""
    folder = os.path.join(str(root), layout.rel('claude_skills_dir'))
    skills = os.path.realpath(str(harness_layout.core_dir() / 'skills'))
    try:
        names = os.listdir(folder)
    except OSError:
        return False
    return any(os.path.dirname(os.path.realpath(os.path.join(folder, name))) == skills for name in names)


def notices(root, layout, plugin):
    """Lines about setup, and, when the plugin called, about its version and doubled skills."""
    lines = []
    signal, warnings = setup_state.bootstrap_signal(str(root))
    skill = 'ops-harness-hub:setup' if plugin else setup_state.SKILL
    if warnings:
        lines.append('Setup: the setup state cannot be read. Tell the user.')
    elif signal and signal['state'] == 'pending':
        lines.append('Setup: pending. Offer the %s skill before handling the request.' % skill)
    elif signal:
        lines.append('Setup: put off by the user. Do not offer it first.')
    if not plugin:
        return lines
    core = core_version()
    if core is None or core.split('.')[:2] != plugin.split('.')[:2]:
        lines.append('Version: the plugin is %s and the hub core is %s. Tell the user once; '
                     'ops-harness-hub:doctor shows how to update.' % (plugin, core or 'unknown'))
    if core_skills_linked(root, layout):
        lines.append('Skills: the hub also links the same skills (session-manager-*). Use the ops-harness-hub ones; '
                     'ops-harness-hub:doctor removes the doubles.')
    return lines


def brief(root, plugin=None):
    layout = hub_layout(root)
    names = [json.dumps(plain(unit.name, MAX_NAME), ensure_ascii=False) for unit in load_hub_registry(root).units]
    head = ['This session is inside an ops hub: %s' % plain(root, MAX_ROOT)]
    tail = notices(root, layout, plugin)
    if plugin:
        tail.append('To start or resume project work use ops-harness-hub:opener; to wrap up use ops-harness-hub:closer.')
        # The hub's rules, documents and command output are Korean, and smaller models drift into that language.
        tail.append("Reply in the language of the user's latest message, even though the hub's texts are in Korean.")
    label = 'Projects (%d, names only): ' % len(names)
    room = MAX_TEXT - len('\n'.join(head + tail)) - len(label) - len(', and 99999 more') - 2
    shown = []
    for name in names[:MAX_NAMES]:
        if len(', '.join(shown + [name])) > room:
            break
        shown.append(name)
    listed = ', '.join(shown) if names else 'none'
    if len(shown) < len(names):
        listed += '%s%d more' % (', and ' if shown else '', len(names) - len(shown))
    return '\n'.join(head + [label + listed] + tail)


def main(argv):
    plugin = None
    if len(argv) == 2 and argv[0] == '--plugin-version' and VERSION_RE.fullmatch(argv[1]):
        plugin = argv[1]
    elif argv:
        sys.stderr.write('usage: sm-session-start [--plugin-version X.Y.Z]\n')
        return 2
    try:
        text = brief(harness_layout.Path(os.environ['OPS_HUB_ROOT']), plugin)
    except Exception as exc:  # noqa: BLE001 - the hook says one line; ops doctor explains
        sys.stderr.write('%s\n' % type(exc).__name__)
        return 1
    sys.stdout.buffer.write((text + '\n').encode('utf-8', 'replace'))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))

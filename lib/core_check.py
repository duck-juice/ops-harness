"""Whether the core is whole: every tool, module and data file is there, and the code loads. Writes nothing.

`ops doctor` runs this file as a child, so a module that stops the interpreter stops only this check. It prints a
JSON list of problems. The tools in bin/ are not run, since some of them write: they are parsed, and every name they
take from a core module must exist in it. The lists below are what the core ships; tests/test_core_check.py
compares them with the folders.
"""
import sys
sys.dont_write_bytecode = True
import ast  # noqa: E402
import importlib  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import subprocess  # noqa: E402

CORE = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
TOOLS = ('check-dev-deps.sh', 'gen-skill-links', 'init', 'ops', 'sm-brief', 'sm-context-write', 'sm-ctx-size', 'sm-ctx4',
         'sm-decision-write', 'sm-decisions', 'sm-handoff-target', 'sm-hub-signals', 'sm-label', 'sm-lessons', 'sm-logblock', 'sm-read',
         'sm-registry-sync', 'sm-rollover', 'sm-session-start')
MODULES = ('agent_label', 'bootstrap_head', 'context_sections', 'core_check', 'core_version', 'decision_writer', 'entry_guard', 'gen_deny',
           'gen_skill_links', 'handoff_io', 'handoff_templates', 'handoff_transform', 'handoff_writer', 'harness_bridge',
           'harness_checks', 'harness_config', 'harness_decisions', 'harness_layout', 'harness_paths', 'harness_verify',
           'hub_doctor', 'hub_init', 'hub_observations', 'lessons', 'ops_runtime_cli', 'ops_runtime_core', 'portfolio_status', 'project_links',
           'project_status', 'registry_add', 'registry_schema', 'scan_registry', 'session_brief', 'setup_format',
           'setup_state')
SHELL_PARTS = ('find-python.sh', 'layout.sh')
SKILLS = ('closer', 'doctor', 'opener', 'setup')
DATA = ('lib/layout.defaults', 'requirements.txt', 'templates/registry.example.yaml', 'templates/registry.init.yaml') + tuple(
    'templates/%s/%s.md' % (folder, name) for folder in ('hub', 'project-handoff')
    for name in ('AGENTS', 'CONTEXT', 'DECISIONS', 'SESSION_LOG')) + tuple('skills/%s/SKILL.md' % name for name in SKILLS)
SHELL_SECONDS = 10


def read(relative):
    with open(os.path.join(CORE, relative), 'rb') as handle:
        return handle.read()


def missing_names(tree, modules):
    """Names a file takes from the loaded core modules that those modules do not have."""
    aliases, out = {}, set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and not node.level and node.module in modules:
            out.update('%s.%s' % (node.module, item.name) for item in node.names
                       if item.name != '*' and not hasattr(modules[node.module], item.name))
        elif isinstance(node, ast.Import):
            aliases.update((item.asname or item.name, item.name) for item in node.names if item.name in modules)
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in aliases:
            name = aliases[node.value.id]
            if not hasattr(modules[name], node.attr):
                out.add('%s.%s' % (name, node.attr))
    return sorted(out)


def load(relative):
    """(module, None) or (None, why it cannot be loaded)."""
    name = os.path.basename(relative)[:-3]
    try:
        module = importlib.import_module(name)
    except (Exception, SystemExit) as exc:  # noqa: BLE001 - whatever it raises, it does not load
        return None, type(exc).__name__
    if os.path.realpath(getattr(module, '__file__', None) or '') != os.path.join(CORE, relative):
        return None, 'another file is loaded in its place'
    return module, None


def problems():
    absent, broken, sources = [], [], {}
    paths = ['bin/' + name for name in TOOLS] + ['lib/%s.py' % name for name in MODULES]
    paths += ['lib/' + name for name in SHELL_PARTS] + list(DATA)
    for path in paths:
        try:
            body = read(path)
        except OSError:
            absent.append(path)
            continue
        if not body.strip():
            broken.append(path + ' (empty)')
        elif path.startswith('bin/') and not (body.startswith(b'#!') and os.access(os.path.join(CORE, path), os.X_OK)):
            broken.append(path + ' (not an executable script)')
        elif path.startswith(('bin/', 'lib/')) and path != 'lib/layout.defaults':
            sources[path] = body
    modules = {}
    for path in [path for path in sources if path.endswith('.py')]:
        module, why = load(path)
        if module is None:
            broken.append('%s (%s)' % (path, why))
            del sources[path]
        else:
            modules[module.__name__] = module
    for path, body in sources.items():
        if path.endswith('.sh') or b'python' not in body.split(b'\n', 1)[0] and path.startswith('bin/'):
            done = subprocess.run(['/bin/bash', '-n', os.path.join(CORE, path)], stdin=subprocess.DEVNULL,
                                  capture_output=True, timeout=SHELL_SECONDS)
            if done.returncode:
                broken.append(path + ' (syntax)')
            continue
        try:
            names = missing_names(ast.parse(body), modules)
        except (SyntaxError, ValueError):
            broken.append(path + ' (syntax)')
            continue
        if names:
            broken.append('%s (needs %s)' % (path, ', '.join(names)))
    commands = getattr(modules.get('ops_runtime_cli'), 'HANDLERS', {})
    broken += ['lib/%s.py (no run for ops %s)' % (name, command) for command, name in sorted(commands.items())
               if name in modules and not hasattr(modules[name], 'run')]
    return (['missing: ' + ', '.join(absent)] if absent else []) + (['broken: ' + ', '.join(broken)] if broken else [])


if __name__ == '__main__':
    found = problems()
    sys.stdout.write('\n' + json.dumps(found) + '\n')

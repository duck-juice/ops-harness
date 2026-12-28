"""Shared builder for the smoke suites (tests/test_smoke_hub_*.py): one synthetic receiver hub per suite.

A smoke hub is laid out the way a receiver lays it out: the core copied under the hub root (any name),
a relative `ops` link at the root, registry, executor, hub handoff documents, a root policy and two units
(alpha low, beta high). Every command runs through <hub>/ops without OPS_HUB_ROOT, so the hub root comes
from the core's real parent. Paths come from harness_layout; no default directory name is spelled here.
"""
import hashlib
import json
import os
import site
import subprocess
import sys
from pathlib import Path

sys.dont_write_bytecode = True
_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import layout_fixture as lf  # noqa: E402  (also puts lib/ on sys.path)
import harness_layout  # noqa: E402
from harness_layout import load_layout  # noqa: E402

REPO = lf.REPO
TEMPLATES = REPO / 'templates'
HANDOFF_NAMES = ('CONTEXT.md', 'DECISIONS.md', 'SESSION_LOG.md')
UNIT_DOCS = ('AGENTS.md',) + HANDOFF_NAMES
CANARY = 'SMOKE_PROTECTED_CANARY'
SCAN_CONFIRMATION = 'smoke scan of the synthetic hub'
SM_AGENT = 'Codex'
# Child processes never read the caller's git configuration; bytecode suppression is left to the core itself.
DROPPED_ENV = ('OPS_HUB_ROOT', 'PYTHONDONTWRITEBYTECODE', 'SM_REVIEW_REPORTS_PATH')


def child_env(extra=None):
    env = {k: v for k, v in os.environ.items() if k not in DROPPED_ENV}
    env.update(GIT_CONFIG_GLOBAL='/dev/null', GIT_CONFIG_NOSYSTEM='1')
    if extra:
        env.update(extra)
    return env


def default_value(key):
    return harness_layout.default_values()[key]


def policy_text(layout, core_name):
    """templates/hub/AGENTS.md with the P7 token (hub handoff directory) of this layout and the hub's core folder."""
    text = (TEMPLATES / 'hub' / 'AGENTS.md').read_text(encoding='utf-8')
    text = text.replace('./core/bin/', './%s/bin/' % core_name)
    return text.replace('`%s/`' % default_value('hub_handoff_dir'), '`%s/`' % layout.rel('hub_handoff_dir'))


def deny_patterns(layout, core_name):
    """default_deny of a smoke hub: the state directory, the core and tmp.

    When the hub handoff directory sits inside the state directory or the core (hub-style layout), denying
    the whole directory would also deny the hub handoff documents, so only the output directories are denied.
    """
    hub = layout.rel('hub_handoff_dir')
    firsts = (layout.rel('state_dir'), core_name, layout.rel('tmp_dir'))
    if any(hub == first or hub.startswith(first + '/') for first in firsts):
        firsts = tuple(layout.rel(key) for key in ('ledger_dir', 'logs_dir', 'backups_dir', 'policy_snapshot_dir', 'tmp_dir'))
    patterns = []
    for first in firsts:
        pattern = first + '/**'
        if pattern not in patterns:
            patterns.append(pattern)
    return patterns


def registry_text(layout, core_name):
    projects = layout.rel('projects_dir')
    lines = ['meta:', '  version: 1', '  kinds: [project]',
             '  lifecycles: [inbox, active, maintenance, reference, archived, hazardous]',
             '  sensitivity_levels: [low, med, high]', '  default_deny:']
    lines += ['    - "%s"' % pattern for pattern in deny_patterns(layout, core_name)]
    lines.append('units:')
    for name, sensitivity in (('alpha', 'low'), ('beta', 'high')):
        lines += ['  - name: ' + name, '    primary_path: %s/%s' % (projects, name),
                  '    purpose: 합성 smoke unit ' + name, '    kind: project', '    lifecycle: active',
                  '    sensitivity: ' + sensitivity,
                  '    handoff_docs: [' + ', '.join(UNIT_DOCS) + ']']
    return '\n'.join(lines) + '\n'


def build_hub(base, *, mode, core_name):
    """Create <base>/hub in `mode` ('default' or 'legacy') with the core copied to <hub>/<core_name>."""
    root = Path(base) / 'hub'
    root.mkdir(parents=True)
    text = lf.override_text(mode)
    if text is not None:
        lf.write_override(root, text)
    lf.copy_core_tree(root / core_name)
    lf.link_entrypoint(root, core_name)
    layout = load_layout(root)
    for key in ('state_dir', 'hub_handoff_dir'):
        layout.path(key).mkdir(parents=True, exist_ok=True)
    layout.path('executor').write_text(sys.executable + '\n', encoding='utf-8')
    layout.path('registry').parent.mkdir(parents=True, exist_ok=True)
    layout.path('registry').write_text(registry_text(layout, core_name), encoding='utf-8')
    (root / harness_layout.POLICY_FILE).write_text(policy_text(layout, core_name), encoding='utf-8')
    template = TEMPLATES / 'project-handoff'
    for name in HANDOFF_NAMES:
        (root / layout.hub_doc_rel(name)).write_bytes((template / name).read_bytes())
    for unit in ('alpha', 'beta'):
        directory = layout.path('projects_dir') / unit
        directory.mkdir(parents=True)
        for name in UNIT_DOCS:
            (directory / name).write_bytes((template / name).read_bytes())
    # The high unit carries a canary: no smoke command may print it without confirmation.
    with open(layout.path('projects_dir') / 'beta' / 'CONTEXT.md', 'a', encoding='utf-8') as handle:
        handle.write('\n' + CANARY + '\n')
    return root, layout


def write_deny_config(layout, settings_rel):
    text = ('version: 1\ndeny_targets:\n  - runtime: claude-code\n    settings_path: %s\n    adapter: claude-code\n'
            % settings_rel)
    layout.path('config').write_text(text, encoding='utf-8')


def settings_rel(layout):
    """The Claude Code settings file next to the layout's skill link directory (<first segment>/settings.json)."""
    return layout.rel('claude_skills_dir').split('/')[0] + '/settings.json'


def expected_rules(root, patterns):
    """Read rules for '<dir>/**' patterns, computed independently of gen_deny: the pattern and its directory."""
    rules = set()
    for pattern in patterns:
        assert pattern.endswith('/**') and '**/' not in pattern
        rules.add('Read(/%s/%s)' % (root, pattern))
        rules.add('Read(/%s/%s)' % (root, pattern[:-3]))
    return sorted(rules)


def manifest(root):
    """Relative path -> content digest ('dir', 'link:<target>' or sha256) for everything under root."""
    root = Path(root)
    result = {}
    for directory, dirnames, filenames in os.walk(root, followlinks=False):
        base = Path(directory)
        for name in dirnames + filenames:
            path = base / name
            relative = path.relative_to(root).as_posix()
            if path.is_symlink():
                result[relative] = 'link:' + os.readlink(path)
            elif path.is_dir():
                result[relative] = 'dir'
            else:
                result[relative] = hashlib.sha256(path.read_bytes()).hexdigest()
    return result


def changes(before, after):
    return sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))


def core_digest(root, core_name):
    """One digest of the copied core code (lib, bin, skills, templates)."""
    core = Path(root) / core_name
    digest = hashlib.sha256()
    for relative, value in sorted(manifest(core).items()):
        if relative.split('/')[0] in lf.CORE_PARTS:
            digest.update(('%s\0%s\n' % (relative, value)).encode('utf-8'))
    return digest.hexdigest()


def bytecode(root):
    return [p for p in Path(root).rglob('*') if p.name == '__pycache__' or p.suffix == '.pyc']


def ops(root, *args, env=None):
    done = subprocess.run([str(Path(root) / harness_layout.ENTRY_NAME), *args], cwd=str(root), env=child_env(env),
                          stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
    value = None
    if done.stdout.count('\n') == 1:
        value = json.loads(done.stdout)
    return done, value


def sm(root, core_name, tool, *args, stdin=None, env=None, cwd=None):
    """Run a session-manager tool directly (its own shebang and entry guard), as a skill does."""
    path = Path(root) / core_name / 'bin' / tool
    return subprocess.run([str(path), *map(str, args)], cwd=str(cwd or root), env=child_env(env),
                          input=stdin, capture_output=True, text=True, timeout=60,
                          stdin=None if stdin is not None else subprocess.DEVNULL)


def isolated_home_env(home):
    """HOME moved to an empty directory; PyYAML stays importable from the caller's user site."""
    return {'HOME': str(home), 'PYTHONUSERBASE': site.getuserbase()}


class SmokeChecks:
    """Mixin for one smoke hub. Subclasses set MODE and CORE_NAME and inherit unittest.TestCase."""
    MODE = 'default'
    CORE_NAME = 'core'

    def setUp(self):
        import tempfile
        self._tmp = tempfile.TemporaryDirectory(prefix='ops-smoke-')
        self.addCleanup(self._tmp.cleanup)
        self.addCleanup(lf.clear_layout_cache)
        self.root, self.layout = build_hub(self._tmp.name, mode=self.MODE, core_name=self.CORE_NAME)
        # bin/ops exports the core's parent as a physical path; generated rules and ledgers use it.
        self.real_root = self.root.resolve()
        self.state = self.layout.rel('state_dir')
        self.core_before = core_digest(self.root, self.CORE_NAME)

    def tearDown(self):
        self.assertEqual(core_digest(self.root, self.CORE_NAME), self.core_before, 'core tree changed')
        self.assertEqual(bytecode(self.root), [], 'bytecode written under the hub')

    def assert_ok(self, done, value, command):
        self.assertEqual(done.returncode, 0, command + ': ' + done.stdout + done.stderr)
        self.assertIsNotNone(value, command + ': ' + done.stdout)
        self.assertNotIn('error', value, command)
        self.assertEqual(value['schema_version'], '2.0')
        self.assertNotIn(CANARY, done.stdout + done.stderr)

    def assert_under_state(self, paths, allowed=()):
        for path in paths:
            if path in allowed:
                continue
            self.assertTrue(path == self.state or path.startswith(self.state + '/'), path + ' is outside ' + self.state)

    def test_layout_and_entrypoint(self):
        expected = lf.LEGACY_OVERRIDE if self.MODE == 'legacy' else {}
        for key, value in expected.items():
            if key != 'allow_core_writes':
                self.assertEqual(self.layout.rel(key), value)
        # The hub's own copy of the core decides core_rel, core_entry and the reserved paths.
        probe = ('import json, sys; sys.path.insert(0, sys.argv[1]); import harness_layout as h; '
                 'l = h.load_layout(sys.argv[2]); print(json.dumps([l.core_rel(), str(l.core_entry()), list(l.reserved_paths())]))')
        done = subprocess.run([sys.executable, '-B', '-c', probe, str(self.root / self.CORE_NAME / 'lib'), str(self.root)],
                              env=child_env(), capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)
        core_rel, entry, reserved = json.loads(done.stdout)
        self.assertEqual(core_rel, self.CORE_NAME)
        self.assertEqual(Path(entry).resolve(), (self.root / self.CORE_NAME / 'bin' / 'ops').resolve())
        self.assertIn(self.CORE_NAME, reserved)
        self.assertTrue((self.root / self.layout.probe_name()).exists())
        for path in self.layout.reserved_paths():
            self.assertTrue(self.layout.is_reserved(path))

    def test_eight_commands_write_only_scan_outputs(self):
        before = manifest(self.root)
        runs = [
            ('bootstrap', ('bootstrap', '--json')),
            ('context', ('context', 'alpha', '--json')),
            ('read', ('read', 'alpha', 'CONTEXT.md', '--json')),
            ('status', ('status',)),
            ('status show', ('status', 'show', 'alpha')),
            ('scan', ('scan', '--log')),
            ('gen-deny', ('gen-deny',)),
            ('self-check', ('self-check',)),
            ('verify env-contract', ('verify', '--env-contract')),
            ('verify scan', ('verify', '--scan', '--confirmed', SCAN_CONFIRMATION)),
        ]
        values = {}
        for name, args in runs:
            with self.subTest(command=name):
                done, value = ops(self.root, *args)
                self.assert_ok(done, value, name)
                values[name] = value
        self.assertEqual([u['name'] for u in values['bootstrap']['data']['units']], ['alpha', 'beta'])
        self.assertEqual(values['context']['data']['context_status'], 'available')
        self.assertEqual(values['context']['data']['unit_root'], str(self.real_root / self.layout.rel('projects_dir') / 'alpha'))
        self.assertEqual([d['relative_path'] for d in values['context']['data']['handoff_manifest']], list(UNIT_DOCS))
        self.assertIn('## 현재 목표', values['read']['data']['content'])
        self.assertEqual(values['gen-deny']['data']['targets'], [])
        self.assertEqual([c for c in values['self-check']['data']['checks'] if c['level'] == 'fail'], [])
        self.assertEqual({r['id']: r['status'] for r in values['verify env-contract']['data']['results']},
                         {'AT-31': 'pass', 'AT-32': 'pass'})
        self.assertEqual(values['verify scan']['data']['results'][0]['status'], 'pass')
        done, value = ops(self.root, 'context', 'beta', '--json')
        self.assertEqual(done.returncode, 3, done.stdout + done.stderr)
        self.assertEqual(value['error']['code'], 'E_POLICY_BLOCKED')
        self.assertEqual(value['data']['block_reason'], 'confirmation_required')
        self.assertNotIn(CANARY, done.stdout + done.stderr)
        changed = changes(before, manifest(self.root))
        files = sorted(p for p in changed if (self.root / p).is_file())
        self.assertEqual(files, sorted([self.layout.output_rel('registry_report'), self.layout.output_rel('scan_log')]))
        self.assert_under_state(changed)
        report = (self.root / self.layout.output_rel('registry_report')).read_text(encoding='utf-8')
        self.assertTrue(report.startswith(self.layout.report_header_prefix() + values['bootstrap']['registry_revision'] + ' -->'))

    def test_gen_deny_writes_rules_ledger_and_is_idempotent(self):
        settings = settings_rel(self.layout)
        write_deny_config(self.layout, settings)
        before = manifest(self.root)
        done, value = ops(self.root, 'gen-deny')
        self.assert_ok(done, value, 'gen-deny')
        patterns = deny_patterns(self.layout, self.CORE_NAME)
        rules = expected_rules(self.real_root, patterns)
        target = value['data']['targets'][0]
        self.assertEqual((target['enforcement'], target['added'], target['removed']), ('supported', rules, []))
        self.assertEqual(target['settings_path'], str(self.real_root / settings))
        written = json.loads((self.root / settings).read_text(encoding='utf-8'))
        self.assertEqual(sorted(written['permissions']['deny']), rules)
        ledger = json.loads((self.root / self.layout.output_rel('deny_ledger')).read_text(encoding='utf-8'))
        self.assertEqual(sorted(ledger['targets'][str(self.real_root / settings)]['owned']), rules)
        self.assertFalse((self.root / self.layout.output_rel('deny_pending')).exists())
        changed = changes(before, manifest(self.root))
        self.assertIn(settings, changed)
        self.assertIn(self.layout.output_rel('deny_ledger'), changed)
        self.assert_under_state(changed, allowed=(settings, settings.split('/')[0]))
        again, value = ops(self.root, 'gen-deny')
        self.assert_ok(again, value, 'gen-deny again')
        self.assertEqual((value['data']['targets'][0]['added'], value['data']['targets'][0]['removed']), ([], []))
        done, value = ops(self.root, 'self-check')
        self.assert_ok(done, value, 'self-check after gen-deny')
        self.assertEqual([c for c in value['data']['checks'] if c['level'] == 'fail'], [])

    def test_session_manager_tools(self):
        # Without OPS_HUB_ROOT the hub root is the core's physical parent; directories are compared as given.
        hub_dir = self.real_root / self.layout.rel('hub_handoff_dir')
        unit_dir = self.real_root / self.layout.rel('projects_dir') / 'alpha'
        before = manifest(self.root)
        for directory in (self.real_root, hub_dir):
            done = sm(self.root, self.CORE_NAME, 'sm-handoff-target', directory, '--hub')
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertEqual(json.loads(done.stdout), {name: str(hub_dir / name) for name in HANDOFF_NAMES})
        done = sm(self.root, self.CORE_NAME, 'sm-handoff-target', unit_dir)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout), {name: str(unit_dir / name) for name in HANDOFF_NAMES})
        done = sm(self.root, self.CORE_NAME, 'sm-handoff-target', unit_dir, '--hub')
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
        for args in (('sm-ctx4', '--hub'), ('sm-ctx4', 'alpha'), ('sm-decisions', '--hub'), ('sm-brief', '--hub'),
                     ('sm-brief', 'alpha'), ('sm-hub-signals',), ('sm-ctx-size', '--hub'),
                     ('sm-lessons', 'pending', '--lang', 'en')):
            with self.subTest(tool=' '.join(args)):
                done = sm(self.root, self.CORE_NAME, *args)
                self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
                self.assertNotIn(CANARY, done.stdout + done.stderr)
        context = unit_dir / 'CONTEXT.md'
        done = sm(self.root, self.CORE_NAME, 'sm-context-write', context, '--agent', SM_AGENT, '--dry-run',
                  stdin=json.dumps({'append': {'next': ['- [ ] smoke follow-up']}}))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn('- [ ] smoke follow-up', done.stdout)
        done = sm(self.root, self.CORE_NAME, 'sm-logblock', hub_dir / 'SESSION_LOG.md', '--agent', SM_AGENT, '--dry-run',
                  stdin='**목표:** smoke\n**완료:** 없음\n**미완료:** 없음\n**결정:** 없음\n**검증:** smoke\n**요약:** smoke\n')
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        done = sm(self.root, self.CORE_NAME, 'sm-logblock', hub_dir / 'SESSION_LOG.md', '--check')
        self.assertIn(done.returncode, (0, 3), done.stdout + done.stderr)
        done = sm(self.root, self.CORE_NAME, 'sm-registry-sync', unit_dir, '--dry-run')
        self.assertIn(done.returncode, (0, 2), done.stdout + done.stderr)
        self.assertNotIn('Traceback', done.stderr)
        self.assertEqual(changes(before, manifest(self.root)), [])



class SkillLinkChecks:
    """Mixin for the smoke hub that also exercises bin/gen-skill-links (used with SmokeChecks)."""

    def test_skill_links(self):
        home = Path(self._tmp.name) / 'home'
        home.mkdir()
        bundle = self.layout.path('skills_dir') / 'demo' / 'skills' / 'hello'
        bundle.mkdir(parents=True)
        (bundle / 'SKILL.md').write_text('---\nname: hello\ndescription: smoke skill\n---\n', encoding='utf-8')
        tool = self.root / self.CORE_NAME / 'bin' / 'gen-skill-links'
        # The interpreter's own stdlib cache is kept out of HOME so that HOME must stay empty.
        env = dict(isolated_home_env(home), PYTHONDONTWRITEBYTECODE='1')
        first = subprocess.run([str(tool)], cwd=str(self.root), env=child_env(env), stdin=subprocess.DEVNULL,
                               capture_output=True, text=True, timeout=60)
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        expected = {'demo-hello', 'session-manager-opener', 'session-manager-closer', 'session-manager-setup',
                    'session-manager-doctor'}
        for key in ('claude_skills_dir', 'agents_skills_dir'):
            target = self.layout.path(key)
            self.assertEqual({p.name for p in target.iterdir()}, expected)
            for link in target.iterdir():
                self.assertTrue(link.is_symlink())
                self.assertFalse(os.path.isabs(os.readlink(link)), link)
                self.assertTrue((link / 'SKILL.md').is_file(), link)
        second = subprocess.run([str(tool)], cwd=str(self.root), env=child_env(env), stdin=subprocess.DEVNULL,
                                capture_output=True, text=True, timeout=60)
        self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
        self.assertEqual(second.stdout.strip().splitlines()[-1], '변경 0건')
        ledger_text = (self.root / self.layout.output_rel('skill_links')).read_text(encoding='utf-8')
        strings = []
        def collect(value):
            if isinstance(value, dict):
                for key, item in value.items():
                    strings.append(key)
                    collect(item)
            elif isinstance(value, list):
                for item in value:
                    collect(item)
            elif isinstance(value, str):
                strings.append(value)
        collect(json.loads(ledger_text))
        self.assertTrue(strings)
        self.assertEqual([s for s in strings if s.startswith('/')], [])
        self.assertNotIn(str(self.real_root), ledger_text)
        self.assertEqual(list(home.iterdir()), [])

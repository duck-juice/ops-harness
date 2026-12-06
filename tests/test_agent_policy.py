#!/usr/bin/env python3
"""Agent labels under the hub policy (config handoff.agents): judgment order, config checks, and the writers.

The order is the contract: the literal canonical form first, then the built-in rules with the configured
families appended to the alias table, then unknown. Labels and model numbers are synthetic.
"""
from pathlib import Path
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
from sm_support import hub, run, write_config, config_path  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'lib'))
import agent_label as al  # noqa: E402
from harness_config import DEFAULTS, validate_config  # noqa: E402

OPEN = {'policy': 'open', 'families': []}
CLOSED = {'policy': 'closed', 'families': []}
CURSOR_OPEN = {'policy': 'open', 'families': ['cursor']}
CURSOR_CLOSED = {'policy': 'closed', 'families': ['cursor']}
U = 'unknown'   # any unknown label: 'unknown' or 'unknown/<slug>'
# Built-in spellings: under every policy the result is the policy-free label_of result.
BUILTIN = ('Claude', 'Codex GPT-9.1', 'Hermes Agent', 'Grok', 'OpenAI GPT-9.1', 'Claude (Opus 9.2)',
           'claude/opus-9.2', 'gemini/9.1-pro', 'Gemini', 'agy', 'Antigravity (Claude Opus 9.2)',
           'Antigravity (Gemini 9.1 Pro)', 'Codex — 합성 작업 A 정리', 'hermes')

# raw -> expected label per policy (OPEN, CLOSED, CURSOR_OPEN, CURSOR_CLOSED). U is any unknown label.
TABLE = {
    'cursor': ('cursor', U, 'cursor', 'cursor'),
    'Cursor': ('cursor', U, 'cursor', 'cursor'),
    'CURSOR': ('cursor', U, 'cursor', 'cursor'),
    '  Cursor/GPT-9.1  ': ('cursor/gpt-9.1', U, 'cursor/gpt-9.1', 'cursor/gpt-9.1'),
    # a written canonical form is never inferred from its model words: closed refuses an unlisted family there
    'opencode/claude-opus-9.2': ('opencode/claude-opus-9.2', U, 'opencode/claude-opus-9.2', U),
    'example-tool/codex-9.1': ('example-tool/codex-9.1', U, 'example-tool/codex-9.1', U),
    'claude/opus-9.2': ('claude/opus-9.2',) * 4,
    # a built-in family name keeps the written model even when the model word is not a known one
    'codex/o3': ('codex/o3',) * 4,
    'Claude/O3': ('claude/o3',) * 4,
    'codex/claude-opus-9.2': ('codex/claude-opus-9.2',) * 4,
    # ... and is written letter for letter, as is_valid_for and the --check header read it
    'codex/o3--mini-': ('codex/o3--mini-',) * 4,
    'Claude/Opus..9.2-': ('claude/opus..9.2-',) * 4,
    'cursor/o3--mini-': ('cursor/o3--mini-', U, 'cursor/o3--mini-', 'cursor/o3--mini-'),
    'antigravity/claude-opus-9.2': ('antigravity/claude-opus-9.2',) * 4,
    'Cursor (GPT-9.1)': (U, U, 'cursor/gpt-9.1', 'cursor/gpt-9.1'),
    'Cursor GPT-9.1 — 작업 메모': (U, U, 'cursor/gpt-9.1', 'cursor/gpt-9.1'),
    # a configured family named outside the parentheses keeps a Gemini model; without it the built-in rule applies
    'Cursor (Gemini 9.1 Pro)': ('antigravity/gemini-9.1-pro', 'antigravity/gemini-9.1-pro',
                                'cursor/gemini-9.1-pro', 'cursor/gemini-9.1-pro'),
    'Cursor Gemini 9.1 Pro': ('antigravity/gemini-9.1-pro', 'antigravity/gemini-9.1-pro',
                              'cursor/gemini-9.1-pro', 'cursor/gemini-9.1-pro'),
    # ... and comes before a built-in family word outside the parentheses
    'Claude Cursor GPT-9.1': ('claude/gpt-9.1', 'claude/gpt-9.1', 'cursor/gpt-9.1', 'cursor/gpt-9.1'),
    # the harness names still win, and a configured family only inside the parentheses does not
    'Cursor (Antigravity Gemini 9.1 Pro)': ('antigravity/gemini-9.1-pro',) * 4,
    'agy Cursor Gemini 9.1 Pro': ('antigravity/gemini-9.1-pro',) * 4,
    'Gemini 9.1 Pro (Cursor)': ('antigravity/gemini-9.1-pro',) * 4,
    'Claude (Cursor GPT-9.1)': ('claude/gpt-9.1',) * 4,
    'Tool (Cursor GPT-9.1)': (U, U, 'cursor/gpt-9.1', 'cursor/gpt-9.1'),
    # a configured family is read up to its hyphens wherever it is looked for: a longer name is not it
    'Cursor-Pro (GPT-9.1)': (U,) * 4,
    'my-cursor (GPT-9.1)': (U,) * 4,
    'cursor-x GPT-9.1': (U,) * 4,
    'Tool (Cursor-Pro GPT-9.1)': (U,) * 4,
    'Tool (my-cursor GPT-9.1)': (U,) * 4,
    # a built-in family outside the parentheses keeps the built-in result
    'Claude (Gemini 9.1 Pro)': (al.label_of('Claude (Gemini 9.1 Pro)'),) * 4,
    'cursor/gemini-9.1-pro': ('cursor/gemini-9.1-pro', U, 'cursor/gemini-9.1-pro', 'cursor/gemini-9.1-pro'),
    'unknown': (U,) * 4,
    'unknown/x': (U,) * 4,
    'unknown/claude-opus-9.2': (U,) * 4,
    # a reserved word that is not a family name goes to the free-form rules
    'gemini/9.1-pro': (al.label_of('gemini/9.1-pro'),) * 4,
    'agy/gpt-9.1': (al.label_of('agy/gpt-9.1'),) * 4,
    # family length 2 and 32 are canonical; 1 and 33 are not
    'ab': ('ab', U, 'ab', U),
    'a' + 'b' * 31: ('a' + 'b' * 31, U, 'a' + 'b' * 31, U),
    'a': (U,) * 4,
    'a' + 'b' * 32: (U,) * 4,
    '9tool': (U,) * 4,
    'tool-x/gpt-9.1': ('tool-x/gpt-9.1', U, 'tool-x/gpt-9.1', U),
    'tool/a/b': (U,) * 4,
    'cursor/a/b': (U, U, 'cursor', 'cursor'),
    # reserved words go to the built-in rules even when the policy is open
    'agy': ('antigravity',) * 4,
    'gemini': ('antigravity/gemini',) * 4,
    'hermes/qwen-9.1': ('hermes/qwen-9.1',) * 4,
    'grok': ('grok',) * 4,
}


HYPHEN_OPEN = {'policy': 'open', 'families': ['claude-code', 'codex-cli', 'agy-helper']}
HYPHEN_CLOSED = {'policy': 'closed', 'families': ['claude-code', 'codex-cli', 'agy-helper']}
# Configured names with hyphens, outside the parentheses, are read whole (a hyphen does not end the name).
# raw -> (OPEN, HYPHEN_OPEN, HYPHEN_CLOSED); OPEN is the result without configured families.
HYPHEN_TABLE = {
    'Claude-Code (Opus 9.2)': ('claude/opus-9.2', 'claude-code/opus-9.2', 'claude-code/opus-9.2'),
    'agy-helper (GPT-9.1)': ('antigravity/gpt-9.1', 'agy-helper/gpt-9.1', 'agy-helper/gpt-9.1'),
    'Codex-CLI GPT-9.1': ('codex/gpt-9.1', 'codex-cli/gpt-9.1', 'codex-cli/gpt-9.1'),
    'Claude-Code Gemini 9.1 Pro': ('antigravity/claude-gemini-9.1-pro', 'claude-code/gemini-9.1-pro',
                                   'claude-code/gemini-9.1-pro'),
    # a harness name written apart from the configured name still makes it the harness
    'agy agy-helper (GPT-9.1)': ('antigravity/gpt-9.1',) * 3,
    'Claude-Code (Antigravity Opus 9.2)': ('antigravity/opus-9.2',) * 3,
    # only inside the parentheses: the harness triggers and the built-in aliases come first
    'Tool (Claude-Code Opus 9.2)': ('claude/opus-9.2',) * 3,
    'Gemini 9.1 Pro (Claude-Code)': ('antigravity/gemini-9.1-pro',) * 3,
    # a longer name is not the configured name
    'Claude-Code-X (Opus 9.2)': ('claude/opus-9.2',) * 3,
}


def policies():
    return (OPEN, CLOSED, CURSOR_OPEN, CURSOR_CLOSED)


class JudgmentOrder(unittest.TestCase):
    def test_table_under_each_policy(self):
        for raw, wants in TABLE.items():
            for policy, want in zip(policies(), wants):
                with self.subTest(raw=raw, policy=policy):
                    got = al.label_for(raw, policy)
                    if want == U:
                        self.assertTrue(got == U or got.startswith(U + '/'), got)
                        self.assertFalse(al.is_valid_for(got, policy))
                    else:
                        self.assertEqual(got, want)
                        self.assertTrue(al.is_valid_for(got, policy), got)

    def test_hyphenated_configured_families(self):
        for raw, wants in HYPHEN_TABLE.items():
            for policy, want in zip((OPEN, HYPHEN_OPEN, HYPHEN_CLOSED), wants):
                with self.subTest(raw=raw, policy=policy):
                    got = al.label_for(raw, policy)
                    self.assertEqual(got, want)
                    self.assertTrue(al.is_valid_for(got, policy), got)
            # without configured families the result is the policy-free one
            self.assertEqual(wants[0], al.label_of(raw))

    def test_free_form_without_families_is_the_policy_free_result(self):
        # Step 2 with no configured families is the built-in rule unchanged.
        for raw in [r for r in TABLE if not al._CANONICAL.fullmatch(r.strip().lower())] + list(HYPHEN_TABLE):
            for policy in (OPEN, CLOSED):
                with self.subTest(raw=raw, policy=policy):
                    self.assertEqual(al.normalize_for(raw, policy), al.normalize(raw))

    def test_written_canonical_forms_are_not_inferred(self):
        self.assertEqual(al.normalize_for('codex/o3', CLOSED), ('codex', 'o3'))
        self.assertEqual(al.normalize('codex/o3'), ('codex', None))      # the policy-free result is unchanged
        self.assertEqual(al.normalize_for('opencode/claude-opus-9.2', CLOSED)[0], 'unknown')
        self.assertEqual(al.normalize_for('opencode/claude-opus-9.2', OPEN), ('opencode', 'claude-opus-9.2'))
        self.assertEqual(al.normalize_for('unknown/claude-opus-9.2', OPEN)[0], 'unknown')

    def test_brief_examples(self):
        self.assertEqual(al.label_for('cursor'), 'cursor')                 # default policy is open
        self.assertEqual(al.label_for('Cursor/GPT-9.1', OPEN), 'cursor/gpt-9.1')
        self.assertEqual(al.label_for('opencode/claude-opus-9.2', OPEN), 'opencode/claude-opus-9.2')
        self.assertEqual(al.label_for('claude/opus-9.2', OPEN), 'claude/opus-9.2')
        self.assertTrue(al.label_for('Cursor (GPT-9.1)', OPEN).startswith('unknown'))
        self.assertTrue(al.label_for('unknown/x', OPEN).startswith('unknown'))
        self.assertTrue(al.label_for('gemini/9.1-pro', OPEN).startswith('antigravity'))
        for policy in (CURSOR_OPEN, CURSOR_CLOSED):
            self.assertEqual(al.label_for('Cursor (GPT-9.1)', policy), 'cursor/gpt-9.1')
            self.assertEqual(al.label_for('Cursor', policy), 'cursor')
        self.assertTrue(al.label_for('cursor', CLOSED).startswith('unknown'))

    def test_builtin_results_do_not_depend_on_the_policy(self):
        for raw in BUILTIN:
            for policy in policies():
                with self.subTest(raw=raw, policy=policy):
                    self.assertEqual(al.label_for(raw, policy), al.label_of(raw))

    def test_builtin_names_in_families_have_no_effect(self):
        policy = {'policy': 'open', 'families': ['claude', 'gemini', 'agy', 'cursor', 'cursor']}
        self.assertEqual(al.agents_policy(policy).families, ('cursor',))
        for raw in BUILTIN:
            with self.subTest(raw=raw):
                self.assertEqual(al.label_for(raw, policy), al.label_of(raw))

    def test_policy_free_functions_are_unchanged(self):
        self.assertEqual(al.FAMILIES, ('claude', 'codex', 'hermes', 'antigravity', 'grok', 'openai'))
        self.assertTrue(al.label_of('cursor').startswith('unknown'))
        self.assertFalse(al.is_valid('cursor'))
        self.assertEqual(al.format('cursor', 'gpt-9.1'), 'unknown/gpt-9.1')

    def test_validity(self):
        cases = {
            'cursor': (True, False, True, True),
            'cursor/gpt-9.1': (True, False, True, True),
            'claude/opus-9.2': (True,) * 4,
            'antigravity/gemini-9.1-pro': (True,) * 4,
            'ab': (True, False, True, False),
            'a': (False,) * 4,
            'a' + 'b' * 31: (True, False, True, False),
            'a' + 'b' * 32: (False,) * 4,
            '9tool': (False,) * 4,
            'Cursor': (False,) * 4,
            'cursor/GPT': (False,) * 4,
            'cursor/a/b': (False,) * 4,
            'unknown': (False,) * 4,
            'unknown/x': (False,) * 4,
            'cursor/': (False,) * 4,
            '': (False,) * 4,
            None: (False,) * 4,
        }
        for label, wants in cases.items():
            for policy, want in zip(policies(), wants):
                with self.subTest(label=label, policy=policy):
                    self.assertIs(al.is_valid_for(label, policy), want)

    def test_header_pattern_matches_validity(self):
        import re
        for policy in policies():
            pattern = re.compile(r'^(?:%s)(?:/[a-z0-9][a-z0-9.\-]*)?$' % al.family_pattern(policy))
            for label in ('cursor', 'cursor/gpt-9.1', 'claude', 'codex/gpt-9.1', 'codex/o3--mini-', 'ab', 'unknown',
                          'unknown/x', 'unknown-tool', 'Cursor', '9tool', 'a', 'cursor/a/b'):
                with self.subTest(label=label, policy=policy):
                    self.assertEqual(bool(pattern.match(label)), al.is_valid_for(label, policy))


class AgentsConfig(unittest.TestCase):
    def config(self, agents):
        return validate_config({'handoff': {'agents': agents}})

    def test_default(self):
        self.assertEqual(DEFAULTS['handoff']['agents'], {'policy': 'open', 'families': []})
        self.assertEqual(validate_config({})['handoff']['agents'], {'policy': 'open', 'families': []})
        self.assertEqual(self.config({'policy': 'closed'})['handoff']['agents'],
                         {'policy': 'closed', 'families': []})

    def test_accepted_families(self):
        names = ['cursor', 'cursor', 'claude', 'tool-x', 'ab', 'a' + 'b' * 31]
        self.assertEqual(self.config({'families': names})['handoff']['agents']['families'], names)
        self.config({'families': ['t%02d' % i for i in range(64)]})

    def test_rejected(self):
        bad = [{'policy': 'strict'}, {'policy': ''}, {'policy': 1}, {'families': 'cursor'},
               {'families': ['Cursor']}, {'families': ['unknown']}, {'families': ['a']},
               {'families': ['a' + 'b' * 32]}, {'families': ['9tool']}, {'families': ['to ol']},
               {'families': [1]}, {'families': ['t%02d' % i for i in range(65)]}, {'other': 1}, []]
        for agents in bad:
            with self.subTest(agents=agents):
                with self.assertRaises(ValueError):
                    self.config(agents)


BODY = '**목표:** t\n**요약:** t\n'


class Writers(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = hub(Path(self.tmp.name) / 'hub', config={'handoff': {'lock_timeout_seconds': 10}})
        self.log = self.root / 'alpha/SESSION_LOG.md'
        self.context = self.root / 'alpha/CONTEXT.md'

    def tearDown(self):
        self.tmp.cleanup()

    def agents(self, **agents):
        write_config(self.root, 'handoff:\n  agents: %s\n' % agents)

    def logblock(self, agent, *extra):
        return run(self.root, 'sm-logblock', self.log, '--agent', agent, '--at', '2030-01-01 10:00', *extra,
                   stdin=BODY)

    def context_write(self, agent):
        return run(self.root, 'sm-context-write', self.context, '--agent', agent,
                   stdin='{"append":{"next":["- [ ] synthetic"]}}')

    def check(self, top=1):
        return run(self.root, 'sm-logblock', self.log, '--check', '--top', str(top))

    def test_open_accepts_other_agents_and_check_reads_them(self):
        for agent, label in (('cursor', 'cursor'), ('OpenCode/Claude-Opus-9.2', 'opencode/claude-opus-9.2')):
            r = self.logblock(agent)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stdout.strip(), '### 2030-01-01 10:00 | ' + label)
        self.assertEqual(self.check(2).returncode, 0)
        r = self.context_write('cursor/gpt-9.1')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('| cursor/gpt-9.1', self.context.read_text())

    def test_open_refusal_names_the_canonical_form(self):
        before = self.log.read_bytes()
        r = self.logblock('Cursor (GPT-9.1)')
        self.assertEqual(r.returncode, 3)
        self.assertIn('소문자 정규형 `<도구이름>` 또는 `<도구이름>/<모델>`', r.stderr)
        self.assertNotIn('_FAMILY_ALIASES', r.stderr)
        self.assertEqual(self.log.read_bytes(), before)
        r = self.logblock('Cursor (GPT-9.1)', '--dry-run')
        self.assertEqual(r.returncode, 3)

    def test_closed_refuses_until_the_family_is_configured(self):
        self.agents(policy='closed')
        before = (self.log.read_bytes(), self.context.read_bytes())
        r = self.logblock('cursor', '--dry-run')
        self.assertEqual(r.returncode, 3)
        self.assertIn('`handoff.agents.families`', r.stderr)
        self.assertNotIn('_FAMILY_ALIASES', r.stderr)
        self.assertEqual(self.logblock('cursor').returncode, 3)
        r = self.context_write('cursor')
        self.assertEqual(r.returncode, 2)
        self.assertIn('handoff.agents.families', r.stderr)
        self.assertEqual((self.log.read_bytes(), self.context.read_bytes()), before)
        # Built-in families keep working under closed.
        self.assertEqual(self.logblock('Codex').returncode, 0)
        # A header written while the hub was open no longer passes the closed check.
        self.log.write_text('# SESSION LOG\n\n---\n### 2030-01-01 10:00 | cursor\n\n' + BODY)
        self.assertEqual(self.check().returncode, 3)
        self.agents(policy='closed', families=['cursor'])
        self.assertEqual(self.check().returncode, 0)
        r = self.logblock('Cursor (GPT-9.1)')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), '### 2030-01-01 10:00 | cursor/gpt-9.1')
        self.assertEqual(self.check(2).returncode, 0)
        r = self.context_write('Cursor (GPT-9.1)')
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_closed_refuses_an_unlisted_canonical_family_instead_of_its_model_words(self):
        self.agents(policy='closed', families=['cursor'])
        before = (self.log.read_bytes(), self.context.read_bytes())
        for agent in ('opencode/claude-opus-9.2', 'example-tool/gemini-9.1-pro'):
            with self.subTest(agent=agent):
                r = self.logblock(agent, '--dry-run')
                self.assertEqual(r.returncode, 3, r.stdout)
                self.assertIn('`handoff.agents.families`', r.stderr)
                self.assertEqual(self.context_write(agent).returncode, 2)
        self.assertEqual((self.log.read_bytes(), self.context.read_bytes()), before)
        r = self.logblock('cursor/gemini-9.1-pro')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), '### 2030-01-01 10:00 | cursor/gemini-9.1-pro')

    def test_builtin_canonical_form_keeps_its_model(self):
        for agents in ({'policy': 'open'}, {'policy': 'closed'}):
            with self.subTest(agents=agents):
                self.agents(**agents)
                for agent in ('codex/o3', 'codex/o3--mini-'):
                    r = self.logblock(agent)
                    self.assertEqual(r.returncode, 0, r.stderr)
                    self.assertEqual(r.stdout.strip(), '### 2030-01-01 10:00 | ' + agent)
                    self.assertEqual(self.check().returncode, 0)

    def test_hyphenated_configured_family_in_the_writer(self):
        self.agents(policy='closed', families=['claude-code', 'agy-helper'])
        for agent, label in (('Claude-Code (Opus 9.2)', 'claude-code/opus-9.2'),
                             ('agy-helper (GPT-9.1)', 'agy-helper/gpt-9.1')):
            with self.subTest(agent=agent):
                r = self.logblock(agent)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(r.stdout.strip(), '### 2030-01-01 10:00 | ' + label)
        self.assertEqual(self.check(2).returncode, 0)

    def test_header_inputs_refuse_every_line_break(self):
        # str.splitlines() also breaks at U+0085, U+2028 and U+2029; a header input never carries them.
        before = self.log.read_bytes()
        for mark in ('\u0085', '\u2028', '\u2029'):
            for option, value in (('--title', 'a' + mark + '### 2030-01-01 11:00 | claude'),
                                  ('--agent', 'codex' + mark + 'x'), ('--at', '2030-01-01 10:00' + mark)):
                with self.subTest(mark=mark, option=option):
                    given = {'--agent': 'codex', '--at': '2030-01-01 10:00', option: value}
                    args = [item for pair in given.items() for item in pair]
                    r = run(self.root, 'sm-logblock', self.log, *args, stdin=BODY)
                    self.assertEqual(r.returncode, 2, r.stdout)
                    self.assertIn('개행·제어문자', r.stderr)
        self.assertEqual(self.log.read_bytes(), before)
        self.assertEqual(self.check().returncode, 0)

    def test_check_never_accepts_unknown(self):
        self.log.write_text('# SESSION LOG\n\n---\n### 2030-01-01 10:00 | unknown/x\n\n' + BODY)
        self.assertEqual(self.check().returncode, 3)
        r = self.logblock('Cursor (GPT-9.1)', '--force-unknown')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.check().returncode, 3)

    def test_antigravity_models_are_not_limited(self):
        for agent in ('Antigravity (Gemini 9.1 Pro)', 'Antigravity (Claude Opus 9.2)', 'Gemini 3.6 Flash',
                      'Antigravity (Claude Opus 9.2) Gemini 9.1 Pro'):
            with self.subTest(agent=agent):
                r = self.logblock(agent)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(r.stdout.strip(), '### 2030-01-01 10:00 | ' + al.label_of(agent))
        self.assertEqual(self.check(4).returncode, 0)
        source = (ROOT / 'bin' / 'sm-logblock').read_text(encoding='utf-8')
        self.assertNotIn('AGY_LIVE_MODELS', source)


class Label(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = hub(Path(self.tmp.name) / 'hub')

    def tearDown(self):
        self.tmp.cleanup()

    def label(self, *args, env=None):
        return run(self.root, 'sm-label', *args, env=env)

    def test_follows_the_hub_policy(self):
        r = self.label('--strict', 'Cursor/GPT-9.1')
        self.assertEqual((r.returncode, r.stdout.strip()), (0, 'cursor/gpt-9.1'), r.stderr)
        self.assertNotIn('기본 정책', r.stderr)
        write_config(self.root, 'handoff:\n  agents: {policy: closed}\n')
        r = self.label('--strict', 'cursor')
        self.assertEqual(r.returncode, 3)
        self.assertIn('`handoff.agents.families`', r.stderr)
        self.assertNotIn('_FAMILY_ALIASES', r.stderr)
        self.assertEqual(self.label('--strict', 'Codex').returncode, 0)
        write_config(self.root, 'handoff:\n  agents: {policy: closed, families: [cursor]}\n')
        r = self.label('--strict', 'Cursor (GPT-9.1)')
        self.assertEqual((r.returncode, r.stdout.strip()), (0, 'cursor/gpt-9.1'), r.stderr)

    def test_open_refusal_names_the_canonical_form(self):
        r = self.label('--strict', 'Cursor (GPT-9.1)')
        self.assertEqual(r.returncode, 3)
        self.assertIn('소문자 정규형 `<도구이름>` 또는 `<도구이름>/<모델>`', r.stderr)
        self.assertNotIn('_FAMILY_ALIASES', r.stderr)

    def test_closed_refuses_an_unlisted_canonical_family(self):
        write_config(self.root, 'handoff:\n  agents: {policy: closed}\n')
        r = self.label('--strict', 'opencode/claude-opus-9.2')
        self.assertEqual(r.returncode, 3, r.stdout)
        r = self.label('--strict', 'codex/o3')
        self.assertEqual((r.returncode, r.stdout.strip()), (0, 'codex/o3'), r.stderr)

    def test_name_and_stamp_refuse_every_line_break(self):
        for mark in ('\u0085', '\u2028', '\u2029'):
            with self.subTest(mark=mark):
                self.assertEqual(self.label('codex' + mark + 'x').returncode, 2)
                self.assertEqual(self.label('--header', '--at', '2030-01-01 10:00' + mark, 'codex').returncode, 2)

    def test_missing_config_is_the_default_policy(self):
        config_path(self.root).unlink()
        r = self.label('--strict', 'cursor')
        self.assertEqual((r.returncode, r.stdout.strip()), (0, 'cursor'), r.stderr)
        self.assertNotIn('기본 정책', r.stderr)

    def test_unreadable_hub_or_config_falls_back_to_the_default_with_one_line(self):
        empty = Path(self.tmp.name) / 'not-a-hub'
        empty.mkdir()
        write_config(self.root, 'handoff:\n  agents: {policy: strict}\n')
        for env in ({'OPS_HUB_ROOT': str(empty)}, None):
            with self.subTest(env=env):
                r = self.label('--strict', 'cursor', env=env)
                self.assertEqual((r.returncode, r.stdout.strip()), (0, 'cursor'), r.stderr)
                notes = [line for line in r.stderr.splitlines() if '기본 정책' in line]
                self.assertEqual(len(notes), 1, r.stderr)
                r = self.label('--strict', '(초기화)', env=env)
                self.assertEqual(r.returncode, 3)


if __name__ == '__main__':
    unittest.main()

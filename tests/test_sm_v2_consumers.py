#!/usr/bin/env python3
"""SM-V01: real CLI integration plus adversarial producer fixtures (paths from the test layout).

Producer stubs replace bin/ops in a full core copy inside the hub; the SM tools run from that copy.
"""
import json
import os
from pathlib import Path
import tempfile
import unittest
from sm_support import (hub, unit, run, ops, copy_core, registry, registry_path, hub_doc, hub_layout,
                        output_path, write_config, CONTEXT, CANARY, BODY, snapshot)
from harness_layout import OVERRIDE_NAME  # noqa: E402  (sm_support puts lib/ on sys.path)


class Consumers(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = hub(Path(self.tmp.name) / 'hub')

    def tearDown(self):
        self.tmp.cleanup()

    def test_real_cli_context_four_sections_and_decisions(self):
        before = snapshot([registry_path(self.root)])
        r = run(self.root, 'sm-ctx4', 'alpha')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('safe goal', r.stdout)
        self.assertIn('nested', r.stdout)
        self.assertNotIn('old done', r.stdout)
        self.assertNotIn('summary', r.stdout)
        r = run(self.root, 'sm-decisions', 'alpha')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('D-0001', r.stdout)
        self.assertIn('only one range', r.stdout)
        self.assertNotIn('D-0002', r.stdout)
        self.assertEqual(snapshot([registry_path(self.root)]), before)

    def test_superseded_warning_is_visible_but_not_a_current_summary(self):
        path = self.root / 'alpha/DECISIONS.md'
        path.write_text(path.read_text().replace('**상태:** 대체됨(→D-0003)', '**상태:** 대체됨(→D-0003)\n⚠ historical review needed'))
        r = run(self.root, 'sm-brief', 'alpha')
        self.assertEqual(r.returncode, 0, r.stderr)
        current = next(line for line in r.stdout.splitlines() if line.startswith('**주요 결정:**'))
        self.assertNotIn('D-0002', current)
        self.assertIn('D-0002', r.stdout)
        self.assertIn('only one range', current)

    def test_AT35_restrictions_external_instructions_and_shared_labels(self):
        registry(self.root, [unit('alpha', sensitivity='med', instructions='external', restrictions=['synthetic remaining restriction'], handoff_docs=['CONTEXT.md','DECISIONS.md','SESSION_LOG.md'])])
        envelope = json.loads(ops(self.root, 'context', 'alpha', '--json').stdout)
        self.assertEqual(envelope['data']['restrictions'], ['synthetic remaining restriction'])
        self.assertEqual(envelope['data']['instructions'], 'external')
        write_config(self.root, 'handoff:\n  labels:\n    goal: Target\n    session_goal: "**Intent:**"\n    summary: "**Recap:**"\n')
        path = self.root / 'alpha/CONTEXT.md'
        path.write_text(CONTEXT.replace('현재 목표', 'Target') + '\n## Target duplicate\nDUPLICATE-EXCLUDED\n')
        r = run(self.root, 'sm-ctx4', 'alpha')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('safe goal', r.stdout)
        self.assertNotIn('DUPLICATE-EXCLUDED', r.stdout)
        log = self.root / 'alpha/SESSION_LOG.md'
        r = run(self.root, 'sm-logblock', log, '--agent', 'Codex', stdin='**Intent:** fixture\n**Recap:** label test\n')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('**Recap:** label test', log.read_text())

    def test_AT44_section_real_cli_and_absent(self):
        r = run(self.root, 'sm-read', 'alpha', '--path', 'CONTEXT.md', '--section', '다음 할 일')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(r.stdout.startswith('## 다음 할 일'))
        self.assertNotIn('safe goal', r.stdout)
        r = run(self.root, 'sm-read', 'alpha', '--path', 'CONTEXT.md', '--section', '없는 섹션')
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(r.stdout, '')
        self.assertIn('E_BODY_READ_ERROR', r.stderr)

    def test_high_deny_undeclared_archive_and_oversize_no_canary(self):
        protected = self.root / 'alpha/CONTEXT.md'
        protected.write_text(CONTEXT.replace('safe goal', CANARY))
        for overrides in ({'sensitivity': 'high'}, {'do_not_read': ['alpha/CONTEXT.md']}):
            registry(self.root, [unit('alpha', **overrides)])
            r = run(self.root, 'sm-ctx4', 'alpha')
            self.assertNotEqual(r.returncode, 0, r.stdout)
            self.assertNotIn(CANARY, r.stdout + r.stderr)
        registry(self.root, [unit('alpha')])
        (self.root / 'alpha/DECISIONS.archive.md').write_text(CANARY)
        r = run(self.root, 'sm-decisions', 'alpha', '--archive')
        self.assertNotEqual(r.returncode, 0)
        self.assertNotIn(CANARY, r.stdout + r.stderr)
        protected.write_text(CANARY * 20000)
        r = run(self.root, 'sm-ctx4', 'alpha')
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('over_limit', r.stderr)
        self.assertEqual(r.stdout, '')

    def test_missing_root_none_and_no_filename_guess(self):
        registry(self.root, [unit('missing')])
        r = run(self.root, 'sm-ctx4', 'missing')
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('missing_root', r.stderr)
        registry(self.root, [unit('alpha', handoff_docs=[])])
        (self.root / 'alpha/CONTEXT.md').write_text(CONTEXT.replace('safe goal', CANARY))
        r = run(self.root, 'sm-ctx4', 'alpha')
        self.assertNotEqual(r.returncode, 0)
        self.assertNotIn(CANARY, r.stdout + r.stderr)
        r = run(self.root, 'sm-brief', 'alpha')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('none', r.stdout)
        self.assertNotIn(CANARY, r.stdout + r.stderr)

    def test_high_confirmation_per_read_in_core_ledger(self):
        registry(self.root, [unit('alpha', sensitivity='high')])
        r = run(self.root, 'sm-brief', 'alpha', '--confirm-high', 'alpha handoff read for synthetic session')
        self.assertEqual(r.returncode, 0, r.stderr)
        rows = [json.loads(s) for s in output_path(self.root, 'high_confirm').read_text().splitlines()]
        self.assertEqual([x['command'] for x in rows], ['context', 'read', 'read', 'read'])
        self.assertTrue(all(x['unit'] == 'alpha' for x in rows))
        self.assertIn('high 확인 기록', r.stdout)
        self.assertIn('alpha handoff read', r.stdout)

    def test_Q4_hub_separate_and_basis(self):
        (self.root / 'alpha/CONTEXT.md').write_text(CANARY)
        r = run(self.root, 'sm-ctx4', '--hub')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('safe goal', r.stdout)
        self.assertNotIn(CANARY, r.stdout)
        r = run(self.root, 'sm-brief', '--hub')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('허브 기준:** 없음(정보)', r.stdout)

    def test_Q4_symlink_canaries_and_basis_policy_boundary(self):
        registry(self.root, [unit('alpha', sensitivity='high')])
        canary = self.root / 'alpha/CONTEXT.md'
        canary.write_text(CONTEXT.replace('safe goal', CANARY))
        hub_context = hub_doc(self.root, 'CONTEXT.md')
        original = hub_context.read_bytes()
        hub_context.unlink()
        hub_context.symlink_to(canary)
        for tool in ('sm-ctx4', 'sm-brief'):
            r = run(self.root, tool, '--hub')
            self.assertNotEqual(r.returncode, 0)
            self.assertEqual(r.stdout, '')
            self.assertNotIn(CANARY, r.stdout + r.stderr)
        hub_context.unlink()
        hub_context.write_bytes(original)
        policy = self.root / 'AGENTS.md'
        policy.unlink()
        policy.symlink_to(canary)
        r = run(self.root, 'sm-brief', '--hub')
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(r.stdout, '')
        self.assertNotIn(CANARY, r.stdout + r.stderr)
        hub_log = hub_doc(self.root, 'SESSION_LOG.md')
        before = hub_log.read_bytes()
        r = run(self.root, 'sm-logblock', hub_log, '--agent', 'Codex', stdin=BODY)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(hub_log.read_bytes(), before)
        self.assertNotIn(CANARY, r.stdout + r.stderr)

    def test_Q4_default_deny_normal_file_no_canary(self):
        registry(self.root, [unit('alpha')], default_deny=[hub_layout(self.root).hub_doc_rel('CONTEXT.md')])
        hub_doc(self.root, 'CONTEXT.md').write_text(CONTEXT.replace('safe goal', CANARY))
        r = run(self.root, 'sm-ctx4', '--hub')
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('E_POLICY_BLOCKED', r.stderr)
        self.assertEqual(r.stdout, '')
        self.assertNotIn(CANARY, r.stdout + r.stderr)

    def test_Q4_policy_hardlink_is_rejected(self):
        canary = self.root / 'alpha/CONTEXT.md'
        canary.write_text(CONTEXT.replace('safe goal', CANARY))
        policy = self.root / 'AGENTS.md'
        policy.unlink()
        os.link(canary, policy)
        r = run(self.root, 'sm-brief', '--hub')
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('E_POLICY_BLOCKED', r.stderr)
        self.assertEqual(r.stdout, '')
        self.assertNotIn(CANARY, r.stdout + r.stderr)

    def test_Q4_hub_handoff_directory_symlink_canary(self):
        handoff_dir = hub_layout(self.root).path('hub_handoff_dir')
        moved = Path(self.tmp.name) / 'synthetic-hub-handoff'
        handoff_dir.rename(moved)
        (moved / 'CONTEXT.md').write_text(CONTEXT.replace('safe goal', CANARY))
        handoff_dir.symlink_to(moved, target_is_directory=True)
        r = run(self.root, 'sm-ctx4', '--hub')
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(r.stdout, '')
        self.assertNotIn(CANARY, r.stdout + r.stderr)

    def test_failure_envelope_exit_command_major_and_no_fallback(self):
        # Stub is limited to malformed producer tests; happy paths above use real CLI.
        core = copy_core(self.root)
        producer = core / 'bin/ops'
        original = producer.read_bytes()
        for revision in ('1.0', '3.0', None):
            envelope = dict(schema_version=revision, command='bootstrap', registry_revision='sha256:'+'0'*64,
                            data={'units': []}, warnings=[])
            producer.write_text('#!/usr/bin/env python3\nimport json\nprint(' + repr(json.dumps(envelope)) + ')\n')
            r = run(self.root, 'sm-ctx4', 'alpha', core=core)
            self.assertNotEqual(r.returncode, 0)
            self.assertEqual(r.stdout, '')
        envelope['schema_version'], envelope['command'] = '2.0', 'context'
        producer.write_text('#!/usr/bin/env python3\nprint(' + repr(json.dumps(envelope)) + ')\n')
        r = run(self.root, 'sm-ctx4', 'alpha', core=core)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('command mismatch', r.stderr)
        producer.write_text('#!/usr/bin/env python3\nprint(' + repr(json.dumps(dict(envelope, command='bootstrap'))) + ')\nraise SystemExit(70)\n')
        r = run(self.root, 'sm-brief', 'alpha', core=core)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(r.stdout, '')
        producer.write_bytes(original)

    def test_malicious_failure_code_never_echoed(self):
        core = copy_core(self.root)
        producer = core / 'bin/ops'
        envelope = dict(schema_version='2.0', command='bootstrap', error={'code':CANARY, 'message':CANARY})
        producer.write_text('#!/usr/bin/env python3\nprint(' + repr(json.dumps(envelope)) + ')\nraise SystemExit(3)\n')
        r = run(self.root, 'sm-brief', 'alpha', core=core)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(r.stdout, '')
        self.assertNotIn(CANARY, r.stdout + r.stderr)

    def test_context_then_body_replacement_real_read_rejects(self):
        # Concurrent actor replaces the file after context. No runtime hook added.
        core = copy_core(self.root)
        producer = core / 'bin/ops'
        producer.rename(producer.with_name('ops-real'))
        outside = Path(self.tmp.name) / 'outside'
        outside.write_text(CONTEXT.replace('safe goal', CANARY))
        producer.write_text('''#!/usr/bin/env python3
import os, subprocess, sys
from pathlib import Path
p=Path(__file__)
r=subprocess.run([str(p.with_name('ops-real'))]+sys.argv[1:],capture_output=True)
if sys.argv[1]=='context' and r.returncode==0:
    body=Path(os.environ['OPS_HUB_ROOT'])/'alpha/CONTEXT.md'
    body.unlink()
    body.symlink_to(%r)
sys.stdout.buffer.write(r.stdout)
sys.stderr.buffer.write(r.stderr)
raise SystemExit(r.returncode)
''' % str(outside))
        producer.chmod(0o755)
        r = run(self.root, 'sm-ctx4', 'alpha', core=core)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(r.stdout, '')
        self.assertNotIn(CANARY, r.stdout + r.stderr)

    def test_review_queue_override_cannot_read_other_or_undeclared_body(self):
        path = self.root / 'alpha/CONTEXT.md'
        path.write_text(CONTEXT + '\n- [ ] ' + CANARY + '\n')
        # A raw path override used to directly read any file. It now requires
        # an explicit handoff declaration in this exact source unit.
        other = Path(self.tmp.name) / 'review-request-reports.md'
        other.write_text('- [ ] ' + CANARY + '\n')
        r = run(self.root, 'sm-brief', 'alpha', env={'SM_REVIEW_REPORTS_PATH': str(other)})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('검토 큐 조회 실패', r.stdout)
        self.assertNotIn(CANARY, r.stdout + r.stderr)

    def test_signals_real_v2_and_cli_failure(self):
        r = run(self.root, 'sm-hub-signals')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('unit 1', r.stdout)
        hub_layout(self.root).path('executor').write_text('/nonexistent/executor\n')
        r = run(self.root, 'sm-hub-signals')
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(r.stdout, '')

    def test_AT48_config_invalid_bootstrap_still_success_consumer_explicit(self):
        config = hub_layout(self.root).path('config')
        for contents in ('unknown_key: true\n', 'handoff: [invalid\n'):
            config.write_text(contents)
            self.assertEqual(ops(self.root, 'bootstrap', '--json').returncode, 0)
            r = run(self.root, 'sm-ctx4', 'alpha')
            self.assertNotEqual(r.returncode, 0)
            self.assertEqual(r.stdout, '')
            self.assertIn('E_CONFIG_INVALID', r.stderr)
        config.unlink()
        r = run(self.root, 'sm-ctx4', 'alpha')
        self.assertEqual(r.returncode, 0, r.stderr)
        # A broken hub layout override is a registry-level error, never a fallback to defaults.
        override = self.root / OVERRIDE_NAME
        original = override.read_bytes() if override.exists() else None
        override.write_bytes((original or b'') + b'unknown_layout_key=x\n')
        for tool in ('sm-ctx4', 'sm-handoff-target'):
            with self.subTest(tool=tool):
                r = run(self.root, tool, 'alpha' if tool == 'sm-ctx4' else self.root)
                self.assertNotEqual(r.returncode, 0)
                self.assertEqual(r.stdout, '')
                self.assertIn('E_REGISTRY_INVALID: hub layout is invalid', r.stderr)
        if original is None:
            override.unlink()
        else:
            override.write_bytes(original)
        self.assertEqual(run(self.root, 'sm-ctx4', 'alpha').returncode, 0)


if __name__ == '__main__':
    unittest.main(verbosity=2)

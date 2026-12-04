import datetime
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lib'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from harness_config import default_labels, load_config
from project_status import empty_status, parse_summary
from v2_fixture import create_hub, unit, write_body, run_ops, ledger_rows, registry_path, CANARY

# verified_at must not be in the future, so the body dates are relative to today.
TODAY = datetime.date.today()
UPDATED = (TODAY - datetime.timedelta(days=4)).isoformat()
VERIFIED = (TODAY - datetime.timedelta(days=17)).isoformat()
LABELS = default_labels()
BODY = '''# CONTEXT
> 마지막 업데이트: ''' + UPDATED + ''' 12:00 | tool
## 현재 목표
로컬 구현 완료; 운영 상태 미검증.
<!-- ops:project-status:v1 {"verified_at":"''' + VERIFIED + '''","evidence":["git:0123abc","CONTEXT.md#마지막-세션-요약"]} -->
private goal continuation
## 다음 할 일
- [x] older done
- [ ] 배선 확인
  private continuation
- [ ] private second action
## 마지막 세션 요약
PRIVATE LOG CANARY
'''


class ProjectStatusTests(unittest.TestCase):
    def test_projection_and_legacy(self):
        status, warnings = parse_summary(BODY, LABELS)
        self.assertEqual(status, dict(state='로컬 구현 완료; 운영 상태 미검증.',
            verified_at=VERIFIED, evidence=['git:0123abc', 'CONTEXT.md#마지막-세션-요약'], next='배선 확인'))
        self.assertEqual(warnings, [])
        for raw in (None, '', BODY.replace('ops:project-status:v1', 'legacy')):
            self.assertEqual(parse_summary(raw, LABELS)[0], empty_status())
        self.assertEqual(parse_summary('```markdown\n'+BODY+'```\n', LABELS)[0], empty_status())

    def test_invalid_never_echoes_raw(self):
        for raw in (BODY.replace(VERIFIED, '9999-01-01'),
                    BODY.replace(VERIFIED, '2031-02-30'),
                    BODY + BODY, BODY.replace('"evidence":', '"other":'),
                    BODY.replace('배선 확인', 'X'*501),
                    BODY.replace('"verified_at":', '"verified_at":null,"verified_at":')):
            status, warnings = parse_summary(raw, LABELS)
            self.assertEqual(status, empty_status())
            self.assertEqual(warnings[0]['code'], 'W_PROJECT_STATUS_INVALID')
            self.assertNotIn('private', json.dumps(warnings))

    def test_cli_guard_and_compatibility(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = create_hub(tmp, [unit(), unit('high', sensitivity='high'),
                unit('denied', do_not_read=['denied/CONTEXT.md']),
                unit('undeclared', handoff_docs=[]), unit('missing'), unit('legacy'),
                unit('escape'), unit('default')], default_deny=['default/CONTEXT.md'])
            for name in ('alpha', 'high', 'denied', 'undeclared', 'legacy', 'default'):
                write_body(root, name+'/CONTEXT.md', BODY if name != 'legacy' else CANARY)
                write_body(root, name+'/SESSION_LOG.md', CANARY)
            (root/'missing').mkdir()
            (root/'escape').mkdir()
            (root/'escape/CONTEXT.md').symlink_to(root/'high/CONTEXT.md')
            for dispatcher in (True, False):
                result = run_ops(root, 'status', 'show', 'alpha', '--json', '--summary', dispatcher=dispatcher)
                self.assertEqual(result.returncode, 0, result.stdout)
                data = json.loads(result.stdout)['data']
                self.assertEqual(data['project_status']['next'], '배선 확인')
                self.assertNotIn('body', data)
                self.assertNotIn('private', result.stdout)
                self.assertNotIn(CANARY, result.stdout)
                for name in ('high', 'denied', 'undeclared', 'escape', 'default'):
                    blocked = run_ops(root, 'status', 'show', name, '--json', '--summary', dispatcher=dispatcher)
                    self.assertEqual(blocked.returncode, 3, (name, blocked.stdout))
                    self.assertNotIn('project_status', blocked.stdout)
                    self.assertNotIn(CANARY, blocked.stdout)
                for name in ('missing', 'legacy'):
                    output = run_ops(root, 'status', 'show', name, '--json', '--summary', dispatcher=dispatcher)
                    self.assertEqual(output.returncode, 0, output.stdout)
                    self.assertEqual(json.loads(output.stdout)['data']['project_status'], empty_status())
                self.assertNotEqual(run_ops(root, 'status', 'show', 'ALPHA', '--json', '--summary', dispatcher=dispatcher).returncode, 0)
                self.assertEqual(run_ops(root, 'status', '--json', '--summary', dispatcher=dispatcher).returncode, 2)
            old = run_ops(root, 'status', 'show', 'alpha', '--json')
            self.assertIn('body', json.loads(old.stdout)['data'])
            self.assertNotIn('project_status', json.loads(old.stdout)['data'])
            confirmed = run_ops(root, 'status', 'show', 'high', '--json', '--summary', '--confirm-high', 'synthetic explicit read')
            self.assertEqual(confirmed.returncode, 0, confirmed.stdout)
            self.assertEqual(ledger_rows(root)[0]['paths'], ['CONTEXT.md'])
            denied = run_ops(root, 'status', 'show', 'default', '--json', '--summary', '--confirm-high', 'cannot override')
            self.assertNotEqual(denied.returncode, 0)

    def test_summary_does_not_collect_other_units(self):
        from ops_runtime_core import load_hub_registry
        from portfolio_status import run
        with tempfile.TemporaryDirectory() as tmp:
            root = create_hub(tmp, [unit()])
            write_body(root, 'alpha/CONTEXT.md', BODY)
            self.assertTrue(registry_path(root).is_file())
            registry = load_hub_registry(root)
            with patch('portfolio_status.collect', side_effect=AssertionError('no global observation')):
                out, _, code = run(root, registry, load_config(root), dict(view='show', unit='alpha', summary=True))
            self.assertEqual(code, 0)
            self.assertEqual(out['project_status']['next'], '배선 확인')


if __name__ == '__main__':
    unittest.main()

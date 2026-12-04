"""D2/D3 protection regressions under the v2 CLI and envelope."""
from test_v2_observations import Fixture
from unittest.mock import patch
import json
import unittest
import portfolio_status as status
import scan_registry as scan

class AuditFollowupTests(Fixture):
    def test_list_confirmation_rejected_before_registry_read(self):
        with patch('ops_runtime_cli.StrictRegistryLoader') as loader:
            for argv in [('status','--json','--confirm-high','x'),('status','--force-show-high')]:
                code, value = self.cli(*argv)
                self.assertEqual(code,2)
                self.assertEqual(value['error']['code'],'E_USAGE')
            loader.assert_not_called()

    def test_show_confirmation_reads_only_named_high_fixture(self):
        self.units[0]['sensitivity']='high'
        self.write()
        self.context('alpha',goal='SYNTHETIC_HIGH_CANARY')
        hidden,_,_=self.invoke(view='show',unit='alpha')
        self.assertNotIn('SYNTHETIC_HIGH_CANARY',str(hidden))
        shown,_,_=self.invoke(view='show',unit='alpha',confirm_high='synthetic fixture permission')
        self.assertIn('SYNTHETIC_HIGH_CANARY',shown['body']['CONTEXT.md'])
        self.assertEqual(len(self.output('high_confirm').read_text().splitlines()),1)

    def test_programmatic_list_cannot_force_high_body(self):
        self.units[0]['sensitivity']='high'
        self.write()
        self.context('alpha',goal='SYNTHETIC_HIGH_CANARY')
        result,_,_=self.invoke(confirm_high='fixture',all=True)
        self.assertNotIn('SYNTHETIC_HIGH_CANARY',str(result))
        self.assertFalse(self.output('high_confirm').exists())

    def test_absent_dirty_not_false_declaration_registry_unchanged(self):
        from hub_observations import GitObservation
        before=self.path.read_bytes()
        with patch('scan_registry.observe_git',return_value=GitObservation(True,True)):
            data,_,_=self.invoke(scan)
        self.assertFalse(any(d['kind']=='git.dirty' for d in data['drift']))
        self.assertIn('| yes | yes |',self.output('registry_report').read_text())
        self.assertEqual(before,self.path.read_bytes())

if __name__=='__main__':unittest.main()

"""Lifecycle presentation regressions, using the exact v2 output contract."""
import datetime
import unittest
from test_v2_observations import Fixture, unit

class ReferenceLifecycleTests(Fixture):
    def lifecycle(self, value):
        self.units[0]['lifecycle']=value
        self.context('alpha',date='2020-01-01')
        (self.root/'alpha/SESSION_LOG.md').write_text('### 2020-01-01\n**요약:** snapshot\n')
        self.write()
        return self.record()
    def test_reference_archived_no_action_signals(self):
        for value in ['reference','archived']:
            row=self.lifecycle(value)
            self.assertIsNone(row['holding'])
            self.assertNotIn('stale',{s['code'] for s in row['signals']})
    def test_reference_archived_retain_snapshot_excerpt(self):
        for value in ['reference','archived']:
            row=self.lifecycle(value)
            self.assertEqual(row['excerpt']['goal'],'fixture goal')
            self.assertEqual(row['excerpt']['next_actions'],['first','second'])
            self.assertEqual(row['excerpt']['session_summary'],'snapshot')
    def test_maintenance_signals_control_visibility(self):
        self.units[0]['lifecycle']='maintenance'
        self.context('alpha',items='- [x] done')
        self.write()
        self.assertEqual(self.invoke()[0]['units'],[])
        self.assertEqual(len(self.invoke(all=True)[0]['units']),1)
        self.context('alpha',date='2020-01-01')
        (self.root/'alpha/SESSION_LOG.md').write_text('### 2020-01-01\n')
        self.assertEqual(len(self.invoke()[0]['units']),1)
    def test_registry_needs_review_is_info_not_warn(self):
        self.units[0].update(lifecycle='reference',needs_review=True)
        self.write()
        rows=self.invoke()[0]['units']
        self.assertEqual(len(rows),1)
        self.assertIn({'code':'review','level':'info'},rows[0]['signals'])
    def test_active_holding_and_stale(self):
        row=self.lifecycle('active')
        self.assertEqual(row['holding'],'first')
        self.assertIn('stale',{s['code'] for s in row['signals']})
    def test_status_filter_does_not_sort_registry_order(self):
        self.units += [unit('beta')]
        self.context('beta')
        self.write()
        self.assertEqual([r['name'] for r in self.invoke(all=True)[0]['units']],['alpha','beta'])
    def test_kind_does_not_change_actionability(self):
        self.units[0]['kind']='runtime-state'
        self.write()
        self.assertEqual(self.record()['holding'],'first')
    def test_date_warnings_retained_for_reference_archive(self):
        for value in ['reference','archived']:
            self.lifecycle(value)
            self.context('alpha',date='2031-99-99')
            self.assertIn('invalid-date',self.codes())

if __name__=='__main__':unittest.main()

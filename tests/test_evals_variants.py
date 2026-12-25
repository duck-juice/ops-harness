#!/usr/bin/env python3
"""Every text variant of the behaviour trials still builds a hub. Apart from test_evals.py so that both run side by side."""
import unittest

import test_evals as base  # the module, so that the loader does not collect its tests here again


@unittest.skipUnless((base.REPO / 'evals').is_dir() and base.have_git(), 'evals/ is not part of this copy')
class Variants(unittest.TestCase):
    setUpClass = base.Trials.__dict__['setUpClass']
    tearDownClass = base.Trials.__dict__['tearDownClass']
    trial = base.Trials.trial
    rows = base.Trials.rows

    def test_every_variant_builds_a_hub(self):
        done, work = self.trial('variants', '--arms', 'new+wrap,new+short,new+candidates,new+candidates-step', '--tasks', 'deny', '--close', 'no', '--answer', 'no')
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(sorted(r['arm'] for r in self.rows(work)), ['new+candidates', 'new+candidates-step', 'new+short', 'new+wrap'])



if __name__ == '__main__':
    unittest.main()

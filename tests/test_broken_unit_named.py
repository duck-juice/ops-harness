#!/usr/bin/env python3
"""A registered folder that cannot be resolved blocks the hub; the error says which unit it is.

A unit that needs confirmation (high) is not named: the error says no more about it than before.
"""
import os
from pathlib import Path
import tempfile
import unittest

from v2_fixture import create_hub, run_ops, unit, write_body

DOCS = ['CONTEXT.md']


class BrokenUnitIsNamed(unittest.TestCase):
    def hub(self, **broken):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name).resolve() / 'hub'
        create_hub(root, [unit('alpha', handoff_docs=list(DOCS)), unit('loop-project', handoff_docs=list(DOCS), **broken)])
        write_body(root, 'alpha/CONTEXT.md')
        os.symlink('loop-project', root / 'loop-project')
        return root

    def outputs(self, root):
        """Everything said by the commands on the healthy unit."""
        said = []
        for args in (['context', 'alpha', '--json'], ['read', 'alpha', 'CONTEXT.md', '--json']):
            done = run_ops(root, *args)
            self.assertNotEqual(done.returncode, 0, done.stdout)
            said.append(done.stdout + done.stderr)
        return said

    def test_the_error_names_the_unit_that_cannot_be_resolved(self):
        for text in self.outputs(self.hub()):
            self.assertIn('loop-project', text)

    def test_it_is_named_when_a_read_deny_rule_reaches_into_it_first(self):
        for text in self.outputs(self.hub(do_not_read=['loop-project/private/**'])):
            self.assertIn('loop-project', text)

    def test_a_high_unit_is_not_named(self):
        for text in self.outputs(self.hub(sensitivity='high')):
            self.assertNotIn('loop-project', text)
            self.assertIn('resolution failed', text)

    def test_a_unit_made_high_by_the_one_it_comes_from_is_not_named(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name).resolve() / 'hub'
        create_hub(root, [unit('alpha', handoff_docs=list(DOCS)), unit('origin', sensitivity='high'),
                          unit('loop-project', handoff_docs=list(DOCS), derived_from='origin', judgment_ref='HUB-D-0001')])
        write_body(root, 'alpha/CONTEXT.md')
        os.symlink('loop-project', root / 'loop-project')
        for text in self.outputs(root):
            self.assertNotIn('loop-project', text)
            self.assertIn('resolution failed', text)


if __name__ == '__main__':
    unittest.main()

"""The read boundary compared with v0.3.1's on random hubs: what one lets through, the other does too, and no more.

Judging a path takes the place of every registered project into account, so it is slow in a hub of many projects and
tempting to speed up. A faster judgement must not become a looser one. Here two guards get the same questions about the
same hubs: the current PolicyGuard and boundary_reference.ReferenceGuard, which holds the v0.3.1 code. boundary_hubs.py
says what the hubs hold; test_read_boundary_changes.py asks while they change.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from boundary_hubs import ENDINGS, HUBS, differences, hubs, observed  # noqa: E402  (also puts lib/ on sys.path)
from boundary_reference import ReferenceGuard  # noqa: E402
from v2_fixture import create_hub, unit  # noqa: E402
from ops_runtime_core import PolicyBlocked, PolicyGuard, load_hub_registry  # noqa: E402


class ReadBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

    def test_random_hubs_are_judged_as_v031_judged_them(self):
        """One guard of each kind answers everything in a mixed order. The reference looks every place up again for each
        question, so an answer of the current one that leans on an earlier question shows."""
        seen, endings, wrong = 0, set(), []
        for hub, registry in hubs(self.temp.name):
            guard, reference = PolicyGuard(hub.opened, registry), ReferenceGuard(hub.opened, registry)
            found, ended = differences(hub, registry, guard, reference, hub.random)
            wrong += found
            endings |= ended
            seen += 1
            self.assertEqual(observed(hub, registry, PolicyGuard), observed(hub, registry, ReferenceGuard), hub.root.name)
        self.assertEqual(wrong[:5], [], '%d answers differ' % len(wrong))
        self.assertGreater(seen, HUBS // 2)
        if HUBS >= 24:
            self.assertEqual(ENDINGS - endings, set())

    def test_the_comparison_sees_a_looser_guard(self):
        """Guards that forget one rule each: the comparison above must not pass them."""
        class NoDenies(PolicyGuard):
            def _is_denied(self, *args):
                return False

        class NoReserved(PolicyGuard):
            def _reject_reserved(self, *args):
                return None

        for loose in (NoDenies, NoReserved):
            with self.subTest(loose.__name__):
                found = []
                drawn = hubs(self.temp.name)
                while not found:  # runs out of hubs, and fails, when the comparison sees nothing
                    hub, registry = next(drawn)
                    guard, reference = loose(hub.opened, registry), ReferenceGuard(hub.opened, registry)
                    found += differences(hub, registry, guard, reference, hub.random)[0]
                drawn.close()

    def test_a_folder_that_leads_into_a_high_project_needs_confirmation(self):
        """Not to its root, where the other project's own folder stops it, but to a folder inside."""
        root = create_hub(Path(self.temp.name) / 'hub', [unit('safe', 'work/safe', sensitivity='high', handoff_docs=['CONTEXT.md']),
                                                         unit('plain', 'work/plain', handoff_docs=['CONTEXT.md'])])
        (root / 'work/safe/inside').mkdir(parents=True)
        (root / 'work/safe/inside/CONTEXT.md').write_text('high body', encoding='utf-8')
        os.symlink('safe/inside', str(root / 'work/plain'))
        for guard_class in (PolicyGuard, ReferenceGuard):
            with self.subTest(guard=guard_class.__name__):
                guard = guard_class(root, load_hub_registry(root))
                with self.assertRaises(PolicyBlocked) as caught:
                    guard.read_text('plain', 'CONTEXT.md')
                self.assertEqual(caught.exception.block_reason, 'confirmation_required')
                self.assertEqual(guard.read_text('plain', 'CONTEXT.md', True), 'high body')


if __name__ == '__main__':
    unittest.main()

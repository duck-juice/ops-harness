"""The read boundary while the hub changes: a judgement never leans on what an earlier one saw.

Looking places up is shared inside one judgement only (harness_paths.Places). These tests turn folders into links, and
links elsewhere, between two judgements and in the middle of a read, and expect what v0.3.1 answered (see
test_read_boundary.py).
"""
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from boundary_hubs import HUBS, differences, hubs  # noqa: E402  (also puts lib/ on sys.path)
from boundary_reference import ReferenceGuard  # noqa: E402
from v2_fixture import create_hub, unit  # noqa: E402
from ops_runtime_core import BodyReadFailure, PolicyBlocked, PolicyGuard, load_hub_registry  # noqa: E402


class ChangeBetweenJudgementsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

    def test_a_change_between_two_judgements_is_seen_at_once(self):
        """The same two guards go on while folders become links and links lead elsewhere."""
        wrong = []
        for hub, registry in hubs(self.temp.name, (HUBS + 1) // 2):
            guard, reference = PolicyGuard(hub.opened, registry), ReferenceGuard(hub.opened, registry)
            for _ in range(2):
                wrong += differences(hub, registry, guard, reference, hub.random)[0]
                hub.change()
        self.assertEqual(wrong[:5], [], '%d answers differ' % len(wrong))


class ChangeWhileRunningTests(unittest.TestCase):
    """Protection that appears while a command runs, one step at a time. A high project's folder or a denied alias comes
    to lead to the document being read: the next judgement blocks it, and so does a read that is already under way."""
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = create_hub(Path(self.temp.name) / 'hub', [
            unit('plain', 'work/plain', handoff_docs=['CONTEXT.md']), unit('safe', 'work/safe', sensitivity='high', handoff_docs=[]),
            unit('other', 'work/other', handoff_docs=[])], default_deny=['alias/**'])
        for name in ('plain', 'other', 'elsewhere'):
            (self.root / 'work' / name).mkdir(parents=True)
            (self.root / 'work' / name / 'CONTEXT.md').write_text('body of ' + name, encoding='utf-8')
        os.symlink(str(self.root / 'work/elsewhere'), str(self.root / 'work/safe'))
        os.symlink(str(self.root / 'work/elsewhere'), str(self.root / 'alias'))
        self.registry = load_hub_registry(self.root)

    def lead(self, link, target):
        """Replace whatever stands at link by a link to target, in one step."""
        fresh = self.root / 'fresh-link'
        os.symlink(str(self.root / target), str(fresh))
        os.replace(str(fresh), str(self.root / link))

    def changes(self):
        yield 'a high project leads here', lambda: self.lead('work/safe', 'work/plain')
        yield 'another project leads here', lambda: self.lead('work/safe', 'work/elsewhere') or (
            shutil.rmtree(str(self.root / 'work/other')) or self.lead('work/other', 'work/plain'))
        yield 'a denied alias leads here', lambda: self.lead('alias', 'work/plain')
        yield 'the document leads to a high project', lambda: self.lead('work/plain/CONTEXT.md', 'work/safe/CONTEXT.md')

    def test_the_next_judgement_blocks(self):
        for index, label in enumerate(label for label, _ in self.changes()):
            for guard_class in (PolicyGuard, ReferenceGuard):
                with self.subTest(label, guard=guard_class.__name__):
                    self.temp.cleanup()
                    self.setUp()
                    guard = guard_class(self.root, self.registry)
                    self.assertEqual(guard.read_text('plain', 'CONTEXT.md'), 'body of plain')
                    list(self.changes())[index][1]()
                    with self.assertRaises(PolicyBlocked):
                        guard.read_text('plain', 'CONTEXT.md')

    def test_a_read_under_way_is_dropped(self):
        for index, label in enumerate(label for label, _ in self.changes()):
            for moment in ('after_validate', 'after_first_read'):
                for guard_class in (PolicyGuard, ReferenceGuard):
                    with self.subTest(label, moment=moment, guard=guard_class.__name__):
                        self.temp.cleanup()
                        self.setUp()
                        change = list(self.changes())[index][1]
                        guard = guard_class(self.root, self.registry, **{moment: lambda path: change()})
                        with self.assertRaises(BodyReadFailure):
                            guard.read_text('plain', 'CONTEXT.md')


if __name__ == '__main__':
    unittest.main()

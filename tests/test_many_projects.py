"""A hub of a hundred projects: `ops status` ends in seconds, and one judgement does not read the disk once per project.

v0.3.1 took more than half a minute, because every judged path looked up where each other project lies, and each lookup
listed every folder above it again. The agent's shell and the briefing's hub signals gave up before it ended.
"""
import json
import os
import resource
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.dont_write_bytecode = True
_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from v2_fixture import create_hub, run_ops, unit, write_body  # noqa: E402  (also puts lib/ on sys.path)
import harness_paths  # noqa: E402
from ops_runtime_core import PolicyGuard, load_hub_registry  # noqa: E402

DOCS = ['CONTEXT.md', 'SESSION_LOG.md']


def many(root, count):
    """A hub of count projects in one folder, every fourth with a denied folder and one of them high."""
    folder = 'work/p%03d'
    create_hub(root, [unit('p%03d' % i, folder % i, handoff_docs=list(DOCS), sensitivity='high' if i == 3 else 'low',
                           do_not_read=[folder % i + '/private/**'] if i % 4 == 0 else []) for i in range(count)],
               default_deny=['**/.env', '**/*.pem'])
    for i in range(count):
        write_body(root, folder % i + '/CONTEXT.md', '# CONTEXT\n\n## 현재 목표\ngoal %d\n\n## 다음 할 일\n- [ ] next\n' % i)
        write_body(root, folder % i + '/SESSION_LOG.md', '# SESSION LOG\n\n### 2030-01-%02d 10:00 | test — t\n' % (i % 28 + 1))
    return Path(root)


class ManyProjectsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

    def test_status_of_a_hundred_projects_ends_in_ten_seconds(self):
        # Processor time of the command, so that other work on the machine does not decide the result.
        root = many(Path(self.temp.name) / 'hub', 100)
        spent = lambda: sum(resource.getrusage(resource.RUSAGE_CHILDREN)[:2])  # noqa: E731
        before = spent()
        done = run_ops(root, 'status', '--json')
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(len(json.loads(done.stdout)['data']['units']), 100)
        self.assertLess(spent() - before, 10)

    def test_one_judgement_does_not_list_folders_again_for_each_project(self):
        # Of 32 more projects, 8 deny a folder of their own: its parent is listed once, for the name on the disk.
        counts = {}
        for count in (8, 40):
            root = many(Path(self.temp.name) / ('hub%d' % count), count)
            guard = PolicyGuard(root, load_hub_registry(root))
            guard.validate_path('p001', 'CONTEXT.md')
            with patch.object(harness_paths.os, 'scandir', wraps=os.scandir) as listed:
                self.assertTrue(guard.validate_path('p001', 'CONTEXT.md').is_file())
            counts[count] = listed.call_count
        self.assertLessEqual(counts[40], counts[8] + 8)


if __name__ == '__main__':
    unittest.main()

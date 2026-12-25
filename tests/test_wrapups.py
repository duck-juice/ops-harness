"""Many wrap-ups of one newly registered project: every record is kept, and old ones move to the archive.

A record is about the size of a real one (670 bytes). Synthetic hubs only.
"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import layout_fixture as lf  # noqa: E402  (also puts lib/ on sys.path)
import registry_add  # noqa: E402
from ops_runtime_core import load_hub_registry  # noqa: E402
from sm_support import run  # noqa: E402

META = ('meta:\n  version: 1\n  kinds: [project]\n  lifecycles: [inbox, active, maintenance, reference, archived, hazardous]\n'
        '  sensitivity_levels: [low, med, high]\n  default_deny: []\nunits: []\n')


def record(number):
    head = '**목표:** 마무리 %03d\n**완료:** ' % number
    tail = '\n**미완료:** 없음\n**결정:** 없음\n**검증:** 시험\n**요약:** 마무리 %03d\n' % number
    return head + 'x' * (670 - len((head + tail).encode('utf-8'))) + tail


class WrapUpTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / 'hub'
        self.layout = lf.prepare_hub(self.root, registry_text=META)
        unit = dict(name='alpha', primary_path='alpha', purpose='synthetic', kind='project', lifecycle='active',
                    sensitivity='low', handoff_docs=['CONTEXT.md', 'DECISIONS.md', 'SESSION_LOG.md'])
        registry_add.run(self.root, load_hub_registry(self.root), None,
                         dict(scaffold=True, confirmed='test', _stdin=json.dumps(unit).encode('utf-8')))
        self.log = self.root / 'alpha' / 'SESSION_LOG.md'
        self.archive = self.root / 'alpha' / 'SESSION_LOG.archive.md'

    def wrap(self, number):
        done = run(self.root, 'sm-logblock', self.log, '--agent', 'Codex', stdin=record(number))
        self.assertEqual(done.returncode, 0, 'wrap-up %d: %s%s' % (number, done.stdout, done.stderr))

    def kept(self):
        text = self.log.read_text(encoding='utf-8')
        if self.archive.exists():
            text += self.archive.read_text(encoding='utf-8')
        return [n for n in range(1, 1000) if '**목표:** 마무리 %03d\n' % n in text]

    def test_records_move_to_the_archive_and_none_is_lost(self):
        # 45 goes past the 30th wrap-up, where a project without a declared archive stopped saving. The release
        # criterion is 200 (OPS_TEST_WRAPUPS=200), which takes longer than a suite may run.
        count = int(os.environ.get('OPS_TEST_WRAPUPS', '45'))
        for number in range(1, count + 1):
            self.wrap(number)
        self.assertTrue(self.archive.exists())
        self.assertEqual(self.kept(), list(range(1, count + 1)))


if __name__ == '__main__':
    unittest.main()

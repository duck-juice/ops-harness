"""What the test_sm_record_* suites share: a project registered with the default documents and a record like a real one."""
import tempfile
import unittest
from pathlib import Path
from sm_support import hub, registry, unit

LIMIT = 200000  # bytes one document may have to be read (ops_runtime_core.MAX_BODY_BYTES)
DEFAULT_DOCS = ['CONTEXT.md', 'DECISIONS.md', 'SESSION_LOG.md']  # what add-unit is given in v0.3.0
ARCHIVES = ['CONTEXT.archive.md', 'SESSION_LOG.archive.md']
# A record as the closing skill writes it: six fields, about 670 bytes with its header.
RECORD = ('**목표:** 주문 화면에서 배송지를 바꾸면 배송비가 다시 계산되게 고친다\n'
          '**완료:** 배송지 변경 때 배송비를 다시 부르게 하고, 도서 산간 요금표를 새 표로 바꿈. 문구 두 곳 수정\n'
          '**미완료:** 여러 배송지로 나눠 보내는 주문은 아직 옛 요금을 씀\n'
          '**결정:** 배송비는 화면이 아니라 서버가 계산한 값만 보여 준다\n'
          '**검증:** 단위 시험 42개 통과, 시험 서버에서 주문 세 건을 직접 넣어 금액 확인함\n'
          '**요약:** 배송비 다시 계산은 끝났고 나눠 보내기가 남음 tag-%03d-\n')


def tag(number):
    return 'tag-%03d-' % number


def closing(log, number):
    return 'sm-logblock', [log, '--agent', 'claude'], RECORD % number


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = hub(Path(self.tmp.name) / 'hub', units=[unit('alpha', handoff_docs=DEFAULT_DOCS)])
        self.log = self.root / 'alpha/SESSION_LOG.md'
        self.context = self.root / 'alpha/CONTEXT.md'

    def tearDown(self):
        self.tmp.cleanup()

    def declare(self, *more):
        registry(self.root, [unit('alpha', handoff_docs=DEFAULT_DOCS + list(more))])

    def ok(self, result):
        self.assertEqual(result.returncode, 0, result.stderr)
        return result

    def warning(self, result):
        """The one line that says old text stayed."""
        lines = [line for line in result.stderr.splitlines() if 'old text stays' in line]
        self.assertEqual(len(lines), 1, result.stderr)
        return lines[0]

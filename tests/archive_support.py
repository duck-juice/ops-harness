"""A project whose log and context have old records in them and an archive of any size beside them."""
from kill_support import block, files
from record_support import Base, LIMIT, RECORD
from sm_support import CONTEXT, run, write_config


class Archives(Base):
    def setUp(self):
        super().setUp()
        write_config(self.root, 'handoff:\n  session_log_max_lines: 30\n  context_soft_bytes: 100\n  context_hard_bytes: 600\n')
        self.log.write_text('# SESSION LOG\n' + ''.join(block(20 + n, 'OLD-%d-' % n) for n in range(6)))
        self.context.write_text(CONTEXT.replace('- [x] old done\n', ''.join('- [x] OLD-%d-\n' % n for n in range(6))))
        self.archive = self.log.with_name('SESSION_LOG.archive.md')

    def fill(self, archive, size):
        """An archive of exactly that many bytes with nine records in it."""
        text = '# %s\n' % archive.stem + ''.join(block(90 + n, 'ARCHIVED-%d-' % n) for n in range(9)) + '\n'
        rest = size - len(text.encode()) - 1
        archive.write_text(text + '가' * (rest // 3) + 'x' * (rest % 3) + '\n')
        self.assertEqual(archive.stat().st_size, size)

    def kept(self, path):
        return ''.join(p.read_text() for p in files(path))

    def aside(self, number, path=None):
        path = path or self.log
        return path.with_name('%s.archive.%03d.md' % (path.stem, number))

    def close(self, number, path=None, **options):
        return self.ok(run(self.root, 'sm-logblock', path or self.log, '--agent', 'claude', stdin=RECORD % number, **options))

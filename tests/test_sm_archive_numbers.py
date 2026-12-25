#!/usr/bin/env python3
"""Which number a full archive gets, what a kill in between leaves, and where a text is cut."""
import os
import random
import unittest
from unittest import mock
from archive_support import Archives
from kill_support import block, files
from record_support import DEFAULT_DOCS, LIMIT, tag
from sm_support import registry, unit
from handoff_transform import first_part, parts
from handoff_writer import ManagedTarget
from harness_bridge import ConsumerFailure


class Numbers(Archives):
    """The next number is above every one in use, and no file with such a name is ever written over."""

    def after(self, make, expected, **limits):
        for path in files(self.log)[1:]:
            path.rmdir() if path.is_dir() and not path.is_symlink() else path.unlink()
        registry(self.root, [unit('alpha', handoff_docs=DEFAULT_DOCS, **limits)])
        self.log.write_text('# SESSION LOG\n' + ''.join(block(20 + n, 'OLD-%d-' % n) for n in range(6)))
        self.fill(self.archive, LIMIT - 50)
        make()
        before = {p: (os.readlink(p) if p.is_symlink() else p.is_dir() or p.read_bytes()) for p in files(self.log) if p not in (self.log, self.archive)}
        result = self.close(1)
        self.assertEqual({p: (os.readlink(p) if p.is_symlink() else p.is_dir() or p.read_bytes()) for p in before}, before)
        new = [p.name for p in files(self.log) if p not in before and p not in (self.log, self.archive)]
        self.assertEqual(new, [self.aside(expected).name] if expected else [])
        self.assertIn(tag(1), self.log.read_text())
        return result

    def test_names_already_there(self):
        def write(number, text='BY HAND\n'):
            return lambda: self.aside(number).write_text(text)
        self.after(write(1), 2)
        self.after(write(7), 8)
        self.after(write(1, ''), 2)
        self.after(self.aside(1).mkdir, 2)
        self.after(lambda: self.aside(1).symlink_to(self.context), 2)
        self.after(lambda: self.aside(1).symlink_to('nowhere'), 2)
        self.after(lambda: self.aside(1).with_name('session_log.archive.001.MD').write_text('BY HAND\n'), 2)
        self.after(lambda: self.aside(1).with_name('SESSION_LOG.archive.000.md').write_text('BY HAND\n'), 1)

    def test_the_copy_is_as_readable_as_the_archive(self):
        for mode in (0o644, 0o600):
            self.after(lambda: self.archive.chmod(mode), 1)
            self.assertEqual([p.stat().st_mode & 0o777 for p in (self.aside(1), self.archive)], [mode, mode])

    def test_no_number_left(self):
        result = self.after(lambda: self.aside(999).write_text('BY HAND\n'), None)
        self.assertIn('no number up to 999 is free', self.warning(result))
        self.assertIn('OLD-0-', self.log.read_text())

    def test_closed_numbers_are_passed_over_whether_they_are_there_or_not(self):
        denied = dict(do_not_read=['alpha/SESSION_LOG.archive.00[13].md'.replace('[13]', n) for n in '13'])
        self.after(lambda: None, 2, **denied)
        self.after(lambda: self.aside(1).write_text('DENIED\n'), 2, **denied)
        self.after(lambda: self.aside(3).write_text('DENIED\n'), 2, **denied)
        self.after(lambda: [self.aside(n).write_text('x\n') for n in (2, 3)], 4, **denied)
        self.after(lambda: self.aside(2).write_text('x\n'), 4, **denied)
        result = self.after(lambda: None, None, do_not_read=['alpha/*.archive.*.md'])
        self.assertIn('no number up to 999 is free', self.warning(result))


class LastLook(Archives):
    """What is checked right before and after the copy, should the disk not be as it was a moment ago."""

    def setUp(self):
        super().setUp()
        self.fill(self.archive, LIMIT - 50)
        environment = mock.patch.dict(os.environ, OPS_HUB_ROOT=str(self.root))
        environment.start()
        self.addCleanup(environment.stop)
        self.target = ManagedTarget(self.log)

    def test_a_number_taken_in_between_is_not_written_over(self):
        self.aside(1).write_text('JUST MADE\n')
        with mock.patch.object(ManagedTarget, '_last_aside', return_value=0):
            self.target._put_aside(self.archive, self.archive.read_text(), 'T')
        self.assertEqual(self.aside(1).read_text(), 'JUST MADE\n')
        self.assertIn('ARCHIVED-0-', self.aside(2).read_text())

    def test_the_archive_keeps_its_text_when_the_copy_reads_differently(self):
        before = self.archive.read_bytes()
        with mock.patch.object(ManagedTarget, 'read', return_value='SOMETHING ELSE'), self.assertRaises(ConsumerFailure):
            self.target._put_aside(self.archive, self.archive.read_text(), 'T')
        self.assertEqual(self.archive.read_bytes(), before)


class Halfway(Archives):
    """The state after a kill between the copy and the shortened archive, whoever closes next."""

    def test_the_same_text_in_both_becomes_one(self):
        for more in ('', '\nADDED BY AN EARLIER VERSION\n'):
            with self.subTest(more=bool(more)):
                self.fill(self.archive, LIMIT - 5000)
                self.aside(1).write_text(self.archive.read_text())
                self.archive.write_text(self.archive.read_text() + more)
                self.close(1)
                kept = self.kept(self.log)
                self.assertEqual([kept.count('ARCHIVED-%d-' % n) for n in range(9)], [1] * 9)
                self.assertEqual(kept.count('ADDED BY'), 1 if more else 0)
                self.assertFalse(self.aside(2).exists())
                self.assertLess(self.archive.stat().st_size, 5000)

    def test_other_files_with_a_number_are_left_alone(self):
        for text in ('', '# SESSION_LOG.archive\n', 'SOMETHING ELSE\n', 'x' * (LIMIT + 5)):
            with self.subTest(text=text[:30]):
                self.log.write_text('# SESSION LOG\n' + ''.join(block(20 + n, 'OLD-%d-' % n) for n in range(6)))
                self.fill(self.archive, 5000)
                self.aside(1).write_text(text)
                sizes = []
                for number in range(3):
                    self.close(number)
                    sizes.append(self.archive.read_text().count('앞선 보관'))
                self.assertLessEqual(sizes[-1], 1)  # and not one more line every time
                self.assertEqual(self.aside(1).read_text(), text)
                kept = self.kept(self.log)
                self.assertEqual([kept.count('ARCHIVED-%d-' % n) for n in range(9)], [1] * 9)


class Pieces(unittest.TestCase):
    def test_put_together_they_are_the_text(self):
        r = random.Random(3)
        words = ['가나다', '🙂', 'a', '\n', '\n---\n### 2031-01-01 10:00 | x\n\n', '- item\n', '---\n', '### x\n', '\u2028', '<!-- sm-rollover source-sha256=0 -->\n', ' ' * 7]
        for _ in range(2000):
            text, limit = ''.join(r.choice(words) for _ in range(r.randint(0, 60))), r.randint(4, 90)
            pieces = parts(text, limit)
            self.assertEqual(''.join(pieces), text)
            self.assertTrue(all(0 < len(piece.encode()) <= limit for piece in pieces))

    def test_cut_between_records(self):
        records = ['---\n### 2031-01-0%d 10:00 | x\n\n**목표:** %s\n\n' % (n, '가' * 20) for n in range(1, 6)]
        text = '# LOG\n\n' + ''.join(records)
        self.assertEqual(first_part(text, len(('# LOG\n\n' + ''.join(records[:3])).encode()) + 5), '# LOG\n\n' + ''.join(records[:3]))
        items = '# LOG\n' + '- [x] one\n  more\n- [x] two\n'
        self.assertEqual(first_part(items, len(items) - 1), '# LOG\n- [x] one\n  more\n')


if __name__ == '__main__':
    unittest.main(verbosity=2)

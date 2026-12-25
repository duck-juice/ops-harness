#!/usr/bin/env python3
"""Which number a full archive gets, what a kill in between leaves, and where a text is cut."""
import json
import os
import random
import re
import unittest
from unittest import mock
from archive_support import Archives
from kill_support import block, files
from record_support import DEFAULT_DOCS, LIMIT, tag
from sm_support import registry, run, unit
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
        self.assertIn('it is full and SESSION_LOG.archive.999.md has the highest number there is', self.warning(result))
        self.assertNotIn('is free', self.warning(result))  # 1 to 998 are, but a lower number would be an older archive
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


LINE = '- 2031-01-01 손으로 적은 한 줄\n'
# Archives over the limit with one part in them that is over it as well. No tool writes these; a person may.
BIG = {
    'one part': '# T\n\n### 2031\n' + LINE * 6000,
    'one part of plain lines': '# T\n\n### 2031\n' + LINE[2:] * 6000,
    'one line': '# T\n' + '가' * 90000 + '\n' + LINE * 3000,
    'one line and no more': '# T\n' + '가' * 90000 + '\n',
    'a small part before a big one': '# T\n\n### a\nx\n\n### b\n' + LINE * 6000,
    'a big part between small ones': '# T\n' + ''.join(block(n, 'A') for n in range(1, 9)) + '\n### b\n' + LINE * 6000 + ''.join(block(n, 'B') for n in range(11, 19)),
    'the head of a numbered archive': '# T\n\n> 앞선 보관: X.archive.001.md\n\n### 2031\n' + LINE * 6000,
}


class BigParts(Archives):
    """An archive with one part in it that is longer than a whole file may be."""

    def test_few_files_and_the_text_stays_whole(self):
        logs, contexts = self.log.read_text(), self.context.read_text()
        for path, start in ((self.log, logs), (self.context, contexts)):
            archive = path.with_name(path.stem + '.archive.md')
            for name, text in BIG.items():
                with self.subTest(document=path.name, archive=name):
                    for left in files(path):
                        left.unlink()
                    path.write_text(start)
                    archive.write_text(text)
                    for number in range(2):
                        if path.name == 'SESSION_LOG.md':
                            result = self.close(number)
                        else:
                            result = self.ok(run(self.root, 'sm-context-write', path, '--agent', 'claude', stdin=json.dumps({'append': {'done': ['- [x] %s %s' % (tag(number), 'y' * 700)]}})))
                        self.assertNotIn('old text stays', result.stderr)
                    found = files(path)
                    self.assertLessEqual(len(found), 5)
                    self.assertLessEqual(max(p.stat().st_size for p in found), LIMIT)
                    numbered = [p.read_text() for p in found if p not in (path, archive)]
                    heads = re.compile(r'\A# [^\n]*\n\n> 앞선 보관: %s[^\n]*\n' % re.escape(archive.stem))
                    whole = ''.join(heads.sub('', part) for part in numbered + [archive.read_text()])
                    squeeze = lambda value: re.sub(r'\s', '', value)
                    self.assertIn(squeeze(text), squeeze(whole))

    def stopped(self, cut):
        """The warning of a closing for which a beginning is what cut says it is."""
        content = self.log.read_text()
        with mock.patch.dict(os.environ, OPS_HUB_ROOT=str(self.root)):
            target = ManagedTarget(self.log)
            with mock.patch('handoff_writer.first_part', side_effect=cut), target.lock():
                warnings = target.save(content.replace('OLD-0-', ''), content, content, 'MOVED\n', 'T')
        self.assertEqual(self.log.read_text(), content)
        self.assertEqual(len(warnings), 1)
        self.assertIn('old text stays in SESSION_LOG.md', warnings[0])
        return warnings[0]

    def test_stops_when_the_archive_would_not_get_shorter(self):
        for cut in (lambda text, limit: text[:5], lambda text, limit: text[:300]):
            self.archive.write_text(BIG['one part'])
            self.assertIn('would not make it shorter). Nothing in it was changed;', self.stopped(cut))
            self.assertEqual(files(self.log), [self.log, self.archive])
            self.assertEqual(self.archive.read_text(), BIG['one part'])

    def test_says_what_was_done_before_it_stopped(self):
        self.archive.write_text('# T\n' + LINE * 12000)
        cuts = iter([first_part, lambda text, limit: text[:5]])
        warning = self.stopped(lambda text, limit: next(cuts)(text, limit))
        self.assertNotIn('Nothing in it was changed', warning)
        self.assertIn('; the older text of SESSION_LOG.archive.md is now in SESSION_LOG.archive.001.md', warning)
        self.assertEqual(self.kept(self.log).count(LINE), 12000)

    def test_says_that_a_part_of_the_old_text_was_moved(self):
        """So much old text that it goes in parts, and the disk is full after the first."""
        content, moved, real, calls = self.log.read_text(), LINE * 9000, ManagedTarget.write, []
        def write(target, path, *args, **more):
            calls.append(path)
            if len(calls) == 2:
                raise OSError(28, 'No space left on device')
            real(target, path, *args, **more)
        with mock.patch.dict(os.environ, OPS_HUB_ROOT=str(self.root)), mock.patch.object(ManagedTarget, 'write', write):
            target = ManagedTarget(self.log)
            with target.lock():
                warnings = target.save(content, content, content, moved, 'T')
        self.assertGreater(self.archive.read_text().count(LINE), 100)
        self.assertNotIn('Nothing in it was changed', warnings[0])
        self.assertIn('SESSION_LOG.archive.md has a part of the old text already, so that part is in both', warnings[0])

    def test_a_long_run_of_blank_lines(self):
        for text in ('# T\n' + '\n' * 400000 + 'LAST\n', '# T\n' + (' ' * 30 + '\n') * 20000 + 'LAST\n', 'x\n' + '\n' * (LIMIT - 40) + 'LAST'):
            with self.subTest(text=text[:40]):
                for path in files(self.log)[1:]:
                    path.unlink()
                self.archive.write_text(text)
                self.log.write_text('# SESSION LOG\n' + ''.join(block(20 + n, 'OLD-%d-' % n) for n in range(6)))
                self.assertNotIn('old text stays', self.close(1).stderr)
                self.assertLessEqual(len(files(self.log)), 4)
                self.assertEqual(self.kept(self.log).count('LAST'), 1)


class Pieces(unittest.TestCase):
    def test_put_together_they_are_the_text(self):
        r = random.Random(3)
        words = ['가나다', '🙂', 'a', '\n', '\n---\n### 2031-01-01 10:00 | x\n\n', '- item\n', '---\n', '### x\n', '\u2028', '<!-- sm-rollover source-sha256=0 -->\n', ' ' * 7]
        for _ in range(2000):
            text, limit = ''.join(r.choice(words) for _ in range(r.randint(0, 60))), r.randint(4, 90)
            pieces = parts(text, limit)
            self.assertEqual(''.join(pieces), text)
            self.assertTrue(all(0 < len(piece.encode()) <= limit for piece in pieces))

    def test_no_piece_is_a_sliver(self):
        """A piece that is much smaller than it may be leaves the text as long as it was."""
        line = '- 2031-01-01 한 줄\n'
        for name, text in BIG.items():
            for limit in (300, 1000, 5000):
                with self.subTest(text=name, limit=limit):
                    pieces = parts(text, limit)
                    self.assertEqual(''.join(pieces), text)
                    self.assertGreaterEqual(min(len(piece.encode()) for piece in pieces[:-1]), limit // 2)
        # The last line that fits, not the middle of one.
        self.assertTrue(all(piece.endswith('\n') for piece in parts('# T\n\n### 2031\n' + line * 100, 300)))

    def test_cut_between_records(self):
        records = ['---\n### 2031-01-0%d 10:00 | x\n\n**목표:** %s\n\n' % (n, '가' * 20) for n in range(1, 6)]
        text = '# LOG\n\n' + ''.join(records)
        self.assertEqual(first_part(text, len(('# LOG\n\n' + ''.join(records[:3])).encode()) + 5), '# LOG\n\n' + ''.join(records[:3]))
        items = '# LOG\n' + '- [x] one\n  more\n- [x] two\n'
        self.assertEqual(first_part(items, len(items) - 1), '# LOG\n- [x] one\n  more\n')


if __name__ == '__main__':
    unittest.main(verbosity=2)

"""Documents come in Korean and English: X.ko.md is the source, X.md is its translation (static checks).

The Korean file is written first. The English file follows it line for line and ends with a stamp of the Korean
file it was translated from, so a change to the source fails here until someone looks at the translation again.
What a line-for-line translation must keep is checked too: headings, lists and tables in the same places, the
same commands in code blocks, and the same code spans on each line.
"""
import hashlib
import re
import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parents[1]
DOCS = REPO / 'docs'
README = REPO / 'README.md'
SOURCE_SUFFIX = '.ko.md'
HANGUL = re.compile('[ᄀ-ᇿ㄰-㆏가-힣]')
# Line 3 of every document, in both languages: the two files of the pair, by name (they sit side by side).
SWITCH = '[English](%s) | [한국어](%s)'
SWITCH_LINE = 2
# The last line of a translation. Sixteen hex digits: the leak check reads forty or more as a leaked hash.
STAMP = re.compile(r'^<!-- translated-from: (\S+) sha256:([0-9a-f]{16}) -->$')
PLACEHOLDER = re.compile(r'<[^<>`]*>')
SPAN = re.compile(r'`([^`\n]+)`')
DOC_REFERENCE = re.compile(r'docs/[A-Za-z0-9-]+(?:\.ko)?\.md')
PAIRED_REFERENCE = re.compile(r'(?:README|docs/[A-Za-z0-9-]+)(?:\.ko)?\.md')
# Korean texts outside the pairs that name a document: they point to the Korean one.
KOREAN_TEXT_DIRS = ('templates', 'skills')


def translation_of(source):
    return source.with_name(source.name[:-len(SOURCE_SUFFIX)] + '.md')


def pairs():
    """(source, translation) for the README and every document under docs/."""
    found = [(REPO / ('README' + SOURCE_SUFFIX), README)]
    found.extend((source, translation_of(source)) for source in sorted(DOCS.glob('*' + SOURCE_SUFFIX)))
    return found


def stamp_of(source):
    return hashlib.sha256(source.read_bytes()).hexdigest()[:16]


def body_and_stamp(translation):
    """The translated lines (as many as the source has) and the stamp line that follows a blank line."""
    lines = translation.read_text(encoding='utf-8').split('\n')
    if len(lines) < 4 or lines[-1] != '' or lines[-3] != '' or not STAMP.match(lines[-2]):
        raise AssertionError('%s must end with a blank line and a translated-from stamp line' % translation.name)
    return lines[:-3], lines[-2]


def source_lines(source):
    lines = source.read_text(encoding='utf-8').split('\n')
    return lines[:-1] if lines and lines[-1] == '' else lines


def kinds(lines):
    """One shape per line: what a line-for-line translation keeps."""
    out, fenced = [], False
    for line in lines:
        if line.startswith('```'):
            fenced = not fenced
            out.append('fence ' + line)
        elif fenced:
            out.append('code')
        elif not line.strip():
            out.append('blank')
        elif re.match(r'#{1,6} ', line):
            out.append('heading %d' % (len(line) - len(line.lstrip('#'))))
        elif line.startswith('|'):
            out.append('row %d' % len(SPAN.sub('', line).split('|')))
        else:
            item = re.match(r'(\s*)(-|\d+\.) ', line)
            out.append('item %d %s' % (len(item.group(1)), item.group(2)) if item else 'text')
    return out


def without_placeholders(text):
    return PLACEHOLDER.sub('<>', text)


def same_language_names(text):
    """A document reference with its language mark taken off, so the two languages compare."""
    return text.replace(SOURCE_SUFFIX, '.md')


def spans(line):
    return [without_placeholders(same_language_names(span)) for span in SPAN.findall(line)]


@unittest.skipUnless(README.is_file() and DOCS.is_dir(), 'the documents are not part of this copy')
class DocumentLanguageTests(unittest.TestCase):
    def test_every_document_has_both_languages(self):
        names = sorted(path.name for path in DOCS.glob('*.md'))
        sources = [name for name in names if name.endswith(SOURCE_SUFFIX)]
        self.assertTrue(sources)
        self.assertEqual(sorted(name[:-len(SOURCE_SUFFIX)] + '.md' for name in sources),
                         [name for name in names if not name.endswith(SOURCE_SUFFIX)])
        for source, translation in pairs():
            with self.subTest(source=source.name):
                self.assertTrue(source.is_file(), '%s is missing' % source.name)
                self.assertTrue(translation.is_file(), '%s is missing' % translation.name)

    def test_both_files_open_with_the_language_switch(self):
        for source, translation in pairs():
            expected = SWITCH % (translation.name, source.name)
            for path in (source, translation):
                with self.subTest(path=path.name):
                    lines = path.read_text(encoding='utf-8').split('\n')
                    self.assertTrue(lines[0].startswith('# '))
                    self.assertEqual(lines[1:4], ['', expected, ''])

    def test_translation_carries_the_stamp_of_its_source(self):
        for source, translation in pairs():
            with self.subTest(translation=translation.name):
                name, digest = STAMP.match(body_and_stamp(translation)[1]).groups()
                self.assertEqual(name, source.name)
                self.assertEqual(digest, stamp_of(source),
                                 '%s changed after %s was translated: bring the translation up to date, then set '
                                 'the stamp on its last line to sha256:%s'
                                 % (source.name, translation.name, stamp_of(source)))

    def test_translation_follows_the_source_line_for_line(self):
        for source, translation in pairs():
            with self.subTest(translation=translation.name):
                korean, english = source_lines(source), body_and_stamp(translation)[0]
                self.assertEqual(len(english), len(korean))
                for number, (ours, theirs) in enumerate(zip(kinds(korean), kinds(english)), 1):
                    self.assertEqual(theirs, ours, '%s line %d' % (translation.name, number))

    def test_code_blocks_keep_the_same_commands(self):
        for source, translation in pairs():
            korean, english = source_lines(source), body_and_stamp(translation)[0]
            shapes = kinds(korean)
            self.assertIn('code', shapes, source.name)
            for number, (shape, ours, theirs) in enumerate(zip(shapes, korean, english), 1):
                if shape != 'code':
                    continue
                with self.subTest(translation=translation.name, line=number):
                    # A line the source writes without Korean is the same line. One whose only Korean sits in
                    # <placeholders> keeps everything around them. Comments and example values are translated.
                    if not HANGUL.search(ours):
                        self.assertEqual(theirs, ours)
                    elif not HANGUL.search(without_placeholders(ours)):
                        self.assertEqual(without_placeholders(theirs), without_placeholders(ours))
                    self.assertIsNone(HANGUL.search(theirs))

    def test_each_line_keeps_its_code_spans(self):
        for source, translation in pairs():
            korean, english = source_lines(source), body_and_stamp(translation)[0]
            for number, (shape, ours, theirs) in enumerate(zip(kinds(korean), korean, english), 1):
                if shape == 'code' or shape.startswith('fence'):
                    continue
                with self.subTest(translation=translation.name, line=number):
                    kept = {span for span in spans(ours) if not HANGUL.search(span)}
                    translated = {span for span in spans(ours) if HANGUL.search(span)}
                    found = set(spans(theirs))
                    self.assertEqual(sorted(kept - found), [], 'code spans the translation lost')
                    # What is left over stands for the spans the source wrote in Korean, at most one each.
                    self.assertLessEqual(len(found - kept), len(translated), sorted(found - kept))

    def test_translation_is_in_english(self):
        # Korean stays only where the program reads it (a code span) and in the language switch.
        for source, translation in pairs():
            english = body_and_stamp(translation)[0]
            for number, (shape, line) in enumerate(zip(kinds(english), english), 1):
                if number - 1 == SWITCH_LINE or shape == 'code':
                    continue
                with self.subTest(translation=translation.name, line=number):
                    self.assertIsNone(HANGUL.search(SPAN.sub('', line)))

    def test_source_is_in_korean(self):
        for source, _ in pairs():
            with self.subTest(source=source.name):
                self.assertRegex(source_lines(source)[4], HANGUL)

    def test_each_readme_lists_the_documents_in_its_own_language(self):
        source, translation = pairs()[0]
        listed = {path: [span for line in lines if line.startswith('- `docs/')
                         for span in SPAN.findall(line)[:1]]
                  for path, lines in ((source, source_lines(source)), (translation, body_and_stamp(translation)[0]))}
        korean = sorted('docs/' + path.name for path in DOCS.glob('*' + SOURCE_SUFFIX))
        self.assertEqual(sorted(listed[source]), korean)
        self.assertEqual(sorted(listed[translation]), sorted(same_language_names(name) for name in korean))

    def test_named_documents_exist(self):
        texts = [path for pair in pairs() for path in pair]
        for name in KOREAN_TEXT_DIRS:
            texts.extend(path for path in sorted((REPO / name).rglob('*')) if path.is_file())
        for path in texts:
            for reference in sorted(set(DOC_REFERENCE.findall(path.read_text(encoding='utf-8')))):
                with self.subTest(path=path.relative_to(REPO).as_posix(), reference=reference):
                    self.assertTrue((REPO / reference).is_file())

    def test_korean_texts_point_to_the_korean_documents(self):
        paired = {same_language_names(source.relative_to(REPO).as_posix()) for source, _ in pairs()}
        for name in KOREAN_TEXT_DIRS:
            for path in sorted((REPO / name).rglob('*')):
                if not path.is_file():
                    continue
                for number, line in enumerate(path.read_text(encoding='utf-8').split('\n'), 1):
                    if not HANGUL.search(line):
                        continue
                    for reference in PAIRED_REFERENCE.findall(line):
                        if same_language_names(reference) in paired:
                            with self.subTest(path=path.relative_to(REPO).as_posix(), line=number):
                                self.assertTrue(reference.endswith(SOURCE_SUFFIX), reference)


if __name__ == '__main__':
    unittest.main()

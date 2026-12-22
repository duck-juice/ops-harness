"""Documents come in Korean and English: X.ko.md is the source, X.md is its translation (static checks).

The Korean file is written first. The English file follows it line for line and ends with a stamp of the Korean
file it was translated from, so a change to the source fails here until someone looks at the translation again.
What a line-for-line translation must keep is checked too: headings, lists and tables in the same places, the
same commands in code blocks, and the same code spans on each line.

Skills come in the same pairs (SKILL.ko.md, SKILL.md and what is under references/). Agents read the English file.
A skill has no language switch, and its code blocks keep the handoff labels, because the program reads those.
"""
import hashlib
import re
import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'lib'))
from harness_config import default_labels  # noqa: E402

DOCS = REPO / 'docs'
SKILLS = REPO / 'skills'
PLUGINS = REPO / 'plugins'
README = REPO / 'README.md'
SOURCE_SUFFIX = '.ko.md'
HANGUL = re.compile('[ᄀ-ᇿ㄰-㆏가-힣]')
# Line 3 of every document, in both languages: the two files of the pair, by name (they sit side by side).
SWITCH = '[English](%s) | [한국어](%s)'
SWITCH_LINE = 2
# The last line of a translation. Sixteen hex digits: the leak check reads forty or more as a leaked hash.
STAMP = re.compile(r'^<!-- translated-from: (\S+) sha256:([0-9a-f]{16}) -->$')
PICTURE = re.compile(r'!\[([^\]]*)\]\(([^)\s]+)\)')
MERMAID = re.compile(r'^```mermaid\n(.*?)^```$', re.M | re.S)
PLACEHOLDER = re.compile(r'<[^<>`]*>')
SPAN = re.compile(r'`([^`\n]+)`')
DOC_REFERENCE = re.compile(r'docs/[A-Za-z0-9-]+(?:\.ko)?\.md')
PAIRED_REFERENCE = re.compile(r'(?:README|docs/[A-Za-z0-9-]+)(?:\.ko)?\.md')
# Korean texts outside the pairs that name a document: they point to the Korean one.
KOREAN_TEXT_DIRS = ('templates', 'skills')
# Korean words a skill's code block may keep: labels and values the handoff tools read or write.
HANDOFF_WORDS = tuple(sorted(set(default_labels().values()) | {
    '**합의:**', '**결정:**', '**기각/보류:**', '**이유:**', '**상태:** 유효', '**완료:**', '**미완료:**', '**검증:**'},
    key=len, reverse=True))


def translation_of(source):
    return source.with_name(source.name[:-len(SOURCE_SUFFIX)] + '.md')


def documents():
    """(source, translation) for the README, every document under docs/ and each plugin's README."""
    found = [(REPO / ('README' + SOURCE_SUFFIX), README)]
    found.extend((source, translation_of(source)) for source in sorted(DOCS.glob('*' + SOURCE_SUFFIX)))
    found.extend((source, translation_of(source)) for source in sorted(PLUGINS.glob('*/README' + SOURCE_SUFFIX)))
    return found


def skills():
    """(source, translation) for every text under skills/."""
    return [(source, translation_of(source)) for source in sorted(SKILLS.rglob('*' + SOURCE_SUFFIX))]


def pairs():
    return documents() + skills()


def title(path):
    return path.relative_to(REPO).as_posix()


def without_handoff_words(text):
    for word in HANDOFF_WORDS:
        text = text.replace(word, '')
    return text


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
        texts = [path for path in sorted(SKILLS.rglob('*')) if path.is_file()]
        self.assertEqual(texts, sorted(path for pair in skills() for path in pair))
        self.assertEqual(sorted(path.name for path in SKILLS.iterdir()),
                         sorted(source.parent.name for source, _ in skills() if source.name == 'SKILL.ko.md'))
        for source, translation in pairs():
            with self.subTest(source=title(source)):
                self.assertTrue(source.is_file(), '%s is missing' % source.name)
                self.assertTrue(translation.is_file(), '%s is missing' % translation.name)

    def test_both_files_open_with_the_language_switch(self):
        for source, translation in documents():
            expected = SWITCH % (translation.name, source.name)
            for path in (source, translation):
                with self.subTest(path=path.name):
                    lines = path.read_text(encoding='utf-8').split('\n')
                    self.assertTrue(lines[0].startswith('# '))
                    self.assertEqual(lines[1:4], ['', expected, ''])

    def test_translation_carries_the_stamp_of_its_source(self):
        for source, translation in pairs():
            with self.subTest(translation=title(translation)):
                name, digest = STAMP.match(body_and_stamp(translation)[1]).groups()
                self.assertEqual(name, source.name)
                self.assertEqual(digest, stamp_of(source),
                                 '%s changed after %s was translated: bring the translation up to date, then set '
                                 'the stamp on its last line to sha256:%s'
                                 % (source.name, translation.name, stamp_of(source)))

    def test_translation_follows_the_source_line_for_line(self):
        for source, translation in pairs():
            with self.subTest(translation=title(translation)):
                korean, english = source_lines(source), body_and_stamp(translation)[0]
                self.assertEqual(len(english), len(korean))
                for number, (ours, theirs) in enumerate(zip(kinds(korean), kinds(english)), 1):
                    self.assertEqual(theirs, ours, '%s line %d' % (title(translation), number))

    def test_code_blocks_keep_the_same_commands(self):
        for source, translation in pairs():
            korean, english = source_lines(source), body_and_stamp(translation)[0]
            shapes = kinds(korean)
            if (source, translation) in documents():
                self.assertIn('code', shapes, source.name)
            for number, (shape, ours, theirs) in enumerate(zip(shapes, korean, english), 1):
                if shape != 'code':
                    continue
                with self.subTest(translation=title(translation), line=number):
                    # A line the source writes without Korean is the same line. One whose only Korean sits in
                    # <placeholders> keeps everything around them. Comments and example values are translated.
                    if not HANGUL.search(ours):
                        self.assertEqual(theirs, ours)
                    elif not HANGUL.search(without_placeholders(ours)):
                        self.assertEqual(without_placeholders(theirs), without_placeholders(ours))
                    if (source, translation) in skills():
                        self.assertEqual([word for word in HANDOFF_WORDS if word in theirs],
                                         [word for word in HANDOFF_WORDS if word in ours])
                        theirs = without_handoff_words(theirs)
                    self.assertIsNone(HANGUL.search(theirs))

    def test_each_line_keeps_its_code_spans(self):
        for source, translation in pairs():
            korean, english = source_lines(source), body_and_stamp(translation)[0]
            for number, (shape, ours, theirs) in enumerate(zip(kinds(korean), korean, english), 1):
                if shape == 'code' or shape.startswith('fence'):
                    continue
                with self.subTest(translation=title(translation), line=number):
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
            switch = SWITCH_LINE if (source, translation) in documents() else None
            for number, (shape, line) in enumerate(zip(kinds(english), english), 1):
                if number - 1 == switch or shape == 'code':
                    continue
                with self.subTest(translation=title(translation), line=number):
                    self.assertIsNone(HANGUL.search(SPAN.sub('', line)))

    def test_source_is_in_korean(self):
        for source, _ in pairs():
            with self.subTest(source=title(source)):
                self.assertRegex('\n'.join(source_lines(source)[:5]), HANGUL)

    def test_skills_answer_in_the_users_language(self):
        for source, translation in skills():
            if source.name != 'SKILL.ko.md':
                continue
            with self.subTest(skill=source.parent.name):
                self.assertIn('사용자에게는 사용자의 언어로 답한다.', source.read_text(encoding='utf-8'))
                self.assertIn("Answer the user in the user's language.", translation.read_text(encoding='utf-8'))

    def test_skill_headers(self):
        """name is the folder's name in both languages; the description fits what the agents show (1024 characters)."""
        for source, translation in skills():
            if source.name != 'SKILL.ko.md':
                continue
            for path in (source, translation):
                with self.subTest(path=title(path)):
                    lines = path.read_text(encoding='utf-8').split('\n')
                    self.assertEqual((lines[0], lines[1], lines[3]), ('---', 'name: ' + path.parent.name, '---'))
                    self.assertRegex(lines[2], r'\Adescription: "[^"\\]{20,1000}"\Z')

    def test_each_readme_lists_the_documents_in_its_own_language(self):
        source, translation = documents()[0]
        listed = {path: [span for line in lines if line.startswith('- `docs/')
                         for span in SPAN.findall(line)[:1]]
                  for path, lines in ((source, source_lines(source)), (translation, body_and_stamp(translation)[0]))}
        korean = sorted('docs/' + path.name for path in DOCS.glob('*' + SOURCE_SUFFIX))
        self.assertEqual(sorted(listed[source]), korean)
        self.assertEqual(sorted(listed[translation]), sorted(same_language_names(name) for name in korean))

    def test_each_readme_shows_the_pictures_of_its_own_language(self):
        source, translation = documents()[0]
        shown = {path: PICTURE.findall(path.read_text(encoding='utf-8')) for path in (source, translation)}
        self.assertTrue(shown[source])
        self.assertEqual([place for _, place in shown[translation]],
                         [place.replace('.ko.svg', '.svg') for _, place in shown[source]])
        named = {place for pictures in shown.values() for _, place in pictures}
        self.assertEqual(sorted(named), sorted('docs/images/' + path.name for path in (DOCS / 'images').iterdir()))
        for path, pictures in shown.items():
            korean = path == source
            for alt, place in pictures:
                with self.subTest(readme=path.name, picture=place):
                    self.assertEqual(bool(HANGUL.search(alt)), korean)
                    if place == 'docs/images/demo.gif':  # one video for both languages
                        continue
                    self.assertEqual(place.endswith('.ko.svg'), korean)
                    picture = (REPO / place).read_text(encoding='utf-8')
                    self.assertEqual(bool(HANGUL.search(picture)), korean)
                    # The text for people who cannot see the picture is the same in both places.
                    self.assertIn('>%s</desc>' % alt, picture)

    def test_diagrams_are_the_same_shape_in_both_languages(self):
        source, translation = documents()[0]
        shapes = []
        for path in (source, translation):
            blocks = MERMAID.findall(path.read_text(encoding='utf-8'))
            self.assertEqual(len(blocks), 2, path.name)
            shapes.append([[re.sub(r'(accTitle|accDescr): .*|"[^"]*"|\|[^|]*\|', r'\1', line)
                            for line in block.split('\n')] for block in blocks])
        self.assertEqual(shapes[0], shapes[1])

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

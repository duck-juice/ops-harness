"""The license: an MIT text at the repository root, named in both READMEs, and carried by the copies the suites check."""
import re
import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import layout_fixture as lf  # noqa: E402  (also puts lib/ on sys.path)
import harness_verify  # noqa: E402

LICENSE = lf.REPO / 'LICENSE'
READMES = ((lf.REPO / 'README.ko.md', '## 라이선스와 미정 사항', '- 라이선스: '), (lf.REPO / 'README.md', '## License and open items', '- License: '))
UNDECIDED = re.compile(r'미정|not decided|undecided', re.IGNORECASE)
ABOUT_LICENSE = re.compile(r'라이선스|licen[sc]e', re.IGNORECASE)


def section(text, heading):
    start = text.index('\n' + heading + '\n')
    rest = text[start + len(heading) + 2:]
    end = rest.find('\n## ')
    return rest if end < 0 else rest[:end]


class LicenseTests(unittest.TestCase):
    def test_copies_the_suites_check_carry_the_license(self):
        self.assertIn('LICENSE', harness_verify.CORE_COPY_FILES)

    @unittest.skipUnless(READMES[0][0].is_file(), 'the root files are not part of this copy')
    def test_license_file_is_the_mit_text(self):
        self.assertTrue(LICENSE.is_file() and not LICENSE.is_symlink())
        text = LICENSE.read_text(encoding='utf-8')
        lines = text.split('\n')
        self.assertEqual(lines[0], 'MIT License')
        self.assertEqual(lines[1], '')
        self.assertRegex(lines[2], r'^Copyright \(c\) 20\d\d \S[^<>@]*$')
        flat = ' '.join(text.split())
        for phrase in ('Permission is hereby granted, free of charge, to any person obtaining a copy of this software',
                       'The above copyright notice and this permission notice shall be included in all copies or substantial portions '
                       'of the Software.',
                       'THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND',
                       'OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.'):
            with self.subTest(phrase=phrase[:40]):
                self.assertIn(phrase, flat)
        self.assertTrue(text.endswith('SOFTWARE.\n'))

    @unittest.skipUnless(READMES[0][0].is_file(), 'the root files are not part of this copy')
    def test_readmes_name_the_license_and_link_the_file(self):
        for readme, heading, lead in READMES:
            with self.subTest(readme=readme.name):
                line = next(line for line in section(readme.read_text(encoding='utf-8'), heading).splitlines() if line.startswith(lead))
                self.assertIn('MIT', line)
                self.assertIn('[`LICENSE`](LICENSE)', line)

    @unittest.skipUnless(READMES[0][0].is_file(), 'the root files are not part of this copy')
    def test_no_document_still_calls_the_license_undecided(self):
        documents = [readme for readme, _, _ in READMES] + sorted((lf.REPO / 'docs').glob('*.md'))
        for document in documents:
            for number, line in enumerate(document.read_text(encoding='utf-8').splitlines(), 1):
                # A heading may name both the license and the items that are still open.
                if line.startswith('#') or not ABOUT_LICENSE.search(line):
                    continue
                with self.subTest(document=document.name, line=number):
                    self.assertIsNone(UNDECIDED.search(line), line)
                    self.assertNotIn('라이선스 파일입니다', line)
                    self.assertNotIn('and a license file.', line)


if __name__ == '__main__':
    unittest.main()

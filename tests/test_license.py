"""The license: an MIT text at the repository root, named in both READMEs, and carried by the copies the suites check."""
import json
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
# A name, then at most one <address>.
COPYRIGHT = re.compile(r'^Copyright \(c\) 20\d\d ([^\s<>@](?:[^<>@]*[^\s<>@])?)(?: <([^\s<>@]+@[^\s<>@]+)>)?$')
MANIFESTS = ((lf.REPO / '.claude-plugin' / 'marketplace.json', 'owner'),
             (lf.REPO / 'plugins' / 'ops-harness-hub' / '.claude-plugin' / 'plugin.json', 'author'))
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
        self.assertRegex(lines[2], COPYRIGHT)
        flat = ' '.join(text.split())
        for phrase in ('Permission is hereby granted, free of charge, to any person obtaining a copy of this software',
                       'The above copyright notice and this permission notice shall be included in all copies or substantial portions '
                       'of the Software.',
                       'THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND',
                       'OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.'):
            with self.subTest(phrase=phrase[:40]):
                self.assertIn(phrase, flat)
        self.assertTrue(text.endswith('SOFTWARE.\n'))

    def test_copyright_line_takes_a_name_and_at_most_one_address(self):
        at = '@'
        for line, good in (('Copyright (c) 2030 A Name', True), ('Copyright (c) 2030 A Name <a%sexample.com>' % at, True),
                           ('Copyright (c) 2030 <a%sexample.com>' % at, False), ('Copyright (c) 2030 A Name a%sexample.com' % at, False),
                           ('Copyright (c) 2030 A Name <example.com>', False), ('Copyright (c) 2030 A Name <a%sexample.com> x' % at, False),
                           ('Copyright (c) 2030 A Name <a%sexample.com> <b%sexample.com>' % (at, at), False)):
            with self.subTest(line=line):
                self.assertEqual(COPYRIGHT.match(line) is not None, good)

    @unittest.skipUnless(LICENSE.is_file() and all(path.is_file() for path, _ in MANIFESTS), 'the root files are not part of this copy')
    def test_the_manifests_name_the_copyright_holder(self):
        name, address = COPYRIGHT.match(LICENSE.read_text(encoding='utf-8').split('\n')[2]).groups()
        for path, key in MANIFESTS:
            with self.subTest(manifest=path.name):
                self.assertEqual(json.loads(path.read_text(encoding='utf-8'))[key], dict(name=name, **({'email': address} if address else {})))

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

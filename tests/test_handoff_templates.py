"""lib/handoff_templates.py: the default labels of a template swapped for a hub's own (standard library only)."""
import subprocess
import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import layout_fixture as lf  # noqa: E402  (also puts lib/ on sys.path)
import handoff_templates  # noqa: E402
from harness_config import default_labels  # noqa: E402

TEMPLATES = lf.REPO / 'templates'


class ApplyLabelsTests(unittest.TestCase):
    def setUp(self):
        self.defaults = default_labels()

    def test_default_labels_leave_every_template_unchanged(self):
        for folder in ('hub', 'project-handoff'):
            for name in ('CONTEXT.md', 'DECISIONS.md', 'SESSION_LOG.md'):
                with self.subTest(template=folder + '/' + name):
                    text = (TEMPLATES / folder / name).read_text(encoding='utf-8')
                    self.assertEqual(handoff_templates.apply_labels(text, self.defaults, dict(self.defaults)), text)
                    self.assertEqual(handoff_templates.apply_labels(text, self.defaults, {}), text)

    def test_headings_update_line_and_bold_labels_are_swapped(self):
        text = ('# CONTEXT\n> %s YYYY-MM-DD HH:MM | 작성 도구\n\n## %s\n\n본문 %s 언급.\n\n## %s\n- [ ] x\n%s 합성.\n'
                % (self.defaults['updated'], self.defaults['goal'], self.defaults['goal'], self.defaults['next'],
                   self.defaults['summary']))
        labels = dict(self.defaults, goal='Goal', next='Next steps', updated='Last updated:', summary='**Summary:**')
        out = handoff_templates.apply_labels(text, self.defaults, labels)
        self.assertEqual(out, ('# CONTEXT\n> Last updated: YYYY-MM-DD HH:MM | 작성 도구\n\n## Goal\n\n본문 %s 언급.\n\n'
                               '## Next steps\n- [ ] x\n**Summary:** 합성.\n' % self.defaults['goal']))

    def test_each_line_is_swapped_once(self):
        # A configured label equal to another default is not swapped a second time.
        labels = dict(self.defaults, goal=self.defaults['next'], next=self.defaults['goal'])
        text = '## %s\n\n## %s\n' % (self.defaults['goal'], self.defaults['next'])
        self.assertEqual(handoff_templates.apply_labels(text, self.defaults, labels),
                         '## %s\n\n## %s\n' % (self.defaults['next'], self.defaults['goal']))

    def test_partial_heading_and_prefix_matches_are_left_alone(self):
        labels = dict(self.defaults, goal='Goal', updated='Last updated:')
        text = '## %s (이전)\n### %s\n>%s x\n> %sx\n' % ((self.defaults['goal'],) * 2 + (self.defaults['updated'],) * 2)
        self.assertEqual(handoff_templates.apply_labels(text, self.defaults, labels), text)

    def test_labels_that_span_lines_or_are_empty_are_refused(self):
        for bad in ('a\nb', 'a\rb', 'a\u2028b', '', 3):
            with self.subTest(label=bad):
                with self.assertRaises(ValueError):
                    handoff_templates.apply_labels('## x\n', self.defaults, dict(self.defaults, goal=bad))
        with self.assertRaises(ValueError):
            handoff_templates.apply_labels('', self.defaults, ['goal'])

    def test_module_needs_only_the_standard_library(self):
        code = ('import sys; sys.path.insert(0, %r); import handoff_templates; print("yaml" in sys.modules)'
                % str(lf.REPO / 'lib'))
        done = subprocess.run([sys.executable, '-I', '-B', '-c', code], capture_output=True, text=True, timeout=30)
        self.assertEqual((done.returncode, done.stdout.strip()), (0, 'False'), done.stderr)


if __name__ == '__main__':
    unittest.main()

"""The tool commands in the hub policy name a core that is there: unchanged letter for letter where the core lies
directly below the hub root or a `core` link leads to it, and the way from the hub root to the core otherwise."""
import shlex
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'lib'))
import harness_layout  # noqa: E402
import hub_init  # noqa: E402
import layout_fixture as lf  # noqa: E402

TEMPLATE = (REPO / 'templates' / 'hub' / harness_layout.POLICY_FILE).read_text(encoding='utf-8')
TOOLS = hub_init.TOOL_PATH.findall(TEMPLATE)


class CorePathInPolicy(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()

    def render(self, core_at, hub='hub', link=False):
        """(hub root, rendered policy, the same policy with no tool path respelled) for a core at base/core_at."""
        case = Path(tempfile.mkdtemp(dir=str(self.base)))
        root, core = case / hub, case / core_at
        root.mkdir(parents=True, exist_ok=True)
        (core / 'bin').mkdir(parents=True)
        for tool in TOOLS:
            (core / 'bin' / tool).write_text('')
        if link:
            (root / 'core').symlink_to(core)
        layout = lf.prepare_hub(root)
        with mock.patch.object(hub_init.harness_layout, 'core_dir', return_value=core):
            text = hub_init.render_policy(TEMPLATE, layout)
        plain = TEMPLATE
        for key in hub_init.POLICY_PATH_KEYS:
            plain = plain.replace('`%s/' % harness_layout.default_values()[key], '`%s/' % layout.rel(key))
        return root, text, plain

    def commands(self, text):
        """The first word of each tool command, as a shell reads it."""
        found = []
        for span in text.split('`'):
            if '/bin/sm-' in span:
                words = shlex.split(span.split('| ')[-1])
                found.append(words[0])
        return found

    def test_a_core_directly_below_the_hub_reads_as_before(self):
        self.assertTrue(TOOLS)
        _, text, plain = self.render('hub/core')
        self.assertEqual(text, plain)
        _, text, plain = self.render('hub/ops-core')
        self.assertEqual(text, plain.replace('./core/bin/', './ops-core/bin/'))

    def test_a_core_reached_by_a_core_link_reads_as_before(self):
        _, text, plain = self.render('opt/harness', link=True)
        self.assertEqual(text, plain)

    def test_another_place_is_named_from_the_hub_root(self):
        places = ('hub/tools/harness', 'opt/harness', "opt/도구 (내 것)/it's core", 'hub/깊은 곳/core (1)')
        for place in places:
            with self.subTest(place):
                root, text, _ = self.render(place)
                commands = self.commands(text)
                self.assertTrue(commands, text)
                for command in commands:
                    self.assertTrue((root / command).is_file(), command)


if __name__ == '__main__':
    unittest.main()

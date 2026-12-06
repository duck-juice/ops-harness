"""FixedHarnessOutput.held(): a kernel lock on a fixed output that a dead holder never leaves behind.

Hubs are synthetic and follow OPS_TEST_LAYOUT=default|legacy. Every other holder is a separate process.
"""
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import layout_fixture as lf  # noqa: E402  (also puts lib/ on sys.path)
import lock_support  # noqa: E402
import harness_layout  # noqa: E402
from ops_runtime_core import FixedHarnessOutput, RuntimeFailure  # noqa: E402

KIND = 'setup_lock'


class HeldTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / 'hub'
        lf.prepare_hub(self.root)
        self.path = lf.output_path(self.root, KIND)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        self.temp.cleanup()

    def test_setup_lock_is_a_ledger_output(self):
        self.assertEqual(harness_layout.OUTPUTS[KIND], ('ledger_dir', 'setup.lock'))
        layout = lf.hub_layout(self.root)
        self.assertEqual(layout.output_rel(KIND), layout.rel('ledger_dir') + '/setup.lock')

    def test_creates_an_empty_owner_only_file_and_keeps_it(self):
        with FixedHarnessOutput(self.root, KIND) as output, output.held():
            self.assertFalse(lock_support.is_free(self.path))
        info = os.lstat(self.path)
        self.assertTrue(stat.S_ISREG(info.st_mode))
        self.assertEqual(stat.S_IMODE(info.st_mode), 0o600)
        self.assertEqual(self.path.read_bytes(), b'')
        self.assertTrue(lock_support.is_free(self.path))

    def test_existing_file_keeps_its_bytes(self):
        self.path.write_bytes(b'{"pid":1}\n')
        with FixedHarnessOutput(self.root, KIND) as output, output.held():
            pass
        self.assertEqual(self.path.read_bytes(), b'{"pid":1}\n')

    def test_busy_names_the_given_message(self):
        with lock_support.hold(self.path):
            with FixedHarnessOutput(self.root, KIND) as output:
                with self.assertRaises(RuntimeFailure) as caught:
                    with output.held('synthetic lock is busy'):
                        self.fail('body ran while another process held the lock')
            self.assertEqual(str(caught.exception), 'synthetic lock is busy')

    def test_released_when_the_body_raises_and_the_error_is_not_wrapped(self):
        with FixedHarnessOutput(self.root, KIND) as output:
            with self.assertRaises(OSError):
                with output.held():
                    raise OSError('synthetic body failure')
        self.assertTrue(lock_support.is_free(self.path))

    def test_killed_holder_leaves_the_lock_free(self):
        holder = lock_support.hold(self.path)
        self.assertFalse(lock_support.is_free(self.path))
        self.assertEqual(holder.kill(), -9)
        self.assertTrue(lock_support.is_free(self.path))
        with FixedHarnessOutput(self.root, KIND) as output, output.held():
            pass

    def test_shapes_swapped_in_after_entry_are_refused(self):
        # The output is entered while the name is absent or a plain file; the shape changes before held().
        other = self.path.with_name('other.lock')
        outside = Path(self.temp.name) / 'outside.lock'

        def symlink():
            outside.write_bytes(b'')
            self.path.symlink_to(outside)

        def hardlink():
            other.write_bytes(b'')
            os.link(other, self.path)

        for label, swap in (('symlink', symlink), ('hardlink', hardlink), ('directory', self.path.mkdir),
                            ('fifo', lambda: os.mkfifo(self.path))):
            with self.subTest(shape=label):
                with FixedHarnessOutput(self.root, KIND) as output:
                    swap()
                    with self.assertRaises(RuntimeFailure):
                        with output.held():
                            self.fail('body ran on an unsafe lock file')
                if outside.exists():
                    self.assertEqual(outside.read_bytes(), b'')
                for path in (self.path, other, outside):
                    if path.is_dir() and not path.is_symlink():
                        path.rmdir()
                    elif os.path.lexists(path):
                        path.unlink()

    def test_moved_parent_is_refused(self):
        ledger = self.path.parent
        with FixedHarnessOutput(self.root, KIND) as output:
            ledger.rename(ledger.with_name(ledger.name + '-moved'))
            ledger.mkdir()
            with self.assertRaises(RuntimeFailure):
                with output.held():
                    self.fail('body ran under a moved parent')
        self.assertFalse(self.path.exists())


if __name__ == '__main__':
    unittest.main(verbosity=2)

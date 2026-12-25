#!/usr/bin/env python3
"""A hub opened under another name (a link to it or to a folder above it) closes sessions like the hub itself.

Only the way to the hub root may be a link. A link inside the hub, or one from outside straight into a project,
is still refused by every tool that writes.
"""
import json
import os
from pathlib import Path
import tempfile
import unittest
from sm_support import hub, registry, unit, run_many, snapshot, hub_doc, hub_layout, BODY
from harness_layout import under_root
from harness_paths import case_insensitive_fs

DOCS = ['CONTEXT.md', 'DECISIONS.md', 'SESSION_LOG.md']
DECISION = json.dumps(dict(title='t', agreement='a', decision='d', rejected='없음', reason='r'))


def writers(folder, mark='written'):
    return [('sm-logblock', [folder / 'SESSION_LOG.md', '--agent', 'claude'], BODY),
            ('sm-context-write', [folder / 'CONTEXT.md', '--agent', 'claude'], json.dumps({'append': {'next': ['- [ ] ' + mark]}})),
            ('sm-decision-write', [folder / 'DECISIONS.md'], DECISION),
            ('sm-rollover', [folder / 'SESSION_LOG.md', '--apply'], None)]


class HubOpenedByLink(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name).resolve()
        (self.base / 'real').mkdir()
        self.root = hub(self.base / 'real/hub', units=[unit('alpha', handoff_docs=DOCS), unit('secret', sensitivity='high')])
        (self.root / 'alpha/src').mkdir()
        self.by_parent, self.by_link = self.base / 'above/hub', self.base / 'hub-link'
        (self.base / 'above').symlink_to('real', target_is_directory=True)
        self.by_link.symlink_to(self.root, target_is_directory=True)
        self.handoff = hub_layout(self.root).rel('hub_handoff_dir')

    def tearDown(self):
        self.tmp.cleanup()

    def run_from(self, opened, runs):
        return run_many(self.root, runs, env={'OPS_HUB_ROOT': str(opened)})

    def ways(self):
        """(what the tools take as the hub root, the name the session was opened under)"""
        names = (self.root, self.by_parent, self.by_link)
        return [(root, opened) for root in names for opened in names]

    def documents(self):
        return [folder / name for folder in (self.root / 'alpha', self.root / self.handoff) for name in DOCS]

    def test_every_writer_works_under_every_name(self):
        for number, (root, opened) in enumerate(self.ways()):
            with self.subTest(root=root.name, opened=str(opened.relative_to(self.base))):
                for folder in ('alpha', self.handoff):
                    documents = [self.root / folder / name for name in DOCS]
                    before = [path.read_text() for path in documents]
                    results = self.run_from(root, writers(opened / folder, 'way-%d' % number))
                    self.assertEqual([(r.args[0], r.returncode, r.stderr if r.returncode else '') for r in results],
                                     [(tool, 0, '') for tool, _, _ in writers(opened)])
                    for path, old in zip(documents, before):
                        self.assertNotEqual(path.read_text(), old)
                    self.assertEqual([p.name for p in (self.root / folder).iterdir() if p.name.endswith('.lock')], [])

    def test_target_and_observation_take_the_folder_or_a_document_in_it(self):
        for root, opened in self.ways():
            with self.subTest(root=root.name, opened=str(opened.relative_to(self.base))):
                cases = [(opened / 'alpha', 'alpha'), (opened / 'alpha/src', 'alpha'), (opened, self.handoff),
                         (opened / self.handoff, self.handoff), (opened / 'alpha/CONTEXT.md', 'alpha'),
                         (opened / 'alpha/not-made-yet.md', 'alpha'), (opened / self.handoff / 'SESSION_LOG.md', self.handoff)]
                results = self.run_from(root, [('sm-handoff-target', [path], None) for path, _ in cases] +
                                              [('sm-handoff-target', [opened, '--hub'], None)])
                for (path, folder), result in zip(cases + [(opened, self.handoff)], results):
                    self.assertEqual(result.returncode, 0, (path, result.stderr))
                    self.assertEqual(json.loads(result.stdout), {name: str(root / folder / name) for name in DOCS})
                for result in self.run_from(root, [('sm-registry-sync', [opened / 'alpha' / name, '--dry-run'], None)
                                                   for name in ('', 'src', *DOCS)]):
                    self.assertEqual(result.returncode, 0, (result.args, result.stderr))
                    self.assertIn('registry 관측: alpha ', result.stdout)

    def test_links_past_the_hub_root_are_still_refused(self):
        (self.root / 'shortcut').symlink_to('alpha', target_is_directory=True)
        (self.root / 'self').symlink_to('.', target_is_directory=True)
        (self.root / 'alpha/up').symlink_to('..', target_is_directory=True)
        (self.base / 'to-alpha').symlink_to(self.root / 'alpha', target_is_directory=True)
        (self.root / 'out').symlink_to(self.base, target_is_directory=True)
        (self.root / 'alpha/linked.md').symlink_to('SESSION_LOG.md')
        before = snapshot(self.documents())
        folders = [self.base / 'to-alpha', self.base / 'to-alpha/up/alpha', self.base / 'to-alpha/up/out/real/hub/alpha',
                   self.base / 'above/../hub-link/alpha']
        for opened in (self.root, self.by_parent, self.by_link):
            folders += [opened / 'shortcut', opened / 'self/alpha', opened / 'alpha/up/alpha', opened / 'out/real/hub/alpha',
                        opened / 'self' / self.handoff, opened / 'secret']
        for root in (self.root, self.by_link):
            for folder in folders:
                with self.subTest(root=root.name, folder=str(folder.relative_to(self.base))):
                    results = self.run_from(root, writers(folder))
                    self.assertEqual([r.returncode == 0 for r in results], [False] * 4, [r.stderr for r in results])
        self.assertEqual(snapshot(self.documents()), before)
        self.assertEqual([str(p) for folder in ('alpha', 'secret', self.handoff) for p in (self.root / folder).glob('.*.lock')], [])

    def test_a_document_path_opens_nothing_new(self):
        registry(self.root, [unit('alpha', do_not_read=['alpha/kept/**', 'alpha/.env.md']), unit('secret', sensitivity='high')])
        (self.root / 'alpha/kept').mkdir()
        (self.root / 'alpha/kept/note.md').write_text('KEPT')
        (self.root / 'loose').mkdir()
        for opened in (self.root, self.by_link):
            paths = [opened / 'alpha/kept/note.md', opened / 'secret/CONTEXT.md', opened / 'loose/a.md', opened / 'nowhere/a.md',
                     opened / 'alpha/main.py', self.base / 'a.md']
            for tool in ('sm-handoff-target', 'sm-registry-sync'):
                for result in self.run_from(self.root, [(tool, [path], None) for path in paths]):
                    self.assertNotEqual(result.returncode, 0, result.args)
            # Whether a denied file is there or not makes no difference to the answer.
            answers = []
            for there in (False, True):
                if there:
                    (self.root / 'alpha/.env.md').write_text('KEPT')
                answers.append([(r.returncode, r.stdout) for r in self.run_from(self.root, [('sm-handoff-target', [opened / 'alpha/.env.md'], None)])])
            self.assertEqual(answers[0], answers[1])
            (self.root / 'alpha/.env.md').unlink()

    def test_a_denied_folder_with_a_document_name_is_not_told_apart(self):
        registry(self.root, [unit('alpha', do_not_read=['alpha/kept.md', 'alpha/kept.md/**'])])
        place = self.root / 'alpha/kept.md'
        for opened in (self.root, self.by_link):
            paths = [opened / 'alpha/kept.md', opened / 'alpha/kept.md/x.md', opened / 'alpha/kept.md/src']
            answers = []
            for make in (lambda: None, lambda: place.write_text('KEPT'), lambda: place.mkdir(), lambda: place.symlink_to('gone')):
                make()
                answers.append([(r.returncode, r.stdout, r.stderr) for r in self.run_from(self.root, [
                    (tool, [path, *extra], None) for path in paths for tool, *extra in (['sm-handoff-target'], ['sm-registry-sync', '--dry-run'])])])
                if place.is_dir():
                    place.rmdir()
                elif os.path.lexists(place):
                    place.unlink()
            self.assertEqual(answers[1:], answers[:1] * 3)

    def test_a_project_folder_with_a_document_name_is_a_folder(self):
        # Told by the registry, not by the disk. An unregistered one is no way into the hub's own record either.
        registry(self.root, [unit('alpha', handoff_docs=DOCS), unit('notes', path='box/Notes.md', handoff_docs=list(DOCS))])
        (self.root / 'box/Notes.md/src').mkdir(parents=True)
        (self.root / 'loose.md').mkdir()
        for opened in (self.root, self.by_link):
            folder = opened / 'box/Notes.md'
            for result in self.run_from(self.root, [('sm-handoff-target', [path], None) for path in (folder, folder / 'src', folder / 'CONTEXT.md')]):
                self.assertEqual(json.loads(result.stdout), {name: str(self.root / 'box/Notes.md' / name) for name in DOCS}, result.stderr)
            refused, hub_work = self.run_from(self.root, [('sm-handoff-target', [opened / name], None) for name in ('loose.md', 'AGENTS.md')])
            self.assertNotEqual(refused.returncode, 0)
            self.assertEqual(json.loads(hub_work.stdout)['CONTEXT.md'], str(self.root / self.handoff / 'CONTEXT.md'))

    def test_respelling(self):
        root = self.root
        for path in (self.by_link, self.by_parent):
            self.assertEqual(under_root(root, path), root)
            self.assertEqual(under_root(root, path / 'alpha/new/x.md'), root / 'alpha/new/x.md')
            self.assertEqual(under_root(path, root / 'alpha'), path / 'alpha')
        (self.root / 'loop').symlink_to('loop')
        for path in (root, root / 'alpha', self.base, self.base / 'real', self.base / 'nowhere/x', Path('/'),
                     self.root / 'loop/x', self.base / 'above/../hub-link/alpha'):
            self.assertEqual(under_root(root, path), path)

    def test_opened_in_another_letter_case(self):
        if not case_insensitive_fs(self.base):
            self.skipTest('case-sensitive file system: another case is another folder')
        results = self.run_from(self.root, writers(self.base / 'real/HUB/alpha'))
        self.assertEqual([r.returncode for r in results], [0] * 4, [r.stderr for r in results])


if __name__ == '__main__':
    unittest.main(verbosity=2)

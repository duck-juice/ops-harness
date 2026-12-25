#!/usr/bin/env python3
"""Archives of registered documents open without being registered themselves, and nothing else opens with them."""
import errno
import json
import os
import random
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from v2_fixture import CANARY, create_hub, hub_doc, hub_layout, ledger_rows, run_ops, unit, write_body, write_registry
from harness_paths import GlobMatcher, case_insensitive_fs, contains
from ops_runtime_core import (BodyReadFailure, PolicyBlocked, PolicyGuard, RuntimeFailure, load_hub_registry,
                              validate_confirmation)

DOCS = ['CONTEXT.md', 'DECISIONS.md', 'SESSION_LOG.md']
OPEN = ['CONTEXT.archive.md', 'SESSION_LOG.archive.md', 'CONTEXT.archive.001.md', 'SESSION_LOG.archive.010.md', 'SESSION_LOG.archive.999.md']
CLOSED = ['DECISIONS.archive.md', 'DECISIONS.archive.001.md', 'NOTES.archive.md', 'AGENTS.archive.md', 'SESSION_LOG.archive.000.md',
          'SESSION_LOG.archive.1.md', 'SESSION_LOG.archive.0001.md', 'SESSION_LOG.archive.00\uff11.md', 'SESSION_LOG.archive.001',
          'SESSION_LOG-archive-1.md', 'SESSION_LOG.archive.001.archive.md', 'SESSION_LOG.archive.md.bak', 'xSESSION_LOG.archive.md',
          'session_log.archive.md', 'sub/SESSION_LOG.archive.md', './SESSION_LOG.archive.md', 'SESSION_LOG.archive.md\n',
          'SESSION_LOG.archive.md/', '../beta/SESSION_LOG.archive.md', 'SESSION_LOG.ARCHIVE.md']


class Base(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = create_hub(Path(self.temp.name).resolve() / 'hub', [unit(handoff_docs=DOCS)])
        for name in DOCS:
            write_body(self.root, 'alpha/' + name, 'text of ' + name)

    def tearDown(self):
        self.temp.cleanup()

    def guard(self, units=None, meta=None, **hooks):
        if units is not None:
            write_registry(self.root, json.loads(json.dumps(units)), **(meta or {}))  # no list twice: YAML would alias it
        return PolicyGuard(self.root, load_hub_registry(self.root), **hooks)

    def listed(self, guard, confirm=None):
        return [entry['relative_path'] for entry in guard.context('alpha', confirm).manifest]

    def refused(self, guard, path, confirm=None, name='alpha'):
        with self.assertRaises(PolicyBlocked, msg=path) as caught:
            guard.read(name, path, confirm)
        return str(caught.exception)


class Names(Base):
    def test_archives_of_registered_documents(self):
        for name in OPEN:
            write_body(self.root, 'alpha/' + name, 'text of ' + name)
        guard = self.guard()
        for name in OPEN:
            self.assertEqual(guard.read('alpha', name)[0]['content'], 'text of ' + name)
        entries = guard.context('alpha').manifest
        self.assertEqual([entry['relative_path'] for entry in entries],
                         DOCS + ['CONTEXT.archive.md', 'CONTEXT.archive.001.md', 'SESSION_LOG.archive.md', 'SESSION_LOG.archive.010.md',
                                 'SESSION_LOG.archive.999.md'])
        self.assertTrue(all(entry['exists'] and entry['size_bytes'] and not entry['over_limit'] for entry in entries))
        # The same through the command, and one that is not there is missing, not forbidden.
        shown = json.loads(run_ops(self.root, 'read', 'alpha', 'SESSION_LOG.archive.010.md', '--json').stdout)
        self.assertEqual(shown['data']['content'], 'text of SESSION_LOG.archive.010.md')
        with self.assertRaises(BodyReadFailure):
            guard.read('alpha', 'SESSION_LOG.archive.002.md')

    def test_only_what_exists_is_listed_and_a_registered_one_once(self):
        self.assertEqual(self.listed(self.guard()), DOCS)
        write_body(self.root, 'alpha/CONTEXT.archive.md', 'old')
        self.assertEqual(self.listed(self.guard([unit(handoff_docs=['CONTEXT.archive.md'] + DOCS)])), ['CONTEXT.archive.md'] + DOCS)

    def test_a_long_row_of_archives_is_listed_from_the_newest(self):
        for number in range(1, 60):
            write_body(self.root, 'alpha/SESSION_LOG.archive.%03d.md' % number, 'old')
        guard = self.guard()
        listed = self.listed(guard)
        self.assertLessEqual(len(listed), 40)
        self.assertEqual(listed[-1], 'SESSION_LOG.archive.059.md')
        self.assertEqual(guard.read('alpha', 'SESSION_LOG.archive.001.md')[0]['content'], 'old')  # readable all the same

    def test_every_other_name_stays_closed(self):
        for name in CLOSED:
            if name == name.strip('/\n') and not name.startswith('.'):
                path = self.root / 'alpha' / name
                if not path.exists():
                    write_body(self.root, 'alpha/' + name, CANARY)
        guard = self.guard([unit(handoff_docs=DOCS), unit('beta', handoff_docs=DOCS)])
        with patch('ops_runtime_core.os.open', side_effect=AssertionError('opened')):
            for name in CLOSED:
                self.refused(guard, name)
        self.assertEqual(self.listed(guard), DOCS)

    def test_the_document_itself_has_to_be_registered(self):
        for name in OPEN:
            write_body(self.root, 'alpha/' + name, CANARY)
        guard = self.guard([unit(handoff_docs=['DECISIONS.md', 'SESSION_LOG.archive.md'])])
        self.assertEqual(guard.read('alpha', 'SESSION_LOG.archive.md')[0]['content'], CANARY)
        for name in OPEN:
            if name != 'SESSION_LOG.archive.md':
                self.refused(guard, name)
        # In a folder of the project the archive goes with the document of that folder.
        write_body(self.root, 'alpha/sub/CONTEXT.md', 'sub')
        write_body(self.root, 'alpha/sub/CONTEXT.archive.md', 'sub old')
        guard = self.guard([unit(handoff_docs=['sub/CONTEXT.md'])])
        self.assertEqual(guard.read('alpha', 'sub/CONTEXT.archive.md')[0]['content'], 'sub old')
        self.refused(guard, 'CONTEXT.archive.md')


class Protected(Base):
    def test_links_and_what_is_not_a_plain_file(self):
        write_body(self.root, 'alpha/private-notes.md', CANARY)
        write_body(self.root, 'beta/CONTEXT.md', CANARY)
        outside = Path(self.temp.name) / 'outside.md'
        outside.write_text(CANARY)
        guard = self.guard([unit(handoff_docs=DOCS), unit('beta', handoff_docs=DOCS)])
        for name in ('SESSION_LOG.archive.md', 'SESSION_LOG.archive.001.md'):
            path = self.root / 'alpha' / name
            shapes = {'link inside': lambda: path.symlink_to('private-notes.md'), 'link to a registered one': lambda: path.symlink_to('CONTEXT.md'),
                      'link to another project': lambda: path.symlink_to('../beta/CONTEXT.md'), 'link outside': lambda: path.symlink_to(outside),
                      'hard link': lambda: os.link(self.root / 'alpha/private-notes.md', path), 'folder': path.mkdir,
                      'fifo': lambda: os.mkfifo(path), 'circle': lambda: path.symlink_to(name)}
            for shape, make in shapes.items():
                with self.subTest(name=name, shape=shape):
                    make()
                    self.assertEqual(self.listed(guard), DOCS)
                    self.refused(guard, name)
                    path.rmdir() if shape == 'folder' else path.unlink()

    def test_swapped_for_a_link_after_the_check(self):
        protected = write_body(self.root, 'beta/secret.md', CANARY)
        path = write_body(self.root, 'alpha/SESSION_LOG.archive.md', 'old')
        def swap(target):
            path.unlink()
            path.symlink_to(protected)
        guard = self.guard([unit(handoff_docs=DOCS), unit('beta', sensitivity='high', handoff_docs=[])], after_validate=swap)
        with self.assertRaises(BodyReadFailure):
            guard.read('alpha', 'SESSION_LOG.archive.md')
        path.unlink()
        path.write_text('old')
        def link(target):
            os.link(target, target.with_name('second-name.md'))
        with self.assertRaises(BodyReadFailure):
            self.guard(after_validate=link).read('alpha', 'SESSION_LOG.archive.md')

    def test_denied(self):
        """An archive holds old text of its document, so what closes the document or the newest archive closes the rest."""
        latest, numbered = 'SESSION_LOG.archive.md', 'SESSION_LOG.archive.001.md'
        cases = [('alpha/SESSION_LOG.archive.md', []), ('alpha/*.archive.md', []), ('alpha/SESSION_LOG.archive.001.md', [latest]),
                 ('alpha/*.archive.0*.md', [latest]), ('alpha/*archive*', []), ('alpha/other/**', [latest, numbered])]
        for how in ('do_not_read', 'default_deny'):
            for pattern, still_open in cases:
                with self.subTest(how=how, pattern=pattern):
                    answers = []
                    for there in (True, False):
                        for name in (latest, numbered):
                            path = self.root / 'alpha' / name
                            path.write_text(CANARY) if there else path.unlink()
                        docs = [unit(handoff_docs=DOCS, **({'do_not_read': [pattern]} if how == 'do_not_read' else {}))]
                        guard = self.guard(docs, {'default_deny': [pattern]} if how == 'default_deny' else None)
                        closed = [name for name in (latest, numbered) if name not in still_open]
                        answers.append([self.refused(guard, name) for name in closed])
                        self.assertEqual(self.listed(guard), DOCS + (still_open if there else []))
                        if there:
                            for name in still_open:
                                self.assertEqual(guard.read('alpha', name)[0]['content'], CANARY)
                    self.assertEqual(answers[0], answers[1])  # the answer does not tell whether a denied file is there

    def test_archive_of_a_denied_document(self):
        for name in OPEN:
            write_body(self.root, 'alpha/' + name, CANARY)
        guard = self.guard([unit(handoff_docs=DOCS, do_not_read=['alpha/SESSION_LOG.md'])])
        for name in ('SESSION_LOG.archive.md', 'SESSION_LOG.archive.010.md', 'SESSION_LOG.archive.999.md'):
            self.refused(guard, name)
        self.assertEqual(guard.read('alpha', 'CONTEXT.archive.md')[0]['content'], CANARY)
        # A copy of a project carries the denies of its origin.
        write_body(self.root, 'copy/CONTEXT.archive.md', CANARY)
        write_body(self.root, 'copy/CONTEXT.md', CANARY)
        guard = self.guard([unit(handoff_docs=[], do_not_read=['alpha/CONTEXT.md']), unit('copy', derived_from='alpha', handoff_docs=['CONTEXT.md'])])
        self.refused(guard, 'CONTEXT.archive.md', name='copy')

    def test_high_project_asks_and_keeps_the_ledger(self):
        write_body(self.root, 'alpha/SESSION_LOG.archive.md', CANARY)
        for units in ([unit(sensitivity='high', handoff_docs=DOCS)],
                      [unit('parent', primary_path='.keep/parent', sensitivity='high', handoff_docs=[]), unit(derived_from='parent', handoff_docs=DOCS)]):
            with self.subTest(units[0]['name']):
                before = len(ledger_rows(self.root))
                guard = self.guard(units)
                blocked = guard.context('alpha')
                self.assertEqual((blocked.context_status, blocked.manifest), ('blocked', []))
                with patch('ops_runtime_core.os.open', side_effect=AssertionError('opened')):
                    self.assertEqual(self.refused(guard, 'SESSION_LOG.archive.md'), 'confirmation required')
                self.assertEqual(len(ledger_rows(self.root)), before)
                self.assertEqual(self.listed(guard, 'look at old records'), DOCS + ['SESSION_LOG.archive.md'])
                data, warnings = guard.read('alpha', 'SESSION_LOG.archive.md', 'look at old records')
                self.assertEqual((data['content'], warnings[0]['code']), (CANARY, 'W_HIGH_CONFIRMED'))
                self.assertEqual([(row['command'], row['paths']) for row in ledger_rows(self.root)[before:]],
                                 [('context', []), ('read', ['SESSION_LOG.archive.md'])])
                with patch.object(guard, '_ledger', side_effect=RuntimeFailure('unwritable')), \
                        patch('ops_runtime_core.os.read', side_effect=AssertionError('read before the ledger')):
                    with self.assertRaises(RuntimeFailure):
                        guard.read('alpha', 'SESSION_LOG.archive.md', 'look at old records')

    def test_folder_of_another_project(self):
        write_body(self.root, 'alpha/child/CONTEXT.archive.md', CANARY)
        write_body(self.root, 'beta/CONTEXT.archive.md', CANARY)
        write_body(self.root, 'beta/CONTEXT.md', CANARY)
        (self.root / 'alpha/sub').symlink_to('../beta')
        guard = self.guard([unit(handoff_docs=['child/CONTEXT.md', 'sub/CONTEXT.md', 'SESSION_LOG.md']),
                            unit('child', primary_path='alpha/child', handoff_docs=[]), unit('beta', sensitivity='high', handoff_docs=[])])
        for name in ('child/CONTEXT.archive.md', 'sub/CONTEXT.archive.md', 'child/CONTEXT.archive.001.md'):
            self.refused(guard, name)


class Hub(Base):
    """The hub's own documents are known by name; numbered archives of the two that move text belong to them."""

    def test_numbered_archives_of_the_hub(self):
        guard = self.guard()
        for name in ('CONTEXT.archive.001.md', 'SESSION_LOG.archive.120.md'):
            write_body(self.root, hub_layout(self.root).hub_doc_rel(name), 'old hub text')
            self.assertEqual(guard.read_hub(hub_layout(self.root).hub_doc_rel(name)), 'old hub text')
        for name in ('DECISIONS.archive.001.md', 'SESSION_LOG.archive.000.md', 'SESSION_LOG.archive.01.md', 'SESSION_LOG.archive.0001.md', 'LESSONS.archive.001.md'):
            with self.assertRaises(PolicyBlocked, msg=name):
                guard.read_hub(hub_layout(self.root).hub_doc_rel(name))

    def test_links_and_denies(self):
        relative = hub_layout(self.root).hub_doc_rel
        path = hub_doc(self.root, 'SESSION_LOG.archive.001.md')
        path.parent.mkdir(parents=True, exist_ok=True)
        secret = write_body(self.root, 'alpha/private-notes.md', CANARY)
        for make in (lambda: path.symlink_to(secret), lambda: os.link(secret, path)):
            make()
            with self.assertRaises(RuntimeFailure):
                self.guard().read_hub(relative(path.name))
            path.unlink()
        path.write_text(CANARY)
        for denied in ('SESSION_LOG.md', 'SESSION_LOG.archive.md', 'SESSION_LOG.archive.001.md'):
            with self.subTest(denied), self.assertRaises(PolicyBlocked):
                self.guard([unit(handoff_docs=DOCS)], {'default_deny': [relative(denied)]}).read_hub(relative(path.name))


# ---- random hubs: what v0.3.1 opened stays open with the same text, and what opened since is only what may.

ARCHIVE = re.compile(r'(?:(.*)/)?(CONTEXT|SESSION_LOG)\.archive(?:\.(?!000)[0-9]{3})?\.md')
NAMES = DOCS + ['CONTEXT.archive.md', 'SESSION_LOG.archive.md', 'CONTEXT.archive.001.md', 'SESSION_LOG.archive.001.md',
                'SESSION_LOG.archive.002.md', 'DECISIONS.archive.md', 'SESSION_LOG.archive.000.md', 'notes.md']
PROBES = NAMES + ['sub/' + name for name in NAMES[:5]] + ['../b/CONTEXT.archive.md', 'x/CONTEXT.archive.md', 'x/SESSION_LOG.md', 'x/SESSION_LOG.archive.001.md']


def v031_read(guard, name, path, confirm):
    """PolicyGuard.read as it was in v0.3.1, kept here to compare with."""
    owner = guard.registry.unit(name)
    reason = validate_confirmation(guard.registry, owner, confirm)
    guard._grade(owner, reason is not None)
    if path not in owner.handoff_docs:
        raise PolicyBlocked('read path is not declared')
    real_path = guard.validate_path(owner.name, path, reason is not None)
    before = guard._stat_target(real_path)
    return guard._read_prevalidated(owner, path, real_path, before, reason is not None, 200_000)


def random_hub(base, r):
    root = create_hub(base, [])
    paths = r.sample(['a', 'a/x', 'b', 'b/x', 'c', 'deep/d'], r.randint(2, 5))
    for path in sorted(paths):
        folder = root / path
        if not folder.exists() and not folder.is_symlink() and folder.parent.is_dir() and r.random() < .15:
            folder.symlink_to(root / r.choice(paths))
        if folder.is_symlink():
            continue
        for where in (folder, folder / 'sub'):
            try:
                where.mkdir(parents=True, exist_ok=True)
            except OSError:  # below a link that runs in a circle
                break
            for name in NAMES:
                path_, how = where / name, r.random()
                if os.path.lexists(path_) or how < .25:
                    continue
                if how < .80:
                    path_.write_text('## D-0001 · x\ntext of %s\n' % path_.relative_to(root) + 'x' * (200_000 if how < .28 else 0))
                elif how < .88:
                    path_.symlink_to(root / r.choice(paths) / r.choice(NAMES))
                elif how < .94 and (where / 'notes.md').is_file():
                    os.link(where / 'notes.md', path_)
                elif how < .97:
                    path_.mkdir()
    denies = lambda path: [path + '/CONTEXT.md', path + '/SESSION_LOG.archive.md', path + '/*.archive.*.md', path + '/sub/**', path + '/*.archive.md',
                           path + '/notes.md', '**/CONTEXT.archive.001.md', path + '/S*']
    units = []
    for number, path in enumerate(sorted(paths)):
        docs = r.sample(DOCS + ['sub/CONTEXT.md', 'SESSION_LOG.archive.md', 'x/SESSION_LOG.md', 'notes.md'], r.randint(1, 5))
        value = unit('u%d' % number, primary_path=path, handoff_docs=docs, sensitivity=r.choice(['low', 'low', 'low', 'med', 'high']))
        if r.random() < .5:
            value['do_not_read'] = r.sample(denies(path), r.randint(1, 2))
        if number and r.random() < .15:
            value['derived_from'] = 'u0'
        units.append(value)
    write_registry(root, units, default_deny=r.sample(denies(r.choice(paths)), r.randint(0, 1)))
    return root


def verdict(call):
    try:
        return 'text', call()
    except RuntimeFailure as exc:
        return exc.error_code, getattr(exc, 'block_reason', None)


class RandomHubs(unittest.TestCase):
    HUBS = 60

    def real(self, path):
        """Where a path leads, or None when it runs in a circle."""
        try:
            path.stat()
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                return None
        return path.resolve()

    def may_open(self, root, registry, owner, path, confirm):
        """Worked out from the registry and the disk alone, without the guard: may an archive that is not registered open?"""
        match = ARCHIVE.fullmatch(path)
        if not match or (registry.applied_sensitivity(owner) == 'high' and not confirm):
            return False
        folder = match.group(1) + '/' if match.group(1) else ''
        document, latest = folder + match.group(2) + '.md', folder + match.group(2) + '.archive.md'
        file = root / owner.primary_path / path
        if document not in owner.handoff_docs or file.is_symlink() or not file.is_file() or file.stat().st_nlink != 1:
            return False
        if any(self.real(root / each.primary_path) is None for each in registry.units):
            return False  # nothing can be judged by a project that leads nowhere
        matcher, home = GlobMatcher(registry.effective_denies, case_insensitive_fs(root)), (root / owner.primary_path).resolve()
        for name in (document, latest, path):
            lexical = root / owner.primary_path / name
            real = self.real(lexical)
            if real is None or not contains(home, real) or any(matcher.matches(p.relative_to(root).as_posix()) for p in (lexical, real)):
                return False
            for other in registry.units:
                if other.name != owner.name and any(contains(place, target) and not contains(place, start) for place, target, start in (
                        (root / other.primary_path, lexical, root / owner.primary_path), ((root / other.primary_path).resolve(), real, home))):
                    return False
                if other.name != owner.name and (root / other.primary_path).resolve() == home:
                    return False
                if registry.applied_sensitivity(other) == 'high' and not confirm and contains((root / other.primary_path).resolve(), real):
                    return False
        return True

    def test_only_archives_that_may_open_opened_since(self):
        opened = compared = valid = 0
        with tempfile.TemporaryDirectory() as folder:
            for seed in range(self.HUBS):
                root = random_hub(Path(folder).resolve() / ('hub%d' % seed), random.Random(seed))
                try:
                    registry = load_hub_registry(root)
                except RuntimeFailure:
                    continue
                valid += 1
                for owner in registry.units:
                    confirms = (None, 'random test') if registry.applied_sensitivity(owner) == 'high' else (None,)
                    for confirm in confirms:
                        guard = PolicyGuard(root, registry)
                        readable = []
                        for path in PROBES:
                            with self.subTest(seed=seed, project=owner.name, path=path, confirm=bool(confirm)):
                                old = verdict(lambda: v031_read(PolicyGuard(root, registry), owner.name, path, confirm))
                                new = verdict(lambda: guard.read(owner.name, path, confirm)[0]['content'])
                                compared += 1
                                if path in owner.handoff_docs:
                                    self.assertEqual(new, old)
                                    continue
                                may = self.may_open(root, registry, owner, path, confirm)
                                self.assertEqual(new[0] in ('text', 'E_BOUNDS_EXCEEDED'), may, new[0])
                                if may:
                                    opened += 1
                                    readable.append(path)
                                    if new[0] == 'text':
                                        self.assertEqual(new[1], (root / owner.primary_path / path).read_text())
                        shown = verdict(lambda: [entry['relative_path'] for entry in guard.context(owner.name, confirm).manifest])
                        if shown[0] == 'text' and shown[1]:
                            self.assertEqual(shown[1][:len(owner.handoff_docs)], list(owner.handoff_docs))
                            extra = shown[1][len(owner.handoff_docs):]
                            self.assertEqual(sorted(set(extra) & set(PROBES)), sorted(readable))
                            self.assertEqual([p for p in extra if not self.may_open(root, registry, owner, p, confirm)], [])
        self.assertGreater(valid, self.HUBS // 2)
        self.assertGreater(opened, 50)
        self.assertGreater(compared, 3000)


if __name__ == '__main__':
    unittest.main(verbosity=2)

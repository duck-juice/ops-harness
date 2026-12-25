"""`ops link-skills`: the opening and closing skills linked into a registered project's own folder, so an agent
opened there sees them. Nothing is made without the user's words, nothing of the user's is overwritten or tracked,
and everything made can be taken back."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'lib'))
import layout_fixture as lf  # noqa: E402
from v2_fixture import child_env, create_hub, run_ops, unit, write_registry  # noqa: E402

OPENER, CLOSER = 'session-manager-opener', 'session-manager-closer'
LINE = '/.agents/skills/session-manager-*er'


def git(cwd, *args):
    env = dict(os.environ, GIT_CONFIG_GLOBAL='/dev/null', GIT_CONFIG_NOSYSTEM='1')
    done = subprocess.run(['git', '-C', str(cwd), '-c', 'user.name=t', '-c', 'user.email=t@example.invalid', *args],
                          env=env, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    return done.stdout


class ProjectLinkTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.root = self.base / 'hub'
        create_hub(self.root, [unit('alpha'), unit('beta')])
        self.layout = lf.hub_layout(self.root)
        self.project = self.root / 'alpha'
        self.project.mkdir()
        (self.root / 'beta').mkdir()
        git(self.project, 'init', '-q')
        # doctor reports the hub's own links in the same item: they are made so that only project links can differ.
        done = subprocess.run([sys.executable, '-B', str(REPO / 'bin' / 'gen-skill-links')], capture_output=True,
                              text=True, env=child_env(self.root))
        self.assertEqual(done.returncode, 0, done.stderr)

    def ops(self, *args, code=0):
        done = run_ops(self.root, 'link-skills', '--json', *args)
        self.assertEqual(done.returncode, code, done.stdout + done.stderr)
        return json.loads(done.stdout)

    def link(self, name, project=None):
        return (project or self.project) / '.agents' / 'skills' / name

    def exclude(self):
        path = self.project / '.git' / 'info' / 'exclude'
        return path.read_text(encoding='utf-8').splitlines() if path.exists() else []

    def make(self, name='alpha'):
        return self.ops('--project', name, '--confirmed', 'yes, make them')['data']['projects'][0]

    def moved(self, to):
        self.make()
        target = self.root / to
        target.parent.mkdir(parents=True, exist_ok=True)
        self.project.rename(target)
        write_registry(self.root, [unit('alpha', to), unit('beta')])
        return target

    def assert_taken_back(self, project):
        self.ops('--all', '--remove', '--confirmed', 'take them out')
        self.assertFalse((project / '.agents').exists())
        self.assertNotIn(LINE, (project / '.git' / 'info' / 'exclude').read_text(encoding='utf-8').splitlines())

    def test_a_moved_project_is_linked_again_and_taken_back(self):
        for to in ('renamed', 'group/renamed'):
            with self.subTest(to=to):
                project = self.moved(to)
                self.assertEqual(self.make()['skipped'], [])
                for name in (OPENER, CLOSER):
                    self.assertTrue(self.link(name, project).exists())
                self.assert_taken_back(project)
                project.rename(self.project)
                write_registry(self.root, [unit('alpha'), unit('beta')])

    def test_removal_finds_a_moved_project_where_the_registry_has_it(self):
        for to in ('renamed', 'group/renamed'):
            with self.subTest(to=to):
                project = self.moved(to)
                self.assert_taken_back(project)
                project.rename(self.project)
                write_registry(self.root, [unit('alpha'), unit('beta')])

    def test_a_folder_that_cannot_be_found_stays_in_the_ledger(self):
        self.make()
        self.project.rename(self.root / 'somewhere')
        found = self.ops('--all', '--remove', '--confirmed', 'take them out')['data']['projects'][0]
        self.assertIn('registry', found['skipped'][0]['reason'])
        write_registry(self.root, [unit('alpha', 'somewhere'), unit('beta')])
        self.assert_taken_back(self.root / 'somewhere')

    def test_a_link_that_reads_as_ours_is_taken_as_ours(self):
        self.make()
        lf.output_path(self.root, 'project_links').unlink()
        found = self.make()
        self.assertEqual(found['skipped'], [])
        self.assertEqual(len(found['kept']), 2)
        # Who made the folders cannot be told any more, so only the links and the line are taken back.
        self.ops('--all', '--remove', '--confirmed', 'take them out')
        self.assertFalse(os.path.lexists(self.link(CLOSER)))
        self.assertNotIn(LINE, self.exclude())
        lf.output_path(self.root, 'project_links').unlink()
        self.make()
        lf.output_path(self.root, 'project_links').unlink()
        self.ops('--all', '--remove', '--confirmed', 'take them out')
        self.assertFalse(os.path.lexists(self.link(CLOSER)))

    def test_a_high_project_is_not_linked_and_its_folder_is_not_named(self):
        high = unit('vault', 'work/zz-hidden-path', sensitivity='high')
        write_registry(self.root, [unit('alpha'), high])
        (self.root / 'work' / 'zz-hidden-path').mkdir(parents=True)
        for args in (('--dry-run',), ('--project', 'vault', '--confirmed', 'yes')):
            done = self.ops(*args)
            self.assertNotIn('zz-hidden', json.dumps(done))
            row = done['data']['projects'][-1]
            self.assertIn('high', row['skipped'][0]['reason'])
        self.assertFalse((self.root / 'work' / 'zz-hidden-path' / '.agents').exists())

    def test_a_project_raised_to_high_is_named_without_its_folder(self):
        write_registry(self.root, [unit('alpha', 'work/zz-hidden-path')])
        folder = self.root / 'work' / 'zz-hidden-path'
        folder.mkdir(parents=True)
        self.make()
        write_registry(self.root, [unit('alpha', 'work/zz-hidden-path', sensitivity='high')])
        self.link(CLOSER, folder).unlink()
        found = json.loads(run_ops(self.root, 'doctor', '--json').stdout)['data']['results']
        row = next(r for r in found if r['id'] == 'skill-links')
        self.assertEqual(row['status'], 'warn')
        self.assertIn('alpha', row['reason'])
        self.assertNotIn('zz-hidden', row['reason'])
        for args in (('--dry-run',), ('--confirmed', 'take them out')):
            self.assertNotIn('zz-hidden', json.dumps(self.ops('--all', '--remove', *args)))
        self.assertFalse((folder / '.agents').exists())

    def test_no_link_is_made_where_the_registry_refuses_reading(self):
        for pattern in ('alpha/.agents/**', '**/.agents/**', 'alpha/.agents/skills/' + CLOSER):
            with self.subTest(pattern=pattern):
                write_registry(self.root, [unit('alpha', do_not_read=[pattern]), unit('beta')])
                found = self.ops('--project', 'alpha', '--dry-run')['data']['projects'][0]
                self.assertNotIn('alpha/.agents/skills/' + CLOSER, found['would_create'])
                self.assertTrue(any('refuses' in row['reason'] for row in found['skipped']))

    def test_the_preview_names_the_exclude_file_and_the_new_folders(self):
        found = self.ops('--project', 'alpha', '--dry-run')['data']['projects'][0]
        self.assertEqual(found['would_create_folders'], ['alpha/.agents', 'alpha/.agents/skills'])
        self.assertEqual(found['exclude_file'], str(self.project / '.git' / 'info' / 'exclude'))

    def test_git_is_told_not_to_fetch_what_it_lacks(self):
        from unittest import mock
        import project_links
        with mock.patch.object(project_links.subprocess, 'run') as run:
            project_links._git(self.project, 'status')
        self.assertEqual(run.call_args.kwargs['env']['GIT_NO_LAZY_FETCH'], '1')

    def test_dry_run_says_what_would_be_made_and_writes_nothing(self):
        found = self.ops('--project', 'alpha', '--dry-run')['data']['projects'][0]
        self.assertEqual(found['would_create'], ['alpha/.agents/skills/' + OPENER, 'alpha/.agents/skills/' + CLOSER])
        self.assertEqual(found['would_add_exclude'], [LINE])
        self.assertFalse((self.project / '.agents').exists())
        self.assertNotIn(LINE, self.exclude())

    def test_dry_run_without_a_unit_lists_every_project(self):
        names = [row['unit'] for row in self.ops('--dry-run')['data']['projects']]
        self.assertEqual(names, ['alpha', 'beta'])

    def test_making_needs_the_users_words_and_one_project(self):
        self.ops('--project', 'alpha', code=2)
        self.ops('--confirmed', 'yes', code=2)
        self.assertFalse((self.project / '.agents').exists())

    def test_links_reach_the_core_skills_and_stay_out_of_git(self):
        self.make()
        for name, skill in ((OPENER, 'opener'), (CLOSER, 'closer')):
            self.assertTrue(self.link(name).is_symlink())
            self.assertEqual(self.link(name).resolve(), REPO / 'skills' / skill)
        self.assertEqual(self.exclude().count(LINE), 1)
        self.assertEqual(git(self.project, 'status', '--porcelain'), '')
        self.make()
        self.assertEqual(self.exclude().count(LINE), 1)

    def test_a_users_own_entry_is_left_alone_and_not_hidden(self):
        own = self.link(CLOSER)
        own.mkdir(parents=True)
        (own / 'SKILL.md').write_text('mine', encoding='utf-8')
        found = self.make()
        self.assertEqual((own / 'SKILL.md').read_text(encoding='utf-8'), 'mine')
        self.assertFalse(own.is_symlink())
        self.assertEqual([row['path'] for row in found['skipped']], ['alpha/.agents/skills/' + CLOSER])
        self.assertIn('/.agents/skills/' + OPENER, self.exclude())
        self.assertNotIn(LINE, self.exclude())
        self.assertIn('.agents/skills/' + CLOSER, git(self.project, 'status', '--porcelain', '-uall'))

    def test_a_tracked_path_is_not_written_even_when_it_is_missing(self):
        own = self.link(CLOSER)
        own.parent.mkdir(parents=True)
        own.write_text('tracked', encoding='utf-8')
        git(self.project, 'add', '.agents')
        git(self.project, 'commit', '-qm', 'x')
        own.unlink()
        self.make()
        self.assertFalse(os.path.lexists(own))

    def test_a_linked_skills_folder_is_refused(self):
        shared = self.base / 'shared'
        shared.mkdir()
        (self.project / '.agents').symlink_to(shared)
        found = self.make()
        self.assertEqual(found['created'], [])
        self.assertEqual(list(shared.iterdir()), [])

    def test_a_project_without_git_gets_links_only(self):
        found = self.make('beta')
        self.assertEqual(len(found['created']), 2)
        self.assertEqual(found['added_exclude'], [])

    def test_a_folder_inside_a_repository_is_excluded_from_its_top(self):
        shutil.rmtree(self.project / '.git')
        git(self.root, 'init', '-q')
        self.make('beta')
        lines = (self.root / '.git' / 'info' / 'exclude').read_text(encoding='utf-8').splitlines()
        self.assertIn('/beta' + LINE, lines)

    def test_a_folder_registered_in_another_spelling_is_still_excluded(self):
        other = self.root / 'ALPHA'
        if not other.exists():
            self.skipTest('this disk tells upper and lower case apart')
        write_registry(self.root, [unit('alpha', 'ALPHA'), unit('beta')])
        self.make()
        self.assertEqual(self.exclude().count(LINE), 1)
        self.assertEqual(git(self.project, 'status', '--porcelain'), '')

    def test_remove_takes_back_only_what_was_made(self):
        info = self.project / '.git' / 'info'
        info.mkdir(exist_ok=True)
        (info / 'exclude').write_text('keep-me\n', encoding='utf-8')
        self.make()
        self.make('beta')
        self.ops('--all', '--remove', code=2)
        self.ops('--all', '--remove', '--confirmed', 'remove them')
        self.assertEqual(self.exclude(), ['keep-me'])
        self.assertFalse((self.project / '.agents').exists())
        self.assertFalse((self.root / 'beta' / '.agents').exists())

    def test_remove_leaves_a_link_the_repository_tracks(self):
        self.make()
        git(self.project, 'add', '-f', '.agents/skills/' + CLOSER)
        git(self.project, '-c', 'user.name=t', '-c', 'user.email=t@example.invalid', 'commit', '-qm', 'own link')
        lf.output_path(self.root, 'project_links').unlink()  # not in the ledger: only its text says whose it is
        preview = self.ops('--all', '--remove', '--dry-run')['data']['projects']
        self.assertEqual(preview[0]['would_remove'], ['alpha/.agents/skills/' + OPENER])
        self.ops('--all', '--remove', '--confirmed', 'take them out')
        self.assertTrue(self.link(CLOSER).is_symlink())
        self.assertFalse(os.path.lexists(self.link(OPENER)))

    def test_remove_keeps_a_link_the_user_replaced_and_a_folder_with_their_files(self):
        self.make()
        self.link(CLOSER).unlink()
        self.link(CLOSER).mkdir()
        self.ops('--project', 'alpha', '--remove', '--confirmed', 'remove them')
        self.assertTrue(self.link(CLOSER).is_dir())
        self.assertFalse(os.path.lexists(self.link(OPENER)))

    def doctor(self):
        done = run_ops(self.root, 'doctor', '--json')
        found = {r['id']: r for r in json.loads(done.stdout)['data']['results']}
        return found['skill-links']['status'], found['skill-links']['reason']

    def test_doctor_reports_missing_and_broken_links(self):
        self.assertEqual(self.doctor()[0], 'pass')
        self.make()
        self.assertEqual(self.doctor()[0], 'pass')
        self.link(CLOSER).unlink()
        status, reason = self.doctor()
        self.assertEqual(status, 'warn')
        self.assertIn('missing alpha/.agents/skills/' + CLOSER, reason)
        self.link(CLOSER).symlink_to('nowhere')
        self.assertIn('broken alpha/.agents/skills/' + CLOSER, self.doctor()[1])


if __name__ == '__main__':
    unittest.main()

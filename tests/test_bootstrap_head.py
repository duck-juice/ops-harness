"""What `ops bootstrap` says before its list of projects: where not to read, how many projects, which were worked on last.

An agent reads this response first and often cuts it off after some thousand bytes. In a hub of thirty projects the denied
areas stood behind the cut, nothing named the project "what I did last time" means, and the folders a single project
denies were only told after that project had been picked, that is, after a search for it.

A high project shows no more here than its line in the list already did: no date and no folder name.
"""
import datetime
import json
import os
import re
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.dont_write_bytecode = True
_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import layout_fixture as lf  # noqa: E402
from v2_fixture import CANARY, create_hub, run_ops, unit, write_body, write_registry  # noqa: E402
import bootstrap_head  # noqa: E402
import portfolio_status  # noqa: E402
from ops_runtime_core import PolicyGuard, RoutingProjection, load_hub_registry  # noqa: E402

DOCS = ('CONTEXT.md', 'SESSION_LOG.md')
TODAY = datetime.date.today()


def day(ago, clock=''):
    return (TODAY - datetime.timedelta(days=ago)).isoformat() + (clock and ' ' + clock)


def context(stamp, label='마지막 업데이트:'):
    return '# CONTEXT\n> %s %s | test\n\n## 현재 목표\n%s\n' % (label, stamp, CANARY)


def log(*stamps):
    return '# SESSION LOG\n' + ''.join('\n### %s | test — %s\n**요약:** %s\n' % (stamp, CANARY, CANARY) for stamp in stamps)


def project(name, folder=None, **more):
    more.setdefault('handoff_docs', list(DOCS))
    return unit(name, folder or 'work/' + name, **more)


class HeadCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = create_hub(Path(self.temp.name) / 'hub')

    def hub(self, units, **meta):
        write_registry(self.root, units, **meta)

    def write(self, name, context_text=None, log_text=None, changed=None):
        """The project's documents; changed is how many days ago the files were last written (default: just now)."""
        for file, text in zip(DOCS, (context_text, log_text)):
            if text is not None:
                path = write_body(self.root, 'work/%s/%s' % (name, file), text)
                if changed is not None:
                    os.utime(str(path), (time.time() - changed * 86400,) * 2)

    def boot(self):
        done = run_ops(self.root, 'bootstrap', '--json')
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertNotIn(CANARY, done.stdout)
        return json.loads(done.stdout)

    def recent(self):
        return [(row['name'], row['date']) for row in self.boot()['data']['recent']]


class ShapeTests(HeadCase):
    def test_what_a_cut_off_reading_must_still_show_comes_first(self):
        self.hub([project('p%02d' % i, purpose='a synthetic project with a purpose of usual length, number %d' % i,
                          do_not_read=['work/p%02d/private/**' % i] if i % 10 == 0 else []) for i in range(80)],
                 default_deny=['tmp/**', '**/.env'])
        self.write('p07', context(day(1)))
        done = run_ops(self.root, 'bootstrap', '--json')
        self.assertGreater(len(done.stdout), 8000)
        value = json.loads(done.stdout)
        self.assertEqual(list(value['data']), ['unit_count', 'default_deny', 'do_not_read', 'recent', 'units'])
        self.assertEqual(value['data']['unit_count'], 80)
        head = done.stdout[:4000]
        for text in ('"**/.env"', '"work/p70/private/**"', '"unit_count":80', '"recent":[{"name":"p07"'):
            self.assertIn(text, head)

    def test_the_fields_of_v031_are_unchanged(self):
        self.hub([project('alpha', keywords=['k']), project('safe', sensitivity='high'), project('child', 'work/safe/child')],
                 default_deny=['tmp/**'])
        value, registry = self.boot(), load_hub_registry(self.root)
        self.assertEqual(list(value), ['schema_version', 'command', 'registry_revision', 'data', 'warnings'])
        self.assertEqual((value['schema_version'], value['command'], value['warnings']), ('2.0', 'bootstrap', []))
        self.assertEqual(value['registry_revision'], registry.revision)
        self.assertEqual(value['data']['units'], RoutingProjection.units(registry))
        self.assertEqual(value['data']['default_deny'], ['tmp/**'])

    def test_an_empty_hub_has_empty_lists(self):
        self.assertEqual(self.boot()['data'], {'default_deny': [], 'do_not_read': [], 'unit_count': 0, 'recent': [], 'units': []})


class DoNotReadTests(HeadCase):
    def denied(self):
        data = self.boot()['data']
        return data['do_not_read'], data.get('do_not_read_unlisted', 0)

    def test_every_project_s_denied_paths_are_listed_once(self):
        self.hub([project('alpha', do_not_read=['work/alpha/private/**', '**/*.key']),
                  project('beta', do_not_read=['**/*.key', 'tmp/**'], sensitivity='med'), project('gamma')], default_deny=['tmp/**'])
        self.assertEqual(self.denied(), (['work/alpha/private/**', '**/*.key'], 0))

    def test_a_copy_lists_what_it_takes_from_its_origin(self):
        self.hub([project('alpha', do_not_read=['work/alpha/private/**']), project('copy', derived_from='alpha')])
        self.assertEqual(self.denied(), (['work/alpha/private/**', 'work/copy/private/**'], 0))

    def test_the_folder_of_a_high_project_is_never_named(self):
        """Not by its own patterns, by those of a project inside it or of a copy, nor by a pattern of another project."""
        self.hub([project('safe', 'work/acme-merger', sensitivity='high', do_not_read=['work/acme-merger/drafts/**']),
                  project('inner', 'work/acme-merger/tools', do_not_read=['work/acme-merger/tools/keys/**']),
                  project('copy', 'work/second', derived_from='safe'),
                  project('alpha', do_not_read=['work/acme-merger/**', 'work/ACME-merger/x.md', '**/acme-merger/**', 'work/acme-*/**',
                                                'work/?cme-merger', 'work/*/private/**', 'work/alpha/private/**', '**/*.key'])])
        listed, unlisted = self.denied()
        self.assertEqual(listed, ['work/*/private/**', 'work/alpha/private/**', '**/*.key'])
        self.assertEqual(unlisted, 8)
        text = json.dumps(self.boot(), ensure_ascii=False).casefold()
        for name in ('acme', 'cme-merger', 'second', 'drafts', 'keys'):
            self.assertNotIn(name, text)

    def test_a_pattern_a_high_project_shares_is_listed_for_the_other(self):
        self.hub([project('safe', sensitivity='high', do_not_read=['**/*.key', 'work/safe/x']), project('alpha', do_not_read=['**/*.key'])])
        self.assertEqual(self.denied(), (['**/*.key'], 1))

    def test_a_pattern_that_is_not_text_is_only_counted(self):
        """Half a surrogate pair can be written in the registry and in no answer. v0.3.1 never put it into this one."""
        self.hub([project('alpha', do_not_read=['work/alpha/SPLIT/**', 'work/alpha/private/**'])])
        path = lf.registry_path(self.root)
        path.write_text(path.read_text(encoding='utf-8').replace('work/alpha/SPLIT/**', '"work/alpha/\\ud800/**"'), encoding='utf-8')
        self.assertEqual(self.denied(), (['work/alpha/private/**'], 1))

    def test_the_list_stays_short(self):
        self.hub([project('p%03d' % i, do_not_read=['work/p%03d/some-private-folder/%s/**' % (i, 'x' * 20)]) for i in range(100)])
        listed, unlisted = self.denied()
        self.assertGreater(len(listed), 10)
        self.assertLessEqual(len(json.dumps(listed, separators=(',', ':'))), bootstrap_head.MAX_DENIED_BYTES)
        self.assertEqual(len(listed) + unlisted, 100)


class RecentTests(HeadCase):
    def test_three_projects_by_the_later_of_their_two_documents(self):
        self.hub([project(name) for name in ('alpha', 'beta', 'gamma', 'delta', 'fresh')])
        self.write('alpha', context(day(9)), log(day(2, '09:00'), day(20)))
        self.write('beta', context(day(1)), log(day(30)))
        self.write('gamma', context(day(40)), log(day(41)))
        self.write('delta', context(day(5, '10:00')))
        self.write('fresh', context('YYYY-MM-DD HH:MM'), '# SESSION LOG\n')
        self.assertEqual(self.recent(), [('beta', day(1)), ('alpha', day(2)), ('delta', day(5))])
        self.assertTrue(all(set(row) == {'name', 'date'} for row in self.boot()['data']['recent']))
        self.assertEqual(set(bootstrap_head.PUT_AWAY), set(portfolio_status.NON_ACTIONABLE_LIFECYCLES))

    def test_the_newest_entry_counts_wherever_it_stands(self):
        self.hub([project('alpha')])
        self.write('alpha', None, log(day(20), day(3), day(12)))
        self.assertEqual(self.recent(), [('alpha', day(3))])

    def test_the_time_decides_within_a_day_and_is_not_shown(self):
        self.hub([project(name) for name in ('alpha', 'beta', 'gamma')])
        self.write('alpha', context(day(1, '09:00')))
        self.write('beta', context(day(1)), log(day(1, '21:30')))
        self.write('gamma', context(day(1, '18:00')))
        self.assertEqual(self.recent(), [('beta', day(1)), ('gamma', day(1)), ('alpha', day(1))])

    def test_future_and_impossible_dates_are_left_out(self):
        self.hub([project(name) for name in ('alpha', 'beta', 'gamma')])
        self.write('alpha', context(day(-1)), log('2099-01-01 10:00', day(4)))
        self.write('beta', context(day(-400)))
        self.write('gamma', context('2026-02-31'), log('2026-13-01', day(6, '99:99')))
        self.assertEqual(self.recent(), [('alpha', day(4)), ('gamma', day(6))])

    def test_high_and_put_away_projects_are_left_out(self):
        self.hub([project('safe', sensitivity='high'), project('inner', 'work/safe/inner'), project('old', lifecycle='archived'),
                  project('book', lifecycle='reference'), project('kept', lifecycle='maintenance'), project('med', sensitivity='med')])
        for name in ('safe', 'safe/inner', 'old', 'book', 'kept', 'med'):
            self.write(name, context(day(1)), log(day(1)))
        self.assertEqual(sorted(name for name, _ in self.recent()), ['kept', 'med'])

    def test_only_documents_that_may_be_read_count(self):
        """Undeclared, denied and linked documents say nothing here, exactly as `ops read` would refuse them."""
        self.hub([project('undeclared', handoff_docs=['CONTEXT.md']), project('denied', do_not_read=['work/denied/SESSION_LOG.md']),
                  project('linked'), project('folder', 'work/folder'), project('safe', sensitivity='high')])
        self.write('undeclared', context(day(8)), log(day(1)))
        self.write('denied', context(day(7)), log(day(1)))
        self.write('linked', context(day(9)))
        self.write('safe', context(day(1)), log(day(1)))
        os.symlink('../safe/SESSION_LOG.md', str(self.root / 'work/linked/SESSION_LOG.md'))
        os.symlink('safe', str(self.root / 'work/folder'))
        self.assertEqual(self.recent(), [('denied', day(7)), ('undeclared', day(8)), ('linked', day(9))])

    def test_the_order_holds_when_every_file_was_written_at_once(self):
        """After a clone all files are as new as the clone; the dates are what is written in them."""
        self.hub([project('p%02d' % i) for i in range(12)])
        for i in range(12):
            self.write('p%02d' % i, context(day(i * 5 % 12 + 1)))
        self.assertEqual([date for _, date in self.recent()], [day(1), day(2), day(3)])

    def test_a_large_clone_lists_only_what_is_certain(self):
        """Not every document of a large hub is opened. What was worked on after the clone is certain, the rest is not."""
        count = bootstrap_head.MAX_OPENED + 10
        self.hub([project('p%02d' % i) for i in range(count)])
        for i in range(count):
            self.write('p%02d' % i, context(day(i + 5)), log(day(i + 5)), changed=4)
        opened, real = [], PolicyGuard.read_text
        with patch.object(PolicyGuard, 'read_text', lambda guard, name, *rest: opened.append(name) or real(guard, name, *rest)):
            self.assertEqual(bootstrap_head.recent(self.root, load_hub_registry(self.root)), [])
        self.assertEqual(len(set(opened)), bootstrap_head.MAX_OPENED)
        self.write('p33', None, log(day(2, '10:00'), day(38)), changed=1)
        self.write('p21', None, log(day(1, '10:00'), day(26)), changed=0)
        self.assertEqual(self.recent(), [('p21', day(1)), ('p33', day(2))])

    def test_projects_untouched_for_long_are_not_opened(self):
        """A document cannot tell of a day after it was last written, so most of a large hub is settled by file times."""
        self.hub([project('p%02d' % i) for i in range(40)])
        for i in range(40):
            self.write('p%02d' % i, context(day(i * 3)), log(day(i * 3 + 1)), changed=i * 3)
        opened, real = [], PolicyGuard.read_text
        with patch.object(PolicyGuard, 'read_text', lambda guard, name, *rest: opened.append(name) or real(guard, name, *rest)):
            rows = bootstrap_head.recent(self.root, load_hub_registry(self.root))
        self.assertEqual([row['name'] for row in rows], ['p00', 'p01', 'p02'])
        self.assertLessEqual(len(set(opened)), 4)

    def test_a_link_is_looked_at_only_after_it_was_judged(self):
        """The time a high project's document was written must not show in the order of the others, neither through a
        linked document nor through a linked folder. A link that may be read counts like any other document."""
        self.hub([project('plain'), project('linked'), project('inside'), project('shared'), project('safe', sensitivity='high')])
        for name in ('plain', 'linked'):
            self.write(name, context(day(9)), changed=5 if name == 'plain' else 7)
        self.write('shared/kept', context(day(9)), changed=6)
        self.write('safe', None, log(day(1)))
        self.write('safe/in', context(day(1)), log(day(1)))
        os.symlink('../safe/SESSION_LOG.md', str(self.root / 'work/linked/SESSION_LOG.md'))
        os.symlink('safe/in', str(self.root / 'work/inside'))
        os.symlink('kept/CONTEXT.md', str(self.root / 'work/shared/CONTEXT.md'))
        self.assertEqual([name for name, _ in self.recent()], ['plain', 'shared', 'linked'])

    def test_the_hub_s_own_label_is_used_and_a_broken_config_falls_back(self):
        config = lf.hub_layout(self.root).path('config')
        self.hub([project('alpha')])
        self.write('alpha', context(day(2), label='Updated:'))
        config.write_text('version: 1\nhandoff:\n  labels:\n    updated: "Updated:"\n', encoding='utf-8')
        self.assertEqual(self.recent(), [('alpha', day(2))])
        config.write_text('unknown_key: true\n', encoding='utf-8')
        self.assertEqual(self.recent(), [])
        self.write('alpha', context(day(3)))
        self.assertEqual(self.recent(), [('alpha', day(3))])

    def test_nothing_in_a_project_stops_bootstrap(self):
        self.hub([project(name) for name in ('gone', 'large', 'binary', 'folder', 'good')])
        self.write('large', context(day(1)) + 'x' * 200001, None)
        self.write('binary', None, None)
        (self.root / 'work/binary').mkdir(parents=True)
        (self.root / 'work/binary/CONTEXT.md').write_bytes(b'\xff\xfe' + context(day(1)).encode('utf-8'))
        (self.root / 'work/folder/CONTEXT.md').mkdir(parents=True)
        self.write('good', context(day(2)))
        self.assertEqual(self.recent(), [('good', day(2))])
        with patch.object(bootstrap_head, '_recent', side_effect=RuntimeError('anything')):
            self.assertEqual(bootstrap_head.recent(self.root, load_hub_registry(self.root)), [])
        # A folder that is a link in a circle: no document of the hub can be judged, so none tells a date.
        os.symlink('gone', str(self.root / 'work/gone'))
        self.assertEqual(self.recent(), [])
        shutil.rmtree(str(self.root / 'work'))
        self.assertEqual(self.recent(), [])

    def test_an_overlong_name_is_left_out(self):
        self.hub([project('n' * 5000, 'work/long'), project('good')])
        self.write('long', context(day(1)))
        self.write('good', context(day(2)))
        self.assertEqual(self.recent(), [('good', day(2))])


if __name__ == '__main__':
    unittest.main()

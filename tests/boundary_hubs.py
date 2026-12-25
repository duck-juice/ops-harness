"""Random hubs, and the questions two guards are asked about them (test_read_boundary*.py).

The hubs mix what the read boundary is about: projects inside projects, folders and documents that are links (to another
project or into one, out of the hub, in a circle, into a reserved folder), denied patterns and their link aliases, high
projects, copies of projects, paths spelled with another case, Unicode form or letter (ß and ss) than the disk, and hubs
opened through a link, in another case or with two slashes in front.

OPS_BOUNDARY_HUBS sets how many hubs are drawn (default 24), OPS_BOUNDARY_SEED the first one.
"""
import json
import os
import random
import shutil
import sys
import unicodedata
from pathlib import Path
from unittest.mock import patch

sys.dont_write_bytecode = True
_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import layout_fixture as lf  # noqa: E402  (also puts lib/ on sys.path)
from v2_fixture import create_hub, unit, write_registry  # noqa: E402
import portfolio_status  # noqa: E402
import scan_registry  # noqa: E402
from harness_config import load_config  # noqa: E402
from ops_runtime_core import RegistryInvalid, load_hub_registry  # noqa: E402

HUBS = int(os.environ.get('OPS_BOUNDARY_HUBS', '24'))
FIRST = int(os.environ.get('OPS_BOUNDARY_SEED', '0'))
FOLDERS = ('work/a', 'work/a/x', 'work/a/x/y', 'work/b', 'work/b/x', 'work/c', 'work/한글 폴더', 'work/Ünit', 'work/straße',
           'work/strasse/x', 'apps/p', 'apps/p/x', 'apps/q')
ASKED = ('.', 'CONTEXT.md', 'SESSION_LOG.md', 'secret/k.txt', 'x/CONTEXT.md', 'x/y/CONTEXT.md', 'a.key', '.env', 'link.md',
         'deep/link/CONTEXT.md', 'missing.md', '../b/CONTEXT.md', 'X/context.md')
# Every way a judgement can end. The hubs must reach all of them, or the comparison says little.
ENDINGS = {'ok', 'handoff path is denied', 'handoff belongs to another registered unit', 'confirmation required',
           'handoff path escapes unit', 'handoff path is reserved', 'path resolution failed', 'handoff path is invalid',
           'unit root must be a directory'}


def patterns(folder):
    return [folder + '/secret/**', folder + '/**/*.key', folder + '/x/**', folder + '/CONTEXT.md', folder + '/deep/**',
            'alias/**', 'alias/secret/**', '**/.env', folder]


class RandomHub:
    """One hub drawn from a seed: its folders and links on disk and its registry."""
    def __init__(self, base, seed):
        self.random = random.Random(seed)
        self.root = Path(base) / ('hub%d' % seed)
        self.outside = Path(base) / 'outside'
        self.outside.mkdir(exist_ok=True)
        (self.outside / 'CONTEXT.md').write_text('outside', encoding='utf-8')
        create_hub(self.root)
        self.layout = lf.hub_layout(self.root)
        self.folders = sorted(self.random.sample(FOLDERS, self.random.randint(3, 8)))
        for name in ('work', 'apps'):
            (self.root / name).mkdir()
        for folder in self.folders:
            self.place(folder)
        if self.random.random() < .5:
            os.symlink(self.target(self.root / 'alias'), str(self.root / 'alias'))
        self.register()
        # The path the hub is opened by, as OPS_HUB_ROOT gives it.
        self.opened = self.root
        way = self.random.random()
        if way < .15:
            self.opened = self.root.with_name(self.root.name + '-link')
            os.symlink(str(self.root), str(self.opened))
        elif way < .3 and self.root.with_name(self.root.name.upper()).exists():
            self.opened = self.root.with_name(self.root.name.upper())
        elif way > .9:
            self.opened = Path('/' + str(self.root))  # two slashes, which Path keeps and resolve() does not

    def place(self, folder):
        disk, draw = self.root / folder, self.random.random()
        if os.path.lexists(str(disk)):
            if disk.is_dir():
                self.fill(disk)
            return
        if not disk.parent.is_dir():
            if any((self.root / other).is_symlink() or (self.root / other).is_file() for other in FOLDERS):
                return
            disk.parent.mkdir(parents=True)
        if draw < .66:
            disk.mkdir()
            self.fill(disk)
        elif draw < .95:
            os.symlink(self.target(disk), str(disk))
        elif draw < .98:
            disk.write_text('a file', encoding='utf-8')

    def target(self, disk):
        """Where a project folder or the alias leads when it is a link."""
        other = self.root / self.random.choice([f for f in self.folders if self.root / f != disk])
        reserved = self.layout.rel(self.random.choice(['state_dir', 'hub_handoff_dir']))
        return str(self.random.choice([other, other, other, other / 'deep', other / 'deep', other / 'x', other / 'secret',
                                       self.outside, disk.name, self.root / reserved, self.root, self.root / 'work']))

    def fill(self, folder):
        for name in ('CONTEXT.md', 'SESSION_LOG.md', 'a.key', '.env'):
            if self.random.random() < .8 and not os.path.lexists(str(folder / name)):
                (folder / name).write_text('# CONTEXT\n\n## 현재 목표\n%s %s\n' % (folder.name, name), encoding='utf-8')
        for name in ('secret', 'deep'):
            (folder / name).mkdir(exist_ok=True)
        (folder / 'deep/CONTEXT.md').write_text('inside %s' % folder.name, encoding='utf-8')
        (folder / 'secret/k.txt').write_text('SECRET %s' % folder.name, encoding='utf-8')
        for link, choices in (('link.md', ['CONTEXT.md', 'secret/k.txt', '.env']), ('deep/link', ['.'])):
            if self.random.random() < .6 and not os.path.lexists(str(folder / link)):
                os.symlink(str(self.root / self.random.choice(self.folders) / self.random.choice(choices)), str(folder / link))

    def register(self):
        units, draw = [], self.random
        for i, folder in enumerate(self.folders):
            spelled = folder.swapcase() if draw.random() < .06 else unicodedata.normalize('NFD', folder) if draw.random() < .1 else folder
            if draw.random() < .5:  # one name to a disk that ignores case, two to one that does not
                spelled = spelled.replace('straße', 'strasse') if 'ß' in spelled else spelled.replace('strasse', 'straße')
            value = unit('u%d' % i, spelled, sensitivity=draw.choice(['low', 'low', 'med', 'high']),
                         handoff_docs=['CONTEXT.md', 'SESSION_LOG.md'])
            if draw.random() < .45:
                value['do_not_read'] = draw.sample(patterns(folder) + patterns(draw.choice(self.folders))[:4], draw.randint(1, 3))
            if i and draw.random() < .15:
                value['derived_from'] = 'u%d' % draw.randrange(i)
            units.append(value)
        deny = draw.sample(patterns(draw.choice(self.folders)), draw.randint(0, 2))
        write_registry(self.root, units, default_deny=sorted(set(deny)), scan_boundary=dict(include=['work/*'], exclude=[]))

    def registry(self):
        """The loaded registry, or None when the draw is not a valid one."""
        try:
            return load_hub_registry(self.opened)
        except RegistryInvalid:
            return None

    def change(self):
        """Turn one project folder or link into something else while the guards keep running."""
        disk = self.root / self.random.choice(self.folders + ['alias'])
        root, parent = os.path.realpath(str(self.root)), os.path.relpath(str(disk.parent), str(self.root))
        if not disk.parent.is_dir() or os.path.realpath(str(disk.parent)) != os.path.normpath(os.path.join(root, parent)):
            return  # reached through a link: what stands there belongs to another folder
        if disk.is_symlink() or disk.is_file():
            disk.unlink()
        elif disk.is_dir():
            shutil.rmtree(str(disk))
        if disk.name != 'alias' and self.random.random() < .3:
            disk.mkdir()
            self.fill(disk)
        else:
            os.symlink(self.target(disk), str(disk))


def verdict(action):
    try:
        return ['ok', str(action())]
    except Exception as exc:  # noqa: BLE001 - whatever stops one guard must stop the other in the same way
        # Which unit a message names is help for the reader, not part of the judgement.
        return [str(exc).split(' for unit ')[0], type(exc).__name__, getattr(exc, 'block_reason', None)]


def pinned(guard, name):
    with guard.pin_unit_directory(name, force_high=True) as (path, _):
        return path


def questions(hub, registry):
    for item in registry.units:
        yield 'pin %s' % item.name, lambda guard, name=item.name: pinned(guard, name)
        yield 'context %s' % item.name, lambda guard, name=item.name: guard.context(name)
        for relative in ASKED:
            for high in (False, True):
                yield ('path %s %s %s' % (item.name, relative, high),
                       lambda guard, name=item.name, rel=relative, force=high: guard.validate_path(name, rel, force))
            yield 'read %s %s' % (item.name, relative), lambda guard, name=item.name, rel=relative: guard.read_text(name, rel)
            target = '%s/%s' % (item.primary_path, relative)
            yield 'write %s' % target, lambda guard, path=target: guard.resolve_handoff_target(path).resolved_path


def observed(hub, registry, guard_class):
    """What `ops status` and `ops scan` see when they judge with guard_class."""
    config = load_config(hub.opened)
    with patch.object(portfolio_status, 'PolicyGuard', guard_class), patch.object(scan_registry, 'PolicyGuard', guard_class):
        listed = verdict(lambda: json.dumps(portfolio_status.run(hub.opened, registry, config, {'view': 'list', 'all': True}), sort_keys=True))
        data = verdict(lambda: json.dumps(scan_registry.collect(hub.opened, registry, config), sort_keys=True, default=str))
    return listed, data


def differences(hub, registry, guard, reference, shuffle):
    """The questions the two guards answer differently, and every ending the reference gave."""
    asked = list(questions(hub, registry))
    shuffle.shuffle(asked)
    found, endings = [], set()
    for label, ask in asked:
        now, before = verdict(lambda: ask(guard)), verdict(lambda: ask(reference))
        endings.add(before[0])
        if now != before:
            found.append((hub.root.name, label, before, now))
    return found, endings


def hubs(base, count=HUBS):
    """(hub, registry) for each valid draw; the hub is removed when the next one is asked for."""
    for seed in range(FIRST, FIRST + count):
        hub = RandomHub(base, seed)
        registry = hub.registry()
        try:
            if registry is not None:
                yield hub, registry
        finally:
            shutil.rmtree(str(hub.root))
            if hub.opened.is_symlink():
                hub.opened.unlink()

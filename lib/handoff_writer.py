"""Transactions for declared handoff files, using the core's write boundary."""
import hashlib
import os
import shlex
from pathlib import Path, PurePosixPath
from harness_layout import POLICY_FILE, under_root
from harness_bridge import hub_root, core_modules, HandoffSource, ConsumerFailure, error_text
from handoff_io import file_locks, atomic_write, LockTimeout
from handoff_transform import archive_append, end_in_text, rollover_log
from harness_paths import canonical

# Every writer takes the document's lock before the archive's, so while we hold the document an archive lock is
# almost always one left behind. Waiting long for it would only make the sessions behind us time out.
ARCHIVE_WAIT_SECONDS = 1


class NotRegistered(ConsumerFailure):
    pass


class ManagedTarget:
    def __init__(self, path):
        self.root = hub_root()
        self.core, config, self.decisions = core_modules(self.root)
        self.registry = self.core.load_hub_registry(self.root)
        self.config = config.load_config(self.root)
        self.path = Path(path)
        if not self.path.is_absolute():
            raise ValueError('absolute handoff path required')
        self.path = under_root(self.root, self.path)
        self.target = self.core.resolve_handoff_target(self.root, self.registry, self.path)
        # Never replace a symlink itself, even if a protected read would follow it.
        self.validate(self.path)

    def validate(self, path):
        self.registry.assert_unchanged()
        target = self.core.resolve_handoff_target(self.root, self.registry, path,
                   expected_unit=None if self.target.hub else self.target.unit.name)
        if target.hub != self.target.hub or (not target.hub and target.unit.name != self.target.unit.name):
            raise ConsumerFailure('handoff owner changed')
        relative = target.lexical_path.relative_to(self.root)
        if Path(path).is_symlink() or self.root.resolve() / relative != target.resolved_path:
            raise ConsumerFailure('symlink writer refused')
        if not target.hub and target.relative_path not in target.unit.handoff_docs:
            raise NotRegistered('undeclared write/archival handoff; registration is owner-managed')
        return target

    def read(self, path):
        target = self.validate(path)
        if not target.exists:
            return None
        source = HandoffSource(None if target.hub else target.unit.name, hub=target.hub)
        if source.client.revision != self.registry.revision:
            raise ConsumerFailure('registry changed before reread')
        return source.read(Path(path).name if target.hub else target.relative_path)

    def lock(self, paths=None, wait=None):
        timeout = self.config['handoff']['lock_timeout_seconds']
        return file_locks(paths or [self.path], timeout if wait is None else min(wait, timeout), self.validate)

    def write(self, path, content):
        if path == self.path:
            self.must_fit(content)
        atomic_write(path, end_in_text(content), lambda: self.validate(path))

    def too_long(self, content):
        return len(end_in_text(content).encode('utf-8')) > self.core.MAX_BODY_BYTES

    def must_fit(self, content):
        """Refuse a document no tool could read again, this one included. Callers that archive ask before the
        archive gets anything, so a refusal leaves both as they were."""
        if self.too_long(content):
            raise ConsumerFailure(self._not_saved(self._shorten(content)))

    def _not_saved(self, advice):
        return 'E_BOUNDS_EXCEEDED: nothing was saved, %s would be too long to read again (at most %d bytes). %s' % (
            self.path.name, self.core.MAX_BODY_BYTES, advice)

    def basis(self):
        policy = self.core.read_hub_bytes(self.root, self.registry, POLICY_FILE, policy=True)
        if policy is None:
            raise ConsumerFailure('basis policy missing')
        return 'registry_revision=%s; policy=sha256:%s' % (self.registry.revision, hashlib.sha256(policy).hexdigest())

    def archive_path(self):
        return self.path.with_name(self.path.stem + '.archive.md')

    def archive(self, content, original, moved, title, wait=None):
        """Add moved to the archive. Caller holds the document's lock and writes content, the document without
        moved, only after this returned: archive first, so interruptions never lose text."""
        archive = self.archive_path()
        with self.lock([archive], wait):
            old = self.read(archive)
            token = hashlib.sha256((str(self.path) + '\n' + (original or '') + '\0' + moved + '\0' + content).encode()).hexdigest()
            updated = archive_append(old, moved, title, token)
            if updated != old:
                if self.too_long(updated):  # it could never be read or added to again
                    raise self.core.BoundsExceeded('archive has no room')
                self.write(archive, updated)

    def save(self, content, whole, original, moved, title):
        """Write the document under the lock the caller holds; returns warnings.

        content is the document after moved went to the archive, whole is the same document with moved still in
        it. A new record never waits for the archive: whatever is wrong there, whole is saved instead.
        """
        self.must_fit(content)
        if not moved:
            self.write(self.path, content)
            return []
        try:
            self.archive(content, original, moved, title, ARCHIVE_WAIT_SECONDS)
        except Exception as exc:  # the archive's trouble only: writing the document checks everything again
            stays = self._stays(exc)
            if self.too_long(whole):
                raise ConsumerFailure(self._not_saved(stays)) from exc
            self.write(self.path, whole)
            return ['saved, but ' + stays]
        self.write(self.path, content)
        return []

    def _stays(self, exc):
        """One line: what was not moved, why, and what to do about it."""
        archive, reason = self.archive_path().name, error_text(exc)
        if isinstance(exc, NotRegistered):
            why = '%s is not registered. To move it, %s' % (archive, self._register(archive))
        elif isinstance(exc, LockTimeout):
            why = '.%s.lock is there. If no session on any computer is writing, delete that lock file' % archive
        elif 'E_BOUNDS_EXCEEDED' in reason:
            why = '%s has no room for it (at most %d bytes). %s' % (archive, self.core.MAX_BODY_BYTES, self._start_a_new_one())
        elif 'E_POLICY_BLOCKED' in reason:
            why = ('%s must not be read or is not a plain file (E_POLICY_BLOCKED). Do not open, rename or move it; '
                   'ask the user what to do' % archive)
        else:
            why = '%s cannot be used (%s). Nothing in it was changed; ask the user what to do with it' % (archive, reason)
        return 'old text stays in %s: %s' % (self.path.name, why)

    def _registered_as(self, name):
        """What handoff_docs calls a document beside this one."""
        return str(PurePosixPath(self.target.relative_path).with_name(name))

    def _register(self, name):
        return 'add "%s" to handoff_docs of unit "%s" in %s' % (
            self._registered_as(name), self.target.unit.name, self.core.hub_layout(self.root).rel('registry'))

    def _start_a_new_one(self):
        """How to put a full archive aside. mv -n: the same line may be followed twice, or by two sessions."""
        archive, new = self.archive_path(), self._free_name()
        try:
            size = archive.stat().st_size
        except OSError:  # there is none to put aside
            return 'What has to move is more than one archive can hold; ask the user to move part of it by hand'
        if new is None:
            return 'No free name to put it aside was found; ask the user what to do'
        advice = 'To start a new one, run `mv -n %s %s`' % (shlex.quote(str(archive)), shlex.quote(str(new)))
        if size > self.core.MAX_BODY_BYTES:
            return advice + '. The old one is already too long for ops read, under any name'
        return advice if self.target.hub else '%s, then %s so that it can still be read' % (advice, self._register(new.name))

    def _free_name(self):
        """The first archive name that is not on disk, not registered and not closed to this tool. A closed name is
        passed over whether it is there or not."""
        registered = [] if self.target.hub else [canonical(name) for name in self.target.unit.handoff_docs]
        for number in range(1, 100):
            path = self.path.with_name('%s-archive-%d.md' % (self.path.stem, number))
            if os.path.lexists(path) or canonical(self._registered_as(path.name)) in registered:
                continue
            try:
                self.core.resolve_handoff_target(self.root, self.registry, path,
                                                 expected_unit=None if self.target.hub else self.target.unit.name)
            except self.core.RuntimeFailure:
                continue
            return path
        return None

    def _shorten(self, content):
        """How to make room in a document that nothing more can be moved out of."""
        if self.path.name == 'SESSION_LOG.md':
            lines = len(content.splitlines()) // 2
            while lines and self.too_long(rollover_log(content, lines)[0]):
                lines //= 2
            if lines:
                return 'To move more old records out, set handoff.session_log_max_lines to %d or less in %s (for every log of the hub)' % (
                    lines, self.core.hub_layout(self.root).rel('config'))
        elif self.path.name == 'CONTEXT.md':
            return 'Mark finished items as done so that they move to the archive, or shorten it by hand after asking the user'
        elif self.path.name == 'DECISIONS.md':
            name = 'DECISIONS.archive.md'
            return 'No tool moves decisions. Ask the user which replaced ones to move by hand to %s%s' % (
                name, '' if self.target.hub else ', and ' + self._register(name))
        return 'Shorten it by hand after asking the user'

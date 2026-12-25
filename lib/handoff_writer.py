"""Transactions for declared handoff files, using the core's write boundary."""
import hashlib
import os
import re
import stat
from pathlib import Path, PurePosixPath
from harness_layout import POLICY_FILE, under_root
from harness_bridge import hub_root, core_modules, HandoffSource, ConsumerFailure, error_text
from handoff_io import file_locks, atomic_write, LockTimeout
from context_sections import nbytes
from handoff_transform import archive_append, end_in_text, first_part, parts, rollover_log

# Every writer takes the document's lock before the archive's, so while we hold the document an archive lock is
# almost always one left behind. Waiting long for it would only make the sessions behind us time out.
ARCHIVE_WAIT_SECONDS = 1
# Room for the title, the line that names the archive before and the mark of a move.
HEAD_BYTES = 1000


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
        self.copied, self.added = [], False  # what archive() did, for the case that it did not get to its end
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
        if not target.hub and not self.core.is_handoff(target.unit, target.relative_path):
            raise ConsumerFailure('undeclared write/archival handoff; registration is owner-managed')
        return target

    def read(self, path):
        target = self.validate(path)
        if not target.exists:
            return None
        if self.core.is_decisions(target.relative_path) or self.core.archive_of(target.relative_path):
            guard = self.core.PolicyGuard(self.root, self.registry)  # these may be longer than ops read hands out
            if target.hub:
                return guard.read_hub_for_tool(target.relative_path)
            return guard.read_for_tool(target.unit.name, target.relative_path)
        source = HandoffSource(None if target.hub else target.unit.name, hub=target.hub)
        if source.client.revision != self.registry.revision:
            raise ConsumerFailure('registry changed before reread')
        return source.read(Path(path).name if target.hub else target.relative_path)

    def lock(self, paths=None, wait=None):
        timeout = self.config['handoff']['lock_timeout_seconds']
        return file_locks(paths or [self.path], timeout if wait is None else min(wait, timeout), self.validate)

    def write(self, path, content, **new):
        if path == self.path:
            self.must_fit(content)
        atomic_write(path, end_in_text(content), lambda: self.validate(path), **new)

    def too_long(self, content):
        return len(end_in_text(content).encode('utf-8')) > self.core.document_limit(self.path)

    def must_fit(self, content):
        """Refuse a document no tool could read again, this one included. Callers that archive ask before the
        archive gets anything, so a refusal leaves both as they were."""
        if self.too_long(content):
            raise ConsumerFailure(self._not_saved(self._shorten(content)))

    def _not_saved(self, advice):
        return 'E_BOUNDS_EXCEEDED: nothing was saved, %s would be too long to read again (at most %d bytes). %s' % (
            self.path.name, self.core.document_limit(self.path), advice)

    def basis(self):
        policy = self.core.read_hub_bytes(self.root, self.registry, POLICY_FILE, policy=True)
        if policy is None:
            raise ConsumerFailure('basis policy missing')
        return 'registry_revision=%s; policy=sha256:%s' % (self.registry.revision, hashlib.sha256(policy).hexdigest())

    def archive_path(self):
        return self.path.with_name(self.path.stem + '.archive.md')

    def archive(self, content, original, moved, title, wait=None):
        """Add moved to the archive. Caller holds the document's lock and writes content, the document without
        moved, only after this returned: archive first, so interruptions never lose text.

        A full archive is put aside under the next number and its name goes on with the new text. So this name and
        what the registry says of it stay right for good, earlier versions included.
        """
        archive = self.archive_path()
        with self.lock([archive], wait):
            old = self._finish_putting_aside(archive, self.read(archive), title)
            # The mark of this move: a closing that got no further than the archive finds it when it is done again. The
            # text alone is not enough. What a closing adds may go to the archive at once, and then the next one with
            # the same words finds the same text. But whoever wrote the document made a new file of it.
            info = self.path.stat() if self.path.exists() else None
            state = '%d %d' % (info.st_ino, info.st_mtime_ns) if info else ''
            token = hashlib.sha256('\0'.join((str(self.path), state, original or '', moved, content)).encode()).hexdigest()
            pieces = parts(moved, self.core.MAX_BODY_BYTES - HEAD_BYTES)
            for number, piece in enumerate(pieces, 1):
                mark = token if len(pieces) == 1 else '%s part %d' % (token, number)
                updated = archive_append(old, piece, title, mark)
                if updated == old:
                    continue
                while len(updated.encode('utf-8')) > self.core.MAX_BODY_BYTES:
                    old = self._put_aside(archive, old, title)
                    updated = archive_append(old, piece, title, mark)
                self.write(archive, updated)
                self.added = True
                old = end_in_text(updated)

    def _aside(self, archive, number):
        return archive.with_name('%s.%03d.md' % (archive.stem, number))

    def _closed(self, path):
        """Whether the registry keeps this name from the unit. Asked before the disk, so that a number that was passed
        over does not tell whether a denied file is there."""
        try:
            self.core.resolve_handoff_target(self.root, self.registry, path,
                                             expected_unit=None if self.target.hub else self.target.unit.name)
        except self.core.RuntimeFailure:
            return True
        return False

    def _last_aside(self, archive):
        """The highest number in use, 0 for none."""
        name = re.compile(re.escape(archive.stem) + r'\.([0-9]{3})\.md', re.IGNORECASE)
        found = {int(match.group(1)) for match in map(name.fullmatch, os.listdir(str(archive.parent))) if match}
        return next((n for n in sorted(found - {0}, reverse=True) if not self._closed(self._aside(archive, n))), 0)

    def _put_aside(self, archive, text, title):
        """Copy the archive to the next number and shorten it to what the copy does not have; returns what it is now.

        The copy is read back before the archive gives anything up. A text longer than one file may be, which earlier
        versions could write, loses its first part to the number, cut between two records. Nothing is written when that
        would not make the archive shorter: the caller asks again until the new text fits.
        """
        last = self._last_aside(archive)
        if last == 999:
            raise ConsumerFailure('it is full and %s has the highest number there is' % self._aside(archive, last).name)
        for number in range(last + 1, 1000):
            aside = self._aside(archive, number)
            if not self._closed(aside) and not os.path.lexists(str(aside)):
                break
        else:
            raise ConsumerFailure('no number up to 999 is free for a full archive')
        copy = end_in_text(first_part(text, self.core.MAX_BODY_BYTES))
        size = nbytes(text)
        if size - nbytes(self._without(copy, aside, text, title)) < min(size, self.core.MAX_BODY_BYTES) // 4:
            raise ConsumerFailure('putting its beginning aside would not make it shorter')
        self.write(aside, copy, mode=stat.S_IMODE(archive.stat().st_mode))
        self.copied.append(aside.name)
        if self.read(aside) != copy:
            raise ConsumerFailure('the copy of the full archive reads differently')
        return self._go_on_after(archive, aside, text, copy, title)

    def _go_on_after(self, archive, aside, text, copy, title):
        text = self._without(copy, aside, text, title)
        self.write(archive, text)
        if aside.name not in self.copied:
            self.copied.append(aside.name)
        return end_in_text(text)

    def _without(self, copy, aside, text, title):
        """The archive once its beginning is in aside. Of the blank lines at the cut one is enough."""
        return self._head(aside, text, title) + re.sub(r'\A(?:[ \t]*\n)+', '\n', text[len(copy):])

    @staticmethod
    def _head(aside, text, title):
        first = text.split('\n', 1)[0]
        if not first.startswith('# ') or len(first.encode('utf-8')) > HEAD_BYTES // 2:
            first = '# ' + title
        return '%s\n\n> 앞선 보관: %s\n' % (first, aside.name)

    def _finish_putting_aside(self, archive, text, title):
        """A session killed after it wrote the copy and before it shortened the archive left the same text in both.
        The next one finds the archive beginning with the newest copy and goes on from there."""
        number = 0 if text is None else self._last_aside(archive)
        if not number:
            return text
        aside = self._aside(archive, number)
        try:
            copy = self.read(aside) if aside.stat().st_size <= len(text.encode('utf-8')) else None
        except (OSError, ConsumerFailure, self.core.RuntimeFailure):
            return text  # not one of ours, and nothing is lost by leaving both
        if not copy or not text.startswith(copy) or text.startswith(self._head(aside, text, title)):
            return text
        return self._go_on_after(archive, aside, text, copy, title)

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
        if isinstance(exc, LockTimeout):
            why = str(exc)
        elif 'E_POLICY_BLOCKED' in reason:
            why = ('%s must not be read or is not a plain file (E_POLICY_BLOCKED). Do not open, rename or move it; '
                   'ask the user what to do' % archive)
        else:
            why = '%s cannot be used (%s). %sask the user what to do with it' % (
                archive, reason, '' if self.copied or self.added else 'Nothing in it was changed; ')
        done = []
        if self.copied:
            done.append('the older text of %s is now in %s' % (archive, ', '.join(self.copied)))
        if self.added:
            done.append('%s has a part of the old text already, so that part is in both' % archive)
        return 'old text stays in %s: %s%s' % (self.path.name, why, ''.join('; ' + fact for fact in done))

    def _register(self, name):
        return 'add "%s" to handoff_docs of unit "%s" in %s' % (
            PurePosixPath(self.target.relative_path).with_name(name), self.target.unit.name,
            self.core.hub_layout(self.root).rel('registry'))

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

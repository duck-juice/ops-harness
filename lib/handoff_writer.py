"""Transactions for declared handoff files, using the core's write boundary."""
import hashlib
from pathlib import Path
from harness_layout import POLICY_FILE
from harness_bridge import hub_root, core_modules, HandoffSource, ConsumerFailure
from handoff_io import file_locks, atomic_write
from handoff_transform import archive_append


class ManagedTarget:
    def __init__(self, path):
        self.root = hub_root()
        self.core, config, self.decisions = core_modules(self.root)
        self.registry = self.core.load_hub_registry(self.root)
        self.config = config.load_config(self.root)
        self.path = Path(path)
        if not self.path.is_absolute():
            raise ValueError('absolute handoff path required')
        self.target = self.core.resolve_handoff_target(self.root, self.registry, self.path)
        # Never replace a symlink itself, even if a protected read would follow it.
        self.validate(self.path)

    def validate(self, path):
        self.registry.assert_unchanged()
        target = self.core.resolve_handoff_target(self.root, self.registry, path,
                   expected_unit=None if self.target.hub else self.target.unit.name)
        if target.hub != self.target.hub or (not target.hub and target.unit.name != self.target.unit.name):
            raise ConsumerFailure('handoff owner changed')
        if not target.hub and target.relative_path not in target.unit.handoff_docs:
            raise ConsumerFailure('undeclared write/archival handoff; registration is owner-managed')
        relative = target.lexical_path.relative_to(self.root)
        if Path(path).is_symlink() or self.root.resolve() / relative != target.resolved_path:
            raise ConsumerFailure('symlink writer refused')
        return target

    def read(self, path):
        target = self.validate(path)
        if not target.exists:
            return None
        source = HandoffSource(None if target.hub else target.unit.name, hub=target.hub)
        if source.client.revision != self.registry.revision:
            raise ConsumerFailure('registry changed before reread')
        return source.read(Path(path).name if target.hub else target.relative_path)

    def lock(self, paths=None):
        return file_locks(paths or [self.path], self.config['handoff']['lock_timeout_seconds'], self.validate)

    def write(self, path, content):
        atomic_write(path, content, lambda: self.validate(path))

    def basis(self):
        policy = self.core.read_hub_bytes(self.root, self.registry, POLICY_FILE, policy=True)
        if policy is None:
            raise ConsumerFailure('basis policy missing')
        return 'registry_revision=%s; policy=sha256:%s' % (self.registry.revision, hashlib.sha256(policy).hexdigest())

    def archive_path(self):
        return self.path.with_name(self.path.stem + '.archive.md')

    def write_with_archive(self, content, original, moved, archive, title):
        """Caller holds both locks. Archive first: interruptions never lose text."""
        if moved:
            old = self.read(archive)
            token = hashlib.sha256((str(self.path) + '\n' + (original or '') + '\0' + moved + '\0' + content).encode()).hexdigest()
            updated = archive_append(old, moved, title, token)
            if updated != old:
                self.write(archive, updated)
        self.write(self.path, content)

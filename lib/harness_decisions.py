"""Hub-only HUB-D/legacy D resolver; archive/stub-aware, no link traversal."""
from __future__ import annotations
from dataclasses import dataclass
import re
from ops_runtime_core import MAX_DECISIONS_BYTES, read_hub_text, load_hub_registry, hub_layout

HEADER = re.compile(r'^##[ \t]+((?:HUB-)?D-\d{4})(?=[ \t·:]|$)[^\n]*', re.M)
STATUS = re.compile(r'^[ \t]*(?:-[ \t]*)?(?:\*\*)?상태(?:[:：](?:\*\*)?|\*\*[:：])[ \t]*([^\n]+)', re.M)


def canonical(value):
    if re.fullmatch(r'HUB-D-\d{4}', value):
        return value
    if re.fullmatch(r'D-\d{4}', value):
        return 'HUB-' + value
    return None


@dataclass(frozen=True)
class Decision:
    id: str
    path: str
    header: str
    body: str
    status: str | None
    stub: bool


def parse(text, path):
    headings = list(HEADER.finditer(text))
    result = []
    for i, match in enumerate(headings):
        body = text[match.end():headings[i+1].start() if i+1 < len(headings) else len(text)]
        status = STATUS.search(body)
        value = status.group(1).strip().rstrip('.') if status else None
        # A stub is only a short relocation marker, never a second full decision.
        stub = bool(re.fullmatch(r'##[ \t]+(?:HUB-)?D-\d{4}[ \t]+·[ \t]+이동됨[ \t]+→[ \t]+DECISIONS\.archive\.md[ \t]*', match.group(0)) and not body.strip())
        result.append(Decision(canonical(match.group(1)), path, match.group(0), body, value, stub))
    return result


class HubDecisions:
    def __init__(self, hub_root, registry=None):
        registry = registry or load_hub_registry(hub_root)
        layout = hub_layout(hub_root)
        self.records = []
        for filename in ['DECISIONS.md', 'DECISIONS.archive.md']:
            text = read_hub_text(hub_root, registry, layout.hub_doc_rel(filename), max_bytes=MAX_DECISIONS_BYTES)
            if text is None:
                continue
            self.records.extend(parse(text, filename))
        self.by_id = {}
        for record in self.records:
            self.by_id.setdefault(record.id, []).append(record)
        self.duplicates = {}
        for key, rows in self.by_id.items():
            allowed_pair = (len(rows) == 2 and len([r for r in rows if r.stub and r.path == 'DECISIONS.md']) == 1
                            and len([r for r in rows if not r.stub and r.path == 'DECISIONS.archive.md']) == 1)
            if len(rows) > 1 and not allowed_pair:
                self.duplicates[key] = rows

    def resolve(self, value):
        key = canonical(value)
        rows = self.by_id.get(key, [])
        if key in self.duplicates:
            return None
        full = [r for r in rows if not r.stub]
        return full[0] if len(full) == 1 else None

    @property
    def ids(self):
        return sorted(self.by_id)

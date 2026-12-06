"""Handoff templates spelled with a hub's own section labels. Standard library only (bin/init runs it before PyYAML).

The templates under templates/ are written with the default labels (harness_config.default_labels). A hub whose
configuration changes handoff.labels needs the same document with its labels, or the writers that look sections
up by label (sm-context-write and the others) cannot find them. apply_labels swaps them line by line.
"""
import re

_LINE_BREAKS = re.compile('[\r\n\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029]')


def _check(labels, what):
    if not isinstance(labels, dict):
        raise ValueError(what + ' must be a mapping')
    for key, value in labels.items():
        if type(key) is not str or type(value) is not str or not value or _LINE_BREAKS.search(value):
            raise ValueError(what + ' must map names to one-line labels')


def apply_labels(text, defaults, labels):
    """text with every default label replaced by the configured one, where a label stands in a document:

    - a heading line '## <label>' (the whole line),
    - the update line '> <updated label> ...' (its start),
    - a line that starts with a bold label such as '**요약:**'.

    defaults and labels map the same names to labels (labels may leave names out: they keep the default).
    Each line is rewritten once, so a configured label that equals another default is never swapped again.
    Prose that merely mentions a label is left alone. ValueError when a label is empty or spans lines.
    """
    _check(defaults, 'default labels')
    _check(labels, 'labels')
    changed = {key: labels[key] for key, value in defaults.items() if key in labels and labels[key] != value}
    if not changed:
        return text
    headings = {'## ' + defaults[key]: '## ' + value for key, value in changed.items()}
    starts = []
    for key, value in changed.items():
        default = defaults[key]
        if key == 'updated':
            starts.append(('> ' + default, '> ' + value))
        elif default.startswith('**'):
            starts.append((default, value))
    # Longer defaults first, so a label that is a prefix of another never takes its place.
    starts.sort(key=lambda pair: len(pair[0]), reverse=True)
    out = []
    for line in text.splitlines(True):
        body = line.rstrip('\n')
        ending = line[len(body):]
        if body in headings:
            out.append(headings[body] + ending)
            continue
        for old, new in starts:
            if body.startswith(old) and (len(body) == len(old) or body[len(old)] in ' \t'):
                body = new + body[len(old):]
                break
        out.append(body + ending)
    return ''.join(out)

#!/usr/bin/env python3
"""Static check: layout directory names stay in lib/layout.defaults and lib/harness_layout.py, and no
registry loader call goes without (or with an explicitly empty) reserved set.

Usage: check_layout_literals.py [FILE ...]
Without arguments every file under lib/ and bin/ is checked. harness_layout.py and
layout.defaults are always skipped. Patterns are built from lib/layout.defaults, so no default
directory name is spelled in this tool. Prints file:line: rule: text per finding.
Exit 0 clean, 1 findings, 2 usage or read error.
"""
import re
import sys
from pathlib import Path

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'lib'))

import harness_layout  # noqa: E402

SKIPPED = frozenset({'harness_layout.py', harness_layout.DEFAULTS_NAME})
DEFAULT_DIRS = ('lib', 'bin')
LEGACY_CORE_NAME = '.ops-' + 'harness'
LOADER = 'StrictRegistryLoader'
_QUOTED = re.compile(r"'((?:[^'\\\n]|\\.)*)'|\"((?:[^\"\\\n]|\\.)*)\"")
_WORD = re.compile(r'[A-Za-z0-9_-]+')
_PATH_CONTEXT = re.compile(r'(?:/|\bjoin\([^()]*,)\s*$')
# reserved=() / [] / {} / set() / tuple() / frozenset() / list() / dict(): an explicitly empty reserved set opens
# the closed default (B1) as surely as leaving it out.
_EMPTY_RESERVED = re.compile(r'\breserved\s*=\s*(?:\(\s*\)|\[\s*\]|\{\s*\}|(?:set|tuple|frozenset|list|dict)\s*\(\s*\))')


def default_patterns():
    raw = harness_layout.load_defaults()
    expanded = harness_layout.resolve_values(raw)
    values = set()
    for key in harness_layout.PATH_KEYS:
        values.add(expanded[key])
        values.add(raw[key])
    firsts = {value.split('/')[0] for value in values if not value.startswith('{')}
    prefix = re.compile(r'(?:^|/)(?:' + '|'.join(re.escape(f) for f in sorted(firsts)) + r')/')
    suffix = tuple('/' + v for v in sorted(values) if '/' in v)
    return values | firsts, prefix, suffix


def _literal_findings(line, exact, prefix, suffix, python):
    for match in _QUOTED.finditer(line):
        text = match.group(1) if match.group(1) is not None else match.group(2)
        if text in exact:
            # A bare word ('state', 'tmp') is only a path when joined; dotted names always are.
            if not _WORD.fullmatch(text) or not python or _PATH_CONTEXT.search(line[:match.start()]):
                yield 'default-literal', text
            continue
        if prefix.search(text):
            yield 'default-prefix', text
        elif text.endswith(suffix):
            yield 'default-literal', text


def _call_spans(text):
    """(line number, call text) for each StrictRegistryLoader( call; the class statement is not a call."""
    for match in re.finditer(r'\b' + LOADER + r'\s*\(', text):
        start = match.start()
        line_start = text.rfind('\n', 0, start) + 1
        if re.match(r'\s*class\s', text[line_start:start]):
            continue
        depth, index = 0, match.end() - 1
        while index < len(text):
            char = text[index]
            if char == '(':
                depth += 1
            elif char == ')':
                depth -= 1
                if depth == 0:
                    break
            index += 1
        yield text.count('\n', 0, start) + 1, text[match.end():index]


def check_file(path, patterns):
    exact, prefix, suffix = patterns
    try:
        text = Path(path).read_text(encoding='utf-8')
    except UnicodeDecodeError:
        return []
    python = str(path).endswith('.py') or text.startswith('#!') and 'python' in text.split('\n', 1)[0]
    findings = []
    for number, line in enumerate(text.split('\n'), 1):
        if LEGACY_CORE_NAME in line:
            findings.append((number, 'legacy-core-name', LEGACY_CORE_NAME))
        for rule, value in _literal_findings(line, exact, prefix, suffix, python):
            findings.append((number, rule, value))
    for number, arguments in _call_spans(text):
        if not re.search(r'\breserved\s*=', arguments):
            findings.append((number, 'loader-without-reserved', LOADER + '('))
    for match in _EMPTY_RESERVED.finditer(text):
        findings.append((text.count('\n', 0, match.start()) + 1, 'empty-reserved', re.sub(r'\s+', '', match.group(0))))
    return sorted(findings)


def targets(arguments):
    if arguments:
        result = []
        for argument in arguments:
            path = Path(argument)
            if not path.exists() and not path.is_absolute() and (REPO / path).exists():
                path = REPO / path
            if not path.is_file():
                raise FileNotFoundError(argument)
            result.append(path)
        return result
    result = []
    for name in DEFAULT_DIRS:
        base = REPO / name
        if base.is_dir():
            result.extend(p for p in sorted(base.rglob('*')) if p.is_file() and '__pycache__' not in p.parts and p.suffix != '.pyc')
    return result


def main(argv):
    if any(a.startswith('-') for a in argv):
        sys.stderr.write(__doc__.strip().split('\n')[2] + '\n')
        return 2
    try:
        files = targets(argv)
        patterns = default_patterns()
    except (OSError, harness_layout.LayoutError) as exc:
        sys.stderr.write('check_layout_literals: %s\n' % exc)
        return 2
    count = 0
    for path in files:
        if path.name in SKIPPED:
            continue
        try:
            findings = check_file(path, patterns)
        except OSError as exc:
            sys.stderr.write('check_layout_literals: %s\n' % exc)
            return 2
        for number, rule, value in findings:
            sys.stdout.write('%s:%d: %s: %s\n' % (path, number, rule, value))
            count += 1
    return 1 if count else 0


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))

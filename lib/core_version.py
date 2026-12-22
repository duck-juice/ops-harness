"""The core's own version, from the VERSION file beside lib/."""
import re

import harness_layout

VERSION_RE = re.compile(r'[0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6}')


def core_version():
    """The version in the core's VERSION file, or None (cores before 0.2.0 have no such file)."""
    try:
        text = (harness_layout.core_dir() / 'VERSION').read_text(encoding='ascii').strip()
    except (OSError, UnicodeError):
        return None
    return text if VERSION_RE.fullmatch(text) else None

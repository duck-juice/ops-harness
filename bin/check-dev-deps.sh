#!/usr/bin/env bash
set -u
# PYTHON overrides the interpreter; the default is python3 on PATH.
python_bin="${PYTHON:-$(command -v python3 || true)}"
if [ -z "$python_bin" ] || [ ! -x "$python_bin" ]; then
  printf 'FAIL: Python executable unavailable: %s\n' "$python_bin" >&2
  exit 1
fi
if ! "$python_bin" -c 'import yaml' >/dev/null 2>&1; then
  printf 'FAIL: PyYAML is required. Create a local venv and run: python -m pip install -r requirements-dev.txt\n' >&2
  exit 1
fi
printf 'PASS: PyYAML %s\n' "$($python_bin -c 'import yaml; print(yaml.__version__)')"

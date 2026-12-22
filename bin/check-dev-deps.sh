#!/usr/bin/env bash
set -u
# Before the first interpreter starts: an empty or relative PYTHONPATH entry would put the current folder on
# sys.path at interpreter start.
. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/../lib/find-python.sh" || exit 1
harness_clean_pythonpath
# python -c puts the current folder first on sys.path; take it off before importing, so a yaml.py in the folder
# this runs in is never imported.
strip_cwd='import sys; sys.path[:] = [p for p in sys.path if p]; '
# PYTHON overrides the interpreter; the default is python3 on PATH.
python_bin="${PYTHON:-$(command -v python3 || true)}"
if [ -z "$python_bin" ] || [ ! -x "$python_bin" ]; then
  printf 'FAIL: Python executable unavailable: %s\n' "$python_bin" >&2
  exit 1
fi
if ! "$python_bin" -c "${strip_cwd}import yaml" >/dev/null 2>&1; then
  printf 'FAIL: PyYAML is required. Create a local venv and run: python -m pip install -r requirements-dev.txt\n' >&2
  exit 1
fi
printf 'PASS: PyYAML %s\n' "$($python_bin -c "${strip_cwd}import yaml; print(yaml.__version__)")"

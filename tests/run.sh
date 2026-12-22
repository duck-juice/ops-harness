#!/usr/bin/env bash
# Portable isolated core run, once per test layout; each suite child receives a fresh temporary OPS_HUB_ROOT.
# OPS_TEST_PYTHON picks the interpreter (default: python3 on PATH, which needs PyYAML).
# OPS_TEST_JOBS sets how many suite files run at once (default: half the processors, at most 4).
# OPS_TEST_LAYOUTS lists the layouts to run (default: "default legacy"). HOME is never changed here.
set -euo pipefail
HARNESS="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RUNNER="${OPS_TEST_PYTHON:-python3}"
command -v "$RUNNER" >/dev/null 2>&1 || { printf '%s\n' 'FAIL: test interpreter unavailable' >&2; exit 1; }
export PYTHONDONTWRITEBYTECODE=1
# Test children never read the caller's git configuration.
export GIT_CONFIG_GLOBAL=/dev/null
export GIT_CONFIG_NOSYSTEM=1
status=0
set -f
for layout in ${OPS_TEST_LAYOUTS:-default legacy}; do
  case "$layout" in
    default|legacy) ;;
    *) printf 'FAIL: unknown test layout %s\n' "$layout" >&2; exit 1 ;;
  esac
  printf '== layout: %s\n' "$layout"
  OPS_TEST_LAYOUT="$layout" "$RUNNER" -B "$HARNESS/lib/harness_verify.py" --core-run || status=1
done
set +f
exit "$status"

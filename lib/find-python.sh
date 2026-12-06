# Single executor-line parser and dependency check; no PATH probing or installs.
# Source this file for harness_select_executor; it has no stand-alone mode.
harness_select_executor() {
  local executor_file="$1"
  local base_root="$2"
  local executor_line=''
  local extra_line=''
  local executor_links=''
  HARNESS_PY=''
  [[ -f "$executor_file" && ! -L "$executor_file" && ! -L "$(dirname "$executor_file")" ]] || return 1
  executor_links=$(stat -c %h "$executor_file" 2>/dev/null) || executor_links=$(stat -f %l "$executor_file" 2>/dev/null) || return 1
  [[ "$executor_links" == 1 ]] || return 1
  {
    IFS= read -r executor_line || [[ -n "$executor_line" ]]
    if IFS= read -r extra_line || [[ -n "$extra_line" ]]; then return 1; fi
  } < "$executor_file"
  [[ -n "$executor_line" && "$executor_line" != *$'\r'* ]] || return 1
  case "$executor_line" in
    /*) HARNESS_PY="$executor_line" ;;
    *) HARNESS_PY="$base_root/$executor_line" ;;
  esac
  [[ -f "$HARNESS_PY" && -x "$HARNESS_PY" ]] || return 1
  # Same check as hub_init.IMPORT_PROBE: Python 3.9 or newer (the core uses 3.9 features), then the imports.
  "$HARNESS_PY" -c 'import sys; sys.version_info >= (3, 9) or sys.exit(1); import yaml, hashlib, json, fcntl' >/dev/null 2>&1 || return 1
}

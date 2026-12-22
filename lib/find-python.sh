# Single executor-line parser and dependency check; no PATH probing or installs.
# Source this file for harness_select_executor; it has no stand-alone mode.

# Python reads an empty or relative PYTHONPATH entry as the folder the command runs in, and it does so at interpreter
# start, before any code of ours can run: a planted os.py there would run. Keep only absolute entries. Call this
# before the first interpreter starts.
harness_clean_pythonpath() {
  [[ -n "${PYTHONPATH+x}" ]] || return 0
  local rest="$PYTHONPATH:"
  local part=''
  local cleaned=''
  while [[ -n "$rest" ]]; do
    part="${rest%%:*}"
    rest="${rest#*:}"
    case "$part" in
      /*) cleaned="${cleaned:+$cleaned:}$part" ;;
    esac
  done
  if [[ -n "$cleaned" ]]; then export PYTHONPATH="$cleaned"; else unset PYTHONPATH; fi
}

# The executor file's rules alone: sets HARNESS_PY without starting it.
harness_read_executor() {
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
}

harness_select_executor() {
  local answer=''
  harness_read_executor "$1" "$2" || return 1
  # Same check as hub_init.IMPORT_PROBE: the current folder comes off sys.path first (python -c puts it there, and
  # a yaml.py, hashlib.py or json.py in the folder the command runs in must never be imported), then Python 3.9 or
  # newer (the core uses 3.9 features), then the imports. The answer is computed: a program that is not Python, like /usr/bin/true, cannot give it.
  answer=$("$HARNESS_PY" -c 'import sys; sys.path[:] = [p for p in sys.path if p]; sys.version_info >= (3, 9) or sys.exit(1); import yaml, hashlib, json, fcntl; sys.stdout.write("ops-%d" % sys.version_info[0])' 2>/dev/null </dev/null) || return 1
  [[ "$answer" == *ops-3 ]]
}

# Shared by session-start and hub-run; source it. Finds the hub and its core without trusting the caller.
#
# The session may have been opened in someone else's repository, whose project settings can set any environment
# variable. So nothing here reads one: the data folder comes as an argument, the hub's place from the file
# hub-root in it, and children start from an empty environment (env -i).
PATH=/usr/bin:/bin
plugin_dir=$(cd -P "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)

# One absolute path, no control characters.
hub_path_ok() { case "$1" in /*) ;; *) return 1 ;; esac; [[ "$1" != *[[:cntrl:]]* ]]; }

# inside DIR ROOT: DIR (a real path) is ROOT or below it. Folders are compared, not names: on macOS one folder
# answers to a name in any letter case, and pwd keeps the case it was given.
inside() {
  local dir="$1"
  while [[ -n "$dir" && "$dir" != / ]]; do
    [[ "$dir" -ef "$2" ]] && return 0
    dir="${dir%/*}"
  done
  return 1
}

# hub_core DIR: sets HUB (real path) and HUB_BIN (the core's bin). The hub, its core and its entry link's target
# must belong to the current user, and the core must sit inside the hub. Returns 1 with HUB_ERROR otherwise.
hub_core() {
  local link entry
  HUB='' HUB_BIN='' HUB_ERROR='the hub folder is missing'
  HUB=$(cd -P "$1" 2>/dev/null && pwd -P) || return 1
  hub_path_ok "$HUB" && [[ "$HUB" != / ]] || return 1
  HUB_ERROR='the hub folder belongs to another user'
  [[ -O "$HUB" ]] || return 1
  HUB_ERROR='the hub root has no ops link to a core; run init in the core'
  [[ -L "$HUB/ops" ]] || return 1
  link=$(readlink "$HUB/ops") || return 1
  case "$link" in /*) entry="$link" ;; *) entry="$HUB/$link" ;; esac
  [[ -f "$entry" && "${entry##*/}" == ops ]] || return 1
  HUB_BIN=$(cd -P "$(dirname "$entry")" 2>/dev/null && pwd -P) || return 1
  HUB_ERROR='the core is outside the hub'
  inside "$HUB_BIN" "$HUB" || return 1
  HUB_ERROR='the ops link does not lead to an ops-harness core'
  [[ -f "$HUB_BIN/ops" && ! -L "$HUB_BIN/ops" && -f "$HUB_BIN/../lib/layout.defaults" ]] || return 1
  HUB_ERROR='the hub core belongs to another user'
  [[ -O "$HUB_BIN" && -O "$HUB_BIN/ops" && -O "$HUB_BIN/../lib" ]] || return 1
  HUB_ERROR=''
}

# hub_saved DATA: prints the hub path saved in DATA/hub-root. 1: nothing saved. 2: the file cannot be trusted.
hub_saved() {
  local file="$1/hub-root" line='' extra=''
  hub_path_ok "$1" || return 2
  [[ -e "$file" || -L "$file" ]] || return 1
  [[ -f "$file" && ! -L "$file" && -O "$file" ]] || return 2
  {
    IFS= read -r line || [[ -n "$line" ]] || return 2
    if IFS= read -r extra || [[ -n "$extra" ]]; then return 2; fi
  } < "$file"
  hub_path_ok "$line" || return 2
  printf '%s\n' "$line"
}

plugin_version() {
  local text pattern='"version": *"([0-9]+[.][0-9]+[.][0-9]+)"'
  text=$(< "$plugin_dir/.claude-plugin/plugin.json") || return 1
  [[ "$text" =~ $pattern ]] && printf '%s\n' "${BASH_REMATCH[1]}"
}

# bin/ops 전용 배치 판독기. harness_layout_read ROOT가 LAYOUT_REGISTRY·LAYOUT_EXECUTOR(허브 루트 기준 상대 경로)를 정한다.
# 실행기를 고르기 전 단계라 Python 없이 동작한다. 같은 lib/layout.defaults를 읽고, 문법과 실행기 위치, 그리고
# state_dir·executor가 unit이 놓일 수 있는 경로 키와 겹치는지(어휘 비교, ASCII 대소문자 접기)를 검사한다.
# 나머지 겹침·코어 안 쓰기·비ASCII 대소문자와 NFC/NFD 비교는 harness_layout.py가 한다. /bin/bash 3.2 호환(연관 배열·mapfile·${var,,} 없음).
# 반환: 0 성공, 1 배치 오류(.ops-layout), 2 기본 배치 파일을 쓸 수 없음. 실패 사유는 LAYOUT_ERROR에 남는다.
HARNESS_LAYOUT_DEFAULTS="$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd)/layout.defaults"
HARNESS_LAYOUT_OVERRIDE_NAME='.ops-layout'
HARNESS_LAYOUT_MAX_BYTES=8192
LAYOUT_REGISTRY=''
LAYOUT_EXECUTOR=''
LAYOUT_ERROR=''
_hl_keys=' '
_hl_override_keys=' '
_hl_value=''

_harness_layout_stat() {
  # $1 = GNU format, $2 = BSD format, $3 = file; same order as find-python.sh.
  stat -c "$1" "$3" 2>/dev/null || stat -f "$2" "$3" 2>/dev/null
}

_harness_layout_path_ok() {
  local LC_ALL=C
  local value="${1-}"
  [[ -n "$value" ]] || return 1
  case "$value" in
    /*|'~'*|[A-Za-z]:*) return 1 ;;
    *'\'*|*'*'*|*'?'*|*'['*|*']'*|*'{'*|*'}'*) return 1 ;;
  esac
  case "/$value/" in
    *//*|*/./*|*/../*) return 1 ;;
  esac
  return 0
}

# _harness_layout_parse FILE defaults|override: stores _hl_d_<key> or _hl_o_<key>.
_harness_layout_parse() {
  local LC_ALL=C
  local file="$1" mode="$2" ph='{state_dir}'
  local size='' line='' key='' value='' check='' seen=' ' count=0 newline=0
  size=$(_harness_layout_stat %s %z "$file") || return 1
  case "$size" in ''|*[!0-9]*) return 1 ;; esac
  [[ "$size" -le "$HARNESS_LAYOUT_MAX_BYTES" ]] || return 1
  while :; do
    line=''
    if IFS= read -r line; then newline=1; else newline=0; [[ -n "$line" ]] || break; fi
    count=$((count + ${#line} + newline))
    case "$line" in *$'\r'*) return 1 ;; esac
    if [[ -n "$line" && "$line" != '#'* ]]; then
      case "$line" in *=*) ;; *) return 1 ;; esac
      key="${line%%=*}"
      value="${line#*=}"
      case "$key" in ''|*[!a-z_]*) return 1 ;; esac
      case "$seen" in *" $key "*) return 1 ;; esac
      seen="$seen$key "
      [[ -n "$value" ]] || return 1
      case "$value" in [[:space:]]*|*[[:space:]]) return 1 ;; esac
      if [[ "$mode" == override ]]; then
        case "$_hl_keys" in *" $key "*) ;; *) return 1 ;; esac
        case "$value" in *'{'*|*'}'*) return 1 ;; esac
      fi
      if [[ "$key" == allow_core_writes ]]; then
        [[ "$value" == yes || "$value" == no ]] || return 1
      else
        check="$value"
        if [[ "$mode" == defaults && "$key" != state_dir ]]; then
          case "$value" in "$ph"|"$ph"/*) check=x${value#"$ph"} ;; esac
        fi
        _harness_layout_path_ok "$check" || return 1
      fi
      if [[ "$mode" == defaults ]]; then
        printf -v "_hl_d_$key" '%s' "$value"
      else
        printf -v "_hl_o_$key" '%s' "$value"
      fi
    fi
    [[ "$newline" == 1 ]] || break
  done < "$file"
  # read drops NUL bytes; a byte count mismatch rejects them.
  [[ "$count" == "$size" ]] || return 1
  if [[ "$mode" == defaults ]]; then _hl_keys="$seen"; else _hl_override_keys="$seen"; fi
  return 0
}

# _harness_layout_get KEY: effective value in _hl_value ('{state_dir}' expanded for default values).
_harness_layout_get() {
  local key="$1" ph='{state_dir}' state=''
  case "$_hl_override_keys" in
    *" $key "*) eval "_hl_value=\${_hl_o_$key}"; return 0 ;;
  esac
  eval "_hl_value=\${_hl_d_$key}"
  case "$_hl_value" in
    "$ph"|"$ph"/*)
      case "$_hl_override_keys" in
        *" state_dir "*) state="$_hl_o_state_dir" ;;
        *) state="$_hl_d_state_dir" ;;
      esac
      _hl_value="$state${_hl_value#"$ph"}"
      ;;
  esac
  return 0
}

# Path keys outside the reserved set (harness_layout.PATH_KEYS minus RESERVED_KEYS): places a unit may live.
HARNESS_LAYOUT_UNIT_KEYS='projects_dir skills_dir mcp_dir vault_dir tmp_dir claude_skills_dir agents_skills_dir'

# _harness_layout_unit_overlap STATE EXECUTOR: 1 (LAYOUT_ERROR set) when either is equal to, inside or above a
# unit-capable key. Lexical with ASCII case folding (nocasematch under LC_ALL=C); harness_layout._validate agrees.
_harness_layout_unit_overlap() {
  local LC_ALL=C
  local key='' item='' had_nocase=0 status=0
  shopt -q nocasematch && had_nocase=1
  shopt -s nocasematch
  for key in $HARNESS_LAYOUT_UNIT_KEYS; do
    _harness_layout_get "$key"
    for item in "$1" "$2"; do
      if [[ "$item" == "$_hl_value" || "$item" == "$_hl_value"/* || "$_hl_value" == "$item"/* ]]; then
        LAYOUT_ERROR="state_dir or executor overlaps $key"
        status=1
        break 2
      fi
    done
  done
  [[ "$had_nocase" == 1 ]] || shopt -u nocasematch
  return "$status"
}

harness_layout_read() {
  local LC_ALL=C
  local IFS=$' \t\n'
  local root="${1-}" override='' links='' key='' state='' registry='' executor=''
  LAYOUT_REGISTRY=''
  LAYOUT_EXECUTOR=''
  LAYOUT_ERROR=''
  _hl_keys=' '
  _hl_override_keys=' '
  if [[ ! -f "$HARNESS_LAYOUT_DEFAULTS" ]] || ! _harness_layout_parse "$HARNESS_LAYOUT_DEFAULTS" defaults; then
    LAYOUT_ERROR='layout defaults are unavailable or invalid'
    return 2
  fi
  for key in registry executor state_dir; do
    case "$_hl_keys" in *" $key "*) ;; *) LAYOUT_ERROR='layout defaults are incomplete'; return 2 ;; esac
  done
  [[ -n "$root" ]] || { LAYOUT_ERROR='hub root is empty'; return 1; }
  override="${root%/}/$HARNESS_LAYOUT_OVERRIDE_NAME"
  if [[ -L "$override" ]]; then
    LAYOUT_ERROR='layout override must not be a symlink'
    return 1
  fi
  if [[ -e "$override" ]]; then
    [[ -f "$override" ]] || { LAYOUT_ERROR='layout override must be a regular file'; return 1; }
    links=$(_harness_layout_stat %h %l "$override") || { LAYOUT_ERROR='layout override cannot be inspected'; return 1; }
    [[ "$links" == 1 ]] || { LAYOUT_ERROR='layout override must have exactly one link'; return 1; }
    _harness_layout_parse "$override" override || { LAYOUT_ERROR='layout override is invalid'; return 1; }
  fi
  _harness_layout_get state_dir; state="$_hl_value"
  _harness_layout_get registry; registry="$_hl_value"
  _harness_layout_get executor; executor="$_hl_value"
  _harness_layout_path_ok "$state" && _harness_layout_path_ok "$registry" && _harness_layout_path_ok "$executor" \
    || { LAYOUT_ERROR='layout path is invalid'; return 1; }
  # The executor runs before Python validation, so it must be a file inside state_dir.
  [[ "$executor" == "$state"/* ]] || { LAYOUT_ERROR='executor must be inside state_dir'; return 1; }
  # It also runs before the registry is read, so state_dir and executor may not touch a place a unit can live.
  _harness_layout_unit_overlap "$state" "$executor" || return 1
  LAYOUT_REGISTRY="$registry"
  LAYOUT_EXECUTOR="$executor"
  return 0
}

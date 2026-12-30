#!/usr/bin/env bash
# The bar's update counter. It always shows (an icon alone when nothing is waiting, and the
# number when something is), so the releases page is always one click away.
#
#   updates.sh show      print the bar's JSON from the cache, never waiting on the network
#   updates.sh refresh   look for updates now and rewrite the cache (show starts this by
#                        itself in the background when the cache is old)
#   updates.sh update    left click: run `demiarch update` in a terminal, then look again
#   updates.sh finish    the update window's end prompt: type exit, logout or reboot (#272, #38)
#   updates.sh menu      right click: a small rofi menu in the bottom-right corner, with the
#                        releases page and the update channel setting (demiArch #182)
#   updates.sh releases  open the releases page in the browser ("roadmap" too)
#
# The badge and its pending highlight count only how many published demiArch releases are
# newer than the installed one (issue #35), so the bar does not light up for the constant
# churn of individual Arch packages between tested releases. Checked about every 40 minutes:
#   - published demiArch releases (GitHub releases list, one small request; drafts,
#     prereleases and non-version tags such as iso-latest are ignored)
#   - pacman updates (checkupdates, from pacman-contrib; it needs no root and no sudo)
#   - updates of the vetted AUR packages that are installed (packages/aur-vetted.list)
# The pacman and vetted AUR counts are only shown in the hover tooltip.
# Every network call has a short timeout, and a failed one keeps the last answer, so being
# offline never stalls the bar.
set -uo pipefail
export LC_ALL=C

releases_page=https://github.com/berition/demiArch/releases
releases="https://api.github.com/repos/berition/demiArch/releases?per_page=100"
toolbox=${DEMIARCH_TOOLBOX_DIR:-/usr/local/lib/demiarch}
state=${DEMIARCH_STATE_FILE:-/etc/demiarch/state.conf}
dir=${XDG_CACHE_HOME:-$HOME/.cache}/demiarch
cache=$dir/updates.cache
ok_ttl=2400      # seconds a good answer is kept
retry_ttl=300    # seconds before trying again after a failed lookup

declare -A c=()   # the cache: pacman aur release release_tag release_state checked ttl, plus *_list texts

load() {
  local line
  [[ -f $cache ]] || return 0
  while IFS= read -r line; do
    [[ $line =~ ^([a-z_]+)=(.*)$ ]] && c[${BASH_REMATCH[1]}]=${BASH_REMATCH[2]}
  done < "$cache"
}

# fresh: the cache exists and is young enough.
fresh() {
  local now; now=$(date +%s)
  [[ -n ${c[checked]:-} ]] && (( now - ${c[checked]} < ${c[ttl]:-$retry_ttl} ))
}

installed_version() {
  local have
  have=$(head -n1 "$toolbox/VERSION" 2>/dev/null | tr -d '\r')
  have=${have%"${have##*[![:space:]]}"}
  [[ -n $have ]] || have=$(sed -n 's/^DEMIARCH_VERSION="\{0,1\}\([^"]*\)"\{0,1\}$/\1/p' "$state" 2>/dev/null | head -n1)
  printf '%s' "$have"
}

show() {
  local pac aur rel text tip cls=idle icon behind have cache_stale=0
  icon=$(printf '\xf3\xb0\x9a\xb0')   # U+F06B0 nf-md-update, as bytes (the bar's locale is not always UTF-8)
  load
  have=$(installed_version)
  pac=$(num "${c[pacman]:-0}") aur=$(num "${c[aur]:-0}") rel=$(num "${c[release]:-0}")
  # A cache written before issue #35 has no release_state, and its release was 0 or 1.
  behind=${c[release_state]:-}
  if [[ -z $behind ]]; then behind=$([[ $rel -gt 0 ]] && echo behind || echo current); fi
  if [[ -n ${c[installed]:-} && -n $have && ${c[installed]} != "$have" ]]; then
    cache_stale=1
  fi
  if [[ $behind == behind && -n $have && $have != 0.0.0-dev && -n ${c[release_tag]:-} ]] \
      && ! version_newer "${c[release_tag]#v}" "${have#v}"; then
    behind=current
    rel=0
    cache_stale=1
  fi
  if { ! fresh || (( cache_stale )); } && [[ ${DEMIARCH_UPDATES_CACHE_ONLY:-} != 1 ]]; then
    setsid -f "$0" refresh </dev/null >/dev/null 2>&1
  fi
  text=$icon
  if [[ $behind == behind ]] && (( rel > 0 )); then text="$icon $rel"; cls=pending; fi
  if [[ -z ${c[checked]:-} ]]; then tip="Looking for updates…"
  else
    case $behind in
      behind)  tip="demiArch releases behind: $rel (latest ${c[release_tag]:-?})" ;;
      current) tip="demiArch is up to date with the latest release${c[release_tag]:+ (${c[release_tag]})}" ;;
      dev)     tip="demiArch development build: releases are not counted${c[release_tag]:+ (latest ${c[release_tag]})}" ;;
      *)       tip="demiArch release: installed version unknown${c[release_tag]:+ (latest ${c[release_tag]})}" ;;
    esac
    if [[ -n ${c[snapshot]:-} && ${c[mirrors]:-} == snapshot ]]; then
      tip+=$'\n'"  Snapshot: ${c[snapshot]} (pinned)"
    else
      if [[ ${c[mirrors]:-} == live && -n ${c[snapshot]:-} ]]; then
        tip+=$'\n'"  Snapshot: live (off pinned ${c[snapshot]})"
      fi
      tip+=$'\n'"  System packages: $pac${c[pacman_list]:+ (${c[pacman_list]})}"
    fi
    tip+=$'\n'"  Vetted AUR packages: $aur${c[aur_list]:+ (${c[aur_list]})}"
    [[ ${c[failed]:-} == 1 ]] && tip+=$'\n'"(some checks could not reach the network; the last answers are shown)"
  fi
  tip+=$'\n\n'"Click: run demiarch update"$'\n'"Right click: Releases, update channel"
  jq -nc --arg text "$text" --arg tooltip "$tip" --arg class "$cls" \
    '{text: $text, tooltip: $tooltip, class: $class}'
}

# num VALUE: VALUE if it is a plain number, else 0 (a damaged cache never breaks the bar).
num() { [[ ${1:-} =~ ^[0-9]+$ ]] && printf '%s' "$1" || printf '0'; }

version_newer() { [[ $(vercmp "$1" "$2" 2>/dev/null || echo 0) -gt 0 ]]; }

refresh() {
  local failed=0 out n names want have tag pkg json behind=0 latest="" tags
  mkdir -p "$dir"
  exec 9>"$dir/updates.lock"
  flock -n 9 || exit 0
  load

  # snapshot state (issue #3): when pinned to a tested ALA snapshot, do not run
  # checkupdates against live mirrors.
  local snap mirrors
  snap=$(sed -n 's/^DEMIARCH_SNAPSHOT="\{0,1\}\([^"]*\)"\{0,1\}$/\1/p' "$state" 2>/dev/null | head -n1)
  mirrors=$(sed -n 's/^DEMIARCH_MIRRORS="\{0,1\}\([^"]*\)"\{0,1\}$/\1/p' "$state" 2>/dev/null | head -n1)
  c[snapshot]=$snap c[mirrors]=$mirrors

  # pacman updates
  if [[ -n $snap && $mirrors == snapshot ]]; then
    c[pacman]=0 c[pacman_list]=
  elif command -v checkupdates >/dev/null; then
    out=$(timeout 90 checkupdates 2>/dev/null)
    case $? in
      0) c[pacman]=$(printf '%s\n' "$out" | grep -c .)
         c[pacman_list]=$(printf '%s\n' "$out" | awk 'NR<=5 { printf "%s%s", (NR>1 ? ", " : ""), $1 } END { if (NR>5) printf ", …" }') ;;
      2) c[pacman]=0 c[pacman_list]= ;;
      *) failed=1 ;;
    esac
  else
    c[pacman]=0 c[pacman_list]="install pacman-contrib to count these"
  fi

  # vetted AUR packages that are installed, newer on the AUR, and still with the maintainer
  # the list was vetted for
  local list=$toolbox/packages/aur-vetted.list
  local -a installed=() args=()
  declare -A vetted=()
  if [[ -f $list ]]; then
    while read -r pkg want _; do
      [[ $pkg == '#'* || -z $pkg ]] && continue
      pacman -Qq -- "$pkg" >/dev/null 2>&1 || continue
      installed+=("$pkg") vetted[$pkg]=$want args+=("arg[]=$pkg")
    done < "$list"
  fi
  if (( ${#installed[@]} )); then
    json=$(IFS='&'; timeout 20 curl -fsS --max-time 15 --proto '=https' "https://aur.archlinux.org/rpc/v5/info?${args[*]}" 2>/dev/null)
    if [[ -n $json ]] && jq -e '.results' <<<"$json" >/dev/null 2>&1; then
      n=0 names=
      while IFS=$'\t' read -r pkg want tag; do
        have=$(pacman -Q -- "$pkg" 2>/dev/null | awk '{ print $2 }')
        [[ ${vetted[$pkg]:-} == "$tag" && -n $have ]] || continue
        if version_newer "$want" "$have"; then n=$((n + 1)); names+="${names:+, }$pkg"; fi
      done < <(jq -r '.results[] | [.Name, .Version, (.Maintainer // "")] | @tsv' <<<"$json")
      c[aur]=$n c[aur_list]=$names
    else
      failed=1
    fi
  else
    c[aur]=0 c[aur_list]=
  fi

  # how many published demiArch releases are newer than the installed one
  # The installed toolbox VERSION is what is in place (and what "demiarch version" and
  # "demiarch update" report). DEMIARCH_VERSION in the state file can lag behind it, so it
  # is only used when VERSION cannot be read.
  have=$(installed_version)
  c[installed]=$have
  json=$(timeout 20 curl -fsS --max-time 15 --proto '=https' -H 'Accept: application/vnd.github+json' "$releases" 2>/dev/null)
  # Only published releases with a version tag (v1.2.3 or 1.2.3); this drops drafts,
  # prereleases and rolling tags such as iso-latest.
  tags=$(jq -r 'if type == "array" then .[] | select(.draft != true and .prerelease != true)
                  | .tag_name // empty | select(test("^v?[0-9]+([.][0-9]+)*$")) else empty end' <<<"$json" 2>/dev/null)
  if [[ -n $tags ]]; then
    while IFS= read -r tag; do
      [[ -n $tag ]] || continue
      if [[ -z $latest ]] || version_newer "${tag#v}" "${latest#v}"; then latest=$tag; fi
      if [[ -n $have && $have != 0.0.0-dev ]] && version_newer "${tag#v}" "${have#v}"; then behind=$((behind + 1)); fi
    done <<<"$tags"
    c[release]=$behind c[release_tag]=$latest
    if [[ -z $have ]]; then c[release_state]=unknown
    elif [[ $have == 0.0.0-dev ]]; then c[release_state]=dev
    elif (( behind > 0 )); then c[release_state]=behind
    else c[release_state]=current
    fi
  else
    failed=1
  fi

  c[failed]=$failed c[checked]=$(date +%s)
  (( failed )) && c[ttl]=$retry_ttl || c[ttl]=$ok_ttl
  local tmp key
  tmp=$(mktemp "$dir/updates.XXXXXX")
  for key in pacman pacman_list aur aur_list release release_tag release_state installed snapshot mirrors failed checked ttl; do
    printf '%s=%s\n' "$key" "${c[$key]:-}"
  done > "$tmp"
  mv -f "$tmp" "$cache"
  pkill -RTMIN+8 -f "demiarch-bar\.py run" 2>/dev/null || pkill -RTMIN+8 -x waybar 2>/dev/null || true
}

# menu [--anchor CORNER]: the right-click menu (demiArch #182). A native GTK3 +
# gtk-layer-shell menu (demiarch_menu.py), flush in the bottom-right corner by default (the
# update badge sits there). It is a toggle: a second right click while it is open closes it.
menu() {
  local hypr menu_py menu_anchor=southeast dry_run=0 as_json=0 choice
  local -a margs=()
  # The hypr scripts sit next to this folder in the toolbox (shared/waybar, shared/hypr).
  hypr=$(dirname "$(readlink -f "$0")")/../hypr
  [[ -f $hypr/demiarch_menu.py ]] || hypr=${XDG_CONFIG_HOME:-$HOME/.config}/hypr
  menu_py=$hypr/demiarch_menu.py

  while (( $# )); do
    case $1 in
      --anchor|--corner)
        menu_anchor=${2:-southeast}; shift 2 2>/dev/null || shift $# ;;
      --anchor=*|--corner=*)
        menu_anchor=${1#*=}; shift ;;
      --dry-run)
        dry_run=1; shift ;;
      --json)
        as_json=1; shift ;;
      *)
        shift ;;
    esac
  done

  local spec
  spec='[
    {"id": "releases", "label": "Releases",       "icon": "web-browser"},
    {"id": "channel",  "label": "Update channel", "icon": "system-software-update"}
  ]'

  margs=(run --menu-id updates --title Updates --anchor "$menu_anchor" --width 260 --no-search --output id --stdin-format json)
  (( dry_run )) && margs+=(--dry-run)
  (( as_json )) && margs+=(--json)

  if (( dry_run )); then
    if [[ -n ${DEMIARCH_MENU_BIN:-} ]]; then
      printf '%s\n' "$spec" | "$DEMIARCH_MENU_BIN" "${margs[@]}"
    else
      printf '%s\n' "$spec" | python3 "$menu_py" "${margs[@]}"
    fi
    return $?
  fi

  if [[ -n ${DEMIARCH_MENU_BIN:-} ]]; then
    choice=$(printf '%s\n' "$spec" | "$DEMIARCH_MENU_BIN" "${margs[@]}") || return 0
  else
    choice=$(printf '%s\n' "$spec" | python3 "$menu_py" "${margs[@]}") || return 0
  fi
  [[ -n $choice ]] || return 0

  case $choice in
    releases|0) exec xdg-open "$releases_page" ;;
    channel|1)
      if [[ $menu_anchor != center ]]; then
        exec "$hypr/channel.sh" --anchor "$menu_anchor"
      else
        exec "$hypr/channel.sh"
      fi ;;
  esac
}

# finish: what the update window offers once demiarch update has finished, whether it
# succeeded or failed (demiArch #272, #38). It asks the user to type what to do next, with a
# plain description of each command:
#   exit    closes the update terminal
#   logout  logs out of the session
#   reboot  reboots the system
# Nothing is the default: Enter alone or anything else asks again, with a short reminder, so
# the window is not dismissed before the user has seen what it needs. Closing the window with
# Super+Q or the close button, or the end of input, ends the prompt without doing anything.
# logout and reboot use the same commands as the power menu (hyprctl dispatch
# 'hl.dsp.exit()' and systemctl reboot). Without a terminal on stdin nothing is asked and
# nothing is done, so a non-interactive run never waits here.
finish() {
  [[ -t 0 ]] || return 0
  local reply warn='' danger='' reset=''
  # logout and reboot change the session, so they are shown in the terminal's warning
  # (yellow) and red colors to stand out from exit (#38). Standard ANSI palette colors
  # follow the terminal theme. Colors only when the output is a terminal, and never when
  # NO_COLOR is set, as in lib/common.sh.
  if [[ -t 1 && -z ${NO_COLOR:-} ]]; then
    warn=$'\033[33m' danger=$'\033[31m' reset=$'\033[0m'
  fi
  printf '\n  What next? Type one of these and press Enter:\n'
  printf '    exit    closes the update terminal\n'
  printf '    %slogout%s  logs out of the session\n' "$warn" "$reset"
  printf '    %sreboot%s  reboots the system\n' "$danger" "$reset"
  printf '  Or close this window with Super+Q or the close button.\n'
  while true; do
    printf '  Type exit, logout or reboot: '
    if ! IFS= read -r reply; then
      printf '\n'
      return 0
    fi
    reply=${reply#"${reply%%[![:space:]]*}"}
    reply=${reply%"${reply##*[![:space:]]}"}
    case ${reply,,} in
      exit) return 0 ;;
      logout)
        hyprctl dispatch 'hl.dsp.exit()' >/dev/null 2>&1 \
          || echo "  Could not log out: hyprctl did not answer. Log out with Super+Escape, then Log out."
        return 0 ;;
      reboot)
        systemctl reboot || echo "  Could not reboot: systemctl reboot failed. Restart with Super+Escape, then Restart."
        return 0 ;;
      *) printf '  Please type exit, %slogout%s or %sreboot%s, or close this window with Super+Q or the close button.\n' \
           "$warn" "$reset" "$danger" "$reset" ;;
    esac
  done
}

case ${1:-show} in
  show)    show ;;
  refresh) refresh ;;
  update)
    shift
    _upd_anchor=""
    while (( $# )); do
      case $1 in
        --anchor|--corner)
          _upd_anchor=${2:-}; shift 2 2>/dev/null || shift $# ;;
        --anchor=*|--corner=*)
          _upd_anchor=${1#*=}; shift ;;
        *)
          shift ;;
      esac
    done
    # Prefer the native GTK3 updater when a GUI display is present, unless forced to terminal.
    if [[ -n ${WAYLAND_DISPLAY:-}${DISPLAY:-} && -z ${DEMIARCH_UPDATER_TERMINAL:-} ]]; then
      _upd_args=()
      [[ -n $_upd_anchor ]] && _upd_args+=(--anchor "$_upd_anchor")
      if [[ -n ${DEMIARCH_UPDATER_BIN:-} ]]; then
        exec "$DEMIARCH_UPDATER_BIN" "${_upd_args[@]}"
      fi
      _upd_hypr=$(dirname "$(readlink -f "$0")")/../hypr
      [[ -f $_upd_hypr/demiarch-updater.py ]] || _upd_hypr=${XDG_CONFIG_HOME:-$HOME/.config}/hypr
      if [[ -f $_upd_hypr/demiarch-updater.py ]] && command -v python3 >/dev/null 2>&1; then
        exec python3 "$_upd_hypr/demiarch-updater.py" "${_upd_args[@]}"
      fi
    fi
    # Headless / non-GUI / fallback: always a new Ghostty process (#246). Without
    # --gtk-single-instance=false, a Ghostty in single-instance mode hands the click to the
    # existing org.demiarch.float window without running demiarch update.
    _upd_terminal_helper=$(dirname "$(readlink -f "$0")")/../hypr/app-open.sh
    [[ -f $_upd_terminal_helper ]] || _upd_terminal_helper=${XDG_CONFIG_HOME:-$HOME/.config}/hypr/app-open.sh
    _upd_terminal=(ghostty)
    [[ ! -f $_upd_terminal_helper ]] || _upd_terminal=("$_upd_terminal_helper" terminal)
    exec "${_upd_terminal[@]}" --class=org.demiarch.float --title="demiArch update" --gtk-single-instance=false -e bash -c \
      'trap '\''"$1" refresh >/dev/null 2>&1 || true'\'' EXIT
       demiarch update
       "$1" refresh || true
       "$1" finish' _ "$0" ;;
  finish)  finish ;;
  menu)    shift; menu "$@" ;;
  releases|roadmap) exec xdg-open "$releases_page" ;;
  *)       sed -n '2,13p' "$0" >&2; exit 1 ;;
esac

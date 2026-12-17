#!/usr/bin/env bash
# The bar's update counter. It always shows (an icon alone when nothing is waiting, and the
# number when something is), so the Roadmap is always one click away.
#
#   updates.sh show      print the bar's JSON from the cache, never waiting on the network
#   updates.sh refresh   look for updates now and rewrite the cache (show starts this by
#                        itself in the background when the cache is old)
#   updates.sh update    left click: run `demiarch update` in a terminal, then look again
#   updates.sh roadmap   right click: open the Roadmap (issue #1) in the browser
#
# It counts what is waiting, checked about every 40 minutes:
#   - pacman updates (checkupdates, from pacman-contrib; it needs no root and no sudo)
#   - updates of the vetted AUR packages that are installed (packages/aur-vetted.list)
#   - a newer demiArch release than the one installed (GitHub releases, one small request)
# Every network call has a short timeout, and a failed one keeps the last answer, so being
# offline never stalls the bar.
set -uo pipefail
export LC_ALL=C

roadmap=https://github.com/berition/demiArch/issues/1
releases=https://api.github.com/repos/berition/demiArch/releases/latest
toolbox=${DEMIARCH_TOOLBOX_DIR:-/usr/local/lib/demiarch}
state=${DEMIARCH_STATE_FILE:-/etc/demiarch/state.conf}
dir=${XDG_CACHE_HOME:-$HOME/.cache}/demiarch
cache=$dir/updates.cache
ok_ttl=2400      # seconds a good answer is kept
retry_ttl=300    # seconds before trying again after a failed lookup

declare -A c=()   # the cache: pacman aur release release_tag checked ttl, plus *_list texts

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

show() {
  local pac aur rel total text tip cls=idle icon
  icon=$(printf '\xf3\xb0\x9a\xb0')   # U+F06B0 nf-md-update, as bytes (the bar's locale is not always UTF-8)
  load
  if ! fresh; then
    setsid -f "$0" refresh </dev/null >/dev/null 2>&1
  fi
  pac=${c[pacman]:-0} aur=${c[aur]:-0} rel=${c[release]:-0}
  total=$(( pac + aur + rel ))
  text=$icon
  (( total > 0 )) && { text="$icon $total"; cls=pending; }
  tip="Updates: $total waiting"
  if [[ -z ${c[checked]:-} ]]; then tip="Looking for updates…"
  else
    tip+=$'\n'"  System packages: $pac${c[pacman_list]:+ (${c[pacman_list]})}"
    tip+=$'\n'"  Vetted AUR packages: $aur${c[aur_list]:+ (${c[aur_list]})}"
    tip+=$'\n'"  New demiArch release: $([[ $rel == 1 ]] && printf '%s' "${c[release_tag]}" || printf 'no')"
    [[ ${c[failed]:-} == 1 ]] && tip+=$'\n'"(some checks could not reach the network; the last answers are shown)"
  fi
  tip+=$'\n\n'"Click: run demiarch update"$'\n'"Right click: Roadmap"
  jq -nc --arg text "$text" --arg tooltip "$tip" --arg class "$cls" \
    '{text: $text, tooltip: $tooltip, class: $class}'
}

version_newer() { [[ $(vercmp "$1" "$2" 2>/dev/null || echo 0) -gt 0 ]]; }

refresh() {
  local failed=0 out n names want have tag pkg json
  mkdir -p "$dir"
  exec 9>"$dir/updates.lock"
  flock -n 9 || exit 0
  load

  # pacman updates
  if command -v checkupdates >/dev/null; then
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

  # a newer demiArch release
  have=$(sed -n 's/^DEMIARCH_VERSION="\{0,1\}\([^"]*\)"\{0,1\}$/\1/p' "$state" 2>/dev/null | head -n1)
  [[ -n $have ]] || have=$(head -n1 "$toolbox/VERSION" 2>/dev/null)
  json=$(timeout 20 curl -fsS --max-time 15 --proto '=https' -H 'Accept: application/vnd.github+json' "$releases" 2>/dev/null)
  tag=$(jq -r '.tag_name // empty' <<<"$json" 2>/dev/null)
  if [[ -n $tag ]]; then
    if [[ -n $have && $have != 0.0.0-dev ]] && version_newer "${tag#v}" "$have"; then
      c[release]=1 c[release_tag]=$tag
    else
      c[release]=0 c[release_tag]=
    fi
  else
    failed=1
  fi

  c[failed]=$failed c[checked]=$(date +%s)
  (( failed )) && c[ttl]=$retry_ttl || c[ttl]=$ok_ttl
  local tmp key
  tmp=$(mktemp "$dir/updates.XXXXXX")
  for key in pacman pacman_list aur aur_list release release_tag failed checked ttl; do
    printf '%s=%s\n' "$key" "${c[$key]:-}"
  done > "$tmp"
  mv -f "$tmp" "$cache"
  pkill -RTMIN+8 -x waybar 2>/dev/null || true
}

case ${1:-show} in
  show)    show ;;
  refresh) refresh ;;
  update)
    exec ghostty --class=org.demiarch.float --title="demiArch update" -e bash -c \
      'demiarch update; echo; read -rp "Press Enter to close. " _; "$1" refresh' _ "$0" ;;
  roadmap) exec xdg-open "$roadmap" ;;
  *)       sed -n '2,12p' "$0" >&2; exit 1 ;;
esac

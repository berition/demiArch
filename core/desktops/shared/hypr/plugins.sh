#!/usr/bin/env bash
# Hyprland plugins, built by demiArch on this computer. No hyprpm, no root, no password.
#
#   plugins.sh build [floating|tiling]  build what plugins.manifest lists for that desktop (default:
#                                       the one ~/.config/hypr/mode.lua belongs to) as this account,
#                                       and reload rebuilt plugins in a matching running Hyprland
#   plugins.sh login                    at login (via first-login.sh, from autostart.lua): load the built plugins that match the
#                                       running Hyprland, skip and tell about the others. Never builds,
#                                       never opens a window, never fails.
#   plugins.sh list                     what the manifest asks for and what is built
#   plugins.sh check                    is the manifest well-formed (no build, no network)
#   plugins.sh verify                   build EVERY plugin in the manifest into a scratch folder and
#                                       report each (for a release gate or CI; needs the hyprland package)
#
# What is built, from which commit of which repo, is in plugins.manifest beside this file.
# How it works:
#   - The sources are fetched at the manifest's exact commit into ~/.cache/demiarch/plugins/src and built
#     with "make" against the headers of the installed hyprland package (pkg-config hyprland).
#   - Each result goes to ~/.local/share/demiarch/plugins/NAME.so with a NAME.stamp that records the
#     commit, the Hyprland commit and ABI hash it was built for, and the versions of the packages whose
#     headers it uses. If any of those differ from now, the plugin is stale: demiarch update rebuilds it.
#   - At login a plugin loads only if its stamp matches the Hyprland that is running. A plugin built for
#     another Hyprland is skipped with a notification; the desktop starts as usual without it.
#   - ~/.local/state/demiarch/plugins-skip (a file) turns all of this off.
#   - demiArch's own changes to a plugin are patches in patches/ beside this file, named
#     NAME-WHAT.patch, applied to the pinned source before the build. The stamp records them, so a
#     new or changed patch rebuilds the plugin on computers that already built it.
set -uo pipefail

here=$(cd "$(dirname "$(readlink -f "$0")")" && pwd)
manifest=${DEMIARCH_PLUGINS_MANIFEST:-$here/plugins.manifest}
hypr=${XDG_CONFIG_HOME:-$HOME/.config}/hypr
state=${XDG_STATE_HOME:-$HOME/.local/state}/demiarch
data=${XDG_DATA_HOME:-$HOME/.local/share}/demiarch/plugins
cache=${XDG_CACHE_HOME:-$HOME/.cache}/demiarch/plugins
skip=$state/plugins-skip
# The packages whose headers the plugins are compiled against.
header_packages=(hyprland hyprutils hyprlang aquamarine hyprgraphics hyprcursor)
patches=$here/patches
local_root=${DEMIARCH_PLUGINS_LOCAL_ROOT:-$here}

# ── the manifest ──────────────────────────────────────────────────────────────────────────────
MF_VERSION='' MF_COMMIT=''
P_NAME=() P_REPO=() P_REV=() P_DIR=() P_OUT=() P_DESK=() P_TESTED=()

# read_manifest: fill the P_* arrays; print each problem and return 1 when there is one.
read_manifest() {
  local line n=0 bad=0 f1 f2 f3 f4 f5 f6 f7 extra
  P_NAME=() P_REPO=() P_REV=() P_DIR=() P_OUT=() P_DESK=() P_TESTED=()
  [[ -r $manifest ]] || { echo "plugins: no manifest at $manifest" >&2; return 1; }
  while IFS= read -r line || [[ -n $line ]]; do
    n=$(( n + 1 ))
    line=${line%%#*}
    read -r f1 f2 f3 f4 f5 f6 f7 extra <<< "$line"
    [[ -n $f1 ]] || continue
    if [[ $f1 == hyprland ]]; then
      if [[ $f2 =~ ^[0-9]+(\.[0-9]+)+$ && $f3 =~ ^[0-9a-f]{40}$ && -z $f4 ]]; then MF_VERSION=$f2 MF_COMMIT=$f3
      else echo "plugins.manifest:$n: expected: hyprland VERSION COMMIT" >&2; bad=1; fi
      continue
    fi
    local repo_ok=0
    if [[ $f2 == local && $f3 == local ]]; then
      repo_ok=1
    elif [[ $f2 =~ ^https://github\.com/[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$ && $f3 =~ ^[0-9a-f]{40}$ ]]; then
      repo_ok=1
    fi
    if [[ ! $f1 =~ ^[a-z0-9][a-z0-9+_-]*$ || $repo_ok -ne 1 \
       || ! $f4 =~ ^[A-Za-z0-9._/-]+$ || $f4 == *..* \
       || ! $f5 =~ ^[A-Za-z0-9._/-]+$ || $f5 == *..* || ! $f6 =~ ^(both|floating|standard|tiling)$ \
       || ! ( $f7 == - || $f7 =~ ^[0-9]+(\.[0-9]+)+$ ) || -n $extra ]]; then
      echo "plugins.manifest:$n: expected: NAME (https://github.com/OWNER/REPO REV(40 hex) | local local) DIR OUTPUT both|floating|tiling TESTED|-" >&2
      bad=1; continue
    fi
    [[ $f6 != standard ]] || f6=floating  # standard is the old name of the floating desktop
    P_NAME+=("$f1") P_REPO+=("$f2") P_REV+=("$f3") P_DIR+=("$f4") P_OUT+=("$f5") P_DESK+=("$f6") P_TESTED+=("$f7")
  done < "$manifest"
  [[ -n $MF_VERSION ]] || { echo "plugins.manifest: the 'hyprland VERSION COMMIT' line is missing" >&2; bad=1; }
  (( ${#P_NAME[@]} )) || { echo "plugins.manifest: no plugins listed" >&2; bad=1; }
  local i j
  for (( i = 0; i < ${#P_NAME[@]}; i++ )); do
    for (( j = i + 1; j < ${#P_NAME[@]}; j++ )); do
      [[ "${P_NAME[i]}" != "${P_NAME[j]}" ]] || { echo "plugins.manifest: ${P_NAME[i]} is listed twice" >&2; bad=1; }
    done
  done
  return "$bad"
}

profile() {
  case $(readlink "$hypr/mode.lua" 2>/dev/null) in
    */tiling/*) echo tiling ;;
    *)          echo floating ;;
  esac
}

# wanted DESK INDEX: does the manifest's plugin number INDEX belong on that desktop?
wanted() { [[ ${P_DESK[$2]} == both || ${P_DESK[$2]} == "$1" ]]; }

# ── what Hyprland is (installed, and running) ─────────────────────────────────────────────────
# Installed: Hyprland --version-json (the same thing hyprpm asks). Running: hyprctl version -j.
# Both give the commit and the ABI hash a plugin is checked against when Hyprland loads it.
installed_hl() { timeout 20 Hyprland --version-json 2>/dev/null | jq -r '[.commit, .abiHash] | @tsv' 2>/dev/null; }
running_hl()   { timeout 10 hyprctl version -j 2>/dev/null | jq -r '[.commit, .abiHash] | @tsv' 2>/dev/null; }

# local_rev DIR: deterministic 40-char content hash of an in-repo plugin's source files.
local_rev() {
  local dir=$local_root/$1
  [[ -d $dir ]] || { echo "missing"; return 1; }
  (
    cd "$dir" &&
    find . -path './out' -prune -o -path './.git' -prune -o -type f -print | LC_ALL=C sort | while IFS= read -r f; do
      printf '%s\0' "$f"
      sha256sum "$f" | cut -d' ' -f1
    done | sha256sum | cut -c1-40
  )
}

# plugin_rev INDEX: pinned commit for remote plugins, or content hash for local plugins.
plugin_rev() {
  local i=$1
  if [[ ${P_REPO[i]} == local ]]; then
    local_rev "${P_DIR[i]}"
  else
    printf '%s\n' "${P_REV[i]}"
  fi
}

# stamp NAME REV HL: the text that says "built from REV for the Hyprland HL (commit<TAB>abi)".
stamp() {
  local pkgs
  pkgs=$(pacman -Q "${header_packages[@]}" 2>/dev/null | tr ' \n' '=;')
  printf 'rev=%s\nhyprland=%s\nabi=%s\npackages=%s\n' "$2" "${3%%$'\t'*}" "${3##*$'\t'}" "$pkgs"
  local f
  for f in "$patches/$1-"*.patch; do
    [[ -f $f ]] && printf 'patch=%s %s\n' "${f##*/}" "$(sha256sum < "$f" | cut -d' ' -f1)"
  done
  return 0
}

# patch_source NAME SRC: put the cached source back to the pinned commit (an earlier build may have
# patched it already), then apply demiArch's patches for NAME.
patch_source() {
  local name=$1 src=$2 f
  git -C "$src" reset -q --hard HEAD && git -C "$src" clean -qfdx || return 1
  for f in "$patches/$name-"*.patch; do
    [[ -f $f ]] || continue
    git -C "$src" apply --whitespace=nowarn "$f" || { echo "patch ${f##*/} does not apply to $name" >&2; return 1; }
  done
  return 0
}

plain() { sed 's/\x1b\[[0-9;]*m//g'; }

# ── build ─────────────────────────────────────────────────────────────────────────────────────
# fetch_source NAME REPO REV DEST: the repo at exactly REV in DEST (a plain git checkout).
fetch_source() {
  local repo=$2 rev=$3 dest=$4
  if [[ -d $dest/.git && $(git -C "$dest" rev-parse HEAD 2>/dev/null) == "$rev" ]]; then return 0; fi
  if [[ ! -d $dest/.git ]]; then
    mkdir -p "$dest" && git -C "$dest" init -q && git -C "$dest" remote add origin "$repo" || return 1
  fi
  git -C "$dest" remote set-url origin "$repo"
  timeout 600 git -C "$dest" fetch -q --depth 1 origin "$rev" || return 1
  git -C "$dest" -c advice.detachedHead=false checkout -q --force --detach FETCH_HEAD || return 1
  [[ $(git -C "$dest" rev-parse HEAD) == "$rev" ]] || { echo "the download is not commit $rev" >&2; return 1; }
  git -C "$dest" clean -qfdx
}

# build_one INDEX HL OUTDIR: build plugin number INDEX against the installed headers and put the
# .so (and, for a real install, its stamp) in OUTDIR. Prints nothing on success.
# kept_home_backup PATH...: move existing items into the home's backup folder.
kept_home_backup() {
  [[ ${DEMIARCH_KEPT_HOME:-} == 1 ]] || return 0
  local item backup
  for item in "$@"; do
    [[ -e $item || -L $item ]] || continue
    case $item in
      "$HOME"/*) ;;
      *) echo "cannot preserve $item outside the home" >&2; return 1 ;;
    esac
    if [[ -z ${KEPT_HOME_BACKUP:-} ]]; then
      mkdir -p -- "$HOME/.local/state/demiarch/backups" || return 1
      KEPT_HOME_BACKUP=$(mktemp -d "$HOME/.local/state/demiarch/backups/$(date +%Y%m%d-%H%M%S)-kept-XXXXXX") || return 1
    fi
    backup="$KEPT_HOME_BACKUP/${item#"$HOME"/}"
    while [[ -e $backup || -L $backup ]]; do backup+=".1"; done
    mkdir -p -- "${backup%/*}" && mv -nT -- "$item" "$backup" || return 1
    if [[ -e $item || -L $item ]]; then return 1; fi
  done
}

build_one() {
  local i=$1 hl=$2 outdir=$3 name src log rev build_dir
  name=${P_NAME[i]} src=$cache/src/$name; log=$state/plugins-build-$name.log
  mkdir -p "$state" "$cache/src" "$outdir"
  if [[ ${P_REPO[i]} == local ]]; then
    local src_dir=$local_root/${P_DIR[i]}
    if [[ ! -d $src_dir ]]; then
      echo "local plugin source missing: $src_dir" > "$log"
      echo "local plugin source missing ($src_dir)"; return 1
    fi
    rev=$(local_rev "${P_DIR[i]}")
    kept_home_backup "$src" || return 1
    rm -rf "$src" && mkdir -p "$src" && cp -a "$src_dir/." "$src/" > "$log" 2>&1 || {
      echo "could not copy local source $src_dir (see $log)"; return 1
    }
    rm -rf "$src/out"
    build_dir=$src
  else
    rev=${P_REV[i]}
    kept_home_backup "$src" || return 1
    if ! fetch_source "$name" "${P_REPO[i]}" "$rev" "$src" > "$log" 2>&1; then
      echo "could not fetch ${P_REPO[i]} at ${rev:0:10} (see $log)"; return 1
    fi
    if ! patch_source "$name" "$src" >> "$log" 2>&1; then
      echo "could not patch $name (see $log)"; return 1
    fi
    build_dir=$src/${P_DIR[i]}
  fi
  rm -f "$src/${P_OUT[i]}"
  if ! nice -n 10 make -C "$build_dir" -j"$(nproc 2>/dev/null || echo 2)" all >> "$log" 2>&1; then
    echo "the build failed (the last lines of $log):"; tail -n 8 "$log" | sed 's/^/    /'; return 1
  fi
  [[ -f $src/${P_OUT[i]} ]] || { echo "the build made no ${P_OUT[i]}"; return 1; }
  kept_home_backup "$outdir/$name.stamp" "$outdir/$name.so" || return 1
  rm -f "$outdir/$name.stamp"
  install -m 755 "$src/${P_OUT[i]}" "$outdir/$name.so.new" && mv -f "$outdir/$name.so.new" "$outdir/$name.so" || return 1
  stamp "$name" "$rev" "$hl" > "$outdir/$name.stamp.new" && mv -f "$outdir/$name.stamp.new" "$outdir/$name.stamp"
}

# have_tools: the compiler and friends, and the headers of the hyprland package.
have_tools() {
  local missing=() t
  for t in git make g++ pkg-config jq Hyprland; do command -v "$t" >/dev/null || missing+=("$t"); done
  if (( ${#missing[@]} )); then
    echo "plugins: missing ${missing[*]}; demiarch converge installs them (base-devel git jq hyprland)" >&2; return 1
  fi
  pkg-config --exists hyprland || { echo "plugins: pkg-config cannot find hyprland; the hyprland package provides its headers" >&2; return 1; }
}

# session_env: fill SESSION_ENV with XDG_RUNTIME_DIR and HYPRLAND_INSTANCE_SIGNATURE for a
# running Hyprland session, or return 1 when none is present. Works both inside a session and
# when invoked via runuser / SSH where HYPRLAND_INSTANCE_SIGNATURE is stripped.
SESSION_ENV=()
session_env() {
  local runtime=${XDG_RUNTIME_DIR:-} run_root=${DEMIARCH_RUN_USER_ROOT:-/run/user}
  local sig=${HYPRLAND_INSTANCE_SIGNATURE:-} inst newest='' newest_sock=''
  SESSION_ENV=()
  if [[ -z $runtime || ! -O $runtime ]]; then
    runtime=''
    [[ -d $run_root/$(id -u) ]] && runtime=$run_root/$(id -u)
  fi
  if [[ -z $sig && -n $runtime && -d $runtime/hypr ]]; then
    for inst in "$runtime"/hypr/*/; do
      [[ -d $inst ]] || continue
      inst=${inst%/}
      if [[ -S $inst/.socket.sock ]]; then
        if [[ -z $newest_sock || $inst -nt $newest_sock ]]; then newest_sock=$inst; fi
      fi
      if [[ -z $newest || $inst -nt $newest ]]; then newest=$inst; fi
    done
    [[ -n $newest_sock ]] && newest=$newest_sock
    [[ -n $newest ]] && sig=${newest##*/}
  fi
  [[ -n $sig ]] || return 1
  [[ -n $runtime ]] && SESSION_ENV+=("XDG_RUNTIME_DIR=$runtime")
  SESSION_ENV+=("HYPRLAND_INSTANCE_SIGNATURE=$sig")
}

# hypr_plugin_load [--session] SO: load a plugin and succeed only when it really loaded.
# Hyprland answers "ok" on success, but a plugin that fails inside PLUGIN_INIT (for example
# "Plugin PATH could not be loaded: plugin crashed/threw in main: failed to hook ...") comes back
# as an error text that does not start with "error:", so hyprctl still exits 0. A load therefore
# counts only when hyprctl exits 0 AND its trimmed output is exactly "ok". On failure the trimmed
# output (or the exit status when there is none) is left in hypr_plugin_load_error.
# --session runs hyprctl with the SESSION_ENV found by session_env (live reload after a build).
hypr_plugin_load_error=''
hypr_plugin_load() {
  local session=0 out='' rc=0
  if [[ ${1:-} == --session ]]; then session=1; shift; fi
  if (( session )); then
    out=$(env "${SESSION_ENV[@]}" timeout 20 hyprctl plugin load "$1" 2>&1) || rc=$?
  else
    out=$(timeout 20 hyprctl plugin load "$1" 2>&1) || rc=$?
  fi
  out=${out#"${out%%[![:space:]]*}"}
  out=${out%"${out##*[![:space:]]}"}
  hypr_plugin_load_error=$out
  if (( rc != 0 )); then
    [[ -n $hypr_plugin_load_error ]] || hypr_plugin_load_error="hyprctl exited $rc"
    return 1
  fi
  [[ $out == ok ]] && return 0
  [[ -n $hypr_plugin_load_error ]] || hypr_plugin_load_error="hyprctl printed nothing"
  return 1
}

# reload_rebuilt HL NAME...: when a Hyprland session with the same commit and ABI as HL is
# running, unload and reload any rebuilt plugin that is already loaded in that session, then
# reload the Hyprland config so new plugin keys apply. Never fails the build.
reload_rebuilt() {
  local hl=$1; shift
  local rhl list name reloaded=() failed_reload=()
  (( $# )) || return 0
  [[ -z ${DEMIARCH_DRY_RUN:-} && -z ${DEMIARCH_DESTDIR:-} ]] || return 0
  command -v hyprctl >/dev/null || return 0
  session_env || return 0
  rhl=$(env "${SESSION_ENV[@]}" timeout 10 hyprctl version -j 2>/dev/null | jq -r '[.commit, .abiHash] | @tsv' 2>/dev/null)
  [[ $rhl == *$'\t'* && -n ${rhl%%$'\t'*} && -n ${rhl##*$'\t'} ]] || return 0
  if [[ $rhl != "$hl" ]]; then
    echo "Plugins: running Hyprland (${rhl%%$'\t'*}) differs from built (${hl%%$'\t'*}); skipping live reload (will load at next login)."
    return 0
  fi
  if ! list=$(env "${SESSION_ENV[@]}" timeout 10 hyprctl plugin list 2>/dev/null | plain); then
    echo "Plugins: could not query running Hyprland plugins; skipping live reload (will load at next login)."
    return 0
  fi
  for name in "$@"; do
    grep -qE "^Plugin $name( |$)" <<< "$list" || continue
    hypr_plugin_load_error=''
    if env "${SESSION_ENV[@]}" timeout 20 hyprctl plugin unload "$data/$name.so" >/dev/null 2>&1 \
       && hypr_plugin_load --session "$data/$name.so"; then
      reloaded+=("$name")
    else
      failed_reload+=("$name")
      [[ -z $hypr_plugin_load_error ]] \
        || echo "Plugins: $name did not load again: $hypr_plugin_load_error"
    fi
  done
  if (( ${#reloaded[@]} )); then
    if env "${SESSION_ENV[@]}" timeout 10 hyprctl reload >/dev/null 2>&1; then
      echo "Plugins: reloaded in running Hyprland: ${reloaded[*]}."
    else
      echo "Plugins: reloaded ${reloaded[*]}, but hyprctl reload failed (config will apply on next reload or login)."
    fi
  fi
  if (( ${#failed_reload[@]} )); then
    echo "Plugins: could not reload ${failed_reload[*]} in running Hyprland (will load at next login)."
  fi
  return 0
}

build() {
  local desk=${1:-$(profile)} i hl want have built=0 failed=0 current=0 msg rebuilt=()
  [[ $desk != standard ]] || desk=floating  # standard is the old name of the floating desktop
  [[ ! -e $skip ]] || { echo "plugins: turned off ($skip exists)"; return 0; }
  read_manifest || return 1
  have_tools || return 1
  hl=$(installed_hl)
  [[ $hl == *$'\t'* && -n ${hl%%$'\t'*} && -n ${hl##*$'\t'} ]] || { echo "plugins: could not read the Hyprland version (Hyprland --version-json)" >&2; return 1; }
  [[ ${hl%%$'\t'*} == "$MF_COMMIT" ]] \
    || echo "Note: the manifest was checked against Hyprland $MF_VERSION; this is $(pacman -Q hyprland 2>/dev/null | cut -d' ' -f2). The build may fail until the manifest is updated."
  echo "Building the Hyprland plugins for the $desk desktop (as $(id -un), no password needed)."
  local rev
  for (( i = 0; i < ${#P_NAME[@]}; i++ )); do
    wanted "$desk" "$i" || continue
    rev=$(plugin_rev "$i")
    want=$(stamp "${P_NAME[i]}" "$rev" "$hl")
    have=$(cat "$data/${P_NAME[i]}.stamp" 2>/dev/null || true)
    if [[ -f $data/${P_NAME[i]}.so && $have == "$want" ]]; then
      echo "  ${P_NAME[i]}: up to date"; current=$(( current + 1 )); continue
    fi
    echo "  ${P_NAME[i]}: building ${rev:0:10}"
    if msg=$(build_one "$i" "$hl" "$data"); then built=$(( built + 1 )); rebuilt+=("${P_NAME[i]}")
    else failed=$(( failed + 1 )); echo "  ${P_NAME[i]}: FAILED: $msg"; fi
  done
  prune
  echo "Plugins: $built built, $current already up to date, $failed failed."
  (( ${#rebuilt[@]} )) && reload_rebuilt "$hl" "${rebuilt[@]}"
  (( failed == 0 ))
}

# prune: remove built plugins that the manifest no longer lists at all.
prune() {
  local f name i keep
  [[ ${DEMIARCH_KEPT_HOME:-} != 1 ]] || return 0
  [[ -d $data ]] || return 0
  for f in "$data"/*.so; do
    [[ -e $f ]] || continue
    name=${f##*/}; name=${name%.so}; keep=0
    for (( i = 0; i < ${#P_NAME[@]}; i++ )); do
      [[ ${P_NAME[i]} == "$name" ]] && keep=1
    done
    (( keep )) || rm -f "$f" "$data/$name.stamp"
  done
}

# verify: build every plugin into a scratch folder; exit 1 if any fails. No install, no login state.
verify() {
  local i hl tmp failed=0 msg
  read_manifest || return 1
  have_tools || return 1
  hl=$(installed_hl)
  [[ $hl == *$'\t'* ]] || { echo "plugins: could not read the Hyprland version" >&2; return 1; }
  echo "manifest: Hyprland $MF_VERSION ($MF_COMMIT); installed commit: ${hl%%$'\t'*}"
  [[ ${hl%%$'\t'*} == "$MF_COMMIT" ]] || { echo "FAIL: the installed Hyprland is not the one the manifest was written for"; failed=1; }
  tmp=$(mktemp -d) || return 1
  local rev
  for (( i = 0; i < ${#P_NAME[@]}; i++ )); do
    rev=$(plugin_rev "$i")
    if msg=$(build_one "$i" "$hl" "$tmp/out"); then echo "ok   ${P_NAME[i]} ${rev:0:10}"
    else echo "FAIL ${P_NAME[i]} ${rev:0:10}: $msg"; failed=1; fi
  done
  rm -rf "$tmp"
  (( failed == 0 ))
}

# ── login ─────────────────────────────────────────────────────────────────────────────────────
notify() {
  # DEMIARCH_PLUGINS_QUIET=1 (first-login.sh, while it still retries): log it, but do not notify.
  [[ ${DEMIARCH_PLUGINS_QUIET:-0} == 1 ]] || { command -v notify-send >/dev/null && timeout 5 notify-send -a demiArch -u critical "$1" "$2" >/dev/null 2>&1; }
  echo "$1: $2" >> "$state/plugins-login.log"
}

# login: runs from Hyprland's autostart. Whatever happens, it ends quietly and the desktop goes on.
login() {
  local desk i name hl want have loaded=() skipped=() list
  mkdir -p "$state" 2>/dev/null
  [[ ! -e $skip ]] || return 0
  command -v hyprctl >/dev/null && command -v jq >/dev/null || return 0
  read_manifest 2>/dev/null || { notify "Hyprland plugins skipped" "the plugin list is broken; run demiarch update"; return 0; }
  desk=$(profile)
  hl=$(running_hl)
  [[ $hl == *$'\t'* ]] || return 0
  list=$(timeout 10 hyprctl plugin list 2>/dev/null | plain)
  local rev
  for (( i = 0; i < ${#P_NAME[@]}; i++ )); do
    wanted "$desk" "$i" || continue
    name=${P_NAME[i]}
    if grep -qE "^Plugin $name( |$)" <<< "$list"; then loaded+=("$name"); continue; fi
    rev=$(plugin_rev "$i")
    have=$(head -n3 "$data/$name.stamp" 2>/dev/null || true)
    want=$(printf 'rev=%s\nhyprland=%s\nabi=%s' "$rev" "${hl%%$'\t'*}" "${hl##*$'\t'}")
    # Stale: not built, a different commit of the plugin, or built for another Hyprland or ABI.
    if [[ -f $data/$name.so && $have == "$want" ]]; then
      if hypr_plugin_load "$data/$name.so"; then
        loaded+=("$name")
      else
        skipped+=("$name")
        echo "Hyprland plugin $name failed to load: $hypr_plugin_load_error" >> "$state/plugins-login.log"
      fi
    else
      skipped+=("$name")
    fi
  done
  # Plugin settings in plugins.lua only apply once the plugin is there, so read the config again.
  (( ${#loaded[@]} )) && timeout 10 hyprctl reload >/dev/null 2>&1
  if (( ${#skipped[@]} )); then
    notify "Hyprland plugins skipped" "${skipped[*]} not built for this Hyprland. Run: demiarch update"
  fi
  return 0
}

list() {
  local i desk have hl
  read_manifest || return 1
  desk=$(profile); hl=$(installed_hl 2>/dev/null)
  echo "Manifest: Hyprland $MF_VERSION. Desktop: $desk. Installed Hyprland commit: ${hl%%$'\t'*}"
  local rev
  for (( i = 0; i < ${#P_NAME[@]}; i++ )); do
    wanted "$desk" "$i" || continue
    rev=$(plugin_rev "$i")
    if [[ -f $data/${P_NAME[i]}.so && $(cat "$data/${P_NAME[i]}.stamp" 2>/dev/null) == "$(stamp "${P_NAME[i]}" "$rev" "$hl")" ]]; then have=built
    elif [[ -f $data/${P_NAME[i]}.so ]]; then have=stale; else have="not built"; fi
    printf '  %-18s %s  %-9s tested on %s\n' "${P_NAME[i]}" "${rev:0:10}" "$have" "${P_TESTED[i]}"
  done
}

case ${1:-} in
  build)  build "${2:-}" ;;
  login)  login; exit 0 ;;
  list)   list ;;
  check)  read_manifest && echo "plugins.manifest is fine (${#P_NAME[@]} plugins, Hyprland $MF_VERSION)" ;;
  verify) verify ;;
  *)      sed -n '2,15p' "$0" >&2; exit 1 ;;
esac

# shellcheck shell=bash
# Resident session daemons and demiarch update.
#
# Long-lived session processes keep the code they started with. After an update replaces that
# code, a resident daemon such as the native GTK menu daemon (demiarch_menu.py daemon) or the
# app launcher daemon (app-launcher.py --daemon) keeps running the old code until it is
# restarted or the user logs out and back in.
#
# desktop_refresh_live_session (converge, run by demiarch update) restarts the demiArch-owned
# resident daemons whose code changed since they started, through Hyprland itself
# (hyprctl dispatch hl.dsp.exec_cmd), so the new process stays in the active seat0 session.
# demiarch update's end prompt then looks again: any session process that still runs code or a
# package older than the installed one, and any daemon that was stopped for a restart and did
# not come back, is reported as LOG OUT AND BACK IN REQUIRED.
#
# A process is stale when one of its files changed after it started. The change time (ctime)
# is used, not the modification time: git and tar can restore an old modification time, while
# the kernel always sets the change time when the file is written or replaced.

# session_proc_start PID: the start time of PID in epoch seconds, with hundredths, or nothing.
# The /proc/PID directory is created when the process starts, and its modification time is that
# moment on the same wall clock as file change times. Adding the start ticks from /proc/PID/stat
# to the boot time in /proc/stat is not used: btime is a whole second, so that sum can be a
# fraction of a second early, and a daemon started right after its files were written would
# look older than those files.
session_proc_start() {
  local started
  [[ -d /proc/$1 ]] || return 0
  started=$(stat -c %.2Y "/proc/$1" 2>/dev/null) || return 0
  [[ $started =~ ^[0-9]+\.[0-9]+$ ]] || return 0
  awk -v s="$started" 'BEGIN { exit !(s > 0) }' || return 0
  printf '%s\n' "$started"
}

# session_proc_uid PID: the owner of PID, or nothing.
session_proc_uid() {
  stat -c %u "/proc/$1" 2>/dev/null || true
}

# session_proc_args PID: the command line of PID, arguments separated by spaces.
session_proc_args() {
  [[ -r /proc/$1/cmdline ]] || return 0
  tr '\0' ' ' < "/proc/$1/cmdline" 2>/dev/null || true
}

# session_proc_env PID NAME: the value of environment variable NAME of PID, or nothing.
session_proc_env() {
  [[ -r /proc/$1/environ ]] || return 0
  local entry
  while IFS= read -r -d '' entry; do
    if [[ $entry == "$2="* ]]; then printf '%s\n' "${entry#*=}"; return 0; fi
  done < "/proc/$1/environ"
  return 0
}

# session_proc_in_session PID HOME [RUNTIME]: true when PID belongs to the desktop session of
# HOME (and RUNTIME, when given). Other processes of the same account, such as a daemon a test
# or another session started with a different HOME, are not this session's daemons.
# A process whose HOME cannot be read counts only when its command line names HOME/.config.
session_proc_in_session() {
  local pid=$1 home=$2 runtime=${3:-} phome prt
  phome=$(session_proc_env "$pid" HOME)
  prt=$(session_proc_env "$pid" XDG_RUNTIME_DIR)
  if [[ -n $runtime && -n $prt && $prt != "$runtime" ]]; then return 1; fi
  if [[ -n $phome ]]; then
    [[ $phome == "$home" ]]
    return
  fi
  [[ $(session_proc_args "$pid") == *"$home/.config/"* ]]
}

# session_find_procs UID KIND NAME [ARG]: PIDs of UID whose command line runs NAME and that
# belong to the session in SESSION_DAEMON_HOME (and SESSION_DAEMON_RUNTIME, when set).
# KIND script: NAME is a script file name, run directly or through an interpreter, and ARG,
# when given, is one of its arguments (for example "daemon").
# KIND exe: NAME is the program itself (argv[0]).
# One ps call lists the account's processes, so a scan does not start a command per PID.
session_find_procs() {
  local uid=$1 kind=$2 name=$3 arg=${4:-} pid args first
  local -a argv=()
  while read -r pid args; do
    [[ $pid =~ ^[0-9]+$ && -n $args ]] || continue
    read -r -a argv <<< "$args"
    first=${argv[0]##*/}
    if [[ $kind == exe ]]; then
      [[ $first == "$name" ]] || continue
    else
      if [[ $first == "$name" ]]; then
        :
      elif [[ $first == python* || $first == bash || $first == sh || $first == dash ]]; then
        [[ ${#argv[@]} -ge 2 && ${argv[1]##*/} == "$name" ]] || continue
      else
        continue
      fi
      if [[ -n $arg ]]; then
        [[ " $args " == *" $arg "* ]] || continue
      fi
    fi
    if [[ -n ${SESSION_DAEMON_HOME:-} ]]; then
      session_proc_in_session "$pid" "$SESSION_DAEMON_HOME" "${SESSION_DAEMON_RUNTIME:-}" || continue
    fi
    printf '%s\n' "$pid"
  done < <(ps -u "$uid" -o pid= -o args= -ww 2>/dev/null)
}

# ─────────────────────────────────────────────── when did a file's content change? ──
# A tarball update (sync_tarball) swaps the whole toolbox directory in, and keeps the old one
# as <toolbox>.previous. ~/.config files are symlinks into the toolbox, so every one of them
# gets a new change time (ctime), and a new modification time when tar did not keep it, on
# every update, even when its bytes did not change. matugen also rewrites the color files on
# every rebuild. So a fresh ctime alone does not mean the content changed.
#
# Instead each tracked file has a recorded content hash and the time its content last changed:
#   manifest  ~/.local/state/demiarch/session-file-changes   path, sha256, changed time
#   snapshot  ~/.local/state/demiarch/session-file-snapshot   path, sha256, ctime, taken by
#             demiarch update before the rebuild (session_snapshot_files)
# When a file is looked at:
# - It is in the manifest with the same hash: its content did not change, keep the recorded
#   changed time, however new its ctime is. This also keeps an earlier change that the user
#   has not logged out for yet across later updates that leave the file alone.
# - It is in the manifest with another hash: its content changed, changed time = its ctime.
# - It is not in the manifest yet (first run of this code):
#   - a symlink into the toolbox, and <toolbox>.previous has the same path: the content
#     changed in the last update only when the two differ. Same: changed time 0.
#   - otherwise, when the snapshot has it: same hash: changed time = the ctime recorded in the
#     snapshot (before this update's rebuild); other hash: changed time = its ctime.
#   - otherwise: changed time = its ctime, as before.
# The result is written back to the manifest, unless this is a dry run.

# session_state_dir HOME: the account's demiArch state folder.
session_state_dir() {
  printf '%s/.local/state/demiarch' "$1"
}

# session_home_of FILE: the home folder FILE is in (FILE is under HOME/.config), or nothing.
session_home_of() {
  [[ $1 == */.config/* ]] || return 0
  printf '%s' "${1%%/.config/*}"
}

# session_content_hash FILE: SHA-256 of the content of FILE (a symlink is followed), or of
# every file in a folder, or "missing".
session_content_hash() {
  local file=$1
  if [[ -d $file ]]; then
    ( cd "$file" 2>/dev/null && find -L . -type f -print0 2>/dev/null | sort -z | xargs -0 -r sha256sum 2>/dev/null ) \
      | sha256sum | awk '{ print $1 }'
  elif [[ -f $file ]]; then
    sha256sum < "$file" 2>/dev/null | awk '{ print $1 }'
  else
    printf 'missing'
  fi
}

# session_file_ctime FILE: the change time of FILE (followed), or 0.
session_file_ctime() {
  local t
  t=$(stat -L -c %.2Z "$1" 2>/dev/null) || t=0
  [[ $t =~ ^[0-9]+(\.[0-9]+)?$ ]] || t=0
  printf '%s' "$t"
}

# session_previous_copy FILE: the copy of FILE in the toolbox kept from before the last
# tarball update (<toolbox>.previous), when FILE is a symlink into the toolbox and that copy
# exists.
session_previous_copy() {
  local file=$1 resolved root prev
  [[ -L $file ]] || return 0
  resolved=$(readlink -f "$file" 2>/dev/null) || return 0
  root=${DEMIARCH_ROOT:-${DEMIARCH_TOOLBOX_DIR:-}}
  [[ -n $root ]] || return 0
  root=$(readlink -f "$root" 2>/dev/null) || return 0
  [[ $resolved == "$root"/* ]] || return 0
  prev=$root.previous/${resolved#"$root"/}
  [[ -e $prev ]] || return 0
  printf '%s' "$prev"
}

# session_record_lookup FILE RECORDS: prints "hash<TAB>time" for FILE, or nothing.
session_record_lookup() {
  local file=$1 records=$2 path hash ts
  [[ -f $records ]] || return 0
  while IFS=$'\t' read -r path hash ts; do
    if [[ $path == "$file" ]]; then
      printf '%s\t%s\n' "$hash" "$ts"
      return 0
    fi
  done < "$records"
  return 0
}

# session_tracked_files HOME: every file the session checks look at, one per line.
session_tracked_files() {
  local home=$1 name kind script arg files f configs pkg exe
  {
    while IFS='|' read -r name kind script arg files _; do
      [[ -n $name ]] || continue
      for f in $files; do printf '%s\n' "$home/.config/$f"; done
    done < <(session_daemon_table)
    while IFS='|' read -r pkg exe configs; do
      [[ -n $pkg ]] || continue
      for f in $configs; do [[ $f == - ]] || printf '%s\n' "$home/.config/$f"; done
    done <<'PKGS'
swaync|swaync|swaync/config.json swaync/style.css
hypridle|hypridle|hypr/hypridle.conf
pipewire|pipewire|pipewire
wireplumber|wireplumber|wireplumber
PKGS
    printf '%s\n' "$home/.config/hypr/autostart.lua" "$home/.config/hypr/mode-common.lua"
  } | awk '!seen[$0]++'
}

# session_owner_fix HOME DIR: DIR and what is in it belong to the owner of HOME, also when
# root ran the update.
session_owner_fix() {
  local home=$1 dir=$2 owner p
  [[ $EUID -eq 0 ]] || return 0
  owner=$(stat -c %u:%g "$home" 2>/dev/null) || return 0
  for p in "$home/.local" "$home/.local/state"; do
    [[ -d $p && $(stat -c %u "$p" 2>/dev/null) == 0 ]] && chown "$owner" "$p" 2>/dev/null || true
  done
  [[ -d $dir ]] && chown -R "$owner" "$dir" 2>/dev/null || true
}

# session_snapshot_files HOME: record the content hash and ctime of every tracked file of
# HOME before this update's rebuild, for the first check that has no manifest yet.
session_snapshot_files() {
  local home=$1 dir file tmp
  [[ -n $home && -d $home ]] || return 0
  [[ -z ${DEMIARCH_DRY_RUN:-} ]] || return 0
  dir=$(session_state_dir "$home")
  mkdir -p "$dir" 2>/dev/null || return 0
  tmp=$(mktemp "$dir/.session-file-snapshot.XXXXXX" 2>/dev/null) || return 0
  while IFS= read -r file; do
    [[ -e $file ]] || continue
    printf '%s\t%s\t%s\n' "$file" "$(session_content_hash "$file")" "$(session_file_ctime "$file")" >> "$tmp"
  done < <(session_tracked_files "$home")
  file=$home/.config/hypr/mode-common.lua
  if [[ -e $file ]]; then
    printf '%s\t%s\t%s\n' "$file#login-startup" "$(session_login_startup_hash "$file")" "$(session_file_ctime "$file")" >> "$tmp"
  fi
  mv -f "$tmp" "$dir/session-file-snapshot" 2>/dev/null || rm -f "$tmp"
  session_owner_fix "$home" "$dir"
  return 0
}

# session_manifest_store MANIFEST FILE HASH CHANGED: write FILE's record to MANIFEST.
session_manifest_store() {
  local manifest=$1 file=$2 hash=$3 changed=$4 dir tmp
  [[ -z ${DEMIARCH_DRY_RUN:-} ]] || return 0
  dir=${manifest%/*}
  mkdir -p "$dir" 2>/dev/null || return 0
  [[ -w $dir ]] || return 0
  tmp=$(mktemp "$dir/.session-file-changes.XXXXXX" 2>/dev/null) || return 0
  if [[ -f $manifest ]]; then
    awk -F '\t' -v p="$file" '$1 != p' "$manifest" > "$tmp" 2>/dev/null || true
  fi
  printf '%s\t%s\t%s\n' "$file" "$hash" "$changed" >> "$tmp"
  mv -f "$tmp" "$manifest" 2>/dev/null || rm -f "$tmp"
  return 0
}

# session_file_changed_at FILE: the time the content of FILE last changed (epoch seconds),
# following the rules above, and record it in the manifest.
session_file_changed_at() {
  local file=$1 home dir manifest snapshot hash ctime rec mhash mts changed='' prev phash
  ctime=$(session_file_ctime "$file")
  home=$(session_home_of "$file")
  if [[ -z $home ]]; then printf '%s\n' "$ctime"; return 0; fi
  dir=$(session_state_dir "$home")
  manifest=$dir/session-file-changes
  snapshot=$dir/session-file-snapshot
  hash=$(session_content_hash "$file")
  rec=$(session_record_lookup "$file" "$manifest")
  if [[ -n $rec ]]; then
    mhash=${rec%%$'\t'*}
    mts=${rec#*$'\t'}
    if [[ $mhash == "$hash" ]]; then changed=$mts; else changed=$ctime; fi
  else
    prev=$(session_previous_copy "$file")
    if [[ -n $prev ]]; then
      phash=$(session_content_hash "$prev")
      if [[ $phash == "$hash" ]]; then changed=0; else changed=$ctime; fi
    else
      rec=$(session_record_lookup "$file" "$snapshot")
      if [[ -n $rec ]]; then
        mhash=${rec%%$'\t'*}
        mts=${rec#*$'\t'}
        if [[ $mhash == "$hash" ]]; then changed=$mts; else changed=$ctime; fi
      else
        changed=$ctime
      fi
    fi
  fi
  [[ $changed =~ ^[0-9]+(\.[0-9]+)?$ ]] || changed=$ctime
  if [[ ! -f $manifest ]] || [[ $(session_record_lookup "$file" "$manifest") != "$hash"$'\t'"$changed" ]]; then
    session_manifest_store "$manifest" "$file" "$hash" "$changed"
    [[ ! -d $dir ]] || session_owner_fix "$home" "$dir"
  fi
  printf '%s\n' "$changed"
}

# session_files_changed_after TIME FILE...: true when the content of one of the files changed
# after TIME (epoch seconds). Times are compared to the hundredth of a second, so a daemon
# restarted right after its files were replaced is not mistaken for the old one. The time a
# file's content changed comes from session_file_changed_at, not from its ctime alone.
session_files_changed_after() {
  local started=$1 file changed
  shift
  [[ -n $started ]] || return 1
  for file in "$@"; do
    [[ -e $file ]] || continue
    changed=$(session_file_changed_at "$file") || continue
    [[ -n $changed ]] || continue
    awk -v c="$changed" -v s="$started" 'BEGIN { exit !(c > s) }' && return 0
  done
  return 1
}

# session_pkg_install_time PACKAGE: when PACKAGE was installed or upgraded, epoch seconds.
session_pkg_install_time() {
  local dir
  for dir in "${DEMIARCH_DESTDIR:-}/var/lib/pacman/local/$1-"[0-9]*; do
    [[ -f $dir/desc ]] || continue
    awk '$0 == "%INSTALLDATE%" { getline; print; exit }' "$dir/desc"
    return 0
  done
  return 0
}

# The demiArch-owned resident daemons that can be restarted in place.
# name|kind|script|argument|files under ~/.config|start command under ~/.config
session_daemon_table() {
  cat <<'TABLE'
menu daemon|script|demiarch_menu.py|daemon|hypr/demiarch_menu.py hypr/demiarch_gtk.py|python3 hypr/demiarch_menu.py daemon
app launcher daemon|script|app-launcher.py|--daemon|hypr/app-launcher.py hypr/demiarch_gtk.py hypr/launcher.sh|hypr/launcher.sh --daemon
global app menu daemon|script|appmenu.py|daemon|waybar/appmenu.py|waybar/appmenu.py daemon
config error watcher|script|config-errors.sh|watch|hypr/config-errors.sh|hypr/config-errors.sh watch
notification clearance watcher|script|notification-clearance.py|watch|hypr/notification-clearance.py|python3 hypr/notification-clearance.py watch
desktop context menu|script|desktop-context-menu.py|daemon|hypr/desktop-context-menu.py hypr/demiarch_gtk.py|python3 hypr/desktop-context-menu.py daemon
display hotplug watcher|script|displays.py|watch|hypr/displays.py hypr/display.sh|hypr/display.sh hotplug watch
sound output watcher|script|sound.py|watch|hypr/sound.py hypr/sound.sh|hypr/sound.sh watch
window placement daemon|script|windowpos.py||hypr/windowpos.py|hypr/windowpos.py
bar|script|demiarch-bar.py|run|hypr/demiarch-bar.py hypr/bar.sh|hypr/bar.sh restart
TABLE
}

# session_daemon_files HOME LIST: LIST (paths under ~/.config) as absolute paths.
session_daemon_files() {
  local home=$1 f
  for f in $2; do printf '%s\n' "$home/.config/$f"; done
}

# session_daemon_stale_pids UID HOME KIND SCRIPT ARG FILES: the PIDs of that daemon that
# started before one of its FILES changed.
session_daemon_stale_pids() {
  local uid=$1 home=$2 kind=$3 script=$4 arg=$5 files=$6 pid started
  local -a paths=()
  mapfile -t paths < <(session_daemon_files "$home" "$files")
  for pid in $(session_find_procs "$uid" "$kind" "$script" "$arg"); do
    started=$(session_proc_start "$pid")
    if session_files_changed_after "$started" "${paths[@]}"; then printf '%s\n' "$pid"; fi
  done
  return 0
}

# session_stop_pids PID...: SIGTERM, then SIGKILL after 3 seconds for those still running.
session_stop_pids() {
  local pid i
  local -a pids=("$@") alive=()
  (( ${#pids[@]} )) || return 0
  for pid in "${pids[@]}"; do kill -TERM "$pid" 2>/dev/null || true; done
  for (( i = 0; i < 30; i++ )); do
    alive=()
    for pid in "${pids[@]}"; do [[ -d /proc/$pid ]] && alive+=("$pid"); done
    (( ${#alive[@]} )) || return 0
    sleep 0.1
  done
  for pid in "${alive[@]}"; do kill -KILL "$pid" 2>/dev/null || true; done
  for (( i = 0; i < 20; i++ )); do
    alive=()
    for pid in "${pids[@]}"; do [[ -d /proc/$pid ]] && alive+=("$pid"); done
    (( ${#alive[@]} )) || return 0
    sleep 0.1
  done
  return 1
}

# session_child_pids PID: PID and all its descendants, parents before children.
session_child_pids() {
  local pid=$1 child
  printf '%s\n' "$pid"
  for child in $(pgrep -P "$pid" 2>/dev/null); do
    session_child_pids "$child"
  done
}

# session_lock_holders FILE UID: PIDs of UID's processes that have FILE open.
session_lock_holders() {
  local file=$1 uid=$2 fd pid target
  for fd in /proc/[0-9]*/fd/*; do
    target=$(readlink "$fd" 2>/dev/null) || continue
    [[ $target == "$file" ]] || continue
    pid=${fd#/proc/}
    pid=${pid%%/*}
    [[ $(stat -c %u "/proc/$pid" 2>/dev/null) == "$uid" ]] || continue
    printf '%s\n' "$pid"
  done | sort -un
}

# session_stop_watcher RUNTIME UID PID...: stop the config error watcher processes PID...,
# their event readers, and anything else that still holds the watcher's lock.
#
# "config-errors.sh watch" reads Hyprland's event socket through a reader process (a coproc).
# A watcher started before the reader stopped inheriting the lock leaves that reader running
# when the watcher is stopped, and the reader keeps the lock. Then every new
# "config-errors.sh watch" finds the lock taken and exits at once, so the watcher does not
# come back. Stop the whole tree, then whatever still holds the lock.
session_stop_watcher() {
  local runtime=$1 uid=$2
  shift 2
  local pid lock
  local -a tree=() holders=()
  for pid in "$@"; do
    mapfile -t -O "${#tree[@]}" tree < <(session_child_pids "$pid")
  done
  (( ${#tree[@]} == 0 )) || session_stop_pids "${tree[@]}" || true
  lock=$runtime/demiarch-config-errors.$uid.lock
  [[ -e $lock ]] || return 0
  mapfile -t holders < <(session_lock_holders "$lock" "$uid")
  (( ${#holders[@]} == 0 )) || session_stop_pids "${holders[@]}" || true
  return 0
}

# session_daemon_marker RUNTIME: where a refresh records daemons it stopped for a restart
# and that did not come back, so the update prompt can ask for a log out.
session_daemon_marker() {
  printf '%s/demiarch-daemon-restart-failed' "$1"
}

# session_login_startup_hash FILE: SHA-256 of the hyprland.start handlers in a Lua config,
# or "missing". Those handlers run only when the session starts, so a change to them needs a
# new login. The rest of mode-common.lua (bindings, rules, settings) is read again on every
# Hyprland reload, including the automatic reload when the file changes.
#
# A handler is the hl.on("hyprland.start" ...) call, from that line through the line where its
# parentheses close again. Comment lines are left out, and leading and trailing blanks are
# dropped, so comment or indentation edits do not count as a startup change.
session_login_startup_hash() {
  local file=$1
  if [[ ! -f $file ]]; then printf 'missing'; return 0; fi
  awk '
    function delta(s,    i, c, d, q) {
      d = 0; q = ""
      for (i = 1; i <= length(s); i++) {
        c = substr(s, i, 1)
        if (q != "") { if (c == q) q = ""; continue }
        if (c == "\"" || c == "'"'"'") { q = c; continue }
        if (c == "(") d++
        else if (c == ")") d--
      }
      return d
    }
    {
      line = $0
      sub(/^[ \t]+/, "", line)
      sub(/[ \t]+$/, "", line)
      if (line ~ /^--/) next
      if (!grab && line ~ /hl\.on\([ \t]*"hyprland\.start"/) { grab = 1; depth = 0 }
      if (grab) {
        print line
        depth += delta(line)
        if (depth <= 0) grab = 0
      }
    }
  ' "$file" | sha256sum | awk '{ print $1 }'
}

# session_login_startup_changed_after TIME FILE: true when the hyprland.start handlers of FILE
# changed after TIME. The slice hash and the time it last changed are kept in the manifest
# under "FILE#login-startup", with the same rules as session_file_changed_at:
# - same slice hash as recorded: keep the recorded time
# - other slice hash: the startup code changed, time = the file's ctime
# - no record yet: compare with the copy in <toolbox>.previous, else with the slice hash in
#   the snapshot taken before the update. With neither, there is no earlier startup code to
#   compare with, so the slice is taken as unchanged (time 0) instead of flagging every edit.
session_login_startup_changed_after() {
  local started=$1 file=$2 home dir manifest snapshot key hash ctime rec mhash mts changed='' prev
  [[ -n $started && -e $file ]] || return 1
  home=$(session_home_of "$file")
  [[ -n $home ]] || return 1
  dir=$(session_state_dir "$home")
  manifest=$dir/session-file-changes
  snapshot=$dir/session-file-snapshot
  key="$file#login-startup"
  hash=$(session_login_startup_hash "$file")
  ctime=$(session_file_ctime "$file")
  rec=$(session_record_lookup "$key" "$manifest")
  if [[ -n $rec ]]; then
    mhash=${rec%%$'\t'*}
    mts=${rec#*$'\t'}
    if [[ $mhash == "$hash" ]]; then changed=$mts; else changed=$ctime; fi
  else
    prev=$(session_previous_copy "$file")
    if [[ -n $prev ]]; then
      if [[ $(session_login_startup_hash "$prev") == "$hash" ]]; then changed=0; else changed=$ctime; fi
    else
      rec=$(session_record_lookup "$key" "$snapshot")
      if [[ -n $rec ]]; then
        mhash=${rec%%$'\t'*}
        mts=${rec#*$'\t'}
        if [[ $mhash == "$hash" ]]; then changed=$mts; else changed=$ctime; fi
      else
        changed=0
      fi
    fi
  fi
  [[ $changed =~ ^[0-9]+(\.[0-9]+)?$ ]] || changed=0
  if [[ ! -f $manifest ]] || [[ $(session_record_lookup "$key" "$manifest") != "$hash"$'\t'"$changed" ]]; then
    session_manifest_store "$manifest" "$key" "$hash" "$changed"
    [[ ! -d $dir ]] || session_owner_fix "$home" "$dir"
  fi
  awk -v c="$changed" -v s="$started" 'BEGIN { exit !(c > s) }'
}

# session_swaync_reload_marker RUNTIME: where a live refresh records the time it reloaded
# swaync in place, so the update prompt does not ask for a logout for settings swaync already
# loaded again.
session_swaync_reload_marker() {
  printf '%s/demiarch-swaync-reloaded' "$1"
}

# session_swaync_loaded_at STARTED RUNTIME: the later of the swaync start time and the time of
# the last successful in-place reload recorded for this runtime directory.
session_swaync_loaded_at() {
  local started=$1 runtime=$2 marker reloaded=''
  marker=$(session_swaync_reload_marker "$runtime")
  [[ -f $marker ]] && reloaded=$(head -n 1 "$marker" 2>/dev/null || true)
  if [[ $reloaded =~ ^[0-9]+(\.[0-9]+)?$ ]] && awk -v r="$reloaded" -v s="$started" 'BEGIN { exit !(r > s) }'; then
    printf '%s' "$reloaded"
  else
    printf '%s' "$started"
  fi
}

# session_stale_reasons UID HOME RUNTIME HYPRLAND_PID
# Prints one line for each resident session process of UID that still runs old code:
# - a demiArch daemon whose files changed after it started (not restarted, or the restart failed)
# - a daemon a refresh stopped for a restart that did not come back (the marker file)
# - a third-party session daemon whose package was upgraded after it started
# - autostart.lua changed after Hyprland started, or the hyprland.start handlers in
#   mode-common.lua changed after it started, since the programs they start at login are only
#   started again at the next login. Other mode-common.lua edits are applied by a reload.
# - swaync settings (config.json, style.css) changed after swaync started and after the last
#   in-place reload recorded by the live refresh. swaync/colors.css is not checked: matugen
#   rewrites it on wallpaper changes and reloads swaync itself.
# Reads the marker file but leaves removing it to the caller.
session_stale_reasons() {
  local uid=$1 home=$2 runtime=$3 hypr_pid=${4:-}
  local SESSION_DAEMON_HOME=$home SESSION_DAEMON_RUNTIME=$runtime
  local name kind script arg files pid started installed marker line f loaded
  local -a stale=() running=()

  while IFS='|' read -r name kind script arg files _; do
    [[ -n $name ]] || continue
    mapfile -t stale < <(session_daemon_stale_pids "$uid" "$home" "$kind" "$script" "$arg" "$files")
    (( ${#stale[@]} )) || continue
    printf 'the %s is still running the code from before this update\n' "$name"
  done < <(session_daemon_table)

  marker=$(session_daemon_marker "$runtime")
  if [[ -f $marker ]]; then
    while IFS= read -r line; do
      [[ -n $line ]] || continue
      # Came back since, for example started by opening the menu: nothing to report.
      local back=''
      while IFS='|' read -r name kind script arg files _; do
        [[ $name == "$line" ]] || continue
        desktop_daemon_back_check "$uid" "$home" "$kind" "$script" "$arg" "$files" && back=1
      done < <(session_daemon_table)
      [[ -z $back ]] || continue
      # Still running, but stale: already reported above.
      local still=''
      while IFS='|' read -r name kind script arg files _; do
        [[ $name == "$line" ]] || continue
        [[ -z $(session_daemon_stale_pids "$uid" "$home" "$kind" "$script" "$arg" "$files") ]] || still=1
      done < <(session_daemon_table)
      [[ -z $still ]] || continue
      printf 'the %s was stopped for a restart and is not running the updated code\n' "$line"
    done < "$marker"
  fi

  # Third-party session daemons: restarted only by a new login. Reported when the package was
  # installed or upgraded after the daemon started, or when one of its config files changed
  # after it started (it keeps the settings it read at login).
  local pkg exe configs
  local -a cfg=()
  while IFS='|' read -r pkg exe configs; do
    [[ -n $pkg ]] || continue
    installed=$(session_pkg_install_time "$pkg")
    cfg=()
    for f in $configs; do [[ $f == - ]] || cfg+=("$home/.config/$f"); done
    for pid in $(session_find_procs "$uid" exe "$exe"); do
      started=$(session_proc_start "$pid")
      [[ -n $started ]] || continue
      if [[ $installed =~ ^[0-9]+$ ]] && awk -v i="$installed" -v s="$started" 'BEGIN { exit !(i >= s) }'; then
        printf '%s was updated; the running %s is still the old one\n' "$pkg" "$exe"
        break
      fi
      loaded=$started
      # swaync reloads its config and stylesheet in place (swaync-client -R -rs) during the
      # live refresh. Settings changed before that reload are already in use.
      [[ $exe != swaync ]] || loaded=$(session_swaync_loaded_at "$started" "$runtime")
      if (( ${#cfg[@]} )) && session_files_changed_after "$loaded" "${cfg[@]}"; then
        printf 'the settings of %s changed; the running %s still uses the old ones\n' "$exe" "$exe"
        break
      fi
    done
  done <<'PKGS'
hyprpolkitagent|hyprpolkitagent|-
swaync|swaync|swaync/config.json swaync/style.css
nm-applet|nm-applet|-
network-manager-applet|nm-applet|-
hypridle|hypridle|hypr/hypridle.conf
swaybg|swaybg|-
mpvpaper|mpvpaper|-
pipewire|pipewire|pipewire
wireplumber|wireplumber|wireplumber
PKGS

  if [[ -n $hypr_pid ]]; then
    started=$(session_proc_start "$hypr_pid")
    if session_files_changed_after "$started" "$home/.config/hypr/autostart.lua"; then
      printf 'autostart.lua changed; programs it starts at login keep running as they were\n'
    fi
    # mode-common.lua is read again on every Hyprland reload. Only its hyprland.start
    # handlers run at login alone, so only a change to those needs a new login.
    if session_login_startup_changed_after "$started" "$home/.config/hypr/mode-common.lua"; then
      printf 'mode-common.lua changed; programs it starts at login keep running as they were\n'
    fi
  fi
  return 0
}

# desktop_daemon_back_check: same as desktop_daemon_back, kept here so the update prompt,
# which does not load desktop.sh, can use it.
desktop_daemon_back_check() {
  local uid=$1 home=$2 kind=$3 script=$4 arg=$5 files=$6
  local -a running=() stale=()
  mapfile -t running < <(session_find_procs "$uid" "$kind" "$script" "$arg")
  (( ${#running[@]} )) || return 1
  mapfile -t stale < <(session_daemon_stale_pids "$uid" "$home" "$kind" "$script" "$arg" "$files")
  (( ${#stale[@]} == 0 ))
}

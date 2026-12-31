#!/usr/bin/env bash
# Regression tests for demiArch #382:
#   - symlink-safe user $HOME writes in core/lib/desktop.sh and core/lib/apps.sh
#     (rejecting symlink components under $HOME, chown -h, and runuser when acting as root)
#   - root re-exec trust boundary in core/tools/update (refusing non-root-owned or
#     group/world-writable toolbox paths and ancestors)
#
# Runs completely unprivileged with stubbed runuser/chown/id/stat/sudo (no real root or sudo).
set -uo pipefail

tests_directory=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$(cd "$tests_directory/.." && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

passed=0 failed=0
check() {
  local name=$1
  shift
  if "$@"; then echo "ok   $name"; passed=$(( passed + 1 ))
  else echo "FAIL $name"; failed=$(( failed + 1 )); fi
}

# Build a fresh fake home + stub bin directory for root-simulation subshells.
# Note: in a non-root bash process $EUID is readonly (!= 0), so we override user_home_root_for
# and config_user inside isolated subshells to exercise the root-for-another-account code paths.
make_home_env() {
  local case_dir=$work/case.$RANDOM$RANDOM
  mkdir -p "$case_dir"/{home,outside,stubs}
  : > "$case_dir/runuser.log"
  : > "$case_dir/chown.log"
  cat > "$case_dir/stubs/runuser" <<'EOF'
#!/usr/bin/env bash
printf 'runuser %s
' "$*" >> "$TEST_CASE_DIR/runuser.log"
while [[ $# -gt 0 ]]; do
  if [[ $1 == -- ]]; then shift; break; fi
  shift
done
exec "$@"
EOF
  cat > "$case_dir/stubs/chown" <<'EOF'
#!/usr/bin/env bash
printf 'chown %s
' "$*" >> "$TEST_CASE_DIR/chown.log"
exit 0
EOF
  cat > "$case_dir/stubs/id" <<'EOF'
#!/usr/bin/env bash
if [[ $1 == -gn ]]; then echo users; exit 0; fi
exec /usr/bin/id "$@"
EOF
  chmod +x "$case_dir/stubs/runuser" "$case_dir/stubs/chown" "$case_dir/stubs/id"
  printf '%s' "$case_dir"
}

run_as_simulated_root() {
  local case_dir=$1 script=$2
  TEST_CASE_DIR=$case_dir \
  PATH="$case_dir/stubs:$PATH" \
  DEMIARCH_ROOT=$repo \
  DEMIARCH_USER=alex \
  HOME="$case_dir/home" \
  NO_COLOR=1 \
  bash -c '
    set -euo pipefail
    source "$DEMIARCH_ROOT/lib/common.sh"
    source "$DEMIARCH_ROOT/lib/desktop.sh"
    config_user() { printf "%s" alex; }
    config_home() { printf "%s" "$HOME"; }
    user_home_root_for() { printf "%s" "$HOME"; }
    '"$script"'
  ' > "$case_dir/out" 2>&1
}

# 1. Parent directory symlink under $HOME is rejected by ensure_user_dir and desktop/apps writers.
reject_parent_symlink_in_home() {
  local c
  c=$(make_home_env)
  ln -s "$c/outside" "$c/home/.config"
  echo "sentinel" > "$c/outside/target"

  ! run_as_simulated_root "$c" 'ensure_user_dir "$HOME/.config/hypr"' || return 1
  grep -q 'refusing to follow the symlink' "$c/out" || { cat "$c/out"; return 1; }
  [[ ! -e $c/outside/hypr ]] || return 1

  ! run_as_simulated_root "$c" 'printf "pwn\n" | user_home_write "$HOME/.config/target"' || return 1
  grep -q 'refusing to follow the symlink' "$c/out" || { cat "$c/out"; return 1; }
  [[ $(< "$c/outside/target") == sentinel ]] || return 1

  ! run_as_simulated_root "$c" 'printf "pwn\n" | apps_write_once "$HOME/.config/app.conf" 644' || return 1
  grep -q 'refusing to follow the symlink' "$c/out" || { cat "$c/out"; return 1; }
  [[ ! -e $c/outside/app.conf ]] || return 1

  ! run_as_simulated_root "$c" 'desktop_write_machine' || return 1
  grep -q 'refusing to follow the symlink' "$c/out" || { cat "$c/out"; return 1; }
  [[ ! -e $c/outside/hypr/machine.lua ]] || return 1
}

# 2. Target file symlink under $HOME is rejected by desktop.sh and apps.sh writers.
reject_target_file_symlink_in_home() {
  local c
  c=$(make_home_env)
  mkdir -p "$c/home/.config/hypr" "$c/home/.config/gtk-3.0" "$c/home/.local/state/demiarch/audio"
  echo "sentinel" > "$c/outside/secret"
  ln -s "$c/outside/secret" "$c/home/.config/hypr/machine.lua"
  ln -s "$c/outside/secret" "$c/home/.config/gtk-3.0/settings.ini"
  ln -s "$c/outside/secret" "$c/home/.local/state/demiarch/audio/done"

  ! run_as_simulated_root "$c" 'printf "pwn\n" | user_home_write "$HOME/.config/hypr/machine.lua"' || return 1
  grep -q 'refusing to follow the symlink' "$c/out" || { cat "$c/out"; return 1; }
  [[ $(< "$c/outside/secret") == sentinel ]] || return 1

  ! run_as_simulated_root "$c" 'desktop_icons_gtk_file "$HOME/.config/gtk-3.0/settings.ini"' || return 1
  grep -q 'refusing to follow the symlink' "$c/out" || { cat "$c/out"; return 1; }
  [[ $(< "$c/outside/secret") == sentinel ]] || return 1

  ! run_as_simulated_root "$c" 'audio_user=alex; audio_state="$HOME/.local/state/demiarch/audio"; desktop_audio_mark done' || return 1
  grep -q 'refusing to follow the symlink' "$c/out" || { cat "$c/out"; return 1; }
  [[ $(< "$c/outside/secret") == sentinel ]] || return 1

  ! run_as_simulated_root "$c" 'printf "pwn\n" | user_home_append "$HOME/.config/hypr/machine.lua"' || return 1
  grep -q 'refusing to follow the symlink' "$c/out" || { cat "$c/out"; return 1; }
  [[ $(< "$c/outside/secret") == sentinel ]] || return 1
}

# 3. Dot-dot traversal under $HOME is rejected.
reject_dotdot_in_home() {
  local c
  c=$(make_home_env)
  ! run_as_simulated_root "$c" 'user_home_guard "$HOME/.config/../outside/file"' || return 1
  grep -q '\.\. component' "$c/out" || { cat "$c/out"; return 1; }
}

# 4. Managed symlinks (parents mode) still work when parents are real dirs, and fail on symlinked parents.
parents_mode_allows_managed_symlink_but_rejects_symlink_parent() {
  local c
  c=$(make_home_env)
  mkdir -p "$c/home/.config/hypr"
  ln -s "$repo/desktops/floating/hyprland.conf" "$c/home/.config/hypr/hyprland.conf"

  run_as_simulated_root "$c" 'managed_link "$DEMIARCH_ROOT/desktops/tiling/hyprland.conf" "$HOME/.config/hypr/hyprland.conf"' \
    || { cat "$c/out"; return 1; }
  [[ -L $c/home/.config/hypr/hyprland.conf ]] || return 1
  [[ $(readlink "$c/home/.config/hypr/hyprland.conf") == "$repo/desktops/tiling/hyprland.conf" ]] || return 1

  # Now replace parent dir with a symlink: parents mode must reject it.
  rm -rf "$c/home/.config/hypr"
  ln -s "$c/outside" "$c/home/.config/hypr"
  ! run_as_simulated_root "$c" 'user_home_guard "$HOME/.config/hypr/hyprland.conf" parents' || return 1
  grep -q 'refusing to follow the symlink' "$c/out" || { cat "$c/out"; return 1; }
}

# 5. User-home writes run through runuser when acting as root, and ensure_user_dir uses chown -h.
home_writes_use_runuser_and_chown_h() {
  local c
  c=$(make_home_env)
  mkdir -p "$c/home/.config"

  run_as_simulated_root "$c" '
    ensure_user_dir "$HOME/.config/demo"
    printf "hello\n" | apps_write_once "$HOME/.config/demo/a.conf" 644
    printf "world\n" | user_home_append "$HOME/.config/demo/a.conf"
    audio_user=alex
    audio_state="$HOME/.local/state/demiarch/audio"
    desktop_audio_mark marker1
  ' || { cat "$c/out"; return 1; }

  [[ $(< "$c/home/.config/demo/a.conf") == $'hello\nworld' ]] || return 1
  [[ -f $c/home/.local/state/demiarch/audio/marker1 ]] || return 1
  grep -q '^runuser -u alex -- env HOME=.* install -d ' "$c/runuser.log" || { cat "$c/runuser.log"; return 1; }
  grep -q '^runuser -u alex -- env HOME=.* bash -c cat > "\$1"' "$c/runuser.log" || { cat "$c/runuser.log"; return 1; }
  grep -q '^runuser -u alex -- env HOME=.* bash -c cat >> "\$1"' "$c/runuser.log" || { cat "$c/runuser.log"; return 1; }
  grep -q '^runuser -u alex -- env HOME=.* chmod 644 ' "$c/runuser.log" || { cat "$c/runuser.log"; return 1; }
  grep -q '^chown -h alex:users ' "$c/chown.log" || { cat "$c/chown.log"; return 1; }
  ! grep -qE '^chown ([^-]|-[^h])' "$c/chown.log" || { cat "$c/chown.log"; return 1; }
}

# 6. Static check: every non-root:root chown in desktop.sh and apps.sh uses -h (or -hR).
static_chown_h_in_desktop_and_apps() {
  local bad
  bad=$(grep -nE '\bchown\b' "$repo/lib/desktop.sh" "$repo/lib/apps.sh" \
    | grep -vE ':#|chown root:root|chown -R root:root|chown -h' || true)
  [[ -z $bad ]] || { printf 'chown without -h:\n%s\n' "$bad"; return 1; }
}

# 7. Non-root runs do not invoke runuser and keep user-owned symlinks working.
non_root_keeps_user_symlinks_and_skips_runuser() {
  local c
  c=$(make_home_env)
  ln -s "$c/outside" "$c/home/.config"
  TEST_CASE_DIR=$c PATH="$c/stubs:$PATH" DEMIARCH_ROOT=$repo HOME="$c/home" USER=alex NO_COLOR=1 \
    bash -c '
      set -euo pipefail
      source "$DEMIARCH_ROOT/lib/common.sh"
      source "$DEMIARCH_ROOT/lib/desktop.sh"
      printf "ok\n" | apps_write_once "$HOME/.config/user.conf" 644
    ' > "$c/out" 2>&1 || { cat "$c/out"; return 1; }
  [[ $(< "$c/outside/user.conf") == ok ]] || return 1
  [[ ! -s $c/runuser.log ]] || { cat "$c/runuser.log"; return 1; }
}

# 8. core/tools/update trust-boundary helper checks (with stubbed stat, no real root needed).
update_trust_helper_cases() {
  local c=$work/update-helper
  mkdir -p "$c/stubs" "$c/tree/opt/demiarch" "$c/tree/tmp/demiarch-root" "$c/tree/home/alex/demiArch"
  ln -s "$c/tree/opt/demiarch" "$c/tree/opt/link-good"
  ln -s "$c/tree/home/alex/demiArch" "$c/tree/opt/link-bad"

  cat > "$c/stubs/stat" <<'EOF'
#!/usr/bin/env bash
fmt=$2 path=$3
if [[ -n ${STAT_OVERRIDES:-} ]]; then
  while IFS=' ' read -r p u m; do
    [[ -n $p ]] || continue
    if [[ $path == "$p" ]]; then
      if [[ $fmt == %u ]]; then echo "$u"; exit 0; fi
      if [[ $fmt == %a ]]; then echo "$m"; exit 0; fi
    fi
  done <<< "$STAT_OVERRIDES"
fi
if [[ $fmt == %u ]]; then echo 0; exit 0; fi
if [[ $fmt == %a ]]; then echo 755; exit 0; fi
exec /usr/bin/stat "$@"
EOF
  chmod +x "$c/stubs/stat"

  local fn_file=$c/update_trust_fns.sh
  awk '/^update_chain_trusted\(\)/,/^# confirm_before_sudo:/' "$repo/tools/update" \
    | sed '$d' > "$fn_file"

  run_trust() {
    local overrides=$1 target=$2
    PATH="$c/stubs:$PATH" DEMIARCH_ROOT=$repo DEMIARCH_TOOLBOX_DIR=/usr/local/lib/demiarch \
      STAT_OVERRIDES=$overrides bash -c '
        set -euo pipefail
        source "$DEMIARCH_ROOT/lib/common.sh"
        # shellcheck disable=SC1090
        source "$1"
        update_path_trusted "$2"
      ' bash "$fn_file" "$target"
  }

  # Trusted root-owned path (all 0:755).
  run_trust "" "$c/tree/opt/demiarch" || return 1

  # Trusted root-owned symlink pointing to trusted root-owned path.
  run_trust "" "$c/tree/opt/link-good" || return 1

  # Trusted root-owned dir under sticky 1777 ancestor (like /tmp).
  run_trust "$c/tree/tmp 0 1777" "$c/tree/tmp/demiarch-root" || return 1

  # Refused: toolbox dir itself is sticky world-writable (1777).
  ! run_trust "$c/tree/tmp/demiarch-root 0 1777" "$c/tree/tmp/demiarch-root" || return 1

  # Refused: toolbox dir is non-root-owned (uid 1000).
  ! run_trust "$c/tree/home/alex/demiArch 1000 755" "$c/tree/home/alex/demiArch" || return 1

  # Refused: ancestor dir is non-root-owned (uid 1000).
  ! run_trust "$c/tree/home/alex 1000 755" "$c/tree/home/alex/demiArch" || return 1

  # Refused: toolbox dir is group-writable (775).
  ! run_trust "$c/tree/opt/demiarch 0 775" "$c/tree/opt/demiarch" || return 1

  # Refused: non-sticky ancestor dir is world-writable (777).
  ! run_trust "$c/tree/opt 0 777" "$c/tree/opt/demiarch" || return 1

  # Refused: root-owned symlink pointing to non-root-owned target.
  ! run_trust "$c/tree/home/alex/demiArch 1000 755" "$c/tree/opt/link-bad" || return 1

  # Refused: non-root-owned symlink pointing to root-owned target.
  ! run_trust "$c/tree/opt/link-good 1000 777" "$c/tree/opt/link-good" || return 1
}

# 9. End-to-end: demiarch update refuses sudo re-exec from non-root checkout, allows --dry-run,
#    and proceeds when the toolbox path is root-owned 755 (simulated via stubbed stat).
update_e2e_refuses_untrusted_and_allows_trusted() {
  local c=$work/update-e2e
  mkdir -p "$c"/{root/etc/demiarch,home,stubs,stubs-trusted}
  printf 'DEMIARCH_PROFILE=standard\nDEMIARCH_USER=alex\nDEMIARCH_REF=main\n' \
    > "$c/root/etc/demiarch/state.conf"

  cat > "$c/stubs/sudo" <<'EOF'
#!/usr/bin/env bash
echo "sudo $*" >> "$FAKE_CALLS"
if [[ $1 == -v || $1 == -n ]]; then exit 0; fi
exec "$@"
EOF
  cat > "$c/stubs/curl" <<'EOF'
#!/usr/bin/env bash
if [[ $* == *releases/latest* ]]; then printf '{"tag_name": "v9.9.9", "prerelease": false}\n'; exit 0; fi
exit 22
EOF
  chmod +x "$c/stubs/sudo" "$c/stubs/curl"

  # A. Non-root git checkout without override: must refuse and never call sudo.
  : > "$c/calls"
  local rc=0
  env -u DEMIARCH_NO_SUDO -u DEMIARCH_SUDO_SESSION -u DEMIARCH_ALLOW_UNTRUSTED_ROOT \
    PATH="$c/stubs:$PATH" HOME="$c/home" FAKE_CALLS="$c/calls" \
    DEMIARCH_DESTDIR="$c/root" DEMIARCH_TOOLBOX_DIR="$repo" NO_COLOR=1 \
    "$repo/bin/demiarch" update --no-sync --no-pacman --no-converge \
    > "$c/out" 2>&1 < /dev/null || rc=$?
  (( rc != 0 )) || { cat "$c/out"; return 1; }
  grep -q 'refusing root re-exec from untrusted toolbox' "$c/out" || { cat "$c/out"; return 1; }
  [[ ! -s $c/calls ]] || { cat "$c/calls"; return 1; }

  # B. --dry-run from the same non-root checkout still works without sudo.
  : > "$c/calls"
  env -u DEMIARCH_NO_SUDO -u DEMIARCH_SUDO_SESSION -u DEMIARCH_ALLOW_UNTRUSTED_ROOT \
    PATH="$c/stubs:$PATH" HOME="$c/home" FAKE_CALLS="$c/calls" \
    DEMIARCH_DESTDIR="$c/root" DEMIARCH_TOOLBOX_DIR="$repo" NO_COLOR=1 \
    "$repo/bin/demiarch" update --dry-run --no-sync --no-pacman --no-converge \
    > "$c/out" 2>&1 < /dev/null || { cat "$c/out"; return 1; }
  [[ ! -s $c/calls ]] || { cat "$c/calls"; return 1; }

  # C. Trusted root-owned path (simulated via stubbed stat returning uid 0, mode 755): proceeds to sudo.
  cp "$c/stubs/sudo" "$c/stubs/curl" "$c/stubs-trusted/"
  cat > "$c/stubs-trusted/stat" <<'EOF'
#!/usr/bin/env bash
if [[ $1 == -c && $2 == %u ]]; then echo 0; exit 0; fi
if [[ $1 == -c && $2 == %a ]]; then echo 755; exit 0; fi
exec /usr/bin/stat "$@"
EOF
  chmod +x "$c/stubs-trusted/stat"
  : > "$c/calls"
  env -u DEMIARCH_NO_SUDO -u DEMIARCH_SUDO_SESSION -u DEMIARCH_ALLOW_UNTRUSTED_ROOT \
    PATH="$c/stubs-trusted:$PATH" HOME="$c/home" FAKE_CALLS="$c/calls" \
    DEMIARCH_DESTDIR="$c/root" DEMIARCH_TOOLBOX_DIR="$repo" NO_COLOR=1 \
    DEMIARCH_SUDO_KEEPALIVE_SECONDS=1 \
    "$repo/bin/demiarch" update --no-sync --no-pacman --no-converge \
    > "$c/out" 2>&1 < /dev/null || { cat "$c/out"; return 1; }
  grep -q '^sudo -v$' "$c/calls" || { cat "$c/calls" "$c/out"; return 1; }
  grep -q '^sudo env DEMIARCH_SUDO_SESSION=1 ' "$c/calls" || { cat "$c/calls" "$c/out"; return 1; }
}

# Advanced installs that keep /home preserve the user's existing files and links.
advanced_kept_home_preserves_files() {
  local kept=$1 c target
  c=$(make_home_env)
  mkdir -p "$c/home/.config/hypr" "$c/source"
  printf 'same content\n' > "$c/source/same.conf"
  cp "$c/source/same.conf" "$c/home/.config/hypr/same.conf"
  target=$repo/desktops/floating/hyprland.conf
  ln -s "$target" "$c/home/.config/hypr/hyprland.conf"
  ln -s "$repo/desktops/shared/hypr/rofi-anchor.sh" "$c/home/.config/hypr/rofi-anchor.sh"
  # shellcheck disable=SC2016 # Expressions expand inside the simulated root shell.
  DEMIARCH_KEPT_HOME=$kept run_as_simulated_root "$c" '
    export DEMIARCH_BACKUP_STAMP=advanced-test
    managed_link "$TEST_CASE_DIR/source/same.conf" "$HOME/.config/hypr/same.conf"
    managed_link "$DEMIARCH_ROOT/desktops/tiling/hyprland.conf" "$HOME/.config/hypr/hyprland.conf"
    rm "$HOME/.config/hypr/same.conf"
    printf "second content\n" > "$HOME/.config/hypr/same.conf"
    managed_link "$TEST_CASE_DIR/source/same.conf" "$HOME/.config/hypr/same.conf"
    desktop_remove_retired_links
  ' || { cat "$c/out"; return 1; }
  local b=$c/home/.local/state/demiarch/backups/advanced-test/.config/hypr
  [[ $(readlink "$c/home/.config/hypr/same.conf") == "$c/source/same.conf" ]] || return 1
  if [[ $kept == 1 ]]; then
    [[ $(cat "$b/same.conf") == "same content" && $(cat "$b/same.conf.1") == "second content" ]] || return 1
    [[ $(readlink "$b/hyprland.conf") == "$target" ]] || return 1
    [[ -L $c/home/.config/hypr/rofi-anchor.sh ]] || return 1
  else
    [[ $(cat "$b/same.conf") == "second content" && ! -e $b/same.conf.1 ]] || return 1
    [[ ! -L $b/hyprland.conf && ! -L $c/home/.config/hypr/rofi-anchor.sh ]] || return 1
  fi
}

check "rejects parent directory symlink under \$HOME in desktop.sh and apps.sh" reject_parent_symlink_in_home
check "rejects target file symlink under \$HOME in desktop.sh and apps.sh" reject_target_file_symlink_in_home
check "rejects .. traversal component under \$HOME" reject_dotdot_in_home
check "parents mode allows managed symlinks at target while rejecting symlinked parents" parents_mode_allows_managed_symlink_but_rejects_symlink_parent
check "runs user-home writes via runuser and hands ownership with chown -h" home_writes_use_runuser_and_chown_h
check "every user-home chown in desktop.sh and apps.sh uses -h" static_chown_h_in_desktop_and_apps
check "non-root runs skip runuser and preserve user-owned symlinks" non_root_keeps_user_symlinks_and_skips_runuser
check "update_path_trusted enforces root ownership and non-group/world-writable chain" update_trust_helper_cases
check "demiarch update refuses sudo re-exec from untrusted checkout and allows trusted/dry-run" update_e2e_refuses_untrusted_and_allows_trusted

check "Advanced kept /home backs up existing files and links without overwriting backups" advanced_kept_home_preserves_files 1
check "normal desktop install still removes identical files, replaced managed links and retired links" advanced_kept_home_preserves_files 0

printf '\n%d passed, %d failed\n' "$passed" "$failed"
(( failed == 0 ))

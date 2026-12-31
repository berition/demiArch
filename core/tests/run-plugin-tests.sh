#!/usr/bin/env bash
# ──────────────────────────────────────────────────────────────────────────────────────────────
# Checks the Hyprland plugins: the manifest, building as the account with no root and no hyprpm,
# knowing when a plugin is stale, loading at login, and leaving hyprpm behind. No root, no network,
# no Hyprland: git talks to two local repositories, and Hyprland, hyprctl, make, pacman and
# notify-send are small stubs that write down what they were asked.
#
#   core/tests/run-plugin-tests.sh
# ──────────────────────────────────────────────────────────────────────────────────────────────
# The stubs are code kept literal on purpose.
# shellcheck disable=SC2016
set -euo pipefail

tests_directory=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$(cd "$tests_directory/.." && pwd)
script=$repo/desktops/shared/hypr/plugins.sh
real_manifest=$repo/desktops/shared/hypr/plugins.manifest
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

passed=0 failed=0
check() {
  local name=$1
  shift
  if "$@"; then echo "ok   $name"; passed=$(( passed + 1 ))
  else echo "FAIL $name"; failed=$(( failed + 1 )); fi
}

export DEMIARCH_ROOT=$repo
# shellcheck source=core/lib/common.sh
source "$repo/lib/common.sh"
# shellcheck source=core/lib/packages.sh
source "$repo/lib/packages.sh"

# ───────────────────────────────────────────────────────────────────────────────── fake world ──
# Two "GitHub" repositories. Their Makefiles carry the build as a comment that the make stub runs.
git_env=(GIT_CONFIG_GLOBAL=/dev/null GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@t GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL=t@t)
mkdir -p "$work/github/hyprland-plugins" "$work/github/hypr-dynamic-cursors"
for dir in borders-plus-plus hyprfocus hyprbars; do
  mkdir -p "$work/github/hyprland-plugins/$dir"
  printf 'all:\n# build: echo built-%s > %s.so\n' "$dir" "$dir" > "$work/github/hyprland-plugins/$dir/Makefile"
done
# hyprbars as pinned (2e03a09), so demiArch's hyprbars patch applies to it as it does to the real source.
cp "$tests_directory/fixtures/hyprbars-2e03a09/"* "$work/github/hyprland-plugins/hyprbars/"
printf 'all:\n# build: mkdir -p out && echo built-cursors > out/dynamic-cursors.so\n' > "$work/github/hypr-dynamic-cursors/Makefile"
for r in hyprland-plugins hypr-dynamic-cursors; do
  env "${git_env[@]}" git -C "$work/github/$r" init -q -b main
  env "${git_env[@]}" git -C "$work/github/$r" add -A
  env "${git_env[@]}" git -C "$work/github/$r" commit -q -m one
done
second_commit() {  # NAME: another commit in that repository; prints its id
  env "${git_env[@]}" git -C "$work/github/$1" commit -q --allow-empty -m two
  git -C "$work/github/$1" rev-parse HEAD
}
rev_plugins=$(git -C "$work/github/hyprland-plugins" rev-parse HEAD)
rev_cursors=$(git -C "$work/github/hypr-dynamic-cursors" rev-parse HEAD)

# Every https://github.com/hyprwm/ or /VirtCode/ in a manifest is read from the local repositories.
git_config=(GIT_CONFIG_COUNT=3
  GIT_CONFIG_KEY_0="url.file://$work/github/.insteadOf" GIT_CONFIG_VALUE_0=https://github.com/hyprwm/
  GIT_CONFIG_KEY_1=uploadpack.allowAnySHA1InWant GIT_CONFIG_VALUE_1=true
  GIT_CONFIG_KEY_2="url.file://$work/github/.insteadOf" GIT_CONFIG_VALUE_2=https://github.com/VirtCode/)

write_manifest() {  # FILE [PLUGINS_REV] [CURSORS_REV]
  cat > "$1" <<EOF
# test manifest
hyprland 0.57.2 11cbc6c577b84ffb1edf4df3fc5b6128c3ae6947
borders-plus-plus https://github.com/hyprwm/hyprland-plugins ${2:-$rev_plugins} borders-plus-plus borders-plus-plus/borders-plus-plus.so both 0.57.2
hyprfocus         https://github.com/hyprwm/hyprland-plugins ${2:-$rev_plugins} hyprfocus hyprfocus/hyprfocus.so both 0.57.2
hyprbars          https://github.com/hyprwm/hyprland-plugins ${2:-$rev_plugins} hyprbars hyprbars/hyprbars.so standard 0.57.2
dynamic-cursors   https://github.com/VirtCode/hypr-dynamic-cursors ${3:-$rev_cursors} . out/dynamic-cursors.so both -
EOF
}

stubs=$work/stubs
mkdir -p "$stubs"
stub() { printf '#!/usr/bin/env bash\n%s\n' "$2" > "$stubs/$1"; chmod +x "$stubs/$1"; }
stub Hyprland 'if [[ $1 == --version-json ]]; then
  printf "{\"branch\":\"main\",\"commit\":\"%s\",\"abiHash\":\"%s\"}\n" "$(cat "$FAKE/hl-commit")" "$(cat "$FAKE/hl-abi")"
fi'
stub hyprctl 'echo "hyprctl $*" >> "$FAKE/calls"
printf "XDG_RUNTIME_DIR=%s HYPRLAND_INSTANCE_SIGNATURE=%s\n" "${XDG_RUNTIME_DIR-unset}" "${HYPRLAND_INSTANCE_SIGNATURE-unset}" >> "$FAKE/hyprctl-env"
[[ -e $FAKE/hyprctl-broken ]] && exit 1
case $1 in
  version)
    abi=$(cat "$FAKE/run-abi" 2>/dev/null || cat "$FAKE/hl-abi")
    printf "{\"commit\":\"%s\",\"abiHash\":\"%s\"}\n" "$(cat "$FAKE/run-commit")" "$abi" ;;
  plugin)
    case $2 in
      list)   [[ -e $FAKE/hyprctl-list-fail ]] && exit 1; cat "$FAKE/loaded" 2>/dev/null || true ;;
      unload) [[ -e $FAKE/hyprctl-unload-fail ]] && exit 1
              grep -v "^Plugin $(basename "$3" .so) " "$FAKE/loaded" > "$FAKE/loaded.tmp" 2>/dev/null || true
              mv -f "$FAKE/loaded.tmp" "$FAKE/loaded" ;;
      load)   [[ -e $FAKE/hyprctl-load-fail ]] && exit 1
              # Like Hyprland 0.57: a plugin that fails in PLUGIN_INIT prints an error that does not
              # start with "error:", and hyprctl still exits 0. Success prints "ok".
              if [[ -e $FAKE/hyprctl-load-error ]]; then cat "$FAKE/hyprctl-load-error"; exit 0; fi
              echo "Plugin $(basename "$3" .so) by x:" >> "$FAKE/loaded"
              echo ok ;;
    esac ;;
  reload) [[ -e $FAKE/hyprctl-reload-fail ]] && exit 1 ;;
esac
exit 0'
stub make 'echo "make $*" >> "$FAKE/calls"
[[ -e $FAKE/make-broken ]] && { echo "error: nothing to do"; exit 2; }
dir=.; [[ $1 == -C ]] && { dir=$2; shift 2; }
cd "$dir" && sh -c "$(sed -n "s/^# build: //p" Makefile)"'
stub g++ 'exit 0'
stub pkg-config '[[ $1 == --exists && $2 == hyprland ]] && exit 0; exit 1'
stub pacman '[[ $1 == -Q ]] && { for p in "${@:2}"; do echo "$p $(cat "$FAKE/pkgver")"; done; }; exit 0'
stub notify-send 'echo "notify-send $*" >> "$FAKE/calls"'
stub hyprpm 'echo "hyprpm $*" >> "$FAKE/calls"; exit 1'
stub sudo 'echo "sudo $*" >> "$FAKE/calls"; exit 1'
stub doas 'echo "doas $*" >> "$FAKE/calls"; exit 1'

fresh() {  # a fake standard-desktop machine: the running Hyprland is the installed one
  FAKE=$work/m.$RANDOM$RANDOM
  mkdir -p "$FAKE/home/.config/hypr" "$FAKE/run"
  echo c0ffee > "$FAKE/hl-commit"; echo c0ffee > "$FAKE/run-commit"; echo abiA > "$FAKE/hl-abi"; echo 0.57.2-4 > "$FAKE/pkgver"
  : > "$FAKE/calls"
  write_manifest "$FAKE/plugins.manifest"
  ln -sfn "$repo/desktops/floating/mode.lua" "$FAKE/home/.config/hypr/mode.lua"
  export FAKE
}
# plug ARGS...: plugins.sh on the fake machine (isolated from host Hyprland); output in $FAKE/out
plug() {
  local rc=0
  env -u HYPRLAND_INSTANCE_SIGNATURE -u DEMIARCH_DRY_RUN -u DEMIARCH_DESTDIR \
    PATH="$stubs:$PATH" HOME="$FAKE/home" FAKE="$FAKE" XDG_RUNTIME_DIR="$FAKE/run" \
    DEMIARCH_PLUGINS_MANIFEST="$FAKE/plugins.manifest" \
    "${git_env[@]}" "${git_config[@]}" "$script" "$@" > "$FAKE/out" 2>&1 < /dev/null || rc=$?
  return "$rc"
}
# plug_env VAR=VAL ... -- ARGS...: plugins.sh with extra/overridden env vars
plug_env() {
  local -a extra=()
  while (( $# )) && [[ $1 != -- ]]; do extra+=("$1"); shift; done
  [[ ${1:-} == -- ]] && shift
  local rc=0
  env -u XDG_RUNTIME_DIR -u HYPRLAND_INSTANCE_SIGNATURE -u DEMIARCH_DRY_RUN -u DEMIARCH_DESTDIR \
    PATH="$stubs:$PATH" HOME="$FAKE/home" FAKE="$FAKE" \
    DEMIARCH_PLUGINS_MANIFEST="$FAKE/plugins.manifest" \
    "${git_env[@]}" "${git_config[@]}" "${extra[@]}" "$script" "$@" > "$FAKE/out" 2>&1 < /dev/null || rc=$?
  return "$rc"
}
data() { echo "$FAKE/home/.local/share/demiarch/plugins"; }
called() { grep -qE -- "$1" "$FAKE/calls"; }
makes() { grep -c '^make' "$FAKE/calls" || true; }
nothing_privileged() { ! grep -qE '^(sudo|doas|hyprpm|pkexec|run0)' "$FAKE/calls"; }

# ──────────────────────────────────────────────────────────────────────────────────── checks ──
manifest_is_valid() {
  "$script" check >/dev/null || return 1
  # Pinned to full commits, one line per plugin, with the Hyprland it was tested with.
  local n
  for n in borders-plus-plus hyprfocus hyprbars dynamic-cursors; do
    grep -Eq "^$n +https://github.com/[A-Za-z0-9._-]+/[A-Za-z0-9._-]+ [0-9a-f]{40} " "$real_manifest" || return 1
  done
  grep -Eq '^demiarch-cursor +local +local +plugins/demiarch-cursor +out/demiarch-cursor\.so +both ' "$real_manifest" || return 1
  [[ -f $repo/desktops/shared/hypr/plugins/demiarch-cursor/Makefile ]] || return 1
  grep -Eq '^demiarch-minimize +local +local +plugins/demiarch-minimize +out/demiarch-minimize\.so +both ' "$real_manifest" || return 1
  [[ -f $repo/desktops/shared/hypr/plugins/demiarch-minimize/Makefile ]] || return 1
  grep -Eq '^hyprland [0-9.]+ [0-9a-f]{40}$' "$real_manifest"
}
manifest_rejects_loose_revisions() {
  fresh
  local bad
  for bad in main v1.2.3 abc123 "$rev_plugins;rm"; do
    write_manifest "$FAKE/plugins.manifest" "$bad"
    ! plug check || return 1
  done
  printf 'hyprland 0.57.2 %s\nx https://example.com/a/b %s . x.so both -\n' "$rev_plugins" "$rev_plugins" > "$FAKE/plugins.manifest"
  ! plug check || return 1
  printf 'hyprland 0.57.2 %s\nx https://github.com/a/b %s ../up x.so both -\n' "$rev_plugins" "$rev_plugins" > "$FAKE/plugins.manifest"
  ! plug check
}
build_as_user_without_privilege() {
  fresh
  plug build standard || { cat "$FAKE/out"; return 1; }
  local n
  for n in borders-plus-plus hyprfocus hyprbars dynamic-cursors; do
    [[ -f $(data)/$n.so && -f $(data)/$n.stamp ]] || { cat "$FAKE/out"; return 1; }
  done
  grep -q '^rev=' "$(data)/hyprbars.stamp" && grep -q '^hyprland=c0ffee' "$(data)/hyprbars.stamp" \
    && grep -q '^abi=abiA' "$(data)/hyprbars.stamp" && grep -q 'hyprland=0.57.2-4' "$(data)/hyprbars.stamp" || return 1
  [[ $(cat "$(data)/dynamic-cursors.so") == built-* ]] || return 1
  nothing_privileged
}
tiling_has_no_title_bars() {
  fresh; ln -sfn "$repo/desktops/tiling/mode.lua" "$FAKE/home/.config/hypr/mode.lua"
  plug build || { cat "$FAKE/out"; return 1; }
  [[ -f $(data)/hyprfocus.so && ! -e $(data)/hyprbars.so ]]
}
second_build_changes_nothing() {
  fresh; plug build standard || return 1
  local before; before=$(makes)
  plug build standard || return 1
  [[ $(makes) == "$before" ]] && grep -q 'up to date' "$FAKE/out"
}
hyprland_update_rebuilds() {
  fresh; plug build standard || return 1
  local before; before=$(makes)
  echo deadbeef > "$FAKE/hl-commit"           # a new Hyprland commit
  plug build standard || return 1
  [[ $(makes) == $(( before + 4 )) ]] || return 1
  grep -q 'hyprland=deadbeef' "$(data)/hyprbars.stamp" || return 1
  before=$(makes); echo abiB > "$FAKE/hl-abi" # same commit, new ABI
  plug build standard || return 1
  [[ $(makes) == $(( before + 4 )) ]] || return 1
  before=$(makes); echo 0.57.2-5 > "$FAKE/pkgver" # a header package changed
  plug build standard || return 1
  [[ $(makes) == $(( before + 4 )) ]]
}
manifest_change_rebuilds_only_that_plugin() {
  fresh; plug build standard || return 1
  local before new; before=$(makes)
  new=$(second_commit hypr-dynamic-cursors)
  write_manifest "$FAKE/plugins.manifest" "$rev_plugins" "$new"
  plug build standard || return 1
  [[ $(makes) == $(( before + 1 )) ]] && grep -q "^rev=$new" "$(data)/dynamic-cursors.stamp"
}
exact_commit_is_built() {
  fresh
  local newer; newer=$(second_commit hyprland-plugins)   # the repository moved on; the manifest says the old commit
  plug build standard || return 1
  grep -q "^rev=$rev_plugins" "$(data)/hyprbars.stamp" && ! grep -q "$newer" "$(data)/hyprbars.stamp"
}
one_failure_does_not_stop_the_rest() {
  fresh
  write_manifest "$FAKE/plugins.manifest" "$rev_plugins" 0123456789012345678901234567890123456789
  ! plug build standard || return 1
  [[ -f $(data)/hyprbars.so && ! -e $(data)/dynamic-cursors.so ]] && grep -q 'dynamic-cursors: FAILED' "$FAKE/out" \
    && grep -q '1 failed' "$FAKE/out"
}
failed_build_keeps_the_old_plugin() {
  fresh; plug build standard || return 1
  echo deadbeef > "$FAKE/hl-commit"; touch "$FAKE/make-broken"
  ! plug build standard || return 1
  # The old .so is still there, its stamp still says it is for the old Hyprland (so login skips it).
  [[ -f $(data)/hyprbars.so ]] && grep -q 'hyprland=c0ffee' "$(data)/hyprbars.stamp" && grep -q 'FAILED' "$FAKE/out"
}
skip_file_turns_it_off() {
  fresh; mkdir -p "$FAKE/home/.local/state/demiarch"; : > "$FAKE/home/.local/state/demiarch/plugins-skip"
  plug build standard && plug login || return 1
  [[ ! -e $(data) ]] && ! called 'plugin load'
}
login_loads_matching_plugins() {
  fresh; plug build standard || return 1
  : > "$FAKE/calls"
  plug login || return 1
  [[ $(grep -c '^hyprctl plugin load' "$FAKE/calls") == 4 ]] && called "plugin load $(data)/hyprbars.so" \
    && called '^hyprctl reload' && ! called notify-send && nothing_privileged
}
login_skips_stale_plugins_and_tells() {
  fresh; plug build standard || return 1
  echo cafe > "$FAKE/run-commit"      # the running Hyprland is not the one the plugins were built for
  : > "$FAKE/calls"
  plug login || return 1
  ! called 'plugin load' && called 'notify-send' && called 'demiarch update'
}
login_skips_a_plugin_the_manifest_moved_past() {
  fresh; plug build standard || return 1
  local new; new=$(second_commit hyprland-plugins)
  write_manifest "$FAKE/plugins.manifest" "$new" "$rev_cursors"
  : > "$FAKE/calls"
  plug login || return 1
  [[ $(grep -c '^hyprctl plugin load' "$FAKE/calls") == 1 ]] && called "plugin load $(data)/dynamic-cursors.so" && called 'notify-send'
}
login_with_nothing_built_only_notifies() {
  fresh
  plug login || return 1
  ! called '^make' && ! called 'plugin load' && called 'notify-send' && [[ ! -e $(data) ]]
}
login_never_fails() {
  fresh; plug build standard || return 1
  touch "$FAKE/hyprctl-broken"
  plug login || return 1
  rm "$FAKE/hyprctl-broken"; echo "this is not a manifest" > "$FAKE/plugins.manifest"
  plug login
}
login_skips_what_is_loaded_already() {
  fresh; plug build standard || return 1
  printf 'Plugin hyprbars by Vaxry:\n' > "$FAKE/loaded"
  : > "$FAKE/calls"
  plug login || return 1
  [[ $(grep -c '^hyprctl plugin load' "$FAKE/calls") == 3 ]] && ! called "plugin load .*hyprbars.so"
}
verify_builds_everything_and_installs_nothing() {
  fresh; echo 11cbc6c577b84ffb1edf4df3fc5b6128c3ae6947 > "$FAKE/hl-commit"
  plug verify || { cat "$FAKE/out"; return 1; }
  [[ $(grep -c '^ok ' "$FAKE/out") == 4 && ! -e $(data) ]]
}
verify_fails_on_a_broken_plugin_or_other_hyprland() {
  fresh; echo 11cbc6c577b84ffb1edf4df3fc5b6128c3ae6947 > "$FAKE/hl-commit"; touch "$FAKE/make-broken"
  ! plug verify || return 1
  grep -q '^FAIL ' "$FAKE/out" || return 1
  rm "$FAKE/make-broken"; echo deadbeef > "$FAKE/hl-commit"
  ! plug verify && grep -q 'not the one the manifest was written for' "$FAKE/out"
}
no_hyprpm_or_sudo_in_the_plugin_path() {
  local re='(^|[^-_a-z])(hyprpm|sudo|doas|pkexec|run0)([^-_a-z]|$)|/var/cache/hyprpm'
  # plugins.sh: not once outside comments.
  ! grep -vE '^[[:space:]]*#' "$script" | grep -E "$re" || return 1
  # converge's step: only the clean-up function (which names hyprpm to remove its cache) may.
  ! sed -n '/^desktop_plugins_setup()/,/^}/p' "$repo/lib/desktop.sh" | grep -vE '^[[:space:]]*#' | grep -vE 'desktop_plugins_leave_hyprpm' | grep -E "$re" || return 1
  [[ $(module_get hyprland-plugins repo) == *base-devel* && $(module_get hyprland-plugins repo) != *hyprpm* ]]
}

# ─────────────────────────────────────────────────────────────────── leaving hyprpm behind ──
migration_removes_the_old_cache() {
  fresh
  local cache=$FAKE/hyprpm/alex home=$FAKE/home
  mkdir -p "$cache/hyprland-plugins" "$cache/dynamic-cursors" "$cache/headersRoot" "$home/.local/state/demiarch"
  : > "$cache/state.toml"; : > "$home/.local/state/demiarch/plugins-built"
  DEMIARCH_HYPRPM_CACHE=$FAKE/hyprpm desktop_plugins_leave_hyprpm alex "$home" > "$FAKE/out" 2>&1 || return 1
  [[ ! -e $cache && ! -e $home/.local/state/demiarch/plugins-built ]]
}
migration_keeps_other_repositories() {
  fresh
  local cache=$FAKE/hyprpm/alex home=$FAKE/home
  mkdir -p "$cache/hyprland-plugins" "$cache/hyprexpo-extra" "$cache/headersRoot"
  DEMIARCH_HYPRPM_CACHE=$FAKE/hyprpm desktop_plugins_leave_hyprpm alex "$home" > "$FAKE/out" 2>&1 || return 1
  [[ -d $cache/hyprexpo-extra ]] && grep -q 'hyprexpo-extra' "$FAKE/out" && grep -q 'hyprpm disable' "$FAKE/out"
}
migration_ignores_a_link_and_a_missing_cache() {
  fresh
  mkdir -p "$FAKE/hyprpm" "$FAKE/elsewhere/hyprland-plugins"
  ln -s "$FAKE/elsewhere" "$FAKE/hyprpm/alex"
  DEMIARCH_HYPRPM_CACHE=$FAKE/hyprpm desktop_plugins_leave_hyprpm alex "$FAKE/home" > "$FAKE/out" 2>&1 || return 1
  [[ -d $FAKE/elsewhere/hyprland-plugins ]] || return 1
  DEMIARCH_HYPRPM_CACHE=$FAKE/nothing desktop_plugins_leave_hyprpm alex "$FAKE/home" > "$FAKE/out" 2>&1
}
setup_builds_as_the_account_not_through_sudo() {
  # desktop_plugins_setup as an ordinary user: it runs plugins.sh build, nothing else.
  fresh
  local rc=0
  env PATH="$stubs:$PATH" HOME="$FAKE/home" FAKE="$FAKE" DEMIARCH_PLUGINS_MANIFEST="$FAKE/plugins.manifest" \
    DEMIARCH_ROOT="$repo" DEMIARCH_PROFILE=standard "${git_env[@]}" "${git_config[@]}" \
    bash -c 'source "$DEMIARCH_ROOT/lib/common.sh"; source "$DEMIARCH_ROOT/lib/packages.sh"; desktop_plugins_setup' \
    > "$FAKE/out" 2>&1 || rc=$?
  if (( rc == 0 )) && [[ -f $(data)/hyprbars.so ]] && nothing_privileged; then return 0; fi
  cat "$FAKE/out"; return 1
}

check "the manifest pins each plugin to a full commit and passes plugins.sh check" manifest_is_valid
check "the manifest refuses branches, tags, short or odd revisions and other hosts" manifest_rejects_loose_revisions
check "nothing in the plugin path runs hyprpm, sudo or doas, and the module needs no hyprpm" no_hyprpm_or_sudo_in_the_plugin_path
check "build: all four plugins are built as the user with no sudo, doas or hyprpm" build_as_user_without_privilege
check "build: the tiling desktop gets no title bars" tiling_has_no_title_bars
build_standard_means_floating() {
  fresh
  plug build standard || { cat "$FAKE/out"; return 1; }
  grep -q 'for the floating desktop' "$FAKE/out" || { cat "$FAKE/out"; return 1; }
  # The test manifest still lists hyprbars for the old desktop name standard.
  [[ -f $(data)/hyprbars.so ]]
}
check "build standard still means the floating desktop, including a manifest entry named standard" build_standard_means_floating
check "build: the manifest's exact commit is built, not the repository's newest" exact_commit_is_built
check "build: a second run changes nothing" second_build_changes_nothing
check "build: a new Hyprland commit, a new ABI or new header packages rebuild everything" hyprland_update_rebuilds
check "build: a manifest change rebuilds only that plugin" manifest_change_rebuilds_only_that_plugin
check "build: one plugin failing does not stop the others" one_failure_does_not_stop_the_rest
check "build: a failed rebuild keeps the old plugin, still marked stale" failed_build_keeps_the_old_plugin
check "the skip file turns building and loading off" skip_file_turns_it_off
check "login: loads the plugins that match the running Hyprland, then reloads the config" login_loads_matching_plugins
check "login: a plugin built for another Hyprland is skipped and a notification says why" login_skips_stale_plugins_and_tells
check "login: a plugin the manifest has moved past is skipped, the others load" login_skips_a_plugin_the_manifest_moved_past
check "login: plugins already loaded are not loaded again" login_skips_what_is_loaded_already
check "login: with nothing built it only notifies and never builds" login_with_nothing_built_only_notifies
check "login: never fails, even with a broken hyprctl or manifest" login_never_fails
check "verify: builds every plugin into a scratch folder and installs nothing" verify_builds_everything_and_installs_nothing
check "verify: fails on a broken build or a different Hyprland than the manifest's" verify_fails_on_a_broken_plugin_or_other_hyprland
check "converge's plugin step runs plugins.sh build as the account and nothing privileged" setup_builds_as_the_account_not_through_sudo
check "leaving hyprpm: its cache is removed when it holds only demiArch's two repositories" migration_removes_the_old_cache
check "leaving hyprpm: other repositories stay, with a warning to disable them" migration_keeps_other_repositories
check "leaving hyprpm: a linked or missing cache is left alone" migration_ignores_a_link_and_a_missing_cache

# #119: demiArch's hyprbars patch (hide_on_csd) is applied to the pinned source before the build,
# also when the cached source was already patched by an earlier build, and is in the stamp.
src_hyprbars() { echo "$FAKE/home/.cache/demiarch/plugins/src/hyprbars"; }
patched_build_applies_the_hyprbars_patch() {
  fresh; plug build standard || { cat "$FAKE/out"; return 1; }
  grep -q 'hideOnCsd' "$(src_hyprbars)/hyprbars/main.cpp" || return 1
  grep -q '^patch=hyprbars-hide-on-csd.patch [0-9a-f]\{64\}$' "$(data)/hyprbars.stamp" || return 1
  ! grep -q '^patch=' "$(data)/hyprfocus.stamp" || return 1
  # A second build from the cached, already patched source patches it once, not twice.
  rm -f "$(data)/hyprbars.stamp"
  plug build standard || { cat "$FAKE/out"; return 1; }
  [[ $(grep -c 'bool CHyprBar::isHidden()' "$(src_hyprbars)/hyprbars/barDeco.cpp") == 1 ]]
}
patched_build_is_up_to_date_afterwards() {
  fresh; plug build standard || return 1
  plug build standard || return 1
  grep -q 'hyprbars: up to date' "$FAKE/out"
}
stamp_without_the_patch_rebuilds_hyprbars() {  # an install built before the patch existed
  fresh; plug build standard || return 1
  sed -i '/^patch=/d' "$(data)/hyprbars.stamp"
  plug list > /dev/null 2>&1
  plug build standard || { cat "$FAKE/out"; return 1; }
  grep -q 'hyprbars: building' "$FAKE/out" && grep -q 'hyprfocus: up to date' "$FAKE/out" \
    && grep -q '^patch=hyprbars-hide-on-csd.patch ' "$(data)/hyprbars.stamp"
}
patched_build_applies_the_hyprbars_decorations_patch() {
  fresh; plug build standard || { cat "$FAKE/out"; return 1; }
  grep -q '^patch=hyprbars-report-decorations.patch [0-9a-f]\{64\}$' "$(data)/hyprbars.stamp" || return 1
  ! grep -q '^patch=' "$(data)/hyprfocus.stamp" || return 1
  # An install built before this patch existed rebuilds hyprbars from the cached source.
  sed -i '/^patch=hyprbars-report-decorations.patch /d' "$(data)/hyprbars.stamp"
  plug build standard || { cat "$FAKE/out"; return 1; }
  grep -q 'hyprbars: building' "$FAKE/out" && grep -q 'hyprfocus: up to date' "$FAKE/out" || return 1
  grep -q '^patch=hyprbars-report-decorations.patch [0-9a-f]\{64\}$' "$(data)/hyprbars.stamp" || return 1
  [[ $(grep -c 'name = "hyprbars-decorations"' "$(src_hyprbars)/hyprbars/main.cpp") == 1 ]]
}
check "build: hyprbars reports window decorations, and an older build is rebuilt (#315)" patched_build_applies_the_hyprbars_decorations_patch
check "build: demiArch's hyprbars patch is applied, once, to the pinned source (#119)" patched_build_applies_the_hyprbars_patch
check "build: a patched hyprbars is up to date on the next build" patched_build_is_up_to_date_afterwards
check "build: a hyprbars built before the patch is rebuilt, the others are not (#119)" stamp_without_the_patch_rebuilds_hyprbars

# #185: reloading rebuilt plugins in a matching running Hyprland session.
reload_rebuilt_in_running_session() {
  fresh; plug build standard || return 1
  # hyprbars and hyprfocus are loaded; borders-plus-plus and dynamic-cursors are not.
  printf 'Plugin hyprbars by Vaxry:\nPlugin hyprfocus by Vaxry:\n' > "$FAKE/loaded"
  # Rebuild hyprbars (loaded) and dynamic-cursors (not loaded); leave hyprfocus up to date.
  sed -i '/^patch=/d' "$(data)/hyprbars.stamp"
  local new; new=$(second_commit hypr-dynamic-cursors)
  write_manifest "$FAKE/plugins.manifest" "$rev_plugins" "$new"
  : > "$FAKE/calls"
  plug_env XDG_RUNTIME_DIR="$FAKE/run" HYPRLAND_INSTANCE_SIGNATURE=sig-live -- build standard || { cat "$FAKE/out"; return 1; }
  local u_line l_line
  u_line=$(grep -n "^hyprctl plugin unload $(data)/hyprbars.so$" "$FAKE/calls" | head -n1 | cut -d: -f1)
  l_line=$(grep -n "^hyprctl plugin load $(data)/hyprbars.so$" "$FAKE/calls" | head -n1 | cut -d: -f1)
  [[ -n $u_line && -n $l_line && $u_line -lt $l_line ]] || { cat "$FAKE/calls"; return 1; }
  called '^hyprctl reload$' || { cat "$FAKE/calls"; return 1; }
  { ! called 'hyprfocus\.so' && ! called 'dynamic-cursors\.so'; } || { cat "$FAKE/calls"; return 1; }
  grep -q '^Plugin hyprbars ' "$FAKE/loaded" || return 1
  grep -q 'reloaded in running Hyprland: hyprbars' "$FAKE/out"
}
reload_discovers_session_from_run_user() {
  fresh; plug build standard || return 1
  local uid; uid=$(id -u)
  mkdir -p "$FAKE/run-root/$uid/hypr/sig-old" "$FAKE/run-root/$uid/hypr/sig-new"
  touch -d '1 hour ago' "$FAKE/run-root/$uid/hypr/sig-old"
  printf 'Plugin hyprbars by Vaxry:\n' > "$FAKE/loaded"
  sed -i '/^patch=/d' "$(data)/hyprbars.stamp"
  : > "$FAKE/calls"; : > "$FAKE/hyprctl-env"
  # Simulate demiarch update / runuser: XDG_RUNTIME_DIR and HYPRLAND_INSTANCE_SIGNATURE unset.
  plug_env DEMIARCH_RUN_USER_ROOT="$FAKE/run-root" -- build standard || { cat "$FAKE/out"; return 1; }
  called "^hyprctl plugin unload $(data)/hyprbars.so$" || { cat "$FAKE/calls"; return 1; }
  called "^hyprctl plugin load $(data)/hyprbars.so$" || { cat "$FAKE/calls"; return 1; }
  called '^hyprctl reload$' || { cat "$FAKE/calls"; return 1; }
  grep -q "XDG_RUNTIME_DIR=$FAKE/run-root/$uid HYPRLAND_INSTANCE_SIGNATURE=sig-new" "$FAKE/hyprctl-env"
}
reload_skipped_without_running_session() {
  fresh; plug build standard || return 1
  printf 'Plugin hyprbars by Vaxry:\n' > "$FAKE/loaded"
  sed -i '/^patch=/d' "$(data)/hyprbars.stamp"
  : > "$FAKE/calls"
  plug build standard || { cat "$FAKE/out"; return 1; }
  ! called '^hyprctl '
}
reload_skipped_on_different_commit_or_abi() {
  fresh; plug build standard || return 1
  printf 'Plugin hyprbars by Vaxry:\n' > "$FAKE/loaded"
  # Different commit (Hyprland package upgraded before logout).
  echo deadbeef > "$FAKE/hl-commit"
  : > "$FAKE/calls"
  plug_env XDG_RUNTIME_DIR="$FAKE/run" HYPRLAND_INSTANCE_SIGNATURE=sig-live -- build standard || { cat "$FAKE/out"; return 1; }
  { ! called 'plugin unload' && ! called 'plugin load' && ! called '^hyprctl reload$'; } || { cat "$FAKE/calls"; return 1; }
  grep -q 'skipping live reload' "$FAKE/out" || { cat "$FAKE/out"; return 1; }
  # Same commit, different ABI hash.
  echo deadbeef > "$FAKE/run-commit"
  echo abiB > "$FAKE/hl-abi"
  echo abiA > "$FAKE/run-abi"
  : > "$FAKE/calls"
  plug_env XDG_RUNTIME_DIR="$FAKE/run" HYPRLAND_INSTANCE_SIGNATURE=sig-live -- build standard || { cat "$FAKE/out"; return 1; }
  { ! called 'plugin unload' && ! called 'plugin load' && ! called '^hyprctl reload$'; } || { cat "$FAKE/calls"; return 1; }
  grep -q 'skipping live reload' "$FAKE/out"
}
reload_skipped_when_already_up_to_date() {
  fresh; plug build standard || return 1
  printf 'Plugin hyprbars by Vaxry:\n' > "$FAKE/loaded"
  : > "$FAKE/calls"
  plug_env XDG_RUNTIME_DIR="$FAKE/run" HYPRLAND_INSTANCE_SIGNATURE=sig-live -- build standard || { cat "$FAKE/out"; return 1; }
  ! called '^hyprctl '
}
reload_skipped_on_dry_run_or_destdir() {
  fresh; plug build standard || return 1
  printf 'Plugin hyprbars by Vaxry:\n' > "$FAKE/loaded"
  sed -i '/^patch=/d' "$(data)/hyprbars.stamp"
  : > "$FAKE/calls"
  plug_env XDG_RUNTIME_DIR="$FAKE/run" HYPRLAND_INSTANCE_SIGNATURE=sig-live DEMIARCH_DESTDIR="$FAKE/staged" -- build standard || return 1
  ! called '^hyprctl ' || { cat "$FAKE/calls"; return 1; }
  sed -i '/^patch=/d' "$(data)/hyprbars.stamp"
  : > "$FAKE/calls"
  plug_env XDG_RUNTIME_DIR="$FAKE/run" HYPRLAND_INSTANCE_SIGNATURE=sig-live DEMIARCH_DRY_RUN=1 -- build standard || return 1
  ! called '^hyprctl '
}
reload_failure_does_not_fail_build() {
  fresh; plug build standard || return 1
  printf 'Plugin hyprbars by Vaxry:\n' > "$FAKE/loaded"
  # Broken hyprctl
  sed -i '/^patch=/d' "$(data)/hyprbars.stamp"
  touch "$FAKE/hyprctl-broken"
  plug_env XDG_RUNTIME_DIR="$FAKE/run" HYPRLAND_INSTANCE_SIGNATURE=sig-live -- build standard || { cat "$FAKE/out"; return 1; }
  rm -f "$FAKE/hyprctl-broken"
  # Failing plugin list
  sed -i '/^patch=/d' "$(data)/hyprbars.stamp"
  touch "$FAKE/hyprctl-list-fail"
  plug_env XDG_RUNTIME_DIR="$FAKE/run" HYPRLAND_INSTANCE_SIGNATURE=sig-live -- build standard || { cat "$FAKE/out"; return 1; }
  grep -q 'could not query running Hyprland plugins' "$FAKE/out" || { cat "$FAKE/out"; return 1; }
  rm -f "$FAKE/hyprctl-list-fail"
  # Failing plugin unload (must not attempt load after failed unload)
  sed -i '/^patch=/d' "$(data)/hyprbars.stamp"
  touch "$FAKE/hyprctl-unload-fail"; : > "$FAKE/calls"
  plug_env XDG_RUNTIME_DIR="$FAKE/run" HYPRLAND_INSTANCE_SIGNATURE=sig-live -- build standard || { cat "$FAKE/out"; return 1; }
  { ! called 'plugin load' && grep -q 'could not reload hyprbars' "$FAKE/out"; } || { cat "$FAKE/out"; return 1; }
  rm -f "$FAKE/hyprctl-unload-fail"
  # Failing plugin load
  sed -i '/^patch=/d' "$(data)/hyprbars.stamp"
  printf 'Plugin hyprbars by Vaxry:\n' > "$FAKE/loaded"
  touch "$FAKE/hyprctl-load-fail"
  plug_env XDG_RUNTIME_DIR="$FAKE/run" HYPRLAND_INSTANCE_SIGNATURE=sig-live -- build standard || { cat "$FAKE/out"; return 1; }
  grep -q 'could not reload hyprbars' "$FAKE/out" || { cat "$FAKE/out"; return 1; }
  rm -f "$FAKE/hyprctl-load-fail"
  # Failing hyprctl reload
  sed -i '/^patch=/d' "$(data)/hyprbars.stamp"
  printf 'Plugin hyprbars by Vaxry:\n' > "$FAKE/loaded"
  touch "$FAKE/hyprctl-reload-fail"
  plug_env XDG_RUNTIME_DIR="$FAKE/run" HYPRLAND_INSTANCE_SIGNATURE=sig-live -- build standard || { cat "$FAKE/out"; return 1; }
  grep -q 'hyprctl reload failed' "$FAKE/out"
}
check "build: reloads rebuilt loaded plugins in a matching running Hyprland session (#185)" reload_rebuilt_in_running_session
check "build: discovers running Hyprland session from /run/user when env is stripped (#185)" reload_discovers_session_from_run_user
check "build: skips live reload when no Hyprland session is running (#185)" reload_skipped_without_running_session
check "build: skips live reload when running Hyprland has a different commit or ABI (#185)" reload_skipped_on_different_commit_or_abi
check "build: skips live reload when nothing was rebuilt (#185)" reload_skipped_when_already_up_to_date
check "build: skips live reload on DEMIARCH_DRY_RUN or DEMIARCH_DESTDIR (#185)" reload_skipped_on_dry_run_or_destdir
check "build: hyprctl failure during live reload never fails the build (#185)" reload_failure_does_not_fail_build


local_plugin_build_stamp_and_rebuild() {
  fresh
  mkdir -p "$FAKE/local/plugins/demo-cursor/src"
  printf 'all:\n# build: mkdir -p out && echo built-demo-v1 > out/demo-cursor.so\n' > "$FAKE/local/plugins/demo-cursor/Makefile"
  printf '// v1\n' > "$FAKE/local/plugins/demo-cursor/src/main.cpp"
  cat > "$FAKE/plugins.manifest" <<EOF
hyprland 0.57.2 11cbc6c577b84ffb1edf4df3fc5b6128c3ae6947
demo-cursor local local plugins/demo-cursor out/demo-cursor.so both -
EOF
  plug_env DEMIARCH_PLUGINS_LOCAL_ROOT="$FAKE/local" -- check || { cat "$FAKE/out"; return 1; }
  plug_env DEMIARCH_PLUGINS_LOCAL_ROOT="$FAKE/local" -- build floating || { cat "$FAKE/out"; return 1; }
  [[ -f $(data)/demo-cursor.so && -f $(data)/demo-cursor.stamp ]] || { cat "$FAKE/out"; return 1; }
  [[ $(makes) -eq 1 ]] || return 1
  # Second build with unchanged sources is a no-op
  : > "$FAKE/calls"
  plug_env DEMIARCH_PLUGINS_LOCAL_ROOT="$FAKE/local" -- build floating || return 1
  [[ $(makes) -eq 0 ]] || { cat "$FAKE/out"; return 1; }
  # Login loads the matching local plugin
  : > "$FAKE/calls"
  plug_env DEMIARCH_PLUGINS_LOCAL_ROOT="$FAKE/local" -- login || return 1
  called "plugin load $(data)/demo-cursor\.so" || { cat "$FAKE/calls"; return 1; }
  # Editing a source file invalidates the stamp: login skips it and build rebuilds it
  printf '// v2\n' > "$FAKE/local/plugins/demo-cursor/src/main.cpp"
  : > "$FAKE/calls"; : > "$FAKE/loaded"
  plug_env DEMIARCH_PLUGINS_LOCAL_ROOT="$FAKE/local" -- login || return 1
  ! called "plugin load $(data)/demo-cursor\.so" || return 1
  : > "$FAKE/calls"
  plug_env DEMIARCH_PLUGINS_LOCAL_ROOT="$FAKE/local" -- build floating || return 1
  [[ $(makes) -eq 1 ]] || { cat "$FAKE/out"; return 1; }
}
check "local plugin: builds, stamps by source hash, loads at login, and rebuilds on change (#302)" local_plugin_build_stamp_and_rebuild

# #484: hyprctl plugin load exits 0 even when the plugin fails in PLUGIN_INIT, so only "ok" counts.
login_log() { echo "$FAKE/home/.local/state/demiarch/plugins-login.log"; }
load_error_text='Plugin /x/demiarch-cursor.so could not be loaded: plugin crashed/threw in main: failed to hook CCursorManager::setCursorFromName'

login_counts_ok_loads_as_loaded() {
  fresh; plug build standard || return 1
  : > "$FAKE/calls"; : > "$FAKE/loaded"
  plug login || return 1
  [[ $(grep -c '^Plugin ' "$FAKE/loaded") == 4 ]] || { cat "$FAKE/loaded"; return 1; }
  called '^hyprctl reload' || { cat "$FAKE/calls"; return 1; }
  ! called notify-send || { cat "$FAKE/calls"; return 1; }
  ! grep -q 'failed to load' "$(login_log)" 2>/dev/null
}

login_detects_exit0_load_error() {
  fresh; plug build standard || return 1
  : > "$FAKE/calls"; : > "$FAKE/loaded"
  printf '%s\n' "$load_error_text" > "$FAKE/hyprctl-load-error"
  plug login || return 1
  [[ $(grep -c '^hyprctl plugin load' "$FAKE/calls") == 4 ]] || { cat "$FAKE/calls"; return 1; }
  # Not counted as loaded: nothing is loaded, so the config is not reloaded for plugin settings.
  [[ ! -s $FAKE/loaded ]] || { cat "$FAKE/loaded"; return 1; }
  ! called '^hyprctl reload' || { cat "$FAKE/calls"; return 1; }
  called notify-send || { cat "$FAKE/calls"; return 1; }
  grep -q 'Hyprland plugin hyprbars failed to load: .*plugin crashed/threw in main: failed to hook CCursorManager::setCursorFromName' "$(login_log)" \
    || { cat "$(login_log)"; return 1; }
  [[ $(grep -c 'failed to load' "$(login_log)") == 4 ]]
}

login_detects_nonzero_load_failure() {
  fresh; plug build standard || return 1
  : > "$FAKE/calls"; : > "$FAKE/loaded"
  touch "$FAKE/hyprctl-load-fail"
  plug login || return 1
  [[ ! -s $FAKE/loaded ]] || { cat "$FAKE/loaded"; return 1; }
  ! called '^hyprctl reload' || { cat "$FAKE/calls"; return 1; }
  called notify-send || { cat "$FAKE/calls"; return 1; }
  grep -q 'Hyprland plugin hyprbars failed to load: hyprctl exited 1' "$(login_log)" || { cat "$(login_log)"; return 1; }
}

reload_setup_484() {
  fresh; plug build standard || return 1
  printf 'Plugin hyprbars by Vaxry:\n' > "$FAKE/loaded"
  sed -i '/^patch=/d' "$(data)/hyprbars.stamp"
  : > "$FAKE/calls"
}

reload_counts_ok_load_as_reloaded() {
  reload_setup_484
  plug_env XDG_RUNTIME_DIR="$FAKE/run" HYPRLAND_INSTANCE_SIGNATURE=sig-live -- build standard || { cat "$FAKE/out"; return 1; }
  called "^hyprctl plugin load $(data)/hyprbars.so$" || { cat "$FAKE/calls"; return 1; }
  grep -q 'reloaded in running Hyprland: hyprbars' "$FAKE/out" || { cat "$FAKE/out"; return 1; }
  ! grep -q 'could not reload' "$FAKE/out" || { cat "$FAKE/out"; return 1; }
}

reload_detects_exit0_load_error() {
  reload_setup_484
  printf '%s\n' "$load_error_text" > "$FAKE/hyprctl-load-error"
  plug_env XDG_RUNTIME_DIR="$FAKE/run" HYPRLAND_INSTANCE_SIGNATURE=sig-live -- build standard || { cat "$FAKE/out"; return 1; }
  called "^hyprctl plugin load $(data)/hyprbars.so$" || { cat "$FAKE/calls"; return 1; }
  ! grep -q 'reloaded in running Hyprland' "$FAKE/out" || { cat "$FAKE/out"; return 1; }
  ! called '^hyprctl reload$' || { cat "$FAKE/calls"; return 1; }
  grep -q 'could not reload hyprbars' "$FAKE/out" || { cat "$FAKE/out"; return 1; }
  grep -q 'Plugins: hyprbars did not load again: .*plugin crashed/threw in main: failed to hook' "$FAKE/out" || { cat "$FAKE/out"; return 1; }
}

reload_detects_nonzero_load_failure() {
  reload_setup_484
  touch "$FAKE/hyprctl-load-fail"
  plug_env XDG_RUNTIME_DIR="$FAKE/run" HYPRLAND_INSTANCE_SIGNATURE=sig-live -- build standard || { cat "$FAKE/out"; return 1; }
  ! grep -q 'reloaded in running Hyprland' "$FAKE/out" || { cat "$FAKE/out"; return 1; }
  grep -q 'could not reload hyprbars' "$FAKE/out" || { cat "$FAKE/out"; return 1; }
}

cursor_plugin_avoids_dynamic_cursors_hooks() {
  local src=$repo/desktops/shared/hypr/plugins/demiarch-cursor/src/main.cpp
  [[ -f $src ]] || return 1
  ! grep -Eq 'CCursorManager::setCursorFromName\b' <(grep -v '^[[:space:]]*//' "$src") || return 1
  ! grep -Eq '&Pointer::Cursor::CCursorManager::setCursor(FromName|Surface)\b' "$src" || return 1
  grep -q '&Render::IHyprRenderer::setCursorFromName' "$src" && grep -q '&Render::IHyprRenderer::setCursorSurface' "$src"
}

cursor_plugin_follows_display_scale() {
  local dir=$repo/desktops/shared/hypr/plugins/demiarch-cursor src
  src=$dir/src/main.cpp
  [[ -f $src && -f $dir/src/scaling.cpp ]] || return 1
  grep -q 'src/scaling.cpp' "$dir/Makefile" || return 1
  grep -q 'State::monitorState()->query().vec(' "$src" || return 1
  grep -q 'events.monitor.layoutChanged.listen' "$src" || return 1
  grep -q 'events.input.mouse.move.listen' "$src" || return 1
  grep -q 'mgr->setCursorBuffer(buf, hotspot, metrics.buffer_scale)' "$src" || return 1
  grep -q 'display_listeners.clear()' "$src" || return 1
  grep -A4 'demiarch_cursor = {' "$repo/desktops/shared/hypr/plugins.lua" | grep -q 'size = 0,'
}

minimize_plugin_forwards_state_requests() {
  local dir=$repo/desktops/shared/hypr/plugins/demiarch-minimize src
  src=$dir/src/main.cpp
  [[ -f $src && -f $dir/src/minimize_core.hpp && -f $dir/tests/test_minimize_core.cpp ]] || return 1
  grep -q 'm_events.stateRequest.listen' "$src" || return 1
  grep -q 'window.minimize.emit(w, true)' "$src" || return 1
  grep -q 'events.create.listen' "$src" && grep -q 'events.open.listen' "$src" && grep -q 'events.destroy.listen' "$src" || return 1
  grep -q 'Desktop::windowState()->windows()' "$src" || return 1
  grep -q 'window_listeners.clear()' "$src" || return 1
  grep -q 'WINDOW_BACKEND_WAYLAND' "$src" && grep -q 'shouldForwardMinimizeRequest(is_wayland, w->mapped()' "$src" || return 1
  ! grep -Eq 'createFunctionHook|CFunctionHook' "$src" || return 1
  grep -q 'loaded("plugin.demiarch_minimize.enabled")' "$repo/desktops/shared/hypr/plugins.lua" || return 1
  grep -q 'demiarch-minimize' "$repo/desktops/shared/hypr/mode-common.lua"
}

check "login: a plugin load that prints ok is counted as loaded (#484)" login_counts_ok_loads_as_loaded
check "login: a plugin load that exits 0 with an error is skipped, logged, and not counted (#484)" login_detects_exit0_load_error
check "login: a plugin load that exits non-zero is skipped, logged, and not counted (#484)" login_detects_nonzero_load_failure
check "build: a live reload whose load prints ok is counted as reloaded (#484)" reload_counts_ok_load_as_reloaded
check "build: a live reload whose load exits 0 with an error is reported as failed (#484)" reload_detects_exit0_load_error
check "build: a live reload whose load exits non-zero is reported as failed (#484)" reload_detects_nonzero_load_failure
check "demiarch-cursor: does not hook the CCursorManager functions dynamic-cursors hooks (#484)" cursor_plugin_avoids_dynamic_cursors_hooks
check "demiarch-cursor: follows display scale and Hyprland's cursor size (#491)" cursor_plugin_follows_display_scale
check "demiarch-minimize: forwards Wayland minimize requests without function hooks (#481)" minimize_plugin_forwards_state_requests

cursor_plugin_default_morph_ms_330() {
  local dir=$repo/desktops/shared/hypr/plugins/demiarch-cursor
  grep -A4 'demiarch_cursor = {' "$repo/desktops/shared/hypr/plugins.lua" | grep -q '^    morph_ms = 330,$' || return 1
  grep -A1 '"plugin:demiarch_cursor:morph_ms"' "$dir/src/main.cpp" | grep -q 'morphing)", 330,' || return 1
  grep -q 'duration_ms = 330.0' "$dir/src/morph.hpp" || return 1
  ! grep -Eq 'morph_ms = 160|morphing)", 160,' "$repo/desktops/shared/hypr/plugins.lua" "$dir/src/main.cpp"
}

check "demiarch-cursor: default morph_ms is 330 in plugins.lua and the plugin (#503)" cursor_plugin_default_morph_ms_330

# morph_style (#551) is newer than the other demiarch-cursor keys. Run plugins.lua with a mock
# hl where the older plugin is loaded (enabled exists, morph_style does not) and check that
# morph_style is not set, while the other cursor defaults still are.
cursor_plugin_guards_morph_style() {
  local file=$repo/desktops/shared/hypr/plugins.lua
  command -v lua >/dev/null || return 1
  grep -q 'loaded("plugin.demiarch_cursor.morph_style")' "$file" || return 1
  lua - "$file" <<'LUA'
local path = arg[1]
local function run(keys)
  local set = {}
  for _, k in ipairs(keys) do set[k] = true end
  local calls = {}
  hl = {
    get_config = function(k) if set[k] then return true end return nil end,
    config = function(tbl) calls[#calls + 1] = tbl end,
    curve = function() end,
    animation = function() end,
    plugin = {},
  }
  assert(loadfile(path))()
  return calls
end
local function cursor_values(calls)
  local values = {}
  for _, c in ipairs(calls) do
    local cur = c.plugin and c.plugin.demiarch_cursor
    if cur then for k, v in pairs(cur) do values[k] = v end end
  end
  return values
end

local old = cursor_values(run({
  "plugin.demiarch_cursor.enabled",
  "plugin.demiarch_cursor.size",
  "plugin.demiarch_cursor.morph_ms",
  "plugin.demiarch_cursor.fps",
}))
assert(old.morph_style == nil, "morph_style set while the older plugin is loaded")
assert(old.enabled == true and old.size == 0 and old.morph_ms == 330 and old.fps == 60,
  "older plugin lost the other cursor defaults")

local new = cursor_values(run({
  "plugin.demiarch_cursor.enabled",
  "plugin.demiarch_cursor.morph_style",
}))
assert(new.morph_style == "parametric", "morph_style default missing for the current plugin")

local none = cursor_values(run({}))
assert(next(none) == nil, "cursor settings applied while the plugin is not loaded")
LUA
}

check "demiarch-cursor: plugins.lua sets morph_style only when the loaded plugin registers it (#551)" cursor_plugin_guards_morph_style

echo
echo "$passed passed, $failed failed"
[[ $failed -eq 0 ]]

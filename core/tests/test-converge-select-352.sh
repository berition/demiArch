#!/usr/bin/env bash
# ──────────────────────────────────────────────────────────────────────────────────────────────
# Selective converge.d module targeting (demiArch #352): --list, --only and --skip on
# demiarch converge, rebuild and update. No root, no network: a fake machine lives in a
# temporary folder (DEMIARCH_DESTDIR), and pacman, systemctl, getent, sudo and curl are stubs.
#
#   core/tests/test-converge-select-352.sh
# ──────────────────────────────────────────────────────────────────────────────────────────────
# The stubs below are code, kept literal on purpose.
# shellcheck disable=SC2016
set -euo pipefail
unset DEMIARCH_DRY_RUN DEMIARCH_PROFILE DEMIARCH_USER DEMIARCH_REF DEMIARCH_REPO_URL \
  DEMIARCH_UPDATE_REEXEC DEMIARCH_CONVERGE_CHECK

tests_directory=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$(cd "$tests_directory/.." && pwd)
fixtures=$tests_directory/fixtures
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

passed=0 failed=0
check() {
  local name=$1
  shift
  if "$@"; then echo "ok   $name"; passed=$(( passed + 1 ))
  else echo "FAIL $name"; failed=$(( failed + 1 )); fi
}

# shellcheck source=core/lib/common.sh
source "$repo/lib/common.sh"
# shellcheck source=core/lib/state.sh
source "$repo/lib/state.sh"

stubs=$work/stubs
mkdir -p "$stubs"
stub() { printf '#!/usr/bin/env bash\n%s\n' "$2" > "$stubs/$1"; chmod +x "$stubs/$1"; }
stub pacman '
echo "pacman $*" >> "$FAKE/calls"
case $1 in
  -T) shift; for p in "$@"; do grep -qx -- "$p" "$FAKE/installed" || echo "$p"; done ;;
  -S) for p in "$@"; do [[ $p == -* ]] || echo "$p" >> "$FAKE/installed"; done ;;
esac'
stub systemctl 'echo "systemctl $*" >> "$FAKE/calls"
[[ $1 == is-enabled ]] && echo disabled
exit 0'
stub uname 'echo 6.12.1-arch1-1'
stub getent '[[ $1 == passwd ]] || exit 2
if [[ -n ${2:-} ]]; then grep "^$2:" "$FAKE/passwd"; else cat "$FAKE/passwd"; fi'
stub sudo 'echo "sudo $*" >> "$FAKE/calls"
[[ $1 == -n || $1 == -v || $1 == -k ]] && exit 0
exec "$@"'
stub curl 'echo "curl $*" >> "$FAKE/calls"
if [[ $* == *releases/latest* ]]; then
  printf "{\"tag_name\": \"v9.9.9\", \"prerelease\": false}\n"
  exit 0
fi
if [[ ${*: -1} == file://* ]]; then
  exec /usr/bin/curl "$@" --proto =file --proto-redir =file
fi
echo "curl $*" >> "$FAKE/../unexpected-curl"
echo "unexpected curl request in offline test: $*" >&2
exit 22'
stub matugen 'echo "matugen $*" >> "$FAKE/calls"'
stub id '[[ $1 == -gn ]] && { echo users; exit 0; }; exec /usr/bin/id "$@"'

fresh_machine() {
  FAKE=$work/machine.$RANDOM$RANDOM
  mkdir -p "$FAKE"/{root,home/alex,lib} "$FAKE/root/usr/lib/modules/6.12.1-arch1-1"
  : > "$FAKE/installed"; : > "$FAKE/calls"
  mkdir -p "$FAKE/root/etc"; cp "$fixtures/pacman-default.conf" "$FAKE/root/etc/pacman.conf"
  printf 'alex:x:1000:1000::%s:/bin/bash\n' "$FAKE/home/alex" > "$FAKE/passwd"
  TOOLBOX=$FAKE/lib/demiarch
  toolbox_copy "$repo" "$TOOLBOX"
  export FAKE TOOLBOX
  DEMIARCH_STATE_FILE=$FAKE/root/etc/demiarch/state.conf state_set \
    DEMIARCH_PROFILE="${1:-none}" DEMIARCH_USER=alex DEMIARCH_REPO_URL="$remote" DEMIARCH_REF=main
  add_test_hooks "$TOOLBOX"
}

# Two extra modules that write down that they ran, and whether it was a dry run.
add_test_hooks() {
  local dir=$1/converge.d name
  for name in 40-alpha 50-beta; do
    printf '#!/bin/bash\necho "%s dry=${DEMIARCH_DRY_RUN:-}" >> "$FAKE/hooks"\n' "$name" > "$dir/$name.sh"
    chmod +x "$dir/$name.sh"
  done
}
hooks_ran() { [[ -f $FAKE/hooks ]] || return 0; tr '\n' ' ' < "$FAKE/hooks" | sed 's/ $//'; }

run() {
  local rc=0
  env PATH="$stubs:$PATH" HOME="$FAKE/home/alex" USER=alex \
    DEMIARCH_RELEASES_API=https://api.github.com/repos/test/test/releases/latest \
    DEMIARCH_DESTDIR="$FAKE/root" DEMIARCH_TOOLBOX_DIR="$TOOLBOX" DEMIARCH_NO_SUDO=1 \
    DEMIARCH_MODULES_DIR="$FAKE/root/usr/lib/modules" \
    DEMIARCH_SYSROOT="$fixtures/amd-laptop/root" DEMIARCH_VIRT=none NO_COLOR=1 \
    "$TOOLBOX/bin/demiarch" "$@" > "$FAKE/out" 2>&1 < /dev/null || rc=$?
  return "$rc"
}
out_has() { grep -q -- "$1" "$FAKE/out"; }
state_of() { DEMIARCH_STATE_FILE=$FAKE/root/etc/demiarch/state.conf state_get "$1" || true; }

# The "GitHub" repository: a local git repository with a newer toolbox (VERSION 9.9.9) that
# carries the same test modules, so they survive the toolbox swap.
remote=$work/remote
make_remote() {
  rm -rf "$remote"; mkdir -p "$remote"
  cp -a "$repo" "$remote/core"
  echo 9.9.9 > "$remote/core/VERSION"
  local name
  for name in 40-alpha 50-beta; do
    printf '#!/bin/bash\necho "%s dry=${DEMIARCH_DRY_RUN:-}" >> "$FAKE/hooks"\n' "$name" \
      > "$remote/core/converge.d/$name.sh"
    chmod +x "$remote/core/converge.d/$name.sh"
  done
  git -C "$remote" init -q -b main
  git -C "$remote" -c user.name=t -c user.email=t@t add -A
  git -C "$remote" -c user.name=t -c user.email=t@t commit -qm "release 9.9.9"
  git -C "$remote" -c user.name=t -c user.email=t@t tag -a v9.9.9 -m v9.9.9
  git -C "$remote" archive --prefix=Demiarch-test/ -o "$work/remote.tar.gz" HEAD
  mkdir -p "$remote/releases/download/v9.9.9"
  printf '%s  Demiarch-9.9.9.tar.gz\n' "$(sha256sum "$work/remote.tar.gz" | cut -d' ' -f1)" \
    > "$remote/releases/download/v9.9.9/Demiarch-9.9.9.tar.gz.sha256"
}
update() {
  DEMIARCH_REPO_URL=$remote DEMIARCH_UPDATE_TARBALL_URL=file://$work/remote.tar.gz \
    run update "$@"
}

expected_list() {
  local hook
  for hook in "$TOOLBOX"/converge.d/*.sh; do
    [[ -f $hook && -x $hook ]] && basename "$hook"
  done
}

# ───────────────────────────────────────────────────────────────────────────────────── --list ──
list_modules() {
  fresh_machine
  run converge --list || { cat "$FAKE/out"; return 1; }
  diff <(expected_list) "$FAKE/out" || { cat "$FAKE/out"; return 1; }
  [[ ! -e $FAKE/hooks && ! -e $FAKE/root/etc/demiarch/state.conf.bak ]] || return 1
  # Stable: the same output a second time, and the same from rebuild and update.
  run converge --list && diff <(expected_list) "$FAKE/out" || return 1
  run rebuild --list && diff <(expected_list) "$FAKE/out" || { cat "$FAKE/out"; return 1; }
  ! grep -q '^matugen' "$FAKE/calls" || return 1
  update --list && diff <(expected_list) "$FAKE/out" || { cat "$FAKE/out"; return 1; }
  ! out_has 'Updating demiArch' && ! grep -q '^pacman -S' "$FAKE/calls" \
    && [[ $(cat "$TOOLBOX/VERSION") != 9.9.9 ]]
}
check "--list: converge, rebuild and update print the modules in run order, and change nothing" \
  list_modules

# ────────────────────────────────────────────────────────────────────────────────────── --only ──
only_one_module() {
  fresh_machine floating
  run converge --only 50-beta || { cat "$FAKE/out"; return 1; }
  [[ $(hooks_ran) == '50-beta dry=' ]] || { cat "$FAKE/hooks"; return 1; }
  out_has 'Extra step: 50-beta' && ! out_has 'Extra step: 40-alpha' \
    && ! out_has 'Extra step: 20-snapshot' && ! out_has 'Extra step: 30-kernel-options' || return 1
  # No packages and no desktop config for --only.
  ! grep -q '^pacman -S' "$FAKE/calls" && [[ ! -e $FAKE/home/alex/.config/hypr ]] || return 1
  # The saved state is not marked as converged.
  [[ -z $(state_of DEMIARCH_CONVERGED) ]]
}
check "--only: runs one module and skips the others, packages, config and saved state" only_one_module

only_several_in_order() {
  fresh_machine
  # Named out of order, repeated, and in the three accepted spellings.
  run converge --only beta --only 40-alpha.sh,50-beta.sh || { cat "$FAKE/out"; return 1; }
  [[ $(hooks_ran) == '40-alpha dry= 50-beta dry=' ]] || { cat "$FAKE/hooks"; cat "$FAKE/out"; return 1; }
  ! out_has 'Extra step: 20-snapshot' && ! out_has 'Extra step: 30-kernel-options'
}
check "--only: several modules run in canonical order, by number, file name or bare name" \
  only_several_in_order

only_dry_run() {
  fresh_machine standard
  local before
  before=$(find "$FAKE/root" "$FAKE/home" | sort | md5sum)
  run converge --dry-run --only snapshot,beta || { cat "$FAKE/out"; return 1; }
  [[ $(hooks_ran) == '50-beta dry=1' ]] || { cat "$FAKE/hooks"; return 1; }
  out_has 'Dry run: nothing is changed' && out_has 'Extra step: 20-snapshot' || return 1
  [[ $before == "$(find "$FAKE/root" "$FAKE/home" | sort | md5sum)" ]]
}
check "--only --dry-run: says what the named modules would do and changes nothing" only_dry_run

# ────────────────────────────────────────────────────────────────────────────────────── --skip ──
skip_modules() {
  fresh_machine
  run converge --skip alpha,30-kernel-options.sh || { cat "$FAKE/out"; return 1; }
  [[ $(hooks_ran) == '50-beta dry=' ]] || { cat "$FAKE/hooks"; return 1; }
  out_has 'Extra step: 20-snapshot' && out_has 'Extra step: 50-beta' \
    && ! out_has 'Extra step: 40-alpha' && ! out_has 'Extra step: 30-kernel-options' || return 1
  # --skip is still a full converge otherwise, so the state is saved.
  [[ -n $(state_of DEMIARCH_CONVERGED) ]]
}
check "--skip: leaves out the named modules and runs the rest" skip_modules

# ─────────────────────────────────────────────────────────────────────────────── default, full ──
default_runs_all() {
  fresh_machine
  run converge || { cat "$FAKE/out"; return 1; }
  [[ $(hooks_ran) == '40-alpha dry= 50-beta dry=' ]] || return 1
  out_has 'Extra step: 20-snapshot' && out_has 'Extra step: 30-kernel-options' \
    && ! out_has 'Modules:' && [[ -n $(state_of DEMIARCH_CONVERGED) ]]
}
check "no selector: every converge.d module still runs, in order" default_runs_all

# ──────────────────────────────────────────────────────────────────────────── bad module names ──
bad_names() {
  fresh_machine standard
  local before rc
  before=$(cat "$FAKE/root/etc/demiarch/state.conf")
  rc=0; run converge --only nope || rc=$?
  (( rc != 0 )) && out_has "there is no converge.d module named 'nope'" \
    && out_has 'converge.d modules: .*40-alpha.sh' || { cat "$FAKE/out"; return 1; }
  rc=0; run converge --skip 40-alpha,missing || rc=$?
  (( rc != 0 )) && out_has "named 'missing'" || return 1
  rc=0; run converge --only || rc=$?
  (( rc != 0 )) && out_has '--only needs a module name' || return 1
  rc=0; run converge --only 'alpha,' || rc=$?
  (( rc != 0 )) || return 1
  rc=0; run converge --only alpha --skip beta || rc=$?
  (( rc != 0 )) && out_has 'cannot be used together' || return 1
  rc=0; run converge --list --only alpha || rc=$?
  (( rc != 0 )) || return 1
  # Nothing ran and nothing changed.
  [[ ! -e $FAKE/hooks && ! -e $FAKE/home/alex/.config/hypr ]] \
    && [[ $(cat "$FAKE/root/etc/demiarch/state.conf") == "$before" ]] \
    && ! grep -q '^pacman -S' "$FAKE/calls"
}
check "unknown, empty or conflicting module names: clear error, non-zero exit, nothing runs" bad_names

ambiguous_name() {
  fresh_machine
  printf '#!/bin/bash\necho "60-beta dry=" >> "$FAKE/hooks"\n' > "$TOOLBOX/converge.d/60-beta.sh"
  chmod +x "$TOOLBOX/converge.d/60-beta.sh"
  local rc=0
  run converge --only beta || rc=$?
  (( rc != 0 )) && out_has "'beta' matches more than one" && [[ ! -e $FAKE/hooks ]] || {
    cat "$FAKE/out"; return 1; }
  run converge --only 60-beta || { cat "$FAKE/out"; return 1; }
  [[ $(hooks_ran) == '60-beta dry=' ]]
}
check "ambiguous bare name: rejected, the numbered name still works" ambiguous_name

# ──────────────────────────────────────────────────────────────────────────── demiarch rebuild ──
rebuild_forwards() {
  fresh_machine
  run rebuild --only alpha || { cat "$FAKE/out"; return 1; }
  [[ $(hooks_ran) == '40-alpha dry=' ]] && ! grep -q '^pacman -S' "$FAKE/calls" || {
    cat "$FAKE/out"; return 1; }
  local rc=0
  rm -f "$FAKE/hooks"
  run rebuild --only nope || rc=$?
  (( rc != 0 )) && [[ ! -e $FAKE/hooks ]]
}
check "rebuild: passes --only to converge, and a bad name stops it" rebuild_forwards

# ───────────────────────────────────────────────────────────────────────────── demiarch update ──
update_only_normal() {
  fresh_machine
  make_remote
  update --yes --only beta || { cat "$FAKE/out"; return 1; }
  # The toolbox was updated and handed over, and the new code ran only the named module.
  [[ $(cat "$TOOLBOX/VERSION") == 9.9.9 ]] && out_has 'now running demiArch 9.9.9' || {
    cat "$FAKE/out"; return 1; }
  [[ $(hooks_ran) == '50-beta dry=' ]] || { cat "$FAKE/hooks"; cat "$FAKE/out"; return 1; }
  out_has 'Modules: only 50-beta.sh' || return 1
  out_has 'checksum verified' || { cat "$FAKE/out"; return 1; }
  # The system upgrade still ran, and the installed version is recorded as usual.
  grep -q '^pacman -Suu' "$FAKE/calls" && [[ $(state_of DEMIARCH_VERSION) == 9.9.9 ]] \
    && [[ -z $(state_of DEMIARCH_CONVERGED) ]]
}
check "update --only: syncs, upgrades, then runs only the named module" update_only_normal

update_skip_and_default() {
  fresh_machine
  make_remote
  update --no-sync --yes --skip alpha || { cat "$FAKE/out"; return 1; }
  [[ $(hooks_ran) == '50-beta dry=' ]] && out_has 'Extra step: 20-snapshot' || {
    cat "$FAKE/hooks"; cat "$FAKE/out"; return 1; }
  rm -f "$FAKE/hooks"
  update --no-sync --yes || { cat "$FAKE/out"; return 1; }
  [[ $(hooks_ran) == '40-alpha dry= 50-beta dry=' ]] && [[ -n $(state_of DEMIARCH_CONVERGED) ]]
}
check "update --skip: leaves out the named module; plain update still runs them all" \
  update_skip_and_default

update_only_dry_run() {
  fresh_machine standard
  make_remote
  update --dry-run --only alpha || { cat "$FAKE/out"; return 1; }
  [[ $(hooks_ran) == '40-alpha dry=1' ]] || { cat "$FAKE/hooks"; cat "$FAKE/out"; return 1; }
  out_has 'Dry run: nothing is changed' && [[ $(cat "$TOOLBOX/VERSION") != 9.9.9 ]] \
    && ! grep -q '^pacman -S' "$FAKE/calls"
}
check "update --dry-run --only: passes the selection and the dry run to converge" update_only_dry_run

update_bad_name_stops_early() {
  fresh_machine
  make_remote
  local rc=0
  update --no-sync --yes --only nope || rc=$?
  (( rc != 0 )) && out_has "there is no converge.d module named 'nope'" || { cat "$FAKE/out"; return 1; }
  [[ ! -e $FAKE/hooks ]] && ! grep -q '^pacman -S' "$FAKE/calls" && ! out_has 'Rebuild' || return 1
  rc=0; update --no-sync --yes --no-converge --only alpha || rc=$?
  (( rc != 0 )) && out_has 'cannot be used with --no-converge'
}
check "update with an unknown module: stops before the upgrade and the rebuild" \
  update_bad_name_stops_early

if [[ -e $work/unexpected-curl ]]; then
  cat "$work/unexpected-curl"
  check "no unexpected network requests" false
fi

echo "$passed passed, $failed failed"
(( failed == 0 ))

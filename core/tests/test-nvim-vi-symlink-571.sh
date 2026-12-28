#!/usr/bin/env bash
# ──────────────────────────────────────────────────────────────────────────────────────────────
# vi linked to Neovim (#571): desktop_nvim_setup keeps /usr/local/bin/vi pointing at nvim.
# Offline, on a fake machine under DEMIARCH_DESTDIR. No root.
#
#   core/tests/test-nvim-vi-symlink-571.sh
# ──────────────────────────────────────────────────────────────────────────────────────────────
set -euo pipefail
unset DEMIARCH_DRY_RUN DEMIARCH_DESTDIR

tests_directory=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$tests_directory/..
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

passed=0 failures=0
check() {
  local name=$1
  shift
  if "$@"; then echo "ok   $name"; passed=$(( passed + 1 ))
  else echo "FAIL $name"; failures=$(( failures + 1 )); fi
}

# shellcheck source=core/lib/common.sh
source "$repo/lib/common.sh"
# shellcheck source=core/lib/packages.sh
source "$repo/lib/packages.sh"

# machine NAME: a fresh fake root with a home, and Neovim installed unless NO_NVIM is set.
machine() {
  FAKE=$work/$1
  mkdir -p "$FAKE/root/usr/bin" "$FAKE/home"
  if [[ -z ${NO_NVIM:-} ]]; then
    printf '#!/bin/sh\nexit 0\n' > "$FAKE/root/usr/bin/nvim"
    chmod 755 "$FAKE/root/usr/bin/nvim"
  fi
  export FAKE
}

setup() {
  HOME=$FAKE/home USER=$(id -un) DEMIARCH_USER=$(id -un) DEMIARCH_DESTDIR=$FAKE/root \
    desktop_nvim_setup
}

vi_link() { printf '%s' "$FAKE/root/usr/local/bin/vi"; }

creates_link() {
  machine creates
  setup >/dev/null || return 1
  [[ -L $(vi_link) && $(readlink "$(vi_link)") == /usr/bin/nvim ]] || return 1
  # The bundled config is still copied.
  [[ -f $FAKE/home/.config/nvim/init.lua ]]
}

idempotent() {
  machine again
  setup >/dev/null || return 1
  local before out
  before=$(stat -c '%i %Y' "$(vi_link)")
  out=$(setup) || return 1
  [[ -L $(vi_link) && $(readlink "$(vi_link)") == /usr/bin/nvim ]] || return 1
  [[ $(stat -c '%i %Y' "$(vi_link)") == "$before" ]] || return 1
  [[ $out != *linked* && $out != *pointed* ]]
}

updates_stale_link() {
  machine stale
  mkdir -p "$FAKE/root/usr/local/bin"
  ln -s /usr/bin/vim "$(vi_link)"
  setup >/dev/null || return 1
  [[ -L $(vi_link) && $(readlink "$(vi_link)") == /usr/bin/nvim ]]
}

updates_dangling_link() {
  machine dangling
  mkdir -p "$FAKE/root/usr/local/bin"
  ln -s /nowhere/vi "$(vi_link)"
  setup >/dev/null || return 1
  [[ -L $(vi_link) && $(readlink "$(vi_link)") == /usr/bin/nvim ]]
}

keeps_real_file() {
  machine real
  mkdir -p "$FAKE/root/usr/local/bin"
  printf '#!/bin/sh\necho mine\n' > "$(vi_link)"
  chmod 755 "$(vi_link)"
  local out
  out=$(setup) || return 1
  [[ ! -L $(vi_link) && $(< "$(vi_link)") == *mine* ]] || return 1
  [[ $out == *"not a symlink"* ]]
}

skips_without_nvim() {
  NO_NVIM=1 machine absent
  # A vi of the person's own is not touched either.
  mkdir -p "$FAKE/root/usr/local/bin"
  ln -s /usr/bin/vim "$(vi_link)"
  setup >/dev/null || return 1
  [[ $(readlink "$(vi_link)") == /usr/bin/vim ]] || return 1
  rm "$(vi_link)"
  setup >/dev/null || return 1
  [[ ! -e $(vi_link) && ! -L $(vi_link) ]]
}

dry_run_writes_nothing() {
  machine dry
  local out
  out=$(DEMIARCH_DRY_RUN=1 setup) || return 1
  [[ ! -e $(vi_link) && ! -L $(vi_link) && ! -d $FAKE/root/usr/local/bin ]] || return 1
  [[ $out == *"would link"* ]] || return 1
  setup >/dev/null || return 1
  out=$(DEMIARCH_DRY_RUN=1 setup) || return 1
  [[ $(readlink "$(vi_link)") == /usr/bin/nvim && $out != *"would"* ]] || return 1
  ln -sfn /usr/bin/vim "$(vi_link)"
  out=$(DEMIARCH_DRY_RUN=1 setup) || return 1
  [[ $(readlink "$(vi_link)") == /usr/bin/vim && $out == *"would point"* ]]
}

links_when_config_exists() {
  machine existing
  mkdir -p "$FAKE/home/.config/nvim"
  echo mine > "$FAKE/home/.config/nvim/init.lua"
  setup >/dev/null || return 1
  [[ $(readlink "$(vi_link)") == /usr/bin/nvim ]] || return 1
  [[ $(< "$FAKE/home/.config/nvim/init.lua") == mine ]]
}

leaves_usr_bin_vi_alone() {
  machine usrbin
  printf '#!/bin/sh\nexit 0\n' > "$FAKE/root/usr/bin/vi"
  chmod 755 "$FAKE/root/usr/bin/vi"
  setup >/dev/null || return 1
  [[ ! -L $FAKE/root/usr/bin/vi && -x $FAKE/root/usr/bin/vi ]] || return 1
  [[ $(readlink "$(vi_link)") == /usr/bin/nvim ]]
}

check "creates /usr/local/bin/vi -> /usr/bin/nvim when Neovim is installed and vi is absent" creates_link
check "a second run leaves the existing vi -> nvim symlink as it is" idempotent
check "a vi symlink that points elsewhere is pointed at nvim" updates_stale_link
check "a dangling vi symlink is pointed at nvim" updates_dangling_link
check "a real file at /usr/local/bin/vi is never overwritten" keeps_real_file
check "nothing is linked or changed when Neovim is not installed" skips_without_nvim
check "a dry run says what it would do and writes nothing" dry_run_writes_nothing
check "vi is linked even when the account already has its own Neovim config" links_when_config_exists
check "a real /usr/bin/vi from another package is left installed" leaves_usr_bin_vi_alone

echo
echo "$passed passed, $failures failed"
(( failures == 0 ))

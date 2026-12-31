#!/usr/bin/env bash
# ──────────────────────────────────────────────────────────────────────────────────────────────
# Tests for the full portable btop.conf (demiArch #100):
#   - desktops/shared/btop/btop.conf is the full config: update_ms = 100, vim keys,
#     rounded corners, braille graphs, the matugen theme, and no hardware-specific values;
#   - desktop_btop_setup, in a temporary HOME:
#       (a) a fresh account gets the full btop.conf;
#       (b) an account that still has the untouched old 3-line first copy gets the full one;
#       (c) the same for the first copy written before the rename;
#       (d) a btop.conf edited by the person, or rewritten by btop, is left alone;
#       (e) a dry run says what it would do and changes nothing;
#       (f) a second run changes nothing (idempotent);
#       (i) the old demiarch-btop restart wrapper from earlier releases is removed from
#           DEMIARCH_DESTDIR/usr/local/bin, except in a dry run.
# Offline and mocked: no btop is run.
# ──────────────────────────────────────────────────────────────────────────────────────────────
set -uo pipefail

here=$(dirname "$(readlink -f "$0")")
repo=$(dirname "$here")
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

passed=0 failed=0
check() {
  local name=$1
  shift
  if "$@"; then printf '  PASS  %s\n' "$name"; passed=$(( passed + 1 ))
  else printf '  FAIL  %s\n' "$name"; failed=$(( failed + 1 )); fi
}

full=$repo/desktops/shared/btop/btop.conf

shipped_full() {
  [[ -f $full ]] || return 1
  local kv
  for kv in 'color_theme = "matugen.theme"' 'update_ms = 100' 'vim_keys = true' \
    'rounded_corners = true' 'graph_symbol = "braille"' 'shown_boxes = "cpu mem net proc gpu0"' \
    'show_gpu_info = "Auto"' 'shown_gpus = "nvidia amd intel"' 'net_iface = ""' \
    'disks_filter = ""' 'cpu_sensor = "Auto"' 'custom_cpu_name = ""'; do
    grep -qxF "$kv" "$full" || { echo "missing: $kv"; return 1; }
  done
  (( $(grep -c '^[a-z_0-9]* = ' "$full") >= 80 ))
}
check "shipped: the full portable btop.conf with the bundled settings and no hardware names" shipped_full

# btop v1.4.8 defaults (demiArch #114): the header names v1.4.8, the settings changed in live
# testing have their new values, the five keys new in v1.4.8 are present, and proc_per_core
# stays false.
v148_defaults() {
  grep -qxF '#? Config file for btop v.1.4.8' "$full" || return 1
  ! grep -q 'btop v\.1\.4\.6' "$full" || return 1
  local kv
  for kv in 'shown_boxes = "cpu mem net proc gpu0"' 'proc_mem_bytes = false' \
    'proc_filter_kernel = true' 'cpu_bottom = true' 'base_10_sizes = true' \
    'disable_presets = "Off"' 'disable_mouse = false' 'proc_follow_detailed = true' \
    'proc_tree_auto_collapse = 0' 'swap_upload_download = true' 'proc_per_core = false' \
    'color_theme = "matugen.theme"' 'save_config_on_exit = true'; do
    grep -qxF "$kv" "$full" || { echo "missing: $kv"; return 1; }
  done
}
check "shipped: btop.conf v1.4.8 defaults, proc_per_core stays false (#114)" v148_defaults

theme_name_matches() {
  local want
  want=$(sed -n 's|^output_path = .*btop/themes/\(.*\)'"'"'$|\1|p' "$repo/desktops/shared/matugen/config.toml")
  [[ $want == matugen.theme && -f $repo/desktops/shared/btop/themes/$want ]] &&
    grep -qxF "color_theme = \"$want\"" "$full"
}
check "shipped: color_theme names the theme file matugen writes to ~/.config/btop/themes" theme_name_matches

# demiArch #118: the shipped defaults use a single CPU graph and do not mirror the GPU graph.
graph_defaults() {
  grep -qxF 'cpu_single_graph = true' "$full" || { echo "missing: cpu_single_graph = true"; return 1; }
  grep -qxF 'gpu_mirror_graph = false' "$full" || { echo "missing: gpu_mirror_graph = false"; return 1; }
}
check "shipped: cpu_single_graph = true and gpu_mirror_graph = false (#118)" graph_defaults

# as_root runs through sudo, which would leave root-owned files the test cannot remove, so a
# stub sudo on PATH just runs the command.
mkdir -p "$work/bin"
printf '#!/usr/bin/env bash
exec "$@"
' > "$work/bin/sudo"
chmod +x "$work/bin/sudo"

setup() {
  env PATH="$work/bin:$PATH" HOME="$H" USER="$(id -un)" DEMIARCH_ROOT="$repo" DEMIARCH_DESTDIR="$work/dest" "$@" bash -c '
      source "$DEMIARCH_ROOT/lib/common.sh"
      source "$DEMIARCH_ROOT/lib/packages.sh"
      source "$DEMIARCH_ROOT/lib/desktop.sh"
      desktop_btop_setup' > "$H/out" 2>&1
}
fresh() { H=$work/home.$RANDOM$RANDOM; mkdir -p "$H"; }
conf() { printf '%s' "$H/.config/btop/btop.conf"; }
is_full() { cmp -s "$full" "$(conf)"; }

stub_now() {
  printf '%s\n' '#? Config file for btop. demiArch wrote this first copy; btop keeps it up to date from here.' \
    'color_theme = "matugen"' 'theme_background = True' 'truecolor = True'
}

fresh_gets_full() {
  fresh; setup || return 1
  is_full && [[ -f $H/.config/btop/themes/matugen.theme && $(stat -c %a "$(conf)") == 644 ]]
}
check "fresh: an account without btop.conf gets the full btop.conf" fresh_gets_full

stub_upgraded() {
  fresh; mkdir -p "$H/.config/btop"; stub_now > "$(conf)"
  setup || return 1
  is_full
}
check "upgrade: the untouched old 3-line first copy becomes the full btop.conf" stub_upgraded

stub_before_rename_upgraded() {
  fresh; mkdir -p "$H/.config/btop"
  # the old spelling, built here so the brand check does not see it written out
  stub_now | sed "1s/demiArch/$(printf 'Demi%s' arch)/" > "$(conf)"
  setup || return 1
  is_full
}
check "upgrade: the first copy written before the rename is upgraded too" stub_before_rename_upgraded

edited_kept() {
  fresh; mkdir -p "$H/.config/btop"; stub_now > "$(conf)"; echo 'update_ms = 500' >> "$(conf)"
  cp "$(conf)" "$H/before"
  setup || return 1
  cmp -s "$H/before" "$(conf)"
}
check "kept: a 3-line first copy the person added to is left alone" edited_kept

changed_stub_kept() {
  fresh; mkdir -p "$H/.config/btop"; stub_now | sed 's/"matugen"/"Default"/' > "$(conf)"
  cp "$(conf)" "$H/before"
  setup || return 1
  cmp -s "$H/before" "$(conf)"
}
check "kept: a 3-line first copy with a changed theme is left alone" changed_stub_kept

rewritten_kept() {
  fresh; mkdir -p "$H/.config/btop"
  printf '#? Config file for btop v.1.4.6\n\ncolor_theme = "matugen"\ntheme_background = true\ntruecolor = true\nupdate_ms = 2000\n' > "$(conf)"
  cp "$(conf)" "$H/before"
  setup || return 1
  cmp -s "$H/before" "$(conf)"
}
check "kept: a btop.conf rewritten by btop on exit is left alone" rewritten_kept

own_full_kept() {
  fresh; mkdir -p "$H/.config/btop"; printf 'color_theme = "dracula"\n' > "$(conf)"
  setup || return 1
  [[ $(<"$(conf)") == 'color_theme = "dracula"' ]]
}
check "kept: a person's own btop.conf is left alone" own_full_kept

dry_run_changes_nothing() {
  fresh; mkdir -p "$H/.config/btop"; stub_now > "$(conf)"
  setup DEMIARCH_DRY_RUN=1 || return 1
  stub_now | cmp -s - "$(conf)" && grep -q 'would replace' "$H/out" || return 1
  fresh; setup DEMIARCH_DRY_RUN=1 || return 1
  [[ ! -e $H/.config/btop/btop.conf ]]
}
check "dry run: the stub and a missing btop.conf are left as they are" dry_run_changes_nothing

idempotent() {
  fresh; setup || return 1
  cp "$(conf)" "$H/first"
  setup || return 1
  cmp -s "$H/first" "$(conf)" && is_full || return 1
  fresh; mkdir -p "$H/.config/btop"; stub_now > "$(conf)"
  setup && setup || return 1
  is_full
}
check "idempotent: running the setup again changes nothing" idempotent

old_wrapper_removed() {
  fresh
  mkdir -p "$work/dest/usr/local/bin"
  printf '#!/usr/bin/env bash
' > "$work/dest/usr/local/bin/demiarch-btop"
  setup DEMIARCH_DRY_RUN=1 || return 1
  [[ -e $work/dest/usr/local/bin/demiarch-btop ]] && grep -q 'would remove' "$H/out" || return 1
  setup || return 1
  [[ ! -e $work/dest/usr/local/bin/demiarch-btop ]] || return 1
  setup || return 1
  ! grep -q 'removed the old' "$H/out"
}
check "wrapper: the old demiarch-btop in /usr/local/bin is removed, except in a dry run" old_wrapper_removed

wrapper_gone() {
  [[ ! -e $repo/packages/btop/demiarch-btop ]] &&
    grep -qx 'Exec=ghostty --title=btop -e btop' "$repo/packages/btop/btop.desktop" &&
    grep -q "^post_hook = 'timeout 5 pkill -USR2 -x btop" "$repo/desktops/shared/matugen/config.toml"
}
check "wrapper: demiarch-btop is gone, the launcher starts btop, matugen signals btop with SIGUSR2" wrapper_gone


# demiArch #590: btop gets AMD GPU names through ROCm SMI, which looks them up in pci.ids.
pkgwork=$work/packages
mkdir -p "$pkgwork/home"
skip_btop=

run_pkg() {
  env -u DEMIARCH_DRY_RUN -u DEMIARCH_SKIP_PACKAGES -u DEMIARCH_SKIP_CONFIGS \
    HOME="$pkgwork/home" PATH="$work/bin:$PATH" DEMIARCH_ROOT="$repo" \
    DEMIARCH_DESTDIR="$pkgwork/dest" PKGW="$pkgwork" DEMIARCH_SKIP_APPS="$skip_btop" \
    bash -c '
      command=$1; shift
      for assignment in "$@"; do export "$assignment"; done
      source "$DEMIARCH_ROOT/lib/common.sh"
      source "$DEMIARCH_ROOT/lib/packages.sh"
      source "$DEMIARCH_ROOT/lib/desktop.sh"
      pacman() {
        [[ ${1:-} == -T ]] || { echo "unexpected pacman call: $*" >&2; return 1; }
        shift
        local p rc=0
        for p in "$@"; do
          grep -qx -- "$p" "$PKGW/installed" || { echo "$p"; rc=127; }
        done
        return "$rc"
      }
      sudo() { echo "unexpected sudo call: $*" >&2; return 1; }
      repo_install() {
        echo "$*" >> "$PKGW/calls"
        printf "%s\n" "$@" >> "$PKGW/installed"
      }
      apply_links() { :; }
      run_setup() { :; }
      eval "$command"' test "$@" > "$pkgwork/out" 2>&1
}
pkg_reset() {
  if (( $# )); then printf '%s\n' "$@" > "$pkgwork/installed"; else : > "$pkgwork/installed"; fi
  : > "$pkgwork/calls"
}
pkg_calls() { [[ $(<"$pkgwork/calls") == "$1" ]]; }

gpu_fresh() {
  pkg_reset
  run_pkg 'module_install btop' && pkg_calls "btop rocm-smi-lib hwdata"
}
check "gpu names: a fresh btop install adds ROCm SMI and the PCI name database (#590)" gpu_fresh

gpu_existing() {
  local p
  for p in floating tiling; do
    run_pkg "desktop_wanted_modules $p" || return 1
    grep -qx btop "$pkgwork/out" || return 1
  done
  pkg_reset btop
  run_pkg 'module_install btop' && pkg_calls "rocm-smi-lib hwdata" || return 1
  : > "$pkgwork/calls"
  run_pkg 'module_install btop' && pkg_calls "" || return 1
  pkg_reset btop rocm-smi-lib
  run_pkg 'module_install btop' && pkg_calls "hwdata"
}
check "gpu names: existing btop installs get only missing packages, once, in both desktops (#590)" gpu_existing

gpu_batch() {
  local p
  for p in floating tiling; do
    pkg_reset
    run_pkg 'desktop_profile_modules() { echo btop; }; profile_batch_repo_install "$TEST_PROFILE"' "TEST_PROFILE=$p" || return 1
    pkg_calls "btop rocm-smi-lib hwdata" || return 1

    pkg_reset
    skip_btop=btop
    run_pkg 'desktop_profile_modules() { echo btop; }; for m in $(desktop_wanted_modules "$TEST_PROFILE"); do module_install "$m"; done; profile_batch_repo_install "$TEST_PROFILE"' "TEST_PROFILE=$p"
    local rc=$?
    skip_btop=
    (( rc == 0 )) && pkg_calls "" || return 1
  done
}
check "gpu names: both desktop batch installs add the packages; a skipped btop stays untouched (#590)" gpu_batch

gpu_dry() {
  pkg_reset btop
  run_pkg 'module_install btop' DEMIARCH_DRY_RUN=1 || return 1
  pkg_calls "" || return 1
  grep -qF 'would install from the repositories: rocm-smi-lib hwdata' "$pkgwork/out" || return 1
  run_pkg 'module_install btop' DEMIARCH_SKIP_PACKAGES=1 && pkg_calls ""
}
check "gpu names: dry run shows the packages; dry run and skip-packages install nothing (#590)" gpu_dry

printf '\n%d passed, %d failed\n' "$passed" "$failed"
(( failed == 0 ))

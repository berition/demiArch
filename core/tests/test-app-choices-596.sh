#!/usr/bin/env bash
# Installer app choices per category (#596). Offline: packages, services and AI tools are mocked.
# shellcheck disable=SC2030,SC2031,SC2034,SC2317,SC2329
set -euo pipefail
for name in ${!DEMIARCH_@}; do unset "$name"; done
unset HW_GPU_VENDORS
tests_directory=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
DEMIARCH_ROOT=$(cd "$tests_directory/.." && pwd)
export DEMIARCH_ROOT
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
mkdir -p "$work/home" "$work/bin" "$work/sys/sys/class/drm/card0/device"
export HOME="$work/home" DEMIARCH_DESTDIR="$work/dest" DEMIARCH_SYSROOT="$work/sys"
export DEMIARCH_STATE_FILE="$work/state.conf" DEMIARCH_LOCAL_CONF="$work/local.conf"
export PATH="$work/bin:$PATH"

# shellcheck source=core/lib/common.sh
source "$DEMIARCH_ROOT/lib/common.sh"
# shellcheck source=core/lib/packages.sh
source "$DEMIARCH_ROOT/lib/packages.sh"
# shellcheck source=core/lib/state.sh
source "$DEMIARCH_ROOT/lib/state.sh"
# shellcheck source=core/lib/wizard.sh
source "$DEMIARCH_ROOT/lib/wizard.sh"

passed=0 failed=0
check() {
  local name=$1; shift
  # Run outside an if so set -e stays active inside the subshell and the first failed
  # assertion fails the check.
  local rc=0
  set +e; ( set -e; "$@" ); rc=$?; set -e
  if ((rc == 0)); then echo "ok   $name"; passed=$((passed + 1))
  else echo "FAIL $name"; failed=$((failed + 1)); fi
}
equal() {
  if [[ $1 != "$2" ]]; then printf '  expected: %s\n  actual:   %s\n' "$1" "$2" >&2; return 1; fi
}
has() { [[ " $1 " == *" $2 "* ]]; }
not() { ! "$@"; }
configured() {
  config_home() { printf '%s' "$work/home"; }
  desktop_as_user() { "$@"; }
}
configured

# Record package operations instead of changing the system.
mock_packages() {
  mkdir -p "$work/dest/etc"
  printf '[multilib]\nInclude = /etc/pacman.d/mirrorlist\n' > "$work/dest/etc/pacman.conf"
  : > "$work/installed"
  : > "$work/calls"
  missing() {
    local p
    for p in "$@"; do grep -qxF -- "$p" "$work/installed" || printf '%s\n' "$p"; done
  }
  repo_install() {
    local p
    for p in "$@"; do
      echo "repo $p" >> "$work/calls"
      echo "$p" >> "$work/installed"
    done
  }
  aur_install() {
    echo "aur $* assume=${DEMIARCH_ASSUME_AUR:-}" >> "$work/calls"
    printf '%s\n' "$@" >> "$work/installed"
  }
  aur_vetted() { return 1; }
  aur_vetted_upgrade() { :; }
  aur_warning() { return 1; }
  systemctl() { echo "systemctl $*" >> "$work/calls"; [[ $1 == enable ]]; }
  as_root() { "$@"; }
  apply_links() { :; }
  HW_GPU_PACKAGES_32BIT=''
  hardware_ensure() { :; }
  ensure_multilib() { :; }
}

wizard_defaults() {
  unset WIZ_APPS_TICKED
  warnings=0
  wiz_menu() {
    if [[ $2 == 'Continue with some categories empty?' ]]; then
      warnings=$((warnings + 1)); WIZ_CHOICE=1
    fi
    return 0
  }
  wiz_screen_apps
  equal 0 "$warnings"
  local selected='' i id entry
  for i in $WIZ_APPS_TICKED; do selected+="${WIZ_APPS[i]%%|*} "; done
  equal 'brave-origin nvim ghostty nautilus btop ' "$selected"
  equal 'grok-bot spotify vesktop steam' "$WIZ_SKIP_APPS"
  equal '' "$WIZ_EXTRA_APPS"
  equal 30 "${#DEMIARCH_APP_CATALOG[@]}"
  for entry in "${DEMIARCH_APP_CATALOG[@]}"; do
    IFS='|' read -r id cat name source initial desc <<< "$entry"
    [[ -f $DEMIARCH_ROOT/packages/$id.conf && -n $desc ]] || return 1
    case $source in Official|AUR|Direct) ;; *) return 1 ;; esac
  done
}

empty_category_warning() {
  unset WIZ_APPS_TICKED
  calls=0
  wiz_menu() {
    calls=$((calls + 1))
    case $calls in
      1) WIZ_TICKED='1 2 3 6 8 10 ' ;;             # Chrome and Firefox replace Brave: no warning
      2) WIZ_TICKED='1 3 7 8 10 '; WIZ_CHOICE=0 ;; # unreachable after a valid first choice
    esac
  }
  wiz_screen_apps
  equal 1 "$calls"
  equal 'brave-origin grok-bot spotify vesktop steam' "$WIZ_SKIP_APPS"
  equal 'chrome firefox' "$WIZ_EXTRA_APPS"

  unset WIZ_APPS_TICKED
  WIZ_APPS_TICKED='0 3 6 8 10 '
  calls=0
  wiz_menu() {
    calls=$((calls + 1))
    case $calls in
      1) WIZ_TICKED='0 3 8 10 ' ;;
      2)
        [[ $2 == 'Continue with some categories empty?' ]] || return 1
        [[ $WIZ_MENU_SECTION_LINES == *Terminals* ]] || return 1
        WIZ_CHOICE=0 ;;
      3)
        equal '0 3 8 10 ' "$WIZ_TICKED"
        WIZ_TICKED='0 3 8 10 ' ;;
      4) [[ $2 == 'Continue with some categories empty?' ]] || return 1; WIZ_CHOICE=1 ;;
      *) return 1 ;;
    esac
  }
  wiz_screen_apps
  equal 4 "$calls"
  equal 'grok-bot spotify vesktop steam ghostty' "$WIZ_SKIP_APPS"
}

dry_install() {
  env -u DEMIARCH_LOCAL_CONF DEMIARCH_SYSROOT="$tests_directory/fixtures/kvm-virtual-machine/root" DEMIARCH_VIRT=kvm \
    DEMIARCH_DISKS=/dev/vda DEMIARCH_HOSTNAME=h DEMIARCH_USER=u DEMIARCH_TIMEZONE=UTC \
    DEMIARCH_LOCALE=en_US.UTF-8 DEMIARCH_KEYMAP=us DEMIARCH_PROFILE="${TEST_PROFILE:-floating}" "$@" \
    bash "$DEMIARCH_ROOT/install.sh" --dry-run --yes < /dev/null
}
plan_modules() {
  awk '/^ *modules:/ { p=1; sub(/^ *modules:/, ""); } p && /Official repositories,/ { exit }
       /^ *default apps turned off:/ { p=0 } p { print }' | tr -s ' \n' ' '
}

no_choices_keep_existing_apps() (
  local profile expected
  : > "$DEMIARCH_STATE_FILE"
  for profile in floating tiling; do
    expected=$(desktop_profile_modules "$profile")
    equal "$expected" "$(desktop_wanted_modules "$profile" | tr '\n' ' ' | sed 's/ $//')"
  done
  state_text DEMIARCH_PROFILE=floating DEMIARCH_SKIP_APPS="grok-bot spotify vesktop steam" > "$DEMIARCH_STATE_FILE"
  local before after
  before=$(desktop_profile_modules tiling)
  for app in grok-bot spotify vesktop steam; do before=" $before "; before=${before/ $app / }; done
  equal "$(xargs <<< "$before")" "$(desktop_wanted_modules tiling | xargs)"
  not desktop_has_app_choices
  desktop_finish_app_choices
  [[ ! -e $work/home/.local/state/demiarch/app-choices ]]
)

unattended_defaults() {
  local out profile app extra
  for profile in floating tiling; do
    out=$(TEST_PROFILE=$profile dry_install)
    modules=$(plan_modules <<< "$out")
    for app in brave-origin ghostty nautilus btop nvim; do has "$modules" "$app" || { echo "missing $app in $profile: $modules"; return 1; }; done
    for app in grok-bot spotify vesktop steam; do not has "$modules" "$app"; done
    for extra in $(desktop_extra_app_ids); do not has "$modules" "$extra"; done
    [[ $out != *'extra apps:'* ]]
  done
}

extra_apps_install() (
  mock_packages
  export DEMIARCH_SKIP_APPS='brave-origin grok-bot spotify vesktop steam ghostty'
  export DEMIARCH_EXTRA_APPS='firefox,kitty,chrome,firefox'
  local profile modules
  for profile in floating tiling; do
    modules=$(desktop_wanted_modules "$profile" | xargs)
    for app in firefox kitty chrome; do has "$modules" "$app"; done
    not has "$modules" gimp
  done
  [[ -z $(desktop_wanted_modules none) ]]
  state_text DEMIARCH_EXTRA_APPS="$(desktop_extra_apps)" DEMIARCH_SKIP_APPS="$DEMIARCH_SKIP_APPS" > "$work/extra-state"
  DEMIARCH_STATE_FILE=$work/extra-state
  unset DEMIARCH_EXTRA_APPS
  equal 'firefox kitty chrome' "$(desktop_extra_apps)"
  for app in $(desktop_extra_apps); do module_install "$app" > "$work/log"; done
  grep -qx 'repo firefox' "$work/calls"
  grep -qx 'repo kitty' "$work/calls"
  grep -qx 'aur google-chrome assume=1' "$work/calls"
  xdg-mime() {
    if [[ $1 == default ]]; then echo "mime $*" >> "$work/calls"; fi
  }
  desktop_finish_app_choices
  equal $'browser=chrome\nterminal=kitty' "$(cat "$work/home/.local/state/demiarch/app-choices")"
  grep -q 'mime default google-chrome.desktop' "$work/calls"
  rm -rf "$work/home/.local/state"

  local out
  out=$(dry_install DEMIARCH_EXTRA_APPS='micro thunar')
  modules=$(plan_modules <<< "$out")
  has "$modules" micro && has "$modules" thunar
  if dry_install DEMIARCH_EXTRA_APPS=unknown-app > "$work/log" 2>&1; then return 1; fi
  grep -q 'DEMIARCH_EXTRA_APPS can name' "$work/log"
)

ghostty_skip() (
  mock_packages
  export DEMIARCH_SKIP_APPS=ghostty
  local profile modules
  for profile in floating tiling; do
    modules=$(desktop_wanted_modules "$profile" | xargs)
    not has "$modules" ghostty
    has "$modules" fastfetch && has "$modules" screensaver
  done
  # Keep the real dependency chain, with unrelated module setup disabled.
  run_setup() { :; }
  DEMIARCH_SYSROOT=$work/sys profile_batch_repo_install floating > "$work/log"
  not grep -qx 'repo ghostty' "$work/calls"
  : > "$work/installed"; : > "$work/calls"
  module_install fastfetch > "$work/log"
  module_install screensaver > "$work/log"
  not grep -qx 'repo ghostty' "$work/calls"
  grep -qx 'repo fastfetch' "$work/calls"
  [[ $(module_repo_packages screensaver) == 'base-devel git jq' ]]

  : > "$work/installed"; : > "$work/calls"
  DEMIARCH_SKIP_APPS='' module_install fastfetch > "$work/log"
  grep -qx 'repo ghostty' "$work/calls"
  DEMIARCH_SKIP_APPS='' module_install screensaver > "$work/log"
  [[ $(DEMIARCH_SKIP_APPS='' module_repo_packages screensaver) == *ghostty* ]]

  # The Apps manager preserves the saved terminal choice when changing another app.
  eval "$(sed -n '/^skip_with() {/,/^need_app()/p' "$DEMIARCH_ROOT/tools/apps" | sed '$d')"
  APPS=$DEMIARCH_OPTIONAL_APPS
  has "$(skip_with btop)" ghostty
  has "$(skip_without btop)" ghostty
)

ollama_builds() (
  mock_packages
  export DEMIARCH_EXTRA_APPS=ollama
  local vendor expected
  for pair in 'nvidia:ollama-cuda' 'amd:ollama-rocm' 'intel:' 'nvidia amd:ollama-cuda'; do
    vendor=${pair%%:*}; expected=${pair#*:}
    HW_GPU_VENDORS=$vendor
    : > "$work/installed"; : > "$work/calls"
    module_install ollama > "$work/log"
    grep -qx 'repo ollama' "$work/calls"
    equal "$expected" "$(awk '/^repo ollama-/ { sub(/^repo /, ""); print }' "$work/calls")"
    grep -qx 'systemctl enable ollama.service' "$work/calls"
  done
)

hermes_config() (
  mock_packages
  cat > "$work/bin/ollama" <<'MOCK'
#!/usr/bin/env bash
printf 'ollama %s\n' "$*" >> "$HERMES_TEST_CALLS"
MOCK
  chmod +x "$work/bin/ollama"
  export HERMES_TEST_CALLS=$work/calls
  curl() { [[ " $* " == *'http://127.0.0.1:11434/api/tags'* ]]; }
  desktop_vendor_install() {
    echo "vendor $1" >> "$work/calls"
    mkdir -p "$work/home/.hermes/hermes-agent"
    printf 'model:\n  default: ""\n  provider: auto\nagent:\n  max_turns: 20\n' > "$work/home/.hermes/config.yaml"
  }
  export DEMIARCH_EXTRA_APPS='ollama hermes'
  HW_GPU_VENDORS=amd
  printf '%s\n' 8589934592 > "$work/sys/sys/class/drm/card0/device/mem_info_vram_total"
  desktop_hermes_setup > "$work/log"
  desktop_ollama_setup > "$work/log"
  equal 1 "$(grep -c '^ollama pull qwen3.5:9b$' "$work/calls")"
  grep -q '^ollama create demiarch-local ' "$work/calls"
  grep -qx 'PARAMETER num_ctx 65536' "$work/home/.local/state/demiarch/Modelfile"
  local cfg=$work/home/.hermes/config.yaml line
  for line in '  default: demiarch-local' '  provider: custom' '  base_url: http://127.0.0.1:11434/v1' \
    '  ollama_num_ctx: 65536' '  context_length: 65536' '  max_turns: 20'; do
    grep -qxF "$line" "$cfg"
  done
  printf 'model:\n  default: my-model\n  provider: custom\n' > "$cfg"
  desktop_hermes_point_model "$cfg"
  grep -qx '  default: my-model' "$cfg"

  printf '%s\n' 4294967296 > "$work/sys/sys/class/drm/card0/device/mem_info_vram_total"
  equal qwen3.5:4b "$(desktop_local_model)"
  rm "$work/home/.local/state/demiarch/hermes-local-model"
  : > "$work/calls"
  DEMIARCH_EXTRA_APPS=hermes desktop_hermes_local_model
  [[ ! -s $work/calls ]]
  rm -rf "$work/home/.hermes" "$work/home/.local"
)

check "wizard defaults match the requested category choices" wizard_defaults
check "an empty default category warns and allows going back or continuing" empty_category_warning
check "existing installs without choices keep their apps" no_choices_keep_existing_apps
check "unattended installs without choices keep the default apps" unattended_defaults
check "chosen extra apps are installed and saved" extra_apps_install
check "skipping Ghostty also skips its dependent package installations" ghostty_skip
check "Ollama selects CUDA, ROCm or CPU and enables its service" ollama_builds
check "Hermes gets a local model with a 64K context" hermes_config

# Changing the saved choices reloads a live Hyprland session, so key bindings follow at once (#643).
reload_after_choice_change() (
  unset DEMIARCH_DESTDIR HYPRLAND_INSTANCE_SIGNATURE
  mkdir -p "$work/reload-bin" "$work/home/.local/state/demiarch"
  cat > "$work/reload-bin/hyprctl" <<'STUB'
#!/usr/bin/env bash
printf '%s\n' "$*" >> "$HYPRCTL_CALLS"
exit "${HYPRCTL_RC:-0}"
STUB
  chmod +x "$work/reload-bin/hyprctl"
  export PATH="$work/reload-bin:$PATH" HYPRCTL_CALLS="$work/hyprctl-calls"
  : > "$HYPRCTL_CALLS"
  local choices=$work/home/.local/state/demiarch/app-choices calls
  calls() { wc -l < "$HYPRCTL_CALLS" | tr -d ' '; }

  # Changed in a live session: one reload.
  export HYPRLAND_INSTANCE_SIGNATURE=test-session
  export DEMIARCH_SKIP_APPS='nautilus' DEMIARCH_EXTRA_APPS='thunar'
  desktop_write_app_choices
  grep -qx 'files=thunar' "$choices"
  equal 1 "$(calls)"
  equal reload "$(cat "$HYPRCTL_CALLS")"

  # Unchanged: no reload.
  desktop_write_app_choices
  equal 1 "$(calls)"

  # Changed back to the defaults, which removes the file: one reload.
  unset DEMIARCH_SKIP_APPS DEMIARCH_EXTRA_APPS
  desktop_write_app_choices
  [[ ! -e $choices ]]
  equal 2 "$(calls)"
  # Already at the defaults and no file: nothing changed, no reload.
  desktop_write_app_choices
  equal 2 "$(calls)"

  # No live session: no reload.
  unset HYPRLAND_INSTANCE_SIGNATURE
  export DEMIARCH_SKIP_APPS='nautilus' DEMIARCH_EXTRA_APPS='thunar'
  desktop_write_app_choices
  grep -qx 'files=thunar' "$choices"
  equal 2 "$(calls)"

  # Dry run, or another root in DEMIARCH_DESTDIR: no reload.
  export HYPRLAND_INSTANCE_SIGNATURE=test-session
  unset DEMIARCH_SKIP_APPS DEMIARCH_EXTRA_APPS
  DEMIARCH_DRY_RUN=1 desktop_write_app_choices >/dev/null
  [[ -e $choices ]]
  DEMIARCH_DESTDIR=$work/dest desktop_write_app_choices
  [[ ! -e $choices ]]
  equal 2 "$(calls)"

  # A failed reload does not fail the write.
  export DEMIARCH_SKIP_APPS='nautilus' DEMIARCH_EXTRA_APPS='thunar' HYPRCTL_RC=1
  desktop_write_app_choices
  grep -qx 'files=thunar' "$choices"
  equal 3 "$(calls)"
)

check "changed app choices reload a live Hyprland session" reload_after_choice_change

printf '\n%d passed, %d failed\n' "$passed" "$failed"
(( failed == 0 ))

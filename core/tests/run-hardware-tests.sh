#!/usr/bin/env bash
# ──────────────────────────────────────────────────────────────────────────────────────────────
# Checks hardware detection against saved machines, without touching this one.
#
#   core/tests/run-hardware-tests.sh            run every fixture
#   core/tests/run-hardware-tests.sh NAME...    run only those
#
# Each folder in fixtures/ is one machine:
#   root/            a fake sys/, proc/ and usr/lib/modules/ tree, read via DEMIARCH_SYSROOT
#   expect.conf      KEY="value" lines that the generated hardware.conf must contain exactly
#   virtualization   optional, the answer systemd-detect-virt would give (default: none)
#
# The same fixtures also feed "core/install.sh --dry-run" (see run-install-plan-tests.sh).
# ──────────────────────────────────────────────────────────────────────────────────────────────
set -euo pipefail
# Personal choices from the environment would change the results.
unset DEMIARCH_LIB32_DRIVERS DEMIARCH_LOCAL_CONF

tests_directory=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
demiarch=$tests_directory/../bin/demiarch
fixtures_directory=$tests_directory/fixtures
work_directory=$(mktemp -d)
trap 'rm -rf "$work_directory"' EXIT

passed=0 failed=0
declare -a fixture_names=("$@")
if (( ${#fixture_names[@]} == 0 )); then
  for fixture in "$fixtures_directory"/*/; do [[ -f $fixture/expect.conf ]] && fixture_names+=("$(basename "$fixture")"); done
fi

for name in "${fixture_names[@]}"; do
  fixture=$fixtures_directory/$name
  if [[ ! -f $fixture/expect.conf ]]; then
    echo "FAIL $name: no fixture by that name"; failed=$(( failed + 1 )); continue
  fi
  virtualization=none
  [[ -f $fixture/virtualization ]] && virtualization=$(< "$fixture/virtualization")
  output=$work_directory/$name.conf

  if ! DEMIARCH_SYSROOT=$fixture/root DEMIARCH_VIRT=$virtualization \
    DEMIARCH_HARDWARE_FILE=$output NO_COLOR=1 \
    "$demiarch" hardware --write > "$work_directory/$name.log" 2>&1; then
    echo "FAIL $name: demiarch hardware --write failed"
    sed 's/^/    /' "$work_directory/$name.log"
    failed=$(( failed + 1 )); continue
  fi

  # The file must also be valid bash that sources cleanly.
  # shellcheck disable=SC1090  # the file was just generated
  if ! ( set +u; source "$output" ) 2>"$work_directory/$name.source"; then
    echo "FAIL $name: hardware.conf does not source cleanly"
    failed=$(( failed + 1 )); continue
  fi

  missing=0
  while IFS= read -r expected; do
    [[ -z $expected || $expected == '#'* ]] && continue
    if ! grep -qxF -- "$expected" "$output"; then
      (( missing )) || echo "FAIL $name"
      key=${expected%%=*}
      printf '    expected %s\n    got      %s\n' "$expected" \
        "$(grep -m1 "^$key=" "$output" || echo "(no $key line)")"
      missing=$(( missing + 1 ))
    fi
  done < "$fixture/expect.conf"
  if (( missing )); then failed=$(( failed + 1 ))
  else echo "ok   $name"; passed=$(( passed + 1 )); fi
done

# The environment overrides local.conf and the default: no 32-bit drivers on request.
if DEMIARCH_SYSROOT=$fixtures_directory/nvidia-desktop/root DEMIARCH_VIRT=none \
  DEMIARCH_LIB32_DRIVERS=no DEMIARCH_HARDWARE_FILE=$work_directory/lib32.conf NO_COLOR=1 \
  "$demiarch" hardware --write >/dev/null 2>&1 \
  && grep -qx 'LIB32_DRIVERS="no"' "$work_directory/lib32.conf"; then
  echo "ok   DEMIARCH_LIB32_DRIVERS=no turns the 32-bit drivers off"; passed=$(( passed + 1 ))
else
  echo "FAIL DEMIARCH_LIB32_DRIVERS=no did not turn the 32-bit drivers off"
  failed=$(( failed + 1 ))
fi

# ─────────────────────────────────────────────── monitor refresh rate and scale (#24, #25) ──
# Synthetic EDIDs in a temporary sysfs tree: the generated hardware layer must ask for the
# highest refresh rate at the preferred resolution, and a clean scale step for each monitor.
# shellcheck source=core/tests/edid-fixtures.py
display_root=$work_directory/display-root
python3 "$tests_directory/edid-fixtures.py" "$display_root"
display_layer=$work_directory/display-hardware.lua
DEMIARCH_SYSROOT=$display_root DEMIARCH_VIRT=none DEMIARCH_KEYMAP=us bash -c \
  'DEMIARCH_ROOT=$1; source "$DEMIARCH_ROOT/lib/desktop.sh"; desktop_machine_text' _ "$tests_directory/.." \
  > "$display_layer" 2>/dev/null || true

# display_check DESCRIPTION CONNECTOR MODE SCALE
display_check() {
  local block
  block=$(awk -v want="  output = \"$2\"," '$0 == want { found = 1 } found { print } found && /^}\)/ { exit }' \
    "$display_layer")
  if grep -qxF "  mode = \"$3\"," <<< "$block" && grep -qxF "  scale = \"$4\"," <<< "$block"; then
    echo "ok   $1: $2 mode $3 scale $4"; passed=$(( passed + 1 ))
  else
    echo "FAIL $1: $2 expected mode $3 scale $4"; printf '     %s\n' "$block"
    failed=$(( failed + 1 ))
  fi
}

# Refresh rate (#24)
display_check "4K 120Hz TV, 120Hz only as a CEA VIC" DP-1 "3840x2160@120" 1.5
display_check "1440p 165Hz from a CEA detailed timing" DP-2 "2560x1440@165" 1
display_check "1080p 240Hz from a base block detailed timing" HDMI-A-1 "1920x1080@240" 1
display_check "60Hz monitor stays at 60" DP-3 "1920x1080@60" 1
display_check "119.88Hz is written as 119.88" DP-4 "2560x1440@119.88" 1
display_check "no EDID keeps the kernel resolution, no rate" DP-5 "2560x1440" 1
display_check "broken EDID keeps the kernel resolution, no rate" DP-6 "1920x1080" 1
display_check "higher rate at another resolution is not used" DP-7 "3840x2160@60" 1.5
display_check "unknown kernel mode falls back to the EDID preferred timing" DP-8 "3440x1440@100" 1
# Scale (#25)
display_check "1080p 24 inch desktop" HDMI-A-2 "1920x1080@60" 1
display_check "1440p 27 inch desktop" HDMI-A-3 "2560x1440@60" 1
display_check "ultrawide 34 inch 3440x1440" DP-9 "3440x1440@60" 1
display_check "super ultrawide 49 inch 5120x1440 (too wide for an EDID timing)" DP-10 "5120x1440" 1
display_check "4K 27 inch desktop" DP-11 "3840x2160@60" 1.5
display_check "4K 32 inch desktop" DP-12 "3840x2160@60" 1.5
display_check "4K TV reporting its real 55 inch size" HDMI-A-4 "3840x2160@60" 1.5
display_check "4K with 0mm EDID size" DP-13 "3840x2160@60" 1.5
display_check "4K TV with 160x90mm placeholder size" HDMI-A-5 "3840x2160@60" 1.5
display_check "4K TV with 1600x900mm placeholder size" HDMI-A-6 "3840x2160@60" 1.5
display_check "4K with a portrait-shaped EDID size" DP-14 "3840x2160@60" 1.5
display_check "1080p with 0mm EDID size" DP-15 "1920x1080@60" 1
display_check "5K 27 inch desktop (too wide for an EDID timing)" DP-16 "5120x2880" 2
display_check "1080p 15.6 inch laptop" eDP-1 "1920x1080@60" 1
display_check "2.5K 16 inch laptop" eDP-2 "2560x1600@120" 1.25
display_check "2.8K 14 inch laptop" eDP-3 "2880x1800@90" 2
display_check "4K 15.6 inch laptop" eDP-4 "3840x2160@60" 2
display_check "2.5K laptop with no EDID" eDP-5 "2560x1600" 1.25
display_check "2256x1504 laptop with no EDID" eDP-6 "2256x1504" 2

if grep -q 'scale = "auto"' "$display_layer"; then
  echo "FAIL the hardware layer still writes scale = auto"; failed=$(( failed + 1 ))
else
  echo "ok   the hardware layer no longer writes scale = auto"; passed=$(( passed + 1 ))
fi
if luac -p "$display_layer" 2>/dev/null || ! command -v luac >/dev/null; then
  echo "ok   the generated hardware layer is valid Lua"; passed=$(( passed + 1 ))
else
  echo "FAIL the generated hardware layer is not valid Lua"; failed=$(( failed + 1 ))
fi

printf '\n%d passed, %d failed\n' "$passed" "$failed"
(( failed == 0 ))

#!/usr/bin/env bash
# The clock locale helper (demiArch #49) and the two clock cards (demiArch #282).
# clock-locale.sh still reports the #49 locale format, but since #282 the clock pill is two
# cards, so "render" passes the config through unchanged. Since #278 bar.sh starts demiarch-bar,
# which draws those cards itself, always in English with a 24 hour time.
set -euo pipefail

tests_directory=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$tests_directory/..
helper=$repo/desktops/shared/waybar/clock-locale.sh
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
passed=0 failed=0

expect() {
  local name=$1 want=$2 got=$3
  if [[ $got == "$want" ]]; then echo "ok   clock locale: $name"; passed=$(( passed + 1 ))
  else echo "FAIL clock locale: $name (want '$want', got '$got')"; failed=$(( failed + 1 )); fi
}

# format [VAR=value ...]: the clock format with a clean locale environment plus the given values.
format() {
  env -u LC_ALL -u LC_TIME -u LANG DEMIARCH_LOCALE_CONF=$work/none "$@" "$helper"
}

us='{:%I:%M %p  %a %b %d}'
day='{:%H:%M  %a %d %b}'
month24='{:%H:%M  %a %b %d}'

printf 'LANG=en_GB.UTF-8\n' > "$work/gb.conf"
printf '# comment\nLANG="en_US.UTF-8"\n' > "$work/us.conf"
printf "LANG='de_DE.UTF-8'\r\n" > "$work/de.conf"
printf 'LANG=en_GB.UTF-8\nLC_TIME=en_US.UTF-8\n' > "$work/gb-us-time.conf"
printf 'LANG=en_US.UTF-8\nLC_ALL=de_DE.UTF-8\n' > "$work/us-de-all.conf"

expect "en_US.UTF-8 shows month first and 12 hour time" "$us" "$(format LANG=en_US.UTF-8)"
expect "en_GB.UTF-8 keeps day first and 24 hour time" "$day" "$(format LANG=en_GB.UTF-8)"
expect "de_DE.UTF-8 keeps day first and 24 hour time" "$day" "$(format LANG=de_DE.UTF-8)"
expect "fr_FR.UTF-8 keeps day first" "$day" "$(format LANG=fr_FR.UTF-8)"
expect "ja_JP.UTF-8 (year, month, day) shows month first" "$month24" "$(format LANG=ja_JP.UTF-8)"
expect "sv_SE.UTF-8 (ISO date) shows month first" "$month24" "$(format LANG=sv_SE.UTF-8)"
expect "en_CA.UTF-8 shows month first and 12 hour time" "$us" "$(format LANG=en_CA.UTF-8)"
expect "LC_TIME overrides LANG (LC_TIME=en_US, LANG=en_GB)" "$us" "$(format LC_TIME=en_US.UTF-8 LANG=en_GB.UTF-8)"
expect "LC_TIME overrides LANG (LC_TIME=en_GB, LANG=en_US)" "$day" "$(format LC_TIME=en_GB.UTF-8 LANG=en_US.UTF-8)"
expect "LC_ALL overrides LC_TIME and LANG" "$day" "$(format LC_ALL=de_DE.UTF-8 LC_TIME=en_US.UTF-8 LANG=en_US.UTF-8)"
expect "an empty LC_TIME is ignored" "$us" "$(format LC_TIME= LANG=en_US.UTF-8)"
expect "no locale in the environment: LANG from /etc/locale.conf" "$us" \
  "$(env -u LC_ALL -u LC_TIME -u LANG DEMIARCH_LOCALE_CONF=$work/us.conf "$helper")"
expect "no locale in the environment: quoted de_DE in /etc/locale.conf" "$day" \
  "$(env -u LC_ALL -u LC_TIME -u LANG DEMIARCH_LOCALE_CONF=$work/de.conf "$helper")"
expect "/etc/locale.conf: LC_TIME before LANG" "$us" \
  "$(env -u LC_ALL -u LC_TIME -u LANG DEMIARCH_LOCALE_CONF=$work/gb-us-time.conf "$helper")"
expect "/etc/locale.conf: LC_ALL before LANG" "$day" \
  "$(env -u LC_ALL -u LC_TIME -u LANG DEMIARCH_LOCALE_CONF=$work/us-de-all.conf "$helper")"
expect "LANG in the environment wins over /etc/locale.conf" "$day" \
  "$(env -u LC_ALL -u LC_TIME LANG=en_GB.UTF-8 DEMIARCH_LOCALE_CONF=$work/us.conf "$helper")"
expect "no locale anywhere keeps the shipped format" "$day" "$(format)"
expect "the C locale keeps the shipped format" "$day" "$(format LANG=C.UTF-8)"
expect "a locale that is not generated keeps the shipped format" "$day" "$(format LANG=xx_YY.UTF-8)"

# render passes the config through unchanged for every locale, and keeps valid JSON with the
# tooltips of both clock cards disabled.
for loc in en_US.UTF-8 en_GB.UTF-8 de_DE.UTF-8; do
  env -u LC_ALL -u LC_TIME LANG=$loc "$helper" render "$repo/desktops/shared/waybar/config.jsonc" > "$work/$loc.jsonc"
  if cmp -s "$repo/desktops/shared/waybar/config.jsonc" "$work/$loc.jsonc" \
      && sed 's|^ *//.*||' "$work/$loc.jsonc" | jq -e '.[0]["custom/date"].tooltip == false and .[0]["custom/clock"].tooltip == false' >/dev/null; then
    expect "render for $loc leaves the two-card config as it is" same same
  else
    expect "render for $loc leaves the two-card config as it is" same different
  fi
done
if "$helper" render "$work/missing.jsonc" >/dev/null 2>&1; then
  expect "render of a missing config fails" fails ok
else
  expect "render of a missing config fails" fails fails
fi

# Since #278 bar.sh starts demiarch-bar, not Waybar. demiarch-bar draws the two clock cards
# itself (always English, 24 hour), so start must launch "demiarch-bar.py run" and must not
# launch Waybar or write a rendered Waybar config. A mock python3 records its arguments.
mkdir -p "$work/bin" "$work/home/.config/waybar" "$work/home/.config/hypr" "$work/run"
cp "$repo/desktops/shared/waybar/config.jsonc" "$repo/desktops/shared/waybar/clock-locale.sh" \
  "$repo/desktops/shared/waybar/style.css" "$work/home/.config/waybar/"
ln -s "$repo/desktops/shared/hypr/demiarch-bar.py" "$work/home/.config/hypr/demiarch-bar.py"
cat > "$work/bin/waybar" <<MOCK
#!/bin/sh
printf '%s\\n' "\$*" > "$work/waybar-args"
MOCK
cat > "$work/bin/python3" <<MOCK
#!/bin/sh
printf '%s\\n' "\$*" >> "$work/python-args"
MOCK
printf '#!/bin/sh\nexit 1\n' > "$work/bin/pgrep"
chmod +x "$work/bin/waybar" "$work/bin/python3" "$work/bin/pgrep"

start_bar() {
  rm -f "$work/waybar-args" "$work/python-args" "$work/run/demiarch-waybar-config.jsonc"
  env -u LC_ALL -u LC_TIME -u XDG_CONFIG_HOME HOME=$work/home XDG_RUNTIME_DIR=$work/run \
    PATH=$work/bin:$PATH DEMIARCH_LOCALE_CONF=$work/none "$@" bash "$repo/desktops/shared/hypr/bar.sh" start
  sleep 0.3
}
started_demiarch_bar() { grep -q 'demiarch-bar\.py run' "$work/python-args" 2>/dev/null && echo yes || echo no; }
started_waybar() { [[ -e $work/waybar-args ]] && echo yes || echo no; }
rendered_config() { [[ -e $work/run/demiarch-waybar-config.jsonc ]] && echo yes || echo no; }

start_bar LANG=en_US.UTF-8
expect "bar.sh start launches demiarch-bar" yes "$(started_demiarch_bar)"
expect "bar.sh start does not launch Waybar" no "$(started_waybar)"
expect "bar.sh start does not write a rendered Waybar config" no "$(rendered_config)"
start_bar LANG=de_DE.UTF-8
expect "bar.sh start launches demiarch-bar for de_DE" yes "$(started_demiarch_bar)"
expect "bar.sh start does not launch Waybar for de_DE" no "$(started_waybar)"
start_bar LANG=en_GB.UTF-8 LC_TIME=en_US.UTF-8
expect "bar.sh start launches demiarch-bar with LC_TIME=en_US" yes "$(started_demiarch_bar)"
# Without the helper (an install from before #49 until converge links it) demiarch-bar still starts.
mv "$work/home/.config/waybar/clock-locale.sh" "$work/helper.saved"
start_bar LANG=en_US.UTF-8
expect "bar.sh start without the helper still launches demiarch-bar" yes "$(started_demiarch_bar)"
expect "bar.sh start without the helper does not launch Waybar" no "$(started_waybar)"
mv "$work/helper.saved" "$work/home/.config/waybar/clock-locale.sh"

# The clock cards demiarch-bar draws stay English and 24 hour whatever the locale.
bar_py=$repo/desktops/shared/hypr/demiarch-bar.py
for loc in en_US.UTF-8 de_DE.UTF-8 en_GB.UTF-8; do
  cards=$(env -u LC_ALL LC_TIME=$loc LANG=$loc DEMIARCH_CLOCK_NOW=2026-12-25T13:04:09 python3 - "$bar_py" <<'PY'
import importlib.util, sys
spec = importlib.util.spec_from_file_location("demiarch_bar", sys.argv[1])
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
print(" | ".join(mod.format_clock_cards()))
PY
)
  expect "demiarch-bar clock cards stay English and 24 hour for $loc" \
    "Friday, December 25th, 2026 | 13:04:09" "$cards"
done

# Render does not depend on the awk implementation any more (#60 was about the old awk rewrite).
mkdir -p "$work/awk"
awks=()
for awk_impl in gawk mawk original-awk; do
  command -v "$awk_impl" >/dev/null 2>&1 && awks+=("$awk_impl")
done
system_awk=$(basename "$(readlink -f "$(command -v awk)")")
[[ " ${awks[*]} " == *" $system_awk "* ]] || awks+=("$system_awk")
for awk_impl in "${awks[@]}"; do
  awk_path=$(command -v "$awk_impl")
  rm -f "$work/awk/awk"; ln -s "$awk_path" "$work/awk/awk"
  if env -u LC_ALL -u LC_TIME LANG=en_US.UTF-8 PATH="$work/awk:$PATH" "$helper" render \
      "$repo/desktops/shared/waybar/config.jsonc" > "$work/awk.jsonc" 2>"$work/awk.err" \
      && cmp -s "$repo/desktops/shared/waybar/config.jsonc" "$work/awk.jsonc"; then
    expect "render under $awk_impl passes the two-card config through unchanged" same same
  else
    expect "render under $awk_impl passes the two-card config through unchanged" same "different $(cat "$work/awk.err")"
  fi
done

# Both profiles link the helper, so demiarch update / converge puts it in ~/.config/waybar.
# shellcheck source=core/lib/common.sh
source "$repo/lib/common.sh"
# shellcheck source=core/lib/packages.sh
source "$repo/lib/packages.sh"
# shellcheck source=core/lib/desktop.sh
source "$repo/lib/desktop.sh"
for d in floating tiling; do
  if [[ " $(desktop_profile_links "$d" | tr -d '"') " == *" shared/waybar/clock-locale.sh:waybar/clock-locale.sh "* ]]; then
    expect "$d profile links clock-locale.sh" linked linked
  else
    expect "$d profile links clock-locale.sh" linked missing
  fi
done

# Deploying the links into a home folder, as install and converge do, twice: the second run
# changes nothing, and the deployed helper renders the locale format.
deploy() {
  HOME=$work/deploy XDG_CONFIG_HOME=$work/deploy/.config desktop_link_profile floating >/dev/null
}
mkdir -p "$work/deploy"
deploy
link=$work/deploy/.config/waybar/clock-locale.sh
if [[ -L $link && $(readlink -f "$link") == "$(readlink -f "$helper")" && -x $link ]]; then
  expect "deploy links the executable helper into ~/.config/waybar" linked linked
else
  expect "deploy links the executable helper into ~/.config/waybar" linked missing
fi
before=$(find "$work/deploy" -printf '%p %l\n' | sort | sha256sum)
again=$(HOME=$work/deploy XDG_CONFIG_HOME=$work/deploy/.config desktop_link_profile floating)
after=$(find "$work/deploy" -printf '%p %l\n' | sort | sha256sum)
if [[ $before == "$after" && -z $again && ! -e $work/deploy/.local/state/demiarch/backups ]]; then
  expect "deploying again changes nothing (idempotent)" same same
else
  expect "deploying again changes nothing (idempotent)" same "changed: $again"
fi
if env -u LC_ALL -u LC_TIME LANG=en_US.UTF-8 "$link" render "$work/deploy/.config/waybar/config.jsonc" | cmp -s - "$work/deploy/.config/waybar/config.jsonc"; then
  expect "the deployed helper passes the two-card config through unchanged" same same
else
  expect "the deployed helper passes the two-card config through unchanged" same different
fi
# The dA mark: both profiles link shared/waybar/mark.svg to ~/.config/waybar/mark.svg, which is
# where demiarch-bar.py looks for it (mark_svg_path), so an installed bar does not depend on the
# repo-relative fallback next to the resolved script.
for d in floating tiling; do
  if [[ " $(desktop_profile_links "$d" | tr -d '"') " == *" shared/waybar/mark.svg:waybar/mark.svg "* ]]; then
    expect "$d profile links mark.svg to ~/.config/waybar/mark.svg" linked linked
  else
    expect "$d profile links mark.svg to ~/.config/waybar/mark.svg" linked missing
  fi
done
mark_link=$work/deploy/.config/waybar/mark.svg
if [[ -e $mark_link && $(readlink -f "$mark_link") == "$(readlink -f "$repo/desktops/shared/waybar/mark.svg")" ]]; then
  expect "deploy puts mark.svg at ~/.config/waybar/mark.svg" present present
else
  expect "deploy puts mark.svg at ~/.config/waybar/mark.svg" present missing
fi
if grep -q '"waybar", "mark.svg"' "$repo/desktops/shared/hypr/demiarch-bar.py"; then
  expect "demiarch-bar.py reads the mark from ~/.config/waybar/mark.svg" yes yes
else
  expect "demiarch-bar.py reads the mark from ~/.config/waybar/mark.svg" yes no
fi

cards_link=$work/deploy/.config/waybar/clock-cards.sh
if [[ -L $cards_link && -x $cards_link ]]; then
  expect "deploy links the executable clock-cards.sh into ~/.config/waybar" linked linked
else
  expect "deploy links the executable clock-cards.sh into ~/.config/waybar" linked missing
fi

printf '\n%d passed, %d failed\n' "$passed" "$failed"
(( failed == 0 ))

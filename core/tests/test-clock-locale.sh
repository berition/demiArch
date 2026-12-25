#!/usr/bin/env bash
# The Waybar clock follows the user's locale (demiArch #49): clock-locale.sh picks the date order
# and 12/24 hour time, and bar.sh starts Waybar with a config rendered for the locale.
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

# render changes only the clock format and keeps valid JSON with the clock tooltip disabled.
env -u LC_ALL -u LC_TIME LANG=en_US.UTF-8 "$helper" render "$repo/desktops/shared/waybar/config.jsonc" > "$work/us.jsonc"
if { diff "$repo/desktops/shared/waybar/config.jsonc" "$work/us.jsonc" || true; } | grep -c '^[<>]' | grep -qx 2 \
    && grep -q "\"format\": \"$us\"" "$work/us.jsonc" \
    && clock=$(sed -n '/^    "clock": {/,/^    },/p' "$work/us.jsonc") && grep -q '"tooltip": false' <<<"$clock" && ! grep -q 'tooltip-format' <<<"$clock" \
    && sed 's|^ *//.*||' "$work/us.jsonc" | jq empty; then
  expect "render for en_US changes only the clock format" same same
else
  expect "render for en_US changes only the clock format" same different
fi
env -u LC_ALL -u LC_TIME LANG=en_GB.UTF-8 "$helper" render "$repo/desktops/shared/waybar/config.jsonc" > "$work/gb.jsonc"
if cmp -s "$repo/desktops/shared/waybar/config.jsonc" "$work/gb.jsonc"; then
  expect "render for en_GB leaves the shipped config as it is" same same
else
  expect "render for en_GB leaves the shipped config as it is" same different
fi

# bar.sh start renders the config and starts Waybar with it (a mock waybar records its arguments).
mkdir -p "$work/bin" "$work/home/.config/waybar" "$work/run"
cp "$repo/desktops/shared/waybar/config.jsonc" "$repo/desktops/shared/waybar/clock-locale.sh" \
  "$repo/desktops/shared/waybar/style.css" "$work/home/.config/waybar/"
cat > "$work/bin/waybar" <<MOCK
#!/bin/sh
printf '%s\\n' "\$*" > "$work/args"
MOCK
printf '#!/bin/sh\nexit 1\n' > "$work/bin/pgrep"
chmod +x "$work/bin/waybar" "$work/bin/pgrep"

start_bar() {
  rm -f "$work/args" "$work/run/demiarch-waybar-config.jsonc"
  env -u LC_ALL -u LC_TIME -u XDG_CONFIG_HOME HOME=$work/home XDG_RUNTIME_DIR=$work/run \
    PATH=$work/bin:$PATH DEMIARCH_LOCALE_CONF=$work/none "$@" bash "$repo/desktops/shared/hypr/bar.sh" start
  sleep 0.3
}
clock_in_rendered() { grep -A1 '^    "clock": {' "$work/run/demiarch-waybar-config.jsonc" | grep -o '"format": "[^"]*"' || true; }

start_bar LANG=en_US.UTF-8
expect "bar.sh start passes the rendered config and the style to Waybar" \
  "-c $work/run/demiarch-waybar-config.jsonc -s $work/home/.config/waybar/style.css" "$(cat "$work/args" 2>/dev/null)"
expect "bar.sh start renders the en_US clock" "\"format\": \"$us\"" "$(clock_in_rendered)"
start_bar LANG=de_DE.UTF-8
expect "bar.sh start renders the de_DE clock" "\"format\": \"$day\"" "$(clock_in_rendered)"
start_bar LANG=en_GB.UTF-8 LC_TIME=en_US.UTF-8
expect "bar.sh start follows LC_TIME over LANG" "\"format\": \"$us\"" "$(clock_in_rendered)"
# A locale change shows after the bar starts again: the same rendered file is rewritten.
start_bar LANG=en_US.UTF-8
start_bar LANG=en_GB.UTF-8
expect "bar.sh start renders again for a changed locale" "\"format\": \"$day\"" "$(clock_in_rendered)"
# Without the helper (an install from before #49 until converge links it) Waybar starts as before.
mv "$work/home/.config/waybar/clock-locale.sh" "$work/helper.saved"
start_bar LANG=en_US.UTF-8
expect "bar.sh start without the helper starts Waybar with its own config" "" "$(cat "$work/args" 2>/dev/null)"
mv "$work/helper.saved" "$work/home/.config/waybar/clock-locale.sh"

# Arch ships GNU gawk as awk (#60): gawk refuses an awk variable named "default", and sub()
# would treat "{" in the shipped format as a regex. Render with each awk installed.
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
  if env -u LC_ALL -u LC_TIME LANG=en_US.UTF-8 PATH=$work/awk:$PATH "$helper" render \
      "$repo/desktops/shared/waybar/config.jsonc" > "$work/awk.jsonc" 2>"$work/awk.err" \
      && { diff "$repo/desktops/shared/waybar/config.jsonc" "$work/awk.jsonc" || true; } | grep -c '^[<>]' | grep -qx 2 \
      && grep -q "\"format\": \"$us\"" "$work/awk.jsonc"; then
    expect "render under $awk_impl sets the en_US clock and changes nothing else" same same
  else
    expect "render under $awk_impl sets the en_US clock and changes nothing else" same "different $(cat "$work/awk.err")"
  fi
  rm -f "$work/args" "$work/run/demiarch-waybar-config.jsonc"
  env -u LC_ALL -u LC_TIME -u XDG_CONFIG_HOME HOME=$work/home XDG_RUNTIME_DIR=$work/run \
    PATH=$work/awk:$work/bin:$PATH DEMIARCH_LOCALE_CONF=$work/none LANG=en_US.UTF-8 bash "$repo/desktops/shared/hypr/bar.sh" start
  sleep 0.3
  expect "bar.sh start under $awk_impl passes the rendered config to Waybar" \
    "-c $work/run/demiarch-waybar-config.jsonc -s $work/home/.config/waybar/style.css" "$(cat "$work/args" 2>/dev/null)"
  expect "bar.sh start under $awk_impl renders the en_US clock" "\"format\": \"$us\"" "$(clock_in_rendered)"
done
if command -v gawk >/dev/null; then
  expect "gawk was available, so render ran under GNU awk" yes yes
else
  echo "note clock locale: gawk is not installed; render was not tested under GNU awk"
fi

# The replacement is literal: "{" and "&" in either string are plain characters.
# Run the awk program from render() itself with crafted values, under each awk.
render_awk=$(awk '/^render\(\) \{/ { r = 1 } r && /^  awk / { a = 1; next } a && /src/ { exit } a { print }' "$helper")
literal_src=$'before\n    "format": "{:%H:%M  %a %d %b}",\n    "x": "{:%H:%M  %a %d %b}"\nafter'
literal_fmt='{:%I:%M & %p {x}}'
literal_want=$'before\n    "format": "{:%I:%M & %p {x}}",\n    "x": "{:%H:%M  %a %d %b}"\nafter'
for awk_impl in "${awks[@]}"; do
  got=$(printf '%s\n' "$literal_src" | "$awk_impl" -v format="$literal_fmt" -v shipped="$day" "$render_awk" 2>&1)
  expect "literal replacement under $awk_impl keeps { and & literally" "$literal_want" "$got"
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
expect "the deployed helper renders the en_US clock" "$us" \
  "$(env -u LC_ALL -u LC_TIME LANG=en_US.UTF-8 "$link" render "$work/deploy/.config/waybar/config.jsonc" | grep -A1 '^    "clock": {' | grep -o '{:[^}]*}')"

printf '\n%d passed, %d failed\n' "$passed" "$failed"
(( failed == 0 ))

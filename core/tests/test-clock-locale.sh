#!/usr/bin/env bash
# The clock cards and the locale (demiArch #49, #282). Since #278 bar.sh starts demiarch-bar,
# which draws the date and time cards itself, always in English with a 24 hour time, whatever
# the locale. The old Waybar clock helpers (clock-locale.sh, clock-cards.sh) are gone.
set -euo pipefail

tests_directory=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$tests_directory/..
bar_py=$repo/desktops/shared/hypr/demiarch-bar.py
export PYTHONDONTWRITEBYTECODE=1
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
passed=0 failed=0

expect() {
  local name=$1 want=$2 got=$3
  if [[ $got == "$want" ]]; then echo "ok   clock locale: $name"; passed=$(( passed + 1 ))
  else echo "FAIL clock locale: $name (want '$want', got '$got')"; failed=$(( failed + 1 )); fi
}

# Since #278 bar.sh starts demiarch-bar, not Waybar. A mock python3 records its arguments.
mkdir -p "$work/bin" "$work/home/.config/waybar" "$work/home/.config/hypr" "$work/run"
ln -s "$bar_py" "$work/home/.config/hypr/demiarch-bar.py"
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
expect "bar.sh start does not launch Waybar with LC_TIME=en_US" no "$(started_waybar)"

# The clock cards demiarch-bar draws stay English and 24 hour whatever the locale.
for loc in en_US.UTF-8 de_DE.UTF-8 en_GB.UTF-8 fr_FR.UTF-8 ja_JP.UTF-8 C; do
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
cards=$(env -u LC_ALL -u LC_TIME -u LANG DEMIARCH_CLOCK_NOW=2026-12-25T07:04:09 python3 - "$bar_py" <<'PY'
import importlib.util, sys
spec = importlib.util.spec_from_file_location("demiarch_bar", sys.argv[1])
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
print(" | ".join(mod.format_clock_cards()))
PY
)
expect "no locale anywhere: English date and 24 hour time with a leading zero" \
  "Friday, December 25th, 2026 | 07:04:09" "$cards"

# Date & Time settings (#663): the default "auto" above is today's output. The separate
# "locale" date style uses the #49 locale order, and the helper is linked for both profiles.
mkdir -p "$work/clock/.config/demiarch"
locale_cards() {
  env -u LC_ALL LC_TIME=$1 LANG=$1 HOME=$work/clock XDG_CONFIG_HOME=$work/clock/.config \
    DEMIARCH_CLOCK_NOW=2026-12-25T13:04:09 python3 - "$bar_py" <<'PY'
import importlib.util, sys
spec = importlib.util.spec_from_file_location("demiarch_bar", sys.argv[1])
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
print(" | ".join(mod.format_clock_cards()))
PY
}
printf '{"date_style": "locale"}\n' > "$work/clock/.config/demiarch/clock.json"
expect "locale date style follows en_US (month first)" "Fri, Dec 25, 2026 | 13:04:09" "$(locale_cards en_US.UTF-8)"
expect "locale date style follows en_GB (day first)" "Fri 25 Dec 2026 | 13:04:09" "$(locale_cards en_GB.UTF-8)"
expect "locale date style keeps day first for C" "Fri 25 Dec 2026 | 13:04:09" "$(locale_cards C)"
printf '{}\n' > "$work/clock/.config/demiarch/clock.json"
expect "an empty clock.json keeps today's output for en_US" \
  "Friday, December 25th, 2026 | 13:04:09" "$(locale_cards en_US.UTF-8)"
for d in floating tiling; do
  links_d=" $(sed -n 's/^links="//p' "$repo/desktops/$d/profile.conf") "
  expect "$d profile links clock_format.py" linked \
    "$([[ $links_d == *" shared/hypr/clock_format.py:hypr/clock_format.py "* ]] && echo linked || echo missing)"
done

# The retired Waybar clock helpers are no longer shipped or linked.
for f in clock-locale.sh clock-cards.sh; do
  expect "$f is no longer shipped" gone "$([[ -e $repo/desktops/shared/waybar/$f ]] && echo present || echo gone)"
done

# shellcheck source=core/lib/common.sh
source "$repo/lib/common.sh"
# shellcheck source=core/lib/packages.sh
source "$repo/lib/packages.sh"
# shellcheck source=core/lib/desktop.sh
source "$repo/lib/desktop.sh"
for d in floating tiling; do
  links=" $(desktop_profile_links "$d" | tr -d '"') "
  expect "$d profile does not link the retired clock helpers" none \
    "$([[ $links == *clock-locale.sh* || $links == *clock-cards.sh* ]] && echo linked || echo none)"
  expect "$d profile links demiarch-bar.py" linked \
    "$([[ $links == *" shared/hypr/demiarch-bar.py:hypr/demiarch-bar.py "* ]] && echo linked || echo missing)"
done

# Deploying the links into a home folder, as install and converge do, twice: the second run
# changes nothing, and demiarch-bar.py lands in ~/.config/hypr.
deploy() {
  HOME=$work/deploy XDG_CONFIG_HOME=$work/deploy/.config desktop_link_profile floating >/dev/null
}
mkdir -p "$work/deploy"
deploy
link=$work/deploy/.config/hypr/demiarch-bar.py
if [[ -L $link && $(readlink -f "$link") == "$(readlink -f "$bar_py")" ]]; then
  expect "deploy links demiarch-bar.py into ~/.config/hypr" linked linked
else
  expect "deploy links demiarch-bar.py into ~/.config/hypr" linked missing
fi
before=$(find "$work/deploy" -printf '%p %l\n' | sort | sha256sum)
again=$(HOME=$work/deploy XDG_CONFIG_HOME=$work/deploy/.config desktop_link_profile floating)
after=$(find "$work/deploy" -printf '%p %l\n' | sort | sha256sum)
if [[ $before == "$after" && -z $again && ! -e $work/deploy/.local/state/demiarch/backups ]]; then
  expect "deploying again changes nothing (idempotent)" same same
else
  expect "deploying again changes nothing (idempotent)" same "changed: $again"
fi

printf '\n%d passed, %d failed\n' "$passed" "$failed"
(( failed == 0 ))

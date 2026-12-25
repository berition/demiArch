#!/usr/bin/env bash
# The Waybar clock pill split into a date card and a time card (demiArch #282):
#   - clock-cards.sh date prints "Friday, December 25th, 2026" with English ordinal suffixes for
#     every day 1 to 31, in English whatever the locale;
#   - clock-cards.sh time prints 24 hour HH:MM:SS;
#   - config.jsonc puts custom/date and custom/clock in the top centre pill, both without a
#     tooltip and both opening the calendar panel on click;
#   - style.css gives both cards the inner card look, with grouped corners facing each other and
#     concentric outer ends, and the stylesheet parses as GTK 3 CSS;
#   - both profiles link clock-cards.sh into ~/.config/waybar.
set -uo pipefail

tests_directory=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$tests_directory/..
cards=$repo/desktops/shared/waybar/clock-cards.sh
jsonc=$repo/desktops/shared/waybar/config.jsonc
css=$repo/desktops/shared/waybar/style.css
passed=0 failed=0
# A literal tilde, so the expected Waybar paths read like the config without SC2088.
tilde='~'

expect() {
  local name=$1 want=$2 got=$3
  if [[ $got == "$want" ]]; then echo "ok   clock cards: $name"; passed=$(( passed + 1 ))
  else echo "FAIL clock cards: $name (want '$want', got '$got')"; failed=$(( failed + 1 )); fi
}

expect "clock-cards.sh is executable" yes "$([[ -x $cards ]] && echo yes || echo no)"

suffix_for() {
  local d=$1
  if (( d % 100 >= 11 && d % 100 <= 13 )); then echo th
  else case $(( d % 10 )) in 1) echo st ;; 2) echo nd ;; 3) echo rd ;; *) echo th ;; esac
  fi
}
for d in $(seq 1 31); do
  dd=$(printf '%02d' "$d")
  weekday=$(LC_ALL=C date -d "2026-12-$dd" '+%A')
  want="$weekday, December $d$(suffix_for "$d"), 2026"
  expect "December $d date card" "$want" "$(DEMIARCH_CLOCK_NOW="2026-12-$dd 13:04:09" "$cards" date)"
done
expect "example from the issue" "Friday, December 25th, 2026" "$(DEMIARCH_CLOCK_NOW='2026-12-25 01:00:00' "$cards" date)"
expect "January 1st" "Thursday, January 1st, 2026" "$(DEMIARCH_CLOCK_NOW='2026-01-01 00:00:05' "$cards" date)"
expect "February 2nd" "Monday, February 2nd, 2026" "$(DEMIARCH_CLOCK_NOW='2026-02-02 12:00:00' "$cards" date)"
expect "March 3rd" "Tuesday, March 3rd, 2026" "$(DEMIARCH_CLOCK_NOW='2026-03-03 12:00:00' "$cards" date)"
expect "leap day 2028" "Tuesday, February 29th, 2028" "$(DEMIARCH_CLOCK_NOW='2028-02-29 12:00:00' "$cards" date)"
expect "the real date matches today" "$(LC_ALL=C date '+%A, %B')" "$("$cards" date | cut -d' ' -f1-2)"
expect "the real date ends with the year" "$(date '+%Y')" "$("$cards" date | awk '{ print $NF }')"

for loc in de_DE.UTF-8 fr_FR.UTF-8 ja_JP.UTF-8 C; do
  expect "date card stays English with LC_ALL=$loc" "Friday, December 25th, 2026" \
    "$(LC_ALL=$loc LANG=$loc DEMIARCH_CLOCK_NOW='2026-12-25 01:00:00' "$cards" date 2>/dev/null)"
done

expect "time card at 13:04:09" "13:04:09" "$(DEMIARCH_CLOCK_NOW='2026-12-25 13:04:09' "$cards" time)"
expect "time card at midnight" "00:00:05" "$(DEMIARCH_CLOCK_NOW='2026-01-01 00:00:05' "$cards" time)"
expect "time card at 23:59:59" "23:59:59" "$(DEMIARCH_CLOCK_NOW='2026-12-25 23:59:59' "$cards" time)"
expect "time card in the morning keeps the leading zero" "07:05:03" "$(DEMIARCH_CLOCK_NOW='2026-12-25 07:05:03' "$cards" time)"
expect "time card stays 24 hour with LC_ALL=en_US.UTF-8" "15:04:09" \
  "$(LC_ALL=en_US.UTF-8 DEMIARCH_CLOCK_NOW='2026-12-25 15:04:09' "$cards" time)"
expect "the real time card is HH:MM:SS" yes "$("$cards" time | grep -Eqx '([01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9]' && echo yes || echo no)"
if "$cards" >/dev/null 2>&1 || "$cards" bogus >/dev/null 2>&1; then
  expect "unknown argument fails" fails ok
else
  expect "unknown argument fails" fails fails
fi

cfg=$(sed 's|^ *//.*||' "$jsonc")
expect "config is valid JSON" yes "$(jq empty <<<"$cfg" >/dev/null 2>&1 && echo yes || echo no)"
expect "top centre holds the date card then the time card" '["custom/date","custom/clock"]' "$(jq -c '.[0]["modules-center"]' <<<"$cfg")"
expect "the built-in clock module is gone" no "$(grep -q '^    "clock": {' "$jsonc" && echo yes || echo no)"
expect "date card runs clock-cards.sh date" "$tilde/.config/waybar/clock-cards.sh date" "$(jq -r '.[0]["custom/date"].exec' <<<"$cfg")"
expect "time card runs clock-cards.sh time" "$tilde/.config/waybar/clock-cards.sh time" "$(jq -r '.[0]["custom/clock"].exec' <<<"$cfg")"
expect "time card ticks every second" 1 "$(jq -r '.[0]["custom/clock"].interval' <<<"$cfg")"
for card in custom/date custom/clock; do
  expect "$card has no tooltip" false "$(jq -r --arg c "$card" '.[0][$c].tooltip' <<<"$cfg")"
  expect "$card has no tooltip format" no "$(jq -e --arg c "$card" '.[0][$c] | has("tooltip-format")' <<<"$cfg" >/dev/null && echo yes || echo no)"
  expect "$card opens the calendar panel" "$tilde/.config/hypr/calendar-panel.py" "$(jq -r --arg c "$card" '.[0][$c]["on-click"]' <<<"$cfg")"
done

rule() { awk -v sel="$1" '$0 == sel " {" { on = 1 } on { print } on && /^}/ { exit }' "$css"; }
group_with() { awk -v sel="$1" 'start == "" && /^[^ }\/*].*[,{]$/ { start = 1; buf = "" } start { buf = buf $0 "\n"; if ($0 == sel) hit = 1 } /^}/ { if (hit) last = buf; start = ""; hit = 0; buf = "" } END { printf "%s", last }' "$css"; }
card_look=$(awk '/^#custom-settings,$/ { on = 1 } on { print } on && /^}/ { exit }' "$css")
gaps=$(group_with '#custom-date,')
hover=$(group_with '#custom-date:hover,')
for sel in '#custom-date,' '#custom-clock,'; do
  expect "$sel has the shared inner card look" yes "$(grep -qxF "$sel" <<<"$card_look" && echo yes || echo no)"
  expect "$sel has the 2px side margins of the card gaps" yes "$(grep -qxF "$sel" <<<"$gaps" && grep -qx '  margin-left: 2px;' <<<"$gaps" && echo yes || echo no)"
done
expect "both cards swap the gradient on hover like the other cards" yes \
  "$(grep -qxF '#custom-clock:hover,' <<<"$hover" && grep -qx '  background-image: linear-gradient(45deg, @tertiary, @primary);' <<<"$hover" && echo yes || echo no)"
expect "the shared card look keeps the gradient and 4px inset" yes \
  "$(grep -qx '  margin: 4px;' <<<"$card_look" && grep -qx '  background-image: linear-gradient(45deg, @primary, @tertiary);' <<<"$card_look" && echo yes || echo no)"
date_rule=$(rule 'window#waybar.demiarch-top .modules-center > widget > #custom-date')
time_rule=$(rule 'window#waybar.demiarch-top .modules-center > widget > #custom-clock')
expect "date card corner rule is scoped to the top centre pill" yes "$([[ -n $date_rule ]] && echo yes || echo no)"
expect "time card corner rule is scoped to the top centre pill" yes "$([[ -n $time_rule ]] && echo yes || echo no)"
# #275: top corners stay square against the top screen edge; the outer bottom ends are the
# concentric 4px, and the bottom corners facing the other card are the grouped 2px.
for corner in top-left top-right; do
  expect "date card $corner corner is set explicitly" yes "$(grep -qx "  border-$corner-radius: 0;" <<<"$date_rule" && echo yes || echo no)"
  expect "time card $corner corner is set explicitly" yes "$(grep -qx "  border-$corner-radius: 0;" <<<"$time_rule" && echo yes || echo no)"
done
expect "date card bottom left corner is the concentric 4px (#275)" yes "$(grep -qx '  border-bottom-left-radius: 4px;' <<<"$date_rule" && echo yes || echo no)"
expect "date card bottom right corner is the grouped 2px (#275)" yes "$(grep -qx '  border-bottom-right-radius: 2px;' <<<"$date_rule" && echo yes || echo no)"
expect "time card bottom left corner is the grouped 2px (#275)" yes "$(grep -qx '  border-bottom-left-radius: 2px;' <<<"$time_rule" && echo yes || echo no)"
expect "time card bottom right corner is the concentric 4px (#275)" yes "$(grep -qx '  border-bottom-right-radius: 4px;' <<<"$time_rule" && echo yes || echo no)"
expect "the clock card rules come after the shared card rules" yes \
  "$([[ $(grep -n '^window#waybar.demiarch-top .modules-center > widget > #custom-date {' "$css" | cut -d: -f1) -gt $(grep -n '^#custom-settings,$' "$css" | head -1 | cut -d: -f1) ]] && echo yes || echo no)"
expect "no #clock selector is left" 0 "$(grep -c '#clock' "$css" || true)"

if python3 -c 'import gi; gi.require_version("Gtk", "3.0")' 2>/dev/null; then
  expect "style.css parses as GTK 3 CSS" "0 errors" "$(python3 - "$css" <<'PY' 2>/dev/null
import sys
import gi
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk
errors = []
provider = Gtk.CssProvider()
provider.connect("parsing-error", lambda p, s, e: errors.append(str(e)))
provider.load_from_path(sys.argv[1])
print(f"{len(errors)} errors")
PY
)"
fi

# shellcheck source=core/lib/common.sh
source "$repo/lib/common.sh"
# shellcheck source=core/lib/packages.sh
source "$repo/lib/packages.sh"
# shellcheck source=core/lib/desktop.sh
source "$repo/lib/desktop.sh"
for d in floating tiling; do
  expect "$d profile links clock-cards.sh" linked \
    "$([[ " $(desktop_profile_links "$d" | tr -d '"') " == *" shared/waybar/clock-cards.sh:waybar/clock-cards.sh "* ]] && echo linked || echo missing)"
done

printf '\n%d passed, %d failed\n' "$passed" "$failed"
(( failed == 0 ))

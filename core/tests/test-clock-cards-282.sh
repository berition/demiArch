#!/usr/bin/env bash
# The clock pill split into a date card and a time card (demiArch #282), drawn by demiarch-bar:
#   - format_date_card prints "Friday, December 25th, 2026" with English ordinal suffixes for
#     every day 1 to 31, in English whatever the locale;
#   - format_time_card prints 24 hour HH:MM:SS;
#   - demiarch-bar's default layout puts the date card then the time card in the top centre
#     pill, and both cards open the calendar panel on click;
#   - both profiles link demiarch-bar.py into ~/.config/hypr.
set -uo pipefail

tests_directory=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$tests_directory/..
bar_py=$repo/desktops/shared/hypr/demiarch-bar.py
export PYTHONDONTWRITEBYTECODE=1
passed=0 failed=0

expect() {
  local name=$1 want=$2 got=$3
  if [[ $got == "$want" ]]; then echo "ok   clock cards: $name"; passed=$(( passed + 1 ))
  else echo "FAIL clock cards: $name (want '$want', got '$got')"; failed=$(( failed + 1 )); fi
}

# card date|time: the card text demiarch-bar draws, with DEMIARCH_CLOCK_NOW from the environment.
card() {
  python3 - "$bar_py" "$1" <<'PY'
import importlib.util, sys
spec = importlib.util.spec_from_file_location("demiarch_bar", sys.argv[1])
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
print(mod.format_date_card() if sys.argv[2] == "date" else mod.format_time_card())
PY
}

expect "demiarch-bar.py is there" yes "$([[ -f $bar_py ]] && echo yes || echo no)"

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
  expect "December $d date card" "$want" "$(DEMIARCH_CLOCK_NOW="2026-12-$dd 13:04:09" card date)"
done
expect "example from the issue" "Friday, December 25th, 2026" "$(DEMIARCH_CLOCK_NOW='2026-12-25 01:00:00' card date)"
expect "January 1st" "Thursday, January 1st, 2026" "$(DEMIARCH_CLOCK_NOW='2026-01-01 00:00:05' card date)"
expect "February 2nd" "Monday, February 2nd, 2026" "$(DEMIARCH_CLOCK_NOW='2026-02-02 12:00:00' card date)"
expect "March 3rd" "Tuesday, March 3rd, 2026" "$(DEMIARCH_CLOCK_NOW='2026-03-03 12:00:00' card date)"
expect "leap day 2028" "Tuesday, February 29th, 2028" "$(DEMIARCH_CLOCK_NOW='2028-02-29 12:00:00' card date)"
expect "the real date matches today" "$(LC_ALL=C date '+%A, %B')" "$(card date | cut -d' ' -f1-2)"
expect "the real date ends with the year" "$(date '+%Y')" "$(card date | awk '{ print $NF }')"

for loc in de_DE.UTF-8 fr_FR.UTF-8 ja_JP.UTF-8 C; do
  expect "date card stays English with LC_ALL=$loc" "Friday, December 25th, 2026" \
    "$(LC_ALL=$loc LANG=$loc DEMIARCH_CLOCK_NOW='2026-12-25 01:00:00' card date 2>/dev/null)"
done

expect "time card at 13:04:09" "13:04:09" "$(DEMIARCH_CLOCK_NOW='2026-12-25 13:04:09' card time)"
expect "time card at midnight" "00:00:05" "$(DEMIARCH_CLOCK_NOW='2026-01-01 00:00:05' card time)"
expect "time card at 23:59:59" "23:59:59" "$(DEMIARCH_CLOCK_NOW='2026-12-25 23:59:59' card time)"
expect "time card in the morning keeps the leading zero" "07:05:03" "$(DEMIARCH_CLOCK_NOW='2026-12-25 07:05:03' card time)"
expect "time card stays 24 hour with LC_ALL=en_US.UTF-8" "15:04:09" \
  "$(LC_ALL=en_US.UTF-8 DEMIARCH_CLOCK_NOW='2026-12-25 15:04:09' card time)"
expect "the real time card is HH:MM:SS" yes "$(card time | grep -Eqx '([01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9]' && echo yes || echo no)"

layout=$(python3 - "$bar_py" <<'PY'
import importlib.util, json, sys
spec = importlib.util.spec_from_file_location("demiarch_bar", sys.argv[1])
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
print(json.dumps(mod.DEFAULT_CONFIG["modules"]["top_center"], separators=(",", ":")))
PY
)
expect "top centre holds the date card then the time card" '["date","clock"]' "$layout"
expect "both clock cards open the calendar panel" 2 "$(grep -c '"hypr", "calendar-panel.py"' "$bar_py" || true)"
expect "the date card has the demiarch-clock-date style" yes "$(grep -q 'add_class("demiarch-clock-date")' "$bar_py" && echo yes || echo no)"
expect "the time card has the demiarch-clock-time style" yes "$(grep -q 'add_class("demiarch-clock-time")' "$bar_py" && echo yes || echo no)"

# shellcheck source=core/lib/common.sh
source "$repo/lib/common.sh"
# shellcheck source=core/lib/packages.sh
source "$repo/lib/packages.sh"
# shellcheck source=core/lib/desktop.sh
source "$repo/lib/desktop.sh"
for d in floating tiling; do
  expect "$d profile links demiarch-bar.py" linked \
    "$([[ " $(desktop_profile_links "$d" | tr -d '"') " == *" shared/hypr/demiarch-bar.py:hypr/demiarch-bar.py "* ]] && echo linked || echo missing)"
done

printf '\n%d passed, %d failed\n' "$passed" "$failed"
(( failed == 0 ))

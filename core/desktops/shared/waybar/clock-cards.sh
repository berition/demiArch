#!/usr/bin/env bash
# The two cards of the Waybar clock pill (demiArch #282): a date card and a time card.
#
#   clock-cards.sh date    Friday, December 25th, 2026
#   clock-cards.sh time    01:04:09
#
# config.jsonc runs "date" as custom/date (every minute) and "time" as custom/clock (every
# second). Waybar's own clock module cannot add ordinal suffixes, so both cards are custom
# modules. The date is always English with an English ordinal suffix (1st, 2nd, 3rd, 4th,
# 11th, 12th, 13th, 21st, 22nd, 23rd, 31st), whatever the locale, and the time is always
# 24 hour with seconds. DEMIARCH_CLOCK_NOW (anything date -d accepts) fixes the time for tests.
set -euo pipefail

# ordinal DAY: DAY (1 to 31, leading zero allowed) with its English ordinal suffix.
ordinal() {
  local day=$(( 10#$1 )) suffix=th
  if (( day % 100 < 11 || day % 100 > 13 )); then
    case $(( day % 10 )) in
      1) suffix=st ;;
      2) suffix=nd ;;
      3) suffix=rd ;;
    esac
  fi
  printf '%s%s' "$day" "$suffix"
}

now_args=()
[[ -z ${DEMIARCH_CLOCK_NOW:-} ]] || now_args=(-d "$DEMIARCH_CLOCK_NOW")

case ${1:-} in
  date)
    # English names and no leading zero on the day, independent of the user's locale.
    read -r weekday month day year < <(LC_ALL=C date "${now_args[@]}" '+%A %B %d %Y')
    printf '%s, %s %s, %s\n' "$weekday" "$month" "$(ordinal "$day")" "$year"
    ;;
  time)
    LC_ALL=C date "${now_args[@]}" '+%H:%M:%S'
    ;;
  *)
    echo "Usage: ${0##*/} date|time" >&2
    exit 1
    ;;
esac

#!/usr/bin/env bash
# Give the Waybar clock the date (and 12/24 hour) order of the user's locale (demiArch #49).
#
#   clock-locale.sh            print the clock "format" for the locale, e.g. {:%I:%M %p  %a %b %d}
#   clock-locale.sh locale     print the locale the clock follows
#   clock-locale.sh render SRC write the Waybar config SRC with the clock format set for the locale
#
# ~/.config/waybar/config.jsonc is a link into the demiArch files, shared by every account, so
# bar.sh calls "render" each time it starts Waybar and starts it with the rendered copy. The
# locale is the one glibc uses for dates: LC_ALL, else LC_TIME, else LANG, else the same keys in
# /etc/locale.conf. When no locale is set anywhere, or it is C or POSIX, the clock keeps the
# shipped day-first 24 hour format. The date order comes from the locale's own date format
# (LC_TIME d_fmt): month before day (en_US: %m/%d/%Y) gives "Thu Dec 17", day before month
# (en_GB, de_DE: %d/%m/%Y) gives "Thu 17 Dec"; year-first locales with the month before the day
# (sv_SE, ja_JP: %Y-%m-%d) count as month first. A 12 hour locale time format (t_fmt with %r, %I
# or %l, as in en_US) gives "03:51 PM" instead of "15:51".
set -euo pipefail

locale_conf=${DEMIARCH_LOCALE_CONF:-/etc/locale.conf}
default_format='{:%H:%M  %a %d %b}'

# conf_value KEY: the value of KEY in locale.conf, without quotes, or nothing.
conf_value() {
  local line value
  [[ -r $locale_conf ]] || return 0
  line=$(grep -E "^[[:space:]]*$1=" "$locale_conf" | tail -n 1 || true)
  value=${line#*=}
  value=${value%$'\r'}
  if [[ $value == \"*\" ]]; then value=${value#\"}; value=${value%\"}
  elif [[ $value == \'*\' ]]; then value=${value#\'}; value=${value%\'}; fi
  printf '%s' "$value"
}

clock_locale() {
  local value=${LC_ALL:-}
  [[ -n $value ]] || value=${LC_TIME:-}
  [[ -n $value ]] || value=${LANG:-}
  if [[ -z $value ]]; then
    value=$(conf_value LC_ALL)
    [[ -n $value ]] || value=$(conf_value LC_TIME)
    [[ -n $value ]] || value=$(conf_value LANG)
  fi
  printf '%s' "$value"
}

# locale_generated NAME: NAME is an installed locale (locale -a lists en_GB.utf8 for en_GB.UTF-8).
locale_generated() {
  local want=${1,,} have
  want=${want//-/}
  while read -r have; do
    have=${have,,}; have=${have//-/}
    [[ $have == "$want" ]] && return 0
  done < <(locale -a 2>/dev/null)
  return 1
}

# first_of FORMAT TOKEN...: where the first of the tokens appears in FORMAT, or nothing.
first_of() {
  local format=$1 token rest best=""
  shift
  for token in "$@"; do
    [[ $format == *"$token"* ]] || continue
    rest=${format%%"$token"*}
    if [[ -z $best ]] || (( ${#rest} < best )); then best=${#rest}; fi
  done
  printf '%s' "$best"
}

clock_format() {
  local locale d_fmt t_fmt month day time=%H:%M date='%a %d %b'
  locale=$(clock_locale)
  case $locale in ''|C|POSIX|C.*|C_*|POSIX.*) printf '%s' "$default_format"; return 0 ;; esac
  # A locale that is not generated falls back to the shipped format (locale itself would
  # quietly answer with the C locale's formats).
  locale_generated "$locale" || { printf '%s' "$default_format"; return 0; }
  d_fmt=$(LC_ALL=$locale locale d_fmt 2>/dev/null || true)
  t_fmt=$(LC_ALL=$locale locale t_fmt 2>/dev/null || true)
  [[ -n $d_fmt ]] || { printf '%s' "$default_format"; return 0; }
  month=$(first_of "$d_fmt" %m %b %B %h)
  day=$(first_of "$d_fmt" %d %e)
  if [[ -n $month && -n $day ]] && (( month < day )); then date='%a %b %d'; fi
  if [[ $t_fmt == *%r* || $t_fmt == *%I* || $t_fmt == *%l* ]]; then time='%I:%M %p'; fi
  printf '{:%s  %s}' "$time" "$date"
}

render() {
  local src=$1 format
  format=$(clock_format)
  # Only the clock module's format line carries the shipped default.
  # Literal replacement with index()/substr() (#60): sub() would read the shipped format's "{"
  # as a regex and "&" in the replacement as the matched text, and gawk refuses an awk variable
  # named "default" (a gawk builtin), so the shipped format is passed as "shipped".
  awk -v format="$format" -v shipped="$default_format" '
    !done {
      needle = "\"format\": \"" shipped "\""
      pos = index($0, needle)
      if (pos) {
        $0 = substr($0, 1, pos - 1) "\"format\": \"" format "\"" substr($0, pos + length(needle))
        done = 1
      }
    }
    { print }
  ' "$src"
}

case ${1:-format} in
  format) clock_format; echo ;;
  locale) clock_locale; echo ;;
  render) [[ -f ${2:-} ]] || { echo "Usage: ${0##*/} render CONFIG" >&2; exit 1; }; render "$2" ;;
  *) echo "Usage: ${0##*/} [format|locale|render CONFIG]" >&2; exit 1 ;;
esac

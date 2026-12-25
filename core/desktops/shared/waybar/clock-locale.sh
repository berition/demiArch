#!/usr/bin/env bash
# Locale helper for the Waybar clock (demiArch #49), kept for bar.sh and older installs.
#
#   clock-locale.sh            print the clock "format" the locale would have used before #282
#   clock-locale.sh locale     print the locale the clock follows
#   clock-locale.sh render SRC write the Waybar config SRC unchanged
#
# Since #282 the top centre clock pill is two custom modules, custom/date and custom/clock, run
# by clock-cards.sh: an English ordinal date ("Friday, December 25th,
# 2026") and a 24 hour HH:MM:SS time, whatever the locale. The built-in clock module and its
# locale format are gone, so "render" no longer rewrites anything and only passes the config
# through. bar.sh still calls it on every start, before it renders the workspace count (#162).
# "format" still reports the #49 locale format for compatibility.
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

case ${1:-format} in
  format) clock_format; echo ;;
  locale) clock_locale; echo ;;
  render) [[ -f ${2:-} ]] || { echo "Usage: ${0##*/} render CONFIG" >&2; exit 1; }; cat "$2" ;;
  *) echo "Usage: ${0##*/} [format|locale|render CONFIG]" >&2; exit 1 ;;
esac

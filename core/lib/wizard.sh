# shellcheck shell=bash
# shellcheck disable=SC2034  # WIZ_* results are read by install.sh
# ──────────────────────────────────────────────────────────────────────────────────────────────
# demiArch guided installer screens. Plain bash and ANSI codes: the stock Arch ISO has no
# dialog, whiptail, jq or Python. The questions themselves need no network. If an install
# fails, an optional page can upload a scrubbed copy of the log.
#
#   source "$DEMIARCH_ROOT/lib/wizard.sh"
#
# Used by core/install.sh when it runs on a terminal. It draws full-screen pages with a step
# bar and key hints, asks the questions the plain installer asks, and sets the same DEMIARCH_*
# variables, so everything after the questions is shared with the plain installer.
#
# Keys: arrows (or j/k) move, Enter chooses, Space ticks, Esc or Left goes back.
#
# Test hooks (never needed for a normal install):
#   DEMIARCH_TUI_IN    read keys from this file instead of /dev/tty. In a file, the byte 0x1d is
#                      Esc, since a real Esc is told apart from an arrow key by timing.
#   DEMIARCH_TUI_OUT   draw into this file instead of /dev/tty
#   DEMIARCH_TUI_ROWS, DEMIARCH_TUI_COLS   screen size when drawing into a file
#   DEMIARCH_LOG_UPLOAD_URL   paste endpoint for the optional error-log upload (tests,
#                      or a private server). The default is https://dpaste.org/api/
# ──────────────────────────────────────────────────────────────────────────────────────────────

WIZ_ACTIVE=0          # 1 while the full-screen pages own the terminal
WIZ_CONFIRMED=0       # 1 once the person said yes to erasing on the review page
WIZ_LOG=${DEMIARCH_INSTALL_LOG:-/tmp/demiarch-install.log}
WIZ_STEPS=(Welcome Drive "Time & Keyboard" Account Review Install Done)
WIZ_CURRENT_STEP=Welcome
WIZ_ERROR_TEXT=''
WIZ_TICKER_PID=''
WIZ_STATE_FILE=''
WIZ_WIFI_PASSPHRASE=''   # remembered only so a failed install can scrub it from the log
WIZ_UPLOAD_URL=''

# ───────────────────────────────────────────────────────────────────────────────── terminal ──
# wiz_available: true when a person can be shown full-screen pages.
wiz_available() {
  [[ -n ${DEMIARCH_TUI_IN:-} ]] && return 0
  [[ ${TERM:-dumb} != dumb && -t 1 ]] || return 1
  { : < /dev/tty; } 2>/dev/null || return 1
  local size rows cols
  size=$(stty size < /dev/tty 2>/dev/null) || return 1
  rows=${size% *} cols=${size#* }
  (( rows >= 20 && cols >= 64 ))
}

wiz_init() {
  WIZ_IN=${DEMIARCH_TUI_IN:-/dev/tty}
  WIZ_OUT=${DEMIARCH_TUI_OUT:-/dev/tty}
  exec 7< "$WIZ_IN" 8> "$WIZ_OUT"
  if [[ ${TERM:-} == linux ]]; then
    # The kernel console font has no ●, ✔ or ❯.
    S_DONE='+' S_NOW='>' S_TODO='.' S_POINT='>' S_ON='[x]' S_OFF='[ ]' S_SEP='>'
  else
    S_DONE='✔' S_NOW='●' S_TODO='○' S_POINT='❯' S_ON='[✔]' S_OFF='[ ]' S_SEP='›'
  fi
  WIZ_ACTIVE=1
  printf '\033[?1049h\033[?25l' >&8
  wiz_measure
}

# wiz_leave: give the terminal back. Safe to call more than once.
wiz_leave() {
  [[ -n $WIZ_TICKER_PID ]] && { kill "$WIZ_TICKER_PID" 2>/dev/null || true; WIZ_TICKER_PID=''; }
  if (( WIZ_ACTIVE )); then
    printf '\033[0m\033[?25h\033[?1049l' >&8 2>/dev/null || true
    WIZ_ACTIVE=0
  fi
  [[ -n $WIZ_STATE_FILE ]] && rm -f "$WIZ_STATE_FILE"
  return 0
}

wiz_measure() {
  local size
  if [[ -n ${DEMIARCH_TUI_OUT:-} ]]; then
    WIZ_ROWS=${DEMIARCH_TUI_ROWS:-30} WIZ_COLS=${DEMIARCH_TUI_COLS:-100}
  elif size=$(stty size < /dev/tty 2>/dev/null); then
    WIZ_ROWS=${size% *} WIZ_COLS=${size#* }
  else
    WIZ_ROWS=24 WIZ_COLS=80
  fi
  WIZ_W=$(( WIZ_COLS > 84 ? 80 : WIZ_COLS - 4 ))
}

# wiz_key: read one key into WIZ_KEY: UP DOWN LEFT RIGHT ENTER ESC BACKSPACE SPACE, or the
# character itself. A closed input (end of a test script) stops the installer.
wiz_key() {
  local key rest=''
  if ! IFS= read -rsn1 -u 7 key; then
    wiz_leave
    echo "error: the keyboard input ended" >&2
    exit 1
  fi
  case $key in
    '')           WIZ_KEY=ENTER ;;
    ' ')          WIZ_KEY=SPACE ;;
    $'\x7f'|$'\b') WIZ_KEY=BACKSPACE ;;
    $'\x1d')      WIZ_KEY=ESC ;;
    $'\x03')      wiz_leave; echo "Cancelled. Nothing on your drives was changed." >&2; exit 130 ;;
    $'\033')
      read -rsn2 -t 0.05 -u 7 rest || true
      case $rest in
        '[A'|'OA') WIZ_KEY=UP ;;
        '[B'|'OB') WIZ_KEY=DOWN ;;
        '[C'|'OC') WIZ_KEY=RIGHT ;;
        '[D'|'OD') WIZ_KEY=LEFT ;;
        '[5'|'[6'|'[3'|'[1'|'[4') read -rsn1 -t 0.05 -u 7 _ || true; WIZ_KEY=OTHER ;;
        '') WIZ_KEY=ESC ;;
        *)  WIZ_KEY=OTHER ;;
      esac ;;
    *) WIZ_KEY=$key ;;
  esac
}

# ─────────────────────────────────────────────────────────────────────────────────── drawing ──
# A page is built in WIZ_BUF and written once, so it does not flicker.
wiz_rule() { printf -v WIZ_RULE '%*s' "$WIZ_W" ''; WIZ_RULE=${WIZ_RULE// /─}; }

wiz_wrap() { printf '%s\n' "$1" | fold -s -w "$((WIZ_W - 2))" | sed 's/[[:space:]]*$//'; }

# wiz_progress_line: "✔ Welcome › ● Drive › ○ Account ..." for WIZ_CURRENT_STEP.
wiz_progress_line() {
  local i name seen_current=0 out='' visible=2 total=${#WIZ_STEPS[@]} number=0
  for i in "${!WIZ_STEPS[@]}"; do
    name=${WIZ_STEPS[i]}
    [[ $name == "$WIZ_CURRENT_STEP" ]] && number=$((i + 1))
    visible=$(( visible + 2 + ${#name} + (i > 0 ? 3 : 0) ))
  done
  if (( visible > WIZ_COLS - 2 )); then
    printf '  Step %d of %d: %s' "$number" "$total" "$WIZ_CURRENT_STEP"
    return
  fi
  for i in "${!WIZ_STEPS[@]}"; do
    name=${WIZ_STEPS[i]}
    (( i > 0 )) && out+=$'\033[2m '"$S_SEP"$' \033[0m'
    if [[ $name == "$WIZ_CURRENT_STEP" ]]; then
      out+=$'\033[1;36m'"$S_NOW $name"$'\033[0m'; seen_current=1
    elif (( seen_current )); then
      out+=$'\033[2m'"$S_TODO $name"$'\033[0m'
    else
      out+=$'\033[32m'"$S_DONE $name"$'\033[0m'
    fi
  done
  printf '  %s' "$out"
}

# wiz_page_start STEP TITLE BODY: the top of every page. Sets WIZ_BUF and WIZ_LINES (rows used).
wiz_page_start() {
  WIZ_CURRENT_STEP=$1
  local title=$2 body=$3 line
  WIZ_BUF=$'\033[H'
  WIZ_BUF+=$'\033[1;37;44m'"  demiArch installer"
  printf -v line '%*s' "$(( WIZ_COLS - 19 ))" ''
  WIZ_BUF+="$line"$'\033[0m\033[K\n\033[K\n'
  WIZ_BUF+="$(wiz_progress_line)"$'\033[K\n\033[K\n'
  WIZ_BUF+=$'  \033[1m'"$title"$'\033[0m\033[K\n\033[K\n'
  WIZ_LINES=6
  if [[ -n $body ]]; then
    while IFS= read -r line; do
      WIZ_BUF+="  ${line}"$'\033[K\n'; WIZ_LINES=$((WIZ_LINES + 1))
    done < <(wiz_wrap "$body")
    WIZ_BUF+=$'\033[K\n'; WIZ_LINES=$((WIZ_LINES + 1))
  fi
}

# wiz_page_end HINT: clears what is left of the old page and puts the key hints on the last row.
wiz_page_end() {
  WIZ_BUF+=$'\033[J'
  WIZ_BUF+=$'\033['"$WIZ_ROWS"$';1H\033[2m  '"$1"$'\033[0m\033[K'
  printf '%s' "$WIZ_BUF" >&8
}

wiz_hint_keys='↑/↓ Move • Enter Select • Esc Back'

# wiz_message STEP TITLE BODY [BUTTON]: a page with text and one button. 0 on Enter, 1 on Esc.
wiz_message() {
  local button=${4:-Continue}
  while true; do
    wiz_page_start "$1" "$2" "$3"
    WIZ_BUF+=$'  \033[1;30;46m '"$button"$' \033[0m\033[K\n'
    wiz_page_end "Enter $button • Esc Back"
    wiz_key
    case $WIZ_KEY in ENTER) return 0 ;; ESC|LEFT) return 1 ;; esac
  done
}

# wiz_menu STEP TITLE BODY DEFAULT_INDEX ITEM...   ITEM is "Label|One line about it".
# With WIZ_MULTI=1 Space ticks items (WIZ_TICKED holds the ticked indexes) and Enter needs one.
# Sets WIZ_CHOICE. Returns 0 on Enter and 1 on Esc.
wiz_menu() {
  local step=$1 title=$2 body=$3 sel=$4; shift 4
  local -a labels=() details=() ticked=()
  local item i n top=0 per_item=1 avail page note=''
  for item in "$@"; do
    labels+=("${item%%|*}")
    if [[ $item == *'|'* ]]; then details+=("${item#*|}"); per_item=2; else details+=(''); fi
  done
  n=${#labels[@]}
  for i in "${!labels[@]}"; do ticked[i]=0; done
  if (( ${WIZ_MULTI:-0} )); then
    for i in ${WIZ_TICKED:-}; do ticked[i]=1; done
  fi
  while true; do
    wiz_page_start "$step" "$title" "$body"
    avail=$(( WIZ_ROWS - WIZ_LINES - 3 ))
    page=$(( avail / per_item )); (( page >= 1 )) || page=1
    (( sel < top )) && top=$sel
    (( sel >= top + page )) && top=$(( sel - page + 1 ))
    for (( i = top; i < n && i < top + page; i++ )); do
      local mark=''
      (( ${WIZ_MULTI:-0} )) && { (( ticked[i] )) && mark="$S_ON " || mark="$S_OFF "; }
      if (( i == sel )); then
        WIZ_BUF+=$'  \033[1;30;46m '"$S_POINT $mark${labels[i]}"$' \033[0m\033[K\n'
      else
        WIZ_BUF+="    $mark${labels[i]}"$'\033[K\n'
      fi
      if (( per_item == 2 )) && [[ -n ${details[i]} ]]; then
        WIZ_BUF+=$'      \033[2m'"${details[i]}"$'\033[0m\033[K\n'
      fi
    done
    (( top > 0 )) && WIZ_BUF+=$'  \033[2m  ↑ more above\033[0m\033[K\n'
    (( top + page < n )) && WIZ_BUF+=$'  \033[2m  ↓ more below\033[0m\033[K\n'
    [[ -n $note ]] && WIZ_BUF+=$'\n  \033[1;31m'"$note"$'\033[0m\033[K\n'
    if (( ${WIZ_MULTI:-0} )); then wiz_page_end "↑/↓ Move • Space Tick • Enter Continue • Esc Back"
    else wiz_page_end "$wiz_hint_keys"; fi
    wiz_key
    note=''
    case $WIZ_KEY in
      UP|k)   sel=$(( (sel + n - 1) % n )) ;;
      DOWN|j) sel=$(( (sel + 1) % n )) ;;
      ESC|LEFT) return 1 ;;
      SPACE)  if (( ${WIZ_MULTI:-0} )); then ticked[sel]=$(( 1 - ticked[sel] )); fi ;;
      [1-9])  (( WIZ_KEY <= n )) && sel=$(( WIZ_KEY - 1 )) ;;
      ENTER|RIGHT)
        if (( ${WIZ_MULTI:-0} )); then
          WIZ_TICKED=''
          for i in "${!ticked[@]}"; do (( ticked[i] )) && WIZ_TICKED+="$i "; done
          if [[ -z $WIZ_TICKED && -z ${WIZ_MULTI_NONE_OK:-} ]]; then note="Tick at least one with the Space bar."; continue; fi
        fi
        WIZ_CHOICE=$sel; return 0 ;;
    esac
  done
}

# wiz_input STEP TITLE BODY LABEL DEFAULT MASK VALIDATOR: type a line. MASK=1 hides it.
# VALIDATOR prints the reason and fails for a bad answer. Sets WIZ_VALUE. 1 on Esc.
wiz_input() {
  local step=$1 title=$2 body=$3 label=$4 default=$5 mask=$6 check=$7
  local buf='' shown note='' reason
  while true; do
    wiz_page_start "$step" "$title" "$body"
    if (( mask )); then printf -v shown '%*s' "${#buf}" ''; shown=${shown// /•}
    else shown=$buf; fi
    WIZ_BUF+="  $label"$'\033[K\n'
    WIZ_BUF+=$'  \033[1;30;47m '"${shown}"$'▏\033[0m'
    [[ -z $buf && -n $default ]] && WIZ_BUF+=$'  \033[2m(Enter uses '"$default"$')\033[0m'
    WIZ_BUF+=$'\033[K\n'
    [[ -n $note ]] && WIZ_BUF+=$'\n  \033[1;31m'"$note"$'\033[0m\033[K\n'
    wiz_page_end "Type your answer • Enter Continue • Esc Back"
    wiz_key
    note=''
    case $WIZ_KEY in
      ESC) return 1 ;;
      BACKSPACE) buf=${buf%?} ;;
      ENTER)
        local answer=$buf
        [[ -n $answer ]] || answer=$default
        if [[ -z $answer ]]; then note="Please type something."; continue; fi
        if [[ -n $check ]] && ! reason=$($check "$answer"); then note=$reason; continue; fi
        WIZ_VALUE=$answer; return 0 ;;
      SPACE) buf+=' ' ;;
      UP|DOWN|LEFT|RIGHT|OTHER) ;;
      *) buf+=$WIZ_KEY ;;
    esac
  done
}

# ──────────────────────────────────────────────────────────────────────────────── Wi-Fi ──
# wiz_parse_networks: the text of "iwctl station X get-networks" on standard input; one line
# per network on standard output: name, security and signal separated by tabs.
wiz_parse_networks() {
  local line name security signal dashes=0
  while IFS= read -r line; do
    line=$(printf '%s' "$line" | sed -E 's/\x1b\[[0-9;]*m//g')
    if [[ $line =~ ^-{10,}$ ]]; then dashes=$((dashes + 1)); continue; fi
    (( dashes >= 2 )) || continue
    line=$(printf '%s' "$line" | sed -E 's/^[[:space:]]*(>[[:space:]]+)?//')
    if [[ $line =~ ^(.*[^[:space:]])[[:space:]]{2,}([a-z0-9-]+)[[:space:]]{2,}([*_]+)[[:space:]]*$ ]]; then
      name=${BASH_REMATCH[1]} security=${BASH_REMATCH[2]} signal=${BASH_REMATCH[3]}
      printf '%s\t%s\t%s\n' "$name" "$security" "$signal"
    fi
  done
}

# wiz_signal_words STARS: "****" -> "strong signal".
wiz_signal_words() {
  local stars=${1//_/}
  case ${#stars} in
    4|3) echo "strong signal" ;;
    2)   echo "good signal" ;;
    *)   echo "weak signal" ;;
  esac
}

# wiz_wifi: get this computer online, from a list instead of iwctl commands.
wiz_wifi() {
  have_internet && return 0
  WIZ_STEPS=(Welcome Wi-Fi Drive "Time & Keyboard" Account Review Install Done)
  rfkill unblock wifi 2>/dev/null || true
  local wifi=${HW_WIFI_INTERFACES%% *} line name security signal passphrase i
  local -a items=() names=() securities=()
  while ! have_internet; do
    if [[ -z $wifi ]]; then
      wiz_menu Wi-Fi "Let's get online" \
        "This computer isn't connected to the internet, and the installer needs it to download Arch Linux. No Wi-Fi adapter was found. If you have a network cable, plug it in now." 0 \
        "Check again|I plugged in a cable" "Quit the installer|Nothing has been changed" \
        || { wiz_quit_prompt || true; continue; }
      if [[ $WIZ_CHOICE == 1 ]]; then wiz_quit_now; fi
      continue
    fi
    wiz_page_start Wi-Fi "Looking for Wi-Fi networks" "This takes a few seconds."
    wiz_page_end "Please wait"
    iwctl station "$wifi" scan >/dev/null 2>&1 || true
    sleep 3
    items=() names=() securities=()
    while IFS=$'\t' read -r name security signal; do
      [[ -n $name ]] || continue
      names+=("$name") securities+=("$security")
      if [[ $security == open ]]; then items+=("$name|No password, $(wiz_signal_words "$signal")")
      else items+=("$name|Password needed, $(wiz_signal_words "$signal")"); fi
    done < <(iwctl station "$wifi" get-networks 2>/dev/null | wiz_parse_networks)
    local count=${#names[@]}
    items+=("Search again|Look for networks once more")
    items+=("Network name not listed|Type the name of a hidden network")
    items+=("I plugged in a cable|Check the connection again")
    items+=("Quit the installer|Nothing has been changed")
    wiz_menu Wi-Fi "Pick your Wi-Fi network" \
      "This computer isn't online yet, and the installer needs the internet. Choose your Wi-Fi network from the list." \
      0 "${items[@]}" || { wiz_quit_prompt || true; continue; }
    if (( WIZ_CHOICE < count )); then
      name=${names[WIZ_CHOICE]} security=${securities[WIZ_CHOICE]}
    else
      case $((WIZ_CHOICE - count)) in
        0) continue ;;
        1) wiz_input Wi-Fi "Hidden network" "Type the exact name of the Wi-Fi network." \
             "Network name" '' 0 '' || continue
           name=$WIZ_VALUE security=psk ;;
        2) continue ;;
        3) wiz_quit_now ;;
      esac
    fi
    passphrase=''
    if [[ $security != open ]]; then
      wiz_input Wi-Fi "Password for $name" "Type the Wi-Fi password. It is hidden as you type." \
        "Wi-Fi password" '' 1 '' || continue
      passphrase=$WIZ_VALUE
      WIZ_WIFI_PASSPHRASE=$passphrase
    fi
    wiz_page_start Wi-Fi "Connecting to $name" "This takes a few seconds."
    wiz_page_end "Please wait"
    if [[ -n $passphrase ]]; then
      iwctl --passphrase "$passphrase" station "$wifi" connect "$name" >/dev/null 2>&1 || true
    else
      iwctl station "$wifi" connect "$name" >/dev/null 2>&1 || true
    fi
    for i in 1 2 3 4 5 6 7 8; do have_internet && break; sleep 2; done
    have_internet || wiz_message Wi-Fi "That didn't work" \
      "Couldn't get online with \"$name\". Check the password and try again, or pick another network." "Try again" || true
  done
  WIZ_STEPS=(Welcome Drive "Time & Keyboard" Account Review Install Done)
  return 0
}

wiz_quit_prompt() {
  wiz_menu "$WIZ_CURRENT_STEP" "Quit the installer?" \
    "Nothing on your drives has been changed. You can start again any time." 0 \
    "No, keep going" "Yes, quit|Back to the command line" || return 1
  [[ $WIZ_CHOICE == 1 ]] && wiz_quit_now
  return 0
}

wiz_quit_now() {
  wiz_leave
  echo "Installer closed. Nothing on your drives was changed."
  exit 0
}

# wiz_welcome: the first page. Returns when the person chooses Start.
wiz_welcome() {
  WIZ_CURRENT_STEP=Welcome
  while true; do
    wiz_menu Welcome "Welcome to demiArch" \
"This will install Arch Linux on this computer, with a ready-to-use desktop. It only takes a few questions: which drive to use, your time zone and keyboard, and your account.

Nothing is erased or changed until the very last step, where you'll be asked to confirm. You can go back and change any answer first." \
      0 "Start|Begin the guided setup" "Quit|Close the installer without changing anything" || { wiz_quit_prompt || true; continue; }
    [[ $WIZ_CHOICE == 0 ]] && return 0
    wiz_quit_prompt || true
  done
}

# ─────────────────────────────────────────────────────────────────────────────── questions ──
wiz_screen_drive() {
  local i
  local -a items=()
  WIZ_CURRENT_STEP=Drive
  for i in "${!CANDIDATES[@]}"; do
    items+=("${CANDIDATE_LABELS[i]}|${CANDIDATES[i]} - right now it $(contents "${CANDIDATES[i]}")")
  done
  if (( ${#CANDIDATES[@]} == 1 )); then
    wiz_menu Drive "Which drive should demiArch use?" \
      "This is the only drive demiArch can use. Everything on it will be erased, but only at the final step." \
      0 "${items[@]}" || return 1
    WIZ_DISKS=${CANDIDATES[0]}
    return 0
  fi
  WIZ_MULTI=1
  WIZ_TICKED=''
  for i in "${!CANDIDATES[@]}"; do
    [[ " ${DEMIARCH_DISKS:-} " == *" ${CANDIDATES[i]} "* ]] && WIZ_TICKED+="$i "
  done
  [[ -n $WIZ_TICKED ]] || WIZ_TICKED=0
  if wiz_menu Drive "Which drive should demiArch use?" \
    "Choose the drive to install onto with the Space bar. Everything on it will be erased, but only at the final step. Tick more than one to join them into a single big drive." \
    0 "${items[@]}"; then
    WIZ_MULTI=0
    WIZ_DISKS=''
    for i in $WIZ_TICKED; do WIZ_DISKS+="${CANDIDATES[i]} "; done
    WIZ_DISKS=${WIZ_DISKS% }
    return 0
  fi
  WIZ_MULTI=0
  return 1
}

wiz_screen_layout() {
  local -a disks
  read -ra disks <<< "$WIZ_DISKS"
  (( ${#disks[@]} > 1 )) || { WIZ_LAYOUT=single; return 0; }
  local total=0 largest=0 index bytes mirror
  for index in "${!CANDIDATES[@]}"; do
    [[ " $WIZ_DISKS " == *" ${CANDIDATES[index]} "* ]] || continue
    bytes=${CANDIDATE_BYTES[index]}
    total=$(( total + bytes )); (( bytes > largest )) && largest=$bytes
  done
  mirror=$(( total / 2 < total - largest ? total / 2 : total - largest ))
  WIZ_CURRENT_STEP=Drive
  wiz_menu Drive "How should your ${#disks[@]} drives work together?" "" 0 \
    "One big drive|You get all the space, about $(hardware_size "$total"). If one drive ever dies, the files on both are lost." \
    "Safety mirror|Every file is kept on two drives, so you get about $(hardware_size "$mirror"). If one drive dies, nothing is lost." \
    || return 1
  if [[ $WIZ_CHOICE == 0 ]]; then WIZ_LAYOUT=single; else WIZ_LAYOUT=raid1; fi
}

wiz_screen_timezone() {
  local guess=${DEMIARCH_TIMEZONE:-} region zone i
  local -a regions=() zones=() items=()
  WIZ_CURRENT_STEP="Time & Keyboard"
  if [[ -z $guess ]]; then
    if [[ -n ${DRY_RUN:-} ]]; then guess=UTC
    else guess=$(curl -fsS -m 3 https://ipapi.co/timezone 2>/dev/null || true); fi
    [[ -n $guess && -f /usr/share/zoneinfo/$guess ]] || guess=UTC
  fi
  wiz_menu "Time & Keyboard" "What is your time zone?" \
    "The clock and calendar use this." 0 \
    "$guess|The best guess for where this computer is" \
    "Choose a different time zone|Pick your region, then your city" || return 1
  if [[ $WIZ_CHOICE == 0 ]]; then WIZ_TIMEZONE=$guess; return 0; fi
  while true; do
    mapfile -t regions < <(find /usr/share/zoneinfo -mindepth 1 -maxdepth 1 -type d -printf '%f\n' 2>/dev/null \
      | grep -E '^[A-Z]' | grep -vE '^(Etc|SystemV|US)$' | sort)
    items=("UTC|Coordinated Universal Time")
    for region in "${regions[@]}"; do items+=("${region//_/ }"); done
    wiz_menu "Time & Keyboard" "Choose your region" "" 0 "${items[@]}" || return 1
    if [[ $WIZ_CHOICE == 0 ]]; then WIZ_TIMEZONE=UTC; return 0; fi
    region=${regions[WIZ_CHOICE - 1]}
    mapfile -t zones < <(cd "/usr/share/zoneinfo/$region" && find . -type f -printf '%P\n' | sort)
    items=()
    for zone in "${zones[@]}"; do items+=("${zone//_/ }"); done
    wiz_menu "Time & Keyboard" "Choose your city in $region" \
      "Pick the city closest to you in the same time zone." 0 "${items[@]}" || continue
    WIZ_TIMEZONE="$region/${zones[WIZ_CHOICE]}"
    return 0
  done
}

# wiz_pick_from STEP TITLE BODY CURRENT VALIDATOR "value|Name" ... : a short list plus "Other".
wiz_pick_from() {
  local title=$1 body=$2 current=$3 check=$4; shift 4
  local item value i sel=0 other_label
  local -a items=() values=()
  local filter=1 pass
  # Where the check cannot tell (no locale file, as in a dry run on another system), show all.
  for pass in 1 2; do
    for item in "$@"; do
      value=${item%%|*}
      if (( filter )) && [[ -n $check ]] && ! $check "$value" >/dev/null 2>&1; then continue; fi
      values+=("$value"); items+=("${item#*|}|$value")
      [[ $value == "$current" ]] && sel=$(( ${#values[@]} - 1 ))
    done
    (( ${#values[@]} )) && break
    filter=0
  done
  other_label="Something else|Type the name yourself"
  items+=("$other_label")
  wiz_menu "Time & Keyboard" "$title" "$body" "$sel" "${items[@]}" || return 1
  if (( WIZ_CHOICE < ${#values[@]} )); then WIZ_VALUE=${values[WIZ_CHOICE]}; return 0; fi
  wiz_input "Time & Keyboard" "$title" "Type the name, for example: $current" "Name" "$current" 0 "$check"
}

wiz_screen_keymap() {
  wiz_pick_from "Which keyboard do you use?" \
    "This sets what the keys type, both now and on your new system." "${DEMIARCH_KEYMAP:-us}" ok_keymap \
    "us|English (US)" "uk|English (UK)" "de-latin1|German" "fr|French" "es|Spanish" "it|Italian" \
    "pt-latin1|Portuguese" "br-abnt2|Portuguese (Brazil)" "ru|Russian" "dvorak|Dvorak" "colemak|Colemak" \
    || return 1
  WIZ_KEYMAP=$WIZ_VALUE
}

wiz_screen_language() {
  wiz_pick_from "Which language do you want?" \
    "This is the language of your new computer's menus and messages." "${DEMIARCH_LOCALE:-en_US.UTF-8}" ok_locale \
    "en_US.UTF-8|English (United States)" "en_GB.UTF-8|English (United Kingdom)" \
    "de_DE.UTF-8|German" "fr_FR.UTF-8|French" "es_ES.UTF-8|Spanish" "it_IT.UTF-8|Italian" \
    "pt_BR.UTF-8|Portuguese (Brazil)" "ru_RU.UTF-8|Russian" "nl_NL.UTF-8|Dutch" "pl_PL.UTF-8|Polish" \
    || return 1
  WIZ_LOCALE=$WIZ_VALUE
}

wiz_screen_hostname() {
  WIZ_CURRENT_STEP=Account
  wiz_input Account "Name your computer" \
    "This is the name your computer shows on your network. Use lowercase letters, numbers and dashes." \
    "Computer name" "${WIZ_HOSTNAME:-${DEMIARCH_HOSTNAME:-demiarch}}" 0 ok_hostname || return 1
  WIZ_HOSTNAME=$WIZ_VALUE
}

wiz_screen_user() {
  WIZ_CURRENT_STEP=Account
  wiz_input Account "Create your account" \
    "Choose the name you log in with. Use lowercase letters and numbers, starting with a letter, like alex." \
    "Your username" "${WIZ_USER:-${DEMIARCH_USER:-}}" 0 ok_user || return 1
  WIZ_USER=$WIZ_VALUE
}

wiz_screen_password() {
  local first
  WIZ_CURRENT_STEP=Account
  if [[ -n ${DEMIARCH_PASSWORD:-} || -n ${DRY_RUN:-} ]]; then return 0; fi
  while true; do
    wiz_input Account "Choose a password" \
      "You'll use this password to log in and for administrator tasks. It is hidden as you type." \
      "Password" '' 1 '' || return 1
    first=$WIZ_VALUE
    if wiz_input Account "Type it once more" "Type the same password again, to be sure." \
      "Password again" '' 1 ''; then
      [[ $WIZ_VALUE == "$first" ]] && { WIZ_PASSWORD=$first; return 0; }
      wiz_message Account "Those didn't match" "The two passwords were different. Let's try again." "Try again" || true
    fi
  done
}

wiz_screen_desktop() {
  WIZ_CURRENT_STEP=Account
  local sel=0
  case ${WIZ_PROFILE:-standard} in tiling) sel=1 ;; none) sel=2 ;; esac
  wiz_menu Account "What should you see after you log in?" \
    "Standard and Tiling are two modes of one desktop, and you can switch any time. Not sure? Choose the first one." "$sel" \
    "Standard starting mode|Windows-style floating windows with title bars. Click and drag, like Windows." \
    "Tiling starting mode|Keyboard-driven tiling Hyprland. Windows sit side by side." \
    "No desktop|Base system only, if you want to build the rest yourself." || return 1
  case $WIZ_CHOICE in
    0) WIZ_PROFILE=standard ;;
    1) WIZ_PROFILE=tiling ;;
    *) WIZ_PROFILE=none ;;
  esac
}

# The default apps, each on unless unticked: "module|Name|what it is". DEMIARCH_OPTIONAL_APPS
# in desktop.sh is the list the installer accepts.
WIZ_APPS=(
  "brave-origin|Brave Origin browser|With Vimium, Enhancer for YouTube and Dark Reader added"
  "grok-bot|Grok Bot|The assistant app; starts at login and opens with Super+G"
  "nautilus|Files (GNOME Files)|Opens with Super+E"
  "btop|btop system monitor|In the wallpaper colors"
  "nvim|Neovim|Set up like berition, in the wallpaper colors"
  "spotify|Spotify|Themed by Spicetify in the wallpaper colors"
  "vesktop|Vesktop (Discord)|With the midnight theme in the wallpaper colors"
  "steam|Steam|With Millennium and Material-Theme in the wallpaper colors"
)

# wiz_screen_apps: which default apps to install. All are ticked; Space turns one off. Not
# asked with no desktop. Sets WIZ_SKIP_APPS (module names, space between).
wiz_screen_apps() {
  WIZ_CURRENT_STEP=Account
  local item i skip='' items=()
  [[ -n ${WIZ_APPS_TICKED+x} ]] || { WIZ_APPS_TICKED=''; for i in "${!WIZ_APPS[@]}"; do WIZ_APPS_TICKED+="$i "; done; }
  for item in "${WIZ_APPS[@]}"; do
    item=${item#*|}
    items+=("${item%%|*}|${item#*|}")
  done
  # Not prefix assignments: bash puts those back when the function returns, and the ticks
  # would be lost.
  local rc=0
  WIZ_MULTI=1 WIZ_MULTI_NONE_OK=1 WIZ_TICKED=$WIZ_APPS_TICKED
  wiz_menu Account "Which apps should come with the desktop?" \
    "They are all on by default. Press Space to turn one off, then Enter. You can add any of them later with sudo pacman." 0 \
    "${items[@]}" || rc=$?
  WIZ_MULTI=0 WIZ_MULTI_NONE_OK=
  (( rc == 0 )) || return 1
  WIZ_APPS_TICKED=$WIZ_TICKED
  for i in "${!WIZ_APPS[@]}"; do
    [[ " $WIZ_APPS_TICKED " == *" $i "* ]] || skip+="${WIZ_APPS[i]%%|*} "
  done
  WIZ_SKIP_APPS=${skip% }
}

# wiz_summary: the choices in plain English, one per line.
wiz_summary() {
  local index
  local -a disk
  for index in "${!CANDIDATES[@]}"; do
    [[ " $WIZ_DISKS " == *" ${CANDIDATES[index]} "* ]] || continue
    printf 'Drive to erase:  %s (%s)\n' "${CANDIDATE_LABELS[index]}" "${CANDIDATES[index]}"
  done
  read -ra disk <<< "$WIZ_DISKS"
  if (( ${#disk[@]} > 1 )); then
    if [[ $WIZ_LAYOUT == raid1 ]]; then printf 'Drives work as:  a safety mirror\n'
    else printf 'Drives work as:  one big drive\n'; fi
  fi
  printf 'Time zone:       %s\n' "$WIZ_TIMEZONE"
  printf 'Keyboard:        %s\n' "$WIZ_KEYMAP"
  printf 'Language:        %s\n' "$WIZ_LOCALE"
  printf 'Computer name:   %s\n' "$WIZ_HOSTNAME"
  printf 'Your account:    %s\n' "$WIZ_USER"
  case $WIZ_PROFILE in
    none)   printf 'Desktop:         none, the base system only\n' ;;
    tiling) printf 'Desktop:         Tiling starting mode (keyboard-driven Hyprland)\n' ;;
    *)      printf 'Desktop:         Standard starting mode (Windows-style floating windows)\n' ;;
  esac
  if [[ $WIZ_PROFILE != none ]]; then
    if [[ -n ${WIZ_SKIP_APPS:-} ]]; then printf 'Apps left out:   %s\n' "${WIZ_SKIP_APPS// /, }"
    else printf 'Apps:            all the default apps\n'; fi
  fi
}

# wiz_screen_review: the summary, and a way back to any answer. 0 = install, 1 = back,
# 2 = go change something (WIZ_JUMP names the screen).
wiz_screen_review() {
  local summary
  WIZ_CURRENT_STEP=Review
  summary=$(wiz_summary)
  while true; do
    wiz_menu Review "Does this look right?" \
"$summary

Nothing has been changed yet. If something is wrong, choose it below to change it." 0 \
      "Looks good, continue|You'll be asked to confirm before anything is erased" \
      "Change the drive" "Change the time zone" "Change the keyboard or language" \
      "Change the computer name or account" "Change the desktop or its apps" || return 1
    case $WIZ_CHOICE in
      0) wiz_screen_confirm && return 0 ;;
      1) WIZ_JUMP=drive WIZ_JUMP_END=layout; return 2 ;;
      2) WIZ_JUMP=timezone WIZ_JUMP_END=timezone; return 2 ;;
      3) WIZ_JUMP=keymap WIZ_JUMP_END=language; return 2 ;;
      4) WIZ_JUMP=hostname WIZ_JUMP_END=password; return 2 ;;
      5) WIZ_JUMP=desktop WIZ_JUMP_END=apps; return 2 ;;
    esac
  done
}

# wiz_screen_confirm: the one yes that allows erasing. The safe answer is the first one.
wiz_screen_confirm() {
  local list='' index
  for index in "${!CANDIDATES[@]}"; do
    [[ " $WIZ_DISKS " == *" ${CANDIDATES[index]} "* ]] && list+="${CANDIDATE_LABELS[index]} (${CANDIDATES[index]})"$'\n'
  done
  if [[ -n ${DRY_RUN:-} ]]; then
    wiz_menu Review "Practice run: nothing will be erased" \
"This is a dry run, so the installer only shows its plan and changes nothing. A real install would erase:

$list" 0 \
      "No, go back|Nothing will be changed" \
      "Show me the plan|Print what a real install would do" || return 1
  else
    wiz_menu Review "Last check: erase this drive?" \
"These will be completely erased. Everything on them will be gone, and this can't be undone:

$list
Make sure you have a copy of anything you want to keep." 0 \
      "No, go back|Nothing will be changed" \
      "Yes, erase it and install demiArch|This starts the install" || return 1
  fi
  [[ $WIZ_CHOICE == 1 ]] || return 1
  WIZ_CONFIRMED=1
}

# wiz_questions: every question, with Back and the review page. On return the DEMIARCH_*
# variables the rest of install.sh reads are set, and WIZ_CONFIRMED is 1.
wiz_questions() {
  local -a screens=(drive layout timezone keymap language hostname user password desktop apps review)
  local i=0 direction=1 name rc review_index=$(( ${#screens[@]} - 1 )) edit=0 edit_end=0 j
  WIZ_DISKS=${DEMIARCH_DISKS:-} WIZ_LAYOUT=${DEMIARCH_LAYOUT:-single}
  WIZ_TIMEZONE=${DEMIARCH_TIMEZONE:-UTC} WIZ_KEYMAP=${DEMIARCH_KEYMAP:-us}
  WIZ_LOCALE=${DEMIARCH_LOCALE:-en_US.UTF-8} WIZ_HOSTNAME=${DEMIARCH_HOSTNAME:-}
  WIZ_USER=${DEMIARCH_USER:-} WIZ_PASSWORD=${DEMIARCH_PASSWORD:-}
  WIZ_PROFILE=${DEMIARCH_PROFILE:-standard}
  WIZ_SKIP_APPS=${DEMIARCH_SKIP_APPS:-}
  WIZ_APPS_TICKED=
  local app idx
  for idx in "${!WIZ_APPS[@]}"; do
    app=${WIZ_APPS[idx]%%|*}
    [[ " ${WIZ_SKIP_APPS//,/ } " == *" $app "* ]] || WIZ_APPS_TICKED+="$idx "
  done
  [[ $WIZ_PROFILE == native ]] && WIZ_PROFILE=tiling
  WIZ_CONFIRMED=0
  while (( i < ${#screens[@]} )); do
    name=${screens[i]}
    if [[ $name == layout ]] && [[ $WIZ_DISKS != *' '* ]]; then
      WIZ_LAYOUT=single
      if (( direction > 0 && edit )); then i=$review_index; edit=0
      else i=$(( i + direction )); (( i >= 0 )) || i=0; fi
      continue
    fi
    if [[ $name == apps && $WIZ_PROFILE == none ]]; then
      WIZ_SKIP_APPS=
      if (( direction > 0 && edit )); then i=$review_index; edit=0
      else i=$(( i + direction )); (( i >= 0 )) || i=0; fi
      continue
    fi
    rc=0
    "wiz_screen_$name" || rc=$?
    case $rc in
      0) direction=1
         if (( edit )) && (( i >= edit_end )) && [[ $name != review ]]; then i=$review_index; edit=0
         else i=$(( i + 1 )); fi ;;
      1) direction=-1
         if (( i == 0 )); then wiz_quit_prompt || true
         elif (( edit )); then i=$review_index; edit=0
         else i=$(( i - 1 )); fi ;;
      2) for j in "${!screens[@]}"; do
           [[ ${screens[j]} == "$WIZ_JUMP" ]] && i=$j
           [[ ${screens[j]} == "$WIZ_JUMP_END" ]] && edit_end=$j
         done
         edit=1; direction=1 ;;
    esac
  done
  DEMIARCH_DISKS=$WIZ_DISKS
  (( $(wc -w <<< "$WIZ_DISKS") > 1 )) && DEMIARCH_LAYOUT=$WIZ_LAYOUT
  DEMIARCH_TIMEZONE=$WIZ_TIMEZONE DEMIARCH_KEYMAP=$WIZ_KEYMAP DEMIARCH_LOCALE=$WIZ_LOCALE
  DEMIARCH_HOSTNAME=$WIZ_HOSTNAME DEMIARCH_USER=$WIZ_USER
  [[ -z $WIZ_PASSWORD ]] || DEMIARCH_PASSWORD=$WIZ_PASSWORD
  DEMIARCH_PROFILE=$WIZ_PROFILE
  DEMIARCH_SKIP_APPS=$WIZ_SKIP_APPS
}

# ──────────────────────────────────────────────────────────────────────────────── installing ──
WIZ_STAGE_NAMES=()
WIZ_STAGE_NOW=0

# wiz_stage_of MESSAGE: which friendly stage one of install.sh's log lines belongs to.
wiz_stage_of() {
  case $1 in
    "Erasing and partitioning"|Formatting|"Creating subvolumes"|Mounting) echo drive ;;
    "Installing the base system") echo base ;;
    "Generating fstab"|"Configuring the new system"|"Saving the hardware file"*) echo setup ;;
    "Installing the Limine bootloader") echo boot ;;
    "Setting your password") echo account ;;
    "Installing the desktop") echo desktop ;;
    Unmounting|"All done"*) echo finish ;;
    *) echo '' ;;
  esac
}

wiz_stage_label() {
  case $1 in
    drive)   echo "Preparing your drive" ;;
    base)    echo "Installing the base system" ;;
    setup)   echo "Setting up your computer" ;;
    boot)    echo "Installing the boot loader" ;;
    account) echo "Creating your account" ;;
    desktop) echo "Installing your desktop (this one takes the longest)" ;;
    finish)  echo "Finishing up" ;;
  esac
}

# wiz_install_begin: send everything install.sh prints to the log file and show the progress page.
wiz_install_begin() {
  local -a keys=(drive base setup boot account)
  [[ ${DEMIARCH_PROFILE:-standard} == none ]] || keys+=(desktop)
  keys+=(finish)
  WIZ_STAGE_KEYS=("${keys[@]}")
  WIZ_START_TIME=$SECONDS
  WIZ_STATE_FILE=$(mktemp /tmp/demiarch-progress.XXXXXX)
  echo 0 > "$WIZ_STATE_FILE"
  : > "$WIZ_LOG"
  exec >> "$WIZ_LOG" 2>&1
  wiz_draw_progress
  (
    while sleep 1; do wiz_draw_progress; done
  ) &
  WIZ_TICKER_PID=$!
}

# wiz_stage_set MESSAGE: called by log. Moves the progress page along.
wiz_stage_set() {
  local key index
  key=$(wiz_stage_of "$1")
  [[ -n $key ]] || return 0
  for index in "${!WIZ_STAGE_KEYS[@]}"; do
    [[ ${WIZ_STAGE_KEYS[index]} == "$key" ]] && { echo "$index" > "$WIZ_STATE_FILE"; break; }
  done
  wiz_draw_progress
}

wiz_draw_progress() {
  local now=0 i key line bar='' filled width elapsed last total=${#WIZ_STAGE_KEYS[@]} mark
  [[ -f $WIZ_STATE_FILE ]] && now=$(< "$WIZ_STATE_FILE")
  elapsed=$(( SECONDS - WIZ_START_TIME ))
  width=$(( WIZ_W - 10 ))
  filled=$(( width * now / total ))
  printf -v bar '%*s' "$filled" ''; bar=${bar// /█}
  local empty; printf -v empty '%*s' "$(( width - filled ))" ''; empty=${empty// /░}
  last=$(tail -n 40 "$WIZ_LOG" 2>/dev/null | sed -E 's/\x1b\[[0-9;]*[A-Za-z]//g; s/\r/\n/g' \
    | grep -v '^[[:space:]]*$' | tail -n 1 | cut -c "1-$(( WIZ_W - 4 ))" || true)
  wiz_page_start Install "Installing demiArch" \
    "Please keep this computer on and plugged in. This takes a while, and you don't need to do anything."
  WIZ_BUF+=$'  \033[36m'"$bar"$'\033[2m'"$empty"$'\033[0m'"  $(( 100 * now / total ))%"$'\033[K\n\033[K\n'
  for i in "${!WIZ_STAGE_KEYS[@]}"; do
    key=${WIZ_STAGE_KEYS[i]}
    if (( i < now )); then WIZ_BUF+=$'  \033[32m'"$S_DONE $(wiz_stage_label "$key")"$'\033[0m\033[K\n'
    elif (( i == now )); then WIZ_BUF+=$'  \033[1;36m'"$S_NOW $(wiz_stage_label "$key")"$'\033[0m\033[K\n'
    else WIZ_BUF+=$'  \033[2m'"$S_TODO $(wiz_stage_label "$key")"$'\033[0m\033[K\n'; fi
  done
  printf -v line '%d:%02d' $(( elapsed / 60 )) $(( elapsed % 60 ))
  WIZ_BUF+=$'\033[K\n  \033[2mTime so far: '"$line"$'\033[0m\033[K\n'
  WIZ_BUF+=$'  \033[2m'"${last}"$'\033[0m\033[K\n'
  wiz_page_end "Full details are saved in $WIZ_LOG"
}

# wiz_done: the success page. Offers a restart.
wiz_done() {
  [[ -n $WIZ_TICKER_PID ]] && { kill "$WIZ_TICKER_PID" 2>/dev/null || true; WIZ_TICKER_PID=''; }
  WIZ_CURRENT_STEP=Done
  wiz_menu Done "demiArch is installed!" \
"Everything went well. Remove the USB stick, then restart to start your new computer. Log in with the username and password you chose." 0 \
    "Restart now|Starts your new system" "Stay here|Back to the command line" || WIZ_CHOICE=1
  wiz_leave
  if [[ $WIZ_CHOICE == 0 ]]; then systemctl reboot || reboot; fi
}

# wiz_version: the toolbox version, for the uploaded log header.
wiz_version() {
  if declare -F demiarch_version >/dev/null 2>&1; then
    demiarch_version
    return
  fi
  local root=${DEMIARCH_ROOT:-}
  if [[ -n $root && -r $root/VERSION ]]; then tr -d '\n' < "$root/VERSION"
  else printf '%s' unknown
  fi
}

# wiz_scrub_log INFILE OUTFILE EXIT_CODE CHANGED: write a shareable copy of the log.
# Strips passwords, Wi-Fi passphrases, tokens, and any secrets still in the shell.
wiz_scrub_log() {
  local src=$1 dest=$2 code=${3:-} changed=${4:-} line secret
  local drives=no
  [[ $changed == 1 ]] && drives=yes
  {
    printf '%s\n' \
      "demiArch error log" \
      "Version: $(wiz_version)" \
      "Date: $(date -u '+%Y-%m-%d %H:%M:%S UTC')" \
      "Exit code: $code" \
      "Drives changed: $drives" \
      ""
    if [[ -r $src ]]; then
      while IFS= read -r line || [[ -n $line ]]; do
        # Pattern redactions first, then any secret still held in the shell.
        line=$(printf '%s\n' "$line" | sed -E \
          -e 's/DEMIARCH_PASSWORD=("[^"]*"|'\''[^'\'']*'\''|[^[:space:]]+)/DEMIARCH_PASSWORD=***/g' \
          -e 's/--passphrase(=|[[:space:]]+)("[^"]*"|'\''[^'\'']*'\''|[^[:space:]]+)/--passphrase ***/g' \
          -e 's/passphrase=("[^"]*"|'\''[^'\'']*'\''|[^[:space:]]+)/passphrase=***/g' \
          -e 's/[Aa]uthorization:[[:space:]]*[^[:space:]].*/Authorization: ***/g' \
          -e 's/[Bb]earer[[:space:]]+[^[:space:]]+/Bearer ***/g' \
          -e 's/(^|[[:space:][:punct:]])([Aa]ccess_[Tt]oken|[Aa]pi_[Tt]oken|[Aa]uth_[Tt]oken|[Tt]oken)=("[^"]*"|'\''[^'\'']*'\''|[^[:space:]]+)/\1\2=***/g' \
          -e 's/(echo[[:space:]]+[[:alnum:]_-]+:)[^[:space:]]+/\1***/g' \
          -e 's/(printf[[:space:]]+((%s:%s\\n)|('\''[^'\'']*'\'')|("[^"]*"))[[:space:]]+[^[:space:]]+[[:space:]]+)[^[:space:]]+/\1***/g')
        for secret in "${DEMIARCH_PASSWORD:-}" "${WIZ_PASSWORD:-}" \
                      "${WIZ_WIFI_PASSPHRASE:-}" "${passphrase:-}"; do
          [[ -n $secret ]] && line=${line//"$secret"/'***'}
        done
        printf '%s\n' "$line"
      done < "$src"
    else
      printf '%s\n' "(no log file)"
    fi
  } > "$dest"
}

# wiz_extract_url TEXT: the first http(s) URL in a paste-host response, or fail.
wiz_extract_url() {
  local url
  url=$(printf '%s\n' "$1" | tr -d '\r"' \
    | grep -Eo 'https?://[[:alnum:].~:/?#@!$&()*+,;=_-]+' | head -1) || return 1
  url=${url%"${url##*[![:space:]]}"}
  [[ $url == http://* || $url == https://* ]] || return 1
  printf '%s\n' "$url"
}

# wiz_upload_send URL FILE: POST the file and print the server's body.
# Tests may define wiz_test_upload to stub this (no network).
# Known hosts use the API they actually accept; others get a raw POST body
# (paste.rs style). Override the URL with DEMIARCH_LOG_UPLOAD_URL.
wiz_upload_send() {
  local url=$1 file=$2
  if declare -F wiz_test_upload >/dev/null 2>&1; then
    wiz_test_upload "$url" "$file"
    return
  fi
  case $url in
    *dpaste.org*|*dpaste.com*|*/api|*/api/)
      curl -fsS --max-time 15 --connect-timeout 8 \
        -F "content=<$file" -F "syntax=text" "$url" ;;
    *0x0.st*)
      curl -fsS --max-time 15 --connect-timeout 8 -F "file=@$file" "$url" ;;
    *)
      curl -fsS --max-time 15 --connect-timeout 8 --data-binary @"$file" "$url" ;;
  esac
}

# wiz_upload_log FILE: upload a already-scrubbed log. Sets WIZ_UPLOAD_URL.
wiz_upload_log() {
  local file=$1 body
  local url=${DEMIARCH_LOG_UPLOAD_URL:-https://dpaste.org/api/}
  body=$(wiz_upload_send "$url" "$file") || return 1
  WIZ_UPLOAD_URL=$(wiz_extract_url "$body") || return 1
}

# wiz_offer_upload EXIT_CODE CHANGED: send a scrubbed log, or say it stayed local.
wiz_offer_upload() {
  local code=$1 changed=$2 scrubbed
  WIZ_UPLOAD_URL=''
  wiz_page_start Install "Sending the error log" \
    "Passwords and Wi-Fi passphrases are stripped first. This only takes a moment."
  wiz_page_end "Please wait"
  scrubbed=$(mktemp /tmp/demiarch-error.XXXXXX)
  chmod 600 "$scrubbed"
  wiz_scrub_log "${WIZ_LOG:-}" "$scrubbed" "$code" "$changed"
  if wiz_upload_log "$scrubbed"; then
    rm -f "$scrubbed"
    wiz_message Install "Error log sent" \
"Share this short link:

$WIZ_UPLOAD_URL

The same details are still saved in $WIZ_LOG." "Leave the installer" || true
  else
    rm -f "$scrubbed"
    WIZ_UPLOAD_URL=''
    wiz_message Install "Couldn't send the error log" \
      "Couldn't reach the upload server — your log is still saved at $WIZ_LOG" \
      "Leave the installer" || true
  fi
}

# wiz_failed EXIT_CODE CHANGED MESSAGE: the friendly error page, then the same on the
# normal screen. Offers to upload a scrubbed log (a short link to share), or to leave
# and keep the log only on this computer.
wiz_failed() {
  local code=$1 changed=$2 message=$3 tail_lines what
  WIZ_UPLOAD_URL=''
  [[ -n $WIZ_TICKER_PID ]] && { kill "$WIZ_TICKER_PID" 2>/dev/null || true; WIZ_TICKER_PID=''; }
  if [[ -r $WIZ_LOG ]]; then
    tail_lines=$(tail -n 40 "$WIZ_LOG" | sed -E 's/\x1b\[[0-9;]*[A-Za-z]//g' | grep -v '^[[:space:]]*$' | tail -n 6 \
      | cut -c "1-$(( WIZ_W - 4 ))" || true)
  fi
  if [[ $changed == 1 ]]; then
    what="The install stopped partway, so the drive is only half installed. Fix the problem and run the installer again to start over."
  else
    what="Nothing on your drives was changed."
  fi
  [[ -n $message ]] || message="Something unexpected went wrong (exit code $code)."
  WIZ_CURRENT_STEP=Install
  if wiz_menu Install "Something went wrong" \
"$message

$what

If you send the error log, passwords and Wi-Fi passphrases are stripped first, and you get a short link to share. The log stays in $WIZ_LOG either way." 0 \
    "Send scrubbed error log|Passwords and Wi-Fi passphrases are stripped first." \
    "Don't send, leave the installer|Nothing is uploaded. The log stays on this computer."
  then
    [[ $WIZ_CHOICE == 0 ]] && wiz_offer_upload "$code" "$changed"
  fi
  wiz_leave
  printf '\nSomething went wrong: %s\n%s\nFull details: %s\n' "$message" "$what" "$WIZ_LOG" >&2
  [[ -n ${WIZ_UPLOAD_URL:-} ]] && printf 'Uploaded error log: %s\n' "$WIZ_UPLOAD_URL" >&2
  [[ -z ${tail_lines:-} ]] || printf '\nThe last lines of the log:\n%s\n' "$tail_lines" >&2
}

# shellcheck shell=bash
# shellcheck disable=SC2034  # WIZ_* results are read by install.sh
# The question-line filter (#229), when it is beside this file. The live stick carries only
# wizard.sh, and does not show the install log, so a missing filter just shows every line.
if [[ -r ${BASH_SOURCE[0]%/*}/noconfirm.sh ]]; then
  # shellcheck source=core/lib/noconfirm.sh
  source "${BASH_SOURCE[0]%/*}/noconfirm.sh"
fi
# ──────────────────────────────────────────────────────────────────────────────────────────────
# demiArch guided installer screens. Plain bash and ANSI codes: the stock Arch ISO has no
# dialog, whiptail, jq or Python. The questions themselves need no network. If an install
# fails, an optional page can upload a scrubbed copy of the log.
#
#   source "$DEMIARCH_ROOT/lib/wizard.sh"
#
# Used by core/install.sh when it runs on a terminal. It draws centered rounded-border panels
# with a step bar and bottom-border key hints, asks the questions the plain installer asks, and
# sets the same DEMIARCH_* variables, so everything after the questions is shared with the
# plain installer.
#
# Keys: arrows (or j/k on standard menus) move, PgUp/PgDn page, Enter chooses, Space ticks,
# Esc or Left goes back. On searchable lists, type to filter and use arrows to move.
#
# Test hooks (never needed for a normal install):
#   DEMIARCH_TUI_IN    read keys from this file instead of /dev/tty. In a file, the byte 0x1d is
#                      Esc, since a real Esc is told apart from an arrow key by timing.
#   DEMIARCH_TUI_OUT   draw into this file instead of /dev/tty
#   DEMIARCH_TUI_ROWS, DEMIARCH_TUI_COLS   screen size when drawing into a file
#   DEMIARCH_LOCALE_GEN       alternate locale.gen file for testing the full locale list
#   DEMIARCH_LOG_UPLOAD_URL   paste endpoint for the optional error-log upload (tests,
#                      or a private server). The default is https://dpaste.org/api/
# ──────────────────────────────────────────────────────────────────────────────────────────────

WIZ_ACTIVE=0          # 1 while the full-screen pages own the terminal
WIZ_CONFIRMED=0       # 1 once the person said yes to erasing on the review page
WIZ_LOG=${DEMIARCH_INSTALL_LOG:-/tmp/demiarch-install.log}
WIZ_STEPS=(Welcome Drive "Time & Keyboard" Account Review Install Done)
WIZ_CURRENT_STEP=Welcome
WIZ_TICKER_PID=''
WIZ_STATE_FILE=''
WIZ_WIFI_PASSPHRASE=''   # remembered only so a failed install can scrub it from the log
WIZ_UPLOAD_URL=''

# Default glyphs and colors (updated in wiz_init according to TERM).
B_TL='╭' B_TR='╮' B_BL='╰' B_BR='╯' B_H='─' B_V='│'
S_DONE='✔' S_NOW='●' S_TODO='○' S_POINT='❯' S_ON='[✔]' S_OFF='[ ]' S_SEP='›'
S_BAR_FULL='█' S_BAR_EMPTY='░' S_WARN='⚠' S_BULLET='•'
S_SPIN=('⠋' '⠙' '⠹' '⠸' '⠼' '⠴' '⠦' '⠧' '⠇' '⠏')
C_RESET=$'\033[0m'
C_BOLD=$'\033[1m'
C_DIM=$'\033[2m'
C_RED=$'\033[1;31m'
C_YELLOW=$'\033[33m'
C_BORDER=$'\033[38;2;79;216;255m'
C_BRAND=$'\033[1;38;2;180;167;255m'
C_STEP_DONE=$'\033[38;2;115;218;155m'
C_STEP_NOW=$'\033[1;38;2;165;155;255m'
C_ACCENT=$'\033[38;2;79;216;255m'
C_SEL=$'\033[1;37;48;2;68;58;108m'
C_SEL_DIM=$'\033[38;2;195;190;225;48;2;68;58;108m'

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
    # Bare Linux console: ASCII box/glyphs and standard 16-color ANSI cyan fallback.
    B_TL='+' B_TR='+' B_BL='+' B_BR='+' B_H='-' B_V='|'
    S_DONE='+' S_NOW='>' S_TODO='.' S_POINT='>' S_ON='[x]' S_OFF='[ ]' S_SEP='>'
    S_BAR_FULL='#' S_BAR_EMPTY='-' S_WARN='!' S_BULLET='*'
    S_SPIN=('|' '/' '-' "\\")
    C_BORDER=$'\033[36m'
    C_BRAND=$'\033[1;37m'
    C_STEP_DONE=$'\033[32m'
    C_STEP_NOW=$'\033[1;36m'
    C_ACCENT=$'\033[36m'
    C_SEL=$'\033[30;46m'
    C_SEL_DIM=$'\033[30;46m'
  else
    B_TL='╭' B_TR='╮' B_BL='╰' B_BR='╯' B_H='─' B_V='│'
    S_DONE='✔' S_NOW='●' S_TODO='○' S_POINT='❯' S_ON='[✔]' S_OFF='[ ]' S_SEP='›'
    S_BAR_FULL='█' S_BAR_EMPTY='░' S_WARN='⚠' S_BULLET='•'
    S_SPIN=('⠋' '⠙' '⠹' '⠸' '⠼' '⠴' '⠦' '⠧' '⠇' '⠏')
    C_BORDER=$'\033[38;2;79;216;255m'
    C_BRAND=$'\033[1;38;2;180;167;255m'
    C_STEP_DONE=$'\033[38;2;115;218;155m'
    C_STEP_NOW=$'\033[1;38;2;165;155;255m'
    C_ACCENT=$'\033[38;2;79;216;255m'
    C_SEL=$'\033[1;37;48;2;68;58;108m'
    C_SEL_DIM=$'\033[38;2;195;190;225;48;2;68;58;108m'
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
  [[ -n $WIZ_STATE_FILE ]] && rm -f "$WIZ_STATE_FILE" "$WIZ_STATE_FILE.live" "$WIZ_STATE_FILE.live.tmp"
  return 0
}

# wiz_measure: compute terminal size, centered panel dimensions, and horizontal/vertical offsets.
wiz_measure() {
  local size
  if [[ -n ${DEMIARCH_TUI_OUT:-} ]]; then
    WIZ_ROWS=${DEMIARCH_TUI_ROWS:-30} WIZ_COLS=${DEMIARCH_TUI_COLS:-100}
  elif size=$(stty size < /dev/tty 2>/dev/null); then
    WIZ_ROWS=${size% *} WIZ_COLS=${size#* }
  else
    WIZ_ROWS=24 WIZ_COLS=80
  fi
  (( WIZ_ROWS < 18 )) && WIZ_ROWS=18
  (( WIZ_COLS < 60 )) && WIZ_COLS=60

  if (( WIZ_COLS >= 82 )); then
    WIZ_BOX_W=76
  elif (( WIZ_COLS >= 64 )); then
    WIZ_BOX_W=$(( WIZ_COLS - 2 ))
  else
    WIZ_BOX_W=$WIZ_COLS
  fi
  WIZ_INNER_W=$(( WIZ_BOX_W - 6 ))   # "│  " + inner + "  │"

  if (( WIZ_ROWS >= 30 )); then
    WIZ_BOX_H=24
  elif (( WIZ_ROWS >= 24 )); then
    WIZ_BOX_H=$(( WIZ_ROWS - 2 ))
  else
    WIZ_BOX_H=$WIZ_ROWS
  fi
  WIZ_INNER_H=$(( WIZ_BOX_H - 4 ))   # top border, top blank, bottom blank, bottom border

  WIZ_PAD_X=$(( (WIZ_COLS - WIZ_BOX_W) / 2 ))
  (( WIZ_PAD_X < 0 )) && WIZ_PAD_X=0
  WIZ_PAD_Y=$(( (WIZ_ROWS - WIZ_BOX_H) / 2 ))
  (( WIZ_PAD_Y < 0 )) && WIZ_PAD_Y=0
  printf -v WIZ_PAD '%*s' "$WIZ_PAD_X" ''
}

# wiz_key: read one key into WIZ_KEY: UP DOWN LEFT RIGHT PGUP PGDN HOME END TAB ENTER ESC
# BACKSPACE SPACE CTRL_U, or the character itself. A closed input stops the installer.
wiz_key() {
  local key rest='' extra=''
  if ! IFS= read -rsn1 -u 7 key; then
    wiz_leave
    echo "error: the keyboard input ended" >&2
    exit 1
  fi
  case $key in
    '')            WIZ_KEY=ENTER ;;
    ' ')           WIZ_KEY=SPACE ;;
    $'\t')        WIZ_KEY=TAB ;;
    $'\x7f'|$'\b') WIZ_KEY=BACKSPACE ;;
    $'\x15')      WIZ_KEY=CTRL_U ;;
    $'\x1d')      WIZ_KEY=ESC ;;
    $'\x03')      wiz_leave; echo "Cancelled. Nothing on your drives was changed." >&2; exit 130 ;;
    $'\033')
      read -rsn2 -t 0.05 -u 7 rest || true
      case $rest in
        '[A'|'OA') WIZ_KEY=UP ;;
        '[B'|'OB') WIZ_KEY=DOWN ;;
        '[C'|'OC') WIZ_KEY=RIGHT ;;
        '[D'|'OD') WIZ_KEY=LEFT ;;
        '[H'|'OH') WIZ_KEY=HOME ;;
        '[F'|'OF') WIZ_KEY=END ;;
        '[5') read -rsn1 -t 0.05 -u 7 extra || true; WIZ_KEY=PGUP ;;
        '[6') read -rsn1 -t 0.05 -u 7 extra || true; WIZ_KEY=PGDN ;;
        '[1') read -rsn1 -t 0.05 -u 7 extra || true; WIZ_KEY=HOME ;;
        '[4') read -rsn1 -t 0.05 -u 7 extra || true; WIZ_KEY=END ;;
        '[3') read -rsn1 -t 0.05 -u 7 extra || true; WIZ_KEY=OTHER ;;
        '')   WIZ_KEY=ESC ;;
        *)    WIZ_KEY=OTHER ;;
      esac ;;
    *) WIZ_KEY=$key ;;
  esac
}

# ─────────────────────────────────────────────────────────────────────────────────── drawing ──
# Each page builds its interior rows in WIZ_PANEL_ROWS and wiz_page_end renders the centered
# rounded-border panel in one atomic write so it never flickers.
WIZ_PANEL_ROWS=()

wiz_repeat() {
  local ch=$1 n=$2 out=''
  (( n > 0 )) || { printf ''; return; }
  printf -v out '%*s' "$n" ''
  printf '%s' "${out// /$ch}"
}

wiz_fit() {
  local text=$1 max=$2
  (( max < 1 )) && { printf ''; return; }
  if (( ${#text} <= max )); then
    printf '%s' "$text"
  elif (( max > 3 )); then
    printf '%s...' "${text:0:$(( max - 3 ))}"
  else
    printf '%s' "${text:0:max}"
  fi
}

wiz_wrap() {
  local width=${2:-$WIZ_INNER_W}
  (( width < 20 )) && width=20
  printf '%s\n' "$1" | fold -s -w "$width" | sed 's/[[:space:]]*$//'
}

# wiz_row TEXT [VISIBLE_LEN]: append one interior row padded to exact WIZ_INNER_W inside │  ...  │.
wiz_row() {
  local content=$1 vis=${2:-${#1}}
  local pad=$(( WIZ_INNER_W - vis ))
  (( pad < 0 )) && pad=0
  local pad_s=''
  (( pad > 0 )) && printf -v pad_s '%*s' "$pad" ''
  WIZ_PANEL_ROWS+=("${C_BORDER}${B_V}${C_RESET}  ${content}${pad_s}${C_RESET}  ${C_BORDER}${B_V}${C_RESET}")
}

wiz_blank() {
  wiz_row "" 0
}

wiz_plain_row() {
  local text color=${2:-} fitted
  fitted=$(wiz_fit "$1" "$WIZ_INNER_W")
  wiz_row "${color}${fitted}${C_RESET}" "${#fitted}"
}


# wiz_feed_clean: prints a log line as plain text the terminal draws one column per
# character where it can: escape sequences (CSI, OSC, and other ESC sequences) and
# control characters are removed, and each tab becomes one space.
# sed runs in the C locale: in some locales, such as en_US.utf8, GNU sed rejects the
# ranges below ("Invalid range end") and prints nothing.
wiz_feed_clean() {
  printf '%s\n' "$1" | LC_ALL=C sed -E ':a
    s/\x1b\][^\x07\x1b]*(\x07|\x1b\\)//g
    s/\x1b\[[0-?]*[ -/]*[@-~]//g
    s/\x1b[ -/]*[0-~]//g
    ta
    s/\x1b//g
    s/[\x00-\x08\x0b-\x1f\x7f]//g
    s/\t/ /g'
}

# wiz_char_cols CODEPOINT: terminal columns for one character. East Asian wide and
# fullwidth characters, and emoji, take two columns. Combining marks, joiners and
# variation selectors take none. Everything else takes one.
wiz_char_cols() {
  local cp=$1
  if (( cp < 0x300 )); then
    WIZ_CHAR_COLS=1
  elif (( (cp >= 0x300 && cp <= 0x36f) || (cp >= 0x483 && cp <= 0x489) || (cp >= 0x591 && cp <= 0x5bd)
       || cp == 0x5bf || (cp >= 0x5c1 && cp <= 0x5c2) || (cp >= 0x5c4 && cp <= 0x5c5) || cp == 0x5c7
       || (cp >= 0x610 && cp <= 0x61a) || (cp >= 0x64b && cp <= 0x65f) || cp == 0x670
       || (cp >= 0x6d6 && cp <= 0x6dc) || (cp >= 0x6df && cp <= 0x6e4) || (cp >= 0x6e7 && cp <= 0x6e8)
       || (cp >= 0x6ea && cp <= 0x6ed) || cp == 0x711 || (cp >= 0x730 && cp <= 0x74a)
       || (cp >= 0x7a6 && cp <= 0x7b0) || (cp >= 0x7eb && cp <= 0x7f3) || (cp >= 0x816 && cp <= 0x819)
       || (cp >= 0x81b && cp <= 0x823) || (cp >= 0x825 && cp <= 0x827) || (cp >= 0x829 && cp <= 0x82d)
       || (cp >= 0x859 && cp <= 0x85b) || (cp >= 0x8d3 && cp <= 0x8e1) || (cp >= 0x8e3 && cp <= 0x902)
       || cp == 0x93a || cp == 0x93c || (cp >= 0x941 && cp <= 0x948) || cp == 0x94d
       || (cp >= 0x951 && cp <= 0x957) || (cp >= 0x962 && cp <= 0x963) || cp == 0x981
       || cp == 0x9bc || (cp >= 0x9c1 && cp <= 0x9c4) || cp == 0x9cd || cp == 0x9e2 || cp == 0x9e3
       || (cp >= 0xa01 && cp <= 0xa02) || cp == 0xa3c || (cp >= 0xa41 && cp <= 0xa42)
       || (cp >= 0xa47 && cp <= 0xa48) || (cp >= 0xa4b && cp <= 0xa4d) || cp == 0xa51
       || (cp >= 0xa70 && cp <= 0xa71) || cp == 0xa75 || (cp >= 0xa81 && cp <= 0xa82) || cp == 0xabc
       || (cp >= 0xac1 && cp <= 0xac5) || (cp >= 0xac7 && cp <= 0xac8) || cp == 0xacd
       || (cp >= 0xae2 && cp <= 0xae3) || (cp >= 0xb01 && cp <= 0xb02) || cp == 0xb3c
       || cp == 0xb3f || (cp >= 0xb41 && cp <= 0xb44) || cp == 0xb4d || (cp >= 0xb56 && cp <= 0xb57)
       || (cp >= 0xb62 && cp <= 0xb63) || cp == 0xb82 || cp == 0xbc0 || cp == 0xbcd
       || (cp >= 0xc00 && cp <= 0xc04) || (cp >= 0xc3c && cp <= 0xc40) || (cp >= 0xc46 && cp <= 0xc48)
       || (cp >= 0xc4a && cp <= 0xc4d) || (cp >= 0xc55 && cp <= 0xc56) || (cp >= 0xc62 && cp <= 0xc63)
       || (cp >= 0xc81 && cp <= 0xc82) || cp == 0xcbc || cp == 0xcbf || cp == 0xcc6
       || (cp >= 0xccc && cp <= 0xccd) || (cp >= 0xce2 && cp <= 0xce3) || (cp >= 0xd00 && cp <= 0xd02)
       || (cp >= 0xd3b && cp <= 0xd3c) || (cp >= 0xd41 && cp <= 0xd44) || cp == 0xd4d
       || (cp >= 0xd62 && cp <= 0xd63) || cp == 0xd81 || cp == 0xdca || (cp >= 0xdd2 && cp <= 0xdd4)
       || cp == 0xdd6 || (cp >= 0xe31 && cp <= 0xe31) || (cp >= 0xe34 && cp <= 0xe3a)
       || (cp >= 0xe47 && cp <= 0xe4e) || (cp >= 0xeb1 && cp <= 0xeb1) || (cp >= 0xeb4 && cp <= 0xebc)
       || (cp >= 0xec8 && cp <= 0xece) || (cp >= 0xf18 && cp <= 0xf19) || cp == 0xf35 || cp == 0xf37
       || cp == 0xf39 || (cp >= 0xf71 && cp <= 0xf7e) || (cp >= 0xf80 && cp <= 0xf84)
       || (cp >= 0xf86 && cp <= 0xf87) || (cp >= 0xf8d && cp <= 0xf97) || (cp >= 0xf99 && cp <= 0xfbc)
       || cp == 0xfc6 || (cp >= 0x102d && cp <= 0x1030) || (cp >= 0x1032 && cp <= 0x1037)
       || (cp >= 0x1039 && cp <= 0x103a) || (cp >= 0x103d && cp <= 0x103e) || (cp >= 0x1058 && cp <= 0x1059)
       || (cp >= 0x105e && cp <= 0x1060) || (cp >= 0x1071 && cp <= 0x1074) || cp == 0x1082
       || (cp >= 0x1085 && cp <= 0x1086) || cp == 0x108d || cp == 0x135d || (cp >= 0x135e && cp <= 0x135f)
       || (cp >= 0x1712 && cp <= 0x1714) || (cp >= 0x1732 && cp <= 0x1734) || (cp >= 0x1752 && cp <= 0x1753)
       || (cp >= 0x1772 && cp <= 0x1773) || (cp >= 0x17b4 && cp <= 0x17b5) || (cp >= 0x17b7 && cp <= 0x17bd)
       || cp == 0x17c6 || (cp >= 0x17c9 && cp <= 0x17d3) || cp == 0x17dd || (cp >= 0x180b && cp <= 0x180d)
       || cp == 0x180f || (cp >= 0x1885 && cp <= 0x1886) || cp == 0x18a9 || (cp >= 0x1920 && cp <= 0x1922)
       || (cp >= 0x1927 && cp <= 0x1928) || cp == 0x1932 || (cp >= 0x1939 && cp <= 0x193b)
       || (cp >= 0x1a17 && cp <= 0x1a18) || cp == 0x1a1b || (cp >= 0x1a56 && cp <= 0x1a56)
       || (cp >= 0x1a58 && cp <= 0x1a5e) || cp == 0x1a60 || cp == 0x1a62 || (cp >= 0x1a65 && cp <= 0x1a6c)
       || (cp >= 0x1a73 && cp <= 0x1a7c) || cp == 0x1a7f || (cp >= 0x1ab0 && cp <= 0x1ace)
       || (cp >= 0x1b00 && cp <= 0x1b03) || cp == 0x1b34 || (cp >= 0x1b36 && cp <= 0x1b3a)
       || cp == 0x1b3c || cp == 0x1b42 || (cp >= 0x1b6b && cp <= 0x1b73) || (cp >= 0x1b80 && cp <= 0x1b81)
       || (cp >= 0x1ba2 && cp <= 0x1ba5) || (cp >= 0x1ba8 && cp <= 0x1ba9) || (cp >= 0x1bab && cp <= 0x1bad)
       || cp == 0x1be6 || (cp >= 0x1be8 && cp <= 0x1be9) || cp == 0x1bed || (cp >= 0x1bef && cp <= 0x1bf1)
       || (cp >= 0x1c2c && cp <= 0x1c33) || (cp >= 0x1c36 && cp <= 0x1c37) || (cp >= 0x1cd0 && cp <= 0x1cd2)
       || (cp >= 0x1cd4 && cp <= 0x1ce0) || (cp >= 0x1ce2 && cp <= 0x1ce8) || cp == 0x1ced
       || cp == 0x1cf4 || (cp >= 0x1cf8 && cp <= 0x1cf9) || (cp >= 0x1dc0 && cp <= 0x1dff)
       || (cp >= 0x200b && cp <= 0x200f) || (cp >= 0x202a && cp <= 0x202e) || (cp >= 0x2060 && cp <= 0x2064)
       || (cp >= 0x2066 && cp <= 0x206f) || cp == 0x20d0 || (cp >= 0x20d0 && cp <= 0x20f0)
       || (cp >= 0xfe00 && cp <= 0xfe0f) || cp == 0xfeff || (cp >= 0xfe20 && cp <= 0xfe2f)
       || (cp >= 0xe0100 && cp <= 0xe01ef) )); then
    WIZ_CHAR_COLS=0
  elif (( (cp >= 0x1100 && cp <= 0x115f) || cp == 0x231a || cp == 0x231b || (cp >= 0x2329 && cp <= 0x232a)
       || (cp >= 0x23e9 && cp <= 0x23ec) || cp == 0x23f0 || cp == 0x23f3 || (cp >= 0x25fd && cp <= 0x25fe)
       || cp == 0x2614 || cp == 0x2615 || (cp >= 0x2648 && cp <= 0x2653) || cp == 0x267f || cp == 0x2693
       || cp == 0x26a1 || (cp >= 0x26aa && cp <= 0x26ab) || (cp >= 0x26bd && cp <= 0x26be)
       || (cp >= 0x26c4 && cp <= 0x26c5) || cp == 0x26ce || cp == 0x26d4 || cp == 0x26ea
       || (cp >= 0x26f2 && cp <= 0x26f3) || cp == 0x26f5 || cp == 0x26fa || cp == 0x26fd
       || cp == 0x2705 || (cp >= 0x270a && cp <= 0x270b) || cp == 0x2728 || cp == 0x274c || cp == 0x274e
       || (cp >= 0x2753 && cp <= 0x2755) || cp == 0x2757 || (cp >= 0x2795 && cp <= 0x2797)
       || cp == 0x27b0 || cp == 0x27bf || (cp >= 0x2b1b && cp <= 0x2b1c) || cp == 0x2b50 || cp == 0x2b55
       || (cp >= 0x2e80 && cp <= 0x2e99) || (cp >= 0x2e9b && cp <= 0x2ef3) || (cp >= 0x2f00 && cp <= 0x2fd5)
       || (cp >= 0x2ff0 && cp <= 0x2ffb) || (cp >= 0x3000 && cp <= 0x303e) || (cp >= 0x3041 && cp <= 0x3096)
       || (cp >= 0x3099 && cp <= 0x30ff) || (cp >= 0x3105 && cp <= 0x312f) || (cp >= 0x3131 && cp <= 0x318e)
       || (cp >= 0x3190 && cp <= 0x31e3) || (cp >= 0x31f0 && cp <= 0x321e) || (cp >= 0x3220 && cp <= 0x3247)
       || (cp >= 0x3250 && cp <= 0x4dbf) || (cp >= 0x4e00 && cp <= 0xa48c) || (cp >= 0xa490 && cp <= 0xa4c6)
       || (cp >= 0xa960 && cp <= 0xa97c) || (cp >= 0xac00 && cp <= 0xd7a3) || (cp >= 0xf900 && cp <= 0xfaff)
       || (cp >= 0xfe10 && cp <= 0xfe19) || (cp >= 0xfe30 && cp <= 0xfe52) || (cp >= 0xfe54 && cp <= 0xfe66)
       || (cp >= 0xfe68 && cp <= 0xfe6b) || (cp >= 0xff01 && cp <= 0xff60) || (cp >= 0xffe0 && cp <= 0xffe6)
       || cp == 0x1f004 || cp == 0x1f0cf || cp == 0x1f18e || (cp >= 0x1f191 && cp <= 0x1f19a)
       || (cp >= 0x1f200 && cp <= 0x1f202) || (cp >= 0x1f210 && cp <= 0x1f23b) || (cp >= 0x1f240 && cp <= 0x1f248)
       || (cp >= 0x1f250 && cp <= 0x1f251) || (cp >= 0x1f260 && cp <= 0x1f265) || (cp >= 0x1f300 && cp <= 0x1f64f)
       || (cp >= 0x1f680 && cp <= 0x1f6c5) || (cp >= 0x1f6cc && cp <= 0x1f6cc) || (cp >= 0x1f6d0 && cp <= 0x1f6d2)
       || (cp >= 0x1f6d5 && cp <= 0x1f6d7) || (cp >= 0x1f6dc && cp <= 0x1f6df) || (cp >= 0x1f6eb && cp <= 0x1f6ec)
       || (cp >= 0x1f6f4 && cp <= 0x1f6fc) || (cp >= 0x1f7e0 && cp <= 0x1f7eb) || cp == 0x1f7f0
       || (cp >= 0x1f90c && cp <= 0x1f93a) || (cp >= 0x1f93c && cp <= 0x1f945) || (cp >= 0x1f947 && cp <= 0x1f9ff)
       || (cp >= 0x1fa70 && cp <= 0x1faff) || (cp >= 0x20000 && cp <= 0x3fffd) )); then
    WIZ_CHAR_COLS=2
  else
    WIZ_CHAR_COLS=1
  fi
}

# wiz_cols TEXT: sets WIZ_COLS_N to the columns TEXT takes on screen.
wiz_cols() {
  local text=$1 i cp ch
  local prev=0
  WIZ_COLS_N=0
  for (( i = 0; i < ${#text}; i++ )); do
    ch=${text:i:1}
    printf -v cp '%d' "'$ch" 2>/dev/null || cp=63
    wiz_char_cols "$cp"
    # U+FE0F asks for emoji style, which draws a one-column character two columns wide.
    if (( cp == 0xfe0f && prev == 1 )); then WIZ_COLS_N=$(( WIZ_COLS_N + 1 )); fi
    prev=$WIZ_CHAR_COLS
    (( cp == 0xfe0f && prev == 1 )) && prev=2
    WIZ_COLS_N=$(( WIZ_COLS_N + WIZ_CHAR_COLS ))
  done
}

# wiz_fit_cols TEXT MAX: like wiz_fit, but MAX and the cut are counted in screen columns.
# A two-column character is dropped whole rather than split across the edge.
wiz_fit_cols() {
  local text=$1 max=$2 i cp ch out='' used=0 limit cols prev=0
  (( max < 1 )) && { printf ''; return; }
  wiz_cols "$text"
  if (( WIZ_COLS_N <= max )); then
    printf '%s' "$text"
    return
  fi
  if (( max > 3 )); then limit=$(( max - 3 )); else limit=$max; fi
  for (( i = 0; i < ${#text}; i++ )); do
    ch=${text:i:1}
    printf -v cp '%d' "'$ch" 2>/dev/null || cp=63
    wiz_char_cols "$cp"
    cols=$WIZ_CHAR_COLS
    if (( cp == 0xfe0f && prev == 1 )); then cols=$(( cols + 1 )); fi
    (( used + cols > limit )) && break
    prev=$WIZ_CHAR_COLS
    (( cp == 0xfe0f && prev == 1 )) && prev=2
    out+=$ch
    used=$(( used + cols ))
  done
  if (( max > 3 )); then printf '%s...' "$out"; else printf '%s' "$out"; fi
}

# wiz_feed_row TEXT [COLOR]: one live activity row that stays inside the panel.
wiz_feed_row() {
  local text color=${2:-} fitted
  text=$(wiz_feed_clean "$1")
  fitted=$(wiz_fit_cols "$text" "$WIZ_INNER_W")
  wiz_cols "$fitted"
  wiz_row "${color}${fitted}${C_RESET}" "$WIZ_COLS_N"
}
wiz_divider_row() {
  local title=${1:-} color=${2:-$C_ACCENT} dash_n
  if [[ -n $title ]]; then
    title=$(wiz_fit "$title" "$(( WIZ_INNER_W - 4 ))")
    dash_n=$(( WIZ_INNER_W - ${#title} - 1 ))
    (( dash_n < 0 )) && dash_n=0
    wiz_row "${color}${title}${C_RESET} ${C_DIM}$(wiz_repeat "$B_H" "$dash_n")${C_RESET}" "$WIZ_INNER_W"
  else
    wiz_row "${C_DIM}$(wiz_repeat "$B_H" "$WIZ_INNER_W")${C_RESET}" "$WIZ_INNER_W"
  fi
}

# wiz_top_border: ╭─ demiArch ───────────────────────────── installer ─╮
wiz_top_border() {
  local left="demiArch" right="installer"
  # Total inner span between ╭ and ╮ is WIZ_BOX_W - 2.
  # Format: ╭─ left <dashes> right ─╮
  # Used around dashes: "─ " (2) + left + " " (1) + " " (1) + right + " ─" (2) = 6 + len(left) + len(right)
  local dash_n=$(( WIZ_BOX_W - 2 - 6 - ${#left} - ${#right} ))
  (( dash_n < 1 )) && dash_n=1
  printf '%s%s%s %s%s%s %s%s%s %s%s%s %s%s%s'     "$C_BORDER" "$B_TL" "$B_H"     "$C_BRAND" "$left" "$C_RESET"     "$C_BORDER" "$(wiz_repeat "$B_H" "$dash_n")" "$C_RESET"     "$C_DIM" "$right" "$C_RESET"     "$C_BORDER" "$B_H$B_TR" "$C_RESET"
}

# _wiz_join_hint_segs SEP_W SEP_STR SEG...: sets WIZ_HINT_JOINED and WIZ_HINT_VIS.
_wiz_join_hint_segs() {
  local sep_w=$1 sep_str=$2 seg
  shift 2
  WIZ_HINT_JOINED=''
  WIZ_HINT_VIS=0
  for seg in "$@"; do
    [[ -n $seg ]] || continue
    if (( WIZ_HINT_VIS > 0 )); then
      WIZ_HINT_JOINED+=$sep_str
      WIZ_HINT_VIS=$(( WIZ_HINT_VIS + sep_w ))
    fi
    WIZ_HINT_JOINED+="${C_DIM}${seg}${C_RESET}"
    WIZ_HINT_VIS=$(( WIZ_HINT_VIS + ${#seg} ))
  done
}

# _wiz_format_bottom_border JOINED VIS: sets WIZ_BOTTOM_BORDER_LINE at exact WIZ_BOX_W.
_wiz_format_bottom_border() {
  local joined=$1 vis=$2
  if (( vis == 0 )); then
    printf -v WIZ_BOTTOM_BORDER_LINE '%s%s%s%s%s' "$C_BORDER" "$B_BL" "$(wiz_repeat "$B_H" "$(( WIZ_BOX_W - 2 ))")" "$B_BR" "$C_RESET"
    return
  fi
  local rem=$(( WIZ_BOX_W - 2 - vis - 2 ))
  (( rem < 0 )) && rem=0
  local l_dash=$(( rem / 2 ))
  local r_dash=$(( rem - l_dash ))
  printf -v WIZ_BOTTOM_BORDER_LINE '%s%s%s%s %s %s%s%s%s' "$C_BORDER" "$B_BL" "$(wiz_repeat "$B_H" "$l_dash")" "$C_RESET" "$joined" "$C_BORDER" "$(wiz_repeat "$B_H" "$r_dash")" "$B_BR" "$C_RESET"
}

# _wiz_center_row JOINED VIS: one interior row with JOINED centered between the side borders.
_wiz_center_row() {
  local joined=$1 vis=$2 rem l r
  rem=$(( WIZ_BOX_W - 2 - vis ))
  (( rem < 0 )) && rem=0
  l=$(( rem / 2 )) r=$(( rem - rem / 2 ))
  printf '%s%s%s%s%s%s%s%s%s' "$C_BORDER" "$B_V" "$C_RESET" "$(wiz_repeat ' ' "$l")" "$joined" "$(wiz_repeat ' ' "$r")" "$C_BORDER" "$B_V" "$C_RESET"
}

# _wiz_build_bottom_border HINT_STR: lays out the shortcut keys. They are always separated by
# double dashes (#138). When the row fits the bottom border it goes there. When it is too wide
# for the border but fits one interior row, that row goes just above a plain bottom border.
# When it wraps onto several rows, the rows are filled bottom-up: the bottom border takes the
# longest run of leading keys that fits it, and the remaining keys go on the lines just
# above it, so a single key is never stranded in the bottom border under a full row. Every
# row starts on a key, with no leading separator (#227).
# Sets WIZ_BOTTOM_BORDER_LINE and WIZ_KEY_ROWS (interior rows holding the shortcuts, if any).
_wiz_build_bottom_border() {
  local raw=$1 seg
  local -a raw_segs=() segs=()
  WIZ_BOTTOM_BORDER_LINE=''
  WIZ_KEY_ROWS=()

  local normalized=${raw// • /$'\x1f'}
  normalized=${normalized// ── /$'\x1f'}
  IFS=$'\x1f' read -r -a raw_segs <<< "$normalized"
  for seg in "${raw_segs[@]}"; do
    [[ -n $seg ]] && segs+=("$seg")
  done

  if (( ${#segs[@]} == 0 )); then
    _wiz_format_bottom_border '' 0
    return
  fi

  local sep4=" ${C_BORDER}${B_H}${B_H}${C_RESET} "
  _wiz_join_hint_segs 4 "$sep4" "${segs[@]}"
  if (( WIZ_HINT_VIS <= WIZ_BOX_W - 6 )); then
    _wiz_format_bottom_border "$WIZ_HINT_JOINED" "$WIZ_HINT_VIS"
    return
  fi

  # A single long line, such as the progress page's "Full details are saved in …", is
  # fitted so it stays inside the right border, including at 64x20.
  if (( ${#segs[@]} == 1 )); then
    seg=$(wiz_fit "${segs[0]}" "$(( WIZ_BOX_W - 6 ))")
    _wiz_format_bottom_border "${C_DIM}${seg}${C_RESET}" "${#seg}"
    return
  fi

  # Does not fit the bottom border but fits one interior row: keep it above a plain border.
  local row_max=$(( WIZ_BOX_W - 4 ))
  if (( WIZ_HINT_VIS <= row_max )); then
    _wiz_format_bottom_border '' 0
    WIZ_KEY_ROWS+=("$(_wiz_center_row "$WIZ_HINT_JOINED" "$WIZ_HINT_VIS")")
    return
  fi

  # Wraps onto several rows: fill bottom-up (#227). The bottom border takes the longest run
  # of leading keys that fits it, and the remaining keys go on the lines above it, so the
  # bottom border is never left with a lone key under a full row.
  local border_max=$(( WIZ_BOX_W - 6 ))
  local n=${#segs[@]} k vis=0 prefix_end=-1
  for (( k = 0; k < n; k++ )); do
    if (( k == 0 )); then vis=${#segs[k]}
    else vis=$(( vis + ${#segs[k]} + 4 )); fi
    (( vis > border_max )) && break
    prefix_end=$k
  done

  # A single leading key wider than the border cannot be embedded; keep a plain border
  # and put every wrapped row above it.
  local above_start=$(( prefix_end + 1 ))
  if (( prefix_end < 0 )); then
    above_start=0
  fi

  # Remaining keys fill the rows above from the bottom: the row right above the border
  # takes the leading remaining keys, and any further overflow goes on the rows above it.
  local -a starts=() counts=()
  local start=$above_start end
  while (( start < n )); do
    end=$start
    vis=${#segs[start]}
    while (( end + 1 < n && vis + ${#segs[end+1]} + 4 <= row_max )); do
      end=$(( end + 1 ))
      vis=$(( vis + ${#segs[end]} + 4 ))
    done
    starts+=("$start")
    counts+=("$(( end - start + 1 ))")
    start=$(( end + 1 ))
  done
  local i
  for i in "${!starts[@]}"; do
    _wiz_join_hint_segs 4 "$sep4" "${segs[@]:starts[i]:counts[i]}"
    WIZ_KEY_ROWS+=("$(_wiz_center_row "$WIZ_HINT_JOINED" "$WIZ_HINT_VIS")")
  done

  if (( prefix_end >= 0 )); then
    _wiz_join_hint_segs 4 "$sep4" "${segs[@]:0:prefix_end+1}"
    _wiz_format_bottom_border "$WIZ_HINT_JOINED" "$WIZ_HINT_VIS"
  else
    _wiz_format_bottom_border '' 0
  fi
}

# wiz_bottom_border HINT_STR: ╰──── up/down move ── Enter Select ── Esc Back ────╯
wiz_bottom_border() {
  _wiz_build_bottom_border "$1"
  printf '%s' "$WIZ_BOTTOM_BORDER_LINE"
}

# wiz_progress_row: renders the step breadcrumb row inside the panel.
# Slides to a clean window around WIZ_CURRENT_STEP if all steps exceed WIZ_INNER_W.
wiz_progress_row() {
  local i name cur_idx=0 total=${#WIZ_STEPS[@]}
  for i in "${!WIZ_STEPS[@]}"; do
    [[ ${WIZ_STEPS[i]} == "$WIZ_CURRENT_STEP" ]] && cur_idx=$i
  done

  # Build a window [start..end] that fits WIZ_INNER_W while showing completed, current, and next.
  local start=0 end=$(( total - 1 ))
  _wiz_steps_width() {
    local a=$1 b=$2 w=0 k
    for (( k = a; k <= b; k++ )); do
      (( k > a )) && w=$(( w + 5 ))          # "  ›  "
      w=$(( w + 2 + ${#WIZ_STEPS[k]} ))     # "● Name"
    done
    printf '%d' "$w"
  }

  local w
  w=$(_wiz_steps_width "$start" "$end")
  while (( w > WIZ_INNER_W && end > cur_idx )); do
    end=$(( end - 1 ))
    w=$(_wiz_steps_width "$start" "$end")
  done
  while (( w > WIZ_INNER_W && start < cur_idx )); do
    start=$(( start + 1 ))
    w=$(_wiz_steps_width "$start" "$end")
  done

  if (( w > WIZ_INNER_W )); then
    local short="Step $(( cur_idx + 1 )) of ${total}: ${WIZ_CURRENT_STEP}"
    short=$(wiz_fit "$short" "$WIZ_INNER_W")
    wiz_row "${C_STEP_NOW}${short}${C_RESET}" "${#short}"
    return
  fi

  local out='' vis=0
  for (( i = start; i <= end; i++ )); do
    name=${WIZ_STEPS[i]}
    if (( i > start )); then
      out+="  ${C_DIM}${S_SEP}${C_RESET}  "
      vis=$(( vis + 5 ))
    fi
    if (( i < cur_idx )); then
      out+="${C_STEP_DONE}${S_DONE} ${name}${C_RESET}"
    elif (( i == cur_idx )); then
      out+="${C_STEP_NOW}${S_NOW} ${name}${C_RESET}"
    else
      out+="${C_DIM}${S_TODO} ${name}${C_RESET}"
    fi
    vis=$(( vis + 2 + ${#name} ))
  done
  wiz_row "$out" "$vis"
}

# wiz_page_start STEP TITLE BODY: starts a centered panel with step bar, title, and the
# page body under the title.
# Sets WIZ_PANEL_ROWS and WIZ_LINES (interior rows used so far).
wiz_page_start() {
  WIZ_CURRENT_STEP=$1
  local title=$2 body=$3 line
  [[ -z ${DEMIARCH_TUI_OUT:-} ]] && wiz_measure
  WIZ_PANEL_ROWS=()
  wiz_progress_row
  wiz_blank
  wiz_plain_row "$title" "$C_BOLD"
  # The body (the page's description or tip) sits right under the title, so the page's
  # purpose is readable at the top (#201). The bottom hint space is left for the
  # highlighted item's description.
  WIZ_PAGE_HINT=$body
  WIZ_ITEM_HINT=''
  if [[ -n $body ]]; then
    while IFS= read -r line; do
      if [[ -z ${line//[[:space:]]/} ]]; then
        wiz_blank
      else
        while IFS= read -r piece; do
          wiz_plain_row "$piece" "$C_DIM"
        done < <(wiz_wrap "$line" "$WIZ_INNER_W")
      fi
    done <<< "$body"
  fi
  wiz_blank
  WIZ_LINES=${#WIZ_PANEL_ROWS[@]}
}

# _wiz_hint_rows: fills WIZ_HINT_ROWS with the wrapped hint space lines: only the highlighted
# item's description, when it has one (#201). Page-level text is drawn under the title.
# At least one row is kept, so the space is always there, directly above the shortcut keys.
_wiz_hint_rows() {
  local text=${WIZ_ITEM_HINT:-} line
  WIZ_HINT_ROWS=()
  if [[ -n $text ]]; then
    while IFS= read -r line; do
      if [[ -z ${line//[[:space:]]/} ]]; then WIZ_HINT_ROWS+=('')
      else
        while IFS= read -r piece; do WIZ_HINT_ROWS+=("$piece"); done < <(wiz_wrap "$line" "$WIZ_INNER_W")
      fi
    done <<< "$text"
  fi
  (( ${#WIZ_HINT_ROWS[@]} > 0 )) || WIZ_HINT_ROWS=('')
  # A blank line separates the highlighted item's description from the shortcut keys
  # below it (#227). With no description the hint space is already blank.
  if [[ -n ${WIZ_HINT_ROWS[*]//[[:space:]]/} ]]; then
    WIZ_HINT_ROWS+=('')
  fi
}

# _wiz_layout KEYS: works out the hint space and shortcut rows for this page, and sets
# WIZ_CONTENT_H, the interior rows left for the page content above them.
_wiz_layout() {
  _wiz_hint_rows
  _wiz_build_bottom_border "$1"
  local room=$(( WIZ_INNER_H + 1 ))      # content rows plus the old bottom blank row
  local footer=$(( ${#WIZ_HINT_ROWS[@]} + ${#WIZ_KEY_ROWS[@]} ))
  # Keep at least 3 content rows on short panels; cut the hint space from the bottom instead.
  while (( footer > 1 && room - footer < 3 )); do
    if (( ${#WIZ_HINT_ROWS[@]} > 1 )); then
      unset 'WIZ_HINT_ROWS[${#WIZ_HINT_ROWS[@]}-1]'
      WIZ_HINT_ROWS=("${WIZ_HINT_ROWS[@]}")
    else
      break
    fi
    footer=$(( ${#WIZ_HINT_ROWS[@]} + ${#WIZ_KEY_ROWS[@]} ))
  done
  WIZ_CONTENT_H=$(( room - footer ))
  # An if block, not &&: a false (( )) test would make this function return 1, which
  # stops direct callers such as wiz_draw_progress under set -e (#203).
  if (( WIZ_CONTENT_H < 1 )); then
    WIZ_CONTENT_H=1
  fi
}

# wiz_page_end HINT: renders the centered panel with the hint space and the shortcut keys
# (HINT) at the bottom, and flushes it.
wiz_page_end() {
  local hint=$1
  local i buf=$'\033[H' text fitted
  _wiz_layout "$hint"
  # Top vertical margin
  for (( i = 0; i < WIZ_PAD_Y; i++ )); do
    buf+=$'\033[K\n'
  done
  # Top border with demiArch ... installer
  buf+="${WIZ_PAD}$(wiz_top_border)"$'\033[K\n'
  # Top interior padding row
  buf+="${WIZ_PAD}${C_BORDER}${B_V}${C_RESET}$(wiz_repeat ' ' "$(( WIZ_BOX_W - 2 ))")${C_BORDER}${B_V}${C_RESET}"$'\033[K\n'

  # Interior content rows (capped so the hint space and borders always stay on screen)
  local max_rows=$WIZ_CONTENT_H
  local shown=${#WIZ_PANEL_ROWS[@]}
  (( shown > max_rows )) && shown=$max_rows
  for (( i = 0; i < shown; i++ )); do
    buf+="${WIZ_PAD}${WIZ_PANEL_ROWS[i]}"$'\033[K\n'
  done
  # Pad remaining interior rows so the centered panel has a steady, balanced height
  for (( i = shown; i < max_rows; i++ )); do
    buf+="${WIZ_PAD}${C_BORDER}${B_V}${C_RESET}$(wiz_repeat ' ' "$(( WIZ_BOX_W - 2 ))")${C_BORDER}${B_V}${C_RESET}"$'\033[K\n'
  done

  # Hint space: the highlighted item's description, just above the shortcuts
  local blank_row
  blank_row="${C_BORDER}${B_V}${C_RESET}$(wiz_repeat ' ' "$(( WIZ_BOX_W - 2 ))")${C_BORDER}${B_V}${C_RESET}"
  for text in "${WIZ_HINT_ROWS[@]}"; do
    if [[ -z $text ]]; then
      buf+="${WIZ_PAD}${blank_row}"$'\033[K\n'
    else
      fitted=$(wiz_fit "$text" "$WIZ_INNER_W")
      local pad_s=''
      (( WIZ_INNER_W > ${#fitted} )) && printf -v pad_s '%*s' "$(( WIZ_INNER_W - ${#fitted} ))" ''
      buf+="${WIZ_PAD}${C_BORDER}${B_V}${C_RESET}  ${C_DIM}${fitted}${C_RESET}${pad_s}  ${C_BORDER}${B_V}${C_RESET}"$'\033[K\n'
    fi
  done
  # Shortcut rows, only when the shortcuts did not fit the bottom border with double dashes
  for text in "${WIZ_KEY_ROWS[@]}"; do
    buf+="${WIZ_PAD}${text}"$'\033[K\n'
  done
  # Bottom border, with the shortcut keys when they fit there
  buf+="${WIZ_PAD}${WIZ_BOTTOM_BORDER_LINE}"$'\033[K\033[J'
  printf '%s' "$buf" >&8
}

wiz_hint_keys='up/down move • Enter Select • Esc Back'

# wiz_message STEP TITLE BODY [BUTTON]: a centered panel with text and one button.
# Returns 0 on Enter, 1 on Esc.
wiz_message() {
  local button=${4:-Continue}
  while true; do
    wiz_page_start "$1" "$2" "$3"
    local btn=" ${S_POINT} ${button} "
    wiz_row "${C_SEL}${btn}${C_RESET}" "${#btn}"
    wiz_page_end "Enter ${button} • Esc Back"
    wiz_key
    case $WIZ_KEY in ENTER) return 0 ;; ESC|LEFT) return 1 ;; esac
  done
}

# wiz_menu STEP TITLE BODY DEFAULT_INDEX ITEM...   ITEM is "Label|One line about it".
# BODY and the highlighted item's line about it are shown in the hint space (#138).
# With WIZ_MULTI=1 Space ticks items (WIZ_TICKED holds the ticked indexes), a ticks all,
# n unticks all, and Enter needs at least one unless WIZ_MULTI_NONE_OK is set.
# Optional WIZ_MENU_SECTION_TITLE / WIZ_MENU_SECTION_LINES render a clean block above the list.
# Sets WIZ_CHOICE. Returns 0 on Enter and 1 on Esc.
wiz_menu() {
  local step=$1 title=$2 body=$3 sel=$4; shift 4
  local -a labels=() details=() ticked=()
  local item i n top=0 avail page note='' count_ticked=0
  for item in "$@"; do
    labels+=("${item%%|*}")
    if [[ $item == *'|'* ]]; then details+=("${item#*|}"); else details+=(''); fi
  done
  n=${#labels[@]}
  (( sel >= n )) && sel=0
  (( sel < 0 )) && sel=0
  for i in "${!labels[@]}"; do ticked[i]=0; done
  if (( ${WIZ_MULTI:-0} )); then
    for i in ${WIZ_TICKED:-}; do
      (( i >= 0 && i < n )) && ticked[i]=1
    done
  fi
  while true; do
    wiz_page_start "$step" "$title" "$body"
    if [[ -n ${WIZ_MENU_SECTION_TITLE:-} ]] && (( ${#WIZ_MENU_SECTION_LINES[@]} > 0 )); then
      wiz_divider_row "$WIZ_MENU_SECTION_TITLE" "${WIZ_MENU_SECTION_COLOR:-$C_ACCENT}"
      local sline
      for sline in "${WIZ_MENU_SECTION_LINES[@]}"; do
        wiz_plain_row "$sline" "${WIZ_MENU_SECTION_LINE_COLOR:-}"
      done
      wiz_blank
      WIZ_LINES=${#WIZ_PANEL_ROWS[@]}
    fi
    if (( ${WIZ_MULTI:-0} )); then
      count_ticked=0
      for i in "${!ticked[@]}"; do (( ticked[i] )) && count_ticked=$(( count_ticked + 1 )); done
      wiz_plain_row "Selected: ${count_ticked} of ${n}" "$C_DIM"
      WIZ_LINES=${#WIZ_PANEL_ROWS[@]}
    fi
    # Descriptions are not drawn under the items; the highlighted item's description goes to
    # the hint space above the shortcut keys (#138).
    WIZ_ITEM_HINT=${details[sel]:-}
    if (( ${WIZ_MULTI:-0} )); then
      _wiz_layout "up/down move • Space tick • a all • n none • Enter Continue • Esc Back"
    else
      _wiz_layout "$wiz_hint_keys"
    fi
    avail=$(( WIZ_CONTENT_H - WIZ_LINES - 2 ))
    (( avail < 1 )) && avail=1
    page=$avail
    (( sel < top )) && top=$sel
    (( sel >= top + page )) && top=$(( sel - page + 1 ))
    local end=$(( top + page ))
    (( end > n )) && end=$n
    local grouped=0 used=0 need=1
    if (( ${WIZ_MULTI:-0} && ${WIZ_MENU_GROUPED:-0} )) && (( ${#WIZ_APP_GROUPS[@]} == n )); then
      grouped=1
      while true; do
        used=0
        for (( end=top; end<n; end++ )); do
          need=1
          if (( end == top )) || [[ ${WIZ_APP_GROUPS[end]} != "${WIZ_APP_GROUPS[end-1]}" ]]; then need=2; fi
          (( used + need <= page || end == top )) || break
          used=$(( used + need ))
        done
        (( sel < end || top >= sel )) && break
        top=$(( top + 1 ))
      done
    fi
    local mark row_text pad_len pad_s det
    for (( i = top; i < end; i++ )); do
      if (( grouped )); then
        if (( i == top )) || [[ ${WIZ_APP_GROUPS[i]} != "${WIZ_APP_GROUPS[i-1]}" ]]; then
          wiz_plain_row "${WIZ_APP_GROUPS[i]}" "$C_ACCENT"
        fi
      fi
      mark=''
      (( ${WIZ_MULTI:-0} )) && { (( ticked[i] )) && mark="$S_ON " || mark="$S_OFF "; }
      if (( i == sel )); then
        row_text=$(wiz_fit "${S_POINT} ${mark}${labels[i]}" "$WIZ_INNER_W")
        pad_len=$(( WIZ_INNER_W - ${#row_text} ))
        (( pad_len < 0 )) && pad_len=0
        printf -v pad_s '%*s' "$pad_len" ''
        wiz_row "${C_SEL}${row_text}${pad_s}${C_RESET}" "$WIZ_INNER_W"
      else
        row_text=$(wiz_fit "  ${mark}${labels[i]}" "$WIZ_INNER_W")
        wiz_row "${row_text}" "${#row_text}"
      fi
    done
    if (( n > page )); then
      wiz_plain_row "Showing $(( top + 1 ))-${end} of ${n}  (up/down or PgUp/PgDn to scroll)" "$C_DIM"
    fi
    if [[ -n $note ]]; then
      wiz_plain_row "$note" "$C_RED"
    fi
    if (( ${WIZ_MULTI:-0} )); then
      wiz_page_end "up/down move • Space tick • a all • n none • Enter Continue • Esc Back"
    else
      wiz_page_end "$wiz_hint_keys"
    fi
    wiz_key
    note=''
    case $WIZ_KEY in
      UP|k)   sel=$(( (sel + n - 1) % n )) ;;
      DOWN|j) sel=$(( (sel + 1) % n )) ;;
      PGUP)   sel=$(( sel - page )); (( sel < 0 )) && sel=0 ;;
      PGDN)   sel=$(( sel + page )); (( sel >= n )) && sel=$(( n - 1 )) ;;
      HOME)   sel=0 ;;
      END)    sel=$(( n - 1 )) ;;
      ESC|LEFT) return 1 ;;
      SPACE)  if (( ${WIZ_MULTI:-0} )); then ticked[sel]=$(( 1 - ticked[sel] )); fi ;;
      a|A)    if (( ${WIZ_MULTI:-0} )); then for i in "${!ticked[@]}"; do ticked[i]=1; done; fi ;;
      n|N)    if (( ${WIZ_MULTI:-0} )); then for i in "${!ticked[@]}"; do ticked[i]=0; done; fi ;;
      [1-9])  (( WIZ_KEY <= n )) && sel=$(( WIZ_KEY - 1 )) ;;
      ENTER|RIGHT)
        if (( ${WIZ_MULTI:-0} )); then
          WIZ_TICKED=''
          for i in "${!ticked[@]}"; do (( ticked[i] )) && WIZ_TICKED+="$i "; done
          if [[ -z $WIZ_TICKED && -z ${WIZ_MULTI_NONE_OK:-} ]]; then
            note="Tick at least one with the Space bar."
            continue
          fi
        fi
        WIZ_CHOICE=$sel; return 0 ;;
    esac
  done
}

# wiz_searchable_menu STEP TITLE BODY DEFAULT_VAL ITEM...
# Each ITEM is "value|Label" or "value|Label|Detail".
# Typing filters items case-insensitively on label, value, and detail.
# Matches the mockup: two-column aligned list with right-aligned code/detail and cyan search line.
# Up/Down/PgUp/PgDn/Home/End move, Enter selects into WIZ_VALUE, Esc clears filter or goes back.
wiz_searchable_menu() {
  local step=$1 title=$2 body=$3 default_val=$4; shift 4
  local -a values=() labels=() details=() search_keys=() match_idx=()
  local item rest val lbl det i n m sel=0 top=0 query='' q_low='' page avail note='' previous=-1 before_query=''
  for item in "$@"; do
    val=${item%%|*}
    rest=${item#*|}
    if [[ $rest == *'|'* ]]; then
      lbl=${rest%%|*}
      det=${rest#*|}
    else
      lbl=$rest
      det=''
    fi
    values+=("$val")
    labels+=("$lbl")
    details+=("$det")
    search_keys+=("${lbl,,} ${val,,} ${det,,}")
  done
  n=${#values[@]}

  _wiz_filter_matches() {
    match_idx=()
    q_low=${query,,}
    local idx
    if [[ -z $q_low ]]; then
      for (( idx = 0; idx < n; idx++ )); do match_idx+=("$idx"); done
    else
      for (( idx = 0; idx < n; idx++ )); do
        [[ ${search_keys[idx]} == *"$q_low"* ]] && match_idx+=("$idx")
      done
    fi
    m=${#match_idx[@]}
  }

  _wiz_filter_matches
  for (( i = 0; i < m; i++ )); do
    if [[ ${values[match_idx[i]]} == "$default_val" ]]; then
      sel=$i
      break
    fi
  done

  if (( m > 0 )); then previous=${match_idx[sel]}; fi

  while true; do
    wiz_page_start "$step" "$title" "$body"
    # Reserve 2 rows below the list for the search/filter line and optional scroll/error line
    if [[ -n $query ]]; then
      _wiz_layout "up/down move • Backspace edit • Esc Clear • Enter Select"
    else
      _wiz_layout "Type to search • up/down move • Enter Select • Esc Back"
    fi
    avail=$(( WIZ_CONTENT_H - WIZ_LINES - 2 ))
    page=$avail; (( page >= 1 )) || page=1

    if (( m == 0 )); then
      sel=-1; top=0
      wiz_plain_row "No matches for \"${query}\". Press Backspace to edit or Esc to clear." "$C_YELLOW"
    else
      (( sel >= m )) && sel=$(( m - 1 ))
      (( sel < 0 )) && sel=0
      (( sel < top )) && top=$sel
      (( sel >= top + page )) && top=$(( sel - page + 1 ))
      local end=$(( top + page ))
      (( end > m )) && end=$m
      local idx right_text left_text right_w left_w gap_n gap_s
      for (( i = top; i < end; i++ )); do
        idx=${match_idx[i]}
        right_text=${details[idx]:-${values[idx]}}
        [[ $right_text == "${labels[idx]}" ]] && right_text=''
        if [[ -n $right_text ]]; then
          right_w=${#right_text}
          (( right_w > 22 )) && { right_text=$(wiz_fit "$right_text" 22); right_w=${#right_text}; }
          left_w=$(( WIZ_INNER_W - 2 - right_w - 2 ))
          (( left_w < 12 )) && left_w=12
          left_text=$(wiz_fit "${labels[idx]}" "$left_w")
          gap_n=$(( WIZ_INNER_W - 2 - ${#left_text} - right_w ))
          (( gap_n < 1 )) && gap_n=1
          printf -v gap_s '%*s' "$gap_n" ''
          if (( i == sel )); then
            wiz_row "${C_SEL}${S_POINT} ${left_text}${gap_s}${C_SEL_DIM}${right_text}${C_RESET}" "$WIZ_INNER_W"
          else
            wiz_row "  ${left_text}${gap_s}${C_DIM}${right_text}${C_RESET}" "$WIZ_INNER_W"
          fi
        else
          left_text=$(wiz_fit "${labels[idx]}" "$(( WIZ_INNER_W - 2 ))")
          gap_n=$(( WIZ_INNER_W - 2 - ${#left_text} ))
          (( gap_n < 0 )) && gap_n=0
          printf -v gap_s '%*s' "$gap_n" ''
          if (( i == sel )); then
            wiz_row "${C_SEL}${S_POINT} ${left_text}${gap_s}${C_RESET}" "$WIZ_INNER_W"
          else
            wiz_row "  ${left_text}" "$(( 2 + ${#left_text} ))"
          fi
        fi
      done
    fi

    # Cyan search line below the list (matching the mockup's accent search cue)
    local count_label="(${m} of ${n})"
    local search_left
    if [[ -n $query ]]; then
      search_left="  Search: ${query}_"
      search_left=$(wiz_fit "$search_left" "$(( WIZ_INNER_W - ${#count_label} - 2 ))")
      local sgap=$(( WIZ_INNER_W - ${#search_left} - ${#count_label} ))
      (( sgap < 1 )) && sgap=1
      local sgap_s; printf -v sgap_s '%*s' "$sgap" ''
      wiz_row "${C_ACCENT}${search_left}${C_RESET}${sgap_s}${C_DIM}${count_label}${C_RESET}" "$WIZ_INNER_W"
    else
      search_left="  Type to search or filter"
      local sgap=$(( WIZ_INNER_W - ${#search_left} - ${#count_label} ))
      (( sgap < 1 )) && sgap=1
      local sgap_s; printf -v sgap_s '%*s' "$sgap" ''
      wiz_row "${C_ACCENT}${search_left}${C_RESET}${sgap_s}${C_DIM}${count_label}${C_RESET}" "$WIZ_INNER_W"
    fi

    if [[ -n $note ]]; then
      wiz_plain_row "$note" "$C_RED"
    elif (( m > page )); then
      wiz_plain_row "  Showing $(( top + 1 ))-$(( top + page < m ? top + page : m )) of ${m}  (PgUp/PgDn to jump)" "$C_DIM"
    fi

    if [[ -n $query ]]; then
      wiz_page_end "up/down move • Backspace edit • Esc Clear • Enter Select"
    else
      wiz_page_end "Type to search • up/down move • Enter Select • Esc Back"
    fi
    wiz_key
    note=''
    before_query=$query
    case $WIZ_KEY in
      UP)     (( m > 0 )) && sel=$(( (sel + m - 1) % m )) ;;
      DOWN)   (( m > 0 )) && sel=$(( (sel + 1) % m )) ;;
      PGUP)   (( m > 0 )) && { sel=$(( sel - page )); (( sel < 0 )) && sel=0; } ;;
      PGDN)   (( m > 0 )) && { sel=$(( sel + page )); (( sel >= m )) && sel=$(( m - 1 )); } ;;
      HOME)   (( m > 0 )) && sel=0 ;;
      END)    (( m > 0 )) && sel=$(( m - 1 )) ;;
      LEFT)   [[ -z $query ]] && return 1 ;;
      ESC)
        if [[ -n $query ]]; then
          query=''; _wiz_filter_matches; sel=0; top=0
        else
          return 1
        fi ;;
      CTRL_U)
        query=''; _wiz_filter_matches; sel=0; top=0 ;;
      BACKSPACE)
        if [[ -n $query ]]; then
          query=${query%?}; _wiz_filter_matches; sel=0; top=0
        fi ;;
      ENTER)
        if (( m > 0 )); then
          WIZ_VALUE=${values[match_idx[sel]]}
          return 0
        fi
        note="No matching item to select. Press Backspace or Esc to clear." ;;
      SPACE)
        query+=' '; _wiz_filter_matches; sel=0; top=0 ;;
      RIGHT|TAB|OTHER) ;;
      *)
        query+=$WIZ_KEY; _wiz_filter_matches; sel=0; top=0 ;;
    esac
    # Clearing a search returns to the choice made before it, or to the item moved to
    # within its results. Typing alone must not replace it with the first item.
    if [[ -z $query && ( -n $before_query || $WIZ_KEY == CTRL_U ) ]]; then
      if (( previous >= 0 )); then sel=$previous; fi
    else
      case $WIZ_KEY in
        UP|DOWN|PGUP|PGDN|HOME|END)
          if (( m > 0 )); then previous=${match_idx[sel]}; fi ;;
      esac
    fi
  done
}

# wiz_input STEP TITLE BODY LABEL DEFAULT MASK VALIDATOR: type a line.
# MASK=1 hides it by default; Tab toggles visibility on masked inputs.
# VALIDATOR prints the reason and fails for a bad answer. Sets WIZ_VALUE. 1 on Esc.
wiz_input() {
  local step=$1 title=$2 body=$3 label=$4 default=$5 mask=$6 check=$7 allow_empty=${8:-0}
  local buf='' shown note='' reason reveal=0 field_w pad_len pad_s
  (( allow_empty )) && buf=$default
  while true; do
    wiz_page_start "$step" "$title" "$body"
    field_w=$(( WIZ_INNER_W - 2 ))
    (( field_w > 50 )) && field_w=50
    if (( mask && ! reveal )); then
      printf -v shown '%*s' "${#buf}" ''
      shown=${shown// /$S_BULLET}
    else
      shown=$buf
    fi
    shown=$(wiz_fit "$shown" "$(( field_w - 3 ))")
    pad_len=$(( field_w - ${#shown} - 2 ))
    (( pad_len < 0 )) && pad_len=0
    printf -v pad_s '%*s' "$pad_len" ''

    wiz_plain_row "$label" "$C_BOLD"
    local field_txt=" ${shown}_${pad_s}"
    local extra='' extra_len=0
    if (( ! allow_empty )) && [[ -z $buf && -n $default ]]; then
      extra="  (Enter uses ${default})"
      extra_len=${#extra}
    elif (( mask )) && (( ${#buf} > 0 )); then
      local state_txt="hidden"
      (( reveal )) && state_txt="shown"
      extra="  (${#buf} chars, ${state_txt})"
      extra_len=${#extra}
    fi
    if (( ${#field_txt} + extra_len <= WIZ_INNER_W )); then
      wiz_row "${C_SEL}${field_txt}${C_RESET}${C_DIM}${extra}${C_RESET}" "$(( ${#field_txt} + extra_len ))"
    else
      wiz_row "${C_SEL}${field_txt}${C_RESET}" "${#field_txt}"
      [[ -n $extra ]] && wiz_plain_row "${extra#  }" "$C_DIM"
    fi
    if [[ -n $note ]]; then
      wiz_blank
      wiz_plain_row "$note" "$C_RED"
    fi
    if (( mask )); then
      wiz_page_end "Tab show/hide • Ctrl+U clear • Enter Continue • Esc Back"
    else
      wiz_page_end "Type answer • Ctrl+U clear • Enter Continue • Esc Back"
    fi
    wiz_key
    note=''
    case $WIZ_KEY in
      ESC) return 1 ;;
      CTRL_U) buf='' ;;
      BACKSPACE) buf=${buf%?} ;;
      TAB) (( mask )) && reveal=$(( 1 - reveal )) ;;
      ENTER)
        local answer=$buf
        if (( ! allow_empty )); then
          [[ -n $answer ]] || answer=$default
          if [[ -z $answer ]]; then note="Please type something."; continue; fi
        fi
        if [[ -n $check ]] && ! reason=$($check "$answer"); then note=$reason; continue; fi
        WIZ_VALUE=$answer; return 0 ;;
      SPACE) buf+=' ' ;;
      UP|DOWN|LEFT|RIGHT|PGUP|PGDN|HOME|END|OTHER) ;;
      *) buf+=$WIZ_KEY ;;
    esac
  done
}

# ──────────────────────────────────────────────────────────────────────────────── Wi-Fi ──
# wiz_iwd_profile_name SSID: the iwd profile file name for an SSID (without the suffix).
# iwd keeps the SSID as it is when it only has letters, digits, spaces, "_" and "-", and
# otherwise writes "=" followed by the lower-case hex of its bytes.
wiz_iwd_profile_name() {
  local ssid=$1
  if [[ $ssid =~ ^[A-Za-z0-9\ _-]+$ ]]; then
    printf '%s' "$ssid"
  else
    printf '=%s' "$(printf '%s' "$ssid" | LC_ALL=C od -An -v -tx1 | tr -d ' \n')"
  fi
}

# wiz_iwd_escape PASSPHRASE: escape a value the way iwd's settings files expect: backslash,
# tab and carriage return are backslash-escaped, and so is a leading space (\s).
wiz_iwd_escape() {
  local value=$1 out='' char i
  for (( i = 0; i < ${#value}; i++ )); do
    char=${value:i:1}
    case $char in
      \\) out+='\\' ;;
      $'\t') out+='\t' ;;
      $'\r') out+='\r' ;;
      ' ') if (( i == 0 )); then out+='\s'; else out+=' '; fi ;;
      *) out+=$char ;;
    esac
  done
  printf '%s' "$out"
}

# wiz_iwctl_connect INTERFACE SSID PASSPHRASE [HIDDEN]: join a Wi-Fi network with iwctl
# without putting the passphrase on the command line, where any local account could read it
# from /proc. The passphrase goes into an iwd network profile (mode 0600, written to a
# temporary file and renamed) in iwd's state directory, which iwd reads when it connects.
# DEMIARCH_IWD_STATE_DIR overrides that directory (tests). Returns iwctl's status, or 1 when
# the profile could not be written.
wiz_iwctl_connect() {
  local interface=$1 ssid=$2 passphrase=$3 hidden=${4:-0}
  local directory=${DEMIARCH_IWD_STATE_DIR:-/var/lib/iwd} profile temporary
  local -a command=(iwctl station "$interface")
  if [[ $hidden == 1 ]]; then command+=(connect-hidden "$ssid"); else command+=(connect "$ssid"); fi
  if [[ -n $passphrase ]]; then
    [[ $passphrase != *$'\n'* && -n $ssid ]] || return 1
    profile=$directory/$(wiz_iwd_profile_name "$ssid").psk
    [[ -d $directory ]] || { mkdir -p -- "$directory" && chmod 700 -- "$directory"; } || return 1
    temporary=$(umask 077; mktemp "$directory/.demiarch-wifi.XXXXXX") || return 1
    chmod 600 -- "$temporary" || { rm -f -- "$temporary"; return 1; }
    {
      printf '[Security]\nPassphrase=%s\n' "$(wiz_iwd_escape "$passphrase")"
      [[ $hidden == 1 ]] && printf '\n[Settings]\nHidden=true\n'
      true
    } > "$temporary" || { rm -f -- "$temporary"; return 1; }
    mv -f -- "$temporary" "$profile" || { rm -f -- "$temporary"; return 1; }
  fi
  "${command[@]}"
}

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
      wiz_menu Wi-Fi "Let's get online"         "This computer isn't connected to the internet, and the installer needs it to download Arch Linux. No Wi-Fi adapter was found. If you have a network cable, plug it in now." 0         "Check again|I plugged in a cable" "Quit the installer|Nothing has been changed"         || { wiz_quit_prompt || true; continue; }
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
    wiz_menu Wi-Fi "Pick your Wi-Fi network"       "This computer isn't online yet, and the installer needs the internet. Choose your Wi-Fi network from the list."       0 "${items[@]}" || { wiz_quit_prompt || true; continue; }
    if (( WIZ_CHOICE < count )); then
      name=${names[WIZ_CHOICE]} security=${securities[WIZ_CHOICE]}
    else
      case $((WIZ_CHOICE - count)) in
        0) continue ;;
        1) wiz_input Wi-Fi "Hidden network" "Type the exact name of the Wi-Fi network."              "Network name" '' 0 '' || continue
           name=$WIZ_VALUE security=psk ;;
        2) continue ;;
        3) wiz_quit_now ;;
      esac
    fi
    passphrase=''
    if [[ $security != open ]]; then
      wiz_input Wi-Fi "Password for $name" "Type the Wi-Fi password. Press Tab to show or hide it."         "Wi-Fi password" '' 1 '' || continue
      passphrase=$WIZ_VALUE
      WIZ_WIFI_PASSPHRASE=$passphrase
    fi
    wiz_page_start Wi-Fi "Connecting to $name" "This takes a few seconds."
    wiz_page_end "Please wait"
    wiz_iwctl_connect "$wifi" "$name" "$passphrase" >/dev/null 2>&1 || true
    for i in 1 2 3 4 5 6 7 8; do have_internet && break; sleep 2; done
    have_internet || wiz_message Wi-Fi "That didn't work"       "Couldn't get online with \"$name\". Check the password and try again, or pick another network." "Try again" || true
  done
  WIZ_STEPS=(Welcome Drive "Time & Keyboard" Account Review Install Done)
  return 0
}

wiz_quit_prompt() {
  wiz_menu "$WIZ_CURRENT_STEP" "Quit the installer?"     "Nothing on your drives has been changed. You can start again any time." 0     "No, keep going" "Yes, quit|Back to the command line" || return 1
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
    WIZ_MENU_SECTION_TITLE="What this setup covers"
    WIZ_MENU_SECTION_COLOR=$C_ACCENT
    WIZ_MENU_SECTION_LINE_COLOR=$C_DIM
    WIZ_MENU_SECTION_LINES=(
      "1. Drive selection   2. Time zone, keyboard & language"
      "3. Account, desktop & apps   4. Review & confirm"
    )
    local rc=0
    wiz_menu Welcome "Welcome to demiArch" \
"Installs Arch Linux with a ready-to-use desktop.
Nothing is erased or changed until the very last step." \
      0 "Start|Begin the guided setup" "Quit|Close the installer without changing anything" || rc=$?
    WIZ_MENU_SECTION_TITLE='' WIZ_MENU_SECTION_LINES=() WIZ_MENU_SECTION_COLOR='' WIZ_MENU_SECTION_LINE_COLOR=''
    if (( rc != 0 )); then wiz_quit_prompt || true; continue; fi
    [[ $WIZ_CHOICE == 0 ]] && return 0
    wiz_quit_prompt || true
  done
}

# ──────────────────────────────────────────────────────────────────── locale & keymap data ──
wiz_lang_name() {
  case $1 in
    af) echo "Afrikaans" ;; sq) echo "Albanian" ;; am) echo "Amharic" ;; ar) echo "Arabic" ;;
    hy) echo "Armenian" ;; az) echo "Azerbaijani" ;; eu) echo "Basque" ;; be) echo "Belarusian" ;;
    bn) echo "Bengali" ;; bs) echo "Bosnian" ;; bg) echo "Bulgarian" ;; my) echo "Burmese" ;;
    ca) echo "Catalan" ;; zh) echo "Chinese" ;; hr) echo "Croatian" ;; cs) echo "Czech" ;;
    da) echo "Danish" ;; nl) echo "Dutch" ;; en) echo "English" ;; eo) echo "Esperanto" ;;
    et) echo "Estonian" ;; fi) echo "Finnish" ;; fr) echo "French" ;; gl) echo "Galician" ;;
    ka) echo "Georgian" ;; de) echo "German" ;; el) echo "Greek" ;; gu) echo "Gujarati" ;;
    he) echo "Hebrew" ;; hi) echo "Hindi" ;; hu) echo "Hungarian" ;; is) echo "Icelandic" ;;
    id) echo "Indonesian" ;; ga) echo "Irish" ;; it) echo "Italian" ;; ja) echo "Japanese" ;;
    kn) echo "Kannada" ;; kk) echo "Kazakh" ;; km) echo "Khmer" ;; ko) echo "Korean" ;;
    ku) echo "Kurdish" ;; ky) echo "Kyrgyz" ;; lo) echo "Lao" ;; lv) echo "Latvian" ;;
    lt) echo "Lithuanian" ;; lb) echo "Luxembourgish" ;; mk) echo "Macedonian" ;;
    ms) echo "Malay" ;; ml) echo "Malayalam" ;; mt) echo "Maltese" ;; mi) echo "Maori" ;;
    mr) echo "Marathi" ;; mn) echo "Mongolian" ;; ne) echo "Nepali" ;; nb) echo "Norwegian Bokmal" ;;
    nn) echo "Norwegian Nynorsk" ;; fa) echo "Persian" ;; pl) echo "Polish" ;;
    pt) echo "Portuguese" ;; pa) echo "Punjabi" ;; ro) echo "Romanian" ;; ru) echo "Russian" ;;
    sr) echo "Serbian" ;; si) echo "Sinhala" ;; sk) echo "Slovak" ;; sl) echo "Slovenian" ;;
    so) echo "Somali" ;; es) echo "Spanish" ;; sw) echo "Swahili" ;; sv) echo "Swedish" ;;
    tl) echo "Tagalog" ;; tg) echo "Tajik" ;; ta) echo "Tamil" ;; te) echo "Telugu" ;;
    th) echo "Thai" ;; tr) echo "Turkish" ;; uk) echo "Ukrainian" ;; ur) echo "Urdu" ;;
    uz) echo "Uzbek" ;; vi) echo "Vietnamese" ;; cy) echo "Welsh" ;; zu) echo "Zulu" ;;
    *) echo "$1" ;;
  esac
}

wiz_country_name() {
  case $1 in
    US) echo "United States" ;; GB) echo "United Kingdom" ;; CA) echo "Canada" ;;
    AU) echo "Australia" ;; NZ) echo "New Zealand" ;; IE) echo "Ireland" ;;
    ZA) echo "South Africa" ;; IN) echo "India" ;; PH) echo "Philippines" ;;
    SG) echo "Singapore" ;; HK) echo "Hong Kong" ;; TW) echo "Taiwan" ;;
    CN) echo "China" ;; JP) echo "Japan" ;; KR) echo "South Korea" ;;
    DE) echo "Germany" ;; AT) echo "Austria" ;; CH) echo "Switzerland" ;;
    FR) echo "France" ;; BE) echo "Belgium" ;; LU) echo "Luxembourg" ;;
    ES) echo "Spain" ;; MX) echo "Mexico" ;; AR) echo "Argentina" ;;
    CO) echo "Colombia" ;; CL) echo "Chile" ;; PE) echo "Peru" ;; VE) echo "Venezuela" ;;
    PT) echo "Portugal" ;; BR) echo "Brazil" ;; IT) echo "Italy" ;;
    NL) echo "Netherlands" ;; PL) echo "Poland" ;; CZ) echo "Czechia" ;;
    SK) echo "Slovakia" ;; HU) echo "Hungary" ;; RO) echo "Romania" ;;
    BG) echo "Bulgaria" ;; HR) echo "Croatia" ;; SI) echo "Slovenia" ;;
    RS) echo "Serbia" ;; UA) echo "Ukraine" ;; RU) echo "Russia" ;;
    BY) echo "Belarus" ;; GR) echo "Greece" ;; TR) echo "Turkey" ;;
    SE) echo "Sweden" ;; NO) echo "Norway" ;; DK) echo "Denmark" ;;
    FI) echo "Finland" ;; IS) echo "Iceland" ;; EE) echo "Estonia" ;;
    LV) echo "Latvia" ;; LT) echo "Lithuania" ;; IL) echo "Israel" ;;
    SA) echo "Saudi Arabia" ;; AE) echo "UAE" ;; EG) echo "Egypt" ;;
    TH) echo "Thailand" ;; VN) echo "Vietnam" ;; ID) echo "Indonesia" ;;
    MY) echo "Malaysia" ;; PK) echo "Pakistan" ;; BD) echo "Bangladesh" ;;
    IR) echo "Iran" ;; KZ) echo "Kazakhstan" ;; GE) echo "Georgia" ;;
    AM) echo "Armenia" ;; AZ) echo "Azerbaijan" ;;
    *) echo "$1" ;;
  esac
}

wiz_locale_label() {
  local loc=$1 base lang country lang_name country_name
  base=${loc%%.*}
  base=${base%%@*}
  if [[ $base == *_* ]]; then
    lang=${base%%_*}
    country=${base#*_}
    lang_name=$(wiz_lang_name "$lang")
    country_name=$(wiz_country_name "$country")
    if [[ $lang_name != "$lang" || $country_name != "$country" ]]; then
      printf '%s (%s)' "$lang_name" "$country_name"
      return
    fi
  fi
  printf '%s' "$loc"
}

# wiz_list_locales: prints "locale|Friendly Label|locale" lines for all UTF-8 locales.
wiz_list_locales() {
  local src=${DEMIARCH_LOCALE_GEN:-/etc/locale.gen}
  local -a codes=()
  if [[ -r $src ]]; then
    mapfile -t codes < <(grep -oE '^#?[a-zA-Z0-9_@.-]+\.UTF-8[[:space:]]+UTF-8' "$src"       | sed 's/^#//; s/[[:space:]].*//' | sort -u)
  fi
  if (( ${#codes[@]} == 0 )); then
    codes=(
      ar_EG.UTF-8 bg_BG.UTF-8 ca_ES.UTF-8 cs_CZ.UTF-8 da_DK.UTF-8
      de_AT.UTF-8 de_CH.UTF-8 de_DE.UTF-8 el_GR.UTF-8 en_AU.UTF-8
      en_CA.UTF-8 en_GB.UTF-8 en_IE.UTF-8 en_IN.UTF-8 en_NZ.UTF-8
      en_US.UTF-8 en_ZA.UTF-8 es_AR.UTF-8 es_CL.UTF-8 es_CO.UTF-8
      es_ES.UTF-8 es_MX.UTF-8 et_EE.UTF-8 fi_FI.UTF-8 fr_BE.UTF-8
      fr_CA.UTF-8 fr_CH.UTF-8 fr_FR.UTF-8 he_IL.UTF-8 hi_IN.UTF-8
      hr_HR.UTF-8 hu_HU.UTF-8 id_ID.UTF-8 is_IS.UTF-8 it_IT.UTF-8
      ja_JP.UTF-8 ko_KR.UTF-8 lt_LT.UTF-8 lv_LV.UTF-8 nb_NO.UTF-8
      nl_BE.UTF-8 nl_NL.UTF-8 pl_PL.UTF-8 pt_BR.UTF-8 pt_PT.UTF-8
      ro_RO.UTF-8 ru_RU.UTF-8 sk_SK.UTF-8 sl_SI.UTF-8 sr_RS.UTF-8
      sv_SE.UTF-8 th_TH.UTF-8 tr_TR.UTF-8 uk_UA.UTF-8 vi_VN.UTF-8
      zh_CN.UTF-8 zh_HK.UTF-8 zh_TW.UTF-8
    )
  fi
  local code
  for code in "${codes[@]}"; do
    printf '%s|%s|%s\n' "$code" "$(wiz_locale_label "$code")" "$code"
  done
}

wiz_keymap_label() {
  case $1 in
    us)          echo "English (US - QWERTY)" ;;
    us-acentos)  echo "English (US - International)" ;;
    uk)          echo "English (UK)" ;;
    dvorak)      echo "English (Dvorak)" ;;
    colemak)     echo "English (Colemak)" ;;
    de|de-latin1|de-latin1-nodeadkeys) echo "German ($1)" ;;
    fr|fr-latin1|fr-latin9) echo "French ($1)" ;;
    cf)          echo "French (Canada)" ;;
    es)          echo "Spanish (Spain)" ;;
    la-latin1)   echo "Spanish (Latin America)" ;;
    it)          echo "Italian" ;;
    pt-latin1)   echo "Portuguese (Portugal)" ;;
    br-abnt2)    echo "Portuguese (Brazil ABNT2)" ;;
    nl|nl2)      echo "Dutch ($1)" ;;
    pl|pl2)      echo "Polish ($1)" ;;
    ru)          echo "Russian" ;;
    ua)          echo "Ukrainian" ;;
    sv-latin1)   echo "Swedish" ;;
    no|no-latin1) echo "Norwegian ($1)" ;;
    dk|dk-latin1) echo "Danish ($1)" ;;
    fi|fi-latin1) echo "Finnish ($1)" ;;
    jp106)       echo "Japanese (106-key)" ;;
    cz|cz-lat2)  echo "Czech ($1)" ;;
    sk-qwerty|sk-qwertz) echo "Slovak ($1)" ;;
    hu|hu101)    echo "Hungarian ($1)" ;;
    trq|trf)     echo "Turkish ($1)" ;;
    ro)          echo "Romanian" ;;
    gr)          echo "Greek" ;;
    il)          echo "Hebrew" ;;
    be-latin1)   echo "Belgian" ;;
    sg|sg-latin1) echo "Swiss German ($1)" ;;
    fr_CH|fr_CH-latin1) echo "Swiss French ($1)" ;;
    *)           echo "$1" ;;
  esac
}

# wiz_list_keymaps: prints "keymap|Friendly Label|keymap" lines for all available keymaps.
wiz_list_keymaps() {
  local -a maps=()
  mapfile -t maps < <(localectl list-keymaps 2>/dev/null || true)
  if (( ${#maps[@]} == 0 )); then
    mapfile -t maps < <(find /usr/share/kbd/keymaps /usr/share/keymaps       \( -name '*.map.gz' -o -name '*.map' \) -printf '%f\n' 2>/dev/null       | sed -E 's/\.map(\.gz)?$//' | sort -u)
  fi
  if (( ${#maps[@]} == 0 )); then
    maps=(
      be-latin1 br-abnt2 cf colemak cz de de-latin1 de-latin1-nodeadkeys
      dk dvorak es "fi" fr fr-latin9 fr_CH gr hu il it jp106 la-latin1
      nl no pl pt-latin1 ro ru sg sv-latin1 trq ua uk us us-acentos
    )
  fi
  local km
  for km in "${maps[@]}"; do
    [[ -n $km ]] || continue
    printf '%s|%s|%s\n' "$km" "$(wiz_keymap_label "$km")" "$km"
  done
}

# ─────────────────────────────────────────────────────────────────────────────── questions ──
wiz_screen_drive() {
  local i info
  local -a items=()
  WIZ_CURRENT_STEP=Drive
  for i in "${!CANDIDATES[@]}"; do
    info=$(contents "${CANDIDATES[i]}")
    items+=("${CANDIDATE_LABELS[i]}|${CANDIDATES[i]} - right now it ${info}")
  done
  if (( ${#CANDIDATES[@]} == 1 )); then
    wiz_menu Drive "Which drive should demiArch use?"       "This is the only drive demiArch can use. Everything on it will be erased, but only at the final step."       0 "${items[@]}" || return 1
    WIZ_DISKS=${CANDIDATES[0]}
    return 0
  fi
  WIZ_MULTI=1
  WIZ_TICKED=''
  for i in "${!CANDIDATES[@]}"; do
    [[ " ${DEMIARCH_DISKS:-} " == *" ${CANDIDATES[i]} "* ]] && WIZ_TICKED+="$i "
  done
  [[ -n $WIZ_TICKED ]] || WIZ_TICKED=0
  if wiz_menu Drive "Which drive should demiArch use?"     "Choose the drive to install onto with the Space bar. Everything on it will be erased, but only at the final step. Tick more than one to join them into a single big drive."     0 "${items[@]}"; then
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
  local total=0 largest=0 index bytes mirror sel=0
  for index in "${!CANDIDATES[@]}"; do
    [[ " $WIZ_DISKS " == *" ${CANDIDATES[index]} "* ]] || continue
    bytes=${CANDIDATE_BYTES[index]}
    total=$(( total + bytes )); (( bytes > largest )) && largest=$bytes
  done
  mirror=$(( total / 2 < total - largest ? total / 2 : total - largest ))
  case ${WIZ_LAYOUT:-single} in raid1) sel=1 ;; raid0) sel=2 ;; esac
  WIZ_CURRENT_STEP=Drive
  wiz_menu Drive "How should your ${#disks[@]} drives work together?" "" "$sel"     "One big drive (single)|All space usable, about $(hardware_size "$total"). If one drive dies, files on both are lost."     "Safety mirror (RAID 1)|Every file is kept on two drives, about $(hardware_size "$mirror"). Survives one dead drive."     "Striped for speed (RAID 0)|All space usable, about $(hardware_size "$total"), faster writes. If one drive dies, all files are lost."     || return 1
  case $WIZ_CHOICE in
    0) WIZ_LAYOUT=single ;;
    1) WIZ_LAYOUT=raid1 ;;
    *) WIZ_LAYOUT=raid0 ;;
  esac
}

# wiz_valid_timezone TZ: true when TZ is a safe, known IANA time zone name.
# Rejects empty values, leading/trailing slashes, empty segments, "." / ".." segments,
# and characters outside [A-Za-z0-9._+-/], then checks timedatectl list-timezones (when
# available) or /usr/share/zoneinfo/<TZ>.
wiz_valid_timezone() {
  local tz=${1:-}
  [[ -n $tz ]] || return 1
  [[ $tz != /* && $tz != */ && $tz != *//* ]] || return 1
  [[ $tz != . && $tz != .. && $tz != ./* && $tz != ../* && $tz != */. && $tz != */.. && $tz != */./* && $tz != */../* ]] || return 1
  [[ $tz =~ ^[A-Za-z0-9_+.-]+(/[A-Za-z0-9_+.-]+)*$ ]] || return 1
  if command -v timedatectl >/dev/null 2>&1; then
    local listed
    if listed=$(timedatectl list-timezones 2>/dev/null) && [[ -n $listed ]]; then
      grep -qxF -- "$tz" <<< "$listed"
      return $?
    fi
  fi
  [[ -f /usr/share/zoneinfo/$tz ]]
}

wiz_screen_timezone() {
  local guess=${WIZ_TIMEZONE:-${DEMIARCH_TIMEZONE:-}} region zone
  local -a regions=() zones=() all_zones=() items=()
  WIZ_CURRENT_STEP="Time & Keyboard"
  if [[ -z $guess ]]; then
    if [[ -n ${DRY_RUN:-} ]]; then guess=UTC
    else guess=$(curl -fsS -m 3 https://ipapi.co/timezone 2>/dev/null || true); fi
  fi
  wiz_valid_timezone "${guess:-}" || guess=UTC
  while true; do
    wiz_menu "Time & Keyboard" "What is your time zone?"       "The clock and calendar use this. Network time sync (NTP) is enabled automatically." 0       "$guess|The best guess for where this computer is"       "Search all time zones|Type any city or region name (e.g. Los Angeles, London, Tokyo)"       "Browse by region and city|Pick your region first, then your city (both searchable)" || return 1
    if [[ $WIZ_CHOICE == 0 ]]; then
      WIZ_TIMEZONE=$guess
      return 0
    elif [[ $WIZ_CHOICE == 1 ]]; then
      items=("UTC|UTC (Coordinated Universal Time)|UTC")
      mapfile -t all_zones < <(cd /usr/share/zoneinfo 2>/dev/null && find . -maxdepth 3 -type f -printf '%P\n'         | grep -E '^[A-Z][^/]*/' | grep -vE '^(Etc|SystemV|US|posix|right)/' | sort)
      for zone in "${all_zones[@]}"; do
        items+=("$zone|${zone//_/ }|$zone")
      done
      if wiz_searchable_menu "Time & Keyboard" "Search time zones"         "Type a city or region name to filter the full list, then press Enter." "$guess" "${items[@]}"; then
        WIZ_TIMEZONE=$WIZ_VALUE
        return 0
      fi
      continue
    fi
    # Browse by region, then city — both searchable.
    while true; do
      mapfile -t regions < <(find /usr/share/zoneinfo -mindepth 1 -maxdepth 1 -type d -printf '%f\n' 2>/dev/null         | grep -E '^[A-Z]' | grep -vE '^(Etc|SystemV|US)$' | sort)
      items=("UTC|UTC (Coordinated Universal Time)|UTC")
      for region in "${regions[@]}"; do
        items+=("$region|${region//_/ }|$region")
      done
      wiz_searchable_menu "Time & Keyboard" "Choose your region"         "Type to filter regions, or use up/down to browse." "${guess%%/*}" "${items[@]}" || break
      if [[ $WIZ_VALUE == UTC ]]; then WIZ_TIMEZONE=UTC; return 0; fi
      region=$WIZ_VALUE
      mapfile -t zones < <(cd "/usr/share/zoneinfo/$region" && find . -type f -printf '%P\n' | sort)
      items=()
      for zone in "${zones[@]}"; do
        items+=("$region/$zone|${zone//_/ }|$region/$zone")
      done
      if wiz_searchable_menu "Time & Keyboard" "Choose your city in ${region//_/ }"         "Type a city name to filter, then press Enter." "$guess" "${items[@]}"; then
        WIZ_TIMEZONE=$WIZ_VALUE
        return 0
      fi
    done
  done
}

wiz_screen_keymap() {
  local current=${WIZ_KEYMAP:-${DEMIARCH_KEYMAP:-us}}
  local -a items=()
  mapfile -t items < <(wiz_list_keymaps)
  wiz_searchable_menu "Time & Keyboard" "Which keyboard do you use?"     "Type to search. This sets what the keys type, both now and on your new system."     "$current" "${items[@]}" || return 1
  WIZ_KEYMAP=$WIZ_VALUE
  if [[ -z ${DRY_RUN:-} ]] && command -v loadkeys >/dev/null 2>&1; then
    loadkeys "$WIZ_KEYMAP" >/dev/null 2>&1 || true
  fi
}

wiz_screen_language() {
  local current=${WIZ_LOCALE:-${DEMIARCH_LOCALE:-en_US.UTF-8}}
  local -a items=()
  mapfile -t items < <(wiz_list_locales)
  wiz_searchable_menu "Time & Keyboard" "Which language do you want?"     "Type to search. This sets the language of menus and messages."     "$current" "${items[@]}" || return 1
  WIZ_LOCALE=$WIZ_VALUE
}

wiz_screen_hostname() {
  WIZ_CURRENT_STEP=Account
  wiz_input Account "Name your computer"     "This is the name your computer shows on your network. Use lowercase letters, numbers and dashes."     "Computer name" "${WIZ_HOSTNAME:-${DEMIARCH_HOSTNAME:-demiarch}}" 0 ok_hostname || return 1
  WIZ_HOSTNAME=$WIZ_VALUE
}

wiz_screen_user() {
  WIZ_CURRENT_STEP=Account
  wiz_input Account "Create your account"     "Choose the username you log in with. This account gets administrator (sudo) access. Use lowercase letters and numbers, starting with a letter, like alex."     "Your username" "${WIZ_USER:-${DEMIARCH_USER:-}}" 0 ok_user || return 1
  WIZ_USER=$WIZ_VALUE
}

wiz_screen_password() {
  local first
  WIZ_CURRENT_STEP=Account
  if [[ -n ${DEMIARCH_PASSWORD:-} || -n ${DRY_RUN:-} ]]; then return 0; fi
  while true; do
    wiz_input Account "Choose a password"       "You'll use this password to log in and for administrator tasks. Press Tab at any time to show or hide what you typed."       "Password" '' 1 '' || return 1
    first=$WIZ_VALUE
    if wiz_input Account "Type it once more" "Type the same password again, to be sure."       "Password again" '' 1 ''; then
      [[ $WIZ_VALUE == "$first" ]] && { WIZ_PASSWORD=$first; return 0; }
      wiz_message Account "Those didn't match" "The two passwords were different. Let's try again." "Try again" || true
    fi
  done
}

wiz_screen_desktop() {
  WIZ_CURRENT_STEP=Account
  local sel=0
  case ${WIZ_PROFILE:-floating} in none) sel=1 ;; esac
  wiz_menu Account "What should you see after you log in?"     "Hyprland is the demiArch desktop. Minimal is the base system with a text login. Not sure? Choose the first one." "$sel"     "Hyprland|The demiArch desktop, starting in Floating. Switch to Tiling any time after you log in."     "Minimal|The base system only, with a text login, if you want to build the rest yourself." || return 1
  case $WIZ_CHOICE in
    0) [[ $WIZ_PROFILE == tiling ]] || WIZ_PROFILE=floating ;;
    *) WIZ_PROFILE=none ;;
  esac
}

# The apps come from one catalog, lib/app-choices.sh (#596).
WIZ_APPS=()
WIZ_APP_GROUPS=()

wiz_apps_init() {
  local entry id cat name source initial desc i profile_apps skip_list
  if ! declare -p DEMIARCH_APP_CATALOG >/dev/null 2>&1; then
    # shellcheck source=core/lib/app-choices.sh
    source "$DEMIARCH_ROOT/lib/app-choices.sh"
  fi
  local first=0
  [[ -v WIZ_APPS_TICKED ]] || { first=1; WIZ_APPS_TICKED=''; }
  WIZ_APPS=() WIZ_APP_GROUPS=()
  profile_apps=" $(desktop_choice_profile_apps) "
  skip_list=" ${DEMIARCH_SKIP_APPS:-} "
  skip_list=${skip_list//,/ }
  skip_list=${skip_list//thunar/nautilus}
  i=0
  for entry in "${DEMIARCH_APP_CATALOG[@]}"; do
    IFS='|' read -r id cat name source initial desc <<< "$entry"
    WIZ_APPS+=("$id|$name [$source]|$desc")
    WIZ_APP_GROUPS+=("$cat")
    if (( first )); then
      if [[ $profile_apps == *" $id "* ]]; then
        if [[ -v DEMIARCH_SKIP_APPS ]]; then
          [[ $skip_list == *" $id "* ]] && initial=0 || initial=1
        fi
      elif [[ -v DEMIARCH_EXTRA_APPS ]]; then
        local extras=" ${DEMIARCH_EXTRA_APPS//,/ } "
        [[ $extras == *" $id "* ]] && initial=1 || initial=0
      fi
      [[ $initial != 1 ]] || WIZ_APPS_TICKED+="$i "
    fi
    i=$((i + 1))
  done
  # Optional local AI assistant (#610). Not a catalog app: stored as a positive opt-in.
  local model size hint
  model=$(hardware_assistant_model)
  size=$(hardware_assistant_size "$model")
  hint="Private assistant on this computer. Model $model, about $size, downloaded the first time it is opened."
  WIZ_APPS+=("local-assistant|Local AI assistant|$hint")
  WIZ_APP_GROUPS+=("Local AI")
  if (( first )); then
    if [[ -v DEMIARCH_LOCAL_ASSISTANT ]]; then
      case ${DEMIARCH_LOCAL_ASSISTANT,,} in
        yes|on|1|true) WIZ_APPS_TICKED+="$i " ;;
      esac
    elif [[ $(hardware_assistant_default_on) == yes ]]; then
      WIZ_APPS_TICKED+="$i "
    fi
  fi

}

# wiz_screen_apps: which apps to install, by category. Space ticks or unticks one; several can
# be ticked in a category. Not asked with no desktop.
wiz_screen_apps() {
  WIZ_CURRENT_STEP=Account
  local item i j id cat name source initial desc skip='' extra='' items=() rc=0 warning=0
  local any app joined=''
  local -a empty=()
  wiz_apps_init
  # Only the names and source tags are listed (#137, #596): the highlighted app's description
  # is shown in the hint space (#138).
  for item in "${WIZ_APPS[@]}"; do
    item=${item#*|}
    items+=("${item%%|*}|${item#*|}")
  done
  while true; do
    # Not prefix assignments: bash puts those back when the function returns, and the ticks
    # would be lost.
    rc=0
    WIZ_MULTI=1 WIZ_MULTI_NONE_OK=1 WIZ_TICKED=$WIZ_APPS_TICKED
    WIZ_MENU_GROUPED=1
    wiz_menu Account "Which apps should come with the desktop?" \
      "Pick as many apps as you like. Space ticks an app (a = all, n = none), Enter continues. [Official]: Arch repositories. [AUR]: community build scripts. [Direct]: the vendor's installer." 0 \
      "${items[@]}" || rc=$?
    WIZ_MULTI=0 WIZ_MULTI_NONE_OK= WIZ_MENU_GROUPED=0
    (( rc == 0 )) || return 1
    WIZ_APPS_TICKED=$WIZ_TICKED

    # Warn when a category that normally has an app is empty. The other categories are optional
    # and start empty, so keeping the defaults does not show a warning.
    empty=()
    for i in "${!DEMIARCH_APP_CATALOG[@]}"; do
      IFS='|' read -r id cat name source initial desc <<< "${DEMIARCH_APP_CATALOG[i]}"
      [[ $initial == 1 ]] || continue
      any=0
      for j in "${!WIZ_APPS[@]}"; do
        if [[ ${WIZ_APP_GROUPS[j]} == "$cat" && " $WIZ_APPS_TICKED " == *" $j "* ]]; then any=1; fi
      done
      (( any )) || empty+=("$cat")
    done
    (( ${#empty[@]} )) || break
    joined=''
    for cat in "${empty[@]}"; do joined+="${joined:+, }$cat"; done
    WIZ_MENU_SECTION_TITLE="$S_WARN No apps chosen in some categories"
    WIZ_MENU_SECTION_COLOR=$C_YELLOW
    WIZ_MENU_SECTION_LINE_COLOR=''
    WIZ_MENU_SECTION_LINES=("Empty: $joined")
    warning=0
    wiz_menu Account "Continue with some categories empty?" \
      "No apps are selected for: $joined. You can go back and choose some, or continue and add apps later." 0 \
      "Go back and choose apps|Keep your ticks and return to the apps page" \
      "Yes, continue anyway|Install no apps from these categories" || warning=$?
    WIZ_MENU_SECTION_TITLE='' WIZ_MENU_SECTION_LINES=()
    (( warning == 0 )) && [[ $WIZ_CHOICE == 1 ]] && break
  done

  # Keep the established order of the default apps, then Ghostty.
  for app in $(desktop_choice_profile_apps); do
    for i in "${!WIZ_APPS[@]}"; do
      id=${WIZ_APPS[i]%%|*}
      [[ $id == "$app" ]] || continue
      [[ " $WIZ_APPS_TICKED " == *" $i "* ]] || skip+="$app "
    done
  done
  WIZ_LOCAL_ASSISTANT=no
  for i in "${!WIZ_APPS[@]}"; do
    id=${WIZ_APPS[i]%%|*}
    if [[ $id == local-assistant ]]; then
      [[ " $WIZ_APPS_TICKED " == *" $i "* ]] && WIZ_LOCAL_ASSISTANT=yes
      continue
    fi
    if [[ " $(desktop_choice_profile_apps) " != *" $id "* && " $WIZ_APPS_TICKED " == *" $i "* ]]; then
      extra+="$id "
    fi
  done
  WIZ_SKIP_APPS=${skip% }
  WIZ_EXTRA_APPS=${extra% }
}

# wiz_screen_options: optional system choices reachable from Review without adding clicks to
# the default path. Defaults match core/install.sh.
wiz_screen_options() {
  WIZ_CURRENT_STEP=Review
  while true; do
    local fn_desc lib32_desc
    if [[ -n ${WIZ_FULLNAME:-} ]]; then fn_desc="Currently: $WIZ_FULLNAME"
    else fn_desc="Optional display name for your user account (currently blank)"; fi
    if [[ ${WIZ_LIB32:-yes} == no ]]; then lib32_desc="Currently: Off (smaller install, no 32-bit Steam/Wine drivers)"
    else lib32_desc="Currently: On (recommended for Steam and 32-bit games)"; fi
    wiz_menu Review "System options"       "These defaults work for most people. Change anything you want, then go back to Review." 0       "Done, back to Review|Keep these settings"       "Account display name|$fn_desc"       "32-bit graphics & multilib|$lib32_desc" || return 0
    case $WIZ_CHOICE in
      0) return 0 ;;
      1)
        if wiz_input Review "Account display name" "Optional full name shown on login screens and in account settings. Leave blank or press Ctrl+U then Enter to clear." "Display name" "${WIZ_FULLNAME:-}" 0 ok_fullname 1; then
          WIZ_FULLNAME=$WIZ_VALUE
        fi ;;
      2)
        if [[ ${WIZ_LIB32:-yes} == no ]]; then WIZ_LIB32=yes; else WIZ_LIB32=no; fi ;;
    esac
  done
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
    case $WIZ_LAYOUT in
      raid1) printf 'Drives work as:  safety mirror (RAID 1)\n' ;;
      raid0) printf 'Drives work as:  striped for speed (RAID 0)\n' ;;
      *)     printf 'Drives work as:  one big drive (single)\n' ;;
    esac
  fi
  printf 'Time & locale:   %s  |  %s  |  keymap %s\n' "$WIZ_TIMEZONE" "$WIZ_LOCALE" "$WIZ_KEYMAP"
  if [[ -n ${WIZ_FULLNAME:-} ]]; then
    printf 'Account & host:  %s (%s, admin) on %s\n' "$WIZ_USER" "$WIZ_FULLNAME" "$WIZ_HOSTNAME"
  else
    printf 'Account & host:  %s (admin) on %s\n' "$WIZ_USER" "$WIZ_HOSTNAME"
  fi
  local desk_s app_s lib32_s
  case $WIZ_PROFILE in
    none)   desk_s="Minimal (base system only, text login)" ;;
    tiling) desk_s="Hyprland (demiArch desktop, starting in Tiling)" ;;
    *)      desk_s="Hyprland (demiArch desktop)" ;;
  esac
  if [[ $WIZ_PROFILE != none ]]; then
    if [[ -n ${WIZ_SKIP_APPS:-} ]]; then app_s="skipping ${WIZ_SKIP_APPS// /, }"
    else app_s="all default apps"; fi
    printf 'Desktop & apps:  %s (%s)\n' "$desk_s" "$app_s"
    [[ -z ${WIZ_EXTRA_APPS:-} ]] || printf 'Extra apps:      %s\n' "${WIZ_EXTRA_APPS// /, }"
    if [[ ${WIZ_LOCAL_ASSISTANT:-no} == yes ]]; then
      printf 'Local AI assistant: on (%s)\n' "$(hardware_assistant_model)"
    else
      printf 'Local AI assistant: off\n'
    fi
  else
    printf 'Desktop:         %s\n' "$desk_s"
  fi
  if [[ ${WIZ_LIB32:-yes} == no ]]; then lib32_s="off (multilib disabled)"
  else lib32_s="on (multilib enabled)"; fi
  printf '32-bit drivers:  %s\n' "$lib32_s"
}

# wiz_screen_review: the summary, and a way back to any answer. 0 = install, 1 = back,
# 2 = go change something (WIZ_JUMP names the screen).
wiz_screen_review() {
  local -a summary_lines=()
  WIZ_CURRENT_STEP=Review
  while true; do
    mapfile -t summary_lines < <(wiz_summary)
    WIZ_MENU_SECTION_TITLE="Installation summary"
    WIZ_MENU_SECTION_COLOR=$C_ACCENT
    WIZ_MENU_SECTION_LINE_COLOR=''
    WIZ_MENU_SECTION_LINES=("${summary_lines[@]}")
    local rc=0
    wiz_menu Review "Does this look right?"       "Nothing has been changed yet. Review your choices below, or pick any item to change it." 0       "Looks good, continue|You'll be asked to confirm before anything is erased"       "Change the drive" "Change the time zone" "Change the keyboard or language"       "Change the computer name or account" "Change the desktop or its apps"       "Change system options|Optional display name and 32-bit gaming drivers" || rc=$?
    WIZ_MENU_SECTION_TITLE='' WIZ_MENU_SECTION_LINES=() WIZ_MENU_SECTION_LINE_COLOR=''
    (( rc == 0 )) || return 1
    case $WIZ_CHOICE in
      0) wiz_screen_confirm && return 0 ;;
      1) WIZ_JUMP=drive WIZ_JUMP_END=layout; return 2 ;;
      2) WIZ_JUMP=timezone WIZ_JUMP_END=timezone; return 2 ;;
      3) WIZ_JUMP=keymap WIZ_JUMP_END=language; return 2 ;;
      4) WIZ_JUMP=hostname WIZ_JUMP_END=password; return 2 ;;
      5) WIZ_JUMP=desktop WIZ_JUMP_END=apps; return 2 ;;
      6) wiz_screen_options ;;
    esac
  done
}

# wiz_screen_confirm: the one yes that allows erasing. The safe answer is the first one.
wiz_screen_confirm() {
  local index
  local -a warn_lines=()
  for index in "${!CANDIDATES[@]}"; do
    if [[ " $WIZ_DISKS " == *" ${CANDIDATES[index]} "* ]]; then
      warn_lines+=("${S_BULLET} ${CANDIDATE_LABELS[index]} (${CANDIDATES[index]})")
      warn_lines+=("  Currently: $(contents "${CANDIDATES[index]}")")
    fi
  done
  local rc=0
  if [[ -n ${DRY_RUN:-} ]]; then
    WIZ_MENU_SECTION_TITLE="Target drive(s) - dry run only"
    WIZ_MENU_SECTION_COLOR=$C_YELLOW
    WIZ_MENU_SECTION_LINE_COLOR=''
    WIZ_MENU_SECTION_LINES=("${warn_lines[@]}")
    wiz_menu Review "Practice run: nothing will be erased"       "This is a dry run, so the installer only shows its plan and changes nothing. A real install would completely erase:" 0       "No, go back|Nothing will be changed"       "Show me the plan|Print what a real install would do" || rc=$?
  else
    WIZ_MENU_SECTION_TITLE="${S_WARN} PERMANENT DATA LOSS - THESE DRIVES WILL BE ERASED"
    WIZ_MENU_SECTION_COLOR=$C_RED
    WIZ_MENU_SECTION_LINE_COLOR=$C_YELLOW
    WIZ_MENU_SECTION_LINES=("${warn_lines[@]}")
    wiz_menu Review "Last check: erase this drive?"       "Every partition, operating system, and file on the drive(s) listed below will be permanently wiped. This cannot be undone." 0       "No, go back|Safe choice - nothing will be changed"       "Yes, erase and install demiArch|Permanently wipes the drive(s) above and starts the install" || rc=$?
  fi
  WIZ_MENU_SECTION_TITLE='' WIZ_MENU_SECTION_LINES=() WIZ_MENU_SECTION_LINE_COLOR=''
  (( rc == 0 )) || return 1
  [[ $WIZ_CHOICE == 1 ]] || return 1
  WIZ_CONFIRMED=1
}

# wiz_questions: every question, with Back and the review page. On return the DEMIARCH_*
# variables the rest of install.sh reads are set, and WIZ_CONFIRMED is 1.
wiz_questions() {
  local -a screens=(drive layout timezone keymap language hostname user password desktop apps review)
  local review_index=$(( ${#screens[@]} - 1 ))
  local i=0 direction=1 edit=0 edit_end=0 name rc j
  WIZ_DISKS=${DEMIARCH_DISKS:-}
  WIZ_LAYOUT=${DEMIARCH_LAYOUT:-single}
  WIZ_TIMEZONE=${DEMIARCH_TIMEZONE:-}
  WIZ_KEYMAP=${DEMIARCH_KEYMAP:-us}
  WIZ_LOCALE=${DEMIARCH_LOCALE:-en_US.UTF-8}
  WIZ_HOSTNAME=${DEMIARCH_HOSTNAME:-}
  WIZ_USER=${DEMIARCH_USER:-}
  WIZ_FULLNAME=${DEMIARCH_FULLNAME:-}
  WIZ_PASSWORD=${DEMIARCH_PASSWORD:-}
  WIZ_PROFILE=${DEMIARCH_PROFILE:-floating}
  # Not set: the new-install defaults. Set, even empty: exactly the apps named are left out.
  if [[ -v DEMIARCH_SKIP_APPS ]]; then WIZ_SKIP_APPS=$DEMIARCH_SKIP_APPS
  else WIZ_SKIP_APPS=$DEMIARCH_DEFAULT_OFF_APPS; fi
  WIZ_LIB32=${DEMIARCH_LIB32_DRIVERS:-${HW_LIB32_DRIVERS:-yes}}
  unset WIZ_APPS_TICKED
  WIZ_EXTRA_APPS=${DEMIARCH_EXTRA_APPS:-}
  wiz_apps_init
  WIZ_PROFILE=$(desktop_profile_name "$WIZ_PROFILE")
  case $WIZ_PROFILE in hyprland) WIZ_PROFILE=floating ;; minimal) WIZ_PROFILE=none ;; esac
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
      WIZ_EXTRA_APPS=
      WIZ_LOCAL_ASSISTANT=no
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
  DEMIARCH_FULLNAME=$WIZ_FULLNAME
  [[ -z $WIZ_PASSWORD ]] || DEMIARCH_PASSWORD=$WIZ_PASSWORD
  DEMIARCH_PROFILE=$WIZ_PROFILE
  DEMIARCH_SKIP_APPS=$WIZ_SKIP_APPS
  if [[ $WIZ_PROFILE != none ]]; then DEMIARCH_EXTRA_APPS=${WIZ_EXTRA_APPS:-}; fi
  if [[ $WIZ_PROFILE != none ]]; then DEMIARCH_LOCAL_ASSISTANT=${WIZ_LOCAL_ASSISTANT:-no}
  else DEMIARCH_LOCAL_ASSISTANT=no
  fi
  if [[ ${WIZ_LIB32:-yes} == no ]]; then
    DEMIARCH_LIB32_DRIVERS=no
  elif [[ -n ${DEMIARCH_LIB32_DRIVERS:-} && $DEMIARCH_LIB32_DRIVERS == no && ${WIZ_LIB32:-yes} == yes ]]; then
    DEMIARCH_LIB32_DRIVERS=yes
  fi
}

# ──────────────────────────────────────────────────────────────────────────────── installing ──
WIZ_SUBSTEP=''
WIZ_FEED_LINES=()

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
    desktop) echo "Installing your desktop" ;;
    finish)  echo "Finishing up" ;;
  esac
}

# wiz_stage_bounds KEY HAS_DESKTOP: prints "start_pct end_pct" for weighted progress.
wiz_stage_bounds() {
  local key=$1 has_desktop=${2:-1}
  if (( has_desktop )); then
    case $key in
      drive)   echo "0 3" ;;
      base)    echo "3 36" ;;
      setup)   echo "36 46" ;;
      boot)    echo "46 48" ;;
      account) echo "48 49" ;;
      desktop) echo "49 98" ;;
      finish)  echo "98 100" ;;
      *)       echo "0 100" ;;
    esac
  else
    case $key in
      drive)   echo "0 5" ;;
      base)    echo "5 80" ;;
      setup)   echo "80 93" ;;
      boot)    echo "93 96" ;;
      account) echo "96 98" ;;
      finish)  echo "98 100" ;;
      *)       echo "0 100" ;;
    esac
  fi
}

# wiz_desktop_parts: lists the desktop parts "demiarch install --profile" installs, in order,
# one "module<TAB>title" line each. A module's dependencies come first, as module_install
# installs them. Prints nothing when the desktop profiles cannot be read (for example when
# wizard.sh is sourced on its own), and the desktop stage then keeps plain package progress.
wiz_desktop_parts() {
  declare -F desktop_wanted_modules > /dev/null && declare -F module_get > /dev/null || return 0
  local profile=${DEMIARCH_PROFILE:-floating} module
  [[ $profile == none ]] && return 0
  local -a stack=()
  _wiz_desktop_part() {
    local name=$1 title d
    [[ " ${stack[*]-} " != *" $name "* ]] || return 0
    stack+=("$name")
    for d in $(module_get "$name" depends 2> /dev/null); do _wiz_desktop_part "$d"; done
    title=$(module_get "$name" title 2> /dev/null) || title=''
    printf '%s\t%s\n' "$name" "${title:-$name}"
  }
  for module in $(desktop_wanted_modules "$profile" 2> /dev/null); do
    stack=()
    _wiz_desktop_part "$module"
  done
  unset -f _wiz_desktop_part
}

# ─────────────────────────────────────────────────────────── live download progress (#600) ──
# When its output goes to the log file, pacman prints no progress bars. It writes one
# " <package> downloading..." line when each download starts, and "installing <package>..."
# for each package instead of "(N/M) installing <package>". Downloads are therefore measured
# from the package cache: the bytes added since the transaction's "Total Download Size" line,
# compared with that size, once a second. Everything here only feeds the progress page. Any
# failure is ignored, so progress reporting can never stop or fail an install.

WIZ_DL_ACTIVE=0
WIZ_DL_TOTAL=0
WIZ_DL_ID=0
WIZ_DL_STARTED=0
WIZ_DL_FILES=0
WIZ_DL_PKGS=0
WIZ_DL_LO=12
WIZ_DL_HI=42

# wiz_cache_bytes: prints the bytes in the pacman package caches the install downloads into.
wiz_cache_bytes() {
  local dir size total=0
  local -a dirs=()
  if [[ -n ${DEMIARCH_PACMAN_CACHE_DIR:-} ]]; then
    dirs=("$DEMIARCH_PACMAN_CACHE_DIR")
  else
    dirs=(/mnt/var/cache/pacman/pkg /var/cache/pacman/pkg)
  fi
  for dir in "${dirs[@]}"; do
    [[ -d $dir && -r $dir ]] || continue
    size=$(timeout 5 du -sb -- "$dir" 2>/dev/null | awk '{ print $1 }') || size=0
    [[ $size =~ ^[0-9]+$ ]] || size=0
    total=$(( total + size ))
  done
  printf '%s\n' "$total"
  return 0
}

# wiz_size_bytes NUMBER UNIT: prints a pacman size such as "123.45 MiB" in bytes.
wiz_size_bytes() {
  awk -v n="$1" -v u="$2" 'BEGIN {
    m = 1
    if (u == "KiB" || u == "KB" || u == "K") m = 1024
    else if (u == "MiB" || u == "MB" || u == "M") m = 1024 * 1024
    else if (u == "GiB" || u == "GB" || u == "G") m = 1024 * 1024 * 1024
    printf "%d\n", n * m
  }' 2>/dev/null || printf '0\n'
  return 0
}

# wiz_format_bytes BYTES: prints bytes as "812 KiB", "12.4 MiB" and so on.
wiz_format_bytes() {
  awk -v b="${1:-0}" 'BEGIN {
    split("B KiB MiB GiB", u, " ")
    i = 1
    while (b >= 1024 && i < 4) { b /= 1024; i++ }
    if (i == 1) printf "%d %s", b, u[i]
    else printf "%.1f %s", b, u[i]
  }' 2>/dev/null || printf '%s B' "${1:-0}"
  return 0
}

# wiz_format_seconds SECONDS: prints "45s", "3m 05s" or "1h 02m".
wiz_format_seconds() {
  local s=${1:-0}
  [[ $s =~ ^[0-9]+$ ]] || s=0
  if (( s < 60 )); then printf '%ds' "$s"
  elif (( s < 3600 )); then printf '%dm %02ds' "$(( s / 60 ))" "$(( s % 60 ))"
  else printf '%dh %02dm' "$(( s / 3600 ))" "$(( s % 3600 / 60 ))"
  fi
  return 0
}

# wiz_live_progress: called by wiz_draw_progress after the log is parsed. While a download
# runs, moves WIZ_STAGE_FRAC with the bytes in the cache and describes the download in
# WIZ_SUBSTEP (amount, speed and time left). Adds how long the current sub-step has been
# running once it has stayed the same for a few seconds, so a silent step still looks active.
wiz_live_progress() {
  local track='' now cache base=0 prev_bytes=0 prev_time=0 speed=0 done_bytes=0 ratio=0 frac
  local text='' plain_sub='' sub_since=0 dt inst
  local dl_id='-'
  now=$(date +%s 2>/dev/null) || now=$SECONDS
  [[ $now =~ ^[0-9]+$ ]] || now=$SECONDS
  [[ -n ${WIZ_STATE_FILE:-} ]] && track="$WIZ_STATE_FILE.live"
  if [[ -n $track && -f $track && -r $track ]]; then
    { read -r dl_id base prev_bytes prev_time speed sub_since || true
      IFS= read -r plain_sub || true
    } < "$track"
  fi
  [[ ${base:-} =~ ^[0-9]+$ ]] || base=0

  if (( ${WIZ_DL_ACTIVE:-0} )) && [[ -n $track ]]; then
    cache=$(wiz_cache_bytes) || cache=0
    [[ $cache =~ ^[0-9]+$ ]] || cache=0
    if [[ $dl_id != "$WIZ_DL_ID" ]]; then
      # First look at this download. Its "Total Download Size" line is written before the
      # download starts, so the cache has grown by at most a second of downloading since.
      base=$cache prev_bytes=$cache prev_time=$now speed=0
    fi
    [[ ${prev_bytes:-} =~ ^[0-9]+$ ]] || prev_bytes=$cache
    [[ ${prev_time:-} =~ ^[0-9]+$ ]] || prev_time=$now
    [[ ${speed:-} =~ ^[0-9]+$ ]] || speed=0
    (( cache < base )) && base=$cache
    done_bytes=$(( cache - base ))
    dt=$(( now - prev_time ))
    if (( dt >= 1 )); then
      inst=0
      (( cache >= prev_bytes )) && inst=$(( (cache - prev_bytes) / dt ))
      if (( speed > 0 )); then speed=$(( (speed * 2 + inst) / 3 )); else speed=$inst; fi
      prev_bytes=$cache prev_time=$now
    fi
    if (( WIZ_DL_TOTAL > 0 )); then
      (( done_bytes > WIZ_DL_TOTAL )) && done_bytes=$WIZ_DL_TOTAL
      ratio=$(( done_bytes * 100 / WIZ_DL_TOTAL ))
      text="Downloading packages: $(wiz_format_bytes "$done_bytes") of $(wiz_format_bytes "$WIZ_DL_TOTAL")"
    elif (( WIZ_DL_PKGS > 0 )); then
      ratio=$(( WIZ_DL_FILES * 100 / WIZ_DL_PKGS ))
      text="Downloading packages: $WIZ_DL_FILES of $WIZ_DL_PKGS"
    else
      text="Downloading packages"
      (( WIZ_DL_FILES > 0 )) && text+=": $WIZ_DL_FILES started"
    fi
    (( ratio > 100 )) && ratio=100
    if (( speed > 0 )); then
      text+=", $(wiz_format_bytes "$speed")/s"
      if (( WIZ_DL_TOTAL > done_bytes )); then
        text+=", $(wiz_format_seconds "$(( (WIZ_DL_TOTAL - done_bytes) / speed ))") left"
      fi
    fi
    # Before the first download starts, keep the log's own "Downloading packages".
    if (( done_bytes > 0 || WIZ_DL_FILES > 0 )) || [[ -n ${WIZ_DL_STARTED:-} && $WIZ_DL_STARTED != 0 ]]; then
      WIZ_SUBSTEP=$text
    fi
    frac=$(( WIZ_DL_LO + (WIZ_DL_HI - WIZ_DL_LO) * ratio / 100 ))
    (( frac > ${WIZ_STAGE_FRAC:-0} )) && WIZ_STAGE_FRAC=$frac
    dl_id=$WIZ_DL_ID
  fi

  local current_sub=$WIZ_SUBSTEP
  if [[ $plain_sub != "$current_sub" ]] || ! [[ ${sub_since:-} =~ ^[0-9]+$ ]]; then
    sub_since=$now
  elif (( now - sub_since >= 5 )); then
    WIZ_SUBSTEP+=" (still working, $(wiz_format_seconds "$(( now - sub_since ))"))"
  fi

  if [[ -n $track ]]; then
    { printf '%s %s %s %s %s %s\n' "$dl_id" "$base" "$prev_bytes" "$prev_time" "$speed" "$sub_since"
      printf '%s\n' "$current_sub"
    } > "$track.tmp" 2>/dev/null && mv -f "$track.tmp" "$track" 2>/dev/null || true
  fi
  return 0
}

# wiz_parse_progress_log LOGFILE STAGE_KEY FEED_MAX [START_LINE]:
# Parses recent lines of LOGFILE into:
#   WIZ_SUBSTEP     human-readable active sub-step (strictly limited to STAGE_KEY)
#   WIZ_STAGE_FRAC  0..100 progress within STAGE_KEY
#   WIZ_FEED_LINES  array of the last FEED_MAX cleaned non-empty log lines
wiz_parse_progress_log() {
  local logfile=$1 stage_key=$2 feed_max=${3:-6} start_line=${4:-0}
  local -a feed_src=() phase_lines=()
  WIZ_SUBSTEP=''
  WIZ_STAGE_FRAC=0
  WIZ_FEED_LINES=()
  WIZ_DL_ACTIVE=0 WIZ_DL_TOTAL=0 WIZ_DL_ID=0 WIZ_DL_STARTED=0 WIZ_DL_FILES=0 WIZ_DL_PKGS=0
  [[ -r $logfile ]] || return 0

  # Live activity feed: last FEED_MAX cleaned non-empty lines from the log.
  mapfile -t feed_src < <(tail -n 200 "$logfile" 2>/dev/null \
    | sed -E 's/\x1b\[[0-9;?]*[A-Za-z]//g; s/\r/\n/g' \
    | grep -v '^[[:space:]]*$' \
    | { if declare -F hide_noconfirm_lines > /dev/null; then hide_noconfirm_lines; else cat; fi; } \
    | tail -n 60 || true)
  local fcount=${#feed_src[@]}
  if (( fcount > 0 )); then
    local start_feed=$(( fcount - feed_max ))
    (( start_feed < 0 )) && start_feed=0
    local fidx
    for (( fidx = start_feed; fidx < fcount; fidx++ )); do
      WIZ_FEED_LINES+=("${feed_src[fidx]}")
    done
  fi

  # Collect lines belonging only to STAGE_KEY.
  local -a raw_lines=()
  local slice_lines=120
  # The desktop stage is split across its parts below, which needs every part header.
  [[ $stage_key == desktop ]] && slice_lines=100000
  if [[ $stage_key == base ]]; then
    # Read the whole base stage, keeping only progress lines and combining runs of package
    # lines in awk, so the per-second refresh stays cheap on a long pacstrap log.
    mapfile -t raw_lines < <(LC_ALL=C awk -v start="$start_line" '
      function stage(msg) {
        if (msg == "Installing the base system") return "base"
        if (msg == "Erasing and partitioning" || msg == "Formatting" || msg == "Creating subvolumes" || msg == "Mounting") return "drive"
        if (msg == "Generating fstab" || msg == "Configuring the new system" || msg ~ /^Saving the hardware file/) return "setup"
        if (msg == "Installing the Limine bootloader") return "boot"
        if (msg == "Setting your password") return "account"
        if (msg == "Installing the desktop") return "desktop"
        if (msg == "Unmounting" || msg ~ /^All done/) return "finish"
        return ""
      }
      function flush() {
        if (run > 0) out[++nout] = (run > 1 ? sep run sep : "") pending
        run = 0; pending = ""; pending_kind = ""
      }
      function add(s,    kind, q) {
        kind = ""
        if (index(s, "==> ") || index(s, ":: Synchronizing package databases") || \
            index(s, ":: Retrieving packages") || index(s, ":: Processing package changes") || \
            index(s, ":: Running post-transaction hooks") || index(s, "Total Download Size:") || \
            index(s, "Total Installed Size:") || index(s, "Packages (") || index(s, "-> Running build hook: [")) {
          if (!index(s, "==> ") || s ~ /^[[:space:]]*\(/ || \
              s ~ /^[[:space:]]*(installing|upgrading|reinstalling|downgrading)[[:space:]]/ || \
              index(s, "==> Installing the base system") || index(s, "==> Installing the desktop") || \
              index(s, "Total Download Size:") || index(s, "Total Installed Size:") || \
              index(s, "Packages (") || index(s, "downloading ") || index(s, " downloading...") || \
              index(s, ":: ") || index(s, "-> Running build hook: [") || \
              s ~ /==> (Making package: |Retrieving sources\.\.\.|Extracting sources\.\.\.|Starting build\(\)|Starting package\(\)|Creating package|Finished making: |Building from the AUR|Building the Hyprland plugins)/) {
            flush(); out[++nout] = s
          }
          return
        }
        if (s ~ /^[[:space:]]*\([[:space:]]*[0-9]+\/[0-9]+\)[[:space:]]+.+$/) {
          flush(); out[++nout] = s; return
        }
        if (s ~ /^[[:space:]]*(installing|upgrading|reinstalling|downgrading)[[:space:]]+[^[:space:]]+\.\.\.[[:space:]]*$/) {
          if (index(s, "downloading")) { flush(); out[++nout] = s; return }
          kind = "install"
        } else if (index(s, " downloading...")) kind = "download"
        else {
          q = index(s, "downloading ")
          if (q && index(substr(s, q + 12), ".pkg.tar")) kind = "download-file"
          else return
        }
        if (run > 0 && pending_kind == kind) { run++; pending = s }
        else { flush(); run = 1; pending = s; pending_kind = kind }
      }
      function handle(s,    q, m) {
        if (s ~ /^[[:space:]]*$/) return
        q = index(s, "==> ")
        if (q) {
          m = stage(substr(s, q + 4))
          if (m != "") {
            if (!saw || (m == "base" && current != "base")) {
              delete out
              nout = 0; run = 0; pending = ""; pending_kind = ""
            }
            saw = 1; current = m
          }
        }
        if (!saw || current == "base") add(s)
      }
      BEGIN { esc = sprintf("%c", 27); sep = sprintf("%c", 31) }
      NR < start { next }
      {
        if (index($0, esc)) gsub(/\033\[[0-9;?]*[A-Za-z]/, "")
        if (index($0, "\r")) {
          nparts = split($0, pieces, "\r")
          for (j = 1; j <= nparts; j++) handle(pieces[j])
        } else handle($0)
      }
      END { flush(); for (j = 1; j <= nout; j++) print out[j] }
    ' < "$logfile" 2>/dev/null || true)
  elif (( start_line > 0 )); then
    mapfile -t raw_lines < <(tail -n +"$start_line" "$logfile" 2>/dev/null \
      | tail -n "$slice_lines" \
      | sed -E 's/\x1b\[[0-9;?]*[A-Za-z]//g; s/\r/\n/g' \
      | grep -v '^[[:space:]]*$' || true)
  else
    mapfile -t raw_lines < <(sed -E 's/\x1b\[[0-9;?]*[A-Za-z]//g; s/\r/\n/g' "$logfile" 2>/dev/null \
      | grep -v '^[[:space:]]*$' || true)
  fi

  local saw_any_stage=0 cur_stage='' line msg mapped
  for line in "${raw_lines[@]}"; do
    if [[ $line == *"==> "* ]]; then
      msg=${line#*==> }
      mapped=$(wiz_stage_of "$msg")
      if [[ -n $mapped ]]; then
        saw_any_stage=1
        if [[ $mapped == "$stage_key" && $cur_stage != "$stage_key" ]]; then
          phase_lines=()
        fi
        cur_stage=$mapped
      fi
    fi
    if [[ $cur_stage == "$stage_key" ]]; then
      phase_lines+=("$line")
    fi
  done

  # If no stage headers appeared at all in the slice (e.g. a stage slice started via
  # START_LINE before log() wrote "==> ...", or a raw log snippet), scan raw_lines.
  if (( ! saw_any_stage )); then
    phase_lines=("${raw_lines[@]}")
  fi

  # Cap other phases to their last 120 lines. The base stage was compacted above.
  local pcount=${#phase_lines[@]}
  if [[ $stage_key != desktop && $stage_key != base ]] && (( pcount > 120 )); then
    phase_lines=("${phase_lines[@]:pcount-120}")
  fi

  local frac=0 sub='' dl_count=0 in_hooks=0
  # Non-terminal pacman output (#600).
  local dl_seen=0 dl_total=0 dl_id=0 dl_started=0 dl_files=0 pkg_total=0 nt_done=0 txn=0
  local repeat_count=1 txn_header=0

  # Desktop parts (#22). Each part of the desktop gets an equal share of the desktop stage,
  # and the package steps of that part move the bar inside its share, so the bar keeps moving
  # through the whole desktop install instead of reaching the end of the stage after the
  # first part's post-transaction hooks. The part being installed, and an AUR or package
  # build running inside it, is named in the sub-step.
  local -a part_names=() part_titles=()
  local parts_on=0 part_idx=-1 part_pos=0 part_build='' part_base='' part_title=''
  local part_module='' part_line='' msg2='' i
  local -A part_seen=()
  if [[ $stage_key == desktop ]]; then
    while IFS=$'\t' read -r part_module part_line; do
      [[ -n $part_module && -z ${part_seen[$part_module]:-} ]] || continue
      part_seen[$part_module]=1
      part_names+=("$part_module")
      part_titles+=("$part_line")
    done < <(wiz_desktop_parts)
    (( ${#part_names[@]} > 0 )) && parts_on=1
  fi

  for line in "${phase_lines[@]}"; do
    repeat_count=1
    if [[ $stage_key == base && $line == $'\037'* ]]; then
      line=${line#?}
      repeat_count=${line%%$'\037'*}
      line=${line#*$'\037'}
    fi
    if (( parts_on )); then
      if [[ $line == *"==> "* ]]; then
        msg2=${line#*==> }
        msg2=${msg2%"${msg2##*[![:space:]]}"}
        for i in "${!part_titles[@]}"; do
          if [[ ${part_titles[i]} == "$msg2" ]]; then
            # Parts only move forward. A part that a later module depends on is installed
            # early, and its header can appear again later; that repeat changes nothing.
            if (( i > part_idx )); then
              part_idx=$i
              part_title=$msg2
              part_pos=0; part_build=''; part_base=''; in_hooks=0; dl_count=0
              sub="Installing $part_title (desktop part $(( part_idx + 1 )) of ${#part_names[@]})"
            fi
            break
          fi
        done
      fi
      if (( part_idx >= 0 )); then
        case $line in
          *"==> Building from the AUR"*|*"==> Building "*|*"==> Making package: "*|\
          *"==> Retrieving sources..."*|*"==> Starting build()"*|*"==> Starting package()"*|\
          *"==> Creating package"*|*"==> Finished making: "*|\
          *"==> Downloading Grok Bot"*|*"==> Installing Grok Bot"*)
            case $line in
              *"==> Building from the AUR"*)
                part_build=aur
                sub="$part_title: building from the AUR"
                (( part_pos < 75 )) && part_pos=75 ;;
              *"==> Building Grok Bot"*)
                part_build=local
                sub="${line#*==> }"
                (( part_pos < 76 )) && part_pos=76 ;;
              *"==> Building "*)
                part_base=${line#*==> Building }
                part_base=${part_base%% *}
                part_build=aur
                sub="Building $part_base from the AUR"
                (( part_pos < 76 )) && part_pos=76 ;;
              *"==> Making package: "*)
                if [[ $part_build != aur ]]; then
                  part_build=local
                  sub="Building $part_title"
                fi
                (( part_pos < 78 )) && part_pos=78 ;;
              *"==> Downloading Grok Bot"*|*"==> Installing Grok Bot"*)
                sub="${line#*==> }"
                (( part_pos < 72 )) && part_pos=72 ;;
              *)
                if [[ -n $part_build ]]; then
                  msg2=${line#*==> }
                  msg2=${msg2%...}
                  if [[ $part_build == local ]]; then
                    sub="Building $part_title: $msg2"
                  else
                    sub="Building ${part_base:-$part_title} from the AUR: $msg2"
                  fi
                  (( part_pos < 84 )) && part_pos=84
                fi ;;
            esac ;;
        esac
      fi
    fi
    case $stage_key in
      drive)
        case $line in
          *"==> Erasing and partitioning"*) frac=15; sub="Erasing and partitioning drive(s)" ;;
          *"==> Formatting"*)               frac=45; sub="Formatting EFI and btrfs partitions" ;;
          *"==> Creating subvolumes"*)      frac=70; sub="Creating btrfs subvolumes" ;;
          *"==> Mounting"*)                 frac=90; sub="Mounting target filesystems" ;;
        esac
        ;;
      setup)
        case $line in
          *"==> Generating fstab"*)         frac=15; sub="Generating /etc/fstab" ;;
          *"==> Configuring the new system"*) frac=25; sub="Configuring timezone, locale, and network" ;;
          *"==> Generating locales"*)       frac=40; sub="Generating system locales" ;;
          *"==> Building initramfs"*)       frac=55; sub="Building initramfs (mkinitcpio)" ;;
          *"-> Running build hook: ["*)
            local hk=${line#*\[}
            hk=${hk%%\]*}
            sub="Building initramfs: hook ${hk}"
            (( frac < 68 )) && frac=68 ;;
          *"==> Starting build:"*)
            sub="Building initramfs: starting"
            (( frac < 58 )) && frac=58 ;;
          *"==> Generating module dependencies"*)
            sub="Building initramfs: generating module dependencies"
            (( frac < 72 )) && frac=72 ;;
          *"==> Creating "*"initcpio image"*|*"==> Creating "*"initramfs image"*)
            sub="Building initramfs: writing the image"
            (( frac < 75 )) && frac=75 ;;
          *"==> Image generation successful"*)
            sub="Initramfs image built"
            (( frac < 78 )) && frac=78 ;;
          *"==> Creating user account"*)    frac=80; sub="Creating user account and admin access" ;;
          *"==> Saving the hardware file"*) frac=90; sub="Saving hardware config and demiArch toolbox" ;;
        esac
        ;;
      boot)
        case $line in
          *"==> Installing the Limine bootloader"*) frac=35; sub="Installing Limine UEFI bootloader" ;;
        esac
        ;;
      account)
        case $line in
          *"==> Setting your password"*)    frac=50; sub="Setting account password" ;;
        esac
        ;;
      finish)
        case $line in
          *"==> Unmounting"*)               frac=50; sub="Unmounting filesystems" ;;
          *"==> All done"*)                 frac=100; sub="Installation complete" ;;
        esac
        ;;
      base|desktop)
        # Inside a desktop part, package steps fill that part's share (see below).
        local -n prog=frac
        if (( parts_on && part_idx >= 0 )); then local -n prog=part_pos; fi
        case $line in
          *"==> Installing the base system"*) (( prog < 5 )) && prog=5; sub="Starting base system installation" ;;
          *"==> Installing the desktop"*)     (( prog < 5 )) && prog=5; sub="Starting desktop and app setup" ;;
          *":: Synchronizing package databases"*)
            in_hooks=0
            (( prog < 5 )) && prog=5
            sub="Synchronizing package databases" ;;
          *":: Retrieving packages"*)
            txn_header=0
            in_hooks=0
            dl_seen=1
            (( prog < 12 )) && prog=12
            sub="Downloading packages" ;;
          *":: Processing package changes"*)
            txn_header=0
            in_hooks=0
            dl_seen=0
            (( prog < 45 )) && prog=45
            sub="Processing package changes" ;;
          *":: Running post-transaction hooks"*)
            txn_header=0
            in_hooks=1
            dl_seen=0
            (( prog < 88 )) && prog=88
            sub="Running post-transaction hooks" ;;
          *"Total Download Size:"*)
            if (( txn_header != 1 )); then
              txn=$(( txn + 1 )); dl_id=$txn
            fi
            txn_header=2
            dl_started=0 dl_files=0 nt_done=0
            read -r dl_num dl_unit <<< "$(sed -E 's/.*Total Download Size:[[:space:]]*//' <<< "$line")" || true
            dl_total=$(wiz_size_bytes "${dl_num:-0}" "${dl_unit:-B}") || dl_total=0
            [[ $dl_total =~ ^[0-9]+$ ]] || dl_total=0 ;;
          *"Total Installed Size:"*)
            if (( txn_header == 0 )) && [[ $line =~ ^[[:space:]]*Total\ Installed\ Size: ]]; then
              # Cached transaction whose "Packages (N)" line is not in the log.
              txn=$(( txn + 1 )); dl_id=$txn
              dl_total=0 dl_started=0 dl_files=0 dl_count=0 nt_done=0 dl_seen=0
            fi
            txn_header=3 ;;
          *"Packages ("*")"*)
            if [[ $line =~ Packages\ \(([0-9]+)\) ]]; then
              pkg_total=${BASH_REMATCH[1]}
              # Every pacman transaction starts here, including cached ones with no download.
              txn=$(( txn + 1 )); dl_id=$txn
              dl_total=0 dl_started=0 dl_files=0 dl_count=0 nt_done=0 dl_seen=0
              txn_header=1
            fi ;;
          *" downloading..."*)
            # pacman without a terminal: " foo-1.2-3 downloading..."
            dl_count=$(( dl_count + repeat_count ))
            dl_files=$(( dl_files + repeat_count ))
            dl_started=1
            dl_seen=1
            txn_header=0
            local dlpkg=${line#"${line%%[![:space:]]*}"}
            dlpkg=${dlpkg%% downloading...*}
            sub="Downloading ${dlpkg}"
            if (( dl_total == 0 )); then
              local ndl_f=$(( 12 + dl_count * 2 ))
              (( ndl_f > 42 )) && ndl_f=42
              (( ndl_f > prog )) && prog=$ndl_f
            fi ;;
          *"downloading "*".pkg.tar"*)
            dl_count=$(( dl_count + repeat_count ))
            dl_files=$(( dl_files + repeat_count ))
            dl_started=1
            txn_header=0
            local pkg=${line#*downloading }
            pkg=${pkg%%...*}
            pkg=${pkg%% *}
            sub="Downloading ${pkg}"
            if (( dl_total == 0 )); then
              local dl_f=$(( 12 + dl_count * 2 ))
              (( dl_f > 42 )) && dl_f=42
              (( dl_f > prog )) && prog=$dl_f
            fi ;;
          *"-> Running build hook: ["*)
            local hk=${line#*\[}
            hk=${hk%%\]*}
            sub="Building initramfs: hook ${hk}"
            (( prog < 92 )) && prog=92 ;;
          *"==> Making package: "*|*"==> Retrieving sources..."*|*"==> Extracting sources..."*|\
          *"==> Starting build()"*|*"==> Starting package()"*|*"==> Creating package"*|\
          *"==> Finished making: "*|*"==> Building from the AUR"*|*"==> Building the Hyprland plugins"*)
            if (( ! parts_on || part_idx < 0 )); then
              msg2=${line#*==> }
              msg2=${msg2%...}
              sub="$msg2"
            fi ;;
        esac

        # pacman without a terminal: "installing foo..." (no counter).
        if [[ $line =~ ^[[:space:]]*(installing|upgrading|reinstalling|downgrading)[[:space:]]+([^[:space:]]+)\.\.\.[[:space:]]*$ ]]; then
          nt_done=$(( nt_done + repeat_count ))
          txn_header=0
          dl_seen=0
          local nverb=${BASH_REMATCH[1]} npkg=${BASH_REMATCH[2]}
          if (( pkg_total > 0 )); then
            local ndone=$nt_done
            (( ndone > pkg_total )) && ndone=$pkg_total
            local npf=$(( 48 + ndone * 40 / pkg_total ))
            (( npf > prog )) && prog=$npf
            sub="Package (${ndone}/${pkg_total}): ${nverb} ${npkg}"
          else
            local npf2=$(( 48 + nt_done ))
            (( npf2 > 86 )) && npf2=86
            (( npf2 > prog )) && prog=$npf2
            sub="Package ${nt_done}: ${nverb} ${npkg}"
          fi
        fi

        # Match pacman "( 42/145) installing foo" or "( 3/12) Updating linux initcpios..."
        if [[ $line =~ ^[[:space:]]*\([[:space:]]*([0-9]+)/([0-9]+)\)[[:space:]]+(.+)$ ]]; then
          local cur=${BASH_REMATCH[1]} tot=${BASH_REMATCH[2]} action=${BASH_REMATCH[3]}
          (( in_hooks )) || dl_seen=0
          if (( tot > 0 )); then
            local ratio=$(( cur * 100 / tot ))
            if (( in_hooks )); then
              local hf=$(( 88 + ratio * 11 / 100 ))
              (( hf > prog )) && prog=$hf
              sub="Hook (${cur}/${tot}): ${action}"
            elif [[ $action == installing\ * || $action == upgrading\ * || $action == reinstalling\ * ]]; then
              local pf=$(( 48 + ratio * 40 / 100 ))
              (( pf > prog )) && prog=$pf
              sub="Package (${cur}/${tot}): ${action}"
            elif [[ $action == checking* || $action == loading* ]]; then
              local cf=$(( 40 + ratio * 8 / 100 ))
              (( cf > prog )) && prog=$cf
              sub="Verifying (${cur}/${tot}): ${action}"
            else
              sub="Step (${cur}/${tot}): ${action}"
            fi
          fi
        fi
        ;;
    esac
  done

  if (( parts_on && part_idx >= 0 )); then
    (( part_pos > 100 )) && part_pos=100
    frac=$(( 5 + (part_idx * 100 + part_pos) * 90 / (${#part_names[@]} * 100) ))
    (( frac > 95 )) && frac=95
    # Name the part next to its package or hook step.
    if [[ -n $sub && $sub != "$part_title"* && $sub != *"desktop part "* && $sub != "Starting desktop and app setup" ]]; then
      sub="$part_title: $sub"
    fi
  fi

  [[ -n $sub ]] || sub=$(wiz_stage_label "$stage_key")
  (( frac > 100 )) && frac=100
  WIZ_SUBSTEP=$sub
  WIZ_STAGE_FRAC=$frac

  # A download is running when this stage saw "Retrieving packages" or a download start and
  # has not reached "Processing package changes" since. The download share of the stage (12
  # to 42) is mapped into the current desktop part's share when the stage is split in parts.
  if [[ $stage_key == base || $stage_key == desktop ]] && (( dl_seen )); then
    WIZ_DL_ACTIVE=1
    WIZ_DL_TOTAL=$dl_total
    WIZ_DL_ID="${stage_key}-${dl_id}"
    WIZ_DL_STARTED=$dl_started
    WIZ_DL_FILES=$dl_files
    WIZ_DL_PKGS=$pkg_total
    if (( parts_on && part_idx >= 0 )); then
      local nparts=${#part_names[@]}
      WIZ_DL_LO=$(( 5 + (part_idx * 100 + 12) * 90 / (nparts * 100) ))
      WIZ_DL_HI=$(( 5 + (part_idx * 100 + 42) * 90 / (nparts * 100) ))
    else
      WIZ_DL_LO=12 WIZ_DL_HI=42
    fi
  fi
}

# wiz_install_begin: send everything install.sh prints to the log file and show the progress page.
wiz_install_begin() {
  local -a keys=(drive base setup boot account)
  [[ ${DEMIARCH_PROFILE:-floating} == none ]] || keys+=(desktop)
  keys+=(finish)
  WIZ_STAGE_KEYS=("${keys[@]}")
  WIZ_START_TIME=$SECONDS
  WIZ_STATE_FILE=$(mktemp /tmp/demiarch-progress.XXXXXX)
  printf '0 0 0 1\n' > "$WIZ_STATE_FILE" 2>/dev/null || true
  : > "$WIZ_LOG"
  exec >> "$WIZ_LOG" 2>&1
  wiz_draw_progress || true
  (
    while sleep 1; do wiz_draw_progress || true; done
  ) &
  WIZ_TICKER_PID=$!
}

# wiz_stage_set MESSAGE: called by log. Moves the progress page along.
wiz_stage_set() {
  local key index cur_idx=0 cur_pct=0 cur_tick=0 cur_line=1 log_lines=0
  key=$(wiz_stage_of "$1")
  [[ -n $key ]] || return 0
  [[ -r $WIZ_STATE_FILE ]] && read -r cur_idx cur_pct cur_tick cur_line < "$WIZ_STATE_FILE" || true
  [[ -n ${cur_line:-} ]] || cur_line=1
  for index in "${!WIZ_STAGE_KEYS[@]}"; do
    if [[ ${WIZ_STAGE_KEYS[index]} == "$key" ]]; then
      if (( index != cur_idx )); then
        if [[ -r $WIZ_LOG ]]; then
          log_lines=$(wc -l < "$WIZ_LOG" 2>/dev/null || echo 0)
        fi
        cur_line=$(( log_lines + 1 ))
      fi
      printf '%d %d %d %d\n' "$index" "$cur_pct" "$cur_tick" "$cur_line" > "$WIZ_STATE_FILE" 2>/dev/null || true
      break
    fi
  done
  wiz_draw_progress || true
  return 0
}

wiz_draw_progress() {
  local now=0 prev_pct=0 tick=0 stage_line=1 i key line bar='' empty='' filled width elapsed
  local total=${#WIZ_STAGE_KEYS[@]} has_desktop=1 b_start b_end pct spin_char
  [[ ${DEMIARCH_PROFILE:-floating} == none ]] && has_desktop=0
  [[ -r $WIZ_STATE_FILE ]] && read -r now prev_pct tick stage_line < "$WIZ_STATE_FILE" || true
  [[ -n ${stage_line:-} ]] || stage_line=1
  (( now >= total )) && now=$(( total - 1 ))
  (( now < 0 )) && now=0
  tick=$(( tick + 1 ))
  key=${WIZ_STAGE_KEYS[now]}
  read -r b_start b_end < <(wiz_stage_bounds "$key" "$has_desktop")

  local feed_max=6
  _wiz_layout "Full details are saved in $WIZ_LOG"
  (( WIZ_CONTENT_H < 18 )) && feed_max=4
  wiz_parse_progress_log "$WIZ_LOG" "$key" "$feed_max" "$stage_line"
  wiz_live_progress || true
  pct=$(( b_start + (b_end - b_start) * WIZ_STAGE_FRAC / 100 ))
  (( pct < prev_pct )) && pct=$prev_pct
  (( pct > 100 )) && pct=100
  [[ -w $WIZ_STATE_FILE ]] && printf '%d %d %d %d\n' "$now" "$pct" "$tick" "$stage_line" > "$WIZ_STATE_FILE" 2>/dev/null || true

  elapsed=$(( SECONDS - WIZ_START_TIME ))
  printf -v line '%d:%02d' $(( elapsed / 60 )) $(( elapsed % 60 ))
  spin_char=${S_SPIN[tick % ${#S_SPIN[@]}]}

  wiz_page_start Install "Installing demiArch"     "Keep this computer on and plugged in. Live progress is shown below."

  # Progress bar + percentage + elapsed time
  local suffix
  printf -v suffix '  %3d%%  %s %s' "$pct" "$S_BULLET" "$line"
  width=$(( WIZ_INNER_W - ${#suffix} ))
  (( width < 16 )) && width=16
  filled=$(( width * pct / 100 ))
  bar=$(wiz_repeat "$S_BAR_FULL" "$filled")
  empty=$(wiz_repeat "$S_BAR_EMPTY" "$(( width - filled ))")
  wiz_row "${C_ACCENT}${bar}${C_DIM}${empty}${C_RESET}${C_BOLD}${suffix}${C_RESET}" "$(( width + ${#suffix} ))"
  wiz_blank

  # Current phase + active sub-step
  local phase_line sub_line
  phase_line=$(wiz_fit "${spin_char} Phase $(( now + 1 )) of ${total}: $(wiz_stage_label "$key")" "$WIZ_INNER_W")
  # The sub-step repeats log text (package names, hook actions), so fit it by screen columns
  # like the live activity lines.
  sub_line=$(wiz_feed_clean "  ${WIZ_SUBSTEP}")
  sub_line=$(wiz_fit_cols "$sub_line" "$WIZ_INNER_W")
  wiz_cols "$sub_line"
  wiz_row "${C_STEP_NOW}${phase_line}${C_RESET}" "${#phase_line}"
  wiz_row "${sub_line}" "$WIZ_COLS_N"
  wiz_blank

  # Phase checklist when panel height allows room for both checklist and activity feed
  if (( WIZ_CONTENT_H - ${#WIZ_PANEL_ROWS[@]} - 5 >= total )); then
    for i in "${!WIZ_STAGE_KEYS[@]}"; do
      key=${WIZ_STAGE_KEYS[i]}
      if (( i < now )); then
        local lbl; lbl="${S_DONE} $(wiz_stage_label "$key")"
        wiz_row "${C_STEP_DONE}${lbl}${C_RESET}" "${#lbl}"
      elif (( i == now )); then
        local lbl; lbl="${S_NOW} $(wiz_stage_label "$key")"
        wiz_row "${C_STEP_NOW}${lbl}${C_RESET}" "${#lbl}"
      else
        local lbl; lbl="${S_TODO} $(wiz_stage_label "$key")"
        wiz_row "${C_DIM}${lbl}${C_RESET}" "${#lbl}"
      fi
    done
    wiz_blank
  fi

  # Live activity feed
  local avail_feed=$(( WIZ_CONTENT_H - ${#WIZ_PANEL_ROWS[@]} - 1 ))
  (( avail_feed < 1 )) && avail_feed=1
  (( avail_feed > feed_max )) && avail_feed=$feed_max
  wiz_divider_row "Live activity" "$C_ACCENT"
  if (( ${#WIZ_FEED_LINES[@]} == 0 )); then
    wiz_feed_row "Starting..." "$C_DIM"
  else
    local f_start=$(( ${#WIZ_FEED_LINES[@]} - avail_feed ))
    (( f_start < 0 )) && f_start=0
    for (( i = f_start; i < ${#WIZ_FEED_LINES[@]}; i++ )); do
      if (( i == ${#WIZ_FEED_LINES[@]} - 1 )); then
        wiz_feed_row "${WIZ_FEED_LINES[i]}" ""
      else
        wiz_feed_row "${WIZ_FEED_LINES[i]}" "$C_DIM"
      fi
    done
  fi

  wiz_page_end "Full details are saved in $WIZ_LOG"
}

# wiz_done: the success page. Offers a restart.
wiz_done() {
  [[ -n $WIZ_TICKER_PID ]] && { kill "$WIZ_TICKER_PID" 2>/dev/null || true; WIZ_TICKER_PID=''; }
  WIZ_CURRENT_STEP=Done
  wiz_menu Done "demiArch is installed!" "Everything went well. Remove the USB stick, then restart to start your new computer. Log in with the username and password you chose." 0     "Restart now|Starts your new system" "Stay here|Back to the command line" || WIZ_CHOICE=1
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
    printf '%s\n'       "demiArch error log"       "Version: $(wiz_version)"       "Date: $(date -u '+%Y-%m-%d %H:%M:%S UTC')"       "Exit code: $code"       "Drives changed: $drives"       ""
    if [[ -r $src ]]; then
      while IFS= read -r line || [[ -n $line ]]; do
        # Pattern redactions first, then any secret still held in the shell.
        line=$(printf '%s\n' "$line" | sed -E           -e 's/DEMIARCH_PASSWORD=("[^"]*"|'\''[^'\'']*'\''|[^[:space:]]+)/DEMIARCH_PASSWORD=***/g'           -e 's/--passphrase(=|[[:space:]]+)("[^"]*"|'\''[^'\'']*'\''|[^[:space:]]+)/--passphrase ***/g'           -e 's/passphrase=("[^"]*"|'\''[^'\'']*'\''|[^[:space:]]+)/passphrase=***/g'           -e 's/[Aa]uthorization:[[:space:]]*[^[:space:]].*/Authorization: ***/g'           -e 's/[Bb]earer[[:space:]]+[^[:space:]]+/Bearer ***/g'           -e 's/(^|[[:space:][:punct:]])([Aa]ccess_[Tt]oken|[Aa]pi_[Tt]oken|[Aa]uth_[Tt]oken|[Tt]oken)=("[^"]*"|'\''[^'\'']*'\''|[^[:space:]]+)/\1\2=***/g'           -e 's/(echo[[:space:]]+[[:alnum:]_-]+:)[^[:space:]]+/\1***/g'           -e 's/(printf[[:space:]]+((%s:%s\\n)|('\''[^'\'']*'\'')|("[^"]*"))[[:space:]]+[^[:space:]]+[[:space:]]+)[^[:space:]]+/\1***/g')
        for secret in "${DEMIARCH_PASSWORD:-}" "${WIZ_PASSWORD:-}"                       "${WIZ_WIFI_PASSPHRASE:-}" "${passphrase:-}"; do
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
  url=$(printf '%s\n' "$1" | tr -d '\r"'     | grep -Eo 'https?://[[:alnum:].~:/?#@!$&()*+,;=_-]+' | head -1) || return 1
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
      curl -fsS --max-time 15 --connect-timeout 8         -F "content=<$file" -F "syntax=text" "$url" ;;
    *0x0.st*)
      curl -fsS --max-time 15 --connect-timeout 8 -F "file=@$file" "$url" ;;
    *)
      curl -fsS --max-time 15 --connect-timeout 8 --data-binary @"$file" "$url" ;;
  esac
}

# wiz_upload_log FILE: upload an already-scrubbed log. Sets WIZ_UPLOAD_URL.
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
  wiz_page_start Install "Sending the error log"     "Passwords and Wi-Fi passphrases are stripped first. This only takes a moment."
  wiz_page_end "Please wait"
  scrubbed=$(mktemp /tmp/demiarch-error.XXXXXX)
  chmod 600 "$scrubbed"
  wiz_scrub_log "${WIZ_LOG:-}" "$scrubbed" "$code" "$changed"
  if wiz_upload_log "$scrubbed"; then
    rm -f "$scrubbed"
    wiz_message Install "Error log sent" "Share this short link:

$WIZ_UPLOAD_URL

The same details are still saved in $WIZ_LOG." "Leave the installer" || true
  else
    rm -f "$scrubbed"
    WIZ_UPLOAD_URL=''
    wiz_message Install "Couldn't send the error log"       "Couldn't reach the upload server — your log is still saved at $WIZ_LOG"       "Leave the installer" || true
  fi
}

# wiz_failed EXIT_CODE CHANGED MESSAGE: the friendly error page, then the same on the
# normal screen. Offers to upload a scrubbed log (a short link to share), or to leave
# and keep the log only on this computer.
wiz_failed() {
  local code=$1 changed=$2 message=$3 tail_lines what
  local -a tail_arr=()
  WIZ_UPLOAD_URL=''
  [[ -n $WIZ_TICKER_PID ]] && { kill "$WIZ_TICKER_PID" 2>/dev/null || true; WIZ_TICKER_PID=''; }
  if [[ -r $WIZ_LOG ]]; then
    tail_lines=$(tail -n 80 "$WIZ_LOG" | sed -E 's/\x1b\[[0-9;]*[A-Za-z]//g' | grep -v '^[[:space:]]*$' | { if declare -F hide_noconfirm_lines > /dev/null; then hide_noconfirm_lines; else cat; fi; } | tail -n 5       | cut -c "1-$(( WIZ_INNER_W - 2 ))" || true)
    [[ -n $tail_lines ]] && mapfile -t tail_arr <<< "$tail_lines"
  fi
  if [[ $changed == 1 ]]; then
    what="The install stopped partway, so the drive is only half installed. Fix the problem and run the installer again to start over."
  else
    what="Nothing on your drives was changed."
  fi
  [[ -n $message ]] || message="Something unexpected went wrong (exit code $code)."
  WIZ_CURRENT_STEP=Install
  if (( ${#tail_arr[@]} > 0 )); then
    WIZ_MENU_SECTION_TITLE="Last log lines"
    WIZ_MENU_SECTION_COLOR=$C_RED
    WIZ_MENU_SECTION_LINE_COLOR=$C_DIM
    WIZ_MENU_SECTION_LINES=("${tail_arr[@]}")
  fi
  local rc=0
  wiz_menu Install "Something went wrong" "$message

$what

Passwords and Wi-Fi passphrases are stripped first. If you send the error log, you get a short link to share. The log stays in $WIZ_LOG either way." 0     "Send scrubbed error log"     "Don't send, leave the installer|Nothing is uploaded. The log stays on this computer." || rc=$?
  WIZ_MENU_SECTION_TITLE='' WIZ_MENU_SECTION_LINES=() WIZ_MENU_SECTION_LINE_COLOR=''
  if (( rc == 0 && WIZ_CHOICE == 0 )); then
    wiz_offer_upload "$code" "$changed"
  fi
  wiz_leave
  printf '\nSomething went wrong: %s\n%s\nFull details: %s\n' "$message" "$what" "$WIZ_LOG" >&2
  [[ -n ${WIZ_UPLOAD_URL:-} ]] && printf 'Uploaded error log: %s\n' "$WIZ_UPLOAD_URL" >&2
  [[ -z ${tail_lines:-} ]] || printf '\nThe last lines of the log:\n%s\n' "$tail_lines" >&2
}

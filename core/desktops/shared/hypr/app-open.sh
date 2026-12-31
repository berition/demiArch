#!/usr/bin/env bash
# Open the browser, terminal or file manager chosen in the installer. Without a saved choice,
# open the desktop defaults: Brave Origin, Ghostty and Files (Nautilus).
#
#   app-open.sh browser [ARGS...]              open the browser
#   app-open.sh files [ARGS...]                open the file manager
#   app-open.sh terminal [OPTIONS] [-e CMD..]  open a terminal, optionally running CMD
#   app-open.sh --keybind CATEGORY [ARGS...]   the same, for key bindings: when the installer
#                                              left that category empty, open the app drawer
#   app-open.sh status                         show which apps would open
#   app-open.sh --dry-run CATEGORY [ARGS...]   print the command without running it
#   app-open.sh --print0 CATEGORY [ARGS...]    print the command as NUL-separated arguments
#   app-open.sh resolve terminal               print the terminal to use; fail when none exists
#
# Terminal options use Ghostty's form (--class=, --title=, -e) and are translated for other
# terminals. If the chosen terminal is missing, Ghostty is used, then Kitty, then any other
# installed terminal. When a window class is requested, terminals that cannot set one
# (Konsole, GNOME Terminal, Terminator and x-terminal-emulator) are skipped.
#
# Saved choices (~/.local/state/demiarch/app-choices), for example:
#   browser=firefox        browser: brave-origin, chrome or firefox
#   terminal=kitty         terminal: ghostty or kitty
#   files=thunar           files: nautilus or thunar
#   browser=none           none: the key opens the app drawer
set -uo pipefail

self=$(readlink -f "$0")
choices=${HOME:-}/.local/state/demiarch/app-choices
browser='' terminal='' files=''

if [[ -f $choices && -r $choices ]]; then
  while IFS= read -r line || [[ -n $line ]]; do
    line=${line%$'\r'}
    value=${line#*=}
    case $line in
      browser=*) case $value in brave-origin|chrome|firefox|none) browser=$value ;; *) browser='' ;; esac ;;
      terminal=*) case $value in ghostty|kitty|none) terminal=$value ;; *) terminal='' ;; esac ;;
      files=*) case $value in nautilus|thunar|none) files=$value ;; *) files='' ;; esac ;;
    esac
  done < "$choices"
fi

available() { command -v "$1" >/dev/null 2>&1; }

# terminal_sets_class NAME: true when NAME can set its window class (Wayland app_id).
# Konsole's --name is Qt's X11 instance name and is not registered on Wayland, and -p only
# changes profile properties. GNOME Terminal has no --class option (--role is the X11 role),
# and Terminator has no --class option either. x-terminal-emulator is a wrapper around an
# unknown terminal.
terminal_sets_class() {
  case $1 in
    ghostty|kitty|alacritty|foot|wezterm|xterm|xfce4-terminal|urxvt|st) return 0 ;;
    *) return 1 ;;
  esac
}

# resolve_terminal [class]: print the terminal to use. With "class", only terminals that
# can set a window class are considered.
resolve_terminal() {
  local candidate
  for candidate in "$terminal" ghostty kitty alacritty foot wezterm xterm konsole gnome-terminal xfce4-terminal terminator urxvt st x-terminal-emulator; do
    [[ -n $candidate && $candidate != none ]] || continue
    if [[ ${1:-} == class ]] && ! terminal_sets_class "$candidate"; then continue; fi
    if available "$candidate"; then printf '%s\n' "$candidate"; return 0; fi
  done
  return 1
}

# requested_class ARGS...: print the --class= value in terminal arguments, if any.
requested_class() {
  local arg
  for arg in "$@"; do
    case $arg in
      --class=*) printf '%s\n' "${arg#*=}"; return 0 ;;
      -e|--execute|--) return 1 ;;
      --*) ;;
      *) return 1 ;;
    esac
  done
  return 1
}

usage() { sed -n '2,24p' "$self" | sed 's/^# \{0,1\}//'; }

cmd=()
build_terminal() {
  local app=$1 cls='' title='' has_title=0 run=0
  shift
  if [[ $app == ghostty ]]; then
    cmd=(ghostty "$@")
    return 0
  fi
  while (( $# )); do
    case $1 in
      --class=*) cls=${1#*=}; shift ;;
      --title=*) title=${1#*=}; has_title=1; shift ;;
      -e|--execute|--) shift; run=1; break ;;
      --*) shift ;;  # options only Ghostty understands
      *) run=1; break ;;
    esac
  done
  cmd=("$app")
  case $app in
    kitty)
      [[ -z $cls ]] || cmd+=("--class=$cls")
      (( ! has_title )) || cmd+=("--title=$title")
      if [[ $cls == org.demiarch.screensaver ]]; then
        cmd+=(--override background=#000000 --override window_padding_width=16
          --override cursor_blink_interval=0 --override confirm_os_window_close=0
          --override hide_window_decorations=yes --override scrollback_lines=0)
      fi
      ;;
    alacritty)
      [[ -z $cls ]] || cmd+=("--class=$cls")
      (( ! has_title )) || cmd+=("--title=$title")
      (( ! run )) || cmd+=(-e)
      ;;
    foot)
      [[ -z $cls ]] || cmd+=("--app-id=$cls")
      (( ! has_title )) || cmd+=("--title=$title")
      ;;
    wezterm)
      cmd+=(start)
      [[ -z $cls ]] || cmd+=("--class=$cls")
      (( ! run )) || cmd+=(--)
      ;;
    xterm|urxvt)
      [[ -z $cls ]] || cmd+=(-class "$cls")
      (( ! has_title )) || cmd+=(-T "$title")
      (( ! run )) || cmd+=(-e)
      ;;
    konsole)
      (( ! has_title )) || cmd+=(-p "tabtitle=$title")
      (( ! run )) || cmd+=(-e)
      ;;
    gnome-terminal)
      cmd+=(--wait)
      (( ! has_title )) || cmd+=("--title=$title")
      (( ! run )) || cmd+=(--)
      ;;
    xfce4-terminal)
      cmd+=(--disable-server)
      [[ -z $cls ]] || cmd+=("--class=$cls")
      (( ! has_title )) || cmd+=("--title=$title")
      (( ! run )) || cmd+=(-x)
      ;;
    terminator)
      (( ! has_title )) || cmd+=("--title=$title")
      (( ! run )) || cmd+=(-x)
      ;;
    st)
      [[ -z $cls ]] || cmd+=(-c "$cls")
      (( ! has_title )) || cmd+=(-T "$title")
      (( ! run )) || cmd+=(-e)
      ;;
    *)
      (( ! run )) || cmd+=(-e)
      ;;
  esac
  cmd+=("$@")
}

build() {
  local category=$1 app choice=''
  shift
  cmd=()
  case $category in
    browser) choice=$browser ;;
    files) choice=$files ;;
    terminal) choice=$terminal ;;
    *) echo "app-open.sh: unknown app category: $category" >&2; return 2 ;;
  esac
  if (( keybind )) && [[ $choice == none ]]; then
    cmd=("$HOME/.config/hypr/launcher.sh")
    return 0
  fi
  case $category in
    browser)
      case $choice in
        chrome) app=google-chrome ;;
        firefox) app=firefox ;;
        *) app=brave-origin ;;
      esac
      if [[ $app != brave-origin ]] && ! available "$app"; then app=brave-origin; fi
      cmd=("$app" --new-window "$@")
      ;;
    files)
      app=nautilus
      if [[ $choice == thunar ]] && available thunar; then app=thunar; fi
      cmd=("$app" "$@")
      ;;
    terminal)
      # With no terminal installed, keep the original Ghostty command and its error.
      # "resolve terminal" reports that none is available.
      # A requested class must reach the window, so only a terminal that can set it is used.
      if [[ -n $(requested_class "$@") ]]; then
        if ! app=$(resolve_terminal class); then
          echo "app-open.sh: no installed terminal can set the window class" >&2
          return 1
        fi
      else
        app=$(resolve_terminal) || app=ghostty
      fi
      build_terminal "$app" "$@"
      ;;
  esac
}

render() {
  local arg rendered=''
  for arg in "${cmd[@]}"; do
    if [[ ! $arg =~ ^[A-Za-z0-9_./:=,+#@%-]+$ ]]; then
      arg="'${arg//\'/\'\\\'\'}'"
    fi
    rendered+="${rendered:+ }$arg"
  done
  printf '%s\n' "$rendered"
}

mode=run keybind=0
while (( $# )); do
  case $1 in
    --dry-run) mode=dry; shift ;;
    --print0) mode=print0; shift ;;
    --keybind) keybind=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) break ;;
  esac
done

case ${1:-} in
  '') usage; exit 2 ;;
  status)
    if [[ -f $choices ]]; then echo "choices: $choices"; else echo "choices: none (defaults)"; fi
    keybind=1
    for category in browser terminal files; do
      if [[ $category == terminal && $terminal != none ]] && ! resolve_terminal >/dev/null; then
        printf '%s: unavailable\n' "$category"
      elif build "$category" 2>/dev/null; then printf '%s: %s\n' "$category" "$(render)"
      else printf '%s: unavailable\n' "$category"; fi
    done
    exit 0
    ;;
  resolve)
    [[ ${2:-terminal} == terminal ]] || { echo "app-open.sh: resolve supports terminal" >&2; exit 2; }
    resolve_terminal
    exit $?
    ;;
esac

build "$@" || exit $?
case $mode in
  dry) render ;;
  print0) printf '%s\0' "${cmd[@]}" ;;
  run) exec "${cmd[@]}" ;;
esac

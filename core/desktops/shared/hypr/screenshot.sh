#!/bin/sh
# Freeze every screen first, then drag a rectangle on that frozen picture.
# A click that would close a popup or menu no longer changes what gets saved.
# Press Escape, or right-click, to cancel.
#
# The selection overlay is screenshot-freeze, a small GTK 3 layer-shell program built from
# screenshot-freeze.c next to this script. It is built into
# ~/.local/share/demiarch/screenshot-freeze/ the first time it is needed, and built again when
# the source changes (an update, for example). The compiler and pkg-config come with base-devel,
# which the Hyprland plugins module installs; gtk3 and gtk-layer-shell come with the loading
# screen module.
# Captures are saved in Pictures/Screenshots (capital S, like Pictures), created if missing.
dir=${XDG_PICTURES_DIR:-$HOME/Pictures}/Screenshots
mkdir -p "$dir"

here=$(dirname "$(readlink -f "$0")")
src=$here/screenshot-freeze.c
cache=${XDG_DATA_HOME:-$HOME/.local/share}/demiarch/screenshot-freeze
overlay=$cache/screenshot-freeze

fail() {
  echo "screenshot: $1" >&2
  notify-send -u critical "Screenshot failed" "$1" 2>/dev/null || true
  exit 1
}

if [ -r "$src" ]; then
  want=$(cksum < "$src") || exit 1
  if [ ! -x "$overlay" ] || [ "$(cat "$cache/source.cksum" 2>/dev/null)" != "$want" ]; then
    mkdir -p "$cache" || exit 1
    tmp=$cache/.screenshot-freeze.$$
    # shellcheck disable=SC2046  # pkg-config prints separate flags on purpose
    if cc -O2 -o "$tmp" "$src" $(pkg-config --cflags --libs gtk+-3.0 gtk-layer-shell-0) \
        > "$cache/build.log" 2>&1; then
      chmod 755 "$tmp" && mv -f "$tmp" "$overlay" && printf '%s\n' "$want" > "$cache/source.cksum"
    else
      rm -f "$tmp"
      [ -x "$overlay" ] || fail "could not build the screenshot overlay (see $cache/build.log)"
      echo "screenshot: could not rebuild the overlay; using the last build (see $cache/build.log)" >&2
    fi
  fi
elif [ ! -x "$overlay" ]; then
  fail "screenshot-freeze.c is missing next to $0"
fi

work=$(mktemp -d) || exit 1
trap 'rm -rf "$work"' EXIT INT TERM

python3 - "$work" << 'PY' || exit 1
import json, subprocess, sys
work = sys.argv[1]
monitors = json.loads(subprocess.check_output(["hyprctl", "monitors", "-j"]))
with open(work + "/monitors.txt", "w", encoding="utf-8") as handle:
    for monitor in monitors:
        handle.write("%d %d\n" % (monitor["x"], monitor["y"]))
for index, monitor in enumerate(monitors):
    subprocess.run(["grim", "-o", monitor["name"], "%s/%d.png" % (work, index)], check=True)
PY

"$overlay" "$work" "$dir"

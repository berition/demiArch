#!/usr/bin/env bash
# demiarch Xcursor theme (#517): build demiarch-cursor-gen from the demiarch-cursor sources
# (without Hyprland headers) and write ~/.local/share/icons/demiarch from the current matugen
# palette. Run on install/converge (desktop_cursor_setup) and from matugen's post-hook when
# the wallpaper colors change, also as: cursor.sh generate
#
# The generator is built into ~/.local/share/demiarch/cursor-gen/ and built again when the
# sources change.
set -uo pipefail

here=$(dirname "$(readlink -f "$0")")
src=$here/plugins/demiarch-cursor/src
cache=${XDG_DATA_HOME:-$HOME/.local/share}/demiarch/cursor-gen
gen=$cache/demiarch-cursor-gen
files=(palette.cpp palette.hpp shapes.cpp shapes.hpp parametric.cpp parametric.hpp morph.cpp morph.hpp scaling.cpp scaling.hpp
  pack.cpp pack.hpp rasterizer.cpp rasterizer.hpp xcursor_gen.cpp)

fail() {
  echo "cursor-theme-gen: $1" >&2
  exit 1
}

is_link() { [[ -L $1 ]]; }

# Refuse a symlinked cache folder or a symlinked folder above it up to $HOME.
check_cache() {
  local probe=$cache home=${HOME%/}
  while true; do
    is_link "$probe" && fail "refusing symlinked folder: $probe"
    [[ $probe == "$home" || $probe == / || $probe != */* ]] && break
    probe=${probe%/*}
  done
}

[[ -n ${HOME:-} ]] || fail "HOME is not set"

if [[ -f $src/xcursor_gen.cpp ]]; then
  want=$(cd "$src" && sha256sum "${files[@]}" 2>/dev/null | sha256sum | cut -d' ' -f1) ||
    fail "could not read the demiarch-cursor sources in $src"
  if [[ ! -x $gen || $(cat "$cache/source.sha256" 2>/dev/null) != "$want" ]]; then
    command -v g++ >/dev/null || {
      [[ -x $gen ]] || fail "g++ is missing, so the cursor theme generator cannot be built"
      echo "cursor-theme-gen: g++ is missing; using the last build" >&2
    }
    if command -v g++ >/dev/null; then
      check_cache
      mkdir -p "$cache" || fail "could not create $cache"
      tmp=$cache/.demiarch-cursor-gen.$$
      srcs=()
      for f in palette.cpp shapes.cpp parametric.cpp morph.cpp scaling.cpp pack.cpp rasterizer.cpp xcursor_gen.cpp; do
        srcs+=("$src/$f")
      done
      if g++ -O2 -std=c++20 -Wall -Wextra -I"$src" "${srcs[@]}" -lpng -o "$tmp" > "$cache/build.log" 2>&1; then
        chmod 755 "$tmp" && mv -f "$tmp" "$gen" && printf '%s\n' "$want" > "$cache/source.sha256"
      else
        rm -f "$tmp"
        [[ -x $gen ]] || fail "could not build the cursor theme generator (see $cache/build.log)"
        echo "cursor-theme-gen: could not rebuild the generator; using the last build (see $cache/build.log)" >&2
      fi
    fi
  fi
fi

[[ -x $gen ]] || fail "the cursor theme generator is not built"
exec "$gen" "$@"

# shellcheck shell=bash
# ──────────────────────────────────────────────────────────────────────────────────────────────
# The default apps' setup steps, sourced by desktop.sh. Each one is a module's setup= and runs
# on install and on every demiarch converge, so it only changes what differs. A person's own
# config is never overwritten: a file demiArch writes the first time is left alone afterwards.
# ──────────────────────────────────────────────────────────────────────────────────────────────

# apps_write_once DEST MODE: DEST becomes standard input, only when there is no DEST yet. The
# file belongs to the account.
apps_write_once() {
  local dest=$1 mode=${2:-644} user
  if [[ -e $dest || -L $dest ]]; then cat >/dev/null; return 0; fi
  if [[ -n ${DEMIARCH_DRY_RUN:-} ]]; then cat >/dev/null; echo "would write the first $dest"; return 0; fi
  ensure_user_dir "$(dirname "$dest")"
  user_home_write "$dest"
  user_home_chmod "$mode" "$dest"
  if [[ $EUID -eq 0 ]]; then user=$(config_user); chown -h "$user:$(id -gn "$user")" "$dest"; fi
  echo "wrote $dest"
}

# ────────────────────────────────────────────────────────────────────────────────── terminal ──
# desktop_terminal_setup: Ghostty's ~/.config/ghostty/config, which reads demiArch's settings
# (a link, see ghostty.conf) and the wallpaper colors. An install that came with kitty gets
# Ghostty here on the next converge: the key bindings, the bar and the screensaver follow the
# links, and kitty stays installed with its own config.
desktop_terminal_setup() {
  local home dst
  home=$(config_home)
  dst=$home/.config/ghostty/config
  apps_write_once "$dst" 644 <<'CFG'
# Ghostty settings. demiArch's defaults (demiarch, a link into the toolbox) and the wallpaper
# colors (matugen, written from the wallpaper) are read first; your own lines below win.
config-file = ?demiarch
config-file = ?matugen
CFG
  if [[ -f $dst ]] && ! grep -q '^[[:space:]]*config-file[[:space:]]*=[[:space:]]*?\?matugen' "$dst"; then
    echo "your Ghostty config has no 'config-file = ?matugen' line, so Ghostty keeps its own colors"
  fi
  return 0
}

# apps_first_copy SOURCE DEST: copy a file from the toolbox into the account, only when there is
# none yet (the first colors, before matugen has run, are the first palette).
apps_first_copy() {
  apps_write_once "$2" "${3:-644}" < "$1"
}

# apps_install_pinned NAME VERSION URL SHA256 DEST [SUBDIR]: put one pinned release tarball in
# the root-owned folder DEST, checked against its SHA-256, unless DEST already has that version
# (DEST/.demiarch-version). SUBDIR is the folder inside the tarball to use (default: all of it).
# Nothing here ever updates on its own: a new version is a new pin in a demiArch release, which
# demiarch update brings and converge installs. A failed download is a warning, never a failed
# install, and leaves the old version in place.
apps_install_pinned() {
  local name=$1 version=$2 url=$3 sha=$4 dest=$5 sub=${6:-} tmp
  if [[ -f $dest/.demiarch-version && $(< "$dest/.demiarch-version") == "$version" ]]; then
    return 0
  fi
  if [[ -n ${DEMIARCH_DRY_RUN:-} ]]; then echo "would install $name $version (pinned) in $dest"; return 0; fi
  [[ -z ${DEMIARCH_SKIP_PACKAGES:-} ]] || return 0
  tmp=$(mktemp -d)
  # DEMIARCH_PINNED_MAX_TIME: seconds allowed for the download (300 unless the caller sets more,
  # as the large GE-Proton tarball does).
  if ! curl -fsSL --proto '=https' --tlsv1.2 --max-time "${DEMIARCH_PINNED_MAX_TIME:-300}" --retry 3 --retry-delay 2 -o "$tmp/pkg.tar.gz" "$url"; then
    warn "could not download $name $version; demiarch converge tries again"
    rm -rf "$tmp"; return 0
  fi
  if [[ $(sha256sum "$tmp/pkg.tar.gz" | awk '{ print $1 }') != "$sha" ]]; then
    warn "the $name $version download does not match its pinned checksum; not installing it"
    rm -rf "$tmp"; return 0
  fi
  mkdir "$tmp/x"
  if ! tar -xzf "$tmp/pkg.tar.gz" -C "$tmp/x" --no-same-owner || [[ ! -d $tmp/x/$sub ]]; then
    warn "could not unpack $name $version"
    rm -rf "$tmp"; return 0
  fi
  printf '%s\n' "$version" > "$tmp/x/$sub/.demiarch-version"
  as_root install -d "$(dirname "$dest")"
  as_root rm -rf "$dest.new"
  as_root cp -r "$tmp/x/$sub" "$dest.new"
  as_root chown -R root:root "$dest.new" 2>/dev/null || true
  as_root chmod -R u=rwX,go=rX "$dest.new"
  as_root rm -rf "$dest"
  as_root mv "$dest.new" "$dest"
  rm -rf "$tmp"
  echo "$name $version installed in $dest"
}

# ────────────────────────────────────────────────────────────────────────────────────── fonts ──
# Maple Mono NF (OFL-1.1), the monospace font, from the official github.com/subframe7536/maple-font
# release, pinned for this demiArch release and checked against this SHA-256. Only this one zip
# (about 20 MB) is downloaded, not every Maple variant as the AUR split package would.
DEMIARCH_MAPLE_VERSION=7.9
DEMIARCH_MAPLE_SHA256=59098b87c895d871635d37680e88000ae2b2b25b55428195b228ec589e35fb89

# desktop_fonts_setup: Maple Mono NF in /usr/share/fonts/MapleMono-NF (root's), then fc-cache.
# The zip has its .ttf files at the top level. Same rules as apps_install_pinned: skipped when
# that version is already there, a dry run only says what it would do, and a failed download or
# a checksum mismatch is a warning that leaves the old fonts in place.
desktop_fonts_setup() {
  local v=$DEMIARCH_MAPLE_VERSION dest=$DEMIARCH_DESTDIR/usr/share/fonts/MapleMono-NF tmp
  if [[ -f $dest/.demiarch-version && $(< "$dest/.demiarch-version") == "$v" ]]; then
    return 0
  fi
  if [[ -n ${DEMIARCH_DRY_RUN:-} ]]; then echo "would install Maple Mono NF $v (pinned) in $dest"; return 0; fi
  [[ -z ${DEMIARCH_SKIP_PACKAGES:-} ]] || return 0
  tmp=$(mktemp -d)
  if ! curl -fsSL --proto '=https' --tlsv1.2 --max-time 300 --retry 3 --retry-delay 2 -o "$tmp/maple.zip" \
      "https://github.com/subframe7536/maple-font/releases/download/v$v/MapleMono-NF.zip"; then
    warn "could not download Maple Mono NF $v; demiarch converge tries again"
    rm -rf "$tmp"; return 0
  fi
  if [[ $(sha256sum "$tmp/maple.zip" | awk '{ print $1 }') != "$DEMIARCH_MAPLE_SHA256" ]]; then
    warn "the Maple Mono NF $v download does not match its pinned checksum; not installing it"
    rm -rf "$tmp"; return 0
  fi
  mkdir "$tmp/x"
  # python3 unpacks the zip, so this does not depend on the unzip package being installed yet.
  if ! python3 -m zipfile -e "$tmp/maple.zip" "$tmp/x" || ! compgen -G "$tmp/x/*.ttf" >/dev/null; then
    warn "could not unpack Maple Mono NF $v"
    rm -rf "$tmp"; return 0
  fi
  printf '%s\n' "$v" > "$tmp/x/.demiarch-version"
  as_root install -d "$(dirname "$dest")"
  as_root rm -rf "$dest.new"
  as_root cp -r "$tmp/x" "$dest.new"
  as_root chown -R root:root "$dest.new" 2>/dev/null || true
  as_root chmod -R u=rwX,go=rX "$dest.new"
  as_root rm -rf "$dest"
  as_root mv "$dest.new" "$dest"
  rm -rf "$tmp"
  as_root fc-cache -f "$dest" >/dev/null 2>&1 || true
  echo "Maple Mono NF $v installed in $dest"
}

# ────────────────────────────────────────────────────────────────────────────────────── btop ──
# desktop_btop_setup: the first theme and the full portable btop.conf (desktops/shared/btop/btop.conf) when the account has none.
# An account that still has the untouched 3-line first copy earlier demiArch releases wrote gets
# the full btop.conf in its place; any other btop.conf (edited, or rewritten by btop on exit)
# is left alone. The old demiarch-btop restart wrapper earlier releases installed is removed:
# btop reloads its theme itself when it gets SIGUSR2, which matugen's btop hook sends.
BTOP_OLD_STUB='#? Config file for btop. demiArch wrote this first copy; btop keeps it up to date from here.
color_theme = "matugen"
theme_background = True
truecolor = True'

# btop_conf_is_old_stub FILE: FILE is a regular file holding exactly the old 3-line first copy
# (the comment may use the spelling from before the rename, compared without regard to case).
btop_conf_is_old_stub() {
  local file=$1 content first
  [[ -f $file && ! -L $file ]] || return 1
  local stub_first=${BTOP_OLD_STUB%%$'\n'*} stub_rest=${BTOP_OLD_STUB#*$'\n'}
  content=$(< "$file")
  [[ $content == *$'\n'* ]] || return 1
  first=${content%%$'\n'*}
  [[ ${first,,} == "${stub_first,,}" && ${content#*$'\n'} == "$stub_rest" ]]
}

# btop_conf_replace DEST SOURCE: DEST becomes SOURCE, owned by the account (like apps_write_once).
btop_conf_replace() {
  local dest=$1 source=$2 user
  if [[ -n ${DEMIARCH_DRY_RUN:-} ]]; then echo "would replace the old btop.conf stub $dest"; return 0; fi
  user_home_guard "$dest"
  user_home_as_account "$dest" cp "$source" "$dest"
  user_home_chmod 644 "$dest"
  if [[ $EUID -eq 0 ]]; then user=$(config_user); chown -h "$user:$(id -gn "$user")" "$dest"; fi
  echo "replaced the old btop.conf stub $dest"
}

# btop_remove_old_wrapper: delete /usr/local/bin/demiarch-btop left by earlier demiArch releases.
btop_remove_old_wrapper() {
  local old=$DEMIARCH_DESTDIR/usr/local/bin/demiarch-btop
  [[ -e $old || -L $old ]] || return 0
  if [[ -n ${DEMIARCH_DRY_RUN:-} ]]; then echo "would remove the old btop restart wrapper $old"; return 0; fi
  as_root rm -f -- "$old"
  echo "removed the old btop restart wrapper $old"
}

desktop_btop_setup() {
  local home conf
  home=$(config_home)
  conf=$home/.config/btop/btop.conf
  btop_remove_old_wrapper
  apps_first_copy "$DEMIARCH_ROOT/desktops/shared/btop/themes/matugen.theme" "$home/.config/btop/themes/matugen.theme"
  if [[ ! -e $conf && ! -L $conf ]]; then
    apps_first_copy "$DEMIARCH_ROOT/desktops/shared/btop/btop.conf" "$conf"
  elif btop_conf_is_old_stub "$conf"; then
    btop_conf_replace "$conf" "$DEMIARCH_ROOT/desktops/shared/btop/btop.conf"
  fi
  return 0
}

# ────────────────────────────────────────────────────────────────────────────────────── nvim ──
# nvim_link_vi: /usr/local/bin/vi -> nvim, so running vi starts Neovim (#571). Runs on every
# converge while Neovim is managed. /usr/local/bin comes before /usr/bin in PATH, so a vi from
# another package in /usr/bin stays installed and untouched. A symlink at /usr/local/bin/vi that
# points elsewhere is replaced; a real file there is never overwritten. Nothing happens when
# Neovim is not installed. Paths honour DEMIARCH_DESTDIR, and a dry run only says what it would do.
nvim_link_vi() {
  local root=${DEMIARCH_DESTDIR:-} target='' link dir current
  link=$root/usr/local/bin/vi
  dir=$root/usr/local/bin
  if [[ -x $root/usr/bin/nvim ]]; then
    target=/usr/bin/nvim
  elif [[ -z $root ]] && target=$(command -v nvim 2>/dev/null) && [[ -x $target ]]; then
    [[ $target == /* ]] || target=$(readlink -f "$target")
  else
    return 0
  fi
  if [[ -L $link ]]; then
    current=$(readlink "$link")
    [[ $current == "$target" ]] && return 0
    if [[ -n ${DEMIARCH_DRY_RUN:-} ]]; then echo "would point $link at $target"; return 0; fi
  elif [[ -e $link ]]; then
    echo "$link is not a symlink, so it is left alone and vi is not linked to Neovim"
    return 0
  elif [[ -n ${DEMIARCH_DRY_RUN:-} ]]; then
    echo "would link $link to $target"
    return 0
  fi
  if ! nvim_root_write install -d -m 0755 "$dir" || ! nvim_root_write ln -sfn "$target" "$link"; then
    warn "could not link $link to $target; demiarch converge tries again"
  elif [[ -n ${current:-} ]]; then
    echo "pointed $link at $target"
  else
    echo "linked $link to $target"
  fi
  return 0
}

# nvim_root_write COMMAND...: COMMAND on a system path. Directly when this is root or the
# path is under a DEMIARCH_DESTDIR the current user can write (the tests' fake machine),
# otherwise through as_root.
nvim_root_write() {
  if [[ $EUID -ne 0 && -n ${DEMIARCH_DESTDIR:-} ]]; then
    local probe=$DEMIARCH_DESTDIR
    while [[ ! -e $probe && $probe == */* ]]; do probe=${probe%/*}; done
    [[ -n $probe ]] || probe=/
    if [[ -w $probe ]]; then "$@"; return; fi
  fi
  as_root "$@"
}

# desktop_nvim_setup: vi linked to Neovim, and the bundled Neovim config, when the account has
# no ~/.config/nvim.
desktop_nvim_setup() {
  local home dst
  nvim_link_vi
  home=$(config_home)
  dst=$home/.config/nvim
  apps_first_copy "$DEMIARCH_ROOT/packages/nvim/matugen-theme.lua" "$home/.local/state/nvim/matugen-theme.lua"
  [[ -e $dst || -L $dst ]] && return 0
  if [[ -n ${DEMIARCH_DRY_RUN:-} ]]; then echo "would copy the bundled Neovim config to $dst"; return 0; fi
  ensure_user_dir "$home/.config"
  user_home_guard "$dst"
  user_home_as_account "$dst" cp -r "$DEMIARCH_ROOT/packages/nvim/config" "$dst"
  user_home_as_account "$dst" chmod -R u+w "$dst"
  if [[ $EUID -eq 0 ]]; then user=$(config_user); chown -hR "$user:$(id -gn "$user")" "$dst"; fi
  echo "copied the bundled Neovim config to $dst"
}

# ─────────────────────────────────────────────────────────────────────────────────── spotify ──
# Spicetify, pinned for this demiArch release (see packages/spotify.conf). Tested with
# spotify-launcher 0.6.7.
DEMIARCH_SPICETIFY_VERSION=2.46.7
DEMIARCH_SPICETIFY_SHA256=be73b8c82c445f0d5425ef6044d5d46330fb7a3413d81031225c71bba55bb3e2

# desktop_spotify_setup: the pinned Spicetify, demiarch-spotify (what the launcher opens) and the
# first theme colors. The theme itself goes on when Spotify starts (demiarch-spotify).
desktop_spotify_setup() {
  local home dest=$DEMIARCH_DESTDIR/usr/local/lib/demiarch-spicetify v=$DEMIARCH_SPICETIFY_VERSION
  home=$(config_home)
  apps_install_pinned Spicetify "$v" \
    "https://github.com/spicetify/cli/releases/download/v$v/spicetify-$v-linux-amd64.tar.gz" \
    "$DEMIARCH_SPICETIFY_SHA256" "$dest"
  if [[ -z ${DEMIARCH_DRY_RUN:-} && -x $dest/spicetify ]]; then
    as_root install -d "$DEMIARCH_DESTDIR/usr/local/bin"
    as_root ln -sfn /usr/local/lib/demiarch-spicetify/spicetify "$DEMIARCH_DESTDIR/usr/local/bin/spicetify"
  fi
  managed_file "$DEMIARCH_ROOT/packages/spotify/demiarch-spotify" "$DEMIARCH_DESTDIR/usr/local/bin/demiarch-spotify" 755
  apps_first_copy "$DEMIARCH_ROOT/desktops/shared/spicetify/Themes/demiarch/color.ini" \
    "$home/.config/spicetify/Themes/demiarch/color.ini"
  return 0
}

# ─────────────────────────────────────────────────────────────────────────────────── vesktop ──
# vesktop_refresh_theme HOME: when a new demiArch release changes the theme file, replace the
# account's copy with it, once per change. The copy is the one matugen rewrites for every
# wallpaper, so it is compared by the toolbox file's checksum (~/.local/state/demiarch/
# vesktop-theme.sha256), not by content. The first file it replaces is kept as
# midnight-discord.css.bak; the colors are written again by demiarch rebuild's matugen run.
vesktop_refresh_theme() {
  local home=$1 src dest sum_file sum user
  src=$DEMIARCH_ROOT/desktops/shared/vesktop/themes/midnight-discord.css
  dest=$home/.config/vesktop/themes/midnight-discord.css
  sum_file=$home/.local/state/demiarch/vesktop-theme.sha256
  [[ -f $src && -f $dest ]] || return 0
  sum=$(sha256sum "$src"); sum=${sum%% *}
  if [[ -f $sum_file ]]; then
    [[ $(< "$sum_file") == "$sum" ]] && return 0
  elif cmp -s "$src" "$dest"; then
    # Just copied from the toolbox: nothing to replace, only note which version it is.
    [[ -n ${DEMIARCH_DRY_RUN:-} ]] || { ensure_user_dir "${sum_file%/*}"; printf '%s\n' "$sum" | user_home_write "$sum_file"; }
    return 0
  fi
  if [[ -n ${DEMIARCH_DRY_RUN:-} ]]; then echo "would update the Vesktop theme $dest"; return 0; fi
  # While Vesktop runs closed to the tray, a write in its themes folder shows an error dialog
  # (#422). Stage this release's file instead, and note it, so vesktop-theme.sh installs it
  # once a Vesktop window is mapped or Vesktop is not running. A later matugen run replaces
  # the staged file with the same theme in the wallpaper colors.
  if [[ $(HOME=$home "$DEMIARCH_ROOT/desktops/shared/hypr/vesktop-theme.sh" state 2>/dev/null) == tray-only ]]; then
    ensure_user_dir "$home/.local/state/demiarch"
    user_home_write "$home/.local/state/demiarch/vesktop-theme.css" < "$src"
    printf '%s\n' "$sum" | user_home_write "$sum_file"
    return 0
  fi
  user_home_guard "$dest"
  user_home_guard "$dest.bak"
  [[ -e $dest.bak ]] || user_home_as_account "$dest" cp -p "$dest" "$dest.bak"
  user_home_as_account "$dest" cp "$src" "$dest"
  ensure_user_dir "${sum_file%/*}"
  printf '%s\n' "$sum" | user_home_write "$sum_file"
  if [[ $EUID -eq 0 ]]; then
    user=$(config_user)
    chown -h "$user:$(id -gn "$user")" "$dest" "$dest.bak" "$sum_file"
  fi
  echo "updated the Vesktop theme (the old one is $dest.bak)"
}

# desktop_vesktop_setup: the midnight-discord theme (its first colors), switched on once.
# If you switch it off in Vesktop later, it stays off.
desktop_vesktop_setup() {
  local home settings marker tmp
  home=$(config_home)
  # Same as vesktop_refresh_theme: no write in the themes folder while Vesktop is tray-only (#422).
  if [[ -e $home/.config/vesktop/themes/midnight-discord.css ]] ||
     [[ $(HOME=$home "$DEMIARCH_ROOT/desktops/shared/hypr/vesktop-theme.sh" state 2>/dev/null) != tray-only ]]; then
    apps_first_copy "$DEMIARCH_ROOT/desktops/shared/vesktop/themes/midnight-discord.css" \
      "$home/.config/vesktop/themes/midnight-discord.css"
  elif [[ ! -e $home/.local/state/demiarch/vesktop-theme.css && -z ${DEMIARCH_DRY_RUN:-} ]]; then
    # Tray-only and no theme yet: stage the release's file, so vesktop-theme.sh installs it
    # when a Vesktop window maps or Vesktop is not running.
    ensure_user_dir "$home/.local/state/demiarch"
    user_home_write "$home/.local/state/demiarch/vesktop-theme.css" \
      < "$DEMIARCH_ROOT/desktops/shared/vesktop/themes/midnight-discord.css"
  fi
  vesktop_refresh_theme "$home"
  settings=$home/.config/vesktop/settings/settings.json
  marker=$home/.local/state/demiarch/vesktop-theme
  [[ -e $marker ]] && return 0
  if [[ -n ${DEMIARCH_DRY_RUN:-} ]]; then echo "would turn on the midnight-discord theme in Vesktop"; return 0; fi
  if [[ -f $settings ]]; then
    command -v jq >/dev/null || return 0
    tmp=$(mktemp)
    if jq '.enabledThemes = ((.enabledThemes // []) + ["midnight-discord.css"] | unique)' "$settings" > "$tmp"; then
      user_home_write "$settings" < "$tmp"
    fi
    rm -f "$tmp"
  else
    apps_write_once "$settings" 644 <<<'{"enabledThemes": ["midnight-discord.css"]}' >/dev/null
  fi
  apps_write_once "$marker" 644 <<<'midnight-discord.css turned on by demiArch' >/dev/null
  echo "Vesktop uses the midnight-discord theme"
}

# ───────────────────────────────────────────────────────────────────────────────────── steam ──
# Millennium and the Material-Theme skin (github.com/kuska1/Material-Theme, MIT),
# pinned for this demiArch release. Millennium is its official Linux release tarball; the skin
# is one commit's archive. Both checked against these SHA-256s.
DEMIARCH_MILLENNIUM_VERSION=3.7.0
DEMIARCH_MILLENNIUM_SHA256=e25d567a7bad89d131b1e9f411fe9e38e880199bc4549f2cfb7a73de4b5cbe7c
DEMIARCH_STEAM_SKIN_COMMIT=a5b21f41b207464478a5462dcc23a1fe7a900b54
DEMIARCH_STEAM_SKIN_SHA256=fe6fbfa56a4a2fbd7368f4ea8af84073d5c9359884a08c8138eb5a14895e4c05

# desktop_steam_setup: Millennium in /usr/lib/millennium (where its bootstraps expect it) and
# the skin in /usr/share/demiarch, both root's; demiarch-steam, which the launcher opens and
# which hooks them into Steam from its first start; and the first Millennium settings
# (with its updaters off) and colors. Also the pinned GE-Proton
# (steam_proton_ge_setup).
desktop_steam_setup() {
  local home dest=$DEMIARCH_DESTDIR v=$DEMIARCH_MILLENNIUM_VERSION c=$DEMIARCH_STEAM_SKIN_COMMIT
  home=$(config_home)
  if pacman -Qqo /usr/lib/millennium >/dev/null 2>&1; then
    echo "Millennium comes from a pacman package here, so demiArch leaves it to pacman"
  else
    apps_install_pinned Millennium "$v" \
      "https://github.com/SteamClientHomebrew/Millennium/releases/download/v$v/millennium-v$v-linux-x86_64.tar.gz" \
      "$DEMIARCH_MILLENNIUM_SHA256" "$dest/usr/lib/millennium" usr/lib/millennium
    # The release tarball has no execute bits; Millennium's own installer adds them too.
    if [[ -z ${DEMIARCH_DRY_RUN:-} && -d $dest/usr/lib/millennium ]]; then
      local f
      for f in libmillennium_luavm_x64 libmillennium_luavm_x86 libmillennium_pvs64; do
        [[ -f $dest/usr/lib/millennium/$f ]] && as_root chmod 755 "$dest/usr/lib/millennium/$f"
      done
    fi
  fi
  apps_install_pinned Material-Theme "$c" "https://codeload.github.com/kuska1/Material-Theme/tar.gz/$c" \
    "$DEMIARCH_STEAM_SKIN_SHA256" "$dest/usr/share/demiarch/steam-skins/Material-Theme" "Material-Theme-$c"
  managed_file "$DEMIARCH_ROOT/packages/steam/demiarch-steam" "$dest/usr/local/bin/demiarch-steam" 755
  apps_first_copy "$DEMIARCH_ROOT/packages/steam/millennium-config.json" "$home/.config/millennium/config.json"
  apps_first_copy "$DEMIARCH_ROOT/packages/steam/matugen.css" "$home/.local/state/demiarch/steam-matugen.css"
  steam_proton_ge_setup
  # Once Steam has run, put the Millennium links, the skin (in <Steam>/millennium/themes) and
  # the active theme in place now, so an update fixes them without waiting for a Steam start.
  if [[ -z ${DEMIARCH_DRY_RUN:-} && -z $dest && -x $dest/usr/local/bin/demiarch-steam ]]; then
    HOME=$home DEMIARCH_MILLENNIUM_DIR=$dest/usr/lib/millennium \
      DEMIARCH_STEAM_SKIN_SOURCE=$dest/usr/share/demiarch/steam-skins/Material-Theme \
      as_config_user "$dest/usr/local/bin/demiarch-steam" prepare >/dev/null 2>&1 || true
  fi
  return 0
}

# GE-Proton (github.com/GloriousEggroll/proton-ge-custom), pinned for this demiArch release and
# checked against this SHA-256 (the release's x86_64 tarball; its own .sha512sum agrees).
DEMIARCH_PROTON_GE_VERSION=GE-Proton11-19
DEMIARCH_PROTON_GE_SHA256=84f8a906b3bf0597489050ddc709f205ba13668debeb412e26c921675b877f9f

# steam_proton_ge_setup: the pinned GE-Proton in Steam's system-wide compatibility tools folder,
# /usr/share/steam/compatibilitytools.d/<version>, so every account has it before Steam has run.
# The tarball unpacks to <version>-x86_64; that folder goes in under the version's name, and the
# tool keeps the internal name in its compatibilitytool.vdf (<version>-x86_64), which is what
# Steam's CompatToolMapping uses. The active version is written to
# /usr/share/demiarch/proton-ge-version, which demiarch-steam reads.
# The previous demiArch-managed version stays for per-game rollback: the one named in
# proton-ge-version before this run, or, when that names the new version already, the newest
# other managed one. Older demiArch-managed GE-Proton folders (they carry .demiarch-version) are
# removed. Folders without that marker (installed by hand or by pacman/AUR) are never touched,
# and neither is a folder of the pinned version's name that demiArch did not install.
steam_proton_ge_setup() {
  local dest=$DEMIARCH_DESTDIR v=$DEMIARCH_PROTON_GE_VERSION
  local tools=$dest/usr/share/steam/compatibilitytools.d target=$dest/usr/share/steam/compatibilitytools.d/$v
  local record=$dest/usr/share/demiarch/proton-ge-version
  local before='' d name previous='' installed=false
  local -a others=()
  [[ -f $record ]] && before=$(< "$record")
  if [[ -d $target && ! -f $target/.demiarch-version ]]; then
    echo "$tools/$v is already there and was not installed by demiArch, so it is left alone"
  else
    DEMIARCH_PINNED_MAX_TIME=${DEMIARCH_PROTON_GE_MAX_TIME:-1200} \
      apps_install_pinned GE-Proton "$v" \
      "https://github.com/GloriousEggroll/proton-ge-custom/releases/download/$v/$v-x86_64.tar.gz" \
      "$DEMIARCH_PROTON_GE_SHA256" "$target" "$v-x86_64"
  fi
  [[ -n ${DEMIARCH_DRY_RUN:-} ]] && return 0
  # Only a folder that holds the pinned version counts as installed.
  if [[ -d $target && ! -f $target/.demiarch-version ]]; then installed=true
  elif [[ -f $target/.demiarch-version && $(< "$target/.demiarch-version") == "$v" ]]; then installed=true
  fi
  [[ $installed == true ]] || return 0

  for d in "$tools"/GE-Proton*; do
    [[ -d $d && ! -L $d && -f $d/.demiarch-version ]] || continue
    name=${d##*/}
    [[ $name == "$v" ]] && continue
    others+=("$name")
  done
  if [[ -n $before && $before != "$v" && -f $tools/$before/.demiarch-version ]]; then
    previous=$before
  elif (( ${#others[@]} )); then
    previous=$(printf '%s\n' "${others[@]}" | sort -V | tail -n 1)
  fi
  for name in "${others[@]}"; do
    [[ $name == "$previous" ]] && continue
    # A folder a package owns is never demiArch's to remove.
    if [[ -z $dest ]] && pacman -Qqo "$tools/$name" >/dev/null 2>&1; then continue; fi
    as_root rm -rf "${tools:?}/$name"
    echo "removed the older demiArch GE-Proton $name"
  done
  if [[ $before != "$v" ]]; then
    printf '%s\n' "$v" | managed_text "$record" 644
  fi
  return 0
}

# ───────────────────────────────────────────────────────────────────────────────── fastfetch ──
# desktop_fastfetch_setup: what the fastfetch module runs. bash is demiArch's shell, and it
# reads ~/.config/demiarch/fastfetch.sh (a link, see fastfetch.conf) through ~/.bashrc. A missing
# ~/.bashrc is written with that line. A ~/.bashrc of your own gets the line added at the end,
# unless it already reads fastfetch.sh, so your own settings stay. A bash login shell (what
# Ghostty and the ttys start) reads ~/.bash_profile, else ~/.bash_login, else ~/.profile, and
# not ~/.bashrc, so the login file bash reads gets a line that reads ~/.bashrc, unless it
# already does. When there is no login file, ~/.bash_profile is written with that line.
# nushell users get the same banner: ~/.config/nushell/demiarch.nu (a link) is read through
# config.nu when config.nu exists or nushell is installed. Ghostty keeps starting the account's
# own shell.
# DEMIARCH_SKIP_CONFIGS is honoured by the caller.

# fastfetch_add_line FILE PATTERN TEXT COMMENT: append TEXT to FILE unless a line matches
# PATTERN. A missing FILE is written with COMMENT and TEXT.
fastfetch_add_line() {
  local dst=$1 pattern=$2 text=$3 comment=$4
  if [[ ! -e $dst && ! -L $dst ]]; then
    apps_write_once "$dst" 644 <<CFG
$comment
$text
CFG
  elif [[ -f $dst ]] && ! grep -Eq "$pattern" "$dst"; then
    if [[ -n ${DEMIARCH_DRY_RUN:-} ]]; then
      echo "would add '$text' to $dst"
    else
      # Keep the file itself (permissions, and a link stays a link); end it with a newline first.
      [[ -z $(tail -c1 "$dst") ]] || printf '\n' | user_home_append "$dst"
      printf '%s\n%s\n' "$comment" "$text" | user_home_append "$dst"
      echo "added '$text' to $dst"
    fi
  fi
}

desktop_fastfetch_setup() {
  local home login
  home=$(config_home)
  fastfetch_add_line "$home/.bashrc" \
    'demiarch/fastfetch\.sh' \
    '[[ -r ~/.config/demiarch/fastfetch.sh ]] && . ~/.config/demiarch/fastfetch.sh' \
    '# demiArch: fastfetch in the dA logo, colored by psy-gradient.'
  if [[ -e $home/.bash_profile || -L $home/.bash_profile ]]; then login=$home/.bash_profile
  elif [[ -e $home/.bash_login || -L $home/.bash_login ]]; then login=$home/.bash_login
  elif [[ -e $home/.profile || -L $home/.profile ]]; then login=$home/.profile
  else login=$home/.bash_profile
  fi
  fastfetch_add_line "$login" \
    '(^|[[:space:];&])(\.|source)[[:space:]]+.*(\.bashrc|demiarch/fastfetch\.sh)' \
    '[[ -r ~/.bashrc ]] && . ~/.bashrc' \
    '# demiArch: a login shell reads ~/.bashrc too (fastfetch banner).'
  if [[ -e $home/.config/nushell/config.nu || -L $home/.config/nushell/config.nu ]] \
    || command -v nu >/dev/null 2>&1; then
    fastfetch_add_line "$home/.config/nushell/config.nu" \
      '^[[:space:]]*source(-env)?[[:space:]]+.*demiarch\.nu' \
      'source demiarch.nu' \
      '# demiArch: fastfetch in the dA logo, colored by psy-gradient.'
  fi
  return 0
}

# ───────────────────────────────────────────────────────────────────────────── sound (#78) ──
# desktop_pipewire_setup: the pipewire module's setup step, run on install and on every
# demiarch converge (so on every demiarch update). The WirePlumber drop-in that keeps optical
# S/PDIF (IEC958) from becoming the default output is a link (see pipewire.conf). This step
# fixes a machine that is already stuck on an IEC958 default:
#   - it does nothing when the account has no running session (no /run/user/<uid>/bus: the
#     install, a chroot, a headless machine), and never fails the install or the update;
#   - it restarts the account's wireplumber once, the first time the drop-in is in place, so
#     WirePlumber reads it;
#   - when the default output is an IEC958 sink and optical sound was not picked by hand, it
#     switches a card on an IEC958 profile to its analog profile and lets WirePlumber pick the
#     default again (wpctl clear-default), falling back to an analog, USB, Bluetooth or HDMI
#     sink when the default is still IEC958.
# A hand-picked choice is one WirePlumber saved: the card profile in its default-profile
# state, the default output in its default-nodes state. A card or default that stays on
# IEC958 is only switched once (markers in ~/.local/state/demiarch), so choosing optical
# later is never undone by the next update.
# Every command runs as the account with its session bus, under a short timeout, so it can
# never hang demiarch update (#73).
desktop_audio_timeout=${DEMIARCH_AUDIO_TIMEOUT:-10}

# desktop_audio_as_user COMMAND...: COMMAND as the account, with its session environment.
desktop_audio_as_user() {
  local -a cmd
  if [[ $EUID -eq 0 && $audio_user != root ]]; then
    cmd=(runuser -u "$audio_user" -- env -u PULSE_SERVER HOME="$audio_home" USER="$audio_user"
         LOGNAME="$audio_user" XDG_RUNTIME_DIR="$audio_runtime"
         DBUS_SESSION_BUS_ADDRESS="unix:path=$audio_runtime/bus" "$@")
  else
    cmd=(env -u PULSE_SERVER XDG_RUNTIME_DIR="$audio_runtime"
         DBUS_SESSION_BUS_ADDRESS="unix:path=$audio_runtime/bus" "$@")
  fi
  if command -v timeout >/dev/null 2>&1; then
    timeout --kill-after=2 "$desktop_audio_timeout" "${cmd[@]}" </dev/null 2>/dev/null
  else
    "${cmd[@]}" </dev/null 2>/dev/null
  fi
}

# desktop_audio_marker NAME: true when the marker exists.
desktop_audio_marker() { [[ -e $audio_state/$1 ]]; }

desktop_audio_mark() {
  ensure_user_dir "$audio_state"
  user_home_write "$audio_state/$1" < /dev/null
  if [[ $EUID -eq 0 ]]; then chown -h "$audio_user:$(id -gn "$audio_user")" "$audio_state/$1"; fi
  return 0
}

# desktop_audio_saved_has FILE PATTERN: true when WirePlumber's saved state FILE has a line
# matching PATTERN (a choice made by hand).
desktop_audio_saved_has() {
  [[ -f $audio_home/.local/state/wireplumber/$1 ]] &&
    grep -Eq -- "$2" "$audio_home/.local/state/wireplumber/$1"
}

# desktop_audio_default_sink: the name of the default output, from pactl or wpctl.
desktop_audio_default_sink() {
  local name=''
  if command -v pactl >/dev/null 2>&1; then
    name=$(desktop_audio_as_user pactl get-default-sink || true)
    name=${name//[$'\r\n']/}
  fi
  if [[ -z $name ]] && command -v wpctl >/dev/null 2>&1; then
    name=$(desktop_audio_as_user wpctl inspect @DEFAULT_AUDIO_SINK@ || true)
    name=$(sed -n 's/.*node\.name = "\(.*\)"/\1/p' <<< "$name" | head -n1)
  fi
  printf '%s' "$name"
}

# desktop_audio_analog_profiles: "CARD PROFILE" for every card that is on an IEC958 profile and
# has an analog output profile that is not unavailable. The analog profile keeps the card's
# current input, when it has one.
desktop_audio_analog_profiles() {
  command -v pactl >/dev/null 2>&1 || return 0
  desktop_audio_as_user pactl --format=json list cards | python3 -c '
import json, sys
try:
    cards = json.load(sys.stdin)
except Exception:
    sys.exit(0)
for card in cards if isinstance(cards, list) else []:
    active = str(card.get("active_profile") or "")
    if "iec958" not in active:
        continue
    profiles = card.get("profiles") or {}
    if isinstance(profiles, list):
        profiles = {p.get("name"): p for p in profiles if isinstance(p, dict)}
    best = None
    for name, info in profiles.items():
        if not name or not name.startswith("output:analog") or "iec958" in name:
            continue
        if isinstance(info, dict) and str(info.get("available", "")).lower() in ("no", "false"):
            continue
        keeps_input = ("+" in active) == ("+" in name)
        prio = info.get("priority", 0) if isinstance(info, dict) else 0
        try:
            prio = int(prio)
        except (TypeError, ValueError):
            prio = 0
        key = (keeps_input, prio)
        if best is None or key > best[0]:
            best = (key, name)
    if best is not None:
        print(card.get("name"), best[1])
' 2>/dev/null || true
}

# desktop_audio_other_sink: the best output that is not IEC958: analog, USB, Bluetooth, then
# HDMI/DisplayPort, or empty.
desktop_audio_other_sink() {
  command -v pactl >/dev/null 2>&1 || return 0
  desktop_audio_as_user pactl --format=json list sinks | python3 -c '
import json, sys
try:
    sinks = json.load(sys.stdin)
except Exception:
    sys.exit(0)
best = None
for sink in sinks if isinstance(sinks, list) else []:
    name = str(sink.get("name") or "")
    if not name or "iec958" in name or name.endswith(".monitor"):
        continue
    if name.startswith("bluez_output"):
        rank = 2
    elif name.startswith("alsa_output"):
        if "hdmi" in name or "displayport" in name:
            rank = 3
        elif ".usb-" in name:
            rank = 1
        else:
            rank = 0
    else:
        continue
    if best is None or rank < best[0]:
        best = (rank, name)
if best is not None:
    print(best[1])
' 2>/dev/null || true
}

desktop_audio_wait() {
  local _
  for _ in 1 2 3 4 5 6; do
    [[ $(desktop_audio_default_sink) != *iec958* ]] && return 0
    sleep 0.5
  done
  return 0
}

desktop_pipewire_setup() {
  local audio_user audio_home audio_runtime audio_state uid dropin dest default card profile other
  local restarted=0
  audio_user=$(config_user 2>/dev/null) || return 0
  audio_home=$(config_home "$audio_user" 2>/dev/null) || return 0
  dropin=$DEMIARCH_ROOT/desktops/shared/wireplumber/50-demiarch-audio-priority.conf
  dest=$audio_home/.config/wireplumber/wireplumber.conf.d/50-demiarch-audio-priority.conf
  audio_state=$audio_home/.local/state/demiarch

  uid=$(id -u "$audio_user" 2>/dev/null) || return 0
  audio_runtime=${DEMIARCH_RUN_USER_ROOT:-/run/user}/$uid
  # No session bus: no desktop session is running for the account.
  [[ -S $audio_runtime/bus ]] || return 0
  command -v pactl >/dev/null 2>&1 || command -v wpctl >/dev/null 2>&1 || return 0

  if [[ -n ${DEMIARCH_DRY_RUN:-} ]]; then
    echo "would check the default sound output and move it off optical S/PDIF (IEC958) if it is stuck there"
    return 0
  fi

  # A drop-in or script is new to this account's WirePlumber: restart it once so it reads it.
  # Each file has its own marker, and WirePlumber is restarted at most once per run.
  local bt_conf=$DEMIARCH_ROOT/desktops/shared/wireplumber/80-demiarch-bt-connect-volume.conf
  local bt_script=$DEMIARCH_ROOT/desktops/shared/wireplumber/scripts/demiarch-bt-connect-volume.lua
  local -a pending_markers=()
  if [[ -L $dest && $(readlink "$dest") == "$dropin" ]] &&
     ! desktop_audio_marker audio-iec958-wireplumber-restarted; then
    pending_markers+=(audio-iec958-wireplumber-restarted)
  fi
  if [[ -L $audio_home/.config/wireplumber/wireplumber.conf.d/80-demiarch-bt-connect-volume.conf &&
        $(readlink "$audio_home/.config/wireplumber/wireplumber.conf.d/80-demiarch-bt-connect-volume.conf") == "$bt_conf" &&
        -L $audio_home/.local/share/wireplumber/scripts/demiarch-bt-connect-volume.lua &&
        $(readlink "$audio_home/.local/share/wireplumber/scripts/demiarch-bt-connect-volume.lua") == "$bt_script" ]] &&
     ! desktop_audio_marker audio-bt-first-connect-wireplumber-restarted; then
    pending_markers+=(audio-bt-first-connect-wireplumber-restarted)
  fi
  if (( ${#pending_markers[@]} > 0 )) && command -v systemctl >/dev/null 2>&1; then
    if desktop_audio_as_user systemctl --user restart wireplumber.service; then
      restarted=1
      sleep 1
    fi
    local marker
    for marker in "${pending_markers[@]}"; do
      desktop_audio_mark "$marker"
    done
  fi

  default=$(desktop_audio_default_sink)
  [[ $default == *iec958* ]] || return 0

  # Cards on an IEC958 profile go back to analog, unless the IEC958 profile was picked by hand.
  while read -r card profile; do
    [[ -n $card && -n $profile ]] || continue
    if desktop_audio_saved_has default-profile "^${card//./\\.}=.*iec958"; then
      echo "sound: $card stays on its optical S/PDIF (IEC958) profile, which was picked by hand"
      continue
    fi
    desktop_audio_marker "audio-iec958-profile-$card" && continue
    if desktop_audio_as_user pactl set-card-profile "$card" "$profile"; then
      echo "sound: $card switched from optical S/PDIF (IEC958) to $profile"
      desktop_audio_mark "audio-iec958-profile-$card"
      restarted=1
    fi
  done < <(desktop_audio_analog_profiles)
  (( restarted )) && desktop_audio_wait

  default=$(desktop_audio_default_sink)
  [[ $default == *iec958* ]] || { echo "sound: the default output is no longer optical S/PDIF (IEC958)"; return 0; }

  if desktop_audio_saved_has default-nodes '^default\.configured\.audio\.sink(\.[0-9]+)?=.*iec958'; then
    echo "sound: the default output stays optical S/PDIF (IEC958), which was picked by hand"
    return 0
  fi
  desktop_audio_marker audio-iec958-default-cleared && return 0
  other=$(desktop_audio_other_sink)
  [[ -n $other ]] || return 0

  if command -v wpctl >/dev/null 2>&1; then
    desktop_audio_as_user wpctl clear-default 0 || true
    desktop_audio_wait
  fi
  default=$(desktop_audio_default_sink)
  if [[ $default == *iec958* ]]; then
    desktop_audio_as_user pactl set-default-sink "$other" || true
    sleep 0.5
    default=$(desktop_audio_default_sink)
  fi
  desktop_audio_mark audio-iec958-default-cleared
  if [[ $default == *iec958* ]]; then
    warn "sound: the default output is still optical S/PDIF (IEC958); pick another one in Sound settings"
  else
    echo "sound: the default output moved off optical S/PDIF (IEC958), now $default"
  fi
  return 0
}

# ───────────────────────────────────────────────────────────────────────────── icons (#89) ──
# desktop_icons_setup: the icons module's setup step, run on install and on every demiarch
# converge (so on every demiarch update). Papirus-Dark (papirus-icon-theme) becomes the
# default icon theme, without taking over a choice made by hand:
#   - GTK 3 and GTK 4: gtk-icon-theme-name=Papirus-Dark goes into ~/.config/gtk-3.0/settings.ini
#     and ~/.config/gtk-4.0/settings.ini when the file names no icon theme yet. Other settings
#     in the file stay as they are, and a file that already names an icon theme is left alone.
#     A file that already names an icon theme is left alone, so a theme picked by hand stays.
#   - gsettings: org.gnome.desktop.interface icon-theme is set to Papirus-Dark once, only while
#     it is still the schema default (Adwaita). libadwaita and GTK read gsettings before the
#     settings.ini files. Without gsettings, without the schema, or without a running session
#     of the account (no /run/user/<uid>/bus: the install, a chroot, a headless machine) this
#     part waits for a later update. A value other than Adwaita counts as picked by hand. Either
#     way the one-time marker ~/.local/state/demiarch/icon-theme-default is written, and
#     gsettings is never touched again. Every gsettings call runs as the account with its
#     session bus, under a short timeout, and a problem is never a failed install or update.
#     Later logins do not set the icon theme again (autostart.lua), so a later choice stays. The first
#     login after a fresh install runs this step once more, from a session (first-login.sh, #144).
desktop_icons_theme=Papirus-Dark
desktop_icons_timeout=${DEMIARCH_ICONS_TIMEOUT:-10}

# desktop_icons_chown PATH: PATH belongs to the account when this runs as root.
desktop_icons_chown() {
  local user
  [[ $EUID -eq 0 ]] || return 0
  user=$(config_user)
  chown -h "$user:$(id -gn "$user")" "$1"
}

# desktop_icons_gtk_file FILE: add the icon theme to one GTK settings.ini when it names none.
desktop_icons_gtk_file() {
  local file=$1 tmp real
  if [[ -e $file || -L $file ]]; then
    # A key of its own, in any letter case, with or without spaces around the =.
    if grep -qiE '^[[:space:]]*gtk-icon-theme-name[[:space:]]*=' "$file" 2>/dev/null; then
      return 0
    fi
    if [[ -n ${DEMIARCH_DRY_RUN:-} ]]; then
      echo "would add gtk-icon-theme-name=$desktop_icons_theme to $file"
      return 0
    fi
    # Edit a linked file in place of its target, so the link stays. As root, a link in the
    # home is refused instead (#382).
    user_home_guard "$file"
    real=$(readlink -f "$file")
    tmp=$(mktemp "${TMPDIR:-/tmp}/demiarch-icons.XXXXXX") || return 0
    if grep -qiE '^[[:space:]]*\[Settings\][[:space:]]*$' "$real"; then
      awk -v theme="$desktop_icons_theme" '
        { print }
        !done && tolower($0) ~ /^[[:space:]]*\[settings\][[:space:]]*$/ {
          print "gtk-icon-theme-name=" theme; done = 1
        }' "$real" > "$tmp"
    else
      { printf '[Settings]\ngtk-icon-theme-name=%s\n' "$desktop_icons_theme"; cat "$real"; } > "$tmp"
    fi
    user_home_write "$real" < "$tmp" && rm -f "$tmp"
    echo "icons: $file now uses the $desktop_icons_theme icon theme"
    return 0
  fi
  if [[ -n ${DEMIARCH_DRY_RUN:-} ]]; then
    echo "would write $file with gtk-icon-theme-name=$desktop_icons_theme"
    return 0
  fi
  ensure_user_dir "$(dirname "$file")"
  printf '[Settings]\ngtk-icon-theme-name=%s\n' "$desktop_icons_theme" | user_home_write "$file"
  user_home_chmod 644 "$file"
  desktop_icons_chown "$file"
  echo "wrote $file"
}

# desktop_icons_gsettings COMMAND...: gsettings as the account, with its session bus.
desktop_icons_gsettings() {
  local -a cmd
  if [[ $EUID -eq 0 && $icons_user != root ]]; then
    cmd=(runuser -u "$icons_user" -- env HOME="$icons_home" USER="$icons_user"
         LOGNAME="$icons_user" XDG_RUNTIME_DIR="$icons_runtime"
         DBUS_SESSION_BUS_ADDRESS="unix:path=$icons_runtime/bus" gsettings "$@")
  else
    cmd=(env HOME="$icons_home" XDG_RUNTIME_DIR="$icons_runtime"
         DBUS_SESSION_BUS_ADDRESS="unix:path=$icons_runtime/bus" gsettings "$@")
  fi
  if command -v timeout >/dev/null 2>&1; then
    timeout --kill-after=2 "$desktop_icons_timeout" "${cmd[@]}" </dev/null 2>/dev/null
  else
    "${cmd[@]}" </dev/null 2>/dev/null
  fi
}

desktop_icons_setup() {
  local icons_user icons_home icons_runtime icons_state marker uid current
  icons_user=$(config_user 2>/dev/null) || return 0
  icons_home=$(config_home "$icons_user" 2>/dev/null) || return 0

  desktop_icons_gtk_file "$icons_home/.config/gtk-3.0/settings.ini"
  desktop_icons_gtk_file "$icons_home/.config/gtk-4.0/settings.ini"

  icons_state=${XDG_STATE_HOME:-$icons_home/.local/state}/demiarch
  [[ $icons_user == "${USER:-}" && $EUID -ne 0 ]] || icons_state=$icons_home/.local/state/demiarch
  marker=$icons_state/icon-theme-default
  [[ -e $marker ]] && return 0

  command -v gsettings >/dev/null 2>&1 || return 0
  uid=$(id -u "$icons_user" 2>/dev/null) || return 0
  icons_runtime=${DEMIARCH_RUN_USER_ROOT:-/run/user}/$uid
  # No session bus: dconf cannot be reached, so try again on a later update.
  [[ -S $icons_runtime/bus ]] || return 0
  # The schema comes with gsettings-desktop-schemas; without it there is nothing to set.
  gsettings list-keys org.gnome.desktop.interface 2>/dev/null | grep -qx icon-theme || return 0

  if [[ -n ${DEMIARCH_DRY_RUN:-} ]]; then
    echo "would set the gsettings icon theme to $desktop_icons_theme, unless another one was picked"
    return 0
  fi

  current=$(desktop_icons_gsettings get org.gnome.desktop.interface icon-theme || true)
  current=${current//\'/}
  current=${current//[$'\r\n']/}
  [[ -n $current ]] || return 0
  if [[ $current == "$desktop_icons_theme" ]]; then
    :
  elif [[ $current == Adwaita ]]; then
    desktop_icons_gsettings set org.gnome.desktop.interface icon-theme "$desktop_icons_theme" || return 0
    echo "icons: the gsettings icon theme is $desktop_icons_theme"
  else
    echo "icons: the gsettings icon theme stays $current, which was picked by hand"
  fi
  ensure_user_dir "$icons_state"
  printf '%s\n' "$desktop_icons_theme" | user_home_write "$marker"
  desktop_icons_chown "$marker"
  return 0
}

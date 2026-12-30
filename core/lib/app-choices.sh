# shellcheck shell=bash
# ──────────────────────────────────────────────────────────────────────────────────────────────
# Installer app choices per category (#596). Source after desktop.sh.
#
# Each option is "id|Category|Name|Source|default|description". Source is Official (Arch
# repositories), AUR, or Direct (the vendor's own installer). default 1 means the option
# starts ticked. The ids of the apps the desktop profiles already list are their module
# names; those are left out through DEMIARCH_SKIP_APPS, as before. Every other id is an
# extra app, installed only when chosen, and kept in DEMIARCH_EXTRA_APPS in
# /etc/demiarch/state.conf so demiarch update keeps it.
# ──────────────────────────────────────────────────────────────────────────────────────────────

DEMIARCH_APP_CATALOG=(
  "brave-origin|Browsers|Brave Origin|AUR|1|A fast, private browser that blocks ads and trackers out of the box."
  "chrome|Browsers|Chrome|AUR|0|Google's browser, which syncs with your Google account if you sign in."
  "firefox|Browsers|Firefox|Official|0|Mozilla's open-source browser, with a big add-on library."
  "nvim|Text editors|Neovim|Official|1|A powerful keyboard-driven editor for coding. Follows your wallpaper colors."
  "micro|Text editors|Micro|Official|0|A simple editor that works like Notepad: Ctrl+S to save, mouse support, normal copy and paste."
  "vscodium|Text editors|VSCodium|AUR|0|VS Code built from its open-source code, with telemetry off."
  "ghostty|Terminals|Ghostty|Official|1|A fast, modern terminal that follows your wallpaper colors."
  "kitty|Terminals|Kitty|Official|0|A fast GPU terminal with tabs and splits built in."
  "nautilus|Files|Files|Official|1|A clean, simple file manager."
  "thunar|Files|Thunar|Official|0|A lightweight, quick file manager."
  "btop|System monitor|btop|Official|1|A live view of your CPU, memory, disks and network."
  "discord|Chat|Discord|Official|0|The official Discord app. Needs an account."
  "signal|Chat|Signal|Official|0|Private, end-to-end encrypted messaging. Needs a phone number."
  "telegram|Chat|Telegram|Official|0|Fast messaging with big groups and channels. Needs a phone number."
  "vesktop|Chat|Vesktop|AUR|0|A Discord app with better screen sharing on Linux and room for mods. Needs a Discord account."
  "heroic|Gaming|Heroic|AUR|0|Plays your Epic Games and GOG libraries. Needs those accounts."
  "steam|Gaming|Steam|Official|0|Valve's game store and launcher. Needs an account."
  "mpv|Music and video|mpv|Official|0|A minimal video player that plays almost anything."
  "spotify|Music and video|Spotify|Official|0|Music and podcasts. Needs an account."
  "vlc|Music and video|VLC|Official|0|The classic video player with menus for everything."
  "gimp|Creative|GIMP|Official|0|Photo editing and image retouching."
  "krita|Creative|Krita|Official|0|Digital painting and drawing."
  "obs|Creative|OBS Studio|Official|0|Screen recording and live streaming."
  "libreoffice|Office|LibreOffice|Official|0|Documents, spreadsheets and presentations that open Microsoft Office files."
  "claude|Assistants|Claude|AUR|0|Anthropic's desktop app, with chat, Cowork and Claude Code. Needs an account."
  "grok-bot|Assistants|Grok Bot|Direct|0|Your AI assistant in the tray. Needs an account."
  "claude-code|Agents|Claude Code|Direct|0|Anthropic's coding agent that runs in your terminal. Needs a paid plan."
  "grok-build|Agents|Grok Build|Direct|0|The grok coding agent, the grok command in your terminal. Needs an account."
  "hermes|Agents|Hermes Agent|Direct|0|Nous Research's open-source agent. Free with a local model, or bring your own subscription."
  "ollama|Local AI|Ollama|Official|0|Run AI models on your own GPU, free and private. Downloads a 6-8 GB model."
)

# Apps the profiles list that the choice can leave out: the optional apps, plus Ghostty.
desktop_choice_profile_apps() { printf '%s ghostty' "$DEMIARCH_OPTIONAL_APPS"; }

# desktop_app_is_extra ID: true for a catalog app that is not part of the profiles.
desktop_app_is_extra() {
  local entry
  [[ " $(desktop_choice_profile_apps) " != *" $1 "* ]] || return 1
  for entry in "${DEMIARCH_APP_CATALOG[@]}"; do
    [[ ${entry%%|*} == "$1" ]] && return 0
  done
  return 1
}

desktop_extra_app_ids() {
  local entry id
  for entry in "${DEMIARCH_APP_CATALOG[@]}"; do
    id=${entry%%|*}
    desktop_app_is_extra "$id" && printf '%s ' "$id"
  done
  echo
}

# desktop_choice_saved KEY: read KEY into DEMIARCH_CHOICE_VALUE. demiarch install does not
# always load state.sh, so read the same plain KEY=VALUE line when it is not there.
desktop_choice_saved() {
  local file line
  DEMIARCH_CHOICE_VALUE=''
  if declare -F state_get >/dev/null 2>&1; then
    DEMIARCH_CHOICE_VALUE=$(state_get "$1" 2>/dev/null) || return 1
    return 0
  fi
  file=${DEMIARCH_STATE_FILE:-${DEMIARCH_DESTDIR:-}/etc/demiarch/state.conf}
  [[ -f $file ]] || return 1
  line=$(grep -m 1 -E "^$1=" "$file" || true)
  [[ -n $line ]] || return 1
  line=${line#*=}
  DEMIARCH_CHOICE_VALUE=${line//\"/}
}

# desktop_has_app_choices: true only for installs that used the per-category choices. Older
# installs and unattended installs without DEMIARCH_EXTRA_APPS keep their previous behavior.
desktop_has_app_choices() {
  [[ -v DEMIARCH_EXTRA_APPS ]] && return 0
  desktop_choice_saved DEMIARCH_EXTRA_APPS && return 0
  [[ " $(desktop_skipped_apps) " == *" ghostty "* ]]
}

# desktop_extra_apps: the extra apps chosen at install, one word each (unknown names ignored).
# DEMIARCH_EXTRA_APPS in the environment wins, then the same key in state.conf. Not set
# anywhere means none, so installs from before this keep what they have.
desktop_extra_apps() {
  local raw app out=()
  if [[ -v DEMIARCH_EXTRA_APPS ]]; then raw=$DEMIARCH_EXTRA_APPS
  else
    if desktop_choice_saved DEMIARCH_EXTRA_APPS; then raw=$DEMIARCH_CHOICE_VALUE; else raw=''; fi
  fi
  for app in ${raw//,/ }; do
    desktop_app_is_extra "$app" && [[ " ${out[*]:-} " != *" $app "* ]] && out+=("$app")
  done
  echo "${out[*]:-}"
}

# desktop_app_chosen ID: true when ID is installed by this machine's choices.
desktop_app_chosen() {
  local skipped
  if desktop_app_is_extra "$1"; then
    [[ " $(desktop_extra_apps) " == *" $1 "* ]]
  else
    skipped=" $(desktop_skipped_apps) "
    [[ $skipped != *" $1 "* ]]
  fi
}

# desktop_category_pick CATEGORY ID...: the first of ID... that is chosen, or nothing.
desktop_category_pick() {
  local id
  shift
  for id in "$@"; do
    desktop_app_chosen "$id" && { printf '%s' "$id"; return 0; }
  done
  return 1
}

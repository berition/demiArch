# shellcheck shell=bash
# Optional local AI assistant (#610), part 1: opt-in, packages and the flag file.
# Source after desktop.sh, packages.sh and state.sh.
#
# The choice is positive: it is on only when DEMIARCH_LOCAL_ASSISTANT=yes was saved at
# install, or LOCAL_ASSISTANT=yes was written later by the Apps manager. A missing value
# means off, so an older install stays off after demiarch update.
#
# When it is on, the account gets ~/.config/demiarch/local-assistant containing the model
# tier (qwen3.5:9b or qwen3.5:4b). The chat window and Super+Shift+Space read that file.

assistant_local_conf() { printf '%s' "${DEMIARCH_LOCAL_CONF:-$DEMIARCH_DESTDIR/etc/demiarch/local.conf}"; }

assistant_conf_value() {
  local file=$1 key=$2 line raw
  [[ -f $file && -r $file ]] || return 1
  while IFS= read -r line || [[ -n $line ]]; do
    line=${line#"${line%%[![:space:]]*}"}
    [[ $line == "$key="* ]] || continue
    raw=${line#*=}
    raw=${raw%\"}; raw=${raw#\"}
    printf '%s' "$raw"
    return 0
  done < "$file"
  return 1
}

# assistant_wanted: yes or no.
assistant_wanted() {
  local value=''
  if [[ -v DEMIARCH_LOCAL_ASSISTANT ]]; then
    value=$DEMIARCH_LOCAL_ASSISTANT
  elif value=$(assistant_conf_value "$(assistant_local_conf)" LOCAL_ASSISTANT); then
    :
  else
    value=$(state_get DEMIARCH_LOCAL_ASSISTANT 2>/dev/null || true)
  fi
  case ${value,,} in
    yes|on|1|true) echo yes ;;
    *) echo no ;;
  esac
}

assistant_flag_path() {
  local home
  home=$(config_home)
  # Same file the chat window and Super+Shift+Space read (#648).
  if [[ -n ${XDG_CONFIG_HOME:-} && $XDG_CONFIG_HOME == "$home"/* ]]; then
    printf '%s/demiarch/local-assistant' "$XDG_CONFIG_HOME"
  else
    printf '%s/.config/demiarch/local-assistant' "$home"
  fi
}

assistant_record_path() {
  printf '%s' "${DEMIARCH_ASSISTANT_RECORD:-$DEMIARCH_DESTDIR/var/lib/demiarch/local-assistant.installed}"
}

assistant_system_ollama_enabled() {
  local root=${DEMIARCH_DESTDIR:-}
  [[ -e $root/etc/systemd/system/multi-user.target.wants/ollama.service || -L $root/etc/systemd/system/multi-user.target.wants/ollama.service ]] && return 0
  if [[ -z $root ]] && command -v systemctl >/dev/null 2>&1; then
    [[ $(systemctl is-enabled ollama.service 2>/dev/null || true) == enabled ]] && return 0
  fi
  return 1
}

assistant_pkg_installed() {
  command -v pacman >/dev/null 2>&1 || return 1
  pacman -Q -- "$1" >/dev/null 2>&1
}

assistant_launcher_entry() {
  local home
  home=$(config_home)
  printf '%s/.local/share/applications/demiarch-local-assistant.desktop' "$home"
}

assistant_link_launcher() {
  local dest source
  dest=$(assistant_launcher_entry)
  source=$DEMIARCH_ROOT/packages/local-assistant/demiarch-local-assistant.desktop
  if [[ -n ${DEMIARCH_DRY_RUN:-} ]]; then
    echo "would add the local AI assistant to the app launcher"
    return 0
  fi
  managed_link "$source" "$dest"
}

assistant_unlink_launcher() {
  local dest target
  dest=$(assistant_launcher_entry)
  [[ -L $dest ]] || return 0
  target=$(readlink "$dest") || return 0
  case $target in
    */packages/local-assistant/demiarch-local-assistant.desktop) ;;
    *) return 0 ;;
  esac
  if [[ -n ${DEMIARCH_DRY_RUN:-} ]]; then
    echo "would remove the local AI assistant from the app launcher"
    return 0
  fi
  rm -f -- "$dest"
}

# assistant_write_flag MODEL
assistant_write_flag() {
  local model=$1 flag
  flag=$(assistant_flag_path)
  if [[ -n ${DEMIARCH_DRY_RUN:-} ]]; then
    echo "would write $model to $flag"
    assistant_link_launcher
    return 0
  fi
  ensure_user_dir "$(dirname "$flag")"
  printf '%s\n' "$model" | user_home_write "$flag"
  assistant_link_launcher
}

assistant_remove_flag() {
  local flag
  flag=$(assistant_flag_path)
  if [[ -n ${DEMIARCH_DRY_RUN:-} ]]; then
    if [[ -e $flag || -L $flag ]]; then
      echo "would remove $flag"
    fi
    assistant_unlink_launcher
    return 0
  fi
  local rc=0
  assistant_unlink_launcher || rc=1
  if [[ -e $flag || -L $flag ]]; then
    rm -f -- "$flag" || rc=1
  fi
  return "$rc"
}

assistant_record_add() {
  local file
  file=$(assistant_record_path)
  [[ -n ${DEMIARCH_DRY_RUN:-} ]] && return 0
  install -d -m 755 "$(dirname "$file")"
  grep -qxF "$1" "$file" 2>/dev/null || printf '%s\n' "$1" >> "$file"
}

# desktop_local_assistant_setup: module setup. Installs Ollama packages if needed, never
# enables the system service, and never downloads a model.
desktop_local_assistant_setup() {
  local gpu pkg home unit
  [[ $(assistant_wanted) == yes ]] || return 0
  gpu=$(desktop_ollama_gpu)
  case $gpu in
    cuda) pkg=ollama-cuda ;;
    amd|rocm) pkg=ollama-rocm ;;
    *) pkg='' ;;
  esac
  # AMD is reported as amd by hardware detection; #636 maps AMD to rocm.
  [[ $gpu == rocm ]] && pkg=ollama-rocm
  if [[ -z ${DEMIARCH_SKIP_PACKAGES:-} ]]; then
    if ! assistant_pkg_installed ollama; then
      if [[ -n ${DEMIARCH_DRY_RUN:-} ]]; then echo "would install ollama"
      else
        repo_install ollama && assistant_record_add ollama || warn "could not install ollama"
      fi
    fi
    if [[ -n $pkg ]] && ! assistant_pkg_installed "$pkg"; then
      if [[ -n ${DEMIARCH_DRY_RUN:-} ]]; then echo "would install $pkg for the $gpu GPU"
      else
        repo_install "$pkg" && assistant_record_add "$pkg" || warn "could not install $pkg; Ollama runs on the CPU"
      fi
    fi
    if ! assistant_pkg_installed python-mcp; then
      if [[ -n ${DEMIARCH_DRY_RUN:-} ]]; then
        echo "would install python-mcp for the local AI assistant"
      elif repo_install python-mcp; then
        assistant_record_add python-mcp || warn "could not record that python-mcp was installed" || true
      else
        warn "could not install python-mcp; settings tools are unavailable" || true
      fi
    fi
  fi
  if assistant_system_ollama_enabled; then
    echo "the system Ollama service is enabled, so the assistant uses it"
  else
    home=$(config_home)
    unit=$home/.config/systemd/user/demiarch-ollama.service
    if [[ -n ${DEMIARCH_DRY_RUN:-} ]]; then
      echo "would install the on-demand user service demiarch-ollama.service"
    else
      ensure_user_dir "$(dirname "$unit")"
      managed_link "$DEMIARCH_ROOT/packages/local-assistant/demiarch-ollama.service" "$unit"
    fi
  fi
  assistant_write_flag "$(hardware_assistant_model)"
}

# assistant_sync: called from converge. Keeps the flag in line with the saved choice.
assistant_sync() {
  local profile
  profile=$(state_get DEMIARCH_PROFILE 2>/dev/null || true)
  [[ $profile == none ]] && return 0
  if [[ $(assistant_wanted) == yes ]]; then
    module_install local-assistant || true
  else
    assistant_remove_flag
  fi
}

# shellcheck shell=bash
# ──────────────────────────────────────────────────────────────────────────────────────────────
# demiArch package helpers. Source after common.sh:
#   source "$DEMIARCH_ROOT/lib/packages.sh"
#
# A package module is a small .conf file in core/packages/, plain key=value lines:
#
#   title="Fonts"                      name shown in the menu
#   description="One line about it"    shown beside the name
#   repo="pkg1 pkg2"                   packages from the official repositories
#   aur="pkg3"                         packages built from the AUR (asked about first, unless
#                                      packages/aur-vetted.list lists them)
#   depends="other"                    other modules to install first
#   services="foo.service"             system services to enable
#   user_services="bar.socket"         services for the account, enabled at login
#   multilib="yes"                     switch on the multilib repository first
#   gpu32="yes"                        also install the 32-bit graphics libraries for the
#                                      GPU this computer actually has (from hardware detection)
#   links="path:dest path:dest"        files to symlink. path is under the toolbox, dest is
#                                      where it should appear (~ is the account's home)
#   setup="some_function"              a shell command run after the packages are in place;
#                                      it must honour DEMIARCH_DRY_RUN (a dry run calls it)
#
# demiarch install NAME uses the module when one exists, and only then falls back to a plain
# pacman or AUR install. That is the same path the base installer uses inside the new system.
# ──────────────────────────────────────────────────────────────────────────────────────────────

DEMIARCH_PACKAGES_DIR=$DEMIARCH_ROOT/packages
DEMIARCH_AUR_CACHE=${XDG_CACHE_HOME:-$HOME/.cache}/demiarch/aur

# shellcheck source=core/lib/desktop.sh
source "$DEMIARCH_ROOT/lib/desktop.sh"
# shellcheck source=core/lib/snapshot.sh
source "$DEMIARCH_ROOT/lib/snapshot.sh"
# shellcheck source=core/lib/noconfirm.sh
source "$DEMIARCH_ROOT/lib/noconfirm.sh"

# modules: the name of every module, one per line.
modules() { local f; for f in "$DEMIARCH_PACKAGES_DIR"/*.conf; do [[ -f $f ]] && basename "$f" .conf; done; }

# module_get NAME KEY: read one value from a module without running it as a script.
module_get() {
  local file=$DEMIARCH_PACKAGES_DIR/$1.conf
  [[ $1 =~ ^[a-z][a-z0-9-]*$ && -f $file ]] || return 1
  conf_get "$file" "$2"
}

# module_repo_packages NAME: repository packages, including the detected 32-bit graphics
# libraries when the module asks for them. The module file never names a GPU vendor.
module_repo_packages() {
  local name=$1 repo gpu32
  repo=$(module_get "$name" repo) || return 1
  gpu32=$(module_get "$name" gpu32)
  if [[ $gpu32 == yes ]]; then
    hardware_ensure
    if [[ -z $HW_GPU_PACKAGES_32BIT ]]; then
      warn "$name: no 32-bit graphics driver matches this computer"
    elif [[ $(hardware_local_setting LIB32_DRIVERS) == no ]]; then
      warn "LIB32_DRIVERS=no is set, but $name needs the 32-bit graphics libraries, so they are installed"
    fi
    repo+=" ${HW_GPU_PACKAGES_32BIT}"
  fi
  printf '%s' "$repo"
}

# missing PACKAGE...: print the ones that are not installed (names or anything that provides them).
missing() { [[ $# -eq 0 ]] || pacman -T "$@" 2>/dev/null || true; }

# missing_list "pkg1 pkg2": same as missing, for a list held in one string; always prints one line.
missing_list() { local -a p; local out; read -ra p <<<"$1"; out=$(missing "${p[@]}"); echo "${out//$'\n'/ }"; }

# as_root COMMAND...: run a command as root, with sudo when needed.
as_root() { if [[ $EUID -eq 0 ]]; then "$@"; else sudo "$@"; fi; }

# as_config_user COMMAND...: run as the account that receives desktop config.
# makepkg refuses to run as root, so AUR builds always go through this. When
# this is already that account, the command runs as-is.
as_config_user() {
  if [[ $EUID -ne 0 ]]; then
    "$@"
    return
  fi
  local user home
  user=$(config_user)
  home=$(config_home "$user")
  [[ -n $user && $user != root ]] || die "AUR packages are built as a normal user, not root; set DEMIARCH_USER"
  runuser -u "$user" -- env HOME="$home" USER="$user" LOGNAME="$user" "$@"
}

# aur_cache_dir: where AUR clones and builds live. As root, that is under the
# config account's home, so the build is not owned by root.
aur_cache_dir() {
  if [[ $EUID -eq 0 ]]; then
    printf '%s' "$(config_home)/.cache/demiarch/aur"
  else
    printf '%s' "$DEMIARCH_AUR_CACHE"
  fi
}

# Answering questions for unattended runs. The two are separate on purpose:
#   DEMIARCH_ASSUME_YES=1   yes to pacman for packages from the official repositories
#   DEMIARCH_ASSUME_AUR=1   yes to building AUR packages, and to the pacman prompts of those builds
# DEMIARCH_ASSUME_YES alone never builds anything from the AUR.

# ────────────────────────────────────────────────────────────────────────────────── multilib ──
# pacman_conf_enable_multilib FILE: switch on the multilib repository (the 32-bit packages that
# Steam and Wine need) in a pacman.conf. Arch ships its section commented out; a file without
# one gets it added. Running it again changes nothing.
# The file is left mode 0644, so makepkg can read it as the build user (#213).
pacman_conf_enable_multilib() {
  local file=$1 include tmp
  if grep -q '^\[multilib\]' "$file"; then
    chmod 0644 "$file"
    return 0
  fi
  include=$(awk '
    /^[[:space:]]*\[[^]]+\][[:space:]]*$/ {
      sec = $0; sub(/^[[:space:]]*\[/, "", sec); sub(/\][[:space:]]*$/, "", sec)
      in_official = (sec == "core" || sec == "extra"); next
    }
    in_official && /^[[:space:]]*Include[[:space:]]*=/ {
      val = $0; sub(/^[[:space:]]*Include[[:space:]]*=[[:space:]]*/, "", val)
      sub(/[[:space:]]*$/, "", val); print val; exit
    }' "$file")
  include=${include:-/etc/pacman.d/mirrorlist}
  sed -i '/^#\[multilib\]$/,/^#Include/ s/^#//' "$file"
  if grep -q '^\[multilib\]' "$file"; then
    if [[ $include != /etc/pacman.d/mirrorlist ]]; then
      tmp=$(mktemp "$file.XXXXXX")
      awk -v inc="$include" '
        /^[[:space:]]*\[multilib\][[:space:]]*$/ { in_m = 1; print; next }
        /^[[:space:]]*\[[^]]+\][[:space:]]*$/     { in_m = 0; print; next }
        in_m && /^[[:space:]]*Include[[:space:]]*=/ { print "Include = " inc; next }
        { print }' "$file" > "$tmp" && chmod 0644 "$tmp" && mv -f "$tmp" "$file"
    fi
    chmod 0644 "$file"
    return 0
  fi
  printf '\n[multilib]\nInclude = %s\n' "$include" >> "$file"
  # sed -i keeps the old mode, so a file that was already unreadable stays that way unless set.
  chmod 0644 "$file"
}

# ensure_multilib: switch multilib on in the system pacman.conf and refresh the databases
# once, so the 32-bit packages can be found.
ensure_multilib() {
  local file=${DEMIARCH_DESTDIR:-}/etc/pacman.conf
  if [[ -n ${DEMIARCH_DRY_RUN:-} ]]; then
    if [[ ! -f $file ]] || ! grep -q '^\[multilib\]' "$file"; then
      echo "would switch on the multilib repository"
    fi
    return 0
  fi
  [[ -f $file ]] || die "there is no $file to switch multilib on in"
  if ! grep -q '^\[multilib\]' "$file"; then
    if [[ $EUID -eq 0 ]]; then
      pacman_conf_enable_multilib "$file"
    else
      # sudo starts a new shell, so the function has to be handed over.
      sudo bash -c "$(declare -f pacman_conf_enable_multilib); pacman_conf_enable_multilib $(printf '%q' "$file")"
    fi
  fi
  [[ -n ${_MULTILIB_SYNCED:-} ]] && return 0
  hide_noconfirm_prompts as_root pacman -Sy --noconfirm
  _MULTILIB_SYNCED=1
}

# pacman_clear_partial_downloads: delete unfinished downloads (*.part) from the pacman package
# cache before a failed pacman run is tried again (#212). A mirror that fails partway, or sends
# more than the package size, can leave a .part file that is as large as or larger than the
# package. The next attempt then resumes it with an HTTP Range request and gets 416 (Range Not
# Satisfiable) from every mirror, so the retry can never succeed. Finished packages are kept.
# Cache directories, in order:
#   DEMIARCH_PACMAN_CACHE_DIR   used alone when set (tests, or a custom CacheDir)
#   ${DEMIARCH_DESTDIR}/var/cache/pacman/pkg
#   ${DEMIARCH_DESTDIR}/mnt/var/cache/pacman/pkg   the new system, while the installer has it mounted
# Never fails the caller: a cache that cannot be cleaned is reported and left alone.
pacman_clear_partial_downloads() {
  local -a dirs=() files=()
  local dir f removed=0
  if [[ -n ${DEMIARCH_PACMAN_CACHE_DIR:-} ]]; then
    dirs=("$DEMIARCH_PACMAN_CACHE_DIR")
  else
    dirs=("${DEMIARCH_DESTDIR:-}/var/cache/pacman/pkg")
    [[ -d ${DEMIARCH_DESTDIR:-}/mnt/var/cache/pacman/pkg ]] && dirs+=("${DEMIARCH_DESTDIR:-}/mnt/var/cache/pacman/pkg")
  fi
  for dir in "${dirs[@]}"; do
    [[ -d $dir ]] || continue
    files=()
    while IFS= read -r -d '' f; do files+=("$f"); done \
      < <(find "$dir" -maxdepth 1 -type f -name '*.part' -print0 2>/dev/null)
    (( ${#files[@]} )) || continue
    if [[ -w $dir ]] && rm -f -- "${files[@]}" 2>/dev/null; then
      removed=$((removed + ${#files[@]}))
    elif as_root rm -f -- "${files[@]}" 2>/dev/null; then
      removed=$((removed + ${#files[@]}))
    else
      warn "could not remove unfinished downloads (*.part) from $dir"
    fi
  done
  (( removed == 0 )) || log "removed $removed unfinished download(s) (*.part) from the package cache"
  return 0
}

# ────────────────────────────────────────────────────────────────────────────────── official ──
repo_install() {
  (( $# )) || return 0
  local -a yes=(); [[ -n ${DEMIARCH_ASSUME_YES:-} ]] && yes=(--noconfirm)
  if (( ${#yes[@]} )); then
    hide_noconfirm_prompts as_root pacman -S --needed "${yes[@]}" -- "$@"
  else
    as_root pacman -S --needed -- "$@"
  fi
}

# ─────────────────────────────────────────────────────────────────────────────────────── AUR ──
# Our own small AUR function: clone the package's git repository, build it with makepkg, install
# it with pacman. Makepkg refuses to run as root, so the build always runs as the config
# account. Dependencies that live in the repositories are installed first (by makepkg -s as a
# normal user, or by pacman when this runs as root); dependencies that live in the AUR are
# built first, the same way.

# ── AUR names are not always package names ──
# A dependency in a PKGBUILD is a *name that something provides*: "libastal" is provided by the
# package libastal-git, and no AUR repository called libastal exists. (Cloning
# https://aur.archlinux.org/libastal.git returns an empty repository, which is how a real
# install once failed with "libastal is not in the AUR".) So every name goes through the AUR RPC
# first, and only the resolved PackageBase is ever cloned. One PackageBase can build several
# packages (a split package), so a base is built and installed once.

DEMIARCH_AUR_RPC=${DEMIARCH_AUR_RPC:-https://aur.archlinux.org/rpc/v5}

# aur_rpc_get PATH: one RPC request, the JSON on standard output. Tests replace this function.
aur_rpc_get() {
  curl -fsSL --retry 3 -m 30 -- "$DEMIARCH_AUR_RPC/$1"
}

# aur_json_rows: read RPC JSON on standard input, print "Name<TAB>PackageBase<TAB>NumVotes" for
# every result. The RPC writes each result's keys in alphabetical order, so Name, NumVotes and
# PackageBase always appear in that order (and are reordered here). Plain text tools only: the Arch ISO has no jq.
aur_json_rows() {
  grep -oE '"(Name|NumVotes|PackageBase)":("([^"\\]|\\.)*"|[0-9]+)' \
    | sed -E 's/^"[A-Za-z]+"://; s/^"//; s/"$//' \
    | paste -d'\t' - - - \
    | awk -F'\t' -v OFS='\t' '{ print $1, $3, $2 }'
}

# aur_dep_name DEP: "libfoo>=1.2: why" -> "libfoo". Version limits and notes are removed.
aur_dep_name() { local d=${1%%[<>=:]*}; printf '%s' "${d// /}"; }

# aur_urlencode STRING: percent-encode what a package name may hold (+ and @ are legal).
aur_urlencode() { local s=$1; s=${s//+/%2B}; s=${s//@/%40}; printf '%s' "$s"; }

# aur_info_base NAME: the PackageBase of an AUR package called exactly NAME. Fails when none.
aur_info_base() {
  local name=$1 row
  row=$(aur_rpc_get "info?arg[]=$(aur_urlencode "$name")" | aur_json_rows \
    | awk -F'\t' -v n="$name" '$1 == n { print $2; exit }') || return 1
  [[ -n $row ]] && printf '%s' "$row"
}

# aur_provider_base NAME: the PackageBase of an AUR package that *provides* NAME. When several
# do, prefer NAME-git (the upstream development build the AUR names are usually built around),
# then the most voted. Fails when nothing provides it.
aur_provider_base() {
  local name=$1 rows
  rows=$(aur_rpc_get "search/$(aur_urlencode "$name")?by=provides" | aur_json_rows) || return 1
  [[ -n $rows ]] || return 1
  printf '%s\n' "$rows" | awk -F'\t' -v n="$name" '
    { score = $3 + 0; if ($1 == n "-git") score += 1000000
      if (score > best || NR == 1) { best = score; base = $2 } }
    END { print base }'
}

# aur_resolve NAME: the PackageBase to clone for a name (a package, or something it provides).
aur_resolve() {
  aur_info_base "$1" || aur_provider_base "$1"
}

# aur_deps DIR: the dependency names of a built-from-source package, version limits removed, and
# without anything the same PKGBUILD builds itself (a split package's own subpackages).
# makepkg will not run as root, so this always runs as the config account.
aur_deps() {
  local srcinfo
  # $1 is expanded by the inner bash, not this one.
  # shellcheck disable=SC2016
  srcinfo=$(as_config_user bash -c 'cd "$1" && makepkg --printsrcinfo' bash "$1")
  aur_srcinfo_deps <<< "$srcinfo"
}

# aur_srcinfo_deps: .SRCINFO text on standard input; the outside dependencies on standard output.
aur_srcinfo_deps() {
  awk '
    { sub(/^[ \t]+/, "") }
    /^pkgname = /  { own[$3] = 1 }
    /^provides = / { v = $3; sub(/[<>=].*/, "", v); own[v] = 1 }
    /^(depends|makedepends) = / { d = $3; sub(/[<>=:].*/, "", d); want[d] = 1 }
    END { for (d in want) if (!(d in own)) print d }' | sort -u
}

# Bases built in this run (a split package builds once), and the ones in progress (a loop stops).
_AUR_BUILT=' '
_AUR_STACK=' '

# aur_install NAME [DEPTH]
# NAME is a package or anything a package provides. When this runs as root (the first install
# inside the new system), repository dependencies are installed here, the package is built as the
# new account, and the finished packages are installed with pacman. The account is not asked for
# a sudo password.
aur_install() {
  local pkg=$1 depth=${2:-0} base dir dep cache file
  local -a yes=() need_repo=() built=() existing=()
  [[ -n ${DEMIARCH_ASSUME_AUR:-} ]] && yes=(--noconfirm)
  [[ $pkg =~ ^[a-zA-Z0-9@._+-]+$ ]] || die "'$pkg' is not a valid package name"
  (( depth <= 8 )) || die "AUR dependencies of $pkg go more than 8 levels deep; stopping"
  { command -v makepkg && command -v git && command -v curl; } >/dev/null \
    || die "makepkg, git and curl are needed (install base-devel, git and curl)"

  base=$(aur_resolve "$pkg") \
    || die "$pkg is not in the AUR, and no AUR package provides it"
  [[ $base =~ ^[a-zA-Z0-9@._+-]+$ ]] || die "the AUR returned a strange package base: $base"
  [[ $_AUR_BUILT != *" $base "* ]] || return 0
  [[ $_AUR_STACK != *" $base "* ]] || die "the AUR packages depend on each other in a loop, at $base"
  [[ $base == "$pkg" ]] || log "$pkg is provided by $base"

  cache=$(aur_cache_dir)
  dir=$cache/$base
  if [[ $EUID -eq 0 ]]; then
    ensure_user_dir "$cache"
  else
    mkdir -p "$cache"
  fi
  local pin_commit=""
  if [[ $(snapshot_mirror_mode) == snapshot ]]; then
    pin_commit=$(pin_entry_commit "$pkg" 2>/dev/null || pin_entry_commit "$base" 2>/dev/null || true)
  fi
  if [[ -n $pin_commit ]]; then
    if [[ -d $dir/.git ]]; then
      as_config_user git -C "$dir" fetch --quiet origin
    else
      as_config_user git clone --quiet "https://aur.archlinux.org/$base.git" "$dir"
    fi
    as_config_user git -C "$dir" checkout --quiet --detach "$pin_commit"
  elif [[ -d $dir/.git ]]; then
    if ! as_config_user git -C "$dir" symbolic-ref --quiet HEAD >/dev/null 2>&1; then
      as_config_user git -C "$dir" fetch --quiet origin
      as_config_user git -C "$dir" checkout --quiet -B master origin/HEAD 2>/dev/null || \
        as_config_user git -C "$dir" checkout --quiet master 2>/dev/null || true
    fi
    as_config_user git -C "$dir" pull --ff-only --quiet
  else
    as_config_user git clone --quiet "https://aur.archlinux.org/$base.git" "$dir"
  fi
  [[ -f $dir/PKGBUILD ]] || die "$base is not in the AUR (no PKGBUILD found)"

  _AUR_STACK+="$base "
  # Anything we need that neither pacman nor an installed package provides must come from the
  # repositories, or from the AUR first.
  # shellcheck disable=SC2046
  for dep in $(missing $(aur_deps "$dir")); do
    if repo_has "$dep"; then
      need_repo+=("$dep")
      continue
    fi
    log "$base needs $dep from the AUR first"
    aur_install "$dep" $((depth + 1))
  done
  _AUR_STACK=${_AUR_STACK/ $base / }

  log "Building $base"
  if [[ $EUID -eq 0 ]]; then
    repo_install "${need_repo[@]}"
    # $1 / $@ are expanded by the inner bash, not this one.
    # shellcheck disable=SC2016
    if (( ${#yes[@]} )); then
      hide_noconfirm_prompts as_config_user bash -c 'cd "$1" && shift && makepkg --needed "$@"' bash "$dir" "${yes[@]}"
    else
      as_config_user bash -c 'cd "$1" && shift && makepkg --needed "$@"' bash "$dir"
    fi
    # shellcheck disable=SC2016
    mapfile -t built < <(as_config_user bash -c 'cd "$1" && makepkg --packagelist' bash "$dir")
    # A split package lists every subpackage; install the ones that were built (debug packages
    # are not needed).
    for file in "${built[@]}"; do
      [[ -f $file && $file != *-debug-* ]] && existing+=("$file")
    done
    (( ${#existing[@]} )) || die "makepkg built no package for $base"
    if (( ${#yes[@]} )); then
      hide_noconfirm_prompts as_root pacman -U --needed "${yes[@]}" -- "${existing[@]}"
    else
      as_root pacman -U --needed -- "${existing[@]}"
    fi
  else
    if (( ${#yes[@]} )); then
      hide_noconfirm_prompts bash -c 'cd "$1" && shift && makepkg -si --needed "$@"' bash "$dir" "${yes[@]}"
    else
      (cd "$dir" && makepkg -si --needed)
    fi
  fi
  _AUR_BUILT+="$base "
}

# repo_has NAME: true when the official repositories have a package called NAME, or one that
# provides it (pacman -Si only knows real names).
repo_has() {
  pacman -Si -- "$1" >/dev/null 2>&1 \
    || pacman -Sp --noconfirm -- "$1" </dev/null >/dev/null 2>&1
}

# ──────────────────────────────────────────────────────────────────────────── vetted AUR ──
# core/packages/aur-vetted.list lists AUR packages someone has read, with their maintainer.
# They are built without asking, but only while the AUR still names that maintainer.

# aur_vetted_maintainer NAME: the maintainer the vetted list expects, or fail when unlisted.
aur_vetted_maintainer() {
  local file=$DEMIARCH_PACKAGES_DIR/aur-vetted.list
  [[ -f $file ]] || return 1
  awk -v n="$1" '!/^[[:space:]]*(#|$)/ && $1 == n { print $2; found = 1; exit } END { exit !found }' "$file"
}

# aur_rpc_field NAME FIELD: one plain field (Maintainer, Version) of an AUR package.
aur_rpc_field() {
  aur_rpc_get "info?arg[]=$(aur_urlencode "$1")" \
    | grep -oE "\"$2\":(\"([^\"\\\\]|\\\\.)*\"|null)" | sed -n 1p \
    | sed -E 's/^"[A-Za-z]+"://; s/^null$//; s/^"//; s/"$//'
}

# aur_vetted PACKAGE...: true when every package is on the vetted list and the AUR still
# names the same maintainer. Says which one failed the check.
aur_vetted() {
  local pkg want have
  (( $# )) || return 1
  for pkg in "$@"; do
    want=$(aur_vetted_maintainer "$pkg") || return 1
    have=$(aur_rpc_field "$pkg" Maintainer 2>/dev/null || true)
    if [[ $have != "$want" ]]; then
      warn "$pkg is vetted as maintained by '$want', but the AUR now says '${have:-nobody}'; asking instead"
      return 1
    fi
  done
}

# aur_vetted_install PACKAGE...: build vetted packages with no questions. A failed build is
# reported and the rest of the install carries on (each build runs in a subshell, so a
# failure inside it cannot end this run).
aur_vetted_install() {
  local pkg rc=0
  for pkg in "$@"; do
    if ! ( DEMIARCH_ASSUME_AUR=1 aur_install "$pkg" ); then
      warn "could not build $pkg from the AUR; demiarch converge tries again"
      rc=1
    fi
  done
  return "$rc"
}

# aur_vetted_upgrade PACKAGE...: rebuild installed vetted packages the AUR has a newer
# version of. pacman -Syu never upgrades AUR packages, so demiarch update does it here.
aur_vetted_upgrade() {
  local pkg have want mode pin_ver cmp
  local -a newer=() downgrade=() to_build=()
  mode=$(snapshot_mirror_mode)
  for pkg in "$@"; do
    aur_vetted_maintainer "$pkg" >/dev/null || continue
    have=$(pacman -Q -- "$pkg" 2>/dev/null | awk '{ print $2 }') || continue
    [[ -n $have ]] || continue
    pin_ver=live
    [[ $mode == snapshot ]] && pin_ver=$(pin_entry_version "$pkg")
    if [[ $pin_ver == live ]]; then
      want=$(aur_rpc_field "$pkg" Version 2>/dev/null || true)
      [[ -n $want && $(vercmp "$want" "$have" 2>/dev/null || echo 0) -gt 0 ]] && newer+=("$pkg")
    else
      cmp=$(vercmp "$pin_ver" "$have" 2>/dev/null || echo 0)
      if (( cmp > 0 )); then newer+=("$pkg")
      elif (( cmp < 0 )); then downgrade+=("$pkg")
      fi
    fi
  done
  to_build=("${newer[@]}" "${downgrade[@]}")
  (( ${#to_build[@]} )) || return 0
  if [[ -n ${DEMIARCH_DRY_RUN:-} ]]; then
    (( ${#newer[@]} ))     && printf 'would rebuild from the AUR (newer version): %s\n' "${newer[*]}"
    (( ${#downgrade[@]} )) && printf 'would downgrade from the AUR (pinned version): %s\n' "${downgrade[*]}"
    return 0
  fi
  aur_vetted "${to_build[@]}" || { warn "not upgrading ${to_build[*]}"; return 0; }
  aur_vetted_install "${to_build[@]}"
}

# aur_warning PACKAGE...: say plainly what AUR packages are, and ask before going on.
aur_warning() {
  printf '\n%sAUR packages%s are built from build scripts written by other people. Arch does not\n' "$C_YELLOW$C_BOLD" "$C_RESET"
  printf 'review them. These would be built on this machine:\n\n'
  printf '  %s\n' "$@"
  printf '\nThe build script for each is kept in %s if you want to read it.\n' "$(aur_cache_dir)"
  if [[ -n ${DEMIARCH_ASSUME_AUR:-} ]]; then
    printf 'Building them without asking, because the AUR was answered yes in advance.\n'
    return 0
  fi
  ask_yes_no "Build these from the AUR?"
}

# ───────────────────────────────────────────────────────────────────────────────────── apply ──
# apply_links SPEC...: symlink each "source:dest". source is relative to the toolbox unless
# it starts with /. dest may start with ~ for the account's home.
apply_links() {
  local spec source dest home
  (( $# )) || return 0
  home=$(config_home)
  for spec in "$@"; do
    [[ $spec == *:* ]] || die "a link has to look like source:destination, not $spec"
    source=${spec%%:*}
    dest=${spec#*:}
    [[ $source == /* ]] || source=$DEMIARCH_ROOT/$source
    dest=${dest/#\~/$home}
    [[ -e $source ]] || die "missing file to link: $source"
    managed_link "$source" "$dest"
  done
}

# enable_services SERVICE...: system services. Names may omit the .service suffix.
enable_services() {
  local svc
  for svc in "$@"; do
    [[ -n $svc ]] || continue
    [[ $svc == *.* ]] || svc+=.service
    # Already on: nothing to do, so a second run stays quiet.
    [[ $(systemctl is-enabled "$svc" 2>/dev/null || true) == enabled ]] && continue
    if [[ -n ${DEMIARCH_DRY_RUN:-} ]]; then printf 'would enable %s\n' "$svc"; continue; fi
    as_root systemctl enable "$svc"
  done
}

# enable_user_services SERVICE...: enable a service for the account. In a running login,
# systemctl --user does it. During install there is no user session, so the symlink is
# written the same way systemctl would, from the unit's WantedBy line.
enable_user_services() {
  local svc unit wanted home dir user group
  (( $# )) || return 0
  home=$(config_home)
  if [[ $EUID -eq 0 ]]; then user=$(config_user); group=$(id -gn "$user"); fi
  for svc in "$@"; do
    [[ -n $svc ]] || continue
    [[ $svc == *.* ]] || svc+=.service
    unit=/usr/lib/systemd/user/$svc
    if [[ ! -f $unit ]]; then warn "there is no user service called $svc"; continue; fi
    wanted=$(sed -n 's/^WantedBy=//p' "$unit" | head -n1)
    wanted=${wanted%% *}
    wanted=${wanted:-default.target}
    dir=$home/.config/systemd/user/${wanted}.wants
    # Already on, by this link or by systemctl --user (the same link): nothing to do.
    [[ -L $dir/$svc ]] && continue
    if [[ -n ${DEMIARCH_DRY_RUN:-} ]]; then printf 'would enable %s for the account\n' "$svc"; continue; fi
    if [[ $EUID -ne 0 ]] && systemctl --user show-environment >/dev/null 2>&1; then
      systemctl --user enable "$svc"
      continue
    fi
    ensure_user_dir "$dir"
    ln -sfn "$unit" "$dir/$svc"
    [[ $EUID -eq 0 ]] && chown -h "$user:$group" "$dir/$svc"
  done
}

# run_setup COMMAND: a module's setup command. It is a function from this toolbox, not a
# string from the person installing. Every setup function honours DEMIARCH_DRY_RUN and only
# says what it would do, so a dry run runs it too and shows the real plan.
run_setup() {
  [[ -n ${1:-} ]] || return 0
  # shellcheck disable=SC2294
  eval "$1"
}

# ──────────────────────────────────────────────────────────────────────────────── plain names ──
# plain_install NAME: no module exists. Official repository first, the AUR only after that.
plain_install() {
  local name=$1
  [[ $name =~ ^[a-zA-Z0-9@._+-]+$ ]] || die "'$name' is not a package name"
  log "$name"
  if pacman -Si -- "$name" >/dev/null 2>&1; then
    if [[ -n ${DEMIARCH_DRY_RUN:-} ]]; then
      printf 'no module for %s; would install it from the repositories\n' "$name"
      return 0
    fi
    repo_install "$name"
    ok "$name is installed"
    return 0
  fi
  if [[ -n ${DEMIARCH_DRY_RUN:-} ]]; then
    printf 'no module for %s, and it is not in the repositories; would build it from the AUR\n' "$name"
    return 0
  fi
  if aur_warning "$name"; then
    aur_install "$name"
    ok "$name is installed"
  else
    warn "skipped $name"
    return 1
  fi
}

# ─────────────────────────────────────────────────────────────────────────────────── modules ──
# In-progress modules, so a depends loop stops instead of recursing forever.
_MODULE_STACK=' '

# module_install NAME: install one module. With DEMIARCH_DRY_RUN=1 it only says what it would do.
# A name with no module is handed to plain_install.
module_install() {
  local name=$1 depth=${2:-0}
  local title repo aur depends services user_services multilib gpu32 links setup
  if [[ ! -f $DEMIARCH_PACKAGES_DIR/$name.conf ]]; then
    # A name typed by a person may be a plain package. A name pulled in by depends= is a module.
    (( depth == 0 )) || die "the module $name is listed as a dependency but does not exist"
    plain_install "$name"
    return
  fi
  [[ $_MODULE_STACK != *" $name "* ]] || die "the modules depend on each other in a loop, at $name"
  (( depth <= 8 )) || die "module dependencies of $name go more than 8 levels deep; stopping"
  title=$(module_get "$name" title) || { warn "there is no package module called '$name'"; return 1; }
  repo=$(module_repo_packages "$name")
  aur=$(module_get "$name" aur)
  depends=$(module_get "$name" depends)
  services=$(module_get "$name" services)
  user_services=$(module_get "$name" user_services)
  multilib=$(module_get "$name" multilib)
  gpu32=$(module_get "$name" gpu32)
  links=$(module_get "$name" links)
  setup=$(module_get "$name" setup)

  local old_stack=$_MODULE_STACK repo_rc=0
  _MODULE_STACK+="$name "
  local dep
  for dep in $depends; do module_install "$dep" $((depth + 1)); done
  _MODULE_STACK=$old_stack

  local -a need_repo need_aur link_list service_list user_service_list
  # DEMIARCH_SKIP_PACKAGES=1 (demiarch converge --skip-packages) leaves packages alone.
  if [[ -n ${DEMIARCH_SKIP_PACKAGES:-} ]]; then
    need_repo=() need_aur=()
  else
    read -ra need_repo < <(missing_list "$repo")
    read -ra need_aur  < <(missing_list "$aur")
  fi
  read -ra link_list <<< "$links"
  read -ra service_list <<< "$services"
  read -ra user_service_list <<< "$user_services"

  log "${title:-$name}"
  local configuring=0
  (( ${#service_list[@]} + ${#user_service_list[@]} + ${#link_list[@]} )) && configuring=1
  [[ -n $setup || $multilib == yes || $gpu32 == yes ]] && configuring=1

  if (( ${#need_repo[@]} + ${#need_aur[@]} == 0 )); then
    if (( ! configuring )); then ok "already installed"; return 0; fi
    ok "packages already installed"
  elif [[ -n ${DEMIARCH_DRY_RUN:-} ]]; then
    (( ${#need_repo[@]} )) && printf 'would install from the repositories: %s\n' "${need_repo[*]}"
    (( ${#need_aur[@]} ))  && printf 'would build from the AUR: %s\n' "${need_aur[*]}"
  else
    [[ $multilib == yes || $gpu32 == yes ]] && ensure_multilib
    repo_install "${need_repo[@]}" || repo_rc=$?
    if (( ${#need_aur[@]} )); then
      if aur_vetted "${need_aur[@]}"; then
        log "Building from the AUR (vetted, see packages/aur-vetted.list): ${need_aur[*]}"
        aur_vetted_install "${need_aur[@]}" || true
      elif aur_warning "${need_aur[@]}"; then
        local p; for p in "${need_aur[@]}"; do ( aur_install "$p" ) || warn "could not build $p"; done
      else
        warn "skipped the AUR packages: ${need_aur[*]}"
      fi
    fi
  fi
  # pacman -Syu leaves AUR packages alone; vetted ones are kept current here.
  if [[ -z ${DEMIARCH_SKIP_PACKAGES:-} && -n $aur ]]; then
    local -a aur_list; read -ra aur_list <<< "$aur"
    aur_vetted_upgrade "${aur_list[@]}" || true
  fi

  # Dry run still says what the services, links and setup would do.
  if [[ -n ${DEMIARCH_DRY_RUN:-} && ( $multilib == yes || $gpu32 == yes ) ]]; then
    ensure_multilib
  fi
  enable_services "${service_list[@]}"
  enable_user_services "${user_service_list[@]}"
  # DEMIARCH_SKIP_CONFIGS=1 (demiarch converge --skip-configs) leaves config files alone.
  if [[ -z ${DEMIARCH_SKIP_CONFIGS:-} ]]; then
    apply_links "${link_list[@]}"
    run_setup "$setup"
  fi
  # A failed pacman run must not pass as installed (#148). demiarch install --profile calls this
  # through "|| rc=1", which switches set -e off in here, so the result is checked afterwards:
  # every repository package of the module has to be installed now. Packages still missing get
  # up to two more pacman runs, for just those packages, before they count as not installed.
  if [[ -z ${DEMIARCH_DRY_RUN:-} && -z ${DEMIARCH_SKIP_PACKAGES:-} ]]; then
    local -a still_missing=()
    local attempt retry_rc
    read -ra still_missing < <(missing_list "$repo")
    for attempt in 1 2; do
      (( ${#still_missing[@]} )) || break
      log "${title:-$name}: trying again to install: ${still_missing[*]} (retry $attempt of 2)"
      pacman_clear_partial_downloads
      retry_rc=0
      repo_install "${still_missing[@]}" || retry_rc=$?
      repo_rc=$retry_rc
      still_missing=()
      read -ra still_missing < <(missing_list "$repo")
    done
    if (( ${#still_missing[@]} )); then
      local why=''
      (( repo_rc )) && why=" (pacman exited with $repo_rc)"
      warn "${title:-$name}: not installed: ${still_missing[*]}$why"
      return 1
    fi
  fi
  if [[ -z ${DEMIARCH_DRY_RUN:-} ]]; then ok "${title:-$name} is installed"; fi
}

# install_profile NAME: install every module a desktop profile lists, in order.
install_profile() {
  local name reason module rc=0 failed_modules=()
  name=$(desktop_profile_name "$1")
  reason=$(desktop_profile_ready "$name") || die "$reason"
  log "Desktop: $(desktop_profile_get "$name" title)"
  for module in $(desktop_wanted_modules "$name"); do
    if ! DEMIARCH_PROFILE=$name module_install "$module"; then
      rc=1
      failed_modules+=("$module")
    fi
  done
  # Report at the end, so the rest of the desktop is still installed, and fail (#148).
  if (( rc )); then
    warn "these parts of the desktop were not installed: ${failed_modules[*]}"
  fi
  return "$rc"
}

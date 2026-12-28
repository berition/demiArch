#!/usr/bin/env bash
# ──────────────────────────────────────────────────────────────────────────────────────────────
# demiArch bootstrap. On the official Arch ISO:
#
#   curl -fsSL https://raw.githubusercontent.com/berition/demiArch/main/install.sh | bash
#   curl -fsSL https://raw.githubusercontent.com/berition/demiArch/main/install.sh \
#     | bash -s -- --dry-run
#   curl -fsSL https://raw.githubusercontent.com/berition/demiArch/main/install.sh \
#     | bash -s -- --channel staging
#   curl -fsSL https://raw.githubusercontent.com/berition/demiArch/main/install.sh \
#     | bash -s -- --version v0.1.22
#   curl -fsSL https://raw.githubusercontent.com/berition/demiArch/main/install.sh \
#     | bash -s -- --choose
#
# This file is only a downloader. By default it fetches the pinned stable release of demiArch
# as a tarball, checks its SHA-256 against the value written below, unpacks it into a temporary
# directory and runs core/install.sh from it with the remaining options. With --channel or
# --version (or DEMIARCH_CHANNEL / DEMIARCH_VERSION), it downloads that branch or release tag
# instead and tells core/install.sh to configure the installed system to follow that channel.
#
# Like the real installer, it refuses to run anywhere but the Arch ISO, except for a dry run
# (--dry-run, -n or DEMIARCH_DRY_RUN=1), which prints the plan and changes nothing.
#
# Bootstrap options (all other options are passed on to core/install.sh):
#   --channel NAME   update channel to install and follow: main (default, pinned release) or
#                    staging (the staging branch; "stable" means main)
#   --version TAG    install a specific release tag (for example v0.1.22)
#   --choose         prompt for main, staging, or a specific release tag before downloading
#   -h, --help       show this help text and exit
#
# Environment variables:
#   DEMIARCH_CHANNEL   same as --channel
#   DEMIARCH_VERSION   same as --version
#
# Test-only overrides (never needed for a normal install):
#   DEMIARCH_REPO_URL        another repository base URL
#   DEMIARCH_TARBALL_URL     another tarball, for example file:///tmp/demiarch.tar.gz
#   DEMIARCH_TARBALL_SHA256  the SHA-256 that tarball must have
#   DEMIARCH_ALLOW_UNVERIFIED=1
#                            skip the SHA-256 check (only honoured for a dry run)
#   DEMIARCH_BOOTSTRAP_IN    input file for --choose instead of /dev/tty
# ──────────────────────────────────────────────────────────────────────────────────────────────

# Everything is inside main, which runs on the last line. With curl | bash, bash reads the
# script from the pipe as it goes, so this makes sure a cut-off download runs nothing.
main() {
  set -euo pipefail

  # integrity: begin
  # integrity_is_sha256 SUM: true when SUM is 64 hexadecimal digits.
  integrity_is_sha256() { [[ $1 =~ ^[0-9a-fA-F]{64}$ ]]; }

  # integrity_is_release_tag REF: true for a release tag such as v0.1.24.
  integrity_is_release_tag() { [[ $1 =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]]; }

  # integrity_unverified_allowed: true when unverified branch builds were opted in.
  integrity_unverified_allowed() { [[ ${DEMIARCH_ALLOW_UNVERIFIED:-} == 1 ]]; }

  # integrity_release_checksum_url REPO_URL TAG: where TAG's published checksum file is.
  integrity_release_checksum_url() {
    local repo=${1%/} tag=$2
    [[ $repo == /* ]] && repo=file://$repo
    printf '%s/releases/download/%s/Demiarch-%s.tar.gz.sha256\n' "$repo" "$tag" "${tag#v}"
  }

  # integrity_fetch_release_sha256 REPO_URL TAG: print the SHA-256 published with TAG.
  # Returns 1 when the file cannot be downloaded, 2 when it is not one valid sha256sum line.
  integrity_fetch_release_sha256() {
    local url text sum
    url=$(integrity_release_checksum_url "$1" "$2")
    text=$(curl -fsSL --proto '=https,file' --retry 3 --max-time 60 "$url" 2>/dev/null) || return 1
    sum=${text%%[[:space:]]*}
    integrity_is_sha256 "$sum" || return 2
    printf '%s\n' "${sum,,}"
  }

  # integrity_check_file FILE EXPECTED: 0 match, 1 mismatch, 2 EXPECTED is not a SHA-256.
  integrity_check_file() {
    local actual
    integrity_is_sha256 "$2" || return 2
    actual=$(sha256sum "$1" | cut -d' ' -f1)
    [[ ${2,,} == "$actual" ]]
  }
  # integrity: end

  local -r release_tag=v0.1.30
  local repository_url=${DEMIARCH_REPO_URL:-https://github.com/berition/demiArch}
  repository_url=${repository_url%/}
  # SHA-256 of the v0.1.30 GitHub tag archive (see RELEASING.md).
  local -r pinned_tarball_sha256=\
'448e02c43b42ce98caabe8e5e9b33f1f41b89570a6cbe05ceeee2a03aff0cd1c'

  say()  { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
  warn() { printf '\033[1;33mwarning:\033[0m %s\n' "$*" >&2; }
  die()  { printf '\033[1;31merror:\033[0m %s\n' "$*" >&2; exit 1; }

  usage() {
    cat <<EOF
demiArch bootstrap (pinned release: $release_tag)

Usage:
  install.sh [bootstrap options] [installer options]

Bootstrap options:
  --channel NAME   channel to install and follow: main (default, $release_tag)
                   or staging (the staging branch). "stable" means main.
  --version TAG    install a specific release tag (e.g. v0.1.22)
  --choose         prompt for channel or version before downloading
  -h, --help       show this help text and exit

Common installer options (passed on to core/install.sh):
  -n, --dry-run    print the install plan and change nothing (works outside the ISO)
  -p, --plain      plain text questions instead of full-screen pages
  -y, --yes        unattended install (requires preset DEMIARCH_* variables)

Environment variables:
  DEMIARCH_CHANNEL   same as --channel
  DEMIARCH_VERSION   same as --version

Examples:
  curl -fsSL https://raw.githubusercontent.com/berition/demiArch/main/install.sh | bash
  curl -fsSL https://raw.githubusercontent.com/berition/demiArch/main/install.sh \
    | bash -s -- --channel staging
  curl -fsSL https://raw.githubusercontent.com/berition/demiArch/main/install.sh \
    | bash -s -- --version v0.1.22 --dry-run
EOF
  }

  normalize_channel() {
    local name=${1,,}
    [[ $name == stable ]] && name=main
    [[ $name =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ ]] \
      || die "invalid channel '$1' (use main, staging, or a branch name)"
    printf '%s' "$name"
  }

  normalize_version() {
    local tag=$1
    if [[ $tag =~ ^[0-9]+\.[0-9] ]]; then tag=v$tag; fi
    [[ $tag =~ ^[A-Za-z0-9][A-Za-z0-9._/-]*$ && $tag != *..* ]] \
      || die "invalid version '$1' (expected a release tag like $release_tag)"
    printf '%s' "$tag"
  }

  # confirm_unverified LABEL: ask before installing a download that has no published
  # checksum (#444). Only asks when someone is at the terminal: the prompt goes to a
  # terminal on standard output or standard error, and the answer is read from
  # DEMIARCH_BOOTSTRAP_IN or /dev/tty, as --choose does. Default is No. Returns 0 only
  # for y or yes; anything else, end of input, or no terminal returns 1.
  confirm_unverified() {
    local label=$1 answer='' prompt_in=${DEMIARCH_BOOTSTRAP_IN:-/dev/tty}
    if [[ -z ${DEMIARCH_BOOTSTRAP_IN:-} ]]; then
      [[ -t 1 || -t 2 ]] || return 1
    fi
    { exec 3< "$prompt_in"; } 2>/dev/null || return 1
    warn "$label has no published checksum, so it can't be verified."
    printf 'Install it anyway? [y/N] ' >&2
    IFS= read -r -u 3 answer || answer=''
    exec 3<&-
    answer=${answer#"${answer%%[![:space:]]*}"}
    answer=${answer%"${answer##*[![:space:]]}"}
    case ${answer,,} in
      y|yes) return 0 ;;
    esac
    return 1
  }

  local dry_run=${DEMIARCH_DRY_RUN:-}
  [[ $dry_run == 0 ]] && dry_run=''
  local channel=${DEMIARCH_CHANNEL:-}
  local version=${DEMIARCH_VERSION:-}
  local choose=''
  # 1 when the channel or version was named before the installer starts (--channel,
  # --version, --choose, or DEMIARCH_CHANNEL / DEMIARCH_VERSION). The installer wizard then
  # does not ask for it again (#200).
  local choice_explicit=''
  [[ -n $channel || -n $version ]] && choice_explicit=1
  local -a forward_args=()

  while (( $# )); do
    case $1 in
      -n|--dry-run)
        dry_run=1
        forward_args+=("$1")
        ;;
      -h|--help)
        usage
        return 0
        ;;
      --channel)
        (( $# >= 2 )) && [[ -n $2 ]] || die "--channel needs a name (for example main or staging)"
        channel=$2
        choice_explicit=1
        shift
        ;;
      --channel=*)
        channel=${1#--channel=}
        [[ -n $channel ]] || die "--channel needs a name (for example main or staging)"
        choice_explicit=1
        ;;
      --version)
        (( $# >= 2 )) && [[ -n $2 ]] || die "--version needs a release tag (for example $release_tag)"
        version=$2
        choice_explicit=1
        shift
        ;;
      --version=*)
        version=${1#--version=}
        [[ -n $version ]] || die "--version needs a release tag (for example $release_tag)"
        choice_explicit=1
        ;;
      --allow-unverified)
        export DEMIARCH_ALLOW_UNVERIFIED=1
        ;;
      --choose)
        choose=1
        ;;
      --)
        shift
        forward_args+=("$@")
        break
        ;;
      *)
        forward_args+=("$1")
        ;;
    esac
    shift
  done

  # Same guard as core/install.sh: a real install wipes disks, so only the ISO may start one.
  if [[ ! -d /run/archiso ]]; then
    [[ -n $dry_run ]] \
      || die "this only runs from the Arch ISO. This is an installed system, so nothing was \
touched. (A dry run works anywhere: add --dry-run.)"
    warn "dry run outside the Arch ISO: a real install would refuse to start here"
  fi

  if [[ -n $choose ]]; then
    choice_explicit=1
    local prompt_in=${DEMIARCH_BOOTSTRAP_IN:-/dev/tty}
    { exec 3< "$prompt_in"; } 2>/dev/null \
      || die "--choose needs a terminal; pass --channel or --version instead"
    printf 'Choose what to install:\n' >&2
    printf '  1) main     - latest stable release (%s, default)\n' "$release_tag" >&2
    printf '  2) staging  - staging branch (testing)\n' >&2
    printf '  3) version  - a specific release tag (e.g. %s)\n' "$release_tag" >&2
    printf 'Choice [1]: ' >&2
    local choice=''
    IFS= read -r -u 3 choice || choice=''
    case ${choice,,} in
      ''|1|main|stable)
        channel=main
        version=''
        ;;
      2|staging)
        channel=staging
        version=''
        ;;
      3|version)
        printf 'Release tag (e.g. %s): ' "$release_tag" >&2
        IFS= read -r -u 3 version || version=''
        [[ -n $version ]] || { exec 3<&-; die "no release tag entered"; }
        channel=${channel:-main}
        ;;
      v[0-9]*|[0-9]*)
        version=$choice
        channel=${channel:-main}
        ;;
      *)
        channel=$choice
        version=''
        ;;
    esac
    exec 3<&-
  fi

  if [[ -n $channel ]]; then
    channel=$(normalize_channel "$channel")
  else
    channel=main
  fi
  if [[ -n $version ]]; then
    version=$(normalize_version "$version")
  fi

  local tarball_url expected_sha256=${DEMIARCH_TARBALL_SHA256:-}
  local target_label is_pinned_release=''
  if [[ -n ${DEMIARCH_TARBALL_URL:-} ]]; then
    tarball_url=$DEMIARCH_TARBALL_URL
    target_label=${version:-$channel}
  elif [[ -n $version ]]; then
    tarball_url=$repository_url/archive/refs/tags/$version.tar.gz
    target_label="$version (channel $channel)"
    [[ $version == "$release_tag" ]] && is_pinned_release=1
  elif [[ $channel == main ]]; then
    tarball_url=$repository_url/archive/refs/tags/$release_tag.tar.gz
    target_label="$release_tag (channel main)"
    is_pinned_release=1
  else
    tarball_url=$repository_url/archive/refs/heads/$channel.tar.gz
    target_label="$channel branch (channel $channel)"
  fi


  local tool
  for tool in curl tar sha256sum mktemp; do
    command -v "$tool" >/dev/null || die "$tool is missing"
  done

  local work_directory
  work_directory=$(mktemp -d "${TMPDIR:-/tmp}/demiarch-bootstrap.XXXXXX")
  # shellcheck disable=SC2064  # expand now: the local variable is gone when the trap runs
  trap "rm -rf '$work_directory'" EXIT
  local tarball_path=$work_directory/demiarch.tar.gz
  local source_directory=$work_directory/demiarch

  say "Downloading demiArch $target_label from $tarball_url"
  curl -fsSL --proto '=https,file' --retry 3 -o "$tarball_path" "$tarball_url" \
    || die "could not download $tarball_url"

  # Which SHA-256 this download must have (#381). An explicit DEMIARCH_TARBALL_SHA256 wins;
  # the pinned release uses the pin above; any other release tag uses the checksum file
  # published with that release. A branch has no published checksum.
  local actual_sha256 release_being_fetched='' checksum_source='' fetch_rc=0
  if [[ -n $expected_sha256 ]] && ! integrity_is_sha256 "$expected_sha256"; then
    die "DEMIARCH_TARBALL_SHA256 is not a SHA-256 (64 hexadecimal digits). Nothing was changed."
  fi
  if [[ -n $expected_sha256 ]]; then
    checksum_source='the SHA-256 given in DEMIARCH_TARBALL_SHA256'
  elif [[ -n ${DEMIARCH_TARBALL_URL:-} ]]; then
    checksum_source=''
  elif [[ -n $is_pinned_release ]]; then
    expected_sha256=$pinned_tarball_sha256
    checksum_source="the checksum pinned for $release_tag"
  else
    if [[ -n $version ]]; then
      release_being_fetched=$version
    fi
    if [[ -n $release_being_fetched ]] && integrity_is_release_tag "$release_being_fetched"; then
      expected_sha256=$(integrity_fetch_release_sha256 "$repository_url" "$release_being_fetched") \
        || fetch_rc=$?
      if (( fetch_rc == 1 )); then
        die "could not download the checksum published with $release_being_fetched ($(
          integrity_release_checksum_url "$repository_url" "$release_being_fetched")). \
Nothing was changed."
      elif (( fetch_rc == 2 )); then
        die "the checksum published with $release_being_fetched is not a valid SHA-256. \
Nothing was changed."
      fi
      checksum_source="the checksum published with $release_being_fetched"
    fi
  fi

  actual_sha256=$(sha256sum "$tarball_path" | cut -d' ' -f1)
  if [[ -n $expected_sha256 ]]; then
    local check_rc=0
    integrity_check_file "$tarball_path" "$expected_sha256" || check_rc=$?
    (( check_rc != 2 )) || die "the expected checksum for $target_label is not a valid SHA-256. \
Nothing was changed."
    (( check_rc == 0 )) \
      || die "checksum mismatch for $tarball_url: expected $expected_sha256, got \
$actual_sha256. Nothing was changed."
    say "Checksum verified ($actual_sha256, $checksum_source)"
  elif [[ -n ${DEMIARCH_TARBALL_URL:-} && -z $dry_run ]]; then
    die "no SHA-256 is pinned for this download, so it can't be verified. Nothing was changed."
  elif integrity_unverified_allowed; then
    warn "checksum not verified (unverified download allowed on purpose); sha256 is $actual_sha256"
  elif [[ -n ${DEMIARCH_TARBALL_URL:-} ]]; then
    die "no SHA-256 is pinned for this download, so it can't be verified. Nothing was changed."
  elif confirm_unverified "$target_label"; then
    warn "checksum not verified (unverified download confirmed); sha256 is $actual_sha256"
  else
    die "$target_label has no published checksum, so it can't be verified. To install it \
anyway, opt in with --allow-unverified or DEMIARCH_ALLOW_UNVERIFIED=1. Nothing was changed."
  fi

  mkdir -p "$source_directory"
  tar -xzf "$tarball_path" -C "$source_directory" --strip-components=1 \
    || die "could not unpack $tarball_url"
  [[ -r $source_directory/core/install.sh ]] \
    || die "the download does not contain core/install.sh"

  # Tell core/install.sh which update channel the installed system should follow, and which
  # release tag it came from when installing a tagged release.
  export DEMIARCH_CHANNEL=$channel
  if [[ -n $choice_explicit ]]; then
    export DEMIARCH_CHANNEL_CHOSEN=1
  else
    unset DEMIARCH_CHANNEL_CHOSEN
  fi
  if [[ -z ${DEMIARCH_TARBALL_URL:-} ]]; then
    if [[ -n $version ]]; then
      export DEMIARCH_RELEASE=$version
    elif [[ $channel == main ]]; then
      export DEMIARCH_RELEASE=$release_tag
    else
      unset DEMIARCH_RELEASE
    fi
  fi

  # With curl | bash, standard input is the pipe that carried this script. Give the installer
  # the terminal instead, so nothing it runs reads from the empty pipe.
  local exit_code=0
  say "Starting the demiArch installer"
  if { : < /dev/tty; } 2>/dev/null; then
    bash "$source_directory/core/install.sh" "${forward_args[@]}" < /dev/tty || exit_code=$?
  else
    bash "$source_directory/core/install.sh" "${forward_args[@]}" < /dev/null || exit_code=$?
  fi
  return "$exit_code"
}

main "$@"

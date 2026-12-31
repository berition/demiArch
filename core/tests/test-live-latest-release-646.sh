#!/usr/bin/env bash
# shellcheck disable=SC1090,SC2034,SC2329,SC2030,SC2031
# The live stick installs the newest release by default (#646). Offline: curl is a stand-in
# for a fake GitHub releases API.
#   core/tests/test-live-latest-release-646.sh
set -euo pipefail
unset DEMIARCH_ALLOW_UNVERIFIED DEMIARCH_CHANNEL DEMIARCH_VERSION DEMIARCH_PLAIN \
  DEMIARCH_TUI_IN DEMIARCH_TUI_OUT DEMIARCH_LIVE_LATEST_URL DEMIARCH_LIVE_REPO_URL

tests_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$(cd "$tests_dir/../.." && pwd)
live=$repo/iso/overlay/airootfs/usr/local/bin/demiarch-live
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
passed=0 failed=0
check() {
  local name=$1; shift
  if "$@"; then echo "ok   $name"; passed=$((passed + 1))
  else
    echo "FAIL $name"; failed=$((failed + 1))
    sed 's/^/     /' "$work/out.txt" "$work/live.log" 2>/dev/null || true
  fi
}
mkdir -p "$work/bin"
export FAKE=$work

# Fake GitHub: the API and release assets, recorded by URL.
cat > "$work/bin/curl" <<'MOCK'
#!/usr/bin/env bash
dest='' url=''
while (( $# )); do
  case $1 in
    -o) dest=$2; shift 2 ;;
    --proto|--proto-redir|--connect-timeout|--max-time) shift 2 ;;
    http*|file:*) url=$1; shift ;;
    *) shift ;;
  esac
done
printf '%s\n' "$url" >> "$FAKE/requests"
if [[ -f $FAKE/offline ]]; then echo 'curl: offline' >&2; exit 7; fi
case $url in
  https://api.github.com/repos/berition/demiArch/releases/latest) file=$FAKE/latest.json ;;
  https://api.github.com/repos/berition/demiArch/releases?per_page=15) file=$FAKE/releases.json ;;
  https://github.com/berition/demiArch/releases/download/*)
    file=$FAKE/downloads/${url#https://github.com/berition/demiArch/releases/download/} ;;
  *) echo "unexpected URL: $url" >&2; exit 7 ;;
esac
if [[ -f $FAKE/interrupt && $url == */install.sh ]]; then
  [[ -z $dest ]] || printf '#!/bin/bash\n' > "$dest"
  exit 18
fi
[[ -f $file ]] || { echo "curl: (22) returned error: 404" >&2; exit 22; }
if [[ -n $dest ]]; then cp "$file" "$dest"; else cat "$file"; fi
MOCK
chmod +x "$work/bin/curl"

cat > "$work/bin/mktemp" <<'MOCK'
#!/usr/bin/env bash
f=$("$REAL_MKTEMP" "$@") || exit $?
case $f in
  /tmp/demiarch-install.*)
    stat -c '%d %i %a' -- "$f" > "$FAKE/original"
    printf '%s\n' "$f" > "$FAKE/original-path"
    # Hold the original inode so the filesystem cannot reuse its number.
    rm -f "$FAKE/original-link"
    ln -- "$f" "$FAKE/original-link"
    ;;
esac
printf '%s\n' "$f"
MOCK
chmod +x "$work/bin/mktemp"
REAL_MKTEMP=$(command -v mktemp); export REAL_MKTEMP

installer() { # file name tag
  mkdir -p "$(dirname "$1")"
  cat > "$1" <<EOF
#!/usr/bin/env bash
main() {
  local -r release_tag=$3
  echo "$2:$3:\$*" >> "$work/ran"
  stat -L -c '%d %i %a' -- "\$0" > "$work/used-file"
  echo "All done. Remove the USB stick, then type  reboot" >> "$work/install.log"
}
flags() {
  case \${1:-} in
      --channel) ;;
      --version) ;;
  esac
}
main "\$@"
EOF
}
checksum() { ( cd "$work/downloads/$1" && sha256sum install.sh > install.sh.sha256 ); }

reset() {
  rm -rf "$work/downloads" "$work/bundled" "$work/offline" "$work/interrupt" \
    "$work/original" "$work/original-path" "$work/original-link" "$work/used-file"
  installer "$work/bundled/install.sh" bundled v0.1.4
  ( cd "$work/bundled" && sha256sum install.sh > install.sh.sha256 )
  installer "$work/downloads/v0.1.6/install.sh" newest v0.1.6
  checksum v0.1.6
  installer "$work/downloads/v0.1.5/install.sh" older v0.1.5
  checksum v0.1.5
  printf '{\n  "tag_name": "v0.1.6",\n  "draft": false,\n  "prerelease": false\n}\n' > "$work/latest.json"
  printf '[{"tag_name":"iso-latest"},{"tag_name":"v0.1.6"},{"tag_name":"v0.1.5"}]\n' > "$work/releases.json"
}

run() {
  local answers=$1; shift
  rm -f "$work/ran" "$work/install.log" "$work/original" "$work/original-path" "$work/original-link" "$work/used-file"
  : > "$work/requests"; : > "$work/live.log"
  status=0
  (
    umask 022
    export PATH=$work/bin:$PATH
    export DEMIARCH_LIVE_LOG=$work/live.log DEMIARCH_INSTALL_LOG=$work/install.log
    export DEMIARCH_LIVE_LIB=$repo/core/lib DEMIARCH_LIVE_BUNDLED_DIR=$work/bundled
    source "$live"
    live_connect() { return 0; }
    live_get_ready() { return 0; }
    live_exit_menu() { return 1; }
    printf '%b' "$answers" | live_main --plain "$@"
  ) > "$work/out.txt" 2>&1 || status=$?
}

original_removed() {
  [[ -s $work/original-path ]] && [[ ! -e $(cat "$work/original-path") ]]
}
private_file() {
  local dev inode mode
  [[ -s $work/original && -s $work/used-file ]] || return 1
  read -r dev inode mode < "$work/original"
  [[ $mode == 600 && $(cat "$work/used-file") == "$dev $inode 600" ]] && original_removed
}

newest() {
  (( status == 0 )) && [[ $(cat "$work/ran" 2>/dev/null) == 'newest:v0.1.6:' ]] \
    && ! grep -q 'using the installer on this stick' "$work/out.txt"
}
fallback() { # expected reason
  (( status == 0 )) && [[ $(cat "$work/ran" 2>/dev/null) == 'bundled:v0.1.4:' ]] \
    && [[ $(grep -c 'using the installer on this stick' "$work/out.txt") == 1 ]] \
    && grep -qF -- "$1" "$work/out.txt" && private_file
}

default_latest() {
  reset; run '1\n'
  newest \
    && grep -qx 'https://api.github.com/repos/berition/demiArch/releases/latest' "$work/requests" \
    && grep -qx 'https://github.com/berition/demiArch/releases/download/v0.1.6/install.sh' "$work/requests" \
    && grep -qx 'https://github.com/berition/demiArch/releases/download/v0.1.6/install.sh.sha256' "$work/requests" \
    && ! grep -q 'v0.1.5' "$work/requests"
}
stable_latest() {
  reset; run '' --channel stable
  (( status == 0 )) && [[ $(cat "$work/ran") == 'newest:v0.1.6:--channel main' ]]
}
passes_options() {
  reset; run '1\n' -- --dry-run --plain
  (( status == 0 )) && [[ $(cat "$work/ran") == 'newest:v0.1.6:--dry-run --plain' ]]
}
bad_hash() {
  reset; printf '# changed\n' >> "$work/downloads/v0.1.6/install.sh"; run '1\n'
  fallback 'does not match its checksum'
}
invalid_hash() {
  reset; printf 'not a checksum\n' > "$work/downloads/v0.1.6/install.sh.sha256"; run '1\n'
  fallback 'checksum for v0.1.6 is not valid'
}
missing_hash() {
  reset; rm "$work/downloads/v0.1.6/install.sh.sha256"; run '1\n'
  fallback 'has no available install.sh.sha256'
}
missing_installer() {
  reset; rm "$work/downloads/v0.1.6/install.sh"; run '1\n'
  fallback 'has no available install.sh'
}
offline() {
  reset; touch "$work/offline"; run '1\n'
  fallback "Couldn't look up the newest release"
}
interrupted() {
  reset; touch "$work/interrupt"; run '1\n'
  fallback "Couldn't download the installer for v0.1.6"
}
invalid_release() {
  reset; printf '{"tag_name":"v0.1.6/../../x"}\n' > "$work/latest.json"; run '1\n'
  fallback 'GitHub did not return a newest release' && ! grep -q '/releases/download/' "$work/requests"
}
wrong_version() {
  reset; installer "$work/downloads/v0.1.6/install.sh" newest v0.1.5; checksum v0.1.6; run '1\n'
  fallback 'is not the installer for that release'
}
bad_bundle() {
  reset; touch "$work/offline"; printf '# changed\n' >> "$work/bundled/install.sh"; run '1\n\n'
  [[ ! -e $work/ran ]] && grep -q "The installer on this stick can't be used" "$work/out.txt" \
    && original_removed
}
chosen_menu() {
  reset
  # Welcome: 3 = Advanced: choose a version. Versions: Stable, Staging, v0.1.6, v0.1.5.
  run '3\n4\n'
  (( status == 0 )) && [[ $(cat "$work/ran") == 'bundled:v0.1.4:--version v0.1.5' ]] \
    && ! grep -q '/releases/latest' "$work/requests"
}
chosen_typed() {
  reset; run '3\n5\nv0.1.3\n'
  (( status == 0 )) && [[ $(cat "$work/ran") == 'bundled:v0.1.4:--version v0.1.3' ]] \
    && ! grep -q '/releases/latest' "$work/requests"
}
chosen_flag() {
  reset; touch "$work/offline"; run '' --version v0.1.3
  (( status == 0 )) && private_file && [[ $(cat "$work/ran") == 'bundled:v0.1.4:--version v0.1.3' ]] \
    && [[ ! -s $work/requests ]] && ! grep -q 'using the installer on this stick' "$work/out.txt"
}
chosen_forwarded() {
  reset; run '1\n' -- --version v0.1.3
  (( status == 0 )) && [[ $(cat "$work/ran") == 'bundled:v0.1.4:--version v0.1.3' ]] \
    && [[ ! -s $work/requests ]]
}
fullscreen_fallback() {
  reset; printf '# changed\n' >> "$work/downloads/v0.1.6/install.sh"
  rm -f "$work/ran"; : > "$work/live.log"; printf '\n' > "$work/keys"; : > "$work/screens"
  status=0
  (
    export PATH=$work/bin:$PATH DEMIARCH_LIVE_LOG=$work/live.log DEMIARCH_INSTALL_LOG=$work/install.log
    export DEMIARCH_LIVE_LIB=$repo/core/lib DEMIARCH_LIVE_BUNDLED_DIR=$work/bundled
    umask 022
    export DEMIARCH_TUI_IN=$work/keys DEMIARCH_TUI_OUT=$work/screens
    export DEMIARCH_TUI_ROWS=30 DEMIARCH_TUI_COLS=100
    source "$live"
    live_connect() { return 0; }
    live_get_ready() { return 0; }
    live_session
  ) > "$work/out.txt" 2>&1 || status=$?
  (( status == 0 )) && [[ $(cat "$work/ran") == 'bundled:v0.1.4:' ]] \
    && grep -qF 'does not match its checksum' "$work/screens" && private_file
}

check "default downloads the newest release and checks its checksum" default_latest
check "Stable (main) uses the newest release" stable_latest
check "installer options reach the downloaded installer" passes_options
check "a bad hash falls back to the bundled installer" bad_hash
check "an invalid checksum falls back" invalid_hash
check "a missing checksum falls back" missing_hash
check "a missing installer falls back" missing_installer
check "offline falls back" offline
check "an interrupted download falls back" interrupted
check "an invalid release tag falls back" invalid_release
check "an installer for a different release falls back" wrong_version
check "a changed bundled installer is still refused on fallback" bad_bundle
check "Advanced: choose a version installs the selected older release" chosen_menu
check "a typed version installs that version" chosen_typed
check "--version keeps the chosen version without looking up the newest" chosen_flag
check "a version passed to the installer is kept" chosen_forwarded
check "full-screen pages show why the bundled installer is used" fullscreen_fallback

echo "Passed: $passed, Failed: $failed"
(( failed == 0 ))

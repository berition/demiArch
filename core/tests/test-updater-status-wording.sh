#!/usr/bin/env bash
# Updater status wording: the bar's release count uses the installed toolbox VERSION, and
# shellcheck disable=SC2016,SC2034  # the checks are eval strings, expanded when they run
# "demiarch update" names the channel (main or staging) and says "up to date" when the
# installed and latest versions are equal. Also: every tool in "demiarch help" has a
# description. Mocked releases and a local git remote; no network, no root.
#
#   core/tests/test-updater-status-wording.sh
set -uo pipefail

tests_directory=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$(cd "$tests_directory/.." && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

passed=0 failed=0
pass_() { echo "ok   $1"; passed=$(( passed + 1 )); }
fail_() { echo "FAIL $1"; failed=$(( failed + 1 )); }
check() { if eval "$2"; then pass_ "$1"; else fail_ "$1"; fi; }

# ── the bar's update counter ──
bin=$work/bin mock=$work/mock tb=$work/tb
mkdir -p "$bin" "$mock" "$tb/packages" "$work/cache"
printf '#!/bin/sh\nexit 2\n' > "$bin/checkupdates"
printf '#!/bin/sh\nexit 1\n' > "$bin/pacman"
printf '#!/bin/sh\nexit 0\n' > "$bin/pkill"
# vercmp through sort -V, as pacman orders dotted versions.
cat > "$bin/vercmp" <<'MOCK'
#!/bin/sh
[ "$1" = "$2" ] && { echo 0; exit 0; }
first=$(printf '%s\n%s\n' "$1" "$2" | sort -V | head -n1)
[ "$first" = "$1" ] && echo -1 || echo 1
MOCK
cat > "$bin/curl" <<'MOCK'
#!/bin/sh
case "$*" in
  *api.github.com/repos/berition/demiArch/releases*) cat "$MOCK/releases" || exit 22 ;;
  *) exit 22 ;;
esac
MOCK
chmod +x "$bin"/*
printf '[{"tag_name":"v0.1.31"},{"tag_name":"v0.1.30"},{"tag_name":"v0.1.29"},{"tag_name":"v0.1.28"},{"tag_name":"v0.1.27"},{"tag_name":"v0.1.26"},{"tag_name":"v0.1.25"},{"tag_name":"iso-latest"}]\n' > "$mock/releases"
export MOCK=$mock
cache=$work/cache/demiarch/updates.cache
state=$work/state.conf

# bar_case TOOLBOX_VERSION STATE_VERSION
bar_case() {
  rm -rf "$work/cache"; mkdir -p "$work/cache"
  if [[ -n $1 ]]; then printf '%s\n' "$1" > "$tb/VERSION"; else rm -f "$tb/VERSION"; fi
  printf 'DEMIARCH_VERSION="%s"\nDEMIARCH_CHANNEL="staging"\n' "$2" > "$state"
  env PATH="$bin:$PATH" XDG_CACHE_HOME="$work/cache" DEMIARCH_TOOLBOX_DIR="$tb" DEMIARCH_STATE_FILE="$state" \
    bash "$repo/desktops/shared/waybar/updates.sh" refresh
}
tip() {
  env PATH="$bin:$PATH" XDG_CACHE_HOME="$work/cache" DEMIARCH_TOOLBOX_DIR="$tb" DEMIARCH_STATE_FILE="$state" \
    bash "$repo/desktops/shared/waybar/updates.sh" show | jq -r .tooltip
}
icon=$(printf '\xf3\xb0\x9a\xb0')
badge() {
  env PATH="$bin:$PATH" XDG_CACHE_HOME="$work/cache" DEMIARCH_TOOLBOX_DIR="$tb" DEMIARCH_STATE_FILE="$state" \
    bash "$repo/desktops/shared/waybar/updates.sh" show | jq -r .text
}

bar_case 0.1.31 0.1.31
check "bar, equal: installed 0.1.31 and latest v0.1.31 is up to date" \
  'grep -q "^release_state=current$" "$cache" && [[ $(tip) == "demiArch is up to date with the latest release (v0.1.31)"* && $(badge) == "$icon" ]]'
bar_case 0.1.31 0.1.25
check "bar, equal: a stale state version (0.1.25) does not make installed 0.1.31 look 6 releases behind" \
  'grep -q "^release=0$" "$cache" && grep -q "^release_state=current$" "$cache" && [[ $(tip) != *"releases behind"* ]]'
bar_case 0.1.28 0.1.28
check "bar, older: installed 0.1.28 is 3 releases behind v0.1.31" \
  'grep -q "^release=3$" "$cache" && [[ $(tip) == "demiArch releases behind: 3 (latest v0.1.31)"* ]]'
bar_case 0.1.28 0.1.31
check "bar, older: the toolbox VERSION (0.1.28) wins over a newer state version" \
  'grep -q "^release=3$" "$cache"'
bar_case 0.1.32 0.1.32
check "bar, newer: installed 0.1.32 is not behind latest v0.1.31" \
  'grep -q "^release=0$" "$cache" && grep -q "^release_state=current$" "$cache" && [[ $(badge) == "$icon" ]]'
bar_case '' 0.1.28
check "bar: without a toolbox VERSION, the state version is still used (0.1.28, 3 behind)" \
  'grep -q "^release=3$" "$cache"'

# Stale cache from before an update: cache says 1 behind v0.1.31, toolbox VERSION is now 0.1.31.
now=$(date +%s)
printf 'checked=%s\nttl=2400\nrelease=1\nrelease_state=behind\nrelease_tag=v0.1.31\npacman=0\naur=0\n' "$now" > "$cache"
printf '0.1.31\n' > "$tb/VERSION"
check "bar, stale cache: installed 0.1.31 is not shown behind cached latest v0.1.31" \
  'out=$(env DEMIARCH_UPDATES_CACHE_ONLY=1 PATH="$bin:$PATH" XDG_CACHE_HOME="$work/cache" DEMIARCH_TOOLBOX_DIR="$tb" DEMIARCH_STATE_FILE="$state" bash "$repo/desktops/shared/waybar/updates.sh" show); [[ $(jq -r .text <<<"$out") == "$icon" && $(jq -r .class <<<"$out") == idle && $(jq -r .tooltip <<<"$out") == "demiArch is up to date with the latest release (v0.1.31)"* ]]'

# ── demiarch update --dry-run ──
# shellcheck source=core/lib/common.sh
source "$repo/lib/common.sh"
# shellcheck source=core/lib/state.sh
source "$repo/lib/state.sh"
# common.sh defines its own check; keep this test's.
check() { if eval "$2"; then pass_ "$1"; else fail_ "$1"; fi; }
stubs=$work/stubs
mkdir -p "$stubs"
printf '#!/usr/bin/env bash\nexit 0\n' > "$stubs/pacman"
printf '#!/usr/bin/env bash\nexit 0\n' > "$stubs/systemctl"
cat > "$stubs/curl" <<'MOCK'
#!/usr/bin/env bash
if [[ $* == *releases/latest* ]]; then printf '{"tag_name": "v9.9.9", "prerelease": false}\n'; exit 0; fi
exec /usr/bin/curl "$@"
MOCK
cat > "$stubs/sudo" <<'MOCK'
#!/usr/bin/env bash
[[ $1 == -n ]] && shift
exec "$@"
MOCK
chmod +x "$stubs"/*
remote=$work/remote
mkdir -p "$remote"
cp -a "$repo" "$remote/core"
echo 9.9.9 > "$remote/core/VERSION"
git -C "$remote" init -q -b main
git -C "$remote" -c user.name=t -c user.email=t@t add -A
git -C "$remote" -c user.name=t -c user.email=t@t commit -qm "release 9.9.9"
git -C "$remote" -c user.name=t -c user.email=t@t tag -a v9.9.9 -m v9.9.9
git -C "$remote" archive --prefix=demiarch-test/ -o "$work/remote.tar.gz" HEAD

fake_machine() { # VERSION CHANNEL
  FAKE=$work/machine.$RANDOM$RANDOM
  mkdir -p "$FAKE/root" "$FAKE/home"
  TOOLBOX=$FAKE/lib/demiarch
  toolbox_copy "$repo" "$TOOLBOX"
  printf '%s\n' "$1" > "$TOOLBOX/VERSION"
  DEMIARCH_STATE_FILE=$FAKE/root/etc/demiarch/state.conf state_set \
    DEMIARCH_PROFILE=standard DEMIARCH_USER=tester DEMIARCH_REPO_URL="$remote" DEMIARCH_REF=main \
    DEMIARCH_CHANNEL="$2" DEMIARCH_VERSION="$1"
}
dry_run() {
  env PATH="$stubs:$PATH" HOME="$FAKE/home" \
    DEMIARCH_RELEASES_API=https://api.github.com/repos/test/test/releases/latest \
    DEMIARCH_REPO_URL="$remote" DEMIARCH_UPDATE_TARBALL_URL="file://$work/remote.tar.gz" \
    DEMIARCH_DESTDIR="$FAKE/root" DEMIARCH_TOOLBOX_DIR="$TOOLBOX" DEMIARCH_NO_SUDO=1 \
    DEMIARCH_VIRT=none NO_COLOR=1 \
    "$TOOLBOX/bin/demiarch" update --dry-run --no-pacman --no-converge > "$FAKE/out" 2>&1 < /dev/null
}

fake_machine 9.9.9 main; dry_run
check "dry-run, equal: the main channel is named main, not stable" 'grep -q "^  Channel: main$" "$FAKE/out" && ! grep -q "Channel: stable" "$FAKE/out" || { cat "$FAKE/out"; false; }'
check "dry-run, equal: installed 9.9.9 and latest 9.9.9 says up to date" 'grep -q "^  Version: 9\.9\.9 (up to date)$" "$FAKE/out" && ! grep -q "9\.9\.9 > 9\.9\.9" "$FAKE/out" || { cat "$FAKE/out"; false; }'
fake_machine 9.9.8 main; dry_run
check "dry-run, older: installed 9.9.8 shows 9.9.8 > 9.9.9" 'grep -q "^  Channel: main$" "$FAKE/out" && grep -q "^  Version: 9\.9\.8 > 9\.9\.9$" "$FAKE/out" || { cat "$FAKE/out"; false; }'
fake_machine 9.9.10 main; dry_run
check "dry-run, newer: installed 9.9.10 says it is newer than 9.9.9" 'grep -q "^  Version: 9\.9\.10 (newer than 9\.9\.9)$" "$FAKE/out" || { cat "$FAKE/out"; false; }'
fake_machine 9.9.9 staging; dry_run
check "dry-run: the staging channel is still named staging and shows drift" 'grep -q "^  Channel: staging$" "$FAKE/out" && grep -q "^  Drift: " "$FAKE/out" || { cat "$FAKE/out"; false; }'

# ── demiarch help ──
fake_machine 9.9.9 main
env PATH="$stubs:$PATH" HOME="$FAKE/home" DEMIARCH_DESTDIR="$FAKE/root" DEMIARCH_TOOLBOX_DIR="$TOOLBOX" NO_COLOR=1 \
  "$TOOLBOX/bin/demiarch" help > "$work/help" 2>&1
check "help: lists demiarch-rescue-shell with a description" \
  'grep -Eq "^  demiarch demiarch-rescue-shell +[^ ]" "$work/help" || { cat "$work/help"; false; }'
check "help: every listed entry has a description" \
  'missing=$(awk "/^  demiarch / { if (NF < 3) print }" "$work/help"); [[ -z $missing ]] || { echo "$missing"; cat "$work/help"; false; }'

printf '\n%d passed, %d failed\n' "$passed" "$failed"
(( failed == 0 ))

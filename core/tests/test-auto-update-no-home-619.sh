#!/usr/bin/env bash
# Regression test for #619: the automatic update service runs as root without HOME (and
# without SUDO_USER), and the rebuild it starts stopped with "HOME: unbound variable" when
# core/lib/packages.sh was loaded. core/lib/common.sh, which every tool loads first, now gives
# a process without HOME the home folder of the account running it.
#
# The root path runs as fake root (unshare -r). The account database is stubbed (getent) and
# runuser only records what it was asked to run, so nothing is rebuilt, updated or installed,
# and the real account's home is never resolved or touched. The rebuild itself is not run:
# only the steps of it that run desktop scripts are called, with runuser stubbed.
set -uo pipefail

here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/.." && pwd)

passed=0 failed=0
ok()  { printf '  OK    %s\n' "$1"; passed=$((passed + 1)); }
bad() { printf '  FAIL  %s\n' "$1"; failed=$((failed + 1)); }
check() { local name=$1; shift; if "$@"; then ok "$name"; else bad "$name"; fi; }

if ! unshare -r true 2>/dev/null; then
  echo "  SKIP  unshare -r is not available, so the root path cannot be run here"
  exit 0
fi

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

tb=$work/toolbox
root=$work/root
roothome=$work/roothome
userhome=$work/userhome
stubs=$work/stubs
mkdir -p "$tb" "$root/etc/demiarch" "$root/run" "$roothome" "$userhome/.config/hypr" "$stubs"
cp -a "$repo/." "$tb/"
chmod -R u+w "$tb"

export work
# The account database: root lives in the fake root home, the desktop account in the fake
# user home. Nothing here names the real home.
cat > "$stubs/getent" <<'STUB'
#!/usr/bin/env bash
[[ $1 == passwd ]] || exit 2
if [[ -n ${2:-} ]]; then awk -F: -v k="$2" '$1 == k || $3 == k' "$work/passwd"; else cat "$work/passwd"; fi
STUB
# runuser records its arguments and runs nothing.
cat > "$stubs/runuser" <<'STUB'
#!/usr/bin/env bash
printf '%s\n' "$*" >> "$work/runuser.log"
exit 0
STUB
cat > "$stubs/systemd-detect-virt" <<'STUB'
#!/usr/bin/env bash
exit 1
STUB
chmod +x "$stubs"/*
printf 'root:x:0:0::%s:/bin/bash\n' "$roothome" > "$work/passwd"
printf 'deskuser:x:4242:4242::%s:/bin/bash\n' "$userhome" >> "$work/passwd"
printf 'DEMIARCH_PROFILE=floating\nDEMIARCH_USER=deskuser\n' > "$root/etc/demiarch/state.conf"
printf '#!/usr/bin/env bash\nexit 0\n' > "$userhome/.config/hypr/wallpaper.sh"
chmod +x "$userhome/.config/hypr/wallpaper.sh"

# rootpath CMD...: CMD as the automatic update service starts it: as root, without HOME,
# SUDO_USER, USER, LOGNAME or the XDG folders.
rootpath() {
  unshare -r env -u HOME -u SUDO_USER -u USER -u LOGNAME \
    -u XDG_CACHE_HOME -u XDG_CONFIG_HOME -u XDG_STATE_HOME -u XDG_DATA_HOME -u XDG_RUNTIME_DIR \
    PATH="$stubs:$PATH" DEMIARCH_DESTDIR="$root" DEMIARCH_TOOLBOX_DIR="$tb" DEMIARCH_NO_SUDO=1 \
    DEMIARCH_HYPRPM_CACHE="$work/hyprpm" DEMIARCH_RUN_USER_ROOT="$work/run-user" \
    NO_COLOR=1 timeout 60 "$@"
}

real_home=$(getent passwd "$(id -u)" | cut -d: -f6)
snapshot_real() { find "$real_home/.config" "$real_home/.local" -maxdepth 3 -printf '%T@ %p\n' 2>/dev/null | sort | sha256sum; }
before=$(snapshot_real)

# 1. The libraries load, and HOME is the running (root) account's home.
out=$work/source.log
rootpath bash -c 'set -euo pipefail; [[ $EUID -eq 0 ]] || exit 3; source "$1/lib/common.sh"; source "$1/lib/packages.sh"; printf "%s\n%s\n" "$HOME" "$DEMIARCH_AUR_CACHE"' _ "$tb" > "$out" 2>&1
rc=$?
libraries_load() { [[ $rc -eq 0 ]] && [[ $(sed -n 1p "$out") == "$roothome" ]] && [[ $(sed -n 2p "$out") == "$roothome/.cache/demiarch/aur" ]]; }
check "as root without HOME, common.sh and packages.sh load and HOME is root's home" libraries_load || { echo "rc=$rc"; cat "$out"; }

# 2. A HOME that is set is left alone.
out=$work/keep.log
unshare -r env HOME="$userhome" PATH="$stubs:$PATH" DEMIARCH_ROOT="$tb" bash -c 'source "$DEMIARCH_ROOT/lib/common.sh"; printf "%s\n" "$HOME"' > "$out" 2>&1
keeps_home() { [[ $(cat "$out") == "$userhome" ]]; }
check "a HOME that is already set is kept" keeps_home || cat "$out"

# 3. The rebuild's plugin step, as root: plugins.sh runs as the desktop account with its HOME.
: > "$work/runuser.log"
out=$work/plugins.log
rootpath bash -c 'set -euo pipefail; source "$1/lib/common.sh"; source "$1/lib/packages.sh"; source "$1/lib/state.sh"; export DEMIARCH_USER=deskuser DEMIARCH_PROFILE=floating; desktop_plugins_setup' _ "$tb" > "$out" 2>&1
rc=$?
plugins_as_account() { [[ $rc -eq 0 ]] && ! grep -q 'unbound variable' "$out" && grep -q -- "-u deskuser -- env HOME=$userhome USER=deskuser " "$work/runuser.log" && grep -q 'plugins.sh build' "$work/runuser.log"; }
check "as root without HOME, the plugin build runs as the account with its HOME" plugins_as_account || { echo "rc=$rc"; cat "$out" "$work/runuser.log"; }

# 4. Commands run for the desktop account (desktop_as_user) get its HOME.
: > "$work/runuser.log"
out=$work/asuser.log
rootpath bash -c 'set -euo pipefail; source "$1/lib/common.sh"; source "$1/lib/packages.sh"; export DEMIARCH_USER=deskuser; desktop_as_user true' _ "$tb" > "$out" 2>&1
rc=$?
as_user_home() { [[ $rc -eq 0 ]] && grep -qx -- "-u deskuser -- env HOME=$userhome USER=deskuser XDG_CONFIG_HOME=$userhome/.config true" "$work/runuser.log"; }
check "as root without HOME, desktop_as_user runs with the account's HOME" as_user_home || { echo "rc=$rc"; cat "$out" "$work/runuser.log"; }

# 5. The rebuild's Colors step, as root: wallpaper.sh runs as the account with its HOME.
# converge is replaced by a stub in the toolbox copy, so the rebuild runs nothing else.
printf '#!/usr/bin/env bash\nexit 0\n' > "$tb/tools/converge"
: > "$work/runuser.log"
out=$work/rebuild.log
rootpath "$tb/bin/demiarch" rebuild > "$out" 2>&1
rc=$?
retheme_as_account() { [[ $rc -eq 0 ]] && ! grep -q 'unbound variable' "$out" && grep -q -- "-u deskuser -- env HOME=$userhome USER=deskuser .*wallpaper.sh theme" "$work/runuser.log"; }
check "as root without HOME or SUDO_USER, the rebuild's Colors step runs as the account with its HOME" retheme_as_account || { echo "rc=$rc"; cat "$out" "$work/runuser.log"; }

# 6. The automatic update command itself starts without HOME.
out=$work/auto.log
rootpath "$tb/bin/demiarch" auto-update status > "$out" 2>&1
rc=$?
auto_status() { [[ $rc -eq 0 ]] && ! grep -q 'unbound variable' "$out"; }
check "demiarch auto-update status runs as root without HOME" auto_status || { echo "rc=$rc"; cat "$out"; }

after=$(snapshot_real)
real_home_untouched() { [[ $before == "$after" ]] && ! find "$real_home/.config" "$real_home/.local" -lname "$work/*" 2>/dev/null | grep -q .; }
check "the real account's home is untouched" real_home_untouched

root_home_only_fake() { [[ -z $(find "$roothome" "$userhome" -lname "$real_home/*" -print -quit 2>/dev/null) ]]; }
check "nothing points into the real account's home" root_home_only_fake

printf '\nPassed: %d, Failed: %d\n' "$passed" "$failed"
(( failed == 0 ))

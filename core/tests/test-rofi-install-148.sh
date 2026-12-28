#!/usr/bin/env bash
# A repository package that pacman fails to install must not pass as installed (#148).
# demiarch install --profile runs install_profile through "|| rc=1", which switches set -e off,
# so a failed "pacman -S" used to be followed by "is installed" and the install went on and
# finished with exit 0. Fake pacman and sudo, no root, no network.
set -uo pipefail
tests_directory=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$(cd "$tests_directory/.." && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
mkdir -p "$work/bin"
cat > "$work/bin/pacman" <<'STUB'
#!/usr/bin/env bash
# Installed packages are listed in $FAKE_DB. With FAKE_FAIL=swaync, installing swaync fails.
db=${FAKE_DB:?}
touch "$db"
case ${1:-} in
  -T) shift
      for p in "$@"; do grep -qxF -- "$p" "$db" || echo "$p"; done
      exit 0 ;;
  -S)
      [[ " $* " == *" -S "* || " $* " == *" -Sy "* ]] || exit 0
      [[ " $* " == *" -Sy "* && " $* " != *" -S "* ]] && exit 0
      shift
      while [[ ${1:-} == -* ]]; do shift; done
      echo "$*" >> "$db.calls"
      rc=0
      for p in "$@"; do
        fails=1
        if [[ -n ${FAKE_FAIL_TIMES:-} ]]; then
          n=$(cat "$db.tries.$p" 2>/dev/null || echo 0); n=$((n + 1)); echo "$n" > "$db.tries.$p"
          (( n <= FAKE_FAIL_TIMES )) || fails=0
        fi
        if [[ -n ${FAKE_FAIL:-} && $p == "$FAKE_FAIL" && $fails == 1 ]]; then
          echo "error: failed retrieving file '$p'" >&2; rc=1; continue
        fi
        grep -qxF -- "$p" "$db" || echo "$p" >> "$db"
      done
      exit $rc ;;
  -Si) exit 0 ;;
esac
exit 0
STUB
printf '#!/usr/bin/env bash\nexec "$@"\n' > "$work/bin/sudo"
chmod +x "$work/bin/pacman" "$work/bin/sudo"

passed=0 failed=0
# run_profile FAIL: install the floating profile with the fake pacman; FAIL names a package
# whose install fails (empty: none). FAKE_FAIL_TIMES limits how many install attempts of
# that package fail (unset: every attempt fails).
run_profile() {
  rm -f "$work"/db*
  export FAKE_FAIL_TIMES=${2:-}
  : > "$work/db"
  PATH=$work/bin:$PATH FAKE_DB=$work/db FAKE_FAIL=$1 DEMIARCH_ROOT=$repo \
    DEMIARCH_ASSUME_YES=1 DEMIARCH_SKIP_CONFIGS=1 \
    DEMIARCH_SKIP_APPS="steam brave-origin vesktop spotify" \
    "$repo/tools/install" --profile standard --yes > "$work/out" 2>&1
  echo $?
}

status=$(run_profile swaync)
if (( status != 0 )); then echo "ok   a failed swaync install makes demiarch install --profile fail"; passed=$((passed+1))
else echo "FAIL a failed swaync install still ends with exit 0"; failed=$((failed+1)); fi
if grep -q 'Notifications: not installed: swaync' "$work/out" && ! grep -q 'Notifications is installed' "$work/out"; then
  echo "ok   the failed swaync install is reported, not called installed"; passed=$((passed+1))
else echo "FAIL the failed swaync install is not reported"; failed=$((failed+1)); fi
if grep -q 'parts of the desktop were not installed: swaync' "$work/out"; then
  echo "ok   the profile install names swaync as not installed"; passed=$((passed+1))
else echo "FAIL the profile install does not name swaync"; failed=$((failed+1)); fi
if grep -qx ly "$work/db"; then
  echo "ok   the modules after swaync are still installed"; passed=$((passed+1))
else echo "FAIL the modules after swaync were not installed"; failed=$((failed+1)); fi

# Since #357 the desktop's official packages are first installed in one pacman transaction, and
# each module then installs what is still missing, with the same retries as before. So swaync is
# counted in every pacman call that names it, the batch included, and a call after the batch
# must name swaync alone (the retries are still for just the missing package).
# swaync_calls: prints "<calls naming swaync> <calls after the first that name other packages>".
swaync_calls() {
  awk '{ for (i = 1; i <= NF; i++) if ($i == "swaync") { n++; if (n > 1 && NF > 1) bad++; break } }
       END { print n + 0, bad + 0 }' "$work/db.calls"
}

# The first attempt to install swaync (the batch) fails, the module's own install works: the
# install succeeds, and swaync is asked for exactly twice.
status=$(run_profile swaync 1)
read -r tries later_mixed <<< "$(swaync_calls)"
if (( status == 0 )) && grep -qx swaync "$work/db" && grep -q 'Notifications is installed' "$work/out" \
   && ! grep -q 'not installed' "$work/out" && (( tries == 2 )) && (( later_mixed == 0 )); then
  echo "ok   a swaync install that fails once succeeds on the retry"; passed=$((passed+1))
else echo "FAIL a swaync install that fails once did not succeed on the retry (exit $status, swaync asked for $tries times)"; failed=$((failed+1)); fi

# Every attempt fails: swaync is asked for four times (the batch, the module's install and two
# retries), then reported. The module still gets its install and exactly two retries.
status=$(run_profile swaync)
read -r tries later_mixed <<< "$(swaync_calls)"
if (( status != 0 )) && (( tries == 4 )) && (( later_mixed == 0 )) \
   && grep -q 'Notifications: trying again to install: swaync (retry 1 of 2)' "$work/out" \
   && grep -q 'Notifications: trying again to install: swaync (retry 2 of 2)' "$work/out" \
   && grep -q 'Notifications: not installed: swaync (pacman exited with 1)' "$work/out"; then
  echo "ok   a swaync install that keeps failing is retried twice, then reported"; passed=$((passed+1))
else echo "FAIL a swaync install that keeps failing was not retried exactly twice (exit $status, swaync asked for $tries times)"; failed=$((failed+1)); fi

status=$(run_profile '')
if (( status == 0 )) && grep -qx swaync "$work/db" && grep -q 'Notifications is installed' "$work/out" \
   && ! grep -q 'not installed' "$work/out"; then
  echo "ok   a profile install where every package installs still succeeds"; passed=$((passed+1))
else echo "FAIL a profile install where every package installs did not succeed (exit $status)"; failed=$((failed+1)); fi

printf '\n%d passed, %d failed\n' "$passed" "$failed"
(( failed == 0 ))

#!/usr/bin/env bash
# Pacman retries clear stale .part files, and the ALA mirror list tries archive.archlinux.org
# first (#212). A mirror that failed mid-download left oversized .part files in the package
# cache, and every later attempt resumed them with an HTTP Range request that got 416.
# Fake pacman and sudo, no root, no network. Every cache used here is a temporary directory.
set -uo pipefail
tests_directory=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$(cd "$tests_directory/.." && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
mkdir -p "$work/bin" "$work/cache"

cat > "$work/bin/pacman" <<'STUB'
#!/usr/bin/env bash
# Installed packages are listed in $FAKE_DB. With FAKE_FAIL=swaync, installing swaync fails and
# leaves an oversized swaync .part file in $FAKE_CACHE, like a mirror that sent too much data.
# Each "pacman -S" call records whether that .part file was still there when it started.
db=${FAKE_DB:?}
touch "$db"
case ${1:-} in
  -T) shift
      for p in "$@"; do grep -qxF -- "$p" "$db" || echo "$p"; done
      exit 0 ;;
  -S)
      [[ " $* " == *" -Sy "* && " $* " != *" -S "* ]] && exit 0
      shift
      while [[ ${1:-} == -* ]]; do shift; done
      echo "$*" >> "$db.calls"
      if [[ -e $FAKE_CACHE/swaync.pkg.tar.zst.part ]]; then echo present >> "$db.parts"
      else echo absent >> "$db.parts"; fi
      rc=0
      for p in "$@"; do
        if [[ -n ${FAKE_FAIL:-} && $p == "$FAKE_FAIL" ]]; then
          echo "error: failed retrieving file '$p'" >&2
          echo partial > "$FAKE_CACHE/$p.pkg.tar.zst.part"
          rc=1; continue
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
ok()   { echo "ok   $1"; passed=$((passed+1)); }
bad()  { echo "FAIL $1"; failed=$((failed+1)); }

# 1. Module retries: a profile install whose swaync install keeps failing.
rm -f "$work"/db*
: > "$work/db"
PATH=$work/bin:$PATH FAKE_DB=$work/db FAKE_FAIL=swaync FAKE_CACHE=$work/cache \
  DEMIARCH_PACMAN_CACHE_DIR=$work/cache DEMIARCH_ROOT=$repo \
  DEMIARCH_ASSUME_YES=1 DEMIARCH_SKIP_CONFIGS=1 \
  DEMIARCH_SKIP_APPS="steam brave-origin vesktop spotify" \
  "$repo/tools/install" --profile standard --yes > "$work/out" 2>&1
status=$?
tries=$(grep -cx swaync "$work/db.calls" || true)
if (( status != 0 )) && (( tries == 3 )); then
  ok "a swaync install that keeps failing is still tried three times and reported"
else
  bad "swaync retry count changed (exit $status, swaync asked for $tries times)"
fi
# The first attempt starts clean; the two retries must start without the stale .part file.
# Only the calls that asked for swaync matter; later modules run after the last failed swaync
# attempt, which leaves its .part file behind again.
swaync_parts=$(paste -d' ' "$work/db.calls" "$work/db.parts" | awk '$1 == "swaync" { print $NF }' | paste -sd, -)
if [[ $swaync_parts == absent,absent,absent ]]; then
  ok "each swaync retry starts with the stale .part file removed (saw: $swaync_parts)"
else
  bad "a swaync retry started with the stale .part file still in the cache (saw: $swaync_parts)"
fi

# 2. The helper itself: removes *.part, keeps finished packages, honours the overrides.
helper() {
  env "$@" bash -c 'source "$0/lib/common.sh"; source "$0/lib/packages.sh"; pacman_clear_partial_downloads' "$repo"
}
fill() {
  mkdir -p "$1"
  echo partial > "$1/a.pkg.tar.zst.part"
  echo partial > "$1/b.pkg.tar.zst.part"
  echo complete > "$1/c.pkg.tar.zst"
}

rm -rf "$work/cache"; fill "$work/cache"
helper DEMIARCH_PACMAN_CACHE_DIR="$work/cache" > /dev/null 2>&1
if [[ ! -e $work/cache/a.pkg.tar.zst.part && ! -e $work/cache/b.pkg.tar.zst.part \
      && -e $work/cache/c.pkg.tar.zst ]]; then
  ok "DEMIARCH_PACMAN_CACHE_DIR: .part files removed, finished package kept"
else
  bad "DEMIARCH_PACMAN_CACHE_DIR: cache not cleaned as expected: $(ls "$work/cache" | paste -sd, -)"
fi

rm -rf "$work/dest"; fill "$work/dest/var/cache/pacman/pkg"; fill "$work/dest/mnt/var/cache/pacman/pkg"
helper DEMIARCH_DESTDIR="$work/dest" > /dev/null 2>&1
if [[ ! -e $work/dest/var/cache/pacman/pkg/a.pkg.tar.zst.part \
      && -e $work/dest/var/cache/pacman/pkg/c.pkg.tar.zst \
      && ! -e $work/dest/mnt/var/cache/pacman/pkg/b.pkg.tar.zst.part \
      && -e $work/dest/mnt/var/cache/pacman/pkg/c.pkg.tar.zst ]]; then
  ok "DEMIARCH_DESTDIR: cleans DESTDIR/var/cache/pacman/pkg and DESTDIR/mnt/var/cache/pacman/pkg"
else
  bad "DEMIARCH_DESTDIR: caches under DESTDIR not cleaned as expected"
fi

# An empty cache, or no cache at all, is not an error.
rm -rf "$work/empty"; mkdir -p "$work/empty"
if helper DEMIARCH_PACMAN_CACHE_DIR="$work/empty" >/dev/null 2>&1 \
   && helper DEMIARCH_PACMAN_CACHE_DIR="$work/does-not-exist" >/dev/null 2>&1; then
  ok "an empty or missing cache directory is not an error"
else
  bad "an empty or missing cache directory made the cleanup fail"
fi

# 3. The installer retries a failed pacstrap after clearing partial downloads.
if awk '/^[[:space:]]*(hide_noconfirm_prompts )?pacstrap -C /{n++} /^[[:space:]]*pacman_clear_partial_downloads$/{c=1} END{exit !(n==2 && c)}' "$repo/lib/install-system.sh"; then
  ok "installer: pacstrap is retried, with partial downloads cleared before each retry"
else
  bad "installer: pacstrap retry with partial download cleanup not found"
fi

# 4. ALA mirror order.
out=$(bash -c 'source "$0/lib/snapshot.sh"; snapshot_mirrorlist_text 2026/12/22 2>/dev/null || snapshot_mirrorlist_text 2026-12-22' "$repo")
l1=$(grep -n 'archive.archlinux.org' <<<"$out" | head -n1 | cut -d: -f1)
l2=$(grep -n 'umea.archive.pkgbuild.com' <<<"$out" | head -n1 | cut -d: -f1)
if [[ -n $l1 && -n $l2 ]] && (( l1 < l2 )); then
  ok "ALA mirror list tries archive.archlinux.org before umea.archive.pkgbuild.com"
else
  bad "ALA mirror list order is wrong: $(paste -sd'|' <<<"$out")"
fi

printf '\n%d passed, %d failed\n' "$passed" "$failed"
(( failed == 0 ))

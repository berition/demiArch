#!/usr/bin/env bash
# demiarch update --choose-branch lists the repository's branches and follows the picked one
# for this run only, to test a branch before it is merged into staging (demiArch #181).
# A fake machine in a temporary folder, a local git repository standing in for GitHub, and
# a pseudo-terminal for the interactive pick. No root, no network.
set -uo pipefail
unset DEMIARCH_REF DEMIARCH_REPO_URL DEMIARCH_DRY_RUN DEMIARCH_UPDATE_REEXEC

tests_directory=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$(cd "$tests_directory/.." && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

passed=0 failed=0
check() {
  local name=$1
  shift
  if "$@"; then echo "ok   $name"; passed=$(( passed + 1 ))
  else echo "FAIL $name"; failed=$(( failed + 1 )); fi
}

# The "GitHub" repository: main, staging, and two branches not merged into staging, one of
# them with a slash in its name.
remote=$work/remote
mkdir -p "$remote"
cp -a "$repo" "$remote/core"
echo 9.9.9 > "$remote/core/VERSION"
git -C "$remote" init -q -b main
git -C "$remote" -c user.name=t -c user.email=t@t add -A
git -C "$remote" -c user.name=t -c user.email=t@t commit -qm "release 9.9.9"
for b in staging feat/try-this fix-other; do
  git -C "$remote" -c user.name=t -c user.email=t@t checkout -q -b "$b" main
  echo "branch $b" > "$remote/BRANCH"
  git -C "$remote" -c user.name=t -c user.email=t@t add -A
  git -C "$remote" -c user.name=t -c user.email=t@t commit -qm "$b"
done
git -C "$remote" -c user.name=t -c user.email=t@t checkout -q main
head_of() { git -C "$remote" rev-parse "$1"; }

fresh_machine() {
  FAKE=$work/machine.$RANDOM$RANDOM
  mkdir -p "$FAKE/root/etc/demiarch" "$FAKE/home"
  printf 'DEMIARCH_PROFILE=floating\nDEMIARCH_USER=alex\nDEMIARCH_REPO_URL="%s"\nDEMIARCH_REF=main\nDEMIARCH_CHANNEL=staging\n' \
    "$remote" > "$FAKE/root/etc/demiarch/state.conf"
  export FAKE
}
state_text() { cat "$FAKE/root/etc/demiarch/state.conf"; }

# run_update PTY ANSWER ARGS...: demiarch update --dry-run --no-pacman --no-converge ARGS. With PTY=1 on a
# pseudo-terminal, typing ANSWER once the branch prompt shows. Output goes to $FAKE/out.
run_update() {
  local use_pty=$1 answer=$2 rc=0
  shift 2
  if [[ $use_pty == 1 ]]; then
    python3 - "$answer" "$FAKE/out" "$repo" "$FAKE" "$remote" "$@" <<'PY'
import os, pty, select, sys, time
answer, out_path, repo, fake, remote = sys.argv[1:6]
args = sys.argv[6:]
env = dict(os.environ, HOME=fake + "/home", DEMIARCH_DESTDIR=fake + "/root",
           DEMIARCH_TOOLBOX_DIR=repo, DEMIARCH_REPO_URL=remote, NO_COLOR="1")
pid, fd = pty.fork()
if pid == 0:
    os.execvpe(repo + "/bin/demiarch", ["demiarch", "update", "--dry-run", "--no-pacman", "--no-converge"] + args, env)
out = b""
sent = not answer and answer != "ENTER"
if answer == "ENTER":
    answer, sent = "", False
deadline = time.time() + 60
while time.time() < deadline:
    r, _, _ = select.select([fd], [], [], 0.2)
    if fd in r:
        try:
            data = os.read(fd, 4096)
        except OSError:
            break
        if not data:
            break
        out += data
    if not sent and b"Branch to follow for this update" in out:
        time.sleep(0.2)
        os.write(fd, answer.encode() + b"\n")
        sent = True
_, status = os.waitpid(pid, 0)
open(out_path, "wb").write(out.replace(b"\r\n", b"\n"))
sys.exit(os.waitstatus_to_exitcode(status))
PY
    rc=$?
  else
    env HOME="$FAKE/home" DEMIARCH_DESTDIR="$FAKE/root" DEMIARCH_TOOLBOX_DIR="$repo" \
      DEMIARCH_REPO_URL="$remote" NO_COLOR=1 \
      "$repo/bin/demiarch" update --dry-run --no-pacman --no-converge "$@" > "$FAKE/out" 2>&1 < /dev/null || rc=$?
  fi
  return "$rc"
}
out_has() { grep -q -- "$1" "$FAKE/out"; }
# listed_order: the branch names in the order the list shows them.
listed_order() { sed -n 's/^ *[0-9]*) //p' "$FAKE/out" | tr '\n' ' '; }
# The toolbox here is a git checkout, so a dry run names the commit and branch it would move to.
follows() { out_has "would move from [0-9a-f]* to $(head_of "$1" | cut -c1-7) ($1)$"; }

pick_by_number_follows_branch() {
  fresh_machine
  local before; before=$(state_text)
  run_update 1 3 --choose-branch || { cat "$FAKE/out"; return 1; }
  [[ $(listed_order) == "main staging feat/try-this fix-other " ]] || { listed_order; return 1; }
  follows feat/try-this || { cat "$FAKE/out"; return 1; }
  out_has -- '--ref feat/try-this is used for this run' || { cat "$FAKE/out"; return 1; }
  [[ $(state_text) == "$before" ]]
}

pick_by_name_with_slash() {
  fresh_machine
  run_update 1 feat/try-this --choose-branch || { cat "$FAKE/out"; return 1; }
  follows feat/try-this || { cat "$FAKE/out"; return 1; }
  grep -q '^DEMIARCH_CHANNEL=staging$' "$FAKE/root/etc/demiarch/state.conf"
}

pick_staging_by_number() {
  fresh_machine
  run_update 1 2 --choose-branch || { cat "$FAKE/out"; return 1; }
  follows staging || { cat "$FAKE/out"; return 1; }
}

enter_cancels() {
  fresh_machine
  local before rc=0; before=$(state_text)
  run_update 1 ENTER --choose-branch || rc=$?
  (( rc == 0 )) || { cat "$FAKE/out"; return 1; }
  out_has 'no branch chosen; nothing was changed' || { cat "$FAKE/out"; return 1; }
  ! out_has 'would download' || { cat "$FAKE/out"; return 1; }
  [[ $(state_text) == "$before" ]]
}

bad_pick_changes_nothing() {
  fresh_machine
  local rc=0
  run_update 1 9 --choose-branch || rc=$?
  (( rc == 0 )) || { cat "$FAKE/out"; return 1; }
  out_has "'9' is not one of the listed branches" || { cat "$FAKE/out"; return 1; }
  ! out_has 'would download' || return 1
  rc=0
  run_update 1 no-such-branch --choose-branch || rc=$?
  out_has "'no-such-branch' is not one of the listed branches" && ! out_has 'would download'
}

no_terminal_lists_and_stops() {
  fresh_machine
  local rc=0
  run_update 0 '' --choose-branch || rc=$?
  (( rc != 0 )) || { cat "$FAKE/out"; return 1; }
  [[ $(listed_order) == "main staging feat/try-this fix-other " ]] || { cat "$FAKE/out"; return 1; }
  out_has 'no terminal to choose a branch; run demiarch update --ref BRANCH' || return 1
  ! out_has 'would download'
}

ref_together_is_refused() {
  fresh_machine
  local rc=0
  run_update 0 '' --choose-branch --ref staging || rc=$?
  (( rc != 0 )) && out_has -- '--choose-branch and --ref cannot be used together' || return 1
  ! out_has 'would download'
}

plain_update_asks_nothing() {
  fresh_machine
  run_update 0 '' || { cat "$FAKE/out"; return 1; }
  ! out_has 'Branch to follow' && follows staging
}

help_names_choose_branch() {
  fresh_machine
  "$repo/bin/demiarch" update --help > "$FAKE/out" 2>&1 && out_has -- '--choose-branch'
}

unreachable_repo_stops() {
  fresh_machine
  local rc=0
  remote_saved=$remote
  remote=$work/missing-repo
  run_update 0 '' --choose-branch || rc=$?
  remote=$remote_saved
  (( rc == 0 )) && out_has 'could not list the branches' && ! out_has 'would download'
}

check "--choose-branch: a number picks that branch for this run, state unchanged" pick_by_number_follows_branch
check "--choose-branch: a branch name with a slash can be typed" pick_by_name_with_slash
check "--choose-branch: main is listed first, then staging, and staging can be picked" pick_staging_by_number
check "--choose-branch: Enter cancels and changes nothing" enter_cancels
check "--choose-branch: a number out of range or an unknown name changes nothing" bad_pick_changes_nothing
check "--choose-branch: without a terminal it lists the branches and stops" no_terminal_lists_and_stops
check "--choose-branch with --ref is refused" ref_together_is_refused
check "plain update does not ask for a branch" plain_update_asks_nothing
check "update --help mentions --choose-branch" help_names_choose_branch
check "--choose-branch: an unreachable repository stops before changing anything" unreachable_repo_stops


# ─────────────────────────────────────────────── branch order: main, staging, then recency (#271) ──
# dated_branch REPO BRANCH DATE: a branch whose tip commit has committer date DATE.
dated_branch() {
  local r=$1 b=$2 d=$3
  git -C "$r" -c user.name=t -c user.email=t@t checkout -q -b "$b" main
  echo "branch $b" > "$r/BRANCH"
  git -C "$r" -c user.name=t -c user.email=t@t add -A
  GIT_AUTHOR_DATE="$d" GIT_COMMITTER_DATE="$d" \
    git -C "$r" -c user.name=t -c user.email=t@t commit -qm "$b"
}

# list_branches REPO: the branch list --choose-branch prints without a terminal, in order.
list_branches() {
  local saved=$remote
  remote=$1
  fresh_machine
  run_update 0 '' --choose-branch || true
  remote=$saved
  listed_order
}

order_repo=$work/order-remote
mkdir -p "$order_repo"
cp -a "$repo" "$order_repo/core"
git -C "$order_repo" init -q -b main
git -C "$order_repo" -c user.name=t -c user.email=t@t add -A
GIT_AUTHOR_DATE='2026-01-01T00:00:00Z' GIT_COMMITTER_DATE='2026-01-01T00:00:00Z' \
  git -C "$order_repo" -c user.name=t -c user.email=t@t commit -qm main
dated_branch "$order_repo" staging '2026-06-01T00:00:00Z'
# Names run opposite to recency, so an alphabetical list would be caught.
dated_branch "$order_repo" alpha-old '2026-02-01T00:00:00Z'
dated_branch "$order_repo" mid-branch '2026-03-01T00:00:00Z'
dated_branch "$order_repo" zeta-new '2026-04-01T00:00:00Z'
# Two branches updated at the same moment: the tie goes by name.
dated_branch "$order_repo" tie-b '2026-03-15T00:00:00Z'
dated_branch "$order_repo" tie-a '2026-03-15T00:00:00Z'
git -C "$order_repo" -c user.name=t -c user.email=t@t checkout -q main

recency_order() {
  [[ $(list_branches "$order_repo") == "main staging zeta-new tie-a tie-b mid-branch alpha-old " ]] \
    || { list_branches "$order_repo"; return 1; }
}

missing_main_or_staging() {
  local r=$work/no-main
  rm -rf "$r"; cp -a "$order_repo" "$r"
  git -C "$r" update-ref -d refs/heads/main
  [[ $(list_branches "$r") == "staging zeta-new tie-a tie-b mid-branch alpha-old " ]] \
    || { list_branches "$r"; return 1; }
  r=$work/no-staging
  rm -rf "$r"; cp -a "$order_repo" "$r"
  git -C "$r" update-ref -d refs/heads/staging
  [[ $(list_branches "$r") == "main zeta-new tie-a tie-b mid-branch alpha-old " ]] \
    || { list_branches "$r"; return 1; }
}

# When the commit dates cannot be read (the shallow fetch fails) the list still shows main,
# then staging, then the other branches by name.
dates_unavailable_falls_back_to_names() {
  local stubdir=$work/git-stub real
  real=$(command -v git)
  mkdir -p "$stubdir"
  cat > "$stubdir/git" <<EOF
#!/usr/bin/env bash
for a in "\$@"; do [[ \$a == --depth=1 ]] && exit 1; done
exec "$real" "\$@"
EOF
  chmod +x "$stubdir/git"
  local got
  got=$(PATH="$stubdir:$PATH" list_branches "$order_repo")
  [[ $got == "main staging alpha-old mid-branch tie-a tie-b zeta-new " ]] || { echo "$got"; return 1; }
}

check "--choose-branch: main, then staging, then the other branches newest first, ties by name (#271)" recency_order
check "--choose-branch: a missing main or staging keeps the rest in recency order (#271)" missing_main_or_staging
check "--choose-branch: without commit dates the other branches fall back to name order (#271)" dates_unavailable_falls_back_to_names

echo "$passed passed, $failed failed"
(( failed == 0 ))

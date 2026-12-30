#!/usr/bin/env bash
# Close the issues linked from a pull request merged into staging.
#
#   PR_NUMBER=123 .github/scripts/close-issues-on-staging.sh --dry-run
#   PR_NUMBER=123 .github/scripts/close-issues-on-staging.sh
#
# Uses gh, which selects the repository with GH_REPO=owner/name.
set -euo pipefail

usage() {
  cat <<'USAGE'
Usage: PR_NUMBER=N close-issues-on-staging.sh [--dry-run]

Close the open issues referenced by pull request N as completed.
  --dry-run   Show which issues would close, without closing any.
  -h, --help  Show this help.
USAGE
}

dry_run=0
for arg in "$@"; do
  case $arg in
    --dry-run) dry_run=1 ;;
    -h|--help) usage; exit 0 ;;
    *) usage >&2; exit 2 ;;
  esac
done

pr=${PR_NUMBER:-}
if [[ ! $pr =~ ^[1-9][0-9]*$ ]]; then
  echo "PR_NUMBER must be a pull request number." >&2
  exit 2
fi

linked=$(gh pr view "$pr" --json closingIssuesReferences -q '.closingIssuesReferences[].number')

# GitHub usually leaves closingIssuesReferences empty for PRs into a non-default branch,
# so also read closing keywords from the PR title and description.
body=$(gh pr view "$pr" --json body -q '.body')
if [[ -v PR_TITLE ]]; then
  title=$PR_TITLE
else
  title=$(gh pr view "$pr" --json title -q '.title')
fi
parsed=$(printf '%s' "$body" | PR_TITLE=$title python3 -c '
import os, re, sys

def clean(text):
    tick = chr(96)
    text = re.sub(r"<!--.*?(?:-->|$)", "", text, flags=re.S)
    fence = "(?:" + tick * 3 + "|~~~)"
    text = re.sub(r"(?ms)^[ \t]*" + fence + r".*?(?:^[ \t]*" + fence + r"[^\n]*$|\Z)", "", text)
    return re.sub(tick + "+[^" + tick + "\n]*" + tick + "+", "", text)

repo = os.environ.get("GH_REPO", "")
refs = [r"#([0-9]+)"]
if repo:
    refs += [
        re.escape(repo) + r"#([0-9]+)",
        re.escape("https://github.com/" + repo + "/issues/") + r"([0-9]+)",
    ]
pattern = (
    r"(?<![\w-])(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?):?[ \t]+(?:"
    + "|".join(refs)
    + r")(?!\w)"
)

def is_statement_start(text, index, title):
    before = text[:index]
    line = re.split(r"[\r\n]", before)[-1]
    if re.fullmatch(r"[ \t]*(?:(?:[-*+]|[0-9]+\.)[ \t]+)?", line):
        return True
    if re.search(r"[.!?][ \t]+$", before):
        return True
    return title and before.endswith("(")

def negated(text, index):
    previous = text[:index].lower().replace(chr(8217), chr(39))
    words = [w.strip(".,!?:;()[]") for w in previous.split()[-3:]]
    negatives = {"not", "never"}
    negatives.update(w + chr(39) + "t" for w in ("doesn", "don", "won"))
    if any(w in negatives for w in words):
        return True
    return "no longer" in " ".join(words)

for text, title in ((os.environ.get("PR_TITLE", ""), True), (sys.stdin.read(), False)):
    text = clean(text)
    for match in re.finditer(pattern, text, re.I):
        if is_statement_start(text, match.start(), title) and not negated(text, match.start()):
            print(next(n for n in match.groups() if n is not None))
')

issues=()
declare -A seen=()
while IFS= read -r issue; do
  [[ -n $issue ]] || continue
  if [[ ! $issue =~ ^[1-9][0-9]*$ ]]; then
    echo "Invalid issue number: $issue" >&2
    exit 1
  fi
  [[ -z ${seen[$issue]:-} ]] || continue
  seen[$issue]=1
  issues+=("$issue")
done <<< "$linked"$'\n'"$parsed"

if (( ${#issues[@]} == 0 )); then
  echo "PR #$pr has no linked issues."
  exit 0
fi

failed=0
for issue in "${issues[@]}"; do
  if ! state=$(gh issue view "$issue" --json state -q .state); then
    echo "Could not read #$issue." >&2
    failed=1
    continue
  fi
  case $state in
    CLOSED)
      echo "Skipping #$issue: already closed."
      ;;
    OPEN)
      if (( dry_run )); then
        echo "Would close #$issue as completed with comment: Done in #$pr."
      elif gh issue close "$issue" --reason completed --comment "Done in #$pr."; then
        echo "Closed #$issue."
      else
        echo "Could not close #$issue." >&2
        failed=1
      fi
      ;;
    *)
      echo "Unexpected state for #$issue: $state" >&2
      failed=1
      ;;
  esac
done
exit "$failed"

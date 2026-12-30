#!/usr/bin/env bash
# Offline test for the workflow that closes issues after a PR merges into staging.
set -uo pipefail

tests_directory=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
script="$tests_directory/../../.github/scripts/close-issues-on-staging.sh"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

mkdir -p "$work/bin"
cat > "$work/bin/gh" <<'MOCK'
#!/usr/bin/env bash
set -euo pipefail
printf '%s\t' "$@" >> "$MOCK_DIR/calls"
printf '\n' >> "$MOCK_DIR/calls"
json=
filter='.'
args=("$@")
for ((i = 0; i < ${#args[@]}; i++)); do
  case ${args[i]} in
    --json) json=${args[i+1]} ;;
    -q|--jq) filter=${args[i+1]} ;;
  esac
done
case "$1 $2" in
  "pr view")
    [[ $3 == 42 ]] || exit 2
    case $json in
      title) cat "$MOCK_DIR/title" ;;
      closingIssuesReferences)
        jq -c '{closingIssuesReferences: [.[] | {number: .}]}' "$MOCK_DIR/linked" | jq -r "$filter"
        ;;
      body) jq -c '{body: .}' "$MOCK_DIR/body" | jq -r "$filter" ;;
      *) exit 2 ;;
    esac
    ;;
  "issue view")
    jq -ce --arg n "$3" '{state: .[$n]} | select(.state != null)' "$MOCK_DIR/states" | jq -r "$filter"
    ;;
  "issue close") exit 0 ;;
  *) echo "Unexpected gh call: $*" >&2; exit 2 ;;
esac
MOCK
chmod +x "$work/bin/gh"
unset PR_TITLE
export MOCK_DIR=$work PATH="$work/bin:$PATH" PR_NUMBER=42 GH_REPO=example/project

printf '%s\n' '{"10":"OPEN","11":"CLOSED","12":"OPEN","13":"OPEN","610":"OPEN"}' > "$work/states"

passed=0 failed=0
check() {
  local name=$1
  shift
  if "$@"; then echo "ok   $name"; passed=$((passed + 1))
  else
    echo "FAIL $name"; failed=$((failed + 1))
    printf '%s\n' "$out" >&2
    cat "$work/calls" >&2
  fi
}

fixture() {
  printf '%s\n' "$1" > "$work/linked"
  : > "$work/title"
  jq -n --arg b "${2:-}" '$b' > "$work/body"
  : > "$work/calls"
}
run() {
  out=$(bash "$script" "$@" 2>&1)
  rc=$?
}
closes() { grep $'^issue\tclose\t' "$work/calls" || true; }
no_closes() { [[ -z $(closes) ]]; }
no_issue_calls() { ! grep -q $'^issue\t' "$work/calls"; }
close_call() { printf 'issue\tclose\t%s\t--reason\tcompleted\t--comment\tDone in #42.\t' "$1"; }

fixture '[]'
run
check "no references print one line and succeed" \
  test "$rc|$out" = "0|PR #42 has no linked issues."
check "no references do not touch issues" no_issue_calls

fixture '[10]'
run
check "open issue closes as completed with the PR comment" \
  test "$rc|$(closes)" = "0|$(close_call 10)"

fixture '[11]'
run
check "already closed issue is skipped" \
  test "$rc|$out" = "0|Skipping #11: already closed."
check "already closed issue gets no close call" no_closes

fixture '[10,11]'
run --dry-run
check "dry-run prints only the open issue" \
  test "$rc|$out" = "0|Would close #10 as completed with comment: Done in #42."$'\n'"Skipping #11: already closed."
check "dry-run makes no close calls" no_closes

tick=$(printf '\140')
fence="$tick$tick$tick"
fixture '[10]' "Closes #10. fixes #12. Resolves #11.
Part of #13. See #13. Closes other/project#13.
<!-- Closes #13 -->
$fence
Closes #13
$fence
Example: ${tick}Closes #13${tick}"
run
check "description keywords close issues without duplicates" \
  test "$rc|$(closes)" = "0|$(close_call 10)"$'\n'"$(close_call 12)"

fixture '[]' 'Part of #13.'
run
check "partial and plain references leave issues open" no_issue_calls

fixture '[]' 'Closes #99. Fixes #12.'
run
check "an unreadable issue fails the run but other issues still close" \
  test "$rc|$(closes)" = "1|$(close_call 12)"

expect_parse() {
  local name=$1 title=$2 body=$3 expected=$4 want=''
  fixture '[]' "$body"
  local PR_TITLE=$title
  export PR_TITLE
  run
  [[ -z $expected ]] || want=$(close_call "$expected")
  if [[ -n $expected ]]; then
    check "$name" test "$rc|$(closes)" = "0|$want"
  else
    check "$name" untouched
  fi
}
untouched() { (( rc == 0 )) && no_issue_calls; }

expect_parse 'description: Closes #N at line start' '' $'Summary\n\nCloses #10' 10
expect_parse 'description: list item Fixes #N' '' '- Fixes #10' 10
expect_parse 'title: parenthetical closes #N' 'Fix foo (closes #10)' '' 10
expect_parse 'title: closing keyword at start' 'FIXES #10' '' 10
expect_parse 'title: mid-line keyword is ignored' 'Fix foo and closes #10' '' ''
expect_parse 'description: parenthetical keyword is ignored' '' 'Fix foo (closes #10)' ''
expect_parse 'description: does not close #N' '' 'does not close #10' ''
expect_parse "description: doesn't fix #N" '' "doesn't fix #10" ''
expect_parse 'description: This does not close #610' '' 'This does not close #610' ''
expect_parse 'description: Part of #N' '' 'Part of #10' ''
expect_parse 'negation before a sentence boundary is skipped' '' 'This change does not. Closes #10' ''
expect_parse 'negation before a parenthetical title keyword is skipped' 'This does not (close #10)' '' ''

fixture '[]' ''
printf '%s\n' 'Closes #12' > "$work/title"
run
check "local run reads the title when PR_TITLE is unset" \
  test "$rc|$(closes)" = "0|$(close_call 12)"

echo "Passed: $passed, Failed: $failed"
(( failed == 0 ))

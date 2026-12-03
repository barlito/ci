#!/usr/bin/env bash
# Tests the decision logic of require-ci.yaml with fake workflow runs.
# The function is extracted from the workflow itself, between its begin:/end: markers. Needs jq.
set -euo pipefail

workflow=${1:-.github/workflows/require-ci.yaml}
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

sed -n '/# begin:decide$/,/# end:decide$/p' "$workflow" | sed -E 's/^ {10}//' >"$tmp/decide.sh"
[ -s "$tmp/decide.sh" ] || { echo "markers decide not found in $workflow"; exit 1; }
# shellcheck disable=SC1091
source "$tmp/decide.sh"

failures=0
fail() { echo "FAIL: $1"; failures=$((failures + 1)); }
pass() { echo "ok:   $1"; }

sha=aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa
other=bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb

# run <id> <event> <status> <conclusion> <started> [head_sha]
run() {
    jq -n -c --argjson id "$1" --arg event "$2" --arg status "$3" --arg conclusion "$4" --arg started "$5" --arg sha "${6:-$sha}" \
        '{id: $id, event: $event, status: $status, conclusion: (if $conclusion == "" then null else $conclusion end),
          head_sha: $sha, run_started_at: $started, created_at: $started, html_url: "https://github.com/o/r/actions/runs/\($id)"}'
}
join() { local IFS=,; printf '[%s]' "$*"; }

# case_decide <name> <expected rc> <expected text or -> <runs json>
case_decide() {
    local name=$1 want=$2 text=$3 got=0 out
    out=$(decide "$4" "$sha") || got=$?
    if [ "$got" -ne "$want" ]; then fail "$name (rc $got, want $want): $out"; return; fi
    if [ "$text" != - ] && ! grep -qF -- "$text" <<<"$out"; then fail "$name lacks '$text': $out"; return; fi
    pass "$name"
}

t1=2026-01-01T00:00:01Z
t2=2026-01-01T00:00:09Z
t3=2026-01-01T00:00:30Z

case_decide "no run" 1 "missing" '[]'
case_decide "a successful push run" 0 "ok: run 1" "$(join "$(run 1 push completed success $t1)")"
case_decide "a successful workflow_dispatch run (merge made with GITHUB_TOKEN)" 0 - "$(join "$(run 1 workflow_dispatch completed success $t1)")"
case_decide "a successful schedule run" 0 - "$(join "$(run 1 schedule completed success $t1)")"
case_decide "a successful pull_request run on that exact head" 0 - "$(join "$(run 1 pull_request completed success $t1)")"
case_decide "a pull_request run of another head is ignored" 1 "missing" "$(join "$(run 1 pull_request completed success $t1 "$other")")"
case_decide "a run of another commit is ignored" 1 "missing" "$(join "$(run 1 push completed success $t1 "$other")")"
case_decide "an event outside the list is ignored" 1 "missing" "$(join "$(run 1 workflow_run completed success $t1)" "$(run 2 release completed success $t1)")"
case_decide "a run in progress" 1 "pending: run 1 is in_progress" "$(join "$(run 1 push in_progress '' $t1)")"
case_decide "a queued run" 1 "pending" "$(join "$(run 1 push queued '' $t1)")"
case_decide "a failed run stops at once" 2 "failed: run 1 concluded failure" "$(join "$(run 1 push completed failure $t1)")"
case_decide "a cancelled run is a failure" 2 "concluded cancelled" "$(join "$(run 1 push completed cancelled $t1)")"
case_decide "a timed out run is a failure" 2 "concluded timed_out" "$(join "$(run 1 push completed timed_out $t1)")"
case_decide "a skipped run is not a success" 2 "concluded skipped" "$(join "$(run 1 push completed skipped $t1)")"
case_decide "a failure then a newer success (rerun fixed it)" 0 "ok: run 1" "$(join "$(run 1 push completed success $t2)" "$(run 2 push completed failure $t1)")"
case_decide "a success then a newer failure" 2 "run 2" "$(join "$(run 1 push completed success $t1)" "$(run 2 workflow_dispatch completed failure $t2)")"
case_decide "a success then a newer run still running" 1 "pending: run 2" "$(join "$(run 1 push completed success $t1)" "$(run 2 push in_progress '' $t2)")"
case_decide "a failed run being rerun is pending, not failed" 1 "pending" "$(join "$(run 1 push in_progress '' $t3)")"
case_decide "a failed pull_request run of another head does not hide a success" 0 "ok: run 1" \
    "$(join "$(run 1 push completed success $t1)" "$(run 2 pull_request completed failure $t2 "$other")")"
case_decide "latest is decided by start time, not by id" 0 "ok: run 5" "$(join "$(run 5 push completed success $t2)" "$(run 9 push completed failure $t1)")"

if [ "$failures" -ne 0 ]; then
    echo "$failures failure(s)"
    exit 1
fi
echo "all passed"

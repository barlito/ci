#!/usr/bin/env bash
# Tests the gate, verification and decision logic of dependabot-auto-merge.yaml with fake API payloads.
# The functions are extracted from the workflow itself, between its begin:/end: markers. Needs jq and python3.
set -euo pipefail

workflow=${1:-.github/workflows/dependabot-auto-merge.yaml}
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

extract() {
    sed -n "/# begin:$1\$/,/# end:$1\$/p" "$workflow" | sed -E 's/^ {10}//' >"$tmp/$1.sh"
    [ -s "$tmp/$1.sh" ] || { echo "markers $1 not found in $workflow"; exit 1; }
    # shellcheck disable=SC1090
    source "$tmp/$1.sh"
}
extract gate
extract decide

failures=0
fail() { echo "FAIL: $1"; failures=$((failures + 1)); }
pass() { echo "ok:   $1"; }

# --- gate ---
patch='[{"dependencyName":"a","updateType":"version-update:semver-patch"}]'
mixed='[{"dependencyName":"a","updateType":"version-update:semver-patch"},{"dependencyName":"b","updateType":"version-update:semver-minor"}]'
empty_type='[{"dependencyName":"a","updateType":""}]'
patch_p=version-update:semver-patch
minor_p=version-update:semver-minor

check_gate() {
    local name=$1 want=$2 allowed=$3 highest=$4 deps=$5 got=0
    gate "$allowed" "$highest" "$deps" || got=$?
    if { [ "$want" = merge ] && [ "$got" -eq 0 ]; } || { [ "$want" = skip ] && [ "$got" -ne 0 ]; }; then pass "gate: $name"; else fail "gate: $name"; fi
}
check_gate "patch is merged by default" merge "$patch_p" "$patch_p" "$patch"
check_gate "minor is not merged by default" skip "$patch_p" "$minor_p" '[{"updateType":"version-update:semver-minor"}]'
check_gate "minor merged when allowed" merge "$patch_p,$minor_p" "$minor_p" '[{"updateType":"version-update:semver-minor"}]'
check_gate "major is never merged" skip "$patch_p,$minor_p" version-update:semver-major '[{"updateType":"version-update:semver-major"}]'
check_gate "empty update type (docker digest, submodule)" skip "$patch_p" "" "$empty_type"
check_gate "empty type in the dependencies" skip "$patch_p" "$patch_p" "$empty_type"
check_gate "group with one minor dependency" skip "$patch_p" "$patch_p" "$mixed"
check_gate "no dependency" skip "$patch_p" "$patch_p" '[]'
check_gate "invalid json" skip "$patch_p" "$patch_p" 'not json'
check_gate "empty allow list" skip "" "$patch_p" "$patch"
check_gate "spaces in the allow list" merge "$patch_p , $minor_p" "$patch_p" "$patch"

# --- decide ---
export OWN_RUN_ID=100
export REQUIRED="ci.yaml"
own_url="https://github.com/o/r/actions/runs/100/job/1"
ci_url="https://github.com/o/r/actions/runs/200/job/2"

run_ok='{"id":200,"path":".github/workflows/ci.yaml","status":"completed","conclusion":"success","event":"pull_request"}'
own_run='{"id":100,"path":".github/workflows/dependabot-auto-merge.yaml","status":"in_progress","conclusion":null,"event":"pull_request"}'
chk_ok="{\"name\":\"ci / php-ci\",\"status\":\"completed\",\"conclusion\":\"success\",\"details_url\":\"$ci_url\"}"
chk_own="{\"name\":\"auto-merge\",\"status\":\"in_progress\",\"conclusion\":null,\"details_url\":\"$own_url\"}"

# case <name> <expected rc> <expected text or -> <checks> <statuses> <runs>
case_decide() {
    local name=$1 want=$2 text=$3 got=0 out
    printf '[%s]' "$4" >"$tmp/checks.json"
    printf '[%s]' "$5" >"$tmp/statuses.json"
    printf '[%s]' "$6" >"$tmp/runs.json"
    out=$(decide "$tmp") || got=$?
    if [ "$got" -ne "$want" ]; then fail "decide: $name (rc $got, want $want): $out"; return; fi
    if [ "$text" != - ] && ! grep -qF -- "$text" <<<"$out"; then fail "decide: $name lacks '$text': $out"; return; fi
    pass "decide: $name"
}

case_decide "all green" 0 - "$chk_ok" "" "$run_ok"
case_decide "own check and own run are excluded" 0 - "$chk_ok,$chk_own" "" "$run_ok,$own_run"
case_decide "skipped and neutral are fine" 0 - \
    "$chk_ok,{\"name\":\"s\",\"status\":\"completed\",\"conclusion\":\"skipped\",\"details_url\":\"$ci_url\"},{\"name\":\"n\",\"status\":\"completed\",\"conclusion\":\"neutral\",\"details_url\":\"$ci_url\"}" \
    "" "$run_ok"
case_decide "a check still running" 1 "pending: check-run slow" \
    "$chk_ok,{\"name\":\"slow\",\"status\":\"in_progress\",\"conclusion\":null,\"details_url\":\"$ci_url\"}" "" "$run_ok"
case_decide "a queued check" 1 "pending: check-run q" \
    "$chk_ok,{\"name\":\"q\",\"status\":\"queued\",\"conclusion\":null,\"details_url\":\"$ci_url\"}" "" "$run_ok"
case_decide "a workflow run not finished" 1 "pending: workflow-run .github/workflows/trivy.yaml" \
    "$chk_ok" "" "$run_ok,{\"id\":300,\"path\":\".github/workflows/trivy.yaml\",\"status\":\"queued\",\"conclusion\":null}"
case_decide "a pending commit status" 1 "pending: status ext" \
    "$chk_ok" '{"context":"ext","state":"pending","created_at":"2026-01-01T00:00:01Z"}' "$run_ok"
case_decide "a commit status that went pending then success" 0 - \
    "$chk_ok" '{"context":"ext","state":"pending","created_at":"2026-01-01T00:00:01Z"},{"context":"ext","state":"success","created_at":"2026-01-01T00:00:09Z"}' "$run_ok"
case_decide "a failed commit status" 2 "failed: status ext" \
    "$chk_ok" '{"context":"ext","state":"failure","created_at":"2026-01-01T00:00:01Z"}' "$run_ok"
case_decide "a failed check" 2 "failed: check-run Trivy scan" \
    "$chk_ok,{\"name\":\"Trivy scan\",\"status\":\"completed\",\"conclusion\":\"failure\",\"details_url\":\"$ci_url\"}" "" "$run_ok"
case_decide "a cancelled check" 2 "failed: check-run c" \
    "$chk_ok,{\"name\":\"c\",\"status\":\"completed\",\"conclusion\":\"cancelled\",\"details_url\":\"$ci_url\"}" "" "$run_ok"
case_decide "a failed run from the push event" 2 "failed: workflow-run .github/workflows/lint.yaml" \
    "$chk_ok" "" "$run_ok,{\"id\":400,\"path\":\".github/workflows/lint.yaml\",\"status\":\"completed\",\"conclusion\":\"failure\",\"event\":\"push\"}"
case_decide "a failure wins over pending" 2 "pending: check-run slow" \
    "$chk_ok,{\"name\":\"slow\",\"status\":\"in_progress\",\"conclusion\":null,\"details_url\":\"$ci_url\"},{\"name\":\"bad\",\"status\":\"completed\",\"conclusion\":\"timed_out\",\"details_url\":\"$ci_url\"}" "" "$run_ok"
case_decide "a failing check of the own run is ignored" 0 - \
    "$chk_ok,{\"name\":\"auto-merge\",\"status\":\"completed\",\"conclusion\":\"failure\",\"details_url\":\"$own_url\"}" "" "$run_ok"
case_decide "a run id that only shares a prefix is not the own run" 2 "failed: check-run other" \
    "$chk_ok,{\"name\":\"other\",\"status\":\"completed\",\"conclusion\":\"failure\",\"details_url\":\"https://github.com/o/r/actions/runs/1000/job/9\"}" "" "$run_ok"
case_decide "required workflow absent" 1 "missing: workflow ci.yaml has no run" "" "" ""
case_decide "required workflow absent, other CI green" 1 "missing: workflow ci.yaml has no run" \
    "$chk_ok" "" "{\"id\":400,\"path\":\".github/workflows/lint.yaml\",\"status\":\"completed\",\"conclusion\":\"success\"}"
case_decide "required workflow only skipped" 1 "missing: workflow ci.yaml has no successful run" \
    "" "" "{\"id\":200,\"path\":\".github/workflows/ci.yaml\",\"status\":\"completed\",\"conclusion\":\"skipped\"}"
case_decide "required workflow path with a ref suffix" 0 - \
    "$chk_ok" "" "{\"id\":200,\"path\":\".github/workflows/ci.yaml@refs/heads/dependabot/x\",\"status\":\"completed\",\"conclusion\":\"success\"}"
case_decide "a similarly named workflow does not satisfy it" 1 "missing: workflow ci.yaml" \
    "" "" "{\"id\":200,\"path\":\".github/workflows/docker-ci.yaml\",\"status\":\"completed\",\"conclusion\":\"success\"}"
REQUIRED="ci.yaml lint.yaml" case_decide "two required workflows, one missing" 1 "missing: workflow lint.yaml" \
    "$chk_ok" "" "$run_ok"
REQUIRED="ci.yaml,lint.yaml" case_decide "two required workflows, comma separated" 0 - \
    "$chk_ok" "" "$run_ok,{\"id\":400,\"path\":\".github/workflows/lint.yaml\",\"status\":\"completed\",\"conclusion\":\"success\"}"
case_decide "nothing at all" 1 "missing" "" "" ""

# --- verify ---
sed -n '/# begin:verify$/,/# end:verify$/p' "$workflow" | sed -E 's/^ {10}//' >"$tmp/verify.py"
[ -s "$tmp/verify.py" ] || { echo "markers verify not found in $workflow"; exit 1; }
python3 -I "$(dirname "$0")/verify_test.py" "$tmp/verify.py" || fail "verify"

if [ "$failures" -ne 0 ]; then
    echo "$failures failure(s)"
    exit 1
fi
echo "all passed"

#!/usr/bin/env bash
# docker-release reads the gha layer cache scopes written by docker-check: both must compute the same key and scope.
set -euo pipefail

check=.github/workflows/docker-check.yaml
release=.github/workflows/docker-release.yaml

key_line() { grep -E '^ +key=\$\(printf ' "$1" | sed -E 's/^ +//'; }
# shellcheck disable=SC2016
scope_text() { grep -oE 'docker-check-\$key-\$target' "$1" | sort -u; }

check_key=$(key_line "$check")
release_key=$(key_line "$release")
[ -n "$check_key" ] || { echo "key computation not found in $check"; exit 1; }
[ "$check_key" = "$release_key" ] || { echo "key computations differ:"; echo "$check: $check_key"; echo "$release: $release_key"; exit 1; }
[ -n "$(scope_text "$check")" ] && [ "$(scope_text "$check")" = "$(scope_text "$release")" ] || { echo "scope names differ or are missing"; exit 1; }
# The release only reads: no cache-to may mention the docker-check scope
if grep -E 'cache-to.*docker-check' "$release"; then echo "docker-release must never write the docker-check scope"; exit 1; fi
echo "ok: docker-release and docker-check share the gha scope computation"

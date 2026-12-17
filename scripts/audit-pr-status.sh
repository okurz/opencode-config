#!/usr/bin/env bash
# Dump deterministic local branch and open PR state for the /pr-status audit.
set -euo pipefail

repo=""
while [ $# -gt 0 ]; do
	case "$1" in
	--repo)
		repo="${2:?--repo needs owner/repo}"
		shift 2
		;;
	*)
		printf 'unknown argument: %s\n' "$1" >&2
		exit 2
		;;
	esac
done

root="$(git rev-parse --show-toplevel 2>/dev/null || pwd)"
cd "$root"

if ! git fetch --all --prune >/dev/null 2>&1; then
	printf 'warning: git fetch --all --prune failed; using local refs\n' >&2
fi

if [ -z "$repo" ]; then
	url="$(git remote get-url origin 2>/dev/null || true)"
	repo="$(printf '%s' "$url" | sed -E 's#^(git@[^:]+:|https?://[^/]+/|ssh://[^/]+/)##; s#\.git$##')"
fi
if [ -z "$repo" ]; then
	printf 'cannot derive owner/repo from origin; pass --repo owner/repo\n' >&2
	exit 1
fi

printf '=== REPO ===\n%s\n' "$repo"
printf '=== LOCAL BRANCHES ===\n'
git for-each-ref \
	--format='%(refname:short)%09%(objectname:short)%09%(upstream:short)%09%(upstream:track)' \
	refs/heads
printf '=== OPEN PRS ===\n'
if ! gh pr list --repo "$repo" --state open --limit 100 \
	--json number,title,headRefName,headRefOid,headRepositoryOwner,baseRefName,mergeable,mergeStateStatus,reviewDecision,isDraft,updatedAt,url \
	--jq '.[] | [.number, .title, .headRefName, .headRefOid, (.headRepositoryOwner.login // ""), .baseRefName, .mergeable, .mergeStateStatus, .reviewDecision, .isDraft, .updatedAt, .url] | @tsv'; then
	printf 'warning: gh pr list failed\n' >&2
fi

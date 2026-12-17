---
description: Read-only audit of local branches vs open PRs — merge readiness, stale local tips, and the work needed per PR
agent: plan
---

Audit local branches against open PRs. Context: $ARGUMENTS

1. Run `~/.config/opencode/scripts/audit-pr-status.sh` through `ctx_execute` (shell). It fetches remotes and prints the origin repo, local branches with tracking state, and open PRs as TSV (`number title headRefName headRefOid headRepositoryOwner baseRefName mergeable mergeStateStatus reviewDecision isDraft updatedAt url`).
2. Detect working copy identity and sibling directories (e.g. `../oqa*`, worktree name, or branch tags like `oqa$N`); scope the audit to branches created from or active in this working copy, attributing sibling branches to their working tree rather than marking them orphan.
3. Match in-scope PRs to branches by exact `headRefName`, then fetch authoritative PR heads: `git fetch origin pull/<N>/head:pr-<N>` (fork refs can be stale; the PR ref is ground truth).
4. Derive per branch in `ctx_execute` (never read raw git output into context):
   - `git rev-parse --short <branch> <fork>/<branch> pr-<N>` — if fork remote == PR head != local, check commit message (`git log -1 --format=%s`) and timestamp: identical message with local newer is an unpushed local rebase; PR newer or message differs means the local tip is stale.
   - `git rev-list --count` in both directions; large counts on rebased branches are master commits, not real divergence.
   - `git merge-base --is-ancestor X Y && echo yes || echo no` — exit code 1 is the normal "no" answer; never let it abort the script.
   - Unmerged work: `git log --oneline origin/master..<branch>`; 0 commits means fully merged → branch deletion candidate.
5. For PRs not ready, collect blockers in `ctx_execute`: `gh pr view <N> --json statusCheckRollup,reviews` and report each check name/state plus CHANGES_REQUESTED comment `path: body[0:400]` (guard null `comments`).
6. State semantics: `DIRTY` = merge conflicts (rebase required); `UNSTABLE` = required checks not `SUCCESS`, and `COMPLETED` from workflow_dispatch runs counts as neutral — check the rollup before treating it as a real failure; `CLEAN` with as many approvals as `.mergify.yml` requires = finished, report "nothing to do" because the auto-merger owns the merge (a missing approval means waiting days for reviewers, never chasing them). Draft PRs additionally need a ready mark.
   - Focus on actionable code/test fixes (review feedback, test failures, or packaging failures resolvable by rebase). Do not prioritize PRs merely because they could be force-merged with bypass labels like `merge-fast`.
   - Distinguish genuine test/linter failures from outdated base packaging errors (e.g. OBS build failures caused by an old base commit missing recent spec fixes) or transient infrastructure glitches.
7. Output one table: `branch | PR | review | merge state | local↔PR head | next step`, plus rows for open PRs without a local branch and local branches without a PR. Give the exact sync command (`git reset --hard <fork>/<branch>` to discard, or `git push --force-with-lease <fork> <branch>` to publish local rebase). Read-only: propose, never mutate; to act on the result, hand the PR to `/pr-sweep`.

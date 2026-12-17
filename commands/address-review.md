---
description: Address PR/review comments and promote recurring lessons into rules or linters
---

Address review comments for the PR, reviewer, or comment URL: $ARGUMENTS

Goal: fix valid issues AND prevent recurring classes of issues. Load the `code-review` and `review-analysis` skills and follow these steps in order:

1. **Fetch**: For `#discussion_r(\d+)` URLs, run `gh api repos/:owner/:repo/pulls/comments/:id`. Otherwise fetch PR inline/review comments via `gh pr view` and `gh api` (filter by reviewer if specified).
2. **Evaluate**: Inspect `git log` and commit messages for original design context; critically evaluate each comment rather than assuming the reviewer is right.
3. **Analyze**: Use the `review-analysis` skill to classify each comment and formulate prevention proposals.
4. **Plan & Pause**: Track fixes and prevention proposals in `todowrite`. Present: (a) per-comment analysis and plan (implement or push back), (b) prevention proposals + target files, (c) draft thread replies. PAUSE AND WAIT for user approval before changing anything.
5. **Implement Fixes**: For each approved fix, apply with `edit`/`write`, run tests/lint (`make tidy` or equivalent), and commit with `git commit --fixup <commit_hash>`.
6. **Apply Preventions & Log**: Follow the `review-analysis` skill to edit configs and log to `~/.config/opencode/review-learnings.md`. For repo rules/linters, never mix into fixup commits—create an atomic commit (with linter tests) on a separate branch from `origin/HEAD`. Post no GitHub reply from this command: the follow-up loop (`pr-followup`, `/pr-watch`, `/pr-sweep --apply`) owns the reply once a fix is pushed.

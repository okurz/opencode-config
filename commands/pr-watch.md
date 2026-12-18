---
description: Watch an open PR for review feedback or CI changes and apply approved fixes until nothing is actionable
argument-hint: "[PR number, URL or branch] [--interval N] [--cycles N] [--auto] [--post-replies] [--no-pre-push-review]"
---

Follow up on an open pull request: $ARGUMENTS

Load the `pr-followup` skill and follow it. Resolve the target from `$ARGUMENTS` (number, URL, or the
current branch's PR via `gh pr view --json number,state,url`); default interval 120 s, default 20 cycles.

1. **Read**: Fetch the PR state and the handled-id cache, and list only actionable items since then. Report a merged or closed PR and stop.
2. **Wait**: If nothing is actionable, wait one interval inside a single `bash` call with an explicit `timeout`, then re-read; report one line per cycle naming `Esc` as the stop key, since aborting the run means stop — report the last known state, do not re-issue the wait, and let a later `/pr-watch` resume from the cache.
3. **Propose**: On an actionable event, evaluate it with the `code-review` skill and present the fix set, prevention findings and draft replies; pause for approval unless `--auto` was passed or `PR_SWEEP` marks an unattended session started by `/pr-sweep`.
4. **Apply**: Verify (repo tests, lint, coverage), run `/pre-push-review` over `origin/HEAD..HEAD` and resolve every `blocker`/`should-fix` (skip only for an empty diff or `--no-pre-push-review`), then commit and push. Post the thread reply only with `--post-replies` and only after `pr-reply-check --addressed` (plus `--source <message>` for a known quoted message) reports no `blocker`; otherwise write the body to `~/.cache/pr-followup/drafts/<owner>-<repo>-<n>.md` and report it: paste the body into the session message with the path as a pointer, since the reader does not open the file. Update the cache, and continue with step 1 while cycles and blockers remain.
5. **Report**: End with the PR URL, the cycles consumed and the single remaining blocker or "nothing to do". Name the resume command when the session stops short.

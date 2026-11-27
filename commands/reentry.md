---
description: Re-enter a stale session from its plan instead of its transcript
argument-hint: "[plan path or task]"
---

Read-only until I confirm. Task: $ARGUMENTS

1. Pick the plan: the given path, else the active plan in `$(git plans-dir)` that matches the current branch, else ask which one in one line.
2. Read only that plan, `git status` and the last 20 lines of `git log`; do not read session history, source or test logs.
3. Reply in at most 12 lines, these four rows:
   - `Goal:` the plan objective in one line.
   - `Last verified:` the last done step, or the last `## Gates` result you could confirm read-only.
   - `Next:` the single next commit unit.
   - `Blocked on you:` only when a gate, approval or human-only action is unresolved; omit the row otherwise.
4. Name the plan path you read. With no plan, say so in one line and propose writing one from the branch and `git status` instead of re-deriving state from the transcript.

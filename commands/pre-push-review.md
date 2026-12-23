---
description: Mandatory pre-push review of the current branch against the global review checklist, using a reviewer sub-agent by default
---

Perform a pre-push review of the current branch (`origin/HEAD..HEAD`).

Parse and strip optional `model=<fuzzy>` and `reviewer=<agent>` from `$ARGUMENTS`:
- If `reviewer=main`, run in the main session.
- If `model=<fuzzy>` is given: fuzzy-match against configured reviewer subagents or models in `~/.config/opencode/opencode.jsonc` (e.g. `hydrogen` -> `hydrogen-reviewer`, `deepseek` -> `deepseek-reviewer`).
- Otherwise use `reviewer=<agent>` if specified; with neither given, use `reviewer=deepseek-reviewer` (Helmcode `deepseek-v4.1-flash-1214`; pi: `pi -p --tools read,bash --model helmcode/deepseek-v4.1-flash-1214`).

1. Include the ticket/plan reference, measured symptom, and approval rows in the reviewer context when you have them.
2. Unless `reviewer=main`, launch the resolved reviewer sub-agent via `Task` (do not review in the main session) with prompt:
   `Read ~/.config/opencode/review-protocol.md and follow it strictly for origin/HEAD..HEAD, including the approach check. Read-only: do not apply fixes. Context: $ARGUMENTS`
3. Report the findings directly to the user.

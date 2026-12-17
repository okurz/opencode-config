---
description: Read-only audit of plan state in tasks/ cross-checked against git branches
agent: plan
---

Read-only audit of plans in `tasks/` (or `local/tasks/`) using the `AGENTS.md` layout semantics (root = active; `wip/`, `review/`, `completed/` = report filename/count only; `todo.md` = backlog). Context: $ARGUMENTS

1. Run `~/.config/opencode/scripts/audit-tasks.py` through `ctx_execute` (shell). It dumps the repo root, active plan metadata (`mtime`, size, `Status:`), empty files, subdir counts, git branches, and tracked paths matching active plan IDs/tokens.
2. Evaluate steps 3–4 ONLY for active plans from the script's ACTIVE list. Read each plan for progress signals (`[x]` vs `[ ]`, Progress/Results/Status/DONE/WIP sections, `## Blocked` rows).
3. Cross-check active plans against the script's git state:
   - Match branches by exact `feature/NNN_` prefix (NOT substring, as ticket IDs like `poo203217` embed numbers; mark slug-token matches as approximate).
   - Check whether each branch is MERGED into `HEAD` (`git merge-base --is-ancestor` via `ctx_execute`) and whether plan acceptance artifacts exist in the script's TRACKED MATCHES.
   - Run each `## Blocked` verification command read-only (`gh`, `git merge-base`) and report the gate as `met`/`unmet`.
4. Output a table of active plans (`task+ticket | mtime | plan status | blocked gate | branch state + head | verdict`), one count line per subdir, and flag inconsistencies (done in root, duplicate `NNN` prefixes, empty files, unmerged follow-up branches, gate marked `met` in the plan while the verification command says otherwise).
5. Propose `source -> target` moves (noting prefix collisions that auto-resolve vs. content duplicates requiring manual merge due to the no-delete rule). Do NOT move/edit anything; run `/tasks-apply` only after user approval.

---
name: customize-opencode
description: Use when editing opencode's own configuration (opencode.jsonc, AGENTS.md, commands, skills, agents, prompts, review files) or the mirrored pi prompts and skills.
---

# Editing opencode's own configuration

## Layout

- `opencode.jsonc`: providers, plugins, permissions, agents. JSONC comments start with `//`.
- `AGENTS.md`: global constraints and agent guidelines, shared with pi through a symlink.
- `commands/<name>.md`: slash prompts; frontmatter `description`, body is the prompt with `$ARGUMENTS`.
- `skills/customize-opencode/SKILL.md`: the only skill in this repository, because it documents this layout. Topic skills live in `~/local/agent-skills` (see below).
- `agents/<name>.md`: subagents; `prompts/*.txt`: prompts referenced by `agent` entries in `opencode.jsonc`.
- `review-checklist.md`, `review-protocol.md`, `review-learnings.md`: review rules referenced by command prompts.

## Skills and mirroring to pi

Topic skills live in [okurz/agent-skills](https://github.com/okurz/agent-skills), checked out at `~/local/agent-skills`;
edit them there. opencode and pi both scan `~/.agents/skills`, so nothing is mirrored: `~/.agents/skills/okurz`
links that checkout and `~/.agents/skills/customize-opencode` links `skills/customize-opencode` here. opencode V1
reads flat links in `~/.config/opencode-1/opencode/skills`; `~/local/agent-skills/scripts/sync-vendor-skills.sh` refreshes both.

`~/.pi/agent/prompts/*.md` mirrors `~/.config/opencode/commands/*.md` as the same file. Edit only the opencode
side, verify the mirror, and link any missing one:

```
for f in ~/.config/opencode/commands/*.md; do n=$(basename $f); cmp -s $f ~/.pi/agent/prompts/$n || ln -f $f ~/.pi/agent/prompts/$n; done
```

Never edit a `~/.pi/agent` copy as an independent file.

## Validation

- Frontmatter: parse the `---` block with python `yaml.safe_load`; skills need `name` equal to their directory, commands a non-empty `description`.
- `opencode.jsonc`: drop lines whose stripped content starts with `//`, then `json.loads`.
- Skill references (`Load … the <name> skill`) must resolve to a `SKILL.md` under `skills/`, `~/local/agent-skills/skills/`
  or `~/.agents/skills/`; check `grep -rho 'the [a-z-]* skill' ~/.config/opencode/commands | sort -u` against those trees.
- Skill discovery is cached per process: after adding, moving or editing a skill run `opencode service restart`,
  then `opencode api GET /api/skill` (an empty list right after a start means the scan is pending, so query again),
  and start a new pi session or `/reload`. Both follow a symlinked skill directory and recurse into it, so
  `~/.agents/skills/okurz -> ~/local/agent-skills/skills` needs no extra entry.
- `~/.config/opencode` and `~/bin` are git repos: commit with the `git-workflow` skill, then run `gitlint`.

## Constraints

Preserve existing `AGENTS.md` constraints unless asked to remove them, never delete config files, and keep commands free of rules duplicated in skills.

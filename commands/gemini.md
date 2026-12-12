---
description: Delegate one read-only task to the official Gemini CLI (Code Assist seat quota)
argument-hint: "<task>"
---

`$ARGUMENTS` is the complete task for Gemini. Call the tool `gemini_delegate` once with
`task: "$ARGUMENTS"`, then return its output verbatim and add nothing to it.

The turn is read-only: Gemini may read this repository but cannot edit it or run commands. If the
tool fails, return its error verbatim and stop; never invent an answer. The Gemini session follows
this opencode session, so a follow-up `/gemini` keeps its context. Pass `model: "<id>"` to pick a
specific Gemini model.

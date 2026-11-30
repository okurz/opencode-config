# Elevated-risk checklist (unapproved CI)

Read when the head's CI is not green. Each item is a question; a "yes" is a finding or a `not verified (no execution)` line,
never a reason to skip the review. Nothing here runs PR code: read the files and cite what you read.

## Workflows and automation

- Does a changed workflow (`.github/workflows/*`, `.github/actions/*`) widen `permissions:`, read `secrets.*`, or
  add `pull_request_target`, `workflow_run`, or `runs-on: self-hosted`?
- Does a third-party action use a tag instead of a commit SHA, or was a pinned SHA swapped?
- Does a `run:` step in a changed or new workflow execute content from the PR (checkout of the head, `${{ github.event.* }}`
  interpolated into a shell, a script the PR adds)?

## Code that executes on install or on test

- Does a change touch a build or install hook: `pyproject.toml` build backend, `setup.py`, `setup.cfg`, root `conftest.py`,
  `tox.ini`, `noxfile.py`, a pytest or tox plugin, a `Makefile` target that CI calls?
- Does a dependency source change (`uv.lock` source URL, a git dependency, a new index) or add a package with an install hook?
- Does a test or fixture make network calls, read credentials, or write outside its temp directory?

## Reporting

- Each item above that the diff cannot settle is `not verified (no execution)` in the report, with the file and line
  you read, and it does not block a `COMMENT` or a finding that the read does establish.

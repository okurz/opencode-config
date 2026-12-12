#!/usr/bin/env python3
"""Delegate one task to the official Gemini CLI on the Code Assist seat.

The Gemini CLI is the only client that talks to Google, which keeps the seat
licence intact; this helper only drives it and keeps one Gemini session per
opencode session so the context is not re-sent on every delegation.

Read-only turns run in the project itself. Turns that may edit run in a
throwaway git worktree, so the checkout keeps opencode as its only writer and
the resulting diff comes back with the answer.
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import uuid
from contextlib import contextmanager
from pathlib import Path

EXIT_SESSION_MISSING = 42
EXIT_UNTRUSTED = 55
DEFAULT_TIMEOUT = 600
SESSION_NAMESPACE = uuid.uuid5(uuid.NAMESPACE_URL, "opencode-gemini-delegate")
STALE_CREDENTIALS = ("GEMINI_API_KEY", "GOOGLE_API_KEY", "GOOGLE_CLOUD_PROJECT")
READ_ONLY_MODE = "plan"
EDIT_MODE = "auto_edit"


class DelegateError(RuntimeError):
    """Raised when the delegated turn produced no usable answer."""


def resolve_binary():
    override = os.environ.get("GEMINI_DELEGATE_BIN")
    if override:
        return override
    installed = Path.home() / ".npm-packages" / "bin" / "gemini"
    if installed.exists():
        return str(installed)
    found = shutil.which("gemini")
    if found is None:
        raise DelegateError("gemini CLI not found, set GEMINI_DELEGATE_BIN")
    return found


def session_id(key):
    return str(uuid.uuid5(SESSION_NAMESPACE, key))


def clean_env(base=None):
    env = dict(os.environ if base is None else base)
    for name in STALE_CREDENTIALS:
        env.pop(name, None)
    return env


def build_args(task, model, sid, resume, allow_edits=False):
    args = [
        resolve_binary(),
        "--skip-trust",
        "--approval-mode",
        EDIT_MODE if allow_edits else READ_ONLY_MODE,
        "--output-format",
        "json",
    ]
    if model:
        args += ["--model", model]
    args += ["--resume", sid] if resume else ["--session-id", sid]
    return args + ["--prompt", task]


def invoke(args, cwd, timeout):
    try:
        return subprocess.run(
            args,
            cwd=cwd,
            env=clean_env(),
            capture_output=True,
            text=True,
            timeout=timeout,
            stdin=subprocess.DEVNULL,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise DelegateError(f"gemini did not answer within {timeout}s") from exc
    except FileNotFoundError as exc:
        raise DelegateError(f"cannot run {args[0]}: {exc}") from exc


def classify(returncode, stderr):
    if returncode == 0:
        return None
    text = stderr or ""
    if returncode == EXIT_SESSION_MISSING and "Error resuming session" in text:
        return "missing_session"
    if returncode == EXIT_SESSION_MISSING and "already exists" in text:
        return "existing_session"
    if returncode == EXIT_UNTRUSTED or "not running in a trusted directory" in text:
        return "untrusted"
    return "failed"


def parse(stdout):
    try:
        payload = json.loads(stdout)
    except json.JSONDecodeError as exc:
        raise DelegateError(
            f"gemini returned no usable JSON: {stdout.strip()[:200]!r}"
        ) from exc
    if not isinstance(payload.get("response"), str):
        raise DelegateError("gemini reply carried no text")
    return payload


def git(args, cwd):
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def repository_root(cwd):
    result = git(["rev-parse", "--show-toplevel"], cwd)
    top = result.stdout.strip()
    if result.returncode != 0 or not top:
        raise DelegateError(
            f"{cwd} is not a git repository, so edits have nowhere to land"
        )
    return Path(top)


@contextmanager
def scratch_worktree(root):
    path = Path(tempfile.mkdtemp(prefix="gemini-delegate-"))
    added = git(["worktree", "add", "--detach", str(path), "HEAD"], root)
    if added.returncode != 0:
        shutil.rmtree(path, ignore_errors=True)
        raise DelegateError(f"cannot start a worktree: {added.stderr.strip()[:200]}")
    try:
        yield path
    finally:
        git(["worktree", "remove", "--force", str(path)], root)
        shutil.rmtree(path, ignore_errors=True)


def collect_changes(path):
    git(["add", "-A"], path)
    diff = git(["diff", "--cached", "--no-color"], path).stdout
    if not diff:
        return {"changed_files": [], "diff": "", "patch": None}
    handle, name = tempfile.mkstemp(prefix="gemini-delegate-", suffix=".patch")
    os.close(handle)
    Path(name).write_text(diff, encoding="utf-8")
    return {
        "changed_files": git(
            ["diff", "--cached", "--name-status"], path
        ).stdout.splitlines(),
        "diff": diff,
        "patch": name,
    }


def run_turn(task, model, sid, workdir, timeout, allow_edits):
    result = invoke(build_args(task, model, sid, True, allow_edits), workdir, timeout)
    resumed = True
    if classify(result.returncode, result.stderr) == "missing_session":
        result = invoke(
            build_args(task, model, sid, False, allow_edits), workdir, timeout
        )
        resumed = False
    verdict = classify(result.returncode, result.stderr)
    if verdict == "existing_session":
        raise DelegateError(f"gemini session {sid} exists but could not be resumed")
    if verdict == "untrusted":
        raise DelegateError(
            "gemini refuses this directory as untrusted despite --skip-trust"
        )
    if verdict:
        raise DelegateError(
            f"gemini failed ({result.returncode}): {(result.stderr or '').strip()[:400]}"
        )
    return parse(result.stdout), resumed


def delegate(
    task,
    model=None,
    key="default",
    cwd=None,
    timeout=DEFAULT_TIMEOUT,
    allow_edits=False,
):
    sid = session_id(key)
    workdir = Path(cwd or os.getcwd())
    if not allow_edits:
        payload, resumed = run_turn(task, model, sid, workdir, timeout, False)
        edits = None
    else:
        root = repository_root(workdir)
        with scratch_worktree(root) as scratch:
            payload, resumed = run_turn(task, model, sid, scratch, timeout, True)
            edits = collect_changes(scratch)
    return {
        "response": payload["response"],
        "session_id": payload.get("session_id", sid),
        "model": model or payload.get("model"),
        "resumed": resumed,
        "edits": edits,
        "stats": payload.get("stats"),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--task", required=True, help="prompt handed to the Gemini CLI")
    parser.add_argument("--model", help="Gemini model for the delegated turn")
    parser.add_argument(
        "--session-key", default="default", help="stable key for the Gemini session"
    )
    parser.add_argument("--cwd", help="directory the delegated turn runs in")
    parser.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT)
    parser.add_argument(
        "--allow-edits",
        action="store_true",
        help="let the turn edit a throwaway worktree and return the diff",
    )
    args = parser.parse_args(argv)
    try:
        answer = delegate(
            args.task,
            args.model,
            args.session_key,
            args.cwd,
            args.timeout,
            args.allow_edits,
        )
    except DelegateError as exc:
        json.dump({"error": str(exc)}, sys.stderr)
        sys.stderr.write("\n")
        return 2
    json.dump(answer, sys.stdout)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())

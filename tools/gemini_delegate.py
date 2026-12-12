#!/usr/bin/env python3
"""Delegate one read-only task to the official Gemini CLI on the Code Assist seat.

The Gemini CLI is the only client that talks to Google, which keeps the seat
licence intact; this helper only drives it and keeps one Gemini session per
opencode session so the context is not re-sent on every delegation.
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import uuid
from pathlib import Path

EXIT_SESSION_MISSING = 42
EXIT_UNTRUSTED = 55
DEFAULT_TIMEOUT = 600
SESSION_NAMESPACE = uuid.uuid5(uuid.NAMESPACE_URL, "opencode-gemini-delegate")
STALE_CREDENTIALS = ("GEMINI_API_KEY", "GOOGLE_API_KEY", "GOOGLE_CLOUD_PROJECT")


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


def build_args(task, model, sid, resume):
    args = [
        resolve_binary(),
        "--skip-trust",
        "--approval-mode",
        "plan",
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


def delegate(task, model=None, key="default", cwd=None, timeout=DEFAULT_TIMEOUT):
    sid = session_id(key)
    workdir = cwd or os.getcwd()
    result = invoke(build_args(task, model, sid, resume=True), workdir, timeout)
    resumed = True
    if classify(result.returncode, result.stderr) == "missing_session":
        result = invoke(build_args(task, model, sid, resume=False), workdir, timeout)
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
    payload = parse(result.stdout)
    return {
        "response": payload["response"],
        "session_id": payload.get("session_id", sid),
        "model": model or payload.get("model"),
        "resumed": resumed,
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
    args = parser.parse_args(argv)
    try:
        answer = delegate(
            args.task, args.model, args.session_key, args.cwd, args.timeout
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

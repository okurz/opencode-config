#!/usr/bin/env python3
"""Dump deterministic plan and git state for the /tasks-status audit."""

import argparse
import datetime
import subprocess
import sys
from pathlib import Path


def git(root, *args):
    result = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True)
    return result.stdout.rstrip() if result.returncode == 0 else ""


def plan_metadata(path):
    stat = path.stat()
    mtime = datetime.datetime.fromtimestamp(stat.st_mtime, tz=datetime.timezone.utc)
    status = ""
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith("Status:"):
            status = line.split(":", 1)[1].strip()
            break
    return mtime.strftime("%Y-%m-%dT%H:%M:%SZ"), stat.st_size, status


def plan_tokens(name):
    tokens = [token for token in name.split("_") if len(token) >= 4]
    prefix = name.split("_", 1)[0]
    if prefix.isdigit():
        tokens.append(prefix)
    return tokens


def report_tasks(root, relative):
    directory = root / relative
    print(f"=== TASKS [{relative}] ===")
    if not directory.is_dir():
        print("absent")
        return []
    active = sorted(
        path
        for path in directory.glob("*.md")
        if path.is_file() and path.name != "todo.md"
    )
    print(f"ACTIVE\t{len(active)}")
    for path in active:
        mtime, size, status = plan_metadata(path)
        print(f"{path.name}\t{mtime}\t{size}\t{status}")
    empty = [
        str(path.relative_to(root))
        for path in sorted(directory.rglob("*"))
        if path.is_file() and path.stat().st_size == 0
    ]
    print(f"EMPTY\t{len(empty)}")
    for path in empty:
        print(path)
    for subdir in ("wip", "review", "completed"):
        count = (
            sum(1 for path in (directory / subdir).glob("*.md") if path.is_file())
            if (directory / subdir).is_dir()
            else 0
        )
        print(f"SUBDIR\t{subdir}\t{count}")
    return active


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default=".", help="repository root (default: cwd)")
    args = parser.parse_args()
    root = Path(args.root).resolve()

    print("=== REPO ===")
    print(git(root, "rev-parse", "--show-toplevel") or str(root))

    active = []
    for relative in ("tasks", "local/tasks"):
        active += report_tasks(root, relative)

    print("=== GIT BRANCHES ===")
    branches = git(
        root,
        "for-each-ref",
        "--format=%(refname)\t%(objectname:short)\t%(upstream:short)",
        "refs/heads",
        "refs/remotes",
    )
    print(branches or "(no branches)")

    print("=== GIT TRACKED MATCHES ===")
    tokens = sorted({token for path in active for token in plan_tokens(path.stem)})
    tracked = git(root, "ls-files", "-z")
    if tracked:
        matches = set()
        for path in tracked.split("\0"):
            if not path:
                continue
            if path.startswith(("tasks/", "local/tasks/")):
                matches.add(path)
            elif any(
                token in Path(path).name or f"/{token}" in f"/{path}"
                for token in tokens
            ):
                matches.add(path)
        for path in sorted(matches):
            print(path)
    if not tokens:
        print("(no active plans)")

    return 0


if __name__ == "__main__":
    sys.exit(main())

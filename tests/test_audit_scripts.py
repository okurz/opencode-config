import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
AUDIT_TASKS = ROOT / "scripts" / "audit-tasks.py"
AUDIT_PR = ROOT / "scripts" / "audit-pr-status.sh"


def executable(path, body):
    path.write_text(body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


def test_audit_tasks_reports_plans_branches_and_matching_files(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    subprocess.run(
        ["git", "-C", str(tmp_path), "config", "user.email", "t@example.com"],
        check=True,
    )
    subprocess.run(["git", "-C", str(tmp_path), "config", "user.name", "T"], check=True)
    tasks = tmp_path / "tasks"
    (tasks / "wip").mkdir(parents=True)
    (tasks / "006_review_cleanup.md").write_text(
        "# plan\n\nStatus: active\n", encoding="utf-8"
    )
    (tasks / "todo.md").write_text("- item\n", encoding="utf-8")
    (tasks / "wip" / "empty.md").write_text("", encoding="utf-8")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "006_artifact.txt").write_text("result\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(tmp_path), "add", "."], check=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(tmp_path),
            "-c",
            "commit.gpgsign=false",
            "commit",
            "-qm",
            "init",
        ],
        check=True,
    )
    subprocess.run(
        ["git", "-C", str(tmp_path), "branch", "feature/006_review_cleanup"], check=True
    )

    result = subprocess.run(
        [sys.executable, str(AUDIT_TASKS), "--root", str(tmp_path)],
        check=True,
        capture_output=True,
        text=True,
    )
    out = result.stdout
    assert "=== TASKS [tasks] ===" in out
    assert "006_review_cleanup.md" in out
    assert "\tactive\n" in out
    assert "EMPTY\t1" in out
    assert "tasks/wip/empty.md" in out
    assert "SUBDIR\twip\t1" in out
    assert "feature/006_review_cleanup" in out
    assert "docs/006_artifact.txt" in out
    active_section = out.split("=== TASKS [tasks] ===", 1)[1].split("EMPTY\t", 1)[0]
    assert "todo.md" not in active_section


def test_audit_tasks_handles_missing_tasks_directory(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    result = subprocess.run(
        [sys.executable, str(AUDIT_TASKS), "--root", str(tmp_path)],
        check=True,
        capture_output=True,
        text=True,
    )
    assert "absent" in result.stdout


@pytest.fixture
def fake_bin(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    executable(
        bin_dir / "git",
        """#!/usr/bin/env bash
case "$1" in
  rev-parse) printf '%s\\n' "$PWD" ;;
  fetch) exit 0 ;;
  remote) printf 'git@github.com:owner/repo.git\\n' ;;
  for-each-ref) printf 'main\\tabc1234\\torigin/main\\t[behind 1]\\n' ;;
  *) exit 1 ;;
esac
""",
    )
    executable(
        bin_dir / "gh",
        """#!/usr/bin/env bash
printf '7\\tTitle\\tfeature/x\\tdef5678\\towner\\tmain\\tMERGEABLE\\tCLEAN\\tAPPROVED\\tfalse\\t2026-12-17T10:00:00Z\\thttps://example.invalid/pr/7\\n'
""",
    )
    return bin_dir


def test_audit_pr_status_prints_branches_and_tsv_prs(tmp_path, fake_bin):
    env = dict(os.environ, PATH=f"{fake_bin}:{os.environ['PATH']}")
    result = subprocess.run(
        ["bash", str(AUDIT_PR)],
        cwd=tmp_path,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )
    out = result.stdout
    assert "=== REPO ===\nowner/repo" in out
    assert "main\tabc1234\torigin/main\t[behind 1]" in out
    assert "7\tTitle\tfeature/x" in out


def test_audit_pr_status_accepts_repo_override(tmp_path, fake_bin):
    env = dict(os.environ, PATH=f"{fake_bin}:{os.environ['PATH']}")
    result = subprocess.run(
        ["bash", str(AUDIT_PR), "--repo", "alt/repo"],
        cwd=tmp_path,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )
    assert "=== REPO ===\nalt/repo" in result.stdout

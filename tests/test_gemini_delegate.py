"""Keep the Gemini delegate on the official CLI, the seat session and read-only mode."""

import importlib.util
import json
import subprocess
import uuid
from pathlib import Path

import pytest

TOOL = Path(__file__).resolve().parent.parent / "tools" / "gemini_delegate.py"


def make_repository(path):
    def git(*args):
        subprocess.run(
            ["git", *args], cwd=path, check=True, capture_output=True, text=True
        )

    git("init", "-q")
    git(
        "-c",
        "user.email=delegate@example.com",
        "-c",
        "user.name=delegate",
        "-c",
        "commit.gpgsign=false",
        "commit",
        "--allow-empty",
        "-qm",
        "init",
    )
    return path


def writing_invoke(gd, monkeypatch, writer):
    roots = []

    def invoke(args, cwd, timeout):
        roots.append(Path(cwd))
        writer(Path(cwd))
        return answer()

    monkeypatch.setattr(gd, "invoke", invoke)
    return roots


@pytest.fixture(scope="module")
def gd():
    spec = importlib.util.spec_from_file_location("gemini_delegate", TOOL)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def completed(returncode=0, stdout="", stderr=""):
    return subprocess.CompletedProcess(
        args=["gemini"], returncode=returncode, stdout=stdout, stderr=stderr
    )


def answer(text="OK", session="sess-1"):
    return completed(
        stdout=json.dumps({"response": text, "session_id": session, "model": "m"})
    )


class Recorder:
    def __init__(self, gd, monkeypatch, replies):
        self.calls = []
        self.replies = list(replies)
        monkeypatch.setattr(gd, "invoke", self.invoke)

    def invoke(self, args, cwd, timeout):
        self.calls.append(list(args))
        return self.replies.pop(0)


def test_new_session_is_created_when_no_gemini_session_exists(gd, monkeypatch):
    recorder = Recorder(
        gd,
        monkeypatch,
        [
            completed(
                returncode=42,
                stderr='Error resuming session: Invalid session identifier "x".',
            ),
            answer(),
        ],
    )

    result = gd.delegate("say OK", key="ses_a")

    assert result["response"] == "OK"
    assert result["resumed"] is False
    assert len(recorder.calls) == 2
    assert "--session-id" in recorder.calls[1]
    assert "--resume" in recorder.calls[0]


def test_follow_up_turns_resume_the_same_gemini_session(gd, monkeypatch):
    recorder = Recorder(gd, monkeypatch, [answer("one"), answer("two")])

    first = gd.delegate("first", key="ses_a")
    second = gd.delegate("second", key="ses_a")

    assert first["resumed"] is True
    assert second["resumed"] is True
    session = gd.session_id("ses_a")
    assert recorder.calls[0][recorder.calls[0].index("--resume") + 1] == session
    assert recorder.calls[1][recorder.calls[1].index("--resume") + 1] == session


def test_the_prompt_of_each_turn_reaches_the_cli(gd, monkeypatch):
    recorder = Recorder(gd, monkeypatch, [answer()])

    gd.delegate("summarise the diff", key="ses_a")

    call = recorder.calls[0]
    assert call[call.index("--prompt") + 1] == "summarise the diff"


def test_delegated_turns_are_read_only_and_structured(gd, monkeypatch):
    recorder = Recorder(gd, monkeypatch, [answer()])

    gd.delegate("look at this", key="ses_a")

    call = recorder.calls[0]
    assert call[call.index("--approval-mode") + 1] == "plan"
    assert call[call.index("--output-format") + 1] == "json"
    assert "--skip-trust" in call


def test_an_existing_session_that_cannot_be_resumed_is_reported(gd, monkeypatch):
    Recorder(
        gd, monkeypatch, [completed(returncode=42, stderr="session already exists")]
    )

    with pytest.raises(gd.DelegateError, match="could not be resumed"):
        gd.delegate("x", key="ses_a")


def test_a_missing_credential_is_not_taken_from_the_environment(gd, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "stale-key")
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "stale-project")
    recorded = {}

    def fake_run(args, **kwargs):
        recorded.update(kwargs["env"])
        return answer()

    monkeypatch.setattr(gd.subprocess, "run", fake_run)

    gd.delegate("x", key="ses_a")

    assert "GEMINI_API_KEY" not in recorded
    assert "GOOGLE_CLOUD_PROJECT" not in recorded
    assert recorded.get("HOME")


def test_a_hung_cli_is_reported_as_a_timeout(gd, monkeypatch):
    def fake_run(args, **kwargs):
        raise subprocess.TimeoutExpired(cmd=args[0], timeout=7)

    monkeypatch.setattr(gd.subprocess, "run", fake_run)

    with pytest.raises(gd.DelegateError, match="within 7s"):
        gd.delegate("x", key="ses_a", timeout=7)


def test_an_unparseable_reply_is_rejected(gd, monkeypatch):
    Recorder(gd, monkeypatch, [completed(stdout="not json at all")])

    with pytest.raises(gd.DelegateError, match="no usable JSON"):
        gd.delegate("x", key="ses_a")


def test_a_missing_cli_binary_is_reported(gd, monkeypatch):
    monkeypatch.setattr(gd, "resolve_binary", lambda: "/nonexistent/gemini")

    with pytest.raises(gd.DelegateError, match="cannot run"):
        gd.delegate("x", key="ses_a")


def test_an_untrusted_directory_is_reported(gd, monkeypatch):
    Recorder(
        gd,
        monkeypatch,
        [completed(returncode=55, stderr="not running in a trusted directory")],
    )

    with pytest.raises(gd.DelegateError, match="untrusted"):
        gd.delegate("x", key="ses_a")


def test_session_ids_are_stable_per_opencode_session(gd):
    assert gd.session_id("ses_a") == gd.session_id("ses_a")
    assert gd.session_id("ses_a") != gd.session_id("ses_b")
    assert uuid.UUID(gd.session_id("ses_a")).version == 5


def test_the_cli_prints_the_answer_as_json(gd, monkeypatch, capsys):
    monkeypatch.setattr(
        gd, "delegate", lambda *a, **kw: {"response": "OK", "resumed": True}
    )

    assert gd.main(["--task", "say OK", "--session-key", "ses_a"]) == 0
    assert json.loads(capsys.readouterr().out)["response"] == "OK"


def test_the_cli_reports_failures_on_stderr(gd, monkeypatch, capsys):
    def boom(*a, **kw):
        raise gd.DelegateError("gemini failed (1): nope")

    monkeypatch.setattr(gd, "delegate", boom)

    assert gd.main(["--task", "say OK"]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "nope" in json.loads(captured.err)["error"]


def test_edits_land_in_a_throwaway_worktree(gd, monkeypatch, tmp_path):
    repo = make_repository(tmp_path)
    roots = writing_invoke(
        gd, monkeypatch, lambda worktree: (worktree / "new.txt").write_text("hi")
    )

    result = gd.delegate("add new.txt", key="ses_a", cwd=repo, allow_edits=True)

    assert roots[0] != repo
    assert not (repo / "new.txt").exists()
    assert gd.git(["status", "--porcelain"], repo).stdout == ""
    assert result["edits"]["changed_files"] == ["A\tnew.txt"]
    assert "new.txt" in result["edits"]["diff"]
    assert Path(result["edits"]["patch"]).exists()
    assert not roots[0].exists()


def test_a_failed_edit_turn_leaves_no_worktree_behind(gd, monkeypatch, tmp_path):
    repo = make_repository(tmp_path)
    Recorder(gd, monkeypatch, [completed(returncode=1, stderr="boom")])

    with pytest.raises(gd.DelegateError, match="boom"):
        gd.delegate("x", key="ses_a", cwd=repo, allow_edits=True)

    assert gd.git(["status", "--porcelain"], repo).stdout == ""
    assert len(gd.git(["worktree", "list"], repo).stdout.splitlines()) == 1


def test_edits_without_a_repository_are_refused(gd, tmp_path):
    with pytest.raises(gd.DelegateError, match="not a git repository"):
        gd.delegate("x", key="ses_a", cwd=tmp_path, allow_edits=True)


def test_only_edit_turns_leave_read_only_mode(gd, monkeypatch, tmp_path):
    repo = make_repository(tmp_path)
    recorder = Recorder(gd, monkeypatch, [answer(), answer()])

    gd.delegate("x", key="ses_a", cwd=repo)
    gd.delegate("x", key="ses_a", cwd=repo, allow_edits=True)

    modes = [call[call.index("--approval-mode") + 1] for call in recorder.calls]
    assert modes == ["plan", "auto_edit"]


def test_an_edit_turn_without_changes_reports_an_empty_diff(gd, monkeypatch, tmp_path):
    repo = make_repository(tmp_path)
    Recorder(gd, monkeypatch, [answer()])

    result = gd.delegate("x", key="ses_a", cwd=repo, allow_edits=True)

    assert result["edits"] == {"changed_files": [], "diff": "", "patch": None}

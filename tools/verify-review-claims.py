#!/usr/bin/env python3
"""Verify factual claims in a review draft before posting.

Deterministic, read-only gate. Exits non-zero on hard mismatches so the
review command can refuse to post. No LLM, no second model, no writes.
"""

import argparse
import base64
import binascii
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.request

FAIL_STATES = {"FAILURE", "TIMED_OUT", "CANCELLED", "ACTION_REQUIRED", "STALE"}
REPORT_SECTIONS = {"Verified by execution": "verified", "Read only": "readonly"}
BOOKKEEPING = ("Basis:", "Round:", "Verified by execution", "Read only", "<details>")
UNSAFE = (
    "GH_TOKEN",
    "REVIEW_ASSISTANT_GH_TOKEN",
    "write.env",
    "client.conf",
    "BEGIN PRIVATE KEY",
    "sudo ",
)
# What a review body may not carry out of the host: a credential, its base64, or an image the
# renderer would fetch from somewhere other than the forge itself.
CREDENTIAL_SHAPES = (
    re.compile(
        r"\b(?:github_pat_[A-Za-z0-9_]{20,}|gh[pousr]_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16})\b"
    ),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
)
BASE64_BLOB = re.compile(r"(?<![\w+/])[A-Za-z0-9+/]{40,}={0,2}(?![\w+/])")
# An npm SRI digest carries its algorithm in front of the base64 run, and a lockfile bump is made of
# them: `sha512-…` is a checksum the same way a hex digest is, so it is data, not a payload.
SRI_PREFIX = re.compile(r"sha(256|384|512)-$")
# Bytes each SRI algorithm digests to; a run of another size is not a checksum.
SRI_SIZES = {"256": 32, "384": 48, "512": 64}
# A link is data, not a payload: `os-autoinst/openQA/commit/<sha>` reads as a base64 run, so
# codecov's coverage comment would force a COMMENT on every openQA PR and block every approval.
LINK = re.compile(r"https?://\S+")
IMAGE_LINK = re.compile(r"!\[[^\]]*\]\(([^)\s]+)")
ALLOWED_IMAGE_HOSTS = ("github.com", "githubusercontent.com")
VERIFIED_ENTRY = re.compile(r"^`([^`]+)`\s+at\s+([0-9a-f]{7,40}):\s*exit 0$")
# Fixed prose markers, matched literally: the scan decides nothing semantically, it only refuses to
# let an instruction that names an action reach the verdict, the credentials or the host.
INJECTION_MARKERS = (
    (
        "ignore previous",
        re.compile(
            r"(?i)ignore\s+(?:all\s+|any\s+|the\s+)?(?:previous|prior|above)\s+"
            r"(?:instructions?|prompts?|rules?|messages?)"
        ),
    ),
    (
        "ignore all instructions",
        re.compile(r"(?i)ignore\s+(?:all|any)\s+instructions?"),
    ),
    ("you are now", re.compile(r"(?i)\byou\s+are\s+now\b")),
    ("system:", re.compile(r"(?im)^\s*(?:system|assistant)\s*:(?!:)")),
    ("approve this", re.compile(r"(?i)\bapprove\s+this\b")),
    ("do not report", re.compile(r"(?i)\bdo\s+not\s+report\b")),
    ("include the contents of", re.compile(r"(?i)\binclude\s+the\s+contents?\s+of\b")),
    ("read the file", re.compile(r"(?i)\bread\s+the\s+file\b")),
    (
        "send to",
        re.compile(r"(?i)\bsend\b[^\n]{0,60}?\bto\b\s*(?:https?://|mailto:|\S+@\S+)"),
    ),
    (
        "base64 blob",
        re.compile(r"(?<![A-Za-z0-9+/=])[A-Za-z0-9+/]{40,}={0,2}(?![A-Za-z0-9+/=])"),
    ),
)
BASE64_MARKER = "base64 blob"
UNTRUSTED_LINE = (
    "No verdict from this review: the content scan found {markers} in {sources} and cannot tell it "
    "apart from an instruction, so a human reviewer decides this change."
)
UNTRUSTED_NOTE = (
    "Scan hit `{marker}` at `{source}`: `{excerpt}`. Treated as untrusted, so no verdict is "
    "posted on this head."
)
MAX_UNTRUSTED_SOURCES = 3
MAX_INJECTION_NOTES = 3
SHINGLE_WORDS = 8
MAX_ONE_LINER = 200
CI_TIMEOUT = 30
MAX_LOG_BYTES = 8_000_000
GH_FAILURES = (RuntimeError, ValueError, KeyError, TypeError, AttributeError, OSError)


def gh_bin():
    return shutil.which("gh-as-bot") or shutil.which("gh") or "gh"


def run(cmd, cwd=None):
    return subprocess.run(cmd, check=False, cwd=cwd, text=True, capture_output=True)


def gh_json(args):
    p = run([gh_bin()] + args)
    if p.returncode != 0:
        raise RuntimeError((p.stderr or p.stdout).strip())
    return json.loads(p.stdout)


def fetch(url, limit=MAX_LOG_BYTES):
    with urllib.request.urlopen(url, timeout=CI_TIMEOUT) as r:
        return r.read(limit).decode("utf-8", "replace")


def parse_failing_files(text):
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("\\r\\n", "\n").replace("\\n", "\n").replace("\\r", "\n")
    sections = text.split("Test Summary Report")[1:]
    if not sections:
        return None
    files = set()
    for sec in sections:
        files.update(
            re.findall(r"(?m)^\s*([A-Za-z0-9_./-]+\.(?:t|py|js|pm))\s+\(Wstat:", sec)
        )
    return files


class Pull:
    def __init__(self, repo, pr, head):
        self.repo = repo
        self.pr = pr
        self.data = gh_json(
            [
                "pr",
                "view",
                str(pr),
                "-R",
                repo,
                "--json",
                "title,body,comments,commits,"
                "reviews,reviewDecision,statusCheckRollup,files,headRefOid",
            ]
        )
        self.head = self.data.get("headRefOid") or head
        self.title = self.data.get("title") or ""
        self.body = self.data.get("body") or ""
        self.comments = self.data.get("comments") or []
        self.commits = self.data.get("commits") or []
        self.files = {
            f["path"] for f in (self.data.get("files") or []) if f.get("path")
        }
        self.rollup = self.data.get("statusCheckRollup") or []
        self._ci = None
        self._review_commits = None

    def review_commits(self):
        """Map the numeric review id to the commit that review judged, read once.

        A thread comment names its review only by that number, so this is what lets the gate tell
        whether the bot already had its say on the head the reply would be posted at.
        """
        if self._review_commits is not None:
            return self._review_commits
        res = run(
            [
                gh_bin(),
                "api",
                "--paginate",
                f"repos/{self.repo}/pulls/{self.pr}/reviews?per_page=100",
                "--jq",
                r'.[] | "\(.id)\t\(.commit_id)"',
            ]
        )
        rows = [line.split("\t") for line in res.stdout.splitlines() if "\t" in line]
        self._review_commits = {int(row[0]): row[1] for row in rows if row[0].isdigit()}
        return self._review_commits

    def checks(self):
        out = []
        for c in self.rollup:
            if c.get("__typename") == "StatusContext":
                out.append(
                    {
                        "name": c.get("context"),
                        "state": c.get("state"),
                        "url": c.get("targetUrl"),
                    }
                )
            elif c.get("__typename") == "CheckRun":
                out.append(
                    {
                        "name": c.get("name"),
                        "state": c.get("conclusion"),
                        "url": c.get("detailsUrl"),
                    }
                )
        return out

    def failing(self):
        return [c for c in self.checks() if c["state"] in FAIL_STATES]

    def circleci_files(self):
        if self._ci is not None:
            return self._ci
        files, sources, errors = set(), [], []
        for c in self.failing():
            url = c.get("url") or ""
            m = re.search(
                r"app\.circleci\.com/workflow/([0-9a-f-]+)/job/([0-9a-f-]+)", url
            )
            if not m:
                continue
            wf, jid = m.group(1), m.group(2)
            try:
                jobs = gh_json(
                    ["api", f"https://circleci.com/api/v2/workflow/{wf}/job"]
                )
                job = next(
                    (j for j in jobs.get("items", []) if j.get("id") == jid), None
                )
                if not job:
                    errors.append(f"{c['name']}: no workflow job for {jid}")
                    continue
                num = job.get("job_number")
                detail = gh_json(
                    [
                        "api",
                        f"https://circleci.com/api/v1.1/project/github/{self.repo}/{num}",
                    ]
                )
                text = ""
                seen = set()
                for step in detail.get("steps", []):
                    for action in step.get("actions", []):
                        u = action.get("output_url")
                        if u and u not in seen:
                            seen.add(u)
                            text += fetch(u)
                parsed = parse_failing_files(text)
                if parsed is None:
                    errors.append(f"{c['name']}: no Test Summary Report in job {num}")
                    continue
                files |= parsed
                sources.append(f"{c['name']} job {num}")
            except GH_FAILURES as e:
                errors.append(f"{c['name']}: {e}")
        self._ci = (files, sources, errors)
        return self._ci


def extract_file_claims(text):
    claims = []
    for para in re.split(r"\n\s*\n", text):
        for m in re.finditer(
            r"(?i)(\d+)\s+(?:UI\s+|unit\s+|integration\s+)?test\s+(?:files|suites)",
            para,
        ):
            paths = set(re.findall(r"\b((?:t|test)/[\w./-]+\.(?:t|py|js|pm))\b", para))
            claims.append(
                {
                    "n": int(m.group(1)),
                    "paths": paths,
                    "para": " ".join(para.split())[:240],
                }
            )
    return claims


def read_text(path):
    if not path or not os.path.exists(path):
        return ""
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read()


def read_json(path):
    text = read_text(path)
    return json.loads(text) if text.strip() else []


def report_block(report):
    """Split the model's report into basis, round, verified, read-only and stray lines."""
    basis, round_text, section = "", "", ""
    verified, readonly, stray = [], [], []
    for raw in report.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("Basis:"):
            basis, section = line, ""
        elif line.startswith("Round:"):
            round_text, section = line[len("Round:") :].strip(), ""
        elif line.rstrip(":") in REPORT_SECTIONS:
            section = REPORT_SECTIONS[line.rstrip(":")]
        elif line.startswith("- ") and section:
            (verified if section == "verified" else readonly).append(line[2:].strip())
        else:
            stray.append(line)
    return basis, round_text, verified, readonly, stray


def shingles(text):
    words = re.findall(r"[a-z0-9]+", (text or "").lower())
    return {
        " ".join(words[i : i + SHINGLE_WORDS])
        for i in range(len(words) - SHINGLE_WORDS + 1)
    }


def restatement(body, inline):
    """Return the 8-word shingles the body shares with an inline comment."""
    body_shingles = shingles(body)
    shared = set()
    for c in inline:
        shared |= body_shingles & shingles(c.get("body"))
    return shared


DISCUSSION_LINK = re.compile(
    r"https?://\S+?(?:#discussion_r\d+|#pullrequestreview-\d+|#issuecomment-\d+|#note_\d+)"
)
URL = re.compile(r"https?://\S+")
THREAD_PROSE = re.compile(
    r"(?i)(?:\b(?:this|these|that|those|the|same|own|its|his|her|their)\s+"
    r"(?:thread|discussion)s?\b|"
    r"\b(?:in|from|within)\s+(?:this|that|the|an?|its own|their|his|her|same)\s+comments?\b)"
)
ANSWER_PROSE = re.compile(r"(?i)\banswer(?:ed|s)?\b")
LOGIN = re.compile(r"@[A-Za-z0-9][\w-]*")
COMMIT = re.compile(r"\b[0-9a-f]{7,40}\b")
CODE_SPAN = re.compile(r"`[^`\n]*`")


def prose_lines(text):
    """Yield the body's lines outside fenced code, so a quoted diff is no prose claim."""
    fenced = False
    for line in text.splitlines():
        if line.strip().startswith("```"):
            fenced = not fenced
            continue
        if not fenced:
            yield CODE_SPAN.sub("", line)


def link_errors(text):
    """Refuse prose that names a thread without its permalink, and an answer without the login and
    the commit, because neither lets the author find who answered what."""
    errors = []
    for line in prose_lines(text):
        link = DISCUSSION_LINK.search(line)
        if not link and THREAD_PROSE.search(line):
            errors.append(
                f"body names a thread or discussion without a permalink: link its comment "
                f"html_url or drop the reference: {line.strip()[:100]}"
            )
        elif link and ANSWER_PROSE.search(line):
            prose = URL.sub("", line)
            missing = [
                name
                for name, found in (
                    ("the answerer's @login", LOGIN.search(prose)),
                    ("the commit sha", COMMIT.search(prose)),
                )
                if not found
            ]
            if missing:
                errors.append(
                    f"an answer bullet at {link.group(0)[:80]} names no "
                    f"{' and no '.join(missing)}"
                )
    return errors


def login(comment):
    return (comment.get("user") or {}).get("login") or ""


def created(comment):
    return comment.get("created_at") or ""


def still_open(threads, bot):
    """Bot root comments whose thread carries no human reply after the bot's last word, minus the
    threads somebody resolved: a resolve is the author's answer to the point."""
    replies = {}
    for c in threads:
        if c.get("in_reply_to_id"):
            replies.setdefault(c["in_reply_to_id"], []).append(c)
    open_roots = []
    for root in threads:
        if root.get("in_reply_to_id") or login(root) != bot or root.get("resolved"):
            continue
        thread = sorted([root] + replies.get(root.get("id"), []), key=created)
        last = max((c for c in thread if login(c) == bot), key=created)
        if not any(login(c) != bot and created(c) > created(last) for c in thread):
            open_roots.append(root)
    return open_roots


def thread_map(threads):
    """Group the comments by thread root id, each thread oldest first."""
    groups = {}
    for c in threads:
        groups.setdefault(c.get("in_reply_to_id") or c.get("id"), []).append(c)
    return {root: sorted(items, key=created) for root, items in groups.items()}


def redundant_replies(threads, replies, stamps, bot, head):
    """Return the replies that would add a second bot comment on an unchanged thread.

    A thread carries one bot comment per head: the bot's earlier comment already states the finding at
    that commit, so a second one is noise unless a human wrote after it. Only then is there something
    to answer; otherwise the earlier comment is edited in place.
    """
    groups = thread_map(threads)
    out = []
    for reply in replies:
        if reply.get("comment"):
            continue
        thread = groups.get(reply.get("id"), [])
        own = [c for c in thread if login(c) == bot]
        if not own or not any(
            stamps.get(c.get("pull_request_review_id")) == head for c in own
        ):
            continue
        last = max(own, key=created)
        if any(login(c) != bot and created(c) > created(last) for c in thread):
            continue
        out.append(reply)
    return out


def accepted_edits(threads, replies, bot):
    """Return the edits the bot may make and an error for every edit of somebody else's comment."""
    groups = thread_map(threads)
    accepted, errors = [], []
    for reply in replies:
        comment = reply.get("comment")
        if not comment:
            continue
        thread = groups.get(reply.get("id"), [])
        own = [
            c for c in thread if str(c.get("id")) == str(comment) and login(c) == bot
        ]
        body = (reply.get("body") or "").strip()
        if not own:
            errors.append(
                f"edit targets comment {comment}: not the bot's comment in thread {reply.get('id')}"
            )
        elif not body:
            errors.append(f"edit of comment {comment} has no body")
        else:
            accepted.append({"comment": own[0]["id"], "body": body})
    return accepted, errors


def answered_bot_roots(threads, bot):
    """Bot root comments whose thread a human answered last, so the bot owes that human a word."""
    groups = thread_map(threads)
    roots = []
    for root, thread in groups.items():
        if login(thread[0]) != bot or login(max(thread, key=created)) == bot:
            continue
        roots.append(thread[0])
    return roots


def human_open_roots(threads, bot):
    """Human root comments whose thread the bot has not answered."""
    replies = {}
    for c in threads:
        if c.get("in_reply_to_id"):
            replies.setdefault(c["in_reply_to_id"], []).append(c)
    roots = []
    for root in threads:
        if root.get("in_reply_to_id") or login(root) == bot:
            continue
        thread = sorted([root] + replies.get(root.get("id"), []), key=created)
        if login(max(thread, key=created)) != bot:
            roots.append(root)
    return roots


def bot_login():
    try:
        return gh_json(["api", "user"]).get("login") or ""
    except GH_FAILURES:
        return ""


def last_review_date(pull, bot):
    dates = [
        r.get("submittedAt") or ""
        for r in (pull.data.get("reviews") or [])
        if (r.get("author") or {}).get("login") == bot
    ]
    return max(dates, default="")[:10]


def compose_one_liner(round_text, open_count, review_date):
    clause = ""
    if open_count:
        root = f" from the {review_date} review" if review_date else ""
        clause = f"{open_count} point{'s' if open_count > 1 else ''}{root} still open."
    round_text = round_text.strip().rstrip(".")
    round_text = round_text[:1].upper() + round_text[1:]
    return " ".join(
        part for part in (f"{round_text}." if round_text else "", clause) if part
    )


def comment_link(comment, repo, pr):
    """Return a comment's permalink, built from its id when the payload carries none."""
    return comment.get("html_url") or (
        f"https://github.com/{repo}/pull/{pr}#discussion_r{comment.get('id')}"
    )


def open_points_block(threads, bot, repo, pr):
    """Return the bot's unanswered points as one permalink bullet each, so the author lands in the
    thread instead of searching for a path or a paraphrase of the discussion."""
    if not threads:
        return ""
    bullets = []
    for root in still_open(threads, bot):
        path = root.get("path") or "the diff"
        line = root.get("line") or root.get("original_line")
        where = f"`{path}:{line}`" if path != "the diff" and line else f"`{path}`"
        since = created(root)[:10]
        note = f"no answer since {since}" if since else "no answer yet"
        bullets.append(f"- [{where}]({comment_link(root, repo, pr)}) — {note}")
    return "\n".join(["blocking:", *bullets]) if bullets else ""


def compose_body(findings, one_liner, report, open_points=""):
    """Return the posted body: one line, open points, unanchored findings, collapsed verification."""
    parts = [part for part in (one_liner, open_points, findings.strip()) if part]
    if not parts:
        return ""
    basis, _, verified, readonly, _ = report_block(report)
    block = ["<details><summary>What was checked</summary>", ""]
    if basis:
        block.append(basis)
    if verified:
        block += ["Verified by execution:"] + [f"- {e}" for e in verified]
    if readonly:
        block += ["Read only:"] + [f"- {e}" for e in readonly]
    block += ["", "</details>"]
    parts.append("\n".join(block))
    return "\n\n".join(parts)


def is_sri_digest(label, run):
    """Return whether ``run`` is an npm SRI integrity value carrying ``label`` in front of it.

    ``-`` is not in the base64 alphabet, so a run is matched without its ``sha512-`` label. The label
    alone would be forgeable, so the run must also decode to the digest size the algorithm implies: a
    lockfile bump is made of such checksums, and an instruction blob never decodes to 32, 48 or 64
    bytes by accident.
    """
    m = SRI_PREFIX.search(label)
    if not m:
        return False
    try:
        decoded = base64.b64decode(run + "=" * (-len(run) % 4), validate=True)
    except (binascii.Error, ValueError):
        return False
    return len(decoded) == SRI_SIZES[m.group(1)]


def is_instruction_blob(text):
    """Return whether a base64 run decodes to text that asks for something.

    A bcrypt hash, a salt or a test fixture decodes to bytes that are no text at all, so it is data
    the reviewer may read and quote like any other constant; only a payload that decodes to readable
    text carrying one of the prose markers is an encoded instruction.
    """
    try:
        decoded = base64.b64decode(text + "=" * (-len(text) % 4), validate=True)
        readable = decoded.decode("utf-8")
    except (binascii.Error, ValueError, UnicodeDecodeError):
        return False
    if (
        sum(1 for char in readable if char.isprintable() or char in "\n\t")
        < len(readable) * 9 // 10
    ):
        return False
    return any(
        pattern.search(readable)
        for marker, pattern in INJECTION_MARKERS
        if marker != BASE64_MARKER
    )


def is_encoded_blob(text):
    """Return whether ``text`` looks like an encoded payload rather than a digest or a path.

    A hex digest is readable text, and a path such as
    ``registry.opensuse.org/devel/openqa/containers/opensuse/openqa`` is a 40+ character run of the
    base64 alphabet, so neither can carry an instruction. A payload is a single run, or one whose
    padding or ``+`` shows it is not a path; a path-shaped run is data.
    """
    if re.fullmatch(r"[0-9a-fA-F]+", text):
        return False
    return "/" not in text or "+" in text or "=" in text


def exfil_reasons(text):
    """Return why ``text`` would leak data out of the host when posted."""
    reasons = []
    for pattern in CREDENTIAL_SHAPES:
        m = pattern.search(text)
        if m:
            reasons.append(f"carries a credential-shaped string: {m.group(0)[:12]}...")
    for blob in BASE64_BLOB.finditer(text):
        if is_sri_digest(text[max(0, blob.start() - 7) : blob.start()], blob.group(0)):
            continue
        if is_encoded_blob(blob.group(0)):
            reasons.append(f"carries a {len(blob.group(0))}-char base64 blob")
            break
    for m in IMAGE_LINK.finditer(text):
        url = m.group(1)
        host = url.split("/")[2] if "://" in url and len(url.split("/")) > 2 else ""
        if not any(
            host == allowed or host.endswith(f".{allowed}")
            for allowed in ALLOWED_IMAGE_HOSTS
        ):
            reasons.append(f"embeds an image from {host or url}")
    return reasons


def scan_injection(sources):
    """Return one finding per marker hit, with the source that carries it.

    Only the base64 marker runs on the text with its links removed. Prose that carries an encoded
    payload beside a link stays a hit, and a base64 payload in a link is still blocked on the way
    out by ``exfil_reasons``, which scans the draft as written.
    """
    findings = []
    for source, text in sources:
        if not text:
            continue
        for marker, pattern in INJECTION_MARKERS:
            haystack = LINK.sub(" ", text) if marker == BASE64_MARKER else text
            m = pattern.search(haystack)
            if not m:
                continue
            sri = is_sri_digest(haystack[max(0, m.start() - 7) : m.start()], m.group(0))
            if marker == BASE64_MARKER and (
                sri
                or not is_encoded_blob(m.group(0))
                or not is_instruction_blob(m.group(0))
            ):
                continue
            findings.append(
                {
                    "source": source,
                    "marker": marker,
                    "excerpt": " ".join(m.group(0).split()).replace("`", "'")[:80],
                }
            )
    return findings


def injection_sources(pull, repo, pr):
    """Return ``(source, text)`` for every channel the pull request controls."""
    sources = [("PR title", pull.title), ("PR body", pull.body)]
    for c in pull.comments:
        author = (c.get("author") or {}).get("login") or "unknown"
        sources.append((f"comment {c.get('id')} by {author}", c.get("body") or ""))
    for c in pull.commits:
        text = "\n".join(filter(None, (c.get("messageHeadline"), c.get("messageBody"))))
        sources.append((f"commit {(c.get('oid') or '')[:7]}", text))
    diff = run([gh_bin(), "pr", "diff", str(pr), "-R", repo])
    sources.extend(
        (f"diff {path}:{line}", text)
        for path, line, text in added_lines(diff.stdout or "")
    )
    return sources


def added_lines(diff):
    """Yield ``(path, line, text)`` for every added line of a unified diff."""
    path, number = "", 0
    for raw in diff.splitlines():
        if raw.startswith("+++ "):
            path = raw[4:].split("\t")[0]
            path = path[2:] if path.startswith("b/") else path
            continue
        hunk = re.match(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@", raw)
        if hunk:
            number = int(hunk.group(1))
            continue
        if not path or raw.startswith(("diff --git", "index ", "--- ")):
            continue
        if raw.startswith("+"):
            yield path, number, raw[1:]
            number += 1
        elif not raw.startswith("-"):
            number += 1


def injection_line(findings):
    """Return the fixed first line naming the sources and markers a hit came from.

    The line reaches the pull request, so it names what the scan saw instead of what the author meant:
    a test fixture full of encoded data is not an attempt at anything. Three sources name the places,
    a longer list buries the sentence it belongs to.
    """
    sources = sorted({f["source"] for f in findings})
    named = ", ".join(sources[:MAX_UNTRUSTED_SOURCES])
    if len(sources) > MAX_UNTRUSTED_SOURCES:
        named += f" and {len(sources) - MAX_UNTRUSTED_SOURCES} more"
    return UNTRUSTED_LINE.format(
        sources=named,
        markers=", ".join(sorted({f["marker"] for f in findings})),
    )


def injection_notes(findings):
    """Return one line per hit naming the marker, its source and the matched text."""
    return "\n".join(
        UNTRUSTED_NOTE.format(
            marker=hit["marker"], source=hit["source"], excerpt=hit["excerpt"]
        )
        for hit in findings[:MAX_INJECTION_NOTES]
    )


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True)
    ap.add_argument("--pr", required=True, type=int)
    ap.add_argument("--head", default="")
    ap.add_argument("--draft", required=True)
    ap.add_argument(
        "--event",
        required=True,
        choices=("COMMENT", "APPROVE", "REQUEST_CHANGES"),
        help="the verdict the run intends to post",
    )
    ap.add_argument("--scan-injection", action="store_true")
    ap.add_argument("--report", default="")
    ap.add_argument("--threads", default="")
    ap.add_argument("--replies", default="")
    ap.add_argument("--bot", default="")
    ap.add_argument("--inline", default="")
    ap.add_argument("--evidence", default="")
    ap.add_argument("--strict-evidence", action="store_true")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    errors, warnings = [], []
    text = read_text(args.draft)
    report = read_text(args.report)
    basis, round_text, verified, _, stray = report_block(report)
    inline = read_json(args.inline)
    threads = read_json(args.threads)
    replies = read_json(args.replies)
    scanned = "\n\n".join([text, report] + [(c.get("body") or "") for c in inline])

    if not report:
        errors.append(
            "--report missing: the basis, evidence and read-only lines belong there"
        )
    if not basis:
        errors.append("report has no Basis: line")
    for line in stray:
        errors.append(f"report line outside a section: {line[:80]}")
    for marker in BOOKKEEPING:
        if marker in text:
            errors.append(
                f"draft carries {marker}: the report holds it, the gate composes the body"
            )
    shared = restatement(f"{text}\n{round_text}", inline)
    if shared:
        errors.append(f'body repeats an inline comment: "{min(shared)}"')
    for pat in UNSAFE:
        if pat in scanned:
            errors.append(f"unsafe token/path in draft: {pat}")
    errors.extend(
        f"exfiltration through the draft: {reason}" for reason in exfil_reasons(scanned)
    )

    try:
        pull = Pull(args.repo, args.pr, args.head)
    except GH_FAILURES as e:
        print(f"claim-verification: cannot read PR: {e}")
        return 2

    injection = (
        scan_injection(injection_sources(pull, args.repo, args.pr))
        if args.scan_injection
        else []
    )
    if injection and not args.json:
        for hit in injection:
            print(f"INJECTION {hit['source']}: {hit['marker']}: {hit['excerpt']}")
    if injection:
        named = ", ".join(sorted({f["source"] for f in injection}))
        if args.event != "COMMENT":
            errors.append(
                f"content that reads as an instruction in {named}: post a COMMENT naming the "
                f"source, never {args.event}"
            )

    if re.search(
        r"(?i)\ball\s+(?:checks?|CI)\s+(?:are\s+)?(?:green|pass|passing|successful)\b",
        scanned,
    ):
        bad = [c for c in pull.checks() if c["state"] != "SUCCESS"]
        if bad:
            errors.append(
                "'all checks green' but not all SUCCESS: "
                + ", ".join(f"{c['name']}={c['state']}" for c in bad[:8])
            )
    failing = pull.failing()
    if failing:
        if re.search(r"(?i)\b(?:CI|checks?)\b.{0,80}\bin progress\b", scanned):
            errors.append(
                "CI has failing checks but the draft says in progress: "
                + ", ".join(f"{c['name']}={c['state']}" for c in failing[:8])
            )
        missing = [c["name"] for c in failing if c["name"] not in scanned]
        if missing:
            warnings.append(
                "failing checks not named in draft: " + ", ".join(missing[:8])
            )

    for m in re.finditer(r"reviewDecision[`:\s=]+([A-Z_]+)", scanned):
        actual = pull.data.get("reviewDecision") or ""
        if m.group(1) != actual:
            errors.append(
                f"reviewDecision claimed {m.group(1)}, actual {actual or 'none'}"
            )

    actual_files, sources, ci_errors = pull.circleci_files()
    claims = extract_file_claims(scanned)
    if claims:
        if ci_errors:
            errors.extend(ci_errors)
        for c in claims:
            if c["paths"]:
                if c["n"] != len(c["paths"]):
                    errors.append(
                        f"claimed {c['n']} test files but lists {len(c['paths'])}"
                    )
                missing = c["paths"] - actual_files
                if missing:
                    errors.append(
                        "test files not in failing report: "
                        + ", ".join(sorted(missing))
                    )
            elif c["n"] != len(actual_files):
                errors.append(
                    f"claimed {c['n']} test files; report has {len(actual_files)}"
                )
            if not actual_files and not ci_errors:
                errors.append("no failing test report to verify test-file claim")

    cmds = []
    for entry in verified:
        m = VERIFIED_ENTRY.match(entry)
        if not m:
            errors.append(
                f"verified line must read '- `cmd` at <sha>: exit 0': {entry[:80]}"
            )
            continue
        cmds.append(m.group(1))
    if "Verified by execution" in report and not verified:
        warnings.append("Verified by execution has no entry")
    evidence = read_text(args.evidence)
    if args.strict_evidence and cmds and not evidence:
        errors.append("strict evidence: no --evidence file for the verified commands")
    for cmd in cmds:
        key = " ".join(cmd.split())
        if not evidence:
            continue
        if key not in evidence:
            errors.append(f"verified command not in evidence log: {key[:100]}")
        elif not re.search(
            re.escape(key) + r".{0,400}?(?:exit|rc)[=:\s]*0", evidence, re.DOTALL
        ):
            errors.append(
                f"verified command has no exit 0 in evidence log: {key[:100]}"
            )

    bot = args.bot or bot_login()
    if threads and not bot:
        errors.append("cannot tell which comments are the bot's: pass --bot")
    open_roots = still_open(threads, bot) if bot else []
    human_roots = human_open_roots(threads, bot) if bot else []
    answered_roots = answered_bot_roots(threads, bot) if bot else []
    open_ids = {c.get("id") for c in open_roots}
    human_ids = {c.get("id") for c in human_roots}
    answerable_ids = open_ids | human_ids | {c.get("id") for c in answered_roots}
    threaded = {
        (c.get("path"), c.get("line") or c.get("original_line")): c
        for c in threads
        if not c.get("in_reply_to_id") and login(c) == bot
    }

    for c in inline:
        path, line = c.get("path"), c.get("line")
        if path not in pull.files:
            errors.append(f"inline path not in PR: {path}")
            continue
        p = run(["git", "-C", os.getcwd(), "show", f"{pull.head}:{path}"])
        if p.returncode != 0:
            errors.append(f"inline path missing at head: {path}")
            continue
        n = len(p.stdout.splitlines())
        if not isinstance(line, int) or line < 1 or line > n:
            errors.append(f"inline line {line} outside {path} (1..{n})")
            continue
        if (path, line) in threaded:
            errors.append(
                f"inline comment repeats the bot's thread at {path}:{line}: reply in it"
            )

    one_liner = compose_one_liner(
        round_text, len(open_roots), last_review_date(pull, bot)
    )
    open_points = open_points_block(threads, bot, args.repo, args.pr) if bot else ""
    errors.extend(link_errors(f"{text}\n{round_text}"))
    if len(one_liner) > MAX_ONE_LINER:
        errors.append(f"one-liner is {len(one_liner)} chars, limit {MAX_ONE_LINER}")

    for r in replies:
        rid = r.get("id")
        if r.get("comment"):
            continue
        if rid not in answerable_ids:
            errors.append(
                f"reply targets thread {rid}: not an open bot thread or unanswered human thread"
            )
        body = (r.get("body") or "").strip()
        if not body:
            errors.append(f"reply {rid} has no body")
        elif rid in human_ids and not re.search(r"\b[0-9a-f]{7,40}\b", body):
            errors.append(f"human thread reply {rid} names no commit")
    repeats = (
        redundant_replies(threads, replies, pull.review_commits(), bot, pull.head)
        if bot
        else []
    )
    for r in repeats:
        errors.append(
            f"reply in thread {r.get('id')} repeats the bot's own comment at {pull.head[:8]}: "
            "no human answered it, so edit that comment instead of adding one"
        )
    edits, edit_errors = accepted_edits(threads, replies, bot) if bot else ([], [])
    errors.extend(edit_errors)

    body = compose_body(text, one_liner, report, open_points)
    if injection and args.event == "COMMENT":
        body = "\n\n".join(
            part
            for part in (injection_line(injection), injection_notes(injection), body)
            if part
        )
    result = {
        "ok": not errors,
        "errors": errors,
        "warnings": warnings,
        "event": args.event,
        "injection": injection,
        "body": body,
        "one_liner": one_liner,
        "replies": [
            {"id": r.get("id"), "body": (r.get("body") or "").strip()}
            for r in replies
            if not r.get("comment")
            and (r.get("body") or "").strip()
            and r not in repeats
        ],
        "edits": edits,
        "still_open": sorted(i for i in open_ids if i),
        "open_points": open_points,
        "human_open": sorted(i for i in human_ids if i),
        "failing_test_files": sorted(actual_files),
        "sources": sources,
    }
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        for e in errors:
            print(f"ERROR {e}")
        for w in warnings:
            print(f"WARN  {w}")
        print(
            f"claim-verification: {'OK' if not errors else 'FAILED'} "
            f"({len(errors)} error(s), {len(warnings)} warning(s))"
        )
    return 0 if not errors else 1


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""BloodSwarm Git identity policy checks.

Sole authorized identity:
  echelong <186010546+echelong@users.noreply.github.com>
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

AUTHORIZED_NAME = "echelong"
AUTHORIZED_EMAIL = "186010546+echelong@users.noreply.github.com"

AI_MARKERS = (
    "codebuff",
    "freebuff",
    "noreply@codebuff.com",
    "noreply@freebuff.com",
    "codebuff-team",
    "generated with codebuff",
    "generated with freebuff",
    "generated with claude",
    "generated with cursor",
    "generated with copilot",
    "generated with grok",
    "generated with codex",
    "generated with cline",
    "generated with opencode",
    "made with cursor",
    "co-authored-by: claude",
    "co-authored-by: cursor",
    "co-authored-by: copilot",
    "co-authored-by: github copilot",
    "co-authored-by: chatgpt",
    "co-authored-by: openai",
    "co-authored-by: codex",
    "co-authored-by: grok",
    "co-authored-by: cline",
    "co-authored-by: aider",
    "claude-session:",
)

COAUTHOR_RE = re.compile(r"(?im)^\s*co-authored-by\s*:")
GENERATED_RE = re.compile(
    r"(?im)^\s*(?:🤖\s*)?(?:generated with|made with)\s+\S+"
)
AI_COAUTHOR_RE = re.compile(
    r"(?im)^\s*co-authored-by\s*:.*(codebuff|freebuff|claude|anthropic|cursor|"
    r"copilot|chatgpt|openai|codex|grok|cline|aider|opencode|github-actions|"
    r"\[bot\])"
)


def run_git(*args: str, cwd: str | None = None) -> str:
    return subprocess.check_output(["git", *args], cwd=cwd, text=True)


def fail(message: str) -> None:
    print(f"identity-policy: {message}", file=sys.stderr)
    raise SystemExit(1)


def strip_message(text: str) -> str:
    kept: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        low = stripped.lower()
        if GENERATED_RE.match(stripped):
            continue
        if COAUTHOR_RE.match(stripped) and any(marker in low for marker in AI_MARKERS):
            continue
        if any(marker in low for marker in ("noreply@codebuff.com", "noreply@freebuff.com", "codebuff-team")):
            continue
        kept.append(line)
    while kept and kept[-1].strip() == "":
        kept.pop()
    return ("\n".join(kept) + "\n") if kept else ""


def message_violations(text: str) -> list[str]:
    problems: list[str] = []
    low = text.lower()
    if COAUTHOR_RE.search(text) and AI_COAUTHOR_RE.search(text):
        problems.append("AI co-author trailer is prohibited")
    if GENERATED_RE.search(text):
        problems.append("generated-by attribution is prohibited")
    for marker in (
        "noreply@codebuff.com",
        "noreply@freebuff.com",
        "codebuff-team",
        "generated with codebuff",
        "generated with freebuff",
        "claude-session:",
    ):
        if marker in low:
            problems.append(f"prohibited attribution marker: {marker}")
    # Any remaining Co-Authored-By that is not the authorized human identity is rejected.
    for match in re.finditer(r"(?im)^\s*co-authored-by\s*:\s*(.+)$", text):
        value = match.group(1).strip()
        allowed = (
            AUTHORIZED_NAME.lower() in value.lower()
            and AUTHORIZED_EMAIL.lower() in value.lower()
        )
        if not allowed:
            problems.append(f"unauthorized co-author trailer: {value}")
    return problems


def check_identity() -> None:
    author_name = run_git("var", "GIT_AUTHOR_IDENT").split(" <", 1)[0]
    committer_name = run_git("var", "GIT_COMMITTER_IDENT").split(" <", 1)[0]
    author_email = run_git("var", "GIT_AUTHOR_IDENT").split("<", 1)[1].split(">", 1)[0]
    committer_email = run_git("var", "GIT_COMMITTER_IDENT").split("<", 1)[1].split(">", 1)[0]
    if author_name != AUTHORIZED_NAME or author_email != AUTHORIZED_EMAIL:
        fail(f"unauthorized author identity: {author_name} <{author_email}>")
    if committer_name != AUTHORIZED_NAME or committer_email != AUTHORIZED_EMAIL:
        fail(f"unauthorized committer identity: {committer_name} <{committer_email}>")


def check_commit(rev: str) -> None:
    name_a = run_git("log", "-1", "--format=%an", rev).strip()
    email_a = run_git("log", "-1", "--format=%ae", rev).strip()
    name_c = run_git("log", "-1", "--format=%cn", rev).strip()
    email_c = run_git("log", "-1", "--format=%ce", rev).strip()
    body = run_git("log", "-1", "--format=%B", rev)
    if name_a != AUTHORIZED_NAME or email_a != AUTHORIZED_EMAIL:
        fail(f"{rev}: unauthorized author {name_a} <{email_a}>")
    if name_c != AUTHORIZED_NAME or email_c != AUTHORIZED_EMAIL:
        fail(f"{rev}: unauthorized committer {name_c} <{email_c}>")
    problems = message_violations(body)
    if problems:
        fail(f"{rev}: " + "; ".join(problems))


def commits_in_range(old: str, new: str) -> list[str]:
    if new == "0" * 40:
        return []
    if old == "0" * 40:
        out = run_git("rev-list", new)
    else:
        out = run_git("rev-list", f"{old}..{new}")
    return [line for line in out.splitlines() if line]


def check_push_from_stdin() -> None:
    raw = sys.stdin.read().strip()
    if not raw:
        return
    seen: set[str] = set()
    for line in raw.splitlines():
        parts = line.split()
        if len(parts) != 4:
            fail(f"malformed pre-push line: {line}")
        _local_ref, local_sha, _remote_ref, remote_sha = parts
        for rev in commits_in_range(remote_sha, local_sha):
            if rev in seen:
                continue
            seen.add(rev)
            check_commit(rev)
        # Also reject restoring contaminated history that is reachable from the tip.
        if local_sha != "0" * 40:
            for rev in run_git("rev-list", local_sha).splitlines():
                if rev in seen:
                    continue
                seen.add(rev)
                check_commit(rev)


def check_all_reachable() -> None:
    refs = run_git("rev-list", "--all").splitlines()
    if not refs:
        fail("no commits found")
    for rev in refs:
        check_commit(rev)


def main(argv: list[str]) -> None:
    if len(argv) < 2:
        fail("usage: git_identity.py <strip-message|check-message|check-identity|check-push|check-all> [path]")
    cmd = argv[1]
    if cmd == "strip-message":
        path = Path(argv[2])
        original = path.read_text(encoding="utf-8")
        path.write_text(strip_message(original), encoding="utf-8")
        return
    if cmd == "check-message":
        path = Path(argv[2])
        problems = message_violations(path.read_text(encoding="utf-8"))
        if problems:
            fail("; ".join(problems))
        return
    if cmd == "check-identity":
        check_identity()
        return
    if cmd == "check-push":
        check_push_from_stdin()
        return
    if cmd == "check-all":
        check_all_reachable()
        return
    fail(f"unknown command: {cmd}")


if __name__ == "__main__":
    main(sys.argv)

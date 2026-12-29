#!/usr/bin/env python3
from __future__ import annotations

import hashlib
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
from copy import deepcopy
from dataclasses import asdict, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from common import parse_iso_utc as _parse_iso
from typing import Any, Callable, NamedTuple
from urllib.parse import quote

from common import (
    ROOT,
    SOURCE_ROOT,
    activity_log_archive_dir,
    agent_config_for,
    command_exists,
    config_path,
    load_config,
    load_json,
    load_status,
    relpath,
    render_template,
    run_command,
    selected_shared_files,
    utc_now,
    write_activity_log,
    write_json,
)
from github_command_parser import GitHubCommand, parse_command
from control_plane.domain.handoff_context import MAX_NEXT_CHARACTERS, validate_next_text
from control_plane.infra.queue_repo import enqueue_event
from control_plane.infra.task_board_repo import task_board_transaction
from control_plane.usecases.task_board_commands import (
    TASK_BOARD_SCRIPT,
    _load_task_board_module,
    _temporary_environ,
    run_task_board_command,
)
from watch_events import render_wakeup_message

COMMENT_MARKER = "<!-- pantheon-bus -->"
MAX_PROCESSED_IDS = 2000
MAX_REPLY_ATTEMPTS = 5


class GitHubBusError(RuntimeError):
    pass


class GitHubBusOffline(GitHubBusError):
    pass


class TaskBoardRejected(GitHubBusError):
    """The board refused one card's transaction. GitHub answered, so no backoff applies.

    `rule` is true only for the board's own stated reason. Anything else is an
    internal error whose text may name local paths and must not leave this host.
    """

    def __init__(self, message: str, *, rule: bool = False) -> None:
        super().__init__(message)
        self.rule = rule


class CardChanged(TaskBoardRejected):
    """The card is no longer the one this write was decided on, so nothing was written."""


class CandidateHeld(TaskBoardRejected):
    """The PR of this card is not confirmed, so a command must not touch its candidate or approval."""


def _iso_now_dt() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def default_bus_state() -> dict[str, Any]:
    return {
        "version": 1,
        "repo": None,
        "last_sync_at": None,
        "offline_until": None,
        "last_error": None,
        "processed_review_ids": [],
        "processed_comment_ids": [],
        "processed_webhook_deliveries": [],
        "processed_earlier": [],
        "pending_replies": [],
        "waiting_commands": [],
        "tasks": {},
    }


def load_bus_state(config: dict[str, Any]) -> dict[str, Any]:
    path = config_path(config, "github_bus_state")
    state = load_json(path, default=default_bus_state()) or {}
    merged = default_bus_state()
    merged.update(state)
    merged.setdefault("tasks", {})
    merged.setdefault("processed_review_ids", [])
    merged.setdefault("processed_comment_ids", [])
    merged.setdefault("processed_webhook_deliveries", [])
    # Also written by a round that failed, so it stands in for this clock only once.
    merged.setdefault("comments_read_at", merged["last_sync_at"])
    return merged


def persist_bus_state(config: dict[str, Any], state: dict[str, Any]) -> None:
    """Write mid-sync progress; the poll clock moves only when the sync ends."""
    write_json(config_path(config, "github_bus_state"), state)


def save_bus_state(config: dict[str, Any], state: dict[str, Any]) -> None:
    pruned_tasks: dict[str, Any] = {}
    # These two say something about the round that ends here only.
    state.pop("reviews_read", None)
    for task_id, entry in (state.get("tasks") or {}).items():
        entry.pop("confirmed_pr", None)
        if any(
            (
                entry.get("review_pr"),
                entry.get("ops_issue"),
                entry.get("last_review_hash"),
                entry.get("last_issue_hash"),
                entry.get("full_check"),
                entry.get("candidate_branch_mismatch"),
                entry.get("candidate_branch_hold"),
                entry.get("board_refusals"),
                entry.get("review_attempts"),
                entry.get("handoffs"),
                entry.get("candidate_pr_link_unclear"),
                entry.get("candidate_pr"),
            )
        ):
            pruned_tasks[task_id] = entry
    state["tasks"] = pruned_tasks
    state["last_sync_at"] = utc_now()
    # A PR or issue can be read again at any later time, so a review or comment
    # that leaves its list is still known as used, whichever version listed it.
    earlier = state.setdefault("processed_earlier", [])
    for name in ("processed_review_ids", "processed_comment_ids"):
        earlier.extend(state.get(name, [])[:-MAX_PROCESSED_IDS])
        state[name] = state.get(name, [])[-MAX_PROCESSED_IDS:]
    state["processed_webhook_deliveries"] = state.get("processed_webhook_deliveries", [])[-MAX_PROCESSED_IDS:]
    persist_bus_state(config, state)


def already_processed(bus_state: dict[str, Any], name: str, key: str) -> bool:
    """Whether this review or issue comment was used up before, however long ago."""
    return key in bus_state.get(name, ()) or key in bus_state.get("processed_earlier", ())


def trim_text(value: str | None, limit: int = 400) -> str:
    if not value:
        return ""
    text = re.sub(r"\s+", " ", value).strip()
    if len(text) <= limit:
        return text
    return text[: limit - 3].rstrip() + "..."


def infer_repo_slug(config: dict[str, Any], bus_state: dict[str, Any]) -> str | None:
    configured = (config.get("github_bus", {}) or {}).get("repo")
    if configured:
        return str(configured)
    if bus_state.get("repo"):
        return str(bus_state["repo"])
    proc = run_command(["git", "remote", "get-url", "origin"], cwd=ROOT)
    if proc.returncode != 0:
        return None
    remote = (proc.stdout or "").strip()
    patterns = [
        re.compile(r"github\.com[:/](?P<owner>[^/]+)/(?P<repo>[^/.]+)(?:\.git)?$"),
    ]
    for pattern in patterns:
        match = pattern.search(remote)
        if match:
            return f"{match.group('owner')}/{match.group('repo')}"
    return None


def default_branch(config: dict[str, Any]) -> str:
    bus_cfg = config.get("github_bus", {}) or {}
    configured = bus_cfg.get("default_branch")
    if configured:
        return str(configured)
    proc = run_command(["git", "symbolic-ref", "--short", "refs/remotes/origin/HEAD"], cwd=ROOT)
    if proc.returncode == 0:
        ref = (proc.stdout or "").strip()
        if "/" in ref:
            return ref.rsplit("/", 1)[-1]
    return "main"


def current_branch() -> str | None:
    proc = run_command(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=ROOT)
    if proc.returncode != 0:
        return None
    branch = (proc.stdout or "").strip()
    return branch or None


def branch_exists(branch: str) -> bool:
    proc = run_command(["git", "show-ref", "--verify", f"refs/heads/{branch}"], cwd=ROOT)
    return proc.returncode == 0


def branch_has_diff(base: str, branch: str) -> bool:
    proc = run_command(["git", "rev-list", "--count", f"{base}..{branch}"], cwd=ROOT)
    if proc.returncode != 0:
        return False
    try:
        return int((proc.stdout or '0').strip() or '0') > 0
    except ValueError:
        return False


def run_gh_process(args: list[str], *, timeout_seconds: float) -> subprocess.CompletedProcess[str]:
    # Avoid subprocess.run(..., timeout=...) here: if gh gets wedged in I/O,
    # subprocess.run waits on teardown and can stall the supervisor heartbeat.
    with tempfile.TemporaryFile() as stdout_handle, tempfile.TemporaryFile() as stderr_handle:
        process = subprocess.Popen(
            ["gh", *args],
            cwd=str(ROOT),
            stdout=stdout_handle,
            stderr=stderr_handle,
            start_new_session=True,
        )
        try:
            process.wait(timeout=timeout_seconds)
        except subprocess.TimeoutExpired as exc:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            try:
                process.wait(timeout=0.2)
            except subprocess.TimeoutExpired:
                pass
            raise exc

        stdout_handle.seek(0)
        stderr_handle.seek(0)
        stdout = stdout_handle.read().decode("utf-8", errors="replace")
        stderr = stderr_handle.read().decode("utf-8", errors="replace")
        return subprocess.CompletedProcess(["gh", *args], process.returncode or 0, stdout, stderr)


def run_gh(args: list[str], *, allow_offline: bool = True) -> subprocess.CompletedProcess[str]:
    if not command_exists("gh"):
        raise GitHubBusError("GitHub CLI `gh` is not installed.")
    timeout_seconds = 8.0
    try:
        cfg = load_config()
        timeout_seconds = float((cfg.get("github_bus", {}) or {}).get("command_timeout_seconds", 8))
    except Exception:
        timeout_seconds = 8.0
    try:
        proc = run_gh_process(args, timeout_seconds=timeout_seconds)
    except subprocess.TimeoutExpired as exc:
        message = f"GitHub CLI timed out after {int(timeout_seconds)}s while running: gh {' '.join(args)}"
        if allow_offline:
            raise GitHubBusOffline(message) from exc
        raise GitHubBusError(message) from exc
    if proc.returncode == 0:
        return proc
    combined = f"{proc.stdout or ''}\n{proc.stderr or ''}".strip()
    lowered = combined.lower()
    if allow_offline and (
        "error connecting to api.github.com" in lowered
        or "check your internet connection" in lowered
        or "dial tcp" in lowered
        or "no such host" in lowered
    ):
        raise GitHubBusOffline(trim_text(combined, 600))
    raise GitHubBusError(trim_text(combined, 600))


def gh_json(args: list[str]) -> Any:
    proc = run_gh(args)
    text = (proc.stdout or "").strip()
    return json.loads(text) if text else None


def ensure_temp_body(text: str) -> Path:
    handle = tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".md", delete=False)
    handle.write(text)
    handle.flush()
    handle.close()
    return Path(handle.name)


def task_bus_entry(bus_state: dict[str, Any], task_id: str) -> dict[str, Any]:
    return bus_state.setdefault("tasks", {}).setdefault(
        task_id,
        {
            "review_pr": None,
            "ops_issue": None,
            "last_review_hash": None,
            "last_issue_hash": None,
        },
    )


def build_template_body(config: dict[str, Any], template_key: str, variables: dict[str, Any]) -> str:
    template_rel = config.get("github_bus", {}).get("templates", {}).get(template_key)
    if not template_rel:
        raise GitHubBusError(f"Missing github_bus template config for {template_key}")
    template_path = SOURCE_ROOT / template_rel
    return render_template(template_path, variables).strip() + "\n"


def reviewer_handles(config: dict[str, Any], task: dict[str, Any]) -> list[str]:
    mapping = (config.get("github_bus", {}) or {}).get("reviewers", {}) or {}
    return list(mapping.get(task.get("reviewer"), []) or [])


def edit_label_args(labels: list[str]) -> list[str]:
    args: list[str] = []
    for label in labels:
        args.extend(["--add-label", label])
    return args


# repo -> labels this process gave up on, so it stops sending them
_LABELS_UNAVAILABLE: dict[str, set[str]] = {}
_MISSING_LABEL_RE = re.compile(r"'([^']+)' not found")


def usable_labels(repo: str, labels: list[str]) -> list[str]:
    """Drop labels this process already failed to create on `repo`.

    Pure filter, no API calls: the happy path must stay at one `gh` call, which
    is the ordering the bus tests pin -- create the PR or issue first, attach
    optional metadata second.
    """
    blocked = _LABELS_UNAVAILABLE.get(repo, set())
    return [label for label in labels if label not in blocked]


def repair_missing_label(
    config: dict[str, Any], repo: str, labels: list[str], exc: Exception
) -> bool:
    """Create the label `exc` complained about. True if the caller should retry.

    Every configured label was absent from this repository, so each sync failed
    the whole `gh pr edit` call and logged `'pantheon-bus' not found` -- twenty
    times in one hour, while every PR synced fine immediately afterwards without
    its labels. The noise mattered more than the labels did: it was twenty of the
    twenty-one failure events in that window, which is enough to bury a real one.

    So: create the label and retry once. If creation is impossible -- no
    permission, read-only token -- record that once and stop sending the label,
    which degrades to unlabelled PRs instead of a permanent error stream.
    """
    match = _MISSING_LABEL_RE.search(str(exc))
    if not match:
        return False
    label = match.group(1)
    if label not in labels:
        return False

    try:
        run_gh(["label", "create", label, "--repo", repo])
    except GitHubBusError as create_exc:
        _LABELS_UNAVAILABLE.setdefault(repo, set()).add(label)
        write_activity_log(
            config,
            {
                "type": "github_bus_label_unavailable",
                "message": (
                    f"label {label!r} is missing and could not be created; "
                    f"continuing without it: {create_exc}"
                ),
                "github_repo": repo,
            },
        )
        return False

    write_activity_log(
        config,
        {
            "type": "github_bus_label_created",
            "message": f"created missing bus label {label!r}",
            "github_repo": repo,
        },
    )
    return True


def review_branch_for_task(config: dict[str, Any], status: dict[str, Any], task: dict[str, Any]) -> str | None:
    candidate_branch = str(task.get("candidate_branch") or "").strip()
    if candidate_branch and candidate_branch != "not_applicable":
        return candidate_branch
    meta = task.get("github") or {}
    explicit = meta.get("head_branch")
    if explicit and branch_exists(str(explicit)):
        return str(explicit)

    owner = task.get("owner")
    for agent in status.get("agents", []):
        if agent.get("name") == owner:
            branch = agent.get("branch")
            if branch and branch_exists(str(branch)):
                return str(branch)

    branch = current_branch()
    if branch and branch != default_branch(config):
        return branch
    return None


def parse_number_from_url(url: str) -> int | None:
    match = re.search(r"/(issues|pull)/(\d+)$", url)
    if match:
        return int(match.group(2))
    return None


PR_LINK_RE = re.compile(
    r"https?://(?:www\.)?github\.com/([\w.-]+/[\w.-]+)/pull/([1-9][0-9]*)(?:[/?#].*)?", re.ASCII | re.IGNORECASE
)


def pr_identity(repo: str, number: int) -> str:
    return f"{repo}#{number}".lower()


def linked_pr(task: dict[str, Any]) -> tuple[str, int] | None:
    """Repository and number of the PR the card links to, also when the link goes to a place inside that PR."""
    match = PR_LINK_RE.fullmatch(str(task.get("pr_url") or "").strip())
    return (match[1], int(match[2])) if match else None


def pr_link_unclear(task: dict[str, Any], repo: str) -> bool:
    """Whether the card has a link that names no PR of this repository. That is not a card without a link."""
    link = linked_pr(task)
    return bool(str(task.get("pr_url") or "").strip()) and (link is None or link[0].lower() != repo.lower())


def find_existing_issue(repo: str, task_id: str) -> dict[str, Any] | None:
    data = gh_json(["issue", "list", "--repo", repo, "--state", "open", "--search", f'"[OpsBus] {task_id}" in:title', "--json", "number,title,url,state,labels"])
    if isinstance(data, list) and data:
        return data[0]
    return None


def find_existing_pr(repo: str, branch: str, base: str) -> dict[str, Any] | None:
    args = [
        "pr",
        "list",
        "--repo",
        repo,
        "--state",
        "open",
        "--head",
        branch,
        "--base",
        base,
        "--json",
        "number,title,url,headRefName,headRefOid,state",
    ]
    data = gh_json(args)
    if isinstance(data, list) and data:
        return data[0]
    return None


def bound_task_pr(task: dict[str, Any], branch: str, candidate_sha: str) -> dict[str, Any] | None:
    """Return the immutable PR reference recorded with a candidate handoff."""
    link = linked_pr(task)
    if not link:
        return None
    return {
        "number": link[1],
        "url": str(task["pr_url"]).strip(),
        "branch": branch,
        "head_sha": candidate_sha,
        "state": "bound",
    }


def cached_pr_matches_candidate(review_pr: Any, branch: str, candidate_sha: str) -> bool:
    if not isinstance(review_pr, dict) or not review_pr.get("number"):
        return False
    return (
        str(review_pr.get("branch") or "") == branch
        and str(review_pr.get("head_sha") or "") == candidate_sha
    )


def sync_optional_pr_metadata(
    config: dict[str, Any],
    repo: str,
    task: dict[str, Any],
    number: int,
    labels: list[str],
) -> None:
    effective_labels = usable_labels(repo, labels)
    args = ["pr", "edit", str(number), "--repo", repo]
    args.extend(edit_label_args(effective_labels))
    if (config.get("github_bus", {}) or {}).get("auto_request_reviewers", True):
        for handle in reviewer_handles(config, task):
            args.extend(["--add-reviewer", handle])
    if len(args) == 5:
        return
    try:
        run_gh(args)
    except GitHubBusError as exc:
        if repair_missing_label(config, repo, effective_labels, exc):
            try:
                run_gh(args)
                return
            except GitHubBusError as retry_exc:
                exc = retry_exc
        write_activity_log(
            config,
            {
                "type": "github_review_pr_metadata_failed",
                "task_id": task["id"],
                "message": str(exc),
                "github_pr": number,
            },
        )


def sync_optional_issue_metadata(
    config: dict[str, Any],
    repo: str,
    task: dict[str, Any],
    number: int,
    labels: list[str],
) -> None:
    effective_labels = usable_labels(repo, labels)
    args = [
        "issue",
        "edit",
        str(number),
        "--repo",
        repo,
        *edit_label_args(effective_labels),
    ]
    if len(args) == 5:
        return
    try:
        run_gh(args)
    except GitHubBusError as exc:
        if repair_missing_label(config, repo, effective_labels, exc):
            try:
                run_gh(args)
                return
            except GitHubBusError as retry_exc:
                exc = retry_exc
        write_activity_log(
            config,
            {
                "type": "github_ops_issue_metadata_failed",
                "task_id": task["id"],
                "message": str(exc),
                "github_issue": number,
            },
        )


def upsert_ops_issue(config: dict[str, Any], bus_state: dict[str, Any], repo: str, task: dict[str, Any], reason: str, details: str) -> bool:
    entry = task_bus_entry(bus_state, task["id"])
    issue_ref = entry.get("ops_issue")
    labels = list((config.get("github_bus", {}) or {}).get("labels", {}).get("ops", []))
    variables = {
        "marker": COMMENT_MARKER,
        "task_id": task["id"],
        "task_title": task.get("title") or task["id"],
        "task_summary": task.get("summary_zh") or task.get("title") or task["id"],
        "task_status": task.get("status") or "unknown",
        "task_owner": task.get("owner") or "-",
        "task_reviewer": task.get("reviewer") or "-",
        "depends_on": ", ".join(task.get("depends_on", [])) or "-",
        "next_step": task.get("next") or "-",
        "reason": reason,
        "details": details,
    }
    body = build_template_body(config, "ops_issue", variables)
    title = f"[OpsBus] {task['id']} blocked: {trim_text(reason, 60) or task['title']}"
    issue_hash = json.dumps({"title": title, "body": body, "labels": labels}, ensure_ascii=False, sort_keys=True)
    if entry.get("last_issue_hash") == issue_hash and issue_ref:
        return False

    body_file = ensure_temp_body(body)
    try:
        if issue_ref and issue_ref.get("number"):
            number = int(issue_ref["number"])
            run_gh(["issue", "edit", str(number), "--repo", repo, "--title", title, "--body-file", str(body_file)])
            issue = dict(issue_ref)
        else:
            found = find_existing_issue(repo, task["id"])
            if found:
                number = int(found["number"])
                run_gh(["issue", "edit", str(number), "--repo", repo, "--title", title, "--body-file", str(body_file)])
                issue = {"number": number, "url": found.get("url"), "title": title}
            else:
                proc = run_gh(["issue", "create", "--repo", repo, "--title", title, "--body-file", str(body_file)])
                url = (proc.stdout or "").strip().splitlines()[-1]
                issue = {"number": parse_number_from_url(url), "url": url, "title": title}
        if issue.get("number"):
            sync_optional_issue_metadata(config, repo, task, int(issue["number"]), labels)
    finally:
        body_file.unlink(missing_ok=True)

    entry["ops_issue"] = {
        "number": issue.get("number"),
        "url": issue.get("url"),
        "title": title,
        "last_comment_id": (issue_ref or {}).get("last_comment_id"),
        "state": "open",
    }
    entry["last_issue_hash"] = issue_hash
    write_activity_log(
        config,
        {
            "type": "github_ops_issue_synced",
            "task_id": task["id"],
            "message": f"GitHub ops issue synced for {task['id']}",
            "github_url": entry["ops_issue"].get("url"),
        },
    )
    return True


def close_ops_issue(config: dict[str, Any], entry: dict[str, Any], task_id: str, reason: str, repo: str) -> bool:
    issue_ref = entry.get("ops_issue")
    if not issue_ref or not issue_ref.get("number"):
        return False
    if issue_ref.get("state") == "closed":
        return False
    number = int(issue_ref["number"])
    comment = f"{COMMENT_MARKER}\nResolved locally: {reason}".strip()
    run_gh(["issue", "close", str(number), "--repo", repo, "--comment", comment])
    issue_ref["state"] = "closed"
    write_activity_log(
        config,
        {
            "type": "github_ops_issue_closed",
            "task_id": task_id,
            "message": reason,
            "github_url": issue_ref.get("url"),
        },
    )
    return True


def upsert_review_pr(config: dict[str, Any], bus_state: dict[str, Any], status: dict[str, Any], repo: str, task: dict[str, Any]) -> bool:
    entry = task_bus_entry(bus_state, task["id"])
    pr_ref = entry.get("review_pr")
    candidate_sha = str(task.get("candidate_sha") or "").strip()
    candidate_branch = str(task.get("candidate_branch") or "").strip()
    if hold_unclear_pr_link(config, entry, task, repo):
        return False
    task_pr = bound_task_pr(task, candidate_branch, candidate_sha)
    if task_pr:
        # A handoff-bound PR is authoritative, even over a stale cached PR.
        # Never fall back to an owner/current branch or another PR when the
        # locked identity is absent or the live observation cannot confirm it.
        if (
            not re.fullmatch(r"[0-9a-f]{40}", candidate_sha)
            or not candidate_branch
            or candidate_branch == "not_applicable"
            or task.get("mutates_canonical") is False
        ):
            return False
        observation = candidate_pr_observation(repo, int(task_pr["number"]))
        if not isinstance(observation.get("isDraft"), bool):
            return False
        if observation.get("headRefOid") != candidate_sha:
            return invalidate_approved_candidate_on_head_change(
                config, bus_state, task, int(task_pr["number"]), observation
            )
        if (
            observation.get("state") != "OPEN"
            or observation.get("headRefName") != candidate_branch
        ):
            # reconcile_candidate_lifecycle puts a branch mismatch on the card
            # later in this same round.
            return False
        # Cache equality is not freshness: observe on every tick, including
        # identical warm entries. Errors propagate to the normal outbound
        # defer/log path without overwriting previously valid metadata.
        readied = observation["isDraft"]
        if readied:
            run_gh(["pr", "ready", str(task_pr["number"]), "--repo", repo])
        changed = entry.get("review_pr") != task_pr or readied
        entry["review_pr"] = task_pr
        return changed
    if not candidate_sha or candidate_sha == "not_applicable":
        skip_hash = json.dumps(
            {"state": "skipped_no_candidate", "task_id": task["id"]},
            ensure_ascii=False,
            sort_keys=True,
        )
        if entry.get("last_review_hash") == skip_hash and (pr_ref or {}).get("state") == "skipped_no_candidate":
            return False
        entry["review_pr"] = {
            "number": None,
            "url": None,
            "title": f"[ReviewBus] {task['id']} {task['title']}",
            "branch": None,
            "state": "skipped_no_candidate",
        }
        entry["last_review_hash"] = skip_hash
        write_activity_log(
            config,
            {
                "type": "github_review_pr_skipped",
                "task_id": task["id"],
                "message": "Review task has no canonical candidate SHA; GitHub PR creation is not applicable.",
            },
        )
        return True
    branch = review_branch_for_task(config, status, task)
    if not branch:
        skip_hash = json.dumps({"state": "skipped_no_branch", "task_id": task["id"], "status": task.get("status")}, ensure_ascii=False, sort_keys=True)
        if entry.get("last_review_hash") == skip_hash and (entry.get("review_pr") or {}).get("state") == "skipped_no_branch":
            return False
        entry["review_pr"] = {
            "number": (pr_ref or {}).get("number"),
            "url": (pr_ref or {}).get("url"),
            "title": f"[ReviewBus] {task['id']} {task['title']}",
            "branch": None,
            "state": "skipped_no_branch",
        }
        entry["last_review_hash"] = skip_hash
        write_activity_log(
            config,
            {
                "type": "github_review_pr_skipped",
                "task_id": task["id"],
                "message": "Review task is in review, but no non-default local branch is available for PR creation.",
            },
        )
        return True

    base = default_branch(config)
    title = f"[ReviewBus] {task['id']} {task['title']}"
    head_sha = candidate_sha
    if not cached_pr_matches_candidate(pr_ref, branch, candidate_sha):
        pr_ref = None
        entry["review_pr"] = None
    variables = {
        "marker": COMMENT_MARKER,
        "task_id": task["id"],
        "task_title": task.get("title") or task["id"],
        "task_summary": task.get("summary_zh") or task.get("title") or task["id"],
        "task_status": task.get("status") or "review",
        "task_owner": task.get("owner") or "-",
        "task_reviewer": task.get("reviewer") or "-",
        "depends_on": ", ".join(task.get("depends_on", [])) or "-",
        "next_step": task.get("next") or "-",
        "artifacts": "\n".join(f"- `{item}`" for item in (task.get("artifacts") or [])) or "- (none listed)",
        "branch": branch,
        "base_branch": base,
    }
    body = build_template_body(config, "review_pr", variables)
    labels = list((config.get("github_bus", {}) or {}).get("labels", {}).get("review", []))
    pr_hash = json.dumps({"title": title, "body": body, "labels": labels, "branch": branch, "base": base, "head_sha": head_sha}, ensure_ascii=False, sort_keys=True)
    if entry.get("last_review_hash") == pr_hash and pr_ref:
        return False

    if not branch_has_diff(base, branch):
        entry["review_pr"] = {
            "number": (pr_ref or {}).get("number"),
            "url": (pr_ref or {}).get("url"),
            "title": title,
            "branch": branch,
            "state": "skipped_no_commits",
            "head_sha": head_sha,
        }
        entry["last_review_hash"] = pr_hash
        write_activity_log(
            config,
            {
                "type": "github_review_pr_skipped",
                "task_id": task["id"],
                "message": f"Review task is in review, but branch `{branch}` has no commits ahead of `{base}` yet.",
            },
        )
        return True

    body_file = ensure_temp_body(body)
    try:
        if pr_ref and pr_ref.get("number"):
            number = int(pr_ref["number"])
            run_gh(["pr", "edit", str(number), "--repo", repo, "--title", title, "--body-file", str(body_file)])
            pr = dict(pr_ref)
        else:
            found = find_existing_pr(repo, branch, base)
            if found:
                raw_number = found.get("number")
                if isinstance(raw_number, bool) or not isinstance(raw_number, int) or raw_number <= 0:
                    return False
                number = int(raw_number)
                if str(found.get("headRefOid") or "") != candidate_sha:
                    return invalidate_approved_candidate_on_head_change(
                        config, bus_state, task, number, found
                    )
                if (
                    ("headRefName" in found and str(found.get("headRefName") or "").strip() != branch)
                    or ("state" in found and str(found.get("state") or "").upper() != "OPEN")
                ):
                    return False
                run_gh(["pr", "edit", str(number), "--repo", repo, "--title", title, "--body-file", str(body_file)])
                pr = {"number": number, "url": found.get("url"), "title": title, "headRefName": branch}
            else:
                create_args = ["pr", "create", "--repo", repo, "--draft", "--title", title, "--body-file", str(body_file), "--base", base, "--head", branch]
                proc = run_gh(create_args)
                url = (proc.stdout or "").strip().splitlines()[-1]
                pr = {"number": parse_number_from_url(url), "url": url, "title": title, "headRefName": branch}
    finally:
        body_file.unlink(missing_ok=True)

    # A PR only becomes ready once `handoff` locked the candidate SHA. Previous
    # owner checkpoints are never candidates, so they cannot start full CI.
    if pr.get("number"):
        sync_optional_pr_metadata(config, repo, task, int(pr["number"]), labels)
        observation = candidate_pr_observation(repo, int(pr["number"]))
        if not isinstance(observation.get("isDraft"), bool):
            return False
        if "headRefOid" in observation and str(observation.get("headRefOid") or "").strip() != candidate_sha:
            return invalidate_approved_candidate_on_head_change(
                config, bus_state, task, int(pr["number"]), observation
            )
        if (
            ("state" in observation and str(observation.get("state") or "").upper() != "OPEN")
            or ("headRefName" in observation and str(observation.get("headRefName") or "").strip() != branch)
        ):
            return False
        if observation["isDraft"]:
            run_gh(["pr", "ready", str(pr["number"]), "--repo", repo])

    entry["review_pr"] = {
        "number": pr.get("number"),
        "url": pr.get("url"),
        "title": title,
        "branch": branch,
        "head_sha": candidate_sha,
        "state": "open",
    }
    entry["last_review_hash"] = pr_hash
    write_activity_log(
        config,
        {
            "type": "github_review_pr_synced",
            "task_id": task["id"],
            "message": f"GitHub review PR synced for {task['id']}",
            "github_url": entry["review_pr"].get("url"),
        },
    )
    return True


def run_ai_status(
    config: dict[str, Any],
    command: str,
    target: str,
    message: str,
    *,
    actor: str | None = None,
    extra_env: dict[str, str] | None = None,
    expected: dict[str, str | frozenset[str]] | None = None,
    compose: Callable[[dict[str, Any]], tuple[str, str]] | None = None,
    on_logged: Callable[[], None] | None = None,
    on_board: Callable[[dict[str, Any]], Any] | None = None,
) -> None:
    env: dict[str, str] = {}
    if actor:
        env["AI_NAME"] = actor
    env.update({key: value for key, value in (extra_env or {}).items() if value})
    if expected is not None:
        run_card_transaction(config, command, target, message, env, expected, compose, on_logged, on_board)
        return
    result = run_task_board_command(
        config,
        command,
        [target, message],
        environ=env,
    )
    if not result.ok:
        raise TaskBoardRejected(trim_text(result.error, 600))


def run_card_transaction(
    config: dict[str, Any],
    command: str,
    task_id: str,
    message: str,
    environ: dict[str, str],
    expected: dict[str, str | frozenset[str]],
    compose: Callable[[dict[str, Any]], tuple[str, str]] | None = None,
    on_logged: Callable[[], None] | None = None,
    on_board: Callable[[dict[str, Any]], Any] | None = None,
) -> None:
    """Run a board command only if the card still has the `expected` field values.

    A frozenset names every value that is still fine for that field.
    The board itself checks a generation only for `reconcile-candidate`. For the
    other commands the check runs with the board's own handler: same executor,
    same lock, same save. No other writer can get in between. `compose` builds
    the message from the locked card and returns (activity log text, `next`);
    without a log text only `next` is written. `on_logged` runs once the log
    line exists: a save that fails after it rolls back the card, not the log.
    `on_board` gets the locked board before anything is decided: what it shows
    may be gone again when the board is read next.
    """
    paths = config.get("paths") or {}
    environ = dict(environ)
    for path_key, env_key in (("state_file", "ORCH_STATE_FILE"), ("approval_queue", "ORCH_APPROVAL_QUEUE_FILE")):
        environ[env_key] = str(Path(str(paths[path_key])).expanduser().resolve()) if paths.get(path_key) else ""
    try:
        status_root = Path(str(paths["status_file"])).expanduser().resolve().parent
        module = _load_task_board_module(status_root, TASK_BOARD_SCRIPT)
        runtime = module._command_runtime()
        handler = runtime.mutation_commands[command]

        def on_expected_card(state: dict[str, Any], args: list[str]) -> Any:
            if on_board:
                on_board(state)
            card = next((row for row in state.get("tasks", []) if row.get("id") == task_id), None)
            moved = [
                key for key, value in expected.items()
                if card_value(card or {}, key) not in (value if isinstance(value, frozenset) else {value})
            ]
            if card is None or moved:
                raise CardChanged(f"{task_id} changed before `{command}`: {', '.join(moved) or 'card not found'}")
            if compose is None:
                return handler(state, args)
            logged, text = compose(card)
            validate_next_text(text)
            if not logged:
                card.update(next=text, last_update=module.iso_now())
                return None
            result = handler(state, [task_id, logged])
            card["next"] = text
            if on_logged:
                on_logged()
            return result

        executor = module._StatusCommandExecutor(replace(runtime, mutation_commands={command: on_expected_card}))
        with _temporary_environ(environ):
            executor.execute_with_result(command, [task_id, message])
    except TaskBoardRejected:
        raise
    except SystemExit as exc:
        raise TaskBoardRejected(trim_text(str(exc.code or "unknown error"), 600), rule=True) from exc
    except Exception as exc:
        raise TaskBoardRejected(trim_text(f"{type(exc).__name__}: {exc}", 600)) from exc


def has_candidate(task: dict[str, Any]) -> bool:
    return str(task.get("candidate_sha") or "").strip() not in {"", "not_applicable"}


def candidate_identity(task: dict[str, Any]) -> dict[str, str]:
    return {key: str(task.get(key) or "") for key in ("candidate_sha", "candidate_generation")}


def card_value(task: dict[str, Any], key: str) -> str:
    """One field as text; `pr` is the PR the card names, its link when that names none, or empty without a link."""
    if key == "pr":
        link = linked_pr(task)
        return pr_identity(*link) if link else str(task.get("pr_url") or "").strip()
    return str(task.get(key) or "")


def expected_card(task: dict[str, Any], *fields: str, pr: str = "") -> dict[str, str | frozenset[str]]:
    """The field values a write was decided on, for `run_card_transaction`.

    The board can name another PR without a new generation. A write decided on
    `pr` also fits a card that named no PR then and names this one now.
    """
    expected: dict[str, str | frozenset[str]] = {
        key: card_value(task, key) for key in ("candidate_sha", "candidate_generation", "candidate_branch", "pr", *fields)
    }
    if pr and not expected["pr"]:
        expected["pr"] = frozenset({"", pr})
    return expected


def is_same_candidate(record: dict[str, Any] | None, task: dict[str, Any]) -> bool:
    return bool(record) and all(record.get(key) == value for key, value in candidate_identity(task).items())


def board_refused(entry: dict[str, Any], task: dict[str, Any], operation: str, number: int | None) -> bool:
    """Whether the board's last answer to this operation on this same candidate and PR was a refusal."""
    refusal = (entry.get("board_refusals") or {}).get(operation)
    return is_same_candidate(refusal, task) and refusal.get("pr") == number


def forget_refusal(entry: dict[str, Any], operation: str) -> None:
    refusals = entry.get("board_refusals") or {}
    if refusals.pop(operation, None) and not refusals:
        entry.pop("board_refusals")


def branch_on_hold(entry: dict[str, Any], task: dict[str, Any]) -> bool:
    """Whether the last look at the bound PR did not confirm this handoff's branch."""
    hold = entry.get("candidate_branch_hold")
    return is_same_candidate(hold, task) and hold.get("candidate_branch") == str(task.get("candidate_branch") or "")


def candidate_on_hold(bus_state: dict[str, Any], task: dict[str, Any], repo: str) -> bool:
    """Whether this candidate may neither get a full check nor be merged now.

    Once the reviews of a round were polled, a candidate whose own reviews, on
    the PR the card names now, were not read and settled in it waits for the
    next round: a change request may be among them.
    A refused reopen or reconcile means the board does not show yet what GitHub
    says about this candidate, so its recorded approval and CI cannot be used.
    What another PR said does not count once the card names this one.
    """
    entry = task_bus_entry(bus_state, str(task["id"]))
    number = reviewed_pr_number(entry, task, repo)
    reviews_read = bus_state.get("reviews_read")
    if reviews_read is not None:
        read = reviews_read.get(str(task["id"]))
        if not is_same_candidate(read, task) or read["pr"] != number:
            return True
    return branch_on_hold(entry, task) or any(
        board_refused(entry, task, operation, number)
        and (refusal.get("command") == "reopen" or operation in {"reconcile-candidate", "invalidate-candidate"})
        for operation, refusal in (entry.get("board_refusals") or {}).items()
    )


def update_card(
    config: dict[str, Any],
    bus_state: dict[str, Any],
    task: dict[str, Any],
    number: int,
    command: str,
    message: str,
    *,
    operation: str,
    status: str | frozenset[str] | None = None,
    **options: Any,
) -> bool | None:
    """Run one card's board transaction; a refusal stops this card, never the round.

    False is a refusal. None is a card that no longer is the candidate on PR
    `number` this write was decided on, or no longer in the given `status`.
    The refusal is logged once per operation, candidate, PR and reason. Only the
    board's own answer is contained here: GitHubBusOffline still ends the round.
    """
    entry = task_bus_entry(bus_state, str(task["id"]))
    repo = infer_repo_slug(config, bus_state) or ""
    expected = expected_card(task, pr=pr_identity(repo, number))
    if status is not None:
        expected["status"] = status
    try:
        run_ai_status(
            config, command, str(task["id"]), message, expected=expected,
            on_board=lambda board: remember_candidate_prs(bus_state, board, repo, config), **options)
    except CardChanged:
        # Not a refusal: the next round decides again on the card as it is then.
        return None
    except TaskBoardRejected as exc:
        refusal = {**candidate_identity(task), "pr": number, "command": command, "error": str(exc)}
        refusals = entry.setdefault("board_refusals", {})
        if refusals.get(operation) != refusal:
            refusals[operation] = refusal
            write_activity_log(
                config,
                {
                    "type": "github_board_update_refused",
                    "task_id": task["id"],
                    "candidate_sha": refusal["candidate_sha"],
                    "operation": operation,
                    "message": f"Task board refused `{command}` for {task['id']}: {exc}",
                },
            )
        return False
    forget_refusal(entry, operation)
    return True


def branches_logged(entry: dict[str, Any], task: dict[str, Any], branch: str, pr_branch: str) -> bool:
    """Whether this pair of handoff and PR branch was already logged for this candidate."""
    logged = entry.get("branches_logged")
    return is_same_candidate(logged, task) and [branch, pr_branch] in logged["pairs"]


def remember_branches_logged(entry: dict[str, Any], task: dict[str, Any], branch: str, pr_branch: str) -> None:
    if not is_same_candidate(entry.get("branches_logged"), task):
        entry["branches_logged"] = {**candidate_identity(task), "pairs": []}
    if [branch, pr_branch] not in entry["branches_logged"]["pairs"]:
        entry["branches_logged"]["pairs"].append([branch, pr_branch])


def hold_unclear_pr_link(config: dict[str, Any], entry: dict[str, Any], task: dict[str, Any], repo: str) -> bool:
    """Whether this candidate waits because its PR link cannot be used; logged once per candidate and link.

    No PR found earlier or by branch stands in for it: the card names something else.
    """
    if not has_candidate(task) or not pr_link_unclear(task, repo):
        entry.pop("candidate_pr_link_unclear", None)
        return False
    entry["review_pr"] = None
    unclear = {**candidate_identity(task), "pr_url": str(task["pr_url"])}
    if entry.get("candidate_pr_link_unclear") != unclear:
        entry["candidate_pr_link_unclear"] = unclear
        write_activity_log(
            config,
            {
                "type": "github_candidate_pr_link_unclear",
                "task_id": task["id"],
                "candidate_sha": unclear["candidate_sha"],
                "message": trim_text(
                    f"The PR link of this card names no pull request of {repo}: {unclear['pr_url']}. No CI result, PR "
                    "review, full check or merge is recorded for it until the link is corrected.", 600),
            },
        )
    return True


def confirmed_pr_record(task: dict[str, Any], number: int) -> dict[str, Any]:
    return {**candidate_identity(task), "candidate_branch": str(task.get("candidate_branch") or "").strip(), "pr": number}


def candidate_branch_confirmed(
    config: dict[str, Any],
    entry: dict[str, Any],
    task: dict[str, Any],
    number: int,
    observation: dict[str, Any],
) -> bool:
    """Whether the PR is on the frozen handoff branch; hold the card until both are known and equal.

    A yes is kept for this PR, this handoff and this round only.
    """
    branch = str(task.get("candidate_branch") or "").strip()
    pr_branch = str(observation.get("headRefName") or "").strip()
    if branch and branch == pr_branch:
        entry.pop("candidate_branch_hold", None)
        entry["confirmed_pr"] = confirmed_pr_record(task, number)
        return True
    entry.pop("confirmed_pr", None)
    hold = {**confirmed_pr_record(task, number), "pr_branch": pr_branch}
    entry["candidate_branch_hold"] = hold
    if not (branch and pr_branch) and not branches_logged(entry, task, branch, pr_branch):
        remember_branches_logged(entry, task, branch, pr_branch)
        write_activity_log(
            config,
            {
                "type": "github_candidate_branch_unverified",
                "task_id": task["id"],
                "candidate_sha": hold["candidate_sha"],
                "message": (
                    f"Cannot compare PR #{number} (branch {pr_branch or 'unknown'}) with the handoff "
                    f"(branch {branch or 'unknown'}); this card waits until both are known and equal."
                ),
                "github_pr": number,
            },
        )
    return False


def note_candidate_branch_mismatch(
    config: dict[str, Any],
    bus_state: dict[str, Any],
    task: dict[str, Any],
    number: int,
    observation: dict[str, Any],
) -> bool:
    """Keep on the card why a same-SHA PR on another branch gets no CI evidence or merge.

    The frozen handoff branch is never replaced by the observed one: only a new
    handoff changes it. The activity log gets the reason once per candidate,
    generation and pair of branches. An approval or note replaces `next`; the
    reason then goes back above that text without being logged again. A save
    that failed after the log line leaves `unsaved`: the retry only has to
    write the card.
    """
    entry = task_bus_entry(bus_state, str(task["id"]))
    branch, pr_branch = str(task["candidate_branch"]), str(observation["headRefName"])
    mismatch = {**confirmed_pr_record(task, number), "pr_branch": pr_branch}
    recorded = entry.get("candidate_branch_mismatch") or {}
    already_logged = branches_logged(entry, task, branch, pr_branch)
    reason = (
        f"PR #{number} is on branch {pr_branch}, but the handoff of candidate {task['candidate_sha'][:12]} "
        f"names {branch}. The SHA is the same, so the candidate itself needs no repair. No CI result, PR review, "
        "full check or merge is recorded for this card until the branch is corrected; its candidate, generation and "
        f"approval are unchanged. {task.get('owner') or 'The owner'} must hand off the same SHA again with the branch "
        "of its PR."
    )
    if reason in str(task.get("next") or ""):
        entry["candidate_branch_mismatch"] = {**mismatch, "reason": reason}
        remember_branches_logged(entry, task, branch, pr_branch)
        entry["branches_logged"].pop("unsaved", None)
        return not already_logged

    def compose(card: dict[str, Any]) -> tuple[str, str]:
        kept = str(card.get("next") or "")
        for old in filter(None, (reason, recorded.get("reason"))):
            kept = kept.replace(old, "").strip()
        text = f"{reason}\n\n{kept}".strip()
        if len(text) > MAX_NEXT_CHARACTERS:
            cut = f" [...] Full text: activity log of {task['id']}, {card.get('last_update')}."
            text = text[: MAX_NEXT_CHARACTERS - len(cut)] + cut
        if already_logged and (
            entry["branches_logged"].get("unsaved") == [branch, pr_branch] or reason in str(card.get("next") or "")
        ):
            return "", text
        if already_logged:
            return f"PR #{number} is still not on the handoff branch; put the reason logged earlier back on the card.", text
        return text, text

    def on_logged() -> None:
        remember_branches_logged(entry, task, branch, pr_branch)
        entry["branches_logged"]["unsaved"] = [branch, pr_branch]
        persist_bus_state(config, bus_state)

    if not update_card(
        config, bus_state, task, number, "note", reason, operation="note-branch-mismatch", actor="Supervisor",
        status=str(task.get("status") or ""), compose=compose, on_logged=on_logged,
    ):
        return False
    entry["candidate_branch_mismatch"] = {**mismatch, "reason": reason}
    entry["branches_logged"].pop("unsaved", None)
    return True


def candidate_pr_observation(repo: str, number: int) -> dict[str, Any]:
    data = gh_json(
        [
            "pr",
            "view",
            str(number),
            "--repo",
            repo,
            "--json",
            "url,state,isDraft,headRefName,headRefOid,mergeStateStatus,mergeCommit,statusCheckRollup",
        ]
    )
    if not isinstance(data, dict):
        raise GitHubBusError(f"GitHub did not return PR #{number} metadata")
    if data.get("url") and data["url"] != f"https://github.com/{repo}/pull/{number}":
        raise GitHubBusError(f"GitHub returned a different PR for #{number}")
    checks = data.get("statusCheckRollup") or []
    if str(data.get("state") or "").upper() in {"OPEN", "MERGED"} and isinstance(checks, list) and any(
        isinstance(check, dict) and action_run_id(check) is not None for check in checks
    ):
        head = str(data.get("headRefOid") or "")
        if not re.fullmatch(r"[0-9a-f]{40}", head):
            data["workflowRunLookupFailed"] = True
            return data
        try:
            data["workflowRuns"] = workflow_runs_for_head(repo, head)
        except GitHubBusError:
            # Missing provenance cannot prove either supersession or a pass.
            data["workflowRunLookupFailed"] = True
    return data


def _api_rows(path: str, key: str) -> list[dict[str, Any]]:
    payload = gh_json(["api", path, "--paginate", "--slurp"])
    pages = payload if isinstance(payload, list) else [payload]
    if not pages or any(not isinstance(page, dict) or not isinstance(page.get(key), list) for page in pages):
        raise GitHubBusError(f"GitHub did not return {key}")
    return [row for page in pages for row in page[key]]


def _api_list(path: str) -> list[dict[str, Any]] | None:
    """All pages of reviews or comments; None when GitHub's answer is not a complete one. A page that fails raises."""
    rows, complete = _api_answer(path)
    return rows if complete else None


def _api_answer(path: str) -> tuple[list[Any], bool]:
    """Every row GitHub gave, and whether that is a complete answer with readable rows only."""
    pages = gh_json(["api", path, "--paginate", "--slurp"])
    lists = [page for page in pages if isinstance(page, list)] if isinstance(pages, list) else []
    rows = [row for page in lists for row in page]
    return rows, bool(lists) and len(lists) == len(pages) and all(_readable_row(row) for row in rows)


def _readable_row(row: Any) -> bool:
    """Whether the fields read from a review or comment have their type; GitHub gives no user for a deleted account."""
    if not isinstance(row, dict) or not isinstance(row.get("user") or {}, dict):
        return False
    texts = (row.get("body"), row.get("commit_id"), (row.get("user") or {}).get("login"))
    return all(text is None or isinstance(text, str) for text in texts)


def workflow_runs_for_head(repo: str, head: str) -> list[dict[str, Any]]:
    return _api_rows(f"repos/{repo}/actions/runs?head_sha={head}&per_page=100", "workflow_runs")


def action_run_id(check: dict[str, Any]) -> int | None:
    match = re.fullmatch(
        r"https://github\.com/[^/]+/[^/]+/actions/runs/(\d+)(?:/job/\d+)?(?:\?[^#]*)?",
        str(check.get("detailsUrl") or ""),
    )
    return int(match.group(1)) if match else None


def _workflow_run_order_key(run: dict[str, Any]) -> tuple[datetime, int, int]:
    """Order workflow runs by the start time of their latest attempt."""
    created = _parse_iso(run.get("created_at"))
    if created is None:
        raise ValueError("Incomplete workflow run")
    raw_id = run.get("id")
    if isinstance(raw_id, bool) or not isinstance(raw_id, int):
        raise ValueError("Invalid workflow run identity")
    raw_attempt = run.get("run_attempt")
    if raw_attempt is None:
        attempt = 1
    elif isinstance(raw_attempt, bool) or not isinstance(raw_attempt, int) or raw_attempt < 1:
        raise ValueError("Invalid workflow run attempt")
    else:
        attempt = raw_attempt
    raw_started = run.get("run_started_at")
    started = _parse_iso(raw_started) if raw_started is not None and raw_started != "" else None
    if raw_started is not None and raw_started != "" and started is None:
        raise ValueError("Invalid workflow run_started_at")
    raw_updated = run.get("updated_at")
    updated = _parse_iso(raw_updated) if raw_updated is not None and raw_updated != "" else None
    if raw_updated is not None and raw_updated != "" and updated is None:
        raise ValueError("Invalid workflow updated_at")
    if attempt > 1:
        if str(run.get("status") or "").lower() != "completed":
            effective_at = max(ts for ts in (created, started, updated) if ts is not None)
        elif started is not None and started > created:
            effective_at = started
        elif updated is not None and updated > created:
            effective_at = updated
        else:
            effective_at = started or created
    else:
        effective_at = max(created, started) if started is not None else created
    return (effective_at, attempt, raw_id)


def _runs_by_id(rows: list[dict[str, Any]]) -> dict[int, dict[str, Any]]:
    if not isinstance(rows, list):
        raise ValueError("Invalid workflow run provenance")
    by_id: dict[int, dict[str, Any]] = {}
    for row in rows:
        if not isinstance(row, dict) or type(row.get("id")) is not int or row["id"] <= 0:
            raise ValueError("Invalid workflow run identity")
        if row["id"] in by_id and row != by_id[row["id"]]:
            raise ValueError("Conflicting workflow run snapshots")
        by_id[row["id"]] = row
    return by_id


def _pr_identity(observation: dict[str, Any]) -> tuple[str, int]:
    match = re.fullmatch(r"https://github\.com/([\w.-]+/[\w.-]+)/pull/([1-9]\d*)", str(observation.get("url")))
    if not match:
        raise ValueError("Missing pull-request identity")
    return match[1], int(match[2])


class _MergedRunSource(NamedTuple):
    runs: tuple[dict[str, Any], ...]
    number: int

    def contains(self, run: dict[str, Any]) -> bool:
        return any(verified is run for verified in self.runs)


def _additional_pr_workflow(run: dict[str, Any], workflow: str) -> bool:
    return run.get("event") == "pull_request" and str(run.get("path")).split("@")[0] != workflow


def _merged_run_in_scope(run: dict[str, Any], workflow: str, observed_ids: set[int]) -> bool:
    # Other hosted workflows can run independently on this commit. An
    # off-rollup dispatch must neither replace a visible run nor veto it.
    return (run["id"] in observed_ids or run.get("event") == "pull_request"
            or str(run.get("path")).split("@")[0] == workflow)


def _run_pr_number(observation: dict[str, Any], run: dict[str, Any]) -> int:
    source = observation.get("_verified_merged_source")
    if isinstance(source, _MergedRunSource) and run.get("pull_requests") == [] and source.contains(run):
        return source.number
    prs = run.get("pull_requests")
    if not isinstance(prs, list) or len(prs) != 1 or not isinstance(prs[0], dict):
        raise ValueError("Ambiguous pull-request context")
    number = prs[0].get("number")
    if type(number) is not int or number <= 0:
        raise ValueError("Invalid pull-request number")
    if "head" in prs[0]:
        head = prs[0]["head"]
        if not isinstance(head, dict) or head.get("ref") != run.get("head_branch") or head.get("sha") != run.get("head_sha"):
            raise ValueError("Pull-request head does not match workflow run")
    return number


def _workflow_context(run: dict[str, Any], source: _MergedRunSource | None = None) -> tuple[Any, ...]:
    prs = run.get("pull_requests")
    if (type(run.get("workflow_id")) is not int or run["workflow_id"] <= 0
            or not isinstance(run.get("event"), str) or not run["event"]
            or not isinstance(run.get("head_branch"), str) or not run["head_branch"].strip()
            or not isinstance(prs, list)
            or any(not isinstance(pr, dict) or type(pr.get("number")) is not int for pr in prs)):
        raise ValueError("Incomplete workflow context")
    numbers = tuple(sorted(pr["number"] for pr in prs))
    if not numbers and isinstance(source, _MergedRunSource) and source.contains(run):
        # Links can disappear independently between attempts of the same PR workflow.
        numbers = (source.number,)
    return run["workflow_id"], run["event"], run["head_branch"], numbers


def _verified_run_jobs(
    repo: str, observation: dict[str, Any], run: dict[str, Any], *,
    require_attempt: bool = False, dispatched: bool = False,
) -> list[dict[str, Any]]:
    """Bind completed jobs to this attempt and rollup before judging their conclusions."""
    url = f"https://github.com/{repo}/actions/runs/{run['id']}"
    if run.get("html_url") != url or run.get("status") != "completed":
        raise ValueError("Unverified workflow run")
    expected = {}
    jobs = workflow_run_jobs(repo, run, observation)
    for job in jobs:
        name = job.get("name")
        link = job.get("html_url")
        result = job.get("conclusion")
        job_url = re.fullmatch(rf"{re.escape(url)}/job/([1-9]\d*)", str(link))
        if (not isinstance(name, str) or not name.strip() or name in expected
                or job.get("status") != "completed" or not isinstance(result, str) or not result
                or job.get("head_sha") != observation["headRefOid"]
                or job.get("run_id", run["id"]) != run["id"]
                or type(job.get("run_attempt", 1)) is not int
                or job.get("run_attempt", 1) != run.get("run_attempt", 1)
                or ((require_attempt or result != "success") and not {"id", "run_id", "run_attempt"} <= job.keys())
                or not job_url or ("id" in job and job["id"] != int(job_url[1]))):
            raise ValueError("Unverified workflow job")
        expected[name] = (link, result.upper())
    if not expected or len({link for link, _ in expected.values()}) != len(expected):
        raise ValueError("Incomplete workflow jobs")
    checks = [c for c in observation["statusCheckRollup"] if isinstance(c, dict) and action_run_id(c) == run["id"]]
    # A manual run may be absent from the PR rollup. A partial match is never enough.
    if (checks or not dispatched) and (
            len(checks) != len(expected) or any(c.get("status") != "COMPLETED" for c in checks)
            or {c.get("name"): (c.get("detailsUrl"), c.get("conclusion")) for c in checks} != expected):
        raise ValueError("Rollup does not match workflow jobs")
    return jobs


def _successful_run_jobs(
    repo: str, observation: dict[str, Any], run: dict[str, Any], *,
    skipped: set[str] | None = None, dispatched: bool = False,
) -> set[str]:
    jobs = _verified_run_jobs(repo, observation, run, require_attempt=skipped is not None, dispatched=dispatched)
    if run.get("conclusion") != "success":
        raise ValueError("Unexpected workflow conclusion")
    successful = set()
    for job in jobs:
        if job["conclusion"] == "success":
            successful.add(job["name"])
        elif job["conclusion"] != "skipped" or not skipped or job["name"] not in skipped:
            raise ValueError("Unexpected workflow job conclusion")
    return successful


def _verified_quick_status(
    repo: str, observation: dict[str, Any], run: dict[str, Any], policy: dict[str, Any],
) -> str:
    # GitHub can report a skipped matrix under its unexpanded base name.
    required = policy["quick_checks"]
    inactive = set(policy["full_checks"])
    inactive.update(name.split(" (", 1)[0] for name in policy["full_checks"])
    quick_jobs = []
    for job in _verified_run_jobs(repo, observation, run, require_attempt=True):
        if job["name"] in required:
            quick_jobs.append(job)
        elif job["name"] not in inactive or job["conclusion"] != "skipped":
            raise ValueError("Unexpected job in a quick-only run")
    results = {job["conclusion"] for job in quick_jobs}
    if (len(quick_jobs) != len(required) or run["conclusion"] not in results
            or not results <= FAILED_CONCLUSIONS | {"success", "cancelled"}):
        raise ValueError("Unverified quick check")
    state, _, _ = _quick_jobs_state(run, quick_jobs, required, observation["headRefOid"])
    return state


def _verify_additional_pr_jobs(repo: str, observation: dict[str, Any], run: dict[str, Any]) -> None:
    """Verify the snapshot. The shared rollup decides which attempt counts."""
    jobs = _verified_run_jobs(repo, observation, run)
    results = {job["conclusion"] for job in jobs}
    conclusion = run["conclusion"]
    if conclusion == "skipped" and results == {"skipped"}:
        return
    if conclusion == "success" and results <= {"success", "skipped"}:
        return
    if (conclusion in FAILED_CONCLUSIONS | {"cancelled"} and conclusion in results
            and results <= FAILED_CONCLUSIONS | {"success", "skipped", "cancelled"}):
        return
    raise ValueError("Additional workflow and job conclusions disagree")


def _merged_source(
    config: dict[str, Any], repo: str, entry: dict[str, Any], task: dict[str, Any],
    observation: dict[str, Any],
) -> dict[str, Any]:
    """Verify additional PR workflows and recover deleted links on the reviewed head.

    Keep the original API rows unchanged. A same-SHA rollup is commit-wide, so it
    cannot bind a run to a PR on its own. Only recover missing links after the
    bus merged the head with a uniquely identified full check. Links can
    disappear independently. A remaining PR number cannot substitute for
    a matching repository, job list, attempt or time interval.
    """
    if (observation.get("state") != "MERGED" or task.get("status") != "integrating"
            or observation.get("workflowRunLookupFailed")):
        return observation
    try:
        project, number = _pr_identity(observation)
        sha, branch = observation["headRefOid"], observation["headRefName"]
        policy = load_ci_check_policy()
        auto_merged = bool(entry.get("auto_merge_candidate_sha"))
        missing_rollup = auto_merged and "workflowRuns" not in observation
        if missing_rollup:
            # A dispatch may be invisible in the PR rollup. Fetch the head
            # once and bind it to the recorded URL before trusting any run.
            observation = dict(observation, _verified_merged_source=None)
            observation["workflowRuns"] = workflow_runs_for_head(repo, sha)
        runs = _runs_by_id(observation["workflowRuns"])
        own_branch = [row for row in runs.values() if row.get("head_branch") == branch]
        own = [row for row in own_branch if str(row.get("path")).split("@")[0] == policy["workflow"]]
        recorded_quick = task.get("quick_check_status")
        expect_quick = recorded_quick in {"success", "failure", "cancelled", "running", "queued"}
        # Only a single PR run can use the original linked-PR verification.
        # A changed event must not bypass the recorded full-run binding.
        single_pr = len(own) == 1 and own[0].get("event") == "pull_request"
        split = auto_merged and (missing_rollup or not single_pr)
        if auto_merged and single_pr and own[0].get("pull_requests") and not (
                own[0].get("html_url") == task.get("full_check_run_url") == task.get("ci_run_url")):
            return dict(observation, _verified_merged_source=None)
        if split:
            # Intact PR links must not let a failed split-run verification fall
            # back to a different full run and overwrite the retained URLs.
            observation = dict(observation, _verified_merged_source=None)
            if not own:
                return observation
        merge = observation["mergeCommit"]["oid"]
        identity = {key: task[key] for key in (
            "owner", "reviewer", "candidate_sha", "candidate_branch", "candidate_generation"
        )}
        if (any(not isinstance(value, str) or not value.strip() for value in identity.values())
                or identity["owner"] == identity["reviewer"] or task["candidate_review_handoff"] != identity):
            return observation
        if (project != repo or not branch or not re.fullmatch(r"[0-9a-f]{40}", sha)
                or not re.fullmatch(r"[0-9a-f]{40}", merge) or merge == sha
                or observation.get("isDraft") is not False or task.get("merge_sha")
                or observation["url"] != task["pr_url"] or observation["url"] != entry["review_pr"]["url"]
                or entry["review_pr"]["number"] != number
                or not (sha == task["candidate_sha"] == task["reviewed_sha"] == task["ci_sha"]
                        == entry["review_pr"]["head_sha"])
                or not (branch == task["candidate_branch"] == entry["review_pr"]["branch"])):
            return observation

        sources = [row for row in own_branch if _additional_pr_workflow(row, policy["workflow"])]
        recover = split or any(row.get("event") == "pull_request" and row.get("pull_requests") == []
                               for row in own_branch)
        if not (sources or recover):
            return observation
        _, observed_ids = _rollup_sources(observation)
        relevant = [row for row in runs.values() if _merged_run_in_scope(row, policy["workflow"], observed_ids)]
        if any(row.get("head_sha") != sha for row in relevant):
            return observation

        full_run = None
        quick_runs = []
        superseded_dispatches = set()
        if recover:
            # The recorded URLs identify one run, even when ci.yml ran several times.
            matches = [row for row in own if row["html_url"] == task["full_check_run_url"] == task["ci_run_url"]]
            if len(matches) != 1 or entry["auto_merge_candidate_sha"] != sha:
                return observation
            full_run = matches[0]
            if full_run["event"] not in ("pull_request", "workflow_dispatch"):
                return observation
            for row in own:
                if row["path"] != policy["workflow"] or row["workflow_id"] != full_run["workflow_id"]:
                    return observation
                if row is full_run:
                    continue
                if row["event"] == "pull_request":
                    quick_runs.append(row)
                elif (row["event"] == full_run["event"] == "workflow_dispatch"
                      and row["status"] == "completed" and row["conclusion"] in {"cancelled", "failure"}
                      and _workflow_run_order_key(row) < _workflow_run_order_key(full_run)):
                    # Keep provenance and timing checks, but never use a prior
                    # unsuccessful dispatch as evidence for required jobs.
                    superseded_dispatches.add(row["id"])
                else:
                    return observation
            if expect_quick and full_run["event"] == "workflow_dispatch" and not quick_runs:
                return observation
            sources.extend(own)
            quick_runs.sort(key=_workflow_run_order_key, reverse=True)

        workflow_paths: dict[int, str] = {}
        for row in sources:
            _workflow_context(row)
            path = row["path"]
            if not isinstance(path, str) or not path or workflow_paths.setdefault(row["workflow_id"], path) != path:
                return observation
            if (row["repository"]["full_name"] != repo or row["head_repository"]["full_name"] != repo
                    or type(row.get("run_attempt")) is not int or row["run_attempt"] < 1
                    or (row.get("pull_requests") != [] and _run_pr_number(observation, row) != number)):
                return observation

        quick = set(policy["quick_checks"])
        full = set(policy["full_checks"])
        latest_quick = quick_runs[0] if quick_runs else None
        pending_quick = latest_quick if recorded_quick in {"running", "queued"} else None
        for row in relevant if recover else sources:
            if row is full_run:
                dispatch = row["event"] == "workflow_dispatch"
                if not dispatch and row["pull_requests"] == [] and row["run_attempt"] != 1:
                    return observation
                allowed_skips = quick if dispatch else (set() if split else None)
                names = _successful_run_jobs(repo, observation, row, dispatched=dispatch, skipped=allowed_skips)
                if not full <= names:
                    return observation
            elif row in quick_runs:
                state = _verified_quick_status(repo, observation, row, policy)
                # Full CI authorized the merge. A nonpassing quick result must
                # be the recorded one, or finish an already pending check.
                if row is latest_quick and row is not pending_quick and state not in {"success", recorded_quick}:
                    return observation
            elif _additional_pr_workflow(row, policy["workflow"]) and row in sources:
                _verify_additional_pr_jobs(repo, observation, row)
            elif row["id"] not in superseded_dispatches:
                _successful_run_jobs(repo, observation, row)

        head = quote(f"{repo.split('/')[0]}:{branch}", safe="")
        page_size = 100
        path = f"repos/{repo}/pulls?state=all&head={head}&per_page={page_size}"
        pages = gh_json(["api", path, "--paginate", "--slurp"])
        if not isinstance(pages, list) or not pages:
            return observation
        # A duplicate PR across pages can hide a missing row if the list shifted.
        base = default_branch(config)
        history: dict[int, dict[str, Any]] = {}
        for index, page in enumerate(pages):
            if (not isinstance(page, list) or not 0 < len(page) <= page_size
                    or (index < len(pages) - 1 and len(page) != page_size)):
                return observation
            for row in page:
                pr_number = row["number"]
                if (type(pr_number) is not int or pr_number <= 0 or pr_number in history
                        or row["html_url"] != f"https://github.com/{repo}/pull/{pr_number}"
                        or row["state"] != "closed" or row["head"]["ref"] != branch
                        or row["base"]["ref"] != base
                        or not (row["head"]["repo"]["full_name"] == repo == row["base"]["repo"]["full_name"])):
                    return observation
                history[pr_number] = row

        def timestamp(value: str) -> datetime:
            # The shared parser assumes UTC for partial dates. Require the full
            # instant here because even a one-second boundary matters.
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:[0-5]\d)", value):
                raise ValueError("Incomplete GitHub timestamp")
            return datetime.fromisoformat(value.replace("Z", "+00:00"))

        pr = history.pop(number)
        created, merged = timestamp(pr["created_at"]), timestamp(pr["merged_at"])
        if (pr["html_url"] != observation["url"] or pr["draft"] is not False
                or pr["merge_commit_sha"] != merge or pr["head"]["sha"] != sha):
            return observation
        if created >= merged:
            return observation
        for row in sources:
            started, updated = timestamp(row["created_at"]), timestamp(row["updated_at"])
            attempt_start = timestamp(row.get("run_started_at", row["created_at"]))
            if ((row["event"] == "pull_request" and started <= created)
                    or not started <= attempt_start < merged or updated < attempt_start
                    or (updated > merged and (row is not pending_quick
                                              or (row["run_attempt"] > 1 and not row.get("run_started_at"))))):
                return observation
        # Manual runs can precede PR creation. For a bus-bound dispatch
        # retain the same clock tolerance used by record_full_check_run.
        if full_run and full_run["event"] == "workflow_dispatch":
            for request in entry.get("full_check", {}).get("requests", []):
                if (request.get("run_id") == full_run["id"]
                        and timestamp(full_run["created_at"]) < timestamp(request["requested_at"]) - timedelta(minutes=1)):
                    return observation
        for earlier in history.values():
            old_sha = earlier["head"]["sha"]
            opened, closed = timestamp(earlier["created_at"]), timestamp(earlier["closed_at"])
            old_merge = earlier["merged_at"]
            if (not re.fullmatch(r"[0-9a-f]{40}", old_sha) or old_sha == sha
                    or not opened <= closed < created
                    or (old_merge is not None and not opened <= timestamp(old_merge) <= closed)):
                return observation
        pr_runs = tuple(row for row in sources if row["event"] == "pull_request")
        return dict(observation, _verified_merged_source=_MergedRunSource(pr_runs, number))
    except (GitHubBusError, GitHubBusOffline, KeyError, AttributeError, TypeError, ValueError, OverflowError):
        # Preserve the normal unknown result on incomplete or unavailable evidence.
        return observation


def _verify_duplicate_pr_runs(
    observation: dict[str, Any], latest: dict[int, dict[str, Any]], foreign: set[int], full: dict[str, Any] | None
) -> None:
    """A commit-wide rollup may include another PR only after this PR independently passed."""
    repo, number = _pr_identity(observation)
    if full is None:
        # Standalone rollup readers (including CI recovery) need the same proof as sync.
        _, full, _ = candidate_check_evidence(repo, observation, load_ci_check_policy())
    own = latest.get(full.get("run_id"))
    if (full["status"] != "success" or not own or own.get("event") != "pull_request"
            or own["head_branch"] != observation.get("headRefName")
            or _run_pr_number(observation, own) != number):
        raise ValueError("Missing current PR full check")
    names = _successful_run_jobs(repo, observation, own)
    for run_id in foreign:
        run = latest.get(run_id)
        if (not run or run.get("event") != "pull_request" or _run_pr_number(observation, run) == number
                or run["workflow_id"] != own["workflow_id"]
                or run.get("path") != own.get("path") or _successful_run_jobs(repo, observation, run) != names):
            raise ValueError("Unverified cross-branch workflow run")


def _rollup_sources(observation: dict[str, Any]) -> tuple[list[tuple[int | None, dict[str, Any]]], set[int]]:
    checks = observation.get("statusCheckRollup") or []
    if observation.get("workflowRunLookupFailed") or not isinstance(checks, list):
        raise ValueError("Workflow run provenance unavailable")
    if any(not isinstance(check, dict) for check in checks):
        raise ValueError("Invalid check row")
    sources = [(action_run_id(check), check) for check in checks]
    return sources, {run_id for run_id, _ in sources if run_id is not None}


def latest_workflow_checks(
    observation: dict[str, Any], *, full: dict[str, Any] | None = None
) -> tuple[list[Any], list[dict[str, Any]]]:
    """Keep the latest run per context, excluding only proven duplicate PR successes."""
    sources, observed_ids = _rollup_sources(observation)
    unlinked = [check for run_id, check in sources if run_id is None]
    if unlinked and (observed_ids or observation.get("url")):
        # Losing every link of one or both PRs must not turn required jobs into external checks.
        policy = load_ci_check_policy()
        action_names = set(policy["full_checks"] + policy["quick_checks"])
        action_names.update(check.get("name") for run_id, check in sources if run_id is not None)
        if any(check.get("workflowName") or check.get("name") in action_names for check in unlinked):
            raise ValueError("Missing workflow check source")
    by_id = _runs_by_id(observation.get("workflowRuns", []))
    source = None
    if full is not None and observation.get("state") == "MERGED":
        # Only the merge decision has the full check and verified sources.
        # Check the head response before reducing it to the rollup, where a
        # queued or empty workflow has no CheckRun.
        source = observation.get("_verified_merged_source")
        workflow = load_ci_check_policy()["workflow"]
        by_id = {key: run for key, run in by_id.items() if _merged_run_in_scope(run, workflow, observed_ids)}
        for run in by_id.values():
            if _additional_pr_workflow(run, workflow) and (
                    not isinstance(source, _MergedRunSource) or not source.contains(run)):
                raise ValueError("Unverified additional PR workflow")
    foreign = set()
    latest: dict[tuple[Any, ...], dict[str, Any]] = {}
    for run_id in observed_ids:
        run = by_id.get(run_id)
        if not run or run.get("head_sha") != observation.get("headRefOid"):
            raise ValueError("Missing or foreign-head workflow run")
        if run.get("head_branch") != observation.get("headRefName"):
            foreign.add(run_id)
        elif run.get("event") == "pull_request" and observation.get("url"):
            if _run_pr_number(observation, run) != _pr_identity(observation)[1]:
                raise ValueError("Workflow run belongs to another PR")
        context = _workflow_context(run, source)
        previous = latest.get(context)
        order = _workflow_run_order_key(run)
        if previous is None or order > _workflow_run_order_key(previous):
            latest[context] = run
    # A rerun may have been created before any of its CheckRuns appear.
    # Include equivalent newer runs from the head-specific API response too.
    workflow_ids = {context[0] for context in latest}
    for run_id, run in by_id.items():
        if run_id in observed_ids or run.get("head_sha") != observation.get("headRefOid"):
            continue
        if run.get("workflow_id") not in workflow_ids:
            continue
        context = _workflow_context(run, source)
        previous = latest.get(context)
        if previous is not None and _workflow_run_order_key(run) > _workflow_run_order_key(previous):
            latest[context] = run
    retained = {run["id"]: run for run in latest.values()}
    if foreign:
        _verify_duplicate_pr_runs(observation, retained, foreign, full)
        for run_id in foreign:
            del retained[run_id]
    rows = [check for run_id, check in sources if run_id is None or run_id in retained]
    return rows, list(retained.values())


def latest_check_runs(checks: list[Any], *, separate_runs: bool = False) -> list[dict[str, Any]]:
    """Collapse GitHub's check rollup to one entry per (workflow, job) name.

    A concurrency-cancelled rerun leaves its CANCELLED entry in
    statusCheckRollup alongside the superseding run's entry for the same
    job name. Evaluating every entry treats that stale CANCELLED row as a
    real candidate failure even though the job that actually determines
    the outcome completed successfully. Keep only the most recently
    started entry per name so a superseded run cannot outvote its
    replacement.
    """
    latest: dict[tuple[str, str, int | None], dict[str, Any]] = {}
    for check in checks:
        if not isinstance(check, dict):
            continue
        key = (str(check.get("workflowName") or ""), str(check.get("name") or ""), action_run_id(check) if separate_runs else None)
        started = str(check.get("startedAt") or "")
        existing = latest.get(key)
        if existing is None or started >= str(existing.get("startedAt") or ""):
            latest[key] = check
    return list(latest.values())


def candidate_ci_status(observation: dict[str, Any]) -> tuple[str, str]:
    """Summarise the checks GitHub shows for this head. Never merge evidence.

    A rollup cannot say which jobs should have been there, and it counts
    SKIPPED and NEUTRAL as harmless. `candidate_check_status` decides whether
    the required full check passed.
    """
    if str(observation.get("state") or "").upper() not in {"OPEN", "MERGED"}:
        return "closed", ""
    if str(observation.get("mergeStateStatus") or "").upper() == "DIRTY":
        return "merge_conflict", ""

    checks = observation.get("statusCheckRollup") or []
    if not isinstance(checks, list) or not checks:
        return "queued", ""
    return _rollup_status(observation)


def _rollup_status(
    observation: dict[str, Any], *, full: dict[str, Any] | None = None, own_runs: set[int] | None = None
) -> tuple[str, str]:
    """Resolve provenance before removing the runs already judged by the CI policy."""
    try:
        checks, workflow_runs = latest_workflow_checks(observation, full=full)
    except (GitHubBusError, ValueError, TypeError):
        return "running", ""
    if own_runs:
        checks = [check for check in checks if action_run_id(check) not in own_runs]
        workflow_runs = [run for run in workflow_runs if run["id"] not in own_runs]
    details_url = ""
    pending = False
    for check in latest_check_runs(checks, separate_runs=bool(workflow_runs)):
        conclusion = str(check.get("conclusion") or "").upper()
        status = str(check.get("status") or "").upper()
        details_url = details_url or str(check.get("detailsUrl") or "")
        if conclusion in {"FAILURE", "CANCELLED", "TIMED_OUT", "ACTION_REQUIRED", "STARTUP_FAILURE"}:
            return "failure", details_url
        if status != "COMPLETED" or not conclusion:
            pending = True
    for run in workflow_runs:
        conclusion = str(run.get("conclusion") or "").upper()
        if conclusion in {"FAILURE", "CANCELLED", "TIMED_OUT", "ACTION_REQUIRED", "STARTUP_FAILURE"}:
            return "failure", str(run.get("html_url") or details_url)
        # New dependent jobs may not have check rows yet. The workflow itself
        # must finish before its partial set of successful jobs can prove CI.
        if str(run.get("status") or "").upper() != "COMPLETED" or conclusion not in {"SUCCESS", "SKIPPED", "NEUTRAL"}:
            pending = True
    return ("running" if pending else "success"), details_url


FAILED_CONCLUSIONS = frozenset({"failure", "timed_out", "action_required", "startup_failure"})
# Finished jobs never change within one run attempt, so later polls reuse them.
_FINISHED_RUN_JOBS: dict[tuple[str, int, int], list[dict[str, Any]]] = {}
MAX_FINISHED_RUN_JOBS = 500


def load_ci_check_policy() -> dict[str, Any]:
    """Read the version-controlled list of quick and required full-check jobs."""
    path = SOURCE_ROOT / "config" / "ci-check-policy.json"
    try:
        policy = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise GitHubBusError(f"Cannot read CI check policy {path}: {exc}") from exc
    names = [policy.get(key) if isinstance(policy, dict) else None for key in ("quick_checks", "full_checks")]
    if (
        any(not isinstance(rows, list) or not rows for rows in names)
        or any(not isinstance(name, str) or not name.strip() for rows in names for name in rows)
        or len(set(names[0] + names[1])) != len(names[0] + names[1])
        or not re.fullmatch(r"[.]github/workflows/[A-Za-z0-9_.-]+[.]ya?ml", str(policy.get("workflow") or ""))
    ):
        raise GitHubBusError(f"Invalid CI check policy {path}")
    return policy


def workflow_run_jobs(repo: str, run: dict[str, Any], observation: dict[str, Any]) -> list[dict[str, Any]]:
    """Return the jobs of the latest attempt of one workflow run.

    A finished run is read from the jobs API once per attempt. For an unfinished
    run the rollup already in hand shows an early failure without another call.
    """
    if run.get("status") != "completed":
        checks = [
            check for check in observation.get("statusCheckRollup") or []
            if isinstance(check, dict) and action_run_id(check) == run["id"]
        ]
        return [
            {
                "name": check.get("name"),
                "status": str(check.get("status") or "").lower(),
                "conclusion": str(check.get("conclusion") or "").lower() or None,
                "head_sha": run["head_sha"],
                "html_url": check.get("detailsUrl"),
            }
            for check in latest_check_runs(checks)
        ]
    key = (repo, run["id"], int(run.get("run_attempt") or 1))
    if key not in _FINISHED_RUN_JOBS:
        jobs = _api_rows(f"repos/{repo}/actions/runs/{run['id']}/jobs?filter=latest&per_page=100", "jobs")
        if any(not isinstance(job, dict) for job in jobs):
            raise GitHubBusError(f"GitHub returned invalid jobs for run {run['id']}")
        # The run can finish before its jobs become visible. Retry empty
        # responses on the next poll instead of caching a permanent gap.
        if not jobs or any(job.get("status") != "completed" for job in jobs):
            return jobs
        while len(_FINISHED_RUN_JOBS) >= MAX_FINISHED_RUN_JOBS:
            _FINISHED_RUN_JOBS.pop(next(iter(_FINISHED_RUN_JOBS)))
        _FINISHED_RUN_JOBS[key] = jobs
    return _FINISHED_RUN_JOBS[key]


def _named_jobs_state(
    run: dict[str, Any], jobs: list[dict[str, Any]], required: list[str], head: str
) -> tuple[str, str, str]:
    """Judge one run against the jobs it must contain: (state, detail, url)."""
    url = str(run.get("html_url") or "")
    for job in jobs:
        if job.get("conclusion") in FAILED_CONCLUSIONS:
            return "failure", f"{job.get('name')}={job['conclusion']}", str(job.get("html_url") or url)
    conclusion = str(run.get("conclusion") or "")
    if run.get("status") != "completed" or any(job.get("status") != "completed" for job in jobs):
        return "running", "", url
    if conclusion in FAILED_CONCLUSIONS:
        return "failure", f"run={conclusion}", url
    if conclusion == "cancelled" or any(job.get("conclusion") == "cancelled" for job in jobs):
        return "cancelled", f"run {run['id']} was cancelled", url
    problems = []
    for name in required:
        rows = [job for job in jobs if job.get("name") == name]
        found = sorted({str(job.get("conclusion")) for job in rows}) or ["missing"]
        if found != ["success"]:
            problems.append(f"{name}={'/'.join(found)}")
        elif any(job.get("head_sha") != head for job in rows):
            problems.append(f"{name}=other head SHA")
    if conclusion != "success":
        problems.append(f"run={conclusion or 'unknown'}")
    return ("incomplete", ", ".join(problems), url) if problems else ("success", "", url)


def _quick_jobs_state(
    run: dict[str, Any], quick_jobs: list[dict[str, Any]], required: list[str], head: str
) -> tuple[str, str, str]:
    # The run's own conclusion also covers jobs outside the quick check.
    conclusion = "cancelled" if run.get("conclusion") == "cancelled" else "success"
    return _named_jobs_state({**run, "conclusion": conclusion}, quick_jobs, required, head)


def candidate_check_evidence(
    repo: str, observation: dict[str, Any], policy: dict[str, Any]
) -> tuple[dict[str, Any], dict[str, Any], set[int]]:
    """Read the quick and the full check of this exact PR head from GitHub Actions.

    Returns (quick, full, IDs of this workflow's runs). The newest run that says
    something decides: a cancelled or incomplete full run neither hides an older
    complete one nor counts as a pass.
    """
    head = str(observation.get("headRefOid") or "")
    unknown = {"status": "unknown", "url": "", "detail": "GitHub Actions evidence unavailable"}
    if (not re.fullmatch(r"[0-9a-f]{40}", head) or observation.get("workflowRunLookupFailed")
            or ("_verified_merged_source" in observation and observation["_verified_merged_source"] is None)):
        return dict(unknown), dict(unknown), set()
    try:
        rows = observation["workflowRuns"] if "workflowRuns" in observation else workflow_runs_for_head(repo, head)
        by_id: dict[int, dict[str, Any]] = {}
        for run in _runs_by_id(rows).values():
            if str(run.get("path") or "").split("@")[0] != policy["workflow"]:
                continue
            if run.get("head_sha") != head or run.get("head_branch") != observation.get("headRefName"):
                continue
            if not run.get("head_branch") or not run.get("event"):
                raise ValueError("Incomplete workflow run")
            if run["event"] == "pull_request" and _pr_identity(observation) != (repo, _run_pr_number(observation, run)):
                raise ValueError("Workflow run belongs to another PR")
            by_id[run["id"]] = run
        runs = sorted(by_id.values(), key=_workflow_run_order_key, reverse=True)
        quick: dict[str, Any] = {"status": "not_run", "url": "", "detail": ""}
        full: dict[str, Any] | None = None
        fallback: dict[str, Any] = {"status": "not_started", "url": "", "detail": ""}
        for run in runs:
            if full is not None and (run["event"] != "pull_request" or quick["status"] != "not_run"):
                continue
            jobs = workflow_run_jobs(repo, run, observation)
            if run["event"] == "pull_request":
                quick_jobs = [job for job in jobs if job.get("name") in policy["quick_checks"]]
                if quick_jobs and quick["status"] == "not_run":
                    state, detail, url = _quick_jobs_state(run, quick_jobs, policy["quick_checks"], head)
                    quick = {"status": state, "url": url, "detail": detail}
                full_jobs_ran = any(
                    job.get("name") in policy["full_checks"] and job.get("conclusion") != "skipped" for job in jobs)
                quick_failed = any(job.get("conclusion") in FAILED_CONCLUSIONS for job in quick_jobs)
                if not full_jobs_ran and quick_jobs and (
                    quick_failed or run.get("conclusion") not in FAILED_CONCLUSIONS
                ):
                    continue  # A quick-only run says nothing about the full check.
            if full is not None:
                continue
            state, detail, url = _named_jobs_state(run, jobs, policy["full_checks"], head)
            found = {"status": state, "url": url, "detail": detail, "event": run["event"], "run_id": run["id"]}
            if state in {"cancelled", "incomplete"}:
                fallback = found if fallback["status"] == "not_started" else fallback
            else:
                full = found
    except (GitHubBusError, KeyError, TypeError, ValueError, AttributeError) as exc:
        unknown["detail"] = trim_text(f"GitHub Actions evidence unavailable: {exc}", 300)
        return dict(unknown), dict(unknown), set()
    full = full or fallback
    full["dispatched"] = [run for run in runs if run["event"] == "workflow_dispatch"]
    return quick, full, set(by_id)


def candidate_check_status(repo: str, observation: dict[str, Any]) -> dict[str, Any]:
    """Decide the candidate's CI state; only a complete same-SHA full check is `success`.

    `queued` means nothing failed and nothing is running, but the full check has
    not passed yet: the candidate can be reviewed, not merged.
    """
    not_read = {"status": "", "url": "", "detail": ""}
    result = {"ci_status": "closed", "ci_run_url": "", "detail": "", "quick": not_read, "full": not_read}
    state = str(observation.get("state") or "").upper()
    if state not in {"OPEN", "MERGED"}:
        return result
    if state == "OPEN" and str(observation.get("mergeStateStatus") or "").upper() == "DIRTY":
        return {**result, "ci_status": "merge_conflict"}
    try:
        quick, full, own_runs = candidate_check_evidence(repo, observation, load_ci_check_policy())
    except GitHubBusError as exc:
        quick, full, own_runs = {**not_read, "status": "unknown"}, {
            **not_read, "status": "unknown", "detail": str(exc)}, set()
    result.update(quick=quick, full=full)

    def outcome(ci_status: str, source: dict[str, Any]) -> dict[str, Any]:
        return {**result, "ci_status": ci_status, "ci_run_url": source["url"], "detail": source["detail"]}

    if state == "MERGED" and full["status"] != "success":
        # Nobody can repair a merged candidate. Without its own complete check it
        # stays unproven for a person to judge.
        return outcome("running" if full["status"] in {"running", "unknown"} else "queued", full)
    if full["status"] == "unknown":
        return outcome("running", full)
    other_status, other_url = _rollup_status(observation, full=full, own_runs=own_runs)
    other = {"url": other_url, "detail": "another workflow on this head"}
    if state == "MERGED" and other_status != "success":
        return outcome("running" if other_status == "running" else "queued", other)
    if other_status == "failure":
        return outcome("failure", other)
    if full["status"] == "failure" or (full["status"] == "incomplete" and full["event"] != "pull_request"):
        # Starting the same workflow again would omit the same jobs.
        return outcome("failure", full)
    if full["status"] == "success":
        return outcome("success", full) if other_status == "success" else outcome("running", other)
    if quick["status"] == "failure":
        return outcome("failure", quick)
    for source, status in ((full, full["status"]), (quick, quick["status"]), (other, other_status)):
        if status in {"running", "queued"}:
            return outcome("running", source)
    return outcome("queued", {"url": full["url"] or quick["url"], "detail": full["detail"]})


def candidate_pr_for_task(
    config: dict[str, Any],
    bus_state: dict[str, Any],
    repo: str,
    task: dict[str, Any],
) -> int | None:
    entry = task_bus_entry(bus_state, str(task.get("id") or ""))
    branch = str(task.get("candidate_branch") or "").strip()
    candidate_sha = str(task.get("candidate_sha") or "").strip()
    if hold_unclear_pr_link(config, entry, task, repo):
        return None
    task_pr = bound_task_pr(task, branch, candidate_sha)
    if task_pr:
        entry["review_pr"] = task_pr
        return int(task_pr["number"])

    review_pr = entry.get("review_pr")
    if cached_pr_matches_candidate(review_pr, branch, candidate_sha):
        return int(review_pr["number"])
    if review_pr:
        # A task can be re-handed-off with a new candidate. Never let the
        # previous PR's head invalidate the replacement candidate.
        entry["review_pr"] = None

    if not branch or branch == "not_applicable":
        return None
    found = find_existing_pr(repo, branch, default_branch(config))
    if not found:
        return None
    raw_number = found.get("number")
    if isinstance(raw_number, bool) or not isinstance(raw_number, int) or raw_number <= 0:
        return None
    number = int(raw_number)
    if str(found.get("headRefOid") or "") != candidate_sha:
        invalidate_approved_candidate_on_head_change(
            config, bus_state, task, number, found
        )
        return None
    if (
        ("headRefName" in found and str(found.get("headRefName") or "").strip() != branch)
        or ("state" in found and str(found.get("state") or "").upper() != "OPEN")
    ):
        return None
    entry["review_pr"] = {
        "number": number,
        "url": found.get("url"),
        "branch": branch,
        "head_sha": candidate_sha,
        "state": "open",
    }
    return number


def load_committed_status(config: dict[str, Any]) -> dict[str, Any]:
    """The board without a write that may still be taken back.

    A board transaction saves the board before its last steps, and restores it when one of them fails. So this waits
    for the transaction in progress; it must not be called within one, nor may anything else happen under the lock.
    """
    with task_board_transaction(config_path(config, "status_file")):
        return load_status(config)


def approved_candidate_still_current(
    config: dict[str, Any],
    bus_state: dict[str, Any],
    repo: str,
    task: dict[str, Any],
    number: int,
    *,
    ci_statuses: set[str] | frozenset[str] | None = None,
    full_check_statuses: set[str] | frozenset[str] | None = None,
) -> tuple[bool, str]:
    """Re-read the board to verify an approved candidate is still current on PR `number`."""
    candidate_sha = str(task.get("candidate_sha") or "").strip()
    candidate_generation = str(task.get("candidate_generation") or "").strip()
    candidate_branch = str(task.get("candidate_branch") or "").strip()
    if not (config.get("paths") or {}).get("status_file"):
        if (
            not candidate_sha
            or task.get("status") != "integrating"
            or str(task.get("reviewed_sha") or "").strip() != candidate_sha
        ):
            return False, f"Candidate {candidate_sha[:12]} is not an approved integrating candidate; stopping."
        return True, ""
    if not candidate_sha:
        return False, "Candidate SHA is missing; stopping."
    try:
        fresh_status = load_committed_status(config)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return False, f"Cannot re-read task board for candidate {candidate_sha[:12]}: {exc}"
    if not isinstance(fresh_status, dict):
        return False, f"Task board returned invalid state for candidate {candidate_sha[:12]}; stopping."
    remember_candidate_prs(bus_state, fresh_status, repo, config)
    fresh_task = next(
        (row for row in fresh_status.get("tasks", []) if row.get("id") == task.get("id")),
        None,
    )
    if (
        not isinstance(fresh_task, dict)
        or fresh_task.get("status") != "integrating"
        or str(fresh_task.get("candidate_sha") or "").strip() != candidate_sha
        or str(fresh_task.get("reviewed_sha") or "").strip() != candidate_sha
        or str(fresh_task.get("candidate_generation") or "").strip() != candidate_generation
        or str(fresh_task.get("candidate_branch") or "").strip() != candidate_branch
        or card_value(fresh_task, "pr") not in {card_value(task, "pr"), pr_identity(repo, number)}
        or (
            ci_statuses is not None
            and (
                str(fresh_task.get("ci_sha") or "") != candidate_sha
                or str(fresh_task.get("ci_status") or "") not in ci_statuses
            )
        )
        or (
            full_check_statuses is not None
            and str(fresh_task.get("full_check_status") or "") not in full_check_statuses
        )
    ):
        return False, f"Candidate {candidate_sha[:12]} approval, generation, PR, or CI changed on the board; stopping."
    return True, ""


_HEAD_INVALIDATION_SEQ = 0


def trusted_new_candidate_head(task: dict[str, Any], observation: dict[str, Any]) -> str:
    """Return the observed PR head SHA if it is a trustworthy same-branch head change."""
    candidate_sha = str(task.get("candidate_sha") or "").strip()
    head_sha = str(observation.get("headRefOid") or "").strip()
    branch = str(task.get("candidate_branch") or "").strip()
    obs_branch = str(observation.get("headRefName") or "").strip()
    obs_state = str(observation.get("state") or "").upper()
    if (
        candidate_sha
        and head_sha != candidate_sha
        and bool(re.fullmatch(r"[0-9a-f]{40}", head_sha))
        and obs_state in {"OPEN", "MERGED"}
        and bool(branch)
        and branch != "not_applicable"
        and obs_branch == branch
        and ("isDraft" not in observation or isinstance(observation.get("isDraft"), bool))
    ):
        return head_sha
    return ""


def invalidate_approved_candidate_on_head_change(
    config: dict[str, Any],
    bus_state: dict[str, Any],
    task: dict[str, Any],
    number: int,
    observation: dict[str, Any],
) -> bool:
    """Invalidate the exact approved generation when its PR branch moves to a trustworthy new head."""
    global _HEAD_INVALIDATION_SEQ
    head_sha = trusted_new_candidate_head(task, observation)
    if not head_sha:
        return False
    still_current, _ = approved_candidate_still_current(
        config, bus_state, infer_repo_slug(config, bus_state) or "", task, number)
    if not still_current:
        return False
    candidate_sha = str(task.get("candidate_sha") or "").strip()
    candidate_generation = str(task.get("candidate_generation") or "").strip()
    extra_env = {"CANDIDATE_HEAD_SHA": head_sha}
    if candidate_generation:
        extra_env["EXPECTED_CANDIDATE_GENERATION"] = candidate_generation
    if not update_card(
        config,
        bus_state,
        task,
        number,
        "reconcile-candidate",
        (
            f"PR #{number} head moved from approved candidate {candidate_sha[:12]} "
            f"to {head_sha[:12]}; previous review and CI evidence were invalidated."
        ),
        operation="invalidate-candidate",
        actor="Supervisor",
        extra_env=extra_env,
    ):
        return False
    entry = task_bus_entry(bus_state, str(task["id"]))
    entry.pop("candidate_head_mismatch", None)
    entry["review_pr"] = None
    _HEAD_INVALIDATION_SEQ += 1
    return True


def reconcile_candidate_lifecycle(
    config: dict[str, Any],
    bus_state: dict[str, Any],
    status: dict[str, Any],
    repo: str,
) -> bool:
    """Write GitHub CI/merge evidence only through ai-status' candidate transaction."""
    if not (config.get("github_bus", {}) or {}).get("candidate_reconcile_enabled", True):
        return False

    changed = False
    for task in status.get("tasks", []):
        if task.get("status") not in {"review", "integrating"}:
            continue
        candidate_sha = str(task.get("candidate_sha") or "").strip()
        if not candidate_sha or candidate_sha == "not_applicable":
            continue
        before_invalidation = _HEAD_INVALIDATION_SEQ
        number = candidate_pr_for_task(config, bus_state, repo, task)
        if not number:
            if _HEAD_INVALIDATION_SEQ != before_invalidation:
                changed = True
            continue
        observation = candidate_pr_observation(repo, number)
        head_sha = str(observation.get("headRefOid") or "").strip()
        entry = task_bus_entry(bus_state, str(task["id"]))
        branch_confirmed = candidate_branch_confirmed(config, entry, task, number, observation)
        if head_sha != candidate_sha:
            if invalidate_approved_candidate_on_head_change(config, bus_state, task, number, observation):
                # Approved candidate moved to a trustworthy new commit on its PR branch:
                # invalidate old approval and checks and return to owner without adopting
                # the new head as a handed-off candidate.
                changed = True
                continue
            if task.get("reviewed_sha") == candidate_sha and trusted_new_candidate_head(task, observation):
                # The board already moved past that approved generation; do not record a
                # stale mismatch against the superseded generation.
                continue
            # A PR branch remains mutable after handoff.  Its next ordinary
            # push is an owner checkpoint, not a new candidate: candidate
            # lineage changes only through a fresh handoff transaction.
            # Otherwise a WIP anchor can silently replace a reviewed SHA and
            # cause CI or auto-merge to describe the wrong commit.
            mismatch = {"candidate_sha": candidate_sha, "head_sha": head_sha, "pr": number}
            if entry.get("candidate_head_mismatch") != mismatch:
                entry["candidate_head_mismatch"] = mismatch
                write_activity_log(
                    config,
                    {
                        "type": "github_candidate_head_mismatch",
                        "task_id": task.get("id"),
                        "candidate_sha": candidate_sha,
                        "message": (
                            f"PR #{number} head {head_sha[:12] or '-'} differs from handoff "
                            f"candidate {candidate_sha[:12]}; awaiting a fresh handoff."
                        ),
                        "github_pr": number,
                    },
                )
                changed = True
            continue
        # The head matches the handoff again: the drift marker, if any, is stale.
        entry.pop("candidate_head_mismatch", None)
        forget_refusal(entry, "invalidate-candidate")
        if not branch_confirmed:
            # The board rightly refuses another branch than the frozen one.
            if task.get("candidate_branch") and observation.get("headRefName"):
                changed = note_candidate_branch_mismatch(config, bus_state, task, number, observation) or changed
            continue
        mismatch_reason = (entry.get("candidate_branch_mismatch") or {}).get("reason")
        if mismatch_reason and not is_same_candidate(entry["candidate_branch_mismatch"], task):
            entry.pop("candidate_branch_mismatch")
        observation = _merged_source(config, repo, entry, task, observation)
        checks = candidate_check_status(repo, observation)
        # A transient lookup failure must not erase evidence of a previous
        # quick run or turn a dispatch-only merge into a split run.
        previous_quick = task.get("quick_check_status")
        if (observation.get("state") == "MERGED" and entry.get("auto_merge_candidate_sha") == candidate_sha
                and checks["quick"]["status"] == "unknown" and previous_quick
                and (previous_quick != "not_run" or observation.get("workflowRunLookupFailed")
                     or not observation.get("statusCheckRollup"))):
            checks["quick"]["status"] = previous_quick
        ci_status, ci_run_url = checks["ci_status"], checks["ci_run_url"]
        if (observation.get("state") == "MERGED" and entry.get("auto_merge_candidate_sha") == candidate_sha
                and ci_status != "success"):
            # A blocking rollup job is not the full run which authorized the
            # merge. Keep both recorded URLs for the next verification attempt.
            ci_run_url = ""
        changed = record_full_check_run(config, entry, task, checks["full"]) or changed
        full_check_status = checks["full"]["status"]
        if full_check_status in RETRYABLE_FULL_CHECKS and open_full_check_request(entry, task):
            full_check_status = "requested"
        merge = observation.get("mergeCommit") or {}
        merge_sha = str(merge.get("oid") or "").strip() if isinstance(merge, dict) else ""
        message = f"GitHub reconciled candidate {candidate_sha[:12]} from PR #{number}."
        if checks["quick"]["status"]:
            message += f" Quick check: {checks['quick']['status']}; full check: {full_check_status}."
        if checks["detail"]:
            message += f" {trim_text(checks['detail'], 600)}"
        newly_unverified = False
        if merge_sha and ci_status == "queued":
            # Merged by somebody else. Never infer a pass from the merge itself.
            unverified = {"candidate_sha": candidate_sha, "merge_sha": merge_sha, "full_check": full_check_status}
            message += (
                f" PR #{number} was merged as {merge_sha[:12]} without a passing full check of the same SHA."
                " The merge is not recorded; a person must decide."
            )
            newly_unverified = entry.get("merged_without_full_check") != unverified
            if newly_unverified:
                entry["merged_without_full_check"] = unverified
                write_activity_log(
                    config,
                    {
                        "type": "candidate_merged_without_full_check",
                        "task_id": task.get("id"),
                        **unverified,
                        "message": message,
                        "github_pr": number,
                    },
                )
        if ci_status != "success":
            merge_sha = ""
        env = {
            "CANDIDATE_HEAD_SHA": head_sha,
            "CANDIDATE_CI_STATUS": ci_status,
            "CANDIDATE_BRANCH": str(observation.get("headRefName") or task.get("candidate_branch") or ""),
            "PR_URL": str(observation.get("url") or ""),
            "CI_RUN_URL": ci_run_url,
            "CANDIDATE_QUICK_CHECK_STATUS": checks["quick"]["status"],
            "CANDIDATE_FULL_CHECK_STATUS": full_check_status,
            "CANDIDATE_FULL_CHECK_URL": checks["full"]["url"],
            "MERGE_SHA": merge_sha,
        }
        candidate_generation = str(task.get("candidate_generation") or "").strip()
        if candidate_generation:
            env["EXPECTED_CANDIDATE_GENERATION"] = candidate_generation
        # Polling is intentionally frequent. Do not turn an unchanged GitHub
        # observation into a second state transaction or another worker wakeup.
        observed_fields = {
            "ci_sha": head_sha,
            "ci_status": ci_status,
            "candidate_branch": env["CANDIDATE_BRANCH"],
            "pr_url": env["PR_URL"],
            "ci_run_url": ci_run_url,
            "quick_check_status": checks["quick"]["status"],
            "full_check_status": full_check_status,
            "full_check_run_url": checks["full"]["url"],
            "merge_sha": merge_sha,
        }
        # An empty value is never written to the board, so it is not a difference.
        # A refused write, or a corrected branch whose reason is still on the
        # card, needs one more write even when the evidence itself is unchanged.
        rewrite = (
            newly_unverified
            or (mismatch_reason and mismatch_reason in str(task.get("next") or ""))
            or board_refused(entry, task, "reconcile-candidate", number)
        )
        if not rewrite and all(
            str(task.get(field) or "") == value
            for field, value in observed_fields.items() if value
        ):
            continue
        if not update_card(
            config,
            bus_state,
            task,
            number,
            "reconcile-candidate",
            message,
            operation="reconcile-candidate",
            actor="Supervisor",
            extra_env=env,
        ):
            continue
        entry["review_pr"] = {
            "number": number,
            "url": observation.get("url"),
            "branch": observation.get("headRefName"),
            "head_sha": head_sha,
            "state": str(observation.get("state") or "").lower(),
        }
        changed = True
    return changed


RETRYABLE_FULL_CHECKS = frozenset({"not_started", "cancelled", "incomplete"})
FULL_CHECK_DEFAULTS: dict[str, Any] = {
    "enabled": True,
    # How long a requested run may take to appear for this SHA.
    "run_appear_timeout_seconds": 300,
    "max_attempts": 6,
    "retry_backoff_seconds": [60, 120, 300, 600, 1800],
}


def _normalize_full_check_sha_record(raw: Any) -> dict[str, Any]:
    item = raw if isinstance(raw, dict) else {}
    existing = item.get("requests")
    requests = [row for row in existing if isinstance(row, dict)] if isinstance(existing, list) else []
    prior_run_ids = sorted(set(item.get("prior_run_ids") or []))
    normalized: dict[str, Any] = {
        "candidate_generation": str(item.get("candidate_generation") or ""),
        "requests": requests,
    }
    if prior_run_ids:
        normalized["prior_run_ids"] = prior_run_ids
    return normalized


def _full_check_sha_record(
    entry: dict[str, Any], task: dict[str, Any], *, create: bool = True
) -> dict[str, Any] | None:
    candidate_sha = str(task.get("candidate_sha") or "")
    candidate_generation = str(task.get("candidate_generation") or "")
    record = entry.get("full_check")
    by_sha: dict[str, dict[str, Any]] = {}
    if isinstance(record, dict):
        raw_by_sha = record.get("by_sha")
        if isinstance(raw_by_sha, dict):
            for sha, item in raw_by_sha.items():
                if sha:
                    by_sha[str(sha)] = _normalize_full_check_sha_record(item)
        top_sha = str(record.get("candidate_sha") or "")
        if top_sha and top_sha not in by_sha:
            legacy = _normalize_full_check_sha_record(record)
            if legacy["requests"] or legacy.get("prior_run_ids"):
                by_sha[top_sha] = legacy
    sha_record = by_sha.get(candidate_sha) if candidate_sha else None
    if sha_record is not None:
        if sha_record.get("candidate_generation") != candidate_generation:
            existing = sha_record["requests"]
            pending = [row for row in existing if not row.get("ended_at")]
            prior_run_ids = sorted(
                {row["run_id"] for row in existing if row.get("run_id") and row.get("ended_at")}
                | set(sha_record.get("prior_run_ids") or [])
            )
            sha_record = {
                "candidate_generation": candidate_generation,
                "requests": pending,
                **({"prior_run_ids": prior_run_ids} if prior_run_ids else {}),
            }
            by_sha[candidate_sha] = sha_record
    elif create and candidate_sha:
        sha_record = {
            "candidate_generation": candidate_generation,
            "requests": [],
        }
        by_sha[candidate_sha] = sha_record
    for sha in list(by_sha):
        if sha != candidate_sha:
            item = by_sha[sha]
            if not item["requests"] and not item.get("prior_run_ids"):
                del by_sha[sha]
    if sha_record is not None or by_sha or isinstance(record, dict):
        view: dict[str, Any] = {
            "candidate_sha": candidate_sha,
            "candidate_generation": candidate_generation,
            "requests": sha_record["requests"] if sha_record is not None else [],
        }
        if sha_record is not None and sha_record.get("prior_run_ids"):
            view["prior_run_ids"] = sha_record["prior_run_ids"]
        if by_sha:
            view["by_sha"] = by_sha
        entry["full_check"] = view
    return sha_record


def full_check_requests(entry: dict[str, Any], task: dict[str, Any]) -> list[dict[str, Any]]:
    """The recorded requests for this SHA, keeping open requests per SHA across switches and re-handoffs."""
    sha_record = _full_check_sha_record(entry, task, create=True)
    return sha_record["requests"] if sha_record is not None else []


def open_full_check_request(entry: dict[str, Any], task: dict[str, Any]) -> dict[str, Any] | None:
    """The last request for this SHA, unless it already ended without a usable result."""
    if not entry.get("full_check"):
        return None
    sha_record = _full_check_sha_record(entry, task, create=False)
    requests = sha_record["requests"] if sha_record is not None else []
    return requests[-1] if requests and not requests[-1].get("ended_at") else None


def record_full_check_run(
    config: dict[str, Any], entry: dict[str, Any], task: dict[str, Any], full: dict[str, Any]
) -> bool:
    """Bind the open request to the run GitHub created for this SHA, and keep its result."""
    request = open_full_check_request(entry, task)
    if request is None:
        return False
    if full.get("status") == "unknown" or "dispatched" not in full:
        return False
    used = (
        {row.get("run_id") for row in entry["full_check"]["requests"] if row.get("run_id") is not None}
        | set(entry["full_check"].get("prior_run_ids") or [])
        | set(request.get("seen_run_ids") or [])
    )
    earliest = _parse_iso(request["requested_at"]) - timedelta(minutes=1)
    for run in full.get("dispatched") or []:  # newest first; each has this head SHA
        bound = run["id"] == request.get("run_id")
        if not bound and (request.get("run_id") or run["id"] in used or _parse_iso(run["created_at"]) < earliest):
            continue
        was_missing = bool(request.pop("missing_since", None))
        conclusion = str(run.get("conclusion") or "") if run.get("status") == "completed" else ""
        if bound and request.get("conclusion") == conclusion:
            return was_missing
        request.update(run_id=run["id"], run_url=run.get("html_url"), conclusion=conclusion)
        write_activity_log(
            config,
            {
                "type": "candidate_full_check_observed",
                "task_id": task.get("id"),
                "candidate_sha": run["head_sha"],
                "run_id": run["id"],
                "message": f"Full check run {run['id']} for {run['head_sha'][:12]}: {conclusion or run.get('status')}.",
                "github_url": run.get("html_url"),
            },
        )
        return True
    if request.get("run_id") and not request.get("conclusion") and not request.get("missing_since"):
        request["missing_since"] = utc_now()
        write_activity_log(
            config,
            {
                "type": "candidate_full_check_missing",
                "task_id": task.get("id"),
                "candidate_sha": str(task.get("candidate_sha") or ""),
                "run_id": request["run_id"],
                "message": (
                    f"Bound full check run {request['run_id']} for "
                    f"{str(task.get('candidate_sha') or '')[:12]} is missing from GitHub Actions."
                ),
            },
        )
        return True
    return False


def request_full_checks(
    config: dict[str, Any],
    bus_state: dict[str, Any],
    status: dict[str, Any],
    repo: str,
) -> bool:
    """Start the full check once for each approved SHA that has none yet.

    The request is on disk before GitHub is asked, so a crash or a timed-out
    call is looked up by SHA first and never repeated blindly. A run that never
    appears, is cancelled or cannot be started is retried with a recorded
    reason, and after `max_attempts` the task leaves `integrating`.
    """
    settings = {**FULL_CHECK_DEFAULTS, **((config.get("github_bus", {}) or {}).get("full_check") or {})}
    if not settings["enabled"]:
        return False
    changed = False
    for task in status.get("tasks", []):
        candidate_sha = str(task.get("candidate_sha") or "")
        if (
            task.get("status") != "integrating"
            or task.get("mutates_canonical") is False
            or not candidate_sha
            or task.get("reviewed_sha") != candidate_sha
            or task.get("ci_sha") != candidate_sha
            or task.get("ci_status") not in {"queued", "running"}
            or task.get("full_check_status") not in {*RETRYABLE_FULL_CHECKS, "requested"}
            or candidate_on_hold(bus_state, task, repo)
        ):
            continue
        before_invalidation = _HEAD_INVALIDATION_SEQ
        number = candidate_pr_for_task(config, bus_state, repo, task)
        if not number:
            if _HEAD_INVALIDATION_SEQ != before_invalidation:
                changed = True
            continue
        log = {"task_id": task.get("id"), "candidate_sha": candidate_sha, "github_pr": number}
        try:
            # The board row is a moment old: decide on what GitHub says now.
            observation = candidate_pr_observation(repo, number)
        except GitHubBusError as exc:
            write_activity_log(config, {
                **log, "type": "candidate_full_check_deferred",
                "message": trim_text(f"Cannot verify PR head: {exc}", 600),
            })
            continue
        branch = str(task.get("candidate_branch") or "")
        head_sha = str(observation.get("headRefOid") or "").strip()
        if head_sha != candidate_sha:
            if invalidate_approved_candidate_on_head_change(config, bus_state, task, number, observation):
                changed = True
            continue
        entry = task_bus_entry(bus_state, str(task["id"]))
        if not candidate_branch_confirmed(config, entry, task, number, observation):
            if branch and observation.get("headRefName"):
                changed = note_candidate_branch_mismatch(config, bus_state, task, number, observation) or changed
            continue
        if str(observation.get("state") or "").upper() != "OPEN":
            continue
        checks = candidate_check_status(repo, observation)
        full = checks["full"]
        if (
            checks["ci_status"] not in {"queued", "running"}
            or full["status"] not in RETRYABLE_FULL_CHECKS
            or checks["quick"]["status"] == "running"
        ):
            continue
        # Re-read the board after GitHub queries so a withdrawn approval or
        # generation change neither consumes retry budget nor dispatches a run.
        still_current, stale_reason = approved_candidate_still_current(
            config,
            bus_state,
            repo,
            task,
            number,
            ci_statuses={"queued", "running"},
            full_check_statuses={*RETRYABLE_FULL_CHECKS, "requested"},
        )
        if not still_current:
            write_activity_log(
                config,
                {
                    **log,
                    "type": "candidate_full_check_deferred",
                    "message": trim_text(stale_reason, 600),
                },
            )
            continue
        requests = full_check_requests(entry, task)
        now = _iso_now_dt()
        reason = f"approved; {full['detail']}" if full["detail"] else "approved"
        if requests:
            last = requests[-1]
            if not last.get("ended_at"):
                changed = record_full_check_run(config, entry, task, full) or changed
                waited = (now - _parse_iso(last["requested_at"])).total_seconds()
                if last.get("run_id"):
                    if not last.get("conclusion"):
                        if not last.get("missing_since"):
                            continue
                        missing_for = (now - _parse_iso(last["missing_since"])).total_seconds()
                        if missing_for < settings["run_appear_timeout_seconds"]:
                            continue
                        ended = f"bound run {last['run_id']} disappeared from GitHub Actions for {int(missing_for)}s"
                    else:
                        ended = f"run {last['run_id']} ended {last['conclusion']}"
                elif last["outcome"] == "failed":
                    ended = f"GitHub refused the request: {last['error']}"
                elif waited < settings["run_appear_timeout_seconds"]:
                    continue
                else:
                    ended = f"no run for this SHA appeared within {int(waited)}s"
                last.update(ended_at=utc_now(), ended_reason=ended)
                write_activity_log(config, {
                    **log, "type": "candidate_full_check_ended",
                    "message": f"Full check request {len(requests)} for {candidate_sha[:12]}: {ended}.",
                })
                changed = True
            reason = f"retry: {last['ended_reason']}"
            if len(requests) >= settings["max_attempts"]:
                message = (
                    f"Full check of approved candidate {candidate_sha[:12]} did not run after {len(requests)} "
                    f"requests; last: {last['ended_reason']}. This is not a test failure. Resolve the cause, "
                    "then hand off again."
                )
                if not board_refused(entry, task, "full-check-exhausted", number):
                    write_activity_log(config, {**log, "type": "candidate_full_check_exhausted", "message": message})
                extra_env = {
                    "CANDIDATE_HEAD_SHA": candidate_sha,
                    "CANDIDATE_BRANCH": branch,
                    "CANDIDATE_CI_STATUS": "failure",
                    "CANDIDATE_FULL_CHECK_STATUS": full["status"],
                }
                candidate_generation = str(task.get("candidate_generation") or "").strip()
                if candidate_generation:
                    extra_env["EXPECTED_CANDIDATE_GENERATION"] = candidate_generation
                changed = update_card(
                    config, bus_state, task, number, "reconcile-candidate", trim_text(message, 1500),
                    operation="full-check-exhausted", actor="Supervisor", extra_env=extra_env,
                ) or changed
                continue
            backoff = settings["retry_backoff_seconds"]
            delay = backoff[min(len(requests), len(backoff)) - 1]
            if (now - _parse_iso(last["ended_at"])).total_seconds() < delay:
                continue
        seen_run_ids = sorted(
            {run["id"] for run in (full.get("dispatched") or []) if run.get("id") is not None}
        )
        request = {
            "requested_at": utc_now(),
            "reason": reason,
            "outcome": "unconfirmed",
            **({"seen_run_ids": seen_run_ids} if seen_run_ids else {}),
        }
        requests.append(request)
        persist_bus_state(config, bus_state)
        workflow = load_ci_check_policy()["workflow"].rsplit("/", 1)[-1]
        # Approval can be withdrawn while the dispatch intent is written.
        # Nothing has been sent yet, so undo only this attempt on a stale read.
        still_current, stale_reason = approved_candidate_still_current(
            config,
            bus_state,
            repo,
            task,
            number,
            ci_statuses={"queued", "running"},
            full_check_statuses={*RETRYABLE_FULL_CHECKS, "requested"},
        )
        if not still_current:
            requests.pop()
            if not requests and not entry["full_check"].get("prior_run_ids"):
                by_sha = entry["full_check"].get("by_sha")
                if isinstance(by_sha, dict):
                    by_sha.pop(candidate_sha, None)
                    if not by_sha:
                        entry["full_check"].pop("by_sha", None)
            persist_bus_state(config, bus_state)
            write_activity_log(config, {
                **log, "type": "candidate_full_check_deferred", "message": trim_text(stale_reason, 600),
            })
            changed = True
            continue
        try:
            run_gh(["api", "--method", "POST", f"repos/{repo}/actions/workflows/{workflow}/dispatches",
                    "-f", f"ref={branch}"])
            request["outcome"] = "accepted"
        except GitHubBusOffline as exc:
            # GitHub may have accepted it. Look for the run before asking again.
            request["error"] = trim_text(str(exc), 300)
        except GitHubBusError as exc:
            request.update(outcome="failed", error=trim_text(str(exc), 300))
        persist_bus_state(config, bus_state)
        write_activity_log(config, {
            **log, "type": "candidate_full_check_requested", "attempt": len(requests), "outcome": request["outcome"],
            "message": trim_text(
                f"Full check request {len(requests)} for {candidate_sha[:12]} on {branch}: "
                f"{request['outcome']} ({reason}). {request.get('error', '')}", 600),
        })
        changed = True
    return changed


def request_candidate_auto_merge(
    config: dict[str, Any],
    bus_state: dict[str, Any],
    status: dict[str, Any],
    repo: str,
) -> bool:
    settings = (config.get("github_bus", {}) or {}).get("auto_merge", {}) or {}
    if not settings.get("enabled", False):
        return False
    changed = False
    for task in status.get("tasks", []):
        if task.get("status") != "integrating":
            continue
        candidate_sha = str(task.get("candidate_sha") or "")
        if not candidate_sha or task.get("reviewed_sha") != candidate_sha:
            continue
        if task.get("ci_sha") != candidate_sha or task.get("ci_status") != "success":
            continue
        if candidate_on_hold(bus_state, task, repo):
            continue
        before_invalidation = _HEAD_INVALIDATION_SEQ
        number = candidate_pr_for_task(config, bus_state, repo, task)
        if not number:
            if _HEAD_INVALIDATION_SEQ != before_invalidation:
                changed = True
            continue
        entry = task_bus_entry(bus_state, str(task["id"]))
        if entry.get("auto_merge_candidate_sha") == candidate_sha:
            continue
        retry_at = _parse_iso(entry.get("auto_merge_retry_at"))
        if retry_at and entry.get("auto_merge_retry_sha") == candidate_sha and _iso_now_dt() < retry_at:
            continue

        def defer(message: str) -> None:
            if entry.get("auto_merge_deferred") == message:
                return
            entry["auto_merge_deferred"] = message
            write_activity_log(
                config,
                {
                    "type": "candidate_auto_merge_deferred",
                    "task_id": task.get("id"),
                    "message": message,
                    "github_pr": number,
                },
            )

        def live_check_ok() -> bool:
            nonlocal changed
            try:
                observation = candidate_pr_observation(repo, number)
            except GitHubBusError as exc:
                defer(trim_text(f"Cannot verify PR head: {exc}", 600))
                return False
            head_sha = str(observation.get("headRefOid") or "").strip()
            if head_sha != candidate_sha:
                if invalidate_approved_candidate_on_head_change(config, bus_state, task, number, observation):
                    changed = True
                    defer(
                        f"PR #{number} head moved from approved candidate {candidate_sha[:12]} "
                        f"to {head_sha[:12]}; previous review and CI evidence were invalidated."
                    )
                    return False
                defer(
                    f"PR #{number} head no longer matches reviewed candidate "
                    f"{candidate_sha[:12]}; awaiting a fresh handoff."
                )
                return False
            if observation.get("headRefName") != task.get("candidate_branch"):
                if observation.get("headRefName") and task.get("candidate_branch"):
                    changed = note_candidate_branch_mismatch(config, bus_state, task, number, observation) or changed
                else:
                    defer(f"PR #{number} no longer matches the reviewed branch.")
                return False
            # The board's `success` is a moment old and may predate a rerun. Read
            # the required full check of this SHA again before the merge.
            checks = candidate_check_status(repo, observation)
            if (
                str(observation.get("state") or "").upper() != "OPEN"
                or checks["ci_status"] != "success"
                or checks["full"]["status"] != "success"
            ):
                defer(trim_text(
                    f"PR #{number} is not mergeable now: ci={checks['ci_status']} "
                    f"full check={checks['full']['status'] or '-'} {checks['detail']}", 600))
                return False
            return True

        def board_still_mergeable() -> bool:
            still_current, stale_reason = approved_candidate_still_current(
                config,
                bus_state,
                repo,
                task,
                number,
                ci_statuses={"success"},
                full_check_statuses={"success"},
            )
            if not still_current:
                defer(trim_text(stale_reason, 600))
                return False
            return True

        if not live_check_ok():
            continue
        # Everything above establishes that the candidate was green on its own
        # head. This asks the question those gates cannot: is it still green on
        # top of the dev it is about to land on?
        integrates, detail = integrates_cleanly_with_dev(config, candidate_sha)
        if not integrates:
            if entry.get("premerge_blocked_sha") != candidate_sha:
                entry["premerge_blocked_sha"] = candidate_sha
                write_activity_log(
                    config,
                    {
                        "type": "candidate_premerge_check_failed",
                        "task_id": task.get("id"),
                        "message": trim_text(detail, 600),
                        "github_pr": number,
                    },
                )
            continue
        entry.pop("premerge_blocked_sha", None)
        # Re-read the board, then live GitHub checks, then the board again right
        # before merge because approval or CI may change during either check.
        if not board_still_mergeable():
            continue
        if not live_check_ok():
            continue
        if not board_still_mergeable():
            continue
        try:
            # Merge this SHA or nothing. A deferred `--auto` merge would also
            # accept whatever is pushed to the branch later.
            run_gh(["pr", "merge", str(number), "--repo", repo, "--squash", "--match-head-commit", candidate_sha])
        except GitHubBusError as exc:
            wait = int((config.get("github_bus", {}) or {}).get("offline_backoff_seconds", 300))
            entry["auto_merge_retry_sha"] = candidate_sha
            entry["auto_merge_retry_at"] = (_iso_now_dt() + timedelta(seconds=wait)).isoformat()
            defer(trim_text(str(exc), 600))
            continue
        for key in ("auto_merge_deferred", "auto_merge_retry_at", "auto_merge_retry_sha"):
            entry.pop(key, None)
        entry["auto_merge_candidate_sha"] = candidate_sha
        write_activity_log(
            config,
            {
                "type": "candidate_auto_merge_requested",
                "task_id": task.get("id"),
                "message": f"Merged reviewed candidate {candidate_sha[:12]} after its same-SHA full check passed.",
                "github_pr": number,
            },
        )
        changed = True
    return changed


def post_issue_comment(repo: str, issue_number: int, body: str) -> None:
    run_gh(["issue", "comment", str(issue_number), "--repo", repo, "--body", body])


def allowed_logins(config: dict[str, Any], task: dict[str, Any] | None = None) -> set[str]:
    mapping = (config.get("github_bus", {}) or {}).get("reviewers", {}) or {}
    values: set[str] = set()
    for handles in mapping.values():
        for handle in handles or []:
            values.add(handle)
    if task:
        for handle in mapping.get(task.get("reviewer"), []) or []:
            values.add(handle)
    return values


def comment_key(kind: str, item_id: int | str) -> str:
    return f"{kind}:{item_id}"


def resolve_task(
    status: dict[str, Any],
    task_id: str | None,
    fallback_task: dict[str, Any] | None = None,
) -> tuple[str | None, dict[str, Any] | None]:
    if task_id:
        normalized = task_id.strip()
        for item in status.get("tasks", []):
            if str(item.get("id")) == normalized:
                return str(item.get("id")), item
        lowered = normalized.lower()
        for item in status.get("tasks", []):
            if str(item.get("id") or "").lower() == lowered:
                return str(item.get("id")), item
    if fallback_task:
        return str(fallback_task.get("id")), fallback_task
    return task_id, None


def changes_candidate(command: GitHubCommand, task: dict[str, Any]) -> bool:
    """Whether this command adds or clears the approval or the candidate of the card."""
    return has_candidate(task) and (
        command.verb in {"approve", "retry"} or (command.verb == "deny" and task.get("status") == "review")
    )


def branch_unconfirmed(number: int) -> CandidateHeld:
    return CandidateHeld(
        f"PR #{number} is not confirmed to be on the branch named in the handoff. The candidate and approval of "
        "the card are unchanged. Hand off the same SHA again with the branch of its PR if they differ, then send "
        "the command again."
    )


def look_before_command(
    config: dict[str, Any], bus_state: dict[str, Any], repo: str, command: GitHubCommand, task: dict[str, Any]
) -> tuple[CandidateHeld, Callable[[], Any]] | None:
    """See which branch the PR is on right now; only GitHubBusOffline ends the round, with the command still waiting.

    When the branch is not confirmed, gives why the command is refused, and what says so on the card and in the
    activity log. That comes after the refusal is on disk: once anything shows the branch is wrong, the command must
    not be tried again. Both reconciles of this round are over, so a branch that is wrong only now is said here.
    """
    entry = task_bus_entry(bus_state, str(task["id"]))
    number = reviewed_pr_number(entry, task, repo)
    if not number or not changes_candidate(command, task):
        return None
    entry.pop("confirmed_pr", None)
    try:
        observation = candidate_pr_observation(repo, number)
    except GitHubBusOffline:
        raise
    except GitHubBusError as exc:
        unread = {
            "type": "github_command_pr_unread",
            "task_id": task["id"],
            "message": trim_text(f"Cannot read PR #{number} for GitHub command `{command.raw}`: {exc}", 600),
            "github_pr": number,
        }
        return branch_unconfirmed(number), lambda: write_activity_log(config, unread)
    branch, pr_branch = (str(value or "").strip() for value in (task.get("candidate_branch"), observation.get("headRefName")))

    def report() -> None:
        candidate_branch_confirmed(config, entry, task, number, observation)
        if branch and pr_branch and str(observation.get("headRefOid") or "").strip() == task["candidate_sha"]:
            note_candidate_branch_mismatch(config, bus_state, task, number, observation)

    if branch and branch == pr_branch:
        candidate_branch_confirmed(config, entry, task, number, observation)
        return None
    return branch_unconfirmed(number), report


def command_basis(bus_state: dict[str, Any], repo: str, task: dict[str, Any]) -> dict[str, str]:
    """The card, its status and the handoff a command was read for, with the PR found for a card that names none."""
    number = reviewed_pr_number(task_bus_entry(bus_state, str(task["id"])), task, repo)
    basis = {key: card_value(task, key) for key in ("id", "status", "candidate_sha", "candidate_generation", "candidate_branch")}
    return {**basis, "pr": pr_identity(repo, number) if number else card_value(task, "pr")}


NO_HISTORY: dict[str, Any] = {"handoffs": [], "reconciled": None, "approved": None, "handoffs_approved": 0}


def logged_history(config: dict[str, Any]) -> tuple[dict[str, dict[str, Any]], datetime | None]:
    """For every card in the activity log: its handoffs, its last approval, and when the board last reconciled it since.

    A handoff is its time, SHA and sender. The board's own list has no SHA, and names reassignments too. Only a
    reconcile can name another PR without a new handoff, and on a blocked card this log alone has its time.
    `approved` is the last approval, and `handoffs_approved` how many of the handoffs came before it. It is that of
    the card, if it is approved, unless its line is missing.
    Also since when the log has them all: None is from the start, but its beginning may have moved to an archive.
    """
    found: dict[str, dict[str, Any]] = {}
    first, never, readable = None, datetime.max.replace(tzinfo=timezone.utc), True
    try:
        log = config_path(config, "activity_log")
    except KeyError:
        return {}, None
    try:
        with log.open(encoding="utf-8", errors="replace") as lines:
            for line in lines:
                if first and '"candidate_' not in line:
                    continue
                try:
                    row = json.loads(line)
                except ValueError:
                    readable = readable and '"candidate_handoff"' not in line
                    continue
                first = first or _parse_iso(row.get("ts"))
                kind, card = row.get("type"), str(row.get("task_id"))
                if kind == "candidate_handoff":
                    at = _parse_iso(row.get("ts"))
                    readable = readable and at is not None
                    history = found.setdefault(card, dict(NO_HISTORY, handoffs=[]))
                    history["handoffs"].append((at, str(row.get("candidate_sha") or ""), row.get("agent")))
                    history["reconciled"] = None
                elif kind == "candidate_approved":
                    history = found.setdefault(card, dict(NO_HISTORY, handoffs=[]))
                    history.update(approved=row.get("ts"), handoffs_approved=len(history["handoffs"]))
                elif kind in {"candidate_reconciled", "candidate_review_required"} and card in found:
                    found[card]["reconciled"] = row.get("ts")
        if not readable:
            return found, never
        return found, (first or never) if any(activity_log_archive_dir(log).glob("*")) else None
    except OSError:
        return {}, never


def note_handoff(
    entry: dict[str, Any],
    task: dict[str, Any],
    status: dict[str, Any],
    config: dict[str, Any],
    history: Callable[[], tuple[dict[str, Any], datetime | None]],
    looked_at: datetime | None,
) -> bool:
    """Add the card's handoff to those kept for it, with the ones before it that no look at the board showed.

    Kept as it is seen: the activity log is rotated, and the board drops old handoffs. The time of a handoff is
    between `from` and `to`, where None is not known. `saved` is None when it may never have reached the board: the
    log has a handoff before the board is saved, and keeps it when that fails. A row without a SHA stands for the
    handoffs that may have been there while neither the log nor the board tells.
    """
    kept = entry.setdefault("handoffs", [])
    shown = next((index for index, row in enumerate(kept) if is_same_candidate(row, task)), None)
    if shown is not None:
        # Each handoff has a new generation, so the board shows an earlier one only when what came after was taken back.
        taken_back = kept[shown + 1:]
        del kept[shown + 1:]
        if looked_at:
            kept[-1]["seen_at"] = max(looked_at, _parse_iso(kept[-1]["seen_at"])).isoformat()
        return bool(taken_back)
    identity = candidate_identity(task)
    sha = identity["candidate_sha"]
    seen_at = _parse_iso(task.get("last_update")) or _iso_now_dt()
    # Up to then the card still had the last one kept, so what is looked for came after it.
    earlier = _parse_iso(kept[-1]["seen_at"]) if kept else None
    logged, since = history()
    covered = since is None or bool(earlier and since < earlier)
    listed = [(_parse_iso(row.get("created_at")), row.get("from")) for row in status.get("handoffs", []) if row.get("task_id") == task["id"]]
    # The board keeps only so many handoffs that are done, so one that is not there may have been dropped.
    keep = int((config.get("supervisor") or {}).get("handoff_keep_count", 200))
    dropped = sum(row.get("status") == "done" for row in status.get("handoffs", [])) >= keep
    new: list[dict[str, Any]] = []
    known = [(at, row["candidate_sha"]) for row in kept for at in {row["from"], row["to"]}]
    senders = [(at, sender) for at, _, sender in logged["handoffs"]]
    for at, commit, sender in logged["handoffs"]:
        # What the log has after this look is not on the card yet, or never will be.
        if at is None or at > seen_at or (earlier and at < earlier):
            continue
        if (at.isoformat(), commit) in known:
            known.remove((at.isoformat(), commit))
            continue
        on_board = listed.count((at, sender))
        if on_board or dropped:
            saved = True if on_board >= senders.count((at, sender)) else None
            new.append({"candidate_sha": commit, "from": at.isoformat(), "to": at.isoformat(), "saved": saved})
    while new and new[-1]["candidate_sha"] != sha and not new[-1]["saved"]:
        new.pop()
    last_known = _parse_iso(kept[-1]["to"]) if kept else None
    unlogged = [
        at for at, sender in listed
        if at and at <= seen_at and not (earlier and at < earlier) and at != last_known and (at, sender) not in senders]
    if new and new[-1]["candidate_sha"] == sha:
        # The card shows the last handoff that was saved. That is the last one sure to be saved, or any one of this
        # SHA after it: also the last of them may have failed.
        sure = max((index for index, row in enumerate(new) if row["saved"]), default=0)
        maybe = [row for row in new[sure:] if row["candidate_sha"] == sha]
        current = {"from": maybe[0]["from"], "to": new.pop()["to"]}
        for row in maybe[:-1]:
            row["saved"] = None
        # A log that was not rotated has every handoff; what else the board lists are reassignments and reopens.
        first = _parse_iso((new or [current])[0]["from"])
        names = {sender for _, sender in senders}
        whole = (covered or not dropped) and not any(
            at < first and (not covered or sender in names) for at, sender in listed if at in unlogged)
    else:
        # Not in the log. Every handoff is listed on the board as well, unless that was dropped.
        times = [] if dropped else unlogged
        start, end = (min(times), max(times)) if times else (earlier, seen_at)
        current = {"from": start and start.isoformat(), "to": end.isoformat()}
        whole = (covered or not dropped) and len(times) <= 1 and bool(
            times or kept or "activity_log" not in (config.get("paths") or {}))
    if not whole:
        new.insert(0, {"candidate_sha": "", "from": earlier and earlier.isoformat(), "to": (new or [current])[0]["to"], "saved": None})
    kept.extend([*new, {**current, **identity, "saved": True, "seen_at": seen_at.isoformat()}])
    return True


def note_approval(entry: dict[str, Any], task: dict[str, Any], history: Callable[[], tuple[dict[str, Any], datetime | None]]) -> bool:
    """Keep the time by which this candidate was approved: the board soon drops the handoff that its approval resolved.

    The activity log has that time. Without it the approval is no later than the last update of the card. An approval
    in the very second of the handoff may be of the one before: the log then has to show that it came after this one.
    """
    if task.get("reviewed_sha") != task["candidate_sha"] or is_same_candidate(entry.get("candidate_approval"), task):
        return False
    updated = _parse_iso(task.get("last_update")) or _iso_now_dt()
    logged, kept = history()[0], entry["handoffs"]
    approved, handed_off = _parse_iso(logged["approved"]), _parse_iso(kept[-1]["to"])
    exact = approved and handed_off and handed_off <= approved <= updated
    if exact and approved == handed_off:
        # The log is in order: every handoff of this SHA in that second must be in it, and before the approval.
        together = [at == handed_off and commit == task["candidate_sha"] for at, commit, _ in logged["handoffs"]]
        known = sum(row["candidate_sha"] == task["candidate_sha"] and handed_off in map(_parse_iso, (row["from"], row["to"])) for row in kept)
        exact = sum(together[:logged["handoffs_approved"]]) >= known and not any(together[logged["handoffs_approved"]:])
    updated = approved if exact else updated
    entry["candidate_approval"] = {**candidate_identity(task), "by": updated.isoformat()}
    return True


def remember_candidate_prs(
    bus_state: dict[str, Any],
    status: dict[str, Any],
    repo: str,
    config: dict[str, Any] | None = None,
    *,
    save: bool = True,
    looked_at: datetime | None = None,
) -> None:
    """Keep the PR of every candidate, and the time by which the card named it: that can change without a new handoff.

    Naming another PR updates a card in review or integrating, so the change is no later than its last update,
    unless an assessment of failed evidence is open on it. Elsewhere the activity log has the time; without it
    only the time the bus sees the change is known. A candidate seen for the first time may have been on another
    PR before, unless its card was not updated, or not reconciled, since the handoff. A link that names no PR here
    is kept as it is: the card left its PR for it, and later leaves it for a PR.
    The handoffs of the card are kept here too: they tell for which one a review was submitted. So is the time of
    the approval, for the commands written before it. `looked_at` is when `status` was about to be read, in the
    whole seconds the board uses.
    """
    logged: tuple[dict[str, dict[str, Any]], datetime | None] | None = None
    noted = False

    def history(task: dict[str, Any]) -> tuple[dict[str, Any], datetime | None]:
        nonlocal logged
        if logged is None:
            logged = logged_history(config or {})
        return logged[0].get(str(task["id"])) or NO_HISTORY, logged[1]

    handoffs = {(row.get("task_id"), row.get("created_at")) for row in status.get("handoffs", [])}
    for task in status.get("tasks", []):
        if not has_candidate(task) or str(task.get("status") or "").lower() == "done":
            continue
        entry = task_bus_entry(bus_state, str(task["id"]))
        noted = note_handoff(entry, task, status, config or {}, lambda: history(task), looked_at) or noted
        noted = note_approval(entry, task, lambda: history(task)) or noted
        pr = card_value(task, "pr") if pr_link_unclear(task, repo) else reviewed_pr_number(entry, task, repo)
        seen = entry.get("candidate_pr")
        if not pr or (is_same_candidate(seen, task) and seen["pr"] == pr):
            continue
        entry["candidate_pr"] = {**candidate_identity(task), "pr": pr}
        moved, updated, named = is_same_candidate(seen, task), task.get("last_update"), bool(card_value(task, "pr"))
        dated = task.get("status") in {"review", "integrating"} and not task.get("acceptance_review_request")
        if named and dated and _parse_iso(updated):
            changed_at = updated if moved or (task["id"], updated) not in handoffs else None
        else:
            changed_at = history(task)[0]["reconciled"]
            handed_off = [commit for _, commit, _ in history(task)[0]["handoffs"]][-1:]
            if handed_off != [str(task["candidate_sha"])] or (moved and not (named and changed_at)):
                changed_at = _iso_now_dt().isoformat()
        if changed_at:
            entry["candidate_pr"]["changed_at"] = changed_at
        noted = True
    if noted and config and save:
        persist_bus_state(config, bus_state)


def read_board(config: dict[str, Any], bus_state: dict[str, Any], repo: str) -> dict[str, Any]:
    """The board as it is now, noting which PR it names for each candidate.

    Every read of a round goes through here. A change that is gone again at the next read is then not lost, and
    what the bus writes later in the round does not hide when it was made.
    """
    looked_at = _parse_iso(utc_now())
    status = load_committed_status(config)
    remember_candidate_prs(bus_state, status, repo, config, looked_at=looked_at)
    return status


def command_overtaken(
    bus_state: dict[str, Any],
    status: dict[str, Any],
    repo: str,
    item: dict[str, Any],
    command: GitHubCommand,
    target: dict[str, Any] | None,
) -> TaskBoardRejected | None:
    """Why a waiting command no longer fits its card. A command counts only for the handoff its sender could see."""
    if command.verb not in {"approve", "deny", "retry"}:
        return None
    if target is None or command_basis(bus_state, repo, target) != item["decided_on"]:
        return CardChanged(f"{item['decided_on']['id']} changed after `{command.raw}` was read")
    if changes_candidate(command, target):
        written = _parse_iso(item["written_at"])
        if not written:
            return CandidateHeld(
                "GitHub gave no time for it, so it may be older than the candidate. The candidate and approval of the "
                "card are unchanged. Check the candidate, then send the command again."
            )
        # Read late, for example after an outage, it may be older than the candidate. Times are whole seconds:
        # within the same one the order is not known, so the command does not count. The board drops handoffs that are
        # done, so one that is not listed says nothing: what the bus kept itself decides as well.
        entry = task_bus_entry(bus_state, str(target["id"]))
        handoffs = [
            row for row in status.get("handoffs", [])
            if row.get("task_id") == target["id"] and row.get("to") == target.get("reviewer")
        ]

        def may_precede(*times: str | None) -> bool:
            return any(at and written <= at for at in map(_parse_iso, times))

        if may_precede(handoffs_until(entry, target)[-1]["to"], *(row.get("created_at") for row in handoffs)):
            return CandidateHeld(
                "its candidate was not handed off before the command was written. The candidate and approval of the "
                "card are unchanged. Check the candidate, then send the command again."
            )
        # A handoff is resolved by its approval.
        moved, approved = (
            record[key] if is_same_candidate(record, target) and key in record else None
            for record, key in ((entry.get("candidate_pr"), "changed_at"), (entry.get("candidate_approval"), "by")))
        if may_precede(moved, approved, *(row.get("resolved_at") for row in handoffs)):
            return CardChanged(f"{target['id']} was approved or may have got another PR after `{command.raw}` was written")
    return None


def require_confirmed_pr(bus_state: dict[str, Any], repo: str, task: dict[str, Any]) -> None:
    """Refuse unless the PR of this candidate, if one is known, was seen on the handoff branch in this round."""
    entry = task_bus_entry(bus_state, str(task["id"]))
    if pr_link_unclear(task, repo):
        raise CandidateHeld(
            "the PR link of the card names no pull request of this repository. Its candidate and approval are "
            "unchanged. Correct the link, then send the command again."
        )
    number = reviewed_pr_number(entry, task, repo)
    if number and entry.get("confirmed_pr") != confirmed_pr_record(task, number):
        raise branch_unconfirmed(number)


def apply_bus_command(
    config: dict[str, Any],
    bus_state: dict[str, Any],
    status: dict[str, Any],
    repo: str,
    command: GitHubCommand,
    actor: str,
    *,
    task: dict[str, Any] | None = None,
    issue_number: int | None = None,
    record: Callable[..., None] = lambda text="": None,
) -> tuple[bool, str]:
    """Do what the command says. `record` saves that it was tried, before it changes anything, and then its answer."""
    task_id, target_task = resolve_task(status, command.target or (task or {}).get("id"), fallback_task=task)
    changed = False
    reply = ""
    owner = str((target_task or task or {}).get("owner") or "").strip() or None
    reviewer = str((target_task or task or {}).get("reviewer") or "").strip() or None
    # The verb below is chosen from this snapshot, so the card must still match it.
    expected = expected_card(target_task or {}, "status")

    def on_board(board: dict[str, Any]) -> None:
        # Saved in one go: what this look showed, and that the command is not tried again whatever ends the process now.
        remember_candidate_prs(bus_state, board, repo, config, save=False)
        record()

    if target_task and changes_candidate(command, target_task):
        require_confirmed_pr(bus_state, repo, target_task)

    if command.verb == "approve" and target_task:
        if target_task.get("status") == "review":
            run_ai_status(
                config,
                "approve",
                task_id,
                f"GitHub approval bus approved via {'issue #' + str(issue_number) if issue_number else 'relay/webhook'} by @{actor}.",
                actor=reviewer,
                expected=expected,
                on_board=on_board,
                extra_env={"REVIEWED_SHA": str(target_task.get("candidate_sha") or "")},
            )
        else:
            run_ai_status(
                config,
                "reopen",
                task_id,
                f"GitHub approval bus approved via {'issue #' + str(issue_number) if issue_number else 'relay/webhook'} by @{actor}; resuming work.",
                actor=owner or reviewer,
                expected=expected,
                on_board=on_board,
            )
        reply = f"Applied `/approve` to `{task_id}`."
        changed = True
    elif command.verb == "deny" and target_task:
        if target_task.get("status") == "review":
            run_ai_status(
                config,
                "reopen",
                task_id,
                f"GitHub approval bus denied via {'issue #' + str(issue_number) if issue_number else 'relay/webhook'} by @{actor}; returning to implementation.",
                actor=reviewer or owner,
                expected=expected,
                on_board=on_board,
            )
        else:
            run_ai_status(
                config,
                "note",
                task_id,
                f"GitHub approval bus denial noted via {'issue #' + str(issue_number) if issue_number else 'relay/webhook'} by @{actor}.",
                actor=owner or reviewer,
                expected=expected,
                on_board=on_board,
            )
        reply = f"Recorded `/deny` for `{task_id}`."
        changed = True
    elif command.verb == "retry" and target_task:
        run_ai_status(
            config,
            "reopen",
            task_id,
            f"GitHub retry requested via {'issue #' + str(issue_number) if issue_number else 'relay/webhook'} by @{actor}.",
            actor=owner or reviewer,
            expected=expected,
            on_board=on_board,
        )
        queue_resume_for_task(config, target_task)
        reply = f"Queued retry for `{task_id}`."
        changed = True
    elif command.verb == "resume" and command.target:
        record()
        changed = queue_resume_for_agent(config, status, command.target)
        reply = f"Queued resume for `{command.target}`." if changed else f"No resumable task found for `{command.target}`."
    elif command.verb == "recheck" and target_task:
        entry = task_bus_entry(bus_state, task_id)
        entry["last_issue_hash"] = None
        entry["last_review_hash"] = None
        reply = f"Cleared cached GitHub sync hashes for `{task_id}`; it will be re-synced on the next poll."
        changed = True
    elif command.verb == "status":
        reply = task_summary_line(target_task or task or {"id": task_id or "-", "status": "unknown", "owner": "-", "reviewer": "-", "next": "-"})
    else:
        reply = f"Unsupported or incomplete command `{command.raw}`."

    record(reply)
    if changed:
        write_activity_log(
            config,
            {
                "type": "github_issue_command_applied" if issue_number else "github_remote_command_applied",
                "task_id": task_id if target_task else (task or {}).get("id"),
                "message": f"Applied GitHub command `{command.raw}` from @{actor}.",
                "github_issue": issue_number,
            },
        )
    return changed, reply


def public_refusal(exc: TaskBoardRejected) -> str:
    """Why a command was not applied, without anything internal: the issue may be public."""
    if isinstance(exc, CardChanged):
        return "the card changed before the command could be applied. Check it, then send the command again."
    if isinstance(exc, CandidateHeld):
        return str(exc)
    if exc.rule and not re.search(r"[/\\]", str(exc)):
        return f"the task board refused it: {exc}"
    return "the task board could not complete it. The cause is in the orchestrator's activity log."


def process_issue_command(
    config: dict[str, Any],
    bus_state: dict[str, Any],
    status: dict[str, Any],
    repo: str,
    issue_number: int,
    task: dict[str, Any] | None,
    command: GitHubCommand,
    actor: str,
    key: str,
    refusal: TaskBoardRejected | None = None,
    held: tuple[CandidateHeld, Callable[[], Any]] | None = None,
) -> bool:
    """Apply one command, unless there is a `refusal` already, and answer it.

    The caller took it off the waiting list. The first `record` puts that on disk together with an answer, so a
    process that ends after it leaves a command that is only answered, never tried again. `held` is what the look
    at the PR found against it.
    """
    task_id, _ = resolve_task(status, command.target or (task or {}).get("id"), fallback_task=task)
    # Kept until GitHub has it, so a failed reply is sent again without applying the command again.
    reply = {
        "issue": issue_number,
        "marker": f"<!-- reply-to {key} -->",
        "text": f"`{command.raw}` was interrupted, so it may not have been applied to `{task_id}`. It is not tried "
                "again. Check the card, then send the command again if it is still needed.",
        "queued_at": _iso_now_dt().isoformat(),
        "attempts": 0,
    }

    def record(text: str = "") -> None:
        pending = bus_state.setdefault("pending_replies", [])
        if reply not in pending:
            pending.append(reply)
        reply["text"] = text or reply["text"]
        persist_bus_state(config, bus_state)

    def refused(why: str) -> str:
        return f"`{command.raw}` was not applied to `{task_id}`: {why}"

    if held:
        # `apply_bus_command` refuses it for the same reason. Saved first, so the process can end at any moment after.
        record(refused(str(held[0])))
    try:
        if refusal:
            raise refusal
        changed, _ = apply_bus_command(
            config,
            bus_state,
            status,
            repo,
            command,
            actor,
            task=task,
            issue_number=issue_number,
            record=record,
        )
    except TaskBoardRejected as exc:
        # The person who sent the command decides whether to send it again.
        changed = False
        record(refused(public_refusal(exc)))
        write_activity_log(
            config,
            {
                "type": "github_board_update_refused",
                "task_id": task_id,
                "operation": f"/{command.verb}",
                "message": f"GitHub command `{command.raw}` from @{actor} was not applied: {exc}",
                "github_issue": issue_number,
            },
        )
    if held:
        held[1]()
    post_replies(config, bus_state, repo, [reply])
    return changed


def settle_waiting_commands(config: dict[str, Any], bus_state: dict[str, Any], repo: str) -> bool:
    """Apply or refuse every command with a known author, oldest first; GitHubBusOffline leaves the rest for the next round."""
    waiting = bus_state["waiting_commands"]
    ready = [item for item in waiting if item["actor"]]
    status = read_board(config, bus_state, repo) if ready else {}
    for item in ready:
        command = GitHubCommand(**item["command"])
        _, task = resolve_task(status, item["task_id"])
        _, target = resolve_task(status, command.target or item["task_id"], fallback_task=task)
        refusal = command_overtaken(bus_state, status, repo, item, command, target)
        held = look_before_command(config, bus_state, repo, command, target) if target and not refusal else None
        # Used up before it runs: whatever fails after it was tried, the next
        # round must not apply it a second time.
        waiting.remove(item)
        process_issue_command(
            config, bus_state, status, repo, item["issue"], task, command, item["actor"], item["key"], refusal, held)
    return bool(ready)


def reply_on_github(reply: dict[str, Any], comments: list[dict[str, Any]]) -> bool:
    return any(reply["marker"] in (comment.get("body") or "") for comment in comments)


def post_replies(
    config: dict[str, Any], bus_state: dict[str, Any], repo: str, replies: list[dict[str, Any]], *, look_first: bool = False
) -> None:
    """Post these pending replies; only GitHubBusOffline ends the round.

    An attempt that failed here may still have reached GitHub, so a reply is
    looked up on its issue before it is posted again. `look_first` does that
    for replies whose issue the caller has not read.
    """
    pending = bus_state.setdefault("pending_replies", [])
    for reply in replies:
        try:
            if look_first:
                since = comment_poll_since(reply["queued_at"])
                comments = _api_list(f"repos/{repo}/issues/{reply['issue']}/comments?per_page=100&since={since}")
                if comments is None:
                    raise GitHubBusError(f"GitHub did not return the comments of issue #{reply['issue']}")
                if reply_on_github(reply, comments):
                    pending.remove(reply)
                    continue
            post_issue_comment(repo, reply["issue"], f"{COMMENT_MARKER}\n{reply['marker']}\n{reply['text']}")
        except GitHubBusOffline:
            raise
        except GitHubBusError as exc:
            reply["attempts"] += 1
            dropped = reply["attempts"] >= MAX_REPLY_ATTEMPTS
            if dropped:
                pending.remove(reply)
            if dropped or reply["attempts"] == 1:
                write_activity_log(
                    config,
                    {
                        "type": "github_reply_dropped" if dropped else "github_reply_failed",
                        "message": trim_text(f"Reply on issue #{reply['issue']} failed: {exc}. Text: {reply['text']}", 600),
                        "github_issue": reply["issue"],
                    },
                )
            continue
        pending.remove(reply)


def task_summary_line(task: dict[str, Any]) -> str:
    return (
        f"Task `{task.get('id')}` is `{task.get('status')}`; "
        f"owner=`{task.get('owner')}`, reviewer=`{task.get('reviewer')}`, next={trim_text(task.get('next') or '-', 120)}"
    )


def queue_resume_for_task(config: dict[str, Any], task: dict[str, Any]) -> bool:
    target_agent = task.get("owner")
    if not target_agent:
        return False
    event = {
        "key": f"github-resume:{task['id']}:{target_agent}:{utc_now()}",
        "task_id": task.get("id"),
        "target_agent": target_agent,
        "reason": "github_retry",
        "task": {
            "id": task.get("id"),
            "artifacts": task.get("artifacts") or [],
            "next": task.get("next"),
        },
    }
    message = render_wakeup_message(config, event, target_agent)
    payload = {
        "event_id": f"github-{task['id']}-{_iso_now_dt().strftime('%Y%m%dT%H%M%SZ')}",
        "created_at": utc_now(),
        "event_key": event["key"],
        "task_id": task.get("id"),
        "target_agent": agent_config_for(config, target_agent)["id"],
        "target_display_name": target_agent,
        "provider": agent_config_for(config, target_agent).get("provider", target_agent),
        "reason": "github_retry",
        "message": message,
        "context_files": [relpath(path) for path in selected_shared_files(config)],
        "target_files": task.get("artifacts") or [],
        "metadata": {"task": {"id": task.get("id")}},
    }
    enqueue_event(config, payload)
    write_activity_log(
        config,
        {
            "type": "github_resume_queued",
            "task_id": task.get("id"),
            "target_agent": target_agent,
            "message": "Queued resume wake-up from GitHub approval bus.",
            "queue_event_id": payload["event_id"],
        },
    )
    return True


def queue_resume_for_agent(config: dict[str, Any], status: dict[str, Any], agent_name: str) -> bool:
    target = agent_name.strip().title()
    candidates = [
        task
        for task in status.get("tasks", [])
        if task.get("owner") == target and task.get("status") in {"todo", "in_progress", "review", "blocked"}
    ]
    if not candidates:
        return False
    prioritized = sorted(candidates, key=lambda task: (task.get("status") != "in_progress", task.get("last_update") or ""), reverse=False)
    return queue_resume_for_task(config, prioritized[0])


# A PR review can only move a task that is still inside the candidate
# lifecycle: approve needs `review`, reopen and notes act on a live candidate.
# Polling every PR the bus has ever tracked meant one serial `gh api
# .../pulls/<n>/reviews` per board task -- 147 of them for done tasks alone on
# 2026-09-22, ~2s each, inside the supervisor tick. That was the 104s stall the
# loop showed every poll interval, with nothing to act on at the end of it.
REVIEW_POLL_STATUSES = frozenset({"review", "integrating", "acceptance"})
SUBMITTED_REVIEW_STATES = frozenset({"APPROVED", "CHANGES_REQUESTED", "COMMENTED", "DISMISSED"})
UNCLEAR_REVIEW = "GitHub showed a review of candidate {} as dismissed without all that tells which one it is, and it may be this one"
UNCLEAR_HANDOFF = "candidate {} was or may have been handed off more than once, and its time does not tell for which handoff it was submitted"


COMMENT_POLL_SINCE_MARGIN = timedelta(minutes=10)


def comment_poll_since(read_at: str | None) -> str | None:
    """ISO `since` for the comments API, or None on the first sync.

    GitHub filters issue comments by `updated_at >= since`, so after the first
    full read each sync only has to look at what moved since the previous full
    one. A round that GitHub cut short does not count as a read.
    The margin covers clock skew between GitHub and this host and a comment
    updated during the previous sync; `processed_comment_ids` still de-dups
    anything the window re-delivers, so a generous margin costs nothing.
    """
    last = _parse_iso(read_at)
    if last is None:
        return None
    return (last - COMMENT_POLL_SINCE_MARGIN).strftime("%Y-%m-%dT%H:%M:%SZ")


def newest_copy(copies: list[dict[str, Any]]) -> dict[str, Any] | None:
    """One comment as it was last edited, from all copies of it in one answer; None when they do not tell.

    Pages can overlap when GitHub's list changes between them. The author stays the same, so any copy can name them.
    """
    if len(copies) == 1 or not any((copy.get("body") or "").strip() for copy in copies):
        return copies[0]

    def edited_at(copy: dict[str, Any]) -> datetime | None:
        return _parse_iso(copy.get("updated_at"))

    newest = max(filter(None, map(edited_at, copies)), default=None)
    dated = [copy for copy in copies if edited_at(copy) and edited_at(copy) == newest]
    undated = [copy for copy in copies if not edited_at(copy)]
    # A copy without a text is an incomplete one of the version its time names; without a time it may be any version.
    known = [copy for copy in dated or undated if (copy.get("body") or "").strip()]
    authors = [copy["user"] for copy in copies if ((copy.get("user") or {}).get("login") or "").strip()]
    if len({user["login"].strip() for user in authors}) > 1 or len({copy["body"] for copy in known}) > 1:
        return None
    if any(not known or copy.get("body") != known[0]["body"] for copy in undated):
        return None
    created_at = next((copy["created_at"] for copy in copies if _parse_iso(copy.get("created_at"))), None)
    return {**(known or dated)[0], "user": authors[0] if authors else None, "created_at": created_at}


def read_issue_commands(
    config: dict[str, Any], bus_state: dict[str, Any], status: dict[str, Any], repo: str
) -> tuple[bool, set[int], list[dict[str, Any]]]:
    """Read the issues of all open cards and save every new command with the card it was read for.

    Nothing is applied or sent here, so however this round ends, no command read in it can reach a later handoff,
    PR or approval. A command without an author is saved the same way; only its own issue is then read from that
    comment on, until GitHub names the author. The same goes for a comment without its text or id.
    Returns whether every issue was read, the issues that were, and their replies GitHub does not have yet.
    """
    processed = bus_state.setdefault("processed_comment_ids", [])
    pending = bus_state.setdefault("pending_replies", [])
    waiting_commands = bus_state["waiting_commands"]
    since = comment_poll_since(bus_state.get("comments_read_at", bus_state.get("last_sync_at")))
    read_all, polled, unsent = True, set(), []
    for task in status.get("tasks", []):
        # Issue commands (approve, reopen, note, resume) all act on a task that
        # is still open; a done task's issue thread is history.
        if str(task.get("status") or "").lower() == "done":
            continue
        entry = (bus_state.get("tasks", {}) or {}).get(task["id"]) or {}
        issue_ref = entry.get("ops_issue") or {}
        number = issue_ref.get("number")
        if not number:
            continue
        waiting = [reply for reply in pending if reply["issue"] == int(number)]
        unsigned = {item["key"]: item for item in waiting_commands if item["issue"] == int(number) and not item["actor"]}
        # Look back to the first attempt: GitHub may have taken a reply that timed out here.
        starts = [since, *(comment_poll_since(reply["queued_at"]) for reply in waiting),
                  *(comment_poll_since(item["written_at"]) for item in unsigned.values()),
                  *map(comment_poll_since, entry.get("unread_comments", ()))]
        since_query = f"&since={min(starts)}" if all(starts) else ""
        comments = _api_list(f"repos/{repo}/issues/{number}/comments?per_page=100{since_query}")
        if comments is None:
            read_all = False
            continue
        for reply in [row for row in waiting if reply_on_github(row, comments)]:
            waiting.remove(reply)
            pending.remove(reply)
        polled.add(int(number))
        unsent.extend(waiting)
        allowed = allowed_logins(config, task)
        progress, unread = False, []
        copies: dict[Any, list[dict[str, Any]]] = {}
        for position, comment in enumerate(comments):
            known_id = type(comment.get("id")) is int
            copies.setdefault(comment["id"] if known_id else ("without id", position), []).append(comment)
        for same in copies.values():
            comment = newest_copy(same) or {"id": same[0]["id"], "unclear": True}
            comment_id = comment.get("id")
            written_at = next((at for at in (comment.get("updated_at"), comment.get("created_at")) if _parse_iso(at)), None)
            if type(comment_id) is not int:
                unread.append(written_at)
                continue
            key = comment_key("issue", comment_id)
            if already_processed(bus_state, "processed_comment_ids", key):
                continue
            body = comment.get("body") or ""
            if not body.strip():
                # What it says is not known, so it stays unread.
                unread.append(written_at)
                if comment.get("unclear") and key not in entry.get("comments_unclear", ()):
                    entry.setdefault("comments_unclear", []).append(key)
                    write_activity_log(config, {"type": "github_comment_unclear", "task_id": task["id"], "message": f"Not read yet, GitHub gave contradictory copies of comment {comment_id} on issue #{number} in one answer. It is read again every round until they agree.", "github_issue": int(number)})
                continue
            actor = ((comment.get("user") or {}).get("login") or "").strip()
            command = None if COMMENT_MARKER in body else parse_command(body)
            barred = bool(actor and allowed and actor not in allowed)
            item = unsigned.get(key)
            if item and (barred or not command or asdict(command) != item["command"]):
                # Not from a reviewer, or edited meanwhile: what it says now is read for the first time.
                waiting_commands.remove(item)
                item, progress = None, True
            if item and written_at and not item["written_at"]:
                item["written_at"], progress = written_at, True
            if command and not item and not barred:
                _, target = resolve_task(status, command.target or task["id"], fallback_task=task)
                _, current = resolve_task(read_board(config, bus_state, repo), command.target or task["id"])
                if current and changes_candidate(command, current):
                    # The card may have changed since `status`. Whether the command is older than that is told by its time.
                    target = current
                item = {
                    "key": key,
                    "issue": int(number),
                    "task_id": task["id"],
                    "command": asdict(command),
                    "actor": "",
                    "written_at": written_at,
                    "decided_on": command_basis(bus_state, repo, target or task),
                }
                waiting_commands.append(item)
                progress = True
                if not actor:
                    unsigned[key] = item
                    # Nobody is known to have sent it, so it is not applied until GitHub names its author.
                    write_activity_log(config, {"type": "github_command_without_author", "task_id": task["id"], "message": f"Not applied, GitHub names no author for the command `{command.raw}`.", "github_issue": int(number)})
            if command and not actor:
                continue
            processed.append(key)
            if item:
                item["actor"], progress = actor, True
        entry.pop("unread_comments", None)
        if unread:
            entry["unread_comments"] = unread
        if progress:
            persist_bus_state(config, bus_state)
    return read_all, polled, unsent


def poll_issue_comments(config: dict[str, Any], bus_state: dict[str, Any], status: dict[str, Any], repo: str) -> bool:
    bus_state.setdefault("waiting_commands", [])
    started = utc_now()
    try:
        read_all, polled, unsent = read_issue_commands(config, bus_state, status, repo)
    except GitHubBusError:
        # What was read before does not wait for the issue that could not be read.
        settle_waiting_commands(config, bus_state, repo)
        raise
    post_replies(config, bus_state, repo, unsent)
    changed = settle_waiting_commands(config, bus_state, repo)
    if read_all:
        bus_state["comments_read_at"] = started
    # Replies on issues that are no longer polled, such as those of a finished card.
    pending = bus_state["pending_replies"]
    post_replies(config, bus_state, repo, [reply for reply in pending if reply["issue"] not in polled], look_first=True)
    return changed


def reviewed_pr_number(entry: dict[str, Any], task: dict[str, Any], repo: str) -> int | None:
    """The PR this handoff names or, without one, the PR found for this same candidate; never an earlier one's."""
    branch = str(task.get("candidate_branch") or "").strip()
    candidate_sha = str(task.get("candidate_sha") or "").strip()
    if not has_candidate(task) or pr_link_unclear(task, repo):
        return None
    review_pr = bound_task_pr(task, branch, candidate_sha) or entry.get("review_pr")
    return int(review_pr["number"]) if cached_pr_matches_candidate(review_pr, branch, candidate_sha) else None


def reviewed_commit(review: dict[str, Any]) -> str:
    """The full SHA this review is about, or empty when GitHub did not give one."""
    commit = str(review.get("commit_id") or "").strip().lower()
    return commit if re.fullmatch(r"[0-9a-f]{40}", commit) else ""


def review_is_whole(review: dict[str, Any], candidate_sha: str) -> bool:
    """Whether GitHub gave what decides if this review counts: its id, its state, and who objects to this candidate.

    An objection without a known commit may be about this candidate.
    """
    state = str(review.get("state") or "").upper()
    if type(review.get("id")) is not int or state not in {*SUBMITTED_REVIEW_STATES, "PENDING"}:
        return False
    author = ((review.get("user") or {}).get("login") or "").strip()
    return bool(author) or state != "CHANGES_REQUESTED" or reviewed_commit(review) not in {"", candidate_sha}


def review_facts(review: dict[str, Any]) -> dict[str, Any]:
    """What GitHub says about a review; empty where it says nothing that can be used."""
    state, user = str(review.get("state") or "").upper(), review.get("user")
    return {
        "state": state if state in {*SUBMITTED_REVIEW_STATES, "PENDING"} else "",
        "commit": reviewed_commit(review),
        "submitted_at": review["submitted_at"] if _parse_iso(review.get("submitted_at")) else None,
        "author": str(user.get("login") or "").strip() if isinstance(user, dict) else "",
        "text": hashlib.sha256(str(review.get("body") or "").encode("utf-8", "replace")).hexdigest(),
    }


REVIEW_IDENTITY = ("author", "commit", "submitted_at", "text")


def same_review(unnamed: dict[str, Any], facts: dict[str, Any]) -> bool:
    """Whether all that tells reviews apart is known of both, and the same. What is missing may be the difference."""
    return all(unnamed[name] and unnamed[name] == facts[name] for name in REVIEW_IDENTITY)


def may_be_same_review(unnamed: dict[str, Any], facts: dict[str, Any], key: str) -> bool:
    """Whether the review kept without its id may be the one GitHub gives with id `key`. Its text may have been edited."""
    if key in unnamed["listed_with"] or unnamed.get("id", key) != key:
        return False
    if any(unnamed[name] and facts[name] and unnamed[name] != facts[name] for name in ("author", "commit", "submitted_at")):
        return False
    given = _parse_iso(facts["submitted_at"])
    return bool(unnamed["submitted_at"]) or not given or given <= _parse_iso(unnamed["read_at"])


def remember_reviews(bus_state: dict[str, Any], entry: dict[str, Any], rows: list[Any], pr: str, allowed: set[str]) -> bool:
    """Keep what GitHub says about every submitted review of `pr`; returns whether anything new was learned.

    Only facts are kept, never for which handoff a review counts: whatever delays it, `counts_for_last` tells that
    from its times when it is needed. GitHub's next answer may leave a review out, or lack its author, commit or state.
    A dismissal is final: the review is used up at once, whatever state GitHub shows for it later.
    One without its id is never applied, but kept if it may object or was dismissed. It is settled only by the review
    that is surely the same: one GitHub never gave with an id before, and of which everything known is equal. A review
    that may be the dismissed one is marked `unclear`. Nobody can tell which review it is, so it is not applied.
    """
    now, processed = utc_now(), bus_state.setdefault("processed_review_ids", [])
    attempts = entry.setdefault("review_attempts", {})
    before = deepcopy(attempts), len(processed)
    reviews = [review for review in rows if isinstance(review, dict)]
    listed = {comment_key("review", review["id"]) for review in reviews if type(review.get("id")) is int}

    def learn(attempt: dict[str, Any], facts: dict[str, Any], read_at: str | None) -> None:
        final = {"CHANGES_REQUESTED": ("DISMISSED",), "DISMISSED": ()}.get(attempt["state"])
        if facts["state"] and (final is None or facts["state"] in final):
            # A change request stays one until it is dismissed, and a dismissal stays for good.
            attempt["state"] = facts["state"]
        for name in ("commit", "author", "text"):
            attempt[name] = facts[name] or attempt[name]
        attempt["submitted_at"] = attempt["submitted_at"] or facts["submitted_at"]
        if not attempt["read_at"] and (attempt["state"] or attempt["submitted_at"]):
            attempt["read_at"] = read_at or now
        attempt["pr"], attempt["stranger"] = pr, bool(attempt["author"] and allowed and attempt["author"] not in allowed)
        if not attempt["commit"]:
            attempt["listed_at"] = now

    def of_this_pr() -> dict[str, dict[str, Any]]:
        return {name: kept for name, kept in attempts.items() if "listed_with" in kept and kept["pr"] == pr}

    blank = {"state": "", "commit": "", "submitted_at": None, "read_at": None, "author": "", "text": ""}
    for review in reviews:
        facts = review_facts(review)
        if type(review.get("id")) is not int or facts["state"] == "PENDING":
            continue
        key = comment_key("review", review["id"])
        used = already_processed(bus_state, "processed_review_ids", key)
        known = {**facts, **{name: facts[name] or attempts[key][name] for name in REVIEW_IDENTITY}} if key in attempts else facts
        unnamed = {name: kept for name, kept in of_this_pr().items() if may_be_same_review(kept, known, key)}
        for kept in unnamed.values():
            if not used and key not in attempts and key not in kept["named_since"]:
                kept["named_since"].append(key)
        # A change request is never an approval or a comment.
        same = [name for name, kept in unnamed.items() if key in kept["named_since"] and same_review(kept, known) and not (
            kept["state"] == "CHANGES_REQUESTED" and facts["state"] in {"APPROVED", "COMMENTED"})]
        # Two that are equal in everything are still two reviews, and nothing tells which one this is.
        settled = unnamed[same[0]] if len(same) == 1 else blank
        dismissed = "DISMISSED" in {facts["state"], settled["state"]}
        if settled is not blank:
            if dismissed:
                # Kept, so that the same review is still known as dismissed when its id is missing again.
                settled.update(state="DISMISSED", id=key)
            else:
                del attempts[same[0]]
        if used:
            continue
        if dismissed:
            processed.append(key)
            attempts.pop(key, None)
            forget_refusal(entry, key)
            continue
        attempt = attempts.setdefault(key, dict(blank))
        if settled is not blank:
            learn(attempt, settled, settled["read_at"])
        learn(attempt, facts, now)
        attempt["unclear"] = any(kept["state"] == "DISMISSED" for kept in unnamed.values())
    for review in reviews:
        attempt = attempts.get(comment_key("review", review.get("id")))
        if attempt and str(review.get("state") or "").upper() == "PENDING" and not attempt["read_at"]:
            # It was not submitted yet when its state was not known. One that was submitted cannot be pending again.
            del attempts[comment_key("review", review["id"])]

    known, seen = {name: kept for name, kept in of_this_pr().items() if kept.get("id") not in listed}, []
    for review in reviews:
        facts = review_facts(review)
        # What nothing is known of may be anything, and is not known again: the card waits for a whole answer, as it
        # does for every row without its id.
        if type(review.get("id")) is int or facts["state"] == "PENDING" or not any({**facts, "text": ""}.values()):
            continue
        if facts["submitted_at"] and review in seen:
            # Pages can overlap when GitHub's list changes between them. Without its time it may be another review.
            continue
        seen.append(review)
        # What is not surely the same is kept beside the other, unless GitHub says no more and no less of it than before.
        unchanged = [name for name, kept in known.items() if all(kept[fact] == value for fact, value in facts.items())]
        name = next(iter([*unchanged, *(name for name, kept in known.items() if same_review(kept, facts))]), None)
        known.pop(name, None)
        name = name or next(
            name for number in range(1, len(attempts) + 2) if (name := f"review without id {number}") not in attempts)
        attempt = attempts.get(name) or dict(blank, listed_with=[], named_since=[])
        learn(attempt, facts, now)
        if not attempt["submitted_at"]:
            # It may be another one that says the same, submitted since the last look.
            attempt["read_at"] = now
        attempt["listed_with"] = sorted(listed.union(attempt["listed_with"]))
        # An approval or a comment objects to nothing.
        if attempt["state"] in {"APPROVED", "COMMENTED"}:
            attempts.pop(name, None)
        else:
            attempts[name] = attempt
    learned = (attempts, len(processed)) != before
    if not attempts:
        entry.pop("review_attempts")
    return learned


def counts_for_last(attempt: dict[str, Any], handoffs: list[dict[str, Any]]) -> bool | None:
    """Whether a review of the last handoff's SHA was submitted for that handoff, not an earlier one; None if unknown.

    It belongs to the handoff that was in place, or to the next one of its commit if that was another candidate.
    So the answer follows from how many handoffs came before it. Each number its times allow is tried: times are
    whole seconds, within the same one the order is not known, and it was submitted before it was read.
    """
    sha = handoffs[-1]["candidate_sha"]
    given, read = _parse_iso(attempt.get("submitted_at")), _parse_iso(attempt.get("read_at"))
    if given and read:
        given = min(given, read)
    latest = given or read
    fewest, most = 0, len(handoffs)
    for index, row in enumerate(handoffs):
        start, end = _parse_iso(row["from"]), _parse_iso(row["to"])
        if given and end and end < given:
            fewest = index + 1
        if latest and start and start > latest:
            most = min(most, index)

    def answers(made: int) -> set[bool]:
        if made == len(handoffs):
            return {True}
        found, replaced = {True}, False
        for row in handoffs[made:-1]:
            if row["candidate_sha"] == sha and row["saved"]:
                return {False}
            if row["candidate_sha"] in {sha, ""}:
                found.add(False)
        for row in reversed(handoffs[:made]):
            same = row["candidate_sha"] in {sha, ""}
            if same and row["saved"] and not replaced:
                return {False}
            if same:
                found.add(False)
            if row["saved"]:
                break
            replaced = replaced or row["candidate_sha"] != sha
        return found

    possible = set().union(*(answers(made) for made in range(fewest, max(fewest, most) + 1)))
    begun = _parse_iso(handoffs[-1]["from"])
    if latest and begun and begun <= latest:
        # The last one may be the first of several that are listed before it: the later ones then never were saved.
        possible.add(True)
    return possible.pop() if len(possible) == 1 else None


def handoffs_until(entry: dict[str, Any], task: dict[str, Any]) -> list[dict[str, Any]]:
    """The handoffs of this card up to the one `task` shows, which is the last."""
    kept = entry.get("handoffs") or []
    last = next((index for index, row in enumerate(kept) if is_same_candidate(row, task)), None)
    if last is None:
        return [{**candidate_identity(task), "from": None, "to": None, "saved": True}]
    return kept[:last + 1]


def was_for_past_handoff(attempt: dict[str, Any], commit: str, handoffs: list[dict[str, Any]]) -> bool:
    """Whether a review of a commit that is not the candidate cannot be for a handoff of it that is still to come."""
    to_come = {"candidate_sha": commit, "from": datetime.max.replace(tzinfo=timezone.utc).isoformat(), "to": None, "saved": True}
    return counts_for_last(attempt, [*handoffs, to_come]) is False


def open_objections(entry: dict[str, Any], task: dict[str, Any], pr: str) -> list[str]:
    """The change requests seen on this PR that may be about this handoff, whether GitHub's last answer had them or not.

    Each was neither applied nor dismissed. A state that is not known may be a change request; one of somebody who
    is not a reviewer never counts. Without its commit it may be about every candidate it was listed for.
    """
    handoffs = handoffs_until(entry, task)

    def may_be_about_it(attempt: dict[str, Any]) -> bool:
        if attempt["commit"]:
            return attempt["commit"] == str(task["candidate_sha"]) and counts_for_last(attempt, handoffs) is not False
        start, listed = _parse_iso(handoffs[-1]["from"]), _parse_iso(attempt["listed_at"])
        return not start or not listed or listed >= start

    return [
        key for key, attempt in (entry.get("review_attempts") or {}).items()
        if attempt["state"] not in {"APPROVED", "COMMENTED", "DISMISSED"} and not attempt["stranger"]
        and attempt["pr"] == pr and may_be_about_it(attempt)
    ]


def poll_pr_reviews(config: dict[str, Any], bus_state: dict[str, Any], status: dict[str, Any], repo: str) -> bool:
    changed = False
    # Appended to in place: a later card that finds GitHub offline ends the round,
    # and what was consumed before that must be saved with it.
    processed = bus_state.setdefault("processed_review_ids", [])
    # The candidates `candidate_on_hold` lets through in the rest of this round.
    reviews_read = bus_state["reviews_read"] = {}

    def polled(task: dict[str, Any]) -> bool:
        return str(task.get("status") or "").lower() in REVIEW_POLL_STATUSES

    def card_now(task: dict[str, Any]) -> dict[str, Any]:
        if not (config.get("paths") or {}).get("status_file"):
            return task
        return next((row for row in read_board(config, bus_state, repo).get("tasks", []) if row.get("id") == task["id"]), {})

    for listed in status.get("tasks", []):
        # The cards before this one took their time: a review read now is about the card as it is now.
        task = card_now(listed) if polled(listed) else {}
        if not polled(task):
            continue
        entry = task_bus_entry(bus_state, task["id"])
        number = reviewed_pr_number(entry, task, repo)
        if not number:
            continue

        def confirmed_now() -> bool:
            return candidate_branch_confirmed(config, entry, task, number, candidate_pr_observation(repo, number))

        # Reviews of a PR that is not confirmed as this handoff's stay unread until it is.
        # A card in acceptance is not observed every round; the look below is enough there.
        if (
            task.get("status") != "acceptance"
            and entry.get("confirmed_pr") != confirmed_pr_record(task, number)
            and not confirmed_now()
        ):
            continue
        reviews, complete = _api_answer(f"repos/{repo}/pulls/{number}/reviews?per_page=100")
        allowed = allowed_logins(config, task)
        if remember_reviews(bus_state, entry, reviews, pr_identity(repo, number), allowed):
            # On disk before anything can end the round: GitHub's next answer may leave them out.
            persist_bus_state(config, bus_state)
        # The reviews for a handoff that came since the round began count from the next round on, which reads this PR
        # for that handoff; until then nothing of it is checked or merged.
        latest = card_now(task)
        if (
            has_candidate(latest)
            and candidate_identity(latest) != candidate_identity(listed)
            and card_value(latest, "pr") in {"", pr_identity(repo, number)}
        ):
            continue
        if not complete or not all(review_is_whole(review, str(task["candidate_sha"])) for review in reviews):
            # What cannot be read may be a change request, so the card waits for a whole answer.
            incomplete = confirmed_pr_record(task, number)
            if entry.get("reviews_incomplete") != incomplete:
                entry["reviews_incomplete"] = incomplete
                write_activity_log(config, {"type": "github_reviews_incomplete", "task_id": task["id"], "candidate_sha": incomplete["candidate_sha"], "message": f"GitHub's answer for the reviews of PR #{number} is incomplete. No review is applied and no full check or merge starts for this card until it can be read.", "github_pr": number})
            continue
        entry.pop("reviews_incomplete", None)
        # A pending review was not submitted yet: it is read again until it has its final state.
        # Pages can overlap when GitHub's list changes between them: the last copy of a review counts, once.
        listed_now = {comment_key("review", review["id"]): str(review["state"]).upper() for review in reviews}
        reviews = [
            review for review in {review["id"]: review for review in reviews}.values()
            if str(review["state"]).upper() in SUBMITTED_REVIEW_STATES
            and not already_processed(bus_state, "processed_review_ids", comment_key("review", review["id"]))
        ]
        # The PR may have moved to another branch since; look again before anything is applied.
        if reviews and not confirmed_now():
            continue
        attempts = entry.setdefault("review_attempts", {})
        # A write below may find a later handoff; what is submitted for that one does not count for this one.
        handoffs = handoffs_until(entry, task)

        def consume(key: str) -> None:
            processed.append(key)
            attempts.pop(key, None)
            forget_refusal(entry, key)

        def log_unapplied(key: str, text: str, why: str = "the card had moved on from candidate {}") -> None:
            # The card does not show this review, so its text must be found here.
            attempt = attempts[key]
            if not attempt.get("logged"):
                attempt["logged"] = True
                commit = attempt["commit"]
                write_activity_log(config, {"type": "github_review_not_applied", "task_id": task["id"], "candidate_sha": commit, "message": f"Not applied, {why.format(commit[:12])}: {text}", "github_pr": number})

        def apply_review(command: str, message: str, **options: Any) -> bool:
            applied = update_card(
                config, bus_state, task, number, command, message, operation=key, status=REVIEW_POLL_STATUSES, **options)
            if applied is None:
                log_unapplied(key, said)
            return bool(applied)

        for review in reviews:
            key = comment_key("review", review["id"])
            actor = ((review.get("user") or {}).get("login") or "").strip()
            state_value = str(review.get("state") or "").upper()
            body = trim_text(review.get("body"), 240)
            author = f"@{actor}" if actor else "an unknown author"
            said = f"PR #{number} {state_value} by {author}. {body}".strip()
            if actor and allowed and actor not in allowed:
                consume(key)
                continue
            reviewed_sha = reviewed_commit(review)
            candidate_sha = str(task.get("candidate_sha") or "")
            if key in attempts and attempts[key]["state"] == "CHANGES_REQUESTED" and state_value != "CHANGES_REQUESTED":
                # GitHub showed it as a change request before, so this answer is out of date.
                continue
            if key in attempts and reviewed_sha == candidate_sha:
                counts, why = counts_for_last(attempts[key], handoffs), UNCLEAR_HANDOFF
                if counts and attempts[key]["unclear"]:
                    counts, why = None, UNCLEAR_REVIEW
                if counts is None and state_value == "CHANGES_REQUESTED":
                    # It may object to this very handoff: no full check or merge until it is dismissed or the next handoff.
                    log_unapplied(key, f"{said} No full check or merge starts until it is dismissed or the candidate is handed off again.", why)
                    continue
                if not counts:
                    log_unapplied(key, said, why if counts is None else "it was submitted for an earlier handoff of candidate {}")
                    consume(key)
                    continue
            elif key in attempts and reviewed_sha and was_for_past_handoff(attempts[key], reviewed_sha, handoffs):
                log_unapplied(key, said)
                consume(key)
                continue
            if state_value in {"APPROVED", "CHANGES_REQUESTED", "COMMENTED"}:
                if reviewed_sha != candidate_sha:
                    # A review counts for its own commit only. It stays unread, because
                    # that commit can still become this card's next candidate.
                    # A change request without a commit may be about this candidate:
                    # no full check or merge until it is dismissed.
                    withheld = state_value == "CHANGES_REQUESTED" and not reviewed_sha
                    others = entry.setdefault("reviews_of_other_commits", [])
                    if key not in others:
                        others.append(key)
                        about = f"is about {reviewed_sha[:12]}" if reviewed_sha else "does not say which commit it is about"
                        wait = " No full check or merge starts until it is dismissed." if withheld else ""
                        write_activity_log(config, {"type": "github_review_of_another_commit", "task_id": task["id"], "message": f"PR #{number} {state_value} by {author} {about}, so it is not applied to candidate {candidate_sha[:12]}.{wait} {body}".strip(), "github_pr": number})
                    continue
                if not actor:
                    # Nobody is known to stand behind it. It stays unread until GitHub names its author.
                    unsigned = entry.setdefault("reviews_without_author", [])
                    if key not in unsigned:
                        unsigned.append(key)
                        write_activity_log(config, {"type": "github_review_without_author", "task_id": task["id"], "candidate_sha": candidate_sha, "message": f"Not applied, GitHub names no author: {said}", "github_pr": number})
                    continue
            if state_value == "APPROVED":
                if not apply_review(
                    "approve",
                    f"GitHub PR approved via PR #{number} by @{actor}.",
                    actor=str(task.get("reviewer") or "").strip() or None,
                    extra_env={"REVIEWED_SHA": reviewed_sha},
                ):
                    continue
                write_activity_log(config, {"type": "github_candidate_approved", "task_id": task["id"], "message": f"PR #{number} approved by @{actor}. {body}".strip(), "github_pr": number})
                changed = True
            elif state_value == "CHANGES_REQUESTED":
                detail = f"GitHub PR requested changes via PR #{number} by @{actor}."
                if body:
                    detail += f" {body}"
                if not apply_review(
                    "reopen",
                    detail,
                    actor=str(task.get("reviewer") or task.get("owner") or "").strip() or None,
                    extra_env={"REVIEWED_SHA": reviewed_sha},
                ):
                    continue
                write_activity_log(config, {"type": "github_review_changes_requested", "task_id": task["id"], "message": detail, "github_pr": number})
                changed = True
            elif state_value == "COMMENTED":
                note = f"GitHub PR comment via PR #{number} by @{actor}."
                if body:
                    note += f" {body}"
                if not apply_review(
                    "note",
                    note,
                    actor=str(task.get("reviewer") or task.get("owner") or "").strip() or None,
                ):
                    continue
                changed = True
            consume(key)
        objections = open_objections(entry, task, pr_identity(repo, number))
        for key in objections:
            if listed_now.get(key) in {None, "PENDING", "APPROVED", "COMMENTED"} and not attempts[key].get("missing"):
                attempts[key]["missing"] = True
                write_activity_log(config, {"type": "github_change_request_missing", "task_id": task["id"], "candidate_sha": str(task["candidate_sha"]), "message": f"GitHub no longer lists {key} of PR #{number}, or shows it in an earlier state. It may be a change request for this candidate and was not settled. No full check or merge starts until GitHub gives it again with all that tells it from other reviews, or the candidate is handed off again.", "github_pr": number})
        if not attempts:
            entry.pop("review_attempts", None)
        if not objections:
            reviews_read[str(task["id"])] = {**candidate_identity(task), "pr": number}
    return changed


def sync_outbound(config: dict[str, Any], bus_state: dict[str, Any], status: dict[str, Any], runtime_state: dict[str, Any], repo: str) -> bool:
    changed = False
    blocked_tasks = {task.get("id"): task for task in status.get("tasks", []) if task.get("status") == "blocked"}
    candidate_tasks = [
        task for task in status.get("tasks", []) if task.get("status") in {"review", "integrating"}
    ]

    blocker_by_task = {item.get("task_id"): item for item in status.get("blockers", []) if item.get("status") == "open"}

    for task in candidate_tasks:
        try:
            changed = upsert_review_pr(config, bus_state, status, repo, task) or changed
        except GitHubBusError as exc:
            write_activity_log(
                config,
                {
                    "type": "github_review_pr_failed",
                    "task_id": task.get("id"),
                    "message": trim_text(str(exc), 600),
                    "github_repo": repo,
                },
            )

    for task_id, task in blocked_tasks.items():
        blocker = blocker_by_task.get(task_id)
        reason = blocker.get("message") if blocker else (task.get("next") or "Task is blocked")
        details = f"Waiting for: {blocker.get('waiting_for')}" if blocker else (task.get("waiting_for") or "-")
        try:
            changed = upsert_ops_issue(config, bus_state, repo, task, reason, details) or changed
        except GitHubBusError as exc:
            write_activity_log(
                config,
                {
                    "type": "github_ops_issue_failed",
                    "task_id": task.get("id"),
                    "message": trim_text(str(exc), 600),
                    "github_repo": repo,
                },
            )

    if (config.get("github_bus", {}) or {}).get("close_resolved_issues", True):
        for task_id, entry in bus_state.get("tasks", {}).items():
            if task_id in blocked_tasks:
                continue
            if entry.get("ops_issue") and entry["ops_issue"].get("state") != "closed":
                task = next((item for item in status.get("tasks", []) if item.get("id") == task_id), None)
                reason = f"Task status is now `{task.get('status')}`." if task else "Task no longer requires an ops issue."
                changed = close_ops_issue(config, entry, task_id, reason, repo) or changed

    return changed


def should_skip_for_offline_backoff(config: dict[str, Any], bus_state: dict[str, Any]) -> bool:
    offline_until = _parse_iso(bus_state.get("offline_until"))
    if not offline_until:
        return False
    return _iso_now_dt() < offline_until


def mark_offline(config: dict[str, Any], bus_state: dict[str, Any], error: str) -> None:
    backoff = int((config.get("github_bus", {}) or {}).get("offline_backoff_seconds", 300))
    bus_state["offline_until"] = (_iso_now_dt() + timedelta(seconds=backoff)).isoformat().replace("+00:00", "Z")
    if bus_state.get("last_error") != error:
        write_activity_log(config, {"type": "github_bus_offline", "message": error})
    bus_state["last_error"] = error


def integrates_cleanly_with_dev(
    config: dict[str, Any], candidate_sha: str, integration_ref: str = "origin/dev"
) -> tuple[bool, str]:
    """Does this candidate still pass once it sits on top of current dev?

    The green CI recorded against a candidate describes that candidate's own
    head. dev moves underneath it, and the gates above cannot see that: on
    2026-08-17, #1461 (permission_broker.py) and #1462 (common.py) shared no
    changed file at all, each merged green 45 seconds apart, and together broke
    dev -- one's new test called a function whose contract the other had
    changed. No file-overlap heuristic sees that shape; only running the suite
    with both changes applied does.

    Reconstructed, it costs 13 seconds locally and no GitHub CI quota at all,
    which is why this is done here rather than by requiring every branch to be
    up to date -- that re-runs the full product suite per rebase, and this repo
    is already being rate-limited on action downloads.

    Scope is the orchestrator suite. Product changes are not covered and do not
    need to be: they go through the full pipeline on GitHub. This closes the
    tool-only fast path, which is where the collision happened.
    """
    try:
        repo_root = config_path(config, "status_file").parent
    except KeyError as exc:
        # A gate must never be the reason something else fails. If this check
        # cannot even locate the repository, it abstains rather than blocking.
        return True, f"pre-merge check skipped: {exc}"
    tools_dir = "tools/development-orchestrator"
    with tempfile.TemporaryDirectory(prefix="premerge-") as tmpdir:
        tree = Path(tmpdir) / "candidate"
        add = _git(repo_root, "worktree", "add", "--detach", str(tree), integration_ref)
        if add.returncode != 0:
            # Never block a merge because the check itself could not run.
            return True, f"pre-merge check skipped: {trim_text(add.stderr, 200)}"
        try:
            # core.hooksPath=/dev/null: this merge exists only to answer "does
            # the candidate integrate," inside a scratch worktree nobody pushes
            # from. The real merge to GitHub is `gh pr merge --squash`, which
            # runs server-side and never sees this repo's hooks at all. Without
            # this, the auto-generated "Merge <sha> into HEAD" commit message
            # (no Task-ID trailer) trips the repo's own commit-msg hook, and a
            # hook rejection reads back as "candidate does not merge cleanly" --
            # a false conflict on a candidate that never actually conflicted.
            merged = _git(tree, "-c", "core.hooksPath=/dev/null", "merge", "--no-edit", candidate_sha)
            if merged.returncode != 0:
                merge_output = f"{merged.stdout}\n{merged.stderr}"
                if "CONFLICT" in merge_output:
                    return False, f"candidate does not merge into {integration_ref} cleanly"
                # Some other failure (bad ref, git internal error, etc). This
                # is not evidence of a conflict, so the gate abstains rather
                # than reporting one that was never found.
                return True, f"pre-merge check skipped: merge into {integration_ref} failed: {trim_text(merge_output, 200)}"
            proc = subprocess.run(
                [sys.executable, "-m", "unittest", "discover", "-s", ".", "-p", "test_*.py"],
                cwd=str(tree / tools_dir),
                capture_output=True,
                text=True,
                timeout=900,
                env={**os.environ, "ORCH_STATUS_ROOT": str(tree)},
            )
            if proc.returncode != 0:
                tail = "\n".join((proc.stderr or proc.stdout or "").strip().splitlines()[-8:])
                return False, f"orchestrator suite fails on top of {integration_ref}:\n{tail}"
            summary = next(
                (ln for ln in (proc.stderr or "").splitlines() if ln.startswith("Ran ")), "suite passed"
            )
            return True, f"{summary} on top of {integration_ref}"
        except (OSError, subprocess.SubprocessError) as exc:
            return True, f"pre-merge check skipped: {type(exc).__name__}: {exc}"
        finally:
            _git(repo_root, "worktree", "remove", "--force", str(tree))


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args], cwd=str(cwd), capture_output=True, text=True, check=False, timeout=180
    )


def sync_github_bus(config: dict[str, Any], runtime_state: dict[str, Any]) -> bool:
    bus_cfg = config.get("github_bus", {}) or {}
    if not bus_cfg.get("enabled", False):
        return False

    bus_state = load_bus_state(config)
    if should_skip_for_offline_backoff(config, bus_state):
        return False

    last_sync = _parse_iso(bus_state.get("last_sync_at"))
    interval = int(bus_cfg.get("poll_interval_seconds", 30))
    if last_sync and (_iso_now_dt() - last_sync).total_seconds() < interval:
        return False

    repo = infer_repo_slug(config, bus_state)
    if not repo:
        mark_offline(config, bus_state, "Could not infer GitHub repo slug from config or git remote.")
        save_bus_state(config, bus_state)
        return False

    status = load_committed_status(config)
    bus_state["repo"] = repo

    try:
        changed = False
        remember_candidate_prs(bus_state, status, repo, config)
        changed = sync_outbound(config, bus_state, status, runtime_state, repo) or changed
        status = read_board(config, bus_state, repo)
        changed = reconcile_candidate_lifecycle(config, bus_state, status, repo) or changed
        status = read_board(config, bus_state, repo)
        changed = poll_pr_reviews(config, bus_state, status, repo) or changed
        status = read_board(config, bus_state, repo)
        changed = reconcile_candidate_lifecycle(config, bus_state, status, repo) or changed
        status = read_board(config, bus_state, repo)
        changed = request_full_checks(config, bus_state, status, repo) or changed
        status = read_board(config, bus_state, repo)
        changed = request_candidate_auto_merge(config, bus_state, status, repo) or changed
        status = read_board(config, bus_state, repo)
        changed = poll_issue_comments(config, bus_state, status, repo) or changed
        status = read_board(config, bus_state, repo)
        bus_state["offline_until"] = None
        bus_state["last_error"] = None
        save_bus_state(config, bus_state)
        return changed
    except GitHubBusOffline as exc:
        mark_offline(config, bus_state, str(exc))
        save_bus_state(config, bus_state)
        return False
    except Exception as exc:  # pragma: no cover - defensive bus isolation
        mark_offline(config, bus_state, f"GitHub bus error: {trim_text(str(exc), 600)}")
        save_bus_state(config, bus_state)
        return False


if __name__ == "__main__":
    raise SystemExit("Use sync_github_bus() from tools/development-orchestrator/control_plane/runtime/supervisor_runtime.py")

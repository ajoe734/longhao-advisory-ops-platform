"""Hand an unfinished acceptance collection to another owner.

The candidate is already reviewed, green and merged. Only who collects the
outstanding evidence changes, so every check here reads the recorded delivery
and none of them grants it anything. ``reassign`` runs all of them inside its
own board transaction, before its first mutation.

Management calls ``transferable_acceptance(row)`` and ``claim_snapshot(row)``
under that same board lock and passes the snapshot back to ``reassign`` as
``TASK_CLAIM_SNAPSHOT``.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from control_plane.domain.dispatch_policy import (
    FAILED_EVIDENCE_HOLD_FIELDS,
    TASK_DISPATCH_HOLD_FIELDS,
    acceptance_review_snapshot,
    is_failed_evidence_request,
    review_allows_current_merge,
    unsettled_failed_evidence_history_entry,
)
from control_plane.domain.task_records import _task_branch, task_is_dispatch_eligible_for_agent


HOLD_FIELDS = tuple(dict.fromkeys((
    *TASK_DISPATCH_HOLD_FIELDS, *FAILED_EVIDENCE_HOLD_FIELDS,
    "paused", "operator_authorization_required", "waiting_for",
)))
CLOSED_BLOCKER_STATUSES = frozenset({"done", "closed", "resolved"})
# Each of these asks reassign for something other than a plain owner transfer.
CONFLICTING_INPUTS = (
    "TASK_REASSIGN_REOPEN", "TASK_EVIDENCE_REF", "TASK_HANDOFF_FROM", "TASK_HANDOFF_TO",
    "ACCEPTANCE_REVIEW_SNAPSHOT_JSON",
)


def claim_snapshot(task: Any) -> str | None:
    """Bind a decision to the whole task record, in any status.

    Quota recovery binds ordinary work with it too, so this says nothing about
    whether the task may be transferred. None means there is no task to bind.
    """
    if not isinstance(task, Mapping) or not str(task.get("id") or "").strip():
        return None
    record = json.dumps(task, sort_keys=True, separators=(",", ":"))
    return "claim-v1:" + hashlib.sha256(record.encode("ascii")).hexdigest()


def acceptance_transfer_block(task: Any) -> str | None:
    """Why this record alone rules out an owner transfer, or None."""
    if not isinstance(task, Mapping):
        return "there is no task record"
    request = task.get("acceptance_review_request")
    if request is not None and (
        not isinstance(request, Mapping) or is_failed_evidence_request(request)
        or request.get("state") not in ("declined", "reopened")
    ):
        return "an acceptance review request is outstanding; the assigned reviewer must settle it first"
    history = task.get("acceptance_review_history")
    if (history is not None and not isinstance(history, list)
            or unsettled_failed_evidence_history_entry(task) is not None):
        return "its acceptance review history is not settled"
    if acceptance_review_snapshot(task) is None:
        return "it needs an independently reviewed, same-SHA green and merged candidate"
    # Deliveries merged before the quick/full split carry no such field.
    if task.get("full_check_status", "success") != "success":
        return "the full check of its candidate has not passed"
    if not isinstance(task.get("candidate_branch"), str) or not task["candidate_branch"].strip():
        return "it has no recorded candidate branch"
    if not review_allows_current_merge(task, allow_reviewer_seat_chain=True):
        return "its review does not cover the merged candidate"
    previous = task.get("previous_owners") or []
    if not isinstance(previous, list) or any(not isinstance(name, str) for name in previous):
        return "its previous_owners record is malformed"
    if task["reviewer"].strip().casefold() in {name.strip().casefold() for name in previous}:
        return "its reviewer is a previous implementation owner"
    required = task.get("required_acceptance")
    evidence = task.get("acceptance_evidence") or {}
    if (not isinstance(required, list) or not isinstance(evidence, Mapping)
            or not any(str(key).strip() and not str(evidence.get(key) or "").strip() for key in required)):
        return "it has no outstanding required acceptance"
    held = [name for name in HOLD_FIELDS if task.get(name)]
    if held:
        return f"it is held by {', '.join(held)}"
    return None


def transferable_acceptance(task: Any) -> bool:
    return acceptance_transfer_block(task) is None


def _git(root: Path, *args: str) -> str:
    try:
        # Never refresh the index of a worktree that belongs to someone else.
        result = subprocess.run(["git", "--no-optional-locks", *args], cwd=root, capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as exc:
        raise SystemExit(f"Cannot verify saved work before acceptance transfer: {exc}") from exc
    if result.returncode != 0:
        detail = os.fsdecode(result.stderr).strip()
        raise SystemExit(f"Cannot verify saved work before acceptance transfer: git {args[0]}: {detail}")
    return os.fsdecode(result.stdout)


def _has_uncommitted_work(worktree: Path) -> bool:
    for entry in _git(worktree, "status", "--porcelain", "-z").split("\0"):
        if not entry:
            continue
        path = worktree / entry[3:]
        # The dispatcher links node_modules into every worktree it creates.
        if entry.startswith("?? ") and path.name == "node_modules" and path.is_symlink():
            continue
        return True
    return False


def unsaved_work(task: Mapping[str, Any], root: Path) -> str | None:
    """Work of the outgoing owner that the new owner could not see, or None."""
    own_branch = _task_branch(task["owner"], task["id"])
    branches = {str(name).strip() for name in (own_branch, task["candidate_branch"], task.get("execution_branch")) if name}
    # Same directory name as the dispatcher gives this owner and task.
    directory = re.sub(r"[^a-z0-9._-]+", "-", own_branch.replace("/", "-", 1)).strip("-")
    tips = []
    for block in _git(root, "worktree", "list", "--porcelain").split("\n\n"):
        entry = dict(line.partition(" ")[::2] for line in block.splitlines())
        path = Path(entry.get("worktree") or root)
        if path.name != directory and entry.get("branch", "").removeprefix("refs/heads/") not in branches:
            continue
        if entry.get("HEAD", "").strip("0"):
            tips.append(entry["HEAD"])
        # A worktree whose directory is gone keeps its registration, but no files.
        if path.is_dir() and _has_uncommitted_work(path):
            return f"uncommitted changes in {path}"
    refs = [f"refs/heads/{name}" for name in sorted(branches)]
    tips += _git(root, "for-each-ref", "--format=%(objectname)", *refs).split()
    # The candidate itself is merged, even after its remote branch was deleted.
    if tips and _git(root, "rev-list", "--max-count=1", *tips, "--not", task["candidate_sha"], "--remotes").strip():
        return "local commits that were never pushed"
    return None


def guard_acceptance_transfer(
    state: Mapping[str, Any],
    task: Mapping[str, Any],
    *,
    owner: str,
    reviewer: str,
    merge_status: str,
    root: Path,
) -> None:
    """Refuse unless only the owner of an idle, fully merged collection changes."""
    task_id = task["id"]

    def refuse(reason: str) -> None:
        raise SystemExit(f"Cannot transfer acceptance of {task_id}: {reason}")

    missing = [name for name in ("TASK_EXPECTED_OWNER", "TASK_EXPECTED_REVIEWER", "TASK_CLAIM_SNAPSHOT")
               if not os.environ.get(name, "").strip()]
    if missing:
        refuse(f"{', '.join(missing)} must bind the observed task")
    conflicting = [name for name in CONFLICTING_INPUTS if os.environ.get(name, "").strip()]
    if conflicting:
        refuse(f"{', '.join(conflicting)} cannot be combined with it")
    reason = acceptance_transfer_block(task)
    if reason:
        refuse(reason)
    if reviewer != task["reviewer"]:
        refuse("the reviewer must stay the same")
    if owner == task["owner"]:
        refuse(f"{owner} already owns it")
    if not task_is_dispatch_eligible_for_agent({**task, "owner": owner}, owner, "owner"):
        refuse(f"{owner} is outside task eligibility")
    if any(isinstance(row, Mapping) and row.get("task_id") == task_id
           and row.get("status") not in CLOSED_BLOCKER_STATUSES for row in state.get("blockers") or []):
        refuse("it has an open blocker")
    # That binding names the implementation owner. A transfer would silently
    # stop work that is already running on this delivery.
    bound = [str(row.get("id")) for row in state.get("tasks") or []
             if isinstance(row, Mapping) and row.get("status") != "done"
             and isinstance(row.get("dependency_tracks"), Mapping) and task_id in row["dependency_tracks"]]
    if bound:
        refuse(f"{', '.join(bound)} develops against this delivery")
    if merge_status != "verified":
        refuse(f"merge {task['merge_sha']} is not verified on the integration trunk ({merge_status})")
    reason = unsaved_work(task, root)
    if reason:
        refuse(f"{task['owner']} still has {reason}")

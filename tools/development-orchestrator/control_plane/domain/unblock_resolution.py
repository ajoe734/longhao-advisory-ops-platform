"""Decide whether a completed helper still covers a parent's open blocker."""
from __future__ import annotations

import gzip
import hashlib
import json
import zlib
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from typing import Any, BinaryIO, Iterator

import common
from .dispatch_policy import (
    acceptance_review_snapshot, parse_timestamp, reopened_with_new_reviewer, review_allows_current_merge,
)


def parent_resume_blocker(
    status: dict[str, Any], parent: dict[str, Any], helper: dict[str, Any] | None,
) -> str | None:
    """None permits helper-backed resume; a reason requires fresh resolution.

    Explicit Supervisor resumes without a helper remain a separate operation.
    Task last_update is not the blocker clock: notes and reassignment change it.
    """
    if not helper or helper.get("task_class") != "unblock" or helper.get("status") != "done":
        return "helper is not a completed unblock task"
    if helper.get("helper_parent") != parent.get("id"):
        return "helper belongs to a different parent"
    disposition = str(helper.get("resolved_parent_status") or "").lower()
    if disposition and disposition not in {"todo", "backlog", "in_progress"}:
        return f"helper keeps parent {disposition}"
    # Legacy last_update is mutable even after completion (note/progress).
    # Without a resolution clock, the helper cannot prove it covers a blocker.
    completed_at = parse_timestamp(helper.get("resolved_parent_at"))
    if completed_at is None:
        return "helper has no verifiable parent resolution time"
    for blocker in status.get("blockers", []) or []:
        if not isinstance(blocker, dict) or blocker.get("task_id") != parent.get("id") or blocker.get("status") != "open":
            continue
        blocked_at = parse_timestamp(blocker.get("created_at"))
        if blocked_at is not None and (completed_at is None or blocked_at > completed_at):
            return "parent has an open blocker newer than the completed helper"
    return None


# Explicit Supervisor-only resume basis for an already reviewed, same-SHA green
# and merged task that was blocked before its acceptance phase. Distinct from
# chair_policy.CANDIDATE_CI_RECOVERED: nothing is re-reviewed or re-merged.
MERGED_RUNTIME_ACCEPTANCE_READY = "merged_runtime_acceptance_ready"


def _unique_log_fields(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("Ambiguous activity log entry")
    return fields


def _activity_lines(stream: BinaryIO, needle: bytes) -> Iterator[bytes]:
    for line in stream:
        if not line.endswith(b"\n"):
            raise ValueError("Incomplete activity log entry")
        if needle in line:
            yield line


@lru_cache(maxsize=64)
def _archived_lines(path: Path, needle: bytes, digest: bytes) -> tuple[bytes, ...]:
    """Reuse decompression only for identical archive contents and task IDs."""
    data = path.read_bytes()
    if hashlib.sha256(data).digest() != digest:
        raise ValueError("Activity archive changed during verification")
    with gzip.open(BytesIO(data), "rb") as stream:
        if not stream.peek(1):
            raise ValueError("Empty activity archive")
        return tuple(_activity_lines(stream, needle))


def _reopen_activity(task: dict[str, Any], log: Path) -> list[dict[str, Any]]:
    """Include owners before the ruling, even when their worker receipts have expired."""
    kinds = {"acceptance_review_resolved", "assign", "reassign", "start", "progress", "candidate_handoff",
             "candidate_approved", "candidate_reconciled"}
    needle = json.dumps(task["id"], ensure_ascii=False).encode("utf-8")
    event_names = tuple(f'"{kind}"'.encode() for kind in kinds)
    rows: list[dict[str, Any]] = []
    try:
        with common.hold_jsonl_lock(log):
            # glob can silently omit an unreadable directory. Only an absent
            # archive directory is normal for a log that has never rotated.
            try:
                archives = sorted(path for path in common.activity_log_archive_dir(log).iterdir()
                                  if path.match(f"{log.stem}-*{log.suffix}.gz"))
            except FileNotFoundError:
                archives = []
            for path in [*archives, log]:
                segment = []
                if path == log:
                    with path.open("rb") as stream:
                        lines = tuple(_activity_lines(stream, needle))
                else:
                    # Read every byte on every check, including under the board lock.
                    # A filename, size or timestamp cannot attest to prior owners.
                    lines = _archived_lines(path, needle, hashlib.sha256(path.read_bytes()).digest())
                for line in lines:
                    if not any(k in line for k in event_names):
                        continue
                    row = json.loads(line.decode("utf-8"), object_pairs_hook=_unique_log_fields)
                    if not isinstance(row, dict):
                        return []
                    if row.get("task_id") == task["id"] and row.get("type") in kinds:
                        segment.append(row)
                # Rotation copies a suffix. A single repeated event elsewhere
                # in the archive must never hide the owners recorded after it.
                for overlap in range(min(len(rows), len(segment)), 0, -1):
                    if rows[-overlap] == segment[0] and rows[-overlap:] == segment[:overlap]:
                        segment = segment[overlap:]
                        break
                rows.extend(segment)
    except (OSError, ValueError, TypeError, EOFError, zlib.error):
        return []
    return rows


def merged_acceptance_resume_identity(
    task: dict[str, Any], *, activity_log: Path | None = None,
) -> dict[str, Any] | None:
    """Frozen identity a blocked task must keep to re-enter its acceptance phase.

    Reuses the acceptance-review snapshot rules (independent reviewer, same-SHA
    review and successful CI, full merge SHA) as if the task had reached
    acceptance normally. None means the task has no merged-acceptance route.
    """
    if task.get("status") != "blocked":
        return None
    snapshot = acceptance_review_snapshot({**task, "status": "acceptance"})
    if snapshot is None or task.get("external_gate") or task.get("dispatch_hold_reason") or task.get("non_dispatchable"):
        return None
    events = []
    if reopened_with_new_reviewer(task):
        events = _reopen_activity(task, activity_log or common.ROOT / "ai-activity-log.jsonl")
    if not review_allows_current_merge(task, allow_reviewer_seat_chain=True, reopen_events=events):
        return None
    required = task.get("required_acceptance")
    evidence = task.get("acceptance_evidence") or {}
    if not isinstance(required, list) or not required or not isinstance(evidence, dict):
        return None
    return {
        **snapshot,
        "owner": task["owner"],
        "candidate_branch": task.get("candidate_branch"),
        "ci_sha": task["ci_sha"],
        "ci_status": task["ci_status"],
        "required_acceptance": list(required),
        "recorded_acceptance": sorted(str(key) for key in evidence),
    }

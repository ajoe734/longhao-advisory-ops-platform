"""Worker-attempt lifecycle rules shared by runtime, queue, and projections.

Workers are attempts, not durable task states. A finished attempt is always
terminal; a follow-up delay belongs to that attempt so there is only one source
of truth for both result consumption and redispatch timing.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping

# The moved readers name this for what the timestamp is rather than what format
# it is in; parse_iso_utc above is the same function under its other reading.
from common import parse_iso_utc, parse_iso_utc as parse_runtime_timestamp


ACTIVE_WORKER_STATUSES = frozenset(
    {
        "running",
        "started",
        "waiting_approval",
        "suspended_approval",
        "manual_pending",
        "retry_backoff",
        "stalled",
        "fallback",
    }
)

# A suspended approval retains its task/session binding, but its process has
# exited. Keep it active for deduplication and worktree custody without reserving
# host/lane capacity; resuming it must pass admission again.
OCCUPIED_WORKER_STATUSES = ACTIVE_WORKER_STATUSES - {"suspended_approval"}

TERMINAL_WORKER_STATUSES = frozenset(
    {
        "completed",
        "failed",
        "interrupted",
        "superseded",
        "reassigned",
        "rotated",
        "retried",
    }
)


def is_active_worker(worker: Mapping[str, Any]) -> bool:
    return str(worker.get("status") or "").strip().lower() in ACTIVE_WORKER_STATUSES


def is_terminal_worker(worker: Mapping[str, Any]) -> bool:
    return str(worker.get("status") or "").strip().lower() in TERMINAL_WORKER_STATUSES


def outcome_id(run_id: str, payload: Mapping[str, Any]) -> str:
    """Return an immutable identity for exactly one worker result payload."""
    canonical = json.dumps(dict(payload), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(f"{run_id}\0{canonical}".encode("utf-8")).hexdigest()
    return f"outcome:{run_id}:{digest}"


def consume_result(
    worker: dict[str, Any],
    payload: Mapping[str, Any],
    *,
    completed_at: str,
    redispatch_after: str | None = None,
    workers: Mapping[str, dict[str, Any]] | None = None,
) -> bool:
    """Apply a terminal result once. Returns ``False`` for an exact replay."""
    run_id = str(worker.get("run_id") or "").strip()
    if not run_id:
        return False
    identity = outcome_id(run_id, payload)
    if worker.get("consumed_result_id") == identity:
        return False
    worker["consumed_result_id"] = identity
    worker["consumed_result_at"] = completed_at
    worker["terminal_outcome"] = str(payload.get("outcome") or "").strip().lower()
    worker["terminal_summary"] = str(payload.get("summary") or "").strip()
    worker["status"] = "completed"
    worker["completed_at"] = completed_at
    worker["last_event_at"] = completed_at
    if redispatch_after:
        worker["redispatch_after"] = redispatch_after
    else:
        worker.pop("redispatch_after", None)
    if workers is not None:
        retire_superseded_redispatches(workers, completed=worker)
    return True


def _redispatch_key(worker: Mapping[str, Any]) -> tuple[str, str] | None:
    if worker.get("status", "completed") != "completed":
        return None
    task_id = str(worker.get("task_id") or "").strip()
    agent_id = str(worker.get("agent_id") or "").strip().lower()
    return (task_id, agent_id) if task_id and agent_id else None


def worker_event_time(worker: Mapping[str, Any]) -> datetime:
    """Compare actual instants: a whole-second Z suffix sorts after a decimal point."""
    return parse_iso_utc(worker.get("last_event_at")) or datetime.min.replace(tzinfo=timezone.utc)


def _completion_time(worker: Mapping[str, Any]) -> datetime:
    return parse_iso_utc(worker.get("completed_at")) or worker_event_time(worker)


def _latest_completed_attempts(
    workers: Mapping[str, Mapping[str, Any]],
    target: tuple[str, str] | None = None,
) -> dict[tuple[str, str], Mapping[str, Any]]:
    """Select before checking deadlines: a completion without a wait also supersedes a wait."""
    latest = {}
    for worker in workers.values():
        key = _redispatch_key(worker)
        if key is None or (target is not None and key != target):
            continue
        previous = latest.get(key)
        # Worker registration order survives JSON round trips. On tied timestamps
        # the later entry wins, regardless of the random suffix of its run ID.
        if previous is None or _completion_time(worker) >= _completion_time(previous):
            latest[key] = worker
    return latest


def retire_superseded_redispatches(
    workers: Mapping[str, dict[str, Any]],
    *,
    completed: Mapping[str, Any] | None = None,
) -> None:
    """Retire prior timers on first consumption, or repair all pairs on reload."""
    if completed is None:
        latest = _latest_completed_attempts(workers)
    else:
        key = _redispatch_key(completed)
        if key is None:
            return
        latest = {key: completed}
    for worker in workers.values():
        if "redispatch_after" not in worker:
            continue
        key = _redispatch_key(worker)
        if key in latest and latest[key] is not worker:
            worker.pop("redispatch_after")


def redispatch_is_deferred(
    workers: Mapping[str, Mapping[str, Any]],
    task_id: str,
    agent_id: str,
    *,
    now: datetime | str | None = None,
    current_fingerprint: Callable[[], str] | None = None,
) -> bool:
    """A real change ends the prior wait. Legacy records retain their timer."""
    target = (str(task_id or "").strip(), str(agent_id or "").strip().lower())
    current = parse_iso_utc(now) if isinstance(now, str) else now
    current = current or datetime.now(timezone.utc)
    latest = _latest_completed_attempts(workers, target).get(target)
    if latest is None or str(latest.get("terminal_outcome") or "").strip().lower() not in {"progress", "advanced"}:
        return False
    resume_at = parse_iso_utc(latest.get("redispatch_after"))
    if resume_at is None or resume_at <= current:
        return False
    prior = latest.get("progress_fingerprint")
    return not prior or current_fingerprint is None or prior == current_fingerprint()


# Reading an attempt record: when it was dispatched, when it last moved, what
# it reported, whether it can resume from an approval, and how much history to
# keep. Same subject as the rules above -- a worker attempt -- so they live
# together rather than in a fourth module about the same thing.
#
# Five siblings stayed in the runtime module rather than coming along: they
# reach for detect_worker_failure, ready_dispatch_settings and
# resolve_dispatch_target, which live in infra and usecases. Bringing them here
# would have inverted the layering this package keeps.
def worker_reported_outcome(worker: dict[str, Any]) -> dict[str, Any] | None:
    payload = None
    result_path = str(worker.get("result_path") or "").strip()
    try:
        if result_path:
            payload = json.loads(Path(result_path).read_text(encoding="utf-8"))
        elif worker.get("mode") == "antigravity" and worker.get("log_path"):
            # Native final result, same schema/consumer as the Codex result file.
            with Path(worker["log_path"]).open("rb") as handle:
                handle.seek(0, 2)
                handle.seek(max(0, handle.tell() - 1024 * 1024))
                lines = handle.read().decode("utf-8", errors="replace").splitlines()
            for line in reversed(lines):
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(event, dict) and event.get("event") == "result":
                    result = event.get("result") or {}
                    if result.get("status") != "SUCCESS":
                        return None
                    response = result.get("response")
                    payload = result.get("structured_output")
                    if payload is None:
                        payload = json.loads(response) if isinstance(response, str) else response
                    break
    except (OSError, ValueError, TypeError):
        return None
    # Enforce worker-result.schema.json even when a provider ignores its schema.
    if not isinstance(payload, dict) or set(payload) != {
        "outcome", "summary", "task_status_written", "blocker", "verification"
    }:
        return None
    if payload["outcome"] not in ("advanced", "progress", "blocked", "failed"):
        return None
    if not isinstance(payload["summary"], str) or not 1 <= len(payload["summary"]) <= 2000:
        return None
    for key in ("task_status_written", "blocker"):
        value = payload[key]
        if value is not None and (not isinstance(value, str) or (key == "blocker" and len(value) > 2000)):
            return None
    verification = payload["verification"]
    if verification is not None and (not isinstance(verification, list) or len(verification) > 20
                                    or any(not isinstance(v, str) or len(v) > 1000 for v in verification)):
        return None
    return payload


def worker_last_activity_at(worker: dict[str, Any]) -> str | None:
    """Use the newest semantic event or observed local process progress."""
    timestamps = [
        str(worker.get(key) or "").strip()
        for key in ("last_event_at", "last_process_activity_at")
    ]
    timestamps = [value for value in timestamps if value]
    return max(timestamps) if timestamps else None


def parse_worker_dispatched_at(run_id: str | None) -> datetime | None:
    """Extract the dispatch timestamp embedded in a worker run_id.

    Production run_ids are formatted as ``<provider>-<YYYYMMDDTHHMMSSZ>-<hash>``
    (see worker spawn paths). The supervisor never stored a dedicated
    ``dispatched_at`` field on worker records, so parsing the run_id is the
    least invasive way to recover the dispatch moment for cooldown checks.

    Returns ``None`` when the run_id is missing or none of its dash-separated
    components parse as the expected timestamp shape — that preserves prior
    behaviour for synthetic test fixtures whose run_ids are short slugs like
    ``run-1`` / ``old-run``.
    """
    if not run_id:
        return None
    for part in str(run_id).split("-"):
        try:
            return datetime.strptime(part, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def heartbeat_lag_seconds(previous_heartbeat: str | None, current_heartbeat: str | None) -> float | None:
    previous_dt = parse_runtime_timestamp(previous_heartbeat)
    current_dt = parse_runtime_timestamp(current_heartbeat)
    if previous_dt is None or current_dt is None:
        return None
    return max(0.0, (current_dt - previous_dt).total_seconds())


def worker_supports_approval_resume(worker: dict[str, Any]) -> bool:
    return bool(
        str(worker.get("provider") or "").startswith("claude")
        and (worker.get("session_id") or worker.get("resume_token"))
    )


def trim_worker_history(state: dict[str, Any], max_entries: int) -> None:
    """Limit history without evicting active attempts or live redispatch waits."""
    workers = state.get("workers", {})
    if len(workers) <= max_entries:
        return

    # A newer completion can cancel a wait even if its own record is about
    # to be evicted. Resolve ownership while both attempts are still present.
    retire_superseded_redispatches(workers)
    now = datetime.now(timezone.utc)
    history = []
    for run_id, worker in workers.items():
        if is_active_worker(worker):
            continue
        resume_at = parse_iso_utc(worker.get("redispatch_after"))
        if resume_at is not None and resume_at > now:
            continue
        history.append(run_id)

    excess = len(history) - max(0, max_entries)
    if excess > 0:
        # Preserve registration order for tied completions across reloads.
        history.sort(key=lambda run_id: worker_event_time(workers[run_id]))
        for run_id in history[:excess]:
            del workers[run_id]

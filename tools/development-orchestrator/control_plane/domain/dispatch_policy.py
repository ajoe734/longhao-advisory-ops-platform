from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Iterable, Mapping

from .models import TaskRecord
from .worker_lifecycle import is_terminal_worker


class DispatchReason(str, Enum):
    REVIEW_READY = "review_ready_dispatch"
    OWNED_IN_PROGRESS = "owned_in_progress_dispatch"
    OWNED_READY = "owned_ready_dispatch"
    ACCEPTANCE_READY = "acceptance_ready_dispatch"


@dataclass(frozen=True)
class DispatchDecision:
    task_id: str
    target_agent: str
    reason: DispatchReason


@dataclass(frozen=True)
class ReadyDispatchPolicy:
    """The only worker-dispatch policy for a candidate lifecycle.

    Candidate review is the last code-authoring transition. Acceptance is a
    distinct evidence-collection transition owned by the task owner: it must
    verify and record the exact merged SHA without creating a new candidate.
    Integrating remains evidence-only because a review worker has already
    produced the candidate that is waiting to be merged.
    """

    review_statuses: frozenset[str] = frozenset({"review"})
    acceptance_statuses: frozenset[str] = frozenset({"acceptance"})
    in_progress_statuses: frozenset[str] = frozenset({"in_progress"})
    owned_statuses: frozenset[str] = frozenset({"todo", "backlog"})
    dependency_done_statuses: frozenset[str] = frozenset({"done"})

    @classmethod
    def from_config(cls, config: Mapping[str, Any]) -> "ReadyDispatchPolicy":
        supervisor = config.get("supervisor") or {}
        nested = supervisor.get("ready_dispatch") or {}
        legacy = config.get("ready_dispatcher") or {}
        settings = {**legacy, **nested}

        def values(key: str, defaults: frozenset[str]) -> frozenset[str]:
            raw = settings.get(key)
            if not isinstance(raw, (list, tuple, set)):
                return defaults
            parsed = frozenset(str(value).strip().lower() for value in raw if str(value).strip())
            return parsed or defaults

        defaults = cls()
        return cls(
            review_statuses=values("review_statuses", defaults.review_statuses),
            acceptance_statuses=values("acceptance_statuses", defaults.acceptance_statuses),
            in_progress_statuses=values("in_progress_statuses", defaults.in_progress_statuses),
            owned_statuses=values("owned_statuses", defaults.owned_statuses),
            dependency_done_statuses=values("dependency_done_statuses", defaults.dependency_done_statuses),
        )

    def as_mapping(self) -> dict[str, list[str]]:
        return {
            "review_statuses": sorted(self.review_statuses),
            "acceptance_statuses": sorted(self.acceptance_statuses),
            "in_progress_statuses": sorted(self.in_progress_statuses),
            "owned_statuses": sorted(self.owned_statuses),
            "dependency_done_statuses": sorted(self.dependency_done_statuses),
        }


def _task(value: TaskRecord | Mapping[str, Any]) -> TaskRecord:
    return value if isinstance(value, TaskRecord) else TaskRecord.from_mapping(value)


def parse_timestamp(value: Any) -> datetime | None:
    try:
        result = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None
    return result.replace(tzinfo=timezone.utc) if result.tzinfo is None else result


def acceptance_review_snapshot(task: Mapping[str, Any]) -> dict[str, str] | None:
    """Only a frozen, same-SHA reviewed/green/merged source can be requested."""
    if task.get("status") != "acceptance" or task.get("mutates_canonical") is False:
        return None
    fields = ("candidate_sha", "candidate_generation", "reviewed_sha", "merge_sha", "reviewer")
    if any(not isinstance(task.get(key), str) or not task[key].strip() for key in ("id", *fields)):
        return None
    if not isinstance(task.get("owner"), str) or not task["owner"].strip() or task["owner"] == task["reviewer"]:
        return None
    if any(not re.fullmatch(r"[0-9a-f]{40}", task[key]) for key in ("candidate_sha", "merge_sha")):
        return None
    if task["reviewed_sha"] != task["candidate_sha"] or task.get("ci_sha") != task["candidate_sha"]:
        return None
    if task.get("ci_status") != "success":
        return None
    return {"task_id": task["id"], **{key: task[key] for key in fields}}


def is_failed_evidence_request(request: Any) -> bool:
    return isinstance(request, Mapping) and request.get("kind") == "failed_evidence"


AGENT_ALIASES = {
    "copilot": "Copilot",
    "copilot host": "Copilot",
    "copilot_host": "Copilot",
    "claude2": "Claude2",
    "claude 2": "Claude2",
    "gemini2": "Gemini2",
    "gemini 2": "Gemini2",
    "codex2": "Codex2",
    "codex 2": "Codex2",
    "antigravity": "Antigravity",
    "agy": "Antigravity",
    "antigravity2": "Antigravity2",
    "agy2": "Antigravity2",
}


def resolve_agent_name(name: str | None, known_agents: Iterable[str] = ()) -> str:
    """Read an agent name the same way in board commands and dispatch decisions."""
    trimmed = "" if name is None else str(name).strip()
    legacy = re.fullmatch(r"(.+?)\s+\(legacy alias\)", trimmed, re.IGNORECASE)
    if legacy:
        trimmed = legacy.group(1).strip()
    lowered = trimmed.lower()
    canonical = {agent.lower(): agent for agent in known_agents}
    return canonical.get(lowered, AGENT_ALIASES.get(lowered, trimmed))


def _failed_reviewer_is_independent_of_owners(task: Mapping[str, Any], submission: Mapping[str, Any]) -> bool:
    """Check the submitted SHA even after a head change removed it from the live task."""
    previous = task.get("previous_owners", [])
    moves = task.get("seat_fallbacks", [])
    if not isinstance(previous, list) or not isinstance(moves, list):
        return False
    owners = [submission["owner"], *previous]
    for move in moves:
        if not isinstance(move, Mapping):
            return False
        if move.get("seat") == "owner" and move.get("candidate_sha") == submission["candidate_sha"]:
            owners.append(move.get("previous"))
    reviewer = resolve_agent_name(submission["reviewer"]).casefold()
    return all(isinstance(name, str) and name.strip() and resolve_agent_name(name).casefold() != reviewer
               for name in owners)


FAILED_EVIDENCE_DISPATCH_PREFIX = "failed_evidence:"


def failed_evidence_dispatch_generation(request: Mapping[str, Any]) -> str:
    """Scope the worker generation to one assessment, leaving the handoff intact.

    All launch, resume and result-recovery paths carry the dispatch generation.
    A plain candidate generation must never match this narrower assignment.
    """
    return FAILED_EVIDENCE_DISPATCH_PREFIX + json.dumps([request["candidate_generation"], request["request_id"]])


def _same_repository_ci(links: Mapping[str, Any]) -> bool:
    pr_url, run_url = links.get("pr_url"), links.get("ci_run_url")
    if not isinstance(pr_url, str) or not isinstance(run_url, str):
        return False
    pr = re.fullmatch(r"(https://github[.]com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/pull/[1-9][0-9]*", pr_url)
    return bool(pr and re.fullmatch(
        re.escape(pr[1]) + r"/actions/runs/[1-9][0-9]*(?:/job/[1-9][0-9]*)?", run_url
    ))


def _matches_product_pin(task: Mapping[str, Any], sha: str) -> bool:
    pins = [task[k] for k in ("product_sha", "pinned_product_sha") if k in task]
    if pins:
        return all(pin == sha for pin in pins)
    # Older evidence tasks record the exact pin only in their acceptance
    # criteria. Verify the supplied SHA against an unambiguous existing pin.
    # Never take a pin from a mutable status message or the CI tool's head.
    criteria = task.get("acceptance")
    return isinstance(criteria, list) and {
        pin for item in criteria if isinstance(item, str)
        for pin in re.findall(r"(?<![0-9a-f])[0-9a-f]{40}(?![0-9a-f])", item)
    } == {sha}


FAILED_EVIDENCE_HOLD_FIELDS = (
    "human_hold", "manual_hold", "operator_hold", "operator_pause", "external_gate",
    "dispatch_hold_reason", "non_dispatchable", "human_required_roles", "approval_binding",
    "review_binding", "pending_review_decision", "review_decision_intent", "pending_approval",
    "paused", "requires_human_approval",
)
TASK_DISPATCH_HOLD_FIELDS = (
    "non_dispatchable", "dispatch_hold_reason",
    "human_hold", "manual_hold", "operator_hold", "operator_pause",
)


def review_request_snapshot(task: Mapping[str, Any], request: Any) -> dict[str, str] | None:
    """Bind an explicit failed collection request without relaxing merged acceptance.

    A tool's development_for edge and separate product pin distinguish collection
    from ordinary product CI. Never infer consent or reviewer authority from
    prose or a completed queue entry.
    """
    if not is_failed_evidence_request(request):
        return acceptance_review_snapshot(task)
    if (task.get("status") not in ("in_progress", "blocked")
            or task.get("task_class") != "implementation" or task.get("mutates_canonical") is not True
            or task.get("ci_status") != "failure" or task.get("ci_sha") != task.get("candidate_sha")
            or task.get("reviewed_sha") or task.get("merge_sha")
            or task.get("waiting_for") != (task.get("reviewer") if task.get("status") == "blocked" else None)
            or any(task.get(k) for k in FAILED_EVIDENCE_HOLD_FIELDS)):
        return None
    handoff = {k: task.get(k) for k in (
        "owner", "reviewer", "candidate_sha", "candidate_branch", "candidate_generation"
    )}
    if task.get("candidate_review_handoff") != handoff:
        return None
    snapshot = {
        **handoff, "task_id": task.get("id"), "kind": "failed_evidence",
        "product_sha": request.get("product_sha"),
        **{k: task.get(k) for k in ("ci_status", "ci_sha", "ci_run_url", "pr_url", "development_for")},
    }
    if any(not isinstance(v, str) or not v.strip() or v != v.strip() for v in snapshot.values()):
        return None
    if (not _failed_reviewer_is_independent_of_owners(task, snapshot)
            or snapshot["development_for"] == snapshot["task_id"]
            or not _same_repository_ci(snapshot)
            or any(not re.fullmatch("[0-9a-f]{40}", snapshot[k]) for k in ("candidate_sha", "product_sha"))
            or snapshot["product_sha"] == snapshot["candidate_sha"]
            or not _matches_product_pin(task, snapshot["product_sha"])):
        return None
    return snapshot


ACCEPTANCE_REVIEW_HANDOVER_FIELDS = (
    "original_reviewer",
    "handed_over_to",
    "handed_over_at",
    "handed_over_by",
    "handover_id",
)


def _candidate_reviewer_moves(
    task: Mapping[str, Any], since: datetime | None = None
) -> list[Mapping[str, Any]] | None:
    """The recorded changes of the reviewer seat of this candidate, or None if malformed.

    Records are only ever appended and stay when a new candidate comes. Those of
    earlier ones stand in front, by Supervisor and in order, and are older than the first
    change for this one and than ``since``.
    """
    records = task.get("seat_fallbacks")
    if records is None:
        return []
    if not isinstance(records, list) or any(
        not isinstance(row, Mapping) or row.get("seat") not in ("owner", "waiting_for", "reviewer")
        for row in records
    ):
        return None
    moves, last = [row for row in records if row["seat"] == "reviewer"], None
    while moves and moves[0].get("candidate_sha") != task.get("candidate_sha"):
        move = moves.pop(0)
        at = _parse_aware_timestamp(move.get("at"))
        if at is None or move.get("by") != "Supervisor" or (last is not None and at < last) or (since is not None and at > since):
            return None
        last = at
    first = _parse_aware_timestamp(moves[0].get("at")) if moves else None
    return None if moves and last is not None and (first is None or first < last) else moves


def _reviewer_seat_intervals(
    task: Mapping[str, Any], *, since: datetime | None = None, require_chain: bool = False
) -> list[tuple[str, datetime | None, datetime | None]] | None:
    """Chronological ``(holder, start, end)`` intervals for this candidate's reviewer seat."""
    holder, current = _candidate_review_authority(task), task.get("reviewer")
    moves = _candidate_reviewer_moves(task, since)
    if holder is None or moves is None:
        return None
    if not moves:
        if require_chain or holder != current:
            return None
        return [(holder, None, None)]
    if not _verified_reviewer_seat_chain({**task, "seat_fallbacks": moves}, holder, current):
        return None
    intervals: list[tuple[str, datetime | None, datetime | None]] = []
    start: datetime | None = None
    for move in (*moves, None):
        end = _parse_aware_timestamp(move["at"]) if move is not None else None
        intervals.append((holder, start, end))
        holder, start = (move["current"] if move is not None else None), end
    return intervals


def verified_acceptance_review_handover(
    task: Mapping[str, Any],
    request: Mapping[str, Any],
    requested_at: datetime,
    *,
    until: datetime | None = None,
) -> bool:
    """Verify a Supervisor-recorded reviewer handover against the candidate seat chain."""
    if is_failed_evidence_request(request):
        return False
    if any(not _is_trimmed_non_empty(request.get(key)) for key in ACCEPTANCE_REVIEW_HANDOVER_FIELDS):
        return False
    if request["handed_over_by"] != "Supervisor" or request["handed_over_to"] != request.get("reviewer"):
        return False
    handed_over_at = _parse_aware_timestamp(request["handed_over_at"])
    if handed_over_at is None or handed_over_at < requested_at:
        return False
    if until is not None and until < handed_over_at:
        return False
    intervals = _reviewer_seat_intervals(task, since=requested_at, require_chain=True)
    if intervals is None:
        return False
    original_reviewer = request["original_reviewer"]
    had_at_request = any(
        holder == original_reviewer
        and (start is None or start <= requested_at)
        and (end is None or requested_at <= end)
        for holder, start, end in intervals
    )
    if not had_at_request:
        return False
    handed_over_to = request["handed_over_to"]
    return any(
        holder == handed_over_to
        and start == handed_over_at
        and ((until is None and end is None) or (until is not None and (end is None or until <= end)))
        for holder, start, end in intervals[1:]
    )


def pending_acceptance_review(task: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """Fail closed on incomplete, foreign or drifted request metadata."""
    request = task.get("acceptance_review_request")
    if not isinstance(request, Mapping) or request.get("state") != "pending":
        return None
    snapshot = review_request_snapshot(task, request)
    if snapshot is None or any(request.get(key) != value for key, value in snapshot.items()):
        return None
    if any(not isinstance(request.get(key), str) or not request[key].strip()
           for key in ("request_id", "requested_at", "reason", "evidence_ref")):
        return None
    requested_at = _parse_aware_timestamp(request.get("requested_at"))
    if requested_at is None:
        return None
    has_handover = any(key in request for key in ACCEPTANCE_REVIEW_HANDOVER_FIELDS)
    if has_handover:
        if is_failed_evidence_request(request):
            return None
        if not verified_acceptance_review_handover(task, request, requested_at, until=None):
            return None
        allowed_requesters = {task["owner"], task["reviewer"], request["original_reviewer"], "Supervisor"}
    else:
        allowed_requesters = {task["owner"], task["reviewer"], "Supervisor"}
    if not isinstance(request.get("requested_by"), str) or request["requested_by"] not in allowed_requesters:
        return None
    return request


def declined_failed_evidence_snapshot(
    task: Mapping[str, Any],
    *,
    allowed_statuses: tuple[str, ...] = ("in_progress",),
) -> dict[str, str] | None:
    """Bind an explicit Supervisor engineering continuation to a declined ruling."""
    if task.get("status") not in allowed_statuses:
        return None
    request = task.get("acceptance_review_request")
    if not is_failed_evidence_request(request) or request.get("state") != "declined":
        return None
    snapshot = review_request_snapshot(task, request)
    if snapshot is None or any(request.get(key) != value for key, value in snapshot.items()):
        return None
    if any(
        not isinstance(request.get(key), str) or not request[key].strip() or request[key] != request[key].strip()
        for key in ("request_id", "requested_at", "resolved_at", "resolved_by")
    ):
        return None
    if any(
        not isinstance(request.get(key), str) or not request[key].strip()
        for key in ("reason", "evidence_ref", "resolution")
    ):
        return None
    requested_by = request.get("requested_by")
    if not isinstance(requested_by, str) or requested_by not in {snapshot["owner"], snapshot["reviewer"], "Supervisor"}:
        return None
    if request["resolved_by"] != snapshot["reviewer"]:
        return None
    requested_at = _parse_aware_timestamp(request["requested_at"])
    resolved_at = _parse_aware_timestamp(request["resolved_at"])
    if requested_at is None or resolved_at is None or resolved_at < requested_at:
        return None
    return {
        **snapshot,
        "request_id": request["request_id"],
        "state": "declined",
        "resolved_by": request["resolved_by"],
        "resolved_at": request["resolved_at"],
    }


FAILED_EVIDENCE_CI_STATUSES = frozenset({"queued", "running", "success", "failure", "merge_conflict", "closed"})
FAILED_EVIDENCE_SYSTEM_BLOCK_SOURCES = frozenset({"worker_result_recovery", "reviewer_worker"})


def _is_trimmed_non_empty(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip()) and value == value.strip()


def invalidated_failed_evidence_snapshot(
    task: Mapping[str, Any],
    *,
    allowed_statuses: tuple[str, ...] = ("in_progress",),
) -> dict[str, Any] | None:
    """Bind an explicit Supervisor continuation to an invalidated failed_evidence route."""
    if task.get("status") not in allowed_statuses:
        return None
    if (
        task.get("task_class") != "implementation"
        or task.get("mutates_canonical") is not True
        or task.get("reviewed_sha")
        or task.get("merge_sha")
        or task.get("waiting_for") != (task.get("reviewer") if task.get("status") == "blocked" else None)
        or any(task.get(k) for k in FAILED_EVIDENCE_HOLD_FIELDS)
    ):
        return None
    request = task.get("acceptance_review_request")
    if not is_failed_evidence_request(request) or request.get("state") != "invalidated":
        return None
    previous_state = request.get("previous_state")
    invalidated_reason = request.get("invalidated_reason")
    obs_seq = request.get("observation_seq")
    if previous_state not in ("declined", "pending"):
        return None
    if invalidated_reason not in ("ci_observation_changed", "candidate_head_changed"):
        return None
    if not isinstance(obs_seq, int) or isinstance(obs_seq, bool) or obs_seq < 1:
        return None
    required_trimmed = (
        "task_id", "owner", "reviewer", "candidate_sha", "candidate_branch",
        "candidate_generation", "product_sha", "development_for",
        "ci_status", "ci_sha", "ci_run_url", "pr_url",
        "request_id", "requested_at", "invalidated_at", "invalidated_by",
    )
    if any(not _is_trimmed_non_empty(request.get(key)) for key in required_trimmed):
        return None
    if any(not isinstance(request.get(key), str) or not request[key].strip() for key in ("reason", "evidence_ref")):
        return None
    if (
        request["task_id"] != task.get("id")
        or request["owner"] != task.get("owner")
        or request["reviewer"] != task.get("reviewer")
        or request["candidate_generation"] != task.get("candidate_generation")
        or request["development_for"] != task.get("development_for")
        or request["development_for"] == request["task_id"]
        or request["ci_status"] != "failure"
        or request["ci_sha"] != request["candidate_sha"]
        or request["invalidated_by"] != "Supervisor"
        or not _same_repository_ci(request)
        or any(not re.fullmatch("[0-9a-f]{40}", request[k]) for k in ("candidate_sha", "product_sha"))
        or request["product_sha"] == request["candidate_sha"]
        or not _matches_product_pin(task, request["product_sha"])
    ):
        return None
    requested_by = request.get("requested_by")
    if not isinstance(requested_by, str) or requested_by not in {
        request["owner"], request["reviewer"], "Supervisor"
    }:
        return None
    if not _failed_reviewer_is_independent_of_owners(task, request):
        return None
    requested_at = _parse_aware_timestamp(request["requested_at"])
    invalidated_at = _parse_aware_timestamp(request["invalidated_at"])
    if requested_at is None or invalidated_at is None or invalidated_at < requested_at:
        return None
    snapshot: dict[str, Any] = {
        "task_id": request["task_id"],
        "kind": "failed_evidence",
        "state": "invalidated",
        "previous_state": previous_state,
        "request_id": request["request_id"],
        "owner": request["owner"],
        "reviewer": request["reviewer"],
        "candidate_sha": request["candidate_sha"],
        "candidate_branch": request["candidate_branch"],
        "candidate_generation": request["candidate_generation"],
        "product_sha": request["product_sha"],
        "development_for": request["development_for"],
        "ci_status": request["ci_status"],
        "ci_sha": request["ci_sha"],
        "ci_run_url": request["ci_run_url"],
        "pr_url": request["pr_url"],
        "invalidated_reason": invalidated_reason,
        "invalidated_at": request["invalidated_at"],
        "invalidated_by": request["invalidated_by"],
        "observation_seq": obs_seq,
    }
    if previous_state == "declined":
        if (
            not _is_trimmed_non_empty(request.get("resolved_by"))
            or request["resolved_by"] != request["reviewer"]
            or not isinstance(request.get("resolution"), str)
            or not request["resolution"].strip()
        ):
            return None
        resolved_at = _parse_aware_timestamp(request.get("resolved_at"))
        if resolved_at is None or resolved_at < requested_at or resolved_at > invalidated_at:
            return None
        snapshot["resolved_by"] = request["resolved_by"]
        snapshot["resolved_at"] = request["resolved_at"]

    if invalidated_reason == "ci_observation_changed":
        if (
            task.get("candidate_sha") != request["candidate_sha"]
            or task.get("candidate_branch") != request["candidate_branch"]
            or task.get("ci_sha") != request["candidate_sha"]
        ):
            return None
        obs_ci_status = task.get("ci_status")
        obs_ci_sha = task.get("ci_sha")
        obs_ci_run_url = task.get("ci_run_url")
        obs_pr_url = task.get("pr_url")
        if obs_ci_status not in FAILED_EVIDENCE_CI_STATUSES or request.get("observed_ci_status") != obs_ci_status:
            return None
        if request.get("observed_ci_sha") != obs_ci_sha:
            return None
        if obs_ci_run_url is not None and not _is_trimmed_non_empty(obs_ci_run_url):
            return None
        if request.get("observed_ci_run_url") != obs_ci_run_url:
            return None
        if obs_pr_url is not None and not _is_trimmed_non_empty(obs_pr_url):
            return None
        if request.get("observed_pr_url") != obs_pr_url:
            return None
        handoff = {
            k: task.get(k)
            for k in ("owner", "reviewer", "candidate_sha", "candidate_branch", "candidate_generation")
        }
        live_handoff = task.get("candidate_review_handoff")
        if live_handoff is not None and live_handoff != handoff:
            return None
        live_handoff_current = live_handoff == handoff
        if obs_ci_status in {"closed", "merge_conflict"} and live_handoff_current:
            return None
        if task.get("status") != "blocked" and obs_ci_status in {"queued", "running", "success"} and live_handoff_current:
            return None
        if request.get("observed_handoff_current") is not live_handoff_current:
            return None
        snapshot.update({
            "observed_ci_status": obs_ci_status,
            "observed_ci_sha": obs_ci_sha,
            "observed_ci_run_url": obs_ci_run_url,
            "observed_pr_url": obs_pr_url,
            "observed_handoff_current": live_handoff_current,
        })
    else:
        for key in (
            "candidate_sha", "candidate_branch", "candidate_review_handoff",
            "ci_status", "ci_sha", "ci_run_url", "pr_url",
        ):
            if task.get(key) is not None:
                return None
        obs_head_sha = request.get("observed_head_sha")
        if not _is_trimmed_non_empty(obs_head_sha) or obs_head_sha == request["candidate_sha"]:
            return None
        snapshot["observed_head_sha"] = obs_head_sha
    if any(key in request for key in ("system_block_source", "system_block_run_id")):
        block_source = request.get("system_block_source")
        block_run_id = request.get("system_block_run_id")
        if (
            task.get("status") != "blocked"
            or block_source not in FAILED_EVIDENCE_SYSTEM_BLOCK_SOURCES
            or not _is_trimmed_non_empty(block_run_id)
        ):
            return None
        receipts = task.get("worker_outcomes")
        receipt = receipts.get(block_run_id) if isinstance(receipts, Mapping) else None
        if (
            not isinstance(receipt, Mapping)
            or receipt.get("command") != "system-block"
            or receipt.get("outcome") != "blocked"
            or receipt.get("role") != "reviewer"
            or receipt.get("agent") != request["reviewer"]
            or receipt.get("candidate_sha") != request["candidate_sha"]
            or receipt.get("candidate_generation") != request["candidate_generation"]
        ):
            return None
        snapshot["system_block_source"] = block_source
        snapshot["system_block_run_id"] = block_run_id
    return snapshot


def failed_evidence_continuation_snapshot(
    task: Mapping[str, Any],
    *,
    allowed_statuses: tuple[str, ...] = ("in_progress",),
) -> dict[str, Any] | None:
    """Resolve the current declined or invalidated failed_evidence continuation snapshot."""
    if (task.get("operator_authorization_required") or task.get("human_gate")
            or str(task.get("gate_status") or "").strip().lower().startswith("pending")):
        return None
    request = task.get("acceptance_review_request")
    if not is_failed_evidence_request(request):
        return None
    req_state = request.get("state")
    if req_state == "declined":
        return declined_failed_evidence_snapshot(task, allowed_statuses=allowed_statuses)
    if req_state == "invalidated":
        return invalidated_failed_evidence_snapshot(task, allowed_statuses=allowed_statuses)
    return None


# The snapshot identifies the ruling. Keep the underlying delivery as well,
# including the presence of optional fields. Status can change on resume and
# the owner's progress adds worker receipts, so neither belongs here.
FAILED_EVIDENCE_DELIVERY_FIELDS = frozenset({
    "acceptance_review_request", "acceptance_review_history", "candidate_review_handoff",
    "candidate_sha", "candidate_branch", "candidate_generation", "candidate_lifecycle_version",
    "reviewed_sha", "review_file", "merge_sha", "pr_url", "ci_status", "ci_sha", "ci_run_url",
    "quick_check_status", "full_check_status", "full_check_run_url", "previous_owners", "seat_fallbacks",
    "acceptance", "required_acceptance", "acceptance_evidence", "evidence_refs",
    "development_for", "product_sha", "pinned_product_sha",
})


def failed_evidence_submission(task: Mapping[str, Any]) -> dict[str, Any]:
    """Recheck authorship on the submitted range even if CI has since cleared the live handoff."""
    request = task["acceptance_review_request"]
    handoff = {key: request[key] for key in (
        "owner", "reviewer", "candidate_sha", "candidate_branch", "candidate_generation",
    )}
    return {**task, **handoff, "candidate_review_handoff": handoff}


def engineering_continuation(
    task: Mapping[str, Any], snapshot: Mapping[str, Any], *, via: str, at: str, reason: str,
) -> dict[str, str]:
    """Identify the ruling without copying the delivery into the routing record."""
    facts = {key: task[key] for key in FAILED_EVIDENCE_DELIVERY_FIELDS if key in task}
    encoded = json.dumps([snapshot, facts, via, at, reason], sort_keys=True, separators=(",", ":"))
    return {
        **{key: snapshot[key] for key in (
            "task_id", "owner", "reviewer", "request_id", "candidate_sha", "candidate_generation",
        )},
        "by": "Supervisor", "via": via, "at": at, "reason": reason,
        "ruling_digest": hashlib.sha256(encoded.encode("ascii")).hexdigest(),
    }


def current_engineering_continuation(task: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """Recheck the original decision, including the observation that authorized a blocked resume."""
    record = task.get("engineering_continuation")
    if (not isinstance(record, Mapping) or record.get("by") != "Supervisor"
            or _parse_aware_timestamp(record.get("at")) is None
            or not isinstance(record.get("reason"), str) or not record["reason"].strip()
            or task.get("status") != "in_progress" or task.get("waiting_for") is not None
            or not isinstance(task.get("acceptance_review_history", []), list)):
        return None
    if record.get("via") == "resume-blocked":
        # The resume has resolved the reviewer wait. The request and any
        # system-block receipt still describe the original blocked decision.
        source = {**task, "status": "blocked", "waiting_for": task.get("reviewer")}
        snapshot = failed_evidence_continuation_snapshot(source, allowed_statuses=("blocked",))
    elif record.get("via") == "reassign":
        snapshot = failed_evidence_continuation_snapshot(task)
    else:
        return None
    if snapshot is None:
        return None
    expected = engineering_continuation(
        task, snapshot, via=record["via"], at=record["at"], reason=record["reason"],
    )
    return record if record == expected else None


def unsettled_failed_evidence_history_entry(task: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """Return the latest unsettled failed_evidence history entry bound to the current generation."""
    history = task.get("acceptance_review_history")
    if not isinstance(history, list) or not history:
        return None
    generation = task.get("candidate_generation")
    if not _is_trimmed_non_empty(generation):
        return None
    for entry in reversed(history):
        if not isinstance(entry, Mapping):
            continue
        if is_failed_evidence_request(entry) and entry.get("candidate_generation") == generation:
            if entry.get("settled_at"):
                return None
            if entry.get("state") in ("declined", "pending"):
                return entry
            return None
    return None


def _candidate_review_authority(task: Mapping[str, Any]) -> str | None:
    """Resolve the independent reviewer bound to the current candidate."""
    owner, reviewer = task.get("owner"), task.get("reviewer")
    if (
        not isinstance(owner, str) or not owner.strip()
        or not isinstance(reviewer, str) or not reviewer.strip()
        or owner.strip().casefold() == reviewer.strip().casefold()
    ):
        return None
    if "candidate_review_handoff" not in task:
        return reviewer
    handoff = task["candidate_review_handoff"]
    if not isinstance(handoff, Mapping):
        return None
    if any(
        not isinstance(handoff.get(k), str) or not handoff[k].strip()
        for k in ("owner", "reviewer", "candidate_sha", "candidate_generation", "candidate_branch")
    ):
        return None
    if handoff["owner"].strip().casefold() == handoff["reviewer"].strip().casefold():
        return None
    if any(
        not isinstance(task.get(k), str) or not task[k].strip() or handoff[k] != task[k]
        for k in ("candidate_sha", "candidate_generation", "candidate_branch")
    ):
        return None
    return handoff["reviewer"]


def _parse_aware_timestamp(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        return None
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return result if result.tzinfo is not None else None


def _verified_reviewer_seat_chain(
    task: Mapping[str, Any],
    from_reviewer: str,
    to_reviewer: str,
    *,
    after: datetime | None = None,
) -> bool:
    """Require an unbroken Supervisor-recorded reviewer chain for the current candidate."""
    records = task.get("seat_fallbacks")
    candidate_sha = task.get("candidate_sha")
    if (
        not isinstance(records, list) or not records
        or not isinstance(candidate_sha, str) or not re.fullmatch(r"[0-9a-f]{40}", candidate_sha)
    ):
        return False
    expected = from_reviewer
    last_at: datetime | None = None
    reviewer_hops = 0
    for entry in records:
        if not isinstance(entry, Mapping):
            return False
        seat = entry.get("seat")
        if not isinstance(seat, str) or not seat.strip() or seat != seat.strip():
            return False
        if seat in {"owner", "waiting_for"}:
            continue
        if seat != "reviewer":
            return False
        if entry.get("by") != "Supervisor" or entry.get("candidate_sha") != candidate_sha:
            return False
        prev_agent, curr_agent = entry.get("previous"), entry.get("current")
        if (
            not isinstance(prev_agent, str) or not prev_agent.strip() or prev_agent != prev_agent.strip()
            or not isinstance(curr_agent, str) or not curr_agent.strip() or curr_agent != curr_agent.strip()
            or prev_agent != expected or curr_agent == prev_agent
        ):
            return False
        if "cause" in entry and (not isinstance(entry["cause"], str) or not entry["cause"].strip()):
            return False
        recorded_at = _parse_aware_timestamp(entry.get("at"))
        if recorded_at is None:
            return False
        if after is not None and recorded_at <= after:
            return False
        if last_at is not None and recorded_at < last_at:
            return False
        expected = curr_agent
        last_at = recorded_at
        reviewer_hops += 1
    return reviewer_hops > 0 and expected == to_reviewer


def reopened_with_new_reviewer(task: Mapping[str, Any]) -> bool:
    """A new submission after a ruling, distinct from moving the current review seat."""
    request = task.get("acceptance_review_request")
    handoff = task.get("candidate_review_handoff")
    return (isinstance(request, Mapping) and request.get("state") == "reopened"
            and not is_failed_evidence_request(request) and isinstance(handoff, Mapping)
            and request.get("reviewer") != handoff.get("reviewer"))


def _replacement_reviewer_independent(
    task: Mapping[str, Any], request: Mapping[str, Any], owners: list[Any],
) -> bool:
    """Include owner seats and worker receipts from earlier generations, with board aliases."""
    reviewer = resolve_agent_name(task["reviewer"]).casefold()
    previous = task.get("previous_owners", [])
    moves = task.get("seat_fallbacks", [])
    if (reviewer == "supervisor" or resolve_agent_name(request["reviewer"]).casefold() in ("supervisor", reviewer)
            or not isinstance(previous, list) or not isinstance(moves, list)):
        return False
    owners = [task["owner"], task["candidate_review_handoff"]["owner"], *previous, *owners]
    for move in moves:
        if not isinstance(move, Mapping):
            return False
        if move.get("seat") == "owner":
            owners.extend((move.get("previous"), move.get("current")))
    for receipt in task["worker_outcomes"].values():
        if not isinstance(receipt, Mapping):
            return False
        if (str(receipt.get("role") or "").strip().casefold() == "owner"
                or receipt.get("command") == "handoff"):
            owners.append(receipt.get("agent"))
    return all(_is_trimmed_non_empty(name) and resolve_agent_name(name).casefold() != reviewer for name in owners)


def _verified_replacement_review(
    task: Mapping[str, Any], request: Mapping[str, Any], events: Iterable[Mapping[str, Any]],
) -> bool:
    """Corroborate the frozen ruling and the new generation with the board's audit trail."""
    reviewer = task["reviewer"]
    handoff = task["candidate_review_handoff"]
    resolved = _parse_aware_timestamp(request.get("resolved_at"))
    requested = _parse_aware_timestamp(request.get("requested_at"))
    approval_id = current_approval_id(task)
    if (task.get("status") != "blocked" or not approval_id or not _same_repository_ci(task)
            or acceptance_review_snapshot({**task, "status": "acceptance"}) is None
            or task.get("full_check_status") != "success" or handoff.get("reviewer") != reviewer
            or requested is None or resolved is None or requested > resolved
            or not all(_is_trimmed_non_empty(request.get(k)) for k in
                       ("reviewer", "requested_by", "request_id", "candidate_generation"))
            or not _is_trimmed_non_empty(task["candidate_generation"])):
        return False
    approval = task["worker_outcomes"][approval_id]
    approved = _parse_aware_timestamp(approval.get("at"))
    findings = (request.get("reason"), request.get("evidence_ref"), request["resolution"], approval.get("summary"))
    if approved is None or approved <= resolved or not all(isinstance(v, str) and v.strip() for v in findings):
        return False

    # Reassignment during implementation has no candidate-bound seat_fallbacks.
    # Read the structured reassign event, never an assign message or task.next.
    ruled = submitted = reviewed = merged = False
    assigned_at = None
    owners = []
    for event in events:
        if event.get("task_id") != task["id"]:
            continue
        kind, actor = event.get("type"), event.get("agent")
        at = _parse_aware_timestamp(event.get("ts"))
        if at is None:
            return False
        if kind == "acceptance_review_resolved":
            if at == resolved and actor == request["reviewer"] and event.get("request") == request:
                ruled = True
            continue
        if kind == "assign":
            # command_assign records the owner only in this generated message.
            # It can disqualify a former owner, never prove a reviewer change.
            assignment = re.fullmatch(rf"Assigned {re.escape(task['id'])} to (.+?) with reviewer .+",
                                      str(event.get("message") or ""))
            if not assignment:
                return False
            owners.append(assignment[1])
            continue
        if kind == "reassign":
            owners.append(event.get("owner"))
            if "previous_owner" in event:
                owners.append(event["previous_owner"])
            if ruled and at <= approved:
                if at <= resolved or actor != "Supervisor":
                    return False
                assigned_at = at if (event.get("reviewer") == reviewer
                                     and event.get("owner") == handoff["owner"]) else None
                submitted = reviewed = False
            continue
        if kind in {"candidate_handoff", "start", "progress"}:
            owners.append(actor)
        if event.get("candidate_sha") != task["candidate_sha"]:
            continue
        if kind == "candidate_handoff":
            submitted = (assigned_at is not None and assigned_at <= at <= approved and actor == handoff["owner"])
            reviewed = False
        elif kind == "candidate_approved" and at == approved:
            reviewed = submitted and actor == reviewer and event.get("message") == approval["summary"]
        elif kind == "candidate_reconciled" and event.get("merge_sha") == task["merge_sha"]:
            merged = reviewed and at >= approved and actor == "Supervisor" and event.get("ci_status") == "success"

    return merged and _replacement_reviewer_independent(task, request, owners)


def review_allows_current_merge(
    task: Mapping[str, Any], *, allow_reviewer_seat_chain: bool = False,
    reopen_events: Iterable[Mapping[str, Any]] = (),
) -> bool:
    """A reopened source stays rejected; only a later independent merge clears it.

    Shared by development receipts and merged-acceptance resume. Callers still
    verify the current candidate's review, CI and merge themselves. Only a
    blocked acceptance resume supplies the audit trail for a new reviewer.
    When ``allow_reviewer_seat_chain`` is enabled, a
    current reviewer that differs from the handoff reviewer must additionally be
    linked by an unbroken Supervisor-recorded reviewer chain for this candidate.
    """
    reviewer = _candidate_review_authority(task)
    if reviewer is None:
        return False
    request = task.get("acceptance_review_request")
    reopened_at: datetime | None = None
    if request is not None:
        if not isinstance(request, Mapping):
            return False
        if request.get("state") != "declined":
            reopened_at = parse_timestamp(request.get("resolved_at"))
            if not (
                request.get("state") == "reopened"
                and request.get("task_id") == task.get("id")
                and request.get("reviewer") == request.get("resolved_by")
                and reopened_at is not None
                and all(isinstance(request.get(k), str) and request[k].strip()
                        for k in ("request_id", "resolution", "candidate_generation"))
                and all(isinstance(request.get(k), str) and re.fullmatch("[0-9a-f]{40}", request[k])
                        for k in ("candidate_sha", "merge_sha"))
                and request["candidate_sha"] == request.get("reviewed_sha")
                and all(request[k] != task.get(k) for k in ("candidate_sha", "candidate_generation", "merge_sha"))
            ):
                return False
            if request.get("reviewer") != reviewer:
                return (allow_reviewer_seat_chain and reopened_with_new_reviewer(task)
                        and _verified_replacement_review(task, request, reopen_events))
    if reviewer != task.get("reviewer"):
        if not allow_reviewer_seat_chain:
            return False
        return _verified_reviewer_seat_chain(
            task, from_reviewer=reviewer, to_reviewer=task["reviewer"], after=reopened_at
        )
    return True


def task_index(tasks: list[Mapping[str, Any]] | tuple[Mapping[str, Any], ...]) -> dict[str, TaskRecord]:
    """Create the shared read model used by dispatch and summary projections."""
    records = (_task(task) for task in tasks)
    return {record.id: record for record in records if record.id}


def current_approval_id(task: Mapping[str, Any]) -> str | None:
    """Find the receipt proving review of this exact handoff generation."""
    receipts = task.get("worker_outcomes")
    if (not isinstance(receipts, Mapping) or not task.get("candidate_generation")
            or not task.get("candidate_sha") or task.get("reviewed_sha") != task["candidate_sha"]):
        return None
    for run, receipt in reversed(list(receipts.items())):
        if (isinstance(receipt, Mapping) and receipt.get("role") == "reviewer"
                and receipt.get("agent") == task.get("reviewer") and receipt.get("outcome") == "advanced"
                and receipt.get("command") == "approve" and receipt.get("candidate_sha") == task["candidate_sha"]
                and receipt.get("candidate_generation") == task["candidate_generation"]):
            return run
    return None


def development_receipt(task: Mapping[str, Any]) -> dict[str, str] | None:
    """Freeze the reviewed integration, without awarding any acceptance credit."""
    snapshot = acceptance_review_snapshot(task)
    if not snapshot or task.get("task_class") != "implementation":
        return None
    if any(task.get(k) for k in ("external_gate", "dispatch_hold_reason", "non_dispatchable",
                                  "manual_hold", "operator_hold", "pending_review_decision")):
        return None
    if task["owner"].strip().casefold() == task["reviewer"].strip().casefold():
        return None
    if not review_allows_current_merge(task):
        return None
    handoff = {k: task.get(k) for k in ("owner", "reviewer", "candidate_sha",
                                        "candidate_generation", "candidate_branch")}
    if (not isinstance(handoff["candidate_branch"], str) or not handoff["candidate_branch"].strip()
            or task.get("candidate_review_handoff") != handoff):
        return None
    evidence = task.get("acceptance_evidence")
    if not isinstance(evidence, Mapping) or evidence.get("operational_acceptance_sha") != task["merge_sha"]:
        return None
    if current_approval_id(task) is None:
        return None
    links = {k: task.get(k) for k in ("pr_url", "ci_run_url")}
    if not _same_repository_ci(links):
        return None
    return {**snapshot, **handoff, **links}


def _edge_ready(
    record: TaskRecord, index: Mapping[str, TaskRecord | Mapping[str, Any]], dep: str, completed: set[str]
) -> bool:
    upstream = index.get(dep)
    contracts = record.raw.get("dependency_tracks", {})
    if not isinstance(contracts, Mapping):
        return False
    if dep not in contracts:
        # Native archived/done convention applies to legacy edges.
        return _dependency_status(index, dep) in (None, *completed)
    if upstream is None:
        return False
    source = _task(upstream)
    if source.id != dep:
        return False
    if source.status == "done":
        return True
    spec = contracts[dep]
    if not (isinstance(spec, Mapping) and spec.get("track") == "development"
            and record.status in {"backlog", "todo", "in_progress", "review", "integrating"}
            and record.raw.get("task_class") == "implementation" and record.raw.get("required_acceptance")
            and record.raw.get("mutates_canonical") is not False and source.status == "acceptance"
            and not any(record.raw.get(k) for k in ("external_gate", "manual_hold", "operator_hold",
                                                    "dispatch_hold_reason", "non_dispatchable", "human_required_roles"))):
        return False
    actual = development_receipt(source.raw)
    return bool(actual) and spec.get("receipt") == actual


def dependencies_satisfied(
    task: TaskRecord | Mapping[str, Any],
    tasks_by_id: Mapping[str, TaskRecord | Mapping[str, Any]],
    done_statuses: set[str] | frozenset[str],
) -> bool:
    record = _task(task)
    tracks = record.raw.get("dependency_tracks", {})
    if not isinstance(tracks, Mapping) or (tracks and not set(tracks).issubset(record.depends_on)):
        return False
    if not record.depends_on:
        return True
    completed = {str(value).strip().lower() for value in done_statuses}
    # Look up only the dependencies this task names. Converting the whole map
    # first cost a TaskRecord per task in the board on every call, and the
    # dispatcher asks once per (task, agent) pair: 125 tasks x 7 lanes x 125
    # conversions was 110k object constructions per tick, for a board where
    # every task was already done. That was 21% of a core, continuously.
    return all(
        _edge_ready(record, tasks_by_id, dependency_id, completed)
        for dependency_id in record.depends_on
    )


def _dependency_status(
    tasks_by_id: Mapping[str, TaskRecord | Mapping[str, Any]],
    dependency_id: str,
) -> str | None:
    """Status of one dependency, or None when it is no longer on the board."""
    entry = tasks_by_id.get(dependency_id)
    if entry is None:
        return None
    return _task(entry).status


def dependency_signature(
    task: TaskRecord | Mapping[str, Any],
    tasks_by_id: Mapping[str, TaskRecord | Mapping[str, Any]],
) -> str:
    record = _task(task)
    if not isinstance(record.raw.get("dependency_tracks", {}), Mapping):
        return "invalid-dependency-tracks"
    if record.raw.get("dependency_tracks"):
        return json.dumps([(dep, _dependency_status(tasks_by_id, dep),
                            _edge_ready(record, tasks_by_id, dep, {"done"}),
                            record.raw["dependency_tracks"].get(dep))
                           for dep in record.depends_on], sort_keys=True)
    # Same shape as dependencies_satisfied: resolve the named dependencies
    # rather than converting the entire board to find a handful of them.
    return "|".join(
        f"{dependency_id}:{_dependency_status(tasks_by_id, dependency_id) or 'archived'}"
        for dependency_id in record.depends_on
    )


def resolve_dispatch_target(
    task: TaskRecord | Mapping[str, Any],
    tasks_by_id: Mapping[str, TaskRecord | Mapping[str, Any]],
    policy: ReadyDispatchPolicy,
) -> DispatchDecision | None:
    record = _task(task)
    if any(record.raw.get(k) for k in TASK_DISPATCH_HOLD_FIELDS):
        return None
    history = record.raw.get("acceptance_review_history")
    if history is not None and not isinstance(history, list):
        return None
    request = record.raw.get("acceptance_review_request")
    if "engineering_continuation" in record.raw:
        continuation = current_engineering_continuation(record.raw)
        if (continuation is None or record.status not in policy.in_progress_statuses
                or not dependencies_satisfied(record, tasks_by_id, policy.dependency_done_statuses)):
            return None
        return DispatchDecision(record.id, continuation["owner"], DispatchReason.OWNED_IN_PROGRESS)
    if record.status == "acceptance" or is_failed_evidence_request(request):
        if isinstance(request, Mapping) and request.get("state") == "pending":
            if (pending_acceptance_review(record.raw) is None
                    or record.raw.get("external_gate")
                    or not dependencies_satisfied(record, tasks_by_id, policy.dependency_done_statuses)):
                return None
            return DispatchDecision(record.id, record.reviewer, DispatchReason.REVIEW_READY)
        if is_failed_evidence_request(request):
            # A completed assessment does not re-arm the author on every poll.
            return None
        if request is not None and (not isinstance(request, Mapping)
                                    or request.get("state") not in ("declined", "reopened")):
            return None
    if record.status in policy.review_statuses and record.reviewer:
        if record.raw.get("dependency_tracks") and not dependencies_satisfied(
            record, tasks_by_id, policy.dependency_done_statuses
        ):
            return None
        return DispatchDecision(record.id, record.reviewer, DispatchReason.REVIEW_READY)
    if not dependencies_satisfied(record, tasks_by_id, policy.dependency_done_statuses):
        return None
    if record.status in policy.acceptance_statuses and record.owner:
        if record.raw.get("external_gate"):
            return None
        return DispatchDecision(record.id, record.owner, DispatchReason.ACCEPTANCE_READY)
    if record.status in policy.in_progress_statuses or record.status in policy.owned_statuses:
        if unsettled_failed_evidence_history_entry(record.raw) is not None:
            return None
    if record.status in policy.in_progress_statuses and record.owner:
        return DispatchDecision(record.id, record.owner, DispatchReason.OWNED_IN_PROGRESS)
    if record.status in policy.owned_statuses and record.owner:
        return DispatchDecision(record.id, record.owner, DispatchReason.OWNED_READY)
    return None


def claims_write_scopes(task: Any) -> bool:
    """Whether the card a delivery brings says what may be written."""
    return isinstance(task, Mapping) and bool(task.get("write_scopes") or task.get("write_scope_version"))


class CardNotNamed(ValueError):
    """A lease, or an event, that does not say in so many words whose card it is for."""


def _named_section(record: Mapping[str, Any], key: str) -> Mapping[str, Any]:
    section = record.get(key)
    if section is not None and not isinstance(section, Mapping):
        raise CardNotNamed(f"its {key} is not a record")
    return section or {}


def cards_named_in(request: Mapping[str, Any]) -> list[str]:
    """Every card a request, or a queued event, names."""
    metadata = _named_section(request, "metadata")
    named = [
        request.get("task_id"), metadata.get("dispatch_task_id"),
        _named_section(metadata, "task").get("id"), _named_section(request, "task").get("id"),
    ]
    for name in named:
        if name is not None and not isinstance(name, str):
            raise CardNotNamed(f"its identifier {name!r} must be text")
    return list(dict.fromkeys(name.strip() for name in named if name and name.strip()))


def cards_of_lease(lease: Mapping[str, Any]) -> list[str]:
    """Every card a lease names, in the order in which the places it can be in count.

    The state file, the dispatcher and the commands of a run all ask this one, so
    that a lease is for the same card to each of them.
    """
    return cards_named_in({"task_id": lease.get("task_id")}) + [
        card for card in cards_named_in(_named_section(lease, "request_snapshot"))
        if card != str(lease.get("task_id") or "").strip()
    ]


def card_of_lease(lease: Mapping[str, Any]) -> str:
    """The card a lease is for; empty for one that is about none, or does not say."""
    try:
        return next(iter(cards_of_lease(lease)), "")
    except CardNotNamed:
        return ""


def names_its_scopes(task: Mapping[str, Any]) -> bool:
    """Whether this version of a card says where its run may write; without that it could be anywhere."""
    scopes = task.get("write_scopes")
    return isinstance(scopes, list) and bool(scopes) and all(isinstance(scope, str) and scope.strip() for scope in scopes)


# A watcher wakes a seat for a card as well, and what comes of that is one of the dispatches.
_DISPATCH_REASONS = frozenset({
    *(reason.value for reason in DispatchReason), "handoff_pending", "assignee_changed", "reviewer_changed", "github_retry",
})
_WRITE_AUTHORITY = ("write_scopes", "write_scope_version", "mutates_canonical")


def _was_made_for_a_card(request: Mapping[str, Any]) -> bool:
    """Whether this is a dispatch, or a wake-up that turns into one: it says why, for which role or on which branch."""
    metadata = request.get("metadata") or {}
    reason = str(request.get("reason") or "")
    return (
        any(metadata.get(key) for key in ("dispatch_role", "dispatch_task_id", "task_branch"))
        or reason in _DISPATCH_REASONS or reason.startswith("status:")
    )


def task_given_to(request: Any, *, launched: bool = False) -> Mapping[str, Any] | None:
    """The card as a request, or a queued event, brought it.

    It can bring it twice. If the two do not agree, nobody can tell which one the
    run goes by, so it may write what either of them grants, and neither of the
    versions is the one it was given. One that does not say where it ends could
    grant any path, whatever the other one says; that stands in the scopes as
    None, which no check takes for a path. One that is no record any more was
    brought as well, and says nothing, also if it is the only one. Every dispatch
    of a card brings it, so one that has no place for it has lost that too; None
    is for a request that was not made for a card.

    A run that was ``launched`` works by the one in the metadata: a delivery hands
    over no other, and whoever lands the work takes its scopes from there. If the
    card only stands beside that, the run was never told where it ends.
    """
    request = request if isinstance(request, Mapping) else {}
    versions = [
        # Every request has metadata, so if that was lost nobody can tell what stood in it.
        source["task"] if isinstance(source, Mapping) else None for source in (request.get("metadata", {}), request)
        if not isinstance(source, Mapping) or "task" in source
    ]
    if not versions:
        return {} if _was_made_for_a_card(request) else None
    metadata = request.get("metadata", {})
    if launched and isinstance(metadata, Mapping) and "task" not in metadata:
        versions.append(None)
    brought = [version if isinstance(version, Mapping) else {} for version in versions]
    if len(brought) < 2 or all(brought[0].get(key) == brought[1].get(key) for key in _WRITE_AUTHORITY):
        return brought[0]
    first, second = brought
    given = {**second, **first}
    grants = [card for card in brought if card.get("write_scopes") or card.get("mutates_canonical") is not False]
    if grants:
        scopes: list[Any] = []
        for card in grants:
            scopes += [scope for scope in card["write_scopes"] if scope not in scopes] if names_its_scopes(card) else [None]
        given["write_scopes"] = scopes
    if first.get("write_scope_version") != second.get("write_scope_version"):
        given["write_scope_version"] = [first.get("write_scope_version"), second.get("write_scope_version")]
    if first.get("mutates_canonical") != second.get("mutates_canonical"):
        given["mutates_canonical"] = True
    return given


def task_given_to_run(lease: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """The card as the request of this lease brought it; None for a lease about no card.

    One whose request is not on file at all has lost it, like one that has an
    empty one there: the card on the board says what the next run may write.
    """
    request = lease.get("request_snapshot")
    given = task_given_to(request, launched=True) if isinstance(request, Mapping) else {}
    if isinstance(request, Mapping) and lands_on_a_branch(lease):
        # The relay actually lands with metadata.task, including for reports
        # and reviews. Never let the merged card supply a missing boundary.
        metadata = request.get("metadata")
        actual = metadata.get("task") if isinstance(metadata, Mapping) else None
        top = request.get("task", actual)
        if (not isinstance(actual, Mapping) or not names_its_scopes(actual)
                or not isinstance(top, Mapping)
                or any(top.get(key) != actual.get(key) for key in ("write_scopes", "write_scope_version"))):
            return {**(given or {}), "write_scopes": [None]}
    return {} if given is None and card_of_lease(lease) else given


def lease_fault(lease: Any, *, history: bool) -> str | None:
    """Why a lease cannot be acted on, because it does not say whose it is; None for one that can.

    One that names several cards says too much, not too little: it stands in the
    way of each of them, and the run may work on none.
    Work that is about no card is all right as long as its request says so: it
    looks after the board, or was made without a card and without a role on one.
    ``history`` is for one that is over and has nothing left to settle: an older
    release left some behind that never had a card, and none of them can write.
    """
    if not isinstance(lease, Mapping):
        return "is not a record"
    try:
        cards = cards_of_lease(lease)
    except CardNotNamed as exc:
        return f"does not say whose it is: {exc}"
    if cards or history:
        return None
    request = _named_section(lease, "request_snapshot")
    metadata = _named_section(request, "metadata")
    if not claims_write_scopes(task_given_to(request)) and (
        in_control_mode(metadata, lease.get("role"))
        or "task_id" in request and not metadata.get("dispatch_role")
        and request.get("reason") not in {reason.value for reason in DispatchReason}
    ):
        return None
    return "does not say whose it is"


def branch_continued_by_owner(task: Any) -> str | None:
    """The branch the owner of this card was told to work on, or None for the one named after the seat.

    That is the one on record. Without one, whoever takes over the acceptance of
    a merged delivery goes on where it was made. A reviewer goes by the locked
    candidate and never by this. The value is as the card has it; whether Git and
    a shell take it as a name is for the caller to check.
    """
    task = task if isinstance(task, Mapping) else {}
    branch = task.get("execution_branch")
    if branch is not None and str(branch).strip():
        return branch.strip() if isinstance(branch, str) else None
    if any(task.get(key) in (None, "", "not_applicable") for key in ("owner_transfer_id", "merge_sha", "candidate_branch")):
        return None
    branch = task["candidate_branch"]
    return branch.strip() or None if isinstance(branch, str) else None


def in_control_mode(metadata: Any, role: Any = None) -> bool:
    """A chair, planning or coordination run.

    It looks after the board and writes nothing, as long as it was given no
    card's scopes. With those it holds them like any other run, whatever its mode.
    """
    metadata = metadata if isinstance(metadata, Mapping) else {}
    return (
        role == "chair"
        or metadata.get("control_role") == "chair"
        or str(metadata.get("mode") or "").strip().lower() in {"planning", "coordination"}
    )


def lands_on_a_branch(lease: Mapping[str, Any]) -> bool:
    """Whether this run is a relay, or may be one, that lands on a branch what others made.

    A relay does that whatever its role and its card say of writing: it checks
    the paths against the scopes it was given, and takes every path without any.
    An older release also sent one for a report, a review or the acceptance of a
    merged delivery. What the launch reported says whether it was one. If it does
    not say so, only Claude's CLI can have been, and only with a branch to land on.
    """
    snapshot = lease.get("request_snapshot") if isinstance(lease.get("request_snapshot"), Mapping) else {}
    metadata = snapshot.get("metadata") if isinstance(snapshot.get("metadata"), Mapping) else {}
    reported = lease.get("metadata") if isinstance(lease.get("metadata"), Mapping) else {}
    if reported.get("execution") in {"cloud_relay", "local"}:
        return reported["execution"] == "cloud_relay"
    return (
        bool(str(metadata.get("task_branch") or "").strip())
        and (lease.get("mode") or lease.get("adapter") or "claude_cli") == "claude_cli"
        and str(metadata.get("mode") or "").strip().lower() not in {"planning", "coordination"}
    )


DEVELOPMENT_REASONS = frozenset({DispatchReason.OWNED_READY.value, DispatchReason.OWNED_IN_PROGRESS.value})


def lease_is_read_only(lease: Mapping[str, Any]) -> bool:
    """Whether the run of this lease was given nothing it may write, and lands nothing either."""
    if lands_on_a_branch(lease):
        return False
    snapshot = lease.get("request_snapshot") if isinstance(lease.get("request_snapshot"), Mapping) else {}
    metadata = snapshot.get("metadata") if isinstance(snapshot.get("metadata"), Mapping) else {}
    task = task_given_to(snapshot, launched=True) or {}
    return (
        in_control_mode(metadata, lease.get("role")) and not claims_write_scopes(task)
        or str(metadata.get("dispatch_role") or "").strip().lower() == "reviewer"
        or metadata.get("dispatch_access") == "evidence_only"
        or snapshot.get("reason") == DispatchReason.REVIEW_READY.value
        or task.get("mutates_canonical") is False
    )


def is_unscoped_planning_owner(reason: Any, metadata: Mapping[str, Any]) -> bool:
    task = metadata.get("task") if isinstance(metadata.get("task"), Mapping) else {}
    return (
        reason in DEVELOPMENT_REASONS
        and in_control_mode(metadata)
        and metadata.get("dispatch_access") != "evidence_only"
        and task.get("mutates_canonical") is not False
    )


def lease_occupies_card(lease: Mapping[str, Any]) -> bool:
    """Whether no other attempt may work on this one's card at the same time.

    That is every writer, and an owner on a planning card without scopes, who
    writes nothing another card holds but does the card's work all the same.
    """
    snapshot = lease.get("request_snapshot") if isinstance(lease.get("request_snapshot"), Mapping) else {}
    metadata = snapshot.get("metadata") if isinstance(snapshot.get("metadata"), Mapping) else {}
    return not lease_is_read_only(lease) or is_unscoped_planning_owner(snapshot.get("reason"), metadata)


def misnamed_card(
    task_id: Any, task: Any, handoff: Any = None, bound_task_id: Any = None, *, required: bool = False,
) -> str | None:
    """Why a delivery does not say whose card it carries, or None.

    The checks, the lease and the workspace all go by the card a delivery names.
    One that brings a card, or scopes, under no name or under another one would
    get past them, so whatever it brings has to agree with that name.
    ``required`` is for a delivery that is about a card even if it brings none.
    """
    if task and not isinstance(task, Mapping):
        return "its card is not a record"
    brought = [
        source.get(key) for source, key in ((task, "id"), (handoff, "task_id")) if isinstance(source, Mapping)
    ] + [bound_task_id]
    names = [name for name in brought if name not in (None, "")]
    if not isinstance(task_id, str) or not task_id.strip():
        return "it names no card" if required or task or names else None
    others = [name for name in names if name != task_id]
    return f"it names {task_id} and brings {others[0]!r}" if others else None


def ready_dispatch_signature(
    task: TaskRecord | Mapping[str, Any],
    reason: DispatchReason | str,
    tasks_by_id: Mapping[str, TaskRecord | Mapping[str, Any]],
) -> str:
    record = _task(task)
    payload = {
        "candidate_sha": record.raw.get("candidate_sha"),
        "dependency_signature": dependency_signature(record, tasks_by_id),
        "last_update": record.last_update,
        "mutates_canonical": record.raw.get("mutates_canonical") is not False,
        "owner": record.owner or None,
        "reason": str(reason.value if isinstance(reason, DispatchReason) else reason),
        "reviewer": record.reviewer or None,
        "status": record.status,
        "task_class": record.raw.get("task_class"),
        "task_id": record.id,
        "write_scope_version": record.raw.get("write_scope_version"),
        "write_scopes": (
            list(record.raw["write_scopes"])
            if isinstance(record.raw.get("write_scopes"), list)
            else record.raw.get("write_scopes")
        ),
    }
    if record.raw.get("candidate_generation") is not None:
        payload["candidate_generation"] = record.raw.get("candidate_generation")
    if "engineering_continuation" in record.raw:
        payload["engineering_continuation"] = record.raw["engineering_continuation"]
    if "acceptance_review_request" in record.raw:
        payload.update({key: record.raw.get(key) for key in (
            "acceptance_review_request", "candidate_generation", "reviewed_sha", "merge_sha"
        )})
        if is_failed_evidence_request(record.raw["acceptance_review_request"]):
            payload.pop("last_update")  # notes and repeated observations are not new work
    return json.dumps(payload, ensure_ascii=True, sort_keys=True)


def material_task_fingerprint(
    task: TaskRecord | Mapping[str, Any],
    tasks_by_id: Mapping[str, TaskRecord | Mapping[str, Any]],
) -> str:
    """Digest of what a dispatch is about, minus progress bookkeeping.

    ready_dispatch_signature includes last_update, so every write re-arms a
    dispatch. This leaves out last_update, next and worker_outcomes, the
    fields an owner rewrites on every status report, so two progress attempts
    that end with the same fingerprint changed nothing a later attempt could
    act on: same status, candidate, ownership, gates, dependency states,
    CI/merge/acceptance evidence and parent resolution.
    """
    record = _task(task)
    raw = record.raw
    evidence = raw.get("acceptance_evidence")
    payload = {
        "acceptance_evidence": evidence if isinstance(evidence, Mapping) else None,
        "required_acceptance": raw.get("required_acceptance"),
        "write_scope_version": raw.get("write_scope_version"),
        "write_scopes": raw.get("write_scopes"),
        "dispatch_hold_reason": raw.get("dispatch_hold_reason"),
        "non_dispatchable": raw.get("non_dispatchable"),
        "candidate_generation": raw.get("candidate_generation"),
        "candidate_sha": raw.get("candidate_sha"),
        "ci_sha": raw.get("ci_sha"),
        "ci_status": raw.get("ci_status"),
        "dependency_signature": dependency_signature(record, tasks_by_id),
        "external_gate": bool(raw.get("external_gate")),
        "merge_sha": raw.get("merge_sha"),
        "owner": record.owner or None,
        "resolved_parent_next": raw.get("resolved_parent_next"),
        "resolved_parent_status": raw.get("resolved_parent_status"),
        "resolved_parent_waiting_for": raw.get("resolved_parent_waiting_for"),
        "reviewed_sha": raw.get("reviewed_sha"),
        "reviewer": record.reviewer or None,
        "status": record.status,
        "task_id": record.id,
        "waiting_for": raw.get("waiting_for"),
    }
    if "engineering_continuation" in raw:
        payload["engineering_continuation"] = raw["engineering_continuation"]
    if "acceptance_review_request" in raw:
        payload["acceptance_review_request"] = raw["acceptance_review_request"]
        if is_failed_evidence_request(raw["acceptance_review_request"]):
            payload.update({k: raw.get(k) for k in ("candidate_review_handoff", "ci_run_url", "pr_url")})
    if "acceptance_review_history" in raw:
        payload["acceptance_review_history"] = raw["acceptance_review_history"]
    for hold_key in ("human_hold", "manual_hold", "operator_hold", "operator_pause"):
        if raw.get(hold_key):
            payload[hold_key] = raw.get(hold_key)
    encoded = json.dumps(payload, ensure_ascii=True, sort_keys=True, default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()[:16]


def build_dispatch_event(
    task: TaskRecord | Mapping[str, Any],
    decision: DispatchDecision,
    tasks_by_id: Mapping[str, TaskRecord | Mapping[str, Any]],
    *,
    source: str | None = None,
) -> dict[str, Any]:
    record = _task(task)
    signature = ready_dispatch_signature(record, decision.reason, tasks_by_id)
    task_payload: dict[str, Any] = {"id": record.id, "artifacts": list(record.artifacts), "next": record.next}
    for key in (
        "task_class",
        "auto_generated",
        "helper_parent",
        "helper_kind",
        "mutates_canonical",
        "candidate_generation",
        "task_spec_ref",
        "write_scopes",
        "write_scope_version",
        "required_acceptance",
        "eligible_agents",
        "auto_created_by",
        "execution_branch",
        "owner_transfer_id",
        "engineering_continuation",
        "candidate_sha",
        "candidate_branch",
        "reviewed_sha",
        "merge_sha",
        "acceptance_review_request",
    ):
        if key in record.raw:
            value = record.raw.get(key)
            if key == "write_scopes" and isinstance(value, list):
                task_payload[key] = list(value)
            else:
                task_payload[key] = value
    event = {
        "key": f"dispatcher:{decision.target_agent}:{record.id}:{decision.reason.value}:{signature}",
        "task_id": record.id,
        "target_agent": decision.target_agent,
        "reason": decision.reason.value,
        "task": task_payload,
    }
    if source is not None:
        event["event_id"] = f"evt-{record.id.lower()}-{decision.reason.value}"
        event["metadata"] = {"source": source, "mode": "execution"}
    return event


def dispatch_preview(
    task: TaskRecord | Mapping[str, Any],
    tasks_by_id: Mapping[str, TaskRecord | Mapping[str, Any]],
    policy: ReadyDispatchPolicy,
    *,
    source: str,
) -> dict[str, Any] | None:
    decision = resolve_dispatch_target(task, tasks_by_id, policy)
    if decision is None:
        return None
    return {
        "decision": {"task_id": decision.task_id, "target_agent": decision.target_agent, "reason": decision.reason.value},
        "queue_event": build_dispatch_event(task, decision, tasks_by_id, source=source),
    }

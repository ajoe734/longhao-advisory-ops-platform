"""Hand an unfinished acceptance collection to another owner.

The candidate is already reviewed, green and merged. Only who collects the
outstanding evidence changes, so every check here reads the recorded delivery
and none of them grants it anything. ``reassign`` runs all of them inside its
own board transaction, before its first mutation. What others can change without
the board lock is checked once more under their locks, right before the save.

Management calls ``transferable_acceptance(row)`` and ``claim_snapshot(row)``
under that same board lock and passes the snapshot back to ``reassign`` as
``TASK_CLAIM_SNAPSHOT``.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import os
import re
import subprocess
import zlib
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from common import activity_log_archive_dir, normalize_agent_id
from control_plane.domain.dispatch_policy import (
    ACCEPTANCE_REVIEW_HANDOVER_FIELDS,
    FAILED_EVIDENCE_HOLD_FIELDS,
    TASK_DISPATCH_HOLD_FIELDS,
    CardNotNamed,
    _candidate_review_authority,
    _candidate_reviewer_moves,
    _parse_aware_timestamp,
    _reviewer_seat_intervals,
    _verified_reviewer_seat_chain,
    acceptance_review_snapshot,
    branch_continued_by_owner,
    card_of_lease,
    cards_of_lease,
    current_approval_id,
    is_failed_evidence_request,
    lease_is_read_only,
    pending_acceptance_review,
    review_allows_current_merge,
    unsettled_failed_evidence_history_entry,
    verified_acceptance_review_handover,
)
from control_plane.domain.task_records import task_is_dispatch_eligible_for_agent
from control_plane.domain.worker_lifecycle import is_active_worker, is_terminal_worker
from control_plane.infra.approval_repo import ApprovalRepository
from control_plane.infra.review_source import _source_independent
from control_plane.infra.runtime_repo import (
    delivery_is_unsettled,
    delivery_receipt,
    end_is_unknown,
    has_forgotten_runs,
    names_of_run,
    read_state_document,
    refuse_incomplete_state,
    run_was_dropped,
    runtime_state_lock,
    worker_delivery_unverified,
    worker_pid_alive_or_unknown,
    worker_workspace_paths,
)
from control_plane.infra.task_board_repo import parse_single_object
from control_plane.usecases.write_scope_transfer import (
    _atomic_write_sidecar,
    _audit_log_path,
    _current_places_of_worktrees,
    _directory_meets_scope,
    _explicit_task_branches,
    _hold_log_lock,
    _is_json_object,
    _is_provisioned_node_modules_link,
    _jsonl_text,
    _landing_in_scope,
    _lease_is_for_coordination,
    _resolve_runtime_guard_paths,
    _task_branch_matches,
    _task_worktree_name_re,
    is_registered_worktree,
    registered_place,
)


HOLD_FIELDS = tuple(dict.fromkeys((
    *TASK_DISPATCH_HOLD_FIELDS, *FAILED_EVIDENCE_HOLD_FIELDS,
    "paused", "operator_authorization_required", "requires_human_approval", "waiting_for",
    "human_gate", "credential_gate", "credentials_gate", "production_gate", "deployment_gate", "external_data_gate",
)))
MERGE_EVIDENCE = ("dev_deploy_sha", "operational_acceptance_sha")
CLOSED_BLOCKER_STATUSES = frozenset({"done", "closed", "resolved"})
# Each of these asks reassign for something other than a plain owner transfer.
CONFLICTING_INPUTS = (
    "TASK_REASSIGN_REOPEN", "TASK_EVIDENCE_REF", "TASK_HANDOFF_FROM", "TASK_HANDOFF_TO",
    "ACCEPTANCE_REVIEW_SNAPSHOT_JSON",
)


# The board's own reading of an agent name. Records of earlier work keep the alias they were written with.
Canonical = Callable[[str], str]


def claim_snapshot(task: Any) -> str | None:
    """Bind a decision to the whole task record, in any status.

    Quota recovery binds ordinary work with it too, so this says nothing about
    whether the task may be transferred. None means there is no task to bind.
    """
    if not isinstance(task, Mapping) or not str(task.get("id") or "").strip():
        return None
    record = json.dumps(task, sort_keys=True, separators=(",", ":"))
    return "claim-v1:" + hashlib.sha256(record.encode("ascii")).hexdigest()


def collection_was_transferred(task: Mapping[str, Any]) -> bool:
    """Somebody else than its author collects the evidence of this merged delivery."""
    return bool(task.get("merge_sha") and task.get("owner_transfer_id"))


def delivery_is_merged(task: Mapping[str, Any]) -> bool:
    """Development of this delivery is over until its reviewer reopens it. A blocker
    keeps the recorded merge, so blocking a collection does not reopen it."""
    return task.get("status") in ("acceptance", "done") or collection_was_transferred(task) or (
        task.get("status") == "blocked" and bool(task.get("merge_sha")))


def approvals_of_candidate(task: Mapping[str, Any]) -> set[str]:
    """The runs that approved this candidate: of the reviewer it was submitted to, and of the one in that seat now."""
    found = (current_approval_id({**task, "reviewer": reviewer})
             for reviewer in (_candidate_review_authority(task), task.get("reviewer")) if reviewer)
    return {run for run in found if run}


def _agents(names: Iterable[Any], canonical: Canonical) -> set[str]:
    """Who these names stand for, whatever alias or case each of them was recorded in."""
    return {canonical(name).casefold() for name in names if isinstance(name, str) and name.strip()}


def _reviewers_on_record(task: Mapping[str, Any], canonical: Canonical) -> set[str]:
    """Whose approval, and whose decision of an acceptance review, cover the candidate, whoever has the seat now."""
    candidate_sha = task.get("candidate_sha")
    candidate_generation = task.get("candidate_generation")

    def matches_candidate(record: Mapping[str, Any]) -> bool:
        return (
            (candidate_generation is not None and record.get("candidate_generation") == candidate_generation)
            or (bool(candidate_sha) and record.get("candidate_sha") == candidate_sha)
        )

    names: list[Any] = [_candidate_review_authority(task)]
    request = task.get("acceptance_review_request")
    if isinstance(request, Mapping) and matches_candidate(request):
        names.append(request.get("resolved_by"))
    history = task.get("acceptance_review_history")
    if isinstance(history, list):
        for entry in history:
            if isinstance(entry, Mapping) and matches_candidate(entry):
                names.append(entry.get("resolved_by"))
    moves = task.get("seat_fallbacks")
    if isinstance(moves, list) and candidate_sha:
        for move in moves:
            if (isinstance(move, Mapping) and move.get("seat") == "reviewer"
                    and move.get("candidate_sha") == candidate_sha):
                names.append(move.get("previous"))
                names.append(move.get("current"))
    outcomes = task.get("worker_outcomes")
    if isinstance(outcomes, Mapping):
        for receipt in outcomes.values():
            if not isinstance(receipt, Mapping) or not matches_candidate(receipt):
                continue
            if (receipt.get("command") in ("approve", "decline-acceptance-review")
                    or (receipt.get("role") == "reviewer" and receipt.get("outcome") == "advanced")):
                names.append(receipt.get("agent"))
    return _agents(names, canonical)


def reviewed_by(task: Mapping[str, Any], agent: str, canonical: Canonical) -> bool:
    return bool(_agents([agent], canonical) & _reviewers_on_record(task, canonical))


_OWNER_ONLY_RECEIPT_COMMANDS = frozenset({"progress", "handoff", "blocker"})


def _is_owner_worker_receipt(receipt: Any) -> bool:
    """Whether a worker_outcomes receipt proves the agent worked in the owner seat."""
    if not isinstance(receipt, Mapping):
        return False
    role = str(receipt.get("role") or "").strip().lower()
    if role == "owner":
        return True
    if role:
        return False
    return str(receipt.get("command") or "").strip().lower() in _OWNER_ONLY_RECEIPT_COMMANDS


def _owner_receipt_agents(task: Mapping[str, Any]) -> list[str]:
    """Agents recorded as having worked in the owner seat in worker_outcomes."""
    outcomes = task.get("worker_outcomes")
    if not isinstance(outcomes, Mapping):
        return []
    agents: list[str] = []
    for receipt in outcomes.values():
        if _is_owner_worker_receipt(receipt):
            agent = receipt.get("agent")
            if isinstance(agent, str) and agent.strip():
                agents.append(agent)
    return agents


def former_owners(task: Mapping[str, Any], canonical: Canonical) -> set[str]:
    """Who worked on this delivery before its present owner, by every record of it, and who submitted it."""
    handoff, moves = task.get("candidate_review_handoff"), task.get("seat_fallbacks")
    names = [*(task.get("previous_owners") or []), handoff.get("owner") if isinstance(handoff, Mapping) else None]
    names += [move.get("previous") for move in (moves if isinstance(moves, list) else []) if isinstance(move, Mapping)
              and move.get("seat") == "owner" and move.get("candidate_sha") == task.get("candidate_sha")]
    names += _owner_receipt_agents(task)
    return _agents(names, canonical)


def worked_on_it(task: Mapping[str, Any], agent: str, canonical: Canonical) -> bool:
    """This agent had the delivery, before its present owner or as that one, and cannot review it."""
    return bool(_agents([agent], canonical) & (former_owners(task, canonical) | _agents([task.get("owner")], canonical)))


def evidence_of_another_commit(merge_sha: str, evidence: Mapping[str, Any]) -> str | None:
    """The deployment or operational evidence that does not name the merged commit, or None."""
    return next((key for key in MERGE_EVIDENCE
                 if key in evidence and str(evidence[key] or "").strip() != merge_sha), None)


def _reviewer_moves(task: Mapping[str, Any], since: datetime | None = None) -> list[Mapping[str, Any]] | None:
    """The recorded changes of the reviewer seat of this candidate, or None if the record does not say."""
    return _candidate_reviewer_moves(task, since)


def _review_covers_merge(task: Mapping[str, Any]) -> bool:
    """The rule for the current merge, on the seat changes of this candidate alone."""
    moves = _reviewer_moves(task) if task.get("reviewer") != _candidate_review_authority(task) else []
    return moves is not None and review_allows_current_merge(
        {**task, "seat_fallbacks": moves}, allow_reviewer_seat_chain=True)


def _was_reviewer(task: Mapping[str, Any], agent: str, since: datetime, until: datetime) -> bool:
    """This agent had the reviewer seat of the candidate all that time, by the recorded seat changes.

    The seat may have moved on since. That takes nothing away from a decision made in it.
    A reviewer who is back in the seat was not in it all the time, so any recorded change
    has to be part of a complete chain.
    """
    intervals = _reviewer_seat_intervals(task, since=since)
    if intervals is None:
        return False
    return any(
        holder == agent and (start is None or start <= since) and (end is None or until <= end)
        for holder, start, end in intervals
    )


def _is_settled_review(task: Mapping[str, Any], request: Mapping[str, Any]) -> bool:
    """A state name alone proves nothing. Require the recorded decision of the reviewer of that time."""
    if request.get("state") not in ("declined", "reopened") or is_failed_evidence_request(request):
        return False
    if any(not isinstance(request.get(key), str) or not request[key].strip() for key in (
            "request_id", "task_id", "candidate_sha", "candidate_generation", "reviewed_sha", "merge_sha",
            "reviewer", "requested_by", "reason", "evidence_ref", "resolved_by", "resolution")):
        return False
    requested_at, resolved_at = (_parse_aware_timestamp(request.get(key)) for key in ("requested_at", "resolved_at"))
    if requested_at is None or resolved_at is None or resolved_at < requested_at:
        return False
    if (request["task_id"] != task.get("id") or request["resolved_by"] != request["reviewer"]
            or request["candidate_sha"] != request["reviewed_sha"]):
        return False
    has_handover = any(key in request for key in ACCEPTANCE_REVIEW_HANDOVER_FIELDS)
    # The decision is about this delivery or about an earlier one, never a mix.
    same = [request[key] == task.get(key) for key in ("candidate_sha", "candidate_generation", "merge_sha")]
    if any(same):
        if not all(same):
            return False
        if has_handover:
            return verified_acceptance_review_handover(task, request, requested_at, until=resolved_at)
        return _was_reviewer(task, request["reviewer"], requested_at, resolved_at)
    if has_handover:
        if any(not isinstance(request.get(key), str) or not request[key].strip()
               for key in ACCEPTANCE_REVIEW_HANDOVER_FIELDS):
            return False
        if request["handed_over_by"] != "Supervisor" or request["handed_over_to"] != request["reviewer"]:
            return False
        handed_over_at = _parse_aware_timestamp(request.get("handed_over_at"))
        if handed_over_at is None or handed_over_at < requested_at or resolved_at < handed_over_at:
            return False
    return True


def _holds(task: Mapping[str, Any]) -> list[str]:
    """What this record leaves to a person or an outside party."""
    held = [name for name in HOLD_FIELDS if task.get(name)]
    if str(task.get("gate_status") or "").strip().lower().startswith("pending"):
        held.append("gate_status")
    if task.get("task_class") in ("human_gate", "external"):
        held.append("task_class")
    tracks = task.get("completion_tracks") or {}
    if not isinstance(tracks, Mapping) or any(
            (track.get("status") if isinstance(track, Mapping) else track) == "external_wait"
            for track in tracks.values()):
        held.append("completion_tracks")
    return held


def acceptance_transfer_block(task: Any, canonical: Canonical) -> str | None:
    """Why this record alone rules out an owner transfer, or None."""
    if not isinstance(task, Mapping):
        return "there is no task record"
    request = task.get("acceptance_review_request")
    if isinstance(request, Mapping) and request.get("state") == "pending":
        return "an acceptance review request is outstanding; the assigned reviewer must settle it first"
    if request is not None and not (isinstance(request, Mapping) and _is_settled_review(task, request)):
        return "its acceptance review request has no complete decision by the assigned reviewer"
    history = task.get("acceptance_review_history")
    if (history is not None and not isinstance(history, list)
            or unsettled_failed_evidence_history_entry(task) is not None):
        return "its acceptance review history is not settled"
    if acceptance_review_snapshot(task) is None:
        return "it needs an independently reviewed, same-SHA green and merged candidate"
    # Before the quick/full split ci_status was the whole answer, and no such
    # field exists. Any of them means the full check has to be recorded as well.
    if any(str(key).startswith(("quick_check_", "full_check_")) for key in task) and (
            task.get("full_check_status") != "success"):
        return "the full check of its candidate has not passed"
    if str(task.get("task_class") or "").strip().lower() == "planning":
        return "it is a planning task, whose owner works in the main checkout and not on its branch"
    if not isinstance(task.get("candidate_branch"), str) or not task["candidate_branch"].strip():
        return "it has no recorded candidate branch"
    if collection_branch(task) is None:
        return "its recorded branch cannot be continued; the dispatcher would start another one"
    if not _review_covers_merge(task):
        return "its review does not cover the merged candidate"
    # The seat may have moved since, but the approval belongs to the reviewer of this handoff.
    approver = _candidate_review_authority(task)
    if current_approval_id({**task, "reviewer": approver}) is None:
        return "it has no approval by its independent reviewer for this candidate generation"
    previous = task.get("previous_owners") or []
    if not isinstance(previous, list) or any(not isinstance(name, str) for name in previous):
        return "its previous_owners record is malformed"
    if (_agents([task["reviewer"]], canonical) | _reviewers_on_record(task, canonical)) & former_owners(task, canonical):
        return "its reviewer is a previous implementation owner"
    if reviewed_by(task, task["owner"], canonical):
        return f"its owner {task['owner']} reviewed this candidate, and a previous owner cannot be its reviewer"
    required = task.get("required_acceptance")
    evidence = task.get("acceptance_evidence") or {}
    if (not isinstance(required, list) or not isinstance(evidence, Mapping)
            or not any(str(key).strip() and not str(evidence.get(key) or "").strip() for key in required)):
        return "it has no outstanding required acceptance"
    mismatched = evidence_of_another_commit(task["merge_sha"], evidence)
    if mismatched:
        return f"its acceptance evidence {mismatched} does not match its merge"
    held = _holds(task)
    if held:
        return f"it is held by {', '.join(held)}"
    return None


def collection_branch(task: Mapping[str, Any]) -> str | None:
    """The branch the dispatcher sends the next owner of the collection to, or None if it would start another one."""
    return branch_continued_by_owner({**task, "owner_transfer_id": task.get("owner_transfer_id") or "next"})


def _named_tasks(record: Mapping[str, Any], runs: Mapping[str, list[Mapping[str, Any]]]) -> set[str] | None:
    """Every task a worker, pause or approval belongs to.

    A run that only looks after the board has none and gives an empty set. None
    means the record does not say, so it may belong to any task.
    """
    run = record.get("worker_run_id")
    if run is not None and not isinstance(run, str):
        return None
    sources = (record, *runs.get((run or "").strip(), ()))
    try:
        tasks = {name for source in sources for name in cards_of_lease(source)}
        return tasks if tasks or any(_lease_is_for_coordination(source) for source in sources) else None
    except CardNotNamed:
        return None


def _was_dispatched(receipt: Any) -> bool:
    """The run had this card. One that only looks after the board can leave a receipt too, without such a role."""
    return not isinstance(receipt, Mapping) or receipt.get("role") in ("owner", "reviewer")


def _all_names(run_id: str, worker: Mapping[str, Any]) -> set[str]:
    return {run_id.strip(), *names_of_run(worker)} - {""}


def _names_on_receipt(run_id: str, receipt: Any) -> set[str]:
    """A receipt has the run ID and the lease ID."""
    return {run_id.strip(), str(receipt.get("lease_id") or "").strip() if isinstance(receipt, Mapping) else ""} - {""}


@dataclass(frozen=True)
class _Trace:
    """What a record or a receipt says about which run it is of."""

    names: set[str]
    delivery: str  # The reservation, which each delivery has of its own. Empty for any run with one of the names.

    def is_of_run(self, other: _Trace) -> bool:
        """An earlier run can have had the same name. Then only the reservation tells the two apart."""
        return bool(self.names & other.names) and (
            not self.delivery or not other.delivery or self.delivery in other.names or other.delivery in self.names)


def _runs_of_traces(traces: list[_Trace]) -> list[int]:
    """A number for each trace, the same for all that are of one run, also by way of others."""
    run, having = list(range(len(traces))), {}

    def number(index: int) -> int:
        while run[index] != index:
            run[index] = index = run[run[index]]
        return index

    for index, trace in enumerate(traces):
        for name in trace.names:
            for other in having.setdefault(name, []):
                if trace.is_of_run(traces[other]):
                    run[number(index)] = number(other)
            having[name].append(index)
    return [number(index) for index in range(len(traces))]


def _attribute_runs(
    records: list[tuple[str, Mapping[str, Any]]], task: Mapping[str, Any], cards: Mapping[Any, Mapping[str, Any]],
) -> tuple[list[tuple[set[str] | None, bool, bool]], dict[str, list[Mapping[str, Any]]]]:
    """What each record names, whether its run had this task and whether that has a receipt on it, and what is known by
    each name of a run.

    One run can have several records, each with names and a task that the others do not
    have. Any of them, its request and a receipt on the task say that the run had it. A
    receipt on another task only shows which names are of one run.
    """
    def receipts_on(card: Mapping[str, Any]) -> Mapping[str, Any]:
        found = card.get("worker_outcomes")
        return found if isinstance(found, Mapping) else {}

    named = [_named_tasks(worker, {}) for _, worker in records]
    receipts = receipts_on(task)
    traces = [_Trace(_all_names(run_id, worker), str(worker.get("reservation_id") or worker.get("run_id") or run_id).strip())
              for run_id, worker in records]
    traces += [_Trace(_names_on_receipt(run_id, receipt), "") for run_id, receipt in receipts.items()]
    traces += [_Trace(names, str(receipt["lease_id"]).strip()) for card in cards.values() if card.get("id") != task["id"]
               for run_id, receipt in receipts_on(card).items() if len(names := _names_on_receipt(run_id, receipt)) > 1]
    numbers = _runs_of_traces(traces)
    with_receipt = dict.fromkeys(numbers[len(records):len(records) + len(receipts)], False)
    for number, receipt in zip(numbers[len(records):], receipts.values()):
        with_receipt[number] |= _was_dispatched(receipt)
    ours = {number for number, dispatched in with_receipt.items() if dispatched}
    ours |= {number for number, tasks in zip(numbers, named) if tasks and (task["id"] in tasks or number in with_receipt)}
    runs: dict[str, list[Mapping[str, Any]]] = {}
    for number, trace in zip(numbers, traces):
        if number in ours or number in with_receipt:
            runs.update({name: [{"task_id": task["id"]}] for name in trace.names})
    for (_, worker), trace in zip(records, traces):
        for name in trace.names:
            runs.setdefault(name, []).append(worker)
    return [(tasks, number in ours, number in with_receipt) for tasks, number in zip(named, numbers)], runs


def _may_still_act(run_id: str, worker: Mapping[str, Any], task: Mapping[str, Any], *, tracked: bool) -> str | None:
    """Why this run may still do something, or None once it is over.

    A terminal status alone does not end a delivery that never had a process:
    whoever reads its inbox may still start. Only its receipt on the task does.
    """
    if tracked and not is_terminal_worker(worker):
        return "active worker lease" if is_active_worker(worker) else (
            f"worker that is not known to have stopped, status {worker.get('status')!r}")
    if worker_pid_alive_or_unknown(worker):
        return f"worker {run_id} whose process may still run"
    if end_is_unknown(worker) and delivery_receipt(run_id, worker, task) is None:
        return f"worker {run_id} whose delivery has no recorded end"
    return None


def _keeps_its_workspace(
    run_id: str, worker: Mapping[str, Any], task_id: str, cards: Mapping[Any, Mapping[str, Any]],
) -> bool:
    """Whether the dispatcher starts nobody for this task in the workspace this record names.

    That is another question than whether the run is over, and the rule here is the
    dispatcher's own. It takes each record by itself, also one of a run that had this task.
    A status that was open when the record was dropped stays open whatever the receipts say,
    and only a receipt on the first card a record names ends a delivery.
    """
    if task_id in cards_of_lease(worker) or lease_is_read_only(worker):
        return False
    return not is_terminal_worker(worker) or worker_pid_alive_or_unknown(worker) or (
        delivery_is_unsettled(worker) and delivery_receipt(run_id, worker, cards.get(card_of_lease(worker))) is None)


@dataclass(frozen=True)
class RuntimeRuns:
    """What the dispatcher's records say about who worked, and who may still work, where."""

    own: tuple[Mapping[str, Any], ...]  # Runs of this task, and those that do not say whose they were.
    others: tuple[tuple[str, Mapping[str, Any]], ...]  # Runs of other work that may still act.
    occupying: tuple[tuple[str, Mapping[str, Any]], ...]  # Records whose workspace the dispatcher gives to nobody else.


def guard_idle_runtime(
    state: Mapping[str, Any], task: Mapping[str, Any], state_file: Path, approval_file: Path, status_file: Path,
) -> RuntimeRuns:
    """Refuse unless the dispatcher's own records show that nobody works on this task.

    The dispatcher takes the board lock to open a lease and compares the owner
    under it, so none can come up for the old owner before the board is saved.
    """
    task_id = task["id"]
    if not state_file.is_file() or not approval_file.is_file():
        raise SystemExit("Cannot verify active workers and approvals: runtime state or approval queue is missing")
    try:
        runtime = read_state_document(state_file) or {}
        # A lost section or an older copy would read as "nobody works on it".
        refuse_incomplete_state(state_file, runtime, status_file)
        approvals = parse_single_object(approval_file.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SystemExit(f"Cannot verify active workers and approvals: {exc}") from exc
    maintenance = runtime.get("maintenance", {})
    # The dispatcher moves a worker there when it leaves the first list.
    pruned = maintenance.get("pruned_worker_evidence", {}) if isinstance(maintenance, dict) else None
    workers, pauses, pending = runtime.get("workers"), runtime.get("dispatch_pauses", []), approvals.get("pending")
    if (not isinstance(workers, dict) or not isinstance(pruned, dict)
            or not isinstance(pauses, list) or not isinstance(pending, list)
            or any(not isinstance(row, dict) for row in (*workers.values(), *pruned.values(), *pauses, *pending))):
        raise SystemExit("Cannot verify active workers and approvals: runtime state or approval queue is malformed")

    def refuse(kind: str, named: set[str] | None) -> None:
        found = f"{'an' if kind.startswith('active') else 'a'} {kind}"
        if named is None:
            raise SystemExit(f"Cannot verify that {task_id} is idle: {found} names no known task")
        raise SystemExit(f"Cannot transfer acceptance of {task_id}: it has {found}")

    cards = {row.get("id"): row for row in state.get("tasks") or [] if isinstance(row, Mapping)}
    records = [(run_id, worker, tracked) for found, tracked in ((workers, True), (pruned, False))
               for run_id, worker in found.items()]
    attributed, runs = _attribute_runs([(run_id, worker) for run_id, worker, _ in records], task, cards)
    own, others = [], []
    occupying = [(run_id, worker) for run_id, worker, _ in records if _keeps_its_workspace(run_id, worker, task_id, cards)]
    for (run_id, worker, tracked), (named, ours, has_receipt) in zip(records, attributed):
        if named is None or ours:
            own.append(worker)
            # Where only another record of the run names this task, the receipt that ends this one is on its own.
            ending = [task] if named is None or has_receipt or task_id in named else [
                cards.get(name) or {} for name in named or {""}]
            found = [_may_still_act(run_id, worker, card, tracked=tracked) for card in ending]
            unfinished = found[0] if all(found) else None
            if unfinished is None and worker_delivery_unverified(run_id, worker):
                unfinished = f"worker {run_id} whose result is not recorded"
            if unfinished:
                refuse(unfinished, named)
        elif all(_may_still_act(run_id, worker, cards.get(name) or {}, tracked=tracked) for name in named or {""}):
            others.append((run_id, worker))
    for kind, rows in (("dispatch pause", pauses), ("pending approval", pending)):
        for row in rows:
            named = _named_tasks(row, runs)
            run = str(row.get("worker_run_id") or "").strip()
            if (kind == "pending approval" and run and run not in runs
                    and (run_was_dropped(runtime, run) or has_forgotten_runs(runtime))):
                named = None  # Whose card that run had is lost, whatever the entry says.
            if named is None or task_id in named:
                refuse(kind, named)
    return RuntimeRuns(tuple(own), tuple(others), tuple(occupying))


def _run_git(root: Path, *args: str) -> subprocess.CompletedProcess[bytes]:
    try:
        # Never refresh the index of a worktree that belongs to someone else.
        return subprocess.run(["git", "--no-optional-locks", "--no-replace-objects", *args],
                              cwd=root, capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as exc:
        raise SystemExit(f"Cannot verify Git before acceptance transfer: {exc}") from exc


def _git(root: Path, *args: str) -> str:
    result = _run_git(root, *args)
    if result.returncode != 0:
        detail = os.fsdecode(result.stderr).strip()
        raise SystemExit(f"Cannot verify Git before acceptance transfer: git {args[0]}: {detail}")
    return os.fsdecode(result.stdout)


def merge_contains_candidate(task: Mapping[str, Any], root: Path) -> bool:
    """Is merge_sha the trunk commit that brought in exactly this candidate?

    Being on the trunk is true of every trunk commit, and a squash merge leaves
    the candidate outside its ancestry. Repeating the merge onto the commit's
    first parent has to produce the very same tree.
    """
    parents = _git(root, "rev-list", "--parents", "--max-count=1", task["merge_sha"]).split()[1:]
    if not parents:
        return False
    merged, before = _git(root, "rev-parse", f"{task['merge_sha']}^{{tree}}", f"{parents[0]}^{{tree}}").split()
    if merged == before:
        return False
    result = _run_git(root, "merge-tree", "--write-tree", parents[0], task["candidate_sha"])
    if result.returncode not in (0, 1):
        detail = os.fsdecode(result.stderr).strip()
        raise SystemExit(f"Cannot verify Git before acceptance transfer: git merge-tree: {detail}")
    return result.returncode == 0 and os.fsdecode(result.stdout).strip() == merged


def _uncommitted(worktree: Path, root: Path) -> Iterator[str]:
    """The changed and the untracked files, without the links to node_modules that the dispatcher made."""
    # Explicit options: the worktree's own configuration may hide such files.
    for entry in _git(worktree, "status", "--porcelain", "-z", "--no-renames", "--untracked-files=all",
                      "--ignore-submodules=none").split("\0"):
        if entry and not (entry.startswith("?? ") and _is_provisioned_node_modules_link(worktree, entry[3:], root)):
            yield entry[3:]


def _in_write_scopes(path: str, task: Mapping[str, Any]) -> bool:
    in_scope = _landing_in_scope()
    # A repository inside this one is listed as a directory, whatever it holds.
    return any(in_scope(path, scope) or path.endswith("/") and _directory_meets_scope(path, scope)
               for scope in task.get("write_scopes") or [])


def _is_task_worktree(name: str, checked_out: str, task_id: str, other_tasks: Iterable[str]) -> bool:
    """Does the dispatcher use this directory name for this task, for any owner or review?

    It appends -2, -3 ... , the reviewed commit or a runtime id. The names of a
    task whose own id ends that way, or starts with more, look the same.
    """
    name = name.lower()
    if not _task_worktree_name_re(task_id).fullmatch(name):
        return False
    if checked_out and checked_out.lower().replace("/", "-", 1) == name and not _task_branch_matches(
            checked_out, task_id, frozenset()):
        return False  # The default branch of that other task.
    return not any(len(other) > len(task_id) and _task_worktree_name_re(other).fullmatch(name) for other in other_tasks)


def _worktrees(root: Path) -> list[dict[str, str]]:
    return [dict(line.partition(" ")[::2] for line in block.split("\0"))
            for block in _git(root, "worktree", "list", "--porcelain", "-z").split("\0\0") if block.strip("\0")]


def _unfinished_operation(git_dir: Path, branch: str) -> bool:
    """A rebase or bisect that stopped here goes on to move this branch, and Git checks it out nowhere else."""
    for name in ("rebase-merge/head-name", "rebase-merge/update-refs", "rebase-apply/head-name", "BISECT_START"):
        with suppress(FileNotFoundError, NotADirectoryError):
            if {branch, f"refs/heads/{branch}"} & set(os.fsdecode((git_dir / name).read_bytes()).split()):
                return True
    return False


def branch_block(branch: str, owner: str, task_id: str, root: Path, worktree_root: Path) -> str | None:
    """Why the dispatcher would not go on with this branch in a worktree that the new owner has alone, or None.

    It continues in a worktree that lies in a directory under its own root, outside the
    reviewers' one, and reads its path from a list of lines without blanks around them. Any
    other checkout stays writable beside the one it then adds. If it can add none, it falls
    back to the main checkout.
    """
    used = [entry["worktree"] for entry in _worktrees(root) if entry.get("branch") == f"refs/heads/{branch}"]
    for name in used:
        path = registered_place(Path(name))
        if (path == root.resolve() or not path.parent.is_relative_to(worktree_root)
                or path.is_relative_to(worktree_root / "review") or name != name.strip() or not name.isprintable()):
            return f"its branch {branch} is checked out in {str(path)!r}, where the new owner would not continue"
    if len(used) > 1:
        return f"its branch {branch} is checked out in {len(used)} worktrees"
    if used:
        return None
    common = _common_dir(root)
    try:
        stopped = next((path for path in (common, *common.glob("worktrees/*")) if _unfinished_operation(path, branch)), None)
    except OSError as exc:
        raise SystemExit(f"Cannot verify Git before acceptance transfer: {exc}") from exc
    if stopped:
        return f"an unfinished rebase or bisect of its branch {branch} is recorded in {stopped}"
    heads = _git(root, "for-each-ref", "--format=%(refname)", "refs/heads").split()
    ref = f"refs/heads/{branch}"
    taken = next((name for name in heads if name.startswith(f"{ref}/") or ref.startswith(f"{name}/")), None)
    if taken:
        return f"its branch {branch} cannot be created beside {taken.removeprefix('refs/heads/')}"
    return new_worktree_block(owner, task_id, branch, root, worktree_root)


def new_worktree_place(owner: str, task_id: str, branch: str, worktree_root: Path) -> Path | None:
    """The directory where the dispatcher would put this owner, for a branch that is in no worktree.

    It takes the first free directory name, or the first directory that has the branch
    checked out. It gives a taken name a number up to 19, and after that a name that is
    always new, for which this gives None.
    """
    slug = re.sub(r"[^a-z0-9._-]+", "-", f"{normalize_agent_id(owner)}-{task_id.lower()}").strip("-")
    for name in (slug, *(f"{slug}-{number}" for number in range(2, 20))):
        place = worktree_root / name
        if not place.exists() or os.fsdecode(_run_git(place, "branch", "--show-current").stdout).strip() == branch:
            return place
    return None


def _next_registration(place: Path, root: Path) -> Path:
    """The directory in which Git would register a new worktree at this place.

    It has the name of the place, in the form that a ref can have. Git gives a taken one a number.
    """
    name = re.sub(r"(\.lock)+$", "", re.sub(r"\.{2,}", ".", place.name))
    registrations, number = _common_dir(root) / "worktrees", 0
    while os.path.lexists(registrations / f"{name}{number or ''}"):
        number += 1
    return registrations / f"{name}{number or ''}"


def new_worktree_block(owner: str, task_id: str, branch: str, root: Path, worktree_root: Path) -> str | None:
    """Why the dispatcher could not start this owner in a worktree of its own, or None. For a branch without one.

    A directory that has the branch checked out would be a clone or a link, and it starts nobody there.
    """
    place = new_worktree_place(owner, task_id, branch, worktree_root)
    if place is None:
        return None
    if place.exists():
        return f"{owner} would be sent to {place}, which has its branch {branch} but is no worktree of this repository"
    if place.is_symlink() or place in {registered_place(Path(entry["worktree"])) for entry in _worktrees(root)}:
        return f"Git cannot make the worktree of {owner} at {place}, a broken link or a missing worktree"
    return None


def _same_or_inside(path: Path, directory: Path) -> bool:
    return path == directory or directory in path.parents


def _launch_records(worker: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """The places the dispatcher looks in for the workspace of a run: the run, its request and what its adapter reported.

    The dispatcher takes the first that names one. Here each of them counts.
    """
    request = worker.get("request_snapshot")
    given = request.get("metadata") if isinstance(request, Mapping) else None
    return [worker, *(
        {key: record.get(key) for key in ("workspace_root", "task_branch", "workspace_git_dir", "workspace_registered_at")}
        for record in (given, worker.get("metadata")) if isinstance(record, Mapping))]


def _is_sent_to(worker: Mapping[str, Any], branch: str, landing: Mapping[str, Path]) -> bool:
    """Whether the dispatcher takes the workspace of this run for the one of the next owner.

    ``landing`` has the registration and the place of that one. Unlike ``_launch_records``
    this goes by the one value the dispatcher goes by, so that work which is over does not
    count for more than it does there.
    """
    request = worker.get("request_snapshot")
    given, reported = (found if isinstance(found, Mapping) else {} for found in (
        request.get("metadata") if isinstance(request, Mapping) else None, worker.get("metadata")))
    launched_on, registration, place = (
        str((given[key] if given.get(key) is not None else reported.get(key)) or worker.get(key) or "")
        for key in ("task_branch", "workspace_git_dir", "workspace_root"))
    return launched_on.strip() == branch or registration in landing or (
        bool(place) and Path(place).expanduser().resolve() in landing.values())


def _common_dir(path: Path) -> Path:
    return Path(_git(path, "rev-parse", "--path-format=absolute", "--git-common-dir").removesuffix("\n")).resolve()


def _workspace_block(path: Path, task: Mapping[str, Any], branches: set[str], root: Path) -> str | None:
    """What a run of this task left in the main checkout, or in a place of its own such as a clone.

    The worktrees of this repository are checked by their registrations. Nothing is left
    at a place that is gone or empty.
    """
    try:
        if not path.is_dir():
            return None
        empty = not any(path.iterdir())
    except OSError as exc:
        raise SystemExit(f"Cannot verify the workspace {path} of {task['id']}: {exc}") from exc
    found = _run_git(path, "rev-parse", "--show-toplevel")
    clone, place, main = Path(os.fsdecode(found.stdout).removesuffix("\n")), path.resolve(), root.resolve()
    ours = found.returncode == 0 and _common_dir(path) == _common_dir(root)
    # Git says nothing about what it ignores in the main checkout, such as the rest of a removed worktree.
    if ours and (clone != main or place == main or _run_git(root, "check-ignore", "--quiet", str(place)).returncode != 0):
        # Everyone uses the main checkout, so only the files of this task say anything about it.
        if clone == main and any(_in_write_scopes(name, task) for name in _uncommitted(main, main)):
            return f"there are uncommitted changes within its write scopes in the main checkout {main}"
        return None
    if ours or found.returncode != 0:
        return None if empty else f"nothing accounts for what a run of it left in {path}, which is no Git worktree"
    if any(_uncommitted(clone, main)):
        return f"there are uncommitted changes in {clone}"
    tips = [name for name in _git(clone, "for-each-ref", "--format=%(refname)", "refs/heads").split()
            if _task_branch_matches(name.removeprefix("refs/heads/"), task["id"], branches)]
    if _run_git(clone, "rev-parse", "--verify", "--quiet", "HEAD").returncode == 0:
        tips.append("HEAD")
    candidate = task["candidate_sha"]
    merged = [candidate] if _run_git(clone, "cat-file", "-e", f"{candidate}^{{commit}}").returncode == 0 else []
    if tips and _git(clone, "rev-list", "--max-count=1", *tips, "--not", *merged, "--remotes").strip():
        return f"there are local commits in {clone} that were never pushed"
    return None


def worktree_block(
    state: Mapping[str, Any], task: Mapping[str, Any], owner: str, runs: RuntimeRuns, root: Path, worktree_root: Path,
) -> str | None:
    """Work on this task that the new owner could not see, or a place it could not have alone. None if neither."""
    task_id, branch = task["id"], collection_branch(task)
    explicit = _explicit_task_branches(task) | {branch}
    records = [record for worker in runs.own for record in _launch_records(worker)]
    # Its runs can have worked on other branches before. Nobody goes on there, but their commits still count.
    worked = explicit | {str(record.get("task_branch") or "").strip() for record in records} - {"", "dev", "main", "master"}
    other_tasks = {str(name) for name in (
        *(row.get("id") for row in state.get("tasks") or [] if isinstance(row, Mapping)),
        *(state.get("archived_task_ids") or [])) if name and name != task_id}
    # A worktree can have been moved, detached and renamed since. Its registration stays with the run that had it.
    kept = {place for record in records for place in _current_places_of_worktrees(root, record)}
    named = {registered_place(path) for record in records for path in worker_workspace_paths(record)}
    for path in sorted(kept | named):
        reason = _workspace_block(path, task, worked, root)
        if reason:
            return reason
    places, landing, tips, worktrees = {}, {}, [], _worktrees(root)
    for entry in worktrees:
        path = registered_place(Path(entry["worktree"]))
        checked_out = entry.get("branch", "").removeprefix("refs/heads/")
        if not (path in kept or _task_branch_matches(checked_out, task_id, worked)
                or _is_task_worktree(path.name, checked_out, task_id, other_tasks)):
            continue
        if not path.is_dir():
            return f"the worktree {path} is missing but still registered, so nothing accounts for unsaved work in it"
        if path != root.resolve() and not is_registered_worktree(root, path):
            # Git would answer for the repository around it instead.
            raise SystemExit(f"Cannot verify Git worktree {path} of {task_id}: something else is in its place")
        if any(_uncommitted(path, root.resolve())):
            return f"there are uncommitted changes in {path}"
        if entry.get("HEAD", "").strip("0"):
            tips.append(entry["HEAD"])
        registration = _git(path, "rev-parse", "--absolute-git-dir").strip()
        places[registration] = path.resolve()
        if checked_out == branch:
            landing[registration] = path.resolve()
    refs = [name for name in _git(root, "for-each-ref", "--format=%(refname)", "refs/heads").split()
            if _task_branch_matches(name.removeprefix("refs/heads/"), task_id, worked)]
    if refs:
        tips += _git(root, "rev-parse", *refs).split()
    # The candidate itself is merged, even after its remote branch was deleted.
    if tips and _git(root, "rev-list", "--max-count=1", *tips, "--not", task["candidate_sha"], "--remotes").strip():
        return "there are local commits that were never pushed"
    if not any(entry.get("branch") == f"refs/heads/{branch}" for entry in worktrees):
        # The dispatcher would make one, at a place or with a registration that other work may still have on record.
        place = new_worktree_place(owner, task_id, branch, worktree_root)
        if place is not None:
            landing[str(_next_registration(place, root))] = place.resolve()
            places.update(landing)
    for run_id, worker in runs.others:
        records = _launch_records(worker)
        if any(str(record.get("task_branch") or "").strip() in explicit for record in records):
            return f"worker {run_id} of other work may still use its branch"
        used = {path.resolve() for record in records
                for path in (*worker_workspace_paths(record), *_current_places_of_worktrees(root, record))}
        # The dispatcher compares the registration itself, also one that was made again since.
        registered = {str(Path(str(record["workspace_git_dir"])).resolve())
                      for record in records if record.get("workspace_git_dir")}
        shared = next((place for registration, place in places.items()
                       if registration in registered or any(_same_or_inside(path, place) for path in used)), None)
        if shared:
            return f"worker {run_id} of other work may still use its worktree {shared}"
    held = next((run_id for run_id, worker in runs.occupying if _is_sent_to(worker, branch, landing)), None)
    if held:
        return f"worker {held} of other work may still use the workspace of {owner}, where the dispatcher would start nobody"
    return branch_block(branch, owner, task_id, root, worktree_root)


@dataclass(frozen=True)
class OwnerTransfer:
    """An owner transfer that passed every check and only has to be saved."""

    log_entry: dict[str, Any]
    append_log: Callable[[], None]
    state_file: Path
    approval_file: Path
    verify: Callable[[], None]

    @contextmanager
    def commit_guard(self) -> Iterator[None]:
        """Check again under the locks of everyone who does not need the board lock, and keep them for the save.

        An approval, a pause or a lease that is there first refuses the transfer,
        a later one waits for it. The order is the one of
        ``locked_transfer_commit_guards``: the board, approvals, the runtime state.
        """
        with ApprovalRepository(self.approval_file).lock(), runtime_state_lock(self.state_file):
            self.verify()
            yield


def _pending_transfer_path(status_file: Path) -> Path:
    return status_file.with_name(f".{status_file.name}.owner-transfer")


def _former_board_path(status_file: Path) -> Path:
    return status_file.with_name(f".{status_file.name}.before-owner-transfer")


def _unfinished_entry_path(log_path: Path) -> Path:
    return log_path.with_name(f".{log_path.name}.unfinished")


@contextmanager
def _opened(path: Path, flags: int) -> Iterator[int]:
    fd = os.open(path, flags, 0o644)
    try:
        yield fd
    finally:
        # What was written stays written. Failing here would report otherwise.
        with suppress(OSError):
            os.close(fd)


def _read_log(path: Path) -> bytes:
    data = b""
    with suppress(FileNotFoundError), _opened(path, os.O_RDONLY) as fd:
        while chunk := os.pread(fd, 1 << 26, len(data)):
            data += chunk
    return data


def _write_at(fd: int, data: bytes, start: int) -> None:
    while data:
        written = os.pwrite(fd, data, start)
        if not written:
            raise OSError("short write to the activity log")
        data, start = data[written:], start + written


def _has_open_line(fd: int, end: int) -> bool:
    """The log has something else than blanks between the last newline before ``end`` and ``end``."""
    line = b""
    while end and b"\n" not in line:
        size = min(end, 65536)
        end -= size
        line = os.pread(fd, size, end) + line
    return bool(line.rpartition(b"\n")[2].strip())


def _end_open_line(fd: int) -> None:
    if _has_open_line(fd, os.fstat(fd).st_size):
        os.write(fd, b"\n")


def _reserve_line(log_path: Path, size: int) -> int:
    """Append a line of blanks, which every reader skips, and return where it starts.

    Writers that do not take the lock can append at any time, but never inside of it.
    """
    with _opened(log_path, os.O_RDWR | os.O_APPEND | os.O_CREAT) as fd:
        while True:
            _end_open_line(fd)
            if os.write(fd, b" " * size + b"\n") != size + 1:
                raise OSError(f"short write while appending {log_path}")
            start = os.lseek(fd, 0, os.SEEK_CUR) - size - 1
            # Somebody can leave a line open right in front of it.
            if not _has_open_line(fd, start):
                return start


def _is_remnant(line: bytes, entry: bytes) -> bool:
    """This line was reserved for the entry and holds a part of it, whether writing or clearing it stopped.

    A rotation can have moved the line. It puts U+FFFD in place of a character that was cut.
    """
    text = line.strip(b" ")
    return (bool(text) and len(line) >= len(entry) and text.strip("\ufffd".encode()) in entry
            and not _is_json_object(text))


def clear_unfinished_entry(log_path: Path) -> None:
    """Put blanks over what an earlier call wrote of an entry and could not take back. Hold the lock of the log.

    The kept entry goes only after that, so this can stop anywhere and start again. A
    whole line stays: whoever wrote it may only have been unable to remove what it kept.
    """
    kept = _unfinished_entry_path(log_path)
    try:
        entry = kept.read_bytes()
    except FileNotFoundError:
        return
    # A cut one was not kept in time, so nothing of it reached the log.
    if _is_json_object(entry):
        start = 0
        for line in _read_log(log_path).split(b"\n"):
            if _is_remnant(line, entry):
                with _opened(log_path, os.O_RDWR) as fd:
                    _write_at(fd, b" " * len(line), start)
            start += len(line) + 1
    kept.unlink(missing_ok=True)


def append_log_entry(log_path: Path, entry: bytes) -> None:
    """Append one entry as a line of its own, or raise and leave none of it. Hold the lock of the log.

    The space comes first, as a line of blanks at a place that belongs to this call only.
    Then the entry goes over them. What the log holds at that place decides whether it is
    written, not the call that failed, and an equal entry elsewhere has no part in it. The
    log is never cut or replaced. If not even blanks can be written, the entry stays in a
    file beside the log, and nothing is appended here until that part of it is cleared.
    """
    clear_unfinished_entry(log_path)
    kept = _unfinished_entry_path(log_path)
    try:
        kept.write_bytes(entry)
        start = _reserve_line(log_path, len(entry))
    except BaseException:
        with suppress(OSError):
            kept.unlink(missing_ok=True)
        raise
    with _opened(log_path, os.O_RDWR) as fd:
        try:
            _write_at(fd, entry, start)
        except BaseException as exc:
            written = False
            if isinstance(exc, Exception):
                with suppress(OSError):
                    written = os.pread(fd, len(entry), start) == entry
            if not written:
                with suppress(OSError):
                    _write_at(fd, b" " * len(entry), start)
                    kept.unlink(missing_ok=True)
                raise
    with suppress(OSError):
        kept.unlink(missing_ok=True)


class UnsettledTransfer(SystemExit):
    """Whether a transfer is complete is not known yet. The next command settles it."""


def _log_segments(log_path: Path) -> set[str]:
    """The names of the segments that were rotated out of the log. Raises if they cannot be listed."""
    try:
        names = os.listdir(activity_log_archive_dir(log_path))
    except FileNotFoundError:
        return set()
    return {name for name in names if name.startswith(f"{log_path.stem}-") and name.endswith(f"{log_path.suffix}.gz")}


def _source_author_conflict(task: Mapping[str, Any], reviewer: str, root: Path, canonical: Canonical) -> bool:
    """True when ``reviewer`` conflicts with candidate authorship or owner account pools."""
    handoff = task.get("candidate_review_handoff")
    if isinstance(handoff, Mapping):
        submitted = {**task, "owner": handoff.get("owner"), "reviewer": handoff.get("reviewer")}
        if _source_independent(submitted, reviewer, root) is False:
            return True
    elif _source_independent(task, reviewer, root) is False:
        return True
    raw_owners = [task.get("owner"), *(task.get("previous_owners") or [])]
    if isinstance(handoff, Mapping):
        raw_owners.append(handoff.get("owner"))
    moves = task.get("seat_fallbacks")
    if isinstance(moves, list):
        raw_owners.extend(
            move.get("previous") for move in moves
            if isinstance(move, Mapping) and move.get("seat") == "owner"
            and move.get("candidate_sha") == task.get("candidate_sha")
        )
    raw_owners.extend(_owner_receipt_agents(task))
    for name in raw_owners:
        if isinstance(name, str) and name.strip():
            for candidate_name in dict.fromkeys((name, canonical(name))):
                if candidate_name and _source_independent({"owner": candidate_name}, reviewer, root) is False:
                    return True
    merge_sha = task.get("merge_sha")
    candidate_sha = task.get("candidate_sha")
    if isinstance(merge_sha, str) and isinstance(candidate_sha, str) and merge_sha.strip() and candidate_sha.strip():
        parents_result = _run_git(root, "rev-list", "--parents", "--max-count=1", merge_sha)
        if parents_result.returncode == 0:
            parents = os.fsdecode(parents_result.stdout).split()[1:]
            if parents:
                log_result = _run_git(root, "log", "--format=%B", f"{parents[0]}..{candidate_sha}")
                if log_result.returncode == 0:
                    reviewer_ids = _agents([reviewer], canonical)
                    for tag in re.findall(r"^LLM-Agent:[ \t]*(.+?)\s*$", os.fsdecode(log_result.stdout), re.I | re.M):
                        if _agents([tag], canonical) & reviewer_ids:
                            return True
                        if _source_independent({"owner": tag}, reviewer, root) is False:
                            return True
    return False


def acceptance_review_handover_block(task: Any, canonical: Canonical) -> str | None:
    """Why this record alone rules out handing over a pending acceptance review, or None."""
    if not isinstance(task, Mapping):
        return "there is no task record"
    if task.get("status") != "acceptance":
        return "the task is not in acceptance"
    request = task.get("acceptance_review_request")
    if is_failed_evidence_request(request):
        return "failed_evidence requests follow their own rules"
    if pending_acceptance_review(task) is None:
        return "it has no valid pending acceptance review request for the current candidate"
    history = task.get("acceptance_review_history")
    if (history is not None and not isinstance(history, list)
            or unsettled_failed_evidence_history_entry(task) is not None):
        return "its acceptance review history is not settled"
    if any(str(key).startswith(("quick_check_", "full_check_")) for key in task) and (
            task.get("full_check_status") != "success"):
        return "the full check of its candidate has not passed"
    approver = _candidate_review_authority(task)
    if approver is None or current_approval_id({**task, "reviewer": approver}) is None:
        return "it has no approval by its independent reviewer for this candidate generation"
    moves = _reviewer_moves(task)
    if moves is None:
        return "its reviewer seat chain is malformed"
    if (moves or task.get("reviewer") != approver) and not _verified_reviewer_seat_chain(
            {**task, "seat_fallbacks": moves}, approver, task["reviewer"]):
        return "its reviewer seat chain is incomplete"
    previous = task.get("previous_owners") or []
    if not isinstance(previous, list) or any(not isinstance(name, str) for name in previous):
        return "its previous_owners record is malformed"
    if (_agents([task["reviewer"]], canonical) | _reviewers_on_record(task, canonical)) & former_owners(task, canonical):
        return "its reviewer is a previous implementation owner"
    if reviewed_by(task, task["owner"], canonical):
        return f"its owner {task['owner']} reviewed this candidate, and a previous owner cannot be its reviewer"
    required = task.get("required_acceptance")
    evidence = task.get("acceptance_evidence") or {}
    if (not isinstance(required, list) or not isinstance(evidence, Mapping)
            or not any(str(key).strip() and not str(evidence.get(key) or "").strip() for key in required)):
        return "it has no outstanding required acceptance"
    mismatched = evidence_of_another_commit(task["merge_sha"], evidence)
    if mismatched:
        return f"its acceptance evidence {mismatched} does not match its merge"
    held = _holds(task)
    if held:
        return f"it is held by {', '.join(held)}"
    return None


def _transfer_identity(log_entry: Mapping[str, Any]) -> tuple[str, str]:
    if "owner_transfer_id" in log_entry:
        return "owner_transfer_id", log_entry["owner_transfer_id"]
    return "review_handover_id", log_entry["review_handover_id"]


def _transfer_is_logged(
    status_file: Path, transfer_id: str, older_segments: Iterable[str], *, key: str = "owner_transfer_id",
) -> bool:
    """Whether a whole line of the log has the entry of this transfer, also after a rotation moved it.

    A segment that was there before the transfer cannot have it. Any other has to be readable.
    """
    log = _audit_log_path(status_file)
    needle = _jsonl_text(transfer_id).encode("utf-8")

    def has_entry(lines: Iterable[bytes]) -> bool:
        for line in lines:
            if needle in line and _is_json_object(line):
                entry = json.loads(line)
                if entry.get("type") == "reassign" and entry.get(key) == transfer_id:
                    return True
        return False

    # Rotation takes this lock too, so an entry cannot move between the two while they are read.
    with _hold_log_lock(log):
        if has_entry(_read_log(log).split(b"\n")[:-1]):
            return True
        for name in sorted(_log_segments(log) - set(older_segments)):
            try:
                with gzip.open(activity_log_archive_dir(log) / name, "rb") as segment:
                    if has_entry(segment):
                        return True
            except (OSError, EOFError, zlib.error) as exc:
                raise OSError(f"cannot read the archived log {name}: {exc}") from exc
    return False


@contextmanager
def recoverable_commit(status_file: Path, log_entry: Mapping[str, Any]) -> Iterator[None]:
    """Save a board and its log entry together, or neither, also when the disk is full by then.

    Whatever needs space is written before the board changes. The board gets a
    second name, which only has to be renamed to put it back, byte for byte. The
    log entry, which carries the ID of the transfer, is kept as well.

    Afterwards the log decides, not the error: with the whole entry in it the
    transfer has happened, and otherwise the old board comes back. If neither
    can be reached, or this process dies, the kept entry stays and
    ``finish_interrupted_transfer`` settles the transfer in the next command.
    """
    pending, former = _pending_transfer_path(status_file), _former_board_path(status_file)
    id_key, transfer_id = _transfer_identity(log_entry)
    try:
        former.unlink(missing_ok=True)
        segments = _log_segments(_audit_log_path(status_file))
        _atomic_write_sidecar(pending, [dict(log_entry), {"older_segments": sorted(segments)}])
        os.link(status_file, former, follow_symlinks=False)
    except BaseException:
        _forget_transfer(status_file)
        raise
    error: BaseException | None = None
    try:
        yield
    except BaseException as exc:
        error = exc
    try:
        logged = _transfer_is_logged(status_file, transfer_id, segments, key=id_key)
        if not logged:
            os.replace(former, status_file)
    except OSError as exc:
        raise UnsettledTransfer(
            f"The owner transfer {transfer_id} is not settled: {error or exc}. "
            "The next command that changes the board completes it if it was saved") from exc
    _forget_transfer(status_file)
    if not logged:
        raise error or OSError("the activity log did not keep the entry of the owner transfer")
    if error is not None and not isinstance(error, Exception):
        raise error


def _forget_transfer(status_file: Path) -> None:
    # What cannot be removed is harmless. The next command compares it with the board and the log.
    for path in (_pending_transfer_path(status_file), _former_board_path(status_file)):
        with suppress(OSError):
            path.unlink(missing_ok=True)


def finish_interrupted_transfer(
    status_file: Path, state: Mapping[str, Any], append_log: Callable[[dict[str, Any]], None],
) -> None:
    """Complete what an earlier command left undone in the log. Call it before the board changes again.

    Any entry can have left a part of itself behind. The one of a saved transfer is written
    if neither the log nor a segment rotated out of it since has it. What was kept of
    either goes only after that.
    """
    log, pending = _audit_log_path(status_file), _pending_transfer_path(status_file)
    transferring, unfinished = pending.exists(), _unfinished_entry_path(log)
    if not transferring and not unfinished.exists():
        return
    try:
        with _hold_log_lock(log):
            clear_unfinished_entry(log)
            if transferring and log.exists():
                with _opened(log, os.O_RDWR | os.O_APPEND) as fd:
                    _end_open_line(fd)
        if transferring:
            entry, found = json.loads(pending.read_text(encoding="utf-8"))
            id_key, transfer_id = _transfer_identity(entry)
            segments = found["older_segments"]

            def on_board(row: Mapping[str, Any]) -> bool:
                if id_key == "owner_transfer_id":
                    return row.get("owner_transfer_id") == transfer_id
                req = row.get("acceptance_review_request")
                return isinstance(req, Mapping) and req.get("handover_id") == transfer_id

            if (not _transfer_is_logged(status_file, transfer_id, segments, key=id_key)
                    and any(isinstance(row, Mapping) and on_board(row)
                            for row in state.get("tasks") or [])):
                append_log(entry)
                if not _transfer_is_logged(status_file, transfer_id, segments, key=id_key):
                    raise OSError("the activity log did not keep its entry")
            _forget_transfer(status_file)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        what = f"owner transfer recorded in {pending}" if transferring else f"log entry recorded in {unfinished}"
        raise SystemExit(f"Cannot finish the {what}: {exc}") from exc


def prepare_owner_transfer(
    state: Mapping[str, Any], task: Mapping[str, Any], owner: str, *,
    log_entry: dict[str, Any], append_log: Callable[[], None], status_file: Path, root: Path, worktree_root: Path,
) -> OwnerTransfer:
    """Refuse a task somebody still works on. ``state`` and ``task`` must stay as they were observed."""
    state_file, approval_file, _event_queue = _resolve_runtime_guard_paths(status_file, os.environ)

    def verify() -> None:
        runs = guard_idle_runtime(state, task, state_file, approval_file, status_file)
        reason = worktree_block(state, task, owner, runs, root, worktree_root)
        if reason:
            raise SystemExit(f"Cannot transfer acceptance of {task['id']}: {reason}")

    verify()
    return OwnerTransfer(log_entry, append_log, state_file, approval_file, verify)


def prepare_reviewer_handover(
    state: Mapping[str, Any], task: Mapping[str, Any], *,
    log_entry: dict[str, Any], append_log: Callable[[], None], status_file: Path,
) -> OwnerTransfer:
    """Refuse handing over a review while any worker, pause, or pending approval is outstanding."""
    state_file, approval_file, _event_queue = _resolve_runtime_guard_paths(status_file, os.environ)

    def verify() -> None:
        guard_idle_runtime(state, task, state_file, approval_file, status_file)

    verify()
    return OwnerTransfer(log_entry, append_log, state_file, approval_file, verify)


def _bound_dependents(state: Mapping[str, Any], task_id: str) -> list[str]:
    """Non-done downstream tasks whose development track binds this delivery's receipt."""
    return [
        str(row.get("id")) for row in state.get("tasks") or []
        if isinstance(row, Mapping) and row.get("status") != "done"
        and isinstance(row.get("dependency_tracks"), Mapping) and task_id in row["dependency_tracks"]
    ]


def guard_acceptance_review_handover(
    state: Mapping[str, Any],
    task: Mapping[str, Any],
    *,
    owner: str,
    reviewer: str,
    message: str,
    merge_status: str,
    root: Path,
    canonical: Canonical,
) -> None:
    """Refuse unless only the reviewer of a pending acceptance review changes."""
    task_id = task["id"]

    def refuse(reason: str) -> None:
        raise SystemExit(f"Cannot hand over acceptance review of {task_id}: {reason}")

    missing = [name for name in ("TASK_EXPECTED_OWNER", "TASK_EXPECTED_REVIEWER", "TASK_CLAIM_SNAPSHOT")
               if not os.environ.get(name, "").strip()]
    if missing:
        refuse(f"{', '.join(missing)} must bind the observed task")
    conflicting = [name for name in CONFLICTING_INPUTS if os.environ.get(name, "").strip()]
    if conflicting:
        refuse(f"{', '.join(conflicting)} cannot be combined with it")
    if not message.strip():
        refuse("a handover reason is required")
    if owner != task["owner"]:
        refuse("the owner must stay the same")
    if reviewer == task["reviewer"]:
        refuse(f"{reviewer} is already reviewing it")
    reason = acceptance_review_handover_block(task, canonical)
    if reason:
        refuse(reason)
    if worked_on_it(task, reviewer, canonical):
        refuse(f"{reviewer} worked on this delivery and cannot review it")
    if not task_is_dispatch_eligible_for_agent({**task, "reviewer": reviewer}, reviewer, "reviewer"):
        refuse(f"{reviewer} is outside task eligibility")
    if _source_author_conflict(task, reviewer, root, canonical):
        refuse(f"{reviewer} is not source-independent of this delivery")
    if any(isinstance(row, Mapping) and row.get("task_id") == task_id
           and row.get("status") not in CLOSED_BLOCKER_STATUSES for row in state.get("blockers") or []):
        refuse("it has an open blocker")
    bound = _bound_dependents(state, task_id)
    if bound:
        refuse(f"{', '.join(bound)} develops against this delivery")
    if merge_status != "verified":
        refuse(f"merge {task['merge_sha']} is not verified on the integration trunk ({merge_status})")
    if not merge_contains_candidate(task, root):
        refuse(f"merge {task['merge_sha']} is not the merge of candidate {task['candidate_sha']}")


def guard_acceptance_transfer(
    state: Mapping[str, Any],
    task: Mapping[str, Any],
    *,
    owner: str,
    reviewer: str,
    merge_status: str,
    root: Path,
    canonical: Canonical,
) -> None:
    """Refuse unless only the owner of a fully merged collection changes."""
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
    reason = acceptance_transfer_block(task, canonical)
    if reason:
        refuse(reason)
    if reviewer != task["reviewer"]:
        refuse("the reviewer must stay the same")
    if owner == task["owner"]:
        refuse(f"{owner} already owns it")
    if not task_is_dispatch_eligible_for_agent({**task, "owner": owner}, owner, "owner"):
        refuse(f"{owner} is outside task eligibility")
    # The new owner becomes a previous one at the next transfer, which needs the same review.
    if reviewed_by(task, owner, canonical):
        refuse(f"{owner} reviewed this candidate, and a previous owner cannot be its reviewer")
    if any(isinstance(row, Mapping) and row.get("task_id") == task_id
           and row.get("status") not in CLOSED_BLOCKER_STATUSES for row in state.get("blockers") or []):
        refuse("it has an open blocker")
    # That binding names the implementation owner. A transfer would silently
    # stop work that is already running on this delivery.
    bound = _bound_dependents(state, task_id)
    if bound:
        refuse(f"{', '.join(bound)} develops against this delivery")
    if merge_status != "verified":
        refuse(f"merge {task['merge_sha']} is not verified on the integration trunk ({merge_status})")
    if not merge_contains_candidate(task, root):
        refuse(f"merge {task['merge_sha']} is not the merge of candidate {task['candidate_sha']}")
    branch = collection_branch(task)
    # The dispatcher and its prompt fall back to a new branch for any other name.
    if (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]*", branch)
            or _run_git(root, "check-ref-format", "--branch", branch).returncode != 0):
        refuse(f"its branch {branch} cannot be continued")

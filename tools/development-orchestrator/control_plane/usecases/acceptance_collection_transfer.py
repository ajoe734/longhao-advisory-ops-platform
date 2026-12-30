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

import hashlib
import json
import os
import re
import subprocess
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from control_plane.domain.dispatch_policy import (
    FAILED_EVIDENCE_HOLD_FIELDS,
    TASK_DISPATCH_HOLD_FIELDS,
    CardNotNamed,
    _candidate_review_authority,
    _parse_aware_timestamp,
    acceptance_review_snapshot,
    branch_continued_by_owner,
    cards_of_lease,
    current_approval_id,
    is_failed_evidence_request,
    review_allows_current_merge,
    unsettled_failed_evidence_history_entry,
)
from control_plane.domain.task_records import task_is_dispatch_eligible_for_agent
from control_plane.domain.worker_lifecycle import is_active_worker, is_terminal_worker
from control_plane.infra.approval_repo import ApprovalRepository
from control_plane.infra.runtime_repo import (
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
    _explicit_task_branches,
    _hold_log_lock,
    _is_json_object,
    _jsonl_text,
    _lease_is_for_coordination,
    _resolve_runtime_guard_paths,
    _task_branch_matches,
    _task_worktree_name_re,
    _without_torn_audit,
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


def approved_by(task: Mapping[str, Any], agent: str) -> bool:
    """This agent is the independent reviewer whose approval covers the candidate, whoever has the seat now."""
    return (_candidate_review_authority(task) or "").strip().casefold() == agent.strip().casefold()


def evidence_of_another_commit(merge_sha: str, evidence: Mapping[str, Any]) -> str | None:
    """The deployment or operational evidence that does not name the merged commit, or None."""
    return next((key for key in MERGE_EVIDENCE
                 if key in evidence and str(evidence[key] or "").strip() != merge_sha), None)


def _is_settled_review(task: Mapping[str, Any], request: Mapping[str, Any]) -> bool:
    """A state name alone proves nothing. Require the assigned reviewer's recorded decision."""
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
    # The decision is about this delivery or about an earlier one, never a mix.
    same = [request[key] == task.get(key) for key in ("candidate_sha", "candidate_generation", "merge_sha")]
    if any(same):
        return all(same) and request["reviewer"] in (task.get("reviewer"), _candidate_review_authority(task))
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


def acceptance_transfer_block(task: Any) -> str | None:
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
    if not isinstance(task.get("candidate_branch"), str) or not task["candidate_branch"].strip():
        return "it has no recorded candidate branch"
    if collection_branch(task) is None:
        return "its recorded branch cannot be continued; the dispatcher would start another one"
    if not review_allows_current_merge(task, allow_reviewer_seat_chain=True):
        return "its review does not cover the merged candidate"
    # The seat may have moved since, but the approval belongs to the reviewer of this handoff.
    approver = _candidate_review_authority(task)
    if current_approval_id({**task, "reviewer": approver}) is None:
        return "it has no approval by its independent reviewer for this candidate generation"
    previous = task.get("previous_owners") or []
    if not isinstance(previous, list) or any(not isinstance(name, str) for name in previous):
        return "its previous_owners record is malformed"
    # A seat may have moved without previous_owners. The handoff still names the author.
    author = (task.get("candidate_review_handoff") or {}).get("owner") or task["owner"]
    if {task["reviewer"].strip().casefold(), approver.strip().casefold()} & {
            name.strip().casefold() for name in (*previous, author)}:
        return "its reviewer is a previous implementation owner"
    if approved_by(task, task["owner"]):
        return f"its owner {task['owner']} approved this candidate, and a previous owner cannot be its reviewer"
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


def transferable_acceptance(task: Any) -> bool:
    return acceptance_transfer_block(task) is None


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


@dataclass(frozen=True)
class RuntimeRuns:
    """What the dispatcher's records say about who worked, and who may still work, where."""

    own: tuple[Mapping[str, Any], ...]  # Runs of this task, and those that do not say whose they were.
    others: tuple[tuple[str, Mapping[str, Any]], ...]  # Runs of other work that may still act.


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
    runs: dict[str, list[Mapping[str, Any]]] = {}
    own, others = [], []
    for records, tracked in ((workers, True), (pruned, False)):
        for run_id, worker in records.items():
            for name in {run_id, *names_of_run(worker)}:
                runs.setdefault(name, []).append(worker)
            named = _named_tasks(worker, {})
            if named is None or task_id in named:
                own.append(worker)
                unfinished = _may_still_act(run_id, worker, task, tracked=tracked)
                if unfinished is None and worker_delivery_unverified(run_id, worker):
                    unfinished = f"worker {run_id} whose result is not recorded"
                if unfinished:
                    refuse(unfinished, named)
            elif all(_may_still_act(run_id, worker, cards.get(name) or {}, tracked=tracked) for name in named or {""}):
                others.append((run_id, worker))
    # The receipt of a run says whose card it had, also after its record is gone.
    receipts = task.get("worker_outcomes")
    for run_id, receipt in (receipts.items() if isinstance(receipts, Mapping) else ()):
        lease_id = receipt.get("lease_id") if isinstance(receipt, Mapping) else None
        for name in {run_id, str(lease_id or "").strip()} - {""}:
            runs.setdefault(name, []).append({"task_id": task_id})
    for kind, rows in (("dispatch pause", pauses), ("pending approval", pending)):
        for row in rows:
            named = _named_tasks(row, runs)
            run = str(row.get("worker_run_id") or "").strip()
            if (kind == "pending approval" and run and run not in runs
                    and (run_was_dropped(runtime, run) or has_forgotten_runs(runtime))):
                named = None  # Whose card that run had is lost, whatever the entry says.
            if named is None or task_id in named:
                refuse(kind, named)
    return RuntimeRuns(tuple(own), tuple(others))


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


def _has_uncommitted_work(worktree: Path) -> bool:
    # Explicit options: the worktree's own configuration may hide such files.
    for entry in _git(worktree, "status", "--porcelain", "-z", "--untracked-files=all",
                      "--ignore-submodules=none").split("\0"):
        if not entry:
            continue
        path = worktree / entry[3:]
        # The dispatcher links node_modules into every worktree it creates.
        if entry.startswith("?? ") and path.name == "node_modules" and path.is_symlink():
            continue
        return True
    return False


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
    return [dict(line.partition(" ")[::2] for line in block.splitlines())
            for block in _git(root, "worktree", "list", "--porcelain").split("\n\n") if block.strip()]


def second_checkout(branch: str, root: Path, worktree_root: Path) -> str | None:
    """Why the dispatcher would check this branch out again, or None.

    It continues only in a worktree under its own root, outside the reviewers'
    directory. Any other checkout stays writable beside the one it then adds.
    """
    used = [Path(entry["worktree"]).resolve() for entry in _worktrees(root)
            if entry.get("branch") == f"refs/heads/{branch}"]
    for path in used:
        if (path == root.resolve() or not path.is_relative_to(worktree_root)
                or path.is_relative_to(worktree_root / "review")):
            return f"its branch {branch} is checked out in {path}, where the new owner would not continue"
    if len(used) > 1:
        return f"its branch {branch} is checked out in {len(used)} worktrees"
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


def worktree_block(
    state: Mapping[str, Any], task: Mapping[str, Any], runs: RuntimeRuns, root: Path, worktree_root: Path,
) -> str | None:
    """Work on this task that the new owner could not see, or a place it could not have alone. None if neither."""
    task_id, branch = task["id"], collection_branch(task)
    explicit = _explicit_task_branches(task) | {branch}
    other_tasks = {str(name) for name in (
        *(row.get("id") for row in state.get("tasks") or [] if isinstance(row, Mapping)),
        *(state.get("archived_task_ids") or [])) if name and name != task_id}
    # A worktree can have been moved, detached and renamed since. Its registration stays with the run that had it.
    kept = {place for worker in runs.own for record in _launch_records(worker)
            for place in _current_places_of_worktrees(root, record)}
    places, tips = {}, []
    for entry in _worktrees(root):
        path = registered_place(Path(entry["worktree"]))
        checked_out = entry.get("branch", "").removeprefix("refs/heads/")
        if not (path in kept or _task_branch_matches(checked_out, task_id, explicit)
                or _is_task_worktree(path.name, checked_out, task_id, other_tasks)):
            continue
        if not path.is_dir():
            return f"the worktree {path} is missing but still registered, so nothing accounts for unsaved work in it"
        if path != root.resolve() and not is_registered_worktree(root, path):
            # Git would answer for the repository around it instead.
            raise SystemExit(f"Cannot verify Git worktree {path} of {task_id}: something else is in its place")
        if _has_uncommitted_work(path):
            return f"there are uncommitted changes in {path}"
        if entry.get("HEAD", "").strip("0"):
            tips.append(entry["HEAD"])
        places[_git(path, "rev-parse", "--absolute-git-dir").strip()] = path.resolve()
    refs = [name for name in _git(root, "for-each-ref", "--format=%(refname)", "refs/heads").split()
            if _task_branch_matches(name.removeprefix("refs/heads/"), task_id, explicit)]
    if refs:
        tips += _git(root, "rev-parse", *refs).split()
    # The candidate itself is merged, even after its remote branch was deleted.
    if tips and _git(root, "rev-list", "--max-count=1", *tips, "--not", task["candidate_sha"], "--remotes").strip():
        return "there are local commits that were never pushed"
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
    return second_checkout(branch, root, worktree_root)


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


def has_open_line(fd: int) -> bool:
    """Somebody left the last line of the log without its newline. Blanks alone are not a line."""
    start, line = os.fstat(fd).st_size, b""
    while start and b"\n" not in line:
        size = min(start, 65536)
        start -= size
        line = os.pread(fd, size, start) + line
    return bool(line.rpartition(b"\n")[2].strip())


def settle_log_entry(log_path: Path, entry: bytes, *, keep: bool = True) -> bool:
    """Whether the log holds this entry as a line of its own. Anything else that was written of it is gone then.

    The log says so itself, whichever call reported an error. Hold its lock. Writers
    that do not take it can append at any time, so the log is never cut or replaced:
    blanks go over the bytes of this entry only. JSON allows them in front of the next
    record, and they need no space on a full disk. Without ``keep`` a whole line goes too.
    """
    try:
        fd = os.open(log_path, os.O_RDWR)
    except FileNotFoundError:
        return False
    try:
        data = b""
        while chunk := os.pread(fd, 1 << 26, len(data)):
            data += chunk
        rows, start = [], 0
        for line in data.split(b"\n"):
            rows.append((start, line, start + len(line) < len(data)))
            start += len(line) + 1
        whole = keep and any(ended and line.strip() == entry for _, line, ended in rows)
        for start, line, ended in rows:
            at, size = line.find(entry), len(entry)
            if at < 0 and not whole and not _is_json_object(line):
                # A cut entry is the start of a line, behind blanks of an earlier one.
                text = line.lstrip(b" ")
                at, size = len(line) - len(text), len(text) - len(_without_torn_audit(text, [entry]))
            if at < 0 or not size or whole and ended and line.strip() == entry:
                continue
            # A line that has nothing else goes with its newline.
            size += ended and not (line[:at] + line[at + size:]).strip()
            while size:
                written = os.pwrite(fd, b" " * size, start + at)
                if not written:
                    raise OSError(f"short write while clearing an entry of {log_path}")
                at, size = at + written, size - written
        return whole
    finally:
        with suppress(OSError):
            os.close(fd)


class UnsettledTransfer(SystemExit):
    """Whether a transfer is complete is not known yet. The next command settles it."""


def _transfer_is_logged(status_file: Path, entry: Mapping[str, Any]) -> bool:
    log = _audit_log_path(status_file)
    with _hold_log_lock(log):
        return settle_log_entry(log, _jsonl_text(entry).encode("utf-8"))


@contextmanager
def recoverable_commit(status_file: Path, log_entry: Mapping[str, Any]) -> Iterator[None]:
    """Save a board and its log entry together, or neither, also when the disk is full by then.

    Whatever needs space is written before the board changes. The board gets a
    second name, which only has to be renamed to put it back, byte for byte. The
    log entry, which carries the ID of the transfer, is kept as well.

    Afterwards the log decides, not the error: with the whole entry in it the
    transfer has happened, and without any of it the old board comes back. If
    neither can be reached, or this process dies, the kept entry stays and
    ``finish_interrupted_transfer`` settles the transfer in the next command.
    """
    pending, former = _pending_transfer_path(status_file), _former_board_path(status_file)
    try:
        former.unlink(missing_ok=True)
        _atomic_write_sidecar(pending, [dict(log_entry)])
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
        logged = _transfer_is_logged(status_file, log_entry)
        if not logged:
            os.replace(former, status_file)
    except OSError as exc:
        raise UnsettledTransfer(
            f"The owner transfer {log_entry.get('owner_transfer_id')} is not settled: {error or exc}. "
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
    """Complete the log of a saved transfer whose command could not. Call it before the board changes again.

    The kept entry goes only once the board does not have the transfer, or the log has its whole line.
    """
    pending = _pending_transfer_path(status_file)
    if not pending.exists():
        return
    try:
        (entry,) = json.loads(pending.read_text(encoding="utf-8"))
        transfer_id = entry["owner_transfer_id"]
        logged = _transfer_is_logged(status_file, entry)
        if not logged and any(isinstance(row, Mapping) and row.get("owner_transfer_id") == transfer_id
                              for row in state.get("tasks") or []):
            append_log(entry)
            if not _transfer_is_logged(status_file, entry):
                raise OSError("the activity log did not keep its entry")
    except (OSError, ValueError, TypeError, KeyError) as exc:
        raise SystemExit(f"Cannot finish the owner transfer recorded in {pending}: {exc}") from exc
    _forget_transfer(status_file)


def prepare_owner_transfer(
    state: Mapping[str, Any], task: Mapping[str, Any], *,
    log_entry: dict[str, Any], append_log: Callable[[], None], status_file: Path, root: Path, worktree_root: Path,
) -> OwnerTransfer:
    """Refuse a task somebody still works on. ``state`` and ``task`` must stay as they were observed."""
    state_file, approval_file, _event_queue = _resolve_runtime_guard_paths(status_file, os.environ)

    def verify() -> None:
        runs = guard_idle_runtime(state, task, state_file, approval_file, status_file)
        reason = worktree_block(state, task, runs, root, worktree_root)
        if reason:
            raise SystemExit(f"Cannot transfer acceptance of {task['id']}: {reason}")

    verify()
    return OwnerTransfer(log_entry, append_log, state_file, approval_file, verify)


def guard_acceptance_transfer(
    state: Mapping[str, Any],
    task: Mapping[str, Any],
    *,
    owner: str,
    reviewer: str,
    merge_status: str,
    root: Path,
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
    reason = acceptance_transfer_block(task)
    if reason:
        refuse(reason)
    if reviewer != task["reviewer"]:
        refuse("the reviewer must stay the same")
    if owner == task["owner"]:
        refuse(f"{owner} already owns it")
    if not task_is_dispatch_eligible_for_agent({**task, "owner": owner}, owner, "owner"):
        refuse(f"{owner} is outside task eligibility")
    # The new owner becomes a previous one at the next transfer, which needs the same review.
    if approved_by(task, owner):
        refuse(f"{owner} approved this candidate, and a previous owner cannot be its reviewer")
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
    if not merge_contains_candidate(task, root):
        refuse(f"merge {task['merge_sha']} is not the merge of candidate {task['candidate_sha']}")
    branch = collection_branch(task)
    # The dispatcher and its prompt fall back to a new branch for any other name.
    if (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]*", branch)
            or _run_git(root, "check-ref-format", "--branch", branch).returncode != 0):
        refuse(f"its branch {branch} cannot be continued")

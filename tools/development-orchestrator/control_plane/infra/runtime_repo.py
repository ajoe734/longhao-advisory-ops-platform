"""Canonical runtime-state repository and migrations."""
from __future__ import annotations

from copy import deepcopy
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import threading
from typing import Any, Callable, Iterator, Mapping

try:
    import fcntl
except ImportError:  # pragma: no cover - non-POSIX fallback
    fcntl = None

from common import config_path, load_json, parse_iso_utc, utc_now, write_json, write_json_if_changed
from control_plane.domain.worker_lifecycle import (
    ACTIVE_WORKER_STATUSES,
    TERMINAL_WORKER_STATUSES,
    is_active_worker,
    is_terminal_worker,
    outcome_id,
    retire_superseded_redispatches,
    worker_event_time,
    worker_reported_outcome,
)
from control_plane.domain.dispatch_policy import claims_write_scopes
from control_plane.infra.queue_repo import load_event_queue
from control_plane.infra.task_board_repo import parse_single_object
from control_plane.infra.worktree_maintenance import _pid_is_alive


@dataclass
class _RuntimeLockState:
    lock: threading.RLock
    owner_pid: int = 0
    owner_thread_id: int | None = None
    depth: int = 0
    descriptor: int | None = None


_RUNTIME_LOCKS: dict[str, _RuntimeLockState] = {}
_RUNTIME_LOCKS_GUARD = threading.Lock()
_RUNTIME_LOCKS_PID: int = os.getpid()


def _reset_runtime_locks_after_fork() -> None:
    """Rebuild in-process locks and close inherited flock fds without unlocking."""
    global _RUNTIME_LOCKS, _RUNTIME_LOCKS_GUARD, _RUNTIME_LOCKS_PID
    for lock_state in list(_RUNTIME_LOCKS.values()):
        descriptor = lock_state.descriptor
        lock_state.descriptor = None
        lock_state.depth = 0
        lock_state.owner_thread_id = None
        if descriptor is not None:
            try:
                os.close(descriptor)
            except OSError:
                pass
    _RUNTIME_LOCKS = {}
    _RUNTIME_LOCKS_GUARD = threading.Lock()
    _RUNTIME_LOCKS_PID = os.getpid()


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_reset_runtime_locks_after_fork)


def runtime_state_lock_path(state_file: Path) -> Path:
    return state_file.with_name(f".{state_file.name}.lock")


def _runtime_lock_state(path: Path) -> _RuntimeLockState:
    global _RUNTIME_LOCKS_PID
    current_pid = os.getpid()
    if _RUNTIME_LOCKS_PID != current_pid:
        _reset_runtime_locks_after_fork()
    key = str(path.resolve())
    with _RUNTIME_LOCKS_GUARD:
        lock_state = _RUNTIME_LOCKS.get(key)
        if lock_state is None or lock_state.owner_pid != current_pid:
            lock_state = _RuntimeLockState(lock=threading.RLock(), owner_pid=current_pid)
            _RUNTIME_LOCKS[key] = lock_state
        return lock_state


@contextmanager
def runtime_state_lock(state_file: Path) -> Iterator[None]:
    """Serialize runtime state read-modify-write operations safely across threads, processes, and fork."""
    resolved = state_file.resolve()
    lock_path = runtime_state_lock_path(resolved)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    current_pid = os.getpid()
    current_tid = threading.get_ident()
    lock_state = _runtime_lock_state(lock_path)
    with lock_state.lock:
        is_reentrant = (
            lock_state.depth > 0
            and lock_state.owner_pid == current_pid
            and lock_state.owner_thread_id == current_tid
            and lock_state.descriptor is not None
        )
        if not is_reentrant:
            open_flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_CLOEXEC", 0)
            descriptor = os.open(lock_path, open_flags, 0o600)
            try:
                if fcntl is not None:
                    fcntl.flock(descriptor, fcntl.LOCK_EX)
            except BaseException:
                os.close(descriptor)
                raise
            lock_state.descriptor = descriptor
            lock_state.owner_pid = current_pid
            lock_state.owner_thread_id = current_tid
            lock_state.depth = 1
        else:
            lock_state.depth += 1
        try:
            yield
        finally:
            if os.getpid() == current_pid:
                lock_state.depth -= 1
                if lock_state.depth == 0:
                    descriptor = lock_state.descriptor
                    lock_state.descriptor = None
                    lock_state.owner_thread_id = None
                    if descriptor is not None:
                        try:
                            if fcntl is not None:
                                fcntl.flock(descriptor, fcntl.LOCK_UN)
                        finally:
                            os.close(descriptor)


class RuntimeState(dict):
    """A loaded runtime document that remembers which leases it was loaded with.

    Several processes load, change and save the same file. Without the load-time
    baseline a saver cannot tell "I removed this lease" from "I never saw it",
    and an old copy would erase a worker that started in the meantime.
    """

    def __init__(
        self, *args: Any, baseline: Mapping[str, dict[str, str]] | None = None, on_disk: bool = False, **kwargs: Any,
    ) -> None:
        super().__init__(*args, **kwargs)
        # The file existed when this state was loaded or saved, so its absence is a fault.
        self.on_disk = on_disk
        self.baseline: dict[str, dict[str, str]] = {name: dict(ids) for name, ids in (baseline or {}).items()}
        # Leases this state withdrew on purpose, with nothing left to account for.
        self.released: set[str] = set()

    def copy(self) -> RuntimeState:
        """A copy is as old as its original, so it has to know as much about the file."""
        copied = RuntimeState(self, baseline=self.baseline, on_disk=self.on_disk)
        copied.released = set(self.released)
        return copied

    __copy__ = copy


def _record_digest(record: Any) -> str:
    encoded = json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def lease_started_elsewhere(state: Mapping[str, Any], run_id: str, record: Mapping[str, Any]) -> bool:
    """Whether an on-disk lease missing from ``state`` is news to it.

    A loaded state that already saw this exact record removed it on purpose. A
    state without load history cannot have done that, so for that one every
    lease counts that someone may still act on.
    """
    if _worker_pid_alive_or_unknown(record) or record.get("delivery_phase") == "delivering":
        return True
    if not isinstance(state, RuntimeState):
        return lease_is_owed(record)
    return state.baseline.get("workers", {}).get(run_id) != _record_digest(record)


def lease_is_owed(record: Mapping[str, Any]) -> bool:
    """Whether something is still to come of a lease without a process: a report, a decision or a retry.

    A process that is gone counts as well until its exit has been dealt with.
    """
    return (
        delivery_is_unsettled(record)
        or str(record.get("status") or "").strip().lower() in {"retry_backoff", "waiting_approval", "suspended_approval"}
        or record.get("pid") is not None and is_active_worker(record)
    )


def lease_was_loaded(state: Mapping[str, Any], run_id: str) -> bool:
    """Whether the file held this lease when ``state`` was loaded or last saved."""
    return isinstance(state, RuntimeState) and run_id in state.baseline.get("workers", {})


def _record_digests(records: Any) -> dict[str, str]:
    if not isinstance(records, Mapping):
        return {}
    return {str(key): _record_digest(record) for key, record in records.items()}


def _pruned_evidence(state: Any) -> dict[str, Any]:
    maintenance = state.get("maintenance") if isinstance(state, Mapping) else None
    evidence = maintenance.get("pruned_worker_evidence") if isinstance(maintenance, Mapping) else None
    return evidence if isinstance(evidence, dict) else {}


def _queue_records(state: Any) -> dict[str, Any]:
    queue = state.get("queue") if isinstance(state, Mapping) else None
    events = queue.get("events") if isinstance(queue, Mapping) else None
    return events if isinstance(events, dict) else {}


def _state_file_path(config: dict[str, Any]) -> Path | None:
    if not isinstance(config, dict):
        return None
    paths = config.get("paths")
    if not isinstance(paths, dict) or not paths.get("state_file"):
        return None
    return config_path(config, "state_file")


def _status_file_path(config: dict[str, Any]) -> Path | None:
    paths = config.get("paths") if isinstance(config, dict) else None
    return config_path(config, "status_file") if isinstance(paths, dict) and paths.get("status_file") else None


class RuntimeStateLost(FileNotFoundError):
    """The runtime state file existed and is gone, so nobody knows which leases it held."""


class RuntimeStateIncomplete(RuntimeStateLost):
    """The runtime state file no longer has a section that held leases or their evidence."""


class RuntimeStateUnreadable(RuntimeStateLost, ValueError):
    """The runtime state file is not the one JSON object it was written as."""


def read_state_document(state_path: Path) -> dict[str, Any] | None:
    """The state file as written, or None if it is missing or empty.

    Every reader that decides about leases uses this one. ``common.load_json``
    repairs what people type by hand and takes the first of several documents;
    here that would drop the leases of the others, and the next save would make
    it final.
    """
    try:
        text = state_path.read_text(encoding="utf-8")
        if not text.strip():
            return None
        document = parse_single_object(text)
    except FileNotFoundError:
        return None
    except ValueError as exc:
        raise RuntimeStateUnreadable(
            f"runtime state file {state_path} is damaged ({exc}); nothing was changed. Restore the one JSON object it "
            "held, with every lease in it"
        ) from exc
    return document


# Where leases, the events that started them and the deliveries they still owe are recorded.
_LEASE_SECTIONS = {
    "workers": ("workers",),
    "queue.events": ("queue", "events"),
    "maintenance.pruned_worker_evidence": ("maintenance", "pruned_worker_evidence"),
}


def _lease_sections_in(document: Any) -> set[str]:
    present = set()
    for name, path in _LEASE_SECTIONS.items():
        value = document
        for key in path:
            value = value.get(key) if isinstance(value, Mapping) else None
        if isinstance(value, Mapping):
            present.add(name)
    return present


def state_file_marker_path(state_path: Path) -> Path:
    """Left beside the state file once it exists; a first start is the only time it is absent.

    It names the lease sections the file has had, so that losing one is noticed
    while a file from an older release, which never had it, still migrates.
    """
    return state_path.with_name(f".{state_path.name}.created")


def board_state_marker_path(status_file: Path) -> Path:
    """Left beside the task board, and names every state file that has held leases for it, with its sections.

    The marker beside the state file goes with it when the whole directory is
    lost, and whatever is put there instead has none. The board is what those
    leases are about, so this one stays with it.
    """
    return status_file.with_name(f".{status_file.name}.runtime-state")


def _state_file_names(state_path: Path) -> set[str]:
    # A link in the path may be what is lost, so it counts under both names.
    return {os.path.abspath(state_path), str(state_path.resolve())}


def _marked_state_files(status_file: Path) -> dict[str, set[str]] | None:
    """The state files the board's marker names and the sections each has had, or None if it cannot be read."""
    path = board_state_marker_path(status_file)
    try:
        marked = read_state_document(path)
    except (OSError, ValueError):
        return None
    if marked is None:
        return None if path.exists() else {}
    files = marked.get("state_files")
    if not isinstance(files, dict) or not all(isinstance(sections, list) for sections in files.values()):
        return None
    return {name: {str(section) for section in sections} & set(_LEASE_SECTIONS) for name, sections in files.items()}


def _sections_marked_on_board(state_path: Path, status_file: Path | None) -> set[str]:
    """What the board says this state file has had; everything, if nobody can read what it says."""
    marked = _marked_state_files(status_file) if status_file is not None else {}
    if marked is None:
        return set(_LEASE_SECTIONS)
    return set().union(*(marked.get(name, set()) for name in _state_file_names(state_path)))


def state_file_existed(state_path: Path, status_file: Path | None) -> bool:
    """Whether either marker says so; one that cannot be read does not deny it."""
    if state_file_marker_path(state_path).exists():
        return True
    if status_file is None:
        return False
    marked = _marked_state_files(status_file)
    return marked is None or bool(set(marked) & _state_file_names(state_path))


def _marked_sections(state_path: Path) -> set[str] | None:
    """The sections the marker names, or None if there is no marker or it says nothing."""
    try:
        marked = load_json(state_file_marker_path(state_path), default=None)
    except (OSError, ValueError):
        return None
    sections = marked.get("sections") if isinstance(marked, dict) else None
    return {str(name) for name in sections} & set(_LEASE_SECTIONS) if isinstance(sections, list) else None


def _mark_state_file_created(state_path: Path, document: Any, status_file: Path | None) -> None:
    marked = _marked_sections(state_path)
    sections = (marked or set()) | _sections_marked_on_board(state_path, status_file) | _lease_sections_in(document)
    try:
        if sections != marked:
            write_json(state_file_marker_path(state_path), {"sections": sorted(sections)})
        if status_file is not None and status_file.exists():
            known = _marked_state_files(status_file)
            files = {**(known or {}), **{name: sections for name in _state_file_names(state_path)}}
            if files != known:
                write_json(
                    board_state_marker_path(status_file),
                    {"state_files": {name: sorted(files[name]) for name in sorted(files)}},
                )
    except OSError:
        pass  # A read-only reader; the next load or save by the supervisor leaves it.


def missing_lease_sections(state_path: Path, document: Any, status_file: Path | None) -> list[str]:
    """Lease sections this document of ``state_path`` should have and does not.

    They count once the file has had them, by either marker. Every release that
    saved a state gave it a ``version`` and ``workers``, so those two go together
    even without a marker.
    """
    required = _marked_sections(state_path)
    if required is None:
        required = {"workers"} if state_file_marker_path(state_path).exists() else set()
    required = required | _sections_marked_on_board(state_path, status_file)
    if isinstance(document, Mapping) and document.get("version") is not None:
        required = required | {"workers"}
    return sorted(required - _lease_sections_in(document))


def _marker_paths(state_path: Path, status_file: Path | None) -> str:
    """Everything that has to go before a start counts as the first one."""
    markers = [state_file_marker_path(state_path), *([board_state_marker_path(status_file)] if status_file else [])]
    return " and ".join(map(str, markers))


def refuse_incomplete_state(state_path: Path, document: Any, status_file: Path | None) -> None:
    """Never fill a lost section in from defaults: that reads as "no lease was open"."""
    missing = missing_lease_sections(state_path, document, status_file)
    if missing:
        raise RuntimeStateIncomplete(
            f"runtime state file {state_path} has lost {', '.join(missing)}; restore it. Only after confirming that "
            f"no worker, inbox delivery or approval is outstanding, delete it together with "
            f"{_marker_paths(state_path, status_file)} and restart to begin with an empty state"
        )


def launch_record_path(state_path: Path, lease_id: str) -> Path:
    """Where the result of a launch is kept while the state file refuses it."""
    return state_path.parent / "unrecorded-launches" / f"{lease_id}.json"


def runtime_state_lost(config: dict[str, Any], state: Any = None) -> bool:
    """Whether the state file, or a lease section it had, is gone since it or ``state`` was written."""
    state_path = _state_file_path(config)
    if state_path is None:
        return False
    if _state_file_lost(state_path, _status_file_path(config), state):
        return True
    try:
        document = read_state_document(state_path)
    except (OSError, ValueError):
        return True  # Nobody can tell what it still holds.
    return document is not None and bool(missing_lease_sections(state_path, document, _status_file_path(config)))


def _state_file_lost(state_path: Path, status_file: Path | None, state: Any = None) -> bool:
    try:
        with state_path.open("rb") as handle:
            if handle.read(4096).strip():
                return False
    except FileNotFoundError:
        pass
    return (isinstance(state, RuntimeState) and state.on_disk) or state_file_existed(state_path, status_file)


def _refuse_lost_state_file(state_path: Path, status_file: Path | None, state: Any = None) -> None:
    """Never start over from nothing, or from an old copy, once leases may have been recorded."""
    if _state_file_lost(state_path, status_file, state):
        raise RuntimeStateLost(
            f"runtime state file {state_path} existed and is missing or empty; restore it. Only after confirming that "
            f"no worker, inbox delivery or approval is outstanding, delete {_marker_paths(state_path, status_file)} "
            "and restart to begin with an empty state"
        )


@contextmanager
def _state_transaction(config: dict[str, Any], state_path: Path, state: Any = None) -> Iterator[None]:
    """The state lock, taken without putting an empty directory where a lost one has to be restored."""
    if not state_path.parent.exists():
        _refuse_lost_state_file(state_path, _status_file_path(config), state)
    with runtime_state_lock(state_path):
        yield


def default_state() -> dict[str, Any]:
    return {
        "version": 6,
        "initialized_at": None,
        "last_scan_at": None,
        "watcher": {
            "task_snapshots": {},
        },
        "pending_handoff_keys": [],
        "seen_event_keys": {},
        "queue": {
            "events": {},
        },
        "workers": {},
        "approvals": {
            "last_reconciled_at": None,
        },
        "maintenance": {
            "worker_workspace_cleanup": {},
            "pruned_worker_evidence": {},
        },
        "provider_pauses": {},
        "provider_pause_schema": 3,
        "deadlock_recovery": {},
        "failure_streaks": {},
        # Reloading the runtime must not restart every unchanged evidence wait.
        "progress_streaks": {},
        "chair_reassignment_guards": {},
        "governance_escalations": {},
        "dispatch_pauses": [],
        "disk_guard": {
            "last_check_at": None,
            "last_cleanup_at": None,
            "dispatch_blocked": False,
        },
        "resource_guard": {
            "last_check_at": None,
            "memory_current_bytes": None,
            "memory_max_bytes": None,
            "memory_pressure_some_avg10": None,
        },
        "chair_review": {
            "active_review": None,
            "rotation_index": 0,
            "cooldown_until": None,
            # When the chair last looked, successfully or not. Urgency is judged
            # against this, so an already-seen signal cannot re-trigger forever.
            "last_attempt_at": None,
            "failure_streak": 0,
            "last_review_at": None,
            "last_reviewer": None,
            "last_reason": None,
            "last_decision": None,
        },
        "supervisor": {
            "pid": None,
            "started_at": None,
            "last_heartbeat_at": None,
            "lifecycle": "running",
        },
    }


def migrate_state(raw: dict[str, Any] | None) -> dict[str, Any]:
    state = deepcopy(default_state())
    if not raw:
        return state
    legacy_yields = raw.get("worker_yields") if isinstance(raw.get("worker_yields"), dict) else {}
    state.update(
        {
            k: v
            for k, v in raw.items()
            if k in state
            or k
            in {
                "queue",
                "workers",
                "approvals",
                "supervisor",
            }
        }
    )
    state.setdefault("watcher", {})
    if not isinstance(state["watcher"], dict):
        state["watcher"] = {}
    raw_watcher = raw.get("watcher") if isinstance(raw.get("watcher"), dict) else {}
    legacy_task_snapshots = raw.get("tasks") if isinstance(raw.get("tasks"), dict) else {}
    if "task_snapshots" not in raw_watcher and legacy_task_snapshots:
        state["watcher"]["task_snapshots"] = deepcopy(legacy_task_snapshots)
    else:
        state["watcher"].setdefault("task_snapshots", {})
    state.setdefault("pending_handoff_keys", [])
    state.setdefault("seen_event_keys", {})
    state.setdefault("queue", {})
    state["queue"].setdefault("events", {})
    state.setdefault("workers", {})
    state.setdefault("approvals", {})
    state["approvals"].setdefault("last_reconciled_at", None)
    state.setdefault("maintenance", {})
    state["maintenance"].setdefault("worker_workspace_cleanup", {})
    state["maintenance"].setdefault("pruned_worker_evidence", {})
    state.setdefault("provider_pauses", {})
    state["provider_pause_schema"] = 3
    if not isinstance(state.get("deadlock_recovery"), dict):
        state["deadlock_recovery"] = {}
    state.setdefault("failure_streaks", {})
    if not isinstance(state["progress_streaks"], dict):
        state["progress_streaks"] = {}
    state.setdefault("chair_reassignment_guards", {})
    state.setdefault("dispatch_pauses", [])
    state.setdefault("disk_guard", {})
    state["disk_guard"].setdefault("last_check_at", None)
    state["disk_guard"].setdefault("last_cleanup_at", None)
    state["disk_guard"].setdefault("dispatch_blocked", False)
    state.setdefault("resource_guard", {})
    state["resource_guard"].setdefault("last_check_at", None)
    state["resource_guard"].setdefault("memory_current_bytes", None)
    state["resource_guard"].setdefault("memory_max_bytes", None)
    state["resource_guard"].setdefault("memory_pressure_some_avg10", None)
    if not isinstance(state.get("chair_review"), dict):
        state["chair_review"] = {}
    state["chair_review"].setdefault("active_review", None)
    state["chair_review"].setdefault("rotation_index", 0)
    state["chair_review"].setdefault("cooldown_until", None)
    state["chair_review"].setdefault("last_attempt_at", None)
    state["chair_review"].setdefault("failure_streak", 0)
    state["chair_review"].setdefault("last_review_at", None)
    state["chair_review"].setdefault("last_reviewer", None)
    state["chair_review"].setdefault("last_reason", None)
    state["chair_review"].setdefault("last_decision", None)
    state.setdefault("supervisor", {})
    state["supervisor"].setdefault("pid", None)
    state["supervisor"].setdefault("started_at", None)
    state["supervisor"].setdefault("last_heartbeat_at", None)
    state["supervisor"].setdefault("lifecycle", "running")
    for key, pause in state.get("provider_pauses", {}).items():
        if isinstance(pause, dict):
            pause.setdefault("kind", "quota")
            pause.setdefault("schema", 3)
            pause.setdefault("scope", "lane")
            pause.setdefault("lane_id", key)
    # Version 5 stored a cooldown separately from the worker that produced it.
    # Convert that split representation into one terminal worker attempt.
    for run_id, worker in state.get("workers", {}).items():
        if not isinstance(worker, dict) or str(worker.get("status") or "").lower() != "yielded":
            continue
        task_id = str(worker.get("task_id") or "").strip()
        agent_id = str(worker.get("agent_id") or "").strip().lower()
        legacy = legacy_yields.get(f"{task_id}:{agent_id}", {})
        worker["status"] = "completed"
        worker["terminal_outcome"] = "progress"
        worker["terminal_summary"] = str(legacy.get("summary") or worker.get("notes") or "Worker reported progress.")
        worker["completed_at"] = str(legacy.get("yielded_at") or worker.get("last_event_at") or utc_now())
        worker["last_event_at"] = worker["completed_at"]
        worker["consumed_result_id"] = f"legacy-yield:{run_id}"
        worker["consumed_result_at"] = worker["completed_at"]
        resume_at = str(legacy.get("resume_at") or "").strip()
        if resume_at:
            worker["redispatch_after"] = resume_at
    state.pop("worker_yields", None)
    state.pop("quota_paused_agents", None)
    state.pop("tasks", None)
    # Retired: a parallel chair backoff that duplicated cooldown_until. Nothing
    # reads it any more, and leaving it in machine truth would invite a future
    # reader to believe it still governs anything.
    state.get("chair_review", {}).pop("failure_backoff_until", None)
    state["version"] = 6
    return state


ACTIVE_QUEUE_STATUSES = ACTIVE_WORKER_STATUSES


def _rebuild_queue_records(state: dict[str, Any], queued_events: list[dict[str, Any]]) -> None:
    valid_event_ids = [event.get("event_id") for event in queued_events if event.get("event_id")]
    queue = state.setdefault("queue", {})
    existing_records = queue.setdefault("events", {})
    queue["events"] = {
        event_id: deepcopy(existing_records.get(event_id, {"attempt_count": 0, "status": "queued"}))
        for event_id in valid_event_ids
    }

    workers = state.setdefault("workers", {})
    for event_id, record in queue["events"].items():
        related = [worker for worker in workers.values() if worker.get("queue_event_id") == event_id]
        if not related:
            continue
        latest = max(reversed(related), key=worker_event_time)
        if any(is_active_worker(worker) for worker in related):
            record["status"] = "manual_pending" if any(worker.get("status") in {"manual_pending", "waiting_approval"} for worker in related) else "started"
            continue
        if any(worker.get("status") == "failed" for worker in related):
            record["status"] = "failed"
            record["processed_at"] = latest.get("last_event_at")
            if latest.get("last_error"):
                record["error"] = latest.get("last_error")
            continue
        record["status"] = "completed"
        record["processed_at"] = latest.get("last_event_at")




_PRUNED_WORKER_EVIDENCE_LIMIT = 200
_PRUNED_EVIDENCE_TRIGGERS = (
    "workspace_root",
    "worktree_path",
    "worktree",
    "workspace",
    "cwd",
    "result_path",
    "log_path",
    "payload_path",
    "delivery_phase",
    "pid",
    "command",
    "request_snapshot",
    "write_scopes",
)
_PRUNED_EVIDENCE_FIELDS = (
    "mode",
    "role",
    "provider",
    "agent_id",
    "pid",
    "stopped_pid",
    "queue_event_id",
    "workspace_root",
    "worktree_path",
    "worktree",
    "workspace",
    "cwd",
    "workspace_git_dir",
    "workspace_registered_at",
    "task_branch",
    "base_branch",
    "result_path",
    "log_path",
    "payload_path",
    "delivery_phase",
    "parent_run_id",
    "settled_by_run_id",
    "launched_run_id",
    "expected_result_path",
    "settled_outcome",
    "consumed_result_id",
    "consumed_report_id",
    "completed_at",
    "last_event_at",
)


def _worker_pid_alive_or_unknown(worker: Mapping[str, Any]) -> bool:
    # A stopped supervisor moves the PID aside; the process may still outlive it.
    for raw_pid in (worker.get("pid"), worker.get("stopped_pid")):
        if raw_pid is None:
            continue
        try:
            pid = int(raw_pid)
        except (TypeError, ValueError):
            return True
        if _pid_is_alive(pid):
            return True
    return False


def delivery_is_unsettled(worker: Mapping[str, Any]) -> bool:
    """True when a delivery left no process whose exit could prove that it ended.

    That is a launch whose outcome was never recorded, or an inbox payload that
    someone may still act on. Neither a missing PID nor a terminal status that
    the supervisor assigned itself is evidence; only a committed receipt is.
    """
    if worker.get("delivery_phase"):
        return True
    if worker.get("pid") is not None or worker.get("settled_by_run_id") or worker.get("consumed_result_id"):
        return False
    return worker.get("mode") == "file_inbox" or str(worker.get("status") or "").strip().lower() == "manual_pending"


def mark_delivery_unsettled(worker: dict[str, Any]) -> None:
    """Keep an outstanding delivery accountable after its status turns terminal."""
    if delivery_is_unsettled(worker):
        worker.setdefault("delivery_phase", "outstanding")


def receipt_is_ending(receipt: Any, *, reviewer: bool) -> bool:
    """Whether this receipt is the last word of its run.

    ``progress`` is written in the middle of an attempt, and closing the card
    afterwards does not turn it into an ending. ``reopen`` can be how an owner
    starts. Either one counts only when the command recorded it as ``final``.
    """
    if not isinstance(receipt, Mapping):
        return False
    if receipt.get("outcome") in {"advanced", "blocked"} and (receipt.get("command") != "reopen" or reviewer):
        return True
    return receipt.get("outcome") in {"advanced", "progress"} and receipt.get("final") is True


def delivery_receipt(
    run_id: str,
    worker: Mapping[str, Any],
    task: Mapping[str, Any] | None,
) -> tuple[str, dict[str, Any]] | None:
    """The committed outcome that ends exactly this delivery, as (run id, receipt).

    A receipt counts when it carries the run id of the delivery, the run id its
    launch reported, or the lease id its environment was stamped with. The card
    and seat alone do not identify it: another attempt has the same ones.
    """
    receipts = task.get("worker_outcomes") if isinstance(task, Mapping) else None
    if not isinstance(receipts, Mapping):
        return None

    snapshot = worker.get("request_snapshot") if isinstance(worker.get("request_snapshot"), Mapping) else {}
    metadata = snapshot.get("metadata") if isinstance(snapshot.get("metadata"), Mapping) else {}

    def accepted(receipt: Any) -> bool:
        if not receipt_is_ending(receipt, reviewer=metadata.get("dispatch_role") == "reviewer"):
            return False
        # Only a dispatched process has a role; an operator closing the delivery has none.
        return not receipt.get("role") or all(
            not metadata.get(f"dispatch_{key}") or receipt.get(key) == metadata[f"dispatch_{key}"]
            for key in ("role", "agent")
        )

    own_id = str(worker.get("run_id") or run_id)
    for key in (own_id, worker.get("launched_run_id")):
        if key and accepted(receipts.get(key)):
            return str(key), dict(receipts[key])
    if worker.get("delivery_phase") == "delivering":
        for key, receipt in receipts.items():
            if accepted(receipt) and receipt.get("lease_id") == own_id:
                return str(key), dict(receipt)
    return None


def result_is_consumed(worker: Mapping[str, Any], run_id: str, reported: Mapping[str, Any]) -> bool:
    """The result file still is the one the supervisor accounted for.

    An attempt that committed its own receipt is consumed by that receipt, whose
    identity differs from the file's; the file identity is kept beside it.
    """
    return outcome_id(run_id, reported) in (worker.get("consumed_result_id"), worker.get("consumed_report_id"))


def report_agrees(settled_as: Any, reported: Mapping[str, Any]) -> bool:
    """A result file adds nothing to the receipt unless it reports a blocker or failure the receipt lacks."""
    return reported["outcome"] in {settled_as, "advanced", "progress"}


def late_result_state(worker: Mapping[str, Any]) -> str | None:
    """The result file of an attempt whose receipt arrived first: "awaited", "conflicting" or "settled".

    The CLI writes its last message after the receipt, so the file can appear at
    any later time, also after the worker record has been pruned.
    """
    expected = str(worker.get("expected_result_path") or "").strip()
    if not expected:
        return None
    try:
        os.stat(expected)
    except FileNotFoundError:
        return "awaited"
    except OSError:
        return "conflicting"
    reported = worker_reported_outcome({"result_path": expected})
    return "settled" if reported and report_agrees(worker.get("settled_outcome"), reported) else "conflicting"


def _worker_has_unresolved_deliverable(run_id: str, worker: Mapping[str, Any]) -> bool:
    if late_result_state(worker) in {"awaited", "conflicting"}:
        return True
    effective_run_id = str(worker.get("run_id") or run_id).strip()
    raw_result_path = str(worker.get("result_path") or "").strip()
    raw_log_path = str(worker.get("log_path") or "").strip()
    worker_dict = dict(worker)

    reported: dict[str, Any] | None = None
    if raw_result_path:
        result_path = Path(raw_result_path)
        if not result_path.exists():
            if not (worker.get("mode") == "antigravity" and raw_log_path and Path(raw_log_path).exists()):
                return True
        else:
            reported = worker_reported_outcome(worker_dict)
            if reported is None:
                return True
    if reported is None and worker.get("mode") == "antigravity" and raw_log_path:
        log_path = Path(raw_log_path)
        if not log_path.exists():
            return True
        reported = worker_reported_outcome({**worker_dict, "result_path": None})
        if reported is None:
            return True

    if reported is not None:
        if not effective_run_id:
            return True
        return not result_is_consumed(worker, effective_run_id, reported)
    return False


def _extract_worker_task_id(worker: Mapping[str, Any]) -> str:
    direct = str(worker.get("task_id") or "").strip()
    if direct:
        return direct
    snapshot = worker.get("request_snapshot")
    if isinstance(snapshot, Mapping):
        snap_tid = str(snapshot.get("task_id") or "").strip()
        if snap_tid:
            return snap_tid
        metadata = snapshot.get("metadata")
        if isinstance(metadata, Mapping):
            dispatch_tid = str(metadata.get("dispatch_task_id") or "").strip()
            if dispatch_tid:
                return dispatch_tid
            snap_task = metadata.get("task")
            if isinstance(snap_task, Mapping):
                nested = str(snap_task.get("id") or "").strip()
                if nested:
                    return nested
        top_task = snapshot.get("task")
        if isinstance(top_task, Mapping):
            nested = str(top_task.get("id") or "").strip()
            if nested:
                return nested
    return ""


def _extract_pruned_snapshot_slice(worker: Mapping[str, Any]) -> dict[str, Any] | None:
    snapshot = worker.get("request_snapshot")
    if not isinstance(snapshot, Mapping):
        return None
    compact: dict[str, Any] = {}
    for key in ("task_id", "reason"):
        if snapshot.get(key) is not None:
            compact[key] = snapshot.get(key)
    metadata = snapshot.get("metadata")
    if isinstance(metadata, Mapping):
        compact_meta: dict[str, Any] = {}
        for key in ("mode", "control_role", "dispatch_role", "dispatch_access", "dispatch_task_id", "dispatch_agent"):
            if metadata.get(key) is not None:
                compact_meta[key] = metadata.get(key)
        snap_task = metadata.get("task")
        if isinstance(snap_task, Mapping):
            compact_task: dict[str, Any] = {}
            for key in ("id", "write_scopes", "write_scope_version", "mutates_canonical", "task_class"):
                if key in snap_task:
                    compact_task[key] = deepcopy(snap_task.get(key))
            if compact_task:
                compact_meta["task"] = compact_task
        if compact_meta:
            compact["metadata"] = compact_meta
    top_task = snapshot.get("task")
    if isinstance(top_task, Mapping):
        compact_top: dict[str, Any] = {}
        for key in ("id", "write_scopes", "write_scope_version", "mutates_canonical", "task_class"):
            if key in top_task:
                compact_top[key] = deepcopy(top_task.get(key))
        if compact_top:
            compact["task"] = compact_top
    return compact or None


def _was_given_scopes(record: Mapping[str, Any]) -> bool:
    snapshot = record.get("request_snapshot") if isinstance(record.get("request_snapshot"), Mapping) else {}
    metadata = snapshot.get("metadata") if isinstance(snapshot.get("metadata"), Mapping) else {}
    return claims_write_scopes(metadata.get("task")) or claims_write_scopes(snapshot.get("task"))


def _is_pinned_pruned_evidence(run_id: str, record: Mapping[str, Any]) -> bool:
    return (
        _worker_pid_alive_or_unknown(record)
        # A chair wake-up without a card's scopes grants no write access, and no receipt will ever name it.
        or (delivery_is_unsettled(record) and (record.get("role") != "chair" or _was_given_scopes(record)))
        or _worker_has_unresolved_deliverable(run_id, record)
    )


def record_pruned_worker_evidence(state: dict[str, Any], run_id: str, worker: dict[str, Any]) -> None:
    """Leave the accountable part of a worker record behind when the record is dropped."""
    task_id = _extract_worker_task_id(worker)
    if not task_id and not _is_pinned_pruned_evidence(run_id, worker):
        return
    if not any(worker.get(key) for key in _PRUNED_EVIDENCE_TRIGGERS):
        return
    record: dict[str, Any] = {
        "run_id": str(worker.get("run_id") or run_id).strip() or run_id,
        "status": str(worker.get("status") or "").strip().lower(),
    }
    if task_id:
        record["task_id"] = task_id
    for key in _PRUNED_EVIDENCE_FIELDS:
        value = worker.get(key)
        if value is not None:
            record[key] = value
    compact_snapshot = _extract_pruned_snapshot_slice(worker)
    if compact_snapshot is not None:
        record["request_snapshot"] = compact_snapshot
    if "write_scopes" in worker and worker.get("write_scopes") is not None:
        record["write_scopes"] = deepcopy(worker.get("write_scopes"))
    command = worker.get("command")
    if isinstance(command, list):
        command_dirs = [
            str(command[index + 1]).strip()
            for index in range(len(command) - 1)
            if command[index] == "-C" and str(command[index + 1] or "").strip()
        ]
        if command_dirs:
            record["command_dirs"] = command_dirs
    maintenance = state.setdefault("maintenance", {})
    evidence = maintenance.setdefault("pruned_worker_evidence", {})
    if not isinstance(evidence, dict):
        evidence = {}
        maintenance["pruned_worker_evidence"] = evidence
    evidence[run_id] = record
    maintenance["pruned_worker_evidence"] = _bounded_evidence(evidence)


def _bounded_evidence(evidence: dict[str, Any]) -> dict[str, Any]:
    """Evict only settled evidence, oldest first, once past the limit."""
    if len(evidence) <= _PRUNED_WORKER_EVIDENCE_LIMIT:
        return evidence
    pinned = {
        rid: rec
        for rid, rec in evidence.items()
        if isinstance(rec, Mapping) and _is_pinned_pruned_evidence(rid, rec)
    }
    evictable = sorted(
        ((rid, rec) for rid, rec in evidence.items() if rid not in pinned),
        key=lambda item: str(
            (item[1] or {}).get("completed_at")
            or (item[1] or {}).get("last_event_at")
            or ""
        ),
    )
    keep_evictable = max(0, _PRUNED_WORKER_EVIDENCE_LIMIT - len(pinned))
    kept = dict(pinned)
    if keep_evictable > 0:
        kept.update(dict(evictable[-keep_evictable:]))
    return kept


def retain_evicted_workers(state: dict[str, Any], before: Mapping[str, Any]) -> None:
    """Account for the records a history limit just dropped from ``state``.

    A process that is still running keeps its full record; anything else leaves
    the same evidence as an ordinary prune.
    """
    workers = state.setdefault("workers", {})
    for run_id, worker in before.items():
        if run_id in workers or not isinstance(worker, dict):
            continue
        if _worker_pid_alive_or_unknown(worker):
            workers[run_id] = worker
        else:
            record_pruned_worker_evidence(state, run_id, worker)


def prune_worker_records(state: dict[str, Any]) -> None:
    queue_events = state.setdefault("queue", {}).setdefault("events", {})
    workers = state.setdefault("workers", {})
    # Old snapshots can contain several waits. Retire stale ones even when
    # an outstanding queue event keeps the corresponding worker in history.
    retire_superseded_redispatches(workers)
    now = datetime.now(timezone.utc)
    keep: dict[str, Any] = {}
    for run_id, worker in workers.items():
        status = str(worker.get("status") or "")
        event_id = worker.get("queue_event_id")
        if is_active_worker(worker):
            keep[run_id] = worker
            continue
        if isinstance(worker, Mapping) and _worker_pid_alive_or_unknown(worker):
            keep[run_id] = worker
            continue
        if status == "completed" and str(worker.get("redispatch_after") or "").strip():
            resume_at = parse_iso_utc(worker.get("redispatch_after"))
            if resume_at is not None and resume_at > now:
                keep[run_id] = worker
                continue
        if event_id and event_id in queue_events and queue_events[event_id].get("status") not in {"completed", "failed", "done"}:
            keep[run_id] = worker
            continue
        # Drop terminal workers once the queue event is settled, or the task itself is already terminal.
        if status in TERMINAL_WORKER_STATUSES:
            if isinstance(worker, dict):
                record_pruned_worker_evidence(state, run_id, worker)
            continue
        keep[run_id] = worker
    state["workers"] = keep


def load_runtime_state(config: dict[str, Any]) -> dict[str, Any]:
    state_path = config_path(config, "state_file")
    raw = read_state_document(state_path)
    on_disk = raw is not None
    if on_disk:
        refuse_incomplete_state(state_path, raw, _status_file_path(config))
        _mark_state_file_created(state_path, raw, _status_file_path(config))
    else:
        _refuse_lost_state_file(state_path, _status_file_path(config))
    raw = raw if on_disk else default_state()
    baseline = {
        "workers": _record_digests(raw.get("workers") if isinstance(raw, Mapping) else None),
        "evidence": _record_digests(_pruned_evidence(raw)),
        "queue": _record_digests(_queue_records(raw)),
    }
    state = RuntimeState(migrate_state(raw), baseline=baseline, on_disk=on_disk)
    queued_events = load_event_queue(config)
    _rebuild_queue_records(state, queued_events)

    valid_pending_event_ids = set(state.setdefault("queue", {}).setdefault("events", {}))
    workers = state.setdefault("workers", {})
    stale_manual_workers = [
        run_id
        for run_id, worker in workers.items()
        if worker.get("status") == "manual_pending"
        and worker.get("queue_event_id") not in valid_pending_event_ids
        and not (isinstance(worker, Mapping) and _worker_pid_alive_or_unknown(worker))
    ]
    for run_id in stale_manual_workers:
        popped = workers.pop(run_id, None)
        if isinstance(popped, dict):
            record_pruned_worker_evidence(state, run_id, popped)

    prune_worker_records(state)
    return state


def prune_expired_reassignment_guards(state: dict[str, Any]) -> None:
    """Drop expired entries from ``state["chair_reassignment_guards"]``.

    Each guard carries an ``expires_at`` and ``chair_reassignment_guard_active``
    already treats an expired guard as inactive (and pops it on access). But
    guards for tasks that are never accessed again (e.g. completed tasks) linger
    forever — 110 of 122 guards observed pointing at month-old done tasks during
    the 2026-05-31 incident, ~21 KB of pure dead weight in state.json. Pruning
    them eagerly here keeps state.json under the 256 KB worker Read cap when
    several workers are active at once. Only provably-expired guards are dropped;
    unparseable/missing ``expires_at`` is kept conservatively. See
    feedback_ai_status_handoff_bloat.
    """
    guards = state.get("chair_reassignment_guards")
    if not isinstance(guards, dict) or not guards:
        return
    now = datetime.now(timezone.utc)
    kept: dict[str, Any] = {}
    for key, guard in guards.items():
        expires_at = guard.get("expires_at") if isinstance(guard, dict) else None
        if expires_at:
            try:
                parsed = datetime.fromisoformat(str(expires_at).replace("Z", "+00:00"))
                if parsed.tzinfo is None:
                    parsed = parsed.replace(tzinfo=timezone.utc)
                if parsed < now:
                    continue
            except ValueError:
                pass
        kept[key] = guard
    state["chair_reassignment_guards"] = kept


def _slim_worker_for_digest(worker: dict[str, Any]) -> dict[str, Any]:
    snapshot = worker.get("request_snapshot") or {}
    return {
        "status": worker.get("status"),
        "task_id": worker.get("task_id"),
        "provider": worker.get("provider"),
        "agent_id": worker.get("agent_id"),
        "reason": snapshot.get("reason"),
        "mode": worker.get("mode"),
        "last_event_at": worker.get("last_event_at"),
        "last_error_kind": worker.get("last_error_kind"),
        "last_error_summary": worker.get("last_error_summary"),
        "attempt_count": worker.get("attempt_count"),
        "retry_count": worker.get("retry_count"),
        "queue_event_id": worker.get("queue_event_id"),
    }


def state_digest_path(config: dict[str, Any]):
    return config_path(config, "state_file").parent / "state-digest.json"


def build_state_digest(state: dict[str, Any]) -> dict[str, Any]:
    """Chair-scoped slim view of runtime state.

    The chair/coordination worker reads runtime state only to decide provider
    pauses, reassignments, and dispatch readiness. The full state.json carries
    fat, chair-irrelevant payloads — per-worker ``request_snapshot`` /
    ``command`` / ``metadata`` (~27 KB each, all retry/resume-critical so they
    cannot be dropped from state.json itself), ``seen_event_keys``, and the
    ``tasks`` mirror — that push it past the 256 KB worker Read cap under
    concurrent dispatch. This digest keeps only the decision-relevant slices and
    slims worker records, so the chair read stays bounded regardless of how many
    workers are active. See feedback_ai_status_handoff_bloat.
    """
    workers = state.get("workers") or {}
    return {
        "version": state.get("version"),
        "generated_at": utc_now(),
        "last_scan_at": state.get("last_scan_at"),
        "note": "Chair-scoped digest of state.json (slim workers; watcher cursor and seen_event_keys omitted). Tasks live in ai-status.json.",
        "provider_pauses": state.get("provider_pauses", {}),
        "resource_guard": state.get("resource_guard", {}),
        "failure_streaks": state.get("failure_streaks", {}),
        "dispatch_pauses": state.get("dispatch_pauses", []),
        "chair_reassignment_guards": state.get("chair_reassignment_guards", {}),
        "chair_review": state.get("chair_review", {}),
        "supervisor": state.get("supervisor", {}),
        "approvals": state.get("approvals", {}),
        "workers": {run_id: _slim_worker_for_digest(worker) for run_id, worker in workers.items() if isinstance(worker, dict)},
    }


def write_state_digest(config: dict[str, Any], state: dict[str, Any]) -> None:
    write_json_if_changed(state_digest_path(config), build_state_digest(state))


def _read_disk_state(state_path: Path, status_file: Path | None) -> dict[str, Any] | None:
    loaded = read_state_document(state_path)
    if loaded is not None:
        refuse_incomplete_state(state_path, loaded, status_file)
    return loaded


def _latest_state(config: dict[str, Any], state_path: Path, fallback: dict[str, Any]) -> RuntimeState:
    """The current document as a state of its own, for a targeted change under the lock."""
    disk = _read_disk_state(state_path, _status_file_path(config))
    if disk is None:
        _refuse_lost_state_file(state_path, _status_file_path(config), fallback)
    source = disk if disk is not None else fallback
    baseline = {
        "workers": _record_digests(source.get("workers")),
        "evidence": _record_digests(_pruned_evidence(source)),
        "queue": _record_digests(_queue_records(source)),
    }
    return RuntimeState(migrate_state(source), baseline=baseline)


def _merge_lease_records(
    mine: Mapping[str, Any],
    disk: Mapping[str, Any],
    baseline: Mapping[str, str] | None,
    released: set[str],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Three-way merge by record; returns (records to write, records dropped from disk)."""
    known = baseline or {}
    merged: dict[str, Any] = {}
    for key, record in mine.items():
        theirs = disk.get(key)
        unchanged = key in known and _record_digest(record) == known[key]
        if theirs is None:
            # Someone else settled or replaced a record this state had loaded. Whatever
            # this copy changed in it since is about a lease that no longer exists.
            if key not in known or _record_is_live(record):
                merged[key] = record
        elif unchanged:
            merged[key] = theirs
        elif _record_digest(theirs) != known.get(key) and (
            ((_record_is_live(theirs) or _is_launching(theirs)) and not _record_is_live(record))
            or (baseline is not None and is_terminal_worker(theirs) and is_active_worker(record))
        ):
            # Both changed it. A process the other side started outranks this copy,
            # and a finished attempt stays finished.
            merged[key] = theirs
        else:
            merged[key] = record
    dropped: dict[str, Any] = {}
    for key, theirs in disk.items():
        if key in merged or key in released:
            continue
        if key in mine:
            dropped[key] = theirs
        elif baseline is not None and known.get(key) == _record_digest(theirs):
            # Loaded, then removed by this state. A running process outranks that.
            if _record_is_live(theirs):
                merged[key] = theirs
            else:
                dropped[key] = theirs
        elif baseline is not None or not isinstance(theirs, Mapping) or (
            _record_is_live(theirs) or lease_is_owed(theirs)
        ):
            # Not loaded, or changed since: another writer's lease. A document built
            # from scratch has no history, so it only yields to what is still going on or owed.
            merged[key] = theirs
        else:
            dropped[key] = theirs
    return merged, dropped


_SETTLED_QUEUE_STATUSES = {"completed", "failed", "done"}


def _queue_record_is_settled(record: Any) -> bool:
    return isinstance(record, Mapping) and record.get("status") in _SETTLED_QUEUE_STATUSES


def _merge_queue_records(state: dict[str, Any], migrated: dict[str, Any], disk: Mapping[str, Any]) -> None:
    """Keep what other writers recorded about queue events this copy did not know about.

    An event another writer settled stays settled, or this copy would deliver it
    again. Only a state that had seen it settled can queue it once more.
    """
    known = state.baseline.get("queue", {}) if isinstance(state, RuntimeState) else {}
    mine = _queue_records(migrated)
    merged = dict(mine)
    for event_id, theirs in _queue_records(disk).items():
        if known.get(event_id) == _record_digest(theirs):
            continue
        if event_id not in mine:
            if isinstance(state, RuntimeState):
                merged[event_id] = theirs
        elif known.get(event_id) == _record_digest(mine[event_id]) or (
            _queue_record_is_settled(theirs) and not _queue_record_is_settled(mine[event_id])
        ):
            merged[event_id] = theirs
    if merged != mine:
        migrated["queue"] = {**migrated["queue"], "events": merged}


def _is_launching(record: Any) -> bool:
    return isinstance(record, Mapping) and record.get("delivery_phase") == "delivering"


def _record_is_live(record: Any) -> bool:
    return isinstance(record, Mapping) and _worker_pid_alive_or_unknown(record)


def _merge_disk_leases(state: dict[str, Any], migrated: dict[str, Any], disk: Mapping[str, Any]) -> None:
    """Carry the leases and evidence other writers persisted into ``migrated``."""
    baseline = state.baseline if isinstance(state, RuntimeState) else None
    released = state.released if isinstance(state, RuntimeState) else set()
    disk_workers = disk.get("workers") if isinstance(disk.get("workers"), Mapping) else {}
    disk_evidence = _pruned_evidence(disk)
    workers, dropped = _merge_lease_records(
        migrated.get("workers") or {},
        disk_workers,
        baseline.get("workers", {}) if baseline is not None else None,
        released,
    )
    mine = _pruned_evidence(migrated)
    known = baseline.get("evidence", {}) if baseline is not None else {}
    loaded = {*known, *(baseline.get("workers", {}) if baseline is not None else ())}
    evidence = {
        # Loaded, and on file neither here nor as a worker any more: only what was
        # settled is ever evicted, so this copy's version of it is out of date.
        run_id: record for run_id, record in mine.items()
        if run_id not in loaded or run_id in disk_evidence or run_id in disk_workers or _record_is_live(record)
    }
    for run_id, record in disk_evidence.items():
        if run_id in mine:
            # An end another writer accounted for stays accounted for.
            if known.get(run_id) == _record_digest(mine[run_id]) or (
                delivery_is_unsettled(mine[run_id]) and not delivery_is_unsettled(record)
            ):
                evidence[run_id] = record
        elif run_id not in released and known.get(run_id) != _record_digest(record):
            evidence[run_id] = record
    migrated["workers"] = workers
    if evidence != mine:
        maintenance = dict(migrated.get("maintenance") or {})
        maintenance["pruned_worker_evidence"] = _bounded_evidence(evidence)
        migrated["maintenance"] = maintenance
    for run_id, worker in dropped.items():
        if isinstance(worker, dict) and run_id not in evidence and _is_pinned_pruned_evidence(run_id, worker):
            # record_pruned_worker_evidence writes in place; do not touch the caller's section.
            maintenance = dict(migrated.get("maintenance") or {})
            maintenance["pruned_worker_evidence"] = dict(_pruned_evidence(migrated))
            migrated["maintenance"] = maintenance
            record_pruned_worker_evidence(migrated, run_id, worker)


def save_runtime_state(config: dict[str, Any], state: dict[str, Any]) -> None:
    """Persist ``state`` without erasing leases it was never told about.

    Every saver goes through here, including operator tools holding a copy that
    is minutes old, so the merge belongs here and not in the callers. A copy may
    create the file once; it cannot stand in for one that went missing.
    """
    lost = set(_LEASE_SECTIONS) - _lease_sections_in(state) if isinstance(state, RuntimeState) else set()
    if lost:  # The merge would read it as "removed on purpose".
        raise RuntimeStateIncomplete(f"this copy of the runtime state has lost {', '.join(sorted(lost))}; load it again")
    prune_expired_reassignment_guards(state)
    migrated = migrate_state(state)
    state_path = _state_file_path(config)
    if state_path is None:
        return
    with _state_transaction(config, state_path, state):
        disk = _read_disk_state(state_path, _status_file_path(config))
        if disk is None:
            _refuse_lost_state_file(state_path, _status_file_path(config), state)
        else:
            _merge_disk_leases(state, migrated, disk)
            _merge_queue_records(state, migrated, disk)
        # Called unconditionally on every tick, not only when something changed, so
        # an unchanged document must cost nothing. See write_json_if_changed.
        write_json_if_changed(state_path, migrated)
        _mark_state_file_created(state_path, migrated, _status_file_path(config))
        write_state_digest(config, migrated)
    if isinstance(state, RuntimeState):
        state.on_disk = True
        _advance_baseline(state, "workers", state.get("workers") or {}, migrated["workers"])
        _advance_baseline(state, "evidence", _pruned_evidence(state), _pruned_evidence(migrated))
        _advance_baseline(state, "queue", _queue_records(state), _queue_records(migrated))


def _advance_baseline(state: RuntimeState, name: str, mine: Mapping[str, Any], written: Mapping[str, Any]) -> None:
    """After a save, "unchanged" means unchanged since what this state just wrote."""
    baseline = state.baseline.setdefault(name, {})
    for key, record in mine.items():
        digest = _record_digest(record)
        if key in written and _record_digest(written[key]) == digest:
            baseline[key] = digest
        elif key not in written:  # The file no longer has it; saving again must not bring it back.
            baseline.setdefault(key, digest)
    for key in [key for key in baseline if key not in mine and key not in written]:
        del baseline[key]


def _merge_seen_event_keys(
    existing: Mapping[str, Any],
    incoming: Mapping[str, Any],
    *,
    max_entries: int,
) -> dict[str, Any]:
    merged: dict[str, Any] = dict(existing)
    for key, value in incoming.items():
        if key not in merged:
            merged[key] = value
            continue
        prev = merged[key]
        prev_dt = parse_iso_utc(prev)
        new_dt = parse_iso_utc(value)
        if prev_dt is not None and new_dt is not None:
            if new_dt >= prev_dt:
                merged[key] = value
        elif str(value or "") >= str(prev or ""):
            merged[key] = value
    if max_entries > 0 and len(merged) > max_entries:
        ordered = sorted(merged.items(), key=lambda item: str(item[1] or ""))
        merged = dict(ordered[-max_entries:])
    return merged


def save_watcher_state(
    config: dict[str, Any],
    watcher_state: dict[str, Any],
    *,
    max_seen_events: int = 2000,
    save_fn: Callable[[dict[str, Any], dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Persist only watcher-owned fields without clobbering concurrent leases or runtime state."""
    writer = save_fn or save_runtime_state
    state_path = _state_file_path(config)
    if state_path is None:
        writer(config, watcher_state)
        return watcher_state
    with _state_transaction(config, state_path, watcher_state):
        raw_disk = _read_disk_state(state_path, _status_file_path(config))
        if raw_disk is None:
            writer(config, watcher_state)
            return watcher_state
        disk_state = migrate_state(raw_disk)
        disk_state["initialized_at"] = disk_state.get("initialized_at") or watcher_state.get("initialized_at")
        disk_state["last_scan_at"] = watcher_state.get("last_scan_at")
        watcher_section = watcher_state.get("watcher") if isinstance(watcher_state.get("watcher"), dict) else {}
        disk_state.setdefault("watcher", {})["task_snapshots"] = deepcopy(
            watcher_section.get("task_snapshots") or {}
        )
        disk_state.pop("tasks", None)
        disk_state["pending_handoff_keys"] = deepcopy(watcher_state.get("pending_handoff_keys") or [])
        disk_seen = disk_state.get("seen_event_keys") if isinstance(disk_state.get("seen_event_keys"), Mapping) else {}
        incoming_seen = (
            watcher_state.get("seen_event_keys")
            if isinstance(watcher_state.get("seen_event_keys"), Mapping)
            else {}
        )
        disk_state["seen_event_keys"] = _merge_seen_event_keys(
            disk_seen,
            incoming_seen,
            max_entries=max_seen_events,
        )
        writer(config, disk_state)
        return disk_state


def persist_worker_lease(
    config: dict[str, Any],
    state: dict[str, Any],
    run_id: str,
    worker_record: dict[str, Any],
    *,
    replace_run_id: str | None = None,
    clear_pause_task_id: str | None = None,
    save_fn: Callable[[dict[str, Any], dict[str, Any]], None] | None = None,
) -> None:
    """Persist a single worker lease under lock without overwriting unrelated disk state."""
    writer = save_fn or save_runtime_state
    state_path = _state_file_path(config)
    if state_path is None:
        return
    with _state_transaction(config, state_path, state):
        disk_state = _latest_state(config, state_path, state)
        workers = disk_state.setdefault("workers", {})
        if replace_run_id and replace_run_id != run_id:
            workers.pop(replace_run_id, None)
            disk_state.released.add(replace_run_id)
        workers[run_id] = deepcopy(worker_record)
        if clear_pause_task_id:
            clear_dispatch_pause(disk_state, task_id=clear_pause_task_id, worker_run_id=run_id)
        writer(config, disk_state)


def release_worker_lease(
    config: dict[str, Any],
    state: dict[str, Any],
    run_id: str,
    *,
    save_fn: Callable[[dict[str, Any], dict[str, Any]], None] | None = None,
) -> None:
    """Remove a provisionally reserved worker lease after an explicit delivery failure."""
    writer = save_fn or save_runtime_state
    state_path = _state_file_path(config)
    if state_path is None:
        return
    with _state_transaction(config, state_path, state):
        disk_state = _latest_state(config, state_path, state)
        disk_state.setdefault("workers", {}).pop(run_id, None)
        disk_state.released.add(run_id)
        writer(config, disk_state)


def queue_event_record(state: dict[str, Any], event_id: str) -> dict[str, Any]:
    queue = state.setdefault("queue", {})
    events = queue.setdefault("events", {})
    record = events.setdefault(event_id, {"attempt_count": 0, "status": "queued"})
    return record


def upsert_dispatch_pause(state: dict[str, Any], pause: dict[str, Any]) -> None:
    task_id = str(pause.get("task_id") or "").strip()
    worker_run_id = str(pause.get("worker_run_id") or "").strip()
    provider = str(pause.get("provider") or "").strip()
    pauses = state.setdefault("dispatch_pauses", [])
    for index, current in enumerate(pauses):
        if (
            str(current.get("task_id") or "") == task_id
            and str(current.get("worker_run_id") or "") == worker_run_id
            and str(current.get("provider") or "") == provider
        ):
            pauses[index] = deepcopy(pause)
            break
    else:
        pauses.append(deepcopy(pause))


def clear_dispatch_pause(state: dict[str, Any], *, task_id: str | None = None, worker_run_id: str | None = None) -> None:
    pauses = state.setdefault("dispatch_pauses", [])
    state["dispatch_pauses"] = [
        pause
        for pause in pauses
        if not (
            (task_id is None or str(pause.get("task_id") or "") == str(task_id))
            and (worker_run_id is None or str(pause.get("worker_run_id") or "") == str(worker_run_id))
        )
    ]

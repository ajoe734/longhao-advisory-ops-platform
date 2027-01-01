"""Canonical runtime-state repository and migrations."""
from __future__ import annotations

from copy import deepcopy
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import threading
from typing import Any, Callable, ContextManager, Iterator, Mapping

try:
    import fcntl
except ImportError:  # pragma: no cover - non-POSIX fallback
    fcntl = None

from common import atomic_write_text, config_path, parse_iso_utc, utc_now, write_json, write_json_if_changed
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
from control_plane.domain.dispatch_policy import (
    card_of_lease, cards_of_lease, claims_write_scopes, lease_fault, task_given_to,
)
from control_plane.infra.approval_repo import default_approval_state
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
        # Runs a dispatch starts with this very save. No other save brings back a run that ended.
        self.opened: set[str] = set()

    def copy(self) -> RuntimeState:
        """A copy is as old as its original, so it has to know as much about the file."""
        copied = RuntimeState(self, baseline=self.baseline, on_disk=self.on_disk)
        copied.released = set(self.released)
        copied.opened = set(self.opened)
        return copied

    __copy__ = copy


def _record_digest(record: Any) -> str:
    encoded = json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _lease_digest(record: Any) -> str:
    """What a lease says, without what only the saves add to it, and without the name it is on file under."""
    if isinstance(record, Mapping):
        record = {key: value for key, value in record.items() if key not in (_WORKTREE_MARKS, _LEASE_CHANGES, "run_id")}
        if card_of_lease(record):
            record["task_id"] = card_of_lease(record)
    return _record_digest(record)


def lease_started_elsewhere(state: Mapping[str, Any], run_id: str, record: Mapping[str, Any]) -> bool:
    """Whether an on-disk lease missing from ``state`` is news to it.

    A loaded state that already saw this exact record removed it on purpose. A
    state without load history cannot have done that, so for that one every
    lease counts that someone may still act on.
    """
    if worker_pid_alive_or_unknown(record) or record.get("delivery_phase") == "delivering":
        return True
    if not isinstance(state, RuntimeState):
        return lease_is_owed(record)
    return state.baseline.get("workers", {}).get(run_id) != _lease_digest(record)


def lease_is_owed(record: Mapping[str, Any]) -> bool:
    """Whether something is still to come of a lease without a process: a report, a decision, a retry or its end.

    A run goes on working under its lease until that says it ended, and its
    PID may never have been recorded.
    """
    return delivery_is_unsettled(record) or not is_terminal_worker(record)


_APPROVAL_IDENTIFIERS = ("approval_id", "worker_run_id", "task_id")


def read_approvals(config: dict[str, Any], *, complete: bool = False) -> dict[str, list[dict[str, Any]]]:
    """The approval queue as written; raises ``ValueError`` if it can be read in more than one way.

    ``load_approval_state`` repairs what it can and takes the last of two equal
    keys, so it can miss a request that is still open. ``complete`` also refuses
    a file that is missing, blank or without one of its sections, which says
    nothing about what was in it. Identifiers come back without blanks around them.
    """
    approvals, intact = read_approval_snapshot(config)
    if complete and not intact:
        raise ValueError("approval queue is missing pending or history")
    return approvals


def read_approval_snapshot(config: dict[str, Any]) -> tuple[dict[str, list[dict[str, Any]]], bool]:
    """Return records and section presence from the same read, even across queue replacement."""
    try:
        text = config_path(config, "approval_queue").read_text(encoding="utf-8")
    except FileNotFoundError:
        text = ""
    document = parse_single_object(text) if text.strip() else {}
    approvals: dict[str, list[dict[str, Any]]] = {}
    for section in ("pending", "history"):
        items = document.get(section, [])
        if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
            raise ValueError(f"approval queue section {section} is not a list of records")
        for item in items:
            for key in _APPROVAL_IDENTIFIERS:
                if not isinstance(item.get(key), (str, type(None))):
                    raise ValueError(f"approval queue: {key} {item.get(key)!r} is not text")
        approvals[section] = [
            {
                **item, "recorded_approval_id": item.get("approval_id"),
                **{key: (item.get(key) or "").strip() for key in _APPROVAL_IDENTIFIERS},
            } for item in items
        ]
    return approvals, "pending" in document and "history" in document


def lease_is_orphaned(
    record: Mapping[str, Any], queued_event_ids: set[str], pending: list[dict[str, Any]], *, run_id: str,
) -> bool:
    """Losing the wake event does not cancel a process, a delivery or its request for approval."""
    event_id = str(record.get("queue_event_id") or "")
    names = names_of_run(record) | {run_id}
    return (
        bool(event_id) and event_id not in queued_event_ids
        and is_active_worker(record)
        and not worker_pid_alive_or_unknown(record)
        and not delivery_is_unsettled(record)
        and str(record.get("status")).strip().lower() not in {"waiting_approval", "suspended_approval"}
        and not any(item["worker_run_id"] in names for item in pending)
    )


def orphaned_leases(config: dict[str, Any], workers: Mapping[str, Any]) -> set[str]:
    # Check exit first. The worker can ask right up to its last instruction.
    candidates = {
        key: record for key, record in workers.items()
        if isinstance(record, Mapping) and record.get("queue_event_id") and not worker_pid_alive_or_unknown(record)
    }
    if not candidates:
        return set()
    queued = {str(event.get("event_id") or "") for event in load_event_queue(config)}
    try:
        pending = read_approvals(config, complete=True)["pending"] if config.get("paths", {}).get("approval_queue") else []
    except (OSError, ValueError):
        return set()
    return {key for key, record in candidates.items() if lease_is_orphaned(record, queued, pending, run_id=key)}


def lease_was_loaded(state: Mapping[str, Any], run_id: str) -> bool:
    """Whether the file held this lease when ``state`` was loaded or last saved."""
    return isinstance(state, RuntimeState) and run_id in state.baseline.get("workers", {})


def _record_digests(records: Any, digest: Callable[[Any], str] = _record_digest) -> dict[str, str]:
    if not isinstance(records, Mapping):
        return {}
    return {str(key): digest(record) for key, record in records.items()}


def _pruned_evidence(state: Any) -> dict[str, Any]:
    maintenance = state.get("maintenance") if isinstance(state, Mapping) else None
    evidence = maintenance.get("pruned_worker_evidence") if isinstance(maintenance, Mapping) else None
    return evidence if isinstance(evidence, dict) else {}


def _run_mark(run_id: str) -> str:
    """How the list of ended runs names one; that is all it takes to know it again."""
    return hashlib.sha256(run_id.encode("utf-8")).hexdigest()[:16]


def _ended_runs(state: Any) -> list[str]:
    maintenance = state.get("maintenance") if isinstance(state, Mapping) else None
    ended = maintenance.get("ended_runs") if isinstance(maintenance, Mapping) else None
    if isinstance(ended, list):
        return [str(mark) for mark in ended]
    # An older release kept leases without this list, and nobody can say which ones it has dropped.
    return [_OLDER_RUNS] if isinstance(state, Mapping) and state.get("workers") is not None else []


def _ended_on_file(disk: Mapping[str, Any]) -> Callable[[str], bool]:
    """Whether a run that is not on file as a lease has ended.

    Once the list is full it has forgotten some of them, so then every run it
    does not name may be one, and only a dispatch can say otherwise.
    """
    marks = set(_ended_runs(disk))
    evidence = _pruned_evidence(disk)
    forgets = has_forgotten_runs(disk)
    return lambda run_id: forgets or run_id in evidence or _run_mark(run_id) in marks


def run_ended_on_file(config: dict[str, Any], run_id: str) -> bool:
    """Whether the state file says that this run ended, or may have forgotten that it did; call for one that is no lease there."""
    state_path = _state_file_path(config)
    disk = _read_disk_state(state_path, _status_file_path(config)) if state_path is not None else None
    return disk is not None and _ended_on_file(disk)(run_id)


def has_forgotten_runs(disk: Mapping[str, Any]) -> bool:
    """Whether a run that ended may be missing from the list of those that did."""
    ended = set(_ended_runs(disk))
    return _OLDER_RUNS in ended or len(ended) >= _ENDED_RUNS_LIMIT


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
    """The runtime state file lacks a section that held leases, or leases that were written to it since."""


class RuntimeStateUnmarked(RuntimeStateLost):
    """Nothing beside the runtime state file could be made to tell this save from an older copy."""


class RunAlreadyKnown(RuntimeStateLost):
    """A lease can only be opened for a run nobody has heard of; any other one goes on, or is over."""


class LeaseRefused(RuntimeStateLost):
    """What was checked before a lease was to be taken does not hold any more; ``reason`` is why nothing was recorded."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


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


# Where leases, the events that started them, the deliveries they still owe and unanswered handoffs are recorded.
_LEASE_SECTIONS = {
    "workers": ("workers",),
    "queue.events": ("queue", "events"),
    "maintenance.pruned_worker_evidence": ("maintenance", "pruned_worker_evidence"),
    "pending_handoff_keys": ("pending_handoff_keys",),
}


def _lease_sections_in(document: Any) -> set[str]:
    present = set()
    for name, path in _LEASE_SECTIONS.items():
        value = document
        for key in path:
            value = value.get(key) if isinstance(value, Mapping) else None
        # Handoffs of another kind than a list are there; what they say is for the transfer to refuse.
        if isinstance(value, Mapping) or name == "pending_handoff_keys" and value is not None:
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


def _marker_document(path: Path) -> dict[str, Any]:
    """What a marker says; nothing if there is none or it cannot be read."""
    try:
        return read_state_document(path) or {}
    except (OSError, ValueError):
        return {}


def _marked_sections(state_path: Path) -> set[str] | None:
    """The sections the marker names, or None if there is no marker or it says nothing."""
    sections = _marker_document(state_file_marker_path(state_path)).get("sections")
    return {str(name) for name in sections} & set(_LEASE_SECTIONS) if isinstance(sections, list) else None


def _lease_revision(document: Any) -> int | None:
    revision = document.get("lease_revision") if isinstance(document, Mapping) else None
    return revision if isinstance(revision, int) and not isinstance(revision, bool) else None


@dataclass
class _MarkedLeases:
    """What the markers say of the last document written: its lease revision and what it was not to lose."""

    revision: int = 0
    # What the leases, queue events, evidence and ended runs of that document amount to.
    digests: set[str] = field(default_factory=set)
    # The open runs, each with the card it is for.
    open: dict[str, str] = field(default_factory=dict)
    handoffs: list[Any] = field(default_factory=list)
    # Markers that are there and do not say; they count once no other one does.
    unreadable: list[Path] = field(default_factory=list)


def _latest_marked_leases(state_path: Path, status_file: Path | None) -> _MarkedLeases:
    """The last lease revision the markers know of this state file, with the leases and handoffs open at it."""
    own_marker = state_file_marker_path(state_path)
    marks, unreadable = [], []
    if own_marker.exists():
        marks.append((own_marker, _marker_document(own_marker)))
    if status_file is not None:
        board_marker = board_state_marker_path(status_file)
        files = _marked_state_files(status_file)
        leases = _marker_document(board_marker).get("leases")
        names = _state_file_names(state_path)
        if files is None:
            unreadable.append(board_marker)
        else:
            known = leases if isinstance(leases, dict) else {}
            marks += [(board_marker, known.get(name)) for name in sorted(names & set(files))]
    latest, readable = _MarkedLeases(), False
    for path, mark in marks:
        revision = _lease_revision(mark)
        if revision is None:
            unreadable.append(path)
            continue
        readable = True
        if revision > latest.revision:
            latest = _MarkedLeases(revision)
        if revision == latest.revision:
            # Both were written from the same document, one of them perhaps a little later.
            opened = mark["open"] if isinstance(mark.get("open"), dict) else {}
            handoffs = mark["handoffs"] if isinstance(mark.get("handoffs"), list) else []
            latest.open |= {str(name): str(card or "") for name, card in opened.items()}
            latest.digests |= {str(mark["digest"])} if mark.get("digest") else set()
            known = {_record_digest(key) for key in latest.handoffs}
            latest.handoffs += [key for key in handoffs if _record_digest(key) not in known]
    if not readable:
        latest.unreadable = list(dict.fromkeys(unreadable))
    return latest


def _open_leases(document: Mapping[str, Any]) -> dict[str, str]:
    """Runs a copy of the file has to know of, and whose they are.

    One of those may still write, left a result nobody has taken over, or left a
    worktree that only its record ties to a card.
    """
    workers = document.get("workers") if isinstance(document.get("workers"), Mapping) else {}
    return {
        str(run_id): card_of_lease(record) for records, tracked in ((_pruned_evidence(document), False), (workers, True))
        for run_id, record in records.items()
        if isinstance(record, Mapping) and (
            _record_is_live(record) or (lease_is_owed(record) if tracked else _end_is_owed(record))
            or _worker_has_unresolved_deliverable(str(run_id), record) or _held_worktrees(record)
        )
    }


def _handoff_list(document: Mapping[str, Any]) -> list[Any]:
    """The pending handoffs of a document; there are none only if it has no such key.

    What is no list, however empty it looks, counts as one thing that was seen there, unlike an entry of a list.
    """
    keys = document.get("pending_handoff_keys", [])
    return keys if isinstance(keys, list) else [[keys]]


def _leases_digest(document: Mapping[str, Any]) -> str:
    return _record_digest([
        document.get("workers"), _queue_records(document), _pruned_evidence(document), _ended_runs(document),
    ])


def _marker_updates(state_path: Path, document: Any, status_file: Path | None) -> list[tuple[Path, dict[str, Any]]]:
    """The markers that do not say yet what this document of ``state_path`` shows."""
    known_revision = _latest_marked_leases(state_path, status_file).revision
    revision = _lease_revision(document)
    if revision is not None and revision < known_revision:
        return []  # Read before the save that the markers already know of.
    known = document if isinstance(document, Mapping) else {}
    lease = {
        "lease_revision": known_revision if revision is None else revision,
        "open": dict(sorted(_open_leases(known).items())),
        "handoffs": _handoff_list(known),
        # A document that does not count its saves is held against what was open, not against its content.
        "digest": None if revision is None else _leases_digest(known),
    }
    marked = _marked_sections(state_path)
    sections = (marked or set()) | _sections_marked_on_board(state_path, status_file) | _lease_sections_in(document)
    updates = [(state_file_marker_path(state_path), {"sections": sorted(sections), **lease})]
    if status_file is not None and status_file.exists():
        names = _state_file_names(state_path)
        files = {**(_marked_state_files(status_file) or {}), **{name: sections for name in names}}
        board_marker = board_state_marker_path(status_file)
        leases = _marker_document(board_marker).get("leases")
        updates.append((board_marker, {
            "state_files": {name: sorted(files[name]) for name in sorted(files)},
            "leases": {**(leases if isinstance(leases, dict) else {}), **{name: lease for name in names}},
        }))
    return [(path, wanted) for path, wanted in updates if _marker_document(path) != wanted]


def _mark_state_file_created(state_path: Path, document: Any, status_file: Path | None) -> None:
    """Call with the runtime lock held, so that an older reader cannot overwrite what a save has marked since.

    Each marker is there for when the other one is lost, so one that cannot be
    written does not keep the other from being written.
    """
    for path, wanted in _marker_updates(state_path, document, status_file):
        try:
            if not path.is_dir():  # Each attempt to replace that would leave a temporary file behind.
                write_json(path, wanted)
        except OSError:
            pass  # A read-only reader; the next load or save by the supervisor leaves it.


def _is_marked(state_path: Path, document: Mapping[str, Any], status_file: Path | None) -> bool:
    """Whether some marker would tell an older copy from this document."""
    return _latest_marked_leases(state_path, status_file).revision >= (_lease_revision(document) or 0)


def _mark_loaded_state_file(state_path: Path, document: Any, status_file: Path | None) -> None:
    if not _marker_updates(state_path, document, status_file):
        return
    try:
        with runtime_state_lock(state_path):
            latest = read_state_document(state_path)
            if latest is not None and state_file_fault(state_path, latest, status_file) is None:
                _mark_state_file_created(state_path, latest, status_file)
    except (OSError, ValueError):
        pass  # The next load or save by the supervisor leaves it.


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


def _leases_behind(document: Any, marked: _MarkedLeases) -> str | None:
    """Why this document cannot be the last one written, going by what the markers say of that one."""
    if marked.unreadable:
        return (
            f"cannot be told from an older copy, because {' and '.join(map(str, marked.unreadable))} cannot be read "
            "(remove what is there once it is certain that this is the latest one)"
        )
    revision = _lease_revision(document)
    if revision is not None and revision < marked.revision:
        return f"is older than the last one written (lease revision {revision} instead of {marked.revision})"
    if revision is not None and revision > marked.revision:
        return None  # Written, and then nobody got to the markers.
    # The last one written, or one from before the saves were counted: it has to know at least what was open.
    known = document if isinstance(document, Mapping) else {}
    records = [*known["workers"].items(), *_pruned_evidence(known).items()] if isinstance(known.get("workers"), Mapping) else []
    named = {
        str(name): card_of_lease(record) for run_id, record in records if isinstance(record, Mapping)
        for name in (record.get("launched_run_id"), record.get("run_id"), run_id)
    }
    unknown = [f"run {name}" for name in sorted(marked.open) if named.get(name) != marked.open[name]]
    if isinstance(known.get("pending_handoff_keys", []), list):
        kept = _handoff_digests(known)
        unknown += [f"handoff {key}" for key in marked.handoffs if _record_digest(key) not in kept]
    if unknown:
        return f"is older than the last one written, or damaged: it does not know of {', '.join(unknown)}"
    if revision is None and marked.revision:
        # Knowing all that is still open does not make it the latest: what has ended since would be open again.
        return (
            f"does not count its saves, while the last one written was number {marked.revision}, so it is an older copy "
            "(unless an older release has written it since; then remove the markers alone)"
        )
    if revision is not None and marked.digests - {_leases_digest(document)}:
        return f"is not what was last written, or damaged: its leases are others at the same lease revision {revision}"
    return None


def may_still_write(record: Mapping[str, Any], *, tracked: bool) -> bool:
    """Whether a run may go on under this record; the rest is history.

    ``tracked`` is for a lease, which holds until it says that it ended. Evidence
    is of a run the supervisor gave up, whatever its last status was.
    """
    return (
        tracked and not is_terminal_worker(record) or worker_pid_alive_or_unknown(record) or delivery_is_unsettled(record)
    )


def card_fault(record: Any, *, tracked: bool) -> str | None:
    """Why nobody can act on this record: it does not say whose it is."""
    return lease_fault(record, history=isinstance(record, Mapping) and not may_still_write(record, tracked=tracked))


def _record_fault(run_id: str, record: Any, *, tracked: bool) -> str | None:
    """Why the record filed under ``run_id`` is of no use: that, or it goes by two names and either could write."""
    fault = card_fault(record, tracked=tracked)
    if fault or not may_still_write(record, tracked=tracked):
        return fault
    names = [name for name in (record.get("run_id"), record.get("launched_run_id")) if not _is_blank(name)]
    others = [name for name in names if name != run_id]
    return f"goes by another name as well: {others[0]!r}" if others else None


def _is_blank(value: Any) -> bool:
    return value is None or isinstance(value, str) and not value.strip()


def complete_records(records: Any) -> None:
    """Fill in what a record leaves to where it is filed: its run, and its card if only its request names that."""
    for run_id, record in records.items() if isinstance(records, dict) else ():
        if not isinstance(record, dict):
            continue
        if _is_blank(record.get("run_id")):
            record["run_id"] = run_id
        if not str(record.get("task_id") or "").strip() and card_of_lease(record):
            record["task_id"] = card_of_lease(record)


def _unusable_records(document: Any) -> str | None:
    """The first lease in this document nobody could hold anyone to, and what is wrong with it."""
    known = document if isinstance(document, Mapping) else {}
    workers = known.get("workers") if isinstance(known.get("workers"), Mapping) else {}
    for records, tracked in ((workers, True), (_pruned_evidence(known), False)):
        for run_id, record in records.items():
            fault = _record_fault(run_id, record, tracked=tracked)
            if fault:
                return f"run {run_id} {fault}"
    return next(
        (f"queue event {event_id} is not a record" for event_id, record in _queue_records(known).items()
         if not isinstance(record, Mapping)), None,
    )


def state_file_fault(state_path: Path, document: Any, status_file: Path | None) -> str | None:
    """What is wrong with this document of ``state_path``: a lost section, or leases written to the file since."""
    missing = missing_lease_sections(state_path, document, status_file)
    if missing:
        return f"has lost {', '.join(missing)}"
    unusable = _unusable_records(document)
    if unusable:
        return f"is damaged: {unusable}"
    marked = _latest_marked_leases(state_path, status_file)
    behind = _leases_behind(document, marked)
    if behind is not None:
        # A save writes the file first and its markers next. Whoever read it just before that
        # has the document of a moment ago, which is no fault of the file.
        try:
            latest = read_state_document(state_path)
        except (OSError, ValueError):
            return behind
        if latest is not None and _leases_behind(latest, marked) is None:
            return None
    return behind


def refuse_incomplete_state(state_path: Path, document: Any, status_file: Path | None) -> None:
    """Never fill a lost section in from defaults, nor go on from an old copy: both read as "no lease was open"."""
    fault = state_file_fault(state_path, document, status_file)
    if fault:
        raise RuntimeStateIncomplete(
            f"runtime state file {state_path} {fault}; restore the latest one. Only after confirming that "
            f"no worker, inbox delivery or approval is outstanding, delete it together with "
            f"{_marker_paths(state_path, status_file)} and restart to begin with an empty state"
        )


def launch_record_path(state_path: Path, lease_id: str) -> Path:
    """Where the result of a launch is kept while the state file refuses it."""
    return state_path.parent / "unrecorded-launches" / f"{lease_id}.json"


def runtime_state_lost(config: dict[str, Any], state: Any = None) -> bool:
    """Whether the state file, a lease section it had or a lease in it is gone since it or ``state`` was written."""
    state_path = _state_file_path(config)
    if state_path is None:
        return False
    if _state_file_lost(state_path, _status_file_path(config), state):
        return True
    try:
        document = read_state_document(state_path)
    except (OSError, ValueError):
        return True  # Nobody can tell what it still holds.
    return document is not None and state_file_fault(state_path, document, _status_file_path(config)) is not None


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
        # Counts the saves that changed a lease, its queue event or evidence, or a pending handoff.
        "lease_revision": None,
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
            # Marks of the runs whose record is gone from both histories, oldest first; none only if nothing is missing.
            "ended_runs": [],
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
    state.setdefault("seen_event_keys", {})
    state.setdefault("queue", {})
    state["queue"].setdefault("events", {})
    state.setdefault("workers", {})
    state.setdefault("approvals", {})
    state["approvals"].setdefault("last_reconciled_at", None)
    state.setdefault("maintenance", {})
    state["maintenance"].setdefault("worker_workspace_cleanup", {})
    state["maintenance"].setdefault("pruned_worker_evidence", {})
    state["maintenance"].setdefault("ended_runs", _ended_runs(raw))
    # Everyone after this looks in one place for the card and the run of a lease.
    for records in (state["workers"], state["maintenance"]["pruned_worker_evidence"]):
        complete_records(records)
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
_ENDED_RUNS_LIMIT = 2000
# Stands in the list of ended runs for those from before there was one, and for those it had no room for.
_OLDER_RUNS = "older"
# Which registration each place a record names had when it was first saved: [Git's directory for it, when it was made].
_WORKTREE_MARKS = "worktree_registrations"
# How many saves have changed a record. A copy that has fewer of them is older, whatever its times say.
_LEASE_CHANGES = "lease_changes"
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
    "command_dirs",
    "request_snapshot",
    "write_scopes",
)
_PRUNED_EVIDENCE_FIELDS = (
    _LEASE_CHANGES,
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
    _WORKTREE_MARKS,
    "task_branch",
    "base_branch",
    "result_path",
    "log_path",
    "payload_path",
    "delivery_phase",
    "parent_run_id",
    "settled_by_run_id",
    "given_up",
    "launched_run_id",
    "reservation_id",
    "name_used_before",
    "expected_result_path",
    "settled_outcome",
    "consumed_result_id",
    "consumed_report_id",
    "completed_at",
    "last_event_at",
)


def worker_pid_alive_or_unknown(
    worker: Mapping[str, Any], *, alive: Callable[[int], bool] | None = None,
) -> bool:
    # A stopped supervisor moves the PID aside; the process may still outlive it.
    for raw_pid in (worker.get("pid"), worker.get("stopped_pid")):
        if raw_pid is None:
            continue
        try:
            pid = int(raw_pid)
        except (TypeError, ValueError):
            return True
        if (alive or _pid_is_alive)(pid):
            return True
    return False


def delivery_is_unsettled(worker: Mapping[str, Any]) -> bool:
    """True when a delivery left no process whose exit could prove that it ended.

    That is a launch whose outcome was never recorded, or an inbox payload that
    someone may still act on. Neither a missing PID nor a terminal status that
    the supervisor assigned itself is evidence; only a committed receipt is. No
    process works off an inbox, so a PID says nothing about who has read it.
    """
    if worker.get("delivery_phase"):
        return True
    if worker.get("settled_by_run_id") or worker.get("consumed_result_id"):
        return False
    return is_inbox_delivery(worker) or (
        str(worker.get("status") or "").strip().lower() == "manual_pending" and not names_a_process(worker)
    )


def is_inbox_delivery(worker: Mapping[str, Any]) -> bool:
    """Whether someone reads this delivery from a file, so that no process is the run.

    Nothing else has a payload, or waits for someone to pick it up, so a record
    that has lost its mode still says so.
    """
    return worker.get("mode") == "file_inbox" or bool(worker.get("payload_path")) or (
        not worker.get("mode") and str(worker.get("status") or "").strip().lower() == "manual_pending"
    )


def names_a_process(worker: Mapping[str, Any]) -> bool:
    try:
        return worker.get("pid") is not None and int(worker["pid"]) > 0
    except (TypeError, ValueError):
        return True  # It does, even if nobody can tell which one.


def end_is_unknown(worker: Mapping[str, Any]) -> bool:
    """Whether only a receipt can say that this run is over.

    That goes for an unsettled delivery, and for a run that never named a process
    and was given up without having said that it was done. A report it made on
    the way can have been taken over by then; that one says the opposite. A
    process that was started to go on with it is another one and says nothing.
    """
    return (
        delivery_is_unsettled(worker) or bool(worker.get("given_up")) and not worker.get("settled_by_run_id")
        or not names_a_process(worker) and not is_terminal_worker(worker)
    )


def exit_cannot_be_seen(worker: Mapping[str, Any]) -> bool:
    """Whether this run is open and never named a process, so that no poll can tell when it is over.

    A session exits when it is told to wait for a decision, so one that names the
    operation it stopped at has been seen to stop, unless nobody had seen this
    run stop when it came to that.
    """
    if is_terminal_worker(worker) or names_a_process(worker):
        return False
    return bool(worker.get("given_up")) or not (waits_for_decision(worker) and worker.get("deferred_action"))


def waits_for_decision(worker: Mapping[str, Any]) -> bool:
    """Whether this run is suspended, so that it only goes on, in a new process, once someone has decided."""
    return str(worker.get("status") or "").strip().lower() == "suspended_approval"


def end_was_shown(run_id: str, worker: dict[str, Any], task: Mapping[str, Any] | None) -> bool:
    """Whether a run that never named a process has said that it is over.

    With its last receipt, or with the result file, which a process only leaves when it is done.
    """
    return delivery_receipt(run_id, worker, task) is not None or worker_reported_outcome(worker) is not None


def mark_delivery_unsettled(worker: dict[str, Any]) -> None:
    """Keep an outstanding delivery accountable after its status turns terminal."""
    if delivery_is_unsettled(worker):
        worker.setdefault("delivery_phase", "outstanding")
    elif exit_cannot_be_seen(worker):
        worker["given_up"] = True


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


_SESSION_ID_PATTERNS = (re.compile(r'"session_id"\s*:\s*"([^"]+)"'), re.compile(r'"sessionId"\s*:\s*"([^"]+)"'))


def session_named_in(log: str) -> str | None:
    """The session a process says it is, in what it logged."""
    found = (pattern.search(log) for pattern in _SESSION_ID_PATTERNS)
    return next((match.group(1) for match in found if match), None)


def names_of_run(record: Mapping[str, Any]) -> set[str]:
    """Every name a report or an approval can have for the run of this record."""
    return {str(record.get(key) or "").strip() for key in ("run_id", "launched_run_id", "reservation_id")} - {""}


def delivery_receipt(
    run_id: str,
    worker: Mapping[str, Any],
    task: Mapping[str, Any] | None,
) -> tuple[str, dict[str, Any]] | None:
    """The committed outcome that ends exactly this delivery, as (run id, receipt).

    A receipt counts when it carries the run id of the delivery, the run id its
    launch reported, the name of its reservation, under which it goes until the
    launch is on file, or the lease id its environment was stamped with. The card
    and seat alone do not identify it: another attempt has the same ones.
    """
    receipts = task.get("worker_outcomes") if isinstance(task, Mapping) else None
    if not isinstance(receipts, Mapping):
        return None

    snapshot = worker.get("request_snapshot") if isinstance(worker.get("request_snapshot"), Mapping) else {}
    metadata = snapshot.get("metadata") if isinstance(snapshot.get("metadata"), Mapping) else {}

    own_id = str(worker.get("run_id") or run_id)

    def accepted(receipt: Any) -> bool:
        if (
            isinstance(receipt, Mapping) and receipt.get("lease_id") and worker.get("reservation_id")
            and receipt["lease_id"] not in (own_id, worker["reservation_id"])
        ):
            return False  # Another delivery that goes by the same name.
        if not receipt_is_ending(receipt, reviewer=metadata.get("dispatch_role") == "reviewer"):
            return False
        # Only a dispatched process has a role; an operator closing the delivery has none.
        return not receipt.get("role") or all(
            not metadata.get(f"dispatch_{key}") or receipt.get(key) == metadata[f"dispatch_{key}"]
            for key in ("role", "agent")
        )

    for key in (own_id, worker.get("launched_run_id"), worker.get("reservation_id")):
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
    return worker_delivery_unverified(run_id, worker, retain_receipt=True)


def _antigravity_has_success(path: Path) -> bool:
    """Only a complete JSONL stream can establish that no report was delivered."""
    limit = 1024 * 1024  # worker_reported_outcome only sees the last MiB.
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if not data or len(data) > limit:
        raise ValueError("empty or incomplete worker log")
    success = False
    for line in data.splitlines():
        event = parse_single_object(line.decode("utf-8"))
        if event.get("event") != "result":
            continue
        result = event.get("result")
        if not isinstance(result, dict) or result.get("status") not in ("ERROR", "SUCCESS"):
            raise ValueError("unknown worker result")
        if result["status"] == "SUCCESS":
            if success:
                raise ValueError("multiple worker deliveries")
            success = True
    return success


def _ended_without_report(worker: Mapping[str, Any], result_path: Path) -> bool:
    """Codex leaves an empty result file when it ends without a last message, as it does at a usage limit.

    Only a process that is known to be gone cannot fill it any more, so the file is looked at after that.
    One whose report was taken over had something in it.
    """
    if (
        worker.get("mode") != "codex" or not is_terminal_worker(worker) or end_is_unknown(worker)
        or not (names_a_process(worker) or worker.get("stopped_pid")) or worker_pid_alive_or_unknown(worker)
        or worker.get("consumed_result_id") or worker.get("consumed_report_id")
    ):
        return False
    try:
        found = os.stat(result_path)
    except OSError:
        return False
    return stat.S_ISREG(found.st_mode) and found.st_size == 0


def worker_delivery_unverified(run_id: str, worker: Mapping[str, Any], *, retain_receipt: bool = False) -> bool:
    """An advertised result must be readable and match this run's consumption record.

    A committed receipt settles the delivery before a late CLI file exists.
    Retain that receipt to check the file when it appears.
    """
    late = late_result_state(worker)
    if late == "conflicting" or (retain_receipt and late == "awaited"):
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
                return not _ended_without_report(worker, result_path)
    if reported is None and worker.get("mode") == "antigravity" and raw_log_path:
        try:
            # Match the supervisor's tail reader even for long logs or mixed stderr.
            reported = worker_reported_outcome({**worker_dict, "result_path": None})
            if reported is None:
                # Only a complete log can rule out a missing or malformed delivery.
                return _antigravity_has_success(Path(raw_log_path)) or not is_terminal_worker(worker)
        except (OSError, ValueError, RecursionError, AttributeError):
            return True

    if reported is not None:
        if not effective_run_id:
            return True
        return not result_is_consumed(worker, effective_run_id, reported)
    return False


def _extract_pruned_snapshot_slice(worker: Mapping[str, Any]) -> dict[str, Any] | None:
    snapshot = worker.get("request_snapshot")
    if not isinstance(snapshot, Mapping):
        return None
    compact: dict[str, Any] = {} if isinstance(snapshot.get("metadata", {}), Mapping) else {"metadata": None}
    for key in ("task_id", "reason"):
        if snapshot.get(key) is not None:
            compact[key] = snapshot.get(key)
    if "task_id" in snapshot:
        compact.setdefault("task_id", None)  # Says that the request was about no card.
    metadata = snapshot.get("metadata")
    if isinstance(metadata, Mapping):
        compact_meta: dict[str, Any] = {}
        for key in (
            "mode", "control_role", "dispatch_role", "dispatch_access", "dispatch_task_id", "dispatch_agent",
            "workspace_root", "task_branch", "workspace_git_dir", "workspace_registered_at",
        ):
            if metadata.get(key) is not None:
                compact_meta[key] = metadata.get(key)
        snap_task = metadata.get("task")
        if isinstance(snap_task, Mapping):
            compact_task: dict[str, Any] = {}
            for key in ("id", "write_scopes", "write_scope_version", "mutates_canonical", "task_class"):
                if key in snap_task:
                    compact_task[key] = deepcopy(snap_task.get(key))
            compact_meta["task"] = compact_task  # One that says nothing is a version as well.
        elif "task" in metadata:
            compact_meta["task"] = deepcopy(snap_task)  # So is one that is no record.
        if compact_meta:
            compact["metadata"] = compact_meta
    top_task = snapshot.get("task")
    if isinstance(top_task, Mapping):
        compact_top: dict[str, Any] = {}
        for key in ("id", "write_scopes", "write_scope_version", "mutates_canonical", "task_class"):
            if key in top_task:
                compact_top[key] = deepcopy(top_task.get(key))
        compact["task"] = compact_top
    elif "task" in snapshot:
        compact["task"] = deepcopy(top_task)
    return compact or None


def _lease_looks_after_the_board(record: Mapping[str, Any]) -> bool:
    """A chair wake-up without a card's scopes grants no write access, and no receipt will ever name it."""
    return record.get("role") == "chair" and not claims_write_scopes(task_given_to(record.get("request_snapshot")))


def _end_is_owed(record: Mapping[str, Any]) -> bool:
    """Whether a transfer waits for the end of this run, which only a receipt on its card can tell."""
    return (
        delivery_is_unsettled(record) or end_is_unknown(record) and bool(card_of_lease(record))
    ) and not _lease_looks_after_the_board(record)


def _is_pinned_pruned_evidence(run_id: str, record: Mapping[str, Any]) -> bool:
    return (
        worker_pid_alive_or_unknown(record) or _end_is_owed(record) or _worker_has_unresolved_deliverable(run_id, record)
    )


def worktree_registered_at(registration: str | Path) -> int | None:
    """When Git made this registration; moving the worktree or changing its branch leaves that alone.

    A removed worktree's directory name goes to the next one made at that place,
    so the name alone does not say which of the two it is.
    """
    try:
        return (Path(registration) / "commondir").stat().st_mtime_ns
    except OSError:
        return None


def _registration_at(workspace: Path) -> str:
    """For a record that does not say: the registration of the worktree this place is in, if it is in one."""
    try:
        for directory in (workspace, *workspace.parents):
            found = directory / ".git"
            if found.is_file():
                text = found.read_text(encoding="utf-8")
                return str((directory / text.removeprefix("gitdir:").strip()).resolve()) if text.startswith("gitdir:") else ""
            if found.exists():
                return ""  # A repository of its own.
    except (OSError, ValueError):
        pass
    return ""


def worker_workspace_paths(worker: Mapping[str, Any]) -> list[Path]:
    """Every place this record names as one its attempt worked in."""
    snapshot = worker.get("request_snapshot") if isinstance(worker.get("request_snapshot"), Mapping) else {}
    metadata = snapshot.get("metadata") if isinstance(snapshot.get("metadata"), Mapping) else {}
    command_dirs = worker.get("command_dirs")
    named = [
        *(worker.get(key) for key in ("workspace_root", "worktree_path", "worktree", "workspace", "cwd")),
        metadata.get("workspace_root"),
        *(command_dirs if isinstance(command_dirs, list) else ()),
        *_command_dirs(worker.get("command")),
    ]
    unique: dict[str, Path] = {}
    for entry in named:
        raw = str(entry or "").strip()
        if raw:
            path = Path(raw).expanduser()
            unique.setdefault(str(path.resolve()), path)
    return list(unique.values())


def _command_dirs(command: Any) -> list[str]:
    if not isinstance(command, list):
        return []
    return [
        str(value).strip() for option, value in zip(command, command[1:]) if option == "-C" and str(value or "").strip()
    ]


def _given_worktrees(record: Mapping[str, Any]) -> tuple[dict[str, Any], set[str]]:
    """The registrations a launch recorded, with when they were made, and the places it recorded them for."""
    snapshot = record.get("request_snapshot") if isinstance(record.get("request_snapshot"), Mapping) else {}
    metadata = snapshot.get("metadata") if isinstance(snapshot.get("metadata"), Mapping) else {}
    given: dict[str, Any] = {}
    for known in (record, metadata):
        if known.get("workspace_git_dir"):
            registration = str(known["workspace_git_dir"])
            given[registration] = given.get(registration) or known.get("workspace_registered_at")
    places = {
        str(Path(str(known["workspace_root"])).expanduser().resolve())
        for known in (record, metadata) if given and known.get("workspace_root")
    }
    return given, places


def _worktree_marks(record: Any) -> dict[str, list[Any]]:
    marks = record.get(_WORKTREE_MARKS) if isinstance(record, Mapping) else None
    return {
        str(place): mark for place, mark in marks.items() if isinstance(mark, list) and len(mark) == 2
    } if isinstance(marks, Mapping) else {}


def _mark_worktrees(record: Any, *on_file: Any) -> Any:
    """``record`` with the registration of the worktree at each place it names, as first seen.

    A worktree can be moved after that. Then its place says nothing any more, or
    leads to another one, while Git keeps the registration as long as the
    worktree is not removed.
    """
    if not isinstance(record, Mapping):
        return record
    marks = _worktree_marks(record)
    for known in reversed(on_file):
        marks.update(_worktree_marks(known))
    _, given_places = _given_worktrees(record)
    for path in worker_workspace_paths(record):
        # What the launch recorded for its own place is better than what is there by now.
        if str(path) not in marks and str(path.resolve()) not in given_places:
            registration = _registration_at(path)
            if registration:
                marks[str(path)] = [registration, worktree_registered_at(registration)]
    return record if marks == _worktree_marks(record) else {**record, _WORKTREE_MARKS: marks}


def worktrees_of_attempt(record: Mapping[str, Any]) -> list[str]:
    """Git's registration of each worktree this attempt was given or worked in, as long as Git still has that worktree.

    It can be anywhere by now and on any branch. Another one can have taken its
    name since, or its place; that one says nothing about this attempt.
    """
    given, _ = _given_worktrees(record)
    known = [*given.items(), *(tuple(mark) for mark in _worktree_marks(_mark_worktrees(record)).values())]
    return sorted({
        str(registration) for registration, made_at in known
        if os.path.lexists(str(registration)) and (made_at is None or worktree_registered_at(registration) in (made_at, None))
    })


def _held_worktrees(record: Mapping[str, Any]) -> set[tuple[str, str]]:
    """The card and each worktree of this attempt; this record is all that says whose unsaved work is in there."""
    if not card_of_lease(record) and not owner_is_unknown(record):
        return set()
    return {(card_of_lease(record), registration) for registration in worktrees_of_attempt(record)}


def owner_is_unknown(record: Any) -> bool:
    """Whether this record names no card and does not say either that it is about none.

    It can be over and still have left something behind, which is then anybody's.
    """
    return lease_fault(record, history=False) is not None


def record_pruned_worker_evidence(state: dict[str, Any], run_id: str, worker: dict[str, Any]) -> None:
    """Leave the accountable part of a worker record behind when the record is dropped."""
    task_id = card_of_lease(worker)
    # What is still owed counts however little the record says of it.
    if not _is_pinned_pruned_evidence(run_id, worker) and not (
        (task_id or owner_is_unknown(worker)) and any(worker.get(key) for key in _PRUNED_EVIDENCE_TRIGGERS)
    ):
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
    reported = worker.get("metadata")
    if isinstance(reported, Mapping) and reported.get("execution"):
        record["metadata"] = {"execution": reported["execution"]}  # Says whether it lands on a branch.
    compact_snapshot = _extract_pruned_snapshot_slice(worker)
    if compact_snapshot is not None or "request_snapshot" in worker:  # One that was lost is not one that never was.
        record["request_snapshot"] = compact_snapshot
    if "write_scopes" in worker and worker.get("write_scopes") is not None:
        record["write_scopes"] = deepcopy(worker.get("write_scopes"))
    command_dirs = [
        *(worker["command_dirs"] if isinstance(worker.get("command_dirs"), list) else ()),
        *_command_dirs(worker.get("command")),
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
    """Evict only settled evidence that no worktree depends on, oldest first, once past the limit."""
    surplus = len(evidence) - _PRUNED_WORKER_EVIDENCE_LIMIT
    if surplus <= 0:
        return evidence
    oldest_first = sorted(
        evidence.items(),
        key=lambda item: str(
            (item[1] or {}).get("completed_at")
            or (item[1] or {}).get("last_event_at")
            or ""
        ),
    )
    # None denotes a pinned attempt, which cannot stand in for a settled one.
    held: dict[str, set[tuple[str, str]] | None] = {}

    def holds(run_id: str, record: Any) -> set[tuple[str, str]] | None:
        if run_id not in held:
            if not isinstance(record, Mapping):
                held[run_id] = set()
            elif _is_pinned_pruned_evidence(run_id, record):
                held[run_id] = None
            else:
                held[run_id] = _held_worktrees(record)
        return held[run_id]

    evicted: set[str] = set()
    for at, (run_id, record) in enumerate(oldest_first):
        if len(evicted) == surplus:
            break
        last_in = holds(run_id, record)
        if last_in is None:
            continue
        # The last attempt of a card in a worktree says as much about it as all before.
        for later in range(at + 1, len(oldest_first)):
            if not last_in:
                break
            last_in = last_in.difference(holds(*oldest_first[later]) or ())
        if not last_in:
            evicted.add(run_id)
    return {run_id: record for run_id, record in evidence.items() if run_id not in evicted}


def retain_evicted_workers(state: dict[str, Any], before: Mapping[str, Any]) -> None:
    """Account for the records a history limit just dropped from ``state``.

    A process that is still running keeps its full record; anything else leaves
    the same evidence as an ordinary prune.
    """
    workers = state.setdefault("workers", {})
    for run_id, worker in before.items():
        if run_id in workers or not isinstance(worker, dict):
            continue
        if worker_pid_alive_or_unknown(worker):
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
        if isinstance(worker, Mapping) and worker_pid_alive_or_unknown(worker):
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
        _mark_loaded_state_file(state_path, raw, _status_file_path(config))
    else:
        _refuse_lost_state_file(state_path, _status_file_path(config))
    raw = raw if on_disk else default_state()
    state = RuntimeState(migrate_state(raw), baseline=_baseline_of(raw), on_disk=on_disk)
    queued_events = load_event_queue(config)
    _rebuild_queue_records(state, queued_events)

    valid_pending_event_ids = set(state.setdefault("queue", {}).setdefault("events", {}))
    workers = state.setdefault("workers", {})
    stale_manual_workers = [
        run_id
        for run_id, worker in workers.items()
        if worker.get("status") == "manual_pending"
        and worker.get("queue_event_id") not in valid_pending_event_ids
        and not (isinstance(worker, Mapping) and worker_pid_alive_or_unknown(worker))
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


def _handoff_digests(document: Mapping[str, Any]) -> dict[str, str]:
    digests = [_record_digest(key) for key in _handoff_list(document)]
    return dict(zip(digests, digests))


def _baseline_of(document: Mapping[str, Any]) -> dict[str, dict[str, str]]:
    return {
        "workers": _record_digests(document.get("workers"), _lease_digest),
        "evidence": _record_digests(_pruned_evidence(document), _lease_digest),
        "queue": _record_digests(_queue_records(document)),
        "handoffs": _handoff_digests(document),
    }


def _next_lease_revision(
    migrated: Mapping[str, Any], disk: Mapping[str, Any] | None, state_path: Path, status_file: Path | None,
) -> int:
    written = _lease_revision(disk)
    if written is not None and all(
        _record_digest(of(disk)) == _record_digest(of(migrated))
        for of in (_leases_digest, lambda document: document.get("pending_handoff_keys"))
    ):
        return written
    return max(written or 0, _latest_marked_leases(state_path, status_file).revision) + 1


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
    return RuntimeState(migrate_state(source), baseline=_baseline_of(source), on_disk=disk is not None)


def _lease_changes(record: Any) -> int:
    changes = record.get(_LEASE_CHANGES) if isinstance(record, Mapping) else None
    return changes if isinstance(changes, int) and not isinstance(changes, bool) else 0


def is_other_delivery(one: Any, other: Any) -> bool:
    """Whether two records of one name are of two runs; each delivery has a reservation of its own."""
    return isinstance(one, Mapping) and isinstance(other, Mapping) and one.get("reservation_id") != other.get("reservation_id")


def _current_lease(mine: Any, theirs: Any, known: str | None) -> Any:
    """Which of two records of a run on file is the current one: that of a writer, or the one on file.

    ``known`` is the digest of the record the writer has loaded, if it has. The
    end of a run is final, whoever has seen it running since, and its card is the
    one it was started for. Apart from that a writer changes what it has seen: if
    someone else changed the record since, the next poll decides about that one.
    What a record is based on only its own count says; the state it is written
    with can have been loaded later. A delivery that has taken over the name of
    this run since is none of its business.
    """
    if (
        is_other_delivery(mine, theirs) or is_terminal_worker(theirs) and not is_terminal_worker(mine)
        or card_of_lease(mine) != card_of_lease(theirs) != ""
    ):
        return theirs
    if _lease_changes(mine) < _lease_changes(theirs) or known is not None and known != _lease_digest(theirs):
        return theirs
    return mine


def lease_is_outdated(state: Mapping[str, Any], run_id: str, mine: Any, disk: Mapping[str, Any] | None) -> bool:
    """Whether the file has a later record of this run than ``mine``, which ``state`` goes by.

    ``disk`` is the record on file, as a lease or as evidence. A state that was
    loaded also knows what it has seen there, wherever that is by now.
    """
    if not isinstance(disk, Mapping):
        return False
    baseline = state.baseline if isinstance(state, RuntimeState) else {}
    seen = {known[run_id] for known in (baseline.get("workers", {}), baseline.get("evidence", {})) if run_id in known}
    return (
        is_other_delivery(mine, disk) or is_terminal_worker(disk) and not is_terminal_worker(mine)
        or _lease_changes(mine) < _lease_changes(disk) or bool(seen) and _lease_digest(disk) not in seen
    )


def _merge_lease_records(
    mine: Mapping[str, Any],
    disk: Mapping[str, Any],
    baseline: Mapping[str, str] | None,
    released: set[str],
    opened: set[str],
    *,
    orphaned: set[str],
    ended: Callable[[str], bool],
    admits: Callable[..., bool],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Three-way merge by run; returns (records to write, records dropped from disk).

    What a dispatch opens is written as it is. Any other run only goes on: one
    this copy has loaded and the file does not have any more is over, and so is
    one the file knows as ended. One nobody has heard of cannot join a run that
    already has its card.
    """
    known = baseline or {}
    merged = {
        key: _current_lease(record, disk[key], known.get(key)) if key in disk and key not in opened else record
        for key, record in mine.items()
        if key in disk or key in opened or key not in known and not ended(key) and admits(record, tracked=True)
    }
    dropped: dict[str, Any] = {}
    for key, theirs in disk.items():
        if key in merged or key in released:
            continue
        if baseline is not None and known.get(key) == _lease_digest(theirs):
            # Loaded, then removed by this state. A running process outranks that.
            if _record_is_live(theirs):
                merged[key] = theirs
            else:
                dropped[key] = theirs
        elif baseline is not None or _record_is_live(theirs) or lease_is_owed(theirs) and key not in orphaned:
            # Not loaded, or changed since: another writer's lease. A document built
            # from scratch has no history, so it only yields to what is still going on or owed.
            merged[key] = theirs
        else:
            dropped[key] = theirs
    return merged, dropped


def _merge_evidence(
    mine: Mapping[str, Any],
    disk: Mapping[str, Any],
    baseline: Mapping[str, str] | None,
    released: set[str],
    is_news: Callable[[str], bool],
) -> dict[str, Any]:
    """What is left of the runs that ended.

    Only what was settled is ever evicted, so a copy that still has something the
    file has dropped is out of date.
    """
    known = baseline or {}
    evidence = {run_id: record for run_id, record in mine.items() if is_news(run_id)}
    for run_id, theirs in disk.items():
        if run_id in released:
            continue
        if run_id not in mine:
            if known.get(run_id) != _lease_digest(theirs):
                evidence[run_id] = theirs
            continue
        record = mine[run_id]
        # What was added to it since stays, and so does what another delivery of that name owes. An end another writer
        # accounted for stays accounted for; without a count nothing else says which of the two is the later one.
        if (
            is_other_delivery(record, theirs) or known.get(run_id) == _lease_digest(record)
            or _lease_changes(record) < _lease_changes(theirs)
            or known.get(run_id) != _lease_digest(theirs) and (run_id in known or not _lease_changes(theirs))
            and (_is_pinned_pruned_evidence(run_id, record) or not _is_pinned_pruned_evidence(run_id, theirs))
        ):
            evidence[run_id] = theirs
    return evidence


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


def _merged_handoffs(state: Mapping[str, Any], disk: Mapping[str, Any]) -> Any:
    """A pending handoff stays until a scan that knew of it no longer finds it.

    The transfer relies on this list, so a copy from before a handoff was
    recorded cannot say that there is none. What is no list says nothing at all
    and stays for the transfer to refuse, until a scan that saw it replaces it.
    """
    mine, theirs = (document.get("pending_handoff_keys", []) for document in (state, disk))
    known = state.baseline.get("handoffs", {}) if isinstance(state, RuntimeState) else {}
    if not isinstance(mine, list) or not isinstance(theirs, list):
        return deepcopy(mine if isinstance(mine, list) and _record_digest([theirs]) in known else theirs)
    in_mine, in_theirs = _handoff_digests(state), _handoff_digests(disk)
    return deepcopy([
        *(key for key in theirs if _record_digest(key) in in_mine or _record_digest(key) not in known),
        *(key for key in mine if _record_digest(key) not in in_theirs and _record_digest(key) not in known),
    ])


def _is_launching(record: Any) -> bool:
    return isinstance(record, Mapping) and record.get("delivery_phase") == "delivering"


def _record_is_live(record: Any) -> bool:
    return isinstance(record, Mapping) and worker_pid_alive_or_unknown(record)


def _one_run_a_card(leases: Mapping[str, Any], evidence: Mapping[str, Any]) -> Callable[..., bool]:
    """Whether a run nobody dispatched may join these: not if one that may still write has its card already."""
    taken = {
        card for records, tracked in ((leases, True), (evidence, False)) for record in records.values()
        if may_still_write(record, tracked=tracked) for card in cards_of_lease(record)
    }

    def admits(record: Any, *, tracked: bool) -> bool:
        if not may_still_write(record, tracked=tracked):
            return True
        cards = set(cards_of_lease(record))
        if cards & taken:
            return False
        taken.update(cards)  # The next one in the same save finds it there.
        return True

    return admits


def _merge_disk_leases(
    config: dict[str, Any], state: dict[str, Any], migrated: dict[str, Any], disk: Mapping[str, Any],
) -> None:
    """Carry the leases and evidence other writers persisted into ``migrated``."""
    history = state if isinstance(state, RuntimeState) else None
    disk_workers = disk.get("workers") if isinstance(disk.get("workers"), Mapping) else {}
    disk_evidence = _pruned_evidence(disk)
    released, opened = (history.released, history.opened) if history is not None else (set(), set())
    loaded = {*history.baseline.get("workers", {}), *history.baseline.get("evidence", {})} if history is not None else set()
    ended = _ended_on_file(disk)
    mine_opened = {run_id: record for run_id, record in (migrated.get("workers") or {}).items() if run_id in opened}
    admits = _one_run_a_card(
        {**{run_id: record for run_id, record in disk_workers.items() if run_id not in released}, **mine_opened}, disk_evidence,
    )
    workers, dropped = _merge_lease_records(
        migrated.get("workers") or {},
        disk_workers,
        history.baseline.get("workers", {}) if history is not None else None,
        released,
        opened,
        orphaned=orphaned_leases(config, disk_workers) if history is None else set(),
        ended=ended,
        admits=admits,
    )
    mine = _pruned_evidence(migrated)

    def is_news(run_id: str) -> bool:
        if run_id in opened:
            return run_id not in workers  # What an earlier run of that name left is not about this one.
        on_file = disk_workers.get(run_id, disk_evidence.get(run_id))
        if run_id in disk_workers and _lease_changes(mine[run_id]) < _lease_changes(on_file):
            return False  # What was added to the lease since goes on file with it.
        if on_file is not None or run_id in workers:
            return not is_other_delivery(mine[run_id], on_file)
        return run_id not in loaded and not ended(run_id) and admits(mine[run_id], tracked=False)

    evidence = _merge_evidence(
        mine, disk_evidence, history.baseline.get("evidence", {}) if history is not None else None, {*released, *opened},
        is_news,
    )
    migrated["workers"] = workers
    if evidence != mine:
        maintenance = dict(migrated.get("maintenance") or {})
        maintenance["pruned_worker_evidence"] = _bounded_evidence(evidence)
        migrated["maintenance"] = maintenance
    for run_id, worker in dropped.items():
        if isinstance(worker, dict) and run_id not in evidence and (
            _is_pinned_pruned_evidence(run_id, worker) or _held_worktrees(worker)
        ):
            # record_pruned_worker_evidence writes in place; do not touch the caller's section.
            maintenance = dict(migrated.get("maintenance") or {})
            maintenance["pruned_worker_evidence"] = dict(_pruned_evidence(migrated))
            migrated["maintenance"] = maintenance
            record_pruned_worker_evidence(migrated, run_id, worker)


def _refuse_unusable_records(state: Mapping[str, Any]) -> None:
    """A lease that lost its card would be nobody's, and its card free for the next one."""
    unusable = _unusable_records(state)
    if unusable:
        raise RuntimeStateIncomplete(f"this copy of the runtime state is damaged: {unusable}; load it again")


def _count_changes(record: Any, on_file: Any) -> Any:
    if not isinstance(record, Mapping):
        return record
    changes = _lease_changes(on_file) + (_lease_digest(record) != _lease_digest(on_file))
    return {**record, _LEASE_CHANGES: changes}


def _mark_leases(state: Mapping[str, Any], migrated: dict[str, Any], disk: Mapping[str, Any] | None) -> None:
    """Add what a lease alone does not keep: where Git has its worktrees, and that it was there once its record is gone."""
    on_file = disk or {}
    disk_workers = on_file.get("workers") if isinstance(on_file.get("workers"), Mapping) else {}
    disk_evidence = _pruned_evidence(on_file)

    def marked(records: Mapping[str, Any]) -> dict[str, Any]:
        return {
            run_id: _count_changes(
                _mark_worktrees(record, disk_workers.get(run_id), disk_evidence.get(run_id)),
                disk_workers.get(run_id, disk_evidence.get(run_id)),
            )
            for run_id, record in records.items()
        }

    migrated["workers"] = marked(migrated["workers"])
    maintenance = dict(migrated["maintenance"])
    maintenance["pruned_worker_evidence"] = marked(_pruned_evidence(migrated))
    seen = map(_run_mark, (*disk_workers, *disk_evidence, *(state.get("workers") or {})))
    kept = set(map(_run_mark, (*migrated["workers"], *maintenance["pruned_worker_evidence"])))
    ended = list(dict.fromkeys(
        mark for mark in (*_ended_runs(on_file), *_ended_runs(migrated), *seen) if mark not in kept
    ))
    if len(ended) > _ENDED_RUNS_LIMIT:  # It has to go on saying that some are missing, also if it gets shorter again.
        ended = [_OLDER_RUNS, *[mark for mark in ended if mark != _OLDER_RUNS][1 - _ENDED_RUNS_LIMIT:]]
    maintenance["ended_runs"] = ended
    migrated["maintenance"] = maintenance


def _begin_approval_queue(config: dict[str, Any]) -> None:
    """Begin with an empty queue as well, so that from then on a missing one is a lost one."""
    if not config["paths"].get("approval_queue"):
        return
    path = config_path(config, "approval_queue")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("x", encoding="utf-8") as handle:
            json.dump(default_approval_state(), handle, indent=2)
    except OSError:
        pass  # It is there already, or whoever needs it will say that it is not.


def save_runtime_state(config: dict[str, Any], state: dict[str, Any]) -> None:
    """Persist ``state`` without erasing leases it was never told about, or bringing back any that ended.

    Every saver goes through here, including operator tools holding a copy that
    is minutes old, so the merge belongs here and not in the callers. A copy may
    create the file once; it cannot stand in for one that went missing.
    """
    lost = set(_LEASE_SECTIONS) - _lease_sections_in(state) if isinstance(state, RuntimeState) else set()
    lost -= {"pending_handoff_keys"} & set(state)  # Loaded as null, which the merge does not take for an empty list.
    if lost:  # The merge would read it as "removed on purpose".
        raise RuntimeStateIncomplete(f"this copy of the runtime state has lost {', '.join(sorted(lost))}; load it again")
    _refuse_unusable_records(state)
    prune_expired_reassignment_guards(state)
    migrated = migrate_state(state)
    state_path = _state_file_path(config)
    if state_path is None:
        return
    with _state_transaction(config, state_path, state):
        disk = _read_disk_state(state_path, _status_file_path(config))
        if disk is None:
            _refuse_lost_state_file(state_path, _status_file_path(config), state)
            _begin_approval_queue(config)
        _merge_disk_leases(config, state, migrated, disk or {})
        if disk is not None:
            _merge_queue_records(state, migrated, disk)
            migrated["pending_handoff_keys"] = _merged_handoffs(state, disk)
        _mark_leases(state, migrated, disk)
        migrated["lease_revision"] = _next_lease_revision(migrated, disk, state_path, _status_file_path(config))
        before = state_path.read_text(encoding="utf-8") if state_path.exists() else None
        # Called unconditionally on every tick, not only when something changed, so
        # an unchanged document must cost nothing. See write_json_if_changed.
        write_json_if_changed(state_path, migrated)
        _mark_state_file_created(state_path, migrated, _status_file_path(config))
        if not _is_marked(state_path, migrated, _status_file_path(config)):
            # An older copy could take this one's place unnoticed, so nobody may act on what it says.
            state_path.unlink() if before is None else atomic_write_text(state_path, before)
            raise RuntimeStateUnmarked(
                f"runtime state file {state_path} is left as it was: neither of its markers can be written "
                f"({_marker_paths(state_path, _status_file_path(config))})"
            )
        write_state_digest(config, migrated)
    for mine, written in (
        (state.get("workers") or {}, migrated["workers"]), (_pruned_evidence(state), _pruned_evidence(migrated)),
    ):
        for run_id, record in mine.items():
            if isinstance(record, dict) and _lease_digest(record) == _lease_digest(written.get(run_id)):
                record[_LEASE_CHANGES] = _lease_changes(written[run_id])  # It has seen the latest one.
    if isinstance(state, RuntimeState):
        state.on_disk = True
        state.opened.clear()
        _advance_baseline(state, "workers", state.get("workers") or {}, migrated["workers"], _lease_digest)
        _advance_baseline(state, "evidence", _pruned_evidence(state), _pruned_evidence(migrated), _lease_digest)
        _advance_baseline(state, "queue", _queue_records(state), _queue_records(migrated), _record_digest)
        state.baseline["handoffs"] = _handoff_digests(state)


def _advance_baseline(
    state: RuntimeState, name: str, mine: Mapping[str, Any], written: Mapping[str, Any], digest_of: Callable[[Any], str],
) -> None:
    """After a save, "unchanged" means unchanged since what this state just wrote."""
    baseline = state.baseline.setdefault(name, {})
    for key, record in mine.items():
        digest = digest_of(record)
        if key in written and digest_of(written[key]) == digest:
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
        disk_state = RuntimeState(migrate_state(raw_disk), baseline=_baseline_of(raw_disk), on_disk=True)
        disk_state["initialized_at"] = disk_state.get("initialized_at") or watcher_state.get("initialized_at")
        disk_state["last_scan_at"] = watcher_state.get("last_scan_at")
        watcher_section = watcher_state.get("watcher") if isinstance(watcher_state.get("watcher"), dict) else {}
        disk_state.setdefault("watcher", {})["task_snapshots"] = deepcopy(
            watcher_section.get("task_snapshots") or {}
        )
        disk_state.pop("tasks", None)
        disk_state["pending_handoff_keys"] = _merged_handoffs(watcher_state, raw_disk)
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
        if isinstance(watcher_state, RuntimeState):
            watcher_state.baseline["handoffs"] = _handoff_digests(watcher_state)
        return disk_state


def recorded_run(state: Mapping[str, Any], run_id: str) -> Mapping[str, Any] | None:
    """What is on file of this run, as a lease or as evidence; None if there is no record of it."""
    return (state.get("workers") or {}).get(run_id) or _pruned_evidence(state).get(run_id)


def _is_name_of_another_run(state: Mapping[str, Any], run_id: str, reservation_id: str | None) -> bool:
    """Whether ``run_id`` is on file, or was, for something else than what ``reservation_id`` was taken for."""
    known = recorded_run(state, run_id)
    if known is None:
        return run_was_dropped(state, run_id)
    return reservation_id is None or reservation_id not in (run_id, known.get("reservation_id"))


def _may_take_its_name(run_id: str, known: Mapping[str, Any] | None, launched: Mapping[str, Any]) -> bool:
    """Whether a launch may go by the name of an earlier run: one of the same card, with nothing left to settle.

    Its record goes with the name, and with that whatever the run still owes, be it only to say that it is over.
    A result that is there already is not the one of a process that has just started.
    """
    if launched.get("result_path") and os.path.lexists(str(launched["result_path"])):
        return False
    return known is None or (
        card_of_lease(known) == card_of_lease(launched) and not may_still_write(known, tracked=True)
        and not end_is_unknown(known) and not _worker_has_unresolved_deliverable(run_id, known)
        and _held_worktrees(known) <= _held_worktrees(launched)
    )


def _has_left_for_good(known: Mapping[str, Any] | None) -> bool:
    """Whether nobody can speak for this run any more: its process reported its own end, and that was taken over.

    Whoever reads the payload of an inbox can come back to it at any time, also
    if that was a run of this name before this one.
    """
    return (
        known is not None and bool(known.get("consumed_result_id")) and not is_inbox_delivery(known)
        and not known.get("name_used_before")
    )


def _was_made_since(run_id: str, reservation: Any) -> bool:
    """Whether ``run_id`` was made up after this reservation, so that no earlier run can have had it.

    Every adapter names its runs with ``new_runtime_id``, which says when.
    """
    made_at = re.search(r"-(\d{8}T\d{6}Z)-[0-9a-f]{8}$", run_id)
    reserved_at = parse_iso_utc(reservation.get("reserved_at")) if isinstance(reservation, Mapping) else None
    if made_at is None or reserved_at is None:
        return False
    try:
        made = datetime.strptime(made_at[1], "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return False
    return made >= reserved_at.replace(microsecond=0)


def _may_be_forgotten_name(state: Mapping[str, Any], run_id: str, reservation: Any) -> bool:
    """Whether ``run_id`` can be that of a run the file has forgotten, and not of the launch of this reservation alone."""
    return (
        recorded_run(state, run_id) is None and has_forgotten_runs(state) and not _was_made_since(run_id, reservation)
    )


def name_is_shared(state: Mapping[str, Any], run_id: str, lease_id: str, reservation: Any) -> bool:
    """Whether a launch that is not on file yet reported a name that alone does not say it is meant."""
    return _is_name_of_another_run(state, run_id, lease_id) or _may_be_forgotten_name(state, run_id, reservation)


def run_was_dropped(state: Any, run_id: str) -> bool:
    """Whether this run has ended, and its record is gone from both histories."""
    return _run_mark(run_id) in _ended_runs(state)


def run_name_is_taken(config: dict[str, Any], run_id: str, reservation_id: str) -> bool:
    """Whether the launch of this reservation reported a name the state file has for another run."""
    state_path = _state_file_path(config)
    disk = _read_disk_state(state_path, _status_file_path(config)) if state_path is not None else None
    return disk is not None and _is_name_of_another_run(disk, run_id, reservation_id)


def open_worker_lease(
    config: dict[str, Any],
    state: dict[str, Any],
    run_id: str,
    worker_record: dict[str, Any],
    *,
    replace_run_id: str | None = None,
    clear_pause_task_id: str | None = None,
    name_has_traces: bool = False,
    refusal: Callable[[], str | None] | None = None,
    beside: ContextManager[Any] | None = None,
    save_fn: Callable[[dict[str, Any], dict[str, Any]], None] | None = None,
) -> None:
    """Put the lease of a run a dispatch starts on file.

    A dispatch reserves it before the launch, under a name nobody has used. Then
    ``replace_run_id`` names that reservation, and the run it became takes its
    place under the name the launch gave it. What proves that it was started now
    is the open reservation. A run that is on file, or was, is not started a
    second time, unless it is the very one that reservation has become.

    The launch can also have reported the name of an earlier run of the card that
    has nothing left. Unless nobody can speak for that one any more, the name
    alone does not say which of the two is meant, so the lease is marked and the
    reservation says it. What goes by the name alone, a receipt or an approval,
    would count for both: with ``name_has_traces`` there is some, and the name
    cannot be used again, also if the file has forgotten the run it was. Once it
    may have forgotten some, a name that was not made for this launch can be that
    of one of them, and is marked as well.

    ``refusal`` says why the lease may not be taken, or None. It is asked with the
    state locked, so that nothing is saved between its answer and the lease; it
    must not wait for anyone who can be waiting for that lock. If it goes by more
    than the state, ``beside`` locks that; it is taken before the state's lock.
    """
    writer = save_fn or save_runtime_state
    state_path = _state_file_path(config)
    if state_path is None:
        return
    with beside or nullcontext(), _state_transaction(config, state_path, state):
        _raise_if_refused(refusal)
        disk_state = _latest_state(config, state_path, state)
        workers = disk_state.setdefault("workers", {})
        if disk_state.on_disk and replace_run_id and not _is_launching(workers.get(replace_run_id)):
            raise RunAlreadyKnown(f"the reservation {replace_run_id} of run {run_id} is not open any more")
        if disk_state.on_disk and (name_has_traces or _is_name_of_another_run(disk_state, run_id, replace_run_id)):
            known = recorded_run(disk_state, run_id)
            if not replace_run_id or name_has_traces or not _may_take_its_name(run_id, known, worker_record):
                raise RunAlreadyKnown(f"run {run_id} is on file, or was, and cannot be started again")
            if not _has_left_for_good(known):
                worker_record["name_used_before"] = True
        elif disk_state.on_disk and replace_run_id and _may_be_forgotten_name(disk_state, run_id, workers.get(replace_run_id)):
            worker_record["name_used_before"] = True
        if replace_run_id and replace_run_id != run_id:
            workers.pop(replace_run_id, None)
            disk_state.released.add(replace_run_id)
        workers[run_id] = deepcopy(worker_record)
        disk_state.opened.add(run_id)
        if clear_pause_task_id:
            clear_dispatch_pause(disk_state, task_id=clear_pause_task_id, worker_run_id=run_id)
        writer(config, disk_state)
        _lease_is_known(state, run_id, worker_record, disk_state)


def persist_worker_lease(
    config: dict[str, Any],
    state: dict[str, Any],
    run_id: str,
    worker_record: dict[str, Any],
    *,
    refusal: Callable[[], str | None] | None = None,
    beside: ContextManager[Any] | None = None,
    save_fn: Callable[[dict[str, Any], dict[str, Any]], None] | None = None,
) -> bool:
    """Persist what became of a run on file, without overwriting unrelated disk state.

    Returns whether that is the current record now. It is not if the run is not
    on file any more, has ended, or went on since ``worker_record`` or ``state``
    was loaded. ``refusal`` and ``beside`` are as in ``open_worker_lease``.
    """
    writer = save_fn or save_runtime_state
    state_path = _state_file_path(config)
    if state_path is None:
        return False
    with beside or nullcontext(), _state_transaction(config, state_path, state):
        _raise_if_refused(refusal)
        disk_state = _latest_state(config, state_path, state)
        workers = disk_state.setdefault("workers", {})
        if run_id not in workers:
            return False
        _refuse_unusable_records({"workers": {run_id: worker_record}})
        known = state.baseline.get("workers", {}).get(run_id) if isinstance(state, RuntimeState) else None
        if _current_lease(worker_record, workers[run_id], known) is not worker_record:
            return False
        workers[run_id] = deepcopy(worker_record)
        writer(config, disk_state)
        if run_id in (state.get("workers") or {}):  # Otherwise its next save would read as "removed on purpose".
            _lease_is_known(state, run_id, worker_record, disk_state)
    return True


def _raise_if_refused(refusal: Callable[[], str | None] | None) -> None:
    reason = refusal() if refusal is not None else None
    if reason:
        raise LeaseRefused(reason)


def _lease_is_known(
    state: dict[str, Any], run_id: str, record: dict[str, Any], written: Mapping[str, Any],
) -> None:
    """``state`` has just written this record itself, so it is no news to it, and its next save says the same."""
    record[_LEASE_CHANGES] = _lease_changes(written["workers"].get(run_id))
    held = (state.get("workers") or {}).get(run_id)
    if isinstance(held, dict) and held is not record:
        held.clear()
        held.update(deepcopy(record))
    if isinstance(state, RuntimeState):
        state.baseline.setdefault("workers", {})[run_id] = _lease_digest(record)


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

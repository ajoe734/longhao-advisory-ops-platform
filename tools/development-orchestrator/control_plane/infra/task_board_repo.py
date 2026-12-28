from __future__ import annotations

import json
import os
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator, Mapping

try:
    import fcntl
except ImportError:  # pragma: no cover - non-POSIX fallback
    fcntl = None


@dataclass
class _LockState:
    lock: threading.RLock
    owner_pid: int = 0
    owner_thread_id: int | None = None
    depth: int = 0
    descriptor: int | None = None


_PROCESS_LOCKS: dict[str, _LockState] = {}
_PROCESS_LOCKS_GUARD = threading.Lock()
_LOCKS_PID: int = os.getpid()


def _reset_locks_after_fork() -> None:
    """Rebuild in-process locks and drop inherited flock descriptors after fork.

    Never call ``fcntl.flock(fd, LOCK_UN)`` on inherited descriptors in the
    child: on Linux, ``flock`` locks belong to the open file description shared
    with the parent, so unlocking in the child would release the parent's lock.
    """
    global _PROCESS_LOCKS, _PROCESS_LOCKS_GUARD, _LOCKS_PID
    for state in list(_PROCESS_LOCKS.values()):
        descriptor = state.descriptor
        state.descriptor = None
        state.depth = 0
        state.owner_thread_id = None
        if descriptor is not None:
            try:
                os.close(descriptor)
            except OSError:
                pass
    _PROCESS_LOCKS = {}
    _PROCESS_LOCKS_GUARD = threading.Lock()
    _LOCKS_PID = os.getpid()


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_reset_locks_after_fork)


class TaskBoardUnreadable(ValueError):
    """The board file is not the one JSON object it was written as."""


def _refuse_repeated_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    document = dict(pairs)
    if len(document) != len(pairs):
        raise ValueError("a key appears twice in one object")
    return document


def parse_single_object(text: str) -> dict[str, Any]:
    """The one JSON object ``text`` consists of.

    ``common.load_json`` repairs what people type by hand and takes the first of
    several documents. Machine truth has to be read as written: which of two
    documents is the current one cannot be told.
    """
    document = json.loads(text, object_pairs_hook=_refuse_repeated_keys)
    if not isinstance(document, dict):
        raise ValueError("not a JSON object")
    return document


def card_id_problem(card_id: Any) -> str | None:
    """Why this cannot be the id of a card, or None.

    Commands compare ids as they are, leases and handoffs without the blanks
    around them. An id with blanks, or with something nobody can see, would be
    one card to the first and another one, or none, to the others. The keys of
    handoffs and events separate the id from the rest by ``|`` and ``:``.
    """
    if not isinstance(card_id, str) or not card_id:
        return "a card id must be text"
    if not card_id.isprintable() or any(char.isspace() for char in card_id):
        return f"card id {card_id!r} contains blanks or invisible characters"
    if "|" in card_id or ":" in card_id:
        return f"card id {card_id!r} contains | or :, which end an id in the keys of handoffs and events"
    return None


def refuse_ambiguous_cards(board: Mapping[str, Any], schema: Mapping[str, Any] | None = None) -> None:
    """Two records of one card cannot both be current, and each reader would pick its own."""
    schema = schema or {}
    cards = board.get(str(schema.get("tasks_path") or "tasks"))
    seen: set[str] = set()
    for card in cards if isinstance(cards, list) else []:
        card_id = card.get(str(schema.get("task_id_field") or "id")) if isinstance(card, dict) else None
        if card_id in (None, ""):
            continue
        problem = card_id_problem(card_id)
        if problem:
            raise ValueError(problem)
        if card_id in seen:
            raise ValueError(f"card {card_id} appears twice")
        seen.add(card_id)


def read_task_board(status_file: Path, schema: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """The board as written, with every card once; empty if the file is missing or empty."""
    try:
        text = status_file.read_text(encoding="utf-8")
        board = parse_single_object(text) if text.strip() else {}
        refuse_ambiguous_cards(board, schema)
        return board
    except FileNotFoundError:
        return {}
    except ValueError as exc:
        raise TaskBoardUnreadable(
            f"task board {status_file} is damaged ({exc}); nothing is dispatched or changed until it is one JSON "
            "object with every card once, under an id without blanks, | or :"
        ) from exc


def task_board_lock_path(status_file: Path) -> Path:
    return status_file.with_name(f".{status_file.name}.control-plane.lock")


def _lock_state(path: Path) -> _LockState:
    global _LOCKS_PID
    current_pid = os.getpid()
    if _LOCKS_PID != current_pid:
        _reset_locks_after_fork()
    key = str(path.resolve())
    with _PROCESS_LOCKS_GUARD:
        state = _PROCESS_LOCKS.get(key)
        if state is None or state.owner_pid != current_pid:
            state = _LockState(lock=threading.RLock(), owner_pid=current_pid)
            _PROCESS_LOCKS[key] = state
        return state


@contextmanager
def task_board_transaction(status_file: Path) -> Iterator[None]:
    """Serialize a complete task-board read/decide/write transaction.

    ``ai-status.json`` is touched by workers, the supervisor, and operator CLI
    commands. Atomic rename prevents torn files, but it does not prevent two
    writers from both reading revision N and then overwriting each other. This
    lock covers the whole mutation transaction, allows same-PID same-thread
    re-entry without self-deadlocking on Linux ``flock``, rebuilds locks across
    ``fork()``, and serializes across threads and processes.
    """

    status_file = status_file.resolve()
    lock_path = task_board_lock_path(status_file)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    current_pid = os.getpid()
    current_tid = threading.get_ident()
    state = _lock_state(lock_path)
    with state.lock:
        is_reentrant = (
            state.depth > 0
            and state.owner_pid == current_pid
            and state.owner_thread_id == current_tid
            and state.descriptor is not None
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
            state.descriptor = descriptor
            state.owner_pid = current_pid
            state.owner_thread_id = current_tid
            state.depth = 1
        else:
            state.depth += 1
        try:
            yield
        finally:
            if os.getpid() == current_pid:
                state.depth -= 1
                if state.depth == 0:
                    descriptor = state.descriptor
                    state.descriptor = None
                    state.owner_thread_id = None
                    if descriptor is not None:
                        try:
                            if fcntl is not None:
                                fcntl.flock(descriptor, fcntl.LOCK_UN)
                        finally:
                            os.close(descriptor)

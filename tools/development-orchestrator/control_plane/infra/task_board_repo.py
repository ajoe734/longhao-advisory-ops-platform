from __future__ import annotations

import os
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

try:
    import fcntl
except ImportError:  # pragma: no cover - non-POSIX fallback
    fcntl = None


@dataclass
class _LockState:
    lock: threading.RLock
    depth: int = 0
    descriptor: int | None = None


_PROCESS_LOCKS: dict[str, _LockState] = {}
_PROCESS_LOCKS_GUARD = threading.Lock()


def task_board_lock_path(status_file: Path) -> Path:
    return status_file.with_name(f".{status_file.name}.control-plane.lock")


def _lock_state(path: Path) -> _LockState:
    key = str(path.resolve())
    with _PROCESS_LOCKS_GUARD:
        state = _PROCESS_LOCKS.get(key)
        if state is None:
            state = _LockState(lock=threading.RLock())
            _PROCESS_LOCKS[key] = state
        return state


@contextmanager
def task_board_transaction(status_file: Path) -> Iterator[None]:
    """Serialize a complete task-board read/decide/write transaction.

    ``ai-status.json`` is touched by workers, the supervisor, and operator CLI
    commands. Atomic rename prevents torn files, but it does not prevent two
    writers from both reading revision N and then overwriting each other. This
    lock covers the whole mutation transaction, allows same-thread re-entry
    without self-deadlocking on Linux ``flock``, and serializes across both
    threads and processes.
    """

    status_file = status_file.resolve()
    lock_path = task_board_lock_path(status_file)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    state = _lock_state(lock_path)
    with state.lock:
        if state.depth == 0:
            descriptor = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
            try:
                if fcntl is not None:
                    fcntl.flock(descriptor, fcntl.LOCK_EX)
            except BaseException:
                os.close(descriptor)
                raise
            state.descriptor = descriptor
        state.depth += 1
        try:
            yield
        finally:
            state.depth -= 1
            if state.depth == 0:
                descriptor = state.descriptor
                state.descriptor = None
                if descriptor is not None:
                    try:
                        if fcntl is not None:
                            fcntl.flock(descriptor, fcntl.LOCK_UN)
                    finally:
                        os.close(descriptor)

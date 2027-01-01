"""Optional pytest plugin: which lock was wanted while which other was held, and whether that can deadlock.

    PYTHONPATH=.:apps/api/src python3 -m pytest -p tests.modules.research.lock_trace <tests>

It wraps the locks that ``apps/api/src`` and ``workers`` create and prints every module pair that is part of a
cycle, with one call path each. It changes no behavior and only sees the paths the chosen tests run.
"""
from __future__ import annotations

import sys
import threading
import traceback

SOURCES = ("/apps/api/src/", "/workers/")
_held = threading.local()
_edges: dict[tuple[str, str], str] = {}


def _short(path: str) -> str:
    return path.split("/apps/api/src/")[-1].replace("modules/", "")


class _Traced:
    def __init__(self, inner, name: str) -> None:
        self._inner, self._name = inner, name

    def acquire(self, *args, **kwargs):
        held = _held.__dict__.setdefault("locks", [])
        if self not in held:
            for other in held:
                if other._name != self._name and (other._name, self._name) not in _edges:
                    _edges[other._name, self._name] = " > ".join(
                        f"{_short(row.filename)}:{row.lineno}" for row in traceback.extract_stack()
                        if any(source in row.filename for source in SOURCES))
        taken = self._inner.acquire(*args, **kwargs)
        if taken:
            held.append(self)
        return taken

    def release(self) -> None:
        held = _held.locks
        del held[len(held) - 1 - held[::-1].index(self)]
        self._inner.release()

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, *_) -> None:
        self.release()

    def __getattr__(self, name: str):
        return getattr(self._inner, name)


def _factory(real):
    def make():
        frame = sys._getframe(1)
        path = frame.f_code.co_filename
        if not any(source in path for source in SOURCES):
            return real()
        owner = frame.f_locals.get("self")
        return _Traced(real(), f"{_short(path).removesuffix('.py')}:{type(owner).__name__ if owner is not None else 'module'}")

    return make


threading.RLock, threading.Lock = _factory(threading.RLock), _factory(threading.Lock)


def _reaches(start: str, end: str) -> bool:
    seen, todo = set(), [start]
    while todo:
        name = todo.pop()
        if name == end:
            return True
        if name not in seen:
            seen.add(name)
            todo += [after for before, after in _edges if before == name]
    return False


def pytest_terminal_summary(terminalreporter) -> None:
    cycles = sorted(edge for edge in _edges if _reaches(edge[1], edge[0]))
    terminalreporter.section("lock order")
    terminalreporter.line(f"{len(_edges)} pairs taken together, {len(cycles)} of them in a cycle")
    for edge in cycles:
        terminalreporter.line(f"{edge[0]} -> {edge[1]}\n    {_edges[edge]}")

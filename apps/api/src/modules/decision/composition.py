"""Trusted-host assembly for the UC-05 Decision Inbox.

This is the production counterpart to ``synthetic.py``'s development-only
``register``: it wires a caller-supplied :class:`PostgresDecisionRepository`
and caller-supplied, already-verified adapters into the existing
``DecisionInbox`` and ``http.create_router`` -- the same inbox class and the
same router factory the synthetic composition uses, so no command handling
or HTTP boundary is duplicated here.

``DecisionHost`` never reads an environment variable, a default directory,
or any other configuration ``synthetic.py`` consults (``decision_repository_path``,
``LONGHAO_DECISION_SQLITE_PATH``); every dependency is an explicit
constructor argument supplied by the caller (the deployment's own bootstrap).
There is no SQLite or in-memory fallback: a missing or wrong-typed
repository, a missing adapter, or a repository construction failure all
raise before any router is mounted.

Supply ``runtime.decision_host`` before discovery. The M05 plugin mounts its
router alongside candidate and catalogue routes with the same signed ingress.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from inspect import isasyncgenfunction, iscoroutinefunction, isgeneratorfunction
from typing import Any, Callable

from longhao_platform.app import PlatformRuntime
from longhao_platform.types import Principal, utc_now
from modules.pantheon_intake.ports import WebhookSignaturePort

from .http import create_router
from .intake import DecisionIntake
from .postgres_repository import PostgresDecisionRepository
from .service import DecisionCase, DecisionInbox


def _synchronous(callback: Any) -> bool:
    # The adapter boundary calls verify() synchronously and relies on it raising
    # on rejection. Returning a coroutine or generator would skip verification.
    return callable(callback) and not isinstance(callback, type) and not any(
        iscoroutinefunction(fn) or isasyncgenfunction(fn) or isgeneratorfunction(fn)
        for fn in (callback, callback.__call__)
    )


def require_trusted(port: Any, *methods: str) -> None:
    if isinstance(port, type) or getattr(port, "is_fake", None) is not False or not all(
        _synchronous(getattr(port, method, None)) for method in methods
    ):
        raise RuntimeError("M05 requires an explicitly trusted synchronous adapter")


@dataclass(frozen=True)
class DecisionHost:
    """Process-local injection boundary. All I/O ports are owned by the caller;
    this dataclass only validates trust declarations and assembles the inbox."""

    repository: PostgresDecisionRepository
    intake: DecisionIntake
    find_research: Callable[[DecisionCase, datetime], list[dict[str, Any]]]
    handoff: Callable[[DecisionCase, str], tuple[str, str]]
    eligible_analysts: Callable[[DecisionCase], list[dict[str, str]]]
    assign: Callable[[DecisionCase, Principal, str, str, str], None]
    verifier: WebhookSignaturePort
    tenant_id: str
    clock: Callable[[], datetime] = utc_now
    # Without these the status view shows the check as not performed, never as "no impact".
    explain_exclusions: Callable[[DecisionCase, datetime], list[dict[str, Any]]] | None = None
    find_impact: Callable[[DecisionCase], dict[str, Any]] | None = None

    def _validate(self) -> None:
        if type(self.repository) is not PostgresDecisionRepository:
            raise RuntimeError("UC-05 requires the PostgreSQL repository, not a fallback adapter")
        if self.repository.tenant_id != self.tenant_id:
            raise RuntimeError("UC-05 host tenant does not match the repository's bound tenant")
        require_trusted(self.repository, "atomic", "read", "snapshot", "has_event")
        if type(self.intake) is not DecisionIntake:
            raise RuntimeError("UC-05 requires the real DecisionIntake, not a stand-in")
        if not _synchronous(self.clock):
            raise RuntimeError("UC-05 requires a synchronous clock")
        require_trusted(self.verifier, "verify")
        # DecisionIntake accepts the same ports in synthetic mode. Check
        # the actual dependencies it will use, not a second host-side list.
        require_trusted(self.intake.source_authority, "condition", "lookup")
        require_trusted(self.intake._member_lookup, "lookup")
        for callback in (self.intake._evidence_exists, self.find_research, self.handoff,
                         self.eligible_analysts, self.assign,
                         *(port for port in (self.explain_exclusions, self.find_impact) if port is not None)):
            if not _synchronous(callback):
                raise RuntimeError("UC-05 requires explicit evidence and research callables")
            require_trusted(getattr(callback, "__self__", callback))

    def inbox(self) -> DecisionInbox:
        self._validate()
        return DecisionInbox(
            self.intake, self.find_research, self.handoff, self.eligible_analysts, self.assign,
            clock=self.clock, repository=self.repository,
            explain_exclusions=self.explain_exclusions, find_impact=self.find_impact,
        )

    def router(self, runtime: PlatformRuntime) -> Any:
        """Build the validated router. M05 owns registration on the runtime."""
        return create_router(runtime, self.inbox(), self.verifier, self.tenant_id)

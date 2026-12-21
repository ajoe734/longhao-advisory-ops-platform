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

Decision has no ``plugin.py``/manifest slot of its own yet -- its synthetic
wiring today is reached from
``apps/api/src/modules/pantheon_intake/plugin.py``'s ``register`` (it calls
``modules.decision.synthetic.register`` when a synthetic world exists). Mounting this host
in a real deployment is a follow-up integration at that same call site (or a
future decision-owned plugin module); this module only provides the
assembly, proven end to end by test through the existing ``create_router``.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable

from longhao_platform.app import PlatformRuntime
from longhao_platform.types import Principal, utc_now
from modules.pantheon_intake.ports import WebhookSignaturePort

from .http import create_router
from .intake import DecisionIntake
from .postgres_repository import PostgresDecisionRepository
from .service import DecisionCase, DecisionInbox


def require_trusted(port: Any, *methods: str) -> None:
    if getattr(port, "is_fake", None) is not False or not all(
        callable(getattr(port, method, None)) for method in methods
    ):
        raise RuntimeError("UC-05 requires an explicitly trusted adapter")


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

    def _validate(self) -> None:
        if type(self.repository) is not PostgresDecisionRepository:
            raise RuntimeError("UC-05 requires the PostgreSQL repository, not a fallback adapter")
        if self.repository.tenant_id != self.tenant_id:
            raise RuntimeError("UC-05 host tenant does not match the repository's bound tenant")
        require_trusted(self.repository, "atomic", "read", "snapshot", "has_event")
        if type(self.intake) is not DecisionIntake:
            raise RuntimeError("UC-05 requires the real DecisionIntake, not a stand-in")
        require_trusted(self.verifier, "verify")
        # DecisionIntake accepts the same ports in synthetic mode. Check
        # the actual dependencies it will use, not a second host-side list.
        require_trusted(self.intake.source_authority, "condition", "lookup")
        require_trusted(self.intake._member_lookup, "lookup")
        for callback in (self.intake._evidence_exists, self.find_research, self.handoff,
                         self.eligible_analysts, self.assign):
            if not callable(callback):
                raise RuntimeError("UC-05 requires explicit evidence and research callables")
            require_trusted(getattr(callback, "__self__", callback))

    def inbox(self) -> DecisionInbox:
        self._validate()
        return DecisionInbox(
            self.intake, self.find_research, self.handoff, self.eligible_analysts, self.assign,
            clock=self.clock, repository=self.repository,
        )

    def router(self, runtime: PlatformRuntime) -> Any:
        """Build a fresh inbox and mount it through the existing ``create_router``.

        The caller still owns ``runtime.include_router(...)``; this only
        proves the trusted host produces a router through the unmodified,
        already-reviewed HTTP boundary.
        """
        return create_router(runtime, self.inbox(), self.verifier, self.tenant_id)

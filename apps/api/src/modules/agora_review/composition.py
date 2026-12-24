"""Trusted-host assembly for the M06 research review workbench.

Production counterpart to the synthetic branch of ``plugin.py``. The deployment
bootstrap supplies the PostgreSQL store, the Servant, diff and webhook secret
adapters and the tenant as one :class:`AgoraReviewHost` in
``runtime.agora_review_host`` before module discovery. Service and HTTP router
are the same ones the synthetic mode uses.

Nothing is read from the environment and there is no in-memory or fake
fallback: a missing or untrusted dependency raises before a route is mounted.
"""
from __future__ import annotations

from dataclasses import dataclass
from inspect import isasyncgenfunction, iscoroutinefunction, isgeneratorfunction
from typing import Any, Callable

from longhao_platform.types import PlatformError, Principal, Request as PlatformRequest

from .domain import ActorContext
from .http import create_fastapi_router
from .ports import ArtifactDiffPort, ServantPort, WebhookSecretPort
from .postgres_repository import PostgresAgoraReviewRepository
from .service import AgoraReviewService

_PRINCIPAL_TYPES = {"human": "staff", "service": "service"}


def _synchronous(value: Any) -> bool:
    # The service calls its ports synchronously. A coroutine or generator would
    # be used as if it were the adapter's answer.
    return callable(value) and not any(
        check(fn) for fn in (value, value.__call__) for check in (iscoroutinefunction, isasyncgenfunction, isgeneratorfunction)
    )


def _require_trusted(name: str, port: Any, *methods: str) -> None:
    if isinstance(port, type) or getattr(port, "is_fake", None) is not False or not all(
        _synchronous(getattr(port, method, None)) for method in methods
    ):
        raise RuntimeError(f"M06 requires an explicitly trusted (is_fake=False) synchronous {name}")


@dataclass(frozen=True)
class AgoraReviewHost:
    """Everything one tenant's M06 deployment needs, supplied by the caller."""

    repository: PostgresAgoraReviewRepository
    servant: ServantPort
    diff_port: ArtifactDiffPort
    webhook_secrets: WebhookSecretPort
    tenant_id: str

    def _validate(self) -> None:
        if type(self.repository) is not PostgresAgoraReviewRepository:
            raise RuntimeError("M06 requires the PostgreSQL repository, not a fallback adapter")
        if self.repository.tenant_id != self.tenant_id:
            raise RuntimeError("M06 host tenant does not match the repository's bound tenant")
        _require_trusted(
            "Servant adapter", self.servant, "open_conversation", "submit_revision", "get_revision_status", "health_check",
        )
        _require_trusted("diff adapter", self.diff_port, "diff")
        _require_trusted("webhook secret source", self.webhook_secrets, "secret_for")

    def router(self, authenticator: Any, *, environment: str) -> Any:
        self._validate()
        _require_trusted("authenticator", authenticator, "authenticate")
        service = AgoraReviewService(
            self.repository, self.servant, self.diff_port, self.webhook_secrets, environment=environment,
        )
        return create_fastapi_router(service, _context_resolver(authenticator, self.tenant_id))


def _context_resolver(authenticator: Any, tenant_id: str) -> Callable[[Any], ActorContext]:
    def resolve(request: Any) -> ActorContext:
        principal = authenticator.authenticate(PlatformRequest(request.method, request.url.path, dict(request.headers)))
        # Refused before any lookup, so the answer is the same whether or not the resource exists.
        if (not isinstance(principal, Principal) or principal.enabled is not True
                or principal.actor_type not in _PRINCIPAL_TYPES or str(principal.tenant_id) != tenant_id):
            raise PlatformError(403, "PRINCIPAL_NOT_ALLOWED", "This identity cannot use this module.")
        return ActorContext(
            tenant_id=tenant_id, actor_id=str(principal.actor_id), roles=principal.roles,
            principal_type=_PRINCIPAL_TYPES[principal.actor_type],
        )

    return resolve


def register_configured(runtime: Any) -> None:
    """Mount M06 from ``runtime.agora_review_host``, or raise without mounting anything."""
    host = getattr(runtime, "agora_review_host", None)
    if runtime.config.synthetic_providers is not False:
        raise RuntimeError("M06 requires an explicit provider mode")
    if type(host) is not AgoraReviewHost:
        raise RuntimeError("M06 requires a configured AgoraReviewHost")
    # Each call builds a new router, which PlatformRuntime cannot recognise as a duplicate.
    if any("M06" in getattr(router, "tags", ()) for router in runtime.routers):
        raise PlatformError(500, "DUPLICATE_ROUTER")
    runtime.include_router(host.router(runtime.authenticator, environment=runtime.config.environment))

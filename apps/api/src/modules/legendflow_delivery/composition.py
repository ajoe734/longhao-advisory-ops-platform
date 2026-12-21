"""Trusted assembly for M09: the one place that may hand a real PostgresRepository
to LegendflowDeliveryService, its HTTP router and its workers.

``register()`` in ``plugin.py`` still only builds the synthetic, in-memory
composition for local/dev/test platform runs; wiring this entry point into
that production bootstrap is a separate, not-yet-scheduled task. This module
exists so tests (and that future task) share exactly one assembly path
instead of each hand-rolling ``PostgresRepository(...)`` + ``Service(...)``
differently. There is no fallback path here: if the DSN is missing, the
connecting role is wrong, or the schema check fails, construction raises --
callers never receive a silently-degraded in-memory repository instead.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from .http import create_fastapi_router
from .ports import (
    ChannelProofPort,
    ChannelSendPort,
    EntitlementPort,
    IntegrationKeyPort,
    PublicationPort,
    PublicationRecipientPort,
    ReportAccessPort,
)
from .postgres_repository import PostgresRepository
from .repository import Repository
from .service import LegendflowDeliveryService

if TYPE_CHECKING:
    from workers.tasks.legendflow_delivery.consumer import M09EventConsumer
    from workers.tasks.legendflow_delivery.tasks import DispatchWorker, EventPublisherPort, OutboxPublisher


def require_trusted(port: object, *methods: str) -> None:
    if getattr(port, "is_fake", None) is not False or not all(callable(getattr(port, method, None)) for method in methods):
        raise RuntimeError("M09 requires an explicitly trusted (is_fake=False) adapter")


def configured_repository(dsn: str) -> Repository:
    """The only call site allowed to construct ``PostgresRepository``.

    Never falls back to ``InMemoryRepository`` -- a missing DSN, wrong
    connecting role, or RLS/grant mismatch raises instead of returning a
    degraded repository.
    """
    if not dsn or not dsn.strip():
        raise RuntimeError("M09 PostgreSQL DSN is required (LONGHAO_M09_DATABASE_URL)")
    return PostgresRepository(dsn)


@dataclass(frozen=True)
class M09Host:
    """Everything one trusted M09 deployment needs, built once per process/tenant scope."""

    repository: Repository
    publications: PublicationPort
    recipients: PublicationRecipientPort
    entitlements: EntitlementPort
    report_access: ReportAccessPort
    channel_proof: ChannelProofPort
    channel_send: ChannelSendPort
    integration_keys: IntegrationKeyPort
    hmac_key: bytes = field(repr=False)
    publisher: "EventPublisherPort | None" = None

    def _validate_repository(self) -> None:
        if type(self.repository) is not PostgresRepository:
            raise RuntimeError("M09Host requires PostgresRepository")
        require_trusted(self.repository, "atomic", "read")

    def service(self, *, environment: str = "production") -> LegendflowDeliveryService:
        self._validate_repository()
        return LegendflowDeliveryService(
            self.repository,
            publications=self.publications,
            recipients=self.recipients,
            entitlements=self.entitlements,
            report_access=self.report_access,
            channel_proof=self.channel_proof,
            channel_send=self.channel_send,
            integration_keys=self.integration_keys,
            hmac_key=self.hmac_key,
            environment=environment,
        )

    def router(self, context_resolver, *, environment: str = "production"):
        """The HTTP router's only trusted-assembly entry point for a real repository."""
        return create_fastapi_router(self.service(environment=environment), context_resolver)

    def consumer(self) -> "M09EventConsumer":
        from workers.tasks.legendflow_delivery.consumer import M09EventConsumer

        self._validate_repository()
        return M09EventConsumer(self.repository, self.service())

    def dispatch_worker(self) -> "DispatchWorker":
        from workers.tasks.legendflow_delivery.tasks import DispatchWorker

        self._validate_repository()
        return DispatchWorker(self.service())

    def outbox_publisher(self) -> "OutboxPublisher":
        from workers.tasks.legendflow_delivery.tasks import OutboxPublisher

        self._validate_repository()
        if self.publisher is None:
            raise RuntimeError("M09Host.outbox_publisher requires a publisher adapter")
        return OutboxPublisher(self.repository, self.publisher)

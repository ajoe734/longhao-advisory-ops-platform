"""Process-local injection boundary for M01 API and tenant-bound worker hosts."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Protocol

from longhao_platform.types import Principal

from .domain import require_uuid
from .ports import CustomerSourcePort, EvidencePort, IdentityProviderPort
from .postgres_repository import PostgresRepository
from .repository import Scope
from .service import CustomerIdentityApplicationService

if TYPE_CHECKING:
    from workers.tasks.customer_identity_application.consumer import M01EventConsumer
    from workers.tasks.customer_identity_application.tasks import (
        EventPublisherPort, LegendFlowCorrectionPort, LegendFlowCorrectionWorker, OutboxPublisher, TaskRunner,
    )


class CustomerBindingPort(Protocol):
    is_fake: bool

    def customer_for(self, principal: Principal) -> str | None:
        """Resolve a verified member subject inside principal.tenant_id."""


@dataclass(frozen=True)
class Workers:
    consumer: M01EventConsumer
    corrections: LegendFlowCorrectionWorker
    outbox: OutboxPublisher
    jobs: TaskRunner


def require_trusted(port, *methods: str) -> None:
    if getattr(port, "is_fake", None) is not False or not all(
        callable(getattr(port, method, None)) for method in methods
    ):
        raise RuntimeError("M01 requires explicitly trusted adapters")


@dataclass(frozen=True)
class M01Host:
    repository: PostgresRepository
    identity_provider: IdentityProviderPort
    evidence: EvidencePort
    customer_sources: CustomerSourcePort
    bindings: CustomerBindingPort
    corrections: LegendFlowCorrectionPort
    publisher: EventPublisherPort
    hmac_key: bytes = field(repr=False)
    allow_unmatched_staff_link: bool = False

    def _validate(self) -> None:
        if type(self.repository) is not PostgresRepository or self.repository.synthetic_only:
            raise RuntimeError("M01 requires PostgreSQL")
        require_trusted(self.repository, "atomic")
        require_trusted(self.repository.protection, "seal", "unseal")
        require_trusted(self.identity_provider, "verify", "is_account_proof")
        require_trusted(self.evidence, "exists", "customer_authored", "merge_allowed", "content_sha256",
                        "content_size", "answers")
        require_trusted(self.customer_sources, "snapshots")
        require_trusted(self.bindings, "customer_for")
        require_trusted(self.corrections, "request_correction", "lookup_correction")
        require_trusted(self.publisher, "publish", "lookup")
        if not isinstance(self.hmac_key, bytes) or len(self.hmac_key) < 32:
            raise RuntimeError("M01 requires a host-supplied HMAC key")

    def service(self) -> CustomerIdentityApplicationService:
        self._validate()
        return CustomerIdentityApplicationService(
            self.repository, self.identity_provider, self.evidence, self.customer_sources,
            hmac_key=self.hmac_key, environment="production", allow_unmatched_staff_link=self.allow_unmatched_staff_link,
        )

    def workers_for(self, tenant_id: str, actor_id: str) -> Workers:
        """The scheduler supplies a trusted subscription, never the event body."""
        from workers.tasks.customer_identity_application.consumer import M01EventConsumer
        from workers.tasks.customer_identity_application.tasks import (
            LegendFlowCorrectionWorker, OutboxPublisher, TaskRunner,
        )

        self._validate()
        scope = Scope(require_uuid(tenant_id, "tenant_id"), require_uuid(actor_id, "actor_id"))
        return Workers(
            M01EventConsumer(self.repository, scope=scope),
            LegendFlowCorrectionWorker(self.repository, self.corrections, scope=scope),
            OutboxPublisher(self.repository, self.publisher, scope=scope),
            TaskRunner(self.repository, scope=scope),
        )

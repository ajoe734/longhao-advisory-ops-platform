"""M04 worker composition. Tenant comes from the trusted scheduler subscription."""
from __future__ import annotations

from dataclasses import dataclass

from modules.aml_cft.domain import require_uuid
from modules.aml_cft.ports import ScreeningProviderPort
from modules.aml_cft.repository import RestrictedArchive, configured_repository

from .consumer import AmlEventConsumer
from .tasks import EventPublisherPort, OutboxPublisher, RetentionSweeper, ReviewDueWorker, ScreeningDispatchWorker


@dataclass(frozen=True)
class AmlWorkers:
    tenant_id: str
    consumer: AmlEventConsumer
    outbox: OutboxPublisher
    dispatcher: ScreeningDispatchWorker
    retention: RetentionSweeper
    reviews: ReviewDueWorker

    def run_once(self, worker_id: str):
        self.reviews.run_once(tenant_id=self.tenant_id)
        return (self.dispatcher.run_once(worker_id, tenant_id=self.tenant_id),
                self.outbox.run_once(worker_id, tenant_id=self.tenant_id))


def configured_workers(tenant_id: str, archive: RestrictedArchive, screening: ScreeningProviderPort,
                       publisher: EventPublisherPort, *, environment: str = "production") -> AmlWorkers:
    tenant = require_uuid(tenant_id, "tenant_id")
    if environment != "test" and any(getattr(port, "is_fake", True) for port in (screening, publisher)):
        raise RuntimeError("M04 workers require configured providers")
    repository = configured_repository(archive, environment=environment)
    return AmlWorkers(tenant, AmlEventConsumer(repository, tenant_id=tenant), OutboxPublisher(repository, publisher),
                      ScreeningDispatchWorker(repository, screening), RetentionSweeper(repository), ReviewDueWorker(repository))

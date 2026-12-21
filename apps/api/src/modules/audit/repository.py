"""Host-supplied UC-20 ports. Production never resolves a synthetic directory."""
from dataclasses import dataclass
from typing import Callable, Protocol
from uuid import UUID


@dataclass(frozen=True)
class ObjectRef:
    storage_key: str
    object_version: str
    key_ref: str
    retention_policy_id: UUID


class Archive(Protocol):
    """Immutable, encrypted objects. Only a committed asset row makes a write visible."""

    def put(self, tenant: UUID, content: bytes) -> ObjectRef: ...
    def get(self, tenant: UUID, ref: ObjectRef) -> bytes: ...


class AuditChain(Protocol):
    def lock_prior_hash(self, db, tenant: UUID) -> str | None: ...


@dataclass(frozen=True)
class AuditProviders:
    dsn: str
    archive: Archive
    chain: AuditChain
    directory: Callable
    source: object
    sampling_policy: dict | None = None


class SyntheticPlans:
    """Only the explicitly synthetic platform fixture shares the test bus."""

    def __init__(self, runtime):
        self.store = runtime.store
        self.bus = runtime.commands

    def load(self, tenant, plan_id):
        row = self.store.aggregate(tenant, "audit_plan", plan_id)
        return row.state if row else None

    def plans(self, tenant):
        for row in self.store.audits(tenant):
            if row.action == "m14.create_audit_plan" and row.outcome == "success":
                yield row.resource_id, self.load(tenant, row.resource_id)

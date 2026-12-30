"""Host-supplied UC-20 ports. Production never resolves a synthetic directory."""
from dataclasses import dataclass, field
from typing import Callable, Protocol
from uuid import UUID

from longhao_platform.contracts import PlatformConfig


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
    dsn: str = field(repr=False)
    archive: Archive
    chain: AuditChain
    directory: Callable
    source: object
    sampling_policy: dict | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class AuditConfig(PlatformConfig):
    """Supply trusted adapters through the existing PlatformRuntime.bootstrap(config)."""

    synthetic_providers: bool = False
    audit_providers: AuditProviders = field(repr=False)
    # Trusted M13 constructor inputs. Both modules use the one service bound by M13 discovery.
    service_case_adapters: dict | None = field(default=None, repr=False)


class SyntheticPlans:
    """Only the explicitly synthetic platform fixture shares the test bus."""

    def __init__(self, runtime):
        self.runtime = runtime
        self.store = runtime.store
        self.bus = runtime.commands

    def has_assets(self, tenant, ids):
        from longhao_platform.synthetic_world import existing_world

        world = existing_world(self.runtime)
        return bool(world and world.tenant_id == str(tenant) and all(
            (asset := world.assets.get(identifier)) and asset.classification == "internal"
            for identifier in ids
        ))

    def load(self, tenant, plan_id):
        row = self.store.aggregate(tenant, "audit_plan", plan_id)
        return row.state if row else None

    def plans(self, tenant):
        for row in self.store.audits(tenant):
            if row.action == "m14.create_audit_plan" and row.outcome == "success":
                yield row.resource_id, self.load(tenant, row.resource_id)

"""Select exactly one UC-18 command bus and read store at module registration."""
from contextlib import nullcontext
from dataclasses import dataclass, field

from longhao_platform.contracts import PlatformConfig
from longhao_platform.types import PlatformError
from modules.audit.repository import AuditChain


@dataclass(frozen=True, slots=True)
class PostgresConfig:
    dsn: str = field(repr=False)
    chain: AuditChain


@dataclass(frozen=True, slots=True, kw_only=True)
class ComplianceConfig(PlatformConfig):
    """Trusted host configuration. Storage does not enable synthetic evidence."""

    synthetic_providers: bool = False
    compliance_storage: PostgresConfig = field(repr=False)


def repository_for(runtime):
    if isinstance(runtime.config, ComplianceConfig):
        from .postgres_repository import PostgresRepository

        return PostgresRepository(runtime.catalog, runtime.config.compliance_storage)
    if runtime.config.synthetic_providers:
        return SyntheticRepository(runtime)
    raise PlatformError(503, "COMPLIANCE_EVIDENCE_PROVIDER_UNAVAILABLE")


class SyntheticRepository:
    """Only the in-process fixture shares the runtime bus and its audit index."""

    def __init__(self, runtime):
        self.store = runtime.store
        self.bus = runtime.commands

    def scope(self, actor, command=None):
        from .service import CREATE, MATERIAL

        if (command and command.aggregate_type == MATERIAL and command.name != f"m14.{CREATE}"
                and not self.store.aggregate(actor.tenant_id, MATERIAL, command.aggregate_id)):
            raise PlatformError(404, "COMPLIANCE_MATERIAL_NOT_FOUND")
        return nullcontext()

    def materials(self, tenant, cursor, limit):
        from .service import CREATE, MATERIAL

        created = [row.resource_id for row in self.store.audits(tenant)
                   if row.action == f"m14.{CREATE}" and row.outcome == "success"]
        if cursor is not None and cursor not in created:
            raise PlatformError(422, "COMPLIANCE_CURSOR_INVALID")
        start = created.index(cursor) + 1 if cursor is not None else 0
        return [self.store.aggregate(tenant, MATERIAL, uid).state for uid in created[start:start + limit]]

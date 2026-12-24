"""Synthetic staff identity, evidence and M07 read projections."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from os import environ
from pathlib import Path
import re
from typing import TYPE_CHECKING
from uuid import UUID

if TYPE_CHECKING:
    from longhao_platform.app import Authenticator, PlatformRuntime


class PeopleAuthenticator:
    def __init__(self, base: Authenticator, people: PeopleService):
        self.base = base
        self.people = people

    def authenticate(self, request: Request):
        principal = self.base.authenticate(request)
        resource = None
        if request.method == "POST":
            match = re.fullmatch(r"/api/v1/report-versions/([^/]+)/signature", request.path)
            if match:
                try:
                    # Normalize the same UUID spellings as M07 before receipt lookup.
                    resource = str(UUID(match[1]))
                except ValueError:
                    pass  # Leave malformed identifiers to M07's path validation.
        return self.people.access_principal(principal, signing_resource=resource)


class SyntheticResearchQueue:
    def __init__(self, runtime: PlatformRuntime):
        self.runtime = runtime

    def list_for_tenant(self, tenant: str) -> list[ResearchWork]:
        world = existing_world(self.runtime)
        binding = world.modules.get("M07") if world and tenant == world.tenant_id else None
        if binding is None:
            return []

        def read(state):
            result = []
            for (owner, version_id), version in state.versions.items():
                if owner != tenant:
                    continue
                report = state.reports.get((tenant, version.report_id))
                if report is None:
                    continue
                result.append(self._work(state, tenant, version_id, version, report))
            return result

        return binding.repository.read(read)

    @staticmethod
    def _work(state, tenant, version_id, version, report) -> ResearchWork:
        historical = (report.current_version_id != version_id
                      or (tenant, version.source_candidate_id) in state.superseded_candidates)
        return ResearchWork(
            version_id, report.title, tuple(instrument_key(row) for row in report.instrument_refs),
            "superseded" if historical else version.status, version.valid_until, version.version,
        )

    def _signing_service(self, tenant: str):
        world = existing_world(self.runtime)
        service = world.service("M07", "service") if world and tenant == world.tenant_id else None
        if service is None or service.report_access is None or service.eligibility is not self.runtime.people:
            raise signing_unavailable()
        return service

    def signing_work(self, principal: Principal, resource: str) -> ResearchWork | None:
        tenant = str(principal.tenant_id)
        service = self._signing_service(tenant)
        context = ActorContext(tenant, str(principal.actor_id), principal.roles)

        def read(state):
            # Same lineage and member signing grant as M07 preflight. A tenant
            # queue entry alone does not establish access to a private case.
            service._check_access(state, context, "request_analyst_signature", {"report_version_id": resource})
            version = state.versions[(tenant, resource)]
            report = state.reports[(tenant, version.report_id)]
            return self._work(state, tenant, resource, version, report)

        try:
            return service.repository.read(read)
        except (NotFoundError, ForbiddenError):
            return None
        except (DomainError, OSError):
            raise signing_unavailable() from None

    def credential_expiry(self, tenant: str, actor: str, credential_id: str) -> datetime | None:
        registry = self._signing_service(tenant).qualifications
        if registry is None:
            raise signing_unavailable()
        try:
            credential = registry.verify(tenant, actor, credential_id)
        except ForbiddenError:
            return None
        except (DomainError, OSError):
            raise signing_unavailable() from None
        if (not isinstance(credential, QualifiedCredential) or not isinstance(credential.expires_at, datetime)
                or credential.expires_at.utcoffset() is None):
            raise signing_unavailable()
        if (credential.signer_id, credential.credential_id, credential.scope) != (actor, credential_id, PURPOSE):
            return None
        return credential.expires_at


def signing_unavailable() -> PlatformError:
    return PlatformError(503, "PEOPLE_SIGNING_UNAVAILABLE", "簽署資格暫時無法確認，請稍後重查。", retryable=True)


def instrument_key(row: dict) -> str:
    return f"{row['market'].upper()}:{row['instrument_code'].upper()}"


def _repository_for(runtime: PlatformRuntime) -> PeopleRepository:
    if isinstance(runtime.config, PeopleConfig):
        storage = runtime.config.people_storage
        if (not isinstance(storage, PeoplePostgresConfig) or not isinstance(storage.dsn, str)
                or not storage.dsn.strip() or "\x00" in storage.dsn):
            raise PlatformError(500, "PEOPLE_PERSISTENCE_INVALID", "人員儲存設定無效。")
        from .postgres_repository import PostgresPeopleRepository

        return PostgresPeopleRepository(storage.dsn)
    storage = environ.get("LONGHAO_SYNTHETIC_PEOPLE_DB")
    return SQLitePeopleRepository(Path(storage) if storage else None)


def build_people(runtime: PlatformRuntime) -> PeopleService | None:
    if not runtime.config.synthetic_providers or runtime.config.environment == "production":
        return None

    def evidence_exists(tenant, ref):
        world = existing_world(runtime)
        return world is not None and tenant == world.tenant_id and ref in world.assets

    return PeopleService(
        [StaffIdentity(persona.principal(), persona.label) for persona in PERSONAS if persona.actor_type == "human"],
        SyntheticResearchQueue(runtime), evidence_exists,
        repository=_repository_for(runtime),
    )


def register_shell_source(runtime: PlatformRuntime):
    # UX4-SHELL may land independently. Use its extension surface when present.
    if runtime.people is None or not hasattr(runtime, "register_work_item_source"):
        return
    from longhao_platform.work_items import WorkItem, WorkItemSource

    def project(body):
        for row in body["items"]:
            if row["state"] not in {"ready_to_sign", "signature_pending"}:
                continue
            if row["signing_block"] and "assign" not in row["allowed_actions"]:
                continue
            identifier = row["report_version_id"]
            supervisor = "assign" in row["allowed_actions"]
            yield WorkItem(
                tenant_id=row["tenant_id"], work_item_id=f"people-signing:{identifier}",
                workspace="人員與權限", work_type="研究簽署迴避與改派", title=row["title"],
                source="M07 簽署待辦", subject=identifier,
                reason="待核對人員資格與承辦" if supervisor else "符合本版簽署與迴避條件",
                assignee=row["assignee_id"] or "待安排",
                due_at=row["expires_at"], priority="normal",
                status="waiting_external" if row["state"] == "signature_pending" else "ready_for_decision",
                next_step="查看迴避與改派" if supervisor else "開啟本版簽署",
                open_path="/admin/access" if supervisor else f"/report-versions/{identifier}/sign",
            )

    runtime.register_work_item_source(WorkItemSource("people-signing", "/api/v1/people/work-items", project))


# longhao_platform.app imports PeopleAuthenticator, build_people and
# register_shell_source at module load, so keep these imports below them.
from longhao_platform.contracts import PlatformConfig
from longhao_platform.synthetic_identities import PERSONAS
from longhao_platform.synthetic_world import existing_world
from longhao_platform.types import PlatformError, Principal, Request
from modules.report_signature.domain import ActorContext, DomainError, ForbiddenError, NotFoundError
from modules.report_signature.ports import QualifiedCredential

from .policy import PURPOSE, ResearchWork, StaffIdentity
from .repository import SQLitePeopleRepository
from .service import PeopleRepository, PeopleService


@dataclass(frozen=True, slots=True)
class PeoplePostgresConfig:
    dsn: str = field(repr=False)


@dataclass(frozen=True, slots=True, kw_only=True)
class PeopleConfig(PlatformConfig):
    """Trusted host configuration. Storage does not enable synthetic providers."""

    synthetic_providers: bool = False
    people_storage: PeoplePostgresConfig = field(repr=False)

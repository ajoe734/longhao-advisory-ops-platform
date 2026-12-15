"""Synthetic staff identity, evidence and M07 read projections."""
from __future__ import annotations

from os import environ
from pathlib import Path
import re
from typing import TYPE_CHECKING
from uuid import UUID

from longhao_platform.synthetic_identities import PERSONAS
from longhao_platform.synthetic_world import existing_world
from longhao_platform.types import Request

from .policy import ResearchWork, StaffIdentity
from .repository import SQLitePeopleRepository
from .service import PeopleService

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
                historical = (report.current_version_id != version_id
                              or (tenant, version.source_candidate_id) in state.superseded_candidates)
                status = "superseded" if historical else version.status
                result.append(ResearchWork(
                    version_id, report.title, tuple(instrument_key(row) for row in report.instrument_refs),
                    status, version.valid_until,
                ))
            return result

        return binding.repository.read(read)


def instrument_key(row: dict) -> str:
    return f"{row['market'].upper()}:{row['instrument_code'].upper()}"


def build_people(runtime: PlatformRuntime) -> PeopleService | None:
    if not runtime.config.synthetic_providers or runtime.config.environment == "production":
        return None

    def evidence_exists(tenant, ref):
        world = existing_world(runtime)
        return world is not None and tenant == world.tenant_id and ref in world.assets

    storage = environ.get("LONGHAO_SYNTHETIC_PEOPLE_DB")
    return PeopleService(
        [StaffIdentity(persona.principal(), persona.label) for persona in PERSONAS if persona.actor_type == "human"],
        SyntheticResearchQueue(runtime), evidence_exists,
        repository=SQLitePeopleRepository(Path(storage) if storage else None),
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

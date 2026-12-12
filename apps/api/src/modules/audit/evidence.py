"""Read-only UC-20 adapter over the published M14 audit event reader."""
from __future__ import annotations

from datetime import datetime
from uuid import UUID

from longhao_platform.synthetic_identities import PERSONAS, SYNTHETIC_TENANT_ID
from longhao_platform.types import PlatformError, Principal, utc_now
from modules.finance_control.domain import ActorContext, DomainError

AUDITOR = frozenset({"internal_auditor"})
OWNER = frozenset({"control_remediation_owner"})
_UNITS = {"audit-finance-owner": "finance", "audit-service-owner": "customer_service"}
_SAFE_FIELDS = ("id", "aggregate_type", "aggregate_id", "occurred_at", "action", "outcome", "classification")
_SNAPSHOT_FIELDS = (*_SAFE_FIELDS, "actor_id", "correlation_id", "evidence_asset_ids", "before_sha256", "after_sha256")


def directory(actor: Principal, *, owners: bool) -> list[dict]:
    if actor.tenant_id != SYNTHETIC_TENANT_ID:
        return []
    candidates = OWNER if owners else AUDITOR
    return [
        {"id": str(persona.id), "label": persona.label, "responsible_unit": _UNITS.get(persona.key)}
        for persona in PERSONAS if candidates <= persona.roles and str(persona.id) != str(actor.actor_id)
        and ("platform_admin" not in persona.roles)
    ]


def wire_time(value: datetime | None = None) -> str:
    return (value or utc_now()).isoformat().replace("+00:00", "Z")


def _observable(row: dict, record: dict, actor: Principal) -> bool:
    # Preserve the M14 classification boundary even when the principal has
    # several roles. UC-20 approves identified internal evidence only.
    return (
        row["tenant_id"] == str(actor.tenant_id)
        and row["classification"] == "internal"
        and row["action"] != "restricted"
        and any(row["aggregate_type"] == scoped["aggregate_type"] and row["aggregate_id"] == scoped["aggregate_id"]
                for scoped in record["scopes"])
        and record["period_start"] <= row["occurred_at"][:10] < record["period_end"]
    )


class M14AuditEvidence:
    def __init__(self, world):
        self.service = world.service("M14", "service") if world else None

    def _page(self, actor: Principal, cursor: str | None, limit: int, as_of: datetime, correlation_id: str) -> dict:
        if self.service is None:
            raise PlatformError(503, "AUDIT_EVIDENCE_UNAVAILABLE", retryable=True)
        context = ActorContext(str(actor.tenant_id), str(actor.actor_id), actor.roles, purpose="internal_audit")
        try:
            return self.service.list_audit_events(
                context, cursor=cursor, limit=limit, as_of=as_of, correlation_id=correlation_id,
            ).data
        except DomainError as error:
            raise PlatformError(error.status, "AUDIT_EVIDENCE_UNAVAILABLE", retryable=error.retryable) from error

    def page(self, actor: Principal, plan: dict, cursor: str | None, limit: int, correlation_id: str) -> dict:
        # Freeze at plan approval to exclude any activity after the authorized scope snapshot.
        as_of = datetime.fromisoformat(plan["approval"]["at"])
        visible = []
        while len(visible) <= limit:
            batch = self._page(actor, cursor, 200, as_of, correlation_id)
            visible.extend(row for row in batch["items"] if _observable(row, plan, actor))
            cursor = batch["next_cursor"]
            if cursor is None:
                break
        # A continuation token references only a row the caller is allowed to see.
        return {
            "items": [{field: row[field] for field in _SAFE_FIELDS} for row in visible[:limit]],
            "next_cursor": visible[limit - 1]["id"] if len(visible) > limit else None,
        }

    def capture(self, actor: Principal, plan: dict, source_id: UUID, correlation_id: str) -> dict:
        # M14 orders canonical UUID strings and uses an exclusive cursor.
        cursor = str(UUID(int=source_id.int - 1)) if source_id.int else None
        as_of = datetime.fromisoformat(plan["approval"]["at"])
        rows = self._page(actor, cursor, 1, as_of, correlation_id)["items"]
        if not rows or UUID(rows[0]["id"]) != source_id or not _observable(rows[0], plan, actor):
            raise PlatformError(404, "AUDIT_SOURCE_NOT_IN_APPROVED_SCOPE")
        return {field: rows[0][field] for field in _SNAPSHOT_FIELDS}

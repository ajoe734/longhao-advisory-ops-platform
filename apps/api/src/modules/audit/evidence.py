"""Read-only UC-20 adapter over the published M14 audit event reader."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime
from itertools import islice
from typing import Iterator
from uuid import UUID

from longhao_platform.synthetic_identities import PERSONAS, SYNTHETIC_TENANT_ID
from longhao_platform.types import PlatformError, Principal, utc_now
from modules.finance_control.domain import ActorContext, DomainError

from .population import OUTCOMES, approved_scope, digest, population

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


def _invalid_page() -> PlatformError:
    return PlatformError(409, "AUDIT_POPULATION_INVALID_PAGE")


def _context(actor: Principal) -> ActorContext:
    return ActorContext(str(actor.tenant_id), str(actor.actor_id), actor.roles, purpose="internal_audit")


class M14AuditEvidence:
    def __init__(self, world):
        self.service = world.service("M14", "service") if world else None

    def _page(self, actor: Principal, cursor: str | None, limit: int, as_of: datetime, correlation_id: str) -> dict:
        if self.service is None:
            raise PlatformError(503, "AUDIT_EVIDENCE_UNAVAILABLE", retryable=True)
        try:
            return self.service.list_audit_events(
                _context(actor), cursor=cursor, limit=limit, as_of=as_of, correlation_id=correlation_id,
            ).data
        except DomainError as error:
            raise PlatformError(error.status, "AUDIT_EVIDENCE_UNAVAILABLE", retryable=error.retryable) from error
        except OSError as error:
            raise PlatformError(503, "AUDIT_EVIDENCE_UNAVAILABLE", retryable=True) from error

    def _rows(self, actor: Principal, plan: dict, cursor: str | None, correlation_id: str) -> Iterator[dict]:
        approved_scope(plan)
        as_of = datetime.fromisoformat(plan["approval"]["at"])
        while True:
            batch = self._page(actor, cursor, 200, as_of, correlation_id)
            try:
                rows = batch["items"]
                next_cursor = batch["next_cursor"]
                if not isinstance(rows, list) or len(rows) > 200 or datetime.fromisoformat(batch["as_of"]) != as_of:
                    raise _invalid_page()
                previous = cursor
                for row in rows:
                    # M14's UUID cursor is exclusive. Check progress before filtering
                    # so even a loop through entirely hidden rows terminates.
                    identifier = row["id"]
                    if str(UUID(identifier)) != identifier or (previous is not None and identifier <= previous):
                        raise _invalid_page()
                    previous = identifier
                if next_cursor is not None and (not rows or next_cursor != previous):
                    raise _invalid_page()
                for row in rows:
                    if _observable(row, plan, actor):
                        occurred = row["occurred_at"]
                        if (
                            not occurred.endswith("Z") or datetime.fromisoformat(occurred) > as_of
                            or row["outcome"] not in OUTCOMES or not row["action"]
                            or type(row["version"]) is not int or row["version"] < 1
                        ):
                            raise _invalid_page()
                        yield row
            except (AttributeError, KeyError, TypeError, ValueError) as error:
                raise _invalid_page() from error
            if next_cursor is None:
                return
            cursor = next_cursor

    def page(self, actor: Principal, plan: dict, cursor: str | None, limit: int, correlation_id: str) -> dict:
        visible = list(islice(self._rows(actor, plan, cursor, correlation_id), limit + 1))
        # A continuation token references only a row the caller is allowed to see.
        return {
            "items": [{field: row[field] for field in _SAFE_FIELDS} for row in visible[:limit]],
            "next_cursor": visible[limit - 1]["id"] if len(visible) > limit else None,
        }

    def capture(self, actor: Principal, plan: dict, source_id: UUID | None, correlation_id: str) -> tuple[dict | None, dict | None]:
        """Scan to the terminal page even if the requested original is on page one."""
        manifest = []
        covered = set()
        original = None
        for row in self._rows(actor, plan, None, correlation_id):
            try:
                snapshot = {field: row[field] for field in _SNAPSHOT_FIELDS}
            except KeyError as error:
                raise _invalid_page() from error
            manifest.append({
                "id": row["id"], "version": row["version"], "outcome": row["outcome"],
                "source_sha256": digest(snapshot),
            })
            covered.add((row["aggregate_type"], row["aggregate_id"]))
            if row["id"] == str(source_id):
                original = deepcopy(snapshot)
        if source_id is not None and original is None:
            raise PlatformError(404, "AUDIT_SOURCE_NOT_IN_APPROVED_SCOPE")

        # The v4 reader has no authoritative all-outcome declaration. Its originals
        # remain readable, but a page, total_estimate or local digest cannot attest them.
        declare = getattr(self.service, "audit_population_manifest", None)
        if declare is None:
            return original, None
        try:
            proof = declare(
                _context(actor), scope=deepcopy(approved_scope(plan)),
                as_of=datetime.fromisoformat(plan["approval"]["at"]), correlation_id=correlation_id,
            )
        except DomainError as error:
            raise PlatformError(error.status, "AUDIT_EVIDENCE_UNAVAILABLE", retryable=error.retryable) from error
        except OSError as error:
            raise PlatformError(503, "AUDIT_EVIDENCE_UNAVAILABLE", retryable=True) from error
        return original, population(plan, manifest, covered, proof)

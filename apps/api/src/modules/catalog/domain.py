from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from hashlib import sha256
import json
from typing import Any
from uuid import uuid4

from .revisions import performance_supported


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def wire_time(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def canonical_hash(value: Any) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return sha256(raw.encode("utf-8")).hexdigest()


def new_id() -> str:
    return str(uuid4())


CATALOG_STATES = frozenset({
    "pending_product", "pending_research", "pending_compliance", "approved",
    "changes_requested", "paused", "quarantined",
    # A metrics-only receipt of a listed model: kept as evidence, never queued for review.
    "snapshot_retained",
})
PUBLIC_CATALOG_STATES = frozenset({"approved"})


@dataclass
class CatalogReview:
    id: str
    actor_id: str
    role: str
    action: str
    reason_code: str
    evidence_ref: str
    decided_at: datetime
    note: str | None = None
    #: What this decision fixed beyond its reason: effective time, scope, treatment plan or receipt.
    details: dict[str, Any] | None = None

    def to_api(self) -> dict[str, Any]:
        body = {
            "id": self.id,
            "actor_id": self.actor_id,
            "role": self.role,
            "action": self.action,
            "reason_code": self.reason_code,
            "evidence_ref": self.evidence_ref,
            "decided_at": wire_time(self.decided_at),
            "note": self.note,
        }
        if self.details is not None:
            body["details"] = self.details
        return body


@dataclass
class PortfolioCatalogRecord:
    """One immutable Pantheon snapshot and its LongGood listing decision trail."""

    id: str
    tenant_id: str
    external_event_id: str
    external_portfolio_id: str
    snapshot_version: int
    source_occurred_at: datetime
    received_at: datetime
    snapshot: dict[str, Any]
    source_snapshot_sha256: str
    integrity_codes: tuple[str, ...]
    state: str
    version: int = 1
    created_at: datetime = field(default_factory=utc_now)
    updated_at: datetime = field(default_factory=utc_now)
    reviews: list[CatalogReview] = field(default_factory=list)
    #: 1 for the received text. Staff corrections of the same source snapshot count up from 2.
    description_revision: int = 1

    def _common(self) -> dict[str, Any]:
        portfolio = self.snapshot["portfolio"]
        pool = self.snapshot["pool"]
        legal_entity = self.snapshot["legal_entity"]
        risk = self.snapshot["risk_snapshot"]
        performance = self.snapshot["performance_snapshot"]
        return {
            "id": self.id,
            "tenant_id": self.tenant_id,
            "version": self.version,
            "created_at": wire_time(self.created_at),
            "updated_at": wire_time(self.updated_at),
            "portfolio_ref": portfolio["external_id"],
            "portfolio_name": portfolio["display_name"],
            "strategy_category": portfolio["strategy_category"],
            "market": portfolio["market"],
            "agent_ref": self.snapshot["agent"]["external_id"],
            "pool_ref": pool["external_id"],
            "pool_legal_entity_name": legal_entity["legal_name"],
            "snapshot_version": self.snapshot_version,
            "listing_state": self.state,
            "integrity_codes": list(self.integrity_codes),
            "source_occurred_at": wire_time(self.source_occurred_at),
            "risk_as_of": risk.get("as_of"),
            "risk_level": risk.get("risk_level"),
            "performance_period_start": performance.get("period_start"),
            "performance_period_end": performance.get("period_end"),
            "performance_as_of": performance.get("as_of"),
            "performance_return_bps": performance.get("return_bps"),
            "performance_verified": bool(performance.get("verified")),
            "description_version": self.snapshot["client_description"].get("version"),
            "risk_disclosure_version": self.snapshot["client_description"].get("risk_disclosure_version"),
        }

    def effective_at(self) -> datetime | None:
        approval = next((row for row in reversed(self.reviews) if row.action == "compliance_approved"), None)
        if approval is None:
            return None
        stated = (approval.details or {}).get("effective_at")
        return datetime.fromisoformat(stated.replace("Z", "+00:00")) if stated else approval.decided_at

    def to_staff_api(
        self, *, allowed_actions: list[str], published_listing_version: int | None, facts: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """``facts`` are optional contract fields. A fact nobody recorded is left out, not guessed."""
        body = self._common()
        body.update({
            "allowed_actions": allowed_actions,
            "published_listing_version": published_listing_version,
            "source_snapshot_sha256": self.source_snapshot_sha256,
            "client_description": self.snapshot["client_description"]["text"],
            "source_refs": {
                name: self.snapshot[name].get("source_ref")
                if f"missing_or_invalid_{name}_source" not in self.integrity_codes else None
                for name in ("legal_entity", "pool", "agent", "portfolio", "risk_snapshot", "performance_snapshot")
            },
            "reviews": [review.to_api() for review in self.reviews],
        })
        performance = self.snapshot["performance_snapshot"]
        effective_at = self.effective_at()
        recorded = {
            "performance_fee_basis": performance.get("fee_basis"),
            "performance_trade_evidence_ref": performance.get("trade_evidence_ref"),
            "display_rights": self.snapshot.get("display_rights"),
            "description_revision": self.description_revision if self.description_revision > 1 else None,
            "effective_at": wire_time(effective_at) if effective_at else None,
            **(facts or {}),
        }
        body.update({name: value for name, value in recorded.items() if value is not None})
        return body

    def to_public_api(self) -> dict[str, Any]:
        """Only fields explicitly approved for client catalogue delivery.

        Source references, internal review evidence, quarantine codes and raw
        performance provenance must never become an accidental customer API.
        """
        body = self._common()
        for key in ("tenant_id", "version", "created_at", "updated_at", "listing_state", "integrity_codes"):
            body.pop(key, None)
        body["listing_version"] = self.snapshot_version
        body["description_revision"] = self.description_revision
        body["effective_at"] = wire_time(self.effective_at() or self.updated_at)
        body["client_description"] = self.snapshot["client_description"]["text"]
        if not performance_supported(self.snapshot):
            # Without a fee basis and trade evidence the figure must not read as a real result.
            body["performance_verified"] = False
            body["performance_return_bps"] = None
        return body


@dataclass
class CatalogAuditEvent:
    id: str
    tenant_id: str
    actor_id: str
    action: str
    aggregate_id: str | None
    result: str
    reason_code: str | None
    recorded_at: datetime


@dataclass
class CatalogOutboxEvent:
    event_id: str
    tenant_id: str
    event_type: str
    aggregate_id: str
    aggregate_version: int
    sequence_no: int
    payload: dict[str, Any]
    idempotency_key: str
    correlation_id: str
    occurred_at: datetime
    emitted_at: datetime
    status: str = "pending"

    def envelope(self) -> dict[str, Any]:
        payload_sha256 = canonical_hash(self.payload)
        return {
            "event_id": self.event_id,
            "event_type": self.event_type,
            "schema_version": "1.0.0",
            "tenant_id": self.tenant_id,
            "producer": "M05",
            "aggregate_type": "portfolio_catalog",
            "aggregate_id": self.aggregate_id,
            "aggregate_version": self.aggregate_version,
            "sequence_no": self.sequence_no,
            "occurred_at": wire_time(self.occurred_at),
            "emitted_at": wire_time(self.emitted_at),
            "correlation_id": self.correlation_id,
            "causation_id": None,
            "idempotency_key": self.idempotency_key,
            "classification": "research_confidential",
            "payload_sha256": payload_sha256,
            "payload": self.payload,
        }


@dataclass
class CatalogIdempotencyReceipt:
    payload_sha256: str
    response: dict[str, Any]
    status: int
    etag: str | None

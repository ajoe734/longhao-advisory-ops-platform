from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from hashlib import sha256
import json
from typing import Any
from uuid import uuid4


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

    def to_api(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "actor_id": self.actor_id,
            "role": self.role,
            "action": self.action,
            "reason_code": self.reason_code,
            "evidence_ref": self.evidence_ref,
            "decided_at": wire_time(self.decided_at),
            "note": self.note,
        }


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

    def to_staff_api(self, *, allowed_actions: list[str], published_listing_version: int | None) -> dict[str, Any]:
        body = self._common()
        body.update({
            "allowed_actions": allowed_actions,
            "published_listing_version": published_listing_version,
            "source_snapshot_sha256": self.source_snapshot_sha256,
            "source_refs": {
                "legal_entity": self.snapshot["legal_entity"].get("source_ref"),
                "pool": self.snapshot["pool"].get("source_ref"),
                "agent": self.snapshot["agent"].get("source_ref"),
                "portfolio": self.snapshot["portfolio"].get("source_ref"),
                "risk_snapshot": self.snapshot["risk_snapshot"].get("source_ref"),
                "performance_snapshot": self.snapshot["performance_snapshot"].get("source_ref"),
            },
            "reviews": [review.to_api() for review in self.reviews],
        })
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
        body["client_description"] = self.snapshot["client_description"]["text"]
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

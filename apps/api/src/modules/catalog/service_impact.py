"""Read-only S02.2 projections. The provider owns link evidence and its validity window."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, Protocol
from uuid import UUID

from modules.pantheon_intake.domain import ActorContext

from .domain import canonical_hash, wire_time


@dataclass(frozen=True)
class ServiceImpactRequest:
    context: ActorContext
    record_id: str
    portfolio_ref: str
    version: int
    snapshot_version: int
    source_snapshot_sha256: str
    published_listing_version: int | None


@dataclass(frozen=True)
class ServiceLink:
    tenant_id: str
    portfolio_ref: str
    kind: Literal[
        "active_service", "pending_signature", "pending_delivery", "contract_terminated", "member_unsubscribed",
    ]
    reference: UUID
    version: int


@dataclass(frozen=True)
class ServiceLinkSnapshot:
    request: ServiceImpactRequest
    source_version: int
    observed_at: datetime
    valid_until: datetime
    complete: bool
    links: tuple[ServiceLink, ...]


class ServiceLinkPort(Protocol):
    def read(self, request: ServiceImpactRequest) -> ServiceLinkSnapshot | None:
        """Reauthorize tenant, actor, roles, scopes, purpose and model on every read.

        Raise ForbiddenError on denial. Return None for missing evidence. Complete
        covers every kind within this scope, including an authoritative empty set.
        """
        ...


_ENDED = frozenset({"contract_terminated", "member_unsubscribed"})
_KINDS = _ENDED | {"active_service", "pending_signature", "pending_delivery"}


def _valid_version(value: int) -> bool:
    # Python considers True and 1 equal, including inside a dataclass.
    return type(value) is int and value > 0


def _invalid_reason(
    request: ServiceImpactRequest, snapshot: ServiceLinkSnapshot, now: datetime,
) -> str | None:
    if not isinstance(snapshot, ServiceLinkSnapshot) or not isinstance(snapshot.request, ServiceImpactRequest):
        return "unverified"
    binding = snapshot.request
    if (
        binding != request
        or not _valid_version(binding.version)
        or not _valid_version(binding.snapshot_version)
        or (binding.published_listing_version is not None and not _valid_version(binding.published_listing_version))
        or not _valid_version(snapshot.source_version)
    ):
        return "unverified"
    if snapshot.complete is not True:
        return "incomplete"
    if any(not isinstance(t, datetime) or t.utcoffset() is None for t in (snapshot.observed_at, snapshot.valid_until, now)):
        return "unverified"
    if snapshot.observed_at > now:
        return "unverified"
    if now >= snapshot.valid_until:
        return "expired"

    # A mixed, partial or duplicate result cannot prove even a scoped count.
    if not isinstance(snapshot.links, tuple):
        return "unverified"
    seen: set[tuple[str, UUID]] = set()
    for link in snapshot.links:
        if (
            not isinstance(link, ServiceLink)
            or link.tenant_id != request.context.tenant_id
            or link.portfolio_ref != request.portfolio_ref
            or link.kind not in _KINDS
            or not isinstance(link.reference, UUID)
            or not link.reference.int
            or not _valid_version(link.version)
            or (link.kind, link.reference) in seen
        ):
            return "unverified"
        seen.add((link.kind, link.reference))
    # One service cannot be running and ended at the same time, nor ended for two reasons.
    states = [link.reference for link in snapshot.links if link.kind == "active_service" or link.kind in _ENDED]
    return None if len(set(states)) == len(states) else "unverified"


def project_service_impact(
    request: ServiceImpactRequest, snapshot: ServiceLinkSnapshot | None, now: datetime,
) -> dict[str, Any]:
    actor = request.context
    reason = "unavailable" if snapshot is None else _invalid_reason(request, snapshot, now)
    decisions = ["change_classification", "new_subscription_handling"]
    data: dict[str, Any] = {
        "tenant_id": actor.tenant_id, "record_id": request.record_id, "portfolio_ref": request.portfolio_ref,
        "version": request.version, "snapshot_version": request.snapshot_version,
        "source_snapshot_sha256": request.source_snapshot_sha256,
        "published_listing_version": request.published_listing_version,
        "pending_decisions": decisions,
    }
    if snapshot is None or reason:
        return {
            **data, "status": "unknown", "reason": reason, "association_snapshot": None,
            "active_services": None, "pending_applications": None, "pending_deliveries": None,
            "non_resumable_services": None, "preview_sha256": None,
        }

    services, applications, deliveries, ended = [], [], [], []
    groups = {"active_service": services, "pending_signature": applications, "pending_delivery": deliveries}
    for link in sorted(snapshot.links, key=lambda row: row.reference):
        item = {"id": str(link.reference), "version": link.version}
        if link.kind in _ENDED:
            ended.append({**item, "reason": link.kind})
        else:
            groups[link.kind].append(item)
    if services:
        decisions.append("existing_service_handling")
    if applications:
        decisions.append("pending_application_handling")
    if deliveries:
        decisions.append("pending_delivery_handling")
    data.update({
        "status": "known", "reason": None,
        "association_snapshot": {
            "source_version": snapshot.source_version, "observed_at": wire_time(snapshot.observed_at),
            "valid_until": wire_time(snapshot.valid_until), "complete": True,
        },
        "active_services": {"items": services, "count": len(services)},
        "pending_applications": {"items": applications, "count": len(applications)},
        "pending_deliveries": {"items": deliveries, "count": len(deliveries)},
        # Ended contracts stay visible so that a resume cannot bring them back.
        "non_resumable_services": {"items": ended, "count": len(ended)},
    })
    # A comparison key only. It never substitutes for a fresh authorized read.
    data["preview_sha256"] = canonical_hash({
        "preview": data, "actor_id": actor.actor_id, "roles": sorted(actor.roles),
        "scopes": sorted(actor.scopes), "purpose": actor.purpose,
    })
    return data

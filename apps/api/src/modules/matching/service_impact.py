"""Read-only S03.2 projection. The provider owns contract evidence and its validity window."""
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, Protocol
from uuid import UUID

from modules.kyc_suitability.domain import ActorContext, wire_time

from .rules import Decision

_IN_FORCE = ("pending_company_acceptance", "accepted", "effective", "suspended")
_ENDED = ("expired", "terminated")
# These exclusions describe the listing or offer on sale now, not a contract already signed.
_CURRENT_SALE_TERMS = frozenset({"listing_unavailable", "qualification_required"})
_OWN_TERMS = _CURRENT_SALE_TERMS | {"service_not_denied"}


@dataclass(frozen=True)
class ContractImpactRequest:
    context: ActorContext
    customer_id: str
    previous_version: int
    current_version: int


@dataclass(frozen=True)
class ContractLink:
    tenant_id: str
    customer_id: str
    reference: UUID
    version: int
    status: Literal["pending_company_acceptance", "accepted", "effective", "suspended", "expired", "terminated"]
    portfolio_refs: tuple[str, ...]
    # Set when the contract covers services that use no model. Models are then empty.
    service_codes: tuple[str, ...] = ()


@dataclass(frozen=True)
class UpgradeLink:
    """An open upgrade application. The contract it would follow keeps its own link."""

    tenant_id: str
    customer_id: str
    reference: UUID
    version: int
    preceding_contract_id: UUID
    portfolio_refs: tuple[str, ...]


@dataclass(frozen=True)
class ContractLinkSnapshot:
    request: ContractImpactRequest
    source_version: int
    observed_at: datetime
    valid_until: datetime
    complete: bool
    contracts: tuple[ContractLink, ...]
    upgrades: tuple[UpgradeLink, ...]


class ContractLinkPort(Protocol):
    def read(self, request: ContractImpactRequest) -> ContractLinkSnapshot | None:
        """Reauthorize tenant, actor, roles, scopes, purpose and customer on every read.

        Raise ForbiddenError on denial. Return None for missing evidence. Complete covers
        every contract of this customer, ended ones included, and every open upgrade,
        including an authoritative empty set. A contract whose models are not known
        makes the snapshot incomplete.
        """
        ...


def valid_version(value: object) -> bool:
    # Python considers True and 1 equal, including inside a dataclass.
    return type(value) is int and value > 0


def _references(values) -> bool:
    return (isinstance(values, tuple) and all(isinstance(ref, str) and ref for ref in values)
            and len(set(values)) == len(values))


def _valid_link(link, kind, request, seen) -> bool:
    return (
        isinstance(link, kind)
        and link.tenant_id == request.context.tenant_id
        and link.customer_id == request.customer_id
        and isinstance(link.reference, UUID) and bool(link.reference.int) and link.reference not in seen
        and valid_version(link.version)
        and _references(link.portfolio_refs) and _references(getattr(link, "service_codes", ()))
        and bool(link.portfolio_refs or getattr(link, "service_codes", ()))
    )


def _invalid_reason(request: ContractImpactRequest, snapshot: ContractLinkSnapshot, now: datetime) -> str | None:
    if not isinstance(snapshot, ContractLinkSnapshot) or not isinstance(snapshot.request, ContractImpactRequest):
        return "unverified"
    binding = snapshot.request
    if (
        binding != request
        or not valid_version(binding.previous_version)
        or not valid_version(binding.current_version)
        or not valid_version(snapshot.source_version)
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

    # A mixed, partial or duplicate result cannot prove which contracts are unaffected.
    if not isinstance(snapshot.contracts, tuple) or not isinstance(snapshot.upgrades, tuple):
        return "unverified"
    contracts: set[UUID] = set()
    for link in snapshot.contracts:
        if not _valid_link(link, ContractLink, request, contracts) or link.status not in _IN_FORCE + _ENDED:
            return "unverified"
        contracts.add(link.reference)
    upgrades: set[UUID] = set()
    for link in snapshot.upgrades:
        if not _valid_link(link, UpgradeLink, request, upgrades) or link.preceding_contract_id not in contracts:
            return "unverified"
        upgrades.add(link.reference)
    return None


def _conclusion(decision: Decision, ref: str) -> dict[str, str]:
    """Missing evidence is undetermined. Only a decided exclusion counts as not supported."""
    row = next((row for row in decision.candidates if row.listing.portfolio_ref == ref), None)
    if row is not None:
        conclusion = {"eligible": "supported", "excluded": "not_supported"}.get(row.state, "undetermined")
        return {"conclusion": conclusion, "reason": row.reason}
    if decision.reason == "suitability_denied":
        return {"conclusion": "not_supported", "reason": decision.reason}
    if decision.state == "needs_review" and not decision.candidates:
        return {"conclusion": "undetermined", "reason": decision.reason}
    return {"conclusion": "undetermined", "reason": "portfolio_not_evaluated"}


def _contract_conclusion(decision: Decision, ref: str, services: tuple[str, ...]) -> dict[str, str]:
    result = _conclusion(decision, ref)
    if result["reason"] == "suitability_denied" and not decision.denies(services):
        # Another service was denied. That says nothing about what this contract already covers.
        return {"conclusion": "undetermined", "reason": "service_not_denied"}
    if result["reason"] in _CURRENT_SALE_TERMS:
        return {**result, "conclusion": "undetermined"}
    return result


def _portfolios(link: ContractLink | UpgradeLink, previous: Decision, current: Decision) -> list[dict[str, Any]]:
    upgrade = isinstance(link, UpgradeLink)

    def conclude(decision, ref):
        return _conclusion(decision, ref) if upgrade else _contract_conclusion(decision, ref, link.service_codes)

    rows = []
    for ref in sorted(link.portfolio_refs):
        after = conclude(current, ref)
        if after["conclusion"] == "supported":
            follow_up = None
        elif after["conclusion"] == "not_supported":
            follow_up = "upgrade_not_supported" if upgrade else "contract_adjustment_review"
        else:
            follow_up = "own_terms_review" if after["reason"] in _OWN_TERMS else "awaiting_data"
        rows.append({
            "portfolio_ref": ref, "previous": conclude(previous, ref), "current": after,
            "affected": follow_up is not None, "follow_up": follow_up,
        })
    return rows


def compare_portfolios(previous: Decision, current: Decision) -> list[dict[str, Any]]:
    """Old and new conclusions for every model either evaluation covered."""
    sides = [{row.listing.portfolio_ref: row.listing for row in decision.candidates} for decision in (previous, current)]

    def side(decision, listing, ref):
        return {
            **_conclusion(decision, ref),
            "listing_version": listing.listing_version if listing else None,
            "risk_level": listing.risk_level if listing else None,
        }

    rows = []
    for ref in sorted(sides[0].keys() | sides[1].keys()):
        before, after = side(previous, sides[0].get(ref), ref), side(current, sides[1].get(ref), ref)
        rows.append({"portfolio_ref": ref, "previous": before, "current": after, "changed": before != after})
    return rows


def contract_in_force(request: ContractImpactRequest, snapshot, reference: str, now: datetime) -> bool | None:
    """Whether this customer's contract is still in force. None when the evidence cannot prove it."""
    if snapshot is None or _invalid_reason(request, snapshot, now):
        return None
    link = next((row for row in snapshot.contracts if str(row.reference) == reference), None)
    return link is not None and link.status in _IN_FORCE


def project_contract_impact(
    request: ContractImpactRequest, previous: Decision, current: Decision,
    snapshot: ContractLinkSnapshot | None, now: datetime,
) -> dict[str, Any]:
    reason = "unavailable" if snapshot is None else _invalid_reason(request, snapshot, now)
    if snapshot is None or reason:
        return {
            "status": "unknown", "reason": reason, "association_snapshot": None, "affected_contracts": None,
            "unaffected_contracts": None, "other_contracts": None, "ended_contracts": None, "upgrade_requests": None,
        }

    affected, unaffected, other, ended, upgrades = [], [], [], [], []
    for link in sorted(snapshot.contracts, key=lambda row: row.reference):
        item: dict[str, Any] = {"id": str(link.reference), "version": link.version, "status": link.status}
        if link.status in _ENDED:
            ended.append({**item, "portfolio_refs": sorted(link.portfolio_refs)})
            continue
        if not link.portfolio_refs:
            # No model to compare. The evaluation says nothing about this contract.
            other.append({**item, "service_codes": sorted(link.service_codes), "follow_up": "own_terms_review"})
            continue
        item["portfolios"] = _portfolios(link, previous, current)
        (affected if any(row["affected"] for row in item["portfolios"]) else unaffected).append(item)
    for link in sorted(snapshot.upgrades, key=lambda row: row.reference):
        upgrades.append({
            "id": str(link.reference), "version": link.version,
            "preceding_contract_id": str(link.preceding_contract_id),
            "portfolios": _portfolios(link, previous, current),
        })
    lists = {
        "affected_contracts": affected, "unaffected_contracts": unaffected,
        "other_contracts": other, "ended_contracts": ended, "upgrade_requests": upgrades,
    }
    return {
        "status": "known", "reason": None,
        "association_snapshot": {
            "source_version": snapshot.source_version, "observed_at": wire_time(snapshot.observed_at),
            "valid_until": wire_time(snapshot.valid_until), "complete": True,
        },
        **{name: {"items": rows, "count": len(rows)} for name, rows in lists.items()},
    }

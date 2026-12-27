"""Read-only UC-14 costing. Only M13 work and a single finance revision are inputs."""
from __future__ import annotations

from dataclasses import asdict, replace
from datetime import datetime, timezone
from decimal import Decimal
import re
from typing import Callable, Iterable, TypeVar

from .domain import ConflictError, DependencyUnavailableError, NotFoundError, ServiceCase, canonical_hash, wire_time
from .fulfillment import FulfillmentRecord
from .ports import ActivityCost, FinanceCostPort, FinanceCosts, LaborRate
from .repository import StoreState


T = TypeVar("T")
METHOD = "weighted_largest_remainder_v1"


def _conflict() -> ConflictError:
    return ConflictError("inconsistent service cost evidence", code="cost_source_conflict")


def _positive(value: int) -> bool:
    return type(value) is int and value > 0


def _unique(rows: Iterable[T], key: Callable[[T], str]) -> tuple[T, ...]:
    """Identical replay is harmless. Never choose among competing versions."""
    seen = {}
    for row in rows:
        ref = key(row)
        if not isinstance(ref, str) or not ref.strip() or ref != ref.strip() or seen.setdefault(ref, row) != row:
            raise _conflict()
    return tuple(seen[ref] for ref in sorted(seen))


def _units(amount: Decimal) -> int:
    # Money has six fractional digits. Keep sums and remainders exact even
    # under an ambient Decimal context with low precision.
    if (not isinstance(amount, Decimal) or not amount.is_finite() or not 0 <= amount < 10**14
            or amount.as_tuple().exponent < -6):
        raise _conflict()
    numerator, denominator = amount.as_integer_ratio()
    return numerator * 10**6 // denominator


def _money(units: int | None) -> str | None:
    if units is None:
        return None
    if units >= 10**20:
        raise _conflict()
    whole, fraction = divmod(units, 10**6)
    return f"{whole}.{fraction:06d}".rstrip("0").rstrip(".")


def _canonical_amount(value: Decimal | None) -> Decimal | None:
    return None if value is None else Decimal(_money(_units(value)))


def _amount(value: Decimal | None) -> str | None:
    return None if value is None else _money(_units(value))


def _split(units: int, weights: dict[str, int]) -> dict[str, int]:
    denominator = sum(weights.values())
    parts = {key: divmod(units * value, denominator) for key, value in weights.items()}
    shares = {key: quotient for key, (quotient, _) in parts.items()}
    order = sorted(parts, key=lambda key: (-parts[key][1], key))
    for key in order[:units - sum(shares.values())]:
        shares[key] += 1
    return shares


def _read(port: FinanceCostPort | None, tenant: str, work: tuple[FulfillmentRecord, ...]) -> FinanceCosts | None:
    if not work:
        return None
    if port is None:
        raise DependencyUnavailableError("finance cost evidence unavailable")
    targets = tuple(row.cost_ref() for row in work)
    try:
        facts = port.lookup(tenant, targets)
    except OSError as error:
        raise DependencyUnavailableError("finance cost evidence unavailable") from error
    if facts is None:
        return None
    if (facts.tenant_id != tenant or facts.targets != targets or not _positive(facts.version)
            or not isinstance(facts.currency, str) or not re.fullmatch("[A-Z]{3}", facts.currency)):
        raise _conflict()
    rates = []
    for rate in facts.rates:
        if (not _positive(rate.version) or not isinstance(rate.valid_from, datetime)
                or not isinstance(rate.valid_until, datetime) or rate.valid_from.utcoffset() is None
                or rate.valid_until.utcoffset() is None or rate.valid_from >= rate.valid_until):
            raise _conflict()
        rates.append(replace(rate, per_minute=_canonical_amount(rate.per_minute),
                             valid_from=rate.valid_from.astimezone(timezone.utc),
                             valid_until=rate.valid_until.astimezone(timezone.utc)))
    pools = []
    for pool in facts.activities:
        if not _positive(pool.version) or type(pool.share_labor) is not bool:
            raise _conflict()
        for entry in pool.weights:
            if not _positive(entry.version) or type(entry.weight) is not int or entry.weight < 0:
                raise _conflict()
        pools.append(replace(pool, amount=_canonical_amount(pool.amount), budget=_canonical_amount(pool.budget),
                             estimate=_canonical_amount(pool.estimate),
                             weights=_unique(pool.weights, lambda entry: entry.fulfillment_id)))
    activities = _unique(pools, lambda pool: pool.activity_id)
    _unique(activities, lambda pool: pool.source_id)
    return replace(facts, rates=_unique(rates, lambda rate: rate.source_id), activities=activities)


def _rate(row: FulfillmentRecord, rates: tuple[LaborRate, ...]) -> LaborRate | None:
    applicable = [
        rate for rate in rates if rate.actor_id == row.actor_id and rate.approved is True
        and rate.valid_from <= row.occurred_at < rate.valid_until
    ]
    if len(applicable) > 1:
        raise _conflict()
    return applicable[0] if applicable else None


def _basis(pool: ActivityCost, tenant: str, lookup: Callable[[str], FulfillmentRecord | None]) -> dict[str, int]:
    weights = {}
    labor_sources = set()
    for entry in pool.weights:
        other = lookup(entry.fulfillment_id)
        if (other is None or other.tenant_id != tenant or other.id != entry.fulfillment_id
                or other.version != entry.version):
            raise _conflict()
        weights[other.id] = entry.weight
        labor_sources.add((other.actor_id, other.occurred_at, other.minutes_spent))
    if pool.share_labor and len(labor_sources) > 1:
        raise _conflict()
    return weights


def _calculate(case: ServiceCase, work: tuple[FulfillmentRecord, ...], facts: FinanceCosts | None,
               lookup: Callable[[str], FulfillmentRecord | None]) -> dict:
    gaps = set()
    if not work:
        gaps.add("no_fulfillment")
    elif facts is None or facts.complete is not True:
        gaps.add("incomplete_finance_evidence")

    labor = {}
    time_sources = {}
    items = {}
    for row in work:
        time_sources.setdefault((row.actor_id, row.contract_service_id, row.occurred_at), []).append(row.id)
        rate = _rate(row, facts.rates) if facts else None
        detail = None
        if rate is None or rate.per_minute is None:
            gaps.add("missing_approved_rate")
            labor[row.id] = None
        else:
            price = _units(rate.per_minute)
            labor[row.id] = price * row.minutes_spent
            detail = {
                "source_id": rate.source_id, "version": rate.version, "per_minute": _money(price),
                "valid_from": wire_time(rate.valid_from), "valid_until": wire_time(rate.valid_until),
            }
        items[row.id] = {
            "fulfillment_id": row.id, "version": row.version, "contract_id": row.contract_id,
            "contract_service_id": row.contract_service_id, "entitlement_id": row.entitlement_id,
            "performed_by": row.actor_id, "occurred_at": wire_time(row.occurred_at),
            "recorded_at": wire_time(row.recorded_at), "minutes_spent": row.minutes_spent,
            "rate": detail, "allocations": [],
        }

    shared_labor = set()
    expenses = 0
    planned = {"budget": 0, "estimate": 0}  # None as soon as one activity has no such figure.
    expected_labor = dict(labor)
    for pool in facts.activities if facts else ():
        weights = _basis(pool, case.tenant_id, lookup)
        selected = items.keys() & weights.keys()
        if weights and not selected:
            raise _conflict()
        denominator = sum(weights.values())
        if not denominator:
            gaps.add("zero_denominator")
        divisible = denominator > 0 and isinstance(pool.policy_version, str) and bool(pool.policy_version.strip())
        allocatable = divisible and pool.approved is True
        if not allocatable or pool.amount is None:
            gaps.add("incomplete_allocation")
        amount = _units(pool.amount) if pool.amount is not None and pool.approved is True else None
        shares = _split(amount, weights) if allocatable and amount is not None else {}
        if pool.share_labor:
            if shared_labor & selected:
                raise _conflict()
            shared_labor.update(selected)
            # Every beneficiary references the same performer, time and duration.
            full = labor[next(iter(selected))] if selected else None
            split = _split(full, weights) if allocatable and full is not None else {}
            expected = _split(full, weights) if divisible and full is not None else {}
            for key in selected:
                labor[key] = split.get(key)
                expected_labor[key] = expected.get(key)
        for name, figure in (("budget", pool.budget), ("estimate", pool.estimate)):
            if figure is None or not divisible:
                planned[name] = None
            elif planned[name] is not None:
                part = _split(_units(figure), weights)
                planned[name] += sum(part[key] for key in selected)
        for key in selected:
            expenses += shares.get(key, 0)
            items[key]["allocations"].append({
                "activity_id": pool.activity_id, "source_id": pool.source_id, "version": pool.version,
                "policy_version": pool.policy_version, "share_labor": pool.share_labor,
                "amount": _money(amount), "budget": _amount(pool.budget), "estimate": _amount(pool.estimate), "weight": weights[key], "denominator": denominator,
                "share": _money(shares.get(key)), "basis_sha256": canonical_hash(weights),
            })

    # A second command key can create a distinct record for the same work.
    # Keep both originals visible for correction without fabricating a sum.
    for sources in time_sources.values():
        if len(sources) > 1:
            gaps.add("ambiguous_work_time")
            for key in sources:
                labor[key] = expected_labor[key] = None
    for key, item in items.items():
        item["labor"] = _money(labor[key])
    # Only the unsettled expense may be estimated. Missing work, rates or a doubtful hour stay unknown.
    if not facts or not facts.activities:
        planned = {"budget": None, "estimate": None}
    if planned["estimate"] is not None and None not in expected_labor.values():
        planned["estimate"] += sum(expected_labor.values())
    else:
        planned["estimate"] = None
    status = "actual"
    if gaps:
        unsettled = gaps <= {"incomplete_finance_evidence", "incomplete_allocation"}
        status = "estimated" if unsettled and planned["estimate"] is not None else "unknown"
    return {
        "case_id": case.id, "customer_id": case.customer_id, "method": METHOD,
        "finance_version": facts.version if facts else None, "currency": facts.currency if facts else None,
        "status": status, "gaps": sorted(gaps),
        "budget": _money(planned["budget"]), "estimate": _money(planned["estimate"]),
        "items": list(items.values()), "total": None if gaps else _money(sum(labor.values()) + expenses),
    }


class CostEvidence:
    """Read and validate cost evidence within one M13 repository transaction."""

    def __init__(self, state: StoreState) -> None:
        self._state = state

    def _remember(self, case: ServiceCase, revision: str, facts: FinanceCosts, items: list[dict]) -> None:
        tenant = case.tenant_id
        if facts.version < self._state.cost_finance_versions.get(tenant, 0):
            raise _conflict()
        # A revision can cover many cases. Pin both the response for a given
        # work set and the common source across otherwise independent lookups.
        pending = {}

        def check(kind: str, source: str, version: int, content: dict | None) -> None:
            key = (tenant, kind, source)
            digest = canonical_hash([facts.currency, content])
            previous = self._state.cost_source_heads.get(key)
            if previous:
                last_snapshot, last_version, last_digest = previous
                if (version < last_version or (version == last_version and digest != last_digest)
                        or (facts.version == last_snapshot and version != last_version)):
                    raise _conflict()
            pending[key] = (facts.version, version, digest)

        requested = {ref.fulfillment_id for ref in facts.targets}
        check("snapshot", canonical_hash([case.id, sorted(requested)]), facts.version, asdict(facts))
        for item in items:
            at = canonical_hash([item["performed_by"], item["occurred_at"]])
            check("performer_rate", at, facts.version, item["rate"])
        for rate in facts.rates:
            check("rate", rate.source_id, rate.version, asdict(rate))
        memberships = {key: set() for key in requested}
        for pool in facts.activities:
            check("activity", pool.activity_id, pool.version, asdict(pool))
            check("expense", pool.source_id, pool.version, asdict(pool))
            for entry in pool.weights:
                memberships.setdefault(entry.fulfillment_id, set()).add(pool.activity_id)

        # Other beneficiaries expose only the activities shared with this case.
        # A complete read for their own case must include every such activity,
        # regardless of which case was read first.
        changes = {}
        for key, activities in memberships.items():
            complete = key in requested and facts.complete is True
            prior = self._state.cost_memberships.get((tenant, key))
            if prior and prior[0] == facts.version:
                _, known, was_complete = prior
                if (complete and known - activities) or (was_complete and activities - known):
                    raise _conflict()
                activities.update(known)
                complete = complete or was_complete
            changes[tenant, key] = (facts.version, activities, complete)

        self._state.cost_source_heads.update(pending)
        self._state.cost_memberships.update(changes)
        self._state.cost_finance_versions[tenant] = facts.version
        self._state.cost_snapshots[tenant, case.id, revision] = facts

    def query(self, case: ServiceCase, rows: list[FulfillmentRecord], port: FinanceCostPort | None,
              revision: str | None) -> dict:
        work = _unique(rows, lambda row: row.id)
        if revision is None:
            # A corrected entry is replaced, not added. Earlier revisions still read the original.
            corrected = {row.corrects_id for row in work}
            work = tuple(row for row in work if row.id not in corrected)
        if revision is not None:
            if not isinstance(revision, str) or not re.fullmatch("[0-9a-f]{64}", revision):
                raise NotFoundError("cost revision was not found")
            facts = self._state.cost_snapshots.get((case.tenant_id, case.id, revision))
            if facts is None:
                raise NotFoundError("cost revision was not found")
            wanted = {ref.fulfillment_id for ref in facts.targets}
            work = tuple(row for row in work if row.id in wanted)
            if tuple(row.cost_ref() for row in work) != facts.targets:
                raise _conflict()
        for row in work:
            # Administrative work can be recorded before staff link the contract, and the entry never changes.
            # Naming another contract, or using a contract service without one, is still a conflict.
            unlinked = row.contract_id is None and row.contract_service_id is None
            if (row.tenant_id != case.tenant_id or row.case_id != case.id
                    or not unlinked and (row.contract_id is None or row.contract_id != case.contract_id)
                    or not case.customer_id or (row.contract_service_id is None) != (row.entitlement_id is None)
                    or (row.contract_service_id and case.contract_service_id and row.contract_service_id != case.contract_service_id)
                    or not _positive(row.version) or not _positive(row.minutes_spent) or row.minutes_spent > 1440):
                raise _conflict()
        if revision is None:
            facts = _read(port, case.tenant_id, work)
        result = _calculate(case, work, facts, lambda key: self._state.fulfillments.get((case.tenant_id, key)))
        if facts is None:
            return {**result, "revision": None}
        digest = canonical_hash([asdict(facts), result])
        if revision is not None and revision != digest:
            raise _conflict()
        if revision is None:
            self._remember(case, digest, facts, result["items"])
        return {**result, "revision": digest}

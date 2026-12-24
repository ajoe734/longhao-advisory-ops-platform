"""Read-only adapters for the actual module stores bound in SyntheticWorld."""
from __future__ import annotations

import hashlib
import math
import threading
from collections import OrderedDict, defaultdict
from dataclasses import replace
from datetime import datetime
from decimal import Decimal
from typing import Any, Callable
from uuid import UUID

from longhao_platform.types import Principal

from .cost_statement_port import CostStatementPort, SyntheticWorldCostStatementPort, matches
from .domain import (
    CHAINS, DELIVERY, FINANCE, TAIPEI, ZERO, CostStatement, Dataset, EconomyInput, Evidence,
    LedgerRow, Period, Sample, local_date_time,
)

from .portfolio import decisions, matching

SERVICE_CHAIN = {
    "model_signal_subscription": "online_model",
    "STANDARD_ADVISORY": "standard_advisory",
    "GUIDED_ADVISORY": "guided_member",
    "dedicated_member_portfolio": "guided_member",
}


def invoice_chain(line):
    # CRM's demo online offer and the standard UC04 plan share a service
    # code. Require the fixed quote to disambiguate those two synthetic terms.
    if line.service_code == "RESEARCH_ACCESS":
        from modules.crm.synthetic_sources import OFFERS
        from modules.subscriptions.service import PLANS

        total = line.untaxed_amount + line.tax_amount
        return {Decimal(OFFERS["online"].amount): "online_model",
                Decimal(PLANS["standard_member"].amount): "standard_advisory"}.get(total)
    return SERVICE_CHAIN.get(line.service_code)


MISSING = {
    "same_source_upgrade_rate": "沒有可核對的來源規則與成熟升級指派。",
    "rule_conversion_rate": "沒有可核對的規則版本與成熟有效候選。",
    "service_cost_per_customer": "尚缺完整成本清冊及可核對的同期有效服務戶。",
}

POLICY_GAP = "正式成本來源尚未取得核定分攤政策，成本與淨貢獻均維持未知。"

# Sentinel distinguishing "snapshot never read" from "read and resolved to
# no statement" -- a cached `None` is a legitimate, reusable result.
_UNSET = object()

# Fixed size, independent of how many snapshots a long-lived `ModuleFacts`
# ever evicts from `_statement_fingerprints` over its lifetime -- see the
# `_evicted_fingerprints` Bloom filter on that class for why this has to be
# a bounded-memory, no-false-negative structure rather than another dict.
_EVICTED_FILTER_BITS = 1 << 20
_EVICTED_FILTER_HASHES = 4

# A Bloom filter's bits are only ever set, never cleared, so its
# false-positive rate is a function of how many keys have been marked into
# it *since it was last empty* -- unbounded for a process-lifetime instance
# that keeps marking into the same array forever. Past some cumulative mark
# count that rate stops being a rare nuisance and starts flagging most
# snapshots -- including ones this instance never resolved -- as "maybe
# evicted", permanently withholding cost for them (see README.md for the
# measured magnitude: >50% past roughly half a million marks, >90% past a
# million). `_EVICTED_FILTER_RESET_AFTER` is the largest mark count the
# filter above can hold while keeping that rate at or below
# `_EVICTED_FILTER_FALSE_POSITIVE_CEILING`, solved from the standard Bloom
# filter false-positive formula `p = (1 - e^(-k*n/m))^k` for `n`.
# `_mark_fingerprint_evicted` wholesale-clears the array once marking
# another eviction into it would exceed this count, keeping the
# false-positive rate bounded for the instance's entire lifetime instead of
# climbing toward certainty. Clearing also forgets marks for snapshots
# evicted long before that reset, narrowly reopening -- only for those --
# the version-drift hole this filter exists to close (see README.md); the
# alternative, letting the filter saturate instead, withholds cost from
# effectively every snapshot instead of a narrow, aged-out set of them.
_EVICTED_FILTER_FALSE_POSITIVE_CEILING = 0.001
_EVICTED_FILTER_RESET_AFTER = math.floor(
    -(_EVICTED_FILTER_BITS / _EVICTED_FILTER_HASHES)
    * math.log(1 - _EVICTED_FILTER_FALSE_POSITIVE_CEILING ** (1 / _EVICTED_FILTER_HASHES))
)


def _snapshot_filter_bits(snapshot):
    data = repr(snapshot).encode()
    for salt in range(_EVICTED_FILTER_HASHES):
        digest = hashlib.blake2b(bytes([salt]) + data, digest_size=8).digest()
        yield int.from_bytes(digest, "big") % _EVICTED_FILTER_BITS


def scoped(items, tenant):
    return [item for (owner, _), item in items.items() if owner == tenant and item.tenant_id == tenant]


def record(module, resource, item, at=None, *, link=None, roles=frozenset()):
    identifier = item.event_id if hasattr(item, "event_id") else item.id
    return Evidence(module, resource, identifier, at or item.created_at, str(getattr(item, "version", 1)), link, roles)


def mins(start, end):
    return Decimal(str((end - start).total_seconds())) / 60


def _expiry_version(state, item, cutoff, events):
    from modules.contracts_entitlements.domain import wire_time

    # M02 creates locked v1 without an event. Every subsequent transition
    # increments the version and emits one change in the same transaction.
    if not events or len(events) != item.version - 1:
        return None
    previous = item.created_at
    version = None
    activated = False
    status = "locked"
    for sequence, event in enumerate(sorted(events, key=lambda e: e.sequence_no), 1):
        payload = event.payload
        status = payload.get("state")
        decision_id = payload.get("decision_id")
        decision = state.entitlement_decisions.get((item.tenant_id, decision_id))
        if (event.sequence_no != sequence or event.aggregate_version != sequence + 1
                or not previous <= event.occurred_at <= item.updated_at
                or payload.get("entitlement_id") != item.id or payload.get("contract_id") != item.contract_id
                or payload.get("customer_id") != item.customer_id
                or status not in {"locked", "eligible", "active", "suspended", "expired", "revoked"}
                or (status == "active" and not item.valid_from <= event.occurred_at < item.valid_until)
                or (status == "expired" and event.occurred_at < item.valid_until)
                # Manual suspension may carry its own restriction end.
                or (status != "suspended" and payload.get("valid_until") != wire_time(item.valid_until))
                or not decision or decision.id != decision_id or decision.tenant_id != item.tenant_id
                or decision.contract_id != item.contract_id or item.id not in decision.entitlement_ids
                or decision.decided_at != event.occurred_at):
            return None
        previous = event.occurred_at
        if previous <= cutoff:
            version = event.aggregate_version
            activated = activated or status == "active"
    # Only activation sets payment_condition_ref. A later payment cannot
    # establish membership in an earlier paid cohort.
    if not activated or previous != item.updated_at or status != item.status:
        return None
    return version


def _expiring_entitlements(state, tenant, period):
    expiring = {item.id: item for item in scoped(state.entitlements, tenant)
                if period.contains(item.valid_until) and item.created_at <= period.as_of
                and item.payment_condition_ref}
    historical = {key for key, item in expiring.items() if item.updated_at > period.as_of}
    events = defaultdict(list)
    if historical:
        for (owner, key), event in state.outbox.items():
            if (owner == tenant and event.tenant_id == tenant and key == event.event_id
                    and event.event_type == "entitlement.changed" and event.aggregate_type == "entitlement"
                    and event.aggregate_id in historical):
                events[event.aggregate_id].append(event)
    versions = {key: _expiry_version(state, expiring[key], period.as_of, events[key]) for key in historical}
    return expiring, versions


def _prior_renewal_version(state, tenant, win, events):
    # M10 mutates the conversion in place. A refund increments the approved
    # version once, leaving decision_at and the converted opportunity intact.
    opportunity = state.opportunities.get((tenant, win.opportunity_id))
    if (win.version < 3 or state.conversions.get((tenant, win.id)) is not win
            or not opportunity or opportunity.tenant_id != tenant or opportunity.id != win.opportunity_id
            or opportunity.customer_id != win.customer_id or opportunity.kind != "renewal"
            or opportunity.status != "converted" or opportunity.converted_at != win.decision_at
            or state.conversion_by_contract_service.get((tenant, win.contract_service_id)) != win.id):
        return None

    prior = events[win.id, win.version - 1]
    current = events[win.id, win.version]
    if len(prior) != 1 or len(current) != 1:
        return None
    approval, refund = prior[0], current[0]
    for event, decision in ((approval, "approved"), (refund, "reversed")):
        if (event.payload.get("conversion_id") != win.id
                or event.payload.get("contract_id") != win.contract_service_id
                or event.payload.get("decision") != decision):
            return None
    # _emit reads the clock again after the mutation. Use the business
    # timestamps for the cutoff, allowing the corresponding emit to lag.
    if (approval.sequence_no >= refund.sequence_no
            or not win.created_at <= win.decision_at <= approval.occurred_at <= win.updated_at <= refund.occurred_at):
        return None
    return approval.aggregate_version


def _renewal_replay(state, tenant, original, row):
    from modules.crm.domain import OPPORTUNITY_OPEN_STATES

    at = row.evaluated_at
    signal = original.signal
    offer = original.offer
    if (row.reason != "duplicate_open_opportunity" or row.opportunity_id is not None
            or at < original.evaluated_at or row.rule_number != original.rule_number
            or not offer or row.offer != offer or offer.code != signal.offer_code or offer.status != "approved"
            or not signal.eligible or signal.service_restricted or row.signal != replace(signal, id=row.signal.id)):
        return False

    key = tenant, original.opportunity_id
    assignment = state.source_assignments.get(key)
    opportunity = state.opportunities.get(key)
    if (not assignment or assignment.source != "S05" or assignment.signal != signal
            or assignment.rule_number != original.rule_number or assignment.offer != offer
            or assignment.assigned_at != original.evaluated_at
            or not opportunity or opportunity.id != original.opportunity_id or opportunity.tenant_id != tenant
            or opportunity.created_at != assignment.assigned_at or opportunity.customer_id != signal.customer_id
            or opportunity.kind != "renewal" or opportunity.contract_service_id != signal.current_contract_id
            or opportunity.target_service_code != offer.service_code or opportunity.open_reason_code != signal.condition):
        return False

    # Within one atomic generation M10 just created this target. Across
    # receipts the duplicate has no direct link, so reconstruct the open set.
    if row.generation_id == original.generation_id:
        return True
    if opportunity.status == "converted":
        if not opportunity.converted_at or opportunity.converted_at <= at:
            return False
    elif opportunity.status == "lost":
        if not assignment.failed_at or assignment.failed_at <= at:
            return False
    elif (opportunity.status not in OPPORTUNITY_OPEN_STATES
          or opportunity.converted_at is not None or assignment.failed_at is not None):
        return False

    for (owner, identifier), other in state.opportunities.items():
        if (owner != tenant or other.tenant_id != tenant or identifier == original.opportunity_id
                or other.customer_id != signal.customer_id or other.target_service_code != offer.service_code
                or other.created_at > at):
            continue
        link = state.source_assignments.get((tenant, identifier))
        if link and link.source == "S06":
            continue
        # M10 creates unsuitable upgrades already cancelled.
        if other.kind == "upgrade" and other.status == "cancelled":
            continue
        # Only a demonstrably earlier closure rules out a competing target.
        if other.status == "converted" and other.converted_at and other.converted_at < at:
            continue
        if other.status == "lost" and link and link.failed_at and link.failed_at < at:
            continue
        return False
    return True


class ModuleFacts:
    # http.py's host wiring constructs one ModuleFacts and reuses it across
    # every request, so the per-snapshot cache below is shared by however
    # many distinct (tenant, period) queries the process ever sees. Bound it
    # so an instance that lives for the app's lifetime cannot accumulate an
    # unbounded number of cached snapshots.
    _SNAPSHOT_CACHE_LIMIT = 32
    # `_statement_fingerprints` (below) only has to outlive a snapshot's
    # heavy `_statement_cache` entry long enough to catch the race that
    # entry's own eviction reopens -- a still in-flight caller re-reading
    # the same snapshot after a concurrent, unrelated wave of *other*
    # snapshots evicted it first. Remembering every fingerprint forever
    # closes that race completely, but it also means every distinct
    # (tenant, period) this process-lifetime instance ever sees -- in
    # production, nearly every request, since `as_of` defaults to "now" --
    # adds a permanent entry: the same unbounded growth `_SNAPSHOT_CACHE_
    # LIMIT` exists to prevent, just moved to a second dict. A limit far
    # larger than the heavy cache's keeps the practical protection intact
    # (many more *other* snapshots must resolve before a fingerprint ages
    # out than before its own heavy entry does, since a fingerprint is only
    # ever touched on a cold resolution, not on a cheap cache hit) while
    # still capping total memory.
    _FINGERPRINT_LIMIT = _SNAPSHOT_CACHE_LIMIT * 64

    def __init__(self, world: Callable[[], Any], store=None, cost_statement_source: CostStatementPort | None = None):
        self.store = store
        self.world = world
        # No production M14 cost-statement provider is wired in yet (see
        # README.md), and there is no implicit default. A caller that wants
        # the dev/test-only SyntheticWorldCostStatementPort must construct
        # and inject it explicitly; an uninjected source keeps cost and net
        # contribution unknown rather than reaching into SyntheticWorld.
        self.cost_statement_source = cost_statement_source
        # One snapshot (tenant, period) sees exactly one cost statement
        # version across every caller within this instance's lifetime --
        # metric() and economy() alike. `_statement_lock` serializes the
        # read-check-insert section below so two callers racing on the same
        # snapshot cannot each read the port and land on two different
        # versions; re-reading an already-cached snapshot never calls the
        # port again. A distinct (tenant, period) snapshot gets its own
        # entry -- it is not overwritten by a concurrently-resolved,
        # unrelated snapshot -- bounded by `_SNAPSHOT_CACHE_LIMIT`.
        self._statement_lock = threading.Lock()
        self._statement_cache: OrderedDict[tuple[str, Period], CostStatement | None] = OrderedDict()
        # `_statement_cache` only bounds the heavy `CostStatement` payloads
        # (a statement's `costs` tuple can be arbitrarily large); evicting
        # one is purely a performance cost -- an extra port read -- *unless*
        # that re-read is allowed to silently disagree with the version
        # already served for that exact snapshot. `_statement_fingerprints`
        # closes that gap: it remembers only the tiny (version, recorded_at)
        # pair every snapshot *first* resolved to, independently of
        # `_statement_cache` eviction. A later re-read (because the heavy
        # entry was evicted) whose candidate disagrees with the remembered
        # fingerprint is rejected -- treated as absent -- rather than served
        # as if it were the same snapshot. Raising `_SNAPSHOT_CACHE_LIMIT`
        # alone cannot close this: any fixed capacity still has an eviction
        # boundary a long enough interleaving can reach; only a fingerprint
        # that outlives the heavy entry's own eviction does. This dict is
        # its own, separately bounded LRU (`_FINGERPRINT_LIMIT`, above) for
        # the same reason `_statement_cache` is bounded -- remembering every
        # fingerprint for the life of this process-lifetime instance would
        # just be the original unbounded-growth hole moved to a second
        # dict. A candidate that never successfully resolves (every attempt
        # raises, mismatches, or fails `matches`) never records a
        # fingerprint, so a snapshot whose source only later starts
        # answering can still recover.
        self._statement_fingerprints: OrderedDict[tuple[str, Period], tuple[str, datetime]] = OrderedDict()
        # `_statement_fingerprints.get(snapshot)` returning `None` is
        # ambiguous between "this snapshot was never resolved" and "it was
        # resolved once, then its fingerprint aged out of the bounded LRU
        # above" -- and accepting the latter as the former means a snapshot
        # whose fingerprint was evicted gets treated as a first resolution,
        # silently accepting whatever the port now answers. That is the same
        # version-drift hole `_statement_fingerprints` exists to close, just
        # reopened at *its own* eviction boundary -- raising `_FINGERPRINT_
        # LIMIT` again would only move that boundary, not remove it, for the
        # same reason raising `_SNAPSHOT_CACHE_LIMIT` did not fix the
        # original hole. Closing it exactly would need to remember every
        # evicted key forever, which is the unbounded growth this class
        # exists to avoid. A Bloom filter is the standard bounded-memory
        # answer to "was this key ever seen" without that growth: fixed
        # size for the life of the instance, no false negatives (a snapshot
        # this filter marks is never later reported as unmarked). Its false
        # positives are *not* on their own a rare, stable nuisance -- a
        # Bloom filter's bits only ever get set, so left unmanaged its
        # false-positive rate climbs without bound over a process-lifetime
        # instance's life, eventually flagging nearly every snapshot
        # (including ones this instance never resolved) as "maybe evicted".
        # `_mark_fingerprint_evicted` keeps that rate bounded instead, by
        # wholesale-clearing the filter once marking into it again would
        # push the count of marks resident in it past
        # `_EVICTED_FILTER_RESET_AFTER` (`_evicted_fingerprint_count` below
        # tracks that count); only within that bound are false positives
        # the rare, one-off conservatism this filter is meant to cost. A
        # snapshot flagged by it is rejected the same way a version
        # mismatch is: cost and net contribution stay unknown rather than
        # being served on an assumption this class cannot verify.
        self._evicted_fingerprints = bytearray(_EVICTED_FILTER_BITS // 8)
        self._evicted_fingerprint_count = 0
        # SyntheticWorldCostStatementPort is the one source this card treats
        # as carrying a confirmed allocation policy, and only because a
        # caller chose to inject it explicitly for dev/test use. Any other
        # injected port is an authoritative source without a wired policy
        # approval yet -- cost and net contribution must stay unknown until
        # that governance lands (a later card), not be counted by
        # assumption, at every read entry point (summary, drill-down and
        # economics alike), not only economics.
        self.policy_approved = isinstance(cost_statement_source, SyntheticWorldCostStatementPort)

    def _read(self, tenant, module, action):
        world = self.world()
        binding = world.modules.get(module) if world is not None and tenant == world.tenant_id else None
        return binding.repository.read(action) if binding is not None else None

    @staticmethod
    def _absent(module):
        return Dataset(f"{module}-unavailable", gaps=(f"{module} 尚無本租戶的可讀來源。",))

    def metric(self, tenant: str, identifier: str, period: Period, principal: Principal) -> Dataset:
        if identifier in {"eligible_match_rate", "recommendation_acceptance_rate"}:
            workspaces = self._read(tenant, "M03", lambda state: {
                customer: workspace for (owner, customer), workspace in state.matching_workspaces.items() if owner == tenant
            })
            if workspaces is None:
                return self._absent("M03")
            subscriptions = self.world().service("M02", "subscriptions")
            acceptance = identifier == "recommendation_acceptance_rate"
            if acceptance and subscriptions is None:
                return self._absent("M02")
            return matching(workspaces, subscriptions, tenant, period, acceptance)
        if identifier in {"signal_processing_time", "research_basis_completeness"}:
            world = self.world()
            inbox = world.service("M05", "delivery_decisions") if world and world.tenant_id == tenant else None
            if not inbox:
                return self._absent("M05")
            cases = inbox.repository.read(lambda state: {
                key: case for key, case in state.cases.items() if case.source.visible_to(principal)
            })
            reports = self._read(tenant, "M07", lambda state: (
                scoped(state.versions, tenant), {row.id: row for row in scoped(state.signatures, tenant)}
            ))
            published = self._read(tenant, "M08", lambda state: scoped(state.publications, tenant))
            if reports is None or published is None:
                return self._absent("M07／M08")
            by_report = defaultdict(list)
            for row in published:
                by_report[row.report_version_id].append(row)
            return decisions(cases, *reports, by_report, period, identifier == "research_basis_completeness")
        if identifier in {"automatic_reconciliation_rate", "refund_completion_time"}:
            read = self._reconciliation if identifier == "automatic_reconciliation_rate" else self._refunds
            return self._read(tenant, "M14", lambda state: read(state, tenant, period)) or self._absent("M14")
        if identifier == "valid_delivery_rate":
            return self._delivery(tenant, period)
        if identifier == "renewal_rate":
            entitlements = self._read(tenant, "M02", lambda state: _expiring_entitlements(state, tenant, period))
            if entitlements is None:
                return self._absent("M02")
            return self._read(tenant, "M10", lambda state: self._renewal(
                state, tenant, period, entitlements)) or self._absent("M10")
        if identifier in {"same_source_upgrade_rate", "rule_conversion_rate"}:
            return self._read(tenant, "M10", lambda state: self._crm(state, tenant, identifier, period)) or self._absent("M10")
        if identifier == "service_cost_per_customer":
            statement = self._statement(tenant, period)
            if statement:
                return (self._read(tenant, "M14", lambda state: self._unit_cost(
                            state, tenant, period, statement, self.policy_approved))
                        or self._absent("M14"))
            return self._read(tenant, "M13", lambda state: self._service_cost(state, tenant, period)) or self._absent("M13")
        if identifier == "audit_evidence_time" and self.store is not None:
            return self._audit(tenant, str(principal.actor_id), period)
        if identifier == "unknown_resolution_time":
            return self._recovery(tenant, principal, period)
        return self._absent("M14")

    def _audit(self, tenant, actor, period):
        from modules.audit.service import CREATE, PLAN

        rows, gaps = [], set()
        for entry in self.store.audits(UUID(tenant)):
            if entry.action != f"m14.{CREATE}" or entry.outcome != "success":
                continue
            aggregate = self.store.aggregate(UUID(tenant), PLAN, entry.resource_id)
            if not aggregate:
                continue
            plan = aggregate.state
            if plan["tenant_id"] != tenant or actor not in (plan["lead_id"], plan["reviewer_id"]):
                continue
            start = datetime.fromisoformat(plan["created_at"])
            if not period.contains(start):
                continue
            ref = Evidence("M14", PLAN, plan["id"], start, plan["scope_sha256"])
            pack = plan["evidence_pack"]
            ready = datetime.fromisoformat(pack["ready_at"]) if pack else None
            if not ready or ready > period.as_of:
                rows.append(Sample(plan["id"], start, ZERO, ZERO, (ref,), state="pending"))
            elif (ready < start or pack["scope_sha256"] != plan["scope_sha256"]
                  or not pack["sample_ids"] or pack["sample_ids"] != [row["id"] for row in plan["samples"]]):
                gaps.add("證據包範圍、樣本或就緒時間不一致。")
            else:
                sealed = Evidence("M14", "evidence_pack", plan["id"], ready, pack["sha256"])
                rows.append(Sample(plan["id"], start, mins(start, ready), Decimal(1), (ref, sealed)))
        return Dataset("m14-assigned-plan-v1", tuple(rows), tuple(gaps))

    @staticmethod
    def _reconciliation(state, tenant, period):
        samples = []
        gaps = []
        imports = scoped(state.settlement_imports, tenant)
        for batch in imports:
            at = local_date_time(batch.settlement_date)
            if batch.created_at > period.as_of or not period.contains(at):
                continue
            refs = (record("M14", "settlement_import", batch, link="/finance/reconciliation",
                           roles=frozenset({"finance_operator"})),)
            total = batch.matched_count + batch.exception_count
            if batch.status not in {"matched", "exceptions"} or total != batch.declared_count:
                gaps.append("至少一筆結算匯入未完成或交易筆數待核對。")
                samples.append(Sample(batch.id, at, ZERO, ZERO, refs, state="pending"))
                continue
            samples.append(Sample(batch.id, at, Decimal(batch.matched_count), Decimal(total), refs))
        return Dataset("m14-settlement-import-v1", tuple(samples), tuple(dict.fromkeys(gaps)))

    @staticmethod
    def _refunds(state, tenant, period):
        events = {event.payload["refund_id"]: event for event in scoped(state.outbox, tenant)
                  if event.event_type == "finance.refund_confirmed" and event.occurred_at <= period.as_of}
        rows = []
        gaps = []
        approvals = {row.aggregate_id: row for row in state.audit_events
                     if row.tenant_id == tenant and row.aggregate_type == "refund"
                     and row.action == "m14.approve_refund" and row.outcome == "success"
                     and row.occurred_at <= period.as_of}
        for item in scoped(state.refunds, tenant):
            if not period.contains(item.created_at):
                continue
            source = record("M14", "refund_request", item, link=f"/finance/refunds/{item.id}", roles=frozenset({"finance_operator"}))
            refs = (source,)
            approval = approvals.get(item.id)
            if approval and item.approved_by and item.approved_by == approval.actor_id:
                refs += (record("M14", "refund_approval", approval, approval.occurred_at),)
            confirmed = item.confirmed_at
            if confirmed and confirmed <= period.as_of:
                event = events.get(item.id)
                if event is None or confirmed < item.created_at:
                    gaps.append("退款完成時間或外部確認事件待核對。")
                    rows.append(Sample(item.id, item.created_at, ZERO, ZERO, refs, state="pending"))
                    continue
                evidence = record("M14", "finance.refund_confirmed", event, event.occurred_at)
                rows.append(Sample(item.id, item.created_at, mins(item.created_at, confirmed), Decimal(1), (*refs, evidence)))
            elif item.status not in {"rejected", "failed"} or item.updated_at > period.as_of:
                rows.append(Sample(item.id, item.created_at, ZERO, ZERO, refs, state="pending"))
            else:
                rows.append(Sample(item.id, item.created_at, ZERO, ZERO, refs, state="excluded"))
        return Dataset("m14-refund-confirmation-v2", tuple(rows), tuple(dict.fromkeys(gaps)))

    def _delivery(self, tenant, period):
        audiences = self._read(tenant, "M08", lambda state: (
            scoped(state.publications, tenant), scoped(state.recipients, tenant), scoped(state.snapshots, tenant),
        ))
        delivery = self._read(tenant, "M09", lambda state: (
            scoped(state.deliveries, tenant), scoped(state.receipts, tenant), scoped(state.attempts, tenant),
        ))
        if audiences is None or delivery is None:
            return self._absent("M08／M09")
        publications, recipients, snapshots = audiences
        messages, receipt_rows, attempt_rows = delivery
        grouped = defaultdict(list)
        accepted_attempts = defaultdict(list)
        deliveries = defaultdict(list)
        receipts = defaultdict(list)
        for recipient in recipients:
            grouped[recipient.snapshot_id].append(recipient)
        for message in messages:
            if message.created_at <= period.as_of:
                deliveries[message.recipient_id].append(message)
        for attempt in attempt_rows:
            if attempt.outcome == "accepted" and attempt.finished_at and attempt.finished_at <= period.as_of:
                accepted_attempts[attempt.message_id].append(attempt)
        for receipt in receipt_rows:
            if (receipt.applied and receipt.receipt_type == "delivered"
                    and receipt.received_at <= period.as_of and receipt.provider_occurred_at <= period.as_of):
                receipts[receipt.message_id].append(receipt)
        versions = set()
        snapshots_by_id = {snapshot.id: snapshot for snapshot in snapshots}
        rows = []
        gaps = []
        for publication in publications:
            at = publication.published_at
            if not at or not period.contains(at):
                continue
            snapshot = snapshots_by_id.get(publication.audience_snapshot_id)
            members = [row for row in grouped[publication.audience_snapshot_id] if row.publication_id == publication.id]
            if (snapshot is None or snapshot.publication_id != publication.id or snapshot.evaluated_at > period.as_of
                    or len({row.customer_id for row in members}) != len(members)
                    or snapshot.recipient_count != len(members) or publication.recipient_count != len(members)):
                gaps.append("發布的應交付快照與會員數不一致，待核對。")
                continue
            if snapshot.rule_version == "subscription:v1":
                expected = [(c.customer_id, c.entitlement_id, c.entitlement_version)
                            for c in snapshot.candidates if c.eligible]
                actual = [(m.customer_id, m.entitlement_id, m.entitlement_version) for m in members]
                if (not publication.audience or publication.audience["snapshot_sha256"] != snapshot.snapshot_sha256
                        or sorted(expected) != sorted(actual)):
                    gaps.append("訂閱快照與實際應送權益版本不一致。")
                    continue
            versions.add(snapshot.rule_version)
            for member in members:
                ref = record("M08", "audience_recipient", member)
                eligible = [message for message in deliveries[member.id] if (
                    message.publication_id == publication.id and message.customer_id == member.customer_id
                    and message.entitlement_id == member.entitlement_id
                )]
                qualified = [
                    (message, attempt, receipt)
                    for message in eligible for attempt in accepted_attempts[message.id] for receipt in receipts[message.id]
                    if (message.checked_entitlement_version is not None or message.last_entitlement_decision_id)
                    and message.last_authorized_at is not None and attempt.provider_message_id == message.provider_message_ref
                    and at <= message.last_authorized_at <= attempt.finished_at <= receipt.provider_occurred_at <= message.expires_at
                ]
                if qualified:
                    message, attempt, receipt = min(qualified, key=lambda item: (item[2].provider_occurred_at, item[2].id))
                    authorization = Evidence(
                        "M09", "delivery_entitlement_check", message.last_entitlement_decision_id or message.id,
                        message.last_authorized_at, str(message.checked_entitlement_version or "m09-decision-ref-v1"),
                    )
                    evidence = (
                        ref, authorization, record("M09", "delivery", message, link="/deliveries", roles=DELIVERY),
                        record("M09", "delivery_attempt", attempt, attempt.finished_at),
                        record("M09", "delivery_receipt", receipt, receipt.provider_occurred_at),
                    )
                    rows.append(Sample(member.id, at, Decimal(1), Decimal(1), evidence))
                else:
                    evidence = (ref,) + tuple(record("M09", "delivery", message, link="/deliveries", roles=DELIVERY) for message in eligible)
                    pending = not eligible or any(message.status not in {"failed", "expired", "suppressed"}
                                                  or message.updated_at > period.as_of for message in eligible)
                    rows.append(Sample(member.id, at, ZERO, Decimal(1), evidence, state="pending" if pending else "observed"))
        return Dataset("m08/m09:" + ("+".join(sorted(versions)) or "audience-v1"), tuple(rows), tuple(dict.fromkeys(gaps)))

    @staticmethod
    def _crm(state, tenant, identifier, period):
        if state.source_assignments:
            data = ModuleFacts._assigned(state, tenant, identifier, period)
            if data.samples or data.gaps:
                return data
        # Legacy opportunity status is an observation, not the UX4 mature denominator.
        kinds = {"same_source_upgrade_rate": {"upgrade"}, "rule_conversion_rate": {"new", "renewal", "upgrade"}}[identifier]
        rows = [Sample(item.id, item.created_at, ZERO, ZERO,
                       (record("M10", "opportunity", item, link=f"/crm/opportunities/{item.id}",
                               roles=frozenset({"sales_supervisor"})),), group="歷史機會（未具比較口徑）", state="diagnostic")
                for item in scoped(state.opportunities, tenant) if item.kind in kinds and period.contains(item.created_at)]
        return Dataset("m10-legacy-opportunities", tuple(rows), (MISSING[identifier],))

    @staticmethod
    def _assigned(state, tenant, identifier, period):
        # M10 assigns all valid candidates. Exclusions and raw leads are not
        # opportunities. S05 alone cannot establish the full expiry cohort.
        wins = defaultdict(list)
        for decision in scoped(state.conversions, tenant):
            if decision.decision_status == "approved" and decision.decision_at:
                wins[decision.opportunity_id].append(decision)
        rows, gaps = [], set()
        for (owner, key), assignment in state.source_assignments.items():
            at = assignment.assigned_at
            if owner != tenant or not period.contains(at):
                continue
            source = assignment.source
            if identifier == "same_source_upgrade_rate" and source not in {"S03", "S04"}:
                continue
            signal = assignment.signal
            number = assignment.rule_number
            rule = state.source_rules.get((tenant, source, number))
            opportunity = state.opportunities.get((tenant, key))
            decision = state.source_decisions.get((tenant, signal.id))
            receipt = state.source_signal_receipts.get((tenant, source, signal.id))
            run = state.source_generations.get((tenant, receipt))
            if (not rule or rule.status != "approved" or rule.effective_from > signal.occurred_at
                    or rule.settings.maturity_days != assignment.maturity_days
                    or not opportunity or opportunity.tenant_id != tenant or opportunity.customer_id != signal.customer_id
                    or not decision or decision.reason != "assigned" or decision.opportunity_id != key
                    or decision.signal != signal or decision.rule_number != number or decision.offer != assignment.offer
                    or decision.generation_id != receipt or not run or run.tenant_id != tenant
                    or run.source != source or signal.id not in run.source_event_ids or run.generated_at != at):
                gaps.add("指派缺少一致的來源、規則版本或產生批次。")
                continue
            group = "／".join(map(str, assignment.cohort))
            if len(group) > 200:
                gaps.add("來源分層超過可查詢長度。")
                continue
            refs = [Evidence("M10", "source_generation", run.id, at, f"{source}@{number}.{rule.revision}"),
                    Evidence("M10", "source_assignment", key, at, assignment.offer.version)]
            mature = assignment.mature_at <= period.as_of
            approved = [row for row in wins[key] if row.customer_id == signal.customer_id
                        and at <= row.decision_at <= min(period.as_of, assignment.mature_at)]
            refs.extend(record("M10", "approved_conversion", row, row.decision_at) for row in approved)
            rows.append(Sample(key, at, Decimal(int(mature and bool(approved))), Decimal(int(mature)),
                               tuple(refs), group, "observed" if mature else "pending",
                               minimum_sample=rule.settings.minimum_sample))
        return Dataset("m10-source-generation-v1", tuple(rows), tuple(sorted(gaps)))

    @staticmethod
    def _renewal(state, tenant, period, entitlements):
        # S05 is the eligibility decision, not the population. Count the
        # expiring M02 entitlement even when no salesperson received a lead.
        expiring, versions = entitlements
        candidates = defaultdict(list)
        gaps = set()
        for (owner, key), row in state.source_decisions.items():
            signal = row.signal
            if owner != tenant or signal.source != "S05" or row.evaluated_at > period.as_of:
                continue
            item = expiring.get(signal.current_entitlement_id)
            if not item or row.evaluated_at > item.valid_until or signal.occurred_at > period.as_of:
                continue
            receipt = state.source_signal_receipts.get((tenant, "S05", key))
            run = state.source_generations.get((tenant, receipt))
            if (key != signal.id or signal.current_contract_id != item.contract_id
                    or signal.customer_id != item.customer_id or signal.service_ends_at != item.valid_until
                    or signal.condition != "renewable_contract" or signal.occurred_at > row.evaluated_at
                    or not receipt or receipt != row.generation_id or not run or run.id != receipt
                    or run.tenant_id != tenant or run.source != "S05" or key not in run.source_event_ids
                    or run.generated_at != row.evaluated_at):
                gaps.add("到期權益的 S05 判定與契約或來源批次不符，無法比較。")
                continue
            candidates[item.id].append(row)

        conversions = defaultdict(list)
        historical = set()
        events = defaultdict(list)
        for win in scoped(state.conversions, tenant):
            if win.conversion_kind != "renewal" or not win.decision_at or win.decision_at > period.as_of:
                continue
            if win.decision_status == "reversed" and period.as_of < win.updated_at:
                historical.add(win.id)
            elif win.decision_status != "approved":
                continue
            conversions[win.opportunity_id].append(win)
        if historical:
            for event in scoped(state.outbox, tenant):
                if (event.event_type == "crm.conversion_decided" and event.aggregate_type == "conversion"
                        and event.aggregate_id in historical):
                    events[event.aggregate_id, event.aggregate_version].append(event)

        samples = []
        for item in expiring.values():
            version = versions.get(item.id, item.version)
            if version is None:
                gaps.add("無法核對截止時的 M02 到期權益版本與判定證據，無法比較。")
            rows = candidates[item.id]
            if not rows:
                gaps.add("到期權益缺少相符的 S05 可續約判定。")
                continue
            at = item.valid_until
            refs = []
            if version is not None:
                refs.append(Evidence("M02", "expiring_entitlement", item.id, at, str(version)))
            # A run can contain several signals. Preserve their individual identities
            # even when the run reference and the cohort outcome are identical.
            # M10 suppresses a second opportunity for the same customer and
            # target. That alone does not prove a replay of this entitlement.
            assigned = [row for row in rows if row.reason == "assigned" and row.opportunity_id]
            original = assigned[0] if len(assigned) == 1 else None
            outcomes = set()
            for row in sorted(rows, key=lambda r: r.signal.id):
                run = state.source_generations[tenant, row.generation_id]
                refs.append(Evidence("M10", "source_generation", run.id, run.generated_at, str(run.rule_number)))
                refs.append(Evidence("M10", "source_decision", row.signal.id, row.evaluated_at, str(row.rule_number)))
                if original and _renewal_replay(state, tenant, original, row):
                    # Keep both references. Only the assignment owns the conversion window.
                    continue
                wins = []
                for win in conversions.get(row.opportunity_id, ()):
                    if (not row.opportunity_id or win.customer_id != item.customer_id
                            or win.decision_at < row.evaluated_at):
                        continue
                    version = win.version
                    if win.decision_status == "reversed":
                        version = _prior_renewal_version(state, tenant, win, events)
                        if version is None:
                            gaps.add("無法核對截止時的續約核准與沖回證據，無法比較。")
                            continue
                    wins.append(Evidence("M10", "approved_renewal", win.id, win.decision_at, str(version)))
                refs.extend(sorted(wins, key=lambda ref: ref.id))
                outcomes.add((row.rule_number, row.signal.eligible, row.signal.service_restricted,
                              row.opportunity_id, bool(wins)))
            evidence = tuple(dict.fromkeys(refs))
            if len(outcomes) != 1:
                gaps.add("同一到期權益的 S05 可續約判定衝突，無法比較。")
                samples.append(Sample(item.id, at, ZERO, ZERO, evidence, "S05 判定衝突", "diagnostic"))
                continue
            (number, eligible, restricted, _, renewed), = outcomes
            if eligible and not restricted:
                group = f"{item.feature_code}／{at.astimezone(TAIPEI):%Y-%m}／S05@{number}"
                samples.append(Sample(item.id, at, Decimal(int(renewed)), Decimal(1), evidence, group))
        return Dataset("m02/m10-expiry-s05-v2", tuple(samples), tuple(sorted(gaps)))

    @staticmethod
    def _service_cost(state, tenant, period):
        # Diagnostics contain no client identifier, message body or case notes.
        rows = [Sample(item.id, item.created_at, ZERO, ZERO,
                       (record("M13", "service_case", item,
                               link=f"/support/{item.id}", roles=frozenset({"service_supervisor"})),),
                       group="已開立服務案件（未歸集成本）", state="diagnostic", detail_roles=frozenset({"service_supervisor"}))
                for item in scoped(state.cases, tenant) if period.contains(item.created_at)]
        for item in scoped(state.fulfillments, tenant):
            case = state.cases.get((tenant, item.case_id))
            if case and case.tenant_id == tenant and period.contains(item.occurred_at) and item.recorded_at <= period.as_of:
                ref = record("M13", "service_fulfillment", item, item.recorded_at)
                rows.append(Sample(item.id, item.occurred_at, ZERO, ZERO, (ref,),
                                   group="已記錄履約（未核定工時費率）", state="diagnostic",
                                   detail_roles=frozenset({"service_supervisor"})))
        return Dataset("m13-fulfillment-v1", tuple(rows), (MISSING["service_cost_per_customer"],))

    def _recovery(self, tenant, principal, period):
        from modules.recovery.sources import READ_ROLES, RecoverySources

        world = self.world()
        if not world or tenant != world.tenant_id:
            return self._absent("OPS")
        rows = []
        if principal.roles & READ_ROLES["delivery"]:
            data = self._read(tenant, "M09", lambda state: self._unknown(state, tenant, period))
            if data is None:
                return self._absent("M09")
            rows.extend(data.samples)
        sources = RecoverySources(world)
        for kind, module in (("signature", "M07"), ("refund", "M14")):
            if not principal.roles & READ_ROLES[kind]:
                continue
            starts = {}
            if kind == "refund":
                entries = self._read(tenant, module, lambda state: [
                    (row.response_value["id"], row.completed_at) for row in state.idempotency.values()
                    if row.tenant_id == tenant and row.operation == "execute_refund" and not row.error
                    and row.response_value.get("state") == "reconciliation_required"
                ])
                for key, at in entries or ():
                    starts[key] = min(starts.get(key, at), at)
            else:
                starts = self._read(tenant, module, lambda state: {
                    row.id: row.manual_review_flagged_at for row in scoped(state.signature_requests, tenant)
                    if row.manual_review_flagged_at
                }) or {}
            for original in sources.read(principal, kind, period.as_of):
                investigation = self.store.aggregate(principal.tenant_id, "provider_recovery", UUID(original.id))
                if investigation and investigation.state["kind"] == kind:
                    for entry in investigation.state["timeline"]:
                        if entry["action"] == "query_original" and entry["observation"] == "unknown":
                            at = datetime.fromisoformat(entry["at"])
                            starts[original.id] = min(starts.get(original.id, at), at)
                start = starts.get(original.id)
                if not start or not period.contains(start):
                    continue
                ref = Evidence(module, kind + "_unknown", original.id, start, "original-v1")
                receipt = original.last_receipt
                if receipt and receipt["kind"] == "callback" and original.state in {"succeeded", "failed"}:
                    end = max(datetime.fromisoformat(receipt["at"]), original.updated_at)
                    if start <= end <= period.as_of:
                        callback = Evidence(module, kind + "_callback", receipt["ref"], end, str(original.version))
                        rows.append(Sample(original.id, start, mins(start, end), Decimal(1), (ref, callback)))
                        continue
                rows.append(Sample(original.id, start, ZERO, ZERO, (ref,), state="pending"))
        return Dataset("ops-original-evidence-v1", tuple(rows))

    @staticmethod
    def _unknown(state, tenant, period):
        # A lookup is another attempt on the same delivery. Only a terminal
        # result applied to the original message ends the unknown interval.
        attempts = defaultdict(list)
        for item in scoped(state.attempts, tenant):
            if item.finished_at and item.finished_at <= period.as_of:
                attempts[item.message_id].append(item)
        rows = []
        for message in scoped(state.deliveries, tenant):
            start = None
            for item in sorted(attempts[message.id], key=lambda row: row.attempt_no):
                if item.outcome == "unknown":
                    start = start or item
                    continue
                if not start or start.provider != item.provider or item.finished_at < start.finished_at:
                    continue
                if not ((item.outcome == "accepted" and item.provider_message_id
                         and item.provider_message_id == message.provider_message_ref)
                        or (item.outcome == "rejected" and message.status == "failed")):
                    continue
                if period.contains(start.finished_at):
                    refs = (record("M09", "unknown_delivery_attempt", start, start.finished_at),
                            record("M09", "reconciled_attempt", item, item.finished_at))
                    rows.append(Sample(start.id, start.finished_at, mins(start.finished_at, item.finished_at),
                                       Decimal(1), refs))
                start = None
            if start and period.contains(start.finished_at):
                ref = record("M09", "unknown_delivery_attempt", start, start.finished_at)
                rows.append(Sample(start.id, start.finished_at, ZERO, ZERO, (ref,), state="pending"))
        return Dataset("m09-original-lookup-v1", tuple(rows))

    def _fingerprint_possibly_evicted(self, snapshot):
        return all(self._evicted_fingerprints[bit // 8] & (1 << (bit % 8))
                   for bit in _snapshot_filter_bits(snapshot))

    def _mark_fingerprint_evicted(self, snapshot):
        # Clear before marking, not after: this keeps the count of marks
        # resident in the filter always <= `_EVICTED_FILTER_RESET_AFTER`,
        # the bound `_EVICTED_FILTER_FALSE_POSITIVE_CEILING` was solved
        # for, rather than letting one more mark briefly push it past that
        # bound before the next eviction notices. Clearing forgets marks
        # for every snapshot evicted before this point, not just old ones
        # -- the narrower version-drift exposure this reset trades for a
        # bounded false-positive rate (see the constants above).
        if self._evicted_fingerprint_count >= _EVICTED_FILTER_RESET_AFTER:
            self._evicted_fingerprints[:] = bytes(len(self._evicted_fingerprints))
            self._evicted_fingerprint_count = 0
        for bit in _snapshot_filter_bits(snapshot):
            self._evicted_fingerprints[bit // 8] |= 1 << (bit % 8)
        self._evicted_fingerprint_count += 1

    def _statement(self, tenant, period):
        # The injected port is the single read path: a missing or failing
        # explicit source never falls back to the synthetic world registry,
        # and an uninjected source (cost_statement_source is None) never
        # reads anything. `matches` is the same tenant/period/cutoff/version
        # gate regardless of which port supplied the candidate. The result
        # is cached per (tenant, period) snapshot so every caller within
        # this instance sees the same version and the port is not re-read
        # for a snapshot already resolved. The whole check-read-insert
        # section runs under one lock so a concurrent caller resolving the
        # same snapshot blocks on the first read instead of issuing its own
        # and risking a different candidate for what must be one snapshot.
        if self.cost_statement_source is None:
            return None
        snapshot = (tenant, period)
        with self._statement_lock:
            cached = self._statement_cache.get(snapshot, _UNSET)
            if cached is not _UNSET:
                self._statement_cache.move_to_end(snapshot)
                return cached
            try:
                candidate = self.cost_statement_source.read(tenant, period)
                result = candidate if matches(candidate, tenant, period) else None
            except Exception:
                result = None
            if result is not None:
                fingerprint = (result.version, result.recorded_at)
                known = self._statement_fingerprints.get(snapshot)
                if known is None:
                    if self._fingerprint_possibly_evicted(snapshot):
                        # No entry, but the Bloom filter says this snapshot
                        # was very likely resolved before and aged out of
                        # the bounded LRU below -- never treat that as a
                        # first resolution, which would silently accept
                        # whatever the port now answers for it. Reject the
                        # same way a version mismatch is rejected: cost and
                        # net contribution stay unknown instead of being
                        # served on an assumption this instance can no
                        # longer verify.
                        result = None
                    else:
                        self._statement_fingerprints[snapshot] = fingerprint
                elif known != fingerprint:
                    # This snapshot's cache entry was evicted and a re-read
                    # disagrees with the version/recorded_at already served
                    # for it -- never silently mix the two within one
                    # snapshot; keep the original fingerprint on record so a
                    # later read that lines back up with it can still
                    # succeed, but this one stays unknown.
                    result = None
                # Mark this snapshot most-recently-touched, then bound the
                # dict the same way `_statement_cache` is bounded below --
                # a fingerprint only moves here on a cold resolution, never
                # on a cheap cache hit, so it ages out far slower than the
                # heavy entry does. Skipped when the Bloom-filter branch
                # above rejected the read without an entry to refresh.
                if snapshot in self._statement_fingerprints:
                    self._statement_fingerprints.move_to_end(snapshot)
                    while len(self._statement_fingerprints) > self._FINGERPRINT_LIMIT:
                        evicted, _ = self._statement_fingerprints.popitem(last=False)
                        self._mark_fingerprint_evicted(evicted)
            self._statement_cache[snapshot] = result
            self._statement_cache.move_to_end(snapshot)
            while len(self._statement_cache) > self._SNAPSHOT_CACHE_LIMIT:
                self._statement_cache.popitem(last=False)
            return result

    @staticmethod
    def _unit_cost(state, tenant, period, statement, policy_approved):
        from .service import CATEGORIES, allocate, period_costs

        version = statement.version
        # An authoritative statement without a confirmed allocation policy
        # cannot support per-customer cost at all -- stop before even
        # checking category completeness, at every caller of this method
        # (summary and drill-down through metric(), and economics through
        # _ledger below).
        if not policy_approved:
            return Dataset(version, gaps=(POLICY_GAP,))
        costs, gap = period_costs(statement.costs, period)
        if gap:
            return Dataset(version, gaps=(gap,))
        if ({c.category for c in costs} != set(CATEGORIES)
                or any(c.currency != "TWD" or not period.contains(c.at) for c in statement.costs)):
            return Dataset(version, gaps=("期間成本來源不完整或相互衝突。",))
        try:
            splits = [(cost, allocate(cost)) for cost in costs]
        except ValueError:
            return Dataset(version, gaps=("分攤金額或權重無效。",))
        members = defaultdict(dict)
        seen = set()
        for invoice in scoped(state.invoices, tenant):
            snapshot = state.contracts.get((tenant, invoice.contract_id))
            if (not snapshot or not snapshot.accepted or snapshot.customer_id != invoice.customer_id
                    or not snapshot.effective_at or snapshot.effective_at > period.as_of
                    or invoice.created_at > period.as_of or invoice.status == "void"):
                continue
            for line in invoice.lines:
                start = max(snapshot.effective_at, local_date_time(line.service_period_start))
                end = local_date_time(line.service_period_end)
                for stop in (snapshot.terminated_at, snapshot.service_ends_at, snapshot.ended_services.get(line.contract_service_id)):
                    if stop:
                        end = min(end, stop)
                if start > period.as_of or max(start, local_date_time(period.start)) >= min(end, local_date_time(period.end)):
                    continue
                chain = invoice_chain(line)
                if not chain:
                    return Dataset(version, gaps=("服務代碼尚未映射。",))
                seen.add(line.contract_service_id)
                members[chain][invoice.customer_id] = Evidence("M14", "active_contract_service",
                                                              line.contract_service_id, start, version)
        if seen != statement.active_service_ids or set(members) != set(CHAINS):
            return Dataset(version, gaps=("成本清冊與期間有效服務戶未核對。",))
        samples = []
        for chain in CHAINS:
            refs = tuple(members[chain].values()) + tuple(c.evidence for c, split in splits if chain in split)
            amount = sum((split.get(chain, ZERO) for _, split in splits), ZERO)
            samples.append(Sample(chain, max(local_date_time(period.start), min(c.at for c in costs)),
                                  amount, Decimal(len(members[chain])), refs, chain, detail_roles=FINANCE))
        return Dataset(version, tuple(samples))

    def economy(self, tenant: str, period: Period) -> EconomyInput:
        statement = self._statement(tenant, period)
        result = self._read(tenant, "M14", lambda state: self._ledger(state, tenant, period, statement, self.policy_approved))
        return result if result is not None else EconomyInput((), (), ("M14 財務來源尚未提供。",), frozenset())

    @staticmethod
    def _ledger(state, tenant, period, statement, policy_approved):
        rows = []
        # `_unit_cost` already withholds and reports POLICY_GAP by itself
        # when `policy_approved` is false, so this reuses the exact same
        # gate economics relies on -- no separate policy check here.
        gaps = list(ModuleFacts._unit_cost(state, tenant, period, statement, policy_approved).gaps) if statement else ["尚缺同期間成本及有效服務戶清冊。"]
        invoices = {}
        services = {}
        payments = {}
        # Provider timestamps may be backdated. Only the committed outbox
        # fact proves that the platform knew of the receipt at this cutoff.
        confirmations = {(event.event_type, event.aggregate_id) for event in scoped(state.outbox, tenant)
                         if event.occurred_at <= period.as_of}
        for invoice in scoped(state.invoices, tenant):
            if invoice.created_at > period.as_of or invoice.status == "void":
                continue
            chains = set()
            for line in invoice.lines:
                chain = invoice_chain(line)
                key = (invoice.contract_id, line.contract_service_id)
                if services.setdefault(key, chain) != chain:
                    gaps.append("契約服務對應多條服務鏈。")
                    services[key] = None
                chains.add(chain)
            invoices[(invoice.id, invoice.customer_id)] = next(iter(chains)) if len(chains) == 1 else None
        for item in scoped(state.invoices, tenant):
            at = local_date_time(item.invoice_date)
            if item.created_at <= period.as_of and period.contains(at) and item.status != "void":
                rows.append(LedgerRow("receivable", item.id, at, item.total_amount, item.currency, record("M14", "invoice", item),
                                      invoices.get((item.id, item.customer_id))))
        for item in scoped(state.payments, tenant):
            payments[item.id] = invoices.get((item.invoice_id, item.customer_id))
            if (item.paid_at and period.contains(item.paid_at)
                    and ("finance.payment_confirmed", item.id) in confirmations):
                rows.append(LedgerRow("collected", item.id, item.paid_at, item.amount, item.currency,
                                      record("M14", "confirmed_payment", item, item.paid_at), payments[item.id]))
        for item in scoped(state.settlements, tenant):
            if item.created_at <= period.as_of and period.contains(item.settled_at):
                ref = record("M14", "settlement", item, item.settled_at)
                rows.append(LedgerRow("settled", item.id, item.settled_at, item.net_amount, item.currency, ref, payments.get(item.payment_id)))
                rows.append(LedgerRow("psp_fee", item.id, item.settled_at, item.fee_amount, item.currency, ref, payments.get(item.payment_id)))
        for item in scoped(state.revenue_recognitions, tenant):
            if period.contains(item.recognized_at):
                rows.append(LedgerRow("recognized", item.id, item.recognized_at, item.untaxed_amount, item.currency,
                                      Evidence("M14", "posted_revenue", item.id, item.recognized_at, item.policy_version,
                                               "/finance/revenue", FINANCE),
                                      services.get((item.contract_id, item.contract_service_id))))
        for item in scoped(state.refunds, tenant):
            if (item.confirmed_at and item.approved_amount is not None and period.contains(item.confirmed_at)
                    and ("finance.refund_confirmed", item.id) in confirmations):
                rows.append(LedgerRow("refunded", item.id, item.confirmed_at, item.approved_amount, item.currency,
                                      record("M14", "confirmed_refund", item, item.confirmed_at,
                                             link=f"/finance/refunds/{item.id}", roles=frozenset({"finance_operator"})),
                                      payments.get(item.original_payment_id)))
        incomplete = any(batch.status in {"rejected", "exceptions"} and batch.created_at <= period.as_of
                         and period.contains(local_date_time(batch.settlement_date)) for batch in scoped(state.settlement_imports, tenant))
        complete = {"receivable", "collected", "recognized", "refunded"}
        if incomplete:
            gaps.append("結算批次仍有差異，入帳淨額及費用等待完整核對。")
        elif any(row.kind == "settled" for row in rows):
            complete.update({"settled", "psp_fee"})
        close_state = ("synthetic_cost_statement" if policy_approved else "awaiting_policy_approval") if statement else None
        return EconomyInput(tuple(rows), statement.costs if statement and not gaps else (), tuple(gaps),
                            frozenset(complete), close_state)

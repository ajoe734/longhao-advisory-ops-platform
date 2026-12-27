"""Read-only adapters for the actual module stores bound in SyntheticWorld."""
from __future__ import annotations

import hashlib
import math
import threading
from collections import OrderedDict, defaultdict
from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any, Callable
from uuid import UUID

from longhao_platform.types import Principal

from .cost_statement_port import CostStatementPort, SyntheticWorldCostStatementPort, matches
from .domain import (
    CHAINS, DEFAULT_POLICY, DELIVERY, FINANCE,
    FORBIDDEN_CUSTOMER_RESULT_MODULES, FORBIDDEN_CUSTOMER_RESULT_RESOURCES,
    TAIPEI, VERIFIED_CUSTOMER_RESULT_MODULES, VERIFIED_CUSTOMER_RESULT_RESOURCES, ZERO,
    AnalyticsPolicy, CostStatement, CustomerResultPort, CustomerResultSnapshot,
    Dataset, EconomyInput, Evidence, ForecastPort, ForecastSnapshot,
    LedgerRow, Period, Sample, decimal_wire, is_valid_currency, is_valid_evidence_version,
    local_date_time, try_decimal_wire,
)

from .portfolio import decisions, matching

SERVICE_CHAIN = {
    "model_signal_subscription": "online_model",
    "online": "online_model",
    "STANDARD_ADVISORY": "standard_advisory",
    "standard": "standard_advisory",
    "GUIDED_ADVISORY": "guided_member",
    "dedicated_member_portfolio": "guided_member",
    "guided": "guided_member",
}

CRM_FAILURES = frozenset({"declined", "unsuitable", "application_failed"})
CRM_CONTACT_OUTCOMES = frozenset({"contacted", "unreachable", "interested", "deferred", "applying"})
M13_CASE_STATES = frozenset({
    "new", "triaged", "assigned", "waiting_customer", "waiting_internal", "resolved", "closed", "reopened",
})
M13_DETERMINISTIC_AUDIT_STATES = {
    "create_service_case": "new",
    "resolve_service_case": "resolved",
    "reopen_service_case": "reopened",
    "close_service_case": "closed",
    "triage_service_case": "triaged",
}
M13_READ_ONLY_AUDIT_ACTIONS = frozenset({
    "get_service_case",
    "list_service_cases",
    "list_case_interactions",
    "list_case_responses",
    "get_annual_review",
    "get_service_costs",
    "list_service_fulfillments",
})
M13_RECEIPT_CASE_OPS = frozenset({
    "create_service_case",
    "assign_service_case",
    "escalate_service_case",
    "resolve_service_case",
    "reopen_service_case",
    "close_service_case",
    "triage_service_case",
})
_UNKNOWN_STATE = object()


def _service_chain_for(service_code: str | None, total_amount: Decimal | None = None) -> str | None:
    if not service_code:
        return None
    # CRM's demo online offer and the standard UC04 plan share a service
    # code. Require the fixed quote to disambiguate those two synthetic terms.
    if service_code == "RESEARCH_ACCESS":
        if total_amount is None:
            return None
        from modules.crm.synthetic_sources import OFFERS
        from modules.subscriptions.service import PLANS

        return {Decimal(OFFERS["online"].amount): "online_model",
                Decimal(PLANS["standard_member"].amount): "standard_advisory"}.get(total_amount)
    return SERVICE_CHAIN.get(service_code)


def invoice_chain(line):
    return _service_chain_for(line.service_code, line.untaxed_amount + line.tax_amount)


MISSING = {
    "same_source_upgrade_rate": "沒有可核對的來源規則與成熟升級指派。",
    "rule_conversion_rate": "沒有可核對的規則版本與成熟有效候選。",
    "service_cost_per_customer": "尚缺完整成本清冊及可核對的同期有效服務戶。",
}

POLICY_GAP = "正式成本來源尚未取得核定分攤政策，成本與淨貢獻均維持未知。"
PAYMENT_CONFIRMATION_GAP = "收款紀錄缺少截止前有效外部確認事件，收款金額待核對。"
REFUND_CONFIRMATION_GAP = "退款紀錄缺少截止前有效外部確認事件，退款及相關認列沖回待核對。"
OBLIGATION_CORRECTION_GAP = "年度回顧義務更正缺少截止前有效 M13 收件證明，分母待核對。"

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


def _parse_m13_iso(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.utcoffset() is not None else None


def _m13_action_name(action: str) -> str:
    return action[4:] if action.startswith("m13.") else action


def _verified_annual_review_corrections(state, tenant: str, case) -> list[tuple[datetime, int, str, Any]] | None:
    """Validate M13 inbox receipts for an annual review's obligation corrections.

    Returns a version-sorted list of ``(applied_at, version, event_id, obligation)``,
    or ``None`` if any required inbox proof is missing or inconsistent.
    """
    review = case.annual_review
    if review is None:
        return []
    orig = review.original
    if (orig is None or orig.tenant_id != tenant
            or type(orig.version) is not int or orig.version < 1
            or not isinstance(orig.due_at, datetime) or orig.due_at.utcoffset() is None):
        return None
    if not review.corrections:
        return []
    inbox = getattr(state, "inbox", {})
    orig_receipt = inbox.get((tenant, "M13", "M02", review.event_id))
    if (orig_receipt is None
            or orig_receipt.tenant_id != tenant
            or orig_receipt.consumer != "M13"
            or orig_receipt.producer != "M02"
            or orig_receipt.event_id != review.event_id
            or orig_receipt.event_type != "contract.annual_review_due"
            or orig_receipt.aggregate_id != orig.obligation_id
            or orig_receipt.sequence_no != orig.version
            or orig_receipt.status != "applied"
            or orig_receipt.result_code != "opened"
            or not isinstance(orig_receipt.applied_at, datetime)
            or orig_receipt.applied_at.utcoffset() is None
            or orig_receipt.applied_at != case.created_at):
        return None

    seen_event_ids: set[str] = {review.event_id}
    seen_versions: set[int] = {orig.version}
    entries: list[tuple[str, Any]] = []
    for entry in review.corrections:
        if not isinstance(entry, tuple) or len(entry) != 2:
            return None
        corr_event_id, corr_fact = entry
        if (not isinstance(corr_event_id, str) or not corr_event_id.strip()
                or corr_event_id in seen_event_ids
                or corr_fact is None
                or type(corr_fact.version) is not int or corr_fact.version <= orig.version
                or corr_fact.version in seen_versions
                or not isinstance(corr_fact.due_at, datetime) or corr_fact.due_at.utcoffset() is None
                or corr_fact.key != orig.key
                or corr_fact.customer_id != orig.customer_id
                or corr_fact.contract_service_id != orig.contract_service_id
                or corr_fact.entitlement_id != orig.entitlement_id
                or not isinstance(corr_fact.correction_reason, str) or not corr_fact.correction_reason.strip()):
            return None
        seen_event_ids.add(corr_event_id)
        seen_versions.add(corr_fact.version)
        entries.append((corr_event_id, corr_fact))

    entries.sort(key=lambda pair: pair[1].version)
    verified: list[tuple[datetime, int, str, Any]] = []
    prev_applied_at = case.created_at
    for corr_event_id, corr_fact in entries:
        receipt = inbox.get((tenant, "M13", "M02", corr_event_id))
        if (receipt is None
                or receipt.tenant_id != tenant
                or receipt.consumer != "M13"
                or receipt.producer != "M02"
                or receipt.event_id != corr_event_id
                or receipt.event_type != "contract.annual_review_due"
                or receipt.aggregate_id != orig.obligation_id
                or receipt.sequence_no != corr_fact.version
                or receipt.status != "applied"
                or receipt.result_code != "corrected"
                or not isinstance(receipt.applied_at, datetime)
                or receipt.applied_at.utcoffset() is None
                or not prev_applied_at <= receipt.applied_at <= case.updated_at):
            return None
        prev_applied_at = receipt.applied_at
        verified.append((receipt.applied_at, corr_fact.version, corr_event_id, corr_fact))
    return verified


def _annual_review_obligation_at_cutoff(
    state, tenant: str, case, cutoff: datetime,
) -> tuple[Any | None, tuple[str, datetime] | None, bool]:
    """Select the annual review obligation active at cutoff using verified M13 inbox proofs."""
    verified = _verified_annual_review_corrections(state, tenant, case)
    if verified is None:
        return None, None, False
    effective = case.annual_review.original
    proof: tuple[str, datetime] | None = None
    for applied_at, _ver, corr_event_id, corr_fact in verified:
        if applied_at <= cutoff:
            effective = corr_fact
            proof = (corr_event_id, applied_at)
        else:
            break
    return effective, proof, True


def _m13_case_at_cutoff(state, tenant: str, item, cutoff: datetime) -> tuple[int, str | None]:
    """Reconstruct an M13 ServiceCase's (version, status) as of cutoff without leaking later mutations.

    Returns ``None`` for status when the pre-cutoff state cannot be proven from
    verifiable records (missing receipts/history, conflicting evidence, or an
    unaccounted version gap).
    """
    if item.updated_at <= cutoff:
        return item.version, item.status

    observed_versions: set[int] = {1}
    versioned: dict[int, dict[str, Any]] = {
        1: {"ts": item.created_at, "op": "open", "state": "new", "conflict": False},
    }

    def record_versioned(ver: int, ts: datetime, op: str, concrete_state: Any = _UNKNOWN_STATE) -> None:
        if type(ver) is not int or not 1 <= ver < item.version or ts > cutoff:
            return
        observed_versions.add(ver)
        existing = versioned.get(ver)
        if existing is None:
            versioned[ver] = {
                "ts": ts,
                "op": op,
                "state": concrete_state,
                "conflict": False,
            }
            return
        if ts < existing["ts"]:
            existing["ts"] = ts
        if op not in {"unknown", "open"} and existing["op"] in {"unknown", "open"}:
            existing["op"] = op
        if concrete_state is _UNKNOWN_STATE:
            return
        if concrete_state is None:
            if existing["state"] is _UNKNOWN_STATE:
                existing["state"] = None
            return
        if existing["state"] is _UNKNOWN_STATE:
            existing["state"] = concrete_state
        elif existing["state"] is None:
            # Receipt/deterministic proof resolves an earlier unknown marker from audit/outbox.
            existing["state"] = concrete_state
        elif existing["state"] != concrete_state:
            existing["conflict"] = True
            existing["state"] = None

    for rec in getattr(state, "idempotency", {}).values():
        if (rec.tenant_id != tenant or rec.error is not None
                or rec.response_status not in {200, 201}
                or not isinstance(rec.response_value, dict)):
            continue
        val = rec.response_value
        if rec.operation in M13_RECEIPT_CASE_OPS:
            if val.get("id") != item.id or val.get("tenant_id") != tenant:
                continue
            ver = val.get("version")
            st = val.get("state")
            if type(ver) is not int or not 1 <= ver < item.version or st not in M13_CASE_STATES:
                continue
            ts = _parse_m13_iso(val.get("updated_at")) or rec.completed_at
            if isinstance(ts, datetime) and ts.utcoffset() is not None and item.created_at <= ts <= item.updated_at and ts <= cutoff:
                record_versioned(ver, ts, rec.operation, st)
        elif rec.operation == "update_annual_review":
            if val.get("case_id") != item.id:
                continue
            ver = val.get("version")
            st = val.get("case_state")
            if type(ver) is not int or not 2 <= ver < item.version or st not in {"assigned", "waiting_customer"}:
                continue
            hist = val.get("history")
            last_recorded = (
                _parse_m13_iso(hist[-1].get("recorded_at"))
                if isinstance(hist, list) and hist and isinstance(hist[-1], dict)
                else None
            )
            ts = last_recorded or rec.completed_at
            if isinstance(ts, datetime) and ts.utcoffset() is not None and item.created_at <= ts <= item.updated_at and ts <= cutoff:
                record_versioned(ver, ts, "update_annual_review", st)
        elif rec.operation == "receive_annual_review_due":
            if val.get("case_id") != item.id:
                continue
            ver = val.get("version")
            if type(ver) is not int or not 1 <= ver < item.version:
                continue
            ts = rec.completed_at
            if isinstance(ts, datetime) and ts.utcoffset() is not None and item.created_at <= ts <= item.updated_at and ts <= cutoff:
                observed_versions.add(ver)

    for ev in scoped(getattr(state, "outbox", {}), tenant):
        if ev.aggregate_type != "service_case" or ev.aggregate_id != item.id or ev.occurred_at > cutoff:
            continue
        ver = ev.aggregate_version
        if type(ver) is not int or not 1 <= ver < item.version:
            continue
        observed_versions.add(ver)
        if ev.event_type == "support.case_opened":
            record_versioned(ver, ev.occurred_at, "create_service_case", "new")
        elif ev.event_type == "support.case_resolved":
            record_versioned(ver, ev.occurred_at, "resolve_service_case", "resolved")
        elif ev.event_type == "support.case_escalated":
            record_versioned(ver, ev.occurred_at, "escalate_service_case", _UNKNOWN_STATE)

    audit_events = [
        ev for ev in getattr(state, "audit_events", ())
        if (ev.tenant_id == tenant and ev.aggregate_type == "service_case"
            and ev.aggregate_id == item.id and ev.result == "succeeded")
    ]
    review_step_state_by_ver: dict[int, str] = {}
    if item.annual_review is not None:
        all_review_audits = sorted(
            (ev for ev in audit_events
             if _m13_action_name(ev.action) == "update_annual_review"
             and type(ev.aggregate_version) is int),
            key=lambda ev: (ev.aggregate_version, ev.recorded_at, ev.id),
        )
        review_steps = [
            step for step in item.annual_review.history
            if step.action in {"scheduled", "rescheduled", "no_response"}
        ]
        if (len(all_review_audits) == len(review_steps)
                and all(abs((aud.recorded_at - step.recorded_at).total_seconds()) <= 1
                        for aud, step in zip(all_review_audits, review_steps))):
            for aud, step in zip(all_review_audits, review_steps):
                review_step_state_by_ver[aud.aggregate_version] = (
                    "waiting_customer" if step.action == "no_response" else "assigned"
                )

    unverified_correction_audit_versions: set[int] = set()
    for ev in audit_events:
        if ev.recorded_at > cutoff:
            continue
        ver = ev.aggregate_version
        if type(ver) is not int or not 1 <= ver < item.version:
            continue
        observed_versions.add(ver)
        op = _m13_action_name(ev.action)
        if op in M13_READ_ONLY_AUDIT_ACTIONS:
            continue
        if op == "receive_annual_review_due":
            if ver == 1:
                record_versioned(1, ev.recorded_at, op, "new")
            else:
                unverified_correction_audit_versions.add(ver)
        elif op in M13_DETERMINISTIC_AUDIT_STATES:
            record_versioned(ver, ev.recorded_at, op, M13_DETERMINISTIC_AUDIT_STATES[op])
        elif op == "update_annual_review":
            paired_state = review_step_state_by_ver.get(ver, _UNKNOWN_STATE)
            record_versioned(ver, ev.recorded_at, op, paired_state)
        elif op in {"escalate_service_case", "assign_service_case"}:
            record_versioned(ver, ev.recorded_at, op, _UNKNOWN_STATE)
        else:
            record_versioned(ver, ev.recorded_at, op, _UNKNOWN_STATE)

    unversioned_events: list[tuple[datetime, int, str, Any]] = []
    for ev in scoped(getattr(state, "sla_events", {}), tenant):
        if ev.case_id != item.id or ev.occurred_at > cutoff:
            continue
        if ev.action in {"met", "breached"}:
            if not any(e["op"] == "resolve_service_case" and e["ts"] == ev.occurred_at for e in versioned.values()):
                unversioned_events.append((ev.occurred_at, 2, "resolve_service_case", "resolved"))
        elif ev.action == "reopened":
            if not any(e["op"] == "reopen_service_case" and e["ts"] == ev.occurred_at for e in versioned.values()):
                unversioned_events.append((ev.occurred_at, 3, "reopen_service_case", "reopened"))
        elif ev.action == "escalated":
            if not any(e["op"] == "escalate_service_case" and e["ts"] == ev.occurred_at for e in versioned.values()):
                unversioned_events.append((ev.occurred_at, 1, "escalate_service_case", _UNKNOWN_STATE))
    for res in scoped(getattr(state, "case_resolutions", {}), tenant):
        if res.case_id != item.id or res.resolved_at > cutoff:
            continue
        if (not any(e["state"] == "resolved" and e["ts"] == res.resolved_at for e in versioned.values())
                and not any(st == "resolved" and ts == res.resolved_at for ts, _, _, st in unversioned_events)):
            unversioned_events.append((res.resolved_at, 2, "resolve_service_case", "resolved"))
    if item.annual_review is not None:
        for step in item.annual_review.history:
            if step.recorded_at > cutoff:
                continue
            if step.action == "declined":
                if (not any(e["state"] == "resolved" and e["ts"] == step.recorded_at for e in versioned.values())
                        and not any(st == "resolved" and ts == step.recorded_at for ts, _, _, st in unversioned_events)):
                    unversioned_events.append((step.recorded_at, 2, "resolve_service_case", "resolved"))
            elif step.action in {"scheduled", "rescheduled", "no_response"}:
                st = "waiting_customer" if step.action == "no_response" else "assigned"
                if not any(e["op"] == "update_annual_review" and isinstance(e["state"], str) and e["ts"] == step.recorded_at
                           for e in versioned.values()):
                    if not any(e["op"] == "update_annual_review" and e["ts"] == step.recorded_at for e in versioned.values()):
                        unversioned_events.append((step.recorded_at, 2, "update_annual_review", st))

    interactions_pre = sum(
        1 for row in scoped(getattr(state, "interactions", {}), tenant)
        if row.case_id == item.id and row.created_at <= cutoff
    )
    dispatches_pre = sum(
        1 for row in scoped(getattr(state, "response_dispatches", {}), tenant)
        if row.case_id == item.id and row.created_at <= cutoff
    )
    fulfillments_pre = sum(
        1 for row in scoped(getattr(state, "fulfillments", {}), tenant)
        if row.case_id == item.id and row.recorded_at <= cutoff
    )
    if item.annual_review is not None:
        verified_corrs = _verified_annual_review_corrections(state, tenant, item)
        if verified_corrs is not None:
            corrections_pre = sum(1 for applied_at, *_ in verified_corrs if applied_at <= cutoff)
        else:
            raw_corrs = item.annual_review.corrections or ()
            corrections_pre = min(len(raw_corrs), len(unverified_correction_audit_versions - set(versioned)))
    else:
        corrections_pre = 0

    mutating_versioned_count = sum(1 for v in versioned if v > 1)
    counted_ver = (
        1 + mutating_versioned_count + len(unversioned_events)
        + interactions_pre + dispatches_pre + fulfillments_pre + corrections_pre
    )
    max_observed = max(observed_versions)
    ver_at_cutoff = max(1, min(item.version - 1, max(max_observed, counted_ver)))

    has_capability = (item.category in {"research_question", "complaint"} or item.annual_review is not None)
    ordered_versioned = sorted(versioned.items(), key=lambda pair: pair[0])
    ordered_unversioned = sorted(unversioned_events, key=lambda row: (row[0], row[1], row[2]))

    status: str | None = "new"
    vi = ui = 0
    while vi < len(ordered_versioned) or ui < len(ordered_unversioned):
        take_unv = False
        if ui < len(ordered_unversioned):
            if vi >= len(ordered_versioned):
                take_unv = True
            else:
                u_ts, u_prio, _, _ = ordered_unversioned[ui]
                v_ts = ordered_versioned[vi][1]["ts"]
                if u_ts < v_ts or (u_ts == v_ts and u_prio <= 0):
                    take_unv = True
        if take_unv:
            _, _, op, st = ordered_unversioned[ui]
            conflict = False
            ui += 1
        else:
            _, entry = ordered_versioned[vi]
            op, st, conflict = entry["op"], entry["state"], entry["conflict"]
            vi += 1

        if conflict:
            status = None
        elif st is not _UNKNOWN_STATE:
            status = st
        elif op == "assign_service_case":
            if has_capability or status in {"new", "triaged"}:
                status = "assigned"
        else:
            status = None

    if counted_ver < ver_at_cutoff:
        top = versioned.get(ver_at_cutoff)
        has_direct_proof = (
            top is not None
            and not top["conflict"]
            and isinstance(top["state"], str)
            and not any(u_ts > top["ts"] for u_ts, _, _, _ in ordered_unversioned)
        )
        if not has_direct_proof:
            status = None

    return ver_at_cutoff, status


def _retention_entitlement_timeline(state, item, milestone: datetime, cutoff: datetime, events):
    """Validate M02 entitlement lifecycle events and return (version_at_as_of, state_at_start, state_at_milestone).

    Returns None when evidence is missing, inconsistent, or never activated.
    """
    from modules.contracts_entitlements.domain import wire_time

    if not events or len(events) != item.version - 1:
        return None
    previous = item.created_at
    version_at_as_of = None
    state_at_start = "locked"
    state_at_milestone = "locked"
    activated_ever = False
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
                or (status != "suspended" and payload.get("valid_until") != wire_time(item.valid_until))
                or not decision or decision.id != decision_id or decision.tenant_id != item.tenant_id
                or decision.contract_id != item.contract_id or item.id not in decision.entitlement_ids
                or decision.decided_at != event.occurred_at):
            return None
        previous = event.occurred_at
        if status == "active":
            activated_ever = True
        if previous <= cutoff:
            version_at_as_of = event.aggregate_version
        if previous <= item.valid_from and previous <= cutoff:
            state_at_start = status
        if previous <= milestone and previous <= cutoff:
            state_at_milestone = status
    if not activated_ever or previous != item.updated_at or status != item.status or version_at_as_of is None:
        return None
    return version_at_as_of, state_at_start, state_at_milestone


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


def _prior_conversion_version(state, tenant, win, events, *, expected_kind: str | None = None):
    # M10 mutates the conversion in place. A refund increments the approved
    # version once, leaving decision_at and the converted opportunity intact.
    opportunity = state.opportunities.get((tenant, win.opportunity_id))
    if (win.version < 3 or state.conversions.get((tenant, win.id)) is not win
            or not opportunity or opportunity.tenant_id != tenant or opportunity.id != win.opportunity_id
            or opportunity.customer_id != win.customer_id
            or (expected_kind is not None and opportunity.kind != expected_kind)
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

    def __init__(
        self,
        world: Callable[[], Any],
        store=None,
        cost_statement_source: CostStatementPort | None = None,
        *,
        policy: AnalyticsPolicy = DEFAULT_POLICY,
        customer_result_source: CustomerResultPort | None = None,
        forecast_source: ForecastPort | None = None,
    ):
        self.store = store
        self.world = world
        self.policy = policy
        self.customer_result_source = customer_result_source
        self.forecast_source = forecast_source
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
            def _read_m02_renewal(state):
                entitlements = _expiring_entitlements(state, tenant, period)
                m02_services: dict[str, tuple[str, str, str | None]] = {}
                for cs in scoped(state.contract_services, tenant):
                    if cs.created_at > period.as_of:
                        continue
                    contract = state.contracts.get((tenant, cs.contract_id))
                    if contract is None or contract.created_at > period.as_of:
                        continue
                    m02_services[cs.id] = (cs.contract_id, contract.customer_id, contract.application_id)
                return entitlements, m02_services

            def _read_m14_renewal_payments(state):
                all_payment_confirmations: dict[str, Any] = {}
                refund_confirmations: dict[str, Any] = {}
                for ev in scoped(state.outbox, tenant):
                    if ev.event_type == "finance.payment_confirmed" and ev.aggregate_type == "payment":
                        if ev.payload.get("payment_id", ev.aggregate_id) != ev.aggregate_id:
                            continue
                        prev = all_payment_confirmations.get(ev.aggregate_id)
                        if prev is None or (ev.occurred_at, ev.aggregate_version, ev.event_id) < (
                            prev.occurred_at, prev.aggregate_version, prev.event_id
                        ):
                            all_payment_confirmations[ev.aggregate_id] = ev
                    elif ev.event_type == "finance.refund_confirmed" and ev.aggregate_type == "refund":
                        if ev.payload.get("refund_id", ev.aggregate_id) != ev.aggregate_id:
                            continue
                        prev = refund_confirmations.get(ev.aggregate_id)
                        if prev is None or (ev.occurred_at, ev.aggregate_version, ev.event_id) < (
                            prev.occurred_at, prev.aggregate_version, prev.event_id
                        ):
                            refund_confirmations[ev.aggregate_id] = ev
                refunded_payment_ids: set[str] = set()
                future_refunded_payment_ids: set[str] = set()
                for ev in refund_confirmations.values():
                    orig_pid = ev.payload.get("original_payment_id")
                    if isinstance(orig_pid, str) and orig_pid:
                        if ev.occurred_at <= period.as_of:
                            refunded_payment_ids.add(orig_pid)
                        else:
                            future_refunded_payment_ids.add(orig_pid)
                for r in scoped(getattr(state, "refunds", {}), tenant):
                    if r.status not in {"confirmed", "accounting_adjusted", "closed"}:
                        continue
                    rev = refund_confirmations.get(r.id)
                    if rev is not None:
                        if rev.occurred_at <= period.as_of:
                            refunded_payment_ids.add(r.original_payment_id)
                        else:
                            future_refunded_payment_ids.add(r.original_payment_id)
                    elif r.confirmed_at is not None and r.confirmed_at <= period.as_of and r.updated_at <= period.as_of:
                        refunded_payment_ids.add(r.original_payment_id)
                    elif r.updated_at > period.as_of:
                        future_refunded_payment_ids.add(r.original_payment_id)
                invoice_records: dict[str, dict[str, Any]] = {}
                invoices_by_service: dict[str, set[str]] = defaultdict(set)
                for inv in scoped(state.invoices, tenant):
                    if inv.created_at > period.as_of or inv.status == "void":
                        continue
                    lines = list(inv.lines)
                    lines_valid = bool(lines) and all(
                        line.untaxed_amount >= ZERO and line.tax_amount >= ZERO for line in lines
                    )
                    service_ids = frozenset(line.contract_service_id for line in lines)
                    invoice_records[inv.id] = {
                        "id": inv.id,
                        "customer_id": inv.customer_id,
                        "contract_id": inv.contract_id,
                        "currency": inv.currency,
                        "status": inv.status,
                        "paid_amount": inv.paid_amount,
                        "untaxed_amount": inv.untaxed_amount,
                        "tax_amount": inv.tax_amount,
                        "total_amount": inv.total_amount,
                        "service_ids": service_ids,
                        "lines_valid": lines_valid,
                        "created_at": inv.created_at,
                        "version": inv.version,
                    }
                    for sid in service_ids:
                        invoices_by_service[sid].add(inv.id)
                confirmed_by_id: dict[str, dict[str, Any]] = {}
                confirmed_by_inv: dict[str, list[dict[str, Any]]] = defaultdict(list)
                dirty_invoices: set[str] = set()
                orphan_app_payments: set[tuple[str, str]] = set()
                for p in scoped(state.payments, tenant):
                    if p.created_at > period.as_of:
                        continue
                    ev = all_payment_confirmations.get(p.id)
                    if ev is not None and ev.occurred_at > period.as_of:
                        continue
                    if p.status == "disputed" and p.updated_at <= period.as_of:
                        if p.invoice_id:
                            dirty_invoices.add(p.invoice_id)
                        continue
                    if ev is None:
                        if (p.status in {"paid", "refund_pending", "refunded"}
                                and p.paid_at is not None and p.paid_at <= period.as_of
                                and p.updated_at <= period.as_of and p.invoice_id):
                            dirty_invoices.add(p.invoice_id)
                        continue
                    ev_inv = ev.payload.get("invoice_id")
                    ev_app = ev.payload.get("application_id")
                    status_ok_at_cutoff = (
                        p.status in {"paid", "refund_pending"}
                        or (
                            p.status == "disputed"
                            and p.updated_at > period.as_of
                            and p.version > (ev.aggregate_version or 0)
                        )
                        or (
                            p.status == "refunded"
                            and p.id not in refunded_payment_ids
                            and p.updated_at > period.as_of
                            and p.version > (ev.aggregate_version or 0)
                            and p.id in future_refunded_payment_ids
                        )
                    )
                    valid = (
                        status_ok_at_cutoff
                        and p.paid_at is not None
                        and p.paid_at <= period.as_of
                        and is_valid_currency(p.currency)
                        and p.amount > ZERO
                        and p.id not in refunded_payment_ids
                        and ((ev_inv == p.invoice_id) if p.invoice_id else (ev_inv is None))
                        and not (p.application_id and ev_app and ev_app != p.application_id)
                    )
                    if not valid:
                        if p.invoice_id:
                            dirty_invoices.add(p.invoice_id)
                        continue
                    rec = {
                        "id": p.id,
                        "amount": p.amount,
                        "currency": p.currency,
                        "customer_id": p.customer_id,
                        "application_id": p.application_id,
                        "invoice_id": p.invoice_id,
                        "paid_at": p.paid_at,
                        "payment_version": ev.aggregate_version or p.version,
                        "event_id": ev.event_id,
                        "event_occurred_at": ev.occurred_at,
                        "event_version": ev.aggregate_version,
                    }
                    confirmed_by_id[p.id] = rec
                    if p.invoice_id:
                        confirmed_by_inv[p.invoice_id].append(rec)
                    elif p.customer_id and p.application_id:
                        orphan_app_payments.add((p.customer_id, p.application_id))
                return {
                    "payments": confirmed_by_id,
                    "invoices": invoice_records,
                    "invoice_payments": {
                        iid: tuple(sorted(rows, key=lambda r: (r["paid_at"], r["id"])))
                        for iid, rows in confirmed_by_inv.items()
                    },
                    "invoices_by_service": {sid: frozenset(iids) for sid, iids in invoices_by_service.items()},
                    "dirty_invoices": frozenset(dirty_invoices),
                    "orphan_app_payments": frozenset(orphan_app_payments),
                }

            m02_data = self._read(tenant, "M02", _read_m02_renewal)
            if m02_data is None:
                return self._absent("M02")
            entitlements, m02_services = m02_data
            payment_records = self._read(tenant, "M14", _read_m14_renewal_payments) or {}
            return self._read(tenant, "M10", lambda state: self._renewal(
                state, tenant, period, entitlements, self.policy, (m02_services, payment_records))) or self._absent("M10")
        if identifier == "retention_rate":
            return self._read(tenant, "M02", lambda state: self._retention(
                state, tenant, period, self.policy)) or self._absent("M02")
        if identifier == "complaint_rate":
            return self._read(tenant, "M13", lambda state: self._complaints(state, tenant, period)) or self._absent("M13")
        if identifier == "first_contact_resolution_rate":
            return self._read(tenant, "M13", lambda state: self._first_contact_resolution(state, tenant, period)) or self._absent("M13")
        if identifier == "obligation_completion_rate":
            return self._read(tenant, "M13", lambda state: self._obligations(state, tenant, period)) or self._absent("M13")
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
        # Scan all confirmation events first so a post-cutoff confirmation is distinguished
        # from a genuinely missing event at this cutoff.
        all_events: dict[str, Any] = {}
        for event in scoped(state.outbox, tenant):
            if event.event_type != "finance.refund_confirmed":
                continue
            rid = event.payload.get("refund_id") or event.aggregate_id
            if event.aggregate_type == "refund" and rid != event.aggregate_id:
                continue
            prev = all_events.get(rid)
            if prev is None or (event.occurred_at, event.aggregate_version, event.event_id) < (
                prev.occurred_at, prev.aggregate_version, prev.event_id
            ):
                all_events[rid] = event
        approvals: dict[str, Any] = {}
        for row in state.audit_events:
            if (row.tenant_id == tenant and row.aggregate_type == "refund"
                    and row.action == "m14.approve_refund" and row.outcome == "success"
                    and row.occurred_at <= period.as_of):
                prev = approvals.get(row.aggregate_id)
                if prev is None or (row.occurred_at, row.id) < (prev.occurred_at, prev.id):
                    approvals[row.aggregate_id] = row
        rows = []
        gaps = []
        for item in sorted(scoped(state.refunds, tenant), key=lambda r: (r.created_at, r.id)):
            if not period.contains(item.created_at):
                continue
            # Use immutable creation version "1" so later in-place state transitions
            # (approval/execution/confirmation) never rewrite historical snapshots.
            source = Evidence(
                "M14", "refund_request", item.id, item.created_at, "1",
                f"/finance/refunds/{item.id}", frozenset({"finance_operator"}),
            )
            refs = (source,)
            approval = approvals.get(item.id)
            if approval and item.approved_by and item.approved_by == approval.actor_id:
                refs += (Evidence("M14", "refund_approval", approval.id, approval.occurred_at, "1"),)
            event = all_events.get(item.id)
            confirmed = item.confirmed_at
            if event is not None:
                if event.occurred_at > period.as_of:
                    rows.append(Sample(item.id, item.created_at, ZERO, ZERO, refs, state="pending"))
                elif confirmed is None or confirmed < item.created_at or confirmed > period.as_of:
                    gaps.append("退款完成時間或外部確認事件待核對。")
                    rows.append(Sample(item.id, item.created_at, ZERO, ZERO, refs, state="pending"))
                else:
                    evidence = Evidence(
                        "M14", "finance.refund_confirmed", event.event_id,
                        event.occurred_at, str(event.aggregate_version or 1),
                    )
                    rows.append(Sample(item.id, item.created_at, mins(item.created_at, confirmed), Decimal(1), (*refs, evidence)))
            elif confirmed is not None and confirmed <= period.as_of:
                gaps.append("退款完成時間或外部確認事件待核對。")
                rows.append(Sample(item.id, item.created_at, ZERO, ZERO, refs, state="pending"))
            elif item.status in {"rejected", "failed"} and item.updated_at <= period.as_of:
                rows.append(Sample(item.id, item.created_at, ZERO, ZERO, refs, state="excluded"))
            else:
                rows.append(Sample(item.id, item.created_at, ZERO, ZERO, refs, state="pending"))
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
        reversed_wins = defaultdict(list)
        historical = set()
        for decision in scoped(state.conversions, tenant):
            if not decision.decision_at or decision.decision_at > period.as_of:
                continue
            if decision.decision_status == "approved":
                wins[decision.opportunity_id].append(decision)
            elif decision.decision_status == "reversed":
                if period.as_of < decision.updated_at:
                    historical.add(decision.id)
                    wins[decision.opportunity_id].append(decision)
                else:
                    reversed_wins[decision.opportunity_id].append(decision)
        events = defaultdict(list)
        all_reversed_ids = historical | {row.id for rows_list in reversed_wins.values() for row in rows_list}
        if all_reversed_ids:
            for event in scoped(state.outbox, tenant):
                if (event.event_type == "crm.conversion_decided" and event.aggregate_type == "conversion"
                        and event.aggregate_id in all_reversed_ids):
                    events[event.aggregate_id, event.aggregate_version].append(event)
        change_receipts = defaultdict(list)
        for receipt in getattr(state, "idempotency", {}).values():
            if (receipt.tenant_id != tenant or receipt.operation != "change_crm_source_case"
                    or receipt.error is not None or receipt.response_status != 200
                    or receipt.completed_at > period.as_of
                    or not isinstance(receipt.response_value, dict)):
                continue
            opp_obj = receipt.response_value.get("opportunity")
            if not isinstance(opp_obj, dict):
                continue
            opp_id = opp_obj.get("id")
            opp_ver = opp_obj.get("version")
            opp_updated_raw = opp_obj.get("updated_at")
            if (not isinstance(opp_id, str) or not opp_id
                    or opp_obj.get("tenant_id") != tenant
                    or not isinstance(opp_ver, int) or isinstance(opp_ver, bool) or opp_ver < 1
                    or (receipt.aggregate_version is not None and receipt.aggregate_version != opp_ver)
                    or not isinstance(opp_updated_raw, str) or not opp_updated_raw):
                continue
            try:
                opp_updated = datetime.fromisoformat(opp_updated_raw.replace("Z", "+00:00"))
            except ValueError:
                continue
            if opp_updated.tzinfo is None or opp_updated > period.as_of:
                continue
            change_receipts[opp_id].append((
                opp_ver, opp_updated, receipt.completed_at, receipt.key,
                opp_obj.get("customer_id"), receipt.response_value,
            ))
        activities_by_opp = defaultdict(list)
        for act in scoped(getattr(state, "activities", {}), tenant):
            if act.occurred_at <= period.as_of and act.created_at <= period.as_of:
                activities_by_opp[act.opportunity_id].append(act)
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
            rule_version = f"{source}@{number}.{rule.revision}"
            refs = [Evidence("M10", "source_generation", run.id, at, rule_version),
                    Evidence("M10", "source_assignment", key, at, assignment.offer.version,
                             link=f"/crm/opportunities/{key}", link_roles=frozenset({"sales_supervisor"}))]
            mature = assignment.mature_at <= period.as_of
            approved_refs = []
            for row in wins[key]:
                if not (row.customer_id == signal.customer_id
                        and at <= row.decision_at <= min(period.as_of, assignment.mature_at)):
                    continue
                version = row.version
                if row.decision_status == "reversed":
                    version = _prior_conversion_version(state, tenant, row, events)
                    if version is None:
                        gaps.add("無法核對截止時的轉換核准與沖回證據，無法比較。")
                        continue
                approved_refs.append(Evidence("M10", "approved_conversion", row.id, row.decision_at, str(version)))
            refs.extend(sorted(approved_refs, key=lambda ref: ref.id))
            qualifying_refunds = sorted(
                (row for row in reversed_wins[key]
                 if row.customer_id == signal.customer_id and at <= row.decision_at <= period.as_of
                 and row.updated_at <= period.as_of),
                key=lambda r: r.id,
            )
            has_refund = bool(qualifying_refunds)
            if not approved_refs and qualifying_refunds:
                for row in qualifying_refunds:
                    refs.append(Evidence("M10", "reversed_conversion", row.id, row.updated_at, str(row.version)))
                    for ev in events.get((row.id, row.version), ()):
                        if ev.payload.get("decision") == "reversed" and ev.occurred_at <= period.as_of:
                            refs.append(Evidence("M10", "conversion_reversal_event", ev.event_id, ev.occurred_at, str(ev.aggregate_version)))
            if opportunity.updated_at <= period.as_of:
                as_of_failure = (
                    assignment.failure_reason
                    if (assignment.failed_at is None or assignment.failed_at <= period.as_of)
                    else None
                )
                as_of_outcome = assignment.outcome
            else:
                past_receipts = [
                    r for r in change_receipts.get(key, ())
                    if r[4] == signal.customer_id and r[0] <= opportunity.version and at <= r[1] <= opportunity.updated_at
                ]
                if past_receipts:
                    latest = max(past_receipts, key=lambda r: (r[0], r[1], r[2], r[3]))
                    as_of_failure = latest[5].get("failure_reason")
                    as_of_outcome = latest[5].get("outcome")
                else:
                    as_of_failure = None
                    as_of_outcome = "assigned"
            if approved_refs:
                outcome = "converted"
            elif has_refund:
                outcome = "refunded"
            elif as_of_failure in CRM_FAILURES:
                outcome = as_of_failure
            elif as_of_outcome in CRM_FAILURES:
                outcome = as_of_outcome
            elif as_of_outcome in CRM_CONTACT_OUTCOMES:
                outcome = as_of_outcome
            elif ((assignment.recommended_at is not None and assignment.recommended_at <= period.as_of)
                  or bool(activities_by_opp.get(key))):
                outcome = "contacted"
            else:
                outcome = "uncontacted"
            chain = _service_chain_for(assignment.offer.service_code, Decimal(assignment.offer.amount))
            context = {
                "owner_id": assignment.owner_id,
                "signal_id": signal.id,
                "condition": signal.condition,
                "segment": signal.segment,
            }
            rows.append(Sample(
                key, at, Decimal(int(mature and bool(approved_refs))), Decimal(int(mature)),
                tuple(refs), group, "observed" if mature else "pending",
                minimum_sample=rule.settings.minimum_sample,
                outcome=outcome, context=context,
                source_code=source, service_chain=chain, rule_version=rule_version,
            ))
        return Dataset("m10-source-generation-v1", tuple(rows), tuple(sorted(gaps)))

    @staticmethod
    def _renewal(state, tenant, period, entitlements, policy: AnalyticsPolicy = DEFAULT_POLICY, actual_prices=None):
        # S05 is the eligibility decision, not the population. Count the
        # expiring M02 entitlement even when no salesperson received a lead.
        service_prices, payment_prices = actual_prices if actual_prices is not None else ({}, {})
        m14_evidence = payment_prices if isinstance(payment_prices, dict) and "payments" in payment_prices else {}
        confirmed_by_id = m14_evidence.get("payments", {})
        invoice_records = m14_evidence.get("invoices", {})
        confirmed_by_inv = m14_evidence.get("invoice_payments", {})
        invoices_by_service = m14_evidence.get("invoices_by_service", {})
        dirty_invoices = m14_evidence.get("dirty_invoices", frozenset())
        orphan_app_payments = m14_evidence.get("orphan_app_payments", frozenset())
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
        reversed_conversions = defaultdict(list)
        all_reversed_ids = set()
        events = defaultdict(list)
        for win in scoped(state.conversions, tenant):
            if win.conversion_kind != "renewal" or not win.decision_at or win.decision_at > period.as_of:
                continue
            if win.decision_status == "reversed":
                all_reversed_ids.add(win.id)
                if period.as_of < win.updated_at:
                    conversions[win.opportunity_id].append(win)
                else:
                    reversed_conversions[win.opportunity_id].append(win)
            elif win.decision_status == "approved":
                conversions[win.opportunity_id].append(win)
        if all_reversed_ids:
            for event in scoped(state.outbox, tenant):
                if (event.event_type == "crm.conversion_decided" and event.aggregate_type == "conversion"
                        and event.aggregate_id in all_reversed_ids):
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
            assigned = [row for row in rows if row.reason == "assigned" and row.opportunity_id]
            original = assigned[0] if len(assigned) == 1 else None
            outcomes = set()
            chosen_row = None
            approved_wins = []
            qualifying_refunds = []
            for row in sorted(rows, key=lambda r: r.signal.id):
                run = state.source_generations[tenant, row.generation_id]
                refs.append(Evidence("M10", "source_generation", run.id, run.generated_at, str(run.rule_number)))
                refs.append(Evidence("M10", "source_decision", row.signal.id, row.evaluated_at, str(row.rule_number)))
                if original and _renewal_replay(state, tenant, original, row):
                    continue
                chosen_row = row
                wins = []
                row_approved = []
                for win in conversions.get(row.opportunity_id, ()):
                    if (not row.opportunity_id or win.customer_id != item.customer_id
                            or win.decision_at < row.evaluated_at):
                        continue
                    w_version = win.version
                    if win.decision_status == "reversed":
                        w_version = _prior_conversion_version(state, tenant, win, events, expected_kind="renewal")
                        if w_version is None:
                            gaps.add("無法核對截止時的續約核准與沖回證據，無法比較。")
                            continue
                    wins.append(Evidence("M10", "approved_renewal", win.id, win.decision_at, str(w_version)))
                    row_approved.append(win)
                refs.extend(sorted(wins, key=lambda ref: ref.id))
                approved_wins.extend(row_approved)
                for rev in sorted(reversed_conversions.get(row.opportunity_id, ()), key=lambda r: r.id):
                    if rev.customer_id == item.customer_id and rev.decision_at >= row.evaluated_at:
                        qualifying_refunds.append(rev)
                outcomes.add((row.rule_number, row.signal.eligible, row.signal.service_restricted,
                              row.opportunity_id, bool(wins)))
            if not approved_wins and qualifying_refunds:
                for rev in qualifying_refunds:
                    refs.append(Evidence("M10", "reversed_conversion", rev.id, rev.updated_at, str(rev.version)))
                    for ev in events.get((rev.id, rev.version), ()):
                        if ev.payload.get("decision") == "reversed" and ev.occurred_at <= period.as_of:
                            refs.append(Evidence("M10", "conversion_reversal_event", ev.event_id, ev.occurred_at, str(ev.aggregate_version)))
            evidence = tuple(dict.fromkeys(refs))
            if len(outcomes) != 1:
                gaps.add("同一到期權益的 S05 可續約判定衝突，無法比較。")
                samples.append(Sample(item.id, at, ZERO, ZERO, evidence, "S05 判定衝突", "diagnostic"))
                continue
            (number, eligible, restricted, opp_id, renewed), = outcomes
            if eligible and not restricted:
                group = f"{item.feature_code}／{at.astimezone(TAIPEI):%Y-%m}／S05@{number}"
                rule = state.source_rules.get((tenant, "S05", number))
                min_sample = 0
                if policy.renewal_minimum_sample_scope == "all_expiring":
                    if rule and rule.status == "approved":
                        min_sample = rule.settings.minimum_sample
                    elif policy.renewal_missing_rule_behavior == "fail_closed":
                        gaps.add("到期續約缺少已核准 S05 規則門檻設定，無法比較。")
                elif policy.renewal_minimum_sample_scope == "assigned_only" and opp_id is not None:
                    if rule and rule.status == "approved":
                        min_sample = rule.settings.minimum_sample
                    elif policy.renewal_missing_rule_behavior == "fail_closed":
                        gaps.add("到期續約缺少已核准 S05 規則門檻設定，無法比較。")
                assignment = state.source_assignments.get((tenant, opp_id)) if opp_id else None
                offer = (chosen_row.offer if chosen_row else None) or (assignment.offer if assignment else None)
                actual_amount: Decimal | None = None
                actual_currency: str | None = None
                price_basis = "unconfigured"
                sample_refs = list(evidence)
                if not renewed:
                    outcome = "refunded" if qualifying_refunds else "lost"
                    price_basis = policy.renewal_list_price_reference if offer else "unconfigured"
                else:
                    if len(approved_wins) != 1:
                        price_basis = "price_conflict"
                    else:
                        win = approved_wins[0]
                        pay = confirmed_by_id.get(win.finance_transaction_ref) if win.finance_transaction_ref else None
                        svc = service_prices.get(win.contract_service_id)
                        if pay is None:
                            price_basis = "actual_price_missing"
                        else:
                            inv_id = pay["invoice_id"]
                            inv = invoice_records.get(inv_id) if inv_id else None
                            inv_payments = confirmed_by_inv.get(inv_id, ()) if inv_id else ()
                            confirmed_total = sum((p["amount"] for p in inv_payments), ZERO)
                            service_ok = True
                            if svc is not None:
                                svc_contract_id, svc_customer_id, svc_application_id = svc
                                service_ok = (
                                    svc_customer_id == win.customer_id
                                    and svc_application_id == win.application_id
                                    and inv is not None
                                    and inv["contract_id"] == svc_contract_id
                                )
                            verified = (
                                inv is not None
                                and inv["lines_valid"]
                                and inv["tax_amount"] == ZERO
                                and inv["total_amount"] > ZERO
                                and inv_id not in dirty_invoices
                                and inv["customer_id"] == win.customer_id == item.customer_id
                                and is_valid_currency(inv["currency"])
                                and inv["currency"] == pay["currency"]
                                and inv["service_ids"] == frozenset({win.contract_service_id})
                                and invoices_by_service.get(win.contract_service_id) == frozenset({inv_id})
                                and bool(win.application_id)
                                and (win.customer_id, win.application_id) not in orphan_app_payments
                                and bool(inv_payments)
                                and any(p["id"] == win.finance_transaction_ref for p in inv_payments)
                                and all(
                                    p["customer_id"] == win.customer_id == item.customer_id
                                    and p["application_id"] == win.application_id
                                    and p["currency"] == inv["currency"]
                                    for p in inv_payments
                                )
                                and confirmed_total == inv["total_amount"]
                                and inv["status"] == "paid"
                                and inv["paid_amount"] >= confirmed_total
                                and service_ok
                            )
                            if not verified:
                                price_basis = "actual_price_unverified"
                            else:
                                actual_amount = confirmed_total
                                actual_currency = inv["currency"]
                                sample_refs.append(Evidence(
                                    "M14", "invoice", inv["id"],
                                    inv["created_at"], str(inv["version"]),
                                ))
                                for p in inv_payments:
                                    sample_refs.append(Evidence(
                                        "M14", "confirmed_payment", p["id"],
                                        p["paid_at"], str(p["payment_version"]),
                                    ))
                                    sample_refs.append(Evidence(
                                        "M14", "finance.payment_confirmed", p["event_id"],
                                        p["event_occurred_at"], str(p["event_version"]),
                                    ))
                    if (policy.renewal_list_price_reference == "offer_amount"
                            and offer is not None and offer.status == "approved"):
                        if actual_amount is not None and actual_currency is not None:
                            if actual_currency != offer.currency:
                                outcome = "renewed"
                                price_basis = "currency_mismatch"
                            else:
                                list_dec = Decimal(offer.amount)
                                price_basis = "offer_amount"
                                if actual_amount == list_dec:
                                    outcome = "renewed_at_list_price"
                                elif actual_amount < list_dec:
                                    outcome = "renewed_discounted"
                                else:
                                    outcome = "renewed"
                        else:
                            outcome = "renewed"
                    else:
                        outcome = "renewed"
                        if actual_amount is not None:
                            price_basis = "unconfigured"
                context = {
                    "owner_id": assignment.owner_id if assignment else None,
                    "signal_id": chosen_row.signal.id if chosen_row else None,
                    "condition": chosen_row.signal.condition if chosen_row else None,
                    "segment": chosen_row.signal.segment if chosen_row else None,
                    "offer_version": offer.version if offer else None,
                    "list_price_amount": offer.amount if offer else None,
                    "actual_price_amount": decimal_wire(actual_amount) if actual_amount is not None else None,
                    "actual_price_currency": actual_currency,
                    "price_basis": price_basis,
                }
                rule_version = f"S05@{number}.{rule.revision}" if rule else f"S05@{number}"
                samples.append(Sample(
                    item.id, at, Decimal(int(renewed)), Decimal(1), tuple(dict.fromkeys(sample_refs)), group,
                    minimum_sample=min_sample, outcome=outcome, context=context,
                    source_code="S05", service_chain=_service_chain_for(item.feature_code),
                    rule_version=rule_version,
                ))
        return Dataset("m02/m10-expiry-s05-v2", tuple(samples), tuple(sorted(gaps)))

    @staticmethod
    def _complaints(state, tenant, period):
        rows = []
        for item in scoped(state.cases, tenant):
            if item.created_at > period.as_of or not period.contains(item.created_at):
                continue
            is_complaint = item.category == "complaint"
            ver, status = _m13_case_at_cutoff(state, tenant, item, period.as_of)
            ref = Evidence(
                "M13", "service_case", item.id, item.created_at, str(ver),
                link=f"/support/{item.id}", link_roles=frozenset({"service_supervisor"}),
            )
            rows.append(Sample(
                item.id, item.created_at, Decimal(int(is_complaint)), Decimal(1), (ref,),
                outcome="complaint" if is_complaint else "non_complaint",
                context={"category": item.category, "case_state": status},
            ))
        return Dataset("m13-service-cases-v1", tuple(rows))

    @staticmethod
    def _first_contact_resolution(state, tenant, period):
        reopens = defaultdict(list)
        first_resolved = {}
        for res in scoped(getattr(state, "case_resolutions", {}), tenant):
            if res.resolved_at <= period.as_of:
                prior = first_resolved.get(res.case_id)
                if prior is None or res.resolved_at < prior:
                    first_resolved[res.case_id] = res.resolved_at
        for ev in scoped(state.sla_events, tenant):
            if ev.occurred_at > period.as_of:
                continue
            if ev.action == "reopened":
                reopens[ev.case_id].append(ev)
            elif ev.action in {"met", "breached"}:
                prior = first_resolved.get(ev.case_id)
                if prior is None or ev.occurred_at < prior:
                    first_resolved[ev.case_id] = ev.occurred_at
        rows = []
        for item in scoped(state.cases, tenant):
            resolved_at = first_resolved.get(item.id)
            if resolved_at is None and item.resolved_at is not None and item.resolved_at <= period.as_of:
                resolved_at = item.resolved_at
            if item.created_at > period.as_of or not resolved_at or not period.contains(resolved_at):
                continue
            case_reopens = sorted(reopens.get(item.id, ()), key=lambda ev: (ev.occurred_at, ev.id))
            ver, status = _m13_case_at_cutoff(state, tenant, item, period.as_of)
            reopened = bool(case_reopens) or status == "reopened"
            refs = [Evidence(
                "M13", "service_case", item.id, item.created_at, str(ver),
                link=f"/support/{item.id}", link_roles=frozenset({"service_supervisor"}),
            )]
            if case_reopens:
                ev = case_reopens[0]
                refs.append(Evidence("M13", "service_case_reopen", ev.id, ev.occurred_at, str(ev.version)))
            rows.append(Sample(
                item.id, resolved_at, Decimal(int(not reopened)), Decimal(1), tuple(refs),
                outcome="reopened" if reopened else "first_contact_resolved",
                context={"category": item.category, "case_state": status},
            ))
        return Dataset("m13-fcr-reopen-v1", tuple(rows))

    @staticmethod
    def _obligations(state, tenant, period):
        fulfillments = defaultdict(list)
        for item in scoped(state.fulfillments, tenant):
            if (item.outcome == "review_completed"
                    and item.occurred_at <= period.as_of and item.recorded_at <= period.as_of):
                fulfillments[item.case_id].append(item)
        rows = []
        gaps: set[str] = set()
        for case in scoped(state.cases, tenant):
            if case.created_at > period.as_of or case.annual_review is None:
                continue
            effective, corr_proof, ok = _annual_review_obligation_at_cutoff(state, tenant, case, period.as_of)
            if not ok or effective is None:
                candidates: list[datetime] = []
                orig_due = getattr(case.annual_review.original, "due_at", None)
                if isinstance(orig_due, datetime) and orig_due.utcoffset() is not None:
                    candidates.append(orig_due)
                for entry in (case.annual_review.corrections or ()):
                    if isinstance(entry, tuple) and len(entry) == 2:
                        rev_due = getattr(entry[1], "due_at", None)
                        if isinstance(rev_due, datetime) and rev_due.utcoffset() is not None:
                            candidates.append(rev_due)
                if not candidates or any(period.contains(dt) for dt in candidates):
                    gaps.add(OBLIGATION_CORRECTION_GAP)
                continue
            due = effective.due_at
            if not period.contains(due):
                continue
            ver, _status = _m13_case_at_cutoff(state, tenant, case, period.as_of)
            refs = [Evidence(
                "M13", "service_case", case.id, case.created_at, str(ver),
                link=f"/support/{case.id}", link_roles=frozenset({"service_supervisor"}),
            )]
            if corr_proof is not None:
                corr_event_id, corr_applied_at = corr_proof
                refs.append(Evidence(
                    "M13", "annual_review_correction", corr_event_id, corr_applied_at, str(effective.version),
                ))
            orig = case.annual_review.original
            matched = sorted(
                (f for f in fulfillments.get(case.id, ())
                 if f.contract_service_id == orig.contract_service_id
                 and f.entitlement_id == orig.entitlement_id
                 and (case.contract_id is None or f.contract_id == case.contract_id)),
                key=lambda f: (f.occurred_at, f.recorded_at, f.id),
            )
            if matched:
                done = matched[0]
                refs.append(Evidence("M13", "service_fulfillment", done.id, done.recorded_at, str(done.version)))
                rows.append(Sample(
                    case.id, due, Decimal(1), Decimal(1), tuple(refs),
                    outcome="fulfilled",
                    context={"obligation_id": effective.obligation_id, "cycle_id": effective.cycle_id},
                ))
            else:
                rows.append(Sample(
                    case.id, due, ZERO, Decimal(1), tuple(refs),
                    outcome="owed",
                    context={"obligation_id": effective.obligation_id, "cycle_id": effective.cycle_id},
                ))
        return Dataset("m13-annual-obligations-v1", tuple(rows), tuple(sorted(gaps)))

    @staticmethod
    def _retention(state, tenant, period, policy: AnalyticsPolicy = DEFAULT_POLICY):
        window = timedelta(days=policy.retention_window_days)
        ent_events = defaultdict(list)
        contract_events = defaultdict(list)
        for ev in scoped(getattr(state, "outbox", {}), tenant):
            if ev.event_type == "entitlement.changed" and ev.aggregate_type == "entitlement":
                ent_events[ev.aggregate_id].append(ev)
            elif ev.event_type in {"contract.effective", "contract.terminated"} and ev.aggregate_type == "contract":
                contract_events[ev.aggregate_id].append(ev)
        rows = []
        gaps = set()
        if not policy.retention_policy_approved:
            gaps.add("留存母體與觀察期政策尚未核定，不可比較。")
        for item in scoped(state.entitlements, tenant):
            if not item.payment_condition_ref or item.created_at > period.as_of:
                continue
            milestone = item.valid_from + window
            if not period.contains(milestone):
                continue
            contract = state.contracts.get((tenant, item.contract_id))
            if (contract is None or contract.customer_id != item.customer_id
                    or contract.created_at > period.as_of
                    or contract.effective_at is None or contract.effective_at > item.valid_from):
                gaps.add("留存權益缺少對應期初有效契約證據，不可計算。")
                continue
            if contract.updated_at <= period.as_of:
                contract_ver = contract.version
                term_at = contract.terminated_at or contract.termination_effective_at
            else:
                past_c = [ev for ev in contract_events.get(contract.id, ()) if ev.occurred_at <= period.as_of]
                if not past_c:
                    gaps.add("無法核對截止時的 M02 契約歷史版本，無法比較。")
                    continue
                contract_ver = max(ev.aggregate_version for ev in past_c)
                term_ev = [ev for ev in past_c if ev.event_type == "contract.terminated"]
                term_at = (contract.terminated_at or contract.termination_effective_at) if term_ev else None

            timeline = _retention_entitlement_timeline(state, item, milestone, period.as_of, ent_events.get(item.id, ()))
            if timeline is None:
                if item.status in {"locked", "eligible"}:
                    gaps.add("留存權益缺少 M02 期初生效與狀態轉換證據，不可計算。")
                else:
                    gaps.add("無法核對截止時的 M02 留存權益歷史版本與狀態證據，無法比較。")
                continue
            ent_ver, state_at_start, state_at_milestone = timeline
            if state_at_start != "active" or (term_at and term_at <= item.valid_from and term_at <= period.as_of):
                gaps.add("留存權益缺少 M02 期初生效與狀態轉換證據，不可計算。")
                continue
            terminated = bool(term_at and term_at <= milestone and term_at <= period.as_of)
            retained = (state_at_milestone == "active") and (item.valid_until > milestone) and (not terminated)
            group = f"{item.feature_code}／{milestone.astimezone(TAIPEI):%Y-%m}／retention-{policy.retention_window_days}d"
            refs = (
                Evidence("M02", "entitlement", item.id, item.valid_from, str(ent_ver)),
                Evidence("M02", "contract", contract.id, contract.effective_at, str(contract_ver)),
            )
            rows.append(Sample(
                item.id, milestone, Decimal(int(retained)), Decimal(1), refs, group,
                outcome="retained" if retained else "churned",
                context={"window_days": str(policy.retention_window_days), "feature_code": item.feature_code},
                service_chain=_service_chain_for(item.feature_code),
            ))
        return Dataset(f"m02-retention-{policy.retention_window_days}d-v1", tuple(rows), tuple(sorted(gaps)))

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
                                  amount, Decimal(len(members[chain])), refs, chain, detail_roles=FINANCE,
                                  service_chain=chain))
        return Dataset(version, tuple(samples))

    def _read_customer_results(self, tenant: str, period: Period) -> CustomerResultSnapshot:
        purpose = "internal_business_analysis"
        default_gap = ("尚未接通獲授權的客戶實績來源，不得以模型池績效代替。",)
        if self.customer_result_source is None:
            return CustomerResultSnapshot(tenant, period.start, period.end, period.as_of, purpose, "unavailable", None, None, (), default_gap)
        try:
            snap = self.customer_result_source.read(tenant, period, purpose)
        except Exception:
            return CustomerResultSnapshot(tenant, period.start, period.end, period.as_of, purpose, "unavailable", None, None, (), ("客戶實績來源暫不可用。",))
        if not isinstance(snap, CustomerResultSnapshot):
            return CustomerResultSnapshot(tenant, period.start, period.end, period.as_of, purpose, "unavailable", None, None, (), default_gap)
        try:
            timely = snap.recorded_at <= period.as_of
        except TypeError:
            timely = False
        if (snap.tenant != tenant or (snap.start, snap.end) != (period.start, period.end)
                or not timely or snap.purpose != purpose):
            return CustomerResultSnapshot(tenant, period.start, period.end, period.as_of, purpose, "unavailable", None, None, (), ("客戶實績來源租戶、期間或用途不符。",))
        if snap.state != "complete":
            return CustomerResultSnapshot(tenant, period.start, period.end, snap.recorded_at, purpose, "unavailable", None, None, (), snap.gaps or default_gap)
        if any(
            ref.module.upper() in FORBIDDEN_CUSTOMER_RESULT_MODULES
            or ref.resource in FORBIDDEN_CUSTOMER_RESULT_RESOURCES
            for ref in snap.sources
        ):
            return CustomerResultSnapshot(tenant, period.start, period.end, snap.recorded_at, purpose, "unavailable", None, None, (), ("不得以模型池績效充當客戶已實現實績。",))
        if (not snap.sources or any(
            ref.module.upper() not in VERIFIED_CUSTOMER_RESULT_MODULES
            or ref.resource not in VERIFIED_CUSTOMER_RESULT_RESOURCES
            for ref in snap.sources
        )):
            return CustomerResultSnapshot(tenant, period.start, period.end, snap.recorded_at, purpose, "unavailable", None, None, (), ("客戶實績來源未經驗證或屬自述資料，不可採計。",))
        if not is_valid_currency(snap.currency):
            return CustomerResultSnapshot(tenant, period.start, period.end, snap.recorded_at, purpose, "unavailable", None, None, (), ("客戶實績幣別無效或缺少幣別。",))
        if try_decimal_wire(snap.value) is None:
            return CustomerResultSnapshot(tenant, period.start, period.end, snap.recorded_at, purpose, "unavailable", None, None, (), ("客戶實績數值無效或超出可序列化範圍。",))
        if any(
            not isinstance(ref.id, str) or not ref.id.strip()
            or not is_valid_evidence_version(ref.version)
            or ref.at.utcoffset() is None or ref.at > period.as_of
            for ref in snap.sources
        ):
            return CustomerResultSnapshot(tenant, period.start, period.end, snap.recorded_at, purpose, "unavailable", None, None, (), ("客戶實績缺少數值、幣別或截止前有效證據。",))
        return snap

    def _read_forecast(self, tenant: str, period: Period) -> ForecastSnapshot:
        default_gap = ("尚未接通獨立預測來源，已實現數字不受影響。",)
        if self.forecast_source is None:
            return ForecastSnapshot(tenant, period.start, period.end, period.as_of, "unavailable", None, None, (), default_gap)
        try:
            snap = self.forecast_source.read(tenant, period)
        except Exception:
            return ForecastSnapshot(tenant, period.start, period.end, period.as_of, "unavailable", None, None, (), ("預測來源暫不可用，已實現數字不受影響。",))
        if not isinstance(snap, ForecastSnapshot):
            return ForecastSnapshot(tenant, period.start, period.end, period.as_of, "unavailable", None, None, (), default_gap)
        try:
            timely = snap.recorded_at <= period.as_of
        except TypeError:
            timely = False
        if snap.tenant != tenant or (snap.start, snap.end) != (period.start, period.end) or not timely:
            return ForecastSnapshot(tenant, period.start, period.end, period.as_of, "unavailable", None, None, (), ("預測來源租戶、期間或快照時間不符。",))
        if snap.state != "complete":
            return ForecastSnapshot(tenant, period.start, period.end, snap.recorded_at, "unavailable", None, None, (), snap.gaps or default_gap)
        if not is_valid_currency(snap.currency):
            return ForecastSnapshot(tenant, period.start, period.end, snap.recorded_at, "unavailable", None, None, (), ("預測來源缺少有效幣別。",))
        if try_decimal_wire(snap.expected_contribution) is None:
            return ForecastSnapshot(tenant, period.start, period.end, snap.recorded_at, "unavailable", None, None, (), ("預測數值無效或超出可序列化範圍，已實現數字不受影響。",))
        if (not snap.sources
                or any(
                    not isinstance(ref.module, str) or not ref.module.strip()
                    or not isinstance(ref.resource, str) or not ref.resource.strip()
                    or not isinstance(ref.id, str) or not ref.id.strip()
                    or not is_valid_evidence_version(ref.version)
                    or ref.at.utcoffset() is None or ref.at > period.as_of
                    for ref in snap.sources
                )):
            return ForecastSnapshot(tenant, period.start, period.end, snap.recorded_at, "unavailable", None, None, (), ("預測來源缺少數值、幣別或截止前有效證據。",))
        return snap

    def economy(self, tenant: str, period: Period) -> EconomyInput:
        statement = self._statement(tenant, period)
        customer_results = self._read_customer_results(tenant, period)
        forecast = self._read_forecast(tenant, period)
        result = self._read(tenant, "M14", lambda state: self._ledger(state, tenant, period, statement, self.policy_approved))
        if result is None:
            return EconomyInput((), (), ("M14 財務來源尚未提供。",), frozenset(), None, customer_results, forecast)
        return replace(result, customer_results=customer_results, forecast=forecast)

    @staticmethod
    def _ledger(state, tenant, period, statement, policy_approved):
        rows = []
        # `_unit_cost` already withholds and reports POLICY_GAP by itself
        # when `policy_approved` is false, so this reuses the exact same
        # gate economics relies on -- no separate policy check here.
        cost_gaps = (
            list(ModuleFacts._unit_cost(state, tenant, period, statement, policy_approved).gaps)
            if statement else ["尚缺同期間成本及有效服務戶清冊。"]
        )
        gaps = list(cost_gaps)
        blocked_chains: set[tuple[str, str | None]] = set()
        invoices = {}
        invoice_lines = {}
        services = {}
        payments = {}

        def block_chain(kind: str, chain: str | None) -> None:
            if chain in CHAINS:
                blocked_chains.add((kind, chain))
            else:
                for c in CHAINS:
                    blocked_chains.add((kind, c))

        # Provider timestamps may be backdated. Scan all confirmation events first
        # so a post-cutoff arrival is distinguished from a genuinely missing event,
        # and pin each confirmed row to its earliest cutoff-time aggregate_version.
        all_payment_confirmations: dict[str, Any] = {}
        all_refund_confirmations: dict[str, Any] = {}
        for event in scoped(state.outbox, tenant):
            if event.event_type == "finance.payment_confirmed" and event.aggregate_type == "payment":
                if event.payload.get("payment_id", event.aggregate_id) != event.aggregate_id:
                    continue
                prev = all_payment_confirmations.get(event.aggregate_id)
                if prev is None or (event.occurred_at, event.aggregate_version, event.event_id) < (
                    prev.occurred_at, prev.aggregate_version, prev.event_id
                ):
                    all_payment_confirmations[event.aggregate_id] = event
            elif event.event_type == "finance.refund_confirmed" and event.aggregate_type == "refund":
                rid = event.payload.get("refund_id") or event.aggregate_id
                if rid != event.aggregate_id:
                    continue
                prev = all_refund_confirmations.get(event.aggregate_id)
                if prev is None or (event.occurred_at, event.aggregate_version, event.event_id) < (
                    prev.occurred_at, prev.aggregate_version, prev.event_id
                ):
                    all_refund_confirmations[event.aggregate_id] = event
        sorted_invoices = sorted(scoped(state.invoices, tenant), key=lambda r: r.id)
        for invoice in sorted_invoices:
            if invoice.created_at > period.as_of or invoice.status == "void":
                continue
            chains = set()
            for line in invoice.lines:
                chain = invoice_chain(line)
                key = (invoice.contract_id, line.contract_service_id)
                if services.setdefault(key, chain) != chain:
                    gaps.append("契約服務對應多條服務鏈。")
                    services[key] = None
                invoice_lines[line.id] = chain
                chains.add(chain)
            invoices[(invoice.id, invoice.customer_id)] = next(iter(chains)) if len(chains) == 1 else None
        for item in sorted_invoices:
            at = local_date_time(item.invoice_date)
            if item.created_at <= period.as_of and period.contains(at) and item.status != "void":
                rows.append(LedgerRow("receivable", item.id, at, item.total_amount, item.currency, record("M14", "invoice", item),
                                      invoices.get((item.id, item.customer_id))))
        seen_payments: set[str] = set()
        for item in sorted(scoped(state.payments, tenant), key=lambda r: r.id):
            seen_payments.add(item.id)
            chain = invoices.get((item.invoice_id, item.customer_id))
            payments[item.id] = chain
            pay_ev = all_payment_confirmations.get(item.id)
            if pay_ev is not None:
                if pay_ev.occurred_at > period.as_of:
                    continue
                if item.paid_at is not None and period.contains(item.paid_at):
                    pay_ver = str(pay_ev.aggregate_version or 1)
                    rows.append(LedgerRow(
                        "collected", item.id, item.paid_at, item.amount, item.currency,
                        Evidence("M14", "confirmed_payment", item.id, item.paid_at, pay_ver), chain,
                    ))
                elif (item.paid_at is None or item.paid_at > period.as_of) and period.contains(pay_ev.occurred_at):
                    gaps.append(PAYMENT_CONFIRMATION_GAP)
                    block_chain("collected", chain)
            elif item.created_at <= period.as_of:
                if item.paid_at is not None and period.contains(item.paid_at):
                    gaps.append(PAYMENT_CONFIRMATION_GAP)
                    block_chain("collected", chain)
                elif (item.paid_at is None and item.status in {"paid", "refund_pending", "refunded"}
                      and item.updated_at <= period.as_of
                      and (period.contains(item.updated_at) or period.contains(item.created_at))):
                    gaps.append(PAYMENT_CONFIRMATION_GAP)
                    block_chain("collected", chain)
        for pid, ev in all_payment_confirmations.items():
            if pid not in seen_payments and ev.occurred_at <= period.as_of and period.contains(ev.occurred_at):
                gaps.append(PAYMENT_CONFIRMATION_GAP)
                block_chain("collected", None)
        for item in sorted(scoped(state.settlements, tenant), key=lambda r: r.id):
            if item.created_at <= period.as_of and period.contains(item.settled_at):
                ref = record("M14", "settlement", item, item.settled_at)
                rows.append(LedgerRow("settled", item.id, item.settled_at, item.net_amount, item.currency, ref, payments.get(item.payment_id)))
                rows.append(LedgerRow("psp_fee", item.id, item.settled_at, item.fee_amount, item.currency, ref, payments.get(item.payment_id)))
        recognitions_by_id = {}
        for item in sorted(scoped(state.revenue_recognitions, tenant), key=lambda r: r.id):
            recognitions_by_id[item.id] = item
            if period.contains(item.recognized_at):
                rows.append(LedgerRow("recognized", item.id, item.recognized_at, item.untaxed_amount, item.currency,
                                      Evidence("M14", "posted_revenue", item.id, item.recognized_at, item.policy_version,
                                               "/finance/revenue", FINANCE),
                                      services.get((item.contract_id, item.contract_service_id))))

        def block_refund_impact(item, refund_chain: str | None) -> None:
            gaps.append(REFUND_CONFIRMATION_GAP)
            block_chain("refunded", refund_chain)
            if not item.allocations:
                block_chain("recognized", refund_chain)
                return
            for alloc in item.allocations:
                if alloc.earned_reversal_amount != ZERO:
                    rec = recognitions_by_id.get(alloc.recognition_id) if alloc.recognition_id else None
                    rev_chain = (
                        services.get((rec.contract_id, rec.contract_service_id)) if rec is not None
                        else invoice_lines.get(alloc.invoice_line_ref)
                    ) or refund_chain
                    block_chain("recognized", rev_chain)

        seen_refunds: set[str] = set()
        for item in sorted(scoped(state.refunds, tenant), key=lambda r: r.id):
            seen_refunds.add(item.id)
            refund_chain = payments.get(item.original_payment_id)
            ref_ev = all_refund_confirmations.get(item.id)
            if ref_ev is not None:
                if ref_ev.occurred_at > period.as_of:
                    continue
                if (item.confirmed_at is not None and item.approved_amount is not None
                        and period.contains(item.confirmed_at)):
                    ref_ver = str(ref_ev.aggregate_version or 1)
                    rows.append(LedgerRow(
                        "refunded", item.id, item.confirmed_at, item.approved_amount, item.currency,
                        Evidence("M14", "confirmed_refund", item.id, item.confirmed_at, ref_ver,
                                 f"/finance/refunds/{item.id}", frozenset({"finance_operator"})),
                        refund_chain,
                    ))
                    for idx, alloc in enumerate(item.allocations):
                        if alloc.earned_reversal_amount > ZERO:
                            rec = recognitions_by_id.get(alloc.recognition_id) if alloc.recognition_id else None
                            rev_chain = (
                                services.get((rec.contract_id, rec.contract_service_id)) if rec is not None
                                else invoice_lines.get(alloc.invoice_line_ref)
                            ) or refund_chain
                            rows.append(LedgerRow(
                                "recognized", f"{item.id}:earned_reversal:{idx}", item.confirmed_at,
                                -alloc.earned_reversal_amount, alloc.currency,
                                Evidence("M14", "confirmed_refund_earned_reversal", f"{item.id}:{idx}",
                                         item.confirmed_at, ref_ver,
                                         link=f"/finance/refunds/{item.id}", link_roles=frozenset({"finance_operator"})),
                                rev_chain,
                            ))
                elif ((item.confirmed_at is None or item.approved_amount is None or item.confirmed_at > period.as_of)
                      and (period.contains(ref_ev.occurred_at)
                           or (item.confirmed_at is not None and period.contains(item.confirmed_at)))):
                    block_refund_impact(item, refund_chain)
            elif item.created_at <= period.as_of:
                if item.confirmed_at is not None and period.contains(item.confirmed_at):
                    block_refund_impact(item, refund_chain)
                elif (item.confirmed_at is None
                      and item.status in {"confirmed", "accounting_adjusted", "closed"}
                      and item.updated_at <= period.as_of
                      and (period.contains(item.updated_at) or period.contains(item.created_at))):
                    block_refund_impact(item, refund_chain)
        for rid, ev in all_refund_confirmations.items():
            if rid not in seen_refunds and ev.occurred_at <= period.as_of and period.contains(ev.occurred_at):
                gaps.append(REFUND_CONFIRMATION_GAP)
                block_chain("refunded", None)
                block_chain("recognized", None)
        incomplete = any(batch.status in {"rejected", "exceptions"} and batch.created_at <= period.as_of
                         and period.contains(local_date_time(batch.settlement_date)) for batch in scoped(state.settlement_imports, tenant))
        complete = {"receivable", "collected", "recognized", "refunded"}
        if incomplete:
            gaps.append("結算批次仍有差異，入帳淨額及費用等待完整核對。")
        elif any(row.kind == "settled" for row in rows):
            complete.update({"settled", "psp_fee"})
        close_state = ("synthetic_cost_statement" if policy_approved else "awaiting_policy_approval") if statement else None
        return EconomyInput(
            tuple(rows),
            statement.costs if statement and not cost_gaps else (),
            tuple(dict.fromkeys(gaps)),
            frozenset(complete),
            close_state,
            blocked_ledger_chains=frozenset(blocked_chains),
        )

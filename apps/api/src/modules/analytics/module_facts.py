"""Read-only adapters for the actual module stores bound in SyntheticWorld."""
from __future__ import annotations

import hashlib
import json
import math
import re
import threading
from collections import OrderedDict, defaultdict
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from functools import lru_cache
from typing import Any, Callable
from uuid import UUID

from longhao_platform.types import Principal

from .cost_statement_port import CostStatementPort, SyntheticWorldCostStatementPort, matches
from .domain import (
    ANNUAL_REVIEW_CANONICAL_DIGEST_V1,
    CHAINS, DEFAULT_POLICY, DELIVERY, FINANCE,
    FORBIDDEN_CUSTOMER_RESULT_MODULES, FORBIDDEN_CUSTOMER_RESULT_RESOURCES,
    TAIPEI, VERIFIED_CUSTOMER_RESULT_MODULES, VERIFIED_CUSTOMER_RESULT_RESOURCES, ZERO,
    AnalyticsPolicy, AnnualReviewReceiptEvidence, AnnualReviewReceiptPort,
    CostStatement, CustomerResultPort, CustomerResultSnapshot,
    Dataset, EconomyInput, Evidence, ForecastPort, ForecastSnapshot,
    LedgerRow, Period, Sample, canonical_annual_review_digest_v1,
    decimal_wire, is_valid_currency, is_valid_evidence_version,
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
    "link_original_case": "closed",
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
    "return_service_case",
    "link_original_case",
    "request_case_research",
})
M13_SLA_ACTION_TO_OP = {
    "started": "open",
    "assigned": "assign_service_case",
    "escalated": "escalate_service_case",
    "met": "resolve_service_case",
    "breached": "resolve_service_case",
    "reopened": "reopen_service_case",
    "progress": "save_case_progress",
    "returned": "return_service_case",
    "joined": "link_original_case",
    "research_requested": "request_case_research",
}
M13_SLA_EMITTING_OPS = frozenset({
    "assign_service_case",
    "escalate_service_case",
    "resolve_service_case",
    "reopen_service_case",
    "save_case_progress",
    "return_service_case",
    "link_original_case",
    "request_case_research",
})
M13_CATEGORY_SAFE_OPS = M13_RECEIPT_CASE_OPS | {"open", "update_annual_review", "receive_annual_review_due"}
_UNKNOWN_STATE = object()
_PRESERVE_STATE = object()


def _is_aware_dt(value: Any) -> bool:
    return isinstance(value, datetime) and value.utcoffset() is not None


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
CASE_CATEGORY_GAP = "截止前的服務案件分類缺少可核對的 M13 紀錄，客訴率待核對。"
CASE_VERSION_GAP = "截止前的服務案件版本缺少可核對的 M13 紀錄，案件開立紀錄待核對。"
FCR_REOPEN_HISTORY_GAP = "首次接觸解決率缺少截止前可驗證的重開／結案歷史證據，指標待核對。"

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


def _tz_suffixes_for_minutes(mins: int) -> tuple[bytes, ...]:
    if mins == 0:
        return (b"Z", b"+00:00", b"-00:00")
    if mins < 0:
        am = -mins
        return (f"-{am // 60:02d}:{am % 60:02d}".encode("ascii"),)
    return (f"+{mins // 60:02d}:{mins % 60:02d}".encode("ascii"),)


_TIER1_MINUTE_OFFSETS = tuple(
    [0, 480]  # UTC and Asia/Taipei first for fast early hits
    + [h * 60 for h in range(-12, 15) if h not in (0, 8)]  # whole hours -12..+14
    + [m for m in range(-12 * 60, 14 * 60 + 1, 15) if m % 60 != 0]  # all 15/30/45-min offsets in [-12:00, +14:00]
)
_TIER1_OFFSET_SET = frozenset(_TIER1_MINUTE_OFFSETS)
_TIER2_MINUTE_OFFSETS = tuple(m for m in range(-1439, 1440) if m not in _TIER1_OFFSET_SET)
_RFC3339_OFFSETS_ORDERED = tuple(
    (m, _tz_suffixes_for_minutes(m))
    for m in (_TIER1_MINUTE_OFFSETS + _TIER2_MINUTE_OFFSETS)
)
_RFC3339_DIGIT_ORDER = (6, 0, 3, 1, 2, 4, 5, 7, 8, 9)
_RFC3339_SEPARATORS = ("T", " ", "t")


def _extract_annual_obligation(obj: Any) -> dict[str, Any] | None:
    """Safely validate and extract fields from an AnnualReviewObligation-like object."""
    if obj is None:
        return None
    str_names = (
        "tenant_id", "contract_id", "obligation_id", "cycle_id",
        "customer_id", "contract_service_id", "entitlement_id",
    )
    fields: dict[str, Any] = {}
    for name in str_names:
        val = getattr(obj, name, None)
        if not isinstance(val, str) or not val.strip():
            return None
        fields[name] = val
    expected_key = (
        fields["tenant_id"], fields["contract_id"], fields["obligation_id"], fields["cycle_id"],
    )
    if getattr(obj, "key", None) != expected_key:
        return None
    version = getattr(obj, "version", None)
    if type(version) is not int or version < 1:
        return None
    due_at = getattr(obj, "due_at", None)
    valid_from = getattr(obj, "valid_from", None)
    valid_until = getattr(obj, "valid_until", None)
    if any(not isinstance(t, datetime) or t.utcoffset() is None for t in (valid_from, due_at, valid_until)):
        return None
    if not (valid_from <= due_at < valid_until):
        return None
    fields.update(
        key=expected_key,
        version=version,
        due_at=due_at,
        valid_from=valid_from,
        valid_until=valid_until,
        correction_reason=getattr(obj, "correction_reason", None),
    )
    return fields


def _fractional_second_suffixes_bytes(microsecond: int) -> tuple[bytes, ...]:
    """Return exact-instant RFC3339 fractional-second byte suffixes across 0..9 digits."""
    us_str = f"{microsecond:06d}"
    min_digits = len(us_str.rstrip("0"))
    fracs: list[bytes] = []
    for digits in _RFC3339_DIGIT_ORDER:
        if digits == 0:
            if min_digits == 0:
                fracs.append(b"")
        elif digits >= min_digits:
            if digits <= 6:
                fracs.append(("." + us_str[:digits]).encode("ascii"))
            else:
                fracs.append(("." + us_str + ("0" * (digits - 6))).encode("ascii"))
    return tuple(fracs)


@lru_cache(maxsize=4096)
def _obligation_digest_matches_cached(
    digest: str,
    contract_id: str,
    cycle_id: str,
    event_id: str,
    obligation_id: str,
    version: int,
    dt_utc_parts: tuple[int, int, int, int, int, int, int],
    own_tz_spec: tuple[str, str] | None,
) -> bool:
    if not _is_lower_sha256_hex(digest):
        return False
    target = bytes.fromhex(digest)

    # Matches modules.service_cases.domain.canonical_hash (sort_keys=True, separators=(",", ":"), ensure_ascii=False).
    prefix = (
        '{"contract_id":' + json.dumps(contract_id, ensure_ascii=False)
        + ',"cycle_id":' + json.dumps(cycle_id, ensure_ascii=False)
        + ',"due_at":"'
    ).encode("utf-8")
    suffix = (
        '","event_id":' + json.dumps(event_id, ensure_ascii=False)
        + ',"obligation_id":' + json.dumps(obligation_id, ensure_ascii=False)
        + ',"source_version":' + json.dumps(version, ensure_ascii=False)
        + "}"
    ).encode("utf-8")

    fracs = _fractional_second_suffixes_bytes(dt_utc_parts[6])
    base_h = hashlib.sha256(prefix)
    dt_utc_sec = datetime(*dt_utc_parts[:6])

    if own_tz_spec is not None:
        own_dt_str, own_tz_suf = own_tz_spec
        own_date_str, own_time_str = own_dt_str.split("T", 1)
        own_tz_bytes = own_tz_suf.encode("ascii")
        tail_own = own_tz_bytes + suffix
        for sep in _RFC3339_SEPARATORS:
            h0 = base_h.copy()
            h0.update(f"{own_date_str}{sep}{own_time_str}".encode("ascii"))
            for frac in fracs:
                h = h0.copy()
                h.update(frac + tail_own)
                if h.digest() == target:
                    return True

    for sep in _RFC3339_SEPARATORS:
        for mins, tz_sufs in _RFC3339_OFFSETS_ORDERED:
            try:
                cur = dt_utc_sec + timedelta(minutes=mins)
            except OverflowError:
                continue
            h0 = base_h.copy()
            h0.update(
                f"{cur.year:04d}-{cur.month:02d}-{cur.day:02d}{sep}"
                f"{cur.hour:02d}:{cur.minute:02d}:{cur.second:02d}".encode("ascii")
            )
            for tz_suf in tz_sufs:
                tail_base = tz_suf + suffix
                for frac in fracs:
                    h = h0.copy()
                    h.update(frac + tail_base)
                    if h.digest() == target:
                        return True
    return False


def _obligation_digest_matches(digest: Any, event_id: str, fields: dict[str, Any]) -> bool:
    """Verify M13's canonical_hash of a receive_annual_review_due request payload."""
    if not _is_lower_sha256_hex(digest) or not isinstance(event_id, str):
        return False
    dt = fields.get("due_at")
    if not isinstance(dt, datetime) or dt.utcoffset() is None:
        return False
    try:
        dt_utc = dt.astimezone(timezone.utc)
    except (OverflowError, OSError, ValueError):
        return False
    own_offset = dt.utcoffset()
    own_tz_spec: tuple[str, str] | None = None
    if own_offset is not None and int(own_offset.total_seconds()) % 60 != 0:
        own_dt_str = dt.replace(microsecond=0, tzinfo=None).isoformat(timespec="seconds")
        own_tz_suf = dt.isoformat(timespec="seconds")[len(own_dt_str):]
        own_tz_spec = (own_dt_str, own_tz_suf)
    return _obligation_digest_matches_cached(
        digest,
        fields["contract_id"],
        fields["cycle_id"],
        event_id,
        fields["obligation_id"],
        fields["version"],
        (dt_utc.year, dt_utc.month, dt_utc.day, dt_utc.hour, dt_utc.minute, dt_utc.second, dt_utc.microsecond),
        own_tz_spec,
    )


_FRAC_SECONDS_RE = re.compile(r"[.,](\d+)")
_RAW_ANNUAL_REVIEW_KEYS = frozenset({
    "event_id", "contract_id", "obligation_id", "cycle_id", "due_at", "source_version",
})
_MAX_EVIDENCE_VERSION_LENGTH = 160


_LOWER_SHA256_HEX_RE = re.compile(r"\A[0-9a-f]{64}\Z", re.ASCII)


def _is_lower_sha256_hex(value: Any) -> bool:
    return isinstance(value, str) and _LOWER_SHA256_HEX_RE.fullmatch(value) is not None


def _parse_exact_raw_due_at(raw_due: Any) -> datetime | None:
    if type(raw_due) is not str or not raw_due or raw_due != raw_due.strip():
        return None
    frac_match = _FRAC_SECONDS_RE.search(raw_due)
    if frac_match is not None:
        frac = frac_match.group(1)
        if len(frac) > 6 and any(ch != "0" for ch in frac[6:]):
            return None
    normalized = raw_due[:-1] + "+00:00" if raw_due.endswith("Z") else raw_due
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if parsed.utcoffset() is None:
        return None
    try:
        return parsed.astimezone(timezone.utc)
    except (OverflowError, OSError, ValueError):
        return None


def _raw_annual_review_request_matches(
    raw_request: Any, digest: str, event_id: str, fields: dict[str, Any],
) -> bool:
    if not isinstance(raw_request, dict) or set(raw_request.keys()) != _RAW_ANNUAL_REVIEW_KEYS:
        return False
    if type(raw_request["source_version"]) is not int or raw_request["source_version"] != fields["version"]:
        return False
    for key, expected in (
        ("event_id", event_id),
        ("contract_id", fields["contract_id"]),
        ("obligation_id", fields["obligation_id"]),
        ("cycle_id", fields["cycle_id"]),
    ):
        val = raw_request[key]
        if type(val) is not str:
            return False
        try:
            if str(UUID(val)) != expected:
                return False
        except (ValueError, TypeError, AttributeError):
            return False
    parsed_due = _parse_exact_raw_due_at(raw_request["due_at"])
    try:
        expected_due_utc = fields["due_at"].astimezone(timezone.utc)
    except (OverflowError, OSError, ValueError):
        return False
    if parsed_due is None or parsed_due != expected_due_utc:
        return False
    try:
        encoded = json.dumps(raw_request, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    except (TypeError, ValueError):
        return False
    return hashlib.sha256(encoded).hexdigest() == digest


def _verify_annual_review_receipt_evidence(
    evidence: Any,
    digest: str,
    tenant: str,
    event_id: str,
    fields: dict[str, Any],
    *,
    as_of: datetime | None = None,
    receipt_ts: datetime | None = None,
) -> bool:
    if not isinstance(evidence, AnnualReviewReceiptEvidence):
        return False
    if evidence.tenant != tenant or evidence.event_id != event_id:
        return False
    if (not is_valid_evidence_version(evidence.source_version)
            or len(evidence.source_version) > _MAX_EVIDENCE_VERSION_LENGTH):
        return False
    if not isinstance(evidence.recorded_at, datetime) or evidence.recorded_at.utcoffset() is None:
        return False
    try:
        recorded_at_utc = evidence.recorded_at.astimezone(timezone.utc)
    except (OverflowError, OSError, ValueError):
        return False
    if as_of is not None:
        try:
            as_of_utc = as_of.astimezone(timezone.utc)
        except (OverflowError, OSError, ValueError):
            return False
        receipt_ts_utc: datetime | None = None
        if isinstance(receipt_ts, datetime) and receipt_ts.utcoffset() is not None:
            try:
                receipt_ts_utc = receipt_ts.astimezone(timezone.utc)
            except (OverflowError, OSError, ValueError):
                receipt_ts_utc = None
        if receipt_ts_utc is None or receipt_ts_utc <= as_of_utc:
            if recorded_at_utc > as_of_utc:
                return False
    if not _is_lower_sha256_hex(evidence.raw_payload_sha256) or evidence.raw_payload_sha256 != digest:
        return False
    has_raw = evidence.raw_request is not None
    has_canon = evidence.canonical_version is not None or evidence.canonical_sha256 is not None
    if not has_raw and not has_canon:
        return False
    if has_raw and not _raw_annual_review_request_matches(evidence.raw_request, digest, event_id, fields):
        return False
    if has_canon:
        if (evidence.canonical_version != ANNUAL_REVIEW_CANONICAL_DIGEST_V1
                or not _is_lower_sha256_hex(evidence.canonical_sha256)):
            return False
        try:
            expected_canon = canonical_annual_review_digest_v1(
                event_id=event_id,
                contract_id=fields["contract_id"],
                obligation_id=fields["obligation_id"],
                cycle_id=fields["cycle_id"],
                due_at=fields["due_at"],
                source_version=fields["version"],
            )
        except (ValueError, TypeError, OverflowError):
            return False
        if evidence.canonical_sha256 != expected_canon:
            return False
    return True


def _verify_obligation_digest(
    digest: Any,
    tenant: str,
    event_id: str,
    fields: dict[str, Any],
    *,
    receipt_source: AnnualReviewReceiptPort | None = None,
    as_of: datetime | None = None,
    receipt_ts: datetime | None = None,
) -> bool:
    if not _is_lower_sha256_hex(digest) or not isinstance(event_id, str) or not event_id.strip():
        return False
    dt = fields.get("due_at")
    if not isinstance(dt, datetime) or dt.utcoffset() is None:
        return False
    if receipt_source is not None:
        try:
            evidence = receipt_source.read(tenant, event_id, digest)
        except Exception:
            return False
        if evidence is not None:
            return _verify_annual_review_receipt_evidence(
                evidence, digest, tenant, event_id, fields, as_of=as_of, receipt_ts=receipt_ts,
            )
    return _obligation_digest_matches(digest, event_id, fields)


def _m13_receive_idempotency_receipts(state, tenant: str) -> list[tuple[Any, dict[str, Any]]]:
    """Return strictly tenant-scoped successful M13 receive_annual_review_due receipts."""
    raw = getattr(state, "idempotency", None)
    if not isinstance(raw, dict):
        return []
    out: list[tuple[Any, dict[str, Any]]] = []
    for k, rec in raw.items():
        if isinstance(k, tuple) and k and k[0] != tenant:
            continue
        if (getattr(rec, "tenant_id", None) != tenant
                or getattr(rec, "error", None) is not None
                or getattr(rec, "response_status", None) not in {200, 201}
                or getattr(rec, "operation", None) != "receive_annual_review_due"):
            continue
        val = getattr(rec, "response_value", None)
        if not isinstance(val, dict):
            continue
        out.append((rec, val))
    return out


def _same_event_digests_consistent(
    inbox_receipt: Any,
    idem_receipts: list[tuple[Any, dict[str, Any]]] | tuple[tuple[Any, dict[str, Any]], ...],
) -> bool:
    """Verify inbox and all successful idempotency digests for one (tenant, event_id) match strictly."""
    digests: set[str] = set()
    if inbox_receipt is not None:
        digest = getattr(inbox_receipt, "payload_sha256", None)
        if not _is_lower_sha256_hex(digest):
            return False
        digests.add(digest)
    for rec, _ in idem_receipts:
        digest = getattr(rec, "request_sha256", None)
        if not _is_lower_sha256_hex(digest):
            return False
        digests.add(digest)
    return len(digests) <= 1


def _inspect_annual_review_corrections(
    state,
    tenant: str,
    case,
    *,
    receipt_source: AnnualReviewReceiptPort | None = None,
    as_of: datetime | None = None,
) -> tuple[list[tuple[datetime, datetime, int, str, Any]] | None, bool, datetime | None]:
    """Bidirectionally validate M13 annual review corrections against inbox and idempotency.

    Returns ``(verified_or_none, unknown_due, max_applied_at)`` where:
    - ``verified_or_none`` is a version-sorted list of
      ``(applied_at, corrob_upper, version, event_id, obligation)``,
      or ``None`` when any required proof is missing, tampered, or structurally corrupt.
    - ``unknown_due`` is ``True`` when the active/corrected ``due_at`` cannot be bounded solely
      to the declared ``original``/``corrections`` dates (e.g., emptied list, tampered digest,
      corrupt shape, or unrecorded correction receipt).
    - ``max_applied_at`` is the latest aware timestamp observed on related receipts/inbox entries.
    """
    review = getattr(case, "annual_review", None)
    if review is None:
        return [], False, None

    orig = getattr(review, "original", None)
    orig_event_id = getattr(review, "event_id", None)
    raw_corrections = getattr(review, "corrections", None)
    orig_fields = _extract_annual_obligation(orig)
    if (orig_fields is None
            or orig_fields["tenant_id"] != tenant
            or not isinstance(orig_event_id, str) or not orig_event_id.strip()
            or not isinstance(raw_corrections, (list, tuple))):
        return None, True, None

    inbox = getattr(state, "inbox", None)
    if not isinstance(inbox, dict):
        return None, True, None

    max_ts_candidates: list[datetime] = []

    def _note_ts(val: Any) -> None:
        if isinstance(val, datetime) and val.utcoffset() is not None:
            max_ts_candidates.append(val)

    def _max_ts() -> datetime | None:
        return max(max_ts_candidates) if max_ts_candidates else None

    receive_receipts = _m13_receive_idempotency_receipts(state, tenant)
    idem_by_event_id: dict[str, list[tuple[Any, dict[str, Any]]]] = defaultdict(list)
    case_idem: list[tuple[Any, dict[str, Any]]] = []
    for rec, val in receive_receipts:
        ev_id = val.get("event_id")
        if isinstance(ev_id, str) and ev_id.strip():
            idem_by_event_id[ev_id].append((rec, val))
        if val.get("case_id") == case.id:
            case_idem.append((rec, val))
            _note_ts(getattr(rec, "completed_at", None))
            if isinstance(ev_id, str) and ev_id.strip():
                r_match = inbox.get((tenant, "M13", "M02", ev_id))
                if r_match is not None:
                    _note_ts(getattr(r_match, "applied_at", None))

    orig_receipt = inbox.get((tenant, "M13", "M02", orig_event_id))
    orig_idem = idem_by_event_id.get(orig_event_id, ())
    for rec, _ in orig_idem:
        _note_ts(getattr(rec, "completed_at", None))
    orig_receipt_ok = False
    if orig_receipt is not None:
        _note_ts(getattr(orig_receipt, "applied_at", None))
    if not _same_event_digests_consistent(orig_receipt, orig_idem):
        return None, True, _max_ts()
    for rec, val in orig_idem:
        if (val.get("case_id") != case.id
                or val.get("obligation_id") != orig_fields["obligation_id"]
                or val.get("cycle_id") != orig_fields["cycle_id"]
                or val.get("source_version") != orig_fields["version"]
                or not _verify_obligation_digest(
                    getattr(rec, "request_sha256", None), tenant, orig_event_id, orig_fields,
                    receipt_source=receipt_source, as_of=as_of, receipt_ts=getattr(rec, "completed_at", None),
                )):
            return None, True, _max_ts()
    if orig_receipt is not None:
        if not _verify_obligation_digest(
            getattr(orig_receipt, "payload_sha256", None), tenant, orig_event_id, orig_fields,
            receipt_source=receipt_source, as_of=as_of, receipt_ts=getattr(orig_receipt, "applied_at", None),
        ):
            return None, True, _max_ts()
        orig_receipt_ok = (
            getattr(orig_receipt, "tenant_id", None) == tenant
            and getattr(orig_receipt, "consumer", None) == "M13"
            and getattr(orig_receipt, "producer", None) == "M02"
            and getattr(orig_receipt, "event_id", None) == orig_event_id
            and getattr(orig_receipt, "event_type", None) == "contract.annual_review_due"
            and getattr(orig_receipt, "aggregate_id", None) == orig_fields["obligation_id"]
            and getattr(orig_receipt, "sequence_no", None) == orig_fields["version"]
            and getattr(orig_receipt, "status", None) == "applied"
            and getattr(orig_receipt, "result_code", None) == "opened"
            and isinstance(getattr(orig_receipt, "applied_at", None), datetime)
            and orig_receipt.applied_at.utcoffset() is not None
            and orig_receipt.applied_at == case.created_at
        )

    if (not isinstance(case.created_at, datetime)
            or case.created_at.utcoffset() is None
            or not (orig_fields["due_at"] <= case.created_at < orig_fields["valid_until"])):
        return None, True, _max_ts()

    # Direction 1: validate every declared correction against inbox + idempotency + digest.
    seen_event_ids: set[str] = {orig_event_id}
    seen_versions: set[int] = {orig_fields["version"]}
    entries: list[tuple[str, Any, dict[str, Any]]] = []
    for entry in raw_corrections:
        if not isinstance(entry, tuple) or len(entry) != 2:
            return None, True, _max_ts()
        corr_event_id, corr_fact = entry
        corr_fields = _extract_annual_obligation(corr_fact)
        if (not isinstance(corr_event_id, str) or not corr_event_id.strip()
                or corr_event_id in seen_event_ids
                or corr_fields is None
                or corr_fields["tenant_id"] != tenant
                or corr_fields["version"] <= orig_fields["version"]
                or corr_fields["version"] in seen_versions
                or corr_fields["key"] != orig_fields["key"]
                or corr_fields["customer_id"] != orig_fields["customer_id"]
                or corr_fields["contract_service_id"] != orig_fields["contract_service_id"]
                or corr_fields["entitlement_id"] != orig_fields["entitlement_id"]
                or not isinstance(corr_fields["correction_reason"], str)
                or not corr_fields["correction_reason"].strip()):
            return None, True, _max_ts()
        seen_event_ids.add(corr_event_id)
        seen_versions.add(corr_fields["version"])
        entries.append((corr_event_id, corr_fact, corr_fields))

    # Build tenant-scoped per-version timeline maps for cross-checking correction applied_at.
    version_ts_min: dict[int, datetime] = {}
    version_ts_max: dict[int, datetime] = {}
    other_mutating_versions: set[int] = set()
    receive_audit_by_ver: dict[int, list[datetime]] = defaultdict(list)

    def _note_ver_ts(ver: Any, ts: Any) -> None:
        if type(ver) is not int or not (1 <= ver <= case.version):
            return
        if not isinstance(ts, datetime) or ts.utcoffset() is None:
            return
        prev_min = version_ts_min.get(ver)
        if prev_min is None or ts < prev_min:
            version_ts_min[ver] = ts
        prev_max = version_ts_max.get(ver)
        if prev_max is None or ts > prev_max:
            version_ts_max[ver] = ts

    _note_ver_ts(1, case.created_at)
    _note_ver_ts(case.version, case.updated_at)

    for ev in getattr(state, "audit_events", ()):
        if (getattr(ev, "tenant_id", None) != tenant
                or getattr(ev, "aggregate_type", None) != "service_case"
                or getattr(ev, "aggregate_id", None) != case.id
                or getattr(ev, "result", None) != "succeeded"):
            continue
        ev_ver = getattr(ev, "aggregate_version", None)
        ev_ts = getattr(ev, "recorded_at", None)
        _note_ver_ts(ev_ver, ev_ts)
        if type(ev_ver) is not int or not (1 <= ev_ver <= case.version):
            continue
        op = _m13_action_name(getattr(ev, "action", ""))
        if op == "receive_annual_review_due":
            if isinstance(ev_ts, datetime) and ev_ts.utcoffset() is not None:
                receive_audit_by_ver[ev_ver].append(ev_ts)
        elif op not in M13_READ_ONLY_AUDIT_ACTIONS and ev_ver >= 2:
            other_mutating_versions.add(ev_ver)

    raw_idem_all = getattr(state, "idempotency", None)
    if isinstance(raw_idem_all, dict):
        for k, rec in raw_idem_all.items():
            if isinstance(k, tuple) and k and k[0] != tenant:
                continue
            if (getattr(rec, "tenant_id", None) != tenant
                    or getattr(rec, "error", None) is not None
                    or getattr(rec, "response_status", None) not in {200, 201}):
                continue
            val = getattr(rec, "response_value", None)
            if not isinstance(val, dict):
                continue
            rec_op = getattr(rec, "operation", None)
            if rec_op in M13_RECEIPT_CASE_OPS:
                if val.get("id") != case.id or val.get("tenant_id") != tenant:
                    continue
                v = val.get("version")
                _note_ver_ts(v, _parse_m13_iso(val.get("updated_at")))
                _note_ver_ts(v, getattr(rec, "completed_at", None))
                if type(v) is int and 2 <= v <= case.version:
                    other_mutating_versions.add(v)
            elif rec_op == "update_annual_review":
                if val.get("case_id") != case.id:
                    continue
                v = val.get("version")
                hist = val.get("history")
                last_recorded = (
                    _parse_m13_iso(hist[-1].get("recorded_at"))
                    if isinstance(hist, list) and hist and isinstance(hist[-1], dict)
                    else None
                )
                _note_ver_ts(v, last_recorded)
                _note_ver_ts(v, getattr(rec, "completed_at", None))
                if type(v) is int and 2 <= v <= case.version:
                    other_mutating_versions.add(v)
            elif rec_op == "receive_annual_review_due":
                if val.get("case_id") != case.id:
                    continue
                _note_ver_ts(val.get("version"), getattr(rec, "completed_at", None))

    for ev in scoped(getattr(state, "outbox", {}), tenant):
        if ev.aggregate_type != "service_case" or ev.aggregate_id != case.id:
            continue
        _note_ver_ts(ev.aggregate_version, ev.occurred_at)
        if type(ev.aggregate_version) is int and 2 <= ev.aggregate_version <= case.version:
            other_mutating_versions.add(ev.aggregate_version)

    entries.sort(key=lambda triple: triple[2]["version"])
    corr_audit_vers = sorted(
        v for v in receive_audit_by_ver
        if 2 <= v <= case.version and v not in other_mutating_versions
    )
    verified: list[tuple[datetime, datetime, int, str, Any]] = []
    verified_by_event_id: dict[str, dict[str, Any]] = {}
    verified_by_version: dict[int, dict[str, Any]] = {}
    timing_ok = (orig_receipt_ok if raw_corrections else True)
    prev_applied_at = case.created_at
    prev_corr_ver = 1

    for idx, (corr_event_id, corr_fact, corr_fields) in enumerate(entries):
        corr_idem = idem_by_event_id.get(corr_event_id, ())
        receipt = inbox.get((tenant, "M13", "M02", corr_event_id))
        if receipt is not None:
            _note_ts(getattr(receipt, "applied_at", None))
        for rec, _ in corr_idem:
            _note_ts(getattr(rec, "completed_at", None))
        if not _same_event_digests_consistent(receipt, corr_idem):
            return None, True, _max_ts()
        idem_digest_ok = False
        for rec, val in corr_idem:
            rec_completed = getattr(rec, "completed_at", None)
            v_rec = val.get("version")
            if (val.get("case_id") != case.id
                    or val.get("obligation_id") != orig_fields["obligation_id"]
                    or val.get("cycle_id") != orig_fields["cycle_id"]
                    or val.get("source_version") != corr_fields["version"]
                    or type(v_rec) is not int
                    or not (2 <= v_rec <= case.version)
                    or not isinstance(rec_completed, datetime)
                    or rec_completed.utcoffset() is None
                    or not _verify_obligation_digest(
                        getattr(rec, "request_sha256", None), tenant, corr_event_id, corr_fields,
                        receipt_source=receipt_source, as_of=as_of, receipt_ts=rec_completed,
                    )):
                return None, True, _max_ts()
            idem_digest_ok = True

        if corr_idem:
            min_idem_ver = min(val["version"] for _, val in corr_idem)
            if min_idem_ver not in other_mutating_versions:
                v_corr: int | None = min_idem_ver
            elif len(corr_audit_vers) == len(entries) and corr_audit_vers[idx] < min_idem_ver:
                v_corr = corr_audit_vers[idx]
            else:
                v_corr = None
        else:
            v_corr = corr_audit_vers[idx] if len(corr_audit_vers) == len(entries) else None

        if receipt is not None:
            if not _verify_obligation_digest(
                getattr(receipt, "payload_sha256", None), tenant, corr_event_id, corr_fields,
                receipt_source=receipt_source, as_of=as_of, receipt_ts=getattr(receipt, "applied_at", None),
            ):
                return None, True, _max_ts()
            r_applied = getattr(receipt, "applied_at", None)
            r_ok = (
                getattr(receipt, "tenant_id", None) == tenant
                and getattr(receipt, "consumer", None) == "M13"
                and getattr(receipt, "producer", None) == "M02"
                and getattr(receipt, "event_id", None) == corr_event_id
                and getattr(receipt, "event_type", None) == "contract.annual_review_due"
                and getattr(receipt, "aggregate_id", None) == orig_fields["obligation_id"]
                and getattr(receipt, "sequence_no", None) == corr_fields["version"]
                and getattr(receipt, "status", None) == "applied"
                and getattr(receipt, "result_code", None) == "corrected"
                and isinstance(r_applied, datetime)
                and r_applied.utcoffset() is not None
                and prev_applied_at <= r_applied <= case.updated_at
                and corr_fields["due_at"] <= r_applied < corr_fields["valid_until"]
            )
            if r_ok:
                cross_ok = (
                    v_corr is not None
                    and prev_corr_ver < v_corr <= case.version
                    and v_corr not in other_mutating_versions
                    and (len(corr_audit_vers) != len(entries) or v_corr == corr_audit_vers[idx])
                )
                if cross_ok:
                    assert v_corr is not None
                    if any(version_ts_max[ver] > r_applied for ver in version_ts_max if ver < v_corr):
                        cross_ok = False
                    if any(version_ts_min[ver] < r_applied for ver in version_ts_min if ver >= v_corr):
                        cross_ok = False
                    if v_corr == case.version and r_applied != case.updated_at:
                        cross_ok = False
                    if any(r_applied > rec.completed_at or val["version"] < v_corr for rec, val in corr_idem):
                        cross_ok = False
                    if cross_ok and v_corr in receive_audit_by_ver:
                        if r_applied > min(receive_audit_by_ver[v_corr]):
                            cross_ok = False
                if cross_ok:
                    assert v_corr is not None
                    if v_corr == case.version:
                        corrob_upper = case.updated_at
                    else:
                        upper_cands = [case.updated_at]
                        if v_corr in receive_audit_by_ver:
                            upper_cands.append(min(receive_audit_by_ver[v_corr]))
                        idem_at_v = [rec.completed_at for rec, val in corr_idem if val["version"] == v_corr]
                        if idem_at_v:
                            upper_cands.append(min(idem_at_v))
                        for ver in version_ts_min:
                            if ver >= v_corr:
                                upper_cands.append(version_ts_min[ver])
                        corrob_upper = min(upper_cands)
                    prev_corr_ver = v_corr
                    prev_applied_at = r_applied
                    verified.append((r_applied, corrob_upper, corr_fields["version"], corr_event_id, corr_fact))
                else:
                    timing_ok = False
            else:
                timing_ok = False
        else:
            if not idem_digest_ok:
                return None, True, _max_ts()
            timing_ok = False

        verified_by_event_id[corr_event_id] = corr_fields
        verified_by_version[corr_fields["version"]] = corr_fields

    # Direction 2A: every receive_annual_review_due idempotency receipt for THIS case
    # must match original, a verified correction, or a proven "existing" receipt.
    for rec, val in case_idem:
        if (val.get("obligation_id") != orig_fields["obligation_id"]
                or val.get("cycle_id") != orig_fields["cycle_id"]):
            return None, True, _max_ts()
        ev_id = val.get("event_id")
        sv = val.get("source_version")
        if not isinstance(ev_id, str) or not ev_id.strip() or type(sv) is not int or sv < 1:
            return None, True, _max_ts()
        req_digest = getattr(rec, "request_sha256", None)
        if ev_id == orig_event_id:
            if sv != orig_fields["version"] or not _verify_obligation_digest(
                req_digest, tenant, ev_id, orig_fields,
                receipt_source=receipt_source, as_of=as_of, receipt_ts=getattr(rec, "completed_at", None),
            ):
                return None, True, _max_ts()
        elif ev_id in verified_by_event_id:
            target = verified_by_event_id[ev_id]
            if sv != target["version"] or not _verify_obligation_digest(
                req_digest, tenant, ev_id, target,
                receipt_source=receipt_source, as_of=as_of, receipt_ts=getattr(rec, "completed_at", None),
            ):
                return None, True, _max_ts()
        else:
            if sv == orig_fields["version"]:
                target = orig_fields
            elif sv in verified_by_version:
                target = verified_by_version[sv]
            else:
                return None, True, _max_ts()
            r_ex = inbox.get((tenant, "M13", "M02", ev_id))
            ex_idem = idem_by_event_id.get(ev_id, ())
            if r_ex is not None:
                _note_ts(getattr(r_ex, "applied_at", None))
            for ex_rec, _ in ex_idem:
                _note_ts(getattr(ex_rec, "completed_at", None))
            if (not _same_event_digests_consistent(r_ex, ex_idem)
                    or any(ex_val.get("case_id") != case.id for _, ex_val in ex_idem)):
                return None, True, _max_ts()
            if (r_ex is None
                    or getattr(r_ex, "tenant_id", None) != tenant
                    or getattr(r_ex, "consumer", None) != "M13"
                    or getattr(r_ex, "producer", None) != "M02"
                    or getattr(r_ex, "event_id", None) != ev_id
                    or getattr(r_ex, "event_type", None) != "contract.annual_review_due"
                    or getattr(r_ex, "aggregate_id", None) != orig_fields["obligation_id"]
                    or getattr(r_ex, "sequence_no", None) != sv
                    or getattr(r_ex, "status", None) != "applied"
                    or getattr(r_ex, "result_code", None) != "existing"
                    or getattr(r_ex, "payload_sha256", None) != req_digest
                    or not _verify_obligation_digest(
                        req_digest, tenant, ev_id, target,
                        receipt_source=receipt_source, as_of=as_of, receipt_ts=getattr(r_ex, "applied_at", None),
                    )):
                return None, True, _max_ts()

    # Direction 2B: scan tenant inbox for any "corrected" receipt on the same obligation_id
    # not accounted for by this case and not provably owned by another case in the same tenant.
    unaccounted_inbox = False
    for k, r in inbox.items():
        if not (isinstance(k, tuple) and len(k) == 4
                and k[0] == tenant and k[1] == "M13" and k[2] == "M02"):
            continue
        if (getattr(r, "tenant_id", None) != tenant
                or getattr(r, "event_type", None) != "contract.annual_review_due"
                or getattr(r, "aggregate_id", None) != orig_fields["obligation_id"]
                or getattr(r, "status", None) != "applied"
                or getattr(r, "result_code", None) != "corrected"):
            continue
        r_ev_id = getattr(r, "event_id", None)
        if not isinstance(r_ev_id, str) or r_ev_id in verified_by_event_id:
            continue
        r_digest = getattr(r, "payload_sha256", None)
        r_idem = idem_by_event_id.get(r_ev_id, ())
        owned_by_other = False
        if _is_lower_sha256_hex(r_digest) and _same_event_digests_consistent(r, r_idem):
            if r_idem:
                other_cids = {val.get("case_id") for _, val in r_idem}
                if len(other_cids) == 1:
                    other_cid = next(iter(other_cids))
                    if isinstance(other_cid, str) and other_cid != case.id:
                        other_case = getattr(state, "cases", {}).get((tenant, other_cid))
                        other_review = getattr(other_case, "annual_review", None) if other_case is not None else None
                        other_orig = _extract_annual_obligation(getattr(other_review, "original", None)) if other_review is not None else None
                        if (other_orig is not None
                                and other_orig["tenant_id"] == tenant
                                and other_orig["obligation_id"] == orig_fields["obligation_id"]
                                and (other_orig["contract_id"], other_orig["cycle_id"])
                                != (orig_fields["contract_id"], orig_fields["cycle_id"])):
                            owned_by_other = True
            if not owned_by_other:
                for other_case in scoped(getattr(state, "cases", {}), tenant):
                    if other_case.id == case.id:
                        continue
                    if r_idem and not all(val.get("case_id") == other_case.id for _, val in r_idem):
                        continue
                    other_review = getattr(other_case, "annual_review", None)
                    other_orig = _extract_annual_obligation(getattr(other_review, "original", None)) if other_review is not None else None
                    other_corrs = getattr(other_review, "corrections", None) if other_review is not None else None
                    if (other_orig is None
                            or other_orig["obligation_id"] != orig_fields["obligation_id"]
                            or other_orig["key"] == orig_fields["key"]
                            or not isinstance(other_corrs, (list, tuple))):
                        continue
                    for o_entry in other_corrs:
                        if not isinstance(o_entry, tuple) or len(o_entry) != 2 or o_entry[0] != r_ev_id:
                            continue
                        o_fields = _extract_annual_obligation(o_entry[1])
                        if o_fields is not None and _verify_obligation_digest(
                            r_digest, tenant, r_ev_id, o_fields,
                            receipt_source=receipt_source, as_of=as_of, receipt_ts=getattr(r, "applied_at", None),
                        ):
                            owned_by_other = True
                            break
                    if owned_by_other:
                        break
        if not owned_by_other:
            _note_ts(getattr(r, "applied_at", None))
            unaccounted_inbox = True
    if unaccounted_inbox:
        return None, True, _max_ts()

    if not timing_ok:
        return None, False, _max_ts()
    return verified, False, None


def _verified_annual_review_corrections(
    state,
    tenant: str,
    case,
    *,
    receipt_source: AnnualReviewReceiptPort | None = None,
    as_of: datetime | None = None,
) -> list[tuple[datetime, datetime, int, str, Any]] | None:
    """Validate M13 inbox/idempotency proofs for an annual review's obligation corrections.

    Returns a version-sorted list of ``(applied_at, corrob_upper, version, event_id, obligation)``,
    or ``None`` if any required proof is missing, tampered, or inconsistent.
    """
    verified, _unknown_due, _max_applied = _inspect_annual_review_corrections(
        state, tenant, case, receipt_source=receipt_source, as_of=as_of,
    )
    return verified


def _m13_sla_unversioned_spec(op: str) -> tuple[int, Any]:
    if op == "resolve_service_case":
        return 2, "resolved"
    if op == "reopen_service_case":
        return 3, "reopened"
    if op == "link_original_case":
        return 2, "closed"
    if op == "request_case_research":
        return 1, _PRESERVE_STATE
    return 1, _UNKNOWN_STATE


def _m13_fulfillment_evidence_index(state, tenant: str):
    """Build a single-pass tenant-scoped index of M13 fulfillments and their official receipts/audits/outbox."""
    rows_by_case: dict[str, list[Any]] = defaultdict(list)
    rows_by_id: dict[str, Any] = {}
    for row in scoped(getattr(state, "fulfillments", {}), tenant):
        rows_by_case[row.case_id].append(row)
        rows_by_id[row.id] = row

    receipts_by_id: dict[str, list[Any]] = defaultdict(list)
    receipts_by_case: dict[str, list[Any]] = defaultdict(list)
    for key, rec in getattr(state, "idempotency", {}).items():
        if isinstance(key, tuple) and key and key[0] != tenant:
            continue
        if (rec.tenant_id != tenant or rec.error is not None
                or rec.response_status not in {200, 201}
                or rec.operation not in {"record_service_fulfillment", "correct_fulfillment_time"}
                or not isinstance(rec.response_value, dict)):
            continue
        val = rec.response_value
        fid = val.get("id")
        rcid = val.get("case_id")
        if isinstance(fid, str) and fid:
            receipts_by_id[fid].append(rec)
        if isinstance(rcid, str) and rcid:
            receipts_by_case[rcid].append(rec)

    audit_by_id: dict[str, list[Any]] = defaultdict(list)
    for ev in getattr(state, "audit_events", ()):
        if (ev.tenant_id != tenant or ev.aggregate_type != "service_fulfillment"
                or ev.result != "succeeded"):
            continue
        if _m13_action_name(ev.action) in {"record_service_fulfillment", "correct_fulfillment_time"}:
            if isinstance(ev.aggregate_id, str) and ev.aggregate_id:
                audit_by_id[ev.aggregate_id].append(ev)

    outbox_by_id: dict[str, list[Any]] = defaultdict(list)
    for ev in scoped(getattr(state, "outbox", {}), tenant):
        if ev.aggregate_type == "service_fulfillment" and ev.event_type == "support.service_fulfilled":
            outbox_by_id[ev.aggregate_id].append(ev)

    return rows_by_case, rows_by_id, receipts_by_id, receipts_by_case, audit_by_id, outbox_by_id


def _verify_m13_case_fulfillments(
    state,
    tenant: str,
    case,
    cutoff: datetime,
    *,
    index=None,
) -> tuple[tuple[Any, ...], tuple[Any, ...], tuple[Any, ...], bool, bool]:
    """Cross-check a case's fulfillments against official receipts, outbox, and audit events.

    Uses ``recorded_at`` (never ``completed_at`` or ``audit.recorded_at``) as the
    authoritative write timestamp. Returns
    ``(pre_rows, post_rows, active_pre_rows, valid, post_at_updated)``.
    """
    created_at = getattr(case, "created_at", None)
    updated_at = getattr(case, "updated_at", None)
    if (not _is_aware_dt(created_at) or not _is_aware_dt(updated_at) or updated_at < created_at):
        return ((), (), (), False, False)

    if index is None:
        index = _m13_fulfillment_evidence_index(state, tenant)
    rows_by_case, rows_by_id, receipts_by_id, receipts_by_case, audit_by_id, outbox_by_id = index

    case_rows = rows_by_case.get(case.id, ())
    case_row_ids = {r.id for r in case_rows}
    case_receipts = receipts_by_case.get(case.id, ())

    valid = True
    tainted_target_ids: set[str] = set()
    for rec in case_receipts:
        val = rec.response_value
        fid = val.get("id")
        if not isinstance(fid, str) or fid not in case_row_ids:
            valid = False
            if isinstance(fid, str) and fid:
                tainted_target_ids.add(fid)
            corr_target = val.get("corrects_id")
            if isinstance(corr_target, str) and corr_target:
                tainted_target_ids.add(corr_target)

    row_valid: dict[str, bool] = {}
    children_by_parent: dict[str, list[str]] = defaultdict(list)

    for row in case_rows:
        r_ok = True
        if _is_aware_dt(row.recorded_at):
            if not (created_at <= row.recorded_at <= updated_at):
                r_ok = False
        else:
            r_ok = False
        if not _is_aware_dt(row.occurred_at):
            r_ok = False

        corr_id = row.corrects_id
        if corr_id is not None:
            if not isinstance(corr_id, str) or not corr_id or corr_id == row.id:
                r_ok = False
            else:
                children_by_parent[corr_id].append(row.id)
        expected_op = "correct_fulfillment_time" if corr_id is not None else "record_service_fulfillment"

        row_receipts = receipts_by_id.get(row.id, ())
        if not row_receipts:
            r_ok = False
        for rec in row_receipts:
            val = rec.response_value
            rec_ts = _parse_m13_iso(val.get("recorded_at"))
            if (
                rec.operation != expected_op
                or val.get("id") != row.id
                or val.get("case_id") != case.id
                or val.get("corrects_id") != corr_id
                or rec_ts is None
                or not _is_aware_dt(row.recorded_at)
                or rec_ts != row.recorded_at
                or not _is_aware_dt(rec.completed_at)
                or rec.completed_at < rec_ts
            ):
                r_ok = False
            if "occurred_at" in val and _parse_m13_iso(val.get("occurred_at")) != row.occurred_at:
                r_ok = False

        for ev in outbox_by_id.get(row.id, ()):
            if (
                corr_id is not None
                or not _is_aware_dt(ev.occurred_at)
                or not _is_aware_dt(row.recorded_at)
                or ev.occurred_at != row.recorded_at
                or (isinstance(ev.payload, dict) and ev.payload.get("case_id") != case.id)
            ):
                r_ok = False

        for ev in audit_by_id.get(row.id, ()):
            if (
                _m13_action_name(ev.action) != expected_op
                or not _is_aware_dt(ev.recorded_at)
                or not _is_aware_dt(row.recorded_at)
                or ev.recorded_at < row.recorded_at
            ):
                r_ok = False

        row_valid[row.id] = r_ok

    for _parent_id, children in children_by_parent.items():
        if len(children) > 1:
            for cid in children:
                row_valid[cid] = False

    for row in case_rows:
        if row.corrects_id is None:
            continue
        if not isinstance(row.corrects_id, str) or not row.corrects_id or row.corrects_id == row.id:
            row_valid[row.id] = False
            continue
        parent = rows_by_id.get(row.corrects_id)
        if (
            parent is None
            or parent.tenant_id != tenant
            or parent.case_id != case.id
            or not _is_aware_dt(parent.recorded_at)
            or not _is_aware_dt(row.recorded_at)
            or parent.recorded_at > row.recorded_at
        ):
            row_valid[row.id] = False
            continue
        seen = {row.id}
        cur_id: str | None = row.corrects_id
        while cur_id is not None and cur_id in case_row_ids:
            if cur_id in seen:
                row_valid[row.id] = False
                break
            seen.add(cur_id)
            nxt = rows_by_id[cur_id].corrects_id
            cur_id = nxt if isinstance(nxt, str) and nxt else None

    if any(not row_valid[r.id] for r in case_rows):
        valid = False

    pre_rows = tuple(r for r in case_rows if row_valid[r.id] and r.recorded_at <= cutoff)
    post_rows = tuple(r for r in case_rows if row_valid[r.id] and r.recorded_at > cutoff)
    post_at_updated = any(r.recorded_at == updated_at for r in post_rows)

    adjacency: dict[str, set[str]] = defaultdict(set)
    for r in case_rows:
        if isinstance(r.corrects_id, str) and r.corrects_id:
            if r.corrects_id in case_row_ids or r.corrects_id in tainted_target_ids:
                adjacency[r.id].add(r.corrects_id)
                adjacency[r.corrects_id].add(r.id)
        for rec in receipts_by_id.get(r.id, ()):
            val = rec.response_value
            corr_target = val.get("corrects_id")
            if isinstance(corr_target, str) and corr_target and (
                corr_target in case_row_ids or corr_target in tainted_target_ids
            ):
                adjacency[r.id].add(corr_target)
                adjacency[corr_target].add(r.id)
    for rec in case_receipts:
        val = rec.response_value
        fid = val.get("id")
        corr_target = val.get("corrects_id")
        if isinstance(fid, str) and fid and isinstance(corr_target, str) and corr_target:
            if fid in case_row_ids or corr_target in case_row_ids or fid in tainted_target_ids:
                adjacency[fid].add(corr_target)
                adjacency[corr_target].add(fid)

    tainted_seeds = set(tainted_target_ids) | {
        r.id for r in case_rows
        if not row_valid[r.id]
    }
    tainted_chain_ids: set[str] = set()
    stack = list(tainted_seeds)
    while stack:
        node = stack.pop()
        if node in tainted_chain_ids:
            continue
        tainted_chain_ids.add(node)
        for nbr in adjacency.get(node, ()):
            if nbr not in tainted_chain_ids:
                stack.append(nbr)

    clean_pre = [r for r in pre_rows if r.id not in tainted_chain_ids]
    replaced_ids = {r.corrects_id for r in clean_pre if r.corrects_id}
    active_pre_rows = tuple(r for r in clean_pre if r.id not in replaced_ids)
    return pre_rows, post_rows, active_pre_rows, valid, post_at_updated


def _m13_store_evidence_index(state, tenant: str):
    """Build a single-pass tenant-scoped index of M13 interactions/dispatches and their official receipts/outbox/audit."""
    int_rows_by_case: dict[str, list[tuple[str, Any]]] = defaultdict(list)
    for (owner, key_id), row in getattr(state, "interactions", {}).items():
        if owner == tenant and row.tenant_id == tenant:
            int_rows_by_case[row.case_id].append((key_id, row))

    disp_rows_by_case: dict[str, list[tuple[str, Any]]] = defaultdict(list)
    for (owner, key_id), row in getattr(state, "response_dispatches", {}).items():
        if owner == tenant and row.tenant_id == tenant:
            disp_rows_by_case[row.case_id].append((key_id, row))

    int_receipts_by_id: dict[str, list[Any]] = defaultdict(list)
    int_receipts_by_case: dict[str, list[Any]] = defaultdict(list)
    disp_receipts_by_id: dict[str, list[Any]] = defaultdict(list)
    disp_receipts_by_case: dict[str, list[Any]] = defaultdict(list)
    for key, rec in getattr(state, "idempotency", {}).items():
        if isinstance(key, tuple) and key and key[0] != tenant:
            continue
        if (rec.tenant_id != tenant or rec.error is not None
                or not isinstance(rec.response_value, dict)):
            continue
        val = rec.response_value
        if rec.operation == "add_case_interaction" and rec.response_status == 201:
            iid = val.get("id")
            rcid = val.get("case_id")
            if isinstance(iid, str) and iid:
                int_receipts_by_id[iid].append(rec)
            if isinstance(rcid, str) and rcid:
                int_receipts_by_case[rcid].append(rec)
        elif rec.operation == "send_service_response" and rec.response_status == 202:
            did = val.get("id")
            rcid = val.get("case_id")
            if isinstance(did, str) and did:
                disp_receipts_by_id[did].append(rec)
            if isinstance(rcid, str) and rcid:
                disp_receipts_by_case[rcid].append(rec)

    int_audit_by_id: dict[str, list[Any]] = defaultdict(list)
    disp_audit_by_id: dict[str, list[Any]] = defaultdict(list)
    for ev in getattr(state, "audit_events", ()):
        if (ev.tenant_id != tenant or ev.result != "succeeded"
                or not isinstance(ev.aggregate_id, str) or not ev.aggregate_id):
            continue
        op = _m13_action_name(ev.action)
        if ev.aggregate_type == "case_interaction" and op == "add_case_interaction":
            int_audit_by_id[ev.aggregate_id].append(ev)
        elif ev.aggregate_type == "service_response" and op == "send_service_response":
            disp_audit_by_id[ev.aggregate_id].append(ev)

    disp_outbox_by_id: dict[str, list[Any]] = defaultdict(list)
    disp_outbox_by_case: dict[str, list[Any]] = defaultdict(list)
    for ev in scoped(getattr(state, "outbox", {}), tenant):
        if ev.aggregate_type == "service_response" and ev.event_type == "support.response_status_changed":
            if isinstance(ev.aggregate_id, str) and ev.aggregate_id:
                disp_outbox_by_id[ev.aggregate_id].append(ev)
            if isinstance(ev.payload, dict):
                rcid = ev.payload.get("case_id")
                if isinstance(rcid, str) and rcid:
                    disp_outbox_by_case[rcid].append(ev)

    return (
        int_rows_by_case, int_receipts_by_id, int_receipts_by_case, int_audit_by_id,
        disp_rows_by_case, disp_receipts_by_id, disp_receipts_by_case,
        disp_outbox_by_id, disp_outbox_by_case, disp_audit_by_id,
    )


def _verify_m13_case_interactions(
    state,
    tenant: str,
    case,
    cutoff: datetime,
    *,
    index=None,
) -> tuple[int, int, int, bool, bool]:
    """Cross-check a case's interactions against official add_case_interaction (201) receipts and audits.

    Returns ``(pre, post, confirmed_invalid, valid, post_at_updated)``.
    """
    created_at = getattr(case, "created_at", None)
    updated_at = getattr(case, "updated_at", None)
    if (not _is_aware_dt(created_at) or not _is_aware_dt(updated_at) or updated_at < created_at):
        return 0, 0, 0, False, False

    if index is None:
        index = _m13_store_evidence_index(state, tenant)
    int_rows_by_case, int_receipts_by_id, int_receipts_by_case, int_audit_by_id = index[:4]

    case_entries = int_rows_by_case.get(case.id, ())
    case_row_ids = {row.id for key_id, row in case_entries if key_id == row.id}

    pre = post = confirmed_invalid = 0
    valid = True
    post_at_updated = False

    for rec in int_receipts_by_case.get(case.id, ()):
        val = rec.response_value
        iid = val.get("id")
        if not isinstance(iid, str) or iid not in case_row_ids or val.get("tenant_id") != tenant:
            valid = False

    for key_id, row in case_entries:
        r_ok = True
        if key_id != row.id or row.version != 1:
            r_ok = False
        row_ts_ok = (
            _is_aware_dt(row.created_at)
            and _is_aware_dt(row.updated_at)
            and row.updated_at == row.created_at
            and created_at <= row.created_at <= updated_at
        )
        if not row_ts_ok:
            r_ok = False

        row_receipts = int_receipts_by_id.get(row.id, ())
        receipts_struct_ok = bool(row_receipts)
        rec_timestamps: set[datetime] = set()
        if not row_receipts:
            r_ok = False
        for rec in row_receipts:
            val = rec.response_value
            rec_ts = _parse_m13_iso(val.get("created_at"))
            rec_upd = _parse_m13_iso(val.get("updated_at")) if "updated_at" in val else rec_ts
            struct_ok = (
                val.get("id") == row.id
                and val.get("tenant_id") == tenant
                and val.get("case_id") == case.id
                and val.get("version") == 1
                and rec_ts is not None
                and rec_upd == rec_ts
                and created_at <= rec_ts <= updated_at
                and _is_aware_dt(rec.completed_at)
                and rec.completed_at >= rec_ts
            )
            if not struct_ok:
                receipts_struct_ok = False
                r_ok = False
            else:
                rec_timestamps.add(rec_ts)
                if not _is_aware_dt(row.created_at) or rec_ts != row.created_at:
                    r_ok = False
        if len(rec_timestamps) != 1:
            receipts_struct_ok = False
            r_ok = False
        auth_ts = next(iter(rec_timestamps)) if len(rec_timestamps) == 1 else None

        audits_ok_for_auth = True
        for ev in int_audit_by_id.get(row.id, ()):
            if ev.aggregate_version != 1 or not _is_aware_dt(ev.recorded_at):
                r_ok = False
                audits_ok_for_auth = False
                continue
            if not _is_aware_dt(row.created_at) or ev.recorded_at < row.created_at:
                r_ok = False
            if auth_ts is not None and ev.recorded_at < auth_ts:
                r_ok = False
                audits_ok_for_auth = False

        if r_ok:
            if row.created_at <= cutoff:
                pre += 1
            else:
                post += 1
                if row.created_at == updated_at:
                    post_at_updated = True
        else:
            valid = False
            if (
                key_id == row.id
                and row.version == 1
                and receipts_struct_ok
                and auth_ts is not None
                and audits_ok_for_auth
            ):
                confirmed_invalid += 1

    return pre, post, confirmed_invalid, valid, post_at_updated


def _verify_m13_case_dispatches(
    state,
    tenant: str,
    case,
    cutoff: datetime,
    *,
    index=None,
) -> tuple[int, int, int, bool, bool]:
    """Cross-check a case's response dispatches against send_service_response (202) receipts, v1 queued outbox, and audits.

    Does NOT require ``dispatch.updated_at >= dispatch.created_at`` because
    ``ResponseDispatchSender._complete`` stamps ``updated_at`` from wall clock
    ``utc_now()``; ``created_at`` is immutable and stamped by the service clock.
    Returns ``(pre, post, confirmed_invalid, valid, post_at_updated)``.
    """
    created_at = getattr(case, "created_at", None)
    updated_at = getattr(case, "updated_at", None)
    if (not _is_aware_dt(created_at) or not _is_aware_dt(updated_at) or updated_at < created_at):
        return 0, 0, 0, False, False

    if index is None:
        index = _m13_store_evidence_index(state, tenant)
    (
        disp_rows_by_case, disp_receipts_by_id, disp_receipts_by_case,
        disp_outbox_by_id, disp_outbox_by_case, disp_audit_by_id,
    ) = index[4:]

    case_entries = disp_rows_by_case.get(case.id, ())
    case_row_ids = {row.id for key_id, row in case_entries if key_id == row.id}

    pre = post = confirmed_invalid = 0
    valid = True
    post_at_updated = False

    for rec in disp_receipts_by_case.get(case.id, ()):
        val = rec.response_value
        did = val.get("id")
        if not isinstance(did, str) or did not in case_row_ids or val.get("tenant_id") != tenant:
            valid = False
    for ev in disp_outbox_by_case.get(case.id, ()):
        if not isinstance(ev.aggregate_id, str) or ev.aggregate_id not in case_row_ids:
            valid = False

    for key_id, row in case_entries:
        r_ok = True
        ver_ok = type(row.version) is int and row.version >= 1
        if key_id != row.id or not ver_ok:
            r_ok = False
        row_ts_ok = _is_aware_dt(row.created_at) and created_at <= row.created_at <= updated_at
        if not row_ts_ok:
            r_ok = False

        row_receipts = disp_receipts_by_id.get(row.id, ())
        receipts_struct_ok = bool(row_receipts)
        rec_timestamps: set[datetime] = set()
        if not row_receipts:
            r_ok = False
        for rec in row_receipts:
            val = rec.response_value
            rec_ts = _parse_m13_iso(val.get("created_at"))
            rec_ver = val.get("version")
            struct_ok = (
                val.get("id") == row.id
                and val.get("tenant_id") == tenant
                and val.get("case_id") == case.id
                and ver_ok
                and type(rec_ver) is int
                and 1 <= rec_ver <= row.version
                and rec_ts is not None
                and created_at <= rec_ts <= updated_at
                and _is_aware_dt(rec.completed_at)
                and rec.completed_at >= rec_ts
            )
            if not struct_ok:
                receipts_struct_ok = False
                r_ok = False
            else:
                rec_timestamps.add(rec_ts)
                if not _is_aware_dt(row.created_at) or rec_ts != row.created_at:
                    r_ok = False

        row_outbox = disp_outbox_by_id.get(row.id, ())
        v1_timestamps: set[datetime] = set()
        v1_outbox_seen = False
        outbox_struct_ok = True
        later_outbox_ts: list[datetime] = []
        for ev in row_outbox:
            ev_ver = ev.aggregate_version
            payload = ev.payload if isinstance(ev.payload, dict) else {}
            base_ok = (
                ver_ok
                and type(ev_ver) is int
                and 1 <= ev_ver <= row.version
                and payload.get("response_id") == row.id
                and payload.get("case_id") == case.id
                and _is_aware_dt(ev.occurred_at)
            )
            if not base_ok:
                outbox_struct_ok = False
                r_ok = False
                continue
            if ev_ver == 1:
                v1_outbox_seen = True
                if (
                    payload.get("state") != "queued"
                    or payload.get("receipt_id") is not None
                    or not (created_at <= ev.occurred_at <= updated_at)
                ):
                    outbox_struct_ok = False
                    r_ok = False
                else:
                    v1_timestamps.add(ev.occurred_at)
                    if not _is_aware_dt(row.created_at) or ev.occurred_at != row.created_at:
                        r_ok = False
            else:
                later_outbox_ts.append(ev.occurred_at)
                if not _is_aware_dt(row.created_at) or ev.occurred_at < row.created_at:
                    r_ok = False
        if not v1_outbox_seen:
            outbox_struct_ok = False
            r_ok = False

        all_auth_ts = rec_timestamps | v1_timestamps
        if len(all_auth_ts) != 1 or not rec_timestamps or not v1_timestamps:
            r_ok = False
            auth_ts = None
        else:
            auth_ts = next(iter(all_auth_ts))
            if any(ts < auth_ts for ts in later_outbox_ts):
                outbox_struct_ok = False
                r_ok = False

        audits_ok_for_auth = True
        for ev in disp_audit_by_id.get(row.id, ()):
            ev_ver = ev.aggregate_version
            if (
                not ver_ok
                or type(ev_ver) is not int
                or not (1 <= ev_ver <= row.version)
                or not _is_aware_dt(ev.recorded_at)
            ):
                r_ok = False
                audits_ok_for_auth = False
                continue
            if not _is_aware_dt(row.created_at) or ev.recorded_at < row.created_at:
                r_ok = False
            if auth_ts is not None and ev.recorded_at < auth_ts:
                r_ok = False
                audits_ok_for_auth = False

        if r_ok:
            if row.created_at <= cutoff:
                pre += 1
            else:
                post += 1
                if row.created_at == updated_at:
                    post_at_updated = True
        else:
            valid = False
            if (
                key_id == row.id
                and ver_ok
                and receipts_struct_ok
                and outbox_struct_ok
                and auth_ts is not None
                and audits_ok_for_auth
            ):
                confirmed_invalid += 1

    return pre, post, confirmed_invalid, valid, post_at_updated


def _reconstruct_m13_case_at_cutoff(
    state,
    tenant: str,
    item,
    cutoff: datetime,
    *,
    receipt_source: AnnualReviewReceiptPort | None = None,
    fulfillment_index=None,
    store_index=None,
) -> tuple[int, int | None, str | None, str | None]:
    """Shared M13 case history reconstruction at ``cutoff``.

    Collects full-timeline evidence across ``[1, item.version]``, cross-checks
    receipts, outbox events, audit records, and same-transaction domain artifacts
    (SLA events, case resolutions, annual review steps), and distinguishes write
    timestamps from later audit/completion timestamps.

    Returns ``(ver_at_cutoff, proven_version, status, category)``.
    ``proven_version`` is ``None`` whenever any version, timestamp, or store
    record cannot be rigorously accounted for without guessing.
    """
    from modules.service_cases.domain import CASE_CATEGORIES

    ver_cur = getattr(item, "version", None)
    created_at = getattr(item, "created_at", None)
    updated_at = getattr(item, "updated_at", None)
    if (type(ver_cur) is not int or ver_cur < 1
            or not _is_aware_dt(created_at)
            or not _is_aware_dt(updated_at)
            or updated_at < created_at):
        return (max(1, ver_cur) if type(ver_cur) is int else 1, None, None, None)

    if ver_cur == 1 and updated_at != created_at:
        return 1, None, None, None
    if updated_at > cutoff and ver_cur <= 1:
        return 1, None, None, None

    ver_info: dict[int, dict[str, Any]] = {}

    def _entry(v: int) -> dict[str, Any]:
        info = ver_info.get(v)
        if info is None:
            info = {
                "ops": set(),
                "auth_ts": [],
                "audit_ts": [],
                "completed_ts": [],
                "states": set(),
                "categories": set(),
                "conflict": False,
                "state_conflict": False,
            }
            ver_info[v] = info
        return info

    def _has_unique_auth(info: dict[str, Any]) -> bool:
        return not info["conflict"] and len(set(info["auth_ts"])) == 1

    v1 = _entry(1)
    v1["auth_ts"].append(created_at)
    v1["states"].add("new")

    timeline_conflict = False
    read_only_pre_vers: set[int] = set()
    unverified_corr_audit_vers: set[int] = set()

    # 1. Idempotency receipts (full timeline).
    for key, rec in getattr(state, "idempotency", {}).items():
        if isinstance(key, tuple) and key and key[0] != tenant:
            continue
        if (rec.tenant_id != tenant or rec.error is not None
                or rec.response_status not in {200, 201}
                or not isinstance(rec.response_value, dict)):
            continue
        val = rec.response_value
        if rec.operation in M13_RECEIPT_CASE_OPS or rec.operation == "save_case_progress":
            if val.get("id") != item.id or val.get("tenant_id") != tenant:
                continue
            ver = val.get("version")
            st = val.get("state")
            if type(ver) is int and ver > ver_cur:
                timeline_conflict = True
                continue
            if type(ver) is not int or not (1 <= ver <= ver_cur) or st not in M13_CASE_STATES:
                continue
            info = _entry(ver)
            if ver == ver_cur and (
                st != item.status
                or ("category" in val and val.get("category") != item.category)
            ):
                info["conflict"] = True
                timeline_conflict = True
                continue
            raw_updated = val.get("updated_at")
            u_ts = _parse_m13_iso(raw_updated)
            c_ts = rec.completed_at if _is_aware_dt(rec.completed_at) else None
            if raw_updated is not None and u_ts is None:
                info["conflict"] = True
                timeline_conflict = True
                continue
            if u_ts is not None:
                if (not (created_at <= u_ts <= updated_at)
                        or (c_ts is not None and c_ts < u_ts)
                        or (ver == 1 and u_ts != created_at)
                        or (ver == ver_cur and u_ts != updated_at)):
                    info["conflict"] = True
                    timeline_conflict = True
                    continue
                info["auth_ts"].append(u_ts)
            if c_ts is not None:
                if c_ts < created_at:
                    info["conflict"] = True
                    timeline_conflict = True
                    continue
                info["completed_ts"].append(c_ts)
            if ver > 1:
                info["ops"].add(rec.operation)
            info["states"].add(st)
            raw_cat = val.get("category")
            info["categories"].add(raw_cat if isinstance(raw_cat, str) and raw_cat in CASE_CATEGORIES else None)
        elif rec.operation == "update_annual_review":
            if val.get("case_id") != item.id:
                continue
            ver = val.get("version")
            st = val.get("case_state")
            if type(ver) is int and ver > ver_cur:
                timeline_conflict = True
                continue
            if type(ver) is not int or not (2 <= ver <= ver_cur) or st not in {"assigned", "waiting_customer"}:
                continue
            info = _entry(ver)
            if ver == ver_cur and st != item.status:
                info["conflict"] = True
                timeline_conflict = True
                continue
            hist = val.get("history")
            raw_last = (
                hist[-1].get("recorded_at")
                if isinstance(hist, list) and hist and isinstance(hist[-1], dict)
                else None
            )
            last_recorded = _parse_m13_iso(raw_last)
            c_ts = rec.completed_at if _is_aware_dt(rec.completed_at) else None
            if raw_last is not None and last_recorded is None:
                info["conflict"] = True
                timeline_conflict = True
                continue
            if last_recorded is not None:
                if (not (created_at <= last_recorded <= updated_at)
                        or (c_ts is not None and c_ts < last_recorded)
                        or (ver == ver_cur and last_recorded != updated_at)):
                    info["conflict"] = True
                    timeline_conflict = True
                    continue
                info["auth_ts"].append(last_recorded)
            if c_ts is not None:
                if c_ts < created_at:
                    info["conflict"] = True
                    timeline_conflict = True
                    continue
                info["completed_ts"].append(c_ts)
            info["ops"].add("update_annual_review")
            info["states"].add(st)
        elif rec.operation == "receive_annual_review_due":
            if val.get("case_id") != item.id:
                continue
            ver = val.get("version")
            if type(ver) is int and ver > ver_cur:
                timeline_conflict = True
                continue
            if (type(ver) is int and 1 <= ver < ver_cur
                    and _is_aware_dt(rec.completed_at)
                    and created_at <= rec.completed_at <= updated_at
                    and rec.completed_at <= cutoff):
                read_only_pre_vers.add(ver)

    # 2. Outbox events (full timeline).
    for ev in scoped(getattr(state, "outbox", {}), tenant):
        if ev.aggregate_type != "service_case" or ev.aggregate_id != item.id:
            continue
        ver = ev.aggregate_version
        if type(ver) is int and ver > ver_cur:
            timeline_conflict = True
            continue
        if type(ver) is not int or not (1 <= ver <= ver_cur):
            continue
        info = _entry(ver)
        if (not _is_aware_dt(ev.occurred_at)
                or not (created_at <= ev.occurred_at <= updated_at)
                or (ver == 1 and ev.occurred_at != created_at)
                or (ver == ver_cur and ev.occurred_at != updated_at)):
            info["conflict"] = True
            timeline_conflict = True
            continue
        if ev.event_type == "support.case_opened":
            info["auth_ts"].append(ev.occurred_at)
            info["states"].add("new")
            if isinstance(ev.payload, dict) and "category" in ev.payload:
                ev_cat = ev.payload.get("category")
                if ver == ver_cur == 1 and ev_cat != item.category:
                    info["conflict"] = True
                    timeline_conflict = True
                    continue
                info["categories"].add(ev_cat if isinstance(ev_cat, str) and ev_cat in CASE_CATEGORIES else None)
        elif ev.event_type == "support.case_resolved":
            info["auth_ts"].append(ev.occurred_at)
            info["ops"].add("resolve_service_case")
            info["states"].add("resolved")
        elif ev.event_type == "support.case_escalated":
            info["auth_ts"].append(ev.occurred_at)
            info["ops"].add("escalate_service_case")

    # 3. Audit events (full timeline; audit.recorded_at is >= write_ts, NOT write_ts).
    for ev in getattr(state, "audit_events", ()):
        if (ev.tenant_id != tenant or ev.aggregate_type != "service_case"
                or ev.aggregate_id != item.id or ev.result != "succeeded"):
            continue
        ver = ev.aggregate_version
        op = _m13_action_name(ev.action)
        if type(ver) is int and ver > ver_cur:
            timeline_conflict = True
            continue
        if type(ver) is not int or not (1 <= ver <= ver_cur):
            continue
        if not _is_aware_dt(ev.recorded_at) or ev.recorded_at < created_at:
            _entry(ver)["conflict"] = True
            timeline_conflict = True
            continue
        if op in M13_READ_ONLY_AUDIT_ACTIONS:
            if ver < ver_cur and ev.recorded_at <= cutoff:
                read_only_pre_vers.add(ver)
            continue
        if op == "receive_annual_review_due":
            if ver == 1:
                _entry(1)["audit_ts"].append(ev.recorded_at)
            else:
                unverified_corr_audit_vers.add(ver)
            continue
        info = _entry(ver)
        if ver > 1:
            info["ops"].add(op)
        info["audit_ts"].append(ev.recorded_at)
        if op in M13_DETERMINISTIC_AUDIT_STATES:
            info["states"].add(M13_DETERMINISTIC_AUDIT_STATES[op])

    # 4. Same-transaction domain artifacts (full timeline).
    sla_ts_by_op: dict[str, list[datetime]] = defaultdict(list)
    for ev in scoped(getattr(state, "sla_events", {}), tenant):
        if ev.case_id != item.id:
            continue
        if not _is_aware_dt(ev.occurred_at) or not (created_at <= ev.occurred_at <= updated_at):
            timeline_conflict = True
            continue
        mapped_op = M13_SLA_ACTION_TO_OP.get(ev.action)
        if mapped_op == "open":
            if ev.occurred_at != created_at:
                v1["conflict"] = True
                timeline_conflict = True
        elif mapped_op is not None:
            sla_ts_by_op[mapped_op].append(ev.occurred_at)

    resolution_ts_list: list[datetime] = []
    for res in scoped(getattr(state, "case_resolutions", {}), tenant):
        if res.case_id != item.id:
            continue
        if not _is_aware_dt(res.resolved_at) or not (created_at <= res.resolved_at <= updated_at):
            timeline_conflict = True
            continue
        resolution_ts_list.append(res.resolved_at)

    review_obj = getattr(item, "annual_review", None)
    raw_review_history = getattr(review_obj, "history", None) if review_obj is not None else None
    review_step_entries: list[tuple[datetime, str]] = []
    declined_ts_list: list[datetime] = []
    if isinstance(raw_review_history, (list, tuple)):
        for step in raw_review_history:
            step_recorded = getattr(step, "recorded_at", None)
            step_action = getattr(step, "action", None)
            if step_action not in {"scheduled", "rescheduled", "no_response", "declined"}:
                continue
            if not _is_aware_dt(step_recorded) or not (created_at <= step_recorded <= updated_at):
                timeline_conflict = True
                continue
            if step_action == "declined":
                declined_ts_list.append(step_recorded)
            else:
                review_step_entries.append((
                    step_recorded,
                    "waiting_customer" if step_action == "no_response" else "assigned",
                ))

    # 5. Per-version internal consistency check.
    if set(v1["auth_ts"]) != {created_at} or any(a < created_at for a in v1["audit_ts"]) or any(c < created_at for c in v1["completed_ts"]):
        v1["conflict"] = True
        timeline_conflict = True
    for v in sorted(ver_info):
        if v < 2:
            continue
        info = ver_info[v]
        if len(info["ops"]) > 1:
            info["conflict"] = True
            timeline_conflict = True
        unique_auth = set(info["auth_ts"])
        if len(unique_auth) > 1:
            info["conflict"] = True
            timeline_conflict = True
        elif len(unique_auth) == 1:
            ts = next(iter(unique_auth))
            if (any(a < ts for a in info["audit_ts"])
                    or any(c < ts for c in info["completed_ts"])
                    or (v == ver_cur and ts != updated_at)):
                info["conflict"] = True
                timeline_conflict = True
        if len(info["states"]) > 1:
            info["state_conflict"] = True

    # 6. Cross-check and pair SLA events, resolutions, and review steps against ver_info.
    unversioned_events: list[tuple[datetime, int, str, Any]] = []
    for op in sorted(M13_SLA_EMITTING_OPS):
        rem_sla = sorted(sla_ts_by_op.get(op, ()))
        if not rem_sla:
            continue
        op_vers = sorted(
            v for v, info in ver_info.items()
            if v >= 2 and not info["conflict"] and len(info["ops"]) == 1 and next(iter(info["ops"])) == op
        )
        with_auth = [v for v in op_vers if _has_unique_auth(ver_info[v])]
        audit_only = [
            v for v in op_vers
            if not ver_info[v]["auth_ts"] and (ver_info[v]["audit_ts"] or ver_info[v]["completed_ts"])
        ]
        uncorroborated_with_auth: list[int] = []
        for v in with_auth:
            ts = ver_info[v]["auth_ts"][0]
            if ts in rem_sla:
                rem_sla.remove(ts)
            else:
                uncorroborated_with_auth.append(v)
        if uncorroborated_with_auth and rem_sla:
            for v in uncorroborated_with_auth:
                ver_info[v]["conflict"] = True
            timeline_conflict = True
        elif audit_only and rem_sla and not uncorroborated_with_auth:
            if (len(audit_only) == len(rem_sla)
                    and all(
                        all(a >= s_ts for a in ver_info[v]["audit_ts"])
                        and all(c >= s_ts for c in ver_info[v]["completed_ts"])
                        and (v != ver_cur or s_ts == updated_at)
                        for v, s_ts in zip(audit_only, rem_sla)
                    )):
                for v, s_ts in zip(audit_only, rem_sla):
                    ver_info[v]["auth_ts"].append(s_ts)
                rem_sla = []
            else:
                for v in audit_only:
                    ver_info[v]["conflict"] = True
                timeline_conflict = True
        prio, st = _m13_sla_unversioned_spec(op)
        for s_ts in rem_sla:
            unversioned_events.append((s_ts, prio, op, st))

    # Cross-check CaseResolution and ReviewStep("declined") against resolve_service_case.
    if resolution_ts_list or declined_ts_list:
        res_ops = sorted(
            v for v, info in ver_info.items()
            if v >= 2 and not info["conflict"]
            and len(info["ops"]) == 1 and next(iter(info["ops"])) == "resolve_service_case"
        )
        res_auth_vers = [v for v in res_ops if _has_unique_auth(ver_info[v])]
        res_audit_only = [
            v for v in res_ops
            if not ver_info[v]["auth_ts"] and (ver_info[v]["audit_ts"] or ver_info[v]["completed_ts"])
        ]
        if resolution_ts_list:
            known_res_ts = [ver_info[v]["auth_ts"][0] for v in res_auth_vers]
            unv_res_ts = [ts for ts, _, op, _ in unversioned_events if op == "resolve_service_case"]
            remaining_res_auth = list(res_auth_vers)
            unmatched_res: list[datetime] = []
            for r_ts in sorted(resolution_ts_list):
                hit_v = next((v for v in remaining_res_auth if ver_info[v]["auth_ts"][0] == r_ts), None)
                if hit_v is not None:
                    remaining_res_auth.remove(hit_v)
                    known_res_ts.remove(r_ts)
                elif r_ts in unv_res_ts:
                    unv_res_ts.remove(r_ts)
                else:
                    unmatched_res.append(r_ts)
            if remaining_res_auth and unmatched_res:
                for v in remaining_res_auth:
                    ver_info[v]["conflict"] = True
                timeline_conflict = True
            elif res_audit_only and unmatched_res and not remaining_res_auth:
                if (len(res_audit_only) == len(unmatched_res)
                        and all(
                            all(a >= r_ts for a in ver_info[v]["audit_ts"])
                            and all(c >= r_ts for c in ver_info[v]["completed_ts"])
                            and (v != ver_cur or r_ts == updated_at)
                            for v, r_ts in zip(res_audit_only, unmatched_res)
                        )):
                    for v, r_ts in zip(res_audit_only, unmatched_res):
                        ver_info[v]["auth_ts"].append(r_ts)
                        res_auth_vers.append(v)
                    unmatched_res = []
                else:
                    for v in res_audit_only:
                        ver_info[v]["conflict"] = True
                    timeline_conflict = True
            for r_ts in unmatched_res:
                unversioned_events.append((r_ts, 2, "resolve_service_case", "resolved"))

        if declined_ts_list:
            all_res_ts = (
                [ver_info[v]["auth_ts"][0] for v in res_auth_vers if _has_unique_auth(ver_info[v])]
                + [ts for ts, _, op, _ in unversioned_events if op == "resolve_service_case"]
            )
            for d_ts in sorted(declined_ts_list):
                if d_ts in all_res_ts:
                    all_res_ts.remove(d_ts)
                else:
                    unversioned_events.append((d_ts, 2, "resolve_service_case", "resolved"))

    # Cross-check ReviewStep (scheduled/rescheduled/no_response) against update_annual_review.
    if review_step_entries:
        rem_steps = sorted(review_step_entries, key=lambda pair: (pair[0], pair[1]))
        rev_vers = sorted(
            v for v, info in ver_info.items()
            if v >= 2 and not info["conflict"]
            and len(info["ops"]) == 1 and next(iter(info["ops"])) == "update_annual_review"
        )
        with_auth = [v for v in rev_vers if _has_unique_auth(ver_info[v])]
        audit_only = [
            v for v in rev_vers
            if not ver_info[v]["auth_ts"] and (ver_info[v]["audit_ts"] or ver_info[v]["completed_ts"])
        ]
        uncorroborated_with_auth = []
        for v in with_auth:
            ts = ver_info[v]["auth_ts"][0]
            hit_idx = next((idx for idx, (s_ts, _s_st) in enumerate(rem_steps) if s_ts == ts), None)
            if hit_idx is not None:
                _s_ts, s_st = rem_steps.pop(hit_idx)
                ver_info[v]["states"].add(s_st)
                if len(ver_info[v]["states"]) > 1:
                    ver_info[v]["state_conflict"] = True
            else:
                uncorroborated_with_auth.append(v)
        if uncorroborated_with_auth and rem_steps:
            for v in uncorroborated_with_auth:
                ver_info[v]["conflict"] = True
            timeline_conflict = True
        elif audit_only and rem_steps and not uncorroborated_with_auth:
            if (len(audit_only) == len(rem_steps)
                    and all(
                        all(a >= s_ts for a in ver_info[v]["audit_ts"])
                        and all(c >= s_ts for c in ver_info[v]["completed_ts"])
                        and (v != ver_cur or s_ts == updated_at)
                        for v, (s_ts, _s_st) in zip(audit_only, rem_steps)
                    )):
                for v, (s_ts, s_st) in zip(audit_only, rem_steps):
                    ver_info[v]["auth_ts"].append(s_ts)
                    ver_info[v]["states"].add(s_st)
                    if len(ver_info[v]["states"]) > 1:
                        ver_info[v]["state_conflict"] = True
                rem_steps = []
            else:
                for v in audit_only:
                    ver_info[v]["conflict"] = True
                timeline_conflict = True
        for s_ts, s_st in rem_steps:
            unversioned_events.append((s_ts, 2, "update_annual_review", s_st))

    # 7. Cross-version monotonicity check.
    ordered_auth = [
        (v, ver_info[v]["auth_ts"][0])
        for v in sorted(ver_info)
        if _has_unique_auth(ver_info[v])
    ]
    for (v_a, ts_a), (v_b, ts_b) in zip(ordered_auth, ordered_auth[1:]):
        if ts_a > ts_b:
            ver_info[v_a]["conflict"] = True
            ver_info[v_b]["conflict"] = True
            timeline_conflict = True
    for v_a, ts_a in ordered_auth:
        for v_b in sorted(ver_info):
            if v_b <= v_a:
                continue
            audit_list = ver_info[v_b]["audit_ts"]
            if audit_list and any(a < ts_a for a in audit_list):
                ver_info[v_b]["conflict"] = True
                timeline_conflict = True

    # 8. Classify every version v >= 2 relative to cutoff (write time vs audit time).
    first_proven_post_ver = min(
        (v for v, info in ver_info.items()
         if v >= 2 and _has_unique_auth(info) and info["auth_ts"][0] > cutoff),
        default=None,
    )
    side: dict[int, str] = {}
    for v in sorted(ver_info):
        if v < 2:
            continue
        info = ver_info[v]
        if info["conflict"]:
            side[v] = "conflict"
        elif _has_unique_auth(info):
            side[v] = "pre" if info["auth_ts"][0] <= cutoff else "post"
        else:
            upper = info["audit_ts"] + info["completed_ts"]
            if not upper:
                side[v] = "conflict"
            elif max(upper) <= cutoff:
                side[v] = "pre"
            elif first_proven_post_ver is not None and v > first_proven_post_ver:
                side[v] = "post"
            else:
                side[v] = "ambiguous"

    # 9. Split non-versioned stores using official creation-time evidence.
    if store_index is None:
        store_index = _m13_store_evidence_index(state, tenant)
    interactions_pre, interactions_post, interactions_confirmed_invalid, int_valid, int_post_at_updated = (
        _verify_m13_case_interactions(state, tenant, item, cutoff, index=store_index)
    )
    dispatches_pre, dispatches_post, dispatches_confirmed_invalid, disp_valid, disp_post_at_updated = (
        _verify_m13_case_dispatches(state, tenant, item, cutoff, index=store_index)
    )
    if fulfillment_index is None:
        fulfillment_index = _m13_fulfillment_evidence_index(state, tenant)
    pre_fulfs, post_fulfs, _active_fulfs, fulf_valid, fulf_post_at_updated = _verify_m13_case_fulfillments(
        state, tenant, item, cutoff, index=fulfillment_index,
    )
    fulfillments_pre, fulfillments_post = len(pre_fulfs), len(post_fulfs)

    corrs_pre = corrs_post = 0
    corrs_valid = True
    corr_post_at_updated = False
    pre_vers = {v for v in ver_info if v >= 2 and side.get(v) == "pre"}
    post_vers = {v for v in ver_info if v >= 2 and side.get(v) == "post"}
    if review_obj is not None:
        verified_corrs = _verified_annual_review_corrections(
            state, tenant, item, receipt_source=receipt_source, as_of=cutoff,
        )
        if verified_corrs is not None:
            for applied_at, corrob_upper, *_ in verified_corrs:
                if corrob_upper <= cutoff:
                    corrs_pre += 1
                elif applied_at > cutoff:
                    corrs_post += 1
                    if applied_at == updated_at:
                        corr_post_at_updated = True
                else:
                    corrs_valid = False
        else:
            corrs_valid = False
            raw_corrs = getattr(review_obj, "corrections", None)
            raw_len = len(raw_corrs) if isinstance(raw_corrs, (list, tuple)) else 0
            corrs_pre = min(raw_len, len(unverified_corr_audit_vers - ({1} | pre_vers)))

    stores_valid = int_valid and disp_valid and fulf_valid and corrs_valid

    has_side_conflict = any(side.get(v) == "conflict" for v in ver_info if v >= 2)
    if updated_at <= cutoff:
        rows_by_case, _rows_by_id, receipts_by_id, receipts_by_case, _audit_by_id, _outbox_by_id = fulfillment_index
        case_fulf_rows = rows_by_case.get(item.id, ())
        case_fulf_receipts = list(receipts_by_case.get(item.id, ()))
        for r in case_fulf_rows:
            case_fulf_receipts.extend(receipts_by_id.get(r.id, ()))
        fulf_ts_conflict = any(
            not _is_aware_dt(r.recorded_at) or not (created_at <= r.recorded_at <= updated_at)
            for r in case_fulf_rows
        ) or any(
            rec_ts is None
            or not (created_at <= rec_ts <= updated_at)
            or not _is_aware_dt(rec.completed_at)
            or rec.completed_at < rec_ts
            for rec in case_fulf_receipts
            for rec_ts in (_parse_m13_iso(rec.response_value.get("recorded_at")),)
        )
        has_state_conflict = any(info["state_conflict"] for info in ver_info.values())
        updated_at_contradicted = (
            timeline_conflict
            or v1["conflict"]
            or has_side_conflict
            or has_state_conflict
            or not int_valid
            or not disp_valid
            or fulf_ts_conflict
            or not corrs_valid
        )
        if updated_at_contradicted:
            return 1, None, None, None
        cat = item.category if isinstance(item.category, str) and item.category in CASE_CATEGORIES else None
        proven = ver_cur if stores_valid else None
        return ver_cur, proven, item.status, cat

    # 10. Compute ver_at_cutoff and proven_version.
    pre_unversioned = [e for e in unversioned_events if e[0] <= cutoff]
    post_unversioned = [e for e in unversioned_events if e[0] > cutoff]
    counted_ver = (
        1 + len(pre_vers) + len(pre_unversioned)
        + interactions_pre + dispatches_pre + fulfillments_pre + corrs_pre
    )
    observed_pre = {1} | pre_vers | read_only_pre_vers
    ver_at_cutoff = max(1, min(ver_cur - 1, max(max(observed_pre), counted_ver)))

    has_unproven_ver = (
        timeline_conflict
        or v1["conflict"]
        or any(side.get(v) in {"conflict", "ambiguous"} for v in ver_info if v >= 2)
    )
    total_pre = counted_ver
    total_post = (
        len(post_vers) + len(post_unversioned)
        + interactions_post + dispatches_post + fulfillments_post + corrs_post
    )
    proven_version: int | None = None
    if (
        not has_unproven_ver
        and stores_valid
        and ver_cur not in pre_vers
        and all(v <= ver_at_cutoff for v in pre_vers)
        and all(v > ver_at_cutoff for v in post_vers)
        and total_pre == ver_at_cutoff
        and (
            total_pre + total_post == ver_cur
            or (total_post == 0 and total_pre == ver_cur - 1 and ver_cur not in ver_info)
        )
    ):
        proven_version = ver_at_cutoff

    # 11. Reconstruct category at cutoff (fail closed on conflict or unproven unsafe ops).
    first_post_ver = min(post_vers | {ver_cur})
    occupied_before_first_post = (
        1
        + sum(1 for v in ver_info if 2 <= v < first_post_ver)
        + len(pre_unversioned)
        + interactions_pre + dispatches_pre + fulfillments_pre + corrs_pre
    )
    free_slots_before_first_post = (first_post_ver - 1) - occupied_before_first_post
    has_known_at_updated_at = (
        ver_cur in ver_info
        or any(u_ts == updated_at for u_ts, _, _, _ in post_unversioned)
        or int_post_at_updated
        or disp_post_at_updated
        or fulf_post_at_updated
        or corr_post_at_updated
        or interactions_confirmed_invalid > 0
        or dispatches_confirmed_invalid > 0
    )
    accounted_all = (
        len(ver_info)
        + len(unversioned_events)
        + interactions_pre + interactions_post + interactions_confirmed_invalid
        + dispatches_pre + dispatches_post + dispatches_confirmed_invalid
        + fulfillments_pre + fulfillments_post
        + corrs_pre + corrs_post
    )
    unaccounted_could_be_pre = ver_cur - accounted_all - (0 if has_known_at_updated_at else 1)
    pre_order_ok = all(v < first_post_ver for v in pre_vers)

    pre_categories = {
        v: ver_info[v]["categories"]
        for v in ({1} | pre_vers)
        if ver_info[v]["categories"]
    }
    category: str | None = None
    if review_obj is not None:
        category = item.category if isinstance(item.category, str) and item.category in CASE_CATEGORIES else None
    elif not timeline_conflict and not v1["conflict"] and not has_side_conflict and pre_categories:
        last = max(pre_categories)

        def _op_of(v: int) -> str:
            return next(iter(ver_info[v]["ops"])) if len(ver_info[v]["ops"]) == 1 else "unknown"

        has_ambig_unsafe = any(
            side.get(v) == "ambiguous" and _op_of(v) not in M13_CATEGORY_SAFE_OPS
            for v in ver_info if v >= 2
        )
        has_pre_unsafe_after_last = any(
            v > last and side.get(v) == "pre" and _op_of(v) not in M13_CATEGORY_SAFE_OPS
            for v in ver_info if v >= 2
        )
        last_ts = (
            ver_info[last]["auth_ts"][0]
            if _has_unique_auth(ver_info[last])
            else (min(ver_info[last]["audit_ts"]) if ver_info[last]["audit_ts"] else None)
        )
        has_unv_unsafe_pre = any(
            op not in M13_CATEGORY_SAFE_OPS
            and (last < ver_at_cutoff or last_ts is None or u_ts >= last_ts)
            for u_ts, _, op, _ in pre_unversioned
        )
        unfilled_after_last = (
            (first_post_ver - last - 1)
            - sum(1 for v in ver_info if last < v < first_post_ver)
        )
        has_unlocated_possible_reclass = (
            not pre_order_ok
            or last >= first_post_ver
            or free_slots_before_first_post < 0
            or unaccounted_could_be_pre < 0
            or (
                unaccounted_could_be_pre > 0
                and unfilled_after_last > 0
                and free_slots_before_first_post > 0
            )
        )
        if (
            len(pre_categories[last]) == 1
            and (last == ver_at_cutoff or counted_ver >= ver_at_cutoff)
            and not has_ambig_unsafe
            and not has_pre_unsafe_after_last
            and not has_unv_unsafe_pre
            and not has_unlocated_possible_reclass
        ):
            category = next(iter(pre_categories[last]))

    # 12. Replay status at cutoff.
    has_capability = (category in {"research_question", "complaint"} or review_obj is not None)
    ordered_pre_versioned: list[tuple[int, datetime, str, Any, bool]] = []
    for v in sorted({1} | pre_vers):
        info = ver_info[v]
        if v == 1:
            op = "open"
            ts = created_at
        else:
            op = next(iter(info["ops"])) if len(info["ops"]) == 1 else "unknown"
            ts = (
                info["auth_ts"][0]
                if _has_unique_auth(info)
                else min(info["audit_ts"] + info["completed_ts"])
            )
        if info["state_conflict"]:
            st: Any = None
            conflict = True
        elif len(info["states"]) == 1:
            st = next(iter(info["states"]))
            conflict = False
        elif op == "request_case_research":
            st = _PRESERVE_STATE
            conflict = False
        else:
            st = _UNKNOWN_STATE
            conflict = False
        ordered_pre_versioned.append((v, ts, op, st, conflict))

    ordered_pre_unversioned = sorted(pre_unversioned, key=lambda row: (row[0], row[1], row[2]))

    if timeline_conflict or v1["conflict"] or has_side_conflict:
        status: str | None = None
    else:
        status = "new"
        vi = ui = 0
        while vi < len(ordered_pre_versioned) or ui < len(ordered_pre_unversioned):
            take_unv = False
            if ui < len(ordered_pre_unversioned):
                if vi >= len(ordered_pre_versioned):
                    take_unv = True
                else:
                    u_ts, u_prio, _, _ = ordered_pre_unversioned[ui]
                    v_ts = ordered_pre_versioned[vi][1]
                    if u_ts < v_ts or (u_ts == v_ts and u_prio <= 0):
                        take_unv = True
            if take_unv:
                _, _, op, st = ordered_pre_unversioned[ui]
                conflict = False
                ui += 1
            else:
                _, _, op, st, conflict = ordered_pre_versioned[vi]
                vi += 1

            if conflict:
                status = None
            elif st is _PRESERVE_STATE or (op == "request_case_research" and st is _UNKNOWN_STATE):
                continue
            elif st is not _UNKNOWN_STATE:
                status = st
            elif op == "assign_service_case":
                if has_capability or status in {"new", "triaged"}:
                    status = "assigned"
            else:
                status = None

        if counted_ver < ver_at_cutoff:
            top = next((row for row in ordered_pre_versioned if row[0] == ver_at_cutoff), None)
            has_direct_proof = (
                top is not None
                and not top[4]
                and isinstance(top[3], str)
                and not any(u_ts > top[1] for u_ts, _, _, _ in ordered_pre_unversioned)
            )
            if not has_direct_proof:
                status = None
        if status is not None:
            last_direct_status_ver = max(
                (row[0] for row in ordered_pre_versioned if not row[4] and isinstance(row[3], str)),
                default=0,
            )
            unfilled_after_status = (
                (first_post_ver - last_direct_status_ver - 1)
                - sum(1 for v in ver_info if last_direct_status_ver < v < first_post_ver)
            )
            if (
                not pre_order_ok
                or last_direct_status_ver >= first_post_ver
                or free_slots_before_first_post < 0
                or unaccounted_could_be_pre < 0
                or (
                    unaccounted_could_be_pre > 0
                    and unfilled_after_status > 0
                    and free_slots_before_first_post > 0
                )
            ):
                status = None

    return ver_at_cutoff, proven_version, status, category


def _m13_case_at_cutoff(
    state,
    tenant: str,
    item,
    cutoff: datetime,
    *,
    receipt_source: AnnualReviewReceiptPort | None = None,
    fulfillment_index=None,
    store_index=None,
) -> tuple[int, str | None, str | None]:
    """Reconstruct an M13 ServiceCase's (version, status, category) as of cutoff without leaking later mutations.

    Returns ``None`` for status/category when the pre-cutoff value cannot be proven
    from verifiable records (missing receipts/history, conflicting evidence, or an
    unaccounted version gap).
    """
    ver_at_cutoff, _proven_version, status, category = _reconstruct_m13_case_at_cutoff(
        state, tenant, item, cutoff,
        receipt_source=receipt_source, fulfillment_index=fulfillment_index, store_index=store_index,
    )
    return ver_at_cutoff, status, category


def _m13_case_version_at_cutoff(
    state,
    tenant: str,
    item,
    cutoff: datetime,
    *,
    receipt_source: AnnualReviewReceiptPort | None = None,
    fulfillment_index=None,
    store_index=None,
) -> int | None:
    """Prove an M13 ServiceCase's exact version at cutoff without leaking later versions or guessing.

    Returns ``None`` when the pre-cutoff version cannot be completely accounted for
    across ``[item.created_at, item.updated_at]``.
    """
    _ver_at_cutoff, proven_version, _status, _category = _reconstruct_m13_case_at_cutoff(
        state, tenant, item, cutoff,
        receipt_source=receipt_source, fulfillment_index=fulfillment_index, store_index=store_index,
    )
    return proven_version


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
        annual_review_receipt_source: AnnualReviewReceiptPort | None = None,
    ):
        self.store = store
        self.world = world
        self.policy = policy
        self.customer_result_source = customer_result_source
        self.forecast_source = forecast_source
        self.annual_review_receipt_source = annual_review_receipt_source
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
            return self._read(tenant, "M13", lambda state: self._complaints(
                state, tenant, period, self.annual_review_receipt_source,
            )) or self._absent("M13")
        if identifier == "first_contact_resolution_rate":
            return self._read(tenant, "M13", lambda state: self._first_contact_resolution(
                state, tenant, period, self.annual_review_receipt_source,
            )) or self._absent("M13")
        if identifier == "obligation_completion_rate":
            return self._read(tenant, "M13", lambda state: self._obligations(
                state, tenant, period, self.annual_review_receipt_source,
            )) or self._absent("M13")
        if identifier in {"same_source_upgrade_rate", "rule_conversion_rate"}:
            return self._read(tenant, "M10", lambda state: self._crm(state, tenant, identifier, period)) or self._absent("M10")
        if identifier == "service_cost_per_customer":
            statement = self._statement(tenant, period)
            if statement:
                return (self._read(tenant, "M14", lambda state: self._unit_cost(
                            state, tenant, period, statement, self.policy_approved))
                        or self._absent("M14"))
            return self._read(tenant, "M13", lambda state: self._service_cost(
                state, tenant, period, self.annual_review_receipt_source,
            )) or self._absent("M13")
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
                if policy.contract_profile == "ux5_extended" and rule and rule.status == "approved" and rule.effective_from <= at:
                    sample_refs.append(Evidence("M10", "source_rule", f"S05@{number}", rule.effective_from, rule_version))
                samples.append(Sample(
                    item.id, at, Decimal(int(renewed)), Decimal(1), tuple(dict.fromkeys(sample_refs)), group,
                    minimum_sample=min_sample, outcome=outcome, context=context,
                    source_code="S05", service_chain=_service_chain_for(item.feature_code),
                    rule_version=rule_version,
                ))
        return Dataset("m02/m10-expiry-s05-v2", tuple(samples), tuple(sorted(gaps)))

    @staticmethod
    def _complaints(state, tenant, period, receipt_source: AnnualReviewReceiptPort | None = None):
        rows = []
        fulf_index = _m13_fulfillment_evidence_index(state, tenant)
        store_index = _m13_store_evidence_index(state, tenant)
        for item in scoped(state.cases, tenant):
            if item.created_at > period.as_of or not period.contains(item.created_at):
                continue
            ver, status, category = _m13_case_at_cutoff(
                state, tenant, item, period.as_of,
                receipt_source=receipt_source, fulfillment_index=fulf_index, store_index=store_index,
            )
            is_complaint = category == "complaint"
            ref = Evidence(
                "M13", "service_case", item.id, item.created_at, str(ver),
                link=f"/support/{item.id}", link_roles=frozenset({"service_supervisor"}),
            )
            rows.append(Sample(
                item.id, item.created_at, Decimal(int(is_complaint)), Decimal(int(category is not None)), (ref,),
                state="observed" if category else "diagnostic",
                outcome=None if category is None else "complaint" if is_complaint else "non_complaint",
                context={"category": category, "case_state": status},
            ))
        gaps = (CASE_CATEGORY_GAP,) if any(row.state == "diagnostic" for row in rows) else ()
        return Dataset("m13-service-cases-v1", tuple(rows), gaps)

    @staticmethod
    def _first_contact_resolution(state, tenant, period, receipt_source: AnnualReviewReceiptPort | None = None):
        cases_by_id = {item.id: item for item in scoped(state.cases, tenant)}
        corrupt_history: dict[str, bool] = defaultdict(bool)

        # Resolutions (all-time and pre-cutoff) across strictly tenant-scoped stores.
        res_records_pre: dict[str, list[tuple[datetime, int, str, Evidence]]] = defaultdict(list)
        res_ids_pre: dict[str, set[str]] = defaultdict(set)
        res_ids_all: dict[str, set[str]] = defaultdict(set)
        sla_res_pre: dict[str, set[str]] = defaultdict(set)
        sla_res_all: dict[str, set[str]] = defaultdict(set)
        outbox_res_pre: dict[str, set[int]] = defaultdict(set)
        outbox_res_all: dict[str, set[int]] = defaultdict(set)
        audit_res_pre: dict[str, set[int]] = defaultdict(set)
        audit_res_all: dict[str, set[int]] = defaultdict(set)
        idem_res_pre: dict[str, set[int]] = defaultdict(set)
        idem_res_all: dict[str, set[int]] = defaultdict(set)
        first_resolved: dict[str, datetime] = {}

        def _note_resolved(case_id: str, ts: datetime) -> None:
            if ts <= period.as_of:
                prior = first_resolved.get(case_id)
                if prior is None or ts < prior:
                    first_resolved[case_id] = ts

        # Correlated full-timeline resolution/reopen tracking (pre + post cutoff).
        # `outbox`/`idempotency` carry the authoritative `mutate` timestamp (`now`), while
        # `audit_events.recorded_at` is stamped slightly later by `_run_command` (`>= now`).
        res_ver_auth_ts_all: dict[str, dict[int, datetime]] = defaultdict(dict)
        res_ver_audit_ts_all: dict[str, dict[int, datetime]] = defaultdict(dict)
        res_case_ts_all: dict[str, list[datetime]] = defaultdict(list)
        res_sla_ts_all: dict[str, list[datetime]] = defaultdict(list)
        reopen_ver_auth_ts_all: dict[str, dict[int, datetime]] = defaultdict(dict)
        reopen_ver_audit_ts_all: dict[str, dict[int, datetime]] = defaultdict(dict)
        reopen_sla_all: dict[str, list[tuple[datetime, str]]] = defaultdict(list)
        round_artifacts_post: dict[str, list[tuple[datetime, str, Evidence]]] = defaultdict(list)
        round_ids_all: dict[str, set[str]] = defaultdict(set)

        def _record_res_ver(case_id: str, ver: int, ts: datetime, *, authoritative: bool) -> None:
            if authoritative:
                prior = res_ver_auth_ts_all[case_id].get(ver)
                if prior is None:
                    res_ver_auth_ts_all[case_id][ver] = ts
                elif prior != ts:
                    corrupt_history[case_id] = True
                audit_ts = res_ver_audit_ts_all[case_id].get(ver)
                if audit_ts is not None and audit_ts < ts:
                    corrupt_history[case_id] = True
            else:
                prior_audit = res_ver_audit_ts_all[case_id].get(ver)
                if prior_audit is None or ts < prior_audit:
                    res_ver_audit_ts_all[case_id][ver] = ts
                auth_ts = res_ver_auth_ts_all[case_id].get(ver)
                if auth_ts is not None and ts < auth_ts:
                    corrupt_history[case_id] = True

        def _record_reopen_ver(case_id: str, ver: int, ts: datetime, *, authoritative: bool) -> None:
            item = cases_by_id[case_id]
            if not (item.created_at <= ts <= item.updated_at):
                corrupt_history[case_id] = True
                return
            if authoritative:
                prior = reopen_ver_auth_ts_all[case_id].get(ver)
                if prior is None:
                    reopen_ver_auth_ts_all[case_id][ver] = ts
                elif prior != ts:
                    corrupt_history[case_id] = True
                audit_ts = reopen_ver_audit_ts_all[case_id].get(ver)
                if audit_ts is not None and audit_ts < ts:
                    corrupt_history[case_id] = True
            else:
                prior_audit = reopen_ver_audit_ts_all[case_id].get(ver)
                if prior_audit is None or ts < prior_audit:
                    reopen_ver_audit_ts_all[case_id][ver] = ts
                auth_ts = reopen_ver_auth_ts_all[case_id].get(ver)
                if auth_ts is not None and ts < auth_ts:
                    corrupt_history[case_id] = True

        def _build_res_episodes(case_id: str) -> list[tuple[datetime, int | None]]:
            merged = dict(res_ver_audit_ts_all[case_id])
            merged.update(res_ver_auth_ts_all[case_id])
            eps: list[list[Any]] = [[ts, ver] for ver, ts in merged.items()]
            matched_ver_count = len(eps)
            used_ver = [False] * matched_ver_count
            for ts in res_case_ts_all[case_id]:
                hit = next((i for i in range(matched_ver_count) if not used_ver[i] and eps[i][0] == ts), None)
                if hit is not None:
                    used_ver[hit] = True
                else:
                    eps.append([ts, None])
            used_all = [False] * len(eps)
            for ts in res_sla_ts_all[case_id]:
                hit = next((i for i in range(len(eps)) if not used_all[i] and eps[i][0] == ts), None)
                if hit is not None:
                    used_all[hit] = True
                else:
                    eps.append([ts, None])
            return sorted(((ts, ver) for ts, ver in eps), key=lambda pair: (pair[0], -1 if pair[1] is None else pair[1]))

        def _build_reopen_episodes(case_id: str) -> list[tuple[datetime, int | None, str | None]]:
            merged = dict(reopen_ver_audit_ts_all[case_id])
            merged.update(reopen_ver_auth_ts_all[case_id])
            eps: list[list[Any]] = [[ts, ver, None] for ver, ts in merged.items()]
            used = [False] * len(eps)
            for ts, rid in reopen_sla_all[case_id]:
                hit = next((i for i in range(len(eps)) if not used[i] and eps[i][0] == ts), None)
                if hit is not None:
                    used[hit] = True
                    eps[hit][2] = rid
                else:
                    eps.append([ts, None, rid])
            return sorted(
                ((ts, ver, rid) for ts, ver, rid in eps),
                key=lambda row: (row[0], -1 if row[1] is None else row[1], row[2] or ""),
            )

        def _overlaps_period(start_dt: datetime, end_dt: datetime) -> bool:
            return start_dt < local_date_time(period.end) and end_dt >= local_date_time(period.start)

        for res in scoped(getattr(state, "case_resolutions", {}), tenant):
            if res.case_id not in cases_by_id:
                continue
            r_ts = getattr(res, "resolved_at", None)
            if not isinstance(r_ts, datetime) or r_ts.utcoffset() is None:
                corrupt_history[res.case_id] = True
                continue
            res_ids_all[res.case_id].add(res.id)
            res_case_ts_all[res.case_id].append(r_ts)
            if r_ts <= period.as_of:
                res_ids_pre[res.case_id].add(res.id)
                _note_resolved(res.case_id, r_ts)
                res_records_pre[res.case_id].append((
                    r_ts, 0, res.id,
                    Evidence("M13", "case_resolution", res.id, r_ts, str(res.version)),
                ))

        # Dated reopen proofs split into pre-cutoff and post-cutoff, prioritized SLA > receipt > audit.
        reopens_pre: dict[str, list[tuple[datetime, int, str, Evidence]]] = defaultdict(list)
        reopens_post: dict[str, list[tuple[datetime, int, str, Evidence]]] = defaultdict(list)
        round_artifacts_pre: dict[str, list[tuple[datetime, str, Evidence]]] = defaultdict(list)

        def _add_reopen(case_id: str, ts: datetime, prio: int, sort_id: str, ref: Evidence) -> None:
            item = cases_by_id[case_id]
            if not (item.created_at <= ts <= item.updated_at):
                return
            entry = (ts, prio, sort_id, ref)
            if ts <= period.as_of:
                reopens_pre[case_id].append(entry)
            else:
                reopens_post[case_id].append(entry)

        for ev in scoped(getattr(state, "sla_events", {}), tenant):
            if ev.case_id not in cases_by_id:
                continue
            e_ts = getattr(ev, "occurred_at", None)
            if not isinstance(e_ts, datetime) or e_ts.utcoffset() is None:
                corrupt_history[ev.case_id] = True
                continue
            if ev.action == "reopened":
                item = cases_by_id[ev.case_id]
                if not (item.created_at <= e_ts <= item.updated_at):
                    corrupt_history[ev.case_id] = True
                else:
                    reopen_sla_all[ev.case_id].append((e_ts, str(ev.round_id or ev.id)))
                    if ev.round_id:
                        round_ids_all[ev.case_id].add(str(ev.round_id))
                _add_reopen(
                    ev.case_id, e_ts, 0, ev.id,
                    Evidence("M13", "service_case_reopen", ev.id, e_ts, str(ev.version)),
                )
            elif ev.action in {"met", "breached"}:
                sla_res_all[ev.case_id].add(ev.id)
                res_sla_ts_all[ev.case_id].append(e_ts)
                if e_ts <= period.as_of:
                    sla_res_pre[ev.case_id].add(ev.id)
                    _note_resolved(ev.case_id, e_ts)
                    res_records_pre[ev.case_id].append((
                        e_ts, 1, ev.id,
                        Evidence("M13", "service_case_sla_resolution", ev.id, e_ts, str(ev.version)),
                    ))
            if ev.round_id and ev.action != "reopened":
                round_ids_all[ev.case_id].add(str(ev.round_id))
                art = (
                    e_ts, ev.id,
                    Evidence("M13", "service_case_reopen_round", str(ev.round_id), e_ts, str(ev.version)),
                )
                if e_ts <= period.as_of:
                    round_artifacts_pre[ev.case_id].append(art)
                else:
                    round_artifacts_post[ev.case_id].append(art)

        for ev in scoped(getattr(state, "outbox", {}), tenant):
            if ev.aggregate_type != "service_case" or ev.aggregate_id not in cases_by_id:
                continue
            if ev.event_type != "support.case_resolved":
                continue
            o_ts = getattr(ev, "occurred_at", None)
            o_ver = getattr(ev, "aggregate_version", None)
            if not isinstance(o_ts, datetime) or o_ts.utcoffset() is None or type(o_ver) is not int:
                corrupt_history[ev.aggregate_id] = True
                continue
            outbox_res_all[ev.aggregate_id].add(o_ver)
            _record_res_ver(ev.aggregate_id, o_ver, o_ts, authoritative=True)
            if o_ts <= period.as_of:
                outbox_res_pre[ev.aggregate_id].add(o_ver)
                _note_resolved(ev.aggregate_id, o_ts)
                res_records_pre[ev.aggregate_id].append((
                    o_ts, 2, ev.event_id,
                    Evidence("M13", "service_case_resolved_event", ev.event_id, o_ts, str(o_ver)),
                ))

        for ev in getattr(state, "audit_events", ()):
            if (getattr(ev, "tenant_id", None) != tenant
                    or getattr(ev, "aggregate_type", None) != "service_case"
                    or getattr(ev, "result", None) != "succeeded"):
                continue
            cid = getattr(ev, "aggregate_id", None)
            if cid not in cases_by_id:
                continue
            a_ts = getattr(ev, "recorded_at", None)
            a_ver = getattr(ev, "aggregate_version", None)
            op = _m13_action_name(getattr(ev, "action", ""))
            if op not in {"reopen_service_case", "resolve_service_case"}:
                continue
            if not isinstance(a_ts, datetime) or a_ts.utcoffset() is None or type(a_ver) is not int:
                corrupt_history[cid] = True
                continue
            item = cases_by_id[cid]
            if op == "reopen_service_case":
                if 1 <= a_ver <= item.version:
                    _record_reopen_ver(cid, a_ver, a_ts, authoritative=False)
                    _add_reopen(
                        cid, a_ts, 2, ev.id,
                        Evidence("M13", "service_case_reopen_audit", ev.id, a_ts, str(a_ver)),
                    )
            else:
                audit_res_all[cid].add(a_ver)
                _record_res_ver(cid, a_ver, a_ts, authoritative=False)
                if a_ts <= period.as_of:
                    audit_res_pre[cid].add(a_ver)
                    _note_resolved(cid, a_ts)
                    res_records_pre[cid].append((
                        a_ts, 3, ev.id,
                        Evidence("M13", "service_case_resolve_audit", ev.id, a_ts, str(a_ver)),
                    ))

        raw_idem = getattr(state, "idempotency", None)
        if isinstance(raw_idem, dict):
            for k, rec in raw_idem.items():
                if isinstance(k, tuple) and k and k[0] != tenant:
                    continue
                if (getattr(rec, "tenant_id", None) != tenant
                        or getattr(rec, "error", None) is not None
                        or getattr(rec, "response_status", None) != 200):
                    continue
                op = getattr(rec, "operation", None)
                if op not in {"reopen_service_case", "resolve_service_case"}:
                    continue
                val = getattr(rec, "response_value", None)
                if not isinstance(val, dict):
                    continue
                cid = val.get("id")
                if cid not in cases_by_id or val.get("tenant_id") != tenant:
                    continue
                ver = val.get("version")
                item = cases_by_id[cid]
                if type(ver) is not int or not 1 <= ver <= item.version:
                    continue
                r_ts = _parse_m13_iso(val.get("updated_at")) or getattr(rec, "completed_at", None)
                if not isinstance(r_ts, datetime) or r_ts.utcoffset() is None:
                    corrupt_history[cid] = True
                    continue
                if op == "reopen_service_case":
                    if val.get("state") == "reopened":
                        _record_reopen_ver(cid, ver, r_ts, authoritative=True)
                        _add_reopen(
                            cid, r_ts, 1, f"{rec.actor_id}:{rec.key}",
                            Evidence("M13", "service_case_reopen_receipt", rec.key, r_ts, str(ver)),
                        )
                else:
                    if val.get("state") == "resolved":
                        idem_res_all[cid].add(ver)
                        _record_res_ver(cid, ver, r_ts, authoritative=True)
                        if r_ts <= period.as_of:
                            idem_res_pre[cid].add(ver)
                            _note_resolved(cid, r_ts)
                            res_records_pre[cid].append((
                                r_ts, 4, f"{rec.actor_id}:{rec.key}",
                                Evidence("M13", "service_case_resolve_receipt", rec.key, r_ts, str(ver)),
                            ))

        for row in scoped(getattr(state, "interactions", {}), tenant):
            if row.case_id in cases_by_id and row.round_id:
                round_ids_all[row.case_id].add(str(row.round_id))
                art = (
                    row.created_at, row.id,
                    Evidence("M13", "service_case_reopen_round", str(row.round_id), row.created_at, str(row.version)),
                )
                if row.created_at <= period.as_of:
                    round_artifacts_pre[row.case_id].append(art)
                else:
                    round_artifacts_post[row.case_id].append(art)
        for row in scoped(getattr(state, "response_dispatches", {}), tenant):
            if row.case_id in cases_by_id and row.round_id:
                round_ids_all[row.case_id].add(str(row.round_id))
                art = (
                    row.created_at, row.id,
                    Evidence("M13", "service_case_reopen_round", str(row.round_id), row.created_at, str(row.version)),
                )
                if row.created_at <= period.as_of:
                    round_artifacts_pre[row.case_id].append(art)
                else:
                    round_artifacts_post[row.case_id].append(art)

        rows = []
        gaps: set[str] = set()
        store_index = _m13_store_evidence_index(state, tenant)
        for item in scoped(state.cases, tenant):
            if item.created_at > period.as_of:
                continue
            has_any_resolution_record = bool(
                res_ids_all[item.id] or sla_res_all[item.id] or outbox_res_all[item.id]
                or audit_res_all[item.id] or idem_res_all[item.id]
            )
            resolved_at = first_resolved.get(item.id)
            if (resolved_at is None and not has_any_resolution_record
                    and isinstance(item.resolved_at, datetime) and item.resolved_at.utcoffset() is not None
                    and item.resolved_at <= period.as_of):
                resolved_at = item.resolved_at

            pre_reopens = sorted(reopens_pre.get(item.id, ()), key=lambda row: (row[0], row[1], row[2]))
            res_episodes = _build_res_episodes(item.id)
            all_reopen_eps = _build_reopen_episodes(item.id)
            pre_reopen_eps = [ep for ep in all_reopen_eps if ep[0] <= period.as_of]
            post_reopen_eps = [ep for ep in all_reopen_eps if ep[0] > period.as_of]
            pre_res_vers = [ver for ts, ver in res_episodes if ts <= period.as_of and ver is not None]
            first_res_ver_pre = min(pre_res_vers) if pre_res_vers else None
            pre_round_arts = sorted(round_artifacts_pre.get(item.id, ()), key=lambda row: (row[0], row[1]))
            post_round_arts = sorted(round_artifacts_post.get(item.id, ()), key=lambda row: (row[0], row[1]))

            # Guard: a known reopen without an earlier initial resolution means initial resolution is missing.
            if pre_reopen_eps and (
                resolved_at is None
                or pre_reopen_eps[0][0] < resolved_at
                or (pre_reopen_eps[0][1] is not None and first_res_ver_pre is not None
                    and pre_reopen_eps[0][1] < first_res_ver_pre)
            ):
                if (_overlaps_period(item.created_at, pre_reopen_eps[0][0])
                        or (resolved_at is not None and period.contains(resolved_at))):
                    gaps.add(FCR_REOPEN_HISTORY_GAP)
                continue

            if all_reopen_eps and (
                not res_episodes
                or all_reopen_eps[0][0] < res_episodes[0][0]
                or (all_reopen_eps[0][1] is not None and res_episodes[0][1] is not None
                    and all_reopen_eps[0][1] < res_episodes[0][1])
            ):
                upper = min(all_reopen_eps[0][0], period.as_of)
                if (_overlaps_period(item.created_at, upper)
                        or (resolved_at is not None and period.contains(resolved_at))):
                    gaps.add(FCR_REOPEN_HISTORY_GAP)
                continue

            if resolved_at is None:
                if pre_round_arts:
                    if _overlaps_period(item.created_at, pre_round_arts[0][0]):
                        gaps.add(FCR_REOPEN_HISTORY_GAP)
                    continue
                if item.round_id is not None or item.status == "reopened":
                    _v, st_cut, _ = _m13_case_at_cutoff(
                        state, tenant, item, period.as_of,
                        receipt_source=receipt_source, store_index=store_index,
                    )
                    if st_cut == "reopened":
                        if _overlaps_period(item.created_at, period.as_of):
                            gaps.add(FCR_REOPEN_HISTORY_GAP)
                        continue

            if not resolved_at or not period.contains(resolved_at):
                if corrupt_history[item.id]:
                    fallback_dt = item.resolved_at if isinstance(item.resolved_at, datetime) and item.resolved_at.utcoffset() is not None else item.created_at
                    if period.contains(fallback_dt) or period.contains(item.created_at):
                        gaps.add(FCR_REOPEN_HISTORY_GAP)
                continue

            if corrupt_history[item.id]:
                gaps.add(FCR_REOPEN_HISTORY_GAP)
                continue

            res_count_pre = max(
                len(res_ids_pre[item.id]),
                len(sla_res_pre[item.id]),
                len(outbox_res_pre[item.id]),
                len(audit_res_pre[item.id]),
                len(idem_res_pre[item.id]),
            )
            total_resolutions_all = max(
                len(res_ids_all[item.id]),
                len(sla_res_all[item.id]),
                len(outbox_res_all[item.id]),
                len(audit_res_all[item.id]),
                len(idem_res_all[item.id]),
            )

            ver, status, category = _m13_case_at_cutoff(
                state, tenant, item, period.as_of,
                receipt_source=receipt_source, store_index=store_index,
            )
            reopen_ref: Evidence | None = None
            if pre_reopens:
                reopened = True
                reopen_ref = pre_reopens[0][3]
            elif status == "reopened":
                reopened = True
                if pre_round_arts:
                    reopen_ref = pre_round_arts[0][2]
            elif res_count_pre >= 2:
                reopened = True
                sorted_res = sorted(res_records_pre[item.id], key=lambda row: (row[0], row[1], row[2]))
                # Prefer the second distinct resolution timestamp/evidence as proof of re-resolution.
                later_res = next((row for row in sorted_res if row[0] > resolved_at), None)
                reopen_ref = (later_res or sorted_res[1])[3]
            elif pre_round_arts:
                reopened = True
                reopen_ref = pre_round_arts[0][2]
            else:
                reopened = False
                if status is None:
                    gaps.add(FCR_REOPEN_HISTORY_GAP)
                    continue
                distinct_round_ids_all = set(round_ids_all[item.id])
                if item.round_id is not None:
                    distinct_round_ids_all.add(str(item.round_id))
                has_later_reopen_indicator = (
                    item.round_id is not None
                    or total_resolutions_all >= 2
                    or item.status == "reopened"
                    or bool(post_reopen_eps)
                    or bool(post_round_arts)
                )
                if has_later_reopen_indicator:
                    min_required_reopens = max(
                        len(res_episodes) - 1 + (1 if item.status == "reopened" else 0),
                        len(distinct_round_ids_all),
                        1,
                    )
                    proof_ok = len(post_reopen_eps) >= min_required_reopens
                    if proof_ok:
                        for i in range(len(res_episodes) - 1):
                            t_i, v_i = res_episodes[i]
                            t_next, v_next = res_episodes[i + 1]
                            o_ts, o_ver, _o_rid = post_reopen_eps[i]
                            if not (period.as_of < o_ts <= t_next and t_i <= o_ts):
                                proof_ok = False
                                break
                            if v_i is not None and o_ver is not None and not (v_i < o_ver):
                                proof_ok = False
                                break
                            if v_next is not None and o_ver is not None and not (o_ver < v_next):
                                proof_ok = False
                                break
                    if proof_ok and item.status == "reopened" and res_episodes:
                        t_last, v_last = res_episodes[-1]
                        o_ts, o_ver, o_rid = post_reopen_eps[-1]
                        if not (o_ts >= t_last and o_ts > period.as_of):
                            proof_ok = False
                        elif v_last is not None and o_ver is not None and not (o_ver > v_last):
                            proof_ok = False
                        elif item.round_id is not None and o_rid is not None and o_rid != str(item.round_id):
                            proof_ok = False
                    if proof_ok and post_round_arts:
                        first_art_ts_by_rid: dict[str, datetime] = {}
                        for a_ts, _a_id, a_ref in post_round_arts:
                            rid = str(a_ref.id)
                            prev_ts = first_art_ts_by_rid.get(rid)
                            if prev_ts is None or a_ts < prev_ts:
                                first_art_ts_by_rid[rid] = a_ts
                        sla_ts_by_rid = {
                            rid: ts for ts, _ver, rid in post_reopen_eps if rid is not None
                        }
                        unmatched_non_sla_ts = sorted(
                            ts for ts, _ver, rid in post_reopen_eps if rid is None
                        )
                        for rid, art_ts in sorted(first_art_ts_by_rid.items(), key=lambda pair: (pair[1], pair[0])):
                            if rid in sla_ts_by_rid:
                                if not (period.as_of < sla_ts_by_rid[rid] <= art_ts):
                                    proof_ok = False
                                    break
                            else:
                                hit_idx = next(
                                    (idx for idx, ts in enumerate(unmatched_non_sla_ts)
                                     if period.as_of < ts <= art_ts),
                                    None,
                                )
                                if hit_idx is None:
                                    proof_ok = False
                                    break
                                unmatched_non_sla_ts.pop(hit_idx)
                    if not proof_ok:
                        gaps.add(FCR_REOPEN_HISTORY_GAP)
                        continue

            refs = [Evidence(
                "M13", "service_case", item.id, item.created_at, str(ver),
                link=f"/support/{item.id}", link_roles=frozenset({"service_supervisor"}),
            )]
            if reopen_ref is not None:
                refs.append(reopen_ref)
            rows.append(Sample(
                item.id, resolved_at, Decimal(int(not reopened)), Decimal(1), tuple(refs),
                outcome="reopened" if reopened else "first_contact_resolved",
                context={"category": category, "case_state": status},
            ))
        return Dataset("m13-fcr-reopen-v1", tuple(rows), tuple(sorted(gaps)))

    @staticmethod
    def _obligations(state, tenant, period, receipt_source: AnnualReviewReceiptPort | None = None):
        fulfillments = defaultdict(list)
        for item in scoped(state.fulfillments, tenant):
            if (item.outcome == "review_completed"
                    and item.occurred_at <= period.as_of and item.recorded_at <= period.as_of):
                fulfillments[item.case_id].append(item)

        # Pre-index tenant-scoped proofs that a case definitely carries an M02 annual obligation,
        # so a missing `case.annual_review` (or missing case row) fails closed without affecting ordinary cases.
        all_tenant_cases = {c.id: c for c in scoped(state.cases, tenant)}
        known_annual_case_ids: set[str] = set()
        case_proof_due_candidates: dict[str, list[datetime]] = defaultdict(list)
        case_proof_max_ts: dict[str, list[datetime]] = defaultdict(list)
        case_proof_min_ts: dict[str, list[datetime]] = defaultdict(list)
        case_obligation_ids: dict[str, set[str]] = defaultdict(set)
        accounted_event_ids: set[str] = set()

        for c in all_tenant_cases.values():
            rev = getattr(c, "annual_review", None)
            if rev is None:
                continue
            ev_id = getattr(rev, "event_id", None)
            if isinstance(ev_id, str) and ev_id.strip():
                accounted_event_ids.add(ev_id)
            corrs = getattr(rev, "corrections", None)
            if isinstance(corrs, (list, tuple)):
                for entry in corrs:
                    if isinstance(entry, tuple) and len(entry) == 2 and isinstance(entry[0], str) and entry[0].strip():
                        accounted_event_ids.add(entry[0])

        raw_arc = getattr(state, "annual_review_cases", None)
        if isinstance(raw_arc, dict):
            for k, cid in raw_arc.items():
                if isinstance(k, tuple) and len(k) == 4 and k[0] == tenant and isinstance(cid, str) and cid:
                    known_annual_case_ids.add(cid)
                    if isinstance(k[2], str) and k[2]:
                        case_obligation_ids[cid].add(k[2])

        for rec, val in _m13_receive_idempotency_receipts(state, tenant):
            cid = val.get("case_id")
            if not isinstance(cid, str) or not cid:
                continue
            known_annual_case_ids.add(cid)
            comp_ts = getattr(rec, "completed_at", None)
            if isinstance(comp_ts, datetime) and comp_ts.utcoffset() is not None:
                case_proof_max_ts[cid].append(comp_ts)
                case_proof_min_ts[cid].append(comp_ts)
            init_due = _parse_m13_iso(val.get("initial_due_at"))
            if init_due is not None:
                case_proof_due_candidates[cid].append(init_due)
            ob_id = val.get("obligation_id")
            if isinstance(ob_id, str) and ob_id:
                case_obligation_ids[cid].add(ob_id)

        for ev in getattr(state, "audit_events", ()):
            if (getattr(ev, "tenant_id", None) != tenant
                    or getattr(ev, "aggregate_type", None) != "service_case"
                    or getattr(ev, "result", None) != "succeeded"
                    or _m13_action_name(getattr(ev, "action", "")) != "receive_annual_review_due"):
                continue
            cid = getattr(ev, "aggregate_id", None)
            if not isinstance(cid, str) or not cid:
                continue
            known_annual_case_ids.add(cid)
            a_ts = getattr(ev, "recorded_at", None)
            if isinstance(a_ts, datetime) and a_ts.utcoffset() is not None:
                case_proof_max_ts[cid].append(a_ts)
                case_proof_min_ts[cid].append(a_ts)

        inbox_ts_by_obligation: dict[str, list[datetime]] = defaultdict(list)
        raw_inbox = getattr(state, "inbox", None)
        if isinstance(raw_inbox, dict):
            for k, r in raw_inbox.items():
                if not (isinstance(k, tuple) and len(k) == 4
                        and k[0] == tenant and k[1] == "M13" and k[2] == "M02"):
                    continue
                if (getattr(r, "tenant_id", None) != tenant
                        or getattr(r, "event_type", None) != "contract.annual_review_due"
                        or getattr(r, "status", None) != "applied"
                        or getattr(r, "result_code", None) not in {"opened", "corrected"}):
                    continue
                ob_id = getattr(r, "aggregate_id", None)
                applied = getattr(r, "applied_at", None)
                if isinstance(ob_id, str) and ob_id and isinstance(applied, datetime) and applied.utcoffset() is not None:
                    inbox_ts_by_obligation[ob_id].append(applied)

        known_obligation_ids: set[str] = set()
        for ob_ids in case_obligation_ids.values():
            known_obligation_ids.update(ob_ids)

        rows = []
        gaps: set[str] = set()
        store_index = _m13_store_evidence_index(state, tenant)
        for case in all_tenant_cases.values():
            if case.created_at > period.as_of:
                continue
            review = getattr(case, "annual_review", None)
            if review is None:
                if case.id in known_annual_case_ids:
                    candidates = case_proof_due_candidates.get(case.id, ())
                    case_updated = getattr(case, "updated_at", None)
                    updated_valid = (
                        isinstance(case_updated, datetime)
                        and case_updated.utcoffset() is not None
                        and case_updated >= case.created_at
                    )
                    upper_candidates = [
                        dt for dt in (
                            case_updated if updated_valid else None,
                            *case_proof_max_ts.get(case.id, ()),
                            *(ts for ob_id in case_obligation_ids.get(case.id, ())
                              for ts in inbox_ts_by_obligation.get(ob_id, ())),
                        )
                        if isinstance(dt, datetime) and dt.utcoffset() is not None
                    ]
                    upper = max(upper_candidates) if (updated_valid and upper_candidates) else None
                    effective_upper = min(upper, period.as_of) if upper is not None else period.as_of
                    if (any(period.contains(dt) for dt in candidates)
                            or local_date_time(period.start) <= effective_upper):
                        gaps.add(OBLIGATION_CORRECTION_GAP)
                continue
            verified, unknown_due, max_applied_at = _inspect_annual_review_corrections(
                state, tenant, case, receipt_source=receipt_source, as_of=period.as_of,
            )
            if verified is None:
                orig_obj = getattr(review, "original", None)
                candidates: list[datetime] = []
                orig_due = getattr(orig_obj, "due_at", None)
                if isinstance(orig_due, datetime) and orig_due.utcoffset() is not None:
                    candidates.append(orig_due)
                raw_corrs = getattr(review, "corrections", None)
                if isinstance(raw_corrs, (list, tuple)):
                    for entry in raw_corrs:
                        if isinstance(entry, tuple) and len(entry) == 2:
                            rev_due = getattr(entry[1], "due_at", None)
                            if isinstance(rev_due, datetime) and rev_due.utcoffset() is not None:
                                candidates.append(rev_due)
                if not unknown_due:
                    affected = not candidates or any(
                        period.start <= dt.astimezone(TAIPEI).date() < period.end
                        for dt in candidates
                    )
                else:
                    case_updated = getattr(case, "updated_at", None)
                    updated_valid = (
                        isinstance(case_updated, datetime)
                        and case_updated.utcoffset() is not None
                        and case_updated >= case.created_at
                    )
                    upper_candidates = [
                        dt for dt in (
                            case_updated if updated_valid else None,
                            max_applied_at,
                            *case_proof_max_ts.get(case.id, ()),
                        )
                        if isinstance(dt, datetime) and dt.utcoffset() is not None
                    ]
                    upper = max(upper_candidates) if (updated_valid and upper_candidates) else None
                    effective_upper = min(upper, period.as_of) if upper is not None else period.as_of
                    overlaps = local_date_time(period.start) <= effective_upper
                    affected = any(period.contains(dt) for dt in candidates) or overlaps
                if affected:
                    gaps.add(OBLIGATION_CORRECTION_GAP)
                continue
            effective = review.original
            corr_proof: tuple[str, datetime] | None = None
            ambiguous_dues: list[datetime] = []
            for applied_at, corrob_upper, _ver, corr_event_id, corr_fact in verified:
                if corrob_upper <= period.as_of:
                    effective = corr_fact
                    corr_proof = (corr_event_id, applied_at)
                elif applied_at <= period.as_of:
                    if not ambiguous_dues:
                        ambiguous_dues.append(effective.due_at)
                    ambiguous_dues.append(corr_fact.due_at)
                else:
                    break
            if ambiguous_dues:
                if any(period.contains(dt) for dt in ambiguous_dues):
                    gaps.add(OBLIGATION_CORRECTION_GAP)
                continue
            due = effective.due_at
            if not period.contains(due):
                continue
            ver, _status, _ = _m13_case_at_cutoff(
                state, tenant, case, period.as_of,
                receipt_source=receipt_source, store_index=store_index,
            )
            refs = [Evidence(
                "M13", "service_case", case.id, case.created_at, str(ver),
                link=f"/support/{case.id}", link_roles=frozenset({"service_supervisor"}),
            )]
            if corr_proof is not None:
                corr_event_id, corr_applied_at = corr_proof
                refs.append(Evidence(
                    "M13", "annual_review_correction", corr_event_id, corr_applied_at, str(effective.version),
                ))
            orig = review.original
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

        # Guard deleted ServiceCase rows still referenced by tenant-scoped obligation index/receipts.
        for cid in known_annual_case_ids:
            if cid in all_tenant_cases:
                continue
            min_ts_list = case_proof_min_ts.get(cid, ())
            if min_ts_list and min(min_ts_list) > period.as_of:
                continue
            upper_candidates = [
                dt for dt in (
                    *case_proof_max_ts.get(cid, ()),
                    *(ts for ob_id in case_obligation_ids.get(cid, ())
                      for ts in inbox_ts_by_obligation.get(ob_id, ())),
                )
                if isinstance(dt, datetime) and dt.utcoffset() is not None
            ]
            upper = max(upper_candidates) if upper_candidates else None
            effective_upper = min(upper, period.as_of) if upper is not None else period.as_of
            if (any(period.contains(dt) for dt in case_proof_due_candidates.get(cid, ()))
                    or local_date_time(period.start) <= effective_upper):
                gaps.add(OBLIGATION_CORRECTION_GAP)

        # Guard orphan applied opened/corrected inbox receipts not accounted for by any case row.
        if isinstance(raw_inbox, dict):
            for k, r in raw_inbox.items():
                if not (isinstance(k, tuple) and len(k) == 4
                        and k[0] == tenant and k[1] == "M13" and k[2] == "M02"):
                    continue
                if (getattr(r, "tenant_id", None) != tenant
                        or getattr(r, "event_type", None) != "contract.annual_review_due"
                        or getattr(r, "status", None) != "applied"
                        or getattr(r, "result_code", None) not in {"opened", "corrected"}):
                    continue
                ev_id = getattr(r, "event_id", None)
                ob_id = getattr(r, "aggregate_id", None)
                if (isinstance(ev_id, str) and ev_id in accounted_event_ids) or (
                    isinstance(ob_id, str) and ob_id in known_obligation_ids
                ):
                    continue
                applied = getattr(r, "applied_at", None)
                if (applied is None and local_date_time(period.start) <= period.as_of) or (
                    isinstance(applied, datetime) and applied.utcoffset() is not None
                    and applied <= period.as_of and local_date_time(period.start) <= applied
                ):
                    gaps.add(OBLIGATION_CORRECTION_GAP)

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
    def _service_cost(state, tenant, period, receipt_source: AnnualReviewReceiptPort | None = None):
        # Diagnostics contain no client identifier, message body or case notes.
        supervisors = frozenset({"service_supervisor"})
        rows = []
        missing_case_version = False
        fulf_index = _m13_fulfillment_evidence_index(state, tenant)
        store_index = _m13_store_evidence_index(state, tenant)
        for item in scoped(state.cases, tenant):
            if item.created_at > period.as_of:
                continue
            _pre_f, _post_f, active_fulfs, fulf_valid, _post_upd = _verify_m13_case_fulfillments(
                state, tenant, item, period.as_of, index=fulf_index,
            )
            if period.contains(item.created_at):
                ver = _m13_case_version_at_cutoff(
                    state, tenant, item, period.as_of,
                    receipt_source=receipt_source, fulfillment_index=fulf_index, store_index=store_index,
                )
                if ver is None or not fulf_valid:
                    missing_case_version = True
                else:
                    ref = Evidence(
                        "M13", "service_case", item.id, item.created_at, str(ver),
                        link=f"/support/{item.id}", link_roles=supervisors,
                    )
                    rows.append(Sample(
                        item.id, item.created_at, ZERO, ZERO, (ref,),
                        group="已開立服務案件（未歸集成本）", state="diagnostic", detail_roles=supervisors,
                    ))
            elif not fulf_valid and any(
                _is_aware_dt(r.occurred_at) and period.contains(r.occurred_at)
                for r in fulf_index[0].get(item.id, ())
            ):
                missing_case_version = True
            # M13 corrections retain the original occurrence time. Use their verified
            # recording time for visibility, then apply the same replacement rule as get_service_costs.
            for fulf in active_fulfs:
                if not period.contains(fulf.occurred_at):
                    continue
                ref = record("M13", "service_fulfillment", fulf, fulf.recorded_at)
                rows.append(Sample(
                    fulf.id, fulf.occurred_at, ZERO, ZERO, (ref,),
                    group="已記錄履約（未核定工時費率）", state="diagnostic", detail_roles=supervisors,
                ))
        gaps = (
            (MISSING["service_cost_per_customer"], CASE_VERSION_GAP)
            if missing_case_version
            else (MISSING["service_cost_per_customer"],)
        )
        return Dataset("m13-fulfillment-v1", tuple(rows), gaps)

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
            statement_version=statement.version if statement else None,
        )

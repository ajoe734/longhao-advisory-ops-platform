"""Authorized metric read model and once-only service contribution allocation."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import replace
from datetime import datetime
from decimal import Decimal
from typing import Callable, TypeVar

from longhao_platform.types import PlatformError, Principal

from .domain import (
    ALL_BY_ID, ALL_DEFINITIONS, BY_ID, CHAINS, DEFAULT_POLICY, DEFINITIONS, ECON_ROLES, EVIDENCE_ROLES,
    FORBIDDEN_CUSTOMER_RESULT_MODULES, FORBIDDEN_CUSTOMER_RESULT_RESOURCES, SCENARIOS,
    VERIFIED_CUSTOMER_RESULT_MODULES, VERIFIED_CUSTOMER_RESULT_RESOURCES, ZERO,
    AnalyticsPolicy, CostInput, Dataset, Evidence, Facts, LedgerRow, Period, Sample,
    decimal_wire, is_valid_currency, is_valid_evidence_version, try_decimal_wire, utc_now, wire,
)

VERSION = "ux4-kpi-v2"
KINDS = ("receivable", "collected", "settled", "psp_fee", "prepaid", "recognized", "refunded", "commission_paid")
CATEGORIES = ("shared_research", "ai", "data", "labor", "fulfilment")
SOURCE_EVIDENCE_GAP = "樣本缺少截止前有效來源證據，待核對。"
LEDGER_EVIDENCE_GAP = "財務紀錄缺少截止前有效來源證據，相關金額不可計算。"
T = TypeVar("T")


def unique(rows: tuple[T, ...], identity: Callable[[T], object]) -> tuple[list[T], bool]:
    found: dict[object, T] = {}
    conflict = False
    for row in rows:
        key = identity(row)
        if key in found and found[key] != row:
            conflict = True
        else:
            found[key] = row
    return list(found.values()), conflict


def _source_key(ref: Evidence) -> tuple[str, str, str] | None:
    if not isinstance(ref, Evidence):
        return None
    key = (ref.module, ref.resource, ref.id)
    return key if all(isinstance(field, str) and field.strip() for field in key) else None


def _valid_revision(ref: Evidence, period: Period) -> bool:
    return (isinstance(ref.version, str) and bool(ref.version.strip())
            and isinstance(ref.at, datetime) and ref.at.utcoffset() is not None and ref.at <= period.as_of)


def _period_ledger(
    rows: tuple[LedgerRow, ...], period: Period,
) -> tuple[list[LedgerRow], dict[str, set[str]], bool, bool]:
    # Business time selects the period. Check every version before collapsing
    # replays, even when a conflicting row would otherwise hide a late source.
    by_id = {}
    conflicting_ids = set()
    documents = defaultdict(list)
    for row in rows:
        if not period.contains(row.at):
            continue
        key = (row.kind, row.id)
        if by_id.setdefault(key, row) != row:
            conflicting_ids.add(key)
        # A settlement can support both the net payment and its fee.
        documents[row.kind, _source_key(row.evidence)].append(row)

    ledger = []
    blocked = defaultdict(set)
    conflict = missing = False
    for (_, source), versions in documents.items():
        first = versions[0]
        unproven = source is None or any(not _valid_revision(row.evidence, period) for row in versions)
        # An import can assign a new row ID to the same source document.
        changed = source is not None and any(replace(row, id=first.id) != first for row in versions[1:])
        disputed = changed or any((row.kind, row.id) in conflicting_ids for row in versions)
        if unproven or disputed:
            missing |= unproven
            conflict |= disputed
            for row in versions:
                blocked[row.kind].update((row.chain,) if row.chain in CHAINS else CHAINS)
        else:
            ledger.append(first)
    return ledger, blocked, conflict, missing


def period_costs(inputs: tuple[CostInput, ...], period: Period) -> tuple[list[CostInput], str | None]:
    """Validate every in-period import before allowing any allocation."""
    by_id = {}
    documents = {}
    conflict = False
    for row in inputs:
        if not period.contains(row.at):
            continue
        key = _source_key(row.evidence)
        if key is None or not _valid_revision(row.evidence, period):
            return [], "成本紀錄缺少截止前有效來源證據，無法分攤。"
        # A new import ID may replay a document, but cannot change its contents.
        original = documents.setdefault(key, row)
        if by_id.setdefault(row.id, row) != row or original != replace(row, id=original.id):
            conflict = True
    if conflict:
        return [], "同一來源識別碼出現不同金額或歸屬，待對帳。"
    return list(documents.values()), None


def allocate(cost: CostInput) -> dict[str, Decimal]:
    """Allocate one source cost by largest remainder, preserving integer cents."""
    weights = dict(cost.weights)
    if (len(weights) != len(cost.weights) or not weights or not weights.keys() <= set(CHAINS)
            or any(weight <= 0 for weight in weights.values()) or cost.amount < 0
            or cost.amount != cost.amount.quantize(Decimal("0.01"))):
        raise ValueError("invalid allocation inputs")
    cent_count = int(cost.amount * 100)
    divisor = sum(weights.values())
    shares = {chain: divmod(cent_count * weight, divisor) for chain, weight in weights.items()}
    cents = {chain: parts[0] for chain, parts in shares.items()}
    residual = cent_count - sum(cents.values())
    order = sorted(weights, key=lambda chain: (-shares[chain][1], CHAINS.index(chain)))
    for chain in order[:residual]:
        cents[chain] += 1
    return {chain: Decimal(value) / 100 for chain, value in cents.items()}


def summarize(rows: list[Sample], gaps: tuple[str, ...]) -> dict:
    floor = max((row.minimum_sample for row in rows), default=0)
    if floor and sum(row.denominator for row in rows) < floor:
        gaps = (*gaps, f"成熟有效樣本未達規則門檻 {floor} 筆。")
    if gaps:
        return {"state": "unavailable", "value": None, "numerator": None, "denominator": None,
                "observations": len(rows), "pending": sum(row.state == "pending" for row in rows), "gaps": list(gaps)}
    count = sum((row.denominator for row in rows), ZERO)
    amount = sum((row.numerator for row in rows), ZERO)
    pending = sum(row.state == "pending" for row in rows)
    state = "partial" if pending else "complete"
    if not count:
        state = "unavailable"
    return {"state": state, "value": decimal_wire(amount / count) if count else None,
            "numerator": decimal_wire(amount) if count else None, "denominator": decimal_wire(count),
            "observations": len(rows), "pending": pending, "gaps": [] if count else ["該期間沒有可用分母。"]}


def _valid_sample_evidence(sample: Sample, period: Period) -> bool:
    return isinstance(sample.evidence, (tuple, list)) and bool(sample.evidence) and all(
        _source_key(ref) is not None and _valid_revision(ref, period) for ref in sample.evidence
    )


def _parse_filters(source: str | None, service: str | None, rule_version: str | None) -> tuple[str | None, str | None, str | None]:
    for name, value in (("source", source), ("service", service), ("rule_version", rule_version)):
        if value is not None and (not isinstance(value, str) or not value.strip() or value != value.strip() or len(value) > 160):
            raise PlatformError(422, "ANALYTICS_FILTER_INVALID", f"篩選條件 {name} 格式無效。")
    if service is not None and service not in CHAINS:
        raise PlatformError(422, "ANALYTICS_FILTER_INVALID", "服務鏈篩選值無效。")
    return source, service, rule_version


def _matches_filters(row: Sample, source: str | None, service: str | None, rule_version: str | None) -> bool:
    if source is not None:
        if row.source_code is not None:
            if row.source_code != source:
                return False
        elif not (row.group and row.group.startswith(f"{source}／")):
            return False
    if service is not None:
        if row.service_chain is not None:
            if row.service_chain != service:
                return False
        elif row.group != service:
            return False
    if rule_version is not None:
        if row.rule_version is not None:
            if row.rule_version != rule_version:
                return False
        elif not any(ref.resource == "source_generation" and ref.version == rule_version for ref in row.evidence):
            return False
    return True


class AnalyticsService:
    def __init__(self, live: Facts, mock: Facts, *, clock=utc_now, policy: AnalyticsPolicy = DEFAULT_POLICY):
        self.adapters = dict(zip(SCENARIOS, (live, mock), strict=True))
        self.clock = clock
        self.policy = policy

    def _definitions(self):
        return ALL_DEFINITIONS if self.policy.contract_profile == "ux5_extended" else DEFINITIONS

    def _by_id(self):
        return ALL_BY_ID if self.policy.contract_profile == "ux5_extended" else BY_ID

    def view(
        self, principal: Principal, start, end, mode, as_of=None,
        *, source: str | None = None, service: str | None = None, rule_version: str | None = None,
    ) -> dict:
        source, service, rule_version = _parse_filters(source, service, rule_version)
        facts, period, envelope = self._context(principal, EVIDENCE_ROLES, start, end, mode, as_of)
        metrics = []
        for definition in self._definitions():
            if not principal.roles & definition.roles:
                metrics.append({
                    **self._description(definition), "state": "restricted", "numerator": None, "denominator": None,
                    "value": None, "observations": None, "pending": None, "source_version": None,
                    "groups": [], "gaps": [], "can_drill": False,
                })
                continue
            data, rows, gaps = self._read(facts, principal, definition, period)
            if source is not None or service is not None or rule_version is not None:
                rows = [row for row in rows if _matches_filters(row, source, service, rule_version)]
            groups = []
            result = summarize(rows, gaps)
            if definition.grouped and rows:
                grouped = defaultdict(list)
                for row in rows:
                    grouped[row.group].append(row)
                groups = [{"key": group, **summarize(items, gaps)} for group, items in sorted(grouped.items())]
                if not gaps:
                    result.update(state="segmented", value=None, numerator=None, denominator=None)
            metrics.append({**self._description(definition), **result, "source_version": data.version,
                            "groups": groups, "can_drill": bool(principal.roles & definition.detail_roles)})
        return {**envelope, "metrics": metrics, "can_view_economics": bool(principal.roles & ECON_ROLES)}

    def records(
        self, principal: Principal, metric_id: str, start, end, mode, as_of, group, offset: int, limit: int,
        *, source: str | None = None, service: str | None = None, rule_version: str | None = None,
    ) -> dict:
        source, service, rule_version = _parse_filters(source, service, rule_version)
        definition = self._by_id().get(metric_id)
        if definition is None:
            raise PlatformError(404, "ANALYTICS_METRIC_NOT_FOUND", "找不到指標。")
        facts, period, envelope = self._context(principal, definition.detail_roles, start, end, mode, as_of)
        if not 0 <= offset or not 1 <= limit <= 100:
            raise PlatformError(422, "ANALYTICS_PAGE_INVALID", "分頁範圍無效。")
        data, listed, gaps = self._read(facts, principal, definition, period)
        if source is not None or service is not None or rule_version is not None:
            listed = [row for row in listed if _matches_filters(row, source, service, rule_version)]
        if group is not None and (not definition.grouped or group not in {row.group for row in listed}):
            raise PlatformError(404, "ANALYTICS_GROUP_NOT_FOUND", "找不到該分層。")
        rows = sorted((row for row in listed if (group is None or row.group == group)
                       and (row.detail_roles is None or row.detail_roles & principal.roles)),
                      key=lambda row: (row.at, row.id))
        extended = self.policy.contract_profile == "ux5_extended"
        entries = []
        for row in rows[offset:offset + limit]:
            item = {
                "id": row.id, "at": wire(row.at), "numerator": decimal_wire(row.numerator),
                "denominator": decimal_wire(row.denominator), "group": row.group, "state": row.state,
                "sources": [ref.view(principal.roles) for ref in row.evidence],
            }
            if extended:
                item["outcome"] = row.outcome
                item["context"] = dict(row.context) if row.context is not None else None
            entries.append(item)
        return {**envelope, "metric": metric_id, "source_version": data.version,
                "records": entries, "gaps": list(gaps), "total": len(rows),
                "next_offset": offset + limit if offset + limit < len(rows) else None}

    def economics(self, principal: Principal, start, end, mode, as_of) -> dict:
        return self.economics_snapshot(principal, start, end, mode, as_of)[0]

    def economics_snapshot(self, principal: Principal, start, end, mode, as_of) -> tuple[dict, str | None, tuple[datetime, ...]]:
        """Keep the statement version from the very same authorized ledger read."""
        facts, period, envelope = self._context(principal, ECON_ROLES, start, end, mode, as_of)
        inputs = facts.economy(str(principal.tenant_id), period)
        ledger, blocked, ledger_conflict, evidence_gap = _period_ledger(inputs.ledger, period)
        for kind, chain in inputs.blocked_ledger_chains:
            if kind in KINDS:
                blocked[kind].update((chain,) if chain in CHAINS else CHAINS)
        costs, cost_gap = period_costs(inputs.costs, period)
        gaps = list(inputs.gaps)
        if ledger_conflict:
            gaps.append("同一來源識別碼出現不同財務紀錄，待對帳。")
        if cost_gap:
            gaps.append(cost_gap)
        if evidence_gap:
            gaps.append(LEDGER_EVIDENCE_GAP)
        if inputs.blocked_ledger_chains and not gaps:
            gaps.append(LEDGER_EVIDENCE_GAP)
        currency_set = {row.currency for row in ledger} | {row.currency for row in costs}
        currency = next(iter(currency_set)) if len(currency_set) == 1 else None
        if len(currency_set) > 1:
            gaps.append("期間有多幣別，缺少已核定換算資料。")
        if not ledger:
            gaps.append("找不到該期間可用的財務紀錄。")
        if any(row.chain not in CHAINS for row in ledger):
            gaps.append("部分財務紀錄缺少服務鏈歸屬。")
        allocations = []
        for cost in costs:
            try:
                if cost.category not in CATEGORIES:
                    raise ValueError("invalid category")
                allocations.append((cost, allocate(cost)))
            except ValueError:
                gaps.append("成本金額或分攤動因不完整。")
        all_categories = {cost.category for cost, _ in allocations}
        if not set(CATEGORIES) <= all_categories:
            gaps.append("五類必要成本尚未完整歸集。")
        income_chains = {row.chain for row in ledger if row.kind == "recognized"}
        missing_income = set(CHAINS) - income_chains
        if missing_income or "recognized" not in inputs.complete_ledger_kinds:
            gaps.append("三條服務鏈須各有收入認列證據，零收入也需明確記錄。")
        blocked_kinds = {kind for kind, chains_set in blocked.items() if chains_set}
        complete = not gaps and not blocked_kinds and currency is not None and "recognized" in inputs.complete_ledger_kinds
        # A chain with no postings cannot supply a zero. Other posted income is
        # still verifiable unless an in-period document was rejected.
        available = set(inputs.complete_ledger_kinds).difference(blocked_kinds)
        if not income_chains:
            available.discard("recognized")
        consolidated = {
            kind: decimal_wire(sum((row.amount for row in ledger if row.kind == kind), ZERO))
            if currency is not None and kind in available else None
            for kind in KINDS
        }
        blocked["recognized"].update(missing_income)
        extended = self.policy.contract_profile == "ux5_extended"
        classification = self.policy.cost_classification
        chains = []
        top_direct = ZERO
        top_shared = ZERO
        for chain in CHAINS:
            own = [row for row in ledger if row.chain == chain]
            attributable = currency is not None and (not any(row.chain is None for row in ledger) or bool(own))
            flows = {
                kind: decimal_wire(sum((row.amount for row in own if row.kind == kind), ZERO))
                if attributable and kind in inputs.complete_ledger_kinds
                and chain not in blocked.get(kind, ()) and not any(
                    row.chain is None and row.kind == kind for row in ledger
                ) else None for kind in KINDS
            }
            costs_by_category = {
                category: sum((pieces.get(chain, ZERO) for cost, pieces in allocations if cost.category == category), ZERO)
                for category in CATEGORIES
            }
            total_cost = sum(costs_by_category.values(), ZERO)
            direct_cost = sum((costs_by_category[cat] for cat in classification.direct_categories), ZERO)
            shared_cost = sum((costs_by_category[cat] for cat in classification.shared_categories), ZERO)
            top_direct += direct_cost
            top_shared += shared_cost
            contribution = Decimal(flows["recognized"]) - total_cost if complete and flows["recognized"] is not None else None
            chain_entry = {"id": chain, "flows": flows, "costs": {
                key: decimal_wire(value) if complete else None for key, value in costs_by_category.items()
            }, "total_cost": decimal_wire(total_cost) if complete else None,
                "contribution": decimal_wire(contribution)}
            if extended:
                chain_entry["direct_cost"] = decimal_wire(direct_cost) if complete else None
                chain_entry["shared_cost"] = decimal_wire(shared_cost) if complete else None
            chains.append(chain_entry)
        total_cost = sum((cost.amount for cost, _ in allocations), ZERO) if complete else None
        contribution = Decimal(consolidated["recognized"]) - total_cost if total_cost is not None else None
        cost_totals = {
            category: decimal_wire(sum((cost.amount for cost, _ in allocations if cost.category == category), ZERO))
            if complete else None for category in CATEGORIES
        }
        policy_state = "TBD"
        if (extended and mode == "module_data"
                and self.policy.economics_policy_state == "approved"
                and classification.approved
                and bool(getattr(facts, "policy_approved", False))):
            policy_state = "approved"
        response = {**envelope, "currency": currency, "close_state": inputs.close_state,
                    "policy_state": policy_state, "state": "complete" if complete else "unavailable",
                    "gaps": list(dict.fromkeys(gaps)), "consolidated": consolidated, "chains": chains,
                    "cost_totals": cost_totals, "total_cost": decimal_wire(total_cost),
                    "contribution": decimal_wire(contribution),
                    "entries": [{"kind": row.kind, "chain": row.chain, "amount": decimal_wire(row.amount),
                                 "currency": row.currency, "source": row.evidence.view(principal.roles)} for row in ledger],
                    "allocations": [{"category": cost.category, "source_cost": decimal_wire(cost.amount), "currency": cost.currency,
                                     "shares": [{"chain": chain, "amount": decimal_wire(amount), "weight": dict(cost.weights)[chain]}
                                                for chain, amount in shares.items()],
                                     "source": cost.evidence.view(principal.roles)} for cost, shares in allocations]}
        if extended:
            response["direct_cost"] = decimal_wire(top_direct) if complete else None
            response["shared_cost"] = decimal_wire(top_shared) if complete else None
            cr = inputs.customer_results
            cr_gaps = list(cr.gaps) if cr and cr.gaps else ["尚未接通獲授權的客戶實績來源，不得以模型池績效代替。"]
            cr_wire = try_decimal_wire(cr.value) if cr is not None else None
            if cr is not None and cr.state == "complete" and cr.sources:
                if any(
                    ref.module.upper() in FORBIDDEN_CUSTOMER_RESULT_MODULES
                    or ref.resource in FORBIDDEN_CUSTOMER_RESULT_RESOURCES
                    for ref in cr.sources
                ):
                    response["customer_results"] = {
                        "state": "unavailable", "value": None, "currency": None,
                        "gaps": ["不得以模型池績效充當客戶已實現實績。"], "sources": [],
                    }
                elif any(
                    ref.module.upper() not in VERIFIED_CUSTOMER_RESULT_MODULES
                    or ref.resource not in VERIFIED_CUSTOMER_RESULT_RESOURCES
                    for ref in cr.sources
                ):
                    response["customer_results"] = {
                        "state": "unavailable", "value": None, "currency": None,
                        "gaps": ["客戶實績來源未經驗證或屬自述資料，不可採計。"], "sources": [],
                    }
                elif not is_valid_currency(cr.currency):
                    response["customer_results"] = {
                        "state": "unavailable", "value": None, "currency": None,
                        "gaps": ["客戶實績幣別無效或缺少幣別。"], "sources": [],
                    }
                elif cr_wire is None:
                    response["customer_results"] = {
                        "state": "unavailable", "value": None, "currency": None,
                        "gaps": ["客戶實績數值無效或超出可序列化範圍。"], "sources": [],
                    }
                elif any(
                    _source_key(ref) is None or not is_valid_evidence_version(ref.version) or not _valid_revision(ref, period)
                    for ref in cr.sources
                ):
                    response["customer_results"] = {
                        "state": "unavailable", "value": None, "currency": None,
                        "gaps": ["客戶實績缺少數值、幣別或截止前有效證據。"], "sources": [],
                    }
                else:
                    response["customer_results"] = {
                        "state": "complete",
                        "value": cr_wire,
                        "currency": cr.currency,
                        "gaps": list(cr.gaps),
                        "sources": [ref.view(principal.roles) for ref in cr.sources],
                    }
            else:
                response["customer_results"] = {"state": "unavailable", "value": None, "currency": None, "gaps": cr_gaps, "sources": []}
            fc = inputs.forecast
            posted_refs = {(row.evidence.resource, row.evidence.id) for row in ledger}
            fc_refs = [(ref.resource, ref.id) for ref in fc.sources] if fc is not None else []
            fc_gaps = list(fc.gaps) if fc and fc.gaps else ["尚未接通獨立預測來源，已實現數字不受影響。"]
            fc_wire = try_decimal_wire(fc.expected_contribution) if fc is not None else None
            if fc is not None and fc.state == "complete" and fc.sources:
                if not posted_refs.isdisjoint(fc_refs):
                    response["forecast"] = {
                        "state": "unavailable", "expected_contribution": None, "currency": None,
                        "gaps": ["預測來源不得引用已認列帳務紀錄。"], "sources": [],
                    }
                elif not is_valid_currency(fc.currency):
                    response["forecast"] = {
                        "state": "unavailable", "expected_contribution": None, "currency": None,
                        "gaps": ["預測來源缺少有效幣別。"], "sources": [],
                    }
                elif fc_wire is None:
                    response["forecast"] = {
                        "state": "unavailable", "expected_contribution": None, "currency": None,
                        "gaps": ["預測數值無效或超出可序列化範圍，已實現數字不受影響。"], "sources": [],
                    }
                elif any(
                    _source_key(ref) is None or not is_valid_evidence_version(ref.version) or not _valid_revision(ref, period)
                    for ref in fc.sources
                ):
                    response["forecast"] = {
                        "state": "unavailable", "expected_contribution": None, "currency": None,
                        "gaps": ["預測來源缺少數值、幣別或截止前有效證據。"], "sources": [],
                    }
                else:
                    response["forecast"] = {
                        "state": "complete",
                        "expected_contribution": fc_wire,
                        "currency": fc.currency,
                        "gaps": list(fc.gaps),
                        "sources": [ref.view(principal.roles) for ref in fc.sources],
                    }
            else:
                response["forecast"] = {"state": "unavailable", "expected_contribution": None, "currency": None, "gaps": fc_gaps, "sources": []}
        business_times = tuple(row.at for row in ledger) + tuple(cost.at for cost, _ in allocations)
        return response, inputs.statement_version, business_times

    def _context(self, principal, roles, start, end, mode, as_of):
        if not principal.enabled or principal.actor_type != "human" or not principal.roles & roles:
            raise PlatformError(403, "ANALYTICS_ACCESS_DENIED", "目前身分無權查看此經營分析資料。")
        if mode not in self.adapters:
            raise PlatformError(422, "ANALYTICS_SOURCE_INVALID", "資料模式無效。")
        period = Period.parse(start, end, as_of, self.clock())
        return self.adapters[mode], period, {"period": period.view(), "mode": mode, "metric_version": self.policy.metric_version()}

    @staticmethod
    def _description(definition) -> dict:
        return {key: getattr(definition, key) for key in ("id", "title", "source", "formula", "denominator_label", "unit")}

    @staticmethod
    def _read(facts, principal, definition, period):
        data = facts.metric(str(principal.tenant_id), definition.id, period, principal)
        scoped = tuple(row for row in data.samples if period.contains(row.at))
        rows, conflict = unique(scoped, lambda row: row.id)
        # Check every in-period version before suppressing an incomplete cohort.
        issues = []
        if not isinstance(data.version, str) or not data.version.strip():
            # Records require a string. Keep the version absent without inventing one.
            data = replace(data, version="")
            issues.append("資料集缺少來源版本，待核對。")
        if conflict:
            issues.append("同一來源識別碼有不同樣本，待核對。")
        if any(not _valid_sample_evidence(row, period) for row in scoped):
            issues.append(SOURCE_EVIDENCE_GAP)
        if definition.grouped and any(not row.group for row in scoped):
            issues.append("來源、方案、版本或成熟分層欄位不完整。")
        if issues:
            return data, [], tuple(dict.fromkeys((*data.gaps, *issues)))
        return data, rows, data.gaps

"""Fixed, explicitly synthetic December 2026 reconciliation inputs."""
from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal

from longhao_platform.types import Principal

from .domain import (
    CHAINS, TAIPEI, ZERO, CostInput, CustomerResultSnapshot, Dataset, EconomyInput,
    Evidence, ForecastSnapshot, LedgerRow, Period, Sample,
)
from .service import CATEGORIES, KINDS, allocate, period_costs

VERSION = "mock-three-service-chains-2026-12-v1"
START = datetime(2026, 12, 2, 9, tzinfo=TAIPEI)

# The named fixtures below model individual denominator records: a completed
# evaluation, a recommendation, a formal decision, a recipient, a candidate,
# or a settlement row. True means the source carries the required evidence.
RATIOS = {
    "eligible_match_rate": ((None, True), (None, False), (None, True)),
    "recommendation_acceptance_rate": (("model-A／2026-12", True), ("model-A／2026-12", False)),
    "research_basis_completeness": ((None, True), (None, True), (None, False)),
    "valid_delivery_rate": ((None, True), (None, True), (None, False)),
    "same_source_upgrade_rate": (("S03／standard-v1／rule-2／成熟12月", True),
                                 ("S03／standard-v1／rule-2／成熟12月", False),
                                 ("S04／guided-v1／rule-3／成熟12月", True)),
    "rule_conversion_rate": (("S03／standard-v1／rule-2／成熟12月", True),
                             ("S03／standard-v1／rule-2／成熟12月", False),
                             ("S03／standard-v1／rule-2／成熟12月", False)),
    "renewal_rate": (("standard-v1／12月到期", True), ("standard-v1／12月到期", False)),
    "automatic_reconciliation_rate": ((None, True), (None, True), (None, False)),
    "complaint_rate": ((None, True), (None, False), (None, False)),
    "first_contact_resolution_rate": ((None, True), (None, False)),
    "obligation_completion_rate": ((None, True), (None, False)),
    "retention_rate": (("standard-v1／2026-12／retention-90d", True),
                       ("standard-v1／2026-12／retention-90d", False)),
}

# Start, business completion and separate approval (where specified) are
# source timestamps. Open cases have no synthesized completion timestamp.
TIMELINES = {
    "signal_processing_time": ((0, 25, None), (60, 100, None)),
    "refund_completion_time": ((0, 45, 10), (180, None, 185)),
    "audit_evidence_time": ((0, 120, None), (240, 315, None)),
    "unknown_resolution_time": ((0, 18, None), (120, None, None)),
}

# Control totals are money flows, not formulas or derived KPI results.
AMOUNTS = {
    "online_model": {"receivable": "1200", "collected": "1200", "settled": "1170", "psp_fee": "30",
                     "prepaid": "600", "recognized": "600", "refunded": "0", "commission_paid": "0"},
    "standard_advisory": {"receivable": "3000", "collected": "3000", "settled": "2940", "psp_fee": "60",
                          "prepaid": "1100", "recognized": "1800", "refunded": "100", "commission_paid": "50"},
    "guided_member": {"receivable": "6000", "collected": "6000", "settled": "5880", "psp_fee": "120",
                       "prepaid": "2400", "recognized": "3400", "refunded": "200", "commission_paid": "120"},
}
COSTS = (
    ("shared-study-1", "shared_research", "300.01", (("online_model", 5), ("standard_advisory", 3), ("guided_member", 2))),
    ("ai-invoice-1", "ai", "140", (("online_model", 1), ("guided_member", 3))),
    ("data-license-1", "data", "100", (("online_model", 1), ("standard_advisory", 1), ("guided_member", 1))),
    ("labor-log-1", "labor", "170", (("standard_advisory", 1), ("guided_member", 1))),
    ("platform-invoice-1", "fulfilment", "90", (("online_model", 1), ("standard_advisory", 1), ("guided_member", 1))),
)
ACTIVE_CUSTOMERS = {"online_model": ("model-1", "model-2"), "standard_advisory": ("standard-1",),
                    "guided_member": ("guided-1", "guided-2")}


def source(resource, identifier, at):
    return Evidence("MOCK", resource, identifier, at, VERSION)


class MockFacts:
    def __init__(self, tenant: str | None):
        self.tenant = tenant

    def metric(self, tenant: str, identifier: str, period: Period, principal: Principal) -> Dataset:
        if tenant != self.tenant:
            return Dataset(VERSION, gaps=("目前租戶未啟用合成對帳場景。",))
        if identifier in RATIOS:
            samples = []
            for index, (group, success) in enumerate(RATIOS[identifier], 1):
                src_code = group.split("／")[0] if group and group.startswith("S0") else None
                chain = (
                    "standard_advisory" if group and "standard" in group
                    else "guided_member" if group and "guided" in group
                    else None
                )
                samples.append(Sample(
                    f"{identifier}-{index}", START + timedelta(hours=index), Decimal(int(success)), Decimal(1),
                    (source(identifier, f"{identifier}-source-{index}", START + timedelta(hours=index)),),
                    group,
                    outcome="positive" if success else "negative",
                    source_code=src_code,
                    service_chain=chain,
                ))
            gaps = ("留存母體與觀察期政策尚未核定，不可比較。",) if identifier == "retention_rate" else ()
            return Dataset(VERSION, tuple(samples), gaps)
        if identifier in TIMELINES:
            rows = []
            for index, (started, done, approval) in enumerate(TIMELINES[identifier], 1):
                at = START + timedelta(minutes=started)
                end = START + timedelta(minutes=done) if done is not None else None
                refs = [source(f"{identifier}_request", f"{identifier}-request-{index}", at)]
                if approval is not None:
                    refs.append(source("refund_approval", f"refund-approval-{index}", START + timedelta(minutes=approval)))
                if end is None or end > period.as_of:
                    rows.append(Sample(f"{identifier}-{index}", at, ZERO, ZERO, tuple(refs), state="pending"))
                else:
                    refs.append(source(f"{identifier}_confirmed", f"{identifier}-confirmed-{index}", end))
                    rows.append(Sample(f"{identifier}-{index}", at, Decimal(str((end - at).total_seconds())) / 60,
                                       Decimal(1), tuple(refs)))
            return Dataset(VERSION, tuple(rows))
        ledger = self.economy(tenant, period)
        if not period.contains(START):
            return Dataset(VERSION)
        costs, gap = period_costs(ledger.costs, period)
        if gap:
            return Dataset(VERSION, gaps=(gap,))
        if not set(CATEGORIES) <= {cost.category for cost in costs}:
            return Dataset(VERSION, gaps=("五類必要成本尚未完整歸集。",))
        splits = [(item, allocate(item)) for item in costs]
        rows = []
        for chain in CHAINS:
            members = ACTIVE_CUSTOMERS[chain]
            refs = tuple(source("active_service_customer", customer, START) for customer in members)
            refs += tuple(item.evidence for item, pieces in splits if chain in pieces)
            cost = sum((pieces.get(chain, ZERO) for _, pieces in splits), ZERO)
            rows.append(Sample(f"service-cost-{chain}", START, cost, Decimal(len(members)), refs, chain, service_chain=chain))
        return Dataset(VERSION, tuple(rows))

    def economy(self, tenant: str, period: Period) -> EconomyInput:
        cr = CustomerResultSnapshot(
            tenant, period.start, period.end, period.as_of, "internal_business_analysis",
            "unavailable", None, None, (), ("合成對帳情境不包含授權客戶實績。",),
        )
        fc = ForecastSnapshot(
            tenant, period.start, period.end, period.as_of,
            "unavailable", None, None, (), ("合成對帳情境不包含獨立預測來源。",),
        )
        if tenant != self.tenant:
            return EconomyInput((), (), ("目前租戶未啟用合成對帳場景。",), frozenset(), None, cr, fc)
        if not period.contains(START):
            return EconomyInput((), (), ("所選期間沒有合成對帳紀錄。",), frozenset(), None, cr, fc)
        rows = tuple(
            LedgerRow(kind, f"{chain}-{kind}", START, Decimal(amount), "TWD",
                      source(kind, f"{chain}-{kind}", START), chain)
            for chain in CHAINS for kind, amount in AMOUNTS[chain].items()
        )
        costs = tuple(CostInput(identifier, START, category, Decimal(amount), "TWD", weights,
                                 source("cost_input", identifier, START))
                      for identifier, category, amount, weights in COSTS)
        # An identical replay drives the allocation deduplication acceptance case.
        return EconomyInput(rows, (*costs, costs[0]), (), frozenset(KINDS), "mock_closed", cr, fc)

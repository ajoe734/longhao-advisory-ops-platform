"""UC-21-H / S21.4: only ledger sources known at the snapshot can support a flow."""
from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal

from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from modules.analytics.domain import Period, wire
from modules.analytics.mock_facts import MockFacts
from modules.analytics.service import AnalyticsService
from qa.test_ux_v4_analytics import QUERY


FINANCE = PERSONAS_BY_KEY["finance-operator"].principal()
TENANT = str(FINANCE.tenant_id)
CUTOFF = datetime.fromisoformat("2026-12-12T10:20:00Z")
LATER = CUTOFF + timedelta(microseconds=1)
PERIOD = Period.parse(QUERY["period_start"], QUERY["period_end"], None, CUTOFF)
LEDGER = MockFacts(TENANT).economy(TENANT, PERIOD).ledger
INCOME = next(row for row in LEDGER if row.kind == "recognized" and row.chain == "online_model")


def with_income(*versions):
    index = LEDGER.index(INCOME)
    return (*LEDGER[:index], *versions, *LEDGER[index + 1:])


class LocalLedger(MockFacts):
    """Keep the tenant, period and cost statement from the synthetic adapter."""

    def __init__(self, ledger):
        super().__init__(TENANT)
        self.ledger = ledger

    def economy(self, tenant, period):
        data = super().economy(tenant, period)
        return replace(data, ledger=self.ledger) if data.ledger else data


def economics(ledger, as_of=CUTOFF):
    facts = LocalLedger(ledger)
    service = AnalyticsService(facts, facts, clock=lambda: LATER)
    return service.economics(FINANCE, QUERY["period_start"], QUERY["period_end"], QUERY["mode"], wire(as_of))


def test_recognition_evidence_one_microsecond_after_snapshot():
    ledger = tuple(replace(row, evidence=replace(row.evidence, at=LATER)) if row.kind == "recognized" else row
                   for row in LEDGER)
    data = economics(ledger)
    assert (data["state"], data["consolidated"]["recognized"], data["contribution"]) == ("unavailable", None, None)
    assert data["gaps"]
    assert all(chain["flows"]["recognized"] is None and chain["contribution"] is None for chain in data["chains"])
    assert all(entry["kind"] != "recognized" for entry in data["entries"])
    assert data["consolidated"]["collected"] == "10200"


def test_absent_chain_keeps_posted_income_but_never_invents_zero():
    partial = economics(with_income())
    assert partial["state"] == "unavailable" and partial["contribution"] is None
    assert partial["consolidated"]["recognized"] == "5200"
    assert [chain["flows"]["recognized"] for chain in partial["chains"]] == [None, "1800", "3400"]
    empty = economics(tuple(row for row in LEDGER if row.kind != "recognized"))
    assert empty["consolidated"]["recognized"] is None and empty["gaps"]
    zero = economics(with_income(replace(INCOME, amount=Decimal("0"))))
    assert zero["state"] == "complete" and zero["chains"][0]["flows"]["recognized"] == "0"
    assert zero["contribution"] == "4399.99"

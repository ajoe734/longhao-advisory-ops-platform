"""UC-21 renewal snapshots through the module repositories and authorized service."""
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from modules.analytics.domain import TAIPEI
from modules.analytics.module_facts import ModuleFacts
from modules.analytics.service import AnalyticsService
from modules.contracts_entitlements.domain import Entitlement
from modules.contracts_entitlements.repository import InMemoryRepository as Entitlements
from modules.crm.domain import Conversion
from modules.crm.repository import InMemoryRepository as CRM
from modules.crm.source_policy import SourceDecision, SourceGeneration, SourceSignal

ACTOR = PERSONAS_BY_KEY["sales-supervisor"].principal()
TENANT = str(ACTOR.tenant_id)
AT = datetime(2026, 1, 8, tzinfo=UTC)
EXPIRY = AT + timedelta(days=1)
TICK = timedelta(microseconds=1)
ITEM = Entitlement("entry", TENANT, "customer", "contract", "service", "standard", AT, EXPIRY,
                   status="active", payment_condition_ref="paid", created_at=AT, updated_at=AT)


def decision(key, item=ITEM, at=AT, **changes):
    signal = SourceSignal(key, "S05", item.customer_id, AT, "renewable_contract", "existing", "campaign",
                          "standard", "renewal", "consent", True, 2, "standard", item.contract_id,
                          item.id, item.valid_until)
    return SourceDecision(replace(signal, **changes), 1, at, "unassigned", generation_id="run-" + key)


def seed(state, row, tenant=TENANT):
    key = row.signal.id
    state.source_decisions[tenant, key] = row
    state.source_signal_receipts[tenant, "S05", key] = row.generation_id
    state.source_generations[tenant, row.generation_id] = SourceGeneration(
        row.generation_id, tenant, "S05", row.rule_number, 1, row.evaluated_at, (key,), 0, 1)


def snapshot(*rows, items=(ITEM,), setup=None, cutoff=EXPIRY):
    contracts, crm = Entitlements(), CRM()
    contracts.atomic(lambda state: state.entitlements.update({(item.tenant_id, item.id): item for item in items}))

    def populate(state):
        for row in rows:
            seed(state, row)
        if setup:
            setup(state)

    crm.atomic(populate)
    world = SimpleNamespace(tenant_id=TENANT, modules={
        "M02": SimpleNamespace(repository=contracts), "M10": SimpleNamespace(repository=crm)})
    service = AnalyticsService(ModuleFacts(lambda: world), None, clock=lambda: EXPIRY + timedelta(days=1))
    query = ("2026-01-01", "2026-02-01", "module_data", cutoff.isoformat())
    view = service.view(ACTOR, *query)
    metric = next(row for row in view["metrics"] if row["id"] == "renewal_rate")
    return metric, service.records(ACTOR, "renewal_rate", *query, None, 0, 100)


@pytest.mark.parametrize("at", [AT, AT.astimezone(TAIPEI), AT + TICK])
def test_conflict(at):
    yes, no = decision("yes"), decision("no", at=at, eligible=False)
    metric, detail = snapshot(yes, no)
    reverse, records = snapshot(no, yes)
    assert (detail["total"], detail["gaps"]) == (records["total"], records["gaps"])
    assert (metric, detail) == (reverse, records)
    assert metric["state"] == "unavailable" and metric["value"] is None
    assert metric["gaps"] == detail["gaps"] and "衝突" in detail["gaps"][0]
    row, = detail["records"]
    assert row["state"] == "diagnostic" and row["denominator"] == "0"
    assert {ref["id"] for ref in row["sources"]} >= {"entry", "run-yes", "run-no"}

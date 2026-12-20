"""UC-21-H / S21.4: only ledger sources known at the snapshot can support a flow."""
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from longhao_platform import http as platform_http
from longhao_platform.app import PlatformRuntime, SyntheticAuthenticator
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from longhao_platform.synthetic_world import existing_world
from modules.analytics.domain import Period, wire
from modules.analytics.mock_facts import MockFacts
from modules.analytics.service import KINDS, AnalyticsService
from qa.test_ux_v4_analytics import PATH, QUERY, auth, read, response_contract


FINANCE = PERSONAS_BY_KEY["finance-operator"].principal()
TENANT = str(FINANCE.tenant_id)
CUTOFF = datetime.fromisoformat("2026-12-12T10:20:00Z")
LATER = CUTOFF + timedelta(microseconds=1)
PERIOD = Period.parse(QUERY["period_start"], QUERY["period_end"], None, CUTOFF)
LEDGER = MockFacts(TENANT).economy(TENANT, PERIOD).ledger
INCOME = next(row for row in LEDGER if row.kind == "recognized" and row.chain == "online_model")
LATE_INCOME = replace(INCOME, evidence=replace(INCOME.evidence, at=LATER))
GAP = "財務紀錄缺少截止前有效來源證據，相關金額不可計算。"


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
    assert data["gaps"].count(GAP) == 1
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


@pytest.mark.parametrize("source_time", [
    CUTOFF, datetime.fromisoformat("2026-12-12T18:20:00+08:00"),
    CUTOFF - timedelta(microseconds=1), datetime.fromisoformat("2026-11-15T12:00:00+08:00"),
])
def test_cutoff_and_historical_source_can_support_an_in_period_posting(source_time):
    row = replace(INCOME, at=CUTOFF, evidence=replace(INCOME.evidence, at=source_time))
    replay = replace(row, id="another-import", evidence=replace(row.evidence, at=datetime.fromisoformat(wire(source_time))))
    data = economics(with_income(row, row, replay))
    assert data["state"] == "complete" and data["gaps"] == []
    assert data["consolidated"]["recognized"] == "5800" and data["contribution"] == "4999.99"
    entry, = [entry for entry in data["entries"] if entry["source"]["id"] == INCOME.evidence.id]
    assert entry["source"]["at"] == wire(source_time)


def test_business_time_excludes_out_of_period_or_future_versions_before_conflict_checks():
    previous = replace(LATE_INCOME, at=datetime.fromisoformat("2026-11-30T23:59:59+08:00"))
    future = replace(LATE_INCOME, at=LATER)
    assert economics(with_income(previous, INCOME, future)) == economics(LEDGER)


@pytest.mark.parametrize("evidence", [
    None, replace(INCOME.evidence, at=None), replace(INCOME.evidence, at=CUTOFF.replace(tzinfo=None)),
    replace(INCOME.evidence, id=" "), replace(INCOME.evidence, version=""),
    replace(INCOME.evidence, module=""), replace(INCOME.evidence, resource=" "),
    replace(INCOME.evidence, id=[]),
])
def test_missing_source_fields_withhold_only_affected_flows_and_entries(evidence):
    data = economics(with_income(replace(INCOME, evidence=evidence)))
    assert data["state"] == "unavailable" and GAP in data["gaps"]
    assert data["consolidated"]["recognized"] is data["contribution"] is None
    assert [chain["flows"]["recognized"] for chain in data["chains"]] == [None, "1800", "3400"]
    assert data["entries"] == economics(with_income())["entries"]
    assert data["allocations"] == economics(LEDGER)["allocations"]


@pytest.mark.parametrize("kind", KINDS)
def test_late_document_blocks_its_flow_even_with_a_valid_posting_for_the_same_chain(kind):
    original = next(row for row in LEDGER if row.kind == kind and row.chain == "online_model")
    extra = replace(original, id="extra", evidence=replace(original.evidence, id="extra", at=LATER))
    data = economics((*LEDGER, extra))
    baseline = economics(LEDGER)
    assert data["state"] == "unavailable" and data["gaps"] == [GAP]
    assert data["contribution"] is None and all(chain["contribution"] is None for chain in data["chains"])
    assert data["consolidated"] == {**baseline["consolidated"], kind: None}
    for chain, expected in zip(data["chains"], baseline["chains"], strict=True):
        flows = expected["flows"]
        assert chain["flows"] == ({**flows, kind: None} if chain["id"] == original.chain else flows)
    assert data["entries"] == baseline["entries"]


@pytest.mark.parametrize("conflicting", [
    LATE_INCOME, replace(LATE_INCOME, id="second-import"),
    replace(LATE_INCOME, evidence=replace(LATE_INCOME.evidence, id="other-source")),
    replace(INCOME, evidence=None),
])
def test_conflicting_replay_preserves_both_gaps_in_either_order(conflicting):
    data = economics(with_income(INCOME, conflicting))
    assert data == economics(with_income(conflicting, INCOME))
    assert data["gaps"].count(GAP) == 1
    assert any("同一來源識別碼" in gap for gap in data["gaps"])
    assert data["state"] == "unavailable" and data["contribution"] is None
    assert data["consolidated"]["recognized"] is None
    assert [chain["flows"]["recognized"] for chain in data["chains"]] == [None, "1800", "3400"]
    assert data["entries"] == economics(with_income())["entries"]
    assert economics(with_income(INCOME, INCOME)) == economics(LEDGER)


def test_conflicting_assignment_blocks_both_chains_and_keeps_the_third():
    changed = replace(INCOME, id="second-import", amount=Decimal("99"), chain="guided_member",
                      evidence=replace(INCOME.evidence, version="v2"))
    data = economics(with_income(INCOME, changed))
    assert data == economics(with_income(changed, INCOME))
    assert GAP not in data["gaps"] and any("同一來源識別碼" in gap for gap in data["gaps"])
    assert data["consolidated"]["recognized"] is data["contribution"] is None
    assert [chain["flows"]["recognized"] for chain in data["chains"]] == [None, "1800", None]
    assert data["entries"] == economics(with_income())["entries"]


def test_one_settlement_can_support_both_net_and_fee():
    net = next(row for row in LEDGER if row.kind == "settled" and row.chain == "online_model")
    ledger = tuple(replace(row, id=net.id, evidence=net.evidence)
                   if row.kind == "psp_fee" and row.chain == net.chain else row for row in LEDGER)
    data = economics(ledger)
    assert data["state"] == "complete" and data["consolidated"] == economics(LEDGER)["consolidated"]
    assert {entry["kind"] for entry in data["entries"] if entry["source"]["id"] == net.id} == {"settled", "psp_fee"}


def test_late_unassigned_source_cannot_be_attributed_to_any_chain():
    data = economics((*LEDGER, replace(LATE_INCOME, id="unknown", chain=None,
                                      evidence=replace(LATE_INCOME.evidence, id="unknown"))))
    assert data["gaps"] == [GAP] and data["consolidated"]["recognized"] is None
    assert all(chain["flows"]["recognized"] is None for chain in data["chains"])
    assert data["entries"] == economics(LEDGER)["entries"]


def test_http_cutoff_repair_snapshot_advance_authorization_and_read_only(monkeypatch):
    class OtherTenantAuth(SyntheticAuthenticator):
        _principals = {
            **SyntheticAuthenticator._principals,
            "Bearer synthetic-other-finance": replace(FINANCE, tenant_id=uuid4()),
        }

    runtime = PlatformRuntime.bootstrap(authenticator=OtherTenantAuth())
    world = existing_world(runtime)
    late = replace(LATE_INCOME, evidence=replace(LATE_INCOME.evidence, link="/finance/revenue",
                                                link_roles=frozenset({"finance_operator"})))
    facts = LocalLedger(with_income(late, late))
    # Inject only the synthetic adapter and clock. Keep the module_data adapter and the real router.
    monkeypatch.setattr(platform_http, "AnalyticsService",
                        lambda live, mock: AnalyticsService(live, facts, clock=lambda: LATER))
    client = TestClient(platform_http.create_app(runtime))
    repo = world.modules["M14"].repository
    before = repo.read(deepcopy)
    audits, outbox = runtime.store.audits(), runtime.store.outbox()
    route = "/service-economics"
    query = {**QUERY, "as_of": "2026-12-12T18:20:00+08:00"}

    denied = read(client, route, "finance-operator", **query)
    assert denied == economics(facts.ledger)
    assert denied["period"] == PERIOD.view() and denied["state"] == "unavailable"
    assert denied["consolidated"]["recognized"] is denied["contribution"] is None
    assert GAP in denied["gaps"] and denied["entries"] == economics(with_income())["entries"]
    assert denied["consolidated"]["collected"] == "10200"

    def assert_restored(data, expected_time, link):
        assert data["state"] == "complete" and data["gaps"] == []
        assert data["consolidated"]["recognized"] == "5800"
        assert data["total_cost"] == "800.01" and data["contribution"] == "4999.99"
        assert len(data["entries"]) == len(LEDGER) and len(data["allocations"]) == 5
        entry, = [entry for entry in data["entries"] if entry["source"]["id"] == late.evidence.id]
        assert entry["source"]["at"] == wire(expected_time) and entry["source"]["link"] == link

    advanced = read(client, route, "finance-checker", **QUERY, as_of=wire(LATER))
    assert advanced["period"]["as_of"] == wire(LATER)
    assert_restored(advanced, LATER, None)
    assert read(client, route, "finance-operator", **query) == denied
    repaired = replace(late, evidence=replace(late.evidence, at=CUTOFF))
    facts.ledger = with_income(repaired, repaired)
    restored = read(client, route, "finance-operator", **query)
    assert restored["period"] == denied["period"]
    assert_restored(restored, CUTOFF, "/finance/revenue")
    assert read(client, route, "finance-operator", **query) == restored

    # No synthetic fallback in module_data or when the login belongs to another tenant.
    live = read(client, route, "finance-operator", **{**query, "mode": "module_data"})
    assert live["state"] == "unavailable" and live["entries"] == [] and live["contribution"] is None
    facts.ledger = with_income(late, late)
    url = PATH + route
    foreign = client.get(url, params=query, headers={"Authorization": "Bearer synthetic-other-finance"})
    assert foreign.status_code == 200
    data = foreign.json()
    response_contract().evolve(schema={"$ref": "#/components/schemas/AnalyticsEconomics"}).validate(data)
    assert data["entries"] == data["allocations"] == [] and GAP not in data["gaps"]
    assert data["consolidated"]["recognized"] is data["contribution"] is None
    assert client.get(url, params=query).status_code == 401
    for actor in ("internal-auditor", "marketing", "member-a"):
        response = client.get(url, params=query, headers=auth(actor))
        assert response.status_code == 403 and "entries" not in response.json()
    forged = {**auth("finance-operator"), "X-Tenant-Id": str(uuid4())}
    assert client.get(url, params=query, headers=forged).status_code == 400
    for invalid in ("2026-12-12T10:20:00", wire(LATER + timedelta(microseconds=1))):
        response = client.get(url, params={**query, "as_of": invalid}, headers=auth("finance-operator"))
        assert response.status_code == 422 and response.json()["code"] == "ANALYTICS_PERIOD_INVALID"
    assert repo.read(lambda state: state) == before
    assert runtime.store.audits() == audits and runtime.store.outbox() == outbox

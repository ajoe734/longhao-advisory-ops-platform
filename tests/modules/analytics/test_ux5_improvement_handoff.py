"""Synthetic Facts and target boundary only. Exercise real AnalyticsService and adapter."""
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import pytest

from longhao_platform.types import PlatformError, Principal
from modules.analytics.domain import Dataset, Evidence, Sample
from modules.analytics.improvement_handoff import ImprovementHandoff, Receipt
from modules.analytics.service import AnalyticsService

AT = datetime(2026, 1, 2, tzinfo=UTC)
NOW = datetime(2026, 2, 1, tzinfo=UTC)
METRIC = "rule_conversion_rate"
GROUP = "S03／plan@1／2／2026-01／segment／campaign"


class Facts:
    def __init__(self):
        self.metric_id = METRIC
        self.rows = tuple(
            Sample(str(i), AT, Decimal(i % 2), Decimal(1), (
                Evidence("M10", "source_generation", "batch", AT, "S03@2.1"),
                Evidence("M10", "source_assignment", str(i), AT, "v1", "/private", frozenset({"sales_supervisor"})),
            ), GROUP) for i in range(101)
        )
        self.dataset = Dataset("generation-v1", self.rows)
        self.tenants = []
        self.change_page = False

    def metric(self, tenant, identifier, period, principal):
        if identifier != self.metric_id:
            return Dataset("other")
        self.tenants.append(tenant)
        if self.change_page and len(self.tenants) == 3:
            return replace(self.dataset, version="v2")
        return self.dataset


class SyntheticTarget:
    def __init__(self, actor, owner):
        self.actor = actor
        self.owner = owner
        self.calls = []
        self.writes = {}
        self.timeout = False
        self.uncertain = False

    def lookup(self, principal, command):
        self.calls.append(("lookup", principal, command))
        if principal != self.actor or command.request.owner_id != self.owner:
            raise PlatformError(403, "TARGET_DENIED")
        if self.uncertain:
            raise TimeoutError
        receipt = self.writes.get(command.request.idempotency_key)
        if receipt and receipt.digest != command.digest:
            raise PlatformError(409, "KEY_REUSED")
        return receipt

    def execute(self, principal, command):
        self.calls.append(("execute", principal, command))
        assert principal == self.actor
        if command.request.expected_version != 3:
            raise PlatformError(409, "VERSION_CONFLICT")
        key = command.request.idempotency_key
        assert key not in self.writes
        self.writes[key] = Receipt(digest=command.digest, work_id="work-1")
        if self.timeout:
            raise TimeoutError
        return self.writes[key]


@pytest.fixture
def case():
    actor = Principal(uuid4(), uuid4(), "synthetic", frozenset({"sales_supervisor"}))
    facts = Facts()
    service = AnalyticsService(facts, None, clock=lambda: NOW)
    target = SyntheticTarget(actor, str(uuid4()))
    adapter = ImprovementHandoff(service, {"M10": target})
    selection = dict(metric=METRIC, group=GROUP, start="2026-01-01", end="2026-02-01",
                     as_of="2026-02-01T00:00:00Z", record_id="99")
    source = adapter.preview(actor, selection)
    facts.tenants.clear()
    payload = dict(selection=selection, fingerprint=source.fingerprint, module="M10", owner_id=target.owner,
                   problem="低於預期轉換率", measure="檢視來源規則", target="0.6",
                   observe_from="2026-02-02", observe_until="2026-03-01",
                   expected_version=3, idempotency_key="synthetic-01")
    return adapter, actor, payload, facts, target


def test_bind_and_replay(case):
    adapter, actor, payload, facts, target = case
    result = adapter.submit(actor, payload)
    assert result.state == "confirmed" and result.work_id == "work-1"
    assert facts.tenants == [str(actor.tenant_id)] * 3
    _, principal, command = target.calls[-1]
    assert principal is actor
    source = command.source
    assert source.selection.model_dump() == payload["selection"]
    assert (source.numerator, source.denominator, source.value) == ("50", "101", "0.49505")
    assert source.metric_version and source.source_version == "generation-v1"
    assert source.rule_versions == ("S03@2.1",)
    assert [ref.id for ref in source.evidence] == ["batch", "99"]
    assert "/private" not in command.model_dump_json()
    assert adapter.submit(actor, payload) == result
    with pytest.raises(PlatformError, match="KEY_REUSED"):
        adapter.submit(actor, dict(payload, measure="不同措施"))
    assert [call[0] for call in target.calls] == ["lookup", "execute", "lookup", "lookup"]
    assert len(target.writes) == 1


@pytest.mark.parametrize("change", [
    {"tenant_id": "other"}, {"roles": ["sales_supervisor"]}, {"value": "1"}, {"eligible": True},
    {"module": "M13"}, {"module": "other"}, {"problem": " "}, {"measure": " "}, {"owner_id": "bad"},
    {"target": "-1"}, {"target": "1.01"}, {"target": "NaN"}, {"observe_from": "2026-01-31"},
    {"observe_from": "2026-02-01"}, {"observe_until": "2026-02-02"}, {"observe_until": "2026-02-30"},
    {"observe_until": "2026-01-30"}, {"expected_version": True}, {"idempotency_key": " "},
])
def test_invalid_request(case, change):
    adapter, actor, payload, _, target = case
    with pytest.raises(PlatformError, match="IMPROVEMENT_INVALID"):
        adapter.submit(actor, payload | change)
    assert not target.calls


@pytest.mark.parametrize("change", [
    {"roles": frozenset({"marketing"})}, {"enabled": False}, {"actor_type": "agent"},
    {"roles": frozenset({"finance_checker"})},
])
def test_no_detail_access(case, change):
    adapter, actor, payload, _, target = case
    with pytest.raises(PlatformError) as error:
        adapter.submit(replace(actor, **change), payload)
    assert error.value.status == 403 and not target.calls


def test_same_ids_in_other_tenant(case):
    adapter, actor, payload, facts, target = case
    other = replace(actor, tenant_id=uuid4())
    with pytest.raises(PlatformError, match="SOURCE_CHANGED"):
        adapter.submit(other, payload)
    assert set(facts.tenants) == {str(other.tenant_id)} and not target.calls


@pytest.mark.parametrize("change", [
    "source", "missing", "rule", "other_record", "period", "snapshot", "page", "pending", "floor",
    "hidden", "gap", "group", "record", "metric", "mode",
])
def test_stale_or_unverifiable(case, change):
    adapter, actor, payload, facts, target = case
    selection = payload["selection"]
    if change in ("source", "missing"):
        facts.dataset = replace(facts.dataset, version="v2" if change == "source" else "")
    elif change == "page":
        facts.change_page = True
    elif change == "gap":
        facts.dataset = replace(facts.dataset, gaps=("incomplete",))
    elif change in ("rule", "other_record", "pending", "floor", "hidden"):
        index = 99 if change == "rule" else 0
        row = facts.rows[index]
        updates = {
            "rule": dict(evidence=(replace(row.evidence[0], version="S03@2.2"), row.evidence[1])),
            "other_record": dict(evidence=(replace(row.evidence[0], id="other"), row.evidence[1])),
            "pending": dict(state="pending"), "floor": dict(minimum_sample=102),
            "hidden": dict(detail_roles=frozenset({"finance_checker"})),
        }
        facts.dataset = replace(facts.dataset, samples=(
            *facts.rows[:index], replace(row, **updates[change]), *facts.rows[index + 1:],
        ))
    else:
        selection.update({
            "period": dict(start="2026-01-02"), "snapshot": dict(as_of="2026-01-31T00:00:00Z"),
            "group": dict(group="other"), "record": dict(record_id="0"),
            "metric": dict(metric="renewal_rate"), "mode": dict(mode="mock_reconciliation"),
        }[change])
    with pytest.raises(PlatformError):
        adapter.submit(actor, payload)
    assert not target.calls


def test_no_target(case):
    adapter, actor, payload, _, target = case
    result = ImprovementHandoff(adapter.analytics).submit(actor, payload)
    assert result.state == "not_connected" and result.work_id is None and not target.calls


def test_target_rejections(case):
    adapter, actor, payload, _, target = case
    with pytest.raises(PlatformError, match="TARGET_DENIED"):
        adapter.submit(actor, dict(payload, owner_id=str(uuid4())))
    with pytest.raises(PlatformError, match="VERSION_CONFLICT"):
        adapter.submit(actor, dict(payload, expected_version=2))
    assert not target.writes


def test_unknown_reconcile_before_retry(case):
    adapter, actor, payload, _, target = case
    target.timeout = True
    result = adapter.submit(actor, payload)
    assert result.state == "unknown" and result.work_id is None
    target.uncertain = True
    assert adapter.submit(actor, payload, lookup_only=True) == result
    target.uncertain = False
    assert adapter.submit(actor, payload, lookup_only=True).work_id == "work-1"
    assert len(target.writes) == 1
    target.writes[payload["idempotency_key"]] = Receipt(digest=target.calls[-1][2].digest, work_id=" ")
    assert adapter.submit(actor, payload, lookup_only=True) == result
    assert [call[0] for call in target.calls].count("execute") == 1


def test_service_cost_requires_finance_detail_and_statement(case):
    adapter, actor, payload, facts, target = case
    facts.metric_id = "service_cost_per_customer"
    chain = "standard_advisory"
    facts.dataset = Dataset("statement-v1", (Sample(
        chain, AT, Decimal(300), Decimal(2),
        (Evidence("M14", "active_contract_service", "contract-service", AT, "statement-v1"),
         Evidence("M13", "cost", "item", AT, "3")),
        chain, detail_roles=frozenset({"finance_checker"}),
    ),))
    adapter = ImprovementHandoff(adapter.analytics, {"M13": target})
    payload["selection"].update(metric=facts.metric_id, group=chain, record_id=chain)
    payload.update(module="M13", target="120")
    finance = replace(actor, roles=frozenset({"finance_checker"}))
    target.actor = finance
    source = adapter.preview(finance, payload["selection"])
    assert (source.value, source.unit, source.source_version) == ("150", "TWD", "statement-v1")
    payload.update(fingerprint=source.fingerprint)
    with pytest.raises(PlatformError):
        adapter.submit(replace(actor, roles=frozenset({"service_supervisor"})), payload)
    assert not target.calls
    assert adapter.submit(finance, payload).state == "confirmed"
    facts.dataset = replace(facts.dataset, version="statement-v2")
    with pytest.raises(PlatformError, match="SOURCE_CHANGED"):
        adapter.submit(finance, payload)
    assert len(target.writes) == 1


def test_unrelated_receipt_is_unknown(case, monkeypatch):
    adapter, actor, payload, _, target = case
    monkeypatch.setattr(target, "lookup", lambda principal, command: Receipt(digest="other", work_id="unrelated"))
    result = adapter.submit(actor, payload)
    assert result.state == "unknown" and result.work_id is None and not target.writes

"""UC-21-H / S21.4: general analytics samples must carry valid source identity, version, and cutoff time."""
from __future__ import annotations

from collections.abc import Callable
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from longhao_platform import http as platform_http
from longhao_platform.app import PlatformRuntime, SyntheticAuthenticator
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from longhao_platform.synthetic_world import existing_world
from modules.analytics.domain import TAIPEI, Dataset, Evidence, Period, Sample
from modules.analytics.mock_facts import VERSION, MockFacts
from modules.analytics.service import AnalyticsService
from qa.test_ux_v4_analytics import PATH, QUERY, auth, index, read, response_contract


CLOCK = datetime(2027, 1, 2, tzinfo=UTC)
AS_OF = "2027-01-02T00:00:00Z"
METRIC = "signal_processing_time"
SIBLING_METRIC = "research_basis_completeness"
GROUPED_METRIC = "same_source_upgrade_rate"
GROUP_S03 = "S03／standard-v1／rule-2／成熟12月"
GROUP_S04 = "S04／guided-v1／rule-3／成熟12月"
GAP = "樣本缺少截止前有效來源證據，待核對。"
CONFLICT_GAP = "同一來源識別碼有不同樣本，待核對。"
FOREIGN_GAP = "目前租戶未啟用合成對帳場景。"
ANALYST = PERSONAS_BY_KEY["analyst-reviewer"].principal()
TENANT = str(ANALYST.tenant_id)
PERIOD = Period.parse(QUERY["period_start"], QUERY["period_end"], AS_OF, CLOCK)


class LocalMetricFacts(MockFacts):
    """Override or mutate selected metric datasets for one tenant only."""

    def __init__(
        self,
        tenant: str,
        overrides: dict[str, Dataset] | None = None,
        mutators: dict[str, Callable[[Dataset], Dataset]] | None = None,
    ):
        super().__init__(tenant)
        self.overrides: dict[str, Dataset] = dict(overrides or {})
        self.mutators: dict[str, Callable[[Dataset], Dataset]] = dict(mutators or {})

    def metric(self, tenant: str, identifier: str, period: Period, principal) -> Dataset:
        if tenant == self.tenant and identifier in self.overrides:
            data = self.overrides[identifier]
        else:
            data = super().metric(tenant, identifier, period, principal)
        if tenant == self.tenant and identifier in self.mutators:
            return self.mutators[identifier](data)
        return data


def make_http_app(monkeypatch, *, overrides=None, mutators=None, authenticator=None):
    runtime = PlatformRuntime.bootstrap(authenticator=authenticator)
    world = existing_world(runtime)
    facts = LocalMetricFacts(world.tenant_id, overrides=overrides, mutators=mutators)

    def build_service(live, _mock, *, clock=None):
        return AnalyticsService(live, facts, clock=lambda: CLOCK)

    monkeypatch.setattr(platform_http, "AnalyticsService", build_service)
    client = TestClient(platform_http.create_app(runtime))
    return runtime, world, facts, client


def read_overview_and_records(
    client,
    persona: str,
    metric_id: str,
    as_of: str | None = AS_OF,
    group: str | None = None,
):
    query = dict(QUERY)
    if as_of is not None:
        query["as_of"] = as_of
    overview = read(client, "/metrics", persona, **query)
    metric = index(overview)[metric_id]
    record_query = {**QUERY, "as_of": overview["period"]["as_of"]}
    if group is not None:
        record_query["group"] = group
    detail = read(client, f"/metrics/{metric_id}/records", persona, **record_query)
    assert detail["period"] == overview["period"]
    assert detail["mode"] == overview["mode"] == QUERY["mode"]
    assert detail["metric_version"] == overview["metric_version"]
    assert detail["metric"] == metric_id
    assert detail["source_version"] == metric["source_version"]
    assert metric["gaps"] == detail["gaps"]
    return overview, metric, detail


def assert_unavailable_and_hidden(metric: dict, detail: dict, expected_gaps: list[str] | None = None):
    gaps = expected_gaps if expected_gaps is not None else [GAP]
    assert metric["state"] == "unavailable"
    assert metric["value"] is None
    assert metric["numerator"] is None
    assert metric["denominator"] is None
    assert metric["observations"] == 0
    assert metric["pending"] == 0
    assert metric["groups"] == []
    assert metric["gaps"] == gaps
    assert metric["source_version"] == VERSION
    assert detail["records"] == []
    assert detail["total"] == 0
    assert detail["next_offset"] is None
    assert detail["gaps"] == gaps
    assert detail["source_version"] == VERSION


def validate_contract(schema_name: str, payload: dict):
    response_contract().evolve(schema={"$ref": f"#/components/schemas/{schema_name}"}).validate(payload)


def blank_first_signal_version(data: Dataset) -> Dataset:
    samples = list(data.samples)
    first = samples[0]
    first_ev = (replace(first.evidence[0], version=""), *first.evidence[1:])
    samples[0] = replace(first, evidence=first_ev)
    return replace(data, samples=tuple(samples))


def replace_first_evidence(data: Dataset, **changes) -> Dataset:
    samples = list(data.samples)
    first = samples[0]
    first_ev = (replace(first.evidence[0], **changes), *first.evidence[1:])
    samples[0] = replace(first, evidence=first_ev)
    return replace(data, samples=tuple(samples))


def base_signal_dataset() -> Dataset:
    return MockFacts(TENANT).metric(TENANT, METRIC, PERIOD, ANALYST)


def test_minimal_counterexample_blank_signal_version_rejected_in_http_and_service(monkeypatch):
    mutators = {METRIC: blank_first_signal_version}
    runtime, world, facts, client = make_http_app(monkeypatch, mutators=mutators)
    http_overview, http_metric, http_detail = read_overview_and_records(
        client, "analyst-reviewer", METRIC, as_of=None,
    )
    assert http_overview["period"] == PERIOD.view()

    # Sibling metric under the same role remains unaffected and complete.
    sibling = index(http_overview)[SIBLING_METRIC]
    assert sibling["state"] == "complete"
    assert sibling["gaps"] == []

    # Direct service call shares the exact same _read path and matches HTTP output.
    svc_facts = LocalMetricFacts(world.tenant_id, mutators=mutators)
    service = AnalyticsService(svc_facts, svc_facts, clock=lambda: CLOCK)
    principal = ANALYST
    if str(principal.tenant_id) != world.tenant_id:
        principal = replace(principal, tenant_id=runtime.store.tenant_id if hasattr(runtime.store, "tenant_id") else principal.tenant_id)
    svc_overview = service.view(principal, QUERY["period_start"], QUERY["period_end"], QUERY["mode"], AS_OF)
    svc_metric = index(svc_overview)[METRIC]
    svc_detail = service.records(
        principal, METRIC, QUERY["period_start"], QUERY["period_end"], QUERY["mode"], AS_OF, None, 0, 20,
    )
    validate_contract("AnalyticsOverview", svc_overview)
    validate_contract("AnalyticsRecordResult", svc_detail)
    assert (http_metric, http_detail) == (svc_metric, svc_detail)
    assert_unavailable_and_hidden(http_metric, http_detail)


@pytest.mark.parametrize(
    "changes",
    [
        {"module": ""},
        {"module": " "},
        {"module": "\t\n"},
        {"module": None},
        {"resource": ""},
        {"resource": "  "},
        {"resource": "\t"},
        {"resource": None},
        {"id": ""},
        {"id": "   "},
        {"id": "\n"},
        {"id": None},
        {"version": ""},
        {"version": " "},
        {"version": "\t\u3000"},
        {"version": None},
        {"at": None},
        {"at": CLOCK.replace(tzinfo=None)},
        {"at": CLOCK + timedelta(microseconds=1)},
    ],
    ids=[
        "module_empty",
        "module_space",
        "module_tab_newline",
        "module_none",
        "resource_empty",
        "resource_spaces",
        "resource_tab",
        "resource_none",
        "id_empty",
        "id_spaces",
        "id_newline",
        "id_none",
        "version_empty",
        "version_space",
        "version_tab_fullwidth_space",
        "version_none",
        "at_none",
        "at_naive",
        "at_after_cutoff",
    ],
)
def test_blank_whitespace_and_missing_identity_version_or_time_rejected(monkeypatch, changes):
    mutators = {METRIC: lambda data: replace_first_evidence(data, **changes)}
    _, _, _, client = make_http_app(monkeypatch, mutators=mutators)
    _, metric, detail = read_overview_and_records(client, "analyst-reviewer", METRIC)
    assert_unavailable_and_hidden(metric, detail)


@pytest.mark.parametrize(
    "evidence",
    [
        (),
        (None,),
        (Evidence("MOCK", "signal_processing_time_request", "req-valid", CLOCK - timedelta(days=1), VERSION), None),
        None,
    ],
    ids=["empty_tuple", "single_none", "valid_plus_none", "collection_none"],
)
def test_empty_or_non_evidence_collection_rejected(monkeypatch, evidence):
    def mutate(data: Dataset) -> Dataset:
        samples = list(data.samples)
        samples[0] = replace(samples[0], evidence=evidence)
        return replace(data, samples=tuple(samples))

    _, _, _, client = make_http_app(monkeypatch, mutators={METRIC: mutate})
    _, metric, detail = read_overview_and_records(client, "analyst-reviewer", METRIC)
    assert_unavailable_and_hidden(metric, detail)


def test_multi_source_mixed_invalid_and_swapped_input_orders(monkeypatch):
    base = base_signal_dataset()
    first, second = base.samples
    valid_req, valid_conf = first.evidence
    invalid_req = replace(valid_req, id="   ")
    invalid_conf = replace(valid_conf, version=" ")

    _, _, facts, client = make_http_app(monkeypatch, overrides={})

    # Single sample with multiple sources: invalid in either position must reject identically.
    source_pairs = [
        (valid_req, invalid_conf),
        (invalid_conf, valid_req),
        (invalid_req, valid_conf),
        (valid_conf, invalid_req),
    ]
    results = []
    for pair in source_pairs:
        facts.overrides[METRIC] = Dataset(VERSION, (replace(first, evidence=pair), second))
        _, metric, detail = read_overview_and_records(client, "analyst-reviewer", METRIC)
        assert_unavailable_and_hidden(metric, detail)
        results.append((metric, detail))
    assert all(result == results[0] for result in results[1:])

    # Multi-sample dataset: swapping valid and invalid samples must reject identically.
    bad_first = replace(first, evidence=(invalid_req, valid_conf))
    sample_results = []
    for ordered in ((second, bad_first), (bad_first, second)):
        facts.overrides[METRIC] = Dataset(VERSION, ordered)
        _, metric, detail = read_overview_and_records(client, "analyst-reviewer", METRIC)
        assert_unavailable_and_hidden(metric, detail)
        sample_results.append((metric, detail))
    assert sample_results[0] == sample_results[1]

    # Conflicting same-ID replay with blank version: both orders report conflict + evidence gap.
    blank_replay = replace(first, evidence=(replace(valid_req, version=""), valid_conf))
    replay_results = []
    for pair in ((first, blank_replay), (blank_replay, first)):
        facts.overrides[METRIC] = Dataset(VERSION, pair)
        _, metric, detail = read_overview_and_records(client, "analyst-reviewer", METRIC)
        assert_unavailable_and_hidden(metric, detail, [CONFLICT_GAP, GAP])
        replay_results.append((metric, detail))
    assert replay_results[0] == replay_results[1]

    # Grouped metric: one S03 sample with blank id poisons all groups in both orders.
    upgrade_base = MockFacts(TENANT).metric(TENANT, GROUPED_METRIC, PERIOD, PERSONAS_BY_KEY["sales-supervisor"].principal())
    s03_samples = [s for s in upgrade_base.samples if s.group == GROUP_S03]
    s04_samples = [s for s in upgrade_base.samples if s.group == GROUP_S04]
    bad_s03 = replace(s03_samples[0], evidence=(replace(s03_samples[0].evidence[0], id=""),))
    grouped_results = []
    for ordered in ((bad_s03, *s03_samples[1:], *s04_samples), (*s04_samples, *s03_samples[1:], bad_s03)):
        facts.overrides[GROUPED_METRIC] = Dataset(VERSION, ordered)
        _, metric, detail = read_overview_and_records(client, "sales-supervisor", GROUPED_METRIC)
        assert_unavailable_and_hidden(metric, detail)
        grouped_results.append((metric, detail))
        for stale_group in (GROUP_S03, GROUP_S04):
            stale = client.get(
                f"{PATH}/metrics/{GROUPED_METRIC}/records",
                params={**QUERY, "as_of": AS_OF, "group": stale_group},
                headers=auth("sales-supervisor"),
            )
            assert stale.status_code == 404
            assert stale.json()["code"] == "ANALYTICS_GROUP_NOT_FOUND"
    assert grouped_results[0] == grouped_results[1]


def test_valid_linkless_sources_and_cutoff_boundaries_preserved(monkeypatch):
    base = base_signal_dataset()
    first, second = base.samples
    req1, conf1 = first.evidence
    req2, conf2 = second.evidence

    # Explicit linkless evidence + role-gated link hidden from analyst-reviewer.
    first_mod = replace(
        first,
        evidence=(
            replace(req1, link=None, link_roles=frozenset(), at=datetime.fromisoformat("2026-11-15T08:00:00Z")),
            replace(conf1, link="/research/1", link_roles=frozenset({"research_supervisor"}), at=CLOCK),
        ),
    )
    second_mod = replace(
        second,
        evidence=(
            replace(req2, link=None, link_roles=frozenset(), at=CLOCK.astimezone(TAIPEI)),
            replace(conf2, link=None, link_roles=frozenset()),
        ),
    )
    # Out-of-period samples with blank version must be excluded by Period.contains and not poison the period.
    future_bad = Sample(
        "signal_processing_time-future",
        CLOCK + timedelta(microseconds=1),
        Decimal(10),
        Decimal(1),
        (Evidence("MOCK", "signal_processing_time_request", "future-req", CLOCK, ""),),
    )
    pre_period_bad = Sample(
        "signal_processing_time-pre",
        datetime.fromisoformat("2026-11-30T15:59:59Z"),
        Decimal(10),
        Decimal(1),
        (Evidence("MOCK", "signal_processing_time_request", "pre-req", CLOCK, ""),),
    )
    overrides = {METRIC: Dataset(VERSION, (first_mod, second_mod, future_bad, pre_period_bad))}
    _, _, _, client = make_http_app(monkeypatch, overrides=overrides)
    _, metric, detail = read_overview_and_records(client, "analyst-reviewer", METRIC)
    assert metric["state"] == "complete"
    assert (metric["value"], metric["numerator"], metric["denominator"]) == ("32.5", "65", "2")
    assert (metric["observations"], metric["pending"], metric["gaps"]) == (2, 0, [])
    assert detail["total"] == 2 and detail["gaps"] == []
    assert all(ref["link"] is None for row in detail["records"] for ref in row["sources"])
    assert [ref["at"] for ref in detail["records"][0]["sources"]] == [
        "2026-11-15T08:00:00Z",
        "2027-01-02T00:00:00Z",
    ]
    assert detail["records"][1]["sources"][0]["at"] == "2027-01-02T00:00:00Z"


def test_http_same_snapshot_recovery_permissions_tenant_isolation_and_zero_writes(monkeypatch):
    class OtherTenantAuth(SyntheticAuthenticator):
        _principals = {
            **SyntheticAuthenticator._principals,
            "Bearer synthetic-other-analyst": replace(ANALYST, tenant_id=uuid4()),
        }

    runtime, world, facts, client = make_http_app(monkeypatch, authenticator=OtherTenantAuth())
    module_keys = ("M05", "M07", "M08", "M10", "M14")
    before_audits = deepcopy(runtime.store.audits())
    before_outbox = deepcopy(runtime.store.outbox())
    before_modules = {key: world.modules[key].repository.read(lambda state: deepcopy(state)) for key in module_keys}

    # Baseline valid read at pinned snapshot.
    _, baseline_metric, baseline_detail = read_overview_and_records(client, "analyst-reviewer", METRIC)
    assert baseline_metric["state"] == "complete"
    assert (baseline_metric["value"], baseline_metric["numerator"], baseline_metric["denominator"]) == ("32.5", "65", "2")
    assert baseline_detail["total"] == 2 and baseline_detail["gaps"] == []

    # Mutate signal_processing_time version to blank and same_source_upgrade_rate id to blank.
    facts.mutators[METRIC] = blank_first_signal_version
    facts.mutators[GROUPED_METRIC] = lambda data: replace_first_evidence(data, id="")

    # Both authorized research roles see unavailable + hidden records at the same snapshot.
    for persona in ("analyst-reviewer", "research-supervisor"):
        _, metric, detail = read_overview_and_records(client, persona, METRIC)
        assert_unavailable_and_hidden(metric, detail)

    query = {**QUERY, "as_of": AS_OF}
    # Roles without research permission stay restricted without leaking gap details.
    for persona in ("finance-operator", "delivery-operator"):
        overview = read(client, "/metrics", persona, **query)
        metric = index(overview)[METRIC]
        assert metric["state"] == "restricted"
        assert metric["gaps"] == []
        assert metric["can_drill"] is False
        assert client.get(f"{PATH}/metrics/{METRIC}/records", params=query, headers=auth(persona)).status_code == 403

    # Summary-only marketing reader sees the gap on same_source_upgrade_rate, but cannot drill.
    marketing_overview = read(client, "/metrics", "marketing", **query)
    marketing_metric = index(marketing_overview)[GROUPED_METRIC]
    assert marketing_metric["state"] == "unavailable"
    assert marketing_metric["gaps"] == [GAP]
    assert marketing_metric["can_drill"] is False
    assert client.get(f"{PATH}/metrics/{GROUPED_METRIC}/records", params=query, headers=auth("marketing")).status_code == 403

    # Customer actor, unauthenticated caller, and forged X-Tenant-Id header are rejected.
    assert client.get(f"{PATH}/metrics", params=query, headers=auth("member-a")).status_code == 403
    assert client.get(f"{PATH}/metrics/{METRIC}/records", params=query, headers=auth("member-a")).status_code == 403
    assert client.get(f"{PATH}/metrics", params=query).status_code == 401
    assert client.get(
        f"{PATH}/metrics",
        params=query,
        headers={**auth("analyst-reviewer"), "X-Tenant-Id": str(uuid4())},
    ).status_code == 400

    # Foreign-tenant analyst sees neither primary tenant records nor its source-evidence gap.
    foreign_headers = {"Authorization": "Bearer synthetic-other-analyst"}
    foreign_overview = client.get(f"{PATH}/metrics", params=query, headers=foreign_headers)
    assert foreign_overview.status_code == 200
    validate_contract("AnalyticsOverview", foreign_overview.json())
    foreign_metric = index(foreign_overview.json())[METRIC]
    assert foreign_metric["gaps"] == [FOREIGN_GAP]
    assert GAP not in foreign_metric["gaps"]
    foreign_records = client.get(f"{PATH}/metrics/{METRIC}/records", params=query, headers=foreign_headers)
    assert foreign_records.status_code == 200
    validate_contract("AnalyticsRecordResult", foreign_records.json())
    assert foreign_records.json()["records"] == []
    assert foreign_records.json()["gaps"] == [FOREIGN_GAP]

    # Recover valid source version at the exact same pinned snapshot.
    facts.mutators.clear()
    _, recovered_metric, recovered_detail = read_overview_and_records(client, "analyst-reviewer", METRIC)
    assert recovered_metric == baseline_metric
    assert recovered_detail == baseline_detail

    # All reads (valid, gap-blocked, restricted, 403, 401, 400, cross-tenant, recovered) produce zero writes.
    assert runtime.store.audits() == before_audits
    assert runtime.store.outbox() == before_outbox
    for key in module_keys:
        assert world.modules[key].repository.read(lambda state: state) == before_modules[key]

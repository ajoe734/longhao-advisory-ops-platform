"""UC-21-H / S21.4: shared analytics read path must reject post-cutoff or missing sample evidence."""
from __future__ import annotations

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
from modules.analytics.domain import Dataset, Evidence, Period, Sample
from modules.analytics.mock_facts import VERSION, MockFacts
from modules.analytics.service import AnalyticsService
from qa.test_ux_v4_analytics import PATH, QUERY, auth, index, read, response_contract


CUTOFF = datetime.fromisoformat("2026-12-12T10:20:00Z")
AS_OF = "2026-12-12T10:20:00Z"
LATER = CUTOFF + timedelta(microseconds=1)
GAP = "樣本缺少截止前有效來源證據，待核對。"
GROUP_GAP = "來源、方案、版本或成熟分層欄位不完整。"
GROUP_S03 = "S03／standard-v1／rule-2／成熟12月"
GROUP_S04 = "S04／guided-v1／rule-3／成熟12月"
FINANCE = PERSONAS_BY_KEY["finance-operator"].principal()
TENANT = str(FINANCE.tenant_id)
PERIOD = Period.parse(QUERY["period_start"], QUERY["period_end"], AS_OF, CUTOFF + timedelta(days=1))


class LocalMetricFacts(MockFacts):
    """Override selected metric datasets for one tenant while preserving all other metrics and tenants."""

    def __init__(self, tenant: str, overrides: dict[str, Dataset] | None = None):
        super().__init__(tenant)
        self.overrides: dict[str, Dataset] = dict(overrides or {})

    def metric(self, tenant: str, identifier: str, period: Period, principal) -> Dataset:
        if tenant == self.tenant and identifier in self.overrides:
            return self.overrides[identifier]
        return super().metric(tenant, identifier, period, principal)


def make_http_app(monkeypatch, overrides: dict[str, Dataset], authenticator=None):
    runtime = PlatformRuntime.bootstrap(authenticator=authenticator)
    world = existing_world(runtime)
    facts = LocalMetricFacts(world.tenant_id, overrides)

    def build_service(live, _mock, *, clock=None):
        return AnalyticsService(live, facts, clock=lambda: CUTOFF + timedelta(days=1))

    monkeypatch.setattr(platform_http, "AnalyticsService", build_service)
    client = TestClient(platform_http.create_app(runtime))
    return runtime, world, facts, client


def read_overview_and_records(client, persona: str, metric_id: str, as_of: str = AS_OF, group: str | None = None):
    query = {**QUERY, "as_of": as_of}
    overview = read(client, "/metrics", persona, **query)
    metric = index(overview)[metric_id]
    record_query = dict(query)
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


def assert_unavailable_summary_and_drill(metric: dict, detail: dict, expected_gaps: list[str] | None = None):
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


def test_minimal_counterexample_post_cutoff_evidence_rejected_in_service_and_http(monkeypatch):
    sample = Sample(
        "recon-cutoff-1",
        CUTOFF,
        Decimal(1),
        Decimal(1),
        (Evidence("MOCK", "settlement_import", "import-1", LATER, VERSION),),
    )
    overrides = {"automatic_reconciliation_rate": Dataset(VERSION, (sample,))}

    facts = LocalMetricFacts(TENANT, overrides)
    service = AnalyticsService(facts, facts, clock=lambda: CUTOFF + timedelta(days=1))
    svc_overview = service.view(FINANCE, QUERY["period_start"], QUERY["period_end"], QUERY["mode"], AS_OF)
    svc_metric = index(svc_overview)["automatic_reconciliation_rate"]
    svc_detail = service.records(
        FINANCE, "automatic_reconciliation_rate", QUERY["period_start"], QUERY["period_end"], QUERY["mode"], AS_OF, None, 0, 20,
    )
    validate_contract("AnalyticsOverview", svc_overview)
    validate_contract("AnalyticsRecordResult", svc_detail)
    assert svc_overview["period"] == svc_detail["period"] == PERIOD.view()
    _, _, _, client = make_http_app(monkeypatch, overrides)
    _, http_metric, http_detail = read_overview_and_records(client, "finance-operator", "automatic_reconciliation_rate")
    assert (http_metric, http_detail) == (svc_metric, svc_detail)
    assert_unavailable_summary_and_drill(http_metric, http_detail)


@pytest.mark.parametrize(
    "evidence",
    [
        (),
        (
            Evidence("MOCK", "settlement_import", "import-before", CUTOFF - timedelta(seconds=1), VERSION),
            Evidence("MOCK", "settlement_import", "import-after", LATER, VERSION),
        ),
    ],
    ids=["empty_evidence", "mixed_before_and_after_evidence"],
)
def test_empty_or_partially_post_cutoff_evidence_rejected(monkeypatch, evidence):
    sample = Sample("recon-bad-ev", CUTOFF, Decimal(1), Decimal(1), evidence)
    overrides = {"automatic_reconciliation_rate": Dataset(VERSION, (sample,))}
    _, _, _, client = make_http_app(monkeypatch, overrides)
    _, metric, detail = read_overview_and_records(client, "finance-operator", "automatic_reconciliation_rate")
    assert_unavailable_summary_and_drill(metric, detail)


def test_conflicting_replay_preserves_cutoff_gap_until_correction(monkeypatch):
    key = "automatic_reconciliation_rate"
    ref = Evidence("MOCK", "settlement_import", "import-1", CUTOFF, VERSION)
    original = Sample("recon-1", CUTOFF, Decimal(1), Decimal(1), (ref,))
    late = replace(original, evidence=(replace(ref, at=LATER),))
    _, _, facts, client = make_http_app(monkeypatch, {})

    for pair in ((original, late), (late, original)):
        facts.overrides[key] = Dataset(VERSION, pair)
        _, metric, detail = read_overview_and_records(client, "finance-operator", key)
        assert_unavailable_summary_and_drill(metric, detail, ["同一來源識別碼有不同樣本，待核對。", GAP])

    facts.overrides[key] = Dataset(VERSION, (original, original))
    _, metric, detail = read_overview_and_records(client, "finance-operator", key)
    assert (metric["state"], metric["numerator"], metric["denominator"], metric["gaps"]) == ("complete", "1", "1", [])
    assert detail["total"] == 1
    assert detail["records"][0]["sources"] == [ref.view(FINANCE.roles)]


@pytest.mark.parametrize(
    "samples, expected_at",
    [
        (
            (Sample("recon-exact-utc", CUTOFF, Decimal(1), Decimal(1),
                    (Evidence("MOCK", "settlement_import", "import-utc", CUTOFF, VERSION),)),),
            "2026-12-12T10:20:00Z",
        ),
        (
            (Sample("recon-exact-taipei", CUTOFF, Decimal(1), Decimal(1),
                    (Evidence("MOCK", "settlement_import", "import-tpe",
                              datetime.fromisoformat("2026-12-12T18:20:00+08:00"), VERSION),)),),
            "2026-12-12T10:20:00Z",
        ),
        (
            (Sample("recon-pre-period", CUTOFF, Decimal(1), Decimal(1),
                    (Evidence("MOCK", "settlement_import", "import-hist",
                              datetime.fromisoformat("2026-11-15T08:00:00Z"), VERSION),)),),
            "2026-11-15T08:00:00Z",
        ),
        (
            (
                Sample("recon-valid", CUTOFF, Decimal(1), Decimal(1),
                       (Evidence("MOCK", "settlement_import", "import-ok", CUTOFF, VERSION),)),
                Sample("recon-future-sample", LATER, Decimal(0), Decimal(1),
                       (Evidence("MOCK", "settlement_import", "import-future", LATER, VERSION),)),
            ),
            "2026-12-12T10:20:00Z",
        ),
    ],
    ids=["exact_utc_cutoff", "exact_taipei_cutoff", "pre_period_historical_evidence", "future_sample_excluded_by_period"],
)
def test_boundary_exact_cutoff_and_pre_period_historical_evidence_remain_usable(monkeypatch, samples, expected_at):
    overrides = {"automatic_reconciliation_rate": Dataset(VERSION, samples)}
    _, _, _, client = make_http_app(monkeypatch, overrides)
    _, metric, detail = read_overview_and_records(client, "finance-operator", "automatic_reconciliation_rate")
    assert metric["state"] == "complete"
    assert (metric["value"], metric["numerator"], metric["denominator"]) == ("1", "1", "1")
    assert (metric["observations"], metric["pending"], metric["gaps"]) == (1, 0, [])
    assert detail["total"] == 1 and detail["gaps"] == []
    assert detail["records"][0]["state"] == "observed"
    assert [ref["at"] for ref in detail["records"][0]["sources"]] == [expected_at]


def test_mixed_valid_success_and_invalid_failure_never_inflates_ratio_and_recovers(monkeypatch):
    valid_success = Sample(
        "recon-ok",
        CUTOFF - timedelta(minutes=2),
        Decimal(1),
        Decimal(1),
        (Evidence("MOCK", "settlement_import", "import-ok", CUTOFF - timedelta(minutes=1), VERSION),),
    )
    invalid_failure = Sample(
        "recon-bad-fail",
        CUTOFF,
        Decimal(0),
        Decimal(1),
        (Evidence("MOCK", "settlement_import", "import-late", LATER, VERSION),),
    )
    overrides = {"automatic_reconciliation_rate": Dataset(VERSION, (valid_success, invalid_failure))}
    _, _, facts, client = make_http_app(monkeypatch, overrides)

    # Must NOT drop the failing sample and emit complete / 1 from the remaining success.
    _, metric, detail = read_overview_and_records(client, "finance-operator", "automatic_reconciliation_rate")
    assert_unavailable_summary_and_drill(metric, detail)

    # Recovery A: correct the missing/late evidence timestamp at the same snapshot.
    fixed_failure = replace(
        invalid_failure,
        evidence=(Evidence("MOCK", "settlement_import", "import-fixed", CUTOFF, VERSION),),
    )
    facts.overrides["automatic_reconciliation_rate"] = Dataset(VERSION, (valid_success, fixed_failure))
    _, recovered, recovered_detail = read_overview_and_records(client, "finance-operator", "automatic_reconciliation_rate")
    assert recovered["state"] == "complete"
    assert (recovered["value"], recovered["numerator"], recovered["denominator"]) == ("0.5", "1", "2")
    assert recovered["gaps"] == [] and recovered_detail["total"] == 2 and recovered_detail["gaps"] == []
    assert [row["id"] for row in recovered_detail["records"]] == ["recon-ok", "recon-bad-fail"]
    assert all(row["sources"] for row in recovered_detail["records"])

    # Recovery B: keep original late evidence at CUTOFF + 1us and advance query as_of to CUTOFF + 1us.
    facts.overrides["automatic_reconciliation_rate"] = Dataset(VERSION, (valid_success, invalid_failure))
    _, advanced, advanced_detail = read_overview_and_records(
        client,
        "finance-operator",
        "automatic_reconciliation_rate",
        as_of="2026-12-12T10:20:00.000001Z",
    )
    assert advanced["state"] == "complete"
    assert (advanced["value"], advanced["numerator"], advanced["denominator"]) == ("0.5", "1", "2")
    assert [ref["at"] for ref in advanced_detail["records"][1]["sources"]] == ["2026-12-12T10:20:00.000001Z"]


def test_grouped_metric_mixed_samples_withholds_all_groups_blocks_stale_drill_and_recovers(monkeypatch):
    s03_ok = Sample(
        "upg-s03-1",
        CUTOFF - timedelta(minutes=5),
        Decimal(1),
        Decimal(1),
        (Evidence("MOCK", "source_assignment", "s03-ok", CUTOFF, VERSION),),
        group=GROUP_S03,
    )
    s03_late_fail = Sample(
        "upg-s03-2",
        CUTOFF,
        Decimal(0),
        Decimal(1),
        (Evidence("MOCK", "source_assignment", "s03-late", LATER, VERSION),),
        group=GROUP_S03,
    )
    s04_hist = Sample(
        "upg-s04-1",
        CUTOFF - timedelta(hours=1),
        Decimal(1),
        Decimal(1),
        (Evidence("MOCK", "source_assignment", "s04-hist", datetime.fromisoformat("2026-11-20T00:00:00Z"), VERSION),),
        group=GROUP_S04,
    )
    overrides = {"same_source_upgrade_rate": Dataset(VERSION, (s03_ok, s03_late_fail, s04_hist))}
    _, _, facts, client = make_http_app(monkeypatch, overrides)

    _, metric, detail = read_overview_and_records(client, "sales-supervisor", "same_source_upgrade_rate")
    assert_unavailable_summary_and_drill(metric, detail)

    for stale_group in (GROUP_S03, GROUP_S04):
        stale = client.get(
            PATH + "/metrics/same_source_upgrade_rate/records",
            params={**QUERY, "as_of": AS_OF, "group": stale_group},
            headers=auth("sales-supervisor"),
        )
        assert stale.status_code == 404

    # Both missing group and invalid evidence gaps must surface together without returning partial rows.
    missing_group_sample = replace(s04_hist, id="upg-missing-group", group=None)
    facts.overrides["same_source_upgrade_rate"] = Dataset(VERSION, (s03_ok, s03_late_fail, missing_group_sample))
    _, both_bad, both_bad_detail = read_overview_and_records(client, "sales-supervisor", "same_source_upgrade_rate")
    assert_unavailable_summary_and_drill(both_bad, both_bad_detail, [GAP, GROUP_GAP])

    # Recover by fixing the late evidence at the same snapshot.
    s03_fixed_fail = replace(
        s03_late_fail,
        evidence=(Evidence("MOCK", "source_assignment", "s03-fixed", CUTOFF, VERSION),),
    )
    facts.overrides["same_source_upgrade_rate"] = Dataset(VERSION, (s03_ok, s03_fixed_fail, s04_hist))
    _, recovered, recovered_detail = read_overview_and_records(client, "sales-supervisor", "same_source_upgrade_rate")
    assert recovered["state"] == "segmented"
    assert recovered["value"] is None and recovered["gaps"] == []
    groups = {item["key"]: item for item in recovered["groups"]}
    assert (groups[GROUP_S03]["state"], groups[GROUP_S03]["value"], groups[GROUP_S03]["denominator"]) == ("complete", "0.5", "2")
    assert (groups[GROUP_S04]["state"], groups[GROUP_S04]["value"], groups[GROUP_S04]["denominator"]) == ("complete", "1", "1")
    assert recovered_detail["total"] == 3 and recovered_detail["gaps"] == []

    _, _, s03_detail = read_overview_and_records(client, "sales-supervisor", "same_source_upgrade_rate", group=GROUP_S03)
    _, _, s04_detail = read_overview_and_records(client, "sales-supervisor", "same_source_upgrade_rate", group=GROUP_S04)
    assert s03_detail["total"] == 2
    assert s04_detail["total"] == 1
    assert s04_detail["records"][0]["sources"][0]["at"] == "2026-11-20T00:00:00Z"

    facts.overrides["same_source_upgrade_rate"] = overrides["same_source_upgrade_rate"]
    _, advanced, advanced_detail = read_overview_and_records(
        client, "sales-supervisor", "same_source_upgrade_rate", as_of="2026-12-12T10:20:00.000001Z",
    )
    assert advanced == recovered
    assert advanced_detail["total"] == 3
    assert advanced_detail["records"][-1]["sources"][0]["at"] == "2026-12-12T10:20:00.000001Z"


def test_role_tenant_isolation_and_zero_business_writes_via_http(monkeypatch):
    recon_late = Sample(
        "recon-iso-1",
        CUTOFF,
        Decimal(1),
        Decimal(1),
        (Evidence("MOCK", "settlement_import", "import-iso-late", LATER, VERSION),),
    )
    upgrade_late = Sample(
        "upg-iso-1",
        CUTOFF,
        Decimal(1),
        Decimal(1),
        (Evidence("MOCK", "source_assignment", "upg-iso-late", LATER, VERSION),),
        group=GROUP_S03,
    )
    overrides = {
        "automatic_reconciliation_rate": Dataset(VERSION, (recon_late,)),
        "same_source_upgrade_rate": Dataset(VERSION, (upgrade_late,)),
    }

    class OtherTenantAuth(SyntheticAuthenticator):
        _principals = {
            **SyntheticAuthenticator._principals,
            "Bearer synthetic-other-finance": replace(FINANCE, tenant_id=uuid4()),
        }

    runtime, world, facts, client = make_http_app(monkeypatch, overrides, authenticator=OtherTenantAuth())
    before_audits = runtime.store.audits()
    before_outbox = runtime.store.outbox()
    before_m14 = world.modules["M14"].repository.read(lambda state: deepcopy(state))
    before_m10 = world.modules["M10"].repository.read(lambda state: deepcopy(state))

    query = {**QUERY, "as_of": AS_OF}
    # Summary-only reader sees the gap on same_source_upgrade_rate, but cannot drill.
    marketing_overview = read(client, "/metrics", "marketing", **query)
    marketing_metric = index(marketing_overview)["same_source_upgrade_rate"]
    assert marketing_metric["state"] == "unavailable"
    assert marketing_metric["gaps"] == [GAP]
    assert marketing_metric["can_drill"] is False
    assert client.get(PATH + "/metrics/same_source_upgrade_rate/records", params=query, headers=auth("marketing")).status_code == 403

    # Role without finance permission stays restricted and never sees gap details or drill records.
    delivery_overview = read(client, "/metrics", "delivery-operator", **query)
    delivery_metric = index(delivery_overview)["automatic_reconciliation_rate"]
    assert delivery_metric["state"] == "restricted"
    assert delivery_metric["gaps"] == []
    assert delivery_metric["can_drill"] is False
    assert client.get(PATH + "/metrics/automatic_reconciliation_rate/records", params=query, headers=auth("delivery-operator")).status_code == 403

    # Customer actor and forged X-Tenant-Id header are rejected.
    assert client.get(PATH + "/metrics", params=query, headers=auth("member-a")).status_code == 403
    assert client.get(PATH + "/metrics", params=query, headers={**auth("finance-operator"), "X-Tenant-Id": str(uuid4())}).status_code == 400
    assert client.get(
        PATH + "/metrics", params={**query, "as_of": "2026-12-12T10:20:00"}, headers=auth("finance-operator"),
    ).status_code == 422

    # Foreign tenant finance principal cannot see primary tenant samples or source-evidence gaps.
    foreign_headers = {"Authorization": "Bearer synthetic-other-finance"}
    foreign_overview = client.get(PATH + "/metrics", params=query, headers=foreign_headers)
    assert foreign_overview.status_code == 200
    validate_contract("AnalyticsOverview", foreign_overview.json())
    foreign_metric = index(foreign_overview.json())["automatic_reconciliation_rate"]
    assert foreign_metric["gaps"] == ["目前租戶未啟用合成對帳場景。"]
    assert GAP not in foreign_metric["gaps"]
    foreign_records = client.get(PATH + "/metrics/automatic_reconciliation_rate/records", params=query, headers=foreign_headers)
    assert foreign_records.status_code == 200
    validate_contract("AnalyticsRecordResult", foreign_records.json())
    assert foreign_records.json()["records"] == []
    assert foreign_records.json()["gaps"] == ["目前租戶未啟用合成對帳場景。"]

    _, metric, detail = read_overview_and_records(client, "finance-operator", "automatic_reconciliation_rate")
    assert_unavailable_summary_and_drill(metric, detail)
    facts.overrides.clear()
    _, metric, detail = read_overview_and_records(client, "finance-operator", "automatic_reconciliation_rate")
    assert metric["state"] == "complete" and detail["total"] == 3

    # Read paths (valid, gap-blocked, 403, 400, cross-tenant) must produce zero business/audit/outbox writes.
    assert runtime.store.audits() == before_audits
    assert runtime.store.outbox() == before_outbox
    assert world.modules["M14"].repository.read(lambda state: state) == before_m14
    assert world.modules["M10"].repository.read(lambda state: state) == before_m10

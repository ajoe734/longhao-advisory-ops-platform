"""UX5-KPI-W01: a dataset needs its own version even when all sample evidence is valid."""
from copy import deepcopy
from dataclasses import replace
from uuid import uuid4

import pytest

from longhao_platform.app import SyntheticAuthenticator
from modules.analytics.mock_facts import VERSION
from qa.test_ux_v4_analytics import PATH, QUERY, auth, index, read
from tests.modules.analytics.test_ux5_sample_source_identity import (
    ANALYST, AS_OF, GROUP_S03, GROUPED_METRIC, METRIC, SIBLING_METRIC,
    make_http_app, read_overview_and_records,
)

GAP = "資料集缺少來源版本，待核對。"
SNAPSHOT = {**QUERY, "as_of": AS_OF}
RECORDS = f"{PATH}/metrics/{METRIC}/records"


def assert_hidden(metric, detail):
    assert (metric["state"], metric["value"], detail["total"], len(detail["records"])) == (
        "unavailable", None, 0, 0,
    )
    assert metric["numerator"] is metric["denominator"] is None
    assert metric["observations"] == metric["pending"] == 0
    assert metric["groups"] == []
    assert metric["source_version"] == detail["source_version"] == ""
    assert metric["gaps"] == detail["gaps"] == [GAP]
    assert detail["next_offset"] is None


@pytest.mark.parametrize("version", ["", " \t\u3000"])
def test_http_dataset_version(monkeypatch, version):
    _, _, facts, client = make_http_app(monkeypatch)
    args = client, "analyst-reviewer", METRIC
    baseline = read_overview_and_records(*args)
    assert baseline[1]["state"] == "complete" and baseline[1]["value"] == "32.5"
    assert baseline[2]["total"] == 2
    sibling = index(baseline[0])[SIBLING_METRIC]
    assert sibling["state"] == "complete"

    facts.mutators[METRIC] = lambda data: replace(data, version=version)
    overview, metric, detail = read_overview_and_records(*args)
    assert_hidden(metric, detail)
    assert index(overview)[SIBLING_METRIC] == sibling

    del facts.mutators[METRIC]
    assert read_overview_and_records(*args) == baseline


def test_group_requires_dataset_version_even_for_previous_selection(monkeypatch):
    _, _, facts, client = make_http_app(monkeypatch)
    args = client, "sales-supervisor", GROUPED_METRIC
    baseline = read_overview_and_records(*args, group=GROUP_S03)
    assert baseline[1]["state"] == "segmented" and baseline[2]["records"]
    facts.mutators[GROUPED_METRIC] = lambda data: replace(data, version=" ")
    _, metric, detail = read_overview_and_records(*args)
    assert_hidden(metric, detail)
    stale = client.get(f"{PATH}/metrics/{GROUPED_METRIC}/records",
                       params={**SNAPSHOT, "group": GROUP_S03}, headers=auth("sales-supervisor"))
    assert stale.status_code == 404 and stale.json()["code"] == "ANALYTICS_GROUP_NOT_FOUND"
    del facts.mutators[GROUPED_METRIC]
    assert read_overview_and_records(*args, group=GROUP_S03) == baseline


def test_missing_version_preserves_access_tenant_and_read_only_boundaries(monkeypatch):
    class OtherTenantAuth(SyntheticAuthenticator):
        _principals = {
            **SyntheticAuthenticator._principals,
            "Bearer synthetic-other-analyst": replace(ANALYST, tenant_id=uuid4()),
        }

    runtime, world, _, client = make_http_app(
        monkeypatch, authenticator=OtherTenantAuth(),
        mutators={METRIC: lambda data: replace(data, version=None)},
    )

    def snapshot():
        return (deepcopy(runtime.store.audits()), deepcopy(runtime.store.outbox()),
                {key: world.modules[key].repository.read(deepcopy) for key in ("M05", "M07", "M08", "M10", "M14")})

    before = snapshot()
    _, metric, detail = read_overview_and_records(client, "analyst-reviewer", METRIC)
    assert_hidden(metric, detail)
    restricted = index(read(client, "/metrics", "finance-operator", **SNAPSHOT))[METRIC]
    assert restricted["state"] == "restricted" and restricted["source_version"] is None
    assert restricted["gaps"] == [] and restricted["can_drill"] is False
    assert client.get(RECORDS, params=SNAPSHOT, headers=auth("finance-operator")).status_code == 403
    assert client.get(RECORDS, params=SNAPSHOT).status_code == 401
    spoofed = {**auth("analyst-reviewer"), "X-Tenant-Id": str(uuid4())}
    assert client.get(RECORDS, params=SNAPSHOT, headers=spoofed).status_code == 400

    headers = {"Authorization": "Bearer synthetic-other-analyst"}
    overview = client.get(f"{PATH}/metrics", params=SNAPSHOT, headers=headers)
    records = client.get(RECORDS, params=SNAPSHOT, headers=headers)
    assert overview.status_code == records.status_code == 200
    foreign = index(overview.json())[METRIC]
    assert foreign["state"] == "unavailable" and foreign["value"] is None
    assert foreign["source_version"] == records.json()["source_version"] == VERSION
    assert foreign["gaps"] == records.json()["gaps"] == ["目前租戶未啟用合成對帳場景。"]
    assert records.json()["records"] == []
    assert snapshot() == before

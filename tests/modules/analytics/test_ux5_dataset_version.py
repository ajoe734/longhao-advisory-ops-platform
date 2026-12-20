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

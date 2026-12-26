"""Contract checks using the mounted catalogue routes and synthetic UC-02 actors."""

import time

import pytest

from test_ux5_catalog_subflow_behavior import _snapshot, harness  # noqa: F401 - fixture


@pytest.mark.skipif(not hasattr(time, "tzset"), reason="host timezone override requires tzset")
def test_catalog_page_times_are_utc_on_a_taipei_host(harness, monkeypatch):
    """All three page envelopes use the same UTC instant, independent of host settings."""
    record = harness.approve_through_http(harness.ingest(_snapshot()).json())
    try:
        with monkeypatch.context() as env:
            env.setenv("TZ", "Asia/Taipei")
            time.tzset()
            pages = (harness.list_staff(), harness.history(record["id"]), harness.list_public())
    finally:
        time.tzset()

    for page in pages:
        assert page.status_code == 200, page.text
        assert [item["id"] for item in page.json()["items"]] == [record["id"]]
    assert [page.json()["as_of"] for page in pages] == ["2026-12-20T09:00:00.000000Z"] * 3

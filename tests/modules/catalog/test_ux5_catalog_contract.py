"""Contract checks using the mounted catalogue routes and synthetic UC-02 actors."""

import json
from pathlib import Path
import re
import time
from uuid import uuid4

from jsonschema import Draft202012Validator
import pytest
import yaml

from modules.catalog.http import ROUTES
from modules.catalog.service_impact import ServiceLink
from test_ux5_catalog_subflow_behavior import (
    PRODUCT, SUPERVISOR, TENANT_ID, _resume_payload, _snapshot, harness, synced,
)

ROOT = Path(__file__).resolve().parents[3]


@pytest.mark.skipif(not hasattr(time, "tzset"), reason="host timezone override requires tzset")
def test_catalog_page_times_are_utc_on_a_taipei_host(harness, monkeypatch):
    """All three page envelopes use the same UTC instant, independent of host settings."""
    record = harness.approve_through_http(harness.ingest(_snapshot()).json())
    harness.accept(record)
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


def test_catalog_exchanges_and_events_match_the_registered_contract(synced):
    """Check the actual wire bytes, including {} for sync and the raw JSON resume command."""
    spec = yaml.load((ROOT / "api/openapi.yaml").read_text(), Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader))
    seen = set()

    def validate(part, value):
        schema = part["content"]["application/json"]["schema"]
        Draft202012Validator({**schema, "components": spec["components"]}).validate(value)

    def check(response):
        request = response.request
        path = re.sub(r"(/catalog/portfolios/)[^/]+", r"\1{portfolio_id}", request.url.path.removeprefix("/api/v1"))
        operation = spec["paths"][path][request.method.lower()]
        response.read()
        assert response.is_success, response.text
        if "requestBody" in operation:
            validate(operation["requestBody"], json.loads(request.content))
        validate(operation["responses"][str(response.status_code)], response.json())
        seen.add(operation["operationId"])

    synced.client.event_hooks["response"].append(check)
    first = synced.ingest(_snapshot()).json()
    returned = synced.review(first["id"], first["version"], PRODUCT, "request_changes", note="修正說明").json()
    revised = synced.revise_description(returned, {
        "version": "desc-2", "risk_disclosure_version": "risk-disclosure-v1", "text": "修正後合成說明",
    }).json()
    approved = synced.approve_through_http(revised)
    assert synced.check_sync(approved).json()["sync_check"]["result"] == "unknown"
    assert not synced.list_public().json()["items"]
    synced.sync.result = "accepted"
    synced.check_sync(approved)
    assert synced.list_public().json()["items"][0]["description_version"] == "desc-2"

    active, ended = uuid4(), uuid4()
    synced.links.set_links("model-a", (
        ServiceLink(TENANT_ID, "model-a", "active_service", active, 1),
        ServiceLink(TENANT_ID, "model-a", "contract_terminated", ended, 1),
    ))
    revision = synced.ingest(_snapshot(source_version=2, risk_level="high")).json()
    live = synced.approve_through_http(revision, treat=True)
    assert synced.list_public().json()["items"][0]["listing_version"] == 1
    live = synced.check_sync(live).json()
    assert synced.list_public().json()["items"][0]["listing_version"] == 2
    paused = synced.review(live["id"], live["version"], SUPERVISOR, "pause", extra={
        "pause_scope": {"new_subscriptions": "stop", "existing_services": "manual_review"},
    }).json()
    assert not synced.list_public().json()["items"]
    synced.clock.advance()
    confirmed = synced.confirm_resume_risk(paused).json()
    readiness = synced.resume_readiness(confirmed).json()
    resumed = synced.resume(confirmed, _resume_payload(
        confirmed, synced.clock, service_impact_sha256=readiness["service_impact"]["preview_sha256"],
        resumed_service_refs=[str(active)],
    )).json()
    assert [item["service_ref"] for item in resumed["resume_summary"]["non_resumable_services"]] == [str(ended)]
    assert not synced.list_public().json()["items"]
    assert not any(row.get("customer_visible") for row in synced.list_staff().json()["items"])
    synced.sync.result = "rejected"
    rejected = synced.check_sync(resumed).json()
    assert rejected["external_sync_status"] == "rejected"
    assert not synced.list_public().json()["items"]
    synced.sync.result = "accepted"
    assert synced.check_sync(rejected).json()["customer_visible"]
    assert [row["listing_version"] for row in synced.list_public().json()["items"]] == [2]
    synced.list_staff()
    synced.get_staff(first["id"])
    synced.history(first["id"])
    assert seen == {operation for _, _, operation in ROUTES}

    events = synced.repository.snapshot().outbox.values()
    assert {event.event_type for event in events} >= {
        "portfolio.catalog_description_revised", "portfolio.catalog_reassessment_required",
        "portfolio.catalog_resumed", "portfolio.catalog_sync_recorded",
    }
    for event in events:
        assert event.event_type.startswith("portfolio.catalog_")
        schema = ROOT / f"events/schemas/{event.event_type}.v1.schema.json"
        Draft202012Validator(json.loads(schema.read_text())).validate(event.envelope())


def test_disconnected_catalog_never_exposes_an_approval():
    from test_ux5_catalog_subflow_behavior import CatalogHarness

    offline = CatalogHarness(sync=False)
    with offline.client:
        row = offline.approve_through_http(offline.ingest(_snapshot()).json())
        result = offline.check_sync(row).json()
        assert result["sync_check"] == {"result": "unknown", "reason": "not_connected"}
        assert result["customer_visible"] is False
        assert offline.list_public().json()["items"] == []

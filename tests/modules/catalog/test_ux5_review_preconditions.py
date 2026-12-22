"""Review preconditions through M05's registered routes and signed synthetic intake."""

from dataclasses import replace
from uuid import uuid4

import pytest

from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from modules.catalog import CatalogRepository, PortfolioCatalogService
from modules.catalog.http import CatalogController
from modules.pantheon_intake.domain import ActorContext
from qa.test_ux_v4_catalog import catalog_snapshot, client as client, ingest


PRODUCT = PERSONAS_BY_KEY["product-operator"]
KEY = "catalog-review-product"
BODY = {
    "action": "product_verified",
    "reason_code": "source_checked",
    "evidence_ref": "synthetic://catalog/product",
}


@pytest.fixture(autouse=True)
def repository(monkeypatch):
    # Give M05 registration this local repository so we can read its entire state.
    store = CatalogRepository()
    monkeypatch.setattr("modules.catalog.CatalogRepository", lambda: store)
    return store


@pytest.fixture
def path(client):
    response = ingest(client, catalog_snapshot(str(uuid4()), source_version=1), uuid4().hex)
    assert response.status_code == 202
    assert response.json()["listing_state"] == "pending_product"
    return f"/api/v1/catalog/portfolios/{response.json()['id']}"


def review(client, path, *values, actor=PRODUCT, key=KEY, body=BODY):
    headers = [("Authorization", actor.authorization), ("Idempotency-Key", key)]
    # Send separate field lines even when their values are identical.
    headers.extend(("If-Match", value.encode("utf-8")) for value in values)
    response = client.post(f"{path}/reviews", headers=headers, json=body)
    assert response.request.headers.get_list("If-Match") == list(values)
    return response


def read(client, path):
    response = client.get(path, headers={"Authorization": PRODUCT.authorization})
    assert response.status_code == 200
    record = response.json()
    assert response.headers["ETag"] == f'"{record["version"]}"'
    return record


def assert_rejected(client, path, repository, values, status=422, code="validation_failed",
                    *, denied_action=None, **command):
    original = read(client, path)
    before = repository.snapshot()
    assert before.records[(original["tenant_id"], original["id"])].version == original["version"]
    result = review(client, path, *values, **command)
    after = repository.snapshot()
    assert result.status_code == status, values
    assert result.headers["content-type"] == "application/problem+json"
    assert "ETag" not in result.headers and "Idempotency-Replayed" not in result.headers
    problem = result.json()
    assert problem["code"] == code
    if status in (422, 428):
        assert problem["field_errors"][0]["field"] == "If-Match"
    if status == 412:
        assert problem["current_version"] == original["version"]
    assert read(client, path) == original
    if denied_action:
        denial = after.audit_events[-1]
        assert (denial.action, denial.result, denial.reason_code) == (denied_action, "denied", "forbidden")
        assert (denial.tenant_id, denial.actor_id) == (original["tenant_id"], str(command["actor"].id))
        before = replace(before, audit_events=[*before.audit_events, denial])
    # Whole-store equality includes reviews, receipts, audit entries and outbox payloads.
    assert after == before


@pytest.mark.parametrize("values", [
    pytest.param(('"01"',), id="leading-zero"),
    pytest.param(('"1"', '"1"'), id="repeated-same"),
    pytest.param(('"1"', '"2"'), id="repeated-different"),
    pytest.param(('"2"', '"1"'), id="stale-first"),
    pytest.param(('"1"', ''), id="empty-second"),
])
def test_invalid_if_match(client, path, repository, values):
    assert_rejected(client, path, repository, values)


def test_missing_malformed_and_stale_are_distinct(client, path, repository):
    assert_rejected(client, path, repository, (), 428, "precondition_required")
    for value in (
        "", '""', "1", "*", '"0"', '"-1"', '"+1"', '"1 "', ' "1"', 'W/"1"',
        '"١"', '"１"', '"1٢"', '"1", "2"', '"1","1"',
    ):
        assert_rejected(client, path, repository, (value,))
    assert_rejected(client, path, repository, ('"10"',), 412, "stale_version")


def test_decoded_unicode_digits_and_case_variants_cannot_bypass_controller(client, path, repository):
    # HTTP decodes raw bytes as Latin-1. Also exercise already-decoded controller input.
    record = read(client, path)
    context = ActorContext(record["tenant_id"], str(PRODUCT.id), PRODUCT.roles)
    controller = CatalogController(PortfolioCatalogService(repository))
    before = repository.snapshot()
    for headers in ({"If-Match": '"١"'}, {"If-Match": '"1２"'}, {"If-Match": '"1"', "if-match": '"1"'}):
        result = controller.handle(
            "review_portfolio_catalog", context, body=BODY, path={"portfolio_id": record["id"]},
            headers={"Idempotency-Key": KEY, **headers},
        )
        assert result.status == 422 and result.body["code"] == "validation_failed"
        assert repository.snapshot() == before


def test_valid_review_commits_once_and_only_valid_requests_replay(client, path, repository):
    assert_rejected(client, path, repository, ('"1"', '"1"'))
    before = repository.snapshot()
    first = review(client, path, '"1"')
    assert first.status_code == 200 and first.headers["Idempotency-Replayed"] == "false"
    assert first.headers["ETag"] == '"2"'
    record = read(client, path)
    assert record == first.json()
    assert (record["version"], record["listing_state"]) == (2, "pending_research")
    decision, = record["reviews"]
    assert (decision["action"], decision["actor_id"]) == ("product_verified", str(PRODUCT.id))
    committed = repository.snapshot()
    tenant, record_id = record["tenant_id"], record["id"]
    stored = committed.records[(tenant, record_id)]
    assert stored.version == 2 and [row.to_api() for row in stored.reviews] == [decision]
    receipt_key = (tenant, str(PRODUCT.id), f"review_portfolio_catalog:{record_id}", KEY)
    receipt = committed.idempotency[receipt_key]
    assert committed.idempotency == {**before.idempotency, receipt_key: receipt}
    assert (receipt.status, receipt.etag, receipt.response) == (200, '"2"', record)
    audit = committed.audit_events[-1]
    assert committed.audit_events == [*before.audit_events, audit]
    assert (audit.action, audit.result, audit.aggregate_id) == ("catalog.product_verified", "accepted", record_id)
    event_key, = committed.outbox.keys() - before.outbox.keys()
    event = committed.outbox[event_key]
    assert committed.outbox == {**before.outbox, event_key: event}
    assert (event.event_type, event.aggregate_id) == ("portfolio.catalog_product_verified", record_id)
    assert (event.aggregate_version, event.idempotency_key) == (2, KEY)

    # An existing receipt cannot validate a missing or malformed precondition.
    assert_rejected(client, path, repository, (), 428, "precondition_required")
    for values in (('"01"',), ('"1"', '"1"'), ('"1", "2"',)):
        assert_rejected(client, path, repository, values)
    assert_rejected(client, path, repository, ('"1"',), 409, "idempotency_payload_mismatch",
                    body={**BODY, "reason_code": "different"})
    assert_rejected(client, path, repository, ('"1"',), 412, "stale_version", key="another-key")
    replay = review(client, path, '"1"')
    assert replay.status_code == 200 and replay.headers["Idempotency-Replayed"] == "true"
    assert replay.headers["ETag"] == first.headers["ETag"] and replay.json() == record
    assert read(client, path) == record
    assert repository.snapshot() == committed


def test_review_checks_staff_and_action_permissions(client, path, repository):
    for values in ((), ('"1"',)):
        assert_rejected(client, path, repository, values, 403, "forbidden",
                        actor=PERSONAS_BY_KEY["member-a"], denied_action="catalog.review_portfolio_catalog")
    assert_rejected(client, path, repository, ('"1"',), 403, "forbidden",
                    actor=PERSONAS_BY_KEY["research-supervisor"], denied_action="catalog.product_verified")


def test_receipt_is_scoped_to_current_staff_actor_and_tenant(client, path, repository):
    first = review(client, path, '"1"')
    assert first.status_code == 200
    record = first.json()
    # Same tenant and key, different staff: no receipt, so the old version is stale.
    assert_rejected(client, path, repository, ('"1"',), 412, "stale_version",
                    actor=PERSONAS_BY_KEY["research-supervisor"])

    # The synthetic HTTP identities are fixed to one tenant. Vary the resolved
    # context at the controller boundary while keeping the actor and key fixed.
    controller = CatalogController(PortfolioCatalogService(repository))
    actor = ActorContext(record["tenant_id"], str(PRODUCT.id), PRODUCT.roles)

    def replay(context):
        return controller.handle(
            "review_portfolio_catalog", context, path={"portfolio_id": record["id"]},
            body=BODY, headers={"Idempotency-Key": KEY, "If-Match": '"1"'},
        )

    committed = repository.snapshot()
    other = replay(replace(actor, tenant_id=str(uuid4())))
    assert other.status == 404 and other.body["code"] == "resource_not_found"
    assert repository.snapshot() == committed
    revoked = replay(replace(actor, roles=frozenset()))
    assert revoked.status == 403 and revoked.body["code"] == "forbidden"
    after = repository.snapshot()
    denial = after.audit_events[-1]
    assert (denial.actor_id, denial.action, denial.result) == (
        actor.actor_id, "catalog.review_portfolio_catalog", "denied",
    )
    assert after == replace(committed, audit_events=[*committed.audit_events, denial])
    assert read(client, path) == record

"""M05 review commands submitted from the same catalog version by synthetic staff."""

from uuid import uuid4

from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from qa.test_ux_v4_catalog import catalog_snapshot, client, ingest, review


def test_only_one_decision_applies_to_the_reviewed_version(client):
    received = ingest(client, catalog_snapshot(str(uuid4()), source_version=1), uuid4().hex)
    assert received.status_code == 202
    record_id = received.json()["id"]
    product = review(client, record_id, 1, "product-operator", "product_verified", "product")
    assert product.status_code == 200
    research = review(client, record_id, 2, "research-supervisor", "research_verified", "research")
    assert research.status_code == 200

    reviewer = PERSONAS_BY_KEY["compliance-reviewer"]
    path = f"/api/v1/catalog/portfolios/{record_id}"
    headers = {"Authorization": reviewer.authorization}
    before = client.get(path, headers=headers)
    assert before.status_code == 200
    assert before.headers["ETag"] == '"3"'
    pending = before.json()
    assert pending["version"] == 3
    assert pending["listing_state"] == "pending_compliance"
    actions = {"compliance_approved", "request_changes", "pause"}
    assert set(pending["allowed_actions"]) == actions

    # All commands use the version displayed before the first decision.
    def decide(action, key):
        return review(client, record_id, pending["version"], reviewer.key, action, key)

    approved = decide("compliance_approved", "approve")
    assert approved.status_code == 200
    assert approved.headers["Idempotency-Replayed"] == "false"
    assert approved.headers["ETag"] == '"4"'
    for action in sorted(actions):
        stale = decide(action, "new-" + action)
        assert stale.status_code == 412, action
        assert stale.json()["code"] == "stale_version"
        assert stale.json()["current_version"] == 4

    replay = decide("compliance_approved", "approve")
    assert replay.status_code == 200
    assert replay.headers["Idempotency-Replayed"] == "true"
    assert replay.headers["ETag"] == approved.headers["ETag"]
    assert replay.json() == approved.json()

    current = client.get(path, headers=headers)
    assert current.status_code == 200
    assert current.headers["ETag"] == '"4"'
    listing = current.json()
    assert listing["version"] == 4
    assert listing["listing_state"] == "approved"
    assert set(listing["allowed_actions"]) == {"request_changes", "pause"}
    assert listing["reviews"] == approved.json()["reviews"]
    assert [row["action"] for row in listing["reviews"]] == [
        "product_verified", "research_verified", "compliance_approved",
    ]
    assert listing["reviews"][-1]["actor_id"] == str(reviewer.id)

"""S18.2 through the mounted HTTP routes, command bus and synthetic provider."""
from uuid import UUID, uuid4

from qa.test_ux_v4_compliance import (
    AUDITOR, MARKETING, REVIEWER, SUPERVISOR, asset, checked, decision,
    platform, problem, read, schemas, target, use, write,
)
from tests.modules.compliance.material_fixtures import draft


def approve(client, payload, prior=None):
    if prior is None:
        response = write(client, "/materials", payload)
    else:
        response = write(client, f"/materials/{prior['id']}/versions", payload, version=prior["version"])
    assert response.status_code == 201
    view = response.json()
    path = "/materials/" + view["id"]
    row = view["versions"][-1]
    submitted = write(client, path + "/submissions", target(row), version=view["version"])
    assert submitted.status_code == 200
    approved = decision(client, path + "/decisions", row, submitted.json()["version"], "approve")
    assert approved.status_code == 200
    assert approved.json()["effective_revision"] == row["revision"]
    return approved.json()


def record(client, view, placement, cents):
    row = view["versions"][view["effective_revision"] - 1]
    body = use(client, row, placement_ref=placement, cost_twd_cents=cents)
    response = write(client, f"/materials/{view['id']}/uses", body, MARKETING, version=view["version"])
    assert response.status_code == 201
    result = response.json()
    receipt = result["uses"][-1]
    assert target(receipt) == target(row)
    assert receipt["evidence"]["asset_id"] == body["evidence_asset_id"]
    assert receipt["approval_evidence"] == row["decisions"][-1]["evidence"]
    assert (receipt["placement_ref"], receipt["cost_twd_cents"]) == (placement, cents)
    return result


def withdrawal(client, row):
    return {
        **target(row), "decision": "withdraw", "reason": "合成撤回原因",
        "evidence_asset_id": asset(client, "合成撤回依據", SUPERVISOR)["asset_id"],
    }


def test_withdraw_only_effective_revision_preserve_exposure_and_replay_once(platform, schemas):
    client, runtime = platform
    # Same source across revisions, identical v2 content/digest on another material.
    first = draft(client, "合成前版") | {"channel": "email", "purpose": "advertisement"}
    second = draft(client, "合成有效版") | {"channel": "website", "purpose": "advertisement"}
    old = record(client, approve(client, first), "previous-mail", 9100)
    current = approve(client, second, old)
    other = record(client, approve(client, second, approve(client, first)), "other-material", 9900)
    path = "/materials/" + current["id"]
    other_path = "/materials/" + other["id"]
    row = current["versions"][1]
    assert path != other_path and target(other["uses"][0]) == target(row)
    current = record(client, current, "home-banner", 1234)
    pending = write(client, path + "/versions", draft(client, "合成未送審新版"), version=current["version"])
    assert pending.status_code == 201
    pending = pending.json()
    assert pending["effective_revision"] == 2 and pending["versions"][-1]["state"] == "draft"
    body = withdrawal(client, row)
    record(client, pending, "site-footer", 567)
    problem(write(client, path + "/decisions", body, SUPERVISOR, version=pending["version"]),
            412, "STALE_AGGREGATE_VERSION")
    before = checked(read(client, path, SUPERVISOR), 200, schemas, "ComplianceMaterial")
    assert "withdraw_compliance_material" in before["allowed_actions"]
    assert [item["placement_ref"] for item in before["uses"]] == ["previous-mail", "home-banner", "site-footer"]
    assert [item["channel"] for item in before["uses"]] == ["email", "website", "website"]
    assert before["metrics_by_source"][0]["cost_twd_cents"] == 10901
    assert sum(item["cost_twd_cents"] for item in before["uses"] if target(item) == target(row)) == 1801
    version = before["version"]
    problem(write(client, path + "/decisions", {**body, **target(old["versions"][0])}, SUPERVISOR,
                  version=version), 409, "COMPLIANCE_EFFECTIVE_VERSION_REQUIRED")
    problem(write(client, path + "/decisions", {**body, "revision_sha256": old["versions"][0]["revision_sha256"]},
                  SUPERVISOR, version=version), 409, "COMPLIANCE_REVISION_DIGEST_MISMATCH")

    key = f"uc18:{uuid4()}"
    store = runtime.store
    counts = len(store.audits()), len(store.outbox())
    saved = write(client, path + "/decisions", body, SUPERVISOR, version=version, key=key)
    final = checked(saved, 200, schemas, "ComplianceMaterial")
    assert saved.headers["Idempotency-Replayed"] == "false"
    audits, events = store.audits(), store.outbox()
    assert (len(audits), len(events)) == (counts[0] + 1, counts[1] + 1)
    audit, event = audits[-1], events[-1]
    assert audit.resource_id == event.aggregate_id == UUID(current["id"])
    assert audit.outcome == "success" and audit.redacted_changes == {"withdraw": "changed"}
    assert audit.correlation_id == event.correlation_id
    assert event.idempotency_key == key + ":1" and event.aggregate_version == version + 1
    assert event.payload == {**target(row), "compliance_material_id": current["id"], "action": "withdraw", "use_id": None}

    assert final["effective_revision"] is None and final["version"] == version + 1
    assert "withdraw_compliance_material" not in final["allowed_actions"]
    assert [item["state"] for item in final["versions"]] == ["superseded", "withdrawn", "draft"]
    assert final["versions"][::2] == before["versions"][::2]
    decisions = final["versions"][1]["decisions"]
    assert decisions[:-1] == row["decisions"] and decisions[-1]["decision"] == "withdraw"
    assert decisions[-1]["evidence"]["asset_id"] == body["evidence_asset_id"]
    assert final["uses"] == before["uses"] and final["metrics_by_source"] == before["metrics_by_source"]

    replay = write(client, path + "/decisions", body, SUPERVISOR, version=version, key=key)
    assert replay.status_code == 200 and replay.headers["Idempotency-Replayed"] == "true"
    assert replay.json() == final
    assert store.audits() == audits and store.outbox() == events
    assert "record_compliance_material_use" not in read(client, path, MARKETING).json()["allowed_actions"]
    problem(write(client, path + "/uses", use(client, row), MARKETING, version=final["version"]),
            409, "COMPLIANCE_EFFECTIVE_VERSION_REQUIRED")
    assert read(client, path, SUPERVISOR).json() == final
    assert read(client, other_path, MARKETING).json() == other
    assert store.audits() == audits and store.outbox() == events
    assert len(record(client, other, "still-active", 100)["uses"]) == 2


def test_unused_approval_requires_authorized_supervisor_and_scoped_read(platform):
    client, runtime = platform
    approved = approve(client, draft(client))
    path = "/materials/" + approved["id"]
    body = withdrawal(client, approved["versions"][0])
    version = approved["version"]
    assert approved["uses"] == approved["metrics_by_source"] == []
    assert "withdraw_compliance_material" not in approved["allowed_actions"]
    events = runtime.store.outbox()
    for actor in (REVIEWER, AUDITOR):
        problem(write(client, path + "/decisions", body, actor, version=version), 403, "AUTHORIZATION_DENIED")
    problem(read(client, path, "sales-2"), 403, "AUTHORIZATION_DENIED")
    problem(read(client, path, "other-tenant"), 404, "COMPLIANCE_MATERIAL_NOT_FOUND")
    problem(write(client, path + "/decisions", body, "other-tenant", version=version),
            404, "COMPLIANCE_MATERIAL_NOT_FOUND")
    assert runtime.store.outbox() == events
    assert read(client, path, REVIEWER).json() == approved
    response = write(client, path + "/decisions", body, SUPERVISOR, version=version)
    assert response.status_code == 200
    final = read(client, path, AUDITOR).json()
    assert final["versions"][0]["state"] == "withdrawn" and final["effective_revision"] is None
    assert final["uses"] == final["metrics_by_source"] == []

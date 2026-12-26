"""UC-18 via the mounted FastAPI routes, command bus and synthetic evidence provider."""
from uuid import uuid4

from qa.test_ux_v4_compliance import (
    AUDITOR, MARKETING, REVIEWER, SUPERVISOR, asset, platform, problem, read, target, use, write,
)
from tests.modules.compliance.material_fixtures import draft


def committed_once(platform, resource, suffix, actor, version, body, status, action):
    client, runtime = platform
    key = f"uc18:{uuid4()}"
    path = resource + suffix

    def records():
        return (
            [row.event_id for row in runtime.store.audits()
             if row.resource_type.startswith("compliance_") and row.outcome == "success"],
            [row.event_id for row in runtime.store.outbox() if row.aggregate_type.startswith("compliance_")],
        )

    before = records()
    # The client loses the body after commit. Read the authorized resource
    # independently, then use the original HTTP envelope to prove deduplication.
    assert write(client, path, body, actor, version=version, key=key).status_code == status
    after = records()
    assert all(len(new) == len(old) + 1 for new, old in zip(after, before))
    events = [event for event in runtime.store.outbox() if event.idempotency_key == key + ":1"]
    assert len(events) == 1 and events[0].payload["action"] == action
    result = read(client, resource, actor)
    assert result.status_code == 200 and result.headers["ETag"] == f'"{version + 1}"'
    current = result.json()

    replay = write(client, path, body, actor, version=version, key=key)
    assert replay.status_code == status and replay.headers["Idempotency-Replayed"] == "true"
    assert replay.json() == current
    problem(write(client, path, body, actor, version=version + 1, key=key), 409, "IDEMPOTENCY_PAYLOAD_CONFLICT")
    problem(write(client, path, body, actor, version=version), 412, "STALE_AGGREGATE_VERSION")
    problem(write(client, path, body, AUDITOR, version=version, key=key), 403, "AUTHORIZATION_DENIED")
    assert records() == after
    assert read(client, resource, actor).json() == current
    return current


def test_material_decision_use_and_withdrawal_receipts_survive_later_versions(platform):
    client, runtime = platform
    created = write(client, "/materials", draft(client)).json()
    resource = "/materials/" + created["id"]
    row = created["versions"][0]
    submitted = write(client, resource + "/submissions", target(row), version=1).json()
    assert submitted["versions"][0]["submitted_at"]
    approval = asset(client, "合成核准依據", REVIEWER)
    decision = {**target(row), "decision": "approve", "reason": "合成核准", "evidence_asset_id": approval["asset_id"]}
    approved = committed_once(platform, resource, "/decisions", REVIEWER, 2, decision, 200, "approve")
    assert approved["effective_revision"] == 1

    usage = use(client, row)
    used = committed_once(platform, resource, "/uses", MARKETING, 3, usage, 201, "use")
    assert used["metrics_by_source"][0]["uses"] == 1
    assert used["uses"][0]["evidence"]["asset_id"] == usage["evidence_asset_id"]
    assert used["uses"][0]["approval_evidence"]["sha256"] == approval["sha256"]

    evidence = asset(client, "合成撤回證據", SUPERVISOR)
    withdrawal = {**target(row), "decision": "withdraw", "reason": "合成撤回", "evidence_asset_id": evidence["asset_id"]}
    final = committed_once(platform, resource, "/decisions", SUPERVISOR, 4, withdrawal, 200, "withdraw")
    assert final["effective_revision"] is None
    assert final["uses"] == used["uses"]
    decisions = final["versions"][0]["decisions"]
    assert [(d["decision"], d["evidence"]["asset_id"]) for d in decisions] == [
        ("approve", approval["asset_id"]), ("withdraw", evidence["asset_id"]),
    ]
    # Replaying an earlier approval can return an old success without undoing withdrawal.
    event = next(e for e in runtime.store.outbox() if e.payload.get("action") == "approve")
    key = event.idempotency_key.rsplit(":", 1)[0]
    replay = write(client, resource + "/decisions", decision, REVIEWER, version=2, key=key)
    assert replay.headers["Idempotency-Replayed"] == "true" and replay.json() == approved
    assert read(client, resource, SUPERVISOR).json() == final
    problem(write(client, resource + "/decisions", {**decision, "reason": "改值"}, REVIEWER, version=2, key=key),
            409, "IDEMPOTENCY_PAYLOAD_CONFLICT")
    problem(read(client, resource, "other-tenant"), 404, "COMPLIANCE_MATERIAL_NOT_FOUND")


def test_policy_same_board_version_does_not_identify_document_or_actor(platform):
    client, _ = platform
    selector = {"service_scope": "model_signal_subscription", "document": "contract"}
    proposal = {
        **selector, "change_summary": "合成修訂", "applicability": "合成適用範圍", "system_impact": "合成影響",
        "filing_note": "合成送件狀態", "document_asset_id": asset(client, "合成契約", REVIEWER)["asset_id"],
        "training_asset_id": asset(client, "合成訓練", REVIEWER)["asset_id"],
        "filing_receipt_asset_id": asset(client, "合成回執", REVIEWER)["asset_id"],
    }

    def versions(board):
        return next(line["versions"] for line in board["lines"] if all(line[k] == v for k, v in selector.items()))

    submitted = committed_once(platform, "/policies", "/versions", REVIEWER, 1, proposal, 201, "propose")
    row, = versions(submitted)
    for name in ("document", "training", "filing_receipt"):
        field = name if name == "filing_receipt" else name + "_evidence"
        assert row[field]["asset_id"] == proposal[name + "_asset_id"]
    decision = {**selector, **target(row), "decision": "approve", "reason": "合成審核",
                "evidence_asset_id": asset(client, "合成制度核准證據", SUPERVISOR)["asset_id"]}
    other = write(client, "/policies/versions", {**proposal, "document": "disclosure"}, REVIEWER, version=2)
    assert other.status_code == 201 and other.json()["version"] == 3
    assert versions(other.json()) == [row] and row["decision"] is None
    problem(write(client, "/policies/decisions", decision, SUPERVISOR, version=2), 412, "STALE_AGGREGATE_VERSION")
    approved = committed_once(platform, "/policies", "/decisions", SUPERVISOR, 3, decision, 200, "approve")
    final, = versions(approved)
    assert final["decision"]["evidence"]["asset_id"] == decision["evidence_asset_id"]
    assert final["decision"]["actor_id"] != row["created_by"]
    assert approved["service_gates"] == submitted["service_gates"]
    assert all(item["company_status"] == "TBD" for item in approved["service_gates"]["items"])

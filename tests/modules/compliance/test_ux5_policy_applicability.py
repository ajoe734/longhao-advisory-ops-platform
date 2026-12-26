"""UC-18-C through the mounted HTTP routes and synthetic evidence provider."""
import pytest

from qa.test_ux_v4_compliance import (
    REVIEWER, SUPERVISOR, asset, checked, decision, platform, problem, read, schemas, target, use, write,
)
from tests.modules.compliance.material_fixtures import draft


SCOPE = "model_signal_subscription"
CONTRACT = {"service_scope": SCOPE, "document": "contract"}


def versions(board, document="contract"):
    return next(line["versions"] for line in board["lines"]
                if line["service_scope"] == SCOPE and line["document"] == document)


def propose(client, schemas, board, document="contract", actor=REVIEWER):
    summary = f"合成修訂 {document} v{len(versions(board, document)) + 1}"
    body = {
        "service_scope": SCOPE, "document": document, "change_summary": summary,
        "applicability": "新訂閱", "system_impact": "保留舊約引用", "filing_note": "合成送件",
        "document_asset_id": asset(client, summary, actor)["asset_id"],
        "training_asset_id": asset(client, summary + " 訓練", actor)["asset_id"],
        "filing_receipt_asset_id": asset(client, summary + " 回執", actor)["asset_id"],
        "transition": {"existing_contracts": "合成過渡：舊約沿用原版。", "in_flight_cases": "合成過渡：依送件時版本。"},
    }
    result = checked(write(client, "/policies/versions", body, actor, version=board["version"]),
                     201, schemas, "CompliancePolicyBoard")
    row = versions(result, document)[-1]
    assert row["state"] == "submitted" and row["change_summary"] == summary
    assert row["effective_at"] is None and row["decision"] is None
    return result


def review(client, schemas, board, action, document="contract"):
    row = versions(board, document)[-1]
    response = decision(client, "/policies/decisions", row, board["version"], action, SUPERVISOR,
                        service_scope=SCOPE, document=document)
    result = checked(response, 200, schemas, "CompliancePolicyBoard")
    reviewed = versions(result, document)[-1]
    assert reviewed["decision"]["actor_id"] != row["created_by"]
    assert reviewed["decision"]["decision"] == action
    assert reviewed == {
        **row, "decision": reviewed["decision"], "state": "approved" if action == "approve" else "returned",
        "effective_at": reviewed["decision"]["at"] if action == "approve" else None,
    }
    return result


@pytest.mark.parametrize("return_first", [False, True], ids=["approve-v2", "return-v2-approve-v3"])
def test_applicable_policy_and_material_use_history(platform, schemas, return_first):
    client, _ = platform
    board = checked(read(client, "/policies", REVIEWER), 200, schemas, "CompliancePolicyBoard")
    gates = board["service_gates"]
    assert all(gate["company_status"] == "TBD" and not gate["customer_display_allowed"]
               and not gate["service_activation_allowed"] for gate in gates["items"])
    material = checked(write(client, "/materials", draft(client, scope=SCOPE)), 201, schemas, "ComplianceMaterial")
    path = "/materials/" + material["id"]
    row, = material["versions"]
    checked(write(client, path + "/submissions", target(row), version=1), 200, schemas, "ComplianceMaterial")
    checked(decision(client, path + "/decisions", row, 2, "approve"), 200, schemas, "ComplianceMaterial")
    problem(write(client, path + "/uses", use(client, row), version=3), 409, "COMPLIANCE_POLICY_REVIEW_REQUIRED")

    # Each receipt must capture all four exact document references, including the
    # old contract while a later revision is under review or has been returned.
    references = {}
    for document in ("business_plan_v25", "internal_control", "contract", "disclosure"):
        board = propose(client, schemas, board, document)
        board = review(client, schemas, board, "approve", document)
        approved, = versions(board, document)
        references[document] = target(approved)
    first, = versions(board)
    assert first["revision"] == 1 and first["effective_at"]
    receipts = []

    def record_use():
        visible = checked(read(client, "/policies", SUPERVISOR), 200, schemas, "CompliancePolicyBoard")
        assert visible["lines"] == board["lines"] and visible["service_gates"] == gates
        assert all(not line["versions"] for line in visible["lines"] if line["service_scope"] != SCOPE)
        response = write(client, path + "/uses", use(client, row), version=3 + len(receipts))
        saved = checked(response, 201, schemas, "ComplianceMaterial")
        assert saved["uses"][:-1] == receipts
        latest = saved["uses"][-1]
        assert len(latest["policy_versions"]) == len(references)
        assert {ref["document"]: target(ref) for ref in latest["policy_versions"]} == references
        receipts.append(latest)

    record_use()
    board = propose(client, schemas, board, actor="dual-role")
    prior, second = versions(board)
    assert prior == first and second["revision"] == 2
    problem(decision(client, "/policies/decisions", second, board["version"], "approve", "dual-role", **CONTRACT),
            403, "COMPLIANCE_INDEPENDENT_REVIEW_REQUIRED")
    record_use()

    if return_first:
        board = review(client, schemas, board, "return")
        prior, returned = versions(board)
        assert prior == first and returned["effective_at"] is None
        problem(decision(client, "/policies/decisions", returned, board["version"], "approve", SUPERVISOR, **CONTRACT),
                409, "COMPLIANCE_SUBMITTED_VERSION_REQUIRED")
        record_use()
        board = propose(client, schemas, board)
        assert versions(board)[:2] == [first, returned]
        record_use()

    board = review(client, schemas, board, "approve")
    history = versions(board)
    assert history[0] == {**first, "state": "superseded"}
    if return_first:
        assert history[1] == returned
    current = history[-1]
    assert current["revision"] == (3 if return_first else 2) and current["effective_at"]
    assert current["revision_sha256"] != first["revision_sha256"]
    references["contract"] = target(current)
    record_use()
    assert checked(read(client, path), 200, schemas, "ComplianceMaterial")["uses"] == receipts
    assert read(client, "/service-gates", "entitlement-service").json() == gates

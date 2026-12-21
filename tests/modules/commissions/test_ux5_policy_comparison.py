from uuid import uuid4
from unittest.mock import Mock

import pytest

from conftest import (SALES_A, SALES_B, create_policy, run_request, seed_cohort,
                      seed_conversion, seed_recognition)
from modules.commissions.http import M12Controller


@pytest.fixture
def comparison(m12, operator):
    service = m12["service"]
    a = create_policy(service, operator, "policy-left")
    b = create_policy(service, operator, "policy-right", base_pool_rate="0.2")
    body = dict(run_request(a["id"], []), compare_policy_id=b["id"])
    customer = str(uuid4())
    seed_cohort(m12, customer_id=customer, customer_year=2, current_owner_id=SALES_B)
    for _ in range(2):
        rid = str(uuid4())
        seed_recognition(m12, recognition_id=rid, contract_id=str(uuid4()), customer_id=customer, amount="100")
    seed_conversion(m12, recognition_id=rid, conversion_id=str(uuid4()), salesperson_id=SALES_A)

    def submit(key="comparison-1", actor=operator, **changes):
        return M12Controller(service).handle("preview_commissions", actor, body={**body, **changes},
                                             headers={"Idempotency-Key": key})
    return submit, body, customer


def test_shared_snapshot_and_replay(m12, comparison, monkeypatch):
    submit, body, customer = comparison
    probes = []
    for port, name in [("revenue", "eligible_recognitions"), ("ownership", "cohort"),
                       ("conversions", "assisted_conversion")]:
        probe = Mock(wraps=getattr(m12[port], name))
        monkeypatch.setattr(m12[port], name, probe)
        probes.append(probe)
    before = m12["repository"].snapshot()
    response = submit()
    assert response.status == 201
    result = response.body
    assert result["live_payable"] is False
    assert result["delta"] == {"amount": "20", "currency": "TWD"}
    assert [result[k]["policy_version"] for k in ("a", "b")] == [1, 2]
    for side in (result["a"], result["b"]):
        assert side["live_payable"] is False and side["basis_sha256"] == result["basis_sha256"]
        for row, line in zip(result["snapshot"]["rows"], side["lines"], strict=True):
            assert row["current_owner_id"] == SALES_B
            assert row["customer_year"] == 2 and row["continuous_auto_renew"]
            assert line["salesperson_id"] == row["salesperson_id"]
            assert line["recognition_id"] == row["recognition_id"]
            if not row["conversion_approved"]:
                assert line["sales_award"]["amount"] == "0"
    seed_cohort(m12, customer_id=customer, customer_year=3, continuous_auto_renew=False)
    assert submit().body == result
    assert [probe.call_count for probe in probes] == [1, 1, 2]
    after = m12["repository"].snapshot()
    assert len(after.audit_events) == len(before.audit_events) + 1
    assert len(after.idempotency) == len(before.idempotency) + 1
    assert submit("comparison-2").body["basis_sha256"] != result["basis_sha256"]
    assert submit(recognition_ids=[str(uuid4())]).status == 409


def test_failure_and_recovery(m12, comparison, approver):
    submit, body, _ = comparison
    assert submit(actor=approver).status == 403
    for field in ("policy_id", "compare_policy_id"):
        assert submit(**{field: str(uuid4())}).status == 404
    assert submit(recognition_ids=[str(uuid4())]).status == 409
    m12["revenue"].failure_mode = "timeout"
    assert submit().status == 503
    m12["revenue"].failure_mode = None
    assert submit().status == 201
    state = m12["repository"].snapshot()
    for name in ("runs", "entries", "adjustments", "payout_batches", "payout_lines", "jobs", "outbox"):
        assert not getattr(state, name)


def test_empty_mixed_and_duplicate_basis(m12, comparison, monkeypatch):
    submit, _, _ = comparison
    port = m12["revenue"]
    rows = list(port._recognitions.values())
    from dataclasses import replace
    for invalid in ([], [rows[0]] * 2, [rows[0], replace(rows[1], currency="USD")]):
        monkeypatch.setattr(port, "eligible_recognitions", lambda *args, **kwargs: invalid)
        assert submit().status == 409


def test_pending_rate_and_new_policy(m12, comparison, operator):
    submit, _, _ = comparison
    draft = create_policy(m12["service"], operator, "pending-rate", base_pool_rate=None)
    first = submit(compare_policy_id=draft["id"])
    assert first.status == 201
    assert "policy:base_pool_rate" in first.body["b"]["unapproved_assumptions"]
    second = submit("corrected-version")
    assert second.body["basis_sha256"] == first.body["basis_sha256"]
    assert second.body["b"]["policy_version"] != first.body["b"]["policy_version"]
    assert submit(compare_policy_id=draft["id"]).body == first.body


def http_sample():
    """Produce real HTTP fixtures for the workbench DOM test, entirely in process."""
    from longhao_platform.app import PlatformRuntime
    from longhao_platform.contracts import PlatformConfig
    from longhao_platform.http import create_app
    from longhao_platform.synthetic_world import existing_world
    from fastapi.testclient import TestClient
    from conftest import policy_body
    from pathlib import Path
    import runpy

    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test", synthetic_providers=True))
    diagnostic = Path(__file__).parents[2] / "diagnostics/ux5-bonus-policy-basis.py"
    with TestClient(create_app(runtime)) as client:
        probe = runpy.run_path(str(diagnostic))["Probe"](existing_world(runtime))
        probe.inject("seed")
        identities = client.get("/internal/platform/dev-identities").json()["items"]
        auth = next(item["authorization"] for item in identities if item["key"] == "commission-operator")

        def post(path, body):
            response = client.post("/api/v1/commissions/" + path, json=body,
                                   headers={"Authorization": auth, "Idempotency-Key": str(uuid4())})
            assert response.status_code == 201, response.status_code
            return response.json()

        a, b = [post("policies", policy_body(policy_code="synthetic-comparison", allocation_interpretation=mode))
                for mode in ("marketing_decay_only", "whole_pool_decay")]
        body = dict(run_request(a["id"], []), compare_policy_id=b["id"])
        body["revenue_cutoff_at"] = "2026-01-31T23:59:00.000Z"
        before = probe.repository.snapshot()
        original = post("previews", body)
        probe.inject("reattribute")
        probe.inject("add-revenue")
        revised = post("previews", body)
        assert original["basis_sha256"] != revised["basis_sha256"]
        after = probe.repository.snapshot()
        for name in ("runs", "entries", "adjustments", "payout_batches", "payout_lines", "jobs", "outbox"):
            assert getattr(after, name) == getattr(before, name)
        return dict(request=body, original=original, revised=revised)


if __name__ == "__main__":
    import json
    print(json.dumps(http_sample()))

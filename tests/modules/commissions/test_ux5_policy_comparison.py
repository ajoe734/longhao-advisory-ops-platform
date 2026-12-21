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

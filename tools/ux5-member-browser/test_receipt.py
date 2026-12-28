"""Run the same seed and API preconditions without a listener on developer machines."""
import os
import subprocess

import pytest

from run_member import capture, verify
from qa.test_ux_v4_member_portfolio import scenario  # noqa: F401
from test_ux5_member_subflow_behavior import (  # noqa: F401
    MEMBER, OTHER_MEMBER, decisions_in_memory, portfolio,
)


def test_journey(portfolio):
    p = portfolio
    assert p.world.service("M02", "member_portfolio_consumer") is not None
    source = p.activate()
    record = p.receive(p.event(source))
    report, publication = p.publish(record)
    path = p.workspace_decision(record, report, publication, source)
    view = p.view(MEMBER)
    decision, = view["decisions"]
    assert decision["delivery_state"]
    assert "report_member_portfolio_adoption" in view["allowed_actions"]
    outcome = p.get(MEMBER, path + "/execution-outcome")
    assert outcome["unavailable"] == "access_denied"
    assert outcome["verified_execution"] is outcome["member_return_bps"] is None
    assert p.get(OTHER_MEMBER, p.route.rsplit("/", 1)[0])["items"] == []
    p.get(OTHER_MEMBER, p.route, status=404)
    snapshot = view["portfolio"]["source_snapshot_id"]
    case_id = record.json()["id"]
    assert p.decision(case_id).json()["member_binding"]["source_snapshot_id"] == snapshot
    assert not p.world.failures
    if os.getenv("MEMBER_CAPTURE") == "1":
        binding = dict(head=subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
                       tree=subprocess.check_output(["git", "write-tree"], text=True).strip(),
                       run=os.environ["GITHUB_RUN_ID"], attempt=os.environ["GITHUB_RUN_ATTEMPT"],
                       contract=view["contract_id"], decision=decision["decision_id"], case=case_id,
                       snapshot=snapshot, version=view["version"])
        capture(p.client.app, binding)
        after = p.view(MEMBER)
        assert after["version"] == view["version"] + 1
        assert after["decisions"][0]["adoption_status"] == "adopted"
        assert not p.world.failures


def test_reject_incomplete_receipt(tmp_path):
    (tmp_path / "receipt.json").write_text('{"binding": {}, "writes": ["POST"], "images": {}}')
    with pytest.raises(AssertionError):
        verify(tmp_path, {})

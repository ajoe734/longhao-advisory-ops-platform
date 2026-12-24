"""UX5-AML-DEV-14: UC-17-A-E01 stale clear must never override a newer failed screening.

Synthetic identities, evidence and providers only. Runs against the real HTTP routes
and service entrypoints; repository snapshots are read-only assertions.
"""
from longhao_platform.synthetic_seed import onboard_customer
from qa.test_ux_v4_aml import check_status, scenario  # noqa: F401
from tests.modules.aml_cft.test_ux5_subflow_behavior import (
    clearances,
    report,
    screen,
    state_of,
)


def test_stale_clear_never_overrides_newer_screening_error(scenario):
    s, config = scenario
    entry = onboard_customer(s, config, "member-a", "合成檢核甲", "+886900000101", stop_after="accepted")
    application = entry["application_id"]
    assert check_status(s, "sales", application) == "approved"

    screening_a = screen(s, entry, policy="policy-v1")["id"]
    screening_b = screen(s, entry, policy="policy-v2")["id"]

    status_b, _asset_b = report(s, screening_b, "error", list_version="list-v18")
    assert status_b == "accepted"
    assert s.call("company-acceptor", "GET", f"/applications/{application}/business-clearance").body["decision"] == "pending"
    assert check_status(s, "sales", application) == "pending"
    assert state_of(s).screenings[(s.world.tenant_id, screening_b)].manual_required is True
    assert clearances(s, application)[-1].safe_reason_code == "manual_required"

    status_a, _asset_a = report(s, screening_a, "clear", list_version="list-v17")
    assert status_a == "accepted"

    clearance = s.call("company-acceptor", "GET", f"/applications/{application}/business-clearance").body
    assert clearance["decision"] == "pending"
    assert check_status(s, "sales", application) == "pending"

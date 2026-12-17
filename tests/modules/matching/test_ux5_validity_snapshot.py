"""UC-03-A/C: read the Profile deadline from the committed Run, even after re-evaluation."""
from datetime import datetime, timedelta, timezone

import pytest

from qa.test_ux_v4_matching import (
    authority, matching_snapshot, scenario,
)
from tests.modules.matching.test_ux5_denial_validity import approve_kyc, assess


NOW = datetime(2026, 12, 18, 8, 0, 0, 123456, tzinfo=timezone.utc)
SECOND = timedelta(seconds=1)


@pytest.mark.parametrize("due, state, reason", [
    (NOW + SECOND, "no_match", "suitability_denied"),
    (NOW, "needs_review", "profile_expired_or_incomplete"),
    (NOW - SECOND, "needs_review", "profile_expired_or_incomplete"),
    (None, "needs_review", "profile_expired_or_incomplete"),
], ids=["before", "at-expiry", "after", "missing-deadline"])
def test_denial_run_keeps_projected_deadline(scenario, due, state, reason):
    client, world, summary = scenario
    customer = summary["customers"][1]
    matching = world.service("M03", "matching")
    matching.clock = lambda: NOW
    approve_kyc(client, customer, due)
    assessment = assess(client, customer, NOW + timedelta(days=1), service="leveraged_fx",
                        decision="not_suitable", reason="risk_tolerance_mismatch")
    profile = matching.sources.read(world.tenant_id, customer["customer_id"]).profile
    assert (profile.reference, profile.valid_until) == (assessment, due)

    workspace, _, _ = matching_snapshot(world, customer)
    run, = workspace.runs
    decision = run.decision
    assert run.evaluated_at == NOW
    assert (decision.state, decision.reason) == (state, reason)
    assert (decision.assessment_ref, decision.profile_version) == (assessment, profile.version)
    assert decision.profile_valid_until == due

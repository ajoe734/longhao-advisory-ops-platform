"""UC-03-A: a suitability denial only decides matching while it is current."""
from datetime import datetime, timedelta, timezone

import pytest

from modules.matching.domain import Inputs, Profile
from modules.matching.rules import evaluate


NOW = datetime(2026, 12, 17, 21, 0, 0, tzinfo=timezone.utc)
SECOND = timedelta(seconds=1)


@pytest.mark.parametrize(
    "state, valid_until, expected_state, reason, valid",
    [
        ("not_suitable", NOW - SECOND, "needs_review", "profile_expired_or_incomplete", False),
        ("not_suitable", NOW, "needs_review", "profile_expired_or_incomplete", False),
        ("not_suitable", NOW + SECOND, "no_match", "suitability_denied", True),
        ("not_suitable", None, "needs_review", "profile_expired_or_incomplete", False),
        ("kyc_denied", None, "no_match", "suitability_denied", False),
        ("kyc_denied", NOW + SECOND, "no_match", "suitability_denied", False),
    ],
    ids=["expired", "at-expiry", "current", "missing", "kyc-denied", "kyc-with-deadline"],
)
def test_denial_validity(state, valid_until, expected_state, reason, valid):
    profile = Profile(
        reference="assessment-1", version="1:2:rule-1", state=state, valid_until=valid_until,
        allowed_risks=frozenset(), qualifications=frozenset(), restricted_markets=frozenset(),
        assessed_services=frozenset(),
    )
    decision = evaluate(Inputs(True, profile, (), ()), NOW)

    assert (decision.state, decision.reason, decision.valid_evaluation) == (expected_state, reason, valid)
    assert (decision.assessment_ref, decision.profile_version) == (profile.reference, profile.version)
    assert not decision.candidates and not decision.eligible

"""UC-03-A/C: changes of offset alone must not supersede an evaluated selection."""
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest

from longhao_platform.contracts import EventCatalog, PlatformConfig
from longhao_platform.synthetic_identities import SYNTHETIC_TENANT_ID
from modules.compliance.gate import ServiceCapabilityGate
from modules.kyc_suitability.repository import InMemoryRepository
from modules.matching.domain import Inputs, Profile
from modules.matching.rules import RISK_MAX_AGE, evaluate
from modules.matching.service import MatchingService
from qa.test_ux_v4_matching import authority, catalog


NOW = datetime(2026, 12, 22, 1, 30, 0, 123456, tzinfo=timezone.utc)
TICK = timedelta(microseconds=1)
EAST, WEST = timezone(timedelta(hours=8)), timezone(timedelta(hours=-5))
SUBJECT = str(SYNTHETIC_TENANT_ID), str(UUID(int=501))
STAFF, MEMBER = str(UUID(int=505)), str(UUID(int=506))
TIMES = ("profile_until", "risk_as_of", "valid_from", "valid_until")


@pytest.fixture
def inputs():
    profile = Profile(
        "assessment", "1", "suitable", NOW + timedelta(days=1), frozenset({"low", "moderate"}),
        frozenset(), frozenset(), frozenset({"RESEARCH_ACCESS"}),
    )
    listings, offers = catalog({"configuration": {"package_id": str(UUID(int=503))}}, NOW - timedelta(hours=1))
    return Inputs(True, profile, listings[:2], offers[:2])


def change_times(inputs, field, transform):
    def change(name, value):
        return transform(value) if field in (name, "all") else value

    return replace(
        inputs,
        profile=replace(inputs.profile, valid_until=change("profile_until", inputs.profile.valid_until)),
        listings=tuple(replace(row, risk_as_of=change("risk_as_of", row.risk_as_of)) for row in inputs.listings),
        offers=tuple(replace(row, valid_from=change("valid_from", row.valid_from),
                             valid_until=change("valid_until", row.valid_until)) for row in inputs.offers),
    )


def test_profile_deadline_only(inputs):
    profile = replace(inputs.profile, allowed_risks=frozenset({"low"}))
    original = evaluate(Inputs(True, profile, (), ()), NOW)
    for zone in (EAST, WEST):
        due = profile.valid_until.astimezone(zone)
        decision = evaluate(Inputs(True, replace(profile, valid_until=due), (), ()), NOW)
        assert (decision.source_digest, decision) == (original.source_digest, original)


def test_naive_timestamp_cannot_use_the_host_timezone(inputs):
    with pytest.raises(TypeError):
        evaluate(change_times(inputs, "profile_until", lambda stamp: stamp.replace(tzinfo=None)), NOW)


@pytest.mark.parametrize("zone", [EAST, WEST], ids=["UTC+8", "UTC-5"])
@pytest.mark.parametrize("field", [*TIMES, "all"])
def test_same_instant_same_digest_and_decision(inputs, field, zone):
    original = evaluate(inputs, NOW)
    changed = change_times(inputs, field, lambda stamp: stamp.astimezone(zone))
    for source in (changed, replace(changed, listings=changed.listings[::-1], offers=changed.offers[::-1])):
        decision = evaluate(source, NOW)
        assert decision.source_digest == original.source_digest
        assert decision == original
        assert decision.profile_valid_until.isoformat() == source.profile.valid_until.isoformat()


@dataclass
class Projections:
    current: Inputs

    def read(self, tenant_id, customer_id):
        assert (tenant_id, customer_id) == SUBJECT
        return self.current

    def subscribed_portfolios(self, tenant_id, handoff_id):
        return frozenset()


@pytest.fixture
def matching(inputs, authority):
    return MatchingService(
        InMemoryRepository(), Projections(inputs), service_capabilities=ServiceCapabilityGate(authority),
        catalog=EventCatalog.load(PlatformConfig().event_registry_path), clock=lambda: NOW,
    )


def assess(matching):
    return matching.staff_command(SUBJECT, STAFF, "assess-1", 1, "evaluate", correlation_id=str(uuid4()))


def choose(matching):
    return matching.member_command(SUBJECT, MEMBER, "choose-1", 2, "select", ["model-a"], correlation_id=str(uuid4()))


def test_offset_changes_preserve_reads_refresh_handoff_and_receipts(matching, inputs):
    matching.sources.current = change_times(inputs, "all", lambda stamp: stamp.astimezone(EAST))
    assessment, replayed = assess(matching)
    assert not replayed and assessment["state"] == "eligible"
    selection, replayed = choose(matching)
    assert not replayed and selection["handoff_id"]
    handoff = selection["handoff_id"]
    transfer = matching.subscription_input(*SUBJECT, handoff)
    assert transfer["evaluation_version"] == 1
    staff = matching.get(SUBJECT)
    assert not staff["stale"] and staff["handoff_id"] == handoff
    before = matching.repository.snapshot()
    workspace = before.matching_workspaces[SUBJECT]
    assert (len(workspace.runs), workspace.pending_handoff, workspace.closed_handoffs) == (1, handoff, {})
    assert (len(workspace.receipts), len(workspace.activity), len(before.audit_events), len(before.outbox)) == (2, 2, 2, 2)

    for zone in (timezone.utc, WEST):
        changed = change_times(inputs, "all", lambda stamp: stamp.astimezone(zone))
        matching.sources.current = replace(changed, listings=changed.listings[::-1], offers=changed.offers[::-1])
        assert matching.get(SUBJECT) == staff
        assert matching.get(SUBJECT, member=True) == selection
        assert matching.subscription_input(*SUBJECT, handoff) == transfer
        matching.refresh_tracked(tenant_id=SUBJECT[0])
        assert matching.repository.snapshot() == before
        assert matching.subscription_input(*SUBJECT, handoff) == transfer
        assert assess(matching) == (assessment, True)
        assert choose(matching) == (selection, True)
        assert matching.repository.snapshot() == before


@pytest.mark.parametrize("field", [*TIMES, "profile_version", "listing_version", "offer_version"])
def test_real_change_invalidates_even_if_still_eligible(matching, inputs, field):
    assessment, _ = assess(matching)
    selection, _ = choose(matching)
    handoff = selection["handoff_id"]
    before = matching.repository.snapshot()
    original = before.matching_workspaces[SUBJECT]
    if field == "profile_version":
        changed = replace(inputs, profile=replace(inputs.profile, version="2"))
    elif field == "listing_version":
        changed = replace(inputs, listings=tuple(replace(row, listing_version=2) for row in inputs.listings),
                          offers=tuple(replace(row, listing_version=2) for row in inputs.offers))
    elif field == "offer_version":
        changed = replace(inputs, offers=tuple(replace(row, offer_version="fixed-v2") for row in inputs.offers))
    else:
        changed = change_times(inputs, field, lambda stamp: stamp + TICK)
    matching.sources.current = changed
    assert matching.get(SUBJECT)["stale"]
    assert matching.get(SUBJECT, member=True)["reason"] == "evaluation_stale"
    assert matching.subscription_input(*SUBJECT, handoff) is None
    matching.refresh_tracked(tenant_id=SUBJECT[0])
    after = matching.repository.snapshot()
    updated = after.matching_workspaces[SUBJECT]
    first, second = updated.runs
    assert [first] == original.runs and second.decision.state == "eligible"
    assert second.decision.source_digest != first.decision.source_digest
    assert updated.pending_handoff is None and handoff in updated.closed_handoffs
    assert updated.receipts == original.receipts
    assert (len(after.audit_events), len(after.outbox)) == (len(before.audit_events) + 1, len(before.outbox) + 1)
    assert assess(matching) == (assessment, True)
    assert choose(matching) == (selection, True)
    matching.refresh_tracked(tenant_id=SUBJECT[0])
    assert matching.subscription_input(*SUBJECT, handoff) is None
    assert matching.repository.snapshot() == after


@pytest.mark.parametrize("field", ["profile_until", "valid_until", "risk_as_of"])
def test_time_alone_can_still_expire_a_selection(matching, inputs, field):
    # Risk is current through its last microsecond, profile and offer end times are exclusive.
    boundary = NOW - RISK_MAX_AGE if field == "risk_as_of" else NOW + TICK
    matching.sources.current = change_times(inputs, field, lambda _: boundary.astimezone(WEST))
    assess(matching)
    selection, _ = choose(matching)
    handoff = selection["handoff_id"]
    assert matching.subscription_input(*SUBJECT, handoff)
    matching.clock = lambda: NOW + TICK
    assert matching.get(SUBJECT)["stale"]
    assert matching.subscription_input(*SUBJECT, handoff) is None
    matching.refresh_tracked(tenant_id=SUBJECT[0])
    workspace = matching.repository.snapshot().matching_workspaces[SUBJECT]
    first, second = workspace.runs
    assert second.decision.source_digest == first.decision.source_digest
    assert second.decision.state == "needs_review" and handoff in workspace.closed_handoffs


def test_offer_starts_at_the_exact_instant(inputs):
    source = change_times(inputs, "valid_from", lambda _: NOW.astimezone(EAST))
    before, active = evaluate(source, NOW - TICK), evaluate(source, NOW)
    assert before.source_digest == active.source_digest
    assert before.state == "needs_review" and active.state == "eligible"

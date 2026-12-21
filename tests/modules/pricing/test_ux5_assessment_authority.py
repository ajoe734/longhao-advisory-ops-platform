"""UC-13-B. Only the live authorization and source ports use synthetic fakes."""
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest

from longhao_platform.types import PlatformError
from modules.pricing.assessment_service import (
    AssessmentGrant, AssessmentService, AssessmentSnapshot, SourceRef,
)
from test_ux5_quote_commands import CHECKER, OPS, SALES, TENANT
from test_ux5_value_assessment import EVIDENCE, ORIGINAL, PROPOSAL, compare


CASE = uuid4()
REF = SourceRef(tenant_id=TENANT, case_id=CASE, customer_id=uuid4(),
                source_version="source-6", as_of=EVIDENCE.as_of)
GRANT = AssessmentGrant(principal=SALES, owner_actor_id=SALES.actor_id, identity_scope="scope-a",
                        revision="read-7", ref=REF)
SNAPSHOT = AssessmentSnapshot(ref=REF, original=ORIGINAL, proposal=PROPOSAL,
                              evidence=EVIDENCE, policy_version="draft-v3")


class FakeAuthority:
    """Deliberately return the configured binding even for a different actor or opportunity."""
    def __init__(self):
        self.grant = GRANT
        self.calls = []

    def current(self, actor, case_id):
        self.calls.append((actor, case_id))
        return self.grant


class FakeSource:
    def __init__(self):
        self.snapshot = SNAPSHOT
        self.calls = []
        self.on_load = None

    def load(self, ref):
        self.calls.append(ref)
        if self.on_load:
            self.on_load()
        return self.snapshot


@pytest.fixture
def authority():
    return FakeAuthority()


@pytest.fixture
def source():
    return FakeSource()


@pytest.fixture
def service(authority, source):
    return AssessmentService(authority, source)


def read(service, actor=SALES, case_id=CASE, revision=GRANT.revision):
    return service.read(actor, case_id, expected_revision=revision)


def reject(service, status, **kwargs):
    with pytest.raises(PlatformError) as caught:
        read(service, **kwargs)
    assert caught.value.status == status
    assert not caught.value.detail


@pytest.mark.parametrize("actor", [SALES, CHECKER], ids=["assigned", "authorized-supervisor"])
def test_one_source_read_between_live_grant_checks(service, authority, source, actor):
    authority.grant = replace(GRANT, principal=actor)
    reply = read(service, actor)
    assert reply.grant == authority.grant
    assert reply.result == compare()
    assert reply.result.mode == "internal_simulation"
    assert authority.calls == [(actor, CASE), (actor, CASE)]
    assert source.calls == [REF]


@pytest.mark.parametrize("actor", [
    OPS, replace(SALES, enabled=False), replace(SALES, actor_type="service"),
    replace(SALES, actor_type="customer"), replace(SALES, roles=frozenset({"platform_admin"})),
    replace(SALES, actor_id=None), replace(SALES, tenant_id=None), replace(SALES, subject=""),
    replace(SALES, roles=None),
])
def test_role_or_identity_is_insufficient(service, authority, source, actor):
    reject(service, 403, actor=actor)
    assert authority.calls == source.calls == []


@pytest.mark.parametrize("grant", [
    None, True, replace(GRANT, principal=CHECKER), replace(GRANT, owner_actor_id=uuid4()),
    replace(GRANT, ref=replace(REF, tenant_id=uuid4())), replace(GRANT, ref=replace(REF, case_id=uuid4())),
    replace(GRANT, ref=replace(REF, customer_id=None)),
])
def test_no_source_read_outside_the_authorized_binding(service, authority, source, grant):
    authority.grant = grant
    reject(service, 404)
    assert not source.calls


@pytest.mark.parametrize("grant", [
    replace(GRANT, identity_scope=""), replace(GRANT, revision=" "),
    replace(GRANT, ref=replace(REF, source_version="")),
])
def test_incomplete_authority_has_no_default_version_or_time(service, authority, source, grant):
    authority.grant = grant
    reject(service, 503)
    assert not source.calls


def test_source_reference_requires_an_explicit_time_zone():
    with pytest.raises(ValueError, match="time zone"):
        replace(REF, as_of=REF.as_of.replace(tzinfo=None))


def test_request_revision_is_only_a_precondition(service, authority, source):
    reject(service, 412, revision="read-6")
    assert not source.calls
    authority.grant = None
    reject(service, 404, revision="read-6")
    assert not source.calls


@pytest.mark.parametrize(("after", "status"), [
    (None, 404), (replace(GRANT, owner_actor_id=uuid4()), 404),
    (replace(GRANT, identity_scope="next-session"), 404),
    (replace(GRANT, ref=replace(REF, customer_id=uuid4())), 404),
    (replace(GRANT, revision="read-8"), 412),
    (replace(GRANT, ref=replace(REF, source_version="source-7")), 412),
    (replace(GRANT, ref=replace(REF, as_of=REF.as_of + timedelta(seconds=1))), 412),
])
def test_change_during_load_invalidates_result(service, authority, source, after, status):
    source.on_load = lambda: setattr(authority, "grant", after)
    reject(service, status)
    assert source.calls == [REF]


@pytest.mark.parametrize(("snapshot", "status"), [
    (replace(SNAPSHOT, ref=replace(REF, tenant_id=uuid4())), 404),
    (replace(SNAPSHOT, ref=replace(REF, case_id=uuid4())), 404),
    (replace(SNAPSHOT, ref=replace(REF, customer_id=uuid4())), 404),
    (replace(SNAPSHOT, evidence=replace(EVIDENCE, purpose="other")), 404),
    (replace(SNAPSHOT, evidence=replace(EVIDENCE, purpose="unknown")), 404),
    (replace(SNAPSHOT, ref=replace(REF, source_version="source-5")), 412),
    (replace(SNAPSHOT, ref=replace(REF, as_of=REF.as_of - timedelta(seconds=1))), 412),
    (replace(SNAPSHOT, evidence=replace(EVIDENCE, as_of=REF.as_of - timedelta(seconds=1))), 412),
    (replace(SNAPSHOT, policy_version=""), 503),
    (replace(SNAPSHOT, proposal=replace(PROPOSAL, currency="USD")), 503),
    (replace(SNAPSHOT, proposal=replace(PROPOSAL, end=PROPOSAL.end + timedelta(days=1))), 503),
    ({"allowed": True}, 503),
])
def test_invalid_or_restricted_snapshot_cannot_reuse_prior_success(service, source, snapshot, status):
    assert read(service).result == compare()
    source.snapshot = snapshot
    reject(service, status)
    assert source.calls == [REF, REF]


@pytest.mark.parametrize("kind", ["model", "pool", "self_reported", "unknown"])
def test_forecasts_do_not_establish_customer_returns(service, source, kind):
    source.snapshot = replace(SNAPSHOT, evidence=replace(EVIDENCE, source=kind))
    result = read(service).result
    assert result.customer_evidence_status == "unknown"
    assert result.evidence.source == kind
    assert result.delta == compare().delta


def test_absent_read_also_requires_live_access(service, authority, source):
    source.snapshot = None
    assert read(service).result is None
    source.on_load = lambda: setattr(authority, "grant", None)
    reject(service, 404)
    assert source.calls == [REF, REF]


def test_repeated_wall_time_does_not_hide_a_different_instant(service, authority, source):
    first = datetime(2026, 11, 1, 1, 30, tzinfo=ZoneInfo("America/New_York"))
    second = first.replace(fold=1)
    assert first.astimezone(UTC) != second.astimezone(UTC)
    authority.grant = replace(GRANT, ref=replace(REF, as_of=first))
    source.snapshot = replace(SNAPSHOT, ref=replace(REF, as_of=second), evidence=replace(EVIDENCE, as_of=second))
    reject(service, 412)
    source.snapshot = replace(source.snapshot, ref=authority.grant.ref)
    reject(service, 412)
    source.snapshot = replace(source.snapshot, evidence=replace(EVIDENCE, as_of=first))
    assert read(service).result.evidence.as_of.astimezone(UTC) == first.astimezone(UTC)
    source.on_load = lambda: setattr(authority, "grant", replace(GRANT, ref=replace(REF, as_of=second)))
    reject(service, 412)

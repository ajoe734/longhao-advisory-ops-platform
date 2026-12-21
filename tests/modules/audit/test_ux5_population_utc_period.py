"""UC-20-A/B UTC membership through the M14 reader, with synthetic provider pages."""
from types import SimpleNamespace
from uuid import UUID

import pytest

from longhao_platform.types import PlatformError
from modules.audit.evidence import M14AuditEvidence
from modules.audit.population import digest
from tests.modules.audit.test_ux5_population_lock import LEAD, SCOPE, TENANT, Source, event

PERIOD = {"period_start": "2026-12-01", "period_end": "2026-12-02", "scopes": [SCOPE]}
PLAN = {
    **PERIOD, "tenant_id": TENANT, "scope_sha256": digest(PERIOD),
    "approval": {"at": "2026-12-03T00:00:00Z", "scope_sha256": digest(PERIOD)},
}


class Ledger(Source):
    def __init__(self, original):
        super().__init__()
        self.rows = [
            original,
            event(2, "success", occurred_at="2026-12-01T12:00:00Z"),
            event(3, "failed", occurred_at="2026-12-01T13:00:00Z"),
        ]

    def list_audit_events(self, context, **kwargs):
        response = super().list_audit_events(context, **kwargs)
        for row in response.data["items"]:
            row["created_at"] = row["updated_at"] = "2026-12-02T23:00:00Z"
        return response

    def audit_population_manifest(self, context, *, scope, as_of, correlation_id):
        assert scope == PERIOD
        return {**self.proof, "scope_sha256": digest(PERIOD), "as_of": PLAN["approval"]["at"]}


def reader(source):
    return M14AuditEvidence(SimpleNamespace(service=lambda *args: source))


@pytest.mark.parametrize("outcome", ["success", "failed", "denied"])
@pytest.mark.parametrize("instant, included", [
    ("2026-12-01T00:30:00Z", True),
    ("2026-11-30T16:30:00-08:00", True),
    ("2026-12-02T00:30:00Z", False),
    ("2026-12-01T16:30:00-08:00", False),
    ("2026-12-01T07:59:59.999999+08:00", False),
    ("2026-11-30T16:00:00-08:00", True),
    ("2026-12-01T00:00:00Z", True),
    ("2026-12-02T07:59:59.999999+08:00", True),
    ("2026-12-01T16:00:00-08:00", False),
    ("2026-12-02T00:00:00Z", False),
])
def test_utc_membership(instant, included, outcome):
    original = event(1, outcome, occurred_at=instant)
    source = Ledger(original)
    evidence = reader(source)
    expected = source.rows if included else source.rows[1:]
    manifest = [
        {"id": row["id"], "outcome": row["outcome"], "version": 1, "source_sha256": digest(row)}
        for row in expected
    ]
    source.proof.update(count=len(expected), manifest_sha256=digest(manifest))
    items = evidence.page(LEAD, PLAN, None, 10, "list")["items"]
    assert [row["id"] for row in items] == [row["id"] for row in expected]
    if included:
        assert items[0]["occurred_at"] == instant
        snapshot, population = evidence.capture(LEAD, PLAN, UUID(int=1), "capture")
        assert snapshot == original
        evidence.require_source_access(LEAD, PLAN, snapshot, "access")
    else:
        assert_hidden(evidence, original)
        _, population = evidence.capture(LEAD, PLAN, None, "verify")
    assert population["manifest"] == manifest


def assert_hidden(evidence, original):
    with pytest.raises(PlatformError) as capture:
        evidence.capture(LEAD, PLAN, UUID(original["id"]), "capture")
    with pytest.raises(PlatformError) as access:
        evidence.require_source_access(LEAD, PLAN, original, "access")
    for error in (capture, access):
        assert (error.value.status, error.value.code) == (404, "AUDIT_SOURCE_NOT_IN_APPROVED_SCOPE")


@pytest.mark.parametrize("changes", [
    {"tenant_id": str(UUID(int=99))}, {"aggregate_id": str(UUID(int=99))},
    {"aggregate_type": "refund"}, {"classification": "aml_restricted"}, {"action": "restricted"},
])
def test_in_period_does_not_grant_visibility(changes):
    original = event(1, occurred_at="2026-11-30T16:30:00-08:00", **changes)
    evidence = reader(Ledger(original))
    assert original["id"] not in {row["id"] for row in evidence.page(LEAD, PLAN, None, 10, "list")["items"]}
    assert_hidden(evidence, original)


def test_after_approval_invalidates_page_even_outside_period():
    evidence = reader(Ledger(event(1, occurred_at="2026-12-02T16:00:01-08:00")))
    with pytest.raises(PlatformError) as error:
        evidence.page(LEAD, PLAN, None, 10, "list")
    assert (error.value.status, error.value.code) == (409, "AUDIT_POPULATION_INVALID_PAGE")


@pytest.mark.parametrize("stamp", [
    "2026-12-01T00:00:00", "2026-12-01T00:00:00+08:60", "2026-12-01T00:00:00.1234567+08:00",
])
def test_invalid_source_time_rejected(stamp):
    with pytest.raises(PlatformError) as error:
        reader(Ledger(event(1, occurred_at=stamp))).page(LEAD, PLAN, None, 10, "list")
    assert error.value.code == "AUDIT_POPULATION_INVALID_PAGE"


@pytest.mark.parametrize("change", [{"occurred_at": "2026-12-01T00:30:00Z"}, {"version": 2}])
def test_same_instant_does_not_hide_source_drift(change):
    source = Ledger(event(1, "denied", occurred_at="2026-11-30T16:30:00-08:00"))
    manifest = [
        {"id": row["id"], "outcome": row["outcome"], "version": 1, "source_sha256": digest(row)}
        for row in source.rows
    ]
    source.proof["manifest_sha256"] = digest(manifest)
    evidence = reader(source)
    snapshot, _ = evidence.capture(LEAD, PLAN, UUID(int=1), "capture")
    source.rows[0].update(change)
    with pytest.raises(PlatformError) as error:
        evidence.capture(LEAD, PLAN, None, "recheck")
    assert error.value.code == "AUDIT_POPULATION_UNVERIFIED"
    assert snapshot["occurred_at"] == "2026-11-30T16:30:00-08:00"


@pytest.mark.parametrize("field", ["created_at", "updated_at"])
def test_offset_exception_does_not_extend_to_metadata(field):
    source = Ledger(event(1, occurred_at="2026-12-01T00:30:00Z"))
    page = source.list_audit_events

    def offset_metadata(context, **kwargs):
        response = page(context, **kwargs)
        response.data["items"][0][field] = "2026-11-30T16:30:00-08:00"
        return response

    source.list_audit_events = offset_metadata
    with pytest.raises(PlatformError) as error:
        reader(source).page(LEAD, PLAN, None, 10, "list")
    assert error.value.code == "AUDIT_POPULATION_INVALID_PAGE"

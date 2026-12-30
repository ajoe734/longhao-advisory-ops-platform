"""UC-02-C step 4: what still blocks a paused listing, read through the real catalog commands."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

import pytest

from modules.catalog import CatalogRepository, PortfolioCatalogService
from modules.catalog.service_impact import ServiceLink, ServiceLinkSnapshot
from modules.pantheon_intake.domain import (
    ActorContext, ConflictError, DependencyUnavailableError, ForbiddenError, NotFoundError, StaleVersionError,
)
from qa.test_ux_v4_catalog import catalog_snapshot
from test_ux5_postgres_recovery import (  # noqa: F401 - cluster and pg are fixtures
    STEPS as PG_STEPS, TENANT as PG_TENANT, _ingest, _repository, _review, _rows, _source, cluster, pg,
)


TENANT = str(uuid4())
SCOPE = "catalog:service_impact:read"
STAFF = ActorContext(TENANT, str(uuid4()), frozenset({"research_supervisor"}), scopes=frozenset({SCOPE}))
STEPS = (
    ("product_operator", "product_verified"),
    ("research_supervisor", "research_verified"),
    ("compliance_reviewer", "compliance_approved"),
)


class Clock:
    """Every reading is one second later, so receipts and reviews have a real order."""

    def __init__(self):
        self.now = datetime(2026, 12, 12, tzinfo=timezone.utc)

    def __call__(self):
        self.now += timedelta(seconds=1)
        return self.now


class SyntheticLinks:
    is_fake = True

    def __init__(self, clock):
        self.calls = []
        self.clock = clock
        self.result = lambda request: links(request, clock.now)

    def read(self, request):
        self.calls.append(request)
        return self.result(request)


def links(request, now, **changes):
    rows = tuple(
        ServiceLink(request.context.tenant_id, request.portfolio_ref, kind, UUID(int=n), n)
        for n, kind in ((1, "active_service"), (2, "pending_signature"))
    )
    return replace(ServiceLinkSnapshot(
        request=request, source_version=9, observed_at=now - timedelta(minutes=1),
        valid_until=now + timedelta(minutes=1), complete=True, links=rows,
    ), **changes)


@pytest.fixture
def catalog():
    clock = Clock()
    port = SyntheticLinks(clock)
    return PortfolioCatalogService(CatalogRepository(), clock=clock, service_links=port), port


def ingest(service, version, *, risk="moderate", model="model-a", tenant=TENANT, verified=True):
    adapter = ActorContext(tenant, str(uuid4()), frozenset({"pantheon_adapter"}), principal_type="integration")
    payload = catalog_snapshot(str(uuid4()), source_version=version, verified=verified)
    payload["portfolio"]["external_id"] = model
    payload["risk_snapshot"]["risk_level"] = risk
    return service.ingest_snapshot(adapter, payload, idempotency_key=str(uuid4())).data


def review(service, record, role, action):
    return service.review(
        ActorContext(record["tenant_id"], str(uuid5(NAMESPACE_URL, role)), frozenset({role})), record["id"],
        {"action": action, "reason_code": f"synthetic_{action}", "evidence_ref": f"synthetic://{action}"},
        expected_version=record["version"], idempotency_key=str(uuid4()),
    ).data


def approve(service, record):
    for role, action in STEPS:
        record = review(service, record, role, action)
    return record


def paused(service, version=1, **source):
    return review(service, approve(service, ingest(service, version, **source)), "compliance_supervisor", "pause")


def legacy_paused_draft(service, port, draft, role):
    """A #737 store can already contain a second, non-controlling pause.

    First verify that a new write is refused. For the old read path, generate
    the same draft history with the real pre-listing workflow in isolation,
    then restore that row alongside the approval in the synthetic read model.
    """
    before = service.repository.snapshot()
    with pytest.raises(ConflictError) as refusal:
        review(service, draft, role, "pause")
    assert refusal.value.code == "catalog_not_controlling_revision"
    assert service.repository.snapshot() == before

    key = TENANT, draft["id"]
    isolated = PortfolioCatalogService(CatalogRepository(), clock=port.clock)

    def seed(state):
        state.records[key] = before.records[key]
        state.lineage[TENANT, draft["portfolio_ref"]] = [draft["id"]]

    isolated.repository.atomic(seed)
    review(isolated, draft, role, "pause")
    historical = isolated.repository.snapshot().records[key]
    service.repository.atomic(lambda state: state.records.update({key: historical}))
    return service.get_staff(STAFF, draft["id"]).data


def readiness(service, record, actor=STAFF, **changes):
    return service.check_resume_readiness(actor, record["id"], **{
        "expected_version": record["version"], "expected_portfolio_ref": record["portfolio_ref"],
        "expected_source_snapshot_sha256": record["source_snapshot_sha256"], **changes,
    }).data


def by_name(data):
    rows = {row["condition"]: row for row in data["conditions"]}
    assert len(rows) == len(data["conditions"]) == 10
    assert {row["status"] for row in rows.values()} <= {"satisfied", "unmet", "unknown"}
    # No answer may read as ready, whatever the other conditions say.
    assert data["restriction_retained"] is True
    assert data["open_conditions"] == [name for name, row in rows.items() if row["status"] != "satisfied"]
    return rows


def verdicts(data):
    return {name: (row["status"], row["reason"]) for name, row in by_name(data).items()}


def test_paused_listing_reports_what_is_still_missing(catalog):
    service, _ = catalog
    record = paused(service)
    # The existing reads say the listing is paused and offer nothing further.
    detail = service.get_staff(STAFF, record["id"]).data
    assert detail["listing_state"] == "paused" and detail["allowed_actions"] == []
    data = readiness(service, record)
    assert verdicts(data) == {
        "pause_release": ("unknown", "release_not_recorded"),
        "current_approval": ("satisfied", None),
        "source_recovery": ("unknown", "no_source_after_pause"),
        "risk_level": ("unknown", "no_source_after_pause"),
        "product_review": ("unmet", "review_predates_pause"),
        "research_review": ("unmet", "review_predates_pause"),
        "compliance_review": ("unmet", "review_predates_pause"),
        "service_links": ("satisfied", None),
        "data_freshness": ("unknown", "pending_approval"),
        "display_rights": ("unknown", "pending_approval"),
    }
    rows = by_name(data)
    pause = record["reviews"][-1]
    assert rows["pause_release"]["review"] == pause and pause["action"] == "pause"
    assert rows["pause_release"]["details"] == {
        "paused_at": pause["decided_at"], "pause_reason_code": "synthetic_pause",
    }
    assert rows["current_approval"]["review"] == record["reviews"][2]
    assert data["action_source"] is None and data["paused_source"]["version"] == record["version"] == 5
    assert data["paused_source"]["source_snapshot_sha256"] == record["source_snapshot_sha256"]


def test_recovered_source_with_reviews_leaves_only_unapproved_policy_and_compliance(catalog):
    service, port = catalog
    record = paused(service)
    second = ingest(service, 2)
    second = review(service, second, *STEPS[0])
    second = review(service, second, *STEPS[1])
    data = readiness(service, record)
    rows = by_name(data)
    assert data["open_conditions"] == [
        "pause_release", "current_approval", "compliance_review", "data_freshness", "display_rights",
    ]
    assert data["pending_roles"] == ["compliance_reviewer"]
    assert data["action_source"]["record_id"] == second["id"]
    for name, position in (("product_review", 0), ("research_review", 1), ("risk_level", 1)):
        assert rows[name]["review"] == second["reviews"][position]
        assert rows[name]["source"]["source_snapshot_sha256"] == second["source_snapshot_sha256"]
    assert rows["risk_level"]["details"] == {
        "approved_snapshot_version": 1, "approved_risk_level": "moderate", "current_risk_level": "moderate",
    }
    # The provider was asked about the paused listing and its counts are passed through unchanged.
    request, = port.calls
    assert (request.record_id, request.version, request.published_listing_version) == (record["id"], 5, None)
    assert data["service_impact"]["active_services"]["count"] == 1
    assert rows["service_links"]["details"]["association_snapshot"]["source_version"] == 9

    # Approval of the new revision ends this pause; the old question no longer applies.
    review(service, second, *STEPS[2])
    with pytest.raises(StaleVersionError):
        readiness(service, record)


def test_recovered_source_does_not_clear_a_changed_risk(catalog):
    service, _ = catalog
    record = paused(service)
    second = ingest(service, 2, risk="high")
    data = readiness(service, record)
    rows = by_name(data)
    assert verdicts(data)["source_recovery"] == ("satisfied", None)
    assert verdicts(data)["risk_level"] == ("unmet", "risk_level_changed")
    assert rows["risk_level"]["details"]["approved_risk_level"] == "moderate"
    assert rows["risk_level"]["details"]["current_risk_level"] == "high"
    assert rows["risk_level"]["pending_role"] == rows["research_review"]["pending_role"] == "research_supervisor"
    assert data["pending_roles"] == ["compliance_reviewer", "research_supervisor", "product_operator"]

    # Research confirms the level; the restriction moves to compliance instead of ending.
    second = review(service, review(service, second, *STEPS[0]), *STEPS[1])
    data = readiness(service, record)
    row = by_name(data)["risk_level"]
    assert (row["status"], row["reason"], row["pending_role"]) == ("unmet", "risk_level_changed", "compliance_reviewer")
    assert row["review"] == second["reviews"][-1]


def test_same_risk_still_needs_research_after_the_pause(catalog):
    service, _ = catalog
    record = paused(service)
    review(service, ingest(service, 2), *STEPS[0])
    data = readiness(service, record)
    assert verdicts(data)["risk_level"] == ("satisfied", None)
    assert verdicts(data)["research_review"] == ("unmet", "no_review_after_pause")
    assert "research_supervisor" in data["pending_roles"]


def test_revision_received_and_reviewed_before_the_pause_is_not_recovery(catalog):
    service, _ = catalog
    live = approve(service, ingest(service, 1))
    second = review(service, ingest(service, 2), *STEPS[0])
    record = review(service, live, "compliance_supervisor", "pause")
    data = readiness(service, record)
    result = verdicts(data)
    assert result["current_approval"] == ("unmet", "newer_source_revision")
    assert result["source_recovery"] == result["risk_level"] == ("unknown", "no_source_after_pause")
    assert result["product_review"] == ("unmet", "review_predates_pause")
    assert data["action_source"]["record_id"] == second["id"]
    review(service, second, *STEPS[1])
    assert verdicts(readiness(service, record))["research_review"] == ("satisfied", None)


@pytest.mark.parametrize(("role", "action", "state"), [
    ("compliance_reviewer", "request_changes", "changes_requested"),
    ("compliance_supervisor", "pause", "paused"),
])
def test_reviews_of_a_returned_or_stopped_revision_do_not_count(catalog, role, action, state):
    service, port = catalog
    record = paused(service)
    second = review(service, review(service, ingest(service, 2), *STEPS[0]), *STEPS[1])
    second = (legacy_paused_draft(service, port, second, role) if action == "pause"
              else review(service, second, role, action))
    result = verdicts(readiness(service, record))
    for name in ("product_review", "research_review", "compliance_review"):
        assert result[name] == ("unmet", f"revision_{state}")
    if state == "paused":
        # The approved listing holds the model; its unapproved successor does not.
        with pytest.raises(StaleVersionError):
            readiness(service, second)


def test_quarantined_receipt_after_pause_blocks_the_old_approval(catalog):
    service, _ = catalog
    record = paused(service)
    review(service, review(service, ingest(service, 2), *STEPS[0]), *STEPS[1])
    bad = ingest(service, 3, risk="low", verified=False)
    data = readiness(service, record)
    result, rows = verdicts(data), by_name(data)
    for name in ("current_approval", "source_recovery", "product_review", "research_review", "compliance_review"):
        assert result[name] == ("unmet", "latest_source_quarantined")
    # Unproven source data neither confirms nor changes the risk level.
    assert result["risk_level"] == ("unknown", "latest_source_quarantined")
    assert rows["risk_level"]["details"]["current_risk_level"] is None
    assert data["action_source"]["record_id"] == bad["id"] and data["action_source"]["snapshot_version"] == 3
    assert rows["source_recovery"]["source"]["integrity_codes"] == ["performance_not_verified"]

    corrected = ingest(service, 4)
    data = readiness(service, record)
    assert verdicts(data)["source_recovery"] == ("satisfied", None)
    assert data["action_source"]["record_id"] == corrected["id"]


def test_quarantine_that_preceded_the_pause_is_still_open(catalog):
    service, _ = catalog
    live = approve(service, ingest(service, 1))
    bad = ingest(service, 2, verified=False)
    record = review(service, live, "compliance_supervisor", "pause")
    data = readiness(service, record)
    assert verdicts(data)["source_recovery"] == ("unmet", "latest_source_quarantined")
    assert data["action_source"]["record_id"] == bad["id"]


def test_late_older_receipt_never_replaces_the_newer_revision(catalog):
    service, _ = catalog
    record = paused(service, 5)
    late = ingest(service, 4)
    assert late["integrity_codes"] == ["source_version_stale"]
    data = readiness(service, record)
    assert verdicts(data)["current_approval"] == ("unmet", "latest_source_quarantined")
    assert data["action_source"]["snapshot_version"] == 4

    newer = ingest(service, 7)
    ingest(service, 6)
    data = readiness(service, record)
    # Receipt order reports the fenced arrival; source order names the revision to work on.
    assert verdicts(data)["source_recovery"] == ("unmet", "latest_source_quarantined")
    assert by_name(data)["source_recovery"]["source"]["snapshot_version"] == 6
    assert verdicts(data)["current_approval"] == ("unmet", "newer_source_revision")
    assert data["action_source"]["record_id"] == newer["id"]


def test_fenced_receipt_known_before_the_pause_is_not_a_new_problem(catalog):
    service, _ = catalog
    first = ingest(service, 5)
    ingest(service, 4)
    record = review(service, approve(service, first), "compliance_supervisor", "pause")
    data = readiness(service, record)
    assert verdicts(data)["current_approval"] == ("satisfied", None)
    assert verdicts(data)["source_recovery"] == ("unknown", "no_source_after_pause")
    assert data["action_source"] is None


def assert_quarantine_decides(data, bad):
    """The newest source is unproven, so nothing older may stand in for it."""
    result, rows = verdicts(data), by_name(data)
    for name in ("current_approval", "source_recovery", "product_review", "research_review", "compliance_review"):
        assert result[name] == ("unmet", "latest_source_quarantined")
    assert result["risk_level"] == ("unknown", "latest_source_quarantined")
    assert rows["source_recovery"]["source"]["record_id"] == data["action_source"]["record_id"] == bad["id"]
    assert data["action_source"]["integrity_codes"] == ["performance_not_verified"]


def test_late_receipt_does_not_hide_a_newer_quarantine_known_before_the_pause(catalog):
    service, _ = catalog
    live = approve(service, ingest(service, 5))
    bad = ingest(service, 7, verified=False)
    assert ingest(service, 4)["integrity_codes"] == ["source_version_stale"]
    record = review(service, live, "compliance_supervisor", "pause")
    assert_quarantine_decides(readiness(service, record), bad)


def test_late_receipt_after_the_pause_does_not_hide_a_newer_quarantine(catalog):
    service, _ = catalog
    record = paused(service, 5)
    bad = ingest(service, 7, verified=False)
    ingest(service, 4)
    assert_quarantine_decides(readiness(service, record), bad)
    # Nor does a later quarantined receipt that is newer than the approval but older than v7.
    ingest(service, 6, verified=False)
    assert_quarantine_decides(readiness(service, record), bad)
    # Of several newer ones the newest decides, not the first received.
    newest = ingest(service, 9, verified=False)
    ingest(service, 3)
    assert_quarantine_decides(readiness(service, record), newest)


def test_usable_but_older_receipt_does_not_replace_a_newer_quarantine(catalog):
    service, _ = catalog
    record = paused(service, 5)
    bad = ingest(service, 7, verified=False)
    older = ingest(service, 6)
    assert older["integrity_codes"] == []
    assert_quarantine_decides(readiness(service, record), bad)
    review(service, review(service, older, *STEPS[0]), *STEPS[1])
    assert_quarantine_decides(readiness(service, record), bad)


def test_newer_usable_revision_ends_the_quarantine(catalog):
    service, _ = catalog
    record = paused(service, 5)
    bad = ingest(service, 7, verified=False)
    ingest(service, 6)
    assert_quarantine_decides(readiness(service, record), bad)
    corrected = ingest(service, 8)
    data = readiness(service, record)
    result = verdicts(data)
    assert result["source_recovery"] == result["risk_level"] == ("satisfied", None)
    assert result["current_approval"] == ("unmet", "newer_source_revision")
    assert result["product_review"] == ("unmet", "no_review_after_pause")
    assert data["action_source"]["record_id"] == corrected["id"]


@pytest.mark.parametrize(("change", "reason"), [
    (None, "unavailable"),
    ({"complete": False}, "incomplete"),
    ({"valid_until": datetime(2026, 12, 12, tzinfo=timezone.utc)}, "expired"),
    ({"links": None}, "unverified"),
    (TimeoutError("internal details"), "unavailable"),
    (DependencyUnavailableError("internal details"), "unavailable"),
])
def test_unproven_service_links_are_unknown(catalog, change, reason):
    service, port = catalog
    record = paused(service)
    review(service, review(service, ingest(service, 2), *STEPS[0]), *STEPS[1])

    def read(request):
        if isinstance(change, Exception):
            raise change
        return None if change is None else links(request, port.clock.now, **change)

    port.result = read
    data = readiness(service, record)
    assert verdicts(data)["service_links"] == ("unknown", reason)
    assert "service_links" in data["open_conditions"]
    assert data["service_impact"]["active_services"] is None and "internal details" not in str(data)


def test_missing_port_is_unknown_and_a_proven_empty_set_is_not(catalog):
    service, port = catalog
    record = paused(service)
    port.result = lambda request: links(request, port.clock.now, links=())
    data = readiness(service, record)
    assert verdicts(data)["service_links"] == ("satisfied", None)
    assert data["service_impact"]["active_services"]["count"] == 0
    unwired = PortfolioCatalogService(service.repository, clock=port.clock)
    assert verdicts(readiness(unwired, record))["service_links"] == ("unknown", "unavailable")


def test_policy_without_approval_is_never_filled_in(catalog):
    service, port = catalog
    record = paused(service)
    port.clock.now += timedelta(days=3650)
    second = ingest(service, 2)
    rows = by_name(readiness(service, record))
    for name in ("data_freshness", "display_rights"):
        assert (rows[name]["status"], rows[name]["reason"]) == ("unknown", "pending_approval")
        assert rows[name]["pending_role"] is None and rows[name]["source"]["record_id"] == second["id"]
    # Dates only: no limit, age or verdict is derived from them.
    assert rows["data_freshness"]["details"] == {
        "source_occurred_at": "2026-12-11T09:00:00.000000Z", "risk_as_of": second["risk_as_of"],
        "performance_as_of": second["performance_as_of"],
    }
    assert rows["display_rights"]["details"] == {}


def test_model_paused_before_any_approval(catalog):
    service, _ = catalog
    record = review(service, ingest(service, 1), "product_operator", "pause")
    ingest(service, 2, risk="high")
    data = readiness(service, record)
    assert verdicts(data)["current_approval"] == ("unmet", "never_approved")
    assert verdicts(data)["risk_level"] == ("unknown", "no_approved_baseline")


def test_reading_changes_nothing_and_models_are_independent(catalog):
    service, _ = catalog
    first = paused(service)
    other = paused(service, model="model-b")
    ingest(service, 2)
    before = service.repository.snapshot()
    expected = readiness(service, first)
    assert service.repository.snapshot() == before
    assert expected["portfolio_ref"] == "model-a"

    # Model B gains a riskier source and a quarantined one; model A's answer stays the same.
    ingest(service, 2, model="model-b", risk="very_high")
    ingest(service, 3, model="model-b", verified=False)
    assert verdicts(readiness(service, other))["source_recovery"] == ("unmet", "latest_source_quarantined")
    again = readiness(service, first)
    assert again["conditions"][:7] == expected["conditions"][:7]
    assert again["action_source"] == expected["action_source"] and again["open_conditions"] == expected["open_conditions"]


@pytest.mark.parametrize("actor", [
    replace(STAFF, roles=frozenset({"admin"})),
    replace(STAFF, scopes=frozenset()),
    replace(STAFF, scopes=SCOPE + ":other"),
    replace(STAFF, principal_type="customer", roles=frozenset({"member"})),
    replace(STAFF, principal_type="integration", roles=frozenset({"pantheon_adapter"})),
])
def test_unauthorized_callers_are_refused_and_audited(catalog, actor):
    service, port = catalog
    record = paused(service)
    before = service.repository.snapshot()
    with pytest.raises(ForbiddenError):
        readiness(service, record, actor)
    after = service.repository.snapshot()
    denied = after.audit_events.pop()
    assert after == before and not port.calls
    assert (denied.action, denied.actor_id, denied.aggregate_id, denied.result) == (
        "catalog.check_resume_readiness", actor.actor_id, None, "denied",
    )


def test_provider_denial_is_a_refusal_not_an_unknown(catalog):
    service, port = catalog
    record = paused(service)

    def revoked(request):
        raise ForbiddenError("provider-private denial")

    port.result = revoked
    with pytest.raises(ForbiddenError) as error:
        readiness(service, record)
    assert "provider-private" not in str(error.value)
    assert service.repository.snapshot().audit_events[-1].action == "catalog.check_resume_readiness"


def test_other_tenant_cannot_find_the_record_or_supply_its_links(catalog):
    service, port = catalog
    record = paused(service)
    other = replace(STAFF, tenant_id=str(uuid4()))
    twin = paused(service, tenant=other.tenant_id)
    assert twin["portfolio_ref"] == record["portfolio_ref"]
    with pytest.raises(NotFoundError):
        readiness(service, record, other)
    assert not port.calls
    port.result = lambda request: links(replace(request, context=other), port.clock.now)
    assert verdicts(readiness(service, record))["service_links"] == ("unknown", "unverified")


@pytest.mark.parametrize("change", [
    {"expected_version": 4}, {"expected_version": 6}, {"expected_version": "5"}, {"expected_version": True},
    {"expected_portfolio_ref": "model-b"}, {"expected_source_snapshot_sha256": "0" * 64},
])
def test_outdated_or_wrong_binding_is_refused(catalog, change):
    service, port = catalog
    record = paused(service)
    with pytest.raises(StaleVersionError) as error:
        readiness(service, record, **change)
    assert error.value.current_version == 5 and not port.calls


def test_only_the_pause_that_holds_the_listing_can_be_checked(catalog):
    service, port = catalog
    live = approve(service, ingest(service, 1))
    pending = legacy_paused_draft(service, port, ingest(service, 2), "product_operator")
    for record, error in ((live, ConflictError), (pending, StaleVersionError)):
        with pytest.raises(error):
            readiness(service, record)
    bad = ingest(service, 3, verified=False)
    with pytest.raises(ConflictError) as refused:
        readiness(service, bad)
    assert refused.value.code == "catalog_listing_not_paused"


@pytest.mark.parametrize("race", ["new_source", "quarantined_source", "review"])
def test_change_during_the_link_lookup_is_refused(catalog, race):
    service, port = catalog
    record = paused(service)
    second = ingest(service, 2)
    after_command = None

    def interleaved(request):
        nonlocal after_command
        if race == "review":
            review(service, second, *STEPS[0])
        else:
            ingest(service, 3, verified=race == "new_source")
        after_command = service.repository.snapshot()
        return links(request, port.clock.now)

    port.result = interleaved
    with pytest.raises(StaleVersionError):
        readiness(service, record)
    assert after_command is not None and service.repository.snapshot() == after_command


def test_postgresql_store_gives_the_same_answer_without_writing(pg):
    """Receipt order, review times and both reads come from the committed rows."""
    service = PortfolioCatalogService(_repository(pg.dsn))
    record = _ingest(service, _source(5)).data
    for version, step in enumerate(PG_STEPS, 1):
        record = _review(service, record["id"], version, step).data
    second = _source(6)
    second["risk_snapshot"]["risk_level"] = "high"
    second = _ingest(service, second, "ingest-0002").data
    late = _ingest(service, _source(4), "ingest-0003").data
    before = _rows(pg)

    reader = PortfolioCatalogService(_repository(pg.dsn))
    data = readiness(reader, record, replace(STAFF, tenant_id=PG_TENANT))
    result = verdicts(data)
    assert result["risk_level"] == ("unmet", "risk_level_changed")
    assert result["source_recovery"] == ("unmet", "latest_source_quarantined")
    assert by_name(data)["source_recovery"]["source"]["record_id"] == late["id"]
    assert result["service_links"] == ("unknown", "unavailable")
    assert data["action_source"]["record_id"] == second["id"]
    assert by_name(data)["pause_release"]["review"] == record["reviews"][-1]
    assert _rows(pg) == before


def test_postgresql_store_keeps_a_newer_quarantine_behind_a_late_receipt(pg):
    service = PortfolioCatalogService(_repository(pg.dsn))
    record = _ingest(service, _source(5)).data
    for version, step in enumerate(PG_STEPS, 1):
        record = _review(service, record["id"], version, step).data
    unverified = _source(7)
    unverified["performance_snapshot"]["verified"] = False
    bad = _ingest(service, unverified, "ingest-0002").data
    _ingest(service, _source(6), "ingest-0003")
    before = _rows(pg)

    reader = PortfolioCatalogService(_repository(pg.dsn))
    assert_quarantine_decides(readiness(reader, record, replace(STAFF, tenant_id=PG_TENANT)), bad)
    assert _rows(pg) == before

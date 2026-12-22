"""S02.2 uses the real catalog command and read paths with synthetic service links."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

import pytest

from modules.catalog import CatalogRepository, PortfolioCatalogService
from modules.catalog.service_impact import ServiceLink, ServiceLinkSnapshot
from modules.pantheon_intake.domain import (
    ActorContext, ConflictError, DependencyUnavailableError, ForbiddenError, NotFoundError,
    StaleVersionError, ValidationError,
)
from qa.test_ux_v4_catalog import catalog_snapshot


NOW = datetime(2026, 12, 12, tzinfo=timezone.utc)
STAFF = ActorContext(
    str(uuid4()), str(uuid4()), frozenset({"research_supervisor"}),
    scopes=frozenset({"catalog:service_impact:read"}),
)
OTHER = replace(STAFF, tenant_id=str(uuid4()))
SERVICE = UUID(int=1)
APPLICATION = UUID(int=2)


class SyntheticLinks:
    is_fake = True

    def __init__(self):
        self.calls = []
        self.result = lambda request: None

    def read(self, request):
        self.calls.append(request)
        return self.result(request)


def snapshot(request):
    return ServiceLinkSnapshot(
        request=request, source_version=9, observed_at=NOW - timedelta(minutes=1),
        valid_until=NOW + timedelta(minutes=1), complete=True,
        links=(
            ServiceLink(request.context.tenant_id, request.portfolio_ref, "active_service", SERVICE, 3),
            ServiceLink(request.context.tenant_id, request.portfolio_ref, "pending_signature", APPLICATION, 1),
        ),
    )


@pytest.fixture
def catalog():
    port = SyntheticLinks()
    port.result = snapshot
    service = PortfolioCatalogService(CatalogRepository(), clock=lambda: NOW, service_links=port)
    return service, port, ingest(service)


def ingest(service, *, tenant=STAFF.tenant_id, version=1, model="model-a", verified=True):
    adapter = ActorContext(tenant, str(uuid4()), frozenset({"pantheon_adapter"}), principal_type="integration")
    payload = catalog_snapshot(str(uuid4()), source_version=version, verified=verified)
    payload["portfolio"]["external_id"] = model
    payload["portfolio"]["source_ref"]["external_id"] = model
    return service.ingest_snapshot(adapter, payload, idempotency_key=str(uuid4())).data


def preview(service, record, actor=STAFF, previous=None):
    return service.preview_service_impact(
        actor, record["id"], expected_version=record["version"],
        expected_portfolio_ref=record["portfolio_ref"],
        expected_source_snapshot_sha256=record["source_snapshot_sha256"],
        expected_preview_sha256=previous,
    ).data


def assert_unknown(data):
    assert data["status"] == "unknown"
    assert data["active_services"] is None and data["pending_applications"] is None
    assert data["association_snapshot"] is None and data["preview_sha256"] is None
    assert str(SERVICE) not in str(data) and str(APPLICATION) not in str(data)


def test_missing_source_is_not_zero_impact():
    service = PortfolioCatalogService(CatalogRepository(), clock=lambda: NOW)
    record = ingest(service)
    assert_unknown(preview(service, record))


def test_same_model_in_another_tenant_cannot_supply_services(catalog):
    service, port, record = catalog
    other = ingest(service, tenant=OTHER.tenant_id)
    assert record["portfolio_ref"] == other["portfolio_ref"]
    before = service.repository.snapshot()
    with pytest.raises(NotFoundError):
        preview(service, record, OTHER)
    assert not port.calls
    port.result = lambda request: snapshot(replace(request, context=OTHER))
    assert_unknown(preview(service, record))
    assert service.repository.snapshot() == before


def test_new_source_revision_invalidates_previous_preview(catalog):
    service, port, first = catalog
    old = preview(service, first)
    second = ingest(service, version=2)
    assert first["version"] == second["version"] == 1
    with pytest.raises(StaleVersionError):
        preview(service, first, previous=old["preview_sha256"])
    assert len(port.calls) == 1
    with pytest.raises(StaleVersionError):
        preview(service, second, previous=old["preview_sha256"])


def test_only_proven_services_and_pending_signatures_are_projected(catalog):
    service, port, record = catalog
    before = service.repository.snapshot()
    data = preview(service, record)
    request, = port.calls
    assert request.context == STAFF
    assert request.record_id == record["id"] and request.portfolio_ref == "model-a"
    assert request.source_snapshot_sha256 == record["source_snapshot_sha256"]
    assert data["status"] == "known"
    assert data["record_id"] == record["id"] and data["tenant_id"] == STAFF.tenant_id
    for key in ("portfolio_ref", "version", "snapshot_version", "source_snapshot_sha256", "published_listing_version"):
        assert data[key] == record[key]
    assert data["association_snapshot"] == {
        "source_version": 9, "observed_at": "2026-12-11T23:59:00.000000Z",
        "valid_until": "2026-12-12T00:01:00.000000Z", "complete": True,
    }
    assert data["active_services"] == {"count": 1, "items": [{"id": str(SERVICE), "version": 3}]}
    assert data["pending_applications"] == {"count": 1, "items": [{"id": str(APPLICATION), "version": 1}]}
    assert set(data["pending_decisions"]) == {
        "change_classification", "new_subscription_handling", "existing_service_handling",
        "pending_application_handling",
    }
    assert STAFF.actor_id not in str(data) and record["pool_ref"] not in str(data)
    assert len(data["preview_sha256"]) == 64
    port.result = lambda request: replace(snapshot(request), links=snapshot(request).links[::-1])
    assert preview(service, record, previous=data["preview_sha256"]) == data
    assert len(port.calls) == 2
    assert service.get_staff(STAFF, record["id"]).data == service.list_staff(STAFF).data["items"][0]
    assert service.repository.snapshot() == before


def test_only_verified_empty_set_means_zero(catalog):
    service, port, record = catalog
    before = service.repository.snapshot()
    port.result = lambda request: None
    assert_unknown(preview(service, record))
    port.result = lambda request: replace(snapshot(request), links=())
    empty = preview(service, record)
    assert empty["status"] == "known" and empty["preview_sha256"]
    assert empty["active_services"] == empty["pending_applications"] == {"count": 0, "items": []}
    assert "existing_service_handling" not in empty["pending_decisions"]
    assert service.repository.snapshot() == before


@pytest.mark.parametrize(("changes", "reason"), [
    ({"complete": False}, "incomplete"),
    ({"complete": 1}, "incomplete"),
    ({"valid_until": NOW}, "expired"),
    ({"valid_until": None}, "unverified"),
    ({"observed_at": NOW + timedelta(seconds=1)}, "unverified"),
    ({"observed_at": NOW.replace(tzinfo=None)}, "unverified"),
    ({"source_version": None}, "unverified"),
    ({"source_version": True}, "unverified"),
    ({"links": None}, "unverified"),
])
def test_invalid_evidence_never_returns_partial_data(catalog, changes, reason):
    service, port, record = catalog
    before = service.repository.snapshot()
    port.result = lambda request: replace(snapshot(request), **changes)
    data = preview(service, record)
    assert_unknown(data)
    assert data["reason"] == reason
    assert service.repository.snapshot() == before


@pytest.mark.parametrize("bad_link", [
    {"tenant_id": OTHER.tenant_id}, {"portfolio_ref": "model-b"}, {"kind": "terminated"},
    {"reference": "not-an-opaque-id"}, {"version": 0}, {},
])
def test_mixed_or_duplicate_rows_invalidate_whole_result(catalog, bad_link):
    service, port, record = catalog
    other = ingest(service, model="model-b")
    assert other["portfolio_name"] == record["portfolio_name"] and other["pool_ref"] == record["pool_ref"]

    def mixed(request):
        source = snapshot(request)
        rows = source.links
        if not bad_link:
            return replace(source, links=rows + (rows[0],))
        return replace(source, links=(rows[0], replace(rows[1], **bad_link)))

    port.result = mixed
    assert_unknown(preview(service, record))


@pytest.mark.parametrize("failure", [TimeoutError, ConnectionError, DependencyUnavailableError])
def test_outage_never_reuses_previous_rows(catalog, failure):
    service, port, record = catalog
    previous = preview(service, record)

    def unavailable(request):
        raise failure("internal details")

    port.result = unavailable
    data = preview(service, record)
    assert_unknown(data)
    assert data["reason"] == "unavailable" and "internal details" not in str(data)
    with pytest.raises(StaleVersionError):
        preview(service, record, previous=previous["preview_sha256"])


def assert_only_denial(service, before, actor):
    after = service.repository.snapshot()
    denied = after.audit_events.pop()
    assert after == before
    assert (denied.actor_id, denied.tenant_id, denied.aggregate_id) == (actor.actor_id, actor.tenant_id, None)
    assert (denied.action, denied.result, denied.reason_code) == ("catalog.preview_service_impact", "denied", "forbidden")


@pytest.mark.parametrize("actor", [
    replace(STAFF, roles=frozenset({"admin"})),
    replace(STAFF, scopes=frozenset()),
    replace(STAFF, scopes=frozenset({"another:read"})),
    replace(STAFF, scopes="catalog:service_impact:read:other"),
    replace(STAFF, principal_type="customer", roles=frozenset({"member"})),
    replace(STAFF, principal_type="service"),
    replace(STAFF, principal_type="integration"),
])
def test_denied_or_revoked_staff_cannot_replay_preview(catalog, actor):
    service, port, record = catalog
    previous = preview(service, record)
    before = service.repository.snapshot()
    with pytest.raises(ForbiddenError):
        preview(service, record, actor, previous["preview_sha256"])
    assert len(port.calls) == 1
    assert_only_denial(service, before, actor)


def test_provider_rechecks_grant_on_reuse_and_denial_is_audited(catalog):
    service, port, record = catalog
    previous = preview(service, record)
    before = service.repository.snapshot()

    def revoked(request):
        raise ForbiddenError("provider-private denial")

    port.result = revoked
    with pytest.raises(ForbiddenError) as error:
        preview(service, record, previous=previous["preview_sha256"])
    assert len(port.calls) == 2 and "provider-private" not in str(error.value)
    assert_only_denial(service, before, STAFF)


@pytest.mark.parametrize("actor", [
    replace(STAFF, actor_id=str(uuid4())),
    replace(STAFF, roles=frozenset({"compliance_reviewer"})),
    replace(STAFF, scopes=STAFF.scopes | {"restricted"}),
    replace(STAFF, purpose="another-purpose"),
])
def test_snapshot_and_comparison_are_specific_to_authorization(catalog, actor):
    service, port, record = catalog
    previous = preview(service, record)
    old_snapshot = snapshot(port.calls[0])
    port.result = lambda request: old_snapshot
    assert_unknown(preview(service, record, actor))
    port.result = snapshot
    with pytest.raises(StaleVersionError):
        preview(service, record, actor, previous["preview_sha256"])
    assert port.calls[-1].context == actor


def test_wrong_source_digest_or_same_name_different_model(catalog):
    service, port, record = catalog
    other = ingest(service, model="model-b")
    assert other["portfolio_name"] == record["portfolio_name"]
    before = service.repository.snapshot()
    old = preview(service, record)
    for key in ("portfolio_ref", "source_snapshot_sha256"):
        with pytest.raises(StaleVersionError):
            preview(service, dict(record, **{key: other[key]}))
    assert len(port.calls) == 1
    with pytest.raises(StaleVersionError):
        preview(service, other, previous=old["preview_sha256"])
    port.result = lambda request: snapshot(replace(request, source_snapshot_sha256="0" * 64))
    assert_unknown(preview(service, record))
    assert service.repository.snapshot() == before


@pytest.mark.parametrize("change", [
    lambda s: replace(s, source_version=s.source_version + 1),
    lambda s: replace(s, observed_at=NOW),
    lambda s: replace(s, valid_until=NOW + timedelta(seconds=20)),
    lambda s: replace(s, links=(s.links[0],)),
    lambda s: replace(s, links=(s.links[0], replace(s.links[1], version=2))),
    lambda s: replace(s, links=(s.links[0], replace(s.links[1], reference=uuid4()))),
], ids=["revision", "observed", "expiry", "removed", "row-version", "different-application"])
def test_changed_association_snapshot_invalidates_previous_key(catalog, change):
    service, port, record = catalog
    before = service.repository.snapshot()
    previous = preview(service, record)
    port.result = lambda request: change(snapshot(request))
    with pytest.raises(StaleVersionError):
        preview(service, record, previous=previous["preview_sha256"])
    assert service.repository.snapshot() == before


def review(service, record, role="product_operator", action="product_verified", **extra):
    return service.review(
        ActorContext(STAFF.tenant_id, str(uuid5(NAMESPACE_URL, role)), frozenset({role})), record["id"],
        {"action": action, "reason_code": "synthetic", "evidence_ref": "synthetic://catalog", **extra},
        expected_version=record["version"], idempotency_key=f"{record['id']}-{action}",
    )


def test_listing_review_version_changes_and_receipt_replays_independently(catalog):
    service, port, record = catalog
    old = preview(service, record)
    decision = review(service, record)
    updated = decision.data
    assert updated["version"] == 2 and updated["listing_state"] == "pending_research"
    assert updated["snapshot_version"] == record["snapshot_version"]
    assert updated["source_snapshot_sha256"] == record["source_snapshot_sha256"]
    before = service.repository.snapshot()
    with pytest.raises(StaleVersionError) as error:
        preview(service, record)
    assert error.value.current_version == 2 and len(port.calls) == 1
    with pytest.raises(StaleVersionError):
        preview(service, updated, previous=old["preview_sha256"])
    fresh = preview(service, updated)
    assert fresh["version"] == 2 and fresh["preview_sha256"] != old["preview_sha256"]
    with pytest.raises(ValidationError):
        review(service, updated, preview_sha256=fresh["preview_sha256"])
    replay = review(service, record)
    assert replay.idempotency_replayed and replay.data == updated
    assert service.repository.snapshot() == before


@pytest.mark.parametrize("race", ["review", "new_source", "published_listing"])
def test_version_race_during_provider_read(catalog, race):
    service, port, record = catalog
    if race == "published_listing":
        product = review(service, record).data
        research = review(service, product, "research_supervisor", "research_verified").data
        live = review(service, research, "compliance_reviewer", "compliance_approved").data
        record = ingest(service, version=2)
        assert record["published_listing_version"] == 1
    after_command = None

    def interleaved(request):
        nonlocal after_command
        if race == "review":
            review(service, record)
        elif race == "new_source":
            ingest(service, version=2)
        else:
            review(service, live, "compliance_supervisor", "pause")
        after_command = service.repository.snapshot()
        return snapshot(request)

    port.result = interleaved
    with pytest.raises(StaleVersionError):
        preview(service, record)
    assert after_command is not None and service.repository.snapshot() == after_command


def test_quarantine_does_not_override_last_valid_source(catalog):
    service, port, first = catalog
    quarantined = ingest(service, version=2, verified=False)
    with pytest.raises(ConflictError) as error:
        preview(service, quarantined)
    assert error.value.code == "catalog_snapshot_quarantined"
    assert not port.calls
    assert preview(service, first)["status"] == "known"


def test_snapshot_can_expire_while_provider_is_reading():
    now = NOW
    port = SyntheticLinks()
    service = PortfolioCatalogService(CatalogRepository(), clock=lambda: now, service_links=port)
    record = ingest(service)

    def delayed(request):
        nonlocal now
        source = snapshot(request)
        now = source.valid_until
        return source

    port.result = delayed
    data = preview(service, record)
    assert_unknown(data)
    assert data["reason"] == "expired"


def test_wrong_revision_type_in_provider_binding_is_unverified(catalog):
    service, port, record = catalog
    port.result = lambda request: snapshot(replace(request, snapshot_version=True))
    assert_unknown(preview(service, record))

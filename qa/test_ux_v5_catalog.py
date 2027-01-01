"""UX5-CATALOG acceptance through the catalogue's own HTTP routes (UC-02-A, UC-02-B, UC-02-C).

The composed client exercises signed M05 ingress, People, the catalogue and local providers.
The isolated adapter also covers missing grants and audience changes without a platform.
Production grant policy and live provider contracts are still TBD.

The S02.1 and S02.2 screens are covered by ``apps/admin/tests/catalog-subflows.test.mjs``.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest

from longhao_platform.synthetic_identities import PERSONAS_BY_KEY, SYNTHETIC_TENANT_ID
from longhao_platform.synthetic_world import existing_world
from longhao_platform.types import PlatformError, Request
from modules.catalog import CatalogRepository, PortfolioCatalogService
from modules.catalog.synthetic import SyntheticCatalogSync
from modules.catalog.service_impact import ServiceLink, ServiceLinkSnapshot
from modules.pantheon_intake.domain import ActorContext, ForbiddenError
from qa.test_ux_v4_catalog import catalog_snapshot, client as client, ingest as signed_ingest

TENANT = str(SYNTHETIC_TENANT_ID)
SCOPE = "catalog:service_impact:read"
BASE = "/api/v1/catalog/portfolios"
MODEL, OTHER_MODEL = "pantheon-model-portfolio-001", "pantheon-model-portfolio-002"
SERVICE, APPLICATION, DELIVERY, ENDED, OTHER_SERVICE = (str(UUID(int=n)) for n in range(1, 6))
STAFF = ("product-operator", "research-supervisor", "compliance-reviewer", "compliance-supervisor")
STEPS = (("product-operator", "product_verified"), ("research-supervisor", "research_verified"),
         ("compliance-reviewer", "compliance_approved"))


class Links:
    """Synthetic service links. The port authorizes every read by itself."""

    def __init__(self):
        self.rows, self.calls = {}, 0
        self.observed_at = datetime.now(timezone.utc)

    def set(self, model, **kinds):
        self.rows[model] = tuple(ServiceLink(TENANT, model, kind, UUID(ref), 1) for kind, ref in kinds.items())

    def read(self, request):
        self.calls += 1
        if SCOPE not in request.context.scopes:
            raise ForbiddenError("synthetic service link denial")
        return ServiceLinkSnapshot(
            request, 1, self.observed_at, self.observed_at + timedelta(hours=1), True,
            self.rows.get(request.portfolio_ref, ()),
        )


class Adapter:
    def __init__(self, http, links, repository, scoped, sync):
        self.sync = sync
        self.http, self.links, self.repository, self.scoped = http, links, repository, scoped

    def call(self, who, method, path, *, version=None, key=None, **options):
        headers = {"X-Test-Persona": who}
        if method == "POST":
            headers["Idempotency-Key"] = key or uuid4().hex
        if version is not None:
            headers["If-Match"] = f'"{version}"'
        return self.http.request(method, path, headers=headers, **options)

    def receive(self, version=1, *, model=MODEL, risk="moderate", **changes):
        body = catalog_snapshot(str(uuid4()), source_version=version, **changes)
        body["portfolio"]["external_id"] = model
        body["risk_snapshot"]["risk_level"] = risk
        response = self.call("pantheon", "POST", "/api/v1/catalog/intake", json=body)
        assert response.status_code == 202, response.text
        assert response.json()["integrity_codes"] == []
        return response.json()

    def review(self, record, who, action, **fields):
        return self.call(who, "POST", f"{BASE}/{record['id']}/reviews", version=record["version"], json={
            "action": action, "reason_code": "ux5_catalog", "evidence_ref": "synthetic://review", **fields})

    def advance(self, record, steps=STEPS):
        for who, action in steps:
            response = self.review(record, who, action)
            assert response.status_code == 200, response.text
            record = response.json()
        return self.accept(record) if record["listing_state"] == "approved" else record

    def accept(self, record):
        assert record["customer_visible"] is False
        self.sync.acknowledge(record["id"], record["reviews"][-1]["id"])
        response = self.call("product-operator", "POST", f"{BASE}/{record['id']}/sync-checks",
                             version=record["version"], json={})
        assert response.status_code == 200 and response.json()["customer_visible"] is True, response.text
        return self.get(record)

    def bound(self, record, name, who="compliance-reviewer"):
        return self.call(who, "GET", f"{BASE}/{record['id']}/{name}", params={
            "expected_version": record["version"], **binding(record)})

    def impact(self, record, who="compliance-reviewer"):
        """The digest belongs to the person who looked. Another reviewer has to look again."""
        response = self.bound(record, "service-impact", who)
        assert response.status_code == 200 and response.json()["status"] == "known", response.text
        return response.json()

    def get(self, record):
        return self.call("product-operator", "GET", f"{BASE}/{record['id']}").json()

    def public(self):
        rows = self.call("member-a", "GET", "/api/v1/member/catalog/portfolios").json()["items"]
        return {row["portfolio_ref"]: row["listing_version"] for row in rows}

    def events(self, name):
        return [row.payload for row in self.repository.snapshot().outbox.values() if row.event_type == name]


def binding(record):
    return {"expected_portfolio_ref": record["portfolio_ref"],
            "expected_source_snapshot_sha256": record["source_snapshot_sha256"]}


@pytest.fixture
def adapter():
    pytest.importorskip("httpx")
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from modules.catalog.http import create_fastapi_router

    scoped, links, repository = set(STAFF), Links(), CatalogRepository()

    def resolve(request):
        key = request.headers["X-Test-Persona"]
        if key == "pantheon":
            return ActorContext(TENANT, str(uuid4()), frozenset({"pantheon_adapter"}), principal_type="integration")
        persona = PERSONAS_BY_KEY[key]
        return ActorContext(
            TENANT, str(persona.id), persona.roles, scopes=frozenset({SCOPE} if key in scoped else ()),
            principal_type="staff" if persona.actor_type == "human" else persona.actor_type,
        )

    app = FastAPI()
    sync = SyntheticCatalogSync(TENANT)
    service = PortfolioCatalogService(repository, service_links=links, external_sync=sync)
    app.include_router(create_fastapi_router(service, resolve), prefix="/api/v1")
    links.set(MODEL, active_service=SERVICE, pending_signature=APPLICATION, pending_delivery=DELIVERY, contract_terminated=ENDED)
    links.set(OTHER_MODEL, active_service=OTHER_SERVICE)
    with TestClient(app) as http:
        yield Adapter(http, links, repository, scoped, sync)


def treatment(impact):
    return {"service_impact_sha256": impact["preview_sha256"], "treatment_plan": {
        "existing_services": "manual_review", "pending_applications": "reassess",
        "contract_basis_ref": "synthetic://contract-basis", "notification_plan_ref": "synthetic://notice"}}


def pause(adapter, record, **scope):
    response = adapter.review(record, "compliance-supervisor", "pause",
                              service_impact_sha256=adapter.impact(record, "compliance-supervisor")["preview_sha256"],
                              pause_scope={"new_subscriptions": "pause", "existing_services": "manual_review", **scope})
    assert response.status_code == 200, response.text
    return response.json()


def test_uc02_a_listing_names_its_source_and_disclosure_versions(adapter):
    listed = adapter.advance(adapter.receive())
    item, = adapter.call("member-a", "GET", "/api/v1/member/catalog/portfolios").json()["items"]
    assert (item["description_version"], item["risk_disclosure_version"]) == ("description-v1", "risk-disclosure-v1")
    assert (item["pool_legal_entity_name"], item["listing_version"]) == ("Pantheon 投資公司（合成）", 1)
    assert item["effective_at"] == listed["effective_at"]
    assert {"source_refs", "reviews", "display_rights", "performance_trade_evidence_ref"}.isdisjoint(item)
    # Approving the listing governs the product. It creates no advice, signature or publication.
    assert {row.event_type.split(".")[0] for row in adapter.repository.snapshot().outbox.values()} == {"portfolio"}


def test_service_impact_lists_only_the_selected_model(adapter):
    record = adapter.advance(adapter.receive())
    impact = adapter.impact(record)
    groups = ("active_services", "pending_applications", "pending_deliveries", "non_resumable_services")
    assert [[row["id"] for row in impact[name]["items"]] for name in groups] == [[SERVICE], [APPLICATION], [DELIVERY], [ENDED]]
    assert impact["non_resumable_services"]["items"][0]["reason"] == "contract_terminated"
    assert OTHER_SERVICE not in str(impact)


def test_uc02_b_material_change_needs_a_current_plan_and_hands_over_affected_customers(adapter):
    adapter.advance(adapter.receive())
    adapter.advance(adapter.receive(model=OTHER_MODEL))
    waiting = adapter.advance(adapter.receive(2, risk="high"), STEPS[:2])
    assert (waiting["change_classification"], waiting["changed_fields"][0]) == ("material_change", "risk_snapshot.risk_level")

    before = adapter.repository.snapshot()
    refused = adapter.review(waiting, "compliance-reviewer", "compliance_approved")
    assert refused.status_code == 409, refused.text
    assert adapter.repository.snapshot() == before and adapter.public()[MODEL] == 1

    # The audience changed after the reviewer looked at it.
    plan = treatment(adapter.impact(waiting))
    adapter.links.set(MODEL, active_service=SERVICE)
    assert adapter.review(waiting, "compliance-reviewer", "compliance_approved", **plan).status_code == 412
    assert adapter.repository.snapshot() == before

    adapter.links.set(MODEL, active_service=SERVICE, pending_signature=APPLICATION)
    approved = adapter.review(waiting, "compliance-reviewer", "compliance_approved", **treatment(adapter.impact(waiting)))
    assert approved.status_code == 200, approved.text
    handoff, = adapter.events("portfolio.catalog_reassessment_required")
    assert (handoff["portfolio_ref"], handoff["affected_service_refs"], handoff["affected_application_refs"]) == (
        MODEL, [SERVICE], [APPLICATION])
    adapter.accept(approved.json())
    assert adapter.public() == {MODEL: 2, OTHER_MODEL: 1}


def test_uc02_b_text_correction_creates_no_customer_work(adapter):
    adapter.advance(adapter.receive())
    calls = adapter.links.calls
    corrected = adapter.advance(adapter.receive(2, label="平衡模型（更名）"))
    assert corrected["change_classification"] == "description_correction" and adapter.public() == {MODEL: 2}
    assert adapter.events("portfolio.catalog_reassessment_required") == [] and adapter.links.calls == calls


def test_uc02_c_resume_needs_research_and_restores_only_valid_services(adapter):
    adapter.advance(adapter.receive(model=OTHER_MODEL))
    paused = pause(adapter, adapter.advance(adapter.receive()), new_subscriptions="stop")
    assert adapter.public() == {OTHER_MODEL: 1}
    restriction = paused["service_restriction"]
    assert (restriction["new_subscriptions"], restriction["existing_services"]) == ("stop", "manual_review")

    readiness = adapter.bound(paused, "resume-readiness", "compliance-supervisor").json()
    assert readiness["restriction_retained"] is True
    assert {"research_review", "data_freshness", "display_rights"} <= set(readiness["open_conditions"])

    def resume(record, research, resumed, excluded):
        return adapter.call("compliance-supervisor", "POST", f"{BASE}/{record['id']}/resumes", version=record["version"], json={
            **binding(record), "reason_code": "ux5_resume", "evidence_ref": "synthetic://resume",
            "pause_review_id": pause_id, "research_review_id": research,
            "source_recovery_evidence_ref": "synthetic://recovery",
            "source_freshness_valid_until": (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(),
            "policy_decision_refs": {"data_freshness": "synthetic://freshness", "display_rights": "synthetic://rights"},
            "service_impact_sha256": adapter.impact(record, "compliance-supervisor")["preview_sha256"],
            "resume_scope": {"new_subscriptions": "resume", "existing_services": "resume_verified", "replay_stale_signals": False},
            "resumed_service_refs": resumed, "excluded_service_refs": excluded})

    pause_id = paused["reviews"][-1]["id"]
    # A recovered source alone reopens nothing.
    early = resume(paused, paused["reviews"][1]["id"], [SERVICE], [])
    assert (early.status_code, early.json()["code"]) == (409, "catalog_resume_conditions_unmet")
    assert adapter.get(paused)["listing_state"] == "paused"

    confirmed = adapter.call(
        "research-supervisor", "POST", f"{BASE}/{paused['id']}/resume-risk-confirmations", version=paused["version"],
        json={**binding(paused), "pause_review_id": pause_id, "reason_code": "risk_checked", "evidence_ref": "synthetic://risk"})
    assert confirmed.status_code == 200, confirmed.text
    confirmed = confirmed.json()
    assert confirmed["listing_state"] == "paused"

    research = confirmed["reviews"][-1]["id"]
    ended = resume(confirmed, research, [SERVICE, ENDED], [])
    assert (ended.status_code, ended.json()["code"]) == (409, "catalog_resume_scope_invalid")
    done = resume(confirmed, research, [SERVICE], [])
    assert done.status_code == 200, done.text
    summary = done.json()["resume_summary"]
    assert (summary["resumed_service_refs"], summary["replay_stale_signals"]) == ([SERVICE], False)
    assert [(row["service_ref"], row["reason"]) for row in summary["non_resumable_services"]] == [(ENDED, "contract_terminated")]
    assert adapter.public() == {OTHER_MODEL: 1}
    adapter.accept(done.json())
    assert adapter.public() == {MODEL: 1, OTHER_MODEL: 1}


@pytest.mark.parametrize("name", ["service-impact", "resume-readiness"])
def test_staff_without_the_scope_are_refused_without_a_lookup(adapter, name):
    paused = pause(adapter, adapter.advance(adapter.receive()))
    calls = adapter.links.calls
    adapter.scoped.clear()
    for who in STAFF:
        refused = adapter.bound(paused, name, who)
        assert (refused.status_code, refused.json()["code"]) == (403, "forbidden")
        assert SERVICE not in refused.text
    assert adapter.links.calls == calls


def test_material_approval_without_the_scope_changes_nothing(adapter):
    adapter.advance(adapter.receive())
    waiting = adapter.advance(adapter.receive(2, risk="high"), STEPS[:2])
    plan = treatment(adapter.impact(waiting))
    adapter.scoped.clear()
    refused = adapter.review(waiting, "compliance-reviewer", "compliance_approved", **plan)
    assert (refused.status_code, refused.json()["code"]) == (403, "forbidden")
    assert adapter.get(waiting)["version"] == waiting["version"] and adapter.public() == {MODEL: 1}
    assert adapter.events("portfolio.catalog_reassessment_required") == []


class Assembled(Adapter):
    """Use the same scenarios through the signed host with its actual issuer and providers."""

    def call(self, who, method, path, *, version=None, key=None, **options):
        if who == "pantheon":
            return signed_ingest(self.http, options["json"], uuid4().hex)
        headers = {"Authorization": PERSONAS_BY_KEY[who].authorization}
        if method == "POST":
            headers["Idempotency-Key"] = key or uuid4().hex
        if version is not None:
            headers["If-Match"] = f'"{version}"'
        return self.http.request(method, path, headers=headers, **options)


@pytest.fixture
def assembled(client):
    world = existing_world(client.app.state.runtime)
    services = world.modules["M05"].services
    links = services["catalog_service_links"]
    links.replace(MODEL, [
        ServiceLink(TENANT, MODEL, kind, UUID(ref), 1) for kind, ref in (
            ("active_service", SERVICE), ("pending_signature", APPLICATION),
            ("pending_delivery", DELIVERY), ("contract_terminated", ENDED),
        )
    ])
    links.replace(OTHER_MODEL, [ServiceLink(TENANT, OTHER_MODEL, "active_service", UUID(OTHER_SERVICE), 1)])
    return Assembled(client, links, services["catalog"].repository, None, services["catalog_sync"])


def test_composed_scopes_and_people_revocation(assembled, monkeypatch):
    from longhao_platform.synthetic_seed import Seeder
    from longhao_platform.types import Principal
    from qa.test_ux_v4_people import approved

    runtime = assembled.http.app.state.runtime
    paused = pause(assembled, assembled.advance(assembled.receive()))
    for who in STAFF:
        assert assembled.impact(paused, who)["active_services"]["items"] == [{"id": SERVICE, "version": 1}]
        ready = assembled.bound(paused, "resume-readiness", who)
        assert ready.status_code == 200 and ready.json()["restriction_retained"] is True
    issuer = runtime.base_authenticator
    marker = PERSONAS_BY_KEY["product-operator"].authorization
    principal = issuer._principals[marker]
    assert type(principal) is Principal
    for denied, scopes in (
        (principal, frozenset()), (principal, SCOPE),
        (replace(principal, roles=frozenset({"compliance_reviewer"})), frozenset({SCOPE})),
        (replace(principal, tenant_id=uuid4()), frozenset({SCOPE})),
        (replace(principal, enabled=False), frozenset({SCOPE})),
    ):
        monkeypatch.setitem(issuer._catalog_grants, principal, scopes)
        monkeypatch.setitem(issuer._principals, marker, denied)
        for name in ("service-impact", "resume-readiness"):
            refused = assembled.bound(paused, name, "product-operator")
            assert refused.status_code == 403 and SERVICE not in refused.text
    monkeypatch.setitem(issuer._principals, marker, principal)
    monkeypatch.setitem(issuer._catalog_grants, principal, frozenset({SCOPE}))
    request = Request("GET", BASE, {"authorization": marker})
    assert runtime.catalog_scopes(runtime.authenticator.authenticate(request)) == frozenset({SCOPE})
    seed = Seeder(assembled.http, existing_world(runtime))
    approved(seed, "transfer", {"roles": ["sales"]}, subject="product-operator")
    assert not runtime.catalog_scopes(runtime.authenticator.authenticate(request))
    assert assembled.bound(paused, "service-impact", "product-operator").status_code == 403
    assert assembled.bound(paused, "resume-readiness", "product-operator").status_code == 403


def test_composed_resume(assembled):
    test_uc02_c_resume_needs_research_and_restores_only_valid_services(assembled)


def test_composed_catalog_relay_preserves_intake_and_does_not_reassess_copy(assembled):
    world = existing_world(assembled.http.app.state.runtime)
    first = assembled.advance(assembled.receive())
    corrected = assembled.call(
        "product-operator", "POST", f"{BASE}/{first['id']}/description-revisions", version=first["version"],
        json={"client_description": {"version": "corrected-v2", "risk_disclosure_version": "risk-disclosure-v1",
                                    "text": "合成模型說明更正，原始資料不變。"},
              "reason_code": "correct_copy", "evidence_ref": "synthetic://copy"})
    assert corrected.status_code == 201, corrected.text
    assembled.advance(corrected.json())
    rows = assembled.repository.snapshot().outbox
    assert len(rows) == 10
    assert {e.event_type for e in rows.values()} >= {
        "portfolio.catalog_description_revised", "portfolio.catalog_approved", "portfolio.catalog_sync_recorded",
    }
    assert assembled.events("portfolio.catalog_reassessment_required") == []
    events = [e for e in world.events if e["aggregate_type"] == "portfolio_catalog"]
    assert events == [e.envelope() for e in rows.values()]
    assert [(d.target, d.status) for d in world.deliveries if d.event_type.startswith("portfolio.catalog_")] == [
        ("M05", "applied")] * len(events)
    assert not world.failures
    assert not world.modules["M05"].repository.snapshot().jobs
    assert world.relay() == 0
    assert world.modules["M05"].consumer.consume(events[-1]).status == "duplicate"


def _pending_application(seed, config, customer):
    from longhao_platform.synthetic_seed import SERVICE_CODE, TAX_MAPPING_VERSION

    return seed.call("cms-operator", "POST", "/applications", {
        "customer_id": customer["customer_id"], "package_version_id": config["package_id"],
        "intent": "new", "service_selections": [{
            "service_code": SERVICE_CODE, "offer_version": "offer-2026.11", "quantity": 1,
            "billing_interval": "year", "quoted_price": {"amount": "36000.00", "currency": "TWD"},
            "tax_mapping_version": TAX_MAPPING_VERSION,
        }],
    }).body["id"]


def _schedule_reassessment(assembled, association, *, another_applicant=False):
    from longhao_platform.synthetic_seed import Seeder, iso, onboard_customer, seed_configuration
    from qa.test_ux_v4_matching import catalog, matching_snapshot, ready_profile

    world = existing_world(assembled.http.app.state.runtime)
    seed = Seeder(assembled.http, world)
    config = seed_configuration(seed)
    first = onboard_customer(seed, config, "member-a", "合成甲", "+886900000101")
    second = onboard_customer(seed, config, "member-b", "合成乙", "+886900000102", stop_after="screening")
    for customer in (first, second):
        ready_profile(assembled.http, world, customer)
    now = datetime.now(timezone.utc)
    listings, offers = catalog({"configuration": config}, now)
    world.service("M03", "matching_inputs").set_catalog(
        [replace(listings[0], portfolio_ref=MODEL)], [replace(offers[0], portfolio_ref=MODEL)])
    assembled.advance(assembled.receive())
    before = matching_snapshot(world, first)
    unaffected = matching_snapshot(world, second)
    assert before[0].runs[-1].decision.eligible[MODEL].listing.listing_version == 1

    # M02 service and M01 draft come from their owners, never from a staff-supplied customer ID.
    ref = first["contract_service_id"]
    if association == "pending_signature":
        ref = _pending_application(seed, config, first)
    assembled.links.replace(MODEL, [
        ServiceLink(TENANT, MODEL, association, UUID(ref), 1),
        ServiceLink(TENANT, MODEL, "contract_terminated", UUID(ENDED), 1),
    ])
    body = catalog_snapshot(str(uuid4()), source_version=2)
    body["source_occurred_at"] = body["performance_snapshot"]["as_of"] = iso(now)
    body["risk_snapshot"].update(risk_level="high", as_of=iso(now))
    waiting = assembled.advance(signed_ingest(assembled.http, body, uuid4().hex).json(), STEPS[:2])
    effective = now + timedelta(hours=1)
    response = assembled.review(waiting, "compliance-reviewer", "compliance_approved", effective_at=iso(effective),
                                **treatment(assembled.impact(waiting)))
    assert response.status_code == 200, response.text
    decision = response.json()
    event, = [e for e in world.events if e["event_type"] == "portfolio.catalog_reassessment_required"]
    assert event["payload"]["affected_service_refs"] == ([ref] if association == "active_service" else [])
    assert event["payload"]["affected_application_refs"] == ([ref] if association == "pending_signature" else [])
    delivery, = [d for d in world.deliveries if d.event_id == event["event_id"]]
    assert (delivery.target, delivery.status) == ("M03", "applied"), world.failures

    if another_applicant:
        ref = _pending_application(seed, config, second)
    assert matching_snapshot(world, first) == before and matching_snapshot(world, second) == unaffected
    return world, first, second, ref, decision, event


@pytest.mark.parametrize("association, successor", [
    ("active_service", None), ("pending_signature", None),
    ("active_service", "copy"), ("pending_signature", "copy"),
    ("active_service", "paused"), ("active_service", "unconfirmed"), ("active_service", "later"),
    ("active_service", "later_resume"),
])
def test_composed_material_change_reassesses_only_linked_customers_at_effective_time(
    assembled, monkeypatch, association, successor,
):
    from longhao_platform.synthetic_seed import iso
    from qa.test_ux_v4_matching import matching_snapshot

    world, first, second, _, decision, event = _schedule_reassessment(assembled, association)
    effective = datetime.fromisoformat(event["payload"]["effective_at"])
    before, unaffected = matching_snapshot(world, first), matching_snapshot(world, second)

    def acknowledge(row):
        assembled.sync.acknowledge(row["id"], row["reviews"][-1]["id"])
        checked = assembled.call(STAFF[0], "POST", f"{BASE}/{row['id']}/sync-checks", version=row["version"], json={})
        assert checked.json()["sync_check"]["result"] == "accepted" and not checked.json()["customer_visible"]

    acknowledge(decision)
    if successor:
        paused = stop_advice(assembled, assembled.get(decision))
        if successor != "paused":
            draft = copy_for_approval(assembled, paused, 3)
            starts = effective + timedelta(minutes=1) if successor in {"later", "later_resume"} else effective
            corrected = assembled.review(draft, *STEPS[2], effective_at=iso(starts),
                                         service_impact_sha256=assembled.impact(draft)["preview_sha256"])
            assert corrected.status_code == 200, corrected.text
            if successor != "unconfirmed":
                acknowledge(corrected.json())
            if successor == "later_resume":
                paused_copy = stop_advice(assembled, assembled.get(corrected.json()))
                resumed = resume_scheduled_copy(assembled, paused_copy, starts)
                acknowledge(resumed)
                assert assembled.get(resumed)["service_restriction"] == paused_copy["service_restriction"]
        assert not assembled.public()
    assert assembled.events("portfolio.catalog_reassessment_required") == [event["payload"]]
    assert matching_snapshot(world, first) == before and matching_snapshot(world, second) == unaffected
    clock = effective
    monkeypatch.setattr(world.service("M03", "matching"), "clock", lambda: clock)
    monkeypatch.setattr(world.service("M05", "catalog"), "_clock", lambda: clock)
    world.tick()
    after = matching_snapshot(world, first)
    assert [len(after[i]) - len(before[i]) for i in (1, 2)] == [1, 1]
    assert after[0].runs[:-1] == before[0].runs
    candidate, = after[0].runs[-1].decision.candidates
    def check_listing(candidate, expected):
        visible = assembled.call("member-a", "GET", "/api/v1/member/catalog/portfolios").json()["items"]
        if expected is None:
            assert not visible
            assert candidate.listing.state != "approved" and candidate.reason == "listing_unavailable"
        else:
            assert [(item["listing_version"], item["description_version"]) for item in visible] == [(2, expected)]
            assert (candidate.listing.listing_version, candidate.listing.description_version,
                    candidate.listing.state, candidate.reason) == (2, expected, "approved", "risk_outside_profile")

    check_listing(candidate, {None: "description-v2", "copy": "copy-v3"}.get(successor))
    consumer = world.modules["M03"].consumer
    assert consumer.consume(event).status == "duplicate"
    for altered, code in [
        (dict(event, tenant_id=str(uuid4())), "CATALOG_EVENT_OUTSIDE_SCOPE"),
        (dict(event, aggregate_id=str(uuid4())), "CATALOG_EVENT_BINDING_MISMATCH"),
        (dict(event, payload_sha256="0" * 64), "CATALOG_EVENT_BINDING_MISMATCH"),
        (dict(event, correlation_id=str(uuid4())), "CATALOG_EVENT_REPLAY_MISMATCH"),
    ]:
        with pytest.raises(PlatformError) as exc:
            consumer.consume(altered)
        assert exc.value.code == code
    # A syntactically correct event without corresponding committed evidence is retriable.
    assert consumer.consume(dict(event, event_id=str(uuid4()))).status == "retry"
    clock += timedelta(seconds=120)
    world.tick()
    final = matching_snapshot(world, first)
    if successor in {"later", "later_resume"}:
        assert final[0].runs[:-1] == after[0].runs
        assert [len(final[i]) - len(after[i]) for i in (1, 2)] == [1, 1]
        check_listing(final[0].runs[-1].decision.candidates[0], "copy-v3")
    else:
        assert final == after
    assert assembled.events("portfolio.catalog_reassessment_required") == [event["payload"]]
    assert matching_snapshot(world, second) == unaffected
    assert not world.failures
    if successor == "unconfirmed":
        monkeypatch.setattr(assembled.sync, "clock", lambda: clock)
        assembled.accept(corrected.json())
        world.tick()
        recovered = matching_snapshot(world, first)
        assert recovered[0].runs[:-1] == after[0].runs
        check_listing(recovered[0].runs[-1].decision.candidates[0], "copy-v3")
        world.tick()
        assert matching_snapshot(world, first) == recovered
        assert matching_snapshot(world, second) == unaffected and not world.failures


@pytest.mark.parametrize("next_step", ["hold", "other", "empty", "copy", "reassess"])
def test_composed_reassessment_boundary(assembled, monkeypatch, next_step):
    from longhao_platform.synthetic_seed import iso
    from qa.test_ux_v4_matching import matching_snapshot

    a = assembled
    association = "active_service" if next_step == "other" else "pending_signature"
    world, first, second, ref, decision, event = _schedule_reassessment(
        a, association, another_applicant=next_step == "other",
    )
    unaffected = matching_snapshot(world, second)
    clock = datetime.fromisoformat(event["payload"]["effective_at"])
    for owner, attr in ((world.service("M03", "matching"), "clock"), (world.service("M05", "catalog"), "_clock"),
                        (a.links, "clock"), (a.sync, "clock")):
        monkeypatch.setattr(owner, attr, lambda: clock)
    current = a.accept(decision)
    world.tick()
    prior = matching_snapshot(world, first)
    assert prior[0].runs[-1].decision.candidates[0].reason == "risk_outside_profile"
    assert matching_snapshot(world, second) == unaffected
    clock += timedelta(seconds=1)
    if next_step == "copy":
        copy = copy_for_approval(a, current, 3)
        result = a.review(copy, *STEPS[2])
        assert result.status_code == 200, result.text
        world.tick()
        pending = matching_snapshot(world, first)
        a.accept(result.json())
        assert a.events("portfolio.catalog_reassessment_required") == [event["payload"]]
    else:
        links = [] if next_step == "empty" else [ServiceLink(TENANT, MODEL, "pending_signature", UUID(ref), 1)]
        a.links.replace(MODEL, links)
        body = catalog_snapshot(str(uuid4()), source_version=3)
        body["source_occurred_at"] = body["performance_snapshot"]["as_of"] = iso(clock)
        body["risk_snapshot"].update(risk_level="low", as_of=iso(clock))
        draft = a.advance(signed_ingest(a.http, body, uuid4().hex).json(), STEPS[:2])
        plan = treatment(a.impact(draft)) if links else {}
        if next_step == "hold":
            plan["treatment_plan"]["pending_applications"] = "hold"
        start = clock + timedelta(minutes=1)
        result = a.review(draft, *STEPS[2], effective_at=iso(start), **plan)
        assert result.status_code == 200, result.text
        batches = a.events("portfolio.catalog_reassessment_required")
        if links:
            assert len(batches) == 2 and batches[-1]["affected_application_refs"] == [ref]
            assert batches[-1]["pending_applications"] == ("hold" if next_step == "hold" else "reassess")
        else:
            assert batches == [event["payload"]]
        row = result.json()
        a.sync.acknowledge(row["id"], row["reviews"][-1]["id"])
        ack = a.call(STAFF[0], "POST", f"{BASE}/{row['id']}/sync-checks", version=row["version"], json={})
        assert ack.json()["sync_check"]["result"] == "accepted"
        assert matching_snapshot(world, first) == prior and matching_snapshot(world, second) == unaffected
        clock = start
    world.tick()
    after, other = matching_snapshot(world, first), matching_snapshot(world, second)
    assert a.public() == {MODEL: 2 if next_step == "copy" else 3}
    assert not world.failures
    if next_step == "copy":
        assert pending == prior
    if next_step != "reassess":
        assert after == prior
    if next_step != "other":
        assert other == unaffected
    if next_step in {"other", "reassess"}:
        old, new = (unaffected, other) if next_step == "other" else (prior, after)
        assert new[0].runs[:-1] == old[0].runs
        assert [len(new[i]) - len(old[i]) for i in (1, 2)] == [1, 1]
        assert new[0].runs[-1].decision.candidates[0].listing.description_version == "description-v3"
    assert world.modules["M03"].consumer.consume(event).status == "duplicate"
    world.tick()
    assert matching_snapshot(world, first) == after and matching_snapshot(world, second) == other


def copy_for_approval(a, record, number):
    draft = a.call(STAFF[0], "POST", f"{BASE}/{record['id']}/description-revisions", version=record["version"], json={
        "client_description": {"version": f"copy-v{number}", "risk_disclosure_version": record["risk_disclosure_version"],
                               "text": f"合成說明修字第 {number} 版"},
        "reason_code": "copy", "evidence_ref": "synthetic://copy"})
    assert draft.status_code == 201, draft.text
    pending = a.advance(draft.json(), STEPS[:2])
    assert pending["change_classification"] == "description_correction"
    return pending


def stop_advice(a, record):
    return pause(a, record, existing_services="stop_new_advice", follow_up_owner="合成主管",
                 contract_basis_ref="synthetic://basis", notification_plan_ref="synthetic://notice")


def resume_scheduled_copy(a, paused, starts):
    pause_id = paused["reviews"][-1]["id"]
    confirmed = a.call(STAFF[1], "POST", f"{BASE}/{paused['id']}/resume-risk-confirmations", version=paused["version"],
                       json={**binding(paused), "pause_review_id": pause_id, "reason_code": "risk_checked",
                             "evidence_ref": "synthetic://risk"})
    assert confirmed.status_code == 200, confirmed.text
    record = confirmed.json()
    response = a.call(STAFF[3], "POST", f"{BASE}/{record['id']}/resumes", version=record["version"], json={
        **binding(record), "reason_code": "ux5_resume", "evidence_ref": "synthetic://resume",
        "pause_review_id": pause_id, "research_review_id": record["reviews"][-1]["id"],
        "source_recovery_evidence_ref": "synthetic://recovery",
        "source_freshness_valid_until": (starts + timedelta(hours=1)).isoformat(),
        "policy_decision_refs": {"data_freshness": "synthetic://freshness", "display_rights": "synthetic://rights"},
        "service_impact_sha256": a.impact(record, STAFF[3])["preview_sha256"],
        "resume_scope": {"new_subscriptions": "resume", "existing_services": "keep_paused",
                         "replay_stale_signals": False},
        "resumed_service_refs": [], "excluded_service_refs": []})
    assert response.status_code == 200, response.text
    event = a.events("portfolio.catalog_resumed")[-1]
    assert event["resume_review_id"] == response.json()["reviews"][-1]["id"]
    assert datetime.fromisoformat(event["effective_at"]) == starts
    return response.json()


def verify_active(a, pending, *refs):
    return a.review(pending, *STEPS[2], service_impact_sha256=a.impact(pending)["preview_sha256"],
                    resume_scope={"new_subscriptions": "resume", "existing_services": "resume_verified",
                                  "replay_stale_signals": False}, resumed_service_refs=list(refs))


@pytest.mark.parametrize("first, bad", [(1, 2), (2, 1)])
def test_quarantine_blocks_copy_until_corrected_source_is_reviewed(assembled, first, bad):
    a = assembled
    other = a.advance(a.receive(model=OTHER_MODEL))
    paused = stop_advice(a, a.advance(a.receive(first)))
    body = catalog_snapshot(str(uuid4()), source_version=bad)
    del body["display_rights"]
    rejected = signed_ingest(a.http, body, uuid4().hex)
    assert rejected.status_code == 202 and "missing_display_rights" in rejected.json()["integrity_codes"]
    risk = a.call(STAFF[1], "POST", f"{BASE}/{paused['id']}/resume-risk-confirmations", version=paused["version"],
                  json={**binding(paused), "pause_review_id": paused["reviews"][-1]["id"],
                        "reason_code": "risk", "evidence_ref": "synthetic://risk"})
    assert (risk.status_code, risk.json()["code"]) == (409, "catalog_snapshot_quarantined")
    pending = copy_for_approval(a, paused, 2)
    before = a.repository.snapshot()
    attempt = a.review(pending, *STEPS[2], service_impact_sha256=a.impact(pending)["preview_sha256"])
    if attempt.status_code == 200:  # Exercise the original exposure through the receipt, too.
        a.accept(attempt.json())
    assert (attempt.status_code, attempt.json().get("code"), a.public()) == (
        409, "catalog_snapshot_quarantined", {OTHER_MODEL: 1})
    explicit = verify_active(a, pending, SERVICE)
    assert (explicit.status_code, explicit.json()["code"]) == (409, "catalog_snapshot_quarantined")
    check = a.call(STAFF[0], "POST", f"{BASE}/{pending['id']}/sync-checks", version=pending["version"], json={})
    assert (check.status_code, check.json()["code"]) == (409, "catalog_sync_not_applicable")
    assert a.repository.snapshot() == before  # includes reviews, versions, idempotency, audit and outbox
    ready = a.bound(paused, "resume-readiness").json()
    recovery = next(c for c in ready["conditions"] if c["condition"] == "source_recovery")
    assert recovery["reason"] == "latest_source_quarantined"
    assert recovery["source"]["record_id"] == rejected.json()["id"]
    staff = a.call(STAFF[2], "GET", f"{BASE}/{pending['id']}").json()
    assert staff["source_change"]["record_id"] == rejected.json()["id"]
    assert staff["allowed_actions"] == ["request_changes"]
    assert not a.events("portfolio.catalog_resumed")

    # Even unchanged risk and text require review of the repaired source, not the old copy.
    repaired = a.receive(3)
    assert repaired["listing_state"] == "pending_product"
    outdated = a.review(pending, *STEPS[2])
    assert (outdated.status_code, outdated.json()["code"]) == (409, "catalog_source_changed")
    current = a.advance(repaired, STEPS[:2])
    invalid = verify_active(a, current, SERVICE, ENDED)
    assert (invalid.status_code, invalid.json()["code"]) == (409, "catalog_resume_scope_invalid")
    approved = verify_active(a, current, SERVICE)
    assert approved.status_code == 200, approved.text
    listing = approved.json()
    before = a.repository.snapshot()
    unknown = a.call(STAFF[0], "POST", f"{BASE}/{listing['id']}/sync-checks", version=listing["version"], json={})
    assert unknown.json()["sync_check"] == {"result": "unknown", "reason": "no_receipt"}
    assert a.repository.snapshot() == before and a.public() == {OTHER_MODEL: 1}
    visible = a.accept(listing)
    assert visible["description_version"] == "description-v3" and a.public() == {MODEL: 3, OTHER_MODEL: 1}
    assert a.get(other) == other
    resumed, = a.events("portfolio.catalog_resumed")
    assert resumed["snapshot_version"] == 3 and resumed["resumed_service_refs"] == [SERVICE]
    assert [s["service_ref"] for s in resumed["non_resumable_services"]] == [ENDED]
    assert resumed["replay_stale_signals"] is False and resumed["withheld_delivery_refs"] == [DELIVERY]


@pytest.mark.parametrize("copy", [False, True], ids=["pending-original", "live-copy"])
def test_repaired_source_supersedes_unpaused_review(assembled, copy):
    a = assembled
    first = a.advance(a.receive(), STEPS if copy else STEPS[:2])
    bad = catalog_snapshot(str(uuid4()), source_version=2)
    del bad["display_rights"]
    quarantined = signed_ingest(a.http, bad, uuid4().hex)
    assert quarantined.status_code == 202 and quarantined.json()["listing_state"] == "quarantined"
    pending = copy_for_approval(a, first, 2) if copy else first
    blocked = a.review(pending, *STEPS[2])
    assert (blocked.status_code, blocked.json().get("code")) == (409, "catalog_snapshot_quarantined")

    # The supplier restores the original rights and text. The repaired receipt still needs review.
    repaired = catalog_snapshot(str(uuid4()), source_version=3)
    repaired["client_description"]["version"] = "description-v1"
    receipt = signed_ingest(a.http, repaired, uuid4().hex)
    assert receipt.status_code == 202 and receipt.json()["listing_state"] == "pending_product"
    before = a.repository.snapshot()
    outdated = a.review(pending, *STEPS[2])
    assert (outdated.status_code, outdated.json().get("code")) == (409, "catalog_source_changed")
    assert a.repository.snapshot() == before
    staff = a.call(STAFF[2], "GET", f"{BASE}/{pending['id']}").json()
    assert staff["source_change"]["record_id"] == receipt.json()["id"]
    assert staff["allowed_actions"] == (["request_changes"] if copy else ["request_changes", "pause"])
    assert a.public() == ({MODEL: 1} if copy else {})
    assert a.advance(receipt.json())["snapshot_version"] == 3
    assert a.public() == {MODEL: 3}
    assert not a.events("portfolio.catalog_reassessment_required")


@pytest.mark.parametrize("handling", ["stop_new_advice", "manual_review"])
def test_copy_inherits_restriction_and_owner_across_three_approvals(assembled, handling):
    a = assembled
    other = a.advance(a.receive(model=OTHER_MODEL))
    first = a.advance(a.receive())
    current = stop_advice(a, first) if handling == "stop_new_advice" else pause(a, first, follow_up_owner="合成主管")
    observed = []
    for number in (2, 3, 4):
        pending = copy_for_approval(a, current, number)
        fields = {"service_impact_sha256": a.impact(pending)["preview_sha256"]} if number == 2 else {}
        approved = a.review(pending, *STEPS[2], **fields)
        assert approved.status_code == 200, approved.text
        current = a.accept(approved.json())
        limit = current["service_restriction"]
        observed.append((limit["new_subscriptions"], limit["existing_services"], limit["follow_up_owner"]))
    resumed, = a.events("portfolio.catalog_resumed")
    assert resumed["resume_scope"]["existing_services"] == "keep_paused" and resumed["resumed_service_refs"] == []
    assert a.events("portfolio.catalog_reassessment_required") == [] and a.get(other) == other
    assert observed == [("open", handling, "合成主管")] * 3


def test_verified_reopening_and_new_plan_after_copy(assembled):
    a = assembled
    paused = stop_advice(a, a.advance(a.receive()))
    approved = verify_active(a, copy_for_approval(a, paused, 2), SERVICE)
    assert approved.status_code == 200
    current = a.accept(approved.json())
    assert current["service_restriction"]["existing_services"] == "keep_active"
    assert current["service_restriction"]["follow_up_owner"] is None
    risk = a.advance(a.receive(2, risk="high"), STEPS[:2])
    plan = a.review(risk, *STEPS[2], **treatment(a.impact(risk)))
    assert plan.status_code == 200, plan.text
    current = a.accept(plan.json())
    for number in (3, 4):
        current = a.advance(copy_for_approval(a, current, number), STEPS[2:])
        assert current["service_restriction"]["existing_services"] == "manual_review"
    handoff, = a.events("portfolio.catalog_reassessment_required")
    assert handoff["affected_service_refs"] == [SERVICE] and handoff["affected_application_refs"] == [APPLICATION]
    resumed, = a.events("portfolio.catalog_resumed")
    assert resumed["resumed_service_refs"] == [SERVICE]


@pytest.mark.parametrize("kind", ["copy", "source"])
@pytest.mark.parametrize("explicit", [False, True], ids=["default", "verified"])
def test_pre_pause_research_cannot_reopen_a_listing(assembled, kind, explicit):
    a = assembled
    first = a.advance(a.receive())
    pending = (copy_for_approval(a, first, 2) if kind == "copy"
               else a.advance(a.receive(2, risk="high"), STEPS[:2]))
    paused = stop_advice(a, first)
    readiness = a.bound(paused, "resume-readiness").json()
    research, = [row for row in readiness["conditions"] if row["condition"] == "research_review"]
    assert (research["status"], research["reason"]) == ("unmet", "review_predates_pause")
    assert research["review"]["id"] == pending["reviews"][-1]["id"]

    def approve(draft):
        impact = a.impact(draft)
        fields = treatment(impact) if kind == "source" else {"service_impact_sha256": impact["preview_sha256"]}
        if explicit:
            fields.update(resume_scope={"new_subscriptions": "resume", "existing_services": "resume_verified",
                                        "replay_stale_signals": False}, resumed_service_refs=[SERVICE])
        return a.review(draft, *STEPS[2], **fields)

    before = a.repository.snapshot()
    refused = approve(pending)
    assert (refused.status_code, refused.json().get("code")) == (409, "catalog_resume_conditions_unmet")
    assert a.repository.snapshot() == before and not a.public()
    assert a.events("portfolio.catalog_resumed") == []
    detail = a.call(STAFF[2], "GET", f"{BASE}/{pending['id']}").json()
    assert detail["allowed_actions"] == ["request_changes"]
    assert detail["service_restriction"] == paused["service_restriction"]
    for path in (BASE, f"{BASE}/{pending['id']}/history"):
        rows = a.call(STAFF[2], "GET", path).json()["items"]
        assert next(row for row in rows if row["id"] == pending["id"]) == detail
    assert a.review(pending, STAFF[2], "research_verified").status_code == 403
    assert a.review(pending, *STEPS[2]).status_code == 409
    if not explicit:
        returned = a.review(pending, STAFF[2], "request_changes", note="請重新確認暫停後的風險")
        assert returned.status_code == 200 and returned.json()["listing_state"] == "changes_requested"
        assert not a.public() and not a.events("portfolio.catalog_resumed")
        return

    actions = a.call(STAFF[1], "GET", f"{BASE}/{pending['id']}").json()["allowed_actions"]
    assert "research_verified" in actions
    reviewed = a.advance(pending, STEPS[1:2])
    assert reviewed["reviews"][:-1] == pending["reviews"]
    assert a.review(reviewed, *STEPS[1]).status_code == 409
    assert a.review(pending, *STEPS[2]).status_code == 412
    assert not a.public()
    if kind == "source":
        missing_plan = a.review(reviewed, *STEPS[2])
        assert missing_plan.json()["code"] == "catalog_treatment_plan_required"
    approved = approve(reviewed)
    assert approved.status_code == 200, approved.text
    assert not a.public()
    a.accept(approved.json())
    assert a.public() == {MODEL: pending["snapshot_version"]}
    resumed, = a.events("portfolio.catalog_resumed")
    assert resumed["research_review_id"] == reviewed["reviews"][-1]["id"]
    assert resumed["pause_review_id"] == paused["reviews"][-1]["id"]
    assert resumed["resumed_service_refs"] == [SERVICE]
    assert len(a.events("portfolio.catalog_reassessment_required")) == int(kind == "source")

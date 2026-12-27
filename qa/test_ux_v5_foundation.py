"""Verify shell projections and the source contracts consumed by the built App."""
import importlib.util
import json
import posixpath
import re
import subprocess
from functools import cache
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from qa.test_ux_v4_research import CandidateReady, CandidateSeeder, auth, make_case, platform as research_platform
from longhao_platform.synthetic_seed import publish_research
from qa.test_ux_v4_shell import read
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY

from qa.test_ux_v4_catalog import catalog_snapshot, client as catalog_client, ingest, review
from qa.test_ux_v4_finance import platform as finance_platform, refund_body
from longhao_platform.work_items import DEFAULT_SOURCES


def test_waiting_delivery_keeps_request_and_never_invents_a_query_time():
    source = DEFAULT_SOURCES["M09"]
    row = {"id": "synthetic-request", "tenant_id": "synthetic", "state": "queued",
           "updated_at": "2026-12-12T00:00:00Z", "provider_message_ref": None}
    item, = source.project({"items": [row]})
    assert item.correlation_reference == row["id"]
    assert item.status == "waiting_external"
    assert item.public_view().get("last_query_at") is None
    assert item.open_path == "/deliveries?delivery=synthetic-request"


def test_assignee_projection_distinguishes_owner_from_unassigned_label():
    source = DEFAULT_SOURCES["M13"]
    record = {"id": "case", "tenant_id": "synthetic", "assignee_id": "owner"}
    item, = source.project({"items": [record]})
    assert item.public_view("owner")["assigned_to_other"] is False
    other = item.public_view("viewer")
    assert other["assigned_to_other"] is True and other["assignee"] == "owner"
    assert "assigned_actor_id" not in other and "tenant_id" not in other
    record.pop("assignee_id")
    unassigned, = source.project({"items": [record]})
    assert "assigned_to_other" not in unassigned.public_view("viewer")


def test_staff_home_and_authoritative_read_boundaries():
    from fastapi.testclient import TestClient
    from longhao_platform.app import PlatformRuntime
    from longhao_platform.http import create_app
    from longhao_platform.synthetic_identities import PERSONAS_BY_KEY

    with TestClient(create_app(PlatformRuntime.bootstrap())) as client:
        def status(actor, path):
            headers = {"Authorization": PERSONAS_BY_KEY[actor].authorization}
            return client.get("/api/v1/" + path, headers=headers).status_code

        for actor, source in [
            ("product-operator", "catalog/portfolios"), ("hr-supervisor", "people/staff"),
            ("audit-finance-owner", "audit/workspace"), ("compliance-supervisor", "catalog/portfolios"),
            ("marketing", "compliance/materials"), ("analyst", "research-candidates"),
        ]:
            assert status(actor, source) == 200
            assert status(actor, "work-items") == 200, actor
            assert status(actor, "aml/cases") == 403
        assert status("analyst", "catalog/portfolios") == 403
        assert status("member-a", "work-items") == 403


def test_reconciliation_projection_keeps_each_source_id():
    rows = [{"id": key, "tenant_id": "synthetic"} for key in ("first", "next")]
    items = DEFAULT_SOURCES["M14"].project({"items": rows})
    assert [item.open_path for item in items] == [
        "/finance/reconciliation?item=first", "/finance/reconciliation?item=next",
    ]


def test_checker_opens_the_projected_source_and_only_gets_human_approval(finance_platform):
    demo, seed = finance_platform

    def read(path):
        return demo.call("finance-checker", "GET", path).body

    rows = [row for row in read("/work-items")["items"] if row["work_item_id"].startswith("finance-reconciliation:")]
    assert rows
    for row in rows:
        route = urlsplit(row["open_path"])
        assert route.path == "/finance/reconciliation"
        item_id, = parse_qs(route.query)["item"]
        assert row["work_item_id"] == "finance-reconciliation:" + item_id
        source = read(f"/finance/reconciliation-items/{item_id}/source")
        assert source["item"]["id"] == item_id

    entry = seed["customers"][0]
    trace = read(f"/finance/payments/{entry['payment_id']}/trace")
    body = refund_body(demo, entry, 90, recognition=trace["recognitions"][0]["recognition_id"], earned=90)
    preview = demo.call("finance-operator", "POST", "/finance/refunds/preview", body).body
    refund = demo.call("finance-operator", "POST", "/finance/refunds",
                       {**body, "preview_sha256": preview["preview_sha256"]}).body
    path = f"/finance/refunds/{refund['id']}/impact"
    impact = read(path)
    assert impact["refund"]["allowed_actions"] == ["approve_refund"]
    assert impact["source"]["payment_id"] == impact["refund"]["original_payment_id"] == entry["payment_id"]
    assert demo.call("finance-operator", "GET", path).body["refund"]["allowed_actions"] == []


def test_catalog_stale_request_changes_is_still_permitted_after_product_review(catalog_client):
    snapshot = catalog_snapshot("00000000-0000-0000-0000-000000000501", source_version=1)
    record_id = ingest(catalog_client, snapshot, "catalog-v1").json()["id"]

    def current():
        return catalog_client.get(f"/api/v1/catalog/portfolios/{record_id}", headers={
            "Authorization": "Bearer synthetic-research-supervisor",
        }).json()

    before = current()
    assert before["version"] == 1 and "request_changes" in before["allowed_actions"]
    assert review(catalog_client, record_id, 1, "product-operator", "product_verified", "product-v1").status_code == 200
    assert review(catalog_client, record_id, 1, "research-supervisor", "request_changes", "stale").status_code == 412
    now = current()
    assert now["version"] == 2 and "request_changes" in now["allowed_actions"]
    assert review(catalog_client, record_id, 2, "research-supervisor", "request_changes", "fresh").status_code == 200


def test_decision_and_pool_workbench_read_boundaries(monkeypatch):
    from uuid import uuid4
    from fastapi.testclient import TestClient
    from longhao_platform.app import PlatformRuntime
    from longhao_platform.contracts import PlatformConfig
    from longhao_platform.http import create_app
    from longhao_platform.synthetic_identities import SYNTHETIC_TENANT_ID
    from qa.test_ux_v4_shell import auth, read, seed_company_pool

    monkeypatch.setenv("LONGHAO_DECISION_SQLITE_PATH", ":memory:")
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"))
    with TestClient(create_app(runtime)) as client:
        def status(actor, path):
            return client.get("/api/v1/" + path, headers=auth(actor)).status_code

        assert status("research-supervisor", "research-candidates") == 403
        assert status("marketing", "decision-cases") == 403
        for actor in ("analyst", "analyst-reviewer", "research-supervisor"):
            if actor != "research-supervisor":
                assert status(actor, "research-candidates") == 200
            cases = read(client, actor, "/api/v1/decision-cases")["items"]
            path = "/api/v1/decision-cases/" + cases[1]["id"]
            detail = read(client, actor, path)
            assert detail["id"] == cases[1]["id"]
            assert status("marketing", path.removeprefix("/api/v1/")) == 403
            assert status(actor, f"decision-cases/{uuid4()}") == 404

        customer, foreign = uuid4(), uuid4()
        seed_company_pool(runtime, SYNTHETIC_TENANT_ID, customer)
        seed_company_pool(runtime, uuid4(), foreign)
        for actor in ("sales", "sales-supervisor", "marketing"):
            rows = read(client, actor, "/api/v1/crm/worklists")["items"]
            source, = [row for row in rows if row["customer_id"] == str(customer)]
            assert source["worklist"] == "company_pool"
            items = read(client, actor)["items"]
            assert str(foreign) not in str(items)
            item, = [row for row in items if row["work_item_id"] == "crm:" + source["id"]]
            pool = status(actor, "ownership/company-pool?limit=50")
            policy = status(actor, "ownership/company-pool-policies/current")
            # No approved policy in this fixture. Only the supervisor reaches the lookup.
            assert policy == (404 if actor == "sales-supervisor" else 403)
            if actor == "marketing":
                assert source["allowed_actions"] == [] and pool == 403
                assert item["open_path"] == "/crm/worklists"
                assert "唯讀" in item["title"] and "call" not in item["next_step"]
            else:
                assert pool == 200 and item["open_path"] == "/ownership/pool"
                assert "set_next_action" in source["allowed_actions"]
        assert status("analyst", "crm/worklists") == 403
        assert str(customer) not in str(read(client, "analyst")["items"])


def test_crm_suppression_overrides_scheduling_permission(monkeypatch):
    from uuid import uuid4
    from fastapi.testclient import TestClient
    from longhao_platform.app import PlatformRuntime
    from longhao_platform.contracts import PlatformConfig
    from longhao_platform.http import create_app
    from longhao_platform.synthetic_identities import SYNTHETIC_TENANT_ID
    from longhao_platform.synthetic_seed import Seeder
    from longhao_platform.synthetic_world import existing_world
    from qa.test_ux_v4_shell import read, seed_company_pool
    monkeypatch.setenv("LONGHAO_DECISION_SQLITE_PATH", ":memory:")

    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"))
    with TestClient(create_app(runtime)) as client:
        customer = uuid4()
        seed_company_pool(runtime, SYNTHETIC_TENANT_ID, customer)
        seed = Seeder(client, existing_world(runtime))

        def pool(actor):
            source, = [row for row in read(client, actor, "/api/v1/crm/worklists")["items"]
                       if row["customer_id"] == str(customer)]
            item, = [row for row in read(client, actor)["items"] if row["work_item_id"] == "crm:" + source["id"]]
            return source, item

        actors = ("sales", "sales-supervisor", "marketing")
        for actor in actors:
            source, item = pool(actor)
            assert not source["suppression_applied"]
            assert (item["next_step"] == "call") == (actor != "marketing")
        seed.call("sales-supervisor", "POST", "/crm/suppressions", {
            "customer_id": str(customer), "scope": "sales_contact", "reason_category": "opt_out",
            "reason_ref": seed.asset("synthetic opt-out").asset_id, "expires_at": None,
        }, expect=(201,))
        for actor in actors:
            source, item = pool(actor)
            assert source["suppression_applied"] and source["state"] == "suppressed"
            assert source["action_type"] == "call"
            assert ("set_next_action" in source["allowed_actions"]) == (actor != "marketing")
            assert item["status"] == "blocked"
            assert "call" not in str(item) and "opt_out" not in str(item)
            assert "停止主動聯絡" in item["next_step"] and "解除" in item["next_step"]
            assert item["open_path"] == ("/crm/worklists" if actor == "marketing" else "/ownership/pool")


def test_crm_outreach_and_necessary_service_under_suppression():
    def project(**overrides):
        row = {"id": "task", "tenant_id": "tenant", "worklist": "renewal", "action_type": "renewal_offer",
               "state": "open", "opportunity_id": "opportunity", "reason_codes": ["private_reason"], **overrides}
        item, = DEFAULT_SOURCES["M10"].project({"items": [row]})
        return item

    assert project().next_step == "renewal_offer"
    for item in (project(state="suppressed"), project(suppression_applied=True)):
        assert item.status == "blocked" and item.open_path == "/crm/opportunities/opportunity"
        assert "renewal_offer" not in item.title and "停止主動聯絡" in item.next_step
        assert "private_reason" not in item.reason
    service = project(state="suppressed", suppression_applied=True, action_type="resolve_issue", worklist="retention")
    assert service.status == "in_progress" and service.next_step == "resolve_issue"


def test_pool_customer_across_authorized_pages(monkeypatch):
    from datetime import timedelta
    from urllib.parse import urlencode
    from fastapi.testclient import TestClient
    from longhao_platform.app import PlatformRuntime
    from longhao_platform.contracts import PlatformConfig
    from longhao_platform.http import create_app
    from longhao_platform.synthetic_seed import Seeder, assign_owner
    from longhao_platform.synthetic_world import existing_world
    from modules.customer_identity_application.ports import VerifiedIdentity
    from qa.test_ux_v4_shell import read

    monkeypatch.setenv("LONGHAO_DECISION_SQLITE_PATH", ":memory:")
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"))
    with TestClient(create_app(runtime)) as client:
        s = Seeder(client, existing_world(runtime))
        policies = "/ownership/company-pool-policies"
        proposed = s.call("sales-supervisor", "POST", policies, {"lapse_days": 7, "departure_immediate": True})
        s.call("sales-supervisor-2", "POST", f"{policies}/{proposed.body['id']}/approval",
               {"decision": "approve"}, etag=proposed.etag)
        for index in range(51):
            name = f"合成名單{index}"
            proof = s.asset(name)
            s.service("M01", "identity_provider").register(proof.asset_id, VerifiedIdentity(
                "legendflow", f"synthetic:pool-{index}", "https://legendflow.example.invalid", "longhao-ops",
                s.now, s.now + timedelta(days=30), "aal2", name, f"pool-{index}@example.invalid", f"+886900000{index:03}",
            ))
            customer = s.call("cms-operator", "POST", "/customers", {
                "external_system": "legendflow", "verified_identity_proof_ref": proof.asset_id,
                "display_name": name, "marketing_source_ref": "campaign:synthetic-2026q4",
            }, expect=(201,)).body["id"]
            assignment = assign_owner(s, customer, "sales")
            s.call("sales-supervisor", "POST", f"/ownership/assignments/{assignment}/release",
                   {"reason_code": "handoff"}, etag='"1"', expect=(201,))
        s.world.relay()
        assert not s.world.failures
        for actor in ("sales", "sales-supervisor"):
            path = "/api/v1/ownership/company-pool?limit=50"
            first = read(client, actor, path)
            second = read(client, actor, path + "&" + urlencode({"cursor": first["next_cursor"], "as_of": first["as_of"]}))
            assert second["as_of"] == first["as_of"] and len(second["items"]) == 1
            rows = [row for row in read(client, actor)["items"] if row["work_type"] == "company_pool"]
            assert len(rows) == 51
            for page in (second, first):
                target = page["items"][0]["customer_id"]
                work, = [row for row in rows if row["subject"] == f"客戶：{target}"]
                assert work["pool_customer_id"] == target and work["open_path"] == "/ownership/pool"

        entry = second["items"][0]
        assert not entry["allowed_actions"]  # supervisor
        path = f"/ownership/pool-entries/{entry['id']}/claim"
        version = f'"{entry["version"]}"'
        body = {"salesperson_id": s.actor("sales"), "first_contact_due_at": "2027-01-02T10:30:00+08:00",
                "reason_code": "pool_claim"}
        s.call("sales", "POST", path, {**body, "first_contact_due_at": "2027-01-02T10:30"}, etag=version, expect=(422,))
        s.call("sales", "POST", path, {**body, "salesperson_id": s.actor("sales-supervisor")}, etag=version, expect=(403,))
        s.call("sales-supervisor", "POST", path, body, etag=version, expect=(403,))
        s.call("sales", "POST", path, body, etag=version, expect=(201,))
        rows = read(client, "sales", "/api/v1/ownership/company-pool?limit=100")["items"]
        claimed, = [row for row in rows if row["id"] == entry["id"]]
        assert claimed["state"] == "claimed" and claimed["claimed_by"] == s.actor("sales")
        assert not claimed["allowed_actions"]
        s.call("sales", "POST", path, body, etag=f'"{claimed["version"]}"', expect=(409,))


def test_aml_work_tracks_case_actions_and_grants(monkeypatch):
    from dataclasses import replace
    from datetime import timedelta
    from fastapi.testclient import TestClient
    from longhao_platform.app import PlatformRuntime
    from longhao_platform.contracts import PlatformConfig
    from longhao_platform.http import create_app
    from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
    from longhao_platform.synthetic_seed import Seeder, onboard_customer, seed_configuration
    from longhao_platform.synthetic_world import existing_world
    from modules.aml_cft.domain import ActorContext
    from qa.test_ux_v4_aml import TwoTenantAuthenticator, auth, case_action, decision, post_callback

    class MakerAuthenticator(TwoTenantAuthenticator):
        _principals = {**TwoTenantAuthenticator._principals, "Bearer synthetic-maker": replace(
            PERSONAS_BY_KEY["aml-officer"].principal(), roles=frozenset({"aml_officer", "aml_supervisor"}))}

    monkeypatch.setenv("LONGHAO_DECISION_SQLITE_PATH", ":memory:")
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"), authenticator=MakerAuthenticator())
    with TestClient(create_app(runtime)) as client:
        s = Seeder(client, existing_world(runtime))
        review = onboard_customer(s, seed_configuration(s), "member-b", "合成調查乙", "+886900000102",
                                  stop_after="screening")
        hit = post_callback(s, review["screening_id"], "possible_match")
        case, = s.call("aml-officer", "GET", "/aml/cases").body["items"]
        path = "/aml/cases/" + case["id"]

        def work(headers):
            response = client.get("/api/v1/work-items", headers=headers)
            assert response.status_code == 200
            return [row for row in response.json()["items"] if row["work_item_id"].startswith("aml:")]

        assert not work(auth("internal-auditor"))
        assert not work(auth("aml-supervisor", other_tenant=True))
        s.service("M04", "service").grant_case_read(
            ActorContext(s.world.tenant_id, s.actor("aml-supervisor"), frozenset({"aml_supervisor"})),
            case["id"], s.actor("internal-auditor"), reason_code="synthetic_review", expires_at=s.now + timedelta(hours=1),
        )
        projected = {}
        for actor, actions, step in (
            ("aml-officer", ["add_aml_case_action"], "調查"),
            ("internal-auditor", [], "唯讀"),
            ("aml-supervisor", ["decide_aml_case"], "核決"),
        ):
            source, = s.call(actor, "GET", "/aml/cases").body["items"]
            assert source["allowed_actions"] == actions == s.call(actor, "GET", path).body["allowed_actions"]
            row, = work(auth(actor))
            projected[actor] = (row["status"], step in row["next_step"])
            assert row["open_path"] == path
            assert all(raw not in str(row) for raw in (hit.asset_id, review["customer_id"], "possible_match"))

        assert projected == {
            "aml-officer": ("in_progress", True), "internal-auditor": ("waiting_person", True),
            "aml-supervisor": ("ready_for_decision", True),
        }
        note = s.asset("synthetic investigation", classification="aml_restricted")
        maker = {"Authorization": "Bearer synthetic-maker"}
        assert work(maker)[0]["status"] == "ready_for_decision"
        escalated = case_action(s, case["id"], s.call("aml-officer", "GET", path).etag, "escalate", note.asset_id)
        assert work(maker)[0]["status"] == "in_progress"
        decision(s, case["id"], escalated.etag, "approve", note.asset_id)
        closed, = work(auth("aml-supervisor"))
        assert closed["status"] == "completed" and "結案" in closed["next_step"]


def test_crm_unlinked_work_identity_across_authorized_pages(monkeypatch):
    from datetime import timedelta
    from urllib.parse import urlencode
    from uuid import uuid4
    from fastapi.testclient import TestClient
    from longhao_platform.app import PlatformRuntime
    from longhao_platform.contracts import PlatformConfig
    from longhao_platform.http import create_app
    from longhao_platform.synthetic_identities import SYNTHETIC_TENANT_ID
    from longhao_platform.synthetic_seed import Seeder
    from longhao_platform.synthetic_world import existing_world
    from qa.test_ux_v4_shell import read

    monkeypatch.setenv("LONGHAO_DECISION_SQLITE_PATH", ":memory:")
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"))
    with TestClient(create_app(runtime)) as client:
        world = existing_world(runtime)
        service = world.service("M10", "service")
        now = Seeder(client, world).now

        def seed(state):
            for _ in range(51):
                service.record_kyc_refresh_required(
                    state, str(SYNTHETIC_TENANT_ID), str(uuid4()), str(uuid4()), now + timedelta(days=2), now,
                )

        world.modules["M10"].repository.atomic(seed)
        for actor in ("sales", "sales-supervisor"):
            path = "/api/v1/crm/worklists?limit=50"
            first = read(client, actor, path)
            second = read(client, actor, path + "&" + urlencode({"cursor": first["next_cursor"], "as_of": first["as_of"]}))
            assert second["as_of"] == first["as_of"] and len(second["items"]) == 1
            work = {row["work_item_id"]: row for row in read(client, actor)["items"]}
            for source in first["items"] + second["items"]:
                assert source["opportunity_id"] is None
                assert work["crm:" + source["id"]]["open_path"] == "/crm/worklists"


def research_work(client, actor, candidate):
    return next(row for row in read(client, actor)["items"] if row["work_item_id"] == f"research:{candidate}")


@pytest.mark.parametrize("reject", [False, True])
def test_research_assignment_tracks_authorized_case_and_reassignment(research_platform, reject):
    client, world = research_platform
    path, case, candidate, _ = make_case(client, world)
    if reject:
        endpoint = f"/api/v1/research-candidates/{candidate}"
        response = client.post(endpoint + "/rejection", headers={
            **auth("analyst-reviewer"), "If-Match": '"2"', "Idempotency-Key": "reject:assigned",
        }, json={"reason_code": "analyst_rejected"})
        assert response.status_code == 200
        world.tick()
        world.tick()
        terminal = read(client, "analyst-reviewer", endpoint)
        assert terminal["state"] == "rejected" and terminal["allowed_actions"] == []
    for owner, other in [("analyst", "analyst-2"), ("analyst-2", "analyst")]:
        current = client.get(path, headers=auth(owner))
        if owner == "analyst-2":
            response = client.post(path + "/assignment", headers={
                **auth("research-supervisor"), "If-Match": current.headers["etag"], "Idempotency-Key": f"move:{case}",
            }, json={"assignee_id": str(PERSONAS_BY_KEY[owner].id), "reason_code": "synthetic_move"})
            assert response.status_code == 200
        for actor in (owner, other):
            source = read(client, actor, path)
            assert source["candidate_id"] == candidate and source["state"] == "assigned"
            assert source["assignee_id"] == str(PERSONAS_BY_KEY[owner].id)
            assert ("open_servant_conversation" in source["allowed_actions"]) == (actor == owner)
        if reject:
            assert all(item["work_item_id"] != f"research:{candidate}" for item in read(client, other)["items"])
        else:
            peer = research_work(client, other, candidate)
            assert peer["status"] == "waiting_person"
            assert peer["assignee"] == "覆核資訊未提供"
            assert "review_case_id" not in peer and "assigned_to_other" not in peer
            assert "覆核狀態" not in peer["reason"]
            assert peer["open_path"] == f"/research/candidates/{candidate}"
        reviewer_status = "waiting_person" if reject else "ready_for_decision"
        for actor, status in [(owner, "in_progress"), ("analyst-reviewer", reviewer_status)]:
            row = research_work(client, actor, candidate)
            assert row["assignee"] == str(PERSONAS_BY_KEY[owner].id)
            assert row["assigned_to_other"] is (actor != owner)
            assert row["status"] == status
            if reject:
                assert "候選已拒絕" in row["reason"]
            assert row["review_case_id"] == case
            assert row["open_path"] == f"/research/candidates/{candidate}"

    if reject:
        source = read(client, owner, path)
        conversation = client.post(path + "/conversations", headers={
            **auth(owner), "If-Match": f'"{source["version"]}"', "Idempotency-Key": "open:after-rejection",
        }, json={"candidate_id": candidate, "artifact_ref": source["current_artifact_ref"],
                 "existing_conversation_ref": None, "allowed_evidence_refs": terminal["evidence_bundle_refs"],
                 "purpose": "review"})
        assert conversation.status_code == 201, conversation.text
        active = research_work(client, owner, candidate)
        assert active["status"] == "in_progress" and "under_review" in active["reason"]
        assert not world.failures


def test_research_received_decision_requires_source_permission(research_platform):
    class Received(CandidateSeeder):
        def call(self, persona, method, path, body=None, **kwargs):
            if path.endswith("/validation"):
                raise CandidateReady()
            return super().call(persona, method, path, body, **kwargs)

    client, world = research_platform
    with pytest.raises(CandidateReady):
        publish_research(Received(client, world), instrument="2317")
    for actor in ("analyst", "analyst-2", "analyst-reviewer"):
        candidate, = read(client, actor, "/api/v1/research-candidates")["items"]
        assert candidate["state"] == "received" and candidate["review_case_id"] is None
        decide = actor == "analyst-reviewer"
        assert ("reject_research_candidate" in candidate["allowed_actions"]) == decide
        row = research_work(client, actor, candidate["id"])
        assert row["status"] == ("ready_for_decision" if decide else "waiting_person")
        assert "assigned_to_other" not in row and "review_case_id" not in row
    path = f"/api/v1/research-candidates/{candidate['id']}/rejection"
    for actor, expected in [("analyst", 403), ("analyst-reviewer", 200)]:
        result = client.post(path, headers={
            **auth(actor), "If-Match": f'"{candidate["version"]}"', "Idempotency-Key": f"reject:{actor}",
        }, json={"reason_code": "analyst_rejected"})
        assert result.status_code == expected
    stale = client.post(path, headers={
        **auth("analyst-reviewer"), "If-Match": '"1"', "Idempotency-Key": "reject:second-window",
    }, json={"reason_code": "analyst_rejected"})
    assert stale.status_code == 412 and stale.json()["code"] == "stale_version"
    terminal = read(client, "analyst-reviewer", path.removesuffix("/rejection"))
    assert terminal["state"] == "rejected" and terminal["version"] == 2
    assert terminal["allowed_actions"] == []
    assert terminal["updated_at"] == result.json()["updated_at"]
    assert terminal["evidence_bundle_refs"] == candidate["evidence_bundle_refs"]
    assert terminal["artifact_ref"] == candidate["artifact_ref"]
    for reader in ("analyst-reviewer", "analyst"):
        listed, = read(client, reader, "/api/v1/research-candidates")["items"]
        detail = read(client, reader, path.removesuffix("/rejection"))
        for current in (listed, detail):
            assert current["id"] == terminal["id"] and current["version"] == 2
            assert current["state"] == "rejected" and current["allowed_actions"] == []
    assert not any(row["work_item_id"] == f"research:{candidate['id']}"
                   for row in read(client, "analyst-reviewer")["items"])


@pytest.mark.parametrize("state", ["accepted", "quarantined"])
def test_research_join_requires_both_authorized_sources_and_exact_references(state):
    from fastapi import APIRouter, Request
    from fastapi.responses import JSONResponse
    from fastapi.testclient import TestClient
    from longhao_platform.app import PlatformRuntime
    from longhao_platform.http import create_app
    from longhao_platform.synthetic_identities import SYNTHETIC_TENANT_ID

    runtime = PlatformRuntime.bootstrap(discover_modules=False)
    router = APIRouter()
    tenant = str(SYNTHETIC_TENANT_ID)
    candidate = dict(id="c1", tenant_id=tenant, state=state, review_case_id="r1", allowed_actions=[])
    case = dict(id="r1", tenant_id=tenant, candidate_id="c1", state="assigned",
                assignee_id="other-actor", allowed_actions=[])
    status = 200
    page = []

    @router.get("/research-candidates")
    def candidates():
        return {"items": [candidate, dict(candidate, tenant_id="foreign", id="hidden")]}

    @router.get("/review-cases")
    def reviews(request: Request):
        assert runtime.authenticator.authenticate(request).actor_id == PERSONAS_BY_KEY["analyst"].id
        if not request.query_params:
            return {"items": [dict(case, id="wrong"), dict(case, candidate_id="wrong"),
                              dict(case, tenant_id="foreign")], "next_cursor": "next", "as_of": "snapshot"}
        assert dict(request.query_params) == {"cursor": "next", "as_of": "snapshot"}
        return JSONResponse({"items": page}, status_code=status)

    runtime.include_router(router)
    runtime.register_work_item_source(DEFAULT_SOURCES["M05"])
    with TestClient(create_app(runtime)) as client:
        for status in (200, 403, 404):
            row, = read(client, "analyst")["items"]
            assert row["open_path"] == "/research/candidates/c1"
            assert "assigned_to_other" not in row and "review_case_id" not in row
            assert row["status"] == "waiting_person" and "other-actor" not in str(row)
        status = 503
        assert client.get("/api/v1/work-items", headers=auth("analyst")).status_code == 503
        status = 200
        page[:] = [dict(case, state="queued", assignee_id=None)]
        row = research_work(client, "analyst", "c1")
        assert row["review_case_id"] == "r1" and "assigned_to_other" not in row
        assert row["assignee"] == "待研究指派" and row["status"] == "waiting_person"
        for stage in ("signed", "rejected"):
            page[:] = [dict(case, state=stage)]
            row = research_work(client, "analyst", "c1")
            assert row["status"] == "completed" and "assigned_to_other" not in row
        page[:] = [case]
        row = research_work(client, "analyst", "c1")
        assert row["assigned_to_other"] and row["review_case_id"] == "r1"
        candidate.update(state="rejected", allowed_actions=["reject_research_candidate"])
        for status in (403, 404):
            assert read(client, "analyst")["items"] == []
        status = 200
        for page in ([], [dict(case, state="signed")], [dict(case, state="rejected")], [dict(case, state="closed")]):
            assert read(client, "analyst")["items"] == []
        page = [case]
        assert research_work(client, "analyst", "c1")["status"] == "waiting_person"
        candidate["review_case_id"] = None
        assert read(client, "analyst")["items"] == []


@pytest.mark.parametrize("race", [False, True])
def test_research_self_assignment_uses_queued_version(research_platform, monkeypatch, race):
    from dataclasses import replace
    from longhao_platform.app import SyntheticAuthenticator
    from longhao_platform.synthetic_world import latest_event

    client, world = research_platform
    with pytest.raises(CandidateReady):
        publish_research(CandidateSeeder(client, world), instrument="2330")
    case = latest_event(world, "research.candidate_validated")["payload"]["review_case_id"]
    path = f"/api/v1/review-cases/{case}"
    actor = PERSONAS_BY_KEY["analyst"].principal()

    class SupervisorAnalyst(SyntheticAuthenticator):
        def authenticate(self, request):
            if request.headers.get("authorization") == "qa-supervising-analyst":
                return replace(actor, roles=actor.roles | {"research_supervisor"})
            return super().authenticate(request)

    monkeypatch.setattr(client.app.state.runtime, "authenticator", SupervisorAnalyst())
    headers = {"Authorization": "qa-supervising-analyst"}
    queued = client.get(path, headers=headers)
    assert queued.json()["assignee_id"] is None and queued.headers["etag"] == '"1"'
    assert "assign_review_case" in queued.json()["allowed_actions"]
    other = str(PERSONAS_BY_KEY["analyst-2"].id)
    if race:
        assigned = client.post(path + "/assignment", headers={
            **auth("research-supervisor"), "If-Match": '"1"', "Idempotency-Key": "other-assignment",
        }, json={"assignee_id": other, "reason_code": "external_assignment"})
        assert assigned.status_code == 200
    result = client.post(path + "/assignment", headers={
        **headers, "If-Match": queued.headers["etag"], "Idempotency-Key": "self-assignment",
    }, json={"assignee_id": str(actor.actor_id), "reason_code": "self_assigned"})
    assert result.status_code == (412 if race else 200)
    if race:
        assert result.json()["code"] == "stale_version"
    current = client.get(path, headers=headers).json()
    assert current["version"] == 2 and current["assignee_id"] == (other if race else str(actor.actor_id))


def test_research_stale_rejection_requires_fresh_decision_after_validation(research_platform):
    client, world = research_platform
    with pytest.raises(CandidateReady):
        publish_research(CandidateSeeder(client, world), instrument="2317")
    actor = "analyst-reviewer"
    candidate, = read(client, actor, "/api/v1/research-candidates")["items"]
    path = f"/api/v1/research-candidates/{candidate['id']}"
    assert candidate["state"] == "accepted" and candidate["version"] == 2
    for version, expected in [(1, 412), (2, 200)]:
        result = client.post(path + "/rejection", headers={
            **auth(actor), "If-Match": f'"{version}"', "Idempotency-Key": f"reject:version:{version}",
        }, json={"reason_code": "analyst_rejected"})
        assert result.status_code == expected
        current = read(client, actor, path)
        if version == 1:
            assert current["state"] == "accepted" and current["version"] == 2
            assert "reject_research_candidate" in current["allowed_actions"]
        else:
            assert current["state"] == "rejected" and current["version"] == 3
            assert current["allowed_actions"] == []


@pytest.mark.parametrize("before_signature", [True, False])
def test_research_rejection_does_not_stop_or_recall_publication(research_platform, before_signature):
    from longhao_platform.synthetic_seed import Seeder

    client, world = research_platform
    reviewer = "analyst-reviewer"

    def reject():
        candidate, = read(client, reviewer, "/api/v1/research-candidates")["items"]
        assert candidate["state"] == "accepted" and candidate["version"] == 2
        assert research_work(client, reviewer, candidate["id"])["status"] == "ready_for_decision"
        path = f"/api/v1/research-candidates/{candidate['id']}"
        response = client.post(path + "/rejection", headers={
            **auth(reviewer), "If-Match": '"2"', "Idempotency-Key": "reject:linked-report",
        }, json={"reason_code": "analyst_rejected"})
        assert response.status_code == 200
        world.tick()
        terminal = read(client, reviewer, path)
        assert terminal["state"] == "rejected" and terminal["version"] == 3
        assert terminal["evidence_bundle_refs"] == candidate["evidence_bundle_refs"]
        assert terminal["updated_at"] == response.json()["updated_at"]
        listed, = read(client, reviewer, "/api/v1/research-candidates")["items"]
        assert listed["id"] == terminal["id"] and listed["state"] == "rejected"
        assert listed["allowed_actions"] == terminal["allowed_actions"] == []

    class RejectBeforeSignature(Seeder):
        def call(self, persona, method, path, body=None, **kwargs):
            if path.endswith("/signature"):
                frozen = read(client, "analyst", "/api/v1" + path.removesuffix("/signature"))
                assert frozen["state"] == "ready_to_sign"
                reject()
            return super().call(persona, method, path, body, **kwargs)

    seed = RejectBeforeSignature if before_signature else Seeder
    result = publish_research(seed(client, world), instrument="3021" if before_signature else "3020")
    assert result["stage"] == "published"
    if not before_signature:
        reject()
    candidate = read(client, reviewer, f"/api/v1/research-candidates/{result['candidate_id']}")
    assert candidate["state"] == "rejected"
    version = read(client, "analyst", f"/api/v1/report-versions/{result['report_version_id']}")
    assert version["state"] == "signed" and version["source_candidate_id"] == candidate["id"]
    case = read(client, reviewer, f"/api/v1/review-cases/{result['review_case_id']}/research-workbench")
    assert any(row["id"] == version["id"] and row["state"] == "signed" for row in case["versions"])
    path = f"/api/v1/publications/{result['publication_id']}"
    assert client.get(path, headers=auth(reviewer)).status_code == 403
    publication = read(client, "analyst", path)
    assert publication["state"] == "published" and publication["report_version_id"] == version["id"]
    assert not world.failures


def test_research_quarantine_recheck_preserves_authorized_assignment(research_platform):
    client, world = research_platform
    path, case, candidate, _ = make_case(client, world, instrument="3017")
    seed = CandidateSeeder(client, world)
    endpoint = f"/research-candidates/{candidate}"
    for version, confirmed in [(2, False), (3, True)]:
        before = seed.call("analyst", "GET", endpoint)
        assert before.body["version"] == version
        seed.call("research-intake-service", "POST", endpoint + "/validation", {
            "observed_content_sha256": before.body["artifact_content_sha256"],
            "evidence_access_confirmed": confirmed, "license_scope_confirmed": True,
            "source_snapshot_asset_id": seed.asset(f"recheck {version}").asset_id,
        }, etag=before.etag, expect=(202,))
        world.tick()
        world.tick()
        source = read(client, "analyst", path)
        for actor, status in [("analyst", "in_progress"), ("analyst-2", "waiting_person"),
                              ("analyst-reviewer", "ready_for_decision")]:
            row = research_work(client, actor, candidate)
            assert row["status"] == status
            assert ("accepted" if confirmed else "候選已隔離") in row["reason"]
            if actor == "analyst-2":
                assert row["assignee"] == "覆核資訊未提供"
                assert "review_case_id" not in row and "assigned_to_other" not in row
                assert "覆核狀態" not in row["reason"]
                continue
            assert row["review_case_id"] == case and row["assignee"] == source["assignee_id"]
            assert row["assigned_to_other"] is (actor != "analyst")
            assert source["state"] in row["reason"]
        if not confirmed:
            assert client.post(path + "/conversations", headers={
                **auth("analyst"), "If-Match": '"2"', "Idempotency-Key": "open:recheck",
            }, json={"candidate_id": candidate, "artifact_ref": source["current_artifact_ref"],
                     "existing_conversation_ref": None, "allowed_evidence_refs": before.body["evidence_bundle_refs"],
                     "purpose": "review"}).status_code == 201
            assert "under_review" in research_work(client, "analyst", candidate)["reason"]
    assert not world.failures


def test_research_initial_quarantine_has_no_review(research_platform):
    class Quarantine(CandidateSeeder):
        def call(self, persona, method, path, body=None, **kwargs):
            if path.endswith("/validation"):
                super().call(persona, method, path, dict(body, evidence_access_confirmed=False), **kwargs)
                raise CandidateReady()
            return super().call(persona, method, path, body, **kwargs)

    client, world = research_platform
    with pytest.raises(CandidateReady):
        publish_research(Quarantine(client, world), instrument="3017")
    world.tick()
    world.tick()
    candidate, = read(client, "analyst", "/api/v1/research-candidates")["items"]
    assert candidate["state"] == "quarantined" and candidate["review_case_id"]
    row = research_work(client, "analyst", candidate["id"])
    assert row["status"] == "waiting_person" and "review_case_id" not in row
    assert "assigned_to_other" not in row and not world.failures


# UX5-FOUNDATION W01/W02: the 60 design modes against real routes, and the 11 shared states.
ROOT = Path(__file__).resolve().parents[1]
ADMIN = "apps/admin/src/"
MODE_TABLE = ROOT / "project/ux-v5-evidence/UX5-FOUNDATION"
SHARED_STATES = {
    "loading": "初次載入", "empty": "真正空清單", "failed": "載入失敗", "invalid": "必填／跨欄錯誤",
    "denied": "權限不足", "changed": "他人已修改", "pending": "外部處理中", "unknown": "結果未知",
    "returned": "退回補正", "recovered": "恢復完成", "terminal": "不採用／撤回／終止",
}


def load_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def screen_modes():
    return load_json(MODE_TABLE / "screen-modes.json")


def design_screens():
    return load_json(ROOT / "project/reviews/2026-12-15-ux5/screen-acceptance.json")["screens"]


def test_every_design_mode_has_one_row_with_its_owner_and_actions():
    design, rows = design_screens(), screen_modes()["screens"]
    assert len(design) == 60
    assert [row["screen_id"] for row in rows] == [screen["screen_id"] for screen in design]
    for row, screen in zip(rows, design):
        assert (row["name"], row["owner_task_id"]) == (screen["name"], screen["owner_task_id"])
        assert [a["design"] for a in row["actions"]] == [a["label"] for a in screen["actions"]], row["screen_id"]


def test_mode_rows_name_a_mounted_route_or_say_missing():
    registry = {row["id"]: row["path"] for row in load_json(ROOT / ADMIN / "registry.json")}
    index = (ROOT / ADMIN / "screens/index.ts").read_text(encoding="utf-8")
    mounted = set(re.findall(r'^\s+"([^"]+)": \w+,$', index, re.M))

    def routed(entry):
        # "/work" is the shell home. Every other route needs a registry entry with a container.
        if entry["ui_id"] is None:
            return entry["route"] == "/work"
        return entry["ui_id"] in mounted and registry[entry["ui_id"]] == entry["route"]

    for row in screen_modes()["screens"]:
        name, controls = row["screen_id"], [action["control"] for action in row["actions"]]
        located = [row[key] for key in ("route", "mode", "entry", "mode_anchor", "entry_anchor")]
        if row["status"] == "missing":
            assert not any(located) and row["ui_id"] is None and not any(controls) and row["gap"], name
            continue
        assert all(located) and routed(row) and all(map(routed, row["other_routes"])), name
        # A complete row has a control for every design action, a partial one says what is absent.
        assert all(controls) if row["status"] == "implemented" else row["status"] == "partial" and row["gap"], name


def test_every_mode_decides_all_eleven_shared_states_with_a_reason():
    source = (ROOT / ADMIN / "shell/states.tsx").read_text(encoding="utf-8")
    assert set(re.findall(r'^\s+\| \(?\{ kind: "(\w+)"', source, re.M)) == set(SHARED_STATES)
    for row, screen in zip(screen_modes()["screens"], design_screens()):
        assert [state["state"] for state in screen["common_state_applicability"]] == list(SHARED_STATES.values())
        assert list(row["states"]) == list(SHARED_STATES), row["screen_id"]
        assert all(type(state["applicable"]) is bool for state in row["states"].values()), row["screen_id"]
        reasons = [state["reason"].strip() for state in row["states"].values()]
        assert all(len(reason) >= 8 for reason in reasons) and len(set(reasons)) == 11, row["screen_id"]


def test_mode_rows_quote_code_mounted_at_the_recorded_revision():
    # The table describes one revision. Reading that revision keeps later label or file changes
    # in the domain screens from failing here. A refreshed table records its own code_sha.
    data = screen_modes()

    @cache
    def source(path):
        shown = subprocess.run(["git", "show", f"{data['code_sha']}:{path}"], cwd=ROOT, capture_output=True)
        return shown.stdout.decode("utf-8") if shown.returncode == 0 else None

    if source(ADMIN + "main.tsx") is None:
        pytest.skip("recorded revision is not in this checkout")

    @cache
    def reachable(start):
        seen, queue = set(), [start]
        while queue:
            path = queue.pop()
            if path in seen:
                continue
            seen.add(path)
            for target in re.findall(r'(?:from|import)\s*\(?\s*["\'](\.[^"\']+)["\']', source(path)):
                base = posixpath.normpath(posixpath.join(posixpath.dirname(path), target))
                queue += [base + end for end in (".tsx", ".ts", "/index.ts") if source(base + end) is not None][:1]
        return seen

    index = source(ADMIN + "screens/index.ts")
    containers = dict(re.findall(r'^\s+"([^"]+)": (\w+),$', index, re.M))
    modules = {name.strip(): f"{ADMIN}screens/{module}.tsx" for names, module in
               re.findall(r'import \{([^}]+)\} from "\./(\w+)"', index) for name in names.split(",")}
    app = reachable(ADMIN + "main.tsx")
    for row in data["screens"]:
        if row["status"] == "missing":
            continue
        name, anchor, entry = row["screen_id"], row["mode_anchor"], row["entry_anchor"]
        screen = ADMIN + "shell/workbench.tsx" if row["ui_id"] is None else modules[containers[row["ui_id"]]]
        assert anchor["file"] in reachable(screen), name
        assert re.search(rf"\b(?:function|const|class)\s+{re.escape(anchor['symbol'])}\b", source(anchor["file"])), name
        quotes = [(anchor["file"], anchor["text"]), (entry["file"], entry["text"])]
        quotes += [(action["file"], action["control"]) for action in row["actions"] if action["control"]]
        for path, text in quotes:
            assert path in app and text in source(path), (name, path, text)


def test_published_mode_table_matches_its_source():
    spec = importlib.util.spec_from_file_location("render_screen_modes", MODE_TABLE / "render_screen_modes.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert (MODE_TABLE / "screen-modes.md").read_text(encoding="utf-8") == module.render(screen_modes())

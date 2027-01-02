"""UC-06 to UC-07 from the original report to a readable publication, through the mounted routes.

Identities, sources, credentials and the signature provider are synthetic. The provider is the only
simulated edge. Reviews, freezing, signing, publication and delivery run in the real modules.
Case numbers follow project/ux-v5-workpackets/UX5-RESEARCH.md. UC-06 step cases are in
tests/modules/research/test_ux5_review_subflow_behavior.py.
"""
from __future__ import annotations

import json
from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator, FormatChecker

from longhao_platform.contracts import ROOT
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from longhao_platform.synthetic_seed import Seeder, iso, provision_signer_eligibility
from longhao_platform.types import utc_now
from modules.pantheon_intake.domain import canonical_hash, wire_time
from modules.report_signature.ports import QualifiedCredential
from qa.test_ux_v4_research import API, auth, decision_handoff, make_case, platform, review, upload, workspace  # noqa: F401
from tests.modules.legendflow_delivery.test_ux5_delivery_subflow_behavior import delivery_host  # noqa: F401
from tests.modules.research.test_ux5_adopt_source import adoption, headers as adopt_headers

SIGNER = str(PERSONAS_BY_KEY["analyst-signer"].id)


def matches(value, schema):
    """The answer is exactly what the published contract says."""
    import yaml

    global _SPEC
    _SPEC = globals().get("_SPEC") or yaml.load((ROOT / "api/openapi.yaml").read_text(encoding="utf-8"), Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader))
    errors = [f"{'/'.join(map(str, row.absolute_path))}: {row.message[:200]}" for row in Draft202012Validator(
        {"$ref": f"#/components/schemas/{schema}", "components": _SPEC["components"]}, format_checker=FormatChecker()).iter_errors(value)]
    assert not errors, errors[:5]
    return value


class Desk:
    """One signer with a current credential, and the synthetic provider's side of a signature."""

    def __init__(self, client, world):
        self.client, self.world, self.seed = client, world, Seeder(client, world)
        self.credential = str(uuid4())
        self.world.service("M07", "qualifications").register(world.tenant_id, SIGNER, self.credential, QualifiedCredential(
            self.credential, SIGNER, "analyst_report", utc_now() + timedelta(days=30), f"subject:{SIGNER}"))
        provision_signer_eligibility(self.seed, self.credential)

    @property
    def provider(self):
        return self.world.service("M07", "signature_provider")

    def get(self, path, actor="analyst-signer", status=200):
        response = self.client.get(f"{API}{path}", headers=auth(actor))
        assert response.status_code == status, response.text
        return response.json()

    def post(self, path, body, *, actor="analyst-signer", etag=None, key=None):
        return self.client.post(f"{API}{path}", json=body, headers={
            **auth(actor), "Idempotency-Key": key or f"desk-{uuid4()}", **({"If-Match": etag} if etag else {})})

    def approve(self, path, version):
        for actor, kind in (("analyst-reviewer", "professional"), ("compliance-reviewer", "compliance")):
            done = review(self.client, path, version, "approve", actor=actor, kind=kind)
            assert done.status_code == 201, done.text
            version = done.json()["versions"][0]
        return done

    def scope(self, path, draft, checked, signal, **extra):
        now = utc_now()
        return self.client.post(f"{path}/research-versions/{draft['id']}/publication-scope", headers={
            **auth("analyst"), "If-Match": checked.headers["etag"], "Idempotency-Key": f"scope-{uuid4()}",
        }, json={
            "action": "entry", "rationale": "依已覆核研究建立的合成建議理由", "signal_text": signal, "template_version": "v5-signal-1",
            "audience_policy": {"policy_id": str(uuid4()), "policy_version": "v5-audience-1",
                                "service_codes": ["SYNTHETIC_RESEARCH"], "restriction_policy_version": "v5-restriction-1"},
            "valid_from": iso(now), "valid_until": iso(now + timedelta(days=30)), **extra,
        })

    def freeze(self, path):
        """The one button from S06.1 to S07.1."""
        value = workspace(self.client, path).json()
        assert value["stage"] == "ready_to_confirm" and value["signing"]["can_freeze"] is True
        version = value["versions"][0]
        done = self.post(f"/report-versions/{version['id']}/freeze", {
            "report_content_sha256": version["report_content_sha256"], "bundle_manifest_sha256": version["bundle_manifest_sha256"],
            "required_review_ids": [row["id"] for row in version["reviews"]], "canonicalization": "RFC8785",
        }, actor="analyst", etag=f'"{version["version"]}"')
        assert done.status_code == 200, done.text
        return done.json()

    def ready(self, decision, text="合成研究正文：估值與風險皆已揭露。", *, freeze=True, **extra):
        """A decision taken to a frozen package that waits for its signature."""
        path = f"{API}/review-cases/{decision['review_case_id']}"
        code = decision["event"]["instrument"]["instrument_code"]
        first = upload(self.client, path, workspace(self.client, path), text, instrument=code)
        assert first.status_code == 201, first.text
        scoped = self.scope(path, first.json()["versions"][0], self.approve(path, first.json()["versions"][0]),
                            f"【{code}】{decision['event']['portfolio']['portfolio_ref']} 合成對客訊號", **extra)
        assert scoped.status_code == 201, scoped.text
        self.approve(path, scoped.json()["versions"][0])
        return path, self.freeze(path) if freeze else workspace(self.client, path).json()["versions"][0]

    def body(self, version):
        return {
            "report_content_sha256": version["report_content_sha256"], "bundle_manifest_sha256": version["bundle_manifest_sha256"],
            "credential_id": self.credential, "required_review_ids": version["required_review_ids"], "signing_intent_confirmed": True,
        }

    def sign(self, version, *, key=None):
        return self.post(f"/report-versions/{version['id']}/signature", self.body(version), etag=f'"{version["version"]}"', key=key)

    def answer(self, version, request, result="verified", customer=None, **change):
        """The provider's signed callback for one session. Evidence on a member report belongs to that member."""
        evidence = {name: self.world.register_asset(f"{name} {uuid4()}", asset_id=str(uuid4()), customer_id=customer,
                                                    classification="customer_confidential" if customer else "research_confidential")
                    for name in ("signed", "verification")}
        body = {
            "event_id": str(uuid4()), "signature_request_id": request["id"], "provider_session_ref": request["provider_session_ref"],
            "report_version_id": version["id"], "report_content_sha256": version["report_content_sha256"],
            "bundle_manifest_sha256": version["bundle_manifest_sha256"], "verification_result": result,
            **({"signed_asset_id": evidence["signed"].asset_id, "signed_file_sha256": evidence["signed"].sha256,
                "signer_subject_ref": f"subject:{SIGNER}", "signed_at": iso(utc_now()),
                "verification_evidence_asset_id": evidence["verification"].asset_id} if result == "verified" else {}), **change,
        }
        done = self.client.post(f"{API}/webhooks/analyst-signatures", json=body, headers={
            **auth("signature-adapter"), **self.seed.webhook_headers("m07-signature-provider", signature="valid"),
            "Idempotency-Key": f"callback-{uuid4()}"})
        assert done.status_code == 202, done.text
        self.world.tick()
        return done.json()["status"]

    def outcome(self, version, actor="analyst-signer"):
        return matches(self.get(f"/report-versions/{version['id']}/signing-outcome", actor), "SigningOutcome")

    def ask(self, version, **options):
        requests = self.world.modules["M07"].repository.snapshot().signature_requests.values()
        ids = [row.id for row in requests if row.report_version_id == version["id"]]
        return self.post(f"/report-versions/{version['id']}/signature-query",
                         {"signature_request_id": ids[-1] if ids else str(uuid4())}, **options)

    def count(self):
        state, published = self.world.modules["M07"].repository.snapshot(), self.world.modules["M08"].repository.snapshot()
        return len(state.signature_requests), len(state.signatures), len(published.publications)


@pytest.fixture
def desk(platform):  # noqa: F811
    client, world = platform
    return Desk(client, world)


def another_decision(desk, *, member=False):
    """The seeded model source sends one more decision on the same instrument, and it is handed to research."""
    from modules.decision.http import create_router  # noqa: F401  (the route is mounted by the platform)

    inbox = desk.client.app.state.runtime.decision_inbox
    first = next(row for row in inbox.repository.read(lambda store: list(store.cases.values())) if row.source.kind == "model")
    event = {**{name: value for name, value in first.event.items() if name != "payload_sha256"}, "event_id": str(uuid4()),
             "rationale": "同一研究支持的另一筆合成決策。", "decided_at": wire_time(utc_now() - timedelta(minutes=30)), "executed_at": None}
    event["payload_sha256"] = canonical_hash(event)
    inbox.ingest(desk.world.tenant_id, first.source.integration_actor_id, event, f"another-{event['event_id']}", str(uuid4()))
    listed = desk.get("/decision-cases", "analyst")["items"]
    found = next(row["id"] for row in listed if row["event_id"] == event["event_id"])

    def act(action, actor, **fields):
        current = desk.client.get(f"{API}/decision-cases/{found}", headers=auth(actor))
        done = desk.post(f"/decision-cases/{found}/actions", {"action": action, "reason": "同一研究的另一筆決策", **fields},
                         actor=actor, etag=current.headers["etag"])
        assert done.status_code == 200, done.text
        return done.json()

    act("take", "analyst")
    act("supplement", "analyst")
    return act("assign_research", "research-supervisor", analyst_id=str(PERSONAS_BY_KEY["analyst"].id))


# ---- UC-06-A into UC-07-A ----------------------------------------------------

def test_uc06_a_n01_an_unchanged_original_is_adopted_reviewed_signed_and_published_once(desk):
    client, world = desk.client, desk.world
    path, case_id, candidate_id, _ = make_case(client, world)
    before = workspace(client, path)
    matches(before.json(), "ResearchWorkbench")
    assert before.json()["stage"] == "original_available"

    adopted = client.post(f"{path}/research-versions/adopt-source", headers=adopt_headers(before), json=adoption(before))
    assert adopted.status_code == 201, adopted.text
    draft = matches(adopted.json(), "ResearchWorkbench")["versions"][0]
    assert draft["report_content_sha256"] == before.json()["source_artifact"]["sha256"] and adopted.json()["stage"] == "review_required"
    assert adopted.json()["review_requirement"]["missing"] == ["professional", "compliance"]
    checked = desk.approve(path, draft)
    assert checked.json()["stage"] == "scope_required"
    scoped = desk.scope(path, draft, checked, "【2330】依原稿形成的合成訊號")
    assert scoped.status_code == 201, scoped.text
    desk.approve(path, scoped.json()["versions"][0])
    frozen = desk.freeze(path)

    # S07.1 shows the same text that Pantheon sent. Nothing was downloaded or uploaded on the way.
    package = matches(desk.get(f"/report-versions/{frozen['id']}/signing-package"), "SigningPackage")
    assert package["report_text"] == before.json()["preview"] and package["blockers"] == []
    assert not [row for row in world.modules["M06"].repository.snapshot().audit_events if row.action == "m06.download_research_artifact"]
    request = desk.sign(frozen)
    assert request.status_code == 202, request.text
    assert desk.answer(frozen, request.json()) == "accepted"
    outcome = desk.outcome(frozen)
    assert outcome["signature"]["state"] == "verified" and outcome["reading"]["state"] == "readable", outcome
    world.tick()
    assert desk.count() == (1, 1, 1)
    assert workspace(client, path).json()["stage"] == "signed"


def test_uc07_a_n01_one_confirmation_publishes_and_every_link_can_be_followed(desk):
    path, frozen = desk.ready(decision_handoff(desk.client))
    package = matches(desk.get(f"/report-versions/{frozen['id']}/signing-package"), "SigningPackage")
    assert [row["action"] for row in package["decisions"]] == ["entry"]
    assert package["decisions"][0]["messages"][0]["body"] == frozen["channel_texts"][0]["body"]
    published = {row["role"]: row["published"] for row in package["attachments"]}
    assert published == {"common_research": True, "internal_source": False}
    assert package["signing_method"] == {"kind": "provider_session", "synthetic": True, "policy_status": "pending_approval"}

    before = desk.outcome(frozen)
    assert before["signature"]["state"] == "not_requested" and before["delivery"]["items"][0]["state"] == "waiting_basis"
    request = desk.sign(frozen, key="uc07-a-n01-sign")
    assert request.status_code == 202, request.text
    waiting = desk.outcome(frozen)
    assert (waiting["signature"]["state"], waiting["reading"]["state"]) == ("waiting", "not_ready")
    assert waiting["signature"]["can_retry"] is False and desk.count() == (1, 0, 0)

    assert desk.answer(frozen, request.json()) == "accepted"
    done = desk.outcome(frozen)
    evidence, publication = done["signature"]["evidence"], done["reading"]["publication_ids"][0]
    assert done["signature"]["state"] == "verified" and evidence["matches_report"] and evidence["signer_id"] == SIGNER
    assert done["reading"]["state"] == "readable" and done["blocker"] is None and done["delivery"]["waiting_count"] == 0
    assert [row["event"] for row in done["timeline"]] == ["frozen", "requested", "callback_accepted", "verified", "published"]
    # Signature, report version, advice and publication each point at exactly one other.
    stored = desk.world.modules["M08"].repository.snapshot().publications[desk.world.tenant_id, publication]
    assert (stored.report_version_id, stored.signature_id) == (frozen["id"], evidence["signature_id"])
    assert stored.recommendation_version_id == done["delivery"]["items"][0]["recommendation_version_id"]
    assert desk.sign(frozen, key="uc07-a-n01-sign").headers["idempotency-replayed"] == "true"
    assert desk.count() == (1, 1, 1)


def test_uc07_a_e01_a_newer_version_stops_the_old_confirmation(desk):
    path, frozen = desk.ready(decision_handoff(desk.client))
    newer = upload(desk.client, path, workspace(desk.client, path), "簽署前又補入的重大風險。", base=frozen["id"])
    assert newer.status_code == 201, newer.text
    package = desk.get(f"/report-versions/{frozen['id']}/signing-package")
    assert [row["code"] for row in package["blockers"]] == ["newer_version"]
    qualification = desk.get(f"/people/work-items?report_version_id={frozen['id']}")["signing_qualification"]
    assert qualification == {"qualified": False, "blocking_reason": "version_unavailable"}
    signed = desk.sign(frozen)
    assert signed.status_code == 409 and signed.json()["code"] == "newer_version"
    batch = desk.post("/signing-batches", {
        "items": [item(frozen)], "exclusions": [], "credential_id": desk.credential, "signing_intent_confirmed": True,
    })
    assert batch.status_code == 409 and batch.json()["code"] == "signing_batch_changed"
    assert [(row["field"], row["code"]) for row in batch.json()["field_errors"]] == [(frozen["id"], "newer_version")]
    assert desk.count() == (0, 0, 0)


def test_uc07_a_e01_a_newer_version_after_submit_quarantines_callback(desk):
    path, frozen = desk.ready(decision_handoff(desk.client))
    request = desk.sign(frozen)
    assert request.status_code == 202, request.text
    newer = upload(desk.client, path, workspace(desk.client, path), "送簽後又補入的重大風險。", base=frozen["id"])
    assert newer.status_code == 201, newer.text
    assert desk.answer(frozen, request.json()) == "quarantined"
    assert desk.count() == (1, 0, 0)
    assert desk.outcome(frozen)["signature"]["state"] == "mismatch"


def test_uc06_d_reassignment_after_freeze_blocks_signing_until_takeover_confirmed(desk):
    path, frozen = desk.ready(decision_handoff(desk.client))
    supervisor = workspace(desk.client, path, actor="research-supervisor").json()
    taker = str(PERSONAS_BY_KEY["analyst-2"].id)
    moved = desk.client.post(f"{path}/assignment", headers={
        **auth("research-supervisor"), "If-Match": f'"{supervisor["case_version"]}"', "Idempotency-Key": "uc06-d-frozen-assign",
    }, json={"assignee_id": taker, "reason_code": "reassignment_after_freeze"})
    assert moved.status_code == 200, moved.text

    taken = workspace(desk.client, path, actor="analyst-2").json()
    assert taken["stage"] == "takeover_required"
    assert taken["signing"]["blocker"]["code"] == "research_takeover_unconfirmed"
    package = desk.get(f"/report-versions/{frozen['id']}/signing-package")
    assert "research_takeover_unconfirmed" in [row["code"] for row in package["blockers"]]
    qual = desk.client.get(f"{API}/people/work-items?report_version_id={frozen['id']}", headers=auth("analyst-signer"))
    assert qual.status_code == 503 and qual.json()["code"] == "PEOPLE_SIGNING_UNAVAILABLE"
    single = desk.sign(frozen)
    assert single.status_code == 409 and single.json()["code"] == "research_takeover_unconfirmed"
    batch = desk.post("/signing-batches", {
        "items": [item(frozen)], "exclusions": [], "credential_id": desk.credential, "signing_intent_confirmed": True,
    })
    assert batch.status_code == 409 and batch.json()["code"] == "signing_batch_changed"
    assert [(row["field"], row["code"]) for row in batch.json()["field_errors"]] == [
        (frozen["id"], "research_takeover_unconfirmed")]
    assert desk.count() == (0, 0, 0)

    taken_resp = workspace(desk.client, path, actor="analyst-2")
    confirmed = desk.client.post(f"{path}/takeover-confirmation", headers={
        **auth("analyst-2"), "If-Match": taken_resp.headers["etag"], "Idempotency-Key": "uc06-d-frozen-confirm",
    }, json={"report_version_id": frozen["id"], "note": "已重新核對本版內容"})
    assert confirmed.status_code == 201, confirmed.text
    assert desk.get(f"/report-versions/{frozen['id']}/signing-package")["blockers"] == []
    assert desk.get(f"/people/work-items?report_version_id={frozen['id']}")["signing_qualification"]["qualified"] is True
    request = desk.sign(frozen)
    assert request.status_code == 202, request.text
    assert desk.answer(frozen, request.json()) == "accepted"
    assert desk.outcome(frozen)["reading"]["state"] == "readable" and desk.count() == (1, 1, 1)


@pytest.mark.parametrize("actor", ["analyst-2", "service-agent", "platform-admin"])
def test_uc07_signing_pages_and_commands_need_their_duty(desk, actor):
    path, frozen = desk.ready(decision_handoff(desk.client))
    version = f"/report-versions/{frozen['id']}"
    for name in ("signing-candidates",):
        assert desk.client.get(f"{API}{version}/{name}", headers=auth(actor)).status_code == 403
    if actor != "analyst-2":  # An analyst may read a shared report. Reading is not signing.
        for name in ("signing-package", "signing-outcome"):
            assert desk.client.get(f"{API}{version}/{name}", headers=auth(actor)).status_code == 403
    assert desk.post(f"{version}/signature", desk.body(frozen), actor=actor, etag=f'"{frozen["version"]}"').status_code == 403
    assert desk.ask(frozen, actor=actor).status_code == 403
    batch = {"items": [item(frozen)], "exclusions": [], "credential_id": desk.credential, "signing_intent_confirmed": True}
    assert desk.post("/signing-batches", batch, actor=actor).status_code == 403
    assert desk.count() == (0, 0, 0)


# ---- UC-07-B -----------------------------------------------------------------

def test_uc07_b_n01_a_lost_answer_is_traced_to_the_original_and_then_publishes(desk):
    _, frozen = desk.ready(decision_handoff(desk.client))
    desk.provider.failure_mode = "lost_response"
    lost = desk.sign(frozen)
    assert lost.status_code == 503
    unknown = desk.outcome(frozen)
    assert unknown["signature"]["state"] == "unknown" and unknown["signature"]["can_query"] and not unknown["signature"]["can_retry"]
    current = desk.get(f"/report-versions/{frozen['id']}")
    again = desk.sign({**frozen, "version": current["version"]})
    assert again.status_code == 409 and desk.count() == (1, 0, 0)

    # The provider itself cannot be reached. Asking is not an answer.
    desk.provider.failure_mode = "timeout"
    still = desk.ask(frozen, key="uc07-b-query-1")
    assert still.status_code == 200 and matches(still.json(), "SignatureQueryResult")["result"] == "unknown"
    assert desk.outcome(frozen)["signature"]["state"] == "unknown"
    desk.provider.failure_mode = None
    session = next(iter(desk.provider._sessions))
    desk.provider.settle(session, "verified")
    found = desk.ask(frozen, key="uc07-b-query-2")
    assert found.json()["result"] == "established"
    assert desk.ask(frozen, key="uc07-b-query-2").json() == found.json()
    traced = desk.outcome(frozen)
    # Nobody can turn "signed at the provider" into a signature here. The evidence has to arrive.
    assert traced["signature"]["state"] == "established" and traced["signature"]["evidence"] is None and desk.count() == (1, 0, 0)
    desk.world.tick()

    attempt = traced["signature"]["attempts"][0]
    request = {"id": attempt["signature_request_id"], "provider_session_ref": attempt["provider_ref"]}
    assert desk.answer(frozen, request) == "accepted"
    done = desk.outcome(frozen)
    assert done["signature"]["state"] == "verified" and done["reading"]["state"] == "readable"
    assert [row["event"] for row in done["timeline"]] == [
        "frozen", "requested", "query_unknown", "query_established", "callback_accepted", "verified", "published"]
    assert desk.count() == (1, 1, 1)
    assert desk.ask(frozen).json()["code"] == "signature_already_settled"


@pytest.mark.parametrize("ending", ["not_found", "failed", "cancelled"])
def test_uc07_b_n01_only_a_confirmed_failure_allows_a_new_request(desk, ending):
    _, frozen = desk.ready(decision_handoff(desk.client))
    desk.provider.failure_mode = "timeout" if ending == "not_found" else "lost_response"
    assert desk.sign(frozen).status_code == 503
    desk.provider.failure_mode = None
    for session in desk.provider._sessions:
        desk.provider.settle(session, ending)
    asked = desk.ask(frozen)
    assert asked.json()["result"] == ending
    failed = desk.outcome(frozen)
    assert failed["signature"]["state"] == ending and failed["signature"]["can_retry"] and not failed["signature"]["can_query"]
    current = desk.get(f"/report-versions/{frozen['id']}")
    assert current["state"] == "ready_to_sign" and current["bundle_manifest_sha256"] == frozen["bundle_manifest_sha256"]
    second = desk.sign(current)
    assert second.status_code == 202, second.text
    assert desk.answer(current, second.json()) == "accepted"
    done = desk.outcome(frozen)
    assert [row["state"] for row in done["signature"]["attempts"]] == [ending, "verified"]
    assert desk.count() == (2, 1, 1)


def test_uc07_b_e01_a_success_for_other_content_is_isolated(desk):
    _, frozen = desk.ready(decision_handoff(desk.client))
    request = desk.sign(frozen).json()
    assert desk.answer(frozen, request, bundle_manifest_sha256="f" * 64) == "quarantined"
    outcome = desk.outcome(frozen)
    assert outcome["signature"]["state"] == "mismatch" and outcome["signature"]["evidence"] is None
    assert outcome["signature"]["can_retry"] is False and outcome["signature"]["can_query"] is False
    assert outcome["blocker"]["code"] == "signature_mismatch" and outcome["blocker"]["open"] == "recovery"
    assert outcome["reading"]["state"] == "not_ready" and desk.count() == (1, 0, 0)
    current = desk.get(f"/report-versions/{frozen['id']}")
    assert current["state"] == "signature_pending"
    assert desk.sign(current).status_code == 409
    batch = desk.post("/signing-batches", {
        "items": [item(current)], "exclusions": [], "credential_id": desk.credential, "signing_intent_confirmed": True,
    })
    assert batch.status_code == 409 and batch.json()["code"] == "signing_batch_changed"
    assert desk.get(f"/people/work-items?report_version_id={frozen['id']}")["signing_qualification"]["qualified"] is False
    # The same provider answer sent again for the right content cannot revive the isolated request.
    assert desk.answer(frozen, request) == "quarantined" and desk.count() == (1, 0, 0)


def test_uc07_b_e01_contradictory_provider_receipts_stay_isolated(desk):
    _, frozen = desk.ready(decision_handoff(desk.client))
    request = desk.sign(frozen).json()
    ref = request["provider_session_ref"]
    desk.provider.settle(ref, "verified")
    ask1 = desk.ask(frozen, key="contra-query-1")
    assert ask1.status_code == 200 and ask1.json()["result"] == "established"
    desk.provider.settle(ref, "failed")
    ask2 = desk.ask(frozen, key="contra-query-2")
    assert ask2.status_code == 200 and ask2.json()["result"] == "unknown" and ask2.json()["provider_state"] == "failed"
    outcome = desk.outcome(frozen)
    assert outcome["signature"]["state"] == "mismatch"
    assert outcome["signature"]["can_retry"] is False and outcome["signature"]["can_query"] is False
    attempt = outcome["signature"]["attempts"][0]
    assert attempt["reason_code"] == "provider_receipt_conflict"
    assert [row["result"] for row in attempt["receipts"]] == ["established", "conflict"]
    assert outcome["blocker"]["code"] == "signature_mismatch"
    current = desk.get(f"/report-versions/{frozen['id']}")
    assert current["state"] == "signature_pending"
    assert desk.sign(current).status_code == 409
    batch = desk.post("/signing-batches", {
        "items": [item(current)], "exclusions": [], "credential_id": desk.credential, "signing_intent_confirmed": True,
    })
    assert batch.status_code == 409 and batch.json()["code"] == "signing_batch_changed"
    assert desk.answer(frozen, request) == "quarantined" and desk.count() == (1, 0, 0)


def test_uc07_b_second_attempt_timeout_never_reuses_first_attempt_result(desk):
    _, frozen = desk.ready(decision_handoff(desk.client))
    req1 = desk.sign(frozen).json()
    desk.provider.settle(req1["provider_session_ref"], "cancelled")
    assert desk.ask(frozen).json()["result"] == "cancelled"

    current = desk.get(f"/report-versions/{frozen['id']}")
    desk.provider.failure_mode = "timeout"
    assert desk.sign(current).status_code == 503
    desk.provider.failure_mode = None
    asked2 = desk.ask(current)
    assert asked2.json()["result"] == "not_found"
    attempts = desk.outcome(frozen)["signature"]["attempts"]
    assert [row["state"] for row in attempts] == ["cancelled", "not_found"]
    assert attempts[0]["provider_ref"] == req1["provider_session_ref"]
    assert attempts[1]["provider_ref"] is None

    # A 3rd attempt with lost_response creates a distinct session and resolves only via its own ref.
    current = desk.get(f"/report-versions/{frozen['id']}")
    desk.provider.failure_mode = "lost_response"
    assert desk.sign(current).status_code == 503
    desk.provider.failure_mode = None
    third_ref = next(ref for ref in desk.provider._sessions if ref != req1["provider_session_ref"])
    desk.provider.settle(third_ref, "verified")
    assert desk.ask(current).json()["result"] == "established"
    attempts = desk.outcome(frozen)["signature"]["attempts"]
    assert attempts[2]["provider_ref"] == third_ref and attempts[2]["provider_ref"] != req1["provider_session_ref"]


# ---- UC-07-C -----------------------------------------------------------------

def test_uc07_c_n01_a_signed_package_publishes_once_after_the_decision_conflict_is_settled(desk):
    decision = decision_handoff(desk.client)
    _, frozen = desk.ready(decision)
    request = desk.sign(frozen).json()
    inbox = desk.client.app.state.runtime.decision_inbox
    case = inbox.repository.read(lambda store: store.cases[decision["id"]])
    resent = {**{name: value for name, value in case.event.items() if name != "payload_sha256"}, "event_version": 2, "rationale": "來源更正後的理由（合成）"}
    resent["payload_sha256"] = canonical_hash(resent)
    from longhao_platform.types import PlatformError

    with pytest.raises(PlatformError, match="DECISION_HASH_CONFLICT"):
        inbox.ingest(desk.world.tenant_id, case.source.integration_actor_id, resent, "uc07-c-conflict", str(uuid4()))

    # Signed, but the advice has to wait. The page says why and who acts.
    assert desk.answer(frozen, request) == "accepted"
    held = desk.outcome(frozen)
    assert held["signature"]["state"] == "verified" and held["signature"]["evidence"]["matches_report"]
    assert held["reading"]["state"] == "blocked" and held["reading"]["published"] is False
    assert held["delivery"]["items"][0]["state"] == "waiting_basis" and held["delivery"]["waiting_count"] == 1
    assert (held["blocker"]["code"], held["blocker"]["owner_role"]) == ("decision_conflict", "research_supervisor")
    assert held["blocker"]["target_id"] == decision["id"]
    desk.world.tick()
    assert desk.count() == (1, 1, 0)

    current = desk.client.get(f"{API}/decision-cases/{decision['id']}", headers=auth("research-supervisor"))
    kept = desk.post(f"/decision-cases/{decision['id']}/actions", {
        "action": "retain_original", "reason": "來源確認原版有效", "target_payload_sha256": resent["payload_sha256"]},
        actor="research-supervisor", etag=current.headers["etag"])
    assert kept.status_code == 200, kept.text
    desk.world.tick()
    done = desk.outcome(frozen)
    assert done["reading"]["state"] == "readable" and done["blocker"] is None, done
    assert done["signature"]["evidence"] == held["signature"]["evidence"]
    for _ in range(2):
        desk.world.tick()
    assert desk.count() == (1, 1, 1)


def test_uc07_c_n01_a_repaired_bundle_store_publishes_the_same_signature_once(desk):
    _, frozen = desk.ready(decision_handoff(desk.client))
    bundles, advice = desk.world.service("M08", "report_bundles"), frozen["recommendation_version_ids"][0]
    bundles.fail(desk.world.tenant_id, frozen["id"], advice, "timeout")
    request = desk.sign(frozen).json()
    assert desk.answer(frozen, request) == "accepted"

    def give_up(state):
        # The retries are used up before anyone repairs the store.
        for job in state.jobs.values():
            job.status, job.last_error_code = "dead_letter", "report_bundle_timeout"

    desk.world.modules["M08"].repository.atomic(give_up)
    held = desk.outcome(frozen)
    assert held["reading"]["state"] == "blocked" and held["blocker"]["owner_role"] == "delivery_operator"
    desk.world.tick()
    assert desk.count() == (1, 1, 0)
    bundles._failures.clear()
    for _ in range(3):
        desk.world.tick()
    assert desk.outcome(frozen)["reading"]["state"] == "readable" and desk.count() == (1, 1, 1)


def test_uc07_c_e01_changed_content_needs_its_own_signature_and_the_old_basis_never_returns(desk):
    path, frozen = desk.ready(decision_handoff(desk.client))
    request = desk.sign(frozen).json()
    bundles, advice = desk.world.service("M08", "report_bundles"), frozen["recommendation_version_ids"][0]
    bundles.fail(desk.world.tenant_id, frozen["id"], advice, "timeout")
    assert desk.answer(frozen, request) == "accepted" and desk.count() == (1, 1, 0)

    changed = upload(desk.client, path, workspace(desk.client, path), "修復時改寫的研究結論。", base=frozen["id"])
    assert changed.status_code == 201, changed.text
    assert changed.json()["stage"] == "review_required"

    # Immediately upon substantive revision (before publication scope), repairing the old store must stay stopped.
    bundles._failures.clear()
    desk.world.modules["M08"].repository.atomic(lambda state: [setattr(job, "next_attempt_at", None) for job in state.jobs.values()])
    for _ in range(3):
        desk.world.tick()
    assert desk.count() == (1, 1, 0)
    early_old = desk.outcome(frozen)
    assert early_old["reading"]["state"] == "blocked" and early_old["blocker"]["code"] == "package_replaced"

    draft = changed.json()["versions"][0]
    scoped = desk.scope(path, draft, desk.approve(path, draft), "改寫後的合成對客訊號", action="update",
                        supersedes_recommendation_version_id=advice)
    assert scoped.status_code == 201, scoped.text
    desk.approve(path, scoped.json()["versions"][0])
    second = desk.freeze(path)
    assert second["signature_id"] is None and second["report_content_sha256"] != frozen["report_content_sha256"]

    # The old store is repaired and its retry falls due. The replaced package still stays stopped.
    bundles._failures.clear()
    desk.world.modules["M08"].repository.atomic(lambda state: [setattr(job, "next_attempt_at", None) for job in state.jobs.values()])
    for _ in range(3):
        desk.world.tick()
    assert desk.count() == (1, 1, 0)
    old = desk.outcome(frozen)
    assert old["signature"]["evidence"]["matches_report"] and old["reading"]["state"] == "blocked"
    assert old["blocker"]["code"] == "package_replaced" and old["delivery"]["items"][0]["state"] == "waiting_basis"
    assert desk.answer(second, desk.sign(second).json()) == "accepted"
    assert desk.outcome(second)["reading"]["state"] == "readable" and desk.count() == (2, 2, 1)


def test_uc07_c_published_history_stays_readable_after_subsequent_draft(desk):
    path, frozen = desk.ready(decision_handoff(desk.client))
    assert desk.answer(frozen, desk.sign(frozen).json()) == "accepted"
    assert desk.outcome(frozen)["reading"]["state"] == "readable" and desk.count() == (1, 1, 1)
    draft = upload(desk.client, path, workspace(desk.client, path), "發布後的後續草稿修訂。", base=frozen["id"])
    assert draft.status_code == 201, draft.text
    assert desk.outcome(frozen)["reading"]["state"] == "readable" and desk.count() == (1, 1, 1)


# ---- UC-07-D -----------------------------------------------------------------

def item(version):
    return {name: version[name] for name in ("report_content_sha256", "bundle_manifest_sha256", "required_review_ids", "version")
            } | {"report_version_id": version["id"]}


def test_uc07_d_n01_and_e01_a_batch_signs_only_the_confirmed_list(desk):
    text = "同一份合成研究，支持多筆已形成的決策。"
    decisions = [decision_handoff(desk.client), *(another_decision(desk) for _ in range(3))]
    (path_a, first), (_, second), (path_c, third) = (desk.ready(row, text) for row in decisions[:3])
    fourth = f"{API}/review-cases/{decisions[3]['review_case_id']}"
    draft = upload(desk.client, fourth, workspace(desk.client, fourth), text).json()["versions"][0]
    late = desk.scope(fourth, draft, desk.approve(fourth, draft), "尚未覆核的合成訊號").json()["versions"][0]

    listed = matches(desk.get(f"/report-versions/{first['id']}/signing-candidates"), "SigningCandidateList")["items"]
    assert listed[0]["id"] == first["id"]
    assert {row["id"]: row["blocked_reason"] for row in listed} == {
        first["id"]: None, second["id"]: None, third["id"]: None, late["id"]: "review_incomplete"}

    # One item changes after the list was read. Nothing is sent, and only that item is named.
    chosen = {"items": [item(first), item(second), item(third)], "credential_id": desk.credential, "signing_intent_confirmed": True,
              "exclusions": [{"report_version_id": late["id"], "reason_code": "review_incomplete"}]}
    step = desk.client.post(f"{path_c}/return-to-source", headers={
        **auth("analyst"), "If-Match": workspace(desk.client, path_c).headers["etag"], "Idempotency-Key": "uc07-d-return"},
        json={"issues": [{"category": "risk", "description": "新增匯率風險", "responsible_role": "analyst"}]})
    assert step.status_code == 201, step.text
    refused = desk.post("/signing-batches", chosen, key="uc07-d-batch-1")
    assert refused.status_code == 409 and refused.json()["code"] == "signing_batch_changed"
    assert [(row["field"], row["code"]) for row in refused.json()["field_errors"]] == [(third["id"], "research_issues_open")]
    assert desk.count() == (0, 0, 0)
    assert desk.client.get(f"{API}/signing-batches/by-request/uc07-d-batch-1", headers=auth("analyst-signer")).status_code == 404

    # The unaffected two are confirmed again as a new, explicit list.
    confirmed = {**chosen, "items": [item(first), item(second)], "exclusions": [
        *chosen["exclusions"], {"report_version_id": third["id"], "reason_code": "content_changed"}]}
    batch = desk.post("/signing-batches", confirmed, key="uc07-d-batch-2")
    assert batch.status_code == 202, batch.text
    value = matches(batch.json(), "SigningBatch")
    assert [row["state"] for row in value["items"]] == ["waiting", "waiting"] and len(value["exclusions"]) == 2
    again = desk.post("/signing-batches", confirmed, key="uc07-d-batch-2")
    assert again.headers["idempotency-replayed"] == "true" and desk.count() == (2, 0, 0)
    assert desk.get("/signing-batches/by-request/uc07-d-batch-2")["id"] == value["id"]
    assert desk.post("/signing-batches", {**confirmed, "exclusions": []}, key="uc07-d-batch-2").status_code == 409

    # One is signed and one is refused. Each keeps its own result, and a later decision is not swept in.
    another = another_decision(desk)
    attempts = [desk.outcome(row)["signature"]["attempts"][0] for row in (first, second)]
    requests = [{"id": row["signature_request_id"], "provider_session_ref": row["provider_ref"]} for row in attempts]
    assert desk.answer(first, requests[0]) == "accepted"
    assert desk.answer(second, requests[1], "failed") == "accepted"
    final = desk.get(f"/signing-batches/{value['id']}")
    assert [row["state"] for row in final["items"]] == ["verified", "failed"]
    assert desk.count() == (2, 1, 1)
    assert desk.outcome(first)["reading"]["state"] == "readable"
    assert workspace(desk.client, path_c).json()["open_issues"][0]["description"] == "新增匯率風險"
    assert another["review_case_id"] not in json.dumps(final)
    assert final["exclusions"] == confirmed["exclusions"]
    for excluded, decision in zip(final["exclusions"], (decisions[3], decisions[2]), strict=True):
        version_id = excluded["report_version_id"]
        original = desk.outcome({"id": version_id})
        assert (original["report_version_id"], original["review_case_id"]) == (version_id, decision["review_case_id"])
        assert original["signature"]["state"] == "not_requested"
    assert desk.count() == (2, 1, 1)


def test_uc07_d_a_batch_refuses_mixed_research_duplicates_and_missing_intent(desk):
    first, second = decision_handoff(desk.client), another_decision(desk)
    _, one = desk.ready(first, "第一份合成研究。")
    _, two = desk.ready(second, "第二份不同的合成研究。")
    base = {"items": [item(one)], "exclusions": [], "credential_id": desk.credential, "signing_intent_confirmed": True}
    for change, code in (
        ({"items": [item(one), item(two)]}, "signing_batch_mixed_research"), ({"items": [item(one), item(one)]}, "signing_batch_duplicate_item"),
        ({"signing_intent_confirmed": False}, "validation_failed"), ({"items": []}, "validation_failed"),
    ):
        refused = desk.post("/signing-batches", {**base, **change})
        assert refused.status_code == 422 and refused.json()["code"] == code, refused.text
    unqualified = desk.post("/signing-batches", {**base, "credential_id": str(uuid4())})
    assert unqualified.status_code == 403 and desk.count() == (0, 0, 0)


def between_sends(desk, monkeypatch, step):
    """Run one step after the first item is reserved and before the next one is sent."""
    create, waiting = desk.provider.create_session, [step]

    def paused(**fields):
        if waiting:
            waiting.pop()()
        return create(**fields)

    monkeypatch.setattr(desk.provider, "create_session", paused)


def same_text_pair(desk):
    text = "同一份合成研究，支持兩筆已形成的決策。"
    return [desk.ready(row, text)[1] for row in (decision_handoff(desk.client), another_decision(desk))]


@pytest.mark.parametrize("other", ["standalone", "batch"])
def test_uc07_d_a_batch_never_takes_the_result_of_a_request_it_did_not_send(desk, monkeypatch, other):
    """The same signer signs the second item on its own, or in another batch, while the first is being sent."""
    first, second = same_text_pair(desk)
    base = {"exclusions": [], "credential_id": desk.credential, "signing_intent_confirmed": True}
    elsewhere = TestClient(desk.client.app)
    sent = []

    def sign_second():
        if other == "standalone":
            path, body, etag = f"/report-versions/{second['id']}/signature", desk.body(second), {"If-Match": f'"{second["version"]}"'}
        else:
            path, body, etag = "/signing-batches", {**base, "items": [item(second)]}, {}
        sent.append(elsewhere.post(f"{API}{path}", json=body, headers={
            **auth("analyst-signer"), "Idempotency-Key": "review-other-001", **etag}))

    between_sends(desk, monkeypatch, sign_second)
    body = {**base, "items": [item(first), item(second)]}
    batch = desk.post("/signing-batches", body, key="review-batch-001")
    assert batch.status_code == 202 and sent[0].status_code == 202, sent[0].text
    value = matches(batch.json(), "SigningBatch")
    assert [row["state"] for row in value["items"]] == ["waiting", "not_sent"]

    attempt = desk.outcome(second)["signature"]["attempts"]
    assert len(attempt) == 1
    assert desk.answer(second, {"id": attempt[0]["signature_request_id"], "provider_session_ref": attempt[0]["provider_ref"]}) == "accepted"
    assert desk.outcome(second)["signature"]["state"] == "verified"
    for path in (f"/signing-batches/{value['id']}", "/signing-batches/by-request/review-batch-001"):
        assert [row["state"] for row in desk.get(path)["items"]] == ["waiting", "not_sent"]
    again = desk.post("/signing-batches", body, key="review-batch-001")
    assert again.headers["idempotency-replayed"] == "true"
    assert [row["state"] for row in again.json()["items"]] == ["waiting", "not_sent"]
    if other == "batch":
        assert [row["state"] for row in desk.get(f"/signing-batches/{sent[0].json()['id']}")["items"]] == ["verified"]
    assert desk.count() == (2, 1, 1)


def test_uc07_d_a_timed_out_item_stays_with_its_batch_and_a_later_request_does_not(desk, monkeypatch):
    """The second item has a timeout receipt but no provider handle. It is still this batch's own request."""
    first, second = same_text_pair(desk)
    create, calls = desk.provider.create_session, []

    def second_times_out(**fields):
        calls.append(fields["signature_request_id"])
        desk.provider.failure_mode = "timeout" if len(calls) == 2 else None
        return create(**fields)

    monkeypatch.setattr(desk.provider, "create_session", second_times_out)
    body = {"items": [item(first), item(second)], "exclusions": [], "credential_id": desk.credential, "signing_intent_confirmed": True}
    batch = desk.post("/signing-batches", body, key="review-batch-002")
    desk.provider.failure_mode = None
    assert batch.status_code == 202, batch.text
    path = f"/signing-batches/{batch.json()['id']}"

    def states():
        return [row["state"] for row in desk.get(path)["items"]]

    assert states() == ["waiting", "unknown"]
    assert desk.post("/signing-batches", body, key="review-batch-002").json() == batch.json() and len(calls) == 2
    assert desk.ask(second).json()["result"] == "not_found" and states() == ["waiting", "not_found"]

    # Confirmed again on its own. The batch keeps what became of the request it sent.
    current = desk.get(f"/report-versions/{second['id']}")
    retried = desk.sign(current)
    assert retried.status_code == 202, retried.text
    assert desk.answer(current, retried.json()) == "accepted"
    assert desk.outcome(second)["signature"]["state"] == "verified" and states() == ["waiting", "not_found"]


def test_uc07_d_an_answered_item_refuses_another_query_and_signing_again_keeps_the_batch(desk):
    """The callback came first. The query sends nothing, and the outcome and the batch already agree."""
    first, second = same_text_pair(desk)
    batch = desk.post("/signing-batches", {"items": [item(first), item(second)], "exclusions": [],
                                           "credential_id": desk.credential, "signing_intent_confirmed": True})
    assert batch.status_code == 202, batch.text
    path = f"/signing-batches/{batch.json()['id']}"

    def states():
        return [row["state"] for row in desk.get(path)["items"]]

    attempt = desk.outcome(first)["signature"]["attempts"][0]
    assert states() == ["waiting", "waiting"]
    assert desk.answer(first, {"id": attempt["signature_request_id"], "provider_session_ref": attempt["provider_ref"]}, "failed") == "accepted"
    refused = desk.ask(first)
    assert refused.status_code == 409 and refused.json()["code"] == "signature_already_settled"
    assert desk.outcome(first)["signature"]["state"] == "failed" and states() == ["failed", "waiting"]
    assert desk.count() == (2, 0, 0)

    current = desk.get(f"/report-versions/{first['id']}")
    retried = desk.sign(current)
    assert retried.status_code == 202, retried.text
    assert desk.outcome(first)["signature"]["state"] == "waiting" and states() == ["failed", "waiting"]
    assert desk.answer(current, retried.json()) == "accepted"
    assert desk.outcome(first)["signature"]["state"] == "verified" and states() == ["failed", "waiting"]


# ---- shared reading (UX5-RESEARCH-W05, BUS-20-02) ----------------------------

def test_shared_reading_is_reviewed_signed_and_separate_from_who_receives_the_advice(desk):
    path, frozen = desk.ready(decision_handoff(desk.client), common_reading={"source_distribution_ref": "SYN-REDISTRIBUTION-01"})
    authority = desk.world.service("M07", "common_report_authority")
    assert frozen["common_reading"]["source_distribution_ref"] == "SYN-REDISTRIBUTION-01"
    assert authority.current(desk.world.tenant_id, frozen["id"]) is None
    assert desk.answer(frozen, desk.sign(frozen).json()) == "accepted"
    grant = authority.current(desk.world.tenant_id, frozen["id"])
    version = desk.world.modules["M07"].repository.snapshot().versions[desk.world.tenant_id, frozen["id"]]
    assert (grant.signature_id, grant.content_sha256) == (version.signature_id, version.report_content_sha256)
    assert grant.audience == "active_members" and grant.evidence_sha256 == tuple(
        desk.world.assets[key].sha256 for key in version.evidence_snapshot_asset_ids)
    # M09 reads the same grant through its own checks. The audience of the advice is what was signed.
    from modules.legendflow_delivery.plugin import SyntheticReportEligibility

    assert SyntheticReportEligibility(desk.world)._common_grant(version, utc_now()) == grant
    assert version.audience_policy["service_codes"] == ["SYNTHETIC_RESEARCH"]
    revoked = desk.post(f"/signatures/{version.signature_id}/revocation", {
        "reason_code": "synthetic_revocation", "evidence_asset_id": desk.world.register_asset("revocation").asset_id,
        "effective_at": iso(utc_now()), "notify_recipients": False}, actor="compliance-supervisor", etag='"1"')
    assert revoked.status_code in {200, 201}, revoked.text
    assert authority.current(desk.world.tenant_id, frozen["id"]) is None
    assert desk.outcome(frozen)["signature"]["state"] == "revoked"


def test_a_report_without_shared_reading_grants_none(desk):
    _, frozen = desk.ready(decision_handoff(desk.client))
    assert desk.answer(frozen, desk.sign(frozen).json()) == "accepted"
    assert frozen["common_reading"] is None
    assert desk.world.service("M07", "common_report_authority").current(desk.world.tenant_id, frozen["id"]) is None


def test_member_research_is_private_from_download_to_signature(desk):
    from qa.test_ux_v4_decision import action, sample_case

    shared_text = "會員專屬與模型共用之合成研究正文。"
    client = desk.client
    received = action(client, action(client, sample_case(client, "member"), "take"), "supplement")
    decision = action(client, received, "assign_research", actor="research-supervisor",
                      analyst_id=str(PERSONAS_BY_KEY["analyst"].id)).json()
    path = f"{API}/review-cases/{decision['review_case_id']}"
    code = decision["event"]["instrument"]["instrument_code"]
    draft = upload(client, path, workspace(client, path), shared_text, instrument=code).json()["versions"][0]
    scope = matches(workspace(client, path).json(), "ResearchWorkbench")["download_scope"]
    assert {row["role"] for row in scope if row["name"].startswith("report-") or row["asset_id"] == draft["artifact"]["id"]} == {"member_private"}
    assert workspace(client, path, "analyst-2").status_code == 404
    assert client.get(f"{API}/report-versions/{draft['id']}/signing-package", headers=auth("analyst-signer")).status_code == 404

    checked = desk.approve(path, draft)
    shared = desk.scope(path, draft, checked, "會員專屬合成訊號", common_reading={"source_distribution_ref": "SYN-1"})
    assert shared.status_code == 422 and shared.json()["code"] == "RESEARCH_COMMON_READING_PRIVATE"
    scoped = desk.scope(path, draft, checked, "會員專屬合成訊號")
    assert scoped.status_code == 201, scoped.text
    desk.approve(path, scoped.json()["versions"][0])
    frozen = desk.freeze(path)

    # Model report with the exact same body text must never leak the member report after it is sent.
    _, model = desk.ready(decision_handoff(client), text=shared_text)
    before_candidates = [row["id"] for row in desk.get(f"/report-versions/{model['id']}/signing-candidates")["items"]]
    assert model["id"] in before_candidates and frozen["id"] in before_candidates

    # The signer reads the fixed version only. It is marked private, and another analyst learns nothing.
    package = matches(desk.get(f"/report-versions/{frozen['id']}/signing-package"), "SigningPackage")
    assert [row["role"] for row in package["attachments"] if row["published"]] == ["member_private"]
    assert package["report_text"] == shared_text and package["blockers"] == []
    for name in ("signing-package", "signing-outcome"):
        assert client.get(f"{API}/report-versions/{frozen['id']}/{name}", headers=auth("analyst-2")).status_code == 404
    assert client.get(f"{API}/report-versions/{draft['id']}", headers=auth("analyst-signer")).status_code == 404
    request = desk.sign(frozen)
    assert request.status_code == 202, request.text

    # Once sent, the member's report is closed to the signer again — including via another report's candidates.
    def closed():
        for name in ("", "/signing-package", "/signing-candidates"):
            desk.get(f"/report-versions/{frozen['id']}{name}", status=404)
        other_candidates = desk.get(f"/report-versions/{model['id']}/signing-candidates")["items"]
        assert frozen["id"] not in [row["id"] for row in other_candidates]
        assert "會員專屬合成訊號" not in json.dumps(other_candidates, ensure_ascii=False)

    closed()
    assert desk.outcome(frozen)["signature"]["state"] == "waiting"
    desk.get(f"/report-versions/{frozen['id']}/signing-outcome", "analyst-2", status=404)
    reads = desk.world.modules["M07"].repository.read(lambda state: [
        (row.action, row.result) for row in state.audit_events if row.actor_id == SIGNER and row.aggregate_id == frozen["id"]])
    assert ("m07.get_signing_outcome", "succeeded") in reads and ("m07.get_report_version", "rejected") in reads

    # A sent item can still be left out of a batch by name. An unknown one cannot.
    _, other = desk.ready(another_decision(desk))
    batch = {"items": [item(other)], "credential_id": desk.credential, "signing_intent_confirmed": True}
    left_out = [{"report_version_id": frozen["id"], "reason_code": "signature_pending"}]
    unknown = [{"report_version_id": str(uuid4()), "reason_code": "signature_pending"}]
    assert desk.post("/signing-batches", {**batch, "exclusions": unknown}).status_code == 404
    assert desk.post("/signing-batches", {**batch, "exclusions": left_out}).status_code == 202

    # Confirmed as not signed, the same package is read again before a new confirmation (UC-07-B step 4).
    desk.provider.settle(request.json()["provider_session_ref"], "failed")
    assert desk.ask(frozen).json()["result"] == "failed"
    assert desk.get(f"/report-versions/{frozen['id']}/signing-package")["report_text"] == shared_text
    reopened_candidates = [row["id"] for row in desk.get(f"/report-versions/{model['id']}/signing-candidates")["items"]]
    assert frozen["id"] in reopened_candidates
    again = desk.sign(desk.get(f"/report-versions/{frozen['id']}"))
    assert again.status_code == 202, again.text
    closed()
    member = desk.world.assets[frozen["report_asset_id"]].customer_id
    assert member and desk.answer(frozen, again.json(), customer=member) == "accepted"
    closed()
    done = desk.outcome(frozen)
    assert done["signature"]["state"] == "verified" and len(done["signature"]["attempts"]) == 2


def test_uc06_d_an_adopted_decision_version_is_compared_before_any_new_confirmation(desk):
    from qa.test_ux_v4_decision import event_from
    from qa.test_ux_v5_decision import SUPERVISOR, commit, confirm, handed_off, isolate, read, review_path

    client, world = desk.client, desk.world
    event = event_from(client, "model")
    accepted, assigned = handed_off(client, world, event)
    path, code = review_path(assigned), event["instrument"]["instrument_code"]
    draft = upload(client, path, workspace(client, path), "依原決策寫成的合成研究。", instrument=code).json()["versions"][0]
    desk.approve(path, draft)
    assert workspace(client, path).json()["stage"] == "scope_required"

    newer = {**event, "event_version": 2, "rationale": "來源更正後的理由（合成）"}
    confirm(world, newer)
    isolate(client, world, newer)
    assert workspace(client, path).json()["stage"] == "source_changed"
    commit(client, world, read(client, accepted["decision_case_id"], SUPERVISOR), "adopt_version", SUPERVISOR, reason="來源確認新版")

    value = matches(workspace(client, path).json(), "ResearchWorkbench")
    assert value["stage"] == "source_changed" and value["allowed_publication_scope"] is False
    fields = {row["field"]: (row["before"], row["after"]) for row in value["source_changes"]["fields"]}
    assert value["source_changes"]["kind"] == "decision" and fields["rationale"] == (event["rationale"], newer["rationale"])
    second = upload(client, path, workspace(client, path), "依新版決策重寫的合成研究。", base=draft["id"])
    assert second.status_code == 201, second.text
    assert second.json()["source_changes"] is None and second.json()["stage"] == "review_required"


# ---- the second review follows the policy --------------------------------------

def test_the_second_review_is_asked_for_only_when_the_policy_needs_it(desk):
    service = desk.world.service("M07", "service")
    path = f"{API}/review-cases/{decision_handoff(desk.client)['review_case_id']}"
    service.requires_compliance_review = lambda report, scope: False
    draft = upload(desk.client, path, workspace(desk.client, path), "不適用第二覆核的合成研究。").json()["versions"][0]
    done = review(desk.client, path, draft, "approve")
    assert done.json()["review_requirement"]["types"] == ["professional"] and done.json()["review_requirement"]["missing"] == []
    scoped = desk.scope(path, draft, done, "只需專業覆核的合成訊號")
    assert scoped.status_code == 201, scoped.text
    assert review(desk.client, path, scoped.json()["versions"][0], "approve").status_code == 201
    frozen = desk.freeze(path)
    assert desk.sign(frozen).status_code == 202


@pytest.mark.parametrize("traced", [True, False])
def test_failed_callback_after_lookup(desk, traced):
    _, version = desk.ready(decision_handoff(desk.client))
    request = desk.sign(version).json()
    if traced:
        desk.provider.settle(request["provider_session_ref"], "verified")
        assert desk.ask(version).json()["result"] == "established"
    assert desk.answer(version, request, result="failed") == ("quarantined" if traced else "accepted")
    signature = desk.outcome(version)["signature"]
    assert signature["can_retry"] is not traced
    if traced:
        assert signature["state"] == "mismatch"
        assert signature["attempts"][0]["reason_code"] == "provider_receipt_conflict"
        assert desk.answer(version, request) == "quarantined"
    assert desk.sign(desk.get(f"/report-versions/{version['id']}")).status_code == (409 if traced else 202)
    assert desk.count() == (1 if traced else 2, 0, 0)


@pytest.mark.parametrize("race", ["established", "conflict", "ordinary"])
def test_expiry_after_lookup(desk, monkeypatch, race):
    from workers.tasks.report_signature import tasks

    _, version = desk.ready(decision_handoff(desk.client))
    desk.sign(version).raise_for_status()
    repo = desk.world.modules["M07"].repository
    request, = repo.snapshot().signature_requests.values()
    monkeypatch.setattr(tasks, "utc_now", lambda: request.expires_at + timedelta(seconds=1))
    lookup = desk.provider.lookup

    def delayed(ref):
        stale = lookup(ref)
        monkeypatch.setattr(desk.provider, "lookup", lookup)
        if race != "ordinary":
            desk.provider.settle(ref, "verified")
            assert desk.ask(version).json()["result"] == "established"
            if race == "conflict":
                desk.provider.settle(ref, "failed")
                assert desk.ask(version).json()["result"] == "unknown"
        return stale

    monkeypatch.setattr(desk.provider, "lookup", delayed)
    result = tasks.SignatureExpiryReconciler(repo, desk.provider).run_once("expiry")
    ordinary = race == "ordinary"
    assert (result.expired, result.skipped) == ((1, 0) if ordinary else (0, 1))
    signature = desk.outcome(version)["signature"]
    assert signature["state"] == {"ordinary": "expired", "conflict": "mismatch", "established": "established"}[race]
    assert signature["can_retry"] is ordinary
    assert desk.sign(desk.get(f"/report-versions/{version['id']}")).status_code == (202 if ordinary else 409)
    assert desk.count() == (2 if ordinary else 1, 0, 0)


def test_uc06_c_answered_issues_return_to_the_raising_duty(desk):
    from tests.modules.research.test_ux5_review_subflow_behavior import judge, step

    client = desk.client
    decision = decision_handoff(client)
    path = f"{API}/review-cases/{decision['review_case_id']}"
    draft = upload(client, path, workspace(client, path), "合成研究稿", instrument=decision["event"]["instrument"]["instrument_code"])
    assert draft.status_code == 201, draft.text
    returned = judge(client, path, draft.json()["versions"][0], "request_evidence", key="uc06-c-duty", issues=[
        {"category": "source", "description": "缺少來源", "responsible_role": "research_ops"},
        {"category": "risk", "description": "缺少風險說明", "responsible_role": "analyst"},
    ])
    assert returned.status_code == 201, returned.text
    first, last = returned.json()["open_issues"]
    partial = step(client, path, "issue-responses", {"responses": [{"issue_id": first["id"], "response": "見年報"}]})
    assert partial.status_code == 201, partial.text
    assert [row["state"] for row in partial.json()["open_issues"]] == ["answered", "open"]
    assert partial.json()["stage"] == "source_insufficient"
    assert "respond_issues" in partial.json()["allowed_actions"]
    assert "resolve_issues" not in partial.json()["allowed_actions"]

    body = {"responses": [{"issue_id": last["id"], "response": "見風險附註"}]}
    answered = step(client, path, "issue-responses", body, snapshot=partial)
    assert answered.status_code == 201, answered.text
    for actor, can_resolve in (("analyst", False), ("analyst-reviewer", True), ("compliance-reviewer", False)):
        view = matches(workspace(client, path, actor=actor).json(), "ResearchWorkbench")
        assert [(row["state"], row["raised_as"]) for row in view["open_issues"]] == [("answered", "professional")] * 2
        assert "respond_issues" not in view["allowed_actions"]
        assert ("resolve_issues" in view["allowed_actions"]) is can_resolve
        assert view["stage"] == answered.json()["stage"] == "review_required"
    assert step(client, path, "issue-responses", body).status_code == 409


def test_analyst_adjudicates_existing_report(desk):
    from tests.modules.research.test_ux5_review_subflow_behavior import step

    path, version = desk.ready(decision_handoff(desk.client))
    issue = {"category": "source", "description": "補充營收依據", "responsible_role": "research_ops"}
    raised = step(desk.client, path, "return-to-source", {"issues": [issue]})
    assert raised.status_code == 201
    key = raised.json()["open_issues"][0]["id"]
    body = {"issue_ids": [key], "note": "核對說明正確"}
    for index in range(2):
        before = workspace(desk.client, path)
        reply = step(desk.client, path, "issue-responses", {"responses": [{"issue_id": key, "response": "補件說明"}]})
        assert reply.status_code == 201
        assert "resolve_issues" in reply.json()["allowed_actions"]
        assert "respond_issues" not in reply.json()["allowed_actions"]
        assert reply.json()["stage"] == "review_required"
        assert reply.json()["open_issues"][0]["raised_as"] == "analyst"
        assert "resolve_issues" not in workspace(desk.client, path, actor="analyst-reviewer").json()["allowed_actions"]
        assert desk.sign(version).status_code == 409
        assert step(desk.client, path, "issue-resolutions", body, snapshot=before).status_code == 412
        assert step(desk.client, path, "issue-resolutions", body, actor="analyst-reviewer").status_code == 409
        if index == 0:
            returned = step(desk.client, path, "return-to-source", {"issues": [{**issue, "issue_id": key, "description": "補件無關"}]})
            assert returned.status_code == 201
            assert [(row["id"], row["state"]) for row in returned.json()["open_issues"]] == [(key, "open")]
    resolved = step(desk.client, path, "issue-resolutions", body)
    assert resolved.status_code == 201 and resolved.json()["stage"] == "ready_to_sign"
    assert desk.sign(version).status_code == 202


def test_return_assignee_conflict_before_callback(desk):
    from tests.modules.research.test_ux5_review_subflow_behavior import propose_people_conflict

    path, version = desk.ready(decision_handoff(desk.client))
    request = desk.sign(version).json()
    instrument = version["decision_scope"]["instrument"]
    propose_people_conflict(desk.client, desk.world, persona="analyst",
                            instrument=f"{instrument['market']}:{instrument['instrument_code']}")
    assert workspace(desk.client, path).json()["stage"] == "eligibility_blocked"
    assert desk.answer(version, request) == "quarantined"
    assert desk.count() == (1, 0, 0)
    supervisor = workspace(desk.client, path, actor="research-supervisor").json()
    moved = desk.client.post(f"{path}/assignment", headers={
        **auth("research-supervisor"), "If-Match": f'"{supervisor["case_version"]}"', "Idempotency-Key": "pending-reassign",
    }, json={"assignee_id": str(PERSONAS_BY_KEY["analyst-2"].id), "reason_code": "research_assignee_conflict"})
    assert moved.status_code == 200, moved.text
    assert desk.answer(version, request) == "quarantined" and desk.count() == (1, 0, 0)
    taken = workspace(desk.client, path, actor="analyst-2")
    assert taken.json()["takeover"]["required"]
    confirmed = desk.client.post(f"{path}/takeover-confirmation", headers={
        **auth("analyst-2"), "If-Match": taken.headers["etag"], "Idempotency-Key": "pending-confirm",
    }, json={"report_version_id": version["id"], "note": "已重驗原簽署內容"})
    assert confirmed.status_code == 201, confirmed.text
    assert desk.answer(version, request) == "accepted"
    assert desk.count() == (1, 1, 1)


@pytest.mark.parametrize("late", [False, True])
def test_return_session_window(desk, monkeypatch, late):
    _, version = desk.ready(decision_handoff(desk.client))
    first = desk.sign(version).json()
    before = iso(utc_now())
    desk.provider.settle(first["provider_session_ref"], "cancelled")
    assert desk.ask(version).json()["result"] == "cancelled"
    second = desk.sign(desk.get(f"/report-versions/{version['id']}")).json()
    within = iso(utc_now())
    if late:
        monkeypatch.setattr(desk.world.service("M07", "service"), "_clock", lambda: utc_now() + timedelta(hours=2))
    assert desk.answer(version, second, signed_at=within if late else before) == ("accepted" if late else "quarantined")
    assert desk.count() == (2, int(late), int(late))


@pytest.mark.parametrize("boundary", ["early", "future", "expired"])
def test_callback_rejects_out_of_window_signature(desk, monkeypatch, boundary):
    _, version = desk.ready(decision_handoff(desk.client))
    session = desk.sign(version).json()
    repo = desk.world.modules["M07"].repository
    request = repo.snapshot().signature_requests[desk.world.tenant_id, session["id"]]
    second = timedelta(seconds=1)
    now = request.expires_at if boundary == "expired" else request.requested_at + second
    monkeypatch.setattr(desk.world.service("M07", "service"), "_clock", lambda: now)
    signed_at = {
        "early": request.requested_at - second,
        "future": now + second,
        "expired": request.expires_at,
    }[boundary]
    assert desk.answer(version, session, signed_at=iso(signed_at)) == "quarantined"
    assert any(row.reason_code == "signed_at_out_of_window" for row in repo.snapshot().audit_events)
    assert desk.count() == (1, 0, 0)


@pytest.mark.parametrize("source", ["worker", "cancelled", "repeat_failure"])
def test_return_contradictions(desk, monkeypatch, source):
    from workers.tasks.report_signature import tasks

    _, version = desk.ready(decision_handoff(desk.client))
    first = desk.sign(version).json()
    ref = first["provider_session_ref"]
    signed_at = iso(utc_now())
    if source == "worker":
        repo = desk.world.modules["M07"].repository
        request, = repo.snapshot().signature_requests.values()
        monkeypatch.setattr(tasks, "utc_now", lambda: request.expires_at + timedelta(seconds=1))
        monkeypatch.setattr(desk.world.service("M07", "service"), "_clock", tasks.utc_now)
        desk.provider.settle(ref, "verified")
        assert tasks.SignatureExpiryReconciler(repo, desk.provider).run_once("expiry").manual_review == 1
        desk.provider.settle(ref, "failed")
        assert desk.ask(version).json()["result"] == "unknown"
    else:
        desk.provider.settle(ref, "cancelled")
        assert desk.ask(version).json()["result"] == "cancelled"
        assert desk.answer(version, first, "failed" if source == "repeat_failure" else "verified",
                           signed_at=signed_at) == "quarantined"
    signature = desk.outcome(version)["signature"]
    current = desk.get(f"/report-versions/{version['id']}")
    if source == "repeat_failure":
        assert signature["can_retry"] and desk.sign(current).status_code == 202
        assert desk.count() == (2, 0, 0)
        return
    assert signature["state"] == "mismatch" and not signature["can_retry"]
    package = desk.get(f"/report-versions/{version['id']}/signing-package")
    assert "provider_receipt_conflict" in [stop["code"] for stop in package["blockers"]]
    candidates = desk.get(f"/report-versions/{version['id']}/signing-candidates")
    assert candidates["items"][0]["blocked_reason"] == "signature_pending"
    assert desk.sign(current).status_code == 409
    assert desk.post("/signing-batches", {"items": [item(current)], "exclusions": [],
                                         "credential_id": desk.credential, "signing_intent_confirmed": True}).status_code == 409
    assert desk.count() == (1, 0, 0)


def test_return_stale_query(desk):
    _, version = desk.ready(decision_handoff(desk.client))
    first = desk.sign(version).json()
    desk.provider.settle(first["provider_session_ref"], "cancelled")
    assert desk.ask(version, key="first-query").json()["result"] == "cancelled"
    second = desk.sign(desk.get(f"/report-versions/{version['id']}")).json()
    desk.provider.settle(second["provider_session_ref"], "failed")
    path = f"/report-versions/{version['id']}/signature-query"
    assert desk.post(path, {}).status_code == 422
    stale = desk.post(path, {"signature_request_id": first["id"]})
    assert stale.status_code == 409, stale.text
    assert desk.post(path, {"signature_request_id": second["id"]}, key="first-query").status_code == 409
    assert desk.outcome(version)["signature"]["state"] == "waiting"
    assert desk.ask(version).json()["result"] == "failed"
    assert desk.count() == (2, 0, 0)


def test_return_expired_reservation(desk, monkeypatch):
    _, version = desk.ready(decision_handoff(desk.client), valid_until=iso(utc_now() + timedelta(minutes=5)))
    monkeypatch.setattr(desk.world.service("M07", "service"), "_clock", lambda: utc_now() + timedelta(minutes=6))
    assert desk.sign(version).status_code == 409
    assert not desk.provider._sessions and desk.count() == (0, 0, 0)


def test_return_batch_expires_between_reservations(desk, monkeypatch):
    first, second = same_text_pair(desk)
    service = desk.world.service("M07", "service")

    def advance():
        monkeypatch.setattr(service, "_clock", lambda: utc_now() + timedelta(days=31))

    between_sends(desk, monkeypatch, advance)
    batch = desk.post("/signing-batches", {
        "items": [item(first), item(second)], "exclusions": [],
        "credential_id": desk.credential, "signing_intent_confirmed": True,
    })
    assert batch.status_code == 202, batch.text
    assert [row["state"] for row in batch.json()["items"]] == ["unknown", "not_sent"]
    assert len(desk.provider._sessions) == 1 and desk.count() == (1, 0, 0)


@pytest.mark.parametrize("case", [
    "lost_failed", "lost_bundle", "worker_content", "lost_ok", "worker_ok",
    "lost_failure_first", "worker_failure_first",
])
def test_manual_evidence_before_query(desk, monkeypatch, case):
    from workers.tasks.report_signature import tasks

    _, version = desk.ready(decision_handoff(desk.client))
    repo = desk.world.modules["M07"].repository
    if case.startswith("lost"):
        desk.provider.failure_mode = "lost_response"
        assert desk.sign(version).status_code == 503
        desk.provider.failure_mode = None
    else:
        assert desk.sign(version).status_code == 202
    request, = repo.snapshot().signature_requests.values()
    ref, = desk.provider._sessions
    session = {"id": request.id, "provider_session_ref": ref}
    signed_at = iso(utc_now())
    desk.provider.settle(ref, "verified")
    if case.startswith("worker"):
        monkeypatch.setattr(tasks, "utc_now", lambda: request.expires_at + timedelta(seconds=1))
        monkeypatch.setattr(desk.world.service("M07", "service"), "_clock", tasks.utc_now)
        assert tasks.SignatureExpiryReconciler(repo, desk.provider).run_once("expiry").manual_review == 1
    changes = {"lost_bundle": {"bundle_manifest_sha256": "f" * 64},
               "worker_content": {"report_content_sha256": "f" * 64}}
    if case.endswith("_failure_first"):
        assert desk.answer(version, session, result="failed") == "quarantined"
    else:
        assert desk.answer(version, session, signed_at=signed_at, **changes.get(case, {})) == "quarantined"
    if case == "lost_failed":
        desk.provider.settle(ref, "failed")
    if case.endswith("_ok"):
        assert desk.ask(version).json()["result"] == "established"
        assert desk.answer(version, session, signed_at=signed_at) == "accepted"
        assert desk.count() == (1, 1, 1)
        return
    assert desk.ask(version).json()["result"] == "unknown"
    desk.provider.settle(ref, "verified")
    assert desk.ask(version).json()["result"] == "unknown"
    assert desk.answer(version, session, signed_at=signed_at) == "quarantined"
    signature = desk.outcome(version)["signature"]
    assert signature["state"] == "mismatch" and not signature["can_retry"]
    current = desk.get(f"/report-versions/{version['id']}")
    assert desk.sign(current).status_code == 409
    assert desk.post("/signing-batches", {"items": [item(current)], "exclusions": [],
                                         "credential_id": desk.credential, "signing_intent_confirmed": True}).status_code == 409
    assert desk.count() == (1, 0, 0)


@pytest.mark.parametrize("action,block", [
    ("withdrawn", "decision_ended"), ("retry", "decision_ended"),
    ("conflict", "decision_conflict"), ("adopt_version", "decision_version_changed"),
    ("retain_original", None),
])
def test_repair_rechecks_decision(desk, action, block):
    from qa.test_ux_v4_decision import event_from
    from qa.test_ux_v5_decision import (
        SERVICE_CODE, SUPERVISOR, commit, confirm, handed_off, isolate, notify, onboard_customer,
        read, seed_configuration, subscribe,
    )

    client, world = desk.client, desk.world
    event = event_from(client, "model")
    if action != "retry":
        customer = onboard_customer(desk.seed, seed_configuration(desk.seed), "member-a", "合成會員甲", "+886900008720")
        subscribe(world, desk.seed, customer, event["portfolio"]["portfolio_ref"])
    accepted, assigned = handed_off(client, world, event)
    _, version = desk.ready(assigned.json(), audience_policy={
        "policy_id": str(uuid4()), "policy_version": "v5-audience-1", "service_codes": [SERVICE_CODE],
        "restriction_policy_version": "v5-restriction-1"})
    bundles = world.service("M08", "report_bundles")
    bundles.fail(world.tenant_id, version["id"], version["recommendation_version_ids"][0], "timeout")
    assert desk.answer(version, desk.sign(version).json()) == "accepted"
    assert desk.count() == (1, 1, 0)

    def repair_queue(state):
        for job in state.jobs.values():
            if action == "retry":
                job.next_attempt_at = None
            else:
                job.status, job.last_error_code = "dead_letter", "report_bundle_timeout"

    def decide(choice):
        commit(client, world, read(client, accepted["decision_case_id"], SUPERVISOR), choice,
               SUPERVISOR, reason="已核對來源")

    if action in {"withdrawn", "retry"}:
        notify(world, event, "withdrawn")
        world.service("M05", "delivery_decisions").apply_source_notices()
    else:
        newer = {**event, "event_version": 2, "rationale": "來源更正後的理由（合成）"}
        confirm(world, newer)
        isolate(client, world, newer)
        if action != "conflict":
            decide(action)
    world.modules["M08"].repository.atomic(repair_queue)
    bundles._failures.clear()
    for _ in range(3):
        world.tick()
    if block:
        assert desk.count() == (1, 1, 0)
        outcome = desk.outcome(version)
        assert outcome["reading"]["state"] == "blocked" and outcome["blocker"]["code"] == block
        assert outcome["delivery"]["waiting_count"] == 1
        if action != "conflict":
            return
        from qa.test_ux_v4_decision import action as resolve

        # The command also drives the relay, so this time one publication is expected.
        kept = resolve(client, read(client, accepted["decision_case_id"], SUPERVISOR), "retain_original",
                       actor=SUPERVISOR, reason="已核對原決策")
        assert kept.status_code == 200, kept.text
        for _ in range(3):
            world.tick()
    assert desk.count() == (1, 1, 1)
    _check_receipts(desk, version)
    assert desk.get(f"/member/reports/{version['id']}/access", "member-a")


def test_history_cannot_return_current_version(desk):
    path, version = desk.ready(decision_handoff(desk.client))
    current = workspace(desk.client, path)
    old = workspace(desk.client, path, version_id=current.json()["versions"][-1]["id"])
    issue = {"category": "source", "description": "來源缺漏請補正", "responsible_role": "research_ops"}

    def submit(view):
        return desk.client.post(f"{path}/return-to-source", headers={
            **auth("analyst"), "If-Match": view.headers["etag"], "Idempotency-Key": f"history-{uuid4()}",
        }, json={"issues": [issue]})

    assert old.headers["etag"].strip('"').isdecimal() and old.headers["etag"] != current.headers["etag"]
    assert submit(old).status_code == 412
    closed = desk.client.post(f"{path}/not-adopt", headers={
        **auth("analyst"), "If-Match": old.headers["etag"], "Idempotency-Key": f"history-{uuid4()}",
    }, json={"reason": "舊版檢視不應結案"})
    assert closed.status_code == 412
    assert old.json()["allowed_actions"] == [] and not old.json()["allowed_upload"]
    assert old.json()["signing"] is None
    assert not workspace(desk.client, path).json()["open_issues"]
    result = submit(workspace(desk.client, path))
    assert result.status_code == 201 and result.json()["open_issues"][0]["version_number"] == 2
    assert desk.sign(version).status_code == 409


def test_repair_return_retry_and_sign_order(desk, monkeypatch):
    from tests.modules.research.test_ux5_review_subflow_behavior import step

    path, version = desk.ready(decision_handoff(desk.client))
    before = workspace(desk.client, path)
    issue = {"category": "source", "description": "補充營收依據", "responsible_role": "research_ops"}
    other = TestClient(desk.client.app, raise_server_exceptions=False)

    def send():
        return step(other, path, "return-to-source", {"issues": [issue]}, snapshot=before, key="review-issue-save-001")

    register = desk.world.register_asset

    def outage(label, **kwargs):
        if label == "ux5-research-issues":
            raise TimeoutError()
        return register(label, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(desk.world, "register_asset", outage)
        assert send().status_code == 503
    assert workspace(desk.client, path).headers["etag"] == before.headers["etag"]
    review_service = desk.world.service("M06", "service")
    record = review_service.record_research_step

    def lost_reply(*args, **kwargs):
        record(*args, **kwargs)
        raise TimeoutError()

    with monkeypatch.context() as patch:
        patch.setattr(review_service, "record_research_step", lost_reply)
        assert send().status_code == 201
    assert len(send().json()["open_issues"]) == 1
    assert desk.sign(version).status_code == 409
    assert desk.count() == (0, 0, 0)


@pytest.mark.parametrize("failure", ["lineage", "timeout", "lost_reply"])
def test_repair_scope_retry(desk, monkeypatch, failure):
    path, *_ = make_case(desk.client, desk.world)
    before = workspace(desk.client, path)
    draft = desk.client.post(f"{path}/research-versions/adopt-source", headers=adopt_headers(before),
                             json=adoption(before)).json()["versions"][0]
    checked = desk.approve(path, draft)
    if failure == "lineage":
        assert desk.scope(path, draft, checked, "合成對客建議更新", action="update",
                          supersedes_recommendation_version_id=str(uuid4())).status_code == 422
    else:
        service = desk.world.service("M08", "service")
        create = service.create_recommendation_version

        def interrupted(*args, **kwargs):
            if failure == "lost_reply":
                create(*args, **kwargs)
            raise TimeoutError()

        with monkeypatch.context() as patch:
            patch.setattr(service, "create_recommendation_version", interrupted)
            patch.setattr(desk, "client", TestClient(desk.client.app, raise_server_exceptions=False))
            failed = desk.scope(path, draft, checked, "合成對客建議進場")
            assert failed.status_code == 503
    assert len(workspace(desk.client, path).json()["versions"]) == 1
    if failure != "lineage":
        request = failed.request
        scoped = desk.client.post(request.url, headers=request.headers, content=request.content)
    else:
        scoped = desk.scope(path, draft, checked, "合成對客建議進場")
    assert scoped.status_code == 201, scoped.text
    approved = desk.approve(path, scoped.json()["versions"][0]).json()["versions"][0]
    repo = desk.world.modules["M08"].repository
    intact = repo.snapshot()
    assert len(intact.versions) == 1
    if failure == "lineage":
        broken = repo.snapshot()
        next(iter(broken.versions.values())).supporting_report_version_ids.clear()
        repo.replace_for_test(broken)
        assert not workspace(desk.client, path).json()["signing"]["can_freeze"]
        blocked = desk.post(f"/report-versions/{approved['id']}/freeze", {
            "report_content_sha256": approved["report_content_sha256"], "bundle_manifest_sha256": approved["bundle_manifest_sha256"],
            "required_review_ids": [row["id"] for row in approved["reviews"]], "canonicalization": "RFC8785",
        }, actor="analyst", etag=f'"{approved["version"]}"')
        assert blocked.status_code == 409 and blocked.json()["code"] == "research_recommendation_missing"
        repo.replace_for_test(intact)
    version = desk.freeze(path)
    assert desk.answer(version, desk.sign(version).json()) == "accepted"
    assert desk.count() == (1, 1, 1)


def test_repair_missing_link(desk):
    _, version = desk.ready(decision_handoff(desk.client))
    repo = desk.world.modules["M08"].repository
    broken = repo.snapshot()
    broken.versions.clear()
    repo.replace_for_test(broken)
    assert desk.get(f"/report-versions/{version['id']}/signing-package")["blockers"]
    assert desk.get(f"/report-versions/{version['id']}/signing-candidates")["items"][0]["blocked_reason"] == "research_blocked"
    assert desk.sign(version).status_code == 409
    assert desk.post("/signing-batches", {"items": [item(version)], "credential_id": desk.credential,
                     "signing_intent_confirmed": True, "exclusions": []}).status_code == 409
    assert desk.count() == (0, 0, 0)


@pytest.mark.parametrize("fault", ["lost", "mismatch", "qualification", "qualification_after_query"])
def test_repair_original_callback(desk, monkeypatch, fault):
    from modules.report_signature.domain import DependencyUnavailableError

    mismatch = fault == "mismatch"
    outage = fault.startswith("qualification")
    _, version = desk.ready(decision_handoff(desk.client))
    desk.provider.failure_mode = None if outage else "lost_response"
    assert desk.sign(version).status_code == (202 if outage else 503)
    desk.provider.failure_mode = None
    request, = desk.world.modules["M07"].repository.snapshot().signature_requests.values()
    ref, = desk.provider._sessions
    desk.provider.settle(ref, "verified")
    sent = []
    post = desk.client.post

    def capture(url, **kwargs):
        sent.append((url, kwargs["json"], kwargs["headers"]["Idempotency-Key"]))
        return post(url, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(desk.client, "post", capture)
        if outage:
            if fault == "qualification_after_query":
                assert desk.ask(version).json()["result"] == "established"
                sent.clear()

            def unavailable(*args):
                raise DependencyUnavailableError("synthetic timeout")

            patch.setattr(desk.world.service("M07", "qualifications"), "verify", unavailable)
        changes = {"bundle_manifest_sha256": "f" * 64} if mismatch else {}
        assert desk.answer(version, {"id": request.id, "provider_session_ref": ref}, **changes) == "quarantined"
    if outage:
        signature = desk.outcome(version)["signature"]
        assert signature["state"] == "established" and signature["can_query"] and not signature["can_retry"]
        assert_no_resign(desk, version)
    assert desk.ask(version).json()["result"] == ("unknown" if mismatch else "established")
    assert desk.count() == (1, 0, 0)
    (url, body, key), = sent
    for _ in range(2):
        response = post(url, json=body, headers={
            **auth("signature-adapter"), **desk.seed.webhook_headers("m07-signature-provider", signature="valid"),
            "Idempotency-Key": key})
        assert response.status_code == 202 and response.headers["Idempotency-Replayed"] == "true"
        assert response.json()["status"] == "quarantined"
        desk.world.tick()
        assert desk.count() == ((1, 0, 0) if mismatch else (1, 1, 1))
    outcome = desk.outcome(version)
    assert outcome["signature"]["state"] == ("mismatch" if mismatch else "verified")
    receipts = outcome["signature"]["attempts"][0]["receipts"]
    assert sum(row["result"] == "accepted" for row in receipts) == (0 if mismatch else 1)


def test_repair_reading_outage(desk, monkeypatch):
    from modules.legendflow_delivery.domain import DependencyUnavailableError

    _, version = desk.ready(decision_handoff(desk.client))
    assert desk.answer(version, desk.sign(version).json()) == "accepted"
    evidence = desk.outcome(version)["signature"]["evidence"]
    for error in (TimeoutError(), ConnectionError(), DependencyUnavailableError("synthetic outage")):
        def unavailable(*args):
            raise error

        with monkeypatch.context() as patch:
            patch.setattr(desk.world.service("M09", "report_access"), "content_sha256", unavailable)
            outcome = desk.outcome(version)
            assert outcome["signature"]["state"] == "verified" and outcome["reading"]["state"] == "blocked"
            assert outcome["signature"]["evidence"] == evidence and not outcome["reading"]["readable"]
            assert outcome["blocker"]["code"] == "report_not_readable" and outcome["blocker"]["open"] == "publication"
    assert desk.outcome(version)["reading"]["state"] == "readable"
    assert desk.count() == (1, 1, 1)


@pytest.mark.parametrize("first", ["return", "sign"])
def test_repair_concurrent_return(desk, monkeypatch, first):
    from tests.modules.research.test_ux5_lock_order import Watch, race
    from tests.modules.research.test_ux5_review_subflow_behavior import step

    path, version = desk.ready(decision_handoff(desk.client))
    before = workspace(desk.client, path)
    issue = {"category": "source", "description": "補充營收依據", "responsible_role": "research_ops"}
    other = TestClient(desk.client.app)
    watch = Watch(desk.world)

    def send():
        return step(other, path, "return-to-source", {"issues": [issue]}, snapshot=before)

    def sign():
        return desk.sign(version)

    if first == "sign":
        signed, returned = race(monkeypatch, watch, desk.world.service("M07", "service"), "_record_audit",
                                sign, send, when=lambda args: args[2] == "request_analyst_signature")
        assert returned.status_code in (409, 412)
        assert desk.answer(version, signed.json()) == "accepted"
        assert not workspace(desk.client, path).json()["open_issues"]
    else:
        returned, signed = race(monkeypatch, watch, desk.world, "register_asset", send, sign,
                                when=lambda args: args[0] == "ux5-research-issues")
        assert returned.status_code == 201 and signed.status_code == 409
        assert desk.count() == (0, 0, 0)
    assert watch.inverted() == []


@pytest.mark.parametrize("mode", ["return", "rounds", "close"])
def test_revision_evidence(desk, monkeypatch, mode):
    from tests.modules.research.test_ux5_review_subflow_behavior import judge, step

    client = TestClient(desk.client.app, raise_server_exceptions=False)
    path, *_ = make_case(client, desk.world)
    before = upload(client, path, workspace(client, path), "合成現金流分析正文")
    version = before.json()["versions"][0]
    issue = {"category": "source", "description": "請補足現金流依據",
             "responsible_role": "analyst" if mode == "rounds" else "research_ops"}
    closing = mode == "close"
    label = "ux5-research-closure" if closing else "ux5-research-issues"

    def send():
        if closing:
            return step(client, path, "not-adopt", {"reason": "資料無法驗證"}, snapshot=before, key="close-evidence")
        return judge(client, path, version, "return", key="return-evidence", issues=[issue])

    if mode != "rounds":
        register = desk.world.register_asset

        def outage(name, **kwargs):
            result = register(name, **kwargs)
            if name == label:
                raise TimeoutError()
            return result

        with monkeypatch.context() as patch:
            patch.setattr(desk.world, "register_asset", outage)
            assert send().status_code == 503
        unchanged = workspace(client, path).json()
        assert not unchanged["open_issues"] and not unchanged["closure"]
        assert unchanged["versions"][0]["version"] == version["version"]
        service = desk.world.service("M06" if closing else "M07", "service")
        method = "record_research_step" if closing else "record_report_review"
        record = getattr(service, method)

        def lost(*args, **kwargs):
            record(*args, **kwargs)
            raise TimeoutError()

        with monkeypatch.context() as patch:
            patch.setattr(service, method, lost)
            assert send().status_code == 201
        replay = send()
        assert replay.headers["Idempotency-Replayed"] == "true"
        assert sum(a.label == label for a in desk.world.assets.values()) == 1
        if closing:
            closure = replay.json()["closure"]
            assert closure["reason"] == "資料無法驗證" and closure["effective_at"]
            assert closure["stopped_version_ids"] == [version["id"]]
            return
        assert len(replay.json()["open_issues"]) == 1
        revised = upload(client, path, workspace(client, path), "修訂標題\n合成現金流分析正文", base=version["id"])
        draft = revised.json()["versions"][0]
        assert desk.scope(path, draft, desk.approve(path, draft), "合成對客訊號").status_code == 409
        assert desk.count() == (0, 0, 0)
        return

    issue_id = send().json()["open_issues"][0]["id"]
    for index in range(2):
        answered = step(client, path, "issue-responses", {"responses": [{"issue_id": issue_id, "response": f"補件第 {index} 筆"}]})
        current = answered.json()["versions"][0]
        for replay in ("false", "true"):
            returned = judge(client, path, current, "return", key=f"repeat-review-{index}", issues=[
                {**issue, "issue_id": issue_id, "description": "補回內容與現金流依據無關"}])
            assert returned.status_code == 201, returned.text
            assert returned.headers["Idempotency-Replayed"] == replay
            assert returned.json()["open_issues"][0]["state"] == "open"


def test_revision_people_signing_order(desk):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from tests.modules.research.test_ux5_lock_order import Watch

    _, version = desk.ready(decision_handoff(desk.client))
    watch = Watch(desk.world)
    other = TestClient(desk.client.app)
    start = Barrier(2)

    def qualification():
        start.wait(5)
        return other.get(f"{API}/people/work-items?report_version_id={version['id']}", headers=auth("analyst-signer"))

    with ThreadPoolExecutor(2) as pool:
        check = pool.submit(qualification)
        start.wait(5)
        assert desk.sign(version).status_code == 202
        assert check.result().status_code == 200
    assert ("M08", "M07") in watch.edges
    assert not watch.inverted()


@pytest.mark.parametrize("lost", [False, True])
def test_revision_reverify_after_takeover(desk, monkeypatch, lost):
    from tests.modules.research.test_ux5_review_subflow_behavior import step

    client, world = desk.client, desk.world
    path, version = desk.ready(decision_handoff(client))
    desk.provider.failure_mode = "lost_response" if lost else None
    assert desk.sign(version).status_code == (503 if lost else 202)
    desk.provider.failure_mode = None
    request, = world.modules["M07"].repository.snapshot().signature_requests.values()
    ref, = desk.provider._sessions
    desk.provider.settle(ref, "verified")

    def reassign():
        supervisor = workspace(client, path, actor="research-supervisor").json()
        moved = client.post(f"{path}/assignment", headers={
            **auth("research-supervisor"), "If-Match": f'"{supervisor["case_version"]}"', "Idempotency-Key": "late-assignment",
        }, json={"assignee_id": str(PERSONAS_BY_KEY["analyst-2"].id), "reason_code": "research_assignee_conflict"})
        assert moved.status_code == 200

    if not lost:
        reassign()
    sent = []
    post = client.post

    def capture(url, **kwargs):
        sent.append((url, kwargs["json"], kwargs["headers"]["Idempotency-Key"]))
        return post(url, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(client, "post", capture)
        assert desk.answer(version, {"id": request.id, "provider_session_ref": ref}) == "quarantined"
    (url, body, key), = sent

    def replay():
        response = post(url, json=body, headers={
            **auth("signature-adapter"), **desk.seed.webhook_headers("m07-signature-provider", signature="valid"),
            "Idempotency-Key": key})
        assert response.status_code == 202 and response.headers["Idempotency-Replayed"] == "true"
        assert response.json()["status"] == "quarantined"
        world.tick()

    if lost:
        assert desk.ask(version).json()["result"] == "established"
        reassign()
        replay()
    confirmed = step(client, path, "takeover-confirmation", {
        "report_version_id": version["id"], "note": "已重驗原簽署內容"}, actor="analyst-2")
    assert confirmed.status_code == 201
    replay()
    assert desk.count() == (1, 0, 0)
    assert desk.ask(version).json()["result"] == "established"
    assert desk.count() == (1, 0, 0)
    replay()
    replay()
    assert desk.count() == (1, 1, 1)
    signature = desk.outcome(version)["signature"]
    assert signature["state"] == "verified"
    assert sum(row["result"] == "accepted" for row in signature["attempts"][0]["receipts"]) == 1


def _check_receipts(desk, version):
    from tests.modules.legendflow_delivery.test_ux5_delivery_subflow_behavior import _send_signed_receipt

    repository = desk.world.modules["M09"].repository
    row, = (m for m in repository.snapshot().deliveries.values() if m.rendered_asset_id == version["id"])
    for status in ("accepted", "sent", "delivered"):
        if status != "accepted":
            _send_signed_receipt(desk.seed, row.to_api([]), provider_status=status)
        row = repository.snapshot().deliveries[row.tenant_id, row.id]
        delivered = status == "delivered"
        assert row.status == status and bool(row.delivered_at) == delivered
        item, = desk.outcome(version)["delivery"]["items"]
        assert item["publication_id"] == row.publication_id
        assert item["state"] == ("delivered" if delivered else "in_progress")
        assert item["delivered"] == int(delivered)


def _subscribed_request(desk, **extra):
    from qa.test_ux_v4_decision import event_from
    from qa.test_ux_v5_decision import SERVICE_CODE, handed_off, onboard_customer, seed_configuration, subscribe

    client, world = desk.client, desk.world
    event = event_from(client, "model")
    customer = onboard_customer(desk.seed, seed_configuration(desk.seed), "member-a", "合成會員甲", "+886900008720")
    subscribe(world, desk.seed, customer, event["portfolio"]["portfolio_ref"])
    _, assigned = handed_off(client, world, event)
    path, version = desk.ready(assigned.json(), audience_policy={
        "policy_id": str(uuid4()), "policy_version": "v5-audience-1", "service_codes": [SERVICE_CODE],
        "restriction_policy_version": "v5-restriction-1"}, **extra)
    access = world.service("M09", "report_access")
    request = desk.sign(version).json()

    return path, version, access, request


@pytest.mark.parametrize("fault", ["grant", "permit", "customer", "lookup", "type", "value"])
def test_dispatch_definitive_denial(desk, monkeypatch, fault):
    from unittest.mock import Mock

    _, version, _, request = _subscribed_request(desk, common_reading={"source_distribution_ref": "SYN-REDISTRIBUTION-01"})
    service = desk.world.service("M09", "service")
    authority = desk.world.service("M07", "common_report_authority")
    current = authority.current
    right = service.entitlements.current
    send = Mock(wraps=service.channel_send.send)
    monkeypatch.setattr(service.channel_send, "send", send)
    if fault == "permit":
        monkeypatch.setattr(service.publications, "permits", lambda *_: False)
    elif fault == "customer":
        monkeypatch.setattr(service.entitlements, "current", lambda *args: replace(right(*args), customer_id=str(uuid4())))
    elif fault == "grant":
        monkeypatch.setattr(authority, "current", lambda *args: replace(current(*args), signature_id=str(uuid4())))
    else:
        error = {"lookup": LookupError, "type": TypeError, "value": ValueError}[fault]
        monkeypatch.setattr(authority, "current", Mock(side_effect=error()))
    assert desk.answer(version, request) == "accepted"
    desk.world.tick()
    assert desk.count() == (1, 1, 1)
    state = service.repository.snapshot()
    row, = state.deliveries.values()
    assert row.status == "suppressed" and not state.jobs and not state.provider_pending
    assert row.suppression_reason == ("entitlement_not_active" if fault in {"permit", "customer"} else "report_not_readable")
    item, = desk.outcome(version)["delivery"]["items"]
    assert item["state"] == "stopped" and item["stopped"] == 1
    send.assert_not_called()


@pytest.mark.parametrize("failure", [1, 2])
def test_retry_readability(desk, monkeypatch, failure):
    _check_readability_fault(desk, monkeypatch, failure, timeout=True)


@pytest.mark.parametrize("failure", [1, 2])
@pytest.mark.parametrize("method", ["content_sha256", "digest_gap", "linked_digest_gap", "evidence_gap", "scope_recheck_gap"])
def test_digest_mismatch_stays_suppressed(desk, monkeypatch, failure, method):
    _check_readability_fault(desk, monkeypatch, failure, timeout=False, method=method)


@pytest.mark.parametrize("failure", [1, 2])
def test_retry_readability_rejects_changed_digest(desk, monkeypatch, failure):
    _check_readability_fault(desk, monkeypatch, failure, timeout=True, changed_on_retry=True)


@pytest.mark.parametrize("failure", [1, 2], ids=["prepare", "send"])
@pytest.mark.parametrize("method", ["get", "permits", "current", "report_readable", "grant", "linked", "bundle", "source", "missing", "linked_missing", "asset", "linked_asset",
                                    "digest_gap", "linked_digest_gap", "evidence_gap", "scope_recheck_gap"])
def test_dispatch_dependency_retry(desk, monkeypatch, failure, method):
    _check_readability_fault(desk, monkeypatch, failure, timeout=True, method=method)


def _check_readability_fault(desk, monkeypatch, failure, *, timeout, changed_on_retry=False, method="content_sha256"):
    from tests.modules.legendflow_delivery.test_ux5_delivery_subflow_behavior import _MutableClock

    _, version, access, request = _subscribed_request(desk)
    delivery = desk.world.modules["M09"]
    repository = delivery.repository
    service = desk.world.service("M09", "service")
    publications = service.publications
    linked = None
    fault = method
    if method in {"linked", "linked_missing", "linked_asset", "linked_digest_gap"}:
        from qa.test_ux_v5_decision import SERVICE_CODE

        # A previously signed, independently readable report supports the new signal.
        assert desk.answer(version, request) == "accepted"
        assert desk.count() == (1, 1, 1)
        linked = version["id"]
        _, version = desk.ready(another_decision(desk), "合成後續研究與風險說明。", audience_policy={
            "policy_id": str(uuid4()), "policy_version": "v5-audience-1",
            "service_codes": [SERVICE_CODE], "restriction_policy_version": "v5-restriction-1"})
        request = desk.sign(version).json()
        register = publications.register

        def with_support(tenant, snapshot):
            if snapshot.report_version_id == version["id"]:
                snapshot = replace(snapshot, report_version_ids=(version["id"], linked))
            register(tenant, snapshot)

        monkeypatch.setattr(publications, "register", with_support)
        method = "content_sha256"

    channel = desk.world.service("M09", "channel_send")
    send = channel.send
    sends = []
    jobs_at_fault = []
    if fault in {"asset", "linked_asset"} or fault.endswith("_gap"):
        port, method = publications, "report_readable"
        target = desk.world.modules["M07"].repository.snapshot().versions[desk.world.tenant_id, linked or version["id"]]
    elif method == "bundle":
        port = desk.world.service("M08", "service").report_bundles
        method = "verify"
    elif method == "source":
        port = desk.world.service("M05", "delivery_decisions").intake.source_authority
        method = "condition"
    elif method == "missing":
        port, method = access, "content_sha256"
    elif method == "grant":
        port = desk.world.service("M07", "common_report_authority")
        method = "current"
    elif method == "current":
        port = service.entitlements
    else:
        port = access if method == "content_sha256" else publications
    read = getattr(port, method)
    calls = 0
    retries = []
    consume = delivery.consumer.consume

    def observe_consume(event):
        result = consume(event)
        if event["event_type"] == "publication.created" and result.status == "retry":
            state = repository.snapshot()
            key = (event["tenant_id"], "M09", "M08", event["event_id"])
            retries.append((result.result_code, key in state.inbox, len(state.deliveries), len(state.jobs)))
        return result

    def observe_send(channel, destination, key, digest):
        sends.append((calls, key, digest))
        return send(channel, destination, key, digest)

    def intermittent(*args):
        nonlocal calls
        if fault in {"source", "bundle"} and not checking:
            return read(*args)
        if linked and fault not in {"linked_asset", "linked_digest_gap"} and args[1] != linked:
            return read(*args)
        state = repository.snapshot()
        jobs = [job for job in state.jobs.values()
                if state.deliveries[job.tenant_id, job.message_id].rendered_asset_id == version["id"]]
        if failure == 2 and not jobs:
            return read(*args)
        calls += 1
        if calls == 1:
            jobs_at_fault.extend(jobs)
            if fault.endswith("_gap"):
                assets = desk.world.service("M07", "service").assets
                key = target.report_asset_id
                if fault in {"scope_recheck_gap", "evidence_gap"}:
                    key = next(asset_id for asset_id in target.evidence_snapshot_asset_ids
                               if desk.world.assets[asset_id].label == "ux4-research-publication-scope")
                original_digest = assets.sha256_of
                checks = 0

                def intermittent_digest(tenant, asset_id):
                    nonlocal checks
                    if (tenant, asset_id) == (target.tenant_id, key):
                        checks += 1
                        if checks == (2 if fault == "scope_recheck_gap" else 1):
                            return None if timeout else "0" * 64
                    return original_digest(tenant, asset_id)

                with monkeypatch.context() as outage:
                    outage.setattr(assets, "sha256_of", intermittent_digest)
                    return read(*args)
            if fault in {"asset", "linked_asset"}:
                with monkeypatch.context() as outage:
                    outage.delitem(desk.world.assets, target.report_asset_id)
                    return read(*args)
            if fault in {"missing", "linked_missing"}:
                return None
            if fault == "bundle":
                from modules.publication.domain import DependencyUnavailableError
                raise DependencyUnavailableError("synthetic bundle outage")
            if timeout:
                raise TimeoutError()
            return "0" * 64
        if changed_on_retry:
            return "0" * 64
        return read(*args)

    checking = False
    check = publications.report_readable

    def during_guard(*args):
        nonlocal checking
        checking = True
        try:
            return check(*args)
        finally:
            checking = False

    with monkeypatch.context() as patch:
        if fault in {"source", "bundle"}:
            patch.setattr(publications, "report_readable", during_guard)
        patch.setattr(channel, "send", observe_send)
        patch.setattr(delivery.consumer, "consume", observe_consume)
        patch.setattr(port, method, intermittent)
        assert desk.answer(version, request) == "accepted"
        assert calls >= 1
        if timeout and failure == 1:
            baseline = int(linked is not None)
            assert retries == [("publication_dependency_unavailable", False, baseline, baseline)]
        if timeout and failure == 2:
            state = repository.snapshot()
            original, = jobs_at_fault
            job = state.jobs[original.tenant_id, original.id]
            assert (job.status, job.attempt_count) == ("retry", 1)
            assert not state.provider_pending and not sends
        clock = _MutableClock()
        patch.setattr(service, "_clock", clock)
        clock.advance(3)
        for _ in range(6):
            desk.world.tick()
    assert desk.count() == ((2, 2, 2) if linked else (1, 1, 1))
    state = repository.snapshot()
    row, = (m for m in state.deliveries.values() if m.rendered_asset_id == version["id"])
    if failure == 1:
        assert not jobs_at_fault
    else:
        original, = jobs_at_fault
        current, = (job for job in state.jobs.values() if job.message_id == row.id)
        assert current.id == original.id and current.message_id == original.message_id == row.id
    if not timeout or changed_on_retry:
        assert row.status == "suppressed" and row.suppression_reason == "report_not_readable"
        assert not sends
        if changed_on_retry:
            assert calls > 1, "timeout was treated as final without checking the changed digest"
        return
    desk.get(f"/member/reports/{version['id']}/access", "member-a")
    _check_receipts(desk, version)
    (checks, key, digest), = sends
    assert checks > 1
    assert (key, digest) == (row.provider_idempotency_key, row.rendered_sha256)


@pytest.mark.parametrize("stop", [None, "revoked", "replaced", "damaged"])
def test_revision_restore_reading(desk, monkeypatch, stop):
    client, world = desk.client, desk.world
    path, version, access, request = _subscribed_request(desk)

    def unavailable(*args):
        raise TimeoutError()

    with monkeypatch.context() as patch:
        patch.setattr(access, "register", unavailable)
        assert desk.answer(version, request) == "accepted"
        for _ in range(5):
            world.tick()
        outcome = desk.outcome(version)
        assert outcome["blocker"]["code"] == "report_not_readable"
        assert outcome["delivery"]["waiting_count"] == 1
        if stop == "replaced":
            newer = upload(client, path, workspace(client, path), "登錄中斷期間更新風險結論。", base=version["id"])
            assert newer.status_code == 201, newer.text
        elif stop == "damaged":
            from dataclasses import replace

            asset = world.assets[version["report_asset_id"]]
            world.assets[asset.asset_id] = replace(asset, content="損毀的合成檔案")
        elif stop == "revoked":
            signature_id = outcome["signature"]["evidence"]["signature_id"]
            response = desk.post(f"/signatures/{signature_id}/revocation", {
                "reason_code": "synthetic_revocation", "evidence_asset_id": world.register_asset("revocation").asset_id,
                "effective_at": iso(utc_now()), "notify_recipients": False}, actor="compliance-supervisor", etag='"1"')
            assert response.status_code in {200, 201}
    for _ in range(3):
        world.tick()
    assert desk.count() == (1, 1, 1)
    desk.get(f"/member/reports/{version['id']}/access", "member-a", status=403 if stop else 200)
    if stop:
        assert not world.modules["M09"].repository.snapshot().deliveries
    else:
        _check_receipts(desk, version)
    assert access.content_sha256(world.tenant_id, version["id"]) == (None if stop else version["report_content_sha256"])


@pytest.mark.parametrize("mode", ["takeover", "roundtrip", "pending", "freeze"])
def test_retry_assignment(desk, monkeypatch, mode):
    from tests.modules.research.test_ux5_review_subflow_behavior import _reassign_review_case, step

    client = TestClient(desk.client.app, raise_server_exceptions=False)
    path, version = desk.ready(decision_handoff(client), freeze=mode != "freeze")
    _reassign_review_case(client, path, "analyst-2", key="first-assignment")
    before = workspace(client, path, actor="analyst-2")

    def confirm():
        return step(client, path, "takeover-confirmation", {
            "report_version_id": version["id"], "note": "已檢視本次改派的報告"},
            actor="analyst-2", snapshot=before, key="one-confirmation")

    if mode == "takeover":
        with monkeypatch.context() as patch:
            _interrupt_asset(patch, desk.world, "ux5-research-takeover")
            failed = confirm()
        assert workspace(client, path, actor="analyst-2").json()["case_version"] == before.json()["case_version"]
        assert failed.status_code == 503
    assert confirm().status_code == 201
    assert confirm().headers["Idempotency-Replayed"] == "true"
    assert sum(a.label == "ux5-research-takeover" for a in desk.world.assets.values()) == 1
    if mode == "takeover":
        return
    pending = mode == "pending"
    if pending:
        request = desk.sign(version).json()
    _reassign_review_case(client, path, "analyst", key="back-to-author")
    if not pending:
        _, issue_id = _answer_source(client, path, step)
        resolved = step(client, path, "issue-resolutions", {"issue_ids": [issue_id], "note": "已核對新來源"})
        assert resolved.status_code == 201, resolved.text
    _reassign_review_case(client, path, "analyst-2", key="second-assignment")
    again = workspace(client, path, actor="analyst-2").json()
    if mode == "freeze":
        frozen = desk.post(f"/report-versions/{version['id']}/freeze", {
            "report_content_sha256": version["report_content_sha256"], "bundle_manifest_sha256": version["bundle_manifest_sha256"],
            "required_review_ids": [row["id"] for row in version["reviews"]], "canonicalization": "RFC8785",
        }, actor="analyst-2", etag=f'"{version["version"]}"')
        assert frozen.status_code == 409 and frozen.json()["code"] == "research_takeover_unconfirmed", frozen.text
    elif pending:
        assert desk.answer(version, request) == "quarantined"
        assert desk.count() == (1, 0, 0)
    else:
        assert desk.sign(version).status_code == 409
        assert desk.post("/signing-batches", {
            "items": [item(version)], "exclusions": [], "credential_id": desk.credential,
            "signing_intent_confirmed": True}).status_code == 409
    assert again["takeover"]["required"] and not again["takeover"]["confirmed_at"]
    assert "confirm_takeover" in again["allowed_actions"]


def _answer_source(client, path, step):
    returned = step(client, path, "return-to-source", {"issues": [
        {"category": "source", "description": "請補足現金流依據", "responsible_role": "research_ops"}]})
    issue_id = returned.json()["open_issues"][0]["id"]
    answered = step(client, path, "issue-responses", {"responses": [{"issue_id": issue_id, "response": "已補現金流公告"}]})
    return answered, issue_id


def _interrupt_asset(patch, world, label):
    register = world.register_asset

    def interrupt(name, **kwargs):
        if name == label:
            raise TimeoutError()
        return register(name, **kwargs)

    patch.setattr(world, "register_asset", interrupt)


@pytest.mark.parametrize("mode", ["provenance", "adopt", "revise", "return", "close"])
def test_retry_evidence(desk, monkeypatch, mode):
    from tests.modules.research.test_ux5_review_subflow_behavior import judge, revise, step

    client = TestClient(desk.client.app, raise_server_exceptions=False)
    world = desk.world
    path, *_ = make_case(client, world)
    if mode in {"adopt", "provenance"}:
        before, issue_id = _answer_source(client, path, step)
        body = {**adoption(before), "resolved_issue_ids": [issue_id]}
        def send():
            return client.post(f"{path}/research-versions/adopt-source",
                               headers={**adopt_headers(before), "Idempotency-Key": "retry-adopt"}, json=body)
    else:
        before = upload(client, path, workspace(client, path), "合成現金流分析正文")
        version = before.json()["versions"][0]
        def review_once():
            return judge(client, path, version, "return", key="retry-review")
        if mode == "revise":
            returned = review_once()
        def send():
            if mode == "return":
                return review_once()
            if mode == "close":
                return step(client, path, "not-adopt", {"reason": "無法確認來源"}, key="retry-close", snapshot=before)
            return revise(client, path, returned, "補入合成公告證據", base=version["id"], key="retry-revise")

    with monkeypatch.context() as patch:
        if mode in {"return", "close"}:
            module, method = ("M07", "record_report_review") if mode == "return" else ("M06", "record_research_step")
            service = world.service(module, "service")
            record = getattr(service, method)
            repo = world.modules["M07"].repository
            read = repo.read

            def fail_once(*args, **kwargs):
                patch.setattr(repo, "read", read)
                raise TimeoutError()

            def commit(*args, **kwargs):
                result = record(*args, **kwargs)
                patch.setattr(repo, "read", fail_once)
                return result

            patch.setattr(service, method, commit)
        else:
            _interrupt_asset(patch, world, "ux4-research-draft-provenance" if mode == "provenance" else "ux5-research-issues")
        first = send()
    assert first.status_code == 503
    if mode == "return":
        changed = judge(client, path, version, "approve", key="retry-review")
        stale = judge(client, path, version, "return", key="new-review")
        assert changed.status_code == 409 and stale.status_code == 412
    elif mode == "close":
        changed = step(client, path, "not-adopt", {"reason": "改用其他理由"}, key="retry-close", snapshot=before)
        stale = step(client, path, "not-adopt", {"reason": "無法確認來源"}, key="new-close", snapshot=before)
        assert changed.status_code == 409 and stale.status_code == 412
    else:
        unchanged = workspace(client, path).json()
        assert unchanged["versions"] == (returned if mode == "revise" else before).json()["versions"]
        assert unchanged["open_issues"][0]["state"] == ("open" if mode == "revise" else "answered")
        if mode != "revise":
            assert unchanged["report"] is None
    retry = send()
    assert retry.status_code == 201, (first.status_code, retry.text)
    assert retry.headers["Idempotency-Replayed"] == ("true" if mode in {"return", "close"} else "false")
    assert send().headers["Idempotency-Replayed"] == "true"
    result = retry.json()
    assert len(result["versions"]) == (2 if mode == "revise" else 1)
    if mode == "close":
        assert result["closure"]["reason"] == "無法確認來源"
    elif mode == "return":
        assert len(result["open_issues"]) == 1
    elif mode == "revise":
        assert result["open_issues"][0]["state"] == "answered"
    else:
        assert result["resolved_issues"][0]["id"] == issue_id
        assert result["preview"] == before.json()["preview"]


@pytest.mark.parametrize("pending", [False, True])
def test_returning_author_must_confirm_current_assignment(desk, pending):
    from tests.modules.research.test_ux5_review_subflow_behavior import _reassign_review_case, step

    path, version = desk.ready(decision_handoff(desk.client))
    request = desk.sign(version).json() if pending else None
    _reassign_review_case(desk.client, path, "analyst-2", key="assign-away")
    _reassign_review_case(desk.client, path, "analyst", key="assign-back")
    view = workspace(desk.client, path).json()
    assert view["takeover"]["required"] and "confirm_takeover" in view["allowed_actions"]
    if pending:
        assert desk.answer(version, request) == "quarantined"
        assert desk.count() == (1, 0, 0)
    else:
        assert desk.sign(version).status_code == 409
        assert step(desk.client, path, "takeover-confirmation", {
            "report_version_id": version["id"], "note": "已重新核對原稿"}).status_code == 201
        assert desk.answer(version, desk.sign(version).json()) == "accepted"


@pytest.mark.parametrize("fault", ["reply", "read", "disconnect", "dependency", "before_commit", "other_commit"])
def test_scope_committed_retry(desk, monkeypatch, fault):
    path, *_ = make_case(desk.client, desk.world)
    before = workspace(desk.client, path)
    draft = desk.client.post(f"{path}/research-versions/adopt-source", headers=adopt_headers(before),
                             json=adoption(before)).json()["versions"][0]
    checked = desk.approve(path, draft)
    service = desk.world.service("M07", "service")
    create = service.create_report_version

    def interrupted(*args, **kwargs):
        if fault in {"before_commit", "other_commit"}:
            raise ConnectionError()
        result = create(*args, **kwargs)
        if fault == "disconnect":
            raise ConnectionError()
        if fault == "dependency":
            from modules.report_signature.domain import DependencyUnavailableError
            raise DependencyUnavailableError("reply lost")
        if fault == "reply":
            raise TimeoutError()
        read = service.repository.read

        def once(*args):
            patch.setattr(service.repository, "read", read)
            raise TimeoutError()

        patch.setattr(service.repository, "read", once)
        return result

    with monkeypatch.context() as patch:
        patch.setattr(service, "create_report_version", interrupted)
        patch.setattr(desk, "client", TestClient(desk.client.app, raise_server_exceptions=False))
        failed = desk.scope(path, draft, checked, "合成對客建議進場")
    request = failed.request
    assert failed.status_code == 503
    if fault in {"before_commit", "other_commit"}:
        assert len(workspace(desk.client, path).json()["versions"]) == 1
        headers = request.headers if fault == "before_commit" else {**dict(request.headers), "idempotency-key": "other-scope-key"}
        saved = desk.client.post(request.url, headers=headers, content=request.content)
        assert saved.status_code == 201 and saved.headers["Idempotency-Replayed"] == "false"
        assert len(saved.json()["versions"]) == 2 and len(desk.world.modules["M08"].repository.snapshot().versions) == 1
        if fault == "other_commit":
            assert desk.client.post(request.url, headers=request.headers, content=request.content).status_code == 412
        return
    assert desk.client.post(request.url, headers={**dict(request.headers), "idempotency-key": "different-key"},
                            content=request.content).status_code == 412
    retry = desk.client.post(request.url, headers=request.headers, content=request.content)
    assert retry.status_code == 201 and retry.headers["Idempotency-Replayed"] == "true", retry.text
    assert len(retry.json()["versions"]) == 2 and len(desk.world.modules["M08"].repository.snapshot().versions) == 1
    assert desk.client.post(request.url, headers=request.headers,
                            json={**json.loads(request.content), "rationale": "更換理由"}).status_code == 409


@pytest.mark.parametrize("field", ["rationale", "action", "valid_from", "valid_until"])
def test_recovery_rejects_changed_advice(desk, field):
    _, version, _, request = _subscribed_request(desk)
    world = desk.world
    tenant, advice = world.tenant_id, version["recommendation_version_ids"][0]
    bundles = world.service("M08", "report_bundles")
    bundles.fail(tenant, version["id"], advice, "timeout")
    assert desk.answer(version, request) == "accepted" and desk.count() == (1, 1, 0)
    replacement = world.service("M08", "service").content_assets.store(tenant, "合成替代理由")

    def restore(state):
        row = state.versions[tenant, advice]
        if field == "rationale":
            row.rationale_asset_id, row.content_sha256 = replacement.asset_id, replacement.sha256
        elif field == "action":
            row.action = "exit"
        else:
            setattr(row, field, getattr(row, field) - timedelta(hours=1))
        for job in state.jobs.values():
            job.next_attempt_at = None

    world.modules["M08"].repository.atomic(restore)
    bundles._failures.clear()
    for _ in range(5):
        world.tick()
    assert desk.count() == (1, 1, 0)
    assert not world.modules["M09"].repository.snapshot().deliveries
    desk.get(f"/member/reports/{version['id']}/access", "member-a", status=403)


def test_receipts_during_read_outage(desk, monkeypatch):
    from tests.modules.legendflow_delivery.test_ux5_delivery_subflow_behavior import _send_signed_receipt
    from qa.test_ux_v5_decision import notify

    _, version, access, request = _subscribed_request(desk)
    assert desk.answer(version, request) == "accepted"
    row, = desk.world.modules["M09"].repository.snapshot().deliveries.values()
    for status in ("accepted", "sent", "delivered"):
        if status != "accepted":
            _send_signed_receipt(desk.seed, row.to_api([]), provider_status=status)
        with monkeypatch.context() as patch:
            patch.setattr(access, "content_sha256", lambda *_: None)
            outcome = desk.outcome(version)
            assert outcome["reading"]["state"] == "blocked"
            item, = outcome["delivery"]["items"]
            assert item["state"] == ("delivered" if status == "delivered" else "in_progress")
    inbox = desk.world.service("M05", "delivery_decisions")
    report = desk.world.modules["M07"].repository.snapshot().versions[desk.world.tenant_id, version["id"]]
    event = inbox.repository.read(lambda store: store.cases[report.decision_scope["decision_case_id"]].event)
    notify(desk.world, event, "withdrawn")
    assert inbox.apply_source_notices() == 1
    outcome = desk.outcome(version)
    assert outcome["reading"]["state"] == "blocked" and outcome["blocker"]["open"] == "decision"
    assert outcome["delivery"]["items"][0]["state"] == "delivered"
    desk.get(f"/member/reports/{version['id']}/access", "member-a", status=403)


@pytest.mark.parametrize("phase", ["prepare", "send", "dead", "future"])
def test_dispatch_rechecks_basis(desk, monkeypatch, phase):
    from unittest.mock import Mock
    from tests.modules.legendflow_delivery.test_ux5_delivery_subflow_behavior import _MutableClock, _pause_m09_dispatch
    from tests.modules.legendflow_delivery.test_ux5_redrive_preflight import _redrive
    from workers.tasks.legendflow_delivery.tasks import DispatchWorker

    extra = {"valid_from": iso(utc_now() + timedelta(minutes=5))} if phase == "future" else {}
    path, version, access, request = _subscribed_request(desk, **extra)
    world = desk.world
    service = world.service("M09", "service")
    send = Mock(wraps=service.channel_send.send)
    monkeypatch.setattr(service.channel_send, "send", send)
    clock = _MutableClock()
    if phase in {"prepare", "future"}:
        with monkeypatch.context() as patch:
            if phase == "prepare":
                patch.setattr(access, "content_sha256", Mock(side_effect=TimeoutError()))
            assert desk.answer(version, request) == "accepted"
            if phase == "prepare":
                assert upload(desk.client, path, workspace(desk.client, path), "改寫合成風險。", base=version["id"]).status_code == 201
    else:
        with _pause_m09_dispatch(world):
            assert desk.answer(version, request) == "accepted"
        clock = _MutableClock()
        monkeypatch.setattr(service, "_clock", clock)
        worker = DispatchWorker(service)
        with monkeypatch.context() as patch:
            patch.setattr(access, "content_sha256", Mock(side_effect=TimeoutError()))
            for delay in ((0, 2, 4, 8, 16) if phase == "dead" else (0,)):
                clock.advance(delay)
                assert worker.run_once("dispatch", world.tenant_id).leased == 1
            assert upload(desk.client, path, workspace(desk.client, path), "改寫合成風險。", base=version["id"]).status_code == 201
        if phase == "dead":
            job, = service.repository.snapshot().jobs.values()
            assert job.status == "dead_letter"
            assert _redrive(desk.seed, job, "replaced-package").status_code == 409
    send.assert_not_called()
    if phase == "future":
        for _ in range(5):
            world.tick()
        send.assert_not_called()
        desk.get(f"/member/reports/{version['id']}/access", "member-a", status=403)
        monkeypatch.setattr("longhao_platform.types.utc_now", clock)
    clock.advance(310)
    monkeypatch.setattr(service, "_clock", clock)
    for _ in range(6):
        world.tick()
    assert desk.count() == (1, 1, 1)
    if phase == "future":
        send.assert_called_once()
    else:
        send.assert_not_called()


@pytest.mark.parametrize("mode", ["upload", "review", "freeze", "direct", "during_upload"])
def test_decision_revision_invalidates_old_actions(desk, mode, monkeypatch):
    from qa.test_ux_v4_decision import event_from
    from qa.test_ux_v5_decision import SUPERVISOR, commit, confirm, handed_off, isolate, read, review_path

    client, world = desk.client, desk.world
    event = event_from(client, "model")
    accepted, assigned = handed_off(client, world, event)
    path = review_path(assigned)
    if mode == "freeze":
        desk.ready(assigned.json(), freeze=False)
    else:
        assert upload(client, path, workspace(client, path), "初版合成研究。",
                      instrument=event["instrument"]["instrument_code"]).status_code == 201
    before = workspace(client, path)
    draft = before.json()["versions"][0]
    if mode == "direct":
        draft = review(client, path, draft, "approve").json()["versions"][0]

    def replace_basis(other):
        newer = {**event, "event_version": 2, "rationale": "更正後的合成理由"}
        confirm(world, newer)
        isolate(other, world, newer)
        commit(other, world, read(other, accepted["decision_case_id"], SUPERVISOR),
               "adopt_version", SUPERVISOR, reason="確認新版")

    if mode == "during_upload":
        from modules.research import service
        hold = service.hold_research

        def interleave(world, command):
            monkeypatch.setattr(service, "hold_research", hold)
            with TestClient(client.app) as other:
                replace_basis(other)
            return hold(world, command)

        monkeypatch.setattr(service, "hold_research", interleave)
        stale = upload(client, path, before, "依舊版撰寫。", base=draft["id"])
        assert stale.status_code == 412, stale.text[:150]
    else:
        replace_basis(client)
    after = workspace(client, path)
    assert after.json()["stage"] == "source_changed"
    if mode == "direct":
        def compliance(target):
            return client.post(f"{API}/report-versions/{target['id']}/reviews", headers={
                **auth("compliance-reviewer"), "If-Match": f'"{target["version"]}"', "Idempotency-Key": f"direct-review-{target['id']}",
            }, json={
                "review_type": "compliance", "decision": "approve", "reason_code": "checked",
                "review_policy_version": "m07-review-policy-v1", "report_content_sha256": target["report_content_sha256"],
                "bundle_manifest_sha256": target["bundle_manifest_sha256"],
                "checklist_result_asset_id": world.register_asset("synthetic compliance checklist").asset_id,
            })

        direct = compliance(draft)
        assert direct.status_code == 409 and direct.json()["code"] == "decision_version_changed", direct.text[:150]
        assert len(world.modules["M07"].repository.snapshot().reviews) == 1
        revised = upload(client, path, after, "已按更正理由改寫。", base=draft["id"])
        assert revised.status_code == 201, revised.text
        reviewed = review(client, path, revised.json()["versions"][0], "approve")
        assert reviewed.status_code == 201, reviewed.text
        approved = compliance(reviewed.json()["versions"][0])
        assert approved.status_code == 201, approved.text
    elif mode in {"upload", "during_upload"}:
        assert len(after.json()["versions"]) == 1
        assert upload(client, path, before, "依舊版撰寫。", base=draft["id"]).status_code == 412
        assert after.headers["etag"] != before.headers["etag"]
        new = upload(client, path, after, "重新比對後撰寫。", base=draft["id"], key="rechecked-draft")
        assert new.status_code == 201 and new.json()["stage"] == "review_required"
    elif mode == "review":
        assert review(client, path, draft, "approve").status_code == 409
        assert workspace(client, path, actor="analyst-reviewer").json()["allowed_reviews"] == []
    else:
        assert before.json()["signing"]["can_freeze"]
        assert not after.json()["signing"]["can_freeze"]


@pytest.mark.parametrize("fault", ["query", "asset", "evidence", "conflict", "adopt", "digest", "source_digest", "provenance"])
def test_dispatch_recorded_interruption(desk, monkeypatch, fault):
    from unittest.mock import Mock
    from qa.test_ux_v5_decision import SUPERVISOR, authority_of, commit, read, unanswered
    from tests.modules.legendflow_delivery.test_ux5_delivery_subflow_behavior import _MutableClock, _pause_m09_dispatch
    from workers.tasks.legendflow_delivery.tasks import DispatchWorker

    _, version, _, request = _subscribed_request(desk)
    world = desk.world
    service = world.service("M09", "service")
    send = Mock(wraps=service.channel_send.send)
    monkeypatch.setattr(service.channel_send, "send", send)
    with _pause_m09_dispatch(world):
        assert desk.answer(version, request) == "accepted"
    original, = service.repository.snapshot().jobs.values()
    assert original.status == "pending"
    report = world.modules["M07"].repository.snapshot().versions[world.tenant_id, version["id"]]
    clock = _MutableClock()
    monkeypatch.setattr(service, "_clock", clock)
    with monkeypatch.context() as patch:
        if fault in {"conflict", "adopt"}:
            from qa.test_ux_v5_decision import confirm, isolate
            case_id = report.decision_scope["decision_case_id"]
            event = world.service("M05", "delivery_decisions").repository.read(lambda state: state.cases[case_id].event)
            newer = {**event, "event_version": 2, "rationale": "合成來源更正"}
            confirm(world, newer if fault == "adopt" else event)
            with _pause_m09_dispatch(world):
                isolate(desk.client, world, newer)
        elif fault in {"digest", "source_digest"}:
            key = report.report_asset_id if fault == "digest" else next(
                key for key in report.evidence_snapshot_asset_ids if world.assets[key].label == "ux4-research-draft-provenance")
            patch.delitem(world.service("M07", "service").assets._assets, (world.tenant_id, key))
        elif fault == "provenance":
            patch.delitem(world.assets, next(key for key in report.evidence_snapshot_asset_ids
                                             if world.assets[key].label == "ux4-research-draft-provenance"))
        elif fault == "query":
            patch.setattr(authority_of(world), "condition", unanswered)
            with _pause_m09_dispatch(world):
                record = read(desk.client, report.decision_scope["decision_case_id"], SUPERVISOR)
                asked = commit(desk.client, world, record, "query_source", SUPERVISOR)
            assert asked.json()["source_block"]["reason_code"] == "DECISION_SOURCE_QUERY_UNKNOWN"
        else:
            patch.delitem(world.assets, report.report_asset_id if fault == "asset" else report.evidence_snapshot_asset_ids[0])
        assert DispatchWorker(service).run_once("dispatch", world.tenant_id).leased == 1
        send.assert_not_called()
        job, = service.repository.snapshot().jobs.values()
        with _pause_m09_dispatch(world):
            desk.get(f"/member/reports/{version['id']}/access", "member-a", status=403)
            held = desk.outcome(version)
        assert held["signature"]["state"] == "verified"
        assert not held["reading"]["readable"] and held["blocker"]["owner_role"]
        assert job.status == "retry"
        if fault in {"conflict", "adopt"}:
            # Waiting for a supervisor may outlast the technical failure budget.
            for _ in range(6):
                clock.advance(60)
                assert DispatchWorker(service).run_once("dispatch", world.tenant_id).leased == 1
            send.assert_not_called()
            waiting, = service.repository.snapshot().jobs.values()
            assert waiting.id == original.id and waiting.status == "retry" and waiting.attempt_count == 0
    if fault in {"conflict", "adopt"}:
        commit(desk.client, world, read(desk.client, case_id, SUPERVISOR),
               "retain_original" if fault == "conflict" else "adopt_version", SUPERVISOR, reason="已核對來源")
    if fault == "query":
        restored = commit(desk.client, world, asked, "query_source", SUPERVISOR)
        assert restored.json()["source_block"]["resolved_at"]
    desk.get(f"/member/reports/{version['id']}/access", "member-a", status=403 if fault == "adopt" else 200)
    clock.advance(60)
    for _ in range(6):
        world.tick()
    if fault == "adopt":
        send.assert_not_called()
        assert not desk.outcome(version)["reading"]["readable"]
        return
    send.assert_called_once()
    current, = service.repository.snapshot().jobs.values()
    assert current.id == original.id and desk.count() == (1, 1, 1)


def _original_draft(desk):
    path, _, candidate, _ = make_case(desk.client, desk.world, instrument="2330")
    before = workspace(desk.client, path)
    adopted = desk.client.post(f"{path}/research-versions/adopt-source", headers=adopt_headers(before), json=adoption(before))
    assert adopted.status_code == 201, adopted.text
    return path, adopted.json()["versions"][0], candidate


@pytest.mark.parametrize("fault", [
    "conflict", "formal", "new_draft", "source", "late_conflict", "frozen_conflict", "during_review", "control",
])
def test_direct_review_authority(desk, fault, monkeypatch):
    from tests.modules.research.test_ux5_review_subflow_behavior import propose_people_conflict, supersede_candidate_via_webhook

    client, world = desk.client, desk.world
    if fault == "source":
        path, target, _ = _original_draft(desk)
    else:
        decision = decision_handoff(client)
        path = f"{API}/review-cases/{decision['review_case_id']}"
        code = decision["event"]["instrument"]["instrument_code"]
        target = upload(client, path, workspace(client, path), "合成研究風險分析", instrument=code).json()["versions"][0]
        if fault in {"formal", "late_conflict", "frozen_conflict", "control"}:
            target = desk.scope(path, target, desk.approve(path, target), "合成訊號").json()["versions"][0]
    checked = review(client, path, target, "approve")
    target = checked.json()["versions"][0]
    before = len(world.modules["M07"].repository.snapshot().reviews)
    body = {
        "review_type": "compliance", "decision": "approve", "reason_code": "checked",
        "review_policy_version": "m07-review-policy-v1", "report_content_sha256": target["report_content_sha256"],
        "bundle_manifest_sha256": target["bundle_manifest_sha256"],
        "checklist_result_asset_id": world.register_asset("synthetic compliance checklist").asset_id,
    }

    def direct():
        return desk.post(f"/report-versions/{target['id']}/reviews", body, actor="compliance-reviewer",
                         etag=f'"{target["version"]}"', key="direct-review-authority")

    if fault in {"late_conflict", "frozen_conflict", "control"}:
        assert direct().status_code == 201
        if fault != "late_conflict":
            frozen = desk.freeze(path)
        if fault == "control":
            assert desk.answer(frozen, desk.sign(frozen).json()) == "accepted"
            assert desk.count() == (1, 1, 1)
            return
    if fault == "during_review":
        # M07 has passed preflight when it looks up the checklist. Change
        # People through the actual staff route before the transaction starts.
        assets = world.service("M07", "service").assets
        exists = assets.exists

        def changed(tenant, key):
            if key == body["checklist_result_asset_id"]:
                monkeypatch.setattr(assets, "exists", exists)
                with TestClient(client.app) as other:
                    propose_people_conflict(other, world, persona="compliance-reviewer", instrument="TWSE:" + code)
            return exists(tenant, key)

        monkeypatch.setattr(assets, "exists", changed)
        refused = direct()
        assert refused.status_code == 409 and refused.json()["code"] == "research_reviewer_unavailable"
        assert len(world.modules["M07"].repository.snapshot().reviews) == before
        return
    if fault == "source":
        supersede_candidate_via_webhook(client, world, instrument="2330")
    elif fault == "new_draft":
        assert upload(client, path, checked, "修訂估值與時點", base=target["id"]).status_code == 201
    else:
        disclosure = propose_people_conflict(client, world, persona="compliance-reviewer", instrument="TWSE:" + code)
    if fault == "frozen_conflict":
        current = workspace(client, path).json()
        assert current["review_requirement"]["missing"] == ["compliance"]
        assert current["stage"] == "review_required"
        assert current["signing"]["blocker"]["code"] == "research_reviewer_unavailable"
        assert desk.get(f"/report-versions/{frozen['id']}/signing-package")["missing_reviews"] == ["compliance"]
        assert desk.sign(frozen).status_code == 409
        assert desk.count() == (0, 0, 0)
        from longhao_platform.synthetic_seed import Result
        from qa.test_ux_v4_people import approved, decide

        decide(desk.seed, Result(201, disclosure.json(), disclosure.headers["etag"]), reviewer="compliance-supervisor")
        approved(desk.seed, "clear_conflict", {"disclosure_id": disclosure.json()["id"]},
                 subject="compliance-reviewer", maker="compliance-reviewer", reviewer="compliance-supervisor")
        restored = workspace(client, path).json()
        assert restored["stage"] == "ready_to_sign" and restored["signing"]["blocker"] is None
        assert restored["versions"][0]["reviews"] == current["versions"][0]["reviews"]
        assert desk.sign(frozen).status_code == 202
        return
    if fault == "late_conflict":
        assert direct().status_code == 201  # original receipt
        current = workspace(client, path).json()
        assert not current["signing"]["can_freeze"] and current["review_requirement"]["missing"] == ["compliance"]
        version = current["versions"][0]
        refused = desk.post(f"/report-versions/{version['id']}/freeze", {
            "report_content_sha256": version["report_content_sha256"], "bundle_manifest_sha256": version["bundle_manifest_sha256"],
            "required_review_ids": [row["id"] for row in version["reviews"]], "canonicalization": "RFC8785",
        }, actor="analyst", etag=f'"{version["version"]}"')
        assert refused.status_code == 409 and refused.json()["code"] == "research_reviewer_unavailable"
        return
    assert review(client, path, target, "approve", actor="compliance-reviewer", kind="compliance").status_code in (409, 412)
    assert direct().status_code in (409, 412)
    assert len(world.modules["M07"].repository.snapshot().reviews) == before


@pytest.mark.parametrize("phase", ["retry", "published", "control"])
def test_candidate_replacement_at_publication(desk, phase, monkeypatch):
    from time import sleep
    from unittest.mock import Mock
    from qa.test_ux_v5_decision import SERVICE_CODE, onboard_customer, seed_configuration
    from tests.modules.legendflow_delivery.test_ux5_delivery_subflow_behavior import _pause_m09_dispatch
    from tests.modules.research.test_ux5_review_subflow_behavior import supersede_candidate_via_webhook

    client, world = desk.client, desk.world
    onboard_customer(desk.seed, seed_configuration(desk.seed), "member-a", "合成會員甲", "+886900008720")
    path, draft, candidate = _original_draft(desk)
    scoped = desk.scope(path, draft, desk.approve(path, draft), "合成原稿訊號", audience_policy={
        "policy_id": str(uuid4()), "policy_version": "v5-audience-1", "service_codes": [SERVICE_CODE],
        "restriction_policy_version": "v5-restriction-1"})
    desk.approve(path, scoped.json()["versions"][0])
    version = desk.freeze(path)
    request = desk.sign(version).json()
    bundles = world.service("M08", "report_bundles")
    access = f"/member/reports/{version['id']}/access"
    channel = world.service("M09", "channel_send")
    send = Mock(wraps=channel.send)
    monkeypatch.setattr(channel, "send", send)
    with _pause_m09_dispatch(world):
        if phase != "published":
            bundles.fail(world.tenant_id, version["id"], version["recommendation_version_ids"][0], "timeout")
        assert desk.answer(version, request) == "accepted"
        if phase == "published":
            desk.get(access, "member-a")
        else:
            assert desk.count() == (1, 1, 0)
            pending, = world.modules["M08"].repository.snapshot().jobs.values()
            assert pending.status == "retry" and pending.attempt_count == 1
        if phase != "control":
            supersede_candidate_via_webhook(client, world, instrument="2330")
            assert (world.tenant_id, candidate) in world.modules["M07"].repository.snapshot().superseded_candidates
        bundles._failures.clear()
    if phase != "published":
        sleep(3)
    for _ in range(5):
        world.tick()
    assert desk.count() == (1, 1, int(phase != "retry"))
    if phase != "published":
        finished, = world.modules["M08"].repository.snapshot().jobs.values()
        assert finished.id == pending.id and finished.status == ("dead_letter" if phase == "retry" else "complete")
    assert send.call_count == int(phase == "control")
    desk.get(access, "member-a", status=200 if phase == "control" else 403)
    outcome = desk.outcome(version)
    assert outcome["signature"]["state"] == "verified"
    assert outcome["reading"]["readable"] == (phase == "control")
    if phase != "control":
        assert outcome["blocker"]["owner_role"] == "analyst"


@pytest.mark.parametrize("fault", ["conflict", "lookup", "creation", "control"])
def test_private_dispatch_pause(delivery_host, monkeypatch, fault):  # noqa: F811
    from unittest.mock import Mock, patch
    from qa.test_ux_v5_decision import SUPERVISOR, commit, confirm, handed_off, isolate, read
    from tests.modules.legendflow_delivery.test_ux5_delivery_subflow_behavior import (
        SYNTHETIC_MEMBER_SERVICE_CODE, _MutableClock, _pause_m09_dispatch, bound_event, publish_decision,
    )
    from workers.tasks.legendflow_delivery.tasks import DispatchWorker

    seed, runtime, _, _ = delivery_host
    world = seed.world
    _, _, event = bound_event(seed, monkeypatch)
    accepted, assigned = handed_off(seed.client, world, event)
    service = world.service("M09", "service")
    send = Mock(wraps=service.channel_send.send)
    monkeypatch.setattr(service.channel_send, "send", send)
    lookup = runtime.decision_inbox.intake._member_lookup
    permits = service.publications.permits
    failed = []

    def once(*args):
        if not failed:
            failed.append(True)
            with patch.object(lookup, "lookup", side_effect=TimeoutError):
                return permits(*args)
        return permits(*args)

    with _pause_m09_dispatch(world):
        if fault == "creation":
            monkeypatch.setattr(service.publications, "permits", once)
        formal = publish_decision(seed.client, world, assigned.json(), SYNTHETIC_MEMBER_SERVICE_CODE)
        if fault == "creation":
            assert failed
        else:
            original, = service.repository.snapshot().jobs.values()
            assert original.status == "pending"
        clock = _MutableClock()
        monkeypatch.setattr(service, "_clock", clock)
        if fault == "conflict":
            confirm(world, event)
            isolate(seed.client, world, {**event, "event_version": 2, "rationale": "合成更正"})
        if fault in {"conflict", "lookup"}:
            with monkeypatch.context() as change:
                if fault == "lookup":
                    change.setattr(lookup, "lookup", Mock(side_effect=TimeoutError))
                assert DispatchWorker(service).run_once("dispatch", world.tenant_id).leased == 1
                send.assert_not_called()
                job, = service.repository.snapshot().jobs.values()
                assert job.status == "retry" and job.id == original.id
        if fault == "conflict":
            commit(seed.client, world, read(seed.client, accepted["decision_case_id"], SUPERVISOR),
                   "retain_original", SUPERVISOR, reason="已確認原事件")
    clock.advance(60)
    for _ in range(6):
        world.tick()
    assert seed.call("member-b", "GET", f"/member/reports/{formal['id']}/access").status == 200
    send.assert_called_once()


def assert_no_resign(desk, version):
    current = desk.get(f"/report-versions/{version['id']}")
    assert current["state"] == "signature_pending"
    assert desk.sign(current).status_code == 409
    assert desk.post("/signing-batches", {"items": [item(current)], "credential_id": desk.credential,
                     "signing_intent_confirmed": True, "exclusions": []}).status_code == 409
    assert desk.count() == (1, 0, 0) and len(desk.provider._sessions) == 1


@pytest.mark.parametrize("minutes,worker", [(1, False), (6, False), (6, True)])
def test_query_during_creation(desk, monkeypatch, minutes, worker):
    from workers.tasks.report_signature import tasks

    _, version = desk.ready(decision_handoff(desk.client))
    service = desk.world.service("M07", "service")
    results = []

    def query():
        request, = service.repository.snapshot().signature_requests.values()
        assert request.provider_transaction_id is None
        with monkeypatch.context() as patch:
            patch.setattr(service, "_clock", lambda: utc_now() + timedelta(minutes=minutes))
            if worker:
                patch.setattr(tasks, "utc_now", service._clock)
                assert tasks.SignatureExpiryReconciler(service.repository, desk.provider).run_once("expiry").expired == 0
            response = TestClient(desk.client.app).post(f"{API}/report-versions/{version['id']}/signature-query",
                json={"signature_request_id": request.id}, headers={**auth("analyst-signer"), "Idempotency-Key": "during-create"})
            results.append(response.json()["result"])

    between_sends(desk, monkeypatch, query)
    sent = desk.sign(version)
    assert sent.status_code == 202
    assert results == ["unknown"]
    assert_no_resign(desk, version)
    desk.provider.settle(sent.json()["provider_session_ref"], "verified")
    assert desk.ask(version).json()["result"] == "established"
    assert desk.answer(version, sent.json()) == "accepted"
    assert desk.count() == (1, 1, 1)


@pytest.mark.parametrize("route", ["single", "batch", "reverify"])
def test_late_signer_conflict(desk, monkeypatch, route):
    world = desk.world
    if route == "batch":
        version, other = same_text_pair(desk)
        batch = desk.post("/signing-batches", {
            "items": [item(version), item(other)], "credential_id": desk.credential,
            "exclusions": [], "signing_intent_confirmed": True,
        })
        assert batch.status_code == 202
        attempt = desk.outcome(version)["signature"]["attempts"][0]
        request = {"id": attempt["signature_request_id"], "provider_session_ref": attempt["provider_ref"]}
    else:
        _, version = desk.ready(decision_handoff(desk.client))
        request = desk.sign(version).json()
    desk.provider.settle(request["provider_session_ref"], "verified")
    qualifications = world.service("M07", "qualifications")
    verify = qualifications.verify
    people = desk.client.app.state.runtime.people
    principal = people.identities[world.tenant_id, SIGNER].principal
    instrument = version["decision_scope"]["instrument"]
    symbol = instrument["market"] + ":" + instrument["instrument_code"]
    evidence = world.register_asset("synthetic disclosure")

    def disclose(*args):
        monkeypatch.setattr(qualifications, "verify", verify)
        people.request_change(principal, SIGNER, {
            "kind": "conflict_disclosure", "details": {"instruments": [symbol]},
            "effective_at": iso(utc_now() - timedelta(minutes=1)), "reason": "合成揭露",
            "evidence_id": evidence.asset_id,
        }, people.get_staff(principal, SIGNER).revision, "late-disclosure")
        return verify(*args)

    if route == "reverify":
        sent = []
        post = desk.client.post

        def capture(url, **kwargs):
            sent.append((url, kwargs["json"], kwargs["headers"]["Idempotency-Key"]))
            return post(url, **kwargs)

        with monkeypatch.context() as patch:
            patch.setattr(desk.client, "post", capture)

            def unavailable(*args):
                raise TimeoutError()
            patch.setattr(qualifications, "verify", unavailable)
            assert desk.answer(version, request) == "quarantined"
        assert desk.ask(version).json()["result"] == "established"
        (url, body, key), = sent
        monkeypatch.setattr(qualifications, "verify", disclose)
        response = post(url, json=body, headers={
            **auth("signature-adapter"), **desk.seed.webhook_headers("m07-signature-provider", signature="valid"),
            "Idempotency-Key": key})
        assert response.status_code == 202 and response.headers["Idempotency-Replayed"] == "true"
        world.tick()
    else:
        monkeypatch.setattr(qualifications, "verify", disclose)
        assert desk.answer(version, request) == "quarantined"
    assert desk.count() == (2 if route == "batch" else 1, 0, 0)
    assert any(row.aggregate_id == request["id"] and row.reason_code == "PEOPLE_INSTRUMENT_CONFLICT"
               for row in world.modules["M07"].repository.snapshot().audit_events)


@pytest.mark.parametrize("phase", ["creating", "lost", "normal"])
def test_signature_key_reservation(desk, monkeypatch, phase):
    first, second = same_text_pair(desk)
    key = "signature-shared-key"
    competing = []

    def send(version):
        return TestClient(desk.client.app).post(
            f"{API}/report-versions/{version['id']}/signature", json=desk.body(version),
            headers={**auth("analyst-signer"), "Idempotency-Key": key, "If-Match": f'"{version["version"]}"'})

    def overlap():
        competing.extend([send(second), send(first)])

    if phase == "creating":
        between_sends(desk, monkeypatch, overlap)
    if phase == "lost":
        desk.provider.failure_mode = "lost_response"
    original = desk.sign(first, key=key)
    desk.provider.failure_mode = None
    assert original.status_code == (503 if phase == "lost" else 202)
    repo = desk.world.modules["M07"].repository
    repo.replace_for_test(repo.snapshot())
    if not competing:
        overlap()
    different, same = competing
    assert different.status_code == 409 and different.json()["code"] == "idempotency_conflict"
    assert same.status_code == (409 if phase == "creating" else original.status_code)
    replay = desk.sign(first, key=key)
    assert replay.status_code == original.status_code
    if phase == "lost":
        assert replay.json()["code"] == original.json()["code"]
        assert replay.json()["detail"] == original.json()["detail"]
        assert replay.headers.get("Idempotency-Replayed") == "true"
    else:
        assert replay.headers["Idempotency-Replayed"] == "true" and replay.json() == original.json()
    assert desk.count() == (1, 0, 0)
    ref, = desk.provider._sessions
    request, = repo.snapshot().signature_requests.values()
    desk.provider.settle(ref, "verified")
    assert desk.ask(first).json()["result"] == "established"
    assert desk.answer(first, {"id": request.id, "provider_session_ref": ref}) == "accepted"
    assert desk.count() == (1, 1, 1)
    assert desk.sign(second, key=key).status_code == 409
    assert desk.sign(second, key="signature-independent-key").status_code == 202
    assert desk.count() == (2, 1, 1) and len(desk.provider._sessions) == 2


def review_batch(desk, *versions):
    return {"items": [item(row) for row in versions], "exclusions": [], "credential_id": desk.credential,
            "signing_intent_confirmed": True}


def reload_signatures(desk):
    repo = desk.world.modules["M07"].repository
    repo.replace_for_test(repo.snapshot())


def assert_fenced_attempt(desk, version):
    current = desk.get(f"/report-versions/{version['id']}")
    assert desk.sign(current).status_code == 409
    assert desk.post("/signing-batches", review_batch(desk, current)).status_code == 409
    assert desk.count() == (1, 0, 0)


@pytest.mark.parametrize("lost", [False, True])
@pytest.mark.parametrize("case", ["digest", "negative", "matching"])
def test_review_early_success(desk, monkeypatch, lost, case):
    _, version = desk.ready(decision_handoff(desk.client))
    provider = desk.provider
    make = provider.create_session
    other = TestClient(desk.client.app, raise_server_exceptions=False)
    early = {}

    def create(**kw):
        handle = make(**kw)
        ref = handle.provider_transaction_id
        provider.settle(ref, "verified")
        early.update(id=kw["signature_request_id"], provider_session_ref=ref)
        with monkeypatch.context() as patch:
            patch.setattr(desk, "client", other)
            with pytest.raises(AssertionError, match="signature_session_unconfirmed"):
                desk.answer(version, early, **({"bundle_manifest_sha256": "f" * 64} if case == "digest" else {}))
            pending, = desk.world.modules["M07"].repository.snapshot().signature_requests.values()
            assert pending.provider_transaction_id is None
        if lost:
            from modules.report_signature.domain import DependencyUnavailableError
            raise DependencyUnavailableError("lost")
        return handle

    monkeypatch.setattr(provider, "create_session", create)
    assert desk.sign(version).status_code == (503 if lost else 202)
    reload_signatures(desk)
    if case == "negative":
        provider.settle(early["provider_session_ref"], "failed")
    if lost or case != "digest":
        assert desk.ask(version).json()["result"] == ("established" if case == "matching" else "unknown")
    if case == "matching":
        assert desk.answer(version, early) == "accepted"
        assert desk.count() == (1, 1, 1)
    else:
        assert desk.answer(version, early) == "quarantined"
        assert_fenced_attempt(desk, version)


@pytest.mark.parametrize("negative", [True, False])
def test_review_evidence_outage(desk, monkeypatch, negative):
    from modules.report_signature.domain import DependencyUnavailableError
    _, version = desk.ready(decision_handoff(desk.client))
    request = desk.sign(version).json()
    ref = request["provider_session_ref"]
    desk.provider.settle(ref, "verified")
    assets = desk.world.service("M07", "service").assets
    digest = assets.sha256_of
    post, sent = desk.client.post, []

    def unavailable(tenant, uid):
        if desk.world.assets[uid].label.startswith("signed "):
            raise DependencyUnavailableError("offline")
        return digest(tenant, uid)

    def capture(url, **kwargs):
        sent.append((url, kwargs["json"], kwargs["headers"]["Idempotency-Key"]))
        return post(url, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(assets, "sha256_of", unavailable)
        patch.setattr(desk.client, "post", capture)
        assert desk.answer(version, request) == "quarantined"
    reload_signatures(desk)
    if negative:
        desk.provider.settle(ref, "failed")
        assert desk.ask(version).json()["result"] == "unknown"
        assert_fenced_attempt(desk, version)
    else:
        assert desk.ask(version).json()["result"] == "established"
        (url, body, key), = sent
        for _ in range(2):
            response = post(url, json=body, headers={
                **auth("signature-adapter"), **desk.seed.webhook_headers("m07-signature-provider", signature="valid"),
                "Idempotency-Key": key})
            assert response.status_code == 202
            desk.world.tick()
            assert desk.count() == (1, 1, 1)


@pytest.mark.parametrize("entry", ["s07", "recovery"])
def test_review_recovery_lookup_confirmed_failure_allows_retry(desk, entry):
    from qa.test_ux_v4_recovery import get, act

    _, version = desk.ready(decision_handoff(desk.client))
    request = desk.sign(version).json()
    desk.provider.settle(request["provider_session_ref"], "failed")
    if entry == "recovery":
        actor = "analyst-signer"
        original = get(desk.client, "signature", request["id"], actor)
        response = act(desk.client, "signature", original, actor)
        assert response.status_code == 200
        assert response.json()["last_lookup"]["state"] == "failed"
    else:
        assert desk.ask(version).json()["result"] == "failed"

    reload_signatures(desk)
    signature = desk.outcome(version)["signature"]
    assert signature["state"] == "failed"
    assert signature["can_retry"] and not signature["can_query"]
    assert desk.count() == (1, 0, 0)
    current = desk.get(f"/report-versions/{version['id']}")
    assert current["bundle_manifest_sha256"] == version["bundle_manifest_sha256"]
    retry = desk.sign(current)
    assert retry.status_code == 202, retry.text
    assert desk.answer(current, retry.json()) == "accepted"
    assert [row["state"] for row in desk.outcome(version)["signature"]["attempts"]] == ["failed", "verified"]
    assert desk.count() == (2, 1, 1)


def test_review_recovery_lookup_after_s07_success(desk):
    from qa.test_ux_v4_recovery import get, act

    _, version = desk.ready(decision_handoff(desk.client))
    request = desk.sign(version).json()
    ref, actor = request["provider_session_ref"], "analyst-signer"
    desk.provider.settle(ref, "verified")
    assert desk.ask(version).json()["result"] == "established"
    reload_signatures(desk)
    desk.provider.settle(ref, "failed")
    original = get(desk.client, "signature", request["id"], actor)
    response = act(desk.client, "signature", original, actor)
    assert response.status_code == 200
    assert response.json()["last_lookup"]["state"] == "unknown"
    reload_signatures(desk)
    assert_fenced_attempt(desk, version)


@pytest.mark.parametrize("first,second", [("verified", "failed"), ("failed", "verified"), ("verified", "verified")])
def test_review_recovery_lookup(desk, first, second):
    from qa.test_ux_v4_recovery import get, act
    _, version = desk.ready(decision_handoff(desk.client))
    request = desk.sign(version).json()
    ref, actor = request["provider_session_ref"], "analyst-signer"
    desk.provider.settle(ref, first)
    result = act(desk.client, "signature", get(desk.client, "signature", request["id"], actor), actor)
    assert result.json()["last_lookup"]["state"] == ("succeeded" if first == "verified" else "failed")
    reload_signatures(desk)
    desk.provider.settle(ref, second)
    if second == "failed":
        assert desk.ask(version).json()["result"] == "unknown"
    elif first == "failed":
        assert desk.answer(version, request) == "quarantined"
    else:
        assert desk.answer(version, request) == "accepted"
        assert desk.count() == (1, 1, 1)
        return
    assert_fenced_attempt(desk, version)


@pytest.mark.parametrize("failure", [TimeoutError, ConnectionResetError])
@pytest.mark.parametrize("batch", [False, True])
def test_review_transport_timeout(desk, monkeypatch, batch, failure):
    a, b = same_text_pair(desk)
    desk.client = TestClient(desk.client.app, raise_server_exceptions=False)
    make, calls = desk.provider.create_session, []

    def create(**kw):
        calls.append(kw["signature_request_id"])
        if len(calls) == 1:
            raise failure()
        return make(**kw)

    def send():
        if batch:
            return desk.post("/signing-batches", review_batch(desk, a, b), key="transport-review")
        return desk.sign(a, key="transport-review")

    monkeypatch.setattr(desk.provider, "create_session", create)
    original = send()
    reload_signatures(desk)
    replay = send()
    assert original.status_code == replay.status_code == (202 if batch else 503)
    assert replay.headers["Idempotency-Replayed"] == "true"
    if batch:
        assert original.json() == replay.json()
        assert [row["state"] for row in replay.json()["items"]] == ["unknown", "waiting"]
    else:
        assert original.json()["code"] == replay.json()["code"]
    assert len(calls) == desk.count()[0] == (2 if batch else 1)


@pytest.mark.parametrize("item", [0, 1])
def test_review_qualification_disconnect(desk, monkeypatch, item):
    """A dropped connection is a pause, never a 500 that strands the rest of a confirmed batch."""
    a, b = same_text_pair(desk)
    desk.client = TestClient(desk.client.app, raise_server_exceptions=False)
    qualifications = desk.world.service("M07", "qualifications")
    verify, calls = qualifications.verify, []

    def disconnected(*args):
        calls.append(args)
        if len(calls) == item + 1:
            raise ConnectionResetError()
        return verify(*args)

    def send():
        return desk.post("/signing-batches", review_batch(desk, a, b), key="qualification-review")

    monkeypatch.setattr(qualifications, "verify", disconnected)
    original = send()
    reload_signatures(desk)
    replay = send()
    if item == 0:  # Nothing was frozen, so the same key may send the list once.
        assert (original.status_code, desk.count()[0]) == (503, 2)
        assert replay.status_code == 202 and replay.headers["Idempotency-Replayed"] == "false"
    else:  # The first item was never reserved. The second is sent, and a replay adds nothing.
        assert original.status_code == replay.status_code == 202 and original.json() == replay.json()
        assert [row["state"] for row in original.json()["items"]] == ["not_sent", "waiting"]
        assert desk.count()[0] == 1


@pytest.mark.parametrize("offline", [False, True])
def test_review_batch_receipt(desk, monkeypatch, offline):
    from modules.report_signature.domain import DependencyUnavailableError
    a, b = same_text_pair(desk)

    def send(*versions):
        return desk.post("/signing-batches", review_batch(desk, *versions), key="frozen-review")

    original = send(a, b).json()
    row = next(r for r in desk.world.modules["M07"].repository.snapshot().signature_requests.values() if r.report_version_id == a["id"])
    assert desk.answer(a, dict(id=row.id, provider_session_ref=row.provider_transaction_id)) == "accepted"
    reload_signatures(desk)

    def unavailable(*args):
        raise DependencyUnavailableError("offline")

    if offline:
        monkeypatch.setattr(desk.world.service("M07", "qualifications"), "verify", unavailable)
    replay = send(a, b)
    assert replay.status_code == 202 and replay.headers["Idempotency-Replayed"] == "true"
    assert replay.json() == original
    assert send(a).status_code == 409
    changed = desk.post("/signing-batches", review_batch(desk, a, a), key="frozen-review")
    assert changed.status_code == 409 and changed.json()["code"] == "idempotency_conflict"
    assert desk.post("/signing-batches", review_batch(desk, a, b), key="frozen-review",
                     actor="analyst-reviewer").status_code == 403
    assert desk.get(f"/signing-batches/{original['id']}")["items"][0]["state"] == "verified"
    assert desk.count() == (2, 1, 1)

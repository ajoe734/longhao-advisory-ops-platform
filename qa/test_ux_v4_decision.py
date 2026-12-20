"""UC-05 through the actual platform router and the synthetic M05/M06 event relay."""
from __future__ import annotations

import hashlib
import hmac
import json
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from time import time
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from longhao_platform.app import PlatformRuntime, SyntheticAuthenticator
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from longhao_platform.synthetic_seed import SERVICE_CODE, Seeder, iso, publish_research
from longhao_platform.synthetic_world import existing_world
from longhao_platform.types import utc_now
from modules.decision.synthetic import SyntheticMemberPortfolioLookup
from modules.pantheon_intake.domain import canonical_hash, wire_time
from modules.pantheon_intake.plugin import SYNTHETIC_PANTHEON_KEY_ID, SYNTHETIC_PANTHEON_SECRET

CASES = "/api/v1/decision-cases"
EVENTS = "/api/v1/decision-events"


def identity(key: str = "analyst") -> dict[str, str]:
    return {"Authorization": PERSONAS_BY_KEY[key].authorization}


@pytest.fixture
def platform(monkeypatch):
    # Test isolation is explicit; the ordinary adapter default is durable.
    monkeypatch.setenv("LONGHAO_DECISION_SQLITE_PATH", ":memory:")
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"))
    app = create_app(runtime)
    with TestClient(app) as client:
        assert runtime.readiness()[1]["broken_modules"] == []
        yield client, existing_world(runtime)


def sample_case(client, kind: str):
    page = client.get(CASES, params={"portfolio_kind": kind}, headers=identity())
    assert page.status_code == 200
    (row,) = page.json()["items"]
    return client.get(f"{CASES}/{row['id']}", headers=identity())


def event_from(client, kind: str) -> dict:
    event = deepcopy(sample_case(client, kind).json()["event"])
    event["event_id"] = str(uuid4())
    return event


def post_event(client, event: dict, *, key: str | None = None, signed: bool = True, rehash: bool = True):
    event = deepcopy(event)
    if rehash:
        event.pop("payload_sha256", None)
        event["payload_sha256"] = canonical_hash(event)
    raw = json.dumps(event, ensure_ascii=False).encode("utf-8")
    timestamp, nonce = str(int(time())), uuid4().hex
    material = f"{timestamp}\n{nonce}\nPOST\n{EVENTS}\n{hashlib.sha256(raw).hexdigest()}".encode()
    signature = hmac.new(SYNTHETIC_PANTHEON_SECRET, material, hashlib.sha256).hexdigest()
    headers = {"Content-Type": "application/json", "Idempotency-Key": key or f"event:{uuid4()}"}
    if signed:
        headers.update({
            "X-Integration-Key-Id": SYNTHETIC_PANTHEON_KEY_ID, "X-Webhook-Timestamp": timestamp,
            "X-Webhook-Nonce": nonce, "X-Webhook-Signature": signature,
        })
    return client.post(EVENTS, content=raw, headers=headers)


def action(client, record, name: str, *, actor: str = "analyst", key: str | None = None, **fields):
    return client.post(f"{CASES}/{record.json()['id']}/actions", headers={
        **identity(actor), "If-Match": record.headers["etag"], "Idempotency-Key": key or f"action:{uuid4()}",
    }, json={"action": name, "reason": "UC-05 合成證據", **fields})


@pytest.mark.parametrize("kind", ["model", "member"])
def test_verified_intake_and_dedup(platform, kind):
    client, world = platform
    event = event_from(client, kind)
    event["research_at"] = wire_time(utc_now() - timedelta(minutes=10))
    assert post_event(client, event, signed=False).status_code == 401
    accepted = post_event(client, event)
    repeated = post_event(client, event)
    assert accepted.status_code == repeated.status_code == 202
    assert accepted.json()["status"] == "accepted"
    assert repeated.json() == {**accepted.json(), "status": "duplicate"}
    assert repeated.headers["idempotency-replayed"] == "true"
    detail = client.get(f"{CASES}/{accepted.json()['decision_case_id']}", headers=identity()).json()
    body = detail["event"]
    assert body["portfolio"] == event["portfolio"]
    assert body["research_at"] == event["research_at"]
    assert body["executed_at"] == event["executed_at"]
    assert body["data_at"] < body["decided_at"] < body["research_at"] < detail["received_at"]
    change = detail["changes"][0]
    assert (change["before_pct"], change["after_pct"]) == ("5" if kind == "model" else "0", "8")
    assert body["evidence"] == event["evidence"]
    assert world.modules["M05"].repository.snapshot().candidates == {}
    if kind == "member":
        binding = detail["member_binding"]
        assert binding["customer_id"] == body["portfolio"]["owner_ref"]
        assert binding["approved_agent_version"] == body["portfolio"]["agent_ref_version"]
        assert (binding["authorization_version"], binding["profile_version"], binding["entitlement_version"]) == (1, 1, 1)
    else:
        assert detail["member_binding"] is None


def test_already_accepted_member_replay_preserves_original_receipt_after_entitlement_change(platform, monkeypatch):
    client, _ = platform
    event = event_from(client, "member")
    accepted = post_event(client, event, key="member-acceptance-receipt")
    assert accepted.status_code == 202, accepted.text
    receipt = accepted.json()
    case_url = f"{CASES}/{receipt['decision_case_id']}"
    original = client.get(case_url, headers=identity()).json()
    original_lookup = SyntheticMemberPortfolioLookup.lookup

    def inactive(self, tenant_id, portfolio_ref):
        return replace(original_lookup(self, tenant_id, portfolio_ref), entitlement_active=False)

    monkeypatch.setattr(SyntheticMemberPortfolioLookup, "lookup", inactive)
    repeated = post_event(client, event, key="member-replay-new-key")
    assert repeated.status_code == 202, repeated.text
    assert repeated.json() == {**receipt, "status": "duplicate"}
    assert repeated.headers["idempotency-replayed"] == "true"
    assert client.get(case_url, headers=identity()).json() == original
    assert post_event(client, event, signed=False).status_code == 401

    invalid = post_event(client, {
        **event, "rationale": "不同內容", "payload_sha256": receipt["payload_sha256"],
    }, rehash=False)
    assert invalid.status_code == 422 and invalid.json()["code"] == "DECISION_HASH_MISMATCH"
    new_event = post_event(client, {**event, "event_id": str(uuid4())})
    assert new_event.status_code == 409 and new_event.json()["code"] == "DECISION_MEMBER_BINDING_INACTIVE"


def test_conflicting_hash_quarantines_only_changed_content_and_requires_supervisor(platform):
    client, world = platform
    event = event_from(client, "model")
    accepted = post_event(client, event, key="inhash-original")
    case_id = accepted.json()["decision_case_id"]
    case_url = f"{CASES}/{case_id}"
    changed = {**event, "event_version": 2, "rationale": "異版內容"}
    conflict = post_event(client, changed, key="inhash-original")
    assert conflict.status_code == 409 and conflict.json()["code"] == "DECISION_HASH_CONFLICT"
    assert post_event(client, changed).status_code == 409
    record = client.get(case_url, headers=identity())
    assert record.json()["event"]["rationale"] == event["rationale"]
    assert len(record.json()["conflicts"]) == 1
    assert record.json()["conflict_pending"] and record.json()["allowed_actions"] == []
    assert action(client, record, "take").status_code == 409
    assert action(client, record, "retain_original").status_code == 403
    recovered = action(client, record, "retain_original", actor="research-supervisor")
    assert recovered.status_code == 200
    assert not recovered.json()["conflict_pending"]
    assert recovered.json()["conflicts"][0]["resolved_at"]
    assert post_event(client, changed).status_code == 409
    assert not client.get(case_url, headers=identity()).json()["conflict_pending"]
    assert action(client, recovered, "take").status_code == 200
    assert world.modules["M06"].repository.snapshot().cases == {}


def test_member_binding_missing_and_mismatch_are_isolated_and_recoverable(platform, monkeypatch):
    client, world = platform
    template = event_from(client, "member")
    source = template["portfolio"]["portfolio_ref"]
    real_lookup = SyntheticMemberPortfolioLookup.lookup
    received_keys = []

    def missing(self, tenant_id, portfolio_ref):
        received_keys.append((tenant_id, portfolio_ref))
        return None

    with monkeypatch.context() as patch:
        patch.setattr(SyntheticMemberPortfolioLookup, "lookup", missing)
        missing_binding = post_event(client, template, key="recover-same-event")
        assert missing_binding.status_code == 409
        assert missing_binding.json()["code"] == "DECISION_MEMBER_BINDING_MISSING"
        duplicate_missing = post_event(client, template, key="recover-same-event-new-key")
        assert duplicate_missing.status_code == 409
        assert duplicate_missing.json()["code"] == "DECISION_MEMBER_BINDING_MISSING"
    assert received_keys == [(world.tenant_id, source), (world.tenant_id, source)]
    assert not client.get(CASES, params={"q": template["event_id"]}, headers=identity()).json()["items"]
    quarantines = [
        row for row in client.app.state.runtime.decision_repository.snapshot().audit_events
        if row["event_id"] == template["event_id"] and row["action"] == "source_quarantine"
    ]
    assert len(quarantines) == 1

    for field, value in (("owner_ref", str(uuid4())), ("agent_ref", "SPOOFED"), ("agent_ref_version", "wrong")):
        event = {**template, "event_id": str(uuid4()), "portfolio": {**template["portfolio"], field: value}}
        response = post_event(client, event)
        assert response.status_code == 409 and response.json()["code"] == "DECISION_MEMBER_BINDING_MISMATCH"

    def inactive(self, tenant_id, portfolio_ref):
        binding = real_lookup(self, tenant_id, portfolio_ref)
        return replace(binding, entitlement_active=False) if binding else None

    with monkeypatch.context() as patch:
        patch.setattr(SyntheticMemberPortfolioLookup, "lookup", inactive)
        event = {**template, "event_id": str(uuid4())}
        response = post_event(client, event)
        assert response.status_code == 409 and response.json()["code"] == "DECISION_MEMBER_BINDING_INACTIVE"

    supervisor = identity("research-supervisor")
    queue = client.get(CASES, headers=supervisor).json()
    assert queue["counts"]["quarantined"] == 5
    receipts = queue["source_quarantine"]
    assert len(receipts) == 5 and all("portfolio" not in item for item in receipts)
    assert client.get(CASES, headers=identity()).json()["source_quarantine"] == []
    recovered = post_event(client, template, key="recover-same-event")
    assert recovered.status_code == 202
    queue = client.get(CASES, headers=supervisor).json()
    assert queue["counts"]["quarantined"] == 4
    assert next(row for row in queue["source_quarantine"] if row["event_id"] == template["event_id"])["resolved_at"]
    assert world.modules["M05"].repository.snapshot().candidates == {}


@pytest.mark.parametrize(("name", "expected"), [
    ("owner", "DECISION_SOURCE_SCOPE"), ("future_data", "DECISION_TIME_ORDER"),
    ("early_trade", "DECISION_TIME_ORDER"), ("member_trade", "DECISION_TIME_ORDER"),
    ("mismatched_evidence", "DECISION_EVIDENCE_INVALID"), ("cross_member_evidence", "DECISION_EVIDENCE_INVALID"),
    ("direction", "DECISION_DIRECTION_MISMATCH"), ("weights", "DECISION_HOLDINGS_INVALID"),
    ("bad_hash", "DECISION_HASH_MISMATCH"),
])
def test_reject_unverifiable_source_content(platform, name, expected):
    client, _world = platform
    kind = "member" if name in {"member_trade", "cross_member_evidence"} else "model"
    event = event_from(client, kind)
    if name == "owner":
        event["portfolio"]["owner_ref"] = "SPOOFED-INVESTMENT-COMPANY"
    elif name == "future_data":
        event["data_at"] = wire_time(utc_now() + timedelta(hours=1))
    elif name == "early_trade":
        event["executed_at"] = event["data_at"]
    elif name == "member_trade":
        event["executed_at"] = event["decided_at"]
    elif name == "mismatched_evidence":
        event["evidence"][0]["sha256"] = "0" * 64
    elif name == "cross_member_evidence":
        event["evidence"] = event_from(client, "model")["evidence"]
    elif name == "direction":
        event["decision_type"] = "exit"
    elif name == "weights":
        event["after"][0]["weight_pct"] = "101"
    response = post_event(client, event, rehash=name != "bad_hash")
    assert response.status_code in (403, 422)
    assert response.json()["code"] == expected
    assert client.get(CASES, params={"q": event["event_id"]}, headers=identity()).json()["items"] == []


def test_inbox_case_controls_member_scope_authorization_and_return_reopen(platform, monkeypatch):
    client, _world = platform
    record = sample_case(client, "member")
    case_id = record.json()["id"]
    assert client.get(CASES).status_code == 401
    assert client.get(CASES, headers=identity("sales")).status_code == 403
    assert client.get(f"{CASES}/{case_id}", headers=identity("analyst-2")).status_code == 404
    assert client.get(CASES, params={"portfolio_kind": "member"}, headers=identity("analyst-2")).json()["items"] == []
    assert client.get(f"{CASES}/{case_id}", headers=identity("analyst-reviewer")).json()["allowed_actions"] == []
    assert action(client, record, "take", actor="analyst-reviewer").status_code == 403
    assert client.post(f"{CASES}/{case_id}/actions", headers=identity(), json={
        "action": "take", "reason": "缺少版本條件",
    }).status_code == 428

    foreign = replace(PERSONAS_BY_KEY["analyst"].principal(), tenant_id=uuid4())

    class TwoTenantAuthenticator(SyntheticAuthenticator):
        def authenticate(self, request):
            if request.headers.get("authorization") == "test-foreign-tenant":
                return foreign
            return super().authenticate(request)

    monkeypatch.setattr(client.app.state.runtime, "authenticator", TwoTenantAuthenticator())
    foreign_headers = {"Authorization": "test-foreign-tenant"}
    assert client.get(f"{CASES}/{case_id}", headers=foreign_headers).status_code == 404
    assert client.get(CASES, headers=foreign_headers).json()["items"] == []

    take = action(client, record, "take", key="claim-replay-key")
    assert take.status_code == 200 and take.json()["state"] == "opened"
    repeated = action(client, record, "take", key="claim-replay-key")
    assert repeated.json() == take.json() and repeated.headers["idempotency-replayed"] == "true"
    assert action(client, record, "return_to_source").status_code == 412
    assert action(client, take, "request_evidence", key="claim-replay-key").status_code == 409
    missing = action(client, take, "request_evidence")
    assert missing.json()["state"] == "needs_evidence"
    returned = action(client, missing, "return_to_source")
    assert returned.json()["state"] == "returned"
    reopened = action(client, returned, "reopen", actor="research-supervisor")
    assert reopened.status_code == 200
    assert reopened.json()["state"] == "opened"
    assert [row["action"] for row in reopened.json()["timeline"]] == [
        "receive", "take", "request_evidence", "return_to_source", "reopen",
    ]


def test_model_reuses_formal_research_and_member_creates_separate_supplement(platform):
    client, world = platform

    class SupportEvidenceSeeder(Seeder):
        def asset(self, label: str, **kwargs):
            if label.startswith("report evidence "):
                kwargs["content"] = json.dumps({
                    "kind": "shared_research_support_scope",
                    "schema_version": "1.0",
                    "instrument": {"market": "TWSE", "instrument_code": "2330"},
                    "direction": "long",
                    "supported_decision_types": ["entry", "increase"],
                    "as_of": iso(self.now - timedelta(minutes=30)),
                    "valid_from": iso(self.now - timedelta(minutes=30)),
                    "valid_until": iso(self.now + timedelta(days=25)),
                    "assumptions": [{
                        "id": "asm-2330-01",
                        "statement": "2330 產能與毛利率假設仍處有效範圍（合成支持證據）",
                        "status": "active",
                        "valid_from": iso(self.now - timedelta(minutes=30)),
                        "valid_until": iso(self.now + timedelta(days=20)),
                    }],
                    "risks": [{
                        "code": "MARKET_VOLATILITY",
                        "summary": "匯率與半導體庫存波動風險已揭露（合成支持證據）",
                        "status": "disclosed",
                    }],
                    "audience_basis": {
                        "customer_scope": "shared",
                        "reusable_for_portfolio_kinds": ["model", "member"],
                        "service_codes": [SERVICE_CODE],
                        "policy_version": "audience-2026.11",
                    },
                }, ensure_ascii=False, sort_keys=True)
            return super().asset(label, **kwargs)

    report = publish_research(SupportEvidenceSeeder(client, world))
    assert report["stage"] == "published"
    model = action(client, sample_case(client, "model"), "take", actor="research-supervisor")
    personal = action(client, sample_case(client, "member"), "take")
    opened = client.get(f"{CASES}/{model.json()['id']}", headers=identity("research-supervisor"))
    (match,) = opened.json()["formal_research"]
    assert match["report_version_id"] == report["report_version_id"]
    assert match["publication_id"] == report["publication_id"]
    assert match["signed_at"] != opened.json()["event"]["decided_at"]
    assert match["published_at"] >= match["signed_at"]
    assert action(client, opened, "link_research", actor="research-supervisor", report_version_id=str(uuid4())).status_code == 409
    assert action(client, personal, "link_research", report_version_id=report["report_version_id"]).status_code == 409

    linked = action(
        client, opened, "link_research", actor="research-supervisor", report_version_id=report["report_version_id"],
    )
    supplement = action(client, personal, "supplement")
    assert linked.status_code == supplement.status_code == 200
    assert linked.json()["linked_research"] == match
    assert supplement.json()["linked_research"] is None
    assert linked.json()["review_case_id"] != supplement.json()["review_case_id"]
    for record, role in ((linked.json(), "research_supervisor"), (supplement.json(), "analyst")):
        case_id = record["review_case_id"]
        review = client.get(f"/api/v1/review-cases/{case_id}", headers=identity())
        assert review.status_code == 200 and review.json()["candidate_id"] == record["candidate_id"]
        assert record["timeline"][-1]["actor_role"] == role
        assert record["timeline"][-1]["next_role"] == "analyst"
        reverse = client.get(CASES, params={"review_case_id": case_id}, headers=identity()).json()["items"]
        assert [item["id"] for item in reverse] == [record["id"]]
    member_id = supplement.json()["event"]["portfolio"]["owner_ref"]
    legacy = client.get(f"/api/v1/research-candidates/{supplement.json()['candidate_id']}", headers=identity())
    assert legacy.status_code == 200
    assert member_id not in legacy.text
    assert supplement.json()["event"]["evidence"][0]["asset_id"] not in legacy.text
    assert not world.service("M07", "review_cases").exists(world.tenant_id, supplement.json()["review_case_id"])


def test_failed_review_delivery_retries_original_m05_receipt(platform, monkeypatch):
    client, world = platform
    opened = action(client, sample_case(client, "model"), "take")
    consumer = world.modules["M06"].consumer
    key = "recover-supplement-command"

    def unavailable(_event):
        raise RuntimeError("synthetic review receiver unavailable")

    with monkeypatch.context() as patch:
        patch.setattr(consumer, "consume", unavailable)
        failed = action(client, opened, "supplement", key=key)
        assert failed.status_code == 503 and failed.json()["retryable"]
        snapshot = client.get(f"{CASES}/{opened.json()['id']}", headers=identity())
        assert snapshot.headers["etag"] == opened.headers["etag"]
        assert snapshot.json()["review_case_id"] is None
        assert len(world.modules["M05"].repository.snapshot().candidates) == 1
        assert world.modules["M06"].repository.snapshot().cases == {}

    recovered = action(client, opened, "supplement", key=key)
    assert recovered.status_code == 200 and recovered.json()["review_case_id"]
    replay = action(client, opened, "supplement", key=key)
    assert replay.json() == recovered.json() and replay.headers["idempotency-replayed"] == "true"
    assert len(world.modules["M05"].repository.snapshot().candidates) == 1
    assert len(world.modules["M06"].repository.snapshot().cases) == 1


def test_supervisor_assigns_member_case_to_eligible_analyst_and_opens_real_m06_conversation(platform):
    client, _world = platform
    opened = action(client, sample_case(client, "member"), "take")
    received = action(client, opened, "supplement")
    review_id = received.json()["review_case_id"]
    assert review_id
    analyst = str(PERSONAS_BY_KEY["analyst"].id)
    other = str(PERSONAS_BY_KEY["analyst-2"].id)
    assert action(client, received, "assign_research", analyst_id=analyst).status_code == 403
    manager = client.get(f"{CASES}/{received.json()['id']}", headers=identity("research-supervisor"))
    assert [row["actor_id"] for row in manager.json()["eligible_analysts"]] == [analyst]
    assert action(client, manager, "assign_research", actor="research-supervisor", analyst_id=other).status_code == 403
    assigned = action(client, manager, "assign_research", actor="research-supervisor", analyst_id=analyst)
    assert assigned.status_code == 200 and assigned.json()["assigned_analyst_id"] == analyst
    queue = client.get(f"/api/v1/review-cases/{review_id}", headers=identity())
    assert queue.status_code == 200 and queue.json()["assignee_id"] == analyst
    candidate = client.get(f"/api/v1/research-candidates/{queue.json()['candidate_id']}", headers=identity())
    assert candidate.status_code == 200
    conversation = client.post(f"/api/v1/review-cases/{review_id}/conversations", headers={
        **identity(), "If-Match": queue.headers["etag"], "Idempotency-Key": "decision-actual-m06-conversation",
    }, json={
        "candidate_id": queue.json()["candidate_id"], "artifact_ref": queue.json()["current_artifact_ref"],
        "existing_conversation_ref": None, "allowed_evidence_refs": candidate.json()["evidence_bundle_refs"], "purpose": "review",
    })
    assert conversation.status_code == 201, conversation.json()


def test_member_binding_version_change_blocks_further_handoff(platform, monkeypatch):
    client, world = platform
    opened = action(client, sample_case(client, "member"), "take")
    real_lookup = SyntheticMemberPortfolioLookup.lookup

    def changed(self, tenant_id, portfolio_ref):
        binding = real_lookup(self, tenant_id, portfolio_ref)
        return replace(binding, profile_version=2) if binding else None

    monkeypatch.setattr(SyntheticMemberPortfolioLookup, "lookup", changed)
    denied = action(client, opened, "supplement")
    assert denied.status_code == 409 and denied.json()["code"] == "DECISION_MEMBER_BINDING_CHANGED"
    assert world.modules["M06"].repository.snapshot().cases == {}


def test_sqlite_restart_preserves_case_receipts_quarantine_role_history_audit_and_outbox(tmp_path, monkeypatch):
    """P1 regression: exercise the public HTTP router across a fresh runtime.

    The test does not seed or inspect a copied business table.  It posts a
    signed event, changes its state, restarts the complete platform, then uses
    the same router to prove that original receipts and an isolated hash conflict
    survived.  The final narrow snapshot checks the transaction's audit/outbox
    evidence rather than treating a mock response as persistence proof.
    """
    database_path = tmp_path / "m05-decision-inbox.sqlite"
    monkeypatch.setenv("LONGHAO_DECISION_SQLITE_PATH", str(database_path))

    runtime_one = PlatformRuntime.bootstrap(PlatformConfig(environment="test"))
    with TestClient(create_app(runtime_one)) as client_one:
        event = event_from(client_one, "model")
        accepted = post_event(client_one, event, key="restart-intake-receipt")
        assert accepted.status_code == 202, accepted.text
        case_url = f"{CASES}/{accepted.json()['decision_case_id']}"
        opened = action(client_one, client_one.get(case_url, headers=identity()), "take", key="restart-action-receipt")
        assert opened.status_code == 200 and opened.json()["state"] == "opened"
        initial_case_id = opened.json()["id"]
        initial_timeline = opened.json()["timeline"]

    runtime_two = PlatformRuntime.bootstrap(PlatformConfig(environment="test"))
    with TestClient(create_app(runtime_two)) as client_two:
        recovered = client_two.get(f"{CASES}/{initial_case_id}", headers=identity())
        assert recovered.status_code == 200
        assert recovered.json()["state"] == "opened"
        assert recovered.json()["timeline"] == initial_timeline

        replay = action(client_two, opened, "take", key="restart-action-receipt")
        assert replay.status_code == 200
        assert replay.headers["idempotency-replayed"] == "true"
        assert replay.json() == opened.json()
        duplicated = post_event(client_two, event, key="restart-new-ingest-key")
        assert duplicated.status_code == 202
        assert duplicated.headers["idempotency-replayed"] == "true"
        assert duplicated.json() == {**accepted.json(), "status": "duplicate"}

        conflict = post_event(client_two, {**event, "event_version": 2, "rationale": "重啟後異版內容"})
        assert conflict.status_code == 409 and conflict.json()["code"] == "DECISION_HASH_CONFLICT"
        quarantined = client_two.get(f"{CASES}/{initial_case_id}", headers=identity())
        assert quarantined.json()["conflict_pending"] is True
        assert quarantined.json()["allowed_actions"] == []

    runtime_three = PlatformRuntime.bootstrap(PlatformConfig(environment="test"))
    with TestClient(create_app(runtime_three)) as client_three:
        retained = client_three.get(f"{CASES}/{initial_case_id}", headers=identity("research-supervisor"))
        assert retained.json()["conflict_pending"] is True
        resolved = action(client_three, retained, "retain_original", actor="research-supervisor", key="restart-resolve-receipt")
        assert resolved.status_code == 200 and resolved.json()["conflict_pending"] is False
        snapshot = runtime_three.decision_repository.snapshot()
        assert len(snapshot.cases) >= 3  # two deterministic demo cases plus this accepted case
        analyst = PERSONAS_BY_KEY["analyst"].principal()
        assert (str(analyst.tenant_id), str(analyst.actor_id), "restart-action-receipt") in snapshot.receipts
        assert any(row["decision_case_id"] == initial_case_id and row["action"] == "retain_original" for row in snapshot.audit_events)
        case_outbox = [row for row in snapshot.outbox.values() if row["aggregate_id"] == initial_case_id]
        assert {row["payload"]["action"] for row in case_outbox} >= {"receive", "take", "quarantine", "retain_original"}
        assert all(row["payload_sha256"] == canonical_hash(row["payload"]) for row in case_outbox)


def test_default_development_sqlite_path_survives_restart_without_environment_override(monkeypatch, tmp_path):
    """The ordinary local boot path cannot silently downgrade to volatile storage."""
    from modules.decision import synthetic

    monkeypatch.delenv("LONGHAO_DECISION_SQLITE_PATH", raising=False)
    monkeypatch.delenv("LONGHAO_ENV", raising=False)
    monkeypatch.delenv("LONGHAO_SYNTHETIC_PROVIDERS", raising=False)

    # Verify the real default before redirecting only its storage location.
    relative = ".local/longhao/m05-decision-inbox.sqlite"
    assert synthetic.decision_repository_path() == synthetic.ROOT / relative
    isolated = tmp_path / relative
    monkeypatch.setattr(synthetic, "DEFAULT_DECISION_DATABASE_PATH", isolated)
    runtime_one = PlatformRuntime.bootstrap()
    assert runtime_one.config.environment == "development"
    assert isolated.is_file()
    with TestClient(create_app(runtime_one)) as client_one:
        seed_page = client_one.get(CASES, params={"portfolio_kind": "model"}, headers=identity())
        assert seed_page.status_code == 200
        seed_case_id = seed_page.json()["items"][0]["id"]
        event = deepcopy(client_one.get(f"{CASES}/{seed_case_id}", headers=identity()).json()["event"])
        event["event_id"] = str(uuid4())
        accepted = post_event(client_one, event, key=f"default-path-restart-intake:{uuid4()}")
        assert accepted.status_code == 202, accepted.text
        case_id = accepted.json()["decision_case_id"]

    runtime_two = PlatformRuntime.bootstrap()
    with TestClient(create_app(runtime_two)) as client_two:
        recovered = client_two.get(f"{CASES}/{case_id}", headers=identity())
        assert recovered.status_code == 200, recovered.text
        replay = post_event(client_two, event, key=f"default-path-restart-replay:{uuid4()}")
        assert replay.status_code == 202, replay.text
        assert replay.headers["idempotency-replayed"] == "true"
        assert replay.json() == {**accepted.json(), "status": "duplicate"}

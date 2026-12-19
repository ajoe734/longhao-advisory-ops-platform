"""UX5-OPS-DEV-5: the privacy HTTP adapter over the real PrivacyRequests core.

An isolated FastAPI app, fake ports and a proposal-only EventCatalog. No shared app,
route, OpenAPI, RBAC or public event registry is touched.
"""
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from longhao_platform.app import SyntheticAuthenticator
from longhao_platform.contracts import EventCatalog, PlatformConfig
from longhao_platform.types import PlatformError
from modules.recovery.privacy import AGGREGATE
from modules.recovery.privacy_http import PRIVACY_PATH, create_privacy_router
from modules.recovery.privacy_ports import Receipt
from test_ux5_privacy_requests import Scenario, catalog  # noqa: F401  (fixture reuse)

PATH = f"/api/v1{PRIVACY_PATH}"


class Http:
    def __init__(self, scenario):
        self.s = scenario
        # Scope synthetic identities to this instance. Exercise the platform's header checks.
        self.auth = SyntheticAuthenticator()
        self.auth._principals = {
            f"token-{name}": getattr(scenario, name) for name in ("owner", "maker", "checker", "service")
        }
        app = FastAPI()

        @app.middleware("http")
        async def correlation(request, call_next):
            request.state.correlation_id = str(uuid4())
            return await call_next(request)

        @app.exception_handler(PlatformError)
        async def handler(request, exc):
            return JSONResponse({"title": exc.code, "status": exc.status}, status_code=exc.status)

        app.include_router(create_privacy_router(self.auth, scenario.core), prefix="/api/v1")
        self.client = TestClient(app)
        self.uid = scenario.uid

    def version(self):
        row = self.s.record()
        return row.version if row else 0

    def post(self, who, body, *, key=None, version=None, headers=None):
        send = {"Authorization": f"token-{who}", "If-Match": f'"{self.version() if version is None else version}"',
                "Idempotency-Key": key or f"http:{uuid4()}", **(headers or {})}
        send = {k: v for k, v in send.items() if v is not None}
        return self.client.post(f"{PATH}/{self.uid}/actions", json=body, headers=send)

    def get(self, who, suffix=""):
        return self.client.get(f"{PATH}/{self.uid}{suffix}", headers={"Authorization": f"token-{who}"})

    def act(self, who, action, **fields):
        response = self.post(who, {"action": action, **fields})
        assert response.status_code == 200, response.text
        return response

    def target(self):
        return self.get("checker").json()["target"]

    def operations(self):
        return self.get("owner").json()["operations"]

    def approve(self):
        self.act("owner", "receive")
        self.act("maker", "assess")
        target = self.target()
        self.act("checker", "approve", **target)
        return target

    def lookup(self, operation, status="confirmed", **overrides):
        key = UUID(operation["operation_id"])
        receipt = Receipt(self.s.tenant, self.uid, key, status, uuid4(), datetime.now(timezone.utc))
        self.s.source.receipts[key] = replace(receipt, **overrides)
        return self.act("owner", "lookup", operation_id=str(key))

    def effects(self):
        # The in-memory store has no public receipt reader. Compare all tenants
        # and keep denial audits distinct from successful business changes.
        store = self.s.store
        return (deepcopy(store._aggregates), deepcopy(store._receipts), store.outbox(),
                [a for a in store.audits() if a.outcome == "success"])

    def reject(self, who, body, status, code, **kw):
        before = self.effects()
        response = self.post(who, body, **kw)
        assert response.status_code == status, response.text
        assert response.json()["title"] == code, response.text
        assert self.effects() == before
        return response


@pytest.fixture
def http(catalog):  # noqa: F811
    return Http(Scenario(catalog))


def test_full_flow_through_http_matches_core(http):
    first = http.act("owner", "receive")
    assert first.headers["etag"] == '"1"' and first.json()["status"] == "ready"
    http.act("maker", "assess")
    target = http.target()
    http.act("checker", "approve", **target)
    http.act("owner", "process")
    work, = http.operations()
    assert http.lookup(work).json()["status"] == "reply_ready"
    http.act("owner", "reply")
    reply = http.operations()[-1]
    assert http.lookup(reply, "sent").json()["status"] == "reply_pending"
    assert http.get("service", "/case").json()["customer_result"] is None
    assert http.lookup(reply, "delivered").json()["status"] == "responded"
    projection = http.get("service", "/case").json()
    assert set(projection) == {"status", "received_at", "customer_result"}
    assert projection["customer_result"]["outcome"] == "processed"
    assert http.get("owner").json() == http.s.core.view(http.s.owner, http.uid)
    history = http.s.record().state["history"]
    assert len(history) == len(http.s.store.audits()) == len(http.s.store.outbox()) == 8


@pytest.mark.parametrize("endpoint", ["view", "case", "command", "replay"])
def test_privacy_success_is_never_stored(http, endpoint):
    original = http.post("owner", {"action": "receive"}, key="privacy:read", version=0)
    assert original.status_code == 200
    before = http.effects()
    if endpoint == "view":
        response = http.get("owner")
    elif endpoint == "case":
        response = http.get("service", "/case")
    elif endpoint == "replay":
        response = http.post("owner", {"action": "receive"}, key="privacy:read", version=0)
        assert response.json() == original.json()
    else:
        response = original
    assert response.status_code == 200
    assert response.headers.get("cache-control") == "no-store"
    assert response.headers.get("etag") == (None if endpoint == "case" else '"1"')
    assert response.headers.get("idempotency-replayed") == {"command": "false", "replay": "true"}.get(endpoint)
    assert http.effects() == before and not http.s.source.calls


def test_authentication_comes_from_the_authenticator_only(http):
    http.act("owner", "receive")
    before = http.effects()
    for headers, status in (({"Authorization": "forged"}, 401), ({}, 401),
                            ({"Authorization": "token-owner", "X-Tenant-Id": str(uuid4())}, 400)):
        response = http.client.post(f"{PATH}/{http.uid}/actions", json={"action": "refresh"},
                                    headers={"If-Match": '"1"', "Idempotency-Key": f"http:{uuid4()}", **headers})
        assert response.status_code == status
    assert http.client.get(f"{PATH}/{http.uid}").status_code == 401
    assert http.client.get(f"{PATH}/{http.uid}/case").status_code == 401
    assert http.effects() == before


@pytest.mark.parametrize("extra", [
    {"verified": True}, {"roles": ["compliance_supervisor"]}, {"tenant_id": str(uuid4())},
    {"capability": "privacy_request_scoped"}, {"status": "approved"}, {"receipt": {"status": "confirmed"}},
    {"identity_evidence": str(uuid4())}, {"policy_version": "x"}, {"actor_id": str(uuid4())},
])
def test_client_cannot_supply_verification_capability_or_outcomes(http, extra):
    http.act("owner", "receive")
    http.reject("owner", {"action": "refresh", **extra}, 422, "PRIVACY_INPUT_INVALID")


def test_role_claims_and_capability_in_headers_do_not_grant_authority(http):
    http.act("owner", "receive")
    for claim in ({"X-Roles": "compliance_reviewer"}, {"X-Capability": "privacy_request_scoped"}):
        http.reject("owner", {"action": "assess"}, 403, "PRIVACY_ACCESS_DENIED", headers=claim)
    http.reject("service", {"action": "refresh"}, 403, "PRIVACY_ACCESS_DENIED")
    http.reject("owner", {"action": "approve", "revision": 1, "digest": "0" * 64}, 403, "PRIVACY_ACCESS_DENIED")


@pytest.mark.parametrize("body", [
    {"action": "view"}, {"action": "case_view"}, {"action": "delete_all"}, {"action": "approve"},
    {"action": "approve", "revision": 1}, {"action": "approve", "revision": "1", "digest": "a"},
    {"action": "approve", "revision": 1, "digest": None},
    {"action": "lookup"}, {"action": "lookup", "operation_id": None},
    {"action": "refresh", "operation_id": str(uuid4())}, {},
])
def test_action_contract_is_closed(http, body):
    http.act("owner", "receive")
    http.reject("owner", body, 422, "PRIVACY_INPUT_INVALID")


@pytest.mark.parametrize("field", ["revision", "digest", "operation_id"])
def test_explicit_null_is_not_an_omitted_field(http, field):
    http.act("owner", "receive")
    http.reject("owner", {"action": "refresh", field: None}, 422, "PRIVACY_INPUT_INVALID")
    assert http.act("owner", "refresh").json()["version"] == 2


def test_preconditions_and_identifiers_are_required(http):
    cases = [({"If-Match": None}, 428), ({"Idempotency-Key": None}, 428), ({"If-Match": "1"}, 422),
             ({"If-Match": '"-1"'}, 422), ({"Idempotency-Key": "short"}, 422)]
    for headers, status in cases:
        response = http.post("owner", {"action": "receive"}, headers=headers, version=0)
        assert response.status_code == status
    assert http.s.record() is None and not http.s.store.outbox()
    assert http.client.get(f"{PATH}/not-a-uuid", headers={"Authorization": "token-owner"}).status_code == 422
    big = http.client.post(f"{PATH}/{http.uid}/actions", content=b" " * 2000,
                           headers={"Authorization": "token-owner", "If-Match": '"0"', "Idempotency-Key": "http:oversize",
                                    "Content-Type": "application/json"})
    assert big.status_code == 422 and big.json()["title"] == "PRIVACY_INPUT_INVALID"


def test_supplement_then_refresh_keeps_received_time(http):
    original = http.s.source.original
    http.s.change(verified_subject_id=uuid4(), channel_id=None)
    http.act("owner", "receive")
    view = http.get("owner").json()
    assert view["status"] == "needs_supplement" and view["missing"] == ["identity", "secure_channel"]
    http.reject("owner", {"action": "assess"}, 403, "PRIVACY_ACCESS_DENIED")
    http.reject("maker", {"action": "assess"}, 409, "PRIVACY_ASSESSMENT_UNAVAILABLE")
    http.reject("owner", {"action": "reply"}, 409, "PRIVACY_SUPPLEMENT_REQUIRED")
    http.s.change(verified_subject_id=original.subject_id, channel_id=original.channel_id)
    assert http.act("owner", "refresh").json()["status"] == "ready"
    assert http.get("owner").json()["received_at"] == view["received_at"]


def test_approval_by_another_person_only(http):
    http.act("owner", "receive")
    # One person holding both duties still cannot decide their own assessment.
    both = replace(http.s.maker, roles=http.s.maker.roles | http.s.checker.roles)
    http.auth._principals["token-both"] = both
    http.s.source.granted.add((http.s.tenant, both.actor_id, http.uid))
    http.act("both", "assess")
    target = http.target()
    http.reject("both", {"action": "approve", **target}, 403, "PRIVACY_INDEPENDENT_APPROVAL_REQUIRED")
    assert any(a.outcome != "success" for a in http.s.store.audits())
    http.act("checker", "approve", **target)


def test_version_drift_and_stale_if_match(http):
    old = http.approve()
    http.s.change(scope=(replace(http.s.source.item, retention="hold"),))
    http.reject("owner", {"action": "process"}, 412, "PRIVACY_SOURCE_CHANGED")
    http.act("maker", "assess")
    new = http.target()
    assert new["digest"] != old["digest"]
    http.reject("checker", {"action": "approve", **old}, 409, "PRIVACY_TARGET_MISMATCH")
    before = http.effects()
    stale = http.post("checker", {"action": "approve", **new}, version=1)
    assert stale.status_code == 412
    assert http.effects() == before
    http.act("checker", "approve", **new)


def test_lost_response_replays_original_and_never_repeats_work(http):
    http.approve()
    key = f"http:{uuid4()}"
    first = http.post("owner", {"action": "process"}, key=key)
    assert first.status_code == 200 and first.headers["idempotency-replayed"] == "false"
    operations, before = http.operations(), http.effects()
    again = http.post("owner", {"action": "process"}, key=key, version=first.json()["version"] - 1)
    assert again.status_code == 200 and again.headers["idempotency-replayed"] == "true"
    assert again.json() == first.json() and again.headers["etag"] == first.headers["etag"]
    assert http.operations() == operations and http.effects() == before
    http.reject("owner", {"action": "refresh"}, 409, "PRIVACY_ALREADY_PROCESSED")
    # A same key with a different action is a conflict, never a second process.
    http.reject("owner", {"action": "reply"}, 409, "IDEMPOTENCY_PAYLOAD_CONFLICT",
                key=key, version=first.json()["version"] - 1)


def test_unknown_outcome_queries_only_the_original_operation(http):
    http.s.change(kind="delete", scope=(replace(http.s.source.item, copy_ids=(uuid4(), uuid4())),))
    http.approve()
    http.act("owner", "process")
    work, first, second = http.operations()
    http.lookup(work)
    http.lookup(first)
    key = UUID(second["operation_id"])
    http.s.source.receipts[key] = TimeoutError()
    lookup = {"action": "lookup", "operation_id": str(key)}
    request_key = f"http:{uuid4()}"
    sent = http.post("owner", lookup, key=request_key)
    assert sent.json()["status"] == "processing"
    assert http.operations()[-1]["status"] == "unknown"
    before, calls = http.effects(), list(http.s.source.calls)
    # The client lost the response and retries from the version it originally read.
    retry = http.post("owner", lookup, key=request_key, version=sent.json()["version"] - 1)
    assert retry.headers["idempotency-replayed"] == "true" and retry.json() == sent.json()
    assert http.effects() == before and http.s.source.calls == calls
    http.reject("owner", {"action": "process"}, 409, "PRIVACY_ALREADY_PROCESSED")
    http.reject("owner", {"action": "reply"}, 409, "PRIVACY_WORK_PENDING")
    http.reject("owner", {"action": "lookup", "operation_id": str(uuid4())}, 409, "PRIVACY_LOOKUP_UNAVAILABLE")
    assert [op["operation_id"] for op in http.operations()] == [w["operation_id"] for w in (work, first, second)]
    assert http.s.source.calls == calls
    assert http.lookup(second).json()["status"] == "reply_ready"
    http.act("owner", "reply")
    reply = http.operations()[-1]
    http.s.source.receipts[UUID(reply["operation_id"])] = TimeoutError()
    assert http.act("owner", "lookup", operation_id=reply["operation_id"]).json()["status"] == "reply_pending"
    http.reject("owner", {"action": "reply"}, 409, "PRIVACY_RECEIPT_PENDING")
    assert http.lookup(reply, "delivered").json()["status"] == "responded"
    assert http.s.source.calls == [
        (http.s.tenant, http.uid, UUID(op["operation_id"])) for op in (work, first, second, second, reply, reply)
    ]
    assert len(http.operations()) == 4


@pytest.mark.parametrize("field", ["tenant_id", "request_id", "operation_id"])
def test_mismatched_receipt_cannot_confirm_the_original_operation(http, field):
    http.approve()
    http.act("owner", "process")
    work, = http.operations()
    operation_id = UUID(work["operation_id"])
    receipt = Receipt(http.s.tenant, http.uid, operation_id, "confirmed", uuid4(), datetime.now(timezone.utc))
    http.s.source.receipts[operation_id] = replace(receipt, **{field: uuid4()})
    http.reject("owner", {"action": "lookup", "operation_id": str(operation_id)}, 409, "PRIVACY_RECEIPT_MISMATCH")
    assert http.operations() == [work]
    assert http.get("service", "/case").json()["customer_result"] is None
    assert http.lookup(work).json()["status"] == "reply_ready"
    assert http.s.source.calls == [(http.s.tenant, http.uid, operation_id)] * 2


def test_returned_reply_reapproval_sends_one_new_reply_without_reprocessing(http):
    http.approve()
    http.act("owner", "process")
    work, = http.operations()
    http.lookup(work)
    http.act("owner", "reply")
    reply = http.operations()[-1]
    http.lookup(reply, "returned")
    assert http.get("owner").json()["status"] == "returned"
    assert http.get("service", "/case").json()["customer_result"] is None
    http.reject("maker", {"action": "assess"}, 409, "PRIVACY_REPLY_UNCHANGED")
    http.s.change(channel_id=uuid4(), reply_sha256="b" * 64)
    http.act("maker", "assess")
    http.act("checker", "approve", **http.target())
    http.reject("owner", {"action": "process"}, 409, "PRIVACY_ALREADY_PROCESSED")
    http.act("owner", "reply")
    kinds = [op["kind"] for op in http.operations()]
    assert kinds == ["prepare_access", "secure_reply", "secure_reply"]
    new = http.operations()[-1]
    assert http.lookup(new, "delivered").json()["status"] == "responded"
    assert len(http.operations()) == 3


def test_revoked_authority_and_cross_tenant_are_denied_and_atomic(http):
    key = f"http:{uuid4()}"
    body = {"action": "receive"}
    assert http.post("owner", body, key=key, version=0).status_code == 200
    outsider = replace(http.s.owner, tenant_id=uuid4())
    http.auth._principals["token-outsider"] = outsider
    http.reject("outsider", body, 403, "PRIVACY_ACCESS_DENIED", key=key, version=0)
    # A grant for the same actor and request UUID in another tenant cannot authorize this source.
    http.s.source.granted.add((outsider.tenant_id, outsider.actor_id, http.uid))
    http.reject("outsider", body, 404, "PRIVACY_REQUEST_NOT_FOUND", key=key, version=0)
    assert http.get("outsider").status_code == 404
    assert http.s.store.aggregate(outsider.tenant_id, AGGREGATE, http.uid) is None
    http.s.source.granted.discard((http.s.tenant, http.s.owner.actor_id, http.uid))
    http.reject("owner", body, 403, "PRIVACY_ACCESS_DENIED", key=key, version=0)
    http.reject("owner", {"action": "refresh"}, 403, "PRIVACY_ACCESS_DENIED")
    assert http.get("owner").status_code == 403
    assert http.get("owner", "/case").status_code == 403
    assert http.get("service", "/case").status_code == 200


def test_replay_requires_the_same_current_subject_and_authorized_actor(http):
    key = f"http:{uuid4()}"
    body = {"action": "receive"}
    first = http.post("owner", body, key=key, version=0)
    assert first.status_code == 200
    http.act("maker", "assess")
    before = http.effects()
    replay = http.post("owner", body, key=key, version=0)
    assert replay.headers["idempotency-replayed"] == "true" and replay.json() == first.json()
    assert replay.headers["etag"] == '"1"' and http.get("owner").headers["etag"] == '"2"'
    assert http.effects() == before
    http.auth._principals["token-peer"] = http.s.actor("cms_operator")
    http.reject("peer", body, 412, "STALE_AGGREGATE_VERSION", key=key, version=0)
    http.s.change(subject_id=uuid4())
    http.reject("owner", body, 404, "PRIVACY_REQUEST_NOT_FOUND", key=key, version=0)
    assert http.get("service", "/case").status_code == 404


def test_restricted_investigation_data_never_reaches_service_or_customer(http):
    restricted = replace(http.s.source.item, category="restricted", version_id=uuid4(), basis_id=uuid4())
    http.s.change(kind="delete", scope=(http.s.source.item, restricted))
    http.approve()
    http.act("owner", "process")
    preview, = http.operations()
    http.lookup(preview)
    http.act("owner", "reply")
    result = http.lookup(http.operations()[-1], "delivered")
    assert http.get("service").status_code == 403
    projection = http.get("service", "/case")
    assert projection.json()["customer_result"]["outcome"] == "limited"
    exposed = (projection.text + result.text).lower()
    for sensitive in ("restricted", "hold", "investigation", "aml", str(restricted.basis_id),
                      str(http.s.source.original.subject_id), str(http.s.source.original.channel_id)):
        assert sensitive not in exposed


def test_unregistered_event_contract_is_rejected_and_rolled_back(catalog):
    official = EventCatalog.load(PlatformConfig(environment="test").event_registry_path)
    http = Http(Scenario(official))
    key = f"http:{uuid4()}"
    body = {"action": "receive"}
    http.reject("owner", body, 500, "EVENT_CONTRACT_NOT_REGISTERED", key=key, version=0)
    assert http.s.record() is None and not http.s.store.outbox() and not http.s.store.audits()
    assert http.get("owner").status_code == 404
    # Only the isolated store switches to the proposal. No receipt survived the failed transaction.
    http.s.store.catalog = catalog
    retry = http.post("owner", body, key=key, version=0)
    assert retry.status_code == 200 and retry.headers["idempotency-replayed"] == "false"
    audit, = http.s.store.audits()
    event, = http.s.store.outbox()
    assert audit.correlation_id == event.correlation_id
    assert audit.resource_id == event.aggregate_id == http.uid
    assert event.aggregate_version == retry.json()["version"] == 1

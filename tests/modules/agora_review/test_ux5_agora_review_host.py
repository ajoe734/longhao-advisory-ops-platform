"""M06 through its registered plugin with a trusted host, on the disposable PostgreSQL cluster of DEV-12.

Requests go through the platform application. The case itself starts at M05's
HTTP intake: M05's real store, outbox publisher and M06's real consumer carry
it over. "Rebuilt" means a new runtime, host, repository and application in a
new OS process. Servant, diff, webhook keys and identities are local test
doubles that declare is_fake=False; no provider is connected.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
import json
import os
import sys
from types import SimpleNamespace
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from fastapi.testclient import TestClient
import psycopg
from psycopg.conninfo import make_conninfo
import pytest

from conftest import (
    ANALYST, ANALYST_2, CASE_A, CONTENT_V3, CONTENT_V4, OTHER_TENANT, REVIEWER, SERVANT_ACTOR, SUPERVISOR,
    TENANT, artifact_ref, candidate_validated_envelope, evidence_ref, webhook_request,
)
import test_ux5_postgres_recovery as dev12
from longhao_platform.app import PlatformRuntime, SyntheticAuthenticator
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_world import existing_world
from longhao_platform.types import PlatformError, Principal, utc_now
from modules.agora_review import plugin
from modules.agora_review.composition import AgoraReviewHost
from modules.agora_review.http import ROUTES
from modules.agora_review.ports import FakeArtifactDiff, FakeServant, StaticWebhookSecretStore
from modules.agora_review.repository import InMemoryRepository
from modules.agora_review.service import AgoraReviewService
from modules.pantheon_intake import plugin as m05_plugin
from modules.pantheon_intake.http import create_fastapi_router as m05_router
from modules.pantheon_intake.ports import FakeWebhookSignatureVerifier
from modules.pantheon_intake.postgres_repository import PostgresPantheonRepository
from modules.pantheon_intake.service import PantheonIntakeService
from workers.tasks.agora_review.consumer import M06EventConsumer
from workers.tasks.pantheon_intake.tasks import LocalEventBus, OutboxPublisher

pg = dev12.pg

API = "/api/v1"
CASES = f"{API}/review-cases"
WEBHOOK = f"{API}/webhooks/servant-revisions"
CANDIDATES = f"{API}/research-candidates"
M05_PROPOSALS = [
    dev12.DB / "proposals/M05/001_pantheon_intake.sql", dev12.DB / "proposals/ux-v5/decision/persistence.sql",
    dev12.DB / "proposals/ux-v5/decision/pantheon-intake-persistence.sql",
]
INTAKE_SERVICE = "20000000-0000-0000-0000-000000000006"
M05_KEY_ID, M05_SECRET = "pantheon-host-test-01", b"m05-host-test-signing-secret-32-bytes!!"
# The actor M05 derives from a verified integration key.
M05_ACTOR = str(uuid5(NAMESPACE_URL, f"longhao:pantheon-adapter:{M05_KEY_ID}"))
M06_KEY_ID, M06_SECRET = "servant-host-test-01", b"m06-host-test-signing-secret-32-bytes!!"
MISSING = "40000000-0000-0000-0000-0000000000ff"


@pytest.fixture(scope="module")
def cluster():
    """DEV-12's cluster plus M05's schema and actors. Candidates come from M05's HTTP intake only."""
    for uri, template in dev12.cluster.__wrapped__():
        with psycopg.connect(uri, dbname=template, autocommit=True) as db:
            db.execute("DELETE FROM research.candidate")
            for path in M05_PROPOSALS:
                db.execute(path.read_text(encoding="utf-8"))
            db.execute("CREATE ROLE fixture_m05 LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE longhao_m05")
            for actor in (INTAKE_SERVICE, M05_ACTOR):
                db.execute(
                    "INSERT INTO core.actor(tenant_id, id, subject_ref, actor_type, display_label) "
                    "VALUES (%s, %s, %s, 'service', 'synthetic')", (TENANT, actor, actor),
                )
        yield uri, template


# ---- the host a deployment would supply --------------------------------


class _Servant(FakeServant):
    is_fake = False


class _Diff(FakeArtifactDiff):
    is_fake = False


class _Secrets(StaticWebhookSecretStore):
    is_fake = False


def _principal(actor, *roles, tenant=TENANT, kind="human", enabled=True):
    return Principal(UUID(actor), UUID(tenant), "synthetic", frozenset(roles), kind, enabled)


PRINCIPALS = {
    "boss": _principal(SUPERVISOR, "research_supervisor"),
    "me": _principal(ANALYST, "analyst"),
    "colleague": _principal(ANALYST_2, "analyst"),
    "reviewer": _principal(REVIEWER, "analyst_reviewer"),
    "servant": _principal(SERVANT_ACTOR, "servant_adapter", kind="service"),
    "intake": _principal(INTAKE_SERVICE, "research_intake_service", kind="service"),
    "accountant": _principal(REVIEWER, "accountant"),
    "disabled": _principal(ANALYST, "analyst", "research_supervisor", enabled=False),
    "customer": _principal(ANALYST, "analyst", "research_supervisor", kind="customer"),
    "unknown-type": _principal(ANALYST, "analyst", "research_supervisor", kind="robot"),
    "foreign-boss": _principal(SUPERVISOR, "research_supervisor", tenant=OTHER_TENANT),
    "foreign-me": _principal(ANALYST, "analyst", tenant=OTHER_TENANT),
    "foreign-servant": _principal(SERVANT_ACTOR, "servant_adapter", tenant=OTHER_TENANT, kind="service"),
}


class _Identity:
    is_fake = False

    def authenticate(self, request):
        try:
            return PRINCIPALS[request.headers["authorization"]]
        except KeyError:
            raise PlatformError(401, "AUTHENTICATION_REQUIRED") from None


def _runtime(environment="production", *, authenticator=None):
    config = PlatformConfig(environment=environment, synthetic_providers=False, allow_missing_modules=False)
    return PlatformRuntime.bootstrap(config, authenticator=authenticator or _Identity(), discover_modules=False)


def _host(dsn, tenant=TENANT):
    diff = _Diff()
    diff.register(CONTENT_V3, CONTENT_V4, ("目標價由 100 調整為 120",))
    return AgoraReviewHost(dev12._repository(dsn, tenant), _Servant(), diff, _Secrets({M06_KEY_ID: M06_SECRET}), tenant)


def _app(dsn, tenant=TENANT):
    """A complete new deployment; the plugin mounts M06, never the test."""
    runtime = _runtime()
    runtime.agora_review_host = host = _host(dsn, tenant)
    plugin.register(runtime)
    return SimpleNamespace(client=TestClient(create_app(runtime)), host=host, runtime=runtime)


def _mounted(runtime):
    return [(method, route.path, route.operation_id)
            for router in runtime.routers for route in router.routes for method in route.methods]


# ---- requests ----------------------------------------------------------


def _get(app, who, path):
    return app.client.get(path, headers={"Authorization": who})


def _post(app, who, path, body, *, key, version=None, **headers):
    if version is not None:
        headers["If-Match"] = f'"{version}"'
    return app.client.post(path, json=body, headers={"Authorization": who, "Idempotency-Key": key, **headers})


def _assign(app, case, *, who="boss", version=1, key="assign:host-1", assignee=ANALYST):
    return _post(app, who, f"{CASES}/{case}/assignment", {"assignee_id": assignee, "reason_code": "workload_balance"},
                 key=key, version=version)


def _converse(app, case, candidate, *, who="me", version=2, key="converse:host-1", purpose="revision"):
    return _post(app, who, f"{CASES}/{case}/conversations", {
        "candidate_id": candidate, "artifact_ref": artifact_ref(candidate), "existing_conversation_ref": None,
        "allowed_evidence_refs": [evidence_ref()], "purpose": purpose,
    }, key=key, version=version)


def _revise(app, case, candidate, conversation, *, who="me", version=3, key="revise:host-1", instructions="請補充目標價估算依據。"):
    return _post(app, who, f"{CASES}/{case}/revision-requests", {
        "conversation_id": conversation, "base_artifact_ref": artifact_ref(candidate), "base_content_sha256": CONTENT_V3,
        "instructions": instructions, "required_evidence_refs": [evidence_ref()], "requested_output": "revised_report",
    }, key=key, version=version)


def _callback(app, body, *, who="servant", key="callback:host-1", key_id=M06_KEY_ID, secret=M06_SECRET, nonce=None):
    signed = webhook_request(body, now=utc_now(), key_id=key_id, secret=secret, nonce=nonce)
    return app.client.post(WEBHOOK, content=signed.raw_body, headers={
        "Authorization": who, "Idempotency-Key": key, "Content-Type": "application/json",
        "X-Webhook-Signature": signed.signature, "X-Webhook-Timestamp": signed.timestamp,
        "X-Webhook-Nonce": signed.nonce, "X-Integration-Key-Id": key_id,
    })


def _ok(response, status):
    assert response.status_code == status, response.text
    return response.json()


def _answer(response):
    """What a client relies on when it resends: status, body, version and whether it was a replay."""
    return (response.status_code, response.json(), response.headers.get("etag"), response.headers.get("idempotency-replayed"))


def _without_correlation(response):
    body = response.json()
    return response.status_code, {key: value for key, value in body.items() if key not in {"correlation_id", "instance"}}


def _m05_dsn(pg):
    return make_conninfo(pg.dsn, user="fixture_m05")


def _create_case(app, m05_dsn):
    """Signed Pantheon intake and validation over HTTP, then M05's outbox into M06's consumer."""
    repository = PostgresPantheonRepository(m05_dsn, TENANT, receipt_retention=timedelta(days=7))
    runtime = _runtime()
    runtime.include_router(m05_router(
        PantheonIntakeService(repository, environment="production"),
        m05_plugin._pantheon_resolver(runtime, FakeWebhookSignatureVerifier({M05_KEY_ID: M05_SECRET}), TENANT),
    ))
    m05 = SimpleNamespace(client=TestClient(create_app(runtime)))
    signed = webhook_request({
        "external_event_id": str(uuid4()), "origin": "persona_autonomous",
        "ticket_ref": {"system": "pantheon", "external_id": "ticket-1", "kind": "ticket"},
        "artifact_ref": {"system": "pantheon", "external_id": "report-1", "kind": "report", "version": "1"},
        "artifact_content_sha256": CONTENT_V3,
        "evidence_bundle_refs": [{**evidence_ref(), "checksum_sha256": "c" * 64}],
        "source_created_at": "2026-11-20T00:00:00Z", "source_available_at": "2026-11-20T00:00:00Z",
        "data_scope": "research_only", "provenance_snapshot_asset_id": dev12.ASSET, "license_scope_ref": "internal_only",
    }, now=utc_now(), key_id=M05_KEY_ID, secret=M05_SECRET, path=CANDIDATES)
    candidate = _ok(m05.client.post(CANDIDATES, content=signed.raw_body, headers={
        "Idempotency-Key": "ingest:host-1", "Content-Type": "application/json", "X-Webhook-Signature": signed.signature,
        "X-Webhook-Timestamp": signed.timestamp, "X-Webhook-Nonce": signed.nonce, "X-Integration-Key-Id": M05_KEY_ID,
    }), 202)
    validated = _ok(_post(m05, "intake", f"{CANDIDATES}/{candidate['id']}/validation", {
        "observed_content_sha256": CONTENT_V3, "evidence_access_confirmed": True, "license_scope_confirmed": True,
        "source_snapshot_asset_id": dev12.ASSET,
    }, key="validate:host-1", version=candidate["version"]), 202)
    bus = LocalEventBus()
    assert OutboxPublisher(repository, bus).run_once("host-test").processed == len(bus.envelopes) > 0
    consumer = M06EventConsumer(app.host.repository)
    results = [consumer.consume(envelope).result_code for envelope in bus.envelopes.values()
               if envelope["event_type"] == "research.candidate_validated"]
    assert results == ["case_created"]
    return candidate["id"], validated["review_case_id"]


def _callback_body(candidate, conversation, revision, **changes):
    return dev12._callback_body(conversation, revision, base_artifact_ref=artifact_ref(candidate), **changes)


def _views(app, case, revision):
    return [_answer(_get(app, "me", path)) for path in (f"{CASES}/{case}", f"{API}/revision-requests/{revision}")]


def _state(app):
    """All stored M06 state except the nonces, which every accepted callback adds to."""
    return replace(app.host.repository.snapshot(), webhook_nonces={})


# ---- processes ---------------------------------------------------------


def _complete_process(dsn, m05_dsn):
    app = _app(dsn)
    candidate, case = _create_case(app, m05_dsn)
    responses = [_assign(app, case), _converse(app, case, candidate)]
    conversation = _ok(responses[1], 201)
    responses.append(_revise(app, case, candidate, conversation["id"]))
    revision = _ok(responses[2], 202)
    body = _callback_body(candidate, conversation, revision)
    responses.append(_callback(app, body))
    return os.getpid(), SimpleNamespace(
        candidate=candidate, case=case, conversation=conversation, revision=revision, body=body,
        responses=[_answer(response) for response in responses], views=_views(app, case, revision["id"]), state=_state(app),
    )


def _rebuilt_process(dsn, done):
    app = _app(dsn)
    views, state = _views(app, done.case, done.revision["id"]), _state(app)
    listed = _ok(_get(app, "me", CASES), 200)["items"]
    replayed = [_answer(response) for response in (
        _assign(app, done.case), _converse(app, done.case, done.candidate),
        _revise(app, done.case, done.candidate, done.conversation["id"]), _callback(app, done.body),
    )]
    changed = [_without_correlation(response) for response in (
        _assign(app, done.case, assignee=ANALYST_2), _converse(app, done.case, done.candidate, purpose="review"),
        _revise(app, done.case, done.candidate, done.conversation["id"], instructions="改寫全文"),
        _callback(app, {**done.body, "status": "failed"}),
    )]
    return os.getpid(), SimpleNamespace(
        views=views, listed=listed, state=state, replayed=replayed, changed=changed, after=_state(app),
        servant_calls=app.host.servant.received_conversation_payloads,
    )


def test_case_and_revision_created_over_http_survive_a_rebuilt_host(pg):
    ((done),) = dev12._spawn((_complete_process, pg.dsn, _m05_dsn(pg)))
    assert [(status, etag, replayed) for status, _, etag, replayed in done.responses] == [
        (200, '"2"', "false"), (201, '"1"', "false"), (202, '"1"', "false"), (202, '"2"', "false"),
    ]
    before = dev12._counts(pg)
    ((rebuilt),) = dev12._spawn((_rebuilt_process, pg.dsn, done))

    # Same status, version and history, over HTTP and in the store.
    assert rebuilt.views == done.views and rebuilt.state == done.state
    (_, case, case_etag, _), (_, revision, revision_etag, _) = rebuilt.views
    assert (case["id"], case["state"], case["version"], case_etag) == (done.case, "under_review", 5, '"5"')
    assert (revision["state"], revision["version"], revision_etag) == ("completed", 2, '"2"')
    assert revision["result_artifact_ref"] == done.body["result_artifact_ref"]
    assert rebuilt.listed == [case]
    (stored,), (result,) = rebuilt.state.revisions.values(), rebuilt.state.revision_results.values()
    assert (stored.base_content_sha256, stored.instructions) == (CONTENT_V3, "請補充目標價估算依據。")
    assert (result.revision_no, result.content_sha256, result.diff_summary) == (1, CONTENT_V4, ["目標價由 100 調整為 120"])
    assert [event.event_type for event in rebuilt.state.outbox.values()] == [
        "review.revision_requested", "review.revision_received",
    ]

    # The original keys return the original answers, although the case has moved on.
    assert rebuilt.replayed == [(status, body, etag, "true") for status, body, etag, _ in done.responses]
    assert rebuilt.servant_calls == {}
    assert [(status, body["code"]) for status, body in rebuilt.changed] == [(409, "idempotency_conflict")] * 4
    assert rebuilt.after == done.state
    # Two reads, one list and three refusals are audited; each callback used one nonce.
    assert dev12._counts(pg) == (*before[:5], before[5] + 6, *before[6:8], before[8] + 2)


# ---- registration ------------------------------------------------------


def _forbid_synthetic(monkeypatch):
    def forbidden(self, *args, **kwargs):
        pytest.fail(f"a configured host must not construct {type(self).__name__}")

    for fake in (InMemoryRepository, FakeServant, FakeArtifactDiff, StaticWebhookSecretStore):
        monkeypatch.setattr(fake, "__init__", forbidden)


@pytest.mark.parametrize("environment", ["production", "test", "development"])
def test_configured_registration_uses_only_the_supplied_dependencies(pg, monkeypatch, environment):
    built = []

    class Recorded(AgoraReviewService):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            built.append((self, kwargs["environment"]))

    runtime, host = _runtime(environment), _host(pg.dsn)
    runtime.agora_review_host = host
    monkeypatch.setattr("modules.agora_review.composition.AgoraReviewService", Recorded)
    _forbid_synthetic(monkeypatch)
    plugin.register(runtime)
    ((service, used_environment),) = built
    assert service.repository is host.repository and service.servant is host.servant
    assert service.diff_port is host.diff_port and service.webhook_secrets is host.webhook_secrets
    assert used_environment == environment
    expected = sorted(ROUTES)
    assert sorted(_mounted(runtime)) == expected and existing_world(runtime) is None
    with pytest.raises(PlatformError) as caught:
        plugin.register(runtime)
    assert caught.value.code == "DUPLICATE_ROUTER" and sorted(_mounted(runtime)) == expected


def test_module_discovery_serves_nothing_until_a_host_is_supplied(pg, monkeypatch):
    runtime = _runtime()
    # The real manifest and discovery; the other thirteen plugins are absent.
    for row in json.loads(runtime.config.manifest_path.read_text(encoding="utf-8"))["modules"]:
        if row["id"] != "M06":
            monkeypatch.setitem(sys.modules, f"modules.{row['slug']}.plugin", None)
    runtime.discover_modules()
    assert runtime.readiness()[1]["broken_modules"] == ["M06"] and runtime.routers == []
    with TestClient(create_app(runtime)) as client:
        for method, path, _ in ROUTES:
            url = API + path.format(review_case_id=CASE_A, revision_id=CASE_A)
            assert client.request(method, url, headers={"Authorization": "me"}).status_code == 404

    runtime.agora_review_host = _host(pg.dsn)
    runtime.discover_modules()
    report = runtime.readiness()[1]
    assert (report["broken_modules"], report["loaded_modules"]) == ([], 1)
    with TestClient(create_app(runtime)) as client:
        assert _ok(client.get(CASES, headers={"Authorization": "me"}), 200)["items"] == []


class _AsyncServant(_Servant):
    async def submit_revision(self, idempotency_key, payload):
        raise AssertionError("the port is synchronous")


class _Undeclared:
    def secret_for(self, integration_key_id):
        return M06_SECRET


class _RepositorySubclass(dev12.PostgresAgoraReviewRepository):
    pass


@pytest.mark.parametrize("change", [
    pytest.param(lambda dsn: {"repository": None}, id="no-repository"),
    pytest.param(lambda dsn: {"repository": InMemoryRepository()}, id="memory-repository"),
    pytest.param(lambda dsn: {"repository": _RepositorySubclass(dsn, TENANT, receipt_retention=timedelta(days=7))}, id="other-type"),
    pytest.param(lambda dsn: {"repository": dev12._repository(dsn, OTHER_TENANT)}, id="other-tenant-repository"),
    pytest.param(lambda dsn: {"tenant_id": OTHER_TENANT}, id="other-tenant-host"),
    pytest.param(lambda dsn: {"tenant_id": None}, id="no-tenant"),
    pytest.param(lambda dsn: {"servant": None}, id="no-servant"),
    pytest.param(lambda dsn: {"servant": FakeServant()}, id="fake-servant"),
    pytest.param(lambda dsn: {"servant": _Servant}, id="servant-class"),
    pytest.param(lambda dsn: {"servant": _AsyncServant()}, id="async-servant"),
    pytest.param(lambda dsn: {"diff_port": None}, id="no-diff"),
    pytest.param(lambda dsn: {"diff_port": FakeArtifactDiff()}, id="fake-diff"),
    pytest.param(lambda dsn: {"webhook_secrets": None}, id="no-secrets"),
    pytest.param(lambda dsn: {"webhook_secrets": StaticWebhookSecretStore({})}, id="fake-secrets"),
    pytest.param(lambda dsn: {"webhook_secrets": _Undeclared()}, id="undeclared-secrets"),
])
def test_untrusted_or_missing_dependency_mounts_nothing(pg, change):
    host = replace(_host(pg.dsn), **change(pg.dsn))
    for environment in ("production", "test", "development"):
        runtime = _runtime(environment)
        runtime.agora_review_host = host
        with pytest.raises(RuntimeError, match="^M06 "):
            plugin.register(runtime)
        assert runtime.routers == [] and existing_world(runtime) is None


@pytest.mark.parametrize("environment", ["production", "test", "development"])
def test_missing_host_or_verified_identity_mounts_nothing(pg, monkeypatch, environment):
    host = _host(pg.dsn)
    _forbid_synthetic(monkeypatch)
    for supplied, authenticator in (
        (None, None), (object(), None), (AgoraReviewHost, None), (host, SyntheticAuthenticator()), (host, object()),
    ):
        runtime = _runtime(environment, authenticator=authenticator)
        runtime.agora_review_host = supplied
        with pytest.raises(RuntimeError, match="^M06 "):
            plugin.register(runtime)
        assert runtime.routers == [] and existing_world(runtime) is None


# ---- access ------------------------------------------------------------


@pytest.fixture
def served(pg):
    app = _app(pg.dsn)
    app.candidate, app.case = _create_case(app, _m05_dsn(pg))
    _ok(_assign(app, app.case), 200)
    app.conversation = _ok(_converse(app, app.case, app.candidate), 201)
    app.revision = _ok(_revise(app, app.case, app.candidate, app.conversation["id"]), 202)
    return app


def _attempts(app, who, *, exists):
    """Every M06 operation, against the stored resources or against ids that do not exist."""
    case = app.case if exists else MISSING
    conversation = app.conversation if exists else {**app.conversation, "id": MISSING}
    revision = app.revision if exists else {**app.revision, "id": MISSING}
    key = uuid4().hex
    return [
        _get(app, who, CASES), _get(app, who, f"{CASES}/{case}"), _get(app, who, f"{API}/revision-requests/{revision['id']}"),
        _assign(app, case, who=who, version=4, key=key), _converse(app, case, app.candidate, who=who, version=4, key=key),
        _revise(app, case, app.candidate, conversation["id"], who=who, version=4, key=key),
        _callback(app, _callback_body(app.candidate, conversation, revision), who=who, key=key),
    ]


@pytest.mark.parametrize("who, code", [
    ("foreign-boss", "PRINCIPAL_NOT_ALLOWED"), ("foreign-me", "PRINCIPAL_NOT_ALLOWED"),
    ("foreign-servant", "PRINCIPAL_NOT_ALLOWED"), ("customer", "PRINCIPAL_NOT_ALLOWED"),
    ("disabled", "PRINCIPAL_NOT_ALLOWED"), ("unknown-type", "PRINCIPAL_NOT_ALLOWED"), ("accountant", "forbidden"),
])
def test_other_tenants_and_roles_learn_nothing(pg, served, who, code):
    before, counts = served.host.repository.snapshot(), dev12._counts(pg)
    present, absent = (_attempts(served, who, exists=exists) for exists in (True, False))
    assert [(response.status_code, response.json()["code"]) for response in present] == [(403, code)] * len(ROUTES)
    # Identical answers, so nobody can probe which cases or revisions exist.
    assert [_without_correlation(response) for response in present] == [_without_correlation(response) for response in absent]
    assert served.host.repository.snapshot() == before and dev12._counts(pg) == counts


def test_staff_without_the_operation_role_or_assignment_cannot_write(served):
    before = served.host.repository.snapshot()
    body = _callback_body(served.candidate, served.conversation, served.revision)
    refused = [
        _assign(served, served.case, who="me", version=4, key="assign:refused"),
        _converse(served, served.case, served.candidate, who="reviewer", version=4, key="converse:refused"),
        _revise(served, served.case, served.candidate, served.conversation["id"], who="colleague", version=4, key="revise:refused"),
        _callback(served, body, who="me", key="callback:refused"),
    ]
    assert [(response.status_code, response.json()["code"]) for response in refused] == [
        (403, "forbidden"), (403, "forbidden"), (403, "not_assigned_reviewer"), (403, "forbidden"),
    ]
    assert served.host.repository.snapshot() == before
    assert _get(served, "nobody", CASES).status_code == 401


def test_another_tenants_host_cannot_see_the_case(pg, served):
    other = _app(pg.dsn, OTHER_TENANT)
    assert _ok(_get(other, "foreign-me", CASES), 200)["items"] == []
    for path in (f"{CASES}/%s", f"{API}/revision-requests/%s"):
        stored = served.case if path.startswith(CASES) else served.revision["id"]
        found, missing = (_get(other, "foreign-me", path % target) for target in (stored, MISSING))
        assert found.status_code == 404 and _without_correlation(found) == _without_correlation(missing)
    # The first tenant's own staff are refused by this host as well.
    assert _get(other, "me", CASES).status_code == 403


def test_callback_accepts_only_the_hosts_webhook_key(served):
    body = _callback_body(served.candidate, served.conversation, served.revision)
    before = served.host.repository.snapshot()
    refused = [
        _callback(served, body, key_id=plugin._SYNTHETIC_WEBHOOK_KEY_ID, secret=plugin._SYNTHETIC_WEBHOOK_SECRET),
        _callback(served, body, secret=plugin._SYNTHETIC_WEBHOOK_SECRET),
    ]
    assert [(response.status_code, response.json()["code"]) for response in refused] == [
        (403, "webhook_key_unknown"), (403, "webhook_signature_invalid"),
    ]
    assert served.host.repository.snapshot() == before
    assert _ok(_callback(served, body, nonce="nonce-of-the-host-01"), 202)["status"] == "accepted"
    assert _callback(served, body, nonce="nonce-of-the-host-01").json()["code"] == "webhook_nonce_replay"


# ---- synthetic mode ----------------------------------------------------


@pytest.mark.parametrize("environment", ["test", "development"])
def test_synthetic_mode_is_explicit_and_still_consumes_events(environment):
    config = PlatformConfig(environment=environment, synthetic_providers=True)
    runtime = PlatformRuntime.bootstrap(config, discover_modules=False)
    runtime.agora_review_host = object()
    with pytest.raises(RuntimeError, match="^M06 "):
        plugin.register(runtime)
    assert runtime.routers == [] and existing_world(runtime) is None

    del runtime.agora_review_host
    plugin.register(runtime)
    assert sorted(_mounted(runtime)) == sorted(ROUTES)
    world = existing_world(runtime)
    binding = world.modules["M06"]
    assert type(binding.repository) is InMemoryRepository and type(binding.consumer) is M06EventConsumer
    assert {name: type(value) for name, value in binding.services.items()} == {
        "service": AgoraReviewService, "servant": FakeServant, "diff": FakeArtifactDiff,
    }
    assert binding.consumer.consume(candidate_validated_envelope(tenant=world.tenant_id)).result_code == "case_created"
    analyst = next(persona for persona in SyntheticAuthenticator.personas() if "analyst" in persona["roles"])
    with TestClient(create_app(runtime)) as client:
        listing = _ok(client.get(CASES, headers={"Authorization": analyst["authorization"]}), 200)
    assert [item["id"] for item in listing["items"]] == [CASE_A]

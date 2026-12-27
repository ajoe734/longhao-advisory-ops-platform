"""M08 registration through ``plugin.register`` and per-item batch isolation.

PostgreSQL cases reuse the disposable PostgreSQL 16+ cluster, migrations and
synthetic upstream rows of ``test_ux5_postgres_recovery``. A missing toolchain
is a failure there, never a skip. Host adapters are test declarations that read
the same database; no real identity, signature or channel provider is used.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
import os
from types import SimpleNamespace
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
import psycopg
import pytest

from conftest import (
    ANALYST, COMPLIANCE_SUPERVISOR, EVIDENCE_WITHDRAW, INSTRUMENT_REF, RESEARCH_ORIGIN_REF, TENANT, FixedClock,
    create_series, register_bundle_for, signature_event, version_body,
)
from longhao_platform.app import PlatformRuntime, SyntheticAuthenticator
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_world import existing_world
from longhao_platform.types import PlatformError, Principal
from modules.publication import plugin
from modules.publication.domain import ConflictError
from modules.publication.ports import (
    FakeContentAssetStore, FakeEntitlementAudienceRegistry, FakeEvidenceStore, FakeReportBundleRegistry,
)
from modules.publication.postgres_repository import PublicationPersistenceUnavailable
from modules.publication.repository import InMemoryRepository
from test_ux5_postgres_recovery import (
    ANALYST_CONTEXT, OTHER, _app, _Assets, _Bundles, _content_sha, _counts, _draft, _Entitlements, _publish, _repository,
    _sign_report, _spawn, _withdraw_body, cluster, pg,  # noqa: F401 (fixtures)
)
from workers.tasks.publication.consumer import M08EventConsumer
from workers.tasks.publication.tasks import LocalEventBus, OutboxPublisher, PublicationWorker

MEMBER = str(UUID(int=701))
API = "/api/v1"


# ---- host declarations -------------------------------------------------


class _HostAssets(_Assets):
    is_fake = False


class _HostBundles(_Bundles):
    is_fake = False


class _HostEntitlements(_Entitlements):
    is_fake = False


class _HostEvidence:
    is_fake = False

    def exists(self, tenant_id, asset_id):
        return (tenant_id, asset_id) == (TENANT, EVIDENCE_WITHDRAW)


class _HostBindings:
    is_fake = False

    def customer_for(self, principal):
        return MEMBER if principal.subject == "bound-member" else None


class _HostAuthenticator:
    """The test names the verified principal in the Authorization header."""

    is_fake = False
    principals = {
        "analyst": Principal(UUID(ANALYST), UUID(TENANT), "analyst", frozenset({"analyst"})),
        "supervisor": Principal(UUID(COMPLIANCE_SUPERVISOR), UUID(TENANT), "supervisor", frozenset({"compliance_supervisor"})),
        "other-analyst": Principal(UUID(ANALYST), UUID(OTHER), "analyst", frozenset({"analyst"})),
        "other-supervisor": Principal(UUID(COMPLIANCE_SUPERVISOR), UUID(OTHER), "supervisor", frozenset({"compliance_supervisor"})),
        "disabled": Principal(UUID(ANALYST), UUID(TENANT), "analyst", frozenset({"analyst"}), enabled=False),
        "bound-member": Principal(UUID(int=702), UUID(TENANT), "bound-member", frozenset({"member"}), actor_type="customer"),
        "unbound-member": Principal(UUID(int=703), UUID(TENANT), "unbound-member", frozenset({"member"}), actor_type="customer"),
    }

    def authenticate(self, request):
        principal = self.principals.get(request.headers.get("authorization"))
        if principal is None:
            raise PlatformError(401, "AUTHENTICATION_REQUIRED")
        return principal


def _bare_runtime(*, environment="production", authenticator=None):
    config = PlatformConfig(environment=environment, synthetic_providers=False, allow_missing_modules=False)
    return PlatformRuntime.bootstrap(config, authenticator=authenticator or _HostAuthenticator(), discover_modules=False)


def _host(dsn, tenant=TENANT):
    return plugin.M08Host(
        repository=_repository(dsn, tenant), content_assets=_HostAssets(dsn), evidence=_HostEvidence(),
        report_bundles=_HostBundles(dsn, None), audiences=_HostEntitlements(dsn), bindings=_HostBindings(),
    )


def _runtime(dsn, tenant=TENANT):
    """A complete production-mode process that only knows the DSN and tenant."""
    runtime = _bare_runtime()
    runtime.m08_host = _host(dsn, tenant)
    plugin.register(runtime)
    runtime.m08_publication._clock = FixedClock()  # The synthetic reports are only valid around NOW.
    return runtime


def _headers(who, *, key=None, version=None):
    headers = {"Authorization": who}
    if key:
        headers["Idempotency-Key"] = key
    if version:
        headers["If-Match"] = f'"{version}"'
    return headers


def _withdraw(client, publication_id, who="supervisor"):
    return client.post(
        f"{API}/publications/{publication_id}/withdrawal", json=_withdraw_body(),
        headers=_headers(who, key="withdraw:composition", version=1),
    )


# ---- startup boundary --------------------------------------------------


def _assert_not_mounted(runtime):
    assert not runtime.routers and existing_world(runtime) is None and not hasattr(runtime, "m08_publication")


@pytest.mark.parametrize("environment", ["test", "development", "production"])
def test_configured_mode_without_a_host_never_mounts(environment):
    runtime = _bare_runtime(environment=environment)
    with pytest.raises(RuntimeError, match="M08.*host"):
        plugin.register(runtime)
    _assert_not_mounted(runtime)
    runtime.discover_modules()
    status, = (row for row in runtime.module_statuses if row.module_id == "M08")
    assert (status.status, status.error_code) == ("broken", "MODULE_REGISTRATION_FAILED")


@pytest.mark.parametrize("environment, synthetic, host", [
    ("production", True, None), ("staging", True, None), ("test", None, None), ("test", "true", None),
    ("test", True, object()), ("test", False, object()), ("staging", False, object()),
])
def test_mixed_or_unknown_modes_never_mount(environment, synthetic, host):
    routers = []
    runtime = SimpleNamespace(
        config=SimpleNamespace(environment=environment, synthetic_providers=synthetic), m08_host=host,
        routers=routers, include_router=routers.append,
    )
    with pytest.raises(RuntimeError, match="M08.*host"):
        plugin.register(runtime)
    _assert_not_mounted(runtime)


@pytest.mark.parametrize("environment", ["test", "development"])
def test_memory_repository_is_only_used_by_the_explicit_synthetic_mode(environment):
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment=environment), discover_modules=False)
    plugin.register(runtime)
    binding = existing_world(runtime).modules["M08"]
    assert type(binding.repository) is InMemoryRepository and binding.services["service"].repository is binding.repository
    assert len(runtime.routers) == 1 and "M08.publication" in dict(existing_world(runtime).workers)


def test_host_with_a_missing_or_fake_interface_never_mounts(pg):  # noqa: F811
    host = _host(pg.dsn)
    undeclared = SimpleNamespace(store=print, exists=print, verify=print, resolve=print, customer_for=print)
    fakes = {
        "repository": InMemoryRepository(), "content_assets": FakeContentAssetStore(), "evidence": FakeEvidenceStore(),
        "report_bundles": FakeReportBundleRegistry(), "audiences": FakeEntitlementAudienceRegistry(),
        "bindings": SimpleNamespace(is_fake=True, customer_for=print),
    }
    for name, fake in fakes.items():
        for value in (None, fake, undeclared, SimpleNamespace(is_fake=False)):
            for environment in ("production", "test"):
                runtime = _bare_runtime(environment=environment)
                runtime.m08_host = replace(host, **{name: value})
                with pytest.raises(RuntimeError, match=f"M08 host requires.*{name}"):
                    plugin.register(runtime)
                _assert_not_mounted(runtime)
    for authenticator in (SyntheticAuthenticator(), SimpleNamespace(authenticate=print)):
        runtime = _bare_runtime(authenticator=authenticator)
        runtime.m08_host = host
        with pytest.raises(RuntimeError, match="M08 host requires.*authenticator"):
            plugin.register(runtime)
        _assert_not_mounted(runtime)


# ---- restart and tenant isolation --------------------------------------


def _audit_and_outbox(db):
    """longhao_m08 cannot read the audit log back, so the fixture owner does."""
    return [db.execute(query).fetchall() for query in (
        "SELECT to_jsonb(t) FROM core.audit_event t ORDER BY id",
        "SELECT to_jsonb(t) FROM core.outbox t WHERE producer='M08' ORDER BY event_id",
    )]


def _publish_and_withdraw_process(dsn, admin_dsn):
    runtime = _runtime(dsn)
    service = runtime.m08_publication
    with psycopg.connect(admin_dsn, autocommit=True) as db, TestClient(create_app(runtime)) as client:
        created = client.post(
            f"{API}/recommendation-series", headers=_headers("analyst", key="series:composition"),
            json={"instrument_ref": INSTRUMENT_REF, "strategy_scope_ref": "momentum", "research_origin_ref": RESEARCH_ORIGIN_REF},
        )
        assert created.status_code == 201, created.text
        version_id, report_id = str(uuid4()), str(uuid4())
        body = version_body(report_id) | {"client_version_id": version_id}
        event = _sign_report(db, {version_id: _content_sha(body["rationale"])}, report_version_id=report_id)
        version = client.post(
            f"{API}/recommendation-series/{created.json()['id']}/versions", json=body,
            headers=_headers("analyst", key="version:composition", version=1),
        )
        assert version.status_code == 201, version.text
        assert M08EventConsumer(service).consume(event).status == "applied"
        assert PublicationWorker(service).run_once("worker-1").processed == 1
        publication_id, = service.repository.snapshot().publications_by_version.values()
        withdrawn = _withdraw(client, publication_id)
        assert withdrawn.status_code == 200, withdrawn.text
        return os.getpid(), (publication_id, withdrawn.json(), service.repository.snapshot(), _audit_and_outbox(db))


def _read_back_process(dsn, admin_dsn):
    runtime = _runtime(dsn)
    with psycopg.connect(admin_dsn, autocommit=True) as db, TestClient(create_app(runtime)) as client:
        state, records = runtime.m08_publication.repository.snapshot(), _audit_and_outbox(db)
        publication_id, = state.publications_by_version.values()
        shown = client.get(f"{API}/publications/{publication_id}", headers=_headers("analyst"))
        replayed = _withdraw(client, publication_id)
        assert (shown.status_code, replayed.status_code) == (200, 200), (shown.text, replayed.text)
        return os.getpid(), (
            state, records, shown.json(), replayed.json(), replayed.headers["Idempotency-Replayed"],
            runtime.m08_publication.repository.snapshot() == state,
        )


def test_rebuilt_runtime_reads_back_the_published_and_withdrawn_state(pg):  # noqa: F811
    written, restored = _spawn(
        (_publish_and_withdraw_process, pg.dsn, pg.admin_dsn), (_read_back_process, pg.dsn, pg.admin_dsn),
    )
    publication_id, withdrawn, state, records = written
    read_state, read_records, shown, replayed, replay_header, unchanged = restored
    assert read_state == state and read_records == records
    assert replayed == withdrawn and replay_header == "true" and unchanged
    assert (shown["id"], shown["state"], shown["version"]) == (publication_id, "withdrawn", 2)
    publication = state.publications[TENANT, publication_id]
    snapshot, = state.snapshots.values()
    assert (publication.state, publication.withdrawal_reason_code) == ("withdrawn", "content_error")
    assert publication.audience_snapshot_id == snapshot.id
    assert len(snapshot.candidates) == 3 and snapshot.recipient_count == len(state.recipients) == 2
    audit, outbox = records
    assert {"m08.publish_recommendation_version", "m08.withdraw_publication"} <= {row["action"] for row, in audit}
    assert sorted(row["event_type"] for row, in outbox) == ["publication.created", "publication.withdrawn"]


def test_another_tenant_cannot_read_or_withdraw_the_publication(pg):  # noqa: F811
    item = _publish(pg.db, _app(pg.dsn))
    before, state = _counts(pg), _repository(pg.dsn).snapshot()
    target = f"{API}/publications/{item.publication.id}"

    # The other tenant's verified staff reach this tenant's host.
    with TestClient(create_app(_runtime(pg.dsn))) as client:
        for response in (
            client.get(target, headers=_headers("other-analyst")),
            client.get(f"{API}/publications", headers=_headers("other-analyst")),
            _withdraw(client, item.publication.id, "other-supervisor"),
        ):
            assert (response.status_code, response.json()["code"]) == (403, "TENANT_NOT_SERVED")
    assert _counts(pg) == before

    # The other tenant's own host on the same database.
    with TestClient(create_app(_runtime(pg.dsn, OTHER))) as client:
        assert client.get(target, headers=_headers("other-analyst")).status_code == 404
        assert client.get(f"{API}/publications", headers=_headers("other-analyst")).json()["items"] == []
        # This tenant's evidence is refused before the publication is even looked up.
        assert _withdraw(client, item.publication.id, "other-supervisor").status_code == 422
    foreign = _runtime(pg.dsn, OTHER)
    foreign.m08_publication.evidence = SimpleNamespace(exists=lambda tenant, asset: True)
    with TestClient(create_app(foreign)) as client:
        assert _withdraw(client, item.publication.id, "other-supervisor").status_code == 404
    assert _repository(pg.dsn).snapshot() == state

    with TestClient(create_app(_runtime(pg.dsn))) as client:
        assert client.get(target, headers=_headers("analyst")).json()["state"] == "published"


def test_unusable_identities_are_refused_before_storage(pg):  # noqa: F811
    with TestClient(create_app(_runtime(pg.dsn))) as client:
        for who, code in (
            ("disabled", "PRINCIPAL_NOT_ALLOWED"), ("unbound-member", "CUSTOMER_BINDING_REQUIRED"),
            ("bound-member", "PRINCIPAL_NOT_ALLOWED"),
        ):
            response = client.get(f"{API}/publications", headers=_headers(who))
            assert (response.status_code, response.json()["code"]) == (403, code)
    assert _counts(pg) == (0,) * 8


# ---- one lost lease does not stop the batch ----------------------------


def _queue_jobs(pg, app, count=2):  # noqa: F811
    for number in range(count):
        series = create_series(app.service, ANALYST_CONTEXT, f"series:batch-{number}", strategy=f"batch-{number}").data
        _, (event,) = _draft(pg.db, app, series["id"], 1)
        app.consumer.consume(event)


def _after_lease(monkeypatch, worker, method, action):
    """Runs ``action`` between leasing the batch and handling its first item."""
    lease = getattr(worker, method)

    def leased(worker_id, limit):
        batch = lease(worker_id, limit)
        action(batch)
        return batch

    monkeypatch.setattr(worker, method, leased)


def test_lost_job_lease_does_not_stop_the_rest_of_the_batch(pg, monkeypatch):  # noqa: F811
    app, rival = _app(pg.dsn), _app(pg.dsn)
    _queue_jobs(pg, app)
    batch = []

    def take_over(leased):
        batch.extend(leased)
        for clock in (app.clock, rival.clock):
            clock.advance(31)
        assert rival.worker.lease("rival", 1) == leased[:1]

    _after_lease(monkeypatch, app.worker, "lease", take_over)
    result = app.worker.run_once("slow")
    assert len(batch) == 2 and (result.processed, result.retried, result.dead_lettered) == (1, 0, 0)
    assert result.lease_lost == 1
    state = _repository(pg.dsn).snapshot()
    lost, done = (state.jobs[key] for key in batch)
    assert (lost.status, lost.lease_owner, lost.lease_until) == ("leased", "rival", rival.clock() + timedelta(seconds=30))
    assert lost.attempt_count == 0 and (done.status, done.result_code) == ("complete", "published")
    assert list(state.publications_by_version) == [(TENANT, done.payload["recommendation_version_id"])]

    # The worker that holds the lease still finishes it, once.
    assert rival.service.process_publish_job(lost.id, TENANT, "rival").status == "published"
    assert len(_repository(pg.dsn).snapshot().publications) == 2
    assert _app(pg.dsn).worker.run_once("later").processed == 0


def test_job_finished_by_another_worker_is_not_handled_again(pg, monkeypatch):  # noqa: F811
    app, rival = _app(pg.dsn), _app(pg.dsn)
    _queue_jobs(pg, app)
    batch = []

    def finish_first(leased):
        batch.extend(leased)
        for clock in (app.clock, rival.clock):
            clock.advance(31)
        rival.entitlements.down = True
        assert rival.worker.run_once("rival", 1).retried == 1

    _after_lease(monkeypatch, app.worker, "lease", finish_first)
    result = app.worker.run_once("slow")
    first = _repository(pg.dsn).snapshot().jobs[batch[0]]
    # Its backoff and attempt count are the other worker's decision.
    assert (first.status, first.attempt_count) == ("retry", 1)
    assert result.processed == 1 and result.lease_lost == 1


def test_lost_outbox_lease_does_not_stop_or_repeat_the_other_events(pg, monkeypatch):  # noqa: F811
    app = _app(pg.dsn)
    _queue_jobs(pg, app, 3)
    assert app.worker.run_once("worker").processed == 3
    bus, sent, batch = LocalEventBus(), [], []
    publish = bus.publish
    outbox = OutboxPublisher(app.repository, bus, clock=app.clock)
    rival = OutboxPublisher(_repository(pg.dsn), bus, clock=app.clock)

    def take_over(leased):
        batch.extend(leased)
        app.clock.advance(31)
        assert rival._lease("rival", 1) == leased[:1]

    def record(envelope):
        sent.append(envelope["event_id"])
        if envelope["event_id"] == batch[1][1]:
            # This lease is lost while the broker call is in flight.
            assert batch[1] in rival._lease("rival", 1)
        return publish(envelope)

    monkeypatch.setattr(bus, "publish", record)
    _after_lease(monkeypatch, outbox, "_lease", take_over)
    result = outbox.run_once("slow")
    assert len(batch) == 3 and (result.processed, result.retried, result.dead_lettered) == (1, 0, 0)
    assert result.lease_lost == 2
    # An event that already belongs to another worker is not sent by this one.
    assert sent == [batch[1][1], batch[2][1]]
    rows = _repository(pg.dsn).snapshot().outbox
    assert [(rows[key].status, rows[key].lease_owner, rows[key].attempt_count) for key in batch] == [
        ("leased", "rival", 0), ("leased", "rival", 0), ("published", None, 0),
    ]

    # Only the second event had reached the broker before the takeover.
    assert [rows[key].last_error_code for key in batch] == [
        "send_journal_preclaim_takeover", "publisher_unknown", None,
    ]
    app.clock.advance(31)
    sent.clear()
    queried, lookup = [], bus.lookup
    monkeypatch.setattr(bus, "publish", lambda envelope: sent.append(envelope["event_id"]) or publish(envelope))
    monkeypatch.setattr(bus, "lookup", lambda event_id: queried.append(event_id) or lookup(event_id))
    bus.lookup_mode = "confirmed_not_sent"  # Only the missing first event may be sent.
    restarted = OutboxPublisher(_repository(pg.dsn), bus, clock=app.clock)
    assert restarted.run_once("restarted").processed == 2
    assert restarted.run_once("restarted").processed == 0
    assert sent == [batch[0][1]] and queried == [batch[0][1], batch[1][1]]
    assert set(bus.envelopes) == {event_id for _, event_id in batch}


def test_storage_failure_during_a_batch_is_not_a_lost_lease(pg, monkeypatch):  # noqa: F811
    app = _app(pg.dsn)
    _queue_jobs(pg, app)

    def revoke(_):
        pg.db.execute("REVOKE UPDATE ON publication.publish_job FROM longhao_m08")

    _after_lease(monkeypatch, app.worker, "lease", revoke)
    with pytest.raises(PublicationPersistenceUnavailable):
        app.worker.run_once("worker")
    pg.db.execute("GRANT UPDATE ON publication.publish_job TO longhao_m08")
    app.clock.advance(31)
    monkeypatch.undo()
    assert app.worker.run_once("worker").processed == 2

    outbox = OutboxPublisher(app.repository, LocalEventBus(), clock=app.clock)
    _after_lease(monkeypatch, outbox, "_lease", lambda _: pg.db.execute("REVOKE longhao_m08 FROM fixture_m08"))
    try:
        with pytest.raises(PublicationPersistenceUnavailable):
            outbox.run_once("worker")
    finally:
        pg.db.execute("GRANT longhao_m08 TO fixture_m08")


@pytest.mark.parametrize("error", [
    ConflictError("stored evidence does not allow this change", code="publication_evidence_rejected"), ConflictError("other"),
    KeyError("bug"), RuntimeError("worker_lease_lost"),
])
def test_other_errors_still_stop_the_batch(m08, monkeypatch, error):
    """In memory: only the exact lease conflict is isolated, not its type or its text."""
    service, series = m08["service"], create_series(m08["service"], ANALYST_CONTEXT, "series:errors").data
    report_id = str(uuid4())
    for version in (1, 2):
        created = service.create_recommendation_version(
            ANALYST_CONTEXT, series["id"], version_body(report_id), expected_version=version, idempotency_key=f"version:{version}",
        )
        register_bundle_for(m08, created.data["id"], report_id)
    M08EventConsumer(service).consume(signature_event(report_id, str(uuid4())))

    def fail(*_, **__):
        raise error

    with monkeypatch.context() as patched:
        patched.setattr(service, "process_publish_job", fail)
        with pytest.raises(type(error)) as caught:
            PublicationWorker(service).run_once("worker")
        assert caught.value is error
    m08["clock"].advance(31)
    assert PublicationWorker(service).run_once("worker").processed == 2

    bus = LocalEventBus()
    outbox = OutboxPublisher(m08["repository"], bus, clock=m08["clock"])
    monkeypatch.setattr(outbox, "_deliver", fail)
    with pytest.raises(type(error)) as caught:
        outbox.run_once("worker")
    assert caught.value is error

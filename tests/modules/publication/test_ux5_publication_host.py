"""UX5-DELIVERY-DEV-14: a configured M08 host, entered only through module discovery and HTTP.

The host was delivered by UX5-DELIVERY-DEV-10. Each case here starts M08 with
``runtime.discover_modules()`` and talks to ``create_app``. The PostgreSQL
cluster, synthetic upstream rows and host adapters are those of the sibling
files; a missing toolchain is a failure there, never a skip. No real identity,
signature or channel provider is used.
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
    ANALYST_REVIEWER, INSTRUMENT_REF, NOW, RESEARCH_ORIGIN_REF, TENANT, FixedClock, version_body,
)
from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_world import existing_world
from longhao_platform.types import Principal
from modules.publication.domain import wire_time
from modules.publication.ports import (
    FakeContentAssetStore, FakeEntitlementAudienceRegistry, FakeEvidenceStore, FakeReportBundleRegistry,
)
from modules.publication.repository import InMemoryRepository
from modules.publication.send_journal import SendJournal
from test_ux5_postgres_composition import API, _audit_and_outbox, _bare_runtime, _headers, _host, _HostAuthenticator
from test_ux5_postgres_recovery import (
    OTHER, _content_sha, _counts, _repository, _sign_report, _spawn, _withdraw_body, cluster, pg,  # noqa: F401 (fixtures)
)
from workers.tasks.publication.consumer import M08EventConsumer
from workers.tasks.publication.tasks import LocalEventBus, OutboxPublisher, PublicationWorker


class _Authenticator(_HostAuthenticator):
    principals = _HostAuthenticator.principals | {
        "other-reviewer": Principal(UUID(ANALYST_REVIEWER), UUID(OTHER), "reviewer", frozenset({"analyst_reviewer"})),
        # Same subject as this tenant's bound member, but verified for the other tenant.
        "other-member": Principal(UUID(int=702), UUID(OTHER), "bound-member", frozenset({"member"}), actor_type="customer"),
    }


def _m08_status(runtime):
    status, = (row for row in runtime.module_statuses if row.module_id == "M08")
    return status.status, status.error_code


def _start(dsn, tenant=TENANT, **adapters):
    """A production-mode process started the way a deployment starts it."""
    runtime = _bare_runtime(authenticator=_Authenticator())
    runtime.m08_host = replace(_host(dsn, tenant), **adapters)
    runtime.discover_modules()
    assert _m08_status(runtime) == ("loaded", None) and existing_world(runtime) is None
    runtime.m08_publication._clock = FixedClock()  # The synthetic reports are only valid around NOW.
    return runtime


def _send(client, command):
    """Returns the status, body, ETag and replay marker of one resendable command."""
    path, body, headers = command
    response = client.post(API + path, json=body, headers=headers)
    return response.status_code, response.json(), response.headers.get("ETag"), response.headers.get("Idempotency-Replayed")


def _draft_over_http(client, db):
    """Returns both commands with their responses, and the unconsumed signature event."""
    series = (
        "/recommendation-series",
        {"instrument_ref": INSTRUMENT_REF, "strategy_scope_ref": "host", "research_origin_ref": RESEARCH_ORIGIN_REF},
        _headers("analyst", key="series:host"),
    )
    created = _send(client, series)
    assert created[0] == 201, created
    version_id, report_id = str(uuid4()), str(uuid4())
    body = version_body(report_id) | {"client_version_id": version_id}
    event = _sign_report(db, {version_id: _content_sha(body["rationale"])}, report_version_id=report_id)
    version = (
        f"/recommendation-series/{created[1]['id']}/versions", body, _headers("analyst", key="version:host", version=1),
    )
    drafted = _send(client, version)
    assert drafted[0] == 201, drafted
    return [(series, created), (version, drafted)], event


def _publish_in_background(runtime, event):
    service = runtime.m08_publication
    assert M08EventConsumer(service).consume(event).status == "applied"
    assert PublicationWorker(service).run_once("host").processed == 1
    publication_id, = service.repository.snapshot().publications_by_version.values()
    return publication_id


def _withdrawal(publication_id, who="supervisor", **changes):
    return (
        f"/publications/{publication_id}/withdrawal", _withdraw_body() | changes,
        _headers(who, key="withdraw:host", version=1),
    )


# ---- startup -----------------------------------------------------------


def _assert_not_served(runtime):
    assert _m08_status(runtime) == ("broken", "MODULE_REGISTRATION_FAILED")
    status, body = runtime.readiness()
    assert status == 503 and "M08" in body["broken_modules"]
    assert not hasattr(runtime, "m08_publication")
    world = existing_world(runtime)
    assert world is None or ("M08" not in world.modules and "M08.publication" not in dict(world.workers))
    with TestClient(create_app(runtime)) as client:
        assert client.get(f"{API}/publications", headers=_headers("analyst")).status_code == 404
        assert _send(client, _withdrawal(uuid4()))[0] == 404


@pytest.mark.parametrize("environment", ["test", "development", "production"])
def test_discovery_serves_m08_only_with_a_complete_host(pg, environment):  # noqa: F811
    host = _host(pg.dsn)
    fakes = {
        "repository": InMemoryRepository(), "content_assets": FakeContentAssetStore(), "evidence": FakeEvidenceStore(),
        "report_bundles": FakeReportBundleRegistry(), "audiences": FakeEntitlementAudienceRegistry(),
        "bindings": SimpleNamespace(is_fake=True, customer_for=print),
    }
    for candidate in (None, SimpleNamespace(**vars(host)), *(replace(host, **{name: fake}) for name, fake in fakes.items())):
        runtime = _bare_runtime(environment=environment)
        runtime.m08_host = candidate
        runtime.discover_modules()
        assert existing_world(runtime) is None
        _assert_not_served(runtime)

    # A Postgres repository without a persistent SendJournal (or with a synthetic one) is refused.
    with pytest.raises(RuntimeError, match="persistent SendJournal"):
        _repository(pg.dsn, send_journal_path=None, send_journal=SendJournal(synthetic=True))
    unconfigured = _repository(pg.dsn, send_journal_path=None)
    patched = _repository(pg.dsn)
    patched.send_journal = SendJournal(synthetic=True)
    for bad_repo in (unconfigured, patched):
        runtime = _bare_runtime(environment="production")
        runtime.m08_host = replace(host, repository=bad_repo)
        runtime.discover_modules()
        _assert_not_served(runtime)

    # The same discovery with the complete host, so the refusals above are about the host.
    runtime = _bare_runtime(environment=environment)
    runtime.m08_host = host
    runtime.discover_modules()
    assert _m08_status(runtime) == ("loaded", None) and "M08" not in runtime.readiness()[1]["broken_modules"]
    assert runtime.m08_publication.repository is host.repository
    with TestClient(create_app(runtime)) as client:
        assert client.get(f"{API}/publications", headers=_headers("analyst")).json()["items"] == []


@pytest.mark.parametrize("environment", ["test", "development"])
def test_a_configured_host_is_never_replaced_by_the_synthetic_world(pg, environment):  # noqa: F811
    runtime = PlatformRuntime.bootstrap(
        PlatformConfig(environment=environment), authenticator=_Authenticator(), discover_modules=False,
    )
    runtime.m08_host = _host(pg.dsn)
    runtime.discover_modules()
    _assert_not_served(runtime)


# ---- restart and resend ------------------------------------------------


def _draft_process(dsn, admin_dsn):
    with psycopg.connect(admin_dsn, autocommit=True) as db, TestClient(create_app(_start(dsn))) as client:
        return os.getpid(), _draft_over_http(client, db)


def _background_process(dsn, event):
    return os.getpid(), _publish_in_background(_start(dsn), event)


def _withdraw_process(dsn, publication_id):
    with TestClient(create_app(_start(dsn))) as client:
        shown = client.get(f"{API}/publications/{publication_id}", headers=_headers("analyst"))
        assert (shown.status_code, shown.json()["state"]) == (200, "published"), shown.text
        command = _withdrawal(publication_id)
        return os.getpid(), (command, _send(client, command))


def _resend_process(dsn, commands, event):
    runtime = _start(dsn)
    service = runtime.m08_publication
    with TestClient(create_app(runtime)) as client:
        responses = [_send(client, command) for command in commands]
        path, body, headers = commands[-1]
        altered = _send(client, (path, body | {"reason_code": "another_reason"}, headers))
    return os.getpid(), (
        responses, altered[0], altered[1]["code"], M08EventConsumer(service).consume(event).status,
        PublicationWorker(service).run_once("restarted").processed,
    )


def _read_process(dsn, publication_id):
    with TestClient(create_app(_start(dsn))) as client:
        shown = client.get(f"{API}/publications/{publication_id}", headers=_headers("analyst"))
        listed = client.get(f"{API}/publications?state=withdrawn", headers=_headers("analyst"))
        return os.getpid(), (shown.status_code, shown.json(), listed.json()["items"])


def test_every_step_survives_a_restart_and_resending_all_of_them_adds_nothing(pg):  # noqa: F811
    """Drafting, background publishing, withdrawing, resending and reading each run in their own process."""
    (sent, event), = _spawn((_draft_process, pg.dsn, pg.admin_dsn))
    publication_id, = _spawn((_background_process, pg.dsn, event))
    published = _repository(pg.dsn).snapshot()
    withdrawal, = _spawn((_withdraw_process, pg.dsn, publication_id))
    sent.append(withdrawal)
    assert [response[0] for _, response in sent] == [201, 201, 200]
    assert {response[3] for _, response in sent} == {"false"}

    def stored():
        assets = pg.db.execute("SELECT count(*) FROM core.object_asset").fetchone()[0]
        return _repository(pg.dsn).snapshot(), assets, _audit_and_outbox(pg.db)

    state, assets, (audit, outbox) = stored()
    assert sorted(row["event_type"] for row, in outbox) == ["publication.created", "publication.withdrawn"]

    (responses, *refused, consumed, processed), = _spawn(
        (_resend_process, pg.dsn, [command for command, _ in sent], event),
    )
    assert responses == [(*response[:3], "true") for _, response in sent]
    assert refused == [409, "idempotency_conflict"] and (consumed, processed) == ("duplicate", 0)
    after, assets_after, (audit_after, outbox_after) = stored()
    assert (after, assets_after, outbox_after) == (state, assets, outbox)
    # Replays write no audit row; the altered resend writes exactly its refusal.
    added = [row for row in audit_after if row not in audit]
    assert len(audit_after) == len(audit) + 1 and all(row in audit_after for row in audit)
    assert [(row["action"], row["outcome"]) for row, in added] == [("m08.withdraw_publication", "denied")]

    (status, shown, listed), = _spawn((_read_process, pg.dsn, publication_id))
    assert (status, shown["id"], shown["state"], shown["version"]) == (200, publication_id, "withdrawn", 2)
    assert [item["id"] for item in listed] == [publication_id]
    # Withdrawing changed the publication's status only; what was published is still there.
    key = TENANT, publication_id
    before, now = published.publications[key], after.publications[key]
    assert (before.state, now.state, now.withdrawal_reason_code) == ("published", "withdrawn", "content_error")
    assert replace(now, state=before.state, version=before.version, updated_at=before.updated_at, withdrawal_reason_code=None) == before
    assert (after.versions, after.snapshots, after.recipients) == (published.versions, published.snapshots, published.recipients)
    actions = [(row["action"], row["resource_id"]) for row, in audit if row["resource_id"] == publication_id]
    assert ("m08.publish_recommendation_version", publication_id) in actions
    assert ("m08.withdraw_publication", publication_id) in actions


# ---- background work ---------------------------------------------------


def test_background_publishing_uses_the_service_behind_the_routes(pg):  # noqa: F811
    runtime = _start(pg.dsn)
    service = runtime.m08_publication
    with TestClient(create_app(runtime)) as client:
        def listed():
            return [item["state"] for item in client.get(f"{API}/publications", headers=_headers("analyst")).json()["items"]]

        _, event = _draft_over_http(client, pg.db)
        assert M08EventConsumer(service).consume(event).status == "applied"
        # Registration and requests start no worker; the host decides when one runs.
        assert listed() == []
        assert PublicationWorker(service).run_once("host").processed == 1
        assert listed() == ["published"]
        publication_id, = service.repository.snapshot().publications_by_version.values()
        # The routes follow this instance's clock, so they hold the same service object.
        service._clock.advance(60)
        assert _send(client, _withdrawal(publication_id))[0] == 200
    bus = LocalEventBus()
    outbox = OutboxPublisher(service.repository, bus, clock=service._clock)
    assert (outbox.run_once("host").processed, outbox.run_once("host").processed) == (2, 0)
    sent = {item["event_type"]: item["payload"] for item in bus.envelopes.values()}
    assert set(sent) == {"publication.created", "publication.withdrawn"}
    assert sent["publication.withdrawn"]["effective_at"] == wire_time(NOW + timedelta(seconds=60))


# ---- refused identities ------------------------------------------------


def _requests(series_id, publication_id):
    """Every M08 route that takes an id, as (operation, method, path, body)."""
    other = str(uuid4())
    return [
        ("read", "GET", f"/publications/{publication_id}", None),
        ("withdraw", "POST", f"/publications/{publication_id}/withdrawal", _withdraw_body()),
        ("correct", "POST", f"/publications/{publication_id}/correction-links",
         {"replacement_publication_id": other, "replacement_report_version_id": other, "reason_code": "content_error"}),
        ("draft", "POST", f"/recommendation-series/{series_id}/versions", version_body(other)),
    ]


def _answers(client, who, series_id, publication_id):
    """What a caller can observe, without the per-request correlation id."""
    answers = {}
    for operation, method, path, body in _requests(series_id, publication_id):
        name = who[operation] if isinstance(who, dict) else who
        # The original withdrawal's key and version: a resend must not reach another tenant's receipt.
        response = client.request(method, API + path, json=body, headers=_headers(name, key="withdraw:host", version=1))
        problem = {key: value for key, value in response.json().items() if key not in {"correlation_id", "instance"}}
        headers = {key: value for key, value in response.headers.items() if key not in {"x-correlation-id", "content-length"}}
        assert not {series_id, publication_id} & set(response.text.split('"'))
        answers[operation] = response.status_code, problem, headers
    return answers


def _published(pg):  # noqa: F811
    runtime = _start(pg.dsn)
    with TestClient(create_app(runtime)) as client:
        sent, event = _draft_over_http(client, pg.db)
        publication_id = _publish_in_background(runtime, event)
        assert _send(client, _withdrawal(publication_id))[0] == 200
    return sent[0][1][1]["id"], publication_id


def _codes(answers):
    return {operation: (status, problem["code"]) for operation, (status, problem, _) in answers.items()}


OTHER_STAFF = {"read": "other-analyst", "withdraw": "other-supervisor", "correct": "other-reviewer", "draft": "other-analyst"}


def test_another_tenant_cannot_tell_an_existing_record_from_a_missing_one(pg):  # noqa: F811
    known, state = _published(pg), _repository(pg.dsn).snapshot()
    rows, missing = _counts(pg), (str(uuid4()), str(uuid4()))

    # The other tenant's staff at this tenant's host.
    with TestClient(create_app(_start(pg.dsn))) as client:
        answers = _answers(client, OTHER_STAFF, *known)
        assert answers == _answers(client, OTHER_STAFF, *missing)
        assert set(_codes(answers).values()) == {(403, "TENANT_NOT_SERVED")}
    assert _counts(pg) == rows

    # The other tenant's own host on the same database, whose evidence store accepts the reference.
    evidence = SimpleNamespace(is_fake=False, exists=lambda tenant, asset: True)
    with TestClient(create_app(_start(pg.dsn, OTHER, evidence=evidence))) as client:
        answers = _answers(client, OTHER_STAFF, *known)
        assert answers == _answers(client, OTHER_STAFF, *missing)
        assert {status for status, _ in _codes(answers).values()} == {404}
        assert client.get(f"{API}/publications", headers=_headers("other-analyst")).json()["items"] == []
    assert _repository(pg.dsn).snapshot() == state
    foreign = _repository(pg.dsn, OTHER).snapshot()
    assert not (foreign.series or foreign.versions or foreign.publications or foreign.outbox or foreign.idempotency)


def test_a_member_without_a_binding_learns_nothing_and_reaches_no_storage(pg):  # noqa: F811
    known, rows, missing = _published(pg), _counts(pg), (str(uuid4()), str(uuid4()))
    looked_up = []

    def customer_for(principal):
        looked_up.append((str(principal.tenant_id), principal.subject))
        return None

    def unexpected(*_args, **_kwargs):
        pytest.fail("a refused member reached a host adapter")

    adapter = SimpleNamespace(is_fake=False, store=unexpected, exists=unexpected, verify=unexpected, resolve=unexpected)
    runtime = _start(
        pg.dsn, content_assets=adapter, evidence=adapter, report_bundles=adapter, audiences=adapter,
        bindings=SimpleNamespace(is_fake=False, customer_for=customer_for),
    )
    with TestClient(create_app(runtime)) as client:
        for who, code in (("unbound-member", "CUSTOMER_BINDING_REQUIRED"), ("other-member", "TENANT_NOT_SERVED")):
            answers = _answers(client, who, *known)
            assert answers == _answers(client, who, *missing)
            assert set(_codes(answers).values()) == {(403, code)}
            assert client.get(f"{API}/publications", headers=_headers(who)).json()["code"] == code
    # A member of another tenant is refused before its subject is looked up here.
    assert set(looked_up) == {(TENANT, "unbound-member")}
    # Not even an audit row: the refusal happens before the service is called.
    assert _counts(pg) == rows

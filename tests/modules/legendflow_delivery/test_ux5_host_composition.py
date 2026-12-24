"""UX5-DELIVERY-DEV-12: ``plugin.register`` with a configured M09 host.

The host itself was delivered by UX5-DELIVERY-DEV-8. These cases enter only
through ``plugin.register``, store through DEV-11's PostgreSQL adapter (the
shared PostgreSQL 16 fixture fails, never skips, without a toolchain) and
rebuild the runtime between writes. Every authority, channel and key is local
test data; nothing here reaches LegendFlow or a real provider.
"""
from __future__ import annotations

from dataclasses import replace
import json
from uuid import UUID, uuid4

import pytest

from conftest import (
    CHANNEL_PROOF_LINE_OK, ENTITLEMENT_A1, FixedClock, MEMBER_A, MEMBER_B, NOW, OPERATOR, PUBLICATION_X, RECIPIENT_A1,
    REPORT_VERSION_X, SIGNATURE_X, TENANT, WEBHOOK_KEY_ID, WEBHOOK_PATH, WEBHOOK_SECRET, sign_webhook,
)
from longhao_platform.app import PlatformRuntime, SyntheticAuthenticator
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_world import SyntheticWorld, existing_world
from longhao_platform.types import PlatformError, Principal
from modules.legendflow_delivery import plugin
from modules.legendflow_delivery.composition import M09ContextResolver, M09Host, configured_repository
from modules.legendflow_delivery.domain import ValidationError
from modules.legendflow_delivery.ports import (
    EntitlementStatus, FakeChannelProofPort, FakeChannelSendPort, FakeEntitlementPort, FakeIntegrationKeyPort,
    FakePublicationPort, FakePublicationRecipientPort, FakeReportAccessPort, IntegrationKey, PublicationSnapshot,
    RecipientSnapshot, SendOutcome, VerifiedChannelProof,
)
from modules.legendflow_delivery.repository import InMemoryRepository
from test_ux5_persistent_composition import _created, cluster, pg  # noqa: F401
from workers.tasks.legendflow_delivery.tasks import LocalEventBus

ASSET = "71000000-0000-0000-0000-000000000001"
OTHER_TENANT = "10000000-0000-0000-0000-000000000099"
HOST_KEY = b"m09-host-composition-test-key-32-bytes-minimum!"
SEND_KEY = f"{PUBLICATION_X}:{RECIPIENT_A1}:legendflow"
MODES = ("test", "development", "production")
STORED = ("delivery.message", "delivery.attempt", "delivery.receipt", "delivery.dispatch_job", "delivery.channel_binding",
          "core.outbox", "core.inbox", "core.idempotency_record")


class _Upstream:
    """Systems outside M09. They outlive a restart, so one instance spans runtimes."""

    is_fake = False

    def __init__(self) -> None:
        until = NOW.replace(year=NOW.year + 1)
        self.report_eligibility = self
        self.sent: list[str] = []
        self.published: list[str] = []
        self.snapshot = PublicationSnapshot(
            publication_id=PUBLICATION_X, report_version_id=REPORT_VERSION_X, signature_id=SIGNATURE_X,
            recommendation_series_id="a" * 8 + "-0000-0000-0000-000000000000",
            recommendation_version_id="83000000-0000-0000-0000-000000000001", action="entry",
            approved_text="合成核定文案", body_sha256="a" * 64, report_version_ids=(REPORT_VERSION_X,),
            published_at=NOW, valid_until=until,
        )
        self.right = EntitlementStatus(ENTITLEMENT_A1, MEMBER_A, "active", "d" * 8 + "-0000-0000-0000-000000000000", until)
        operator = Principal(UUID(OPERATOR), UUID(TENANT), "operator", frozenset({"delivery_operator"}))
        member = Principal(UUID(MEMBER_A), UUID(TENANT), "member", frozenset({"member"}), actor_type="customer")
        self.principals = {
            "operator": operator, "member": member, "unbound": replace(member, actor_id=UUID(MEMBER_B)),
            "outsider": replace(operator, tenant_id=UUID(OTHER_TENANT)),
            "outside-member": replace(member, tenant_id=UUID(OTHER_TENANT)),
        }

    def authenticate(self, request):
        principal = self.principals.get(request.headers.get("authorization", "").removeprefix("Bearer "))
        if principal is None:
            raise PlatformError(401, "AUTHENTICATION_REQUIRED")
        return principal

    def customer_for(self, principal):
        return {(TENANT, MEMBER_A): MEMBER_A}.get((str(principal.tenant_id), str(principal.actor_id)))

    def get(self, tenant_id, publication_id):
        assert (tenant_id, publication_id) == (TENANT, PUBLICATION_X)
        return self.snapshot

    def permits(self, tenant_id, publication_id, customer_id, entitlement_id):
        return (tenant_id, publication_id, customer_id, entitlement_id) == (TENANT, PUBLICATION_X, MEMBER_A, ENTITLEMENT_A1)

    def report_readable(self, tenant_id, publication_id, customer_id, entitlement_id, now):
        return self.permits(tenant_id, publication_id, customer_id, entitlement_id)

    def recipients(self, tenant_id, publication_id):
        assert (tenant_id, publication_id) == (TENANT, PUBLICATION_X)
        return [RecipientSnapshot(RECIPIENT_A1, MEMBER_A, ENTITLEMENT_A1, 1, "active_entitlement")]

    def current(self, tenant_id, entitlement_id):
        assert (tenant_id, entitlement_id) == (TENANT, ENTITLEMENT_A1)
        return self.right

    def content_sha256(self, tenant_id, report_version_id):
        return "a" * 64

    def verify(self, channel, proof_ref):
        assert (channel, proof_ref) == ("line", CHANNEL_PROOF_LINE_OK)
        return VerifiedChannelProof("LINE:****abcd", "f" * 64, ASSET, NOW)

    def send(self, channel, destination_fingerprint, idempotency_key, content_sha256):
        self.sent.append(idempotency_key)
        return SendOutcome("accepted", "provider-ref")

    def resolve(self, key_id, *args):
        assert key_id == WEBHOOK_KEY_ID
        return IntegrationKey(WEBHOOK_KEY_ID, TENANT, WEBHOOK_SECRET, "legendflow")

    def publish(self, envelope):
        self.published.append(envelope["event_id"])
        return "accepted"

    def _unexpected(self, *args, **kwargs):
        pytest.fail("unexpected adapter call")

    lookup = sign = _unexpected


def _host(dsn, upstream) -> M09Host:
    return M09Host(
        repository=configured_repository(dsn), publications=upstream, recipients=upstream, entitlements=upstream,
        report_access=upstream, channel_proof=upstream, channel_send=upstream, integration_keys=upstream,
        hmac_key=HOST_KEY, publisher=upstream, clock=FixedClock(),
    )


def _runtime(environment, authenticator):
    config = PlatformConfig(environment=environment, synthetic_providers=False, allow_missing_modules=False)
    return PlatformRuntime.bootstrap(config, authenticator=authenticator, discover_modules=False)


def _configured(dsn, upstream, environment="production"):
    runtime = _runtime(environment, upstream)
    runtime.m09_host = _host(dsn, upstream)
    runtime.m09_context_resolver = M09ContextResolver(runtime.authenticator, upstream)
    return runtime


def _assert_refused(runtime):
    with pytest.raises(RuntimeError):
        plugin.register(runtime)
    assert not runtime.routers and existing_world(runtime) is None


# ---- which mode is built ------------------------------------------------

@pytest.fixture
def no_doubles(monkeypatch):
    """Fail at the moment a configured runtime builds any in-memory or fake part."""
    def built(*args, **kwargs):
        pytest.fail("configured M09 built a synthetic part")

    for name in ("InMemoryRepository", "FakePublicationPort", "FakePublicationRecipientPort", "FakeEntitlementPort",
                 "FakeReportAccessPort", "FakeChannelProofPort", "FakeChannelSendPort", "FakeIntegrationKeyPort"):
        monkeypatch.setattr(plugin, name, built)


@pytest.mark.parametrize("environment", MODES)
def test_configured_mode_without_a_host_never_builds_doubles(no_doubles, environment):
    _assert_refused(_runtime(environment, _Upstream()))


@pytest.mark.parametrize("environment", MODES)
def test_configured_mode_mounts_the_hosts_postgres_service(pg, no_doubles, environment):  # noqa: F811
    from fastapi.testclient import TestClient

    upstream = _Upstream()
    runtime = _configured(pg.dsn, upstream, environment)
    plugin.register(runtime)
    assert len(runtime.routers) == 1 and existing_world(runtime) is None
    # Written by a separate host, so only a PostgreSQL-backed router can return it.
    assert _host(pg.dsn, upstream).consumer(tenant_id=TENANT).consume(_created()).status == "applied"
    row, = TestClient(create_app(runtime)).get("/api/v1/deliveries", headers=_as("operator")).json()["items"]
    assert row["id"] == str(pg.db.execute("SELECT id FROM delivery.message").fetchone()["id"])


# ---- missing parts ------------------------------------------------------

PORTS = ("publications", "recipients", "entitlements", "report_access", "channel_proof", "channel_send", "integration_keys")


@pytest.mark.parametrize("environment", MODES)
def test_every_missing_part_stops_registration(pg, environment):  # noqa: F811
    runtime = _configured(pg.dsn, _Upstream(), environment)
    host, resolver = runtime.m09_host, runtime.m09_context_resolver
    for name in ("repository", *PORTS, "hmac_key"):
        runtime.m09_host = replace(host, **{name: None})
        _assert_refused(runtime)
    runtime.m09_host = replace(host, hmac_key=HOST_KEY[:31])
    _assert_refused(runtime)
    runtime.m09_host = None
    _assert_refused(runtime)
    runtime.m09_host, runtime.m09_context_resolver = host, None
    _assert_refused(runtime)
    runtime.m09_context_resolver, runtime.authenticator = resolver, None
    _assert_refused(runtime)


@pytest.mark.parametrize("method", [
    "get", "permits", "report_readable", "report_eligibility", "recipients", "current", "content_sha256", "sign", "verify",
    "send", "lookup", "resolve", "publish",
])
def test_a_port_missing_one_operation_stops_registration(pg, method):  # noqa: F811
    upstream = _Upstream()
    runtime = _configured(pg.dsn, upstream)
    setattr(upstream, method, None)
    _assert_refused(runtime)


@pytest.mark.parametrize("dsn", ["", "  ", "host=/nonexistent dbname=m09"])
def test_missing_or_unreachable_database_never_yields_a_host(dsn):
    with pytest.raises(RuntimeError, match="PostgreSQL"):
        _host(dsn, _Upstream())


def test_discovery_reports_a_refused_host_as_broken(pg, monkeypatch):  # noqa: F811
    monkeypatch.setenv("LONGHAO_DECISION_SQLITE_PATH", ":memory:")
    runtime = _configured(pg.dsn, _Upstream())
    runtime.m09_host = replace(runtime.m09_host, hmac_key=plugin._SYNTHETIC_HMAC_KEY)
    runtime.discover_modules()
    status, = [row for row in runtime.module_statuses if row.module_id == "M09"]
    assert (status.status, status.error_code) == ("broken", "MODULE_REGISTRATION_FAILED")
    assert not any("M09" in getattr(router, "tags", ()) for router in runtime.routers)


# ---- synthetic parts in a configured host -------------------------------

@pytest.mark.parametrize("environment", MODES)
@pytest.mark.parametrize(("name", "double"), [
    ("repository", InMemoryRepository),
    ("publications", FakePublicationPort),
    ("recipients", FakePublicationRecipientPort),
    ("entitlements", FakeEntitlementPort),
    ("report_access", FakeReportAccessPort),
    ("channel_proof", FakeChannelProofPort),
    ("channel_send", FakeChannelSendPort),
    ("integration_keys", FakeIntegrationKeyPort),
    ("publisher", LocalEventBus),
])
def test_a_double_in_the_host_stops_registration(pg, environment, name, double):  # noqa: F811
    runtime = _configured(pg.dsn, _Upstream(), environment)
    runtime.m09_host = replace(runtime.m09_host, **{name: double()})
    _assert_refused(runtime)


def test_synthetic_report_authority_behind_a_trusted_port_stops_registration(pg):  # noqa: F811
    upstream = _Upstream()
    runtime = _configured(pg.dsn, upstream)
    upstream.report_eligibility = plugin.SyntheticReportEligibility(SyntheticWorld())
    _assert_refused(runtime)


@pytest.mark.parametrize("environment", MODES)
@pytest.mark.parametrize("padding", [b"", b"\0"], ids=["exact", "zero-padded"])
def test_the_synthetic_hmac_key_stops_registration(pg, environment, padding):  # noqa: F811
    # HMAC pads short keys with zero bytes, so the padded key signs identically.
    runtime = _configured(pg.dsn, _Upstream(), environment)
    runtime.m09_host = replace(runtime.m09_host, hmac_key=plugin._SYNTHETIC_HMAC_KEY + padding)
    _assert_refused(runtime)


class _Relabelled(SyntheticAuthenticator):
    is_fake = False


@pytest.mark.parametrize("environment", MODES)
@pytest.mark.parametrize("wrapped", [False, True])
def test_a_synthetic_authenticator_stops_registration(pg, environment, wrapped):  # noqa: F811
    """Neither relabelling the local markers nor wrapping them makes them an issuer."""
    upstream = _Upstream()
    runtime = _runtime(environment, _Relabelled())
    if wrapped:
        runtime.authenticator = upstream
    runtime.m09_host = _host(pg.dsn, upstream)
    runtime.m09_context_resolver = M09ContextResolver(runtime.authenticator, upstream)
    _assert_refused(runtime)


# ---- restart, replay and access through the registered routes -----------

def _as(who, **headers):
    return {"authorization": f"Bearer {who}", **headers}


def _rows(pg):  # noqa: F811
    # Rendered by PostgreSQL: idempotency receipts expire at 'infinity', which Python datetimes cannot hold.
    return {table: sorted(row["stored"] for row in pg.db.execute(
        f"SELECT to_jsonb(t)::text AS stored FROM {table} t").fetchall()) for table in STORED}


def _bind(client, who="member"):
    return client.post("/api/v1/member/channel-bindings", headers=_as(who, **{"Idempotency-Key": "bind-line-0001"}), json={
        "channel": "line", "verified_channel_proof_ref": CHANNEL_PROOF_LINE_OK, "service_delivery_enabled": True})


def _receipt(client, delivery_id, nonce):
    raw = json.dumps({
        "event_id": "a1000000-0000-0000-0000-000000000001", "provider_message_ref": "provider-ref",
        "delivery_id": delivery_id, "provider_status": "delivered", "provider_occurred_at": "2026-11-23T01:02:03Z",
        "provider_receipt_asset_id": ASSET,
    }).encode()
    timestamp = str(int(NOW.timestamp()))
    return client.post(WEBHOOK_PATH, content=raw, headers={
        "content-type": "application/json", "Idempotency-Key": "receipt-0001", "X-Integration-Key-Id": WEBHOOK_KEY_ID,
        "X-Webhook-Timestamp": timestamp, "X-Webhook-Nonce": nonce, "X-Webhook-Signature": sign_webhook(
            WEBHOOK_SECRET, timestamp=timestamp, nonce=nonce, method="POST", path=WEBHOOK_PATH, raw_body=raw),
    })


@pytest.fixture
def start(pg):  # noqa: F811
    """Each call builds a new repository, host, runtime, service and app over the same database."""
    from fastapi.testclient import TestClient

    def build(upstream):
        runtime = _configured(pg.dsn, upstream)
        plugin.register(runtime)
        return runtime.m09_host, TestClient(create_app(runtime))

    return build


def _deliver(host, client):
    """One delivery taken from its event to a delivered receipt."""
    assert host.consumer(tenant_id=TENANT).consume(_created()).status == "applied"
    assert host.dispatch_worker().run_once("first", TENANT).accepted == 1
    delivery, = client.get("/api/v1/deliveries", headers=_as("operator")).json()["items"]
    receipt = _receipt(client, delivery["id"], "nonce-first-000001")
    assert (receipt.status_code, receipt.json()["status"]) == (202, "accepted")
    return delivery["id"], receipt


def test_a_rebuilt_runtime_reads_back_and_replays_without_new_effects(pg, start):  # noqa: F811
    upstream = _Upstream()
    host, client = start(upstream)
    delivery_id, receipt = _deliver(host, client)
    binding = _bind(client)
    assert binding.status_code == 201
    assert host.outbox_publisher().run_once("first", tenant_id=TENANT).processed == len(upstream.published) > 0
    listed = client.get("/api/v1/deliveries", headers=_as("operator")).json()["items"]
    feed = client.get("/api/v1/member/feed", headers=_as("member")).json()["items"]
    assert [row["state"] for row in listed] == ["delivered"] and len(feed) == 1
    stored, published = _rows(pg), list(upstream.published)
    assert upstream.sent == [SEND_KEY]

    again, client = start(upstream)
    assert again.repository is not host.repository
    assert client.get("/api/v1/deliveries", headers=_as("operator")).json()["items"] == listed
    assert client.get("/api/v1/member/feed", headers=_as("member")).json()["items"] == feed

    for first, replay in ((receipt, _receipt(client, delivery_id, "nonce-second-00001")), (binding, _bind(client))):
        assert replay.headers["Idempotency-Replayed"] == "true"
        assert (replay.status_code, replay.json()) == (first.status_code, first.json())
    assert again.consumer(tenant_id=TENANT).consume(_created()).status == "duplicate"
    again.clock.advance(3600)
    assert again.dispatch_worker().run_once("second", TENANT).leased == 0
    assert again.outbox_publisher().run_once("second", tenant_id=TENANT).processed == 0
    assert _rows(pg) == stored
    assert upstream.sent == [SEND_KEY] and upstream.published == published


def test_other_tenants_and_unbound_members_are_refused(pg, start):  # noqa: F811
    pg.db.execute("INSERT INTO core.tenant (id, code) VALUES (%s, 'other-tenant')", (OTHER_TENANT,))
    pg.db.execute("INSERT INTO core.actor (tenant_id, id, subject_ref, actor_type, display_label) "
                  "VALUES (%s,%s,'other','human','fixture')", (OTHER_TENANT, OPERATOR))
    upstream = _Upstream()
    host, client = start(upstream)
    delivery_id, _ = _deliver(host, client)
    before = _rows(pg)

    path = f"/api/v1/deliveries/{delivery_id}/reconciliation"
    command = {"Idempotency-Key": "outsider-0001", "If-Match": '"1"'}
    assert client.get("/api/v1/deliveries", headers=_as("outsider")).json()["items"] == []
    assert client.post(path, headers=_as("outsider", **command), json={"reason_code": "probe"}).status_code == 404
    assert host.dispatch_worker().run_once("outsider", OTHER_TENANT).leased == 0
    with pytest.raises(ValidationError) as refused:
        host.consumer(tenant_id=TENANT).consume({**_created(), "tenant_id": OTHER_TENANT, "event_id": str(uuid4())})
    assert refused.value.code == "event_scope_mismatch"

    for who in ("unbound", "outside-member"):
        for response in (client.get("/api/v1/member/feed", headers=_as(who)), _bind(client, who)):
            assert (response.status_code, response.json()["code"]) == (403, "CUSTOMER_BINDING_REQUIRED")
    assert client.get("/api/v1/deliveries").status_code == 401
    assert _rows(pg) == before and upstream.sent == [SEND_KEY]

"""UC-21-C/D/E/F through the normal platform bootstrap and HTTP middleware."""
import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from longhao_platform.app import PlatformRuntime, SyntheticAuthenticator
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY, SYNTHETIC_TENANT_ID
from longhao_platform.synthetic_world import existing_world
from longhao_platform.types import PlatformError, utc_now
from modules.recovery import privacy, security_incident, vendor
from modules.recovery.composition import GovernancePorts, configure_governance
from modules.recovery.privacy_ports import Receipt as PrivacyReceipt
from modules.recovery.security_incident_ports import Evidence, Receipt as IncidentReceipt
from modules.recovery.vendor_ports import ExitReceipt
from test_ux5_privacy_requests import SyntheticSources, catalog as privacy_catalog
from test_ux5_security_incident import Synthetic as IncidentSource, catalog as incident_catalog
from test_ux5_vendor_governance import Synthetic as VendorSource, catalog as vendor_catalog


OPS = "/api/v1/operations"
INCIDENT = OPS + "/security-incidents"
PRIVACY = OPS + "/privacy-requests"
VENDOR = OPS + "/vendor-engagements"
REVIEWER = "compliance-reviewer"
CHECKER = "compliance-supervisor"
OWNER = "cms-operator"
CONTRACT = "contract-operator"


@pytest.fixture(autouse=True)
def local_state(monkeypatch):
    monkeypatch.setenv("LONGHAO_DECISION_SQLITE_PATH", ":memory:")
    monkeypatch.delenv("LONGHAO_SYNTHETIC_PEOPLE_DB", raising=False)


def auth(name):
    return {"Authorization": PERSONAS_BY_KEY[name].authorization}


def post(client, path, headers, body, *, version=0, key="original-key"):
    return client.post(path + "/actions", json=body, headers={
        **headers, "If-Match": f'"{version}"', "Idempotency-Key": key,
    })


def test_default_composition_authenticates_all_routes_and_denies_unconfigured_operations():
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"))
    assert runtime.readiness()[1]["broken_modules"] == []
    ticks = []
    existing_world(runtime).add_worker("governance-probe", lambda: ticks.append(True))
    uid = str(uuid4())
    with TestClient(create_app(runtime)) as client:
        for root, actor, body, denial, extra in (
            (INCIDENT, "compliance-reviewer", {"action": "assess", "digest": "a" * 64},
             "INCIDENT_ACCESS_DENIED", ["/investigation", f"/notices/{uuid4()}"]),
            (PRIVACY, "cms-operator", {"action": "receive"}, "PRIVACY_ACCESS_DENIED", ["/case"]),
            (VENDOR, "contract-operator", {"action": "submit", "scope_digest": "a" * 64},
             "VENDOR_ACCESS_DENIED", ["/eligible?revision=1&digest=" + "a" * 64]),
        ):
            path = f"{root}/{uid}"
            for suffix in ["", *extra]:
                assert client.get(path + suffix).status_code == 401
                response = client.get(path + suffix, headers=auth(actor))
                assert response.status_code == 403 and response.json()["code"] == denial
            assert post(client, path, {}, body).status_code == 401
            response = post(client, path, auth(actor), body)
            assert response.status_code == 403 and response.json()["code"] == denial
            assert response.headers["cache-control"] == "no-store"
            assert response.json()["correlation_id"] == response.headers["x-correlation-id"]
            assert "idempotency-replayed" not in response.headers

        assert not ticks
        assert [a.outcome for a in runtime.store.audits()] == ["denied"] * 3
        assert not runtime.store.outbox() and not runtime.store._receipts
        # A non-recovery POST still drives the real development middleware.
        assert client.post("/internal/platform/world/assets", json={}).status_code == 401
        assert ticks


@pytest.fixture
def proposal_config(tmp_path, incident_catalog, privacy_catalog, vendor_catalog):
    """Use the existing proposal schemas via bootstrap's registry input, alongside all real events."""
    config = PlatformConfig(environment="test")
    path = config.event_registry_path
    rows = json.loads(path.read_text())
    for row in rows:
        row["schema"] = str(path.parent / row["schema"])
    for module, catalog in ((security_incident, incident_catalog), (privacy, privacy_catalog),
                            (vendor, vendor_catalog)):
        definition = catalog.require(module.EVENT, producer="M14", aggregate_type=module.AGGREGATE)
        rows.append(dict(event_type=definition.event_type, schema_version=definition.schema_version,
                         producer=definition.producer, consumers=definition.consumers,
                         aggregate_type=definition.aggregate_type, classification=definition.classification,
                         schema=str(definition.schema_path)))
    registry = tmp_path / "proposal-registry.json"
    registry.write_text(json.dumps(rows))
    return replace(config, event_registry_path=registry)


class Sources:
    """Only supply local projections. All state changes still enter via HTTP."""

    def __init__(self):
        self.incident = IncidentSource()
        self.privacy = SyntheticSources()
        self.vendor = VendorSource()
        self.incident.facts = replace(self.incident.facts, tenant_id=SYNTHETIC_TENANT_ID)
        self.privacy.original = replace(self.privacy.original, tenant_id=SYNTHETIC_TENANT_ID)
        self.vendor.source = replace(self.vendor.source, tenant_id=SYNTHETIC_TENANT_ID)
        self.vendor.evaluate()
        self.grants = set()
        self.ticks = []
        self.cases = (
            (INCIDENT, self.incident.facts.incident_id, REVIEWER, security_incident,
             {"action": "assess", "digest": self.incident.facts.digest}),
            (PRIVACY, self.privacy.original.request_id, OWNER, privacy, {"action": "receive"}),
            (VENDOR, self.vendor.source.engagement_id, CONTRACT, vendor,
             {"action": "submit", "scope_digest": self.vendor.source.digest}),
        )
        for _, uid, name, _, body in self.cases:
            self.grant(name, uid, "view", body["action"])
        self.ports = GovernancePorts(
            incident_access=self, incident_evidence=self.incident, incident_receipts=self.incident,
            privacy_access=self, privacy_originals=self.privacy, privacy_receipts=self.privacy,
            vendor_access=self, vendor_scopes=self.vendor, vendor_assessments=self.vendor,
            vendor_receipts=self.vendor,
        )

    def grant(self, name, uid, *actions):
        actor = PERSONAS_BY_KEY[name].principal()
        self.grants.update((actor, uid, action) for action in actions)

    def allowed(self, actor, uid, action):
        return (actor, uid, action) in self.grants

    def bootstrap(self, config, **changes):
        issuer = SyntheticAuthenticator()
        issuer._principals = dict(issuer._principals)
        other_tenant = uuid4()
        for _, _, name, _, _ in self.cases:
            issuer._principals["other-" + name] = replace(PERSONAS_BY_KEY[name].principal(), tenant_id=other_tenant)
        runtime = PlatformRuntime.bootstrap(config, authenticator=issuer)
        assert runtime.readiness()[1]["broken_modules"] == []
        configure_governance(runtime, replace(self.ports, **changes))
        existing_world(runtime).add_worker("composition-probe", lambda: self.ticks.append(True))
        return runtime


@pytest.fixture
def sources():
    source = Sources()
    yield source
    assert not source.ticks
    assert not source.incident.external_calls and not source.vendor.external_actions


def test_official_catalog_cannot_commit_unregistered_events(sources):
    runtime = sources.bootstrap(PlatformConfig(environment="test"))
    with TestClient(create_app(runtime)) as client:
        for root, uid, name, module, body in sources.cases:
            response = post(client, f"{root}/{uid}", auth(name), body)
            assert response.status_code == 500 and response.json()["code"] == "EVENT_CONTRACT_NOT_REGISTERED"
            assert runtime.store.aggregate(SYNTHETIC_TENANT_ID, module.AGGREGATE, uid) is None
    assert not runtime.store.audits() and not runtime.store.outbox() and not runtime.store._receipts


def test_rebuild_preserves_receipts_but_not_revoked_authority(sources, proposal_config):
    runtime = sources.bootstrap(proposal_config)
    store = runtime.store
    with TestClient(create_app(runtime)) as first:
        originals = {}
        for root, uid, name, module, body in sources.cases:
            path = f"{root}/{uid}"
            response = post(first, path, auth(name), body)
            assert response.status_code == 200, response.text
            assert response.headers["idempotency-replayed"] == "false"
            originals[path] = response.json()
            audit, event = store.audits()[-1], store.outbox()[-1]
            assert audit.outcome == "success" and audit.action == module.COMMAND
            assert audit.actor_id == PERSONAS_BY_KEY[name].id
            assert audit.resource_id == event.aggregate_id == uid
            assert audit.correlation_id == event.correlation_id == UUID(response.headers["x-correlation-id"])
            assert event.event_type == module.EVENT and event.aggregate_version == 1
    with pytest.raises(PlatformError, match="GOVERNANCE_ALREADY_CONFIGURED"):
        configure_governance(runtime, GovernancePorts())

    with TestClient(create_app(runtime)) as second:
        for root, uid, name, module, body in sources.cases:
            path = f"{root}/{uid}"
            assert second.get(path, headers=auth(name)).json()["version"] == 1
            replay = post(second, path, auth(name), body)
            assert replay.status_code == 200 and replay.json() == originals[path]
            assert replay.headers["idempotency-replayed"] == "true" and replay.headers["etag"] == '"1"'
            assert post(second, path, auth(name), body, version=1).status_code == 409
            other = {"Authorization": "other-" + name}
            assert second.get(path, headers=other).status_code == 403
            assert post(second, path, other, body).status_code == 403
            sources.grants.remove((PERSONAS_BY_KEY[name].principal(), uid, body["action"]))
            denied = post(second, path, auth(name), body)
            assert denied.status_code == 403 and "idempotency-replayed" not in denied.headers
            assert "version" not in denied.json()
            assert store.aggregate(SYNTHETIC_TENANT_ID, module.AGGREGATE, uid).version == 1
    assert len(store.outbox()) == len(store._receipts) == 3
    assert [a.outcome for a in store.audits()] == ["success"] * 3 + ["denied"] * 6


def test_two_apps_race_for_version_zero(sources, proposal_config):
    runtime = sources.bootstrap(proposal_config)
    with TestClient(create_app(runtime)) as first, TestClient(create_app(runtime)) as second, \
            ThreadPoolExecutor(max_workers=2) as pool:
        for root, uid, name, module, body in sources.cases:
            start = Barrier(2, timeout=10)

            def submit(client, key):
                start.wait()
                return post(client, f"{root}/{uid}", auth(name), body, key=key)

            futures = [pool.submit(submit, first, "writer-1"), pool.submit(submit, second, "writer-2")]
            winner, stale = sorted((f.result() for f in futures), key=lambda r: r.status_code)
            assert winner.status_code == 200 and winner.json()["version"] == 1
            assert stale.status_code == 412 and stale.json()["code"] == "STALE_AGGREGATE_VERSION"
            assert runtime.store.aggregate(SYNTHETIC_TENANT_ID, module.AGGREGATE, uid).version == 1
    assert len(runtime.store.audits()) == len(runtime.store.outbox()) == len(runtime.store._receipts) == 3


@pytest.mark.parametrize("missing", [
    dict(incident_receipts=None, privacy_receipts=None, vendor_receipts=None),
    dict(incident_evidence=None, privacy_originals=None, vendor_assessments=None),
    dict(incident_receipts=object(), privacy_receipts=object(), vendor_scopes=object()),
])
def test_incomplete_adapters_close_even_the_first_command(sources, proposal_config, missing):
    runtime = sources.bootstrap(proposal_config, **missing)
    with TestClient(create_app(runtime)) as client:
        for root, uid, name, _, body in sources.cases:
            response = post(client, f"{root}/{uid}", auth(name), body)
            assert response.status_code == 403, response.text
    assert [a.outcome for a in runtime.store.audits()] == ["denied"] * 3
    assert not runtime.store._receipts and not runtime.store.outbox()


def test_authority_outage_does_not_leak_provider_details(sources, proposal_config, monkeypatch):
    def unavailable(*args):
        raise TimeoutError("internal access projection")

    monkeypatch.setattr(sources, "allowed", unavailable)
    runtime = sources.bootstrap(proposal_config)
    with TestClient(create_app(runtime), raise_server_exceptions=False) as client:
        for root, uid, name, _, body in sources.cases:
            response = post(client, f"{root}/{uid}", auth(name), body)
            assert response.status_code == 403 and "internal access projection" not in response.text
    assert [a.outcome for a in runtime.store.audits()] == ["denied"] * 3
    assert not runtime.store._receipts and not runtime.store.outbox()


def test_client_claims_never_replace_server_evidence_and_lost_original_blocks_replay(sources, proposal_config):
    runtime = sources.bootstrap(proposal_config)
    with TestClient(create_app(runtime)) as client:
        path = f"{INCIDENT}/{sources.incident.facts.incident_id}"
        assert client.get(path + "?unused=1", headers=auth(REVIEWER)).status_code == 422
        assert post(client, path, {**auth(REVIEWER), "Content-Type": "text/plain"},
                    sources.cases[0][-1]).status_code == 422
        for root, uid, name, _, body in sources.cases:
            path = f"{root}/{uid}"
            assert post(client, path, {**auth(name), "X-Tenant-Id": str(uuid4())}, body).status_code == 400
            for field in ("tenant_id", "allowed_actions", "approved", "receipt", "verified"):
                assert post(client, path, auth(name), {**body, field: True}).status_code == 422
        assert not runtime.store.audits() and not runtime.store.outbox() and not runtime.store._receipts
        for root, uid, name, _, body in sources.cases:
            assert post(client, f"{root}/{uid}", auth(name), body).status_code == 200
        sources.incident.facts = sources.privacy.original = sources.vendor.source = None
        for root, uid, name, _, body in sources.cases:
            path = f"{root}/{uid}"
            assert client.get(path, headers=auth(name)).status_code == 404
            assert post(client, path, auth(name), body).status_code == 404
            assert post(client, path, auth(name), body, key="new-key-2", version=1).status_code == 404
    assert len(runtime.store.audits()) == len(runtime.store.outbox()) == len(runtime.store._receipts) == 3

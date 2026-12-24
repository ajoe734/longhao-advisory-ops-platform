"""G20-04 via the shared middleware and the steward's recovery router inclusion."""
from dataclasses import replace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from longhao_platform.types import PlatformError
from modules.recovery.composition import configure_trusted_governance
from modules.recovery.sources import CaseGrant, TrustedGovernanceSources
from modules.recovery.http import create_router
import test_ux5_governance_composition as flows
from test_ux5_governance_composition import (
    OPS, PRIVACY, OWNER, CHECKER, CONTRACT, VENDOR, auth, post, commit,
    incident_catalog, privacy_catalog, vendor_catalog, proposal_config, local_state,
)


class Issuer:
    def authenticate(self, request):
        for persona in PERSONAS_BY_KEY.values():
            if request.headers.get("authorization") == persona.authorization:
                return persona.principal()
        raise PlatformError(401, "AUTHENTICATION_REQUIRED")


def bootstrap(config):
    return PlatformRuntime.bootstrap(replace(config, synthetic_providers=False), authenticator=Issuer())


def mounted(runtime):
    runtime.include_router(create_router(runtime, None))
    return TestClient(create_app(runtime))


def test_worldless_mount_denies_without_sources_and_omits_synthetic_workbench():
    runtime = bootstrap(PlatformConfig(environment="test"))
    with mounted(runtime) as client:
        path = f"{PRIVACY}/{uuid4()}"
        assert post(client, path, auth(OWNER), {"action": "receive"}).status_code == 403
        assert client.get(OPS + "/recovery").status_code == 404


class NativeSources(flows.Sources):
    """Synthetic owner records behind the native interface. Retain the first journal on restart."""
    journal = None

    def resolve(self, tenant_id, actor_id, aggregate, uid, action):
        for actor, case, permission in self.grants:
            if (actor.tenant_id, actor.actor_id, case, permission) == (tenant_id, actor_id, uid, action):
                row = self.journal.aggregate(tenant_id, aggregate, uid)
                return CaseGrant(actor, aggregate, uid, action, row.version if row else 0)

    def adapters(self):
        return TrustedGovernanceSources(
            authority=self, incident_evidence=self.incident, incident_receipts=self.incident,
            privacy_originals=self.privacy, privacy_receipts=self.privacy, vendor_scopes=self.vendor,
            vendor_assessments=self.vendor, vendor_receipts=self.vendor,
        )

    def bootstrap(self, config, **changes):
        runtime = bootstrap(config)
        if self.journal is None:
            self.journal = runtime.store
        configure_trusted_governance(runtime, replace(self.adapters(), **changes))
        runtime.include_router(create_router(runtime, None))
        return runtime


@pytest.fixture
def native():
    sources = NativeSources()
    yield sources
    assert not sources.incident.external_calls and not sources.vendor.external_actions


def test_official_rollback(native):
    flows.test_official_catalog_cannot_commit_unregistered_events(native)


@pytest.mark.parametrize("flow", [
    flows.test_incident_needs_actual_proofs_and_replays_historical_lookup_after_rebuild,
    flows.test_privacy_lookup_requires_bound_original_and_limits_service_case,
    flows.test_vendor_eligibility_and_exit_read_original_obligations_only,
    flows.test_client_claims_never_replace_server_evidence_and_lost_original_blocks_replay,
])
def test_native_http_regressions(native, proposal_config, flow):
    flow(native, proposal_config)


def test_lost_store_cannot_recreate_original(native, proposal_config):
    runtime = native.bootstrap(proposal_config)
    originals = {}
    with TestClient(create_app(runtime)) as first:
        for root, uid, name, module, body in native.cases:
            path = f"{root}/{uid}"
            response = post(first, path, auth(name), body)
            assert response.status_code == 200, response.text
            originals[path] = response.json()
            event = runtime.store.outbox()[-1]
            audit = runtime.store.audits()[-1]
            assert audit.action == module.COMMAND and audit.outcome == "success"
            assert audit.actor_id == PERSONAS_BY_KEY[name].id
            assert audit.resource_id == event.aggregate_id == uid
            assert event.event_type == module.EVENT and event.aggregate_version == 1
    with TestClient(create_app(runtime)) as again:
        for root, uid, name, _, body in native.cases:
            path = f"{root}/{uid}"
            replay = post(again, path, auth(name), body)
            assert replay.headers["idempotency-replayed"] == "true" and replay.json() == originals[path]
            assert post(again, path, auth(name), body, version=1).status_code == 409
            assert post(again, path, auth(CHECKER), body).status_code == 403
            native.grants.remove((PERSONAS_BY_KEY[name].principal(), uid, body["action"]))
            assert post(again, path, auth(name), body).status_code == 403
            native.grant(name, uid, body["action"])
    assert len(runtime.store._receipts) == len(runtime.store.outbox()) == 3

    restarted = native.bootstrap(proposal_config)
    with TestClient(create_app(restarted)) as empty:
        for root, uid, name, _, body in native.cases:
            path = f"{root}/{uid}"
            assert empty.get(path, headers=auth(name)).status_code == 403
            denied = post(empty, path, auth(name), body)
            assert denied.status_code == 403 and "version" not in denied.json()
            assert "idempotency-replayed" not in denied.headers
    assert not restarted.store._receipts and not restarted.store.outbox()
    assert [a.outcome for a in restarted.store.audits()] == ["denied"] * 3


def test_return_for_missing_terms_preserves_first_proposal(native, proposal_config):
    native.vendor.evaluate(exit=None)
    runtime = native.bootstrap(proposal_config)
    uid = native.vendor.source.engagement_id
    path = f"{VENDOR}/{uid}"
    native.grant(CHECKER, uid, "approve")
    with TestClient(create_app(runtime)) as client:
        commit(client, path, CONTRACT, 0, "submit", scope_digest=native.vendor.source.digest)
        first = client.get(path, headers=auth(CONTRACT)).json()
        denied = post(client, path, auth(CHECKER), {"action": "approve", **first["target"]}, version=1)
        assert denied.status_code == 409 and denied.json()["code"] == "VENDOR_TERMS_INSUFFICIENT"
        native.vendor.evaluate()
        commit(client, path, CONTRACT, 1, "submit", scope_digest=native.vendor.source.digest)
        second = client.get(path, headers=auth(CONTRACT)).json()
        assert second["target"]["revision"] == 2
        commit(client, path, CHECKER, 2, "approve", **second["target"])
        row = runtime.store.aggregate(native.vendor.source.tenant_id, "vendor_engagement", uid)
        assert row.state["revisions"][0]["assessment"] == first["assessment"]
        assert len(runtime.store._receipts) == len(runtime.store.outbox()) == 3


def test_native_config_requires_separate_issuer_and_cannot_rebind(native, proposal_config):
    for config in (proposal_config, replace(proposal_config, synthetic_providers=False)):
        runtime = PlatformRuntime.bootstrap(config, discover_modules=False)
        with pytest.raises(PlatformError, match="GOVERNANCE_RUNTIME_INVALID"):
            configure_trusted_governance(runtime, native.adapters())
    production = PlatformRuntime.bootstrap(
        PlatformConfig(environment="production", synthetic_providers=False, allow_missing_modules=False),
        authenticator=Issuer(), discover_modules=False,
    )
    with pytest.raises(PlatformError, match="GOVERNANCE_RUNTIME_INVALID"):
        configure_trusted_governance(production, native.adapters())
    runtime = bootstrap(proposal_config)
    with pytest.raises(PlatformError, match="GOVERNANCE_PORTS_INVALID"):
        configure_trusted_governance(runtime, native.ports)
    configure_trusted_governance(runtime, native.adapters())
    with pytest.raises(PlatformError, match="GOVERNANCE_ALREADY_CONFIGURED"):
        configure_trusted_governance(runtime, native.adapters())


def test_no_implicit_rights_when_missing_or_wrong_grant(native, proposal_config, monkeypatch):
    runtime = native.bootstrap(proposal_config)
    root, uid, name, module, body = native.cases[1]
    path = f"{root}/{uid}"
    actor = PERSONAS_BY_KEY[name].principal()
    grant = CaseGrant(actor, module.AGGREGATE, uid, body["action"], 0)

    def unavailable(*args):
        raise PlatformError(500, "private-diagnostic", "sensitive")

    with TestClient(create_app(runtime)) as client:
        for wrong in (True, None, replace(grant, principal=replace(actor, tenant_id=uuid4())),
                      replace(grant, principal=replace(actor, subject="other")),
                      replace(grant, principal=replace(actor, roles=frozenset({"other"}))),
                      replace(grant, case_id=uuid4()), replace(grant, action="view"),
                      replace(grant, aggregate="vendor_engagement"), replace(grant, committed_version=False)):
            monkeypatch.setattr(native, "resolve", lambda *args: wrong)
            assert post(client, path, auth(name), body).status_code == 403
        for provider, method, status in ((native, "resolve", 403), (native.privacy, "read", 503),
                                         (runtime.authenticator, "authenticate", 401)):
            with monkeypatch.context() as patch:
                patch.setattr(native, "resolve", lambda *args: grant)
                patch.setattr(provider, method, unavailable)
                denied = post(client, path, auth(name), body)
                assert denied.status_code == status
                assert "sensitive" not in denied.text and "private-diagnostic" not in denied.text
                assert "idempotency-replayed" not in denied.headers
    assert not runtime.store.outbox() and not runtime.store._receipts


def test_incomplete_native_projections_deny_before_first_command(native, proposal_config):
    runtime = native.bootstrap(proposal_config, incident_receipts=None, privacy_originals=None,
                               vendor_assessments=None)
    with TestClient(create_app(runtime)) as client:
        for root, uid, name, _, body in native.cases:
            assert post(client, f"{root}/{uid}", auth(name), body).status_code == 403
    assert not runtime.store.outbox() and not runtime.store._receipts


def test_original_type_tenant_and_synthetic_flags_are_not_coerced(native, proposal_config):
    runtime = native.bootstrap(proposal_config)
    with TestClient(create_app(runtime)) as client:
        for (root, uid, name, _, body), provider, attr in zip(
            native.cases, (native.incident, native.privacy, native.vendor), ("facts", "original", "source"),
            strict=True,
        ):
            path = f"{root}/{uid}"
            original = getattr(provider, attr)
            setattr(provider, attr, {"verified": True})
            assert post(client, path, auth(name), body).status_code == 503
            setattr(provider, attr, replace(original, tenant_id=uuid4()))
            assert post(client, path, auth(name), body).status_code == 404
            if hasattr(original, "synthetic"):
                setattr(provider, attr, replace(original, synthetic=False))
                denied = post(client, path, auth(name), body)
                assert denied.status_code == 403 and denied.json()["code"].endswith("_SYNTHETIC_ONLY")
    assert not runtime.store.outbox() and not runtime.store._receipts


def test_authority_revoked_during_original_read_blocks_replay(native, proposal_config, monkeypatch):
    runtime = native.bootstrap(proposal_config)
    root, uid, name, _, body = native.cases[1]
    path = f"{root}/{uid}"
    read = native.privacy.read

    def revoke(*args):
        original = read(*args)
        native.grants.clear()
        return original

    with TestClient(create_app(runtime)) as client:
        assert post(client, path, auth(name), body).status_code == 200
        monkeypatch.setattr(native.privacy, "read", revoke)
        denied = post(client, path, auth(name), body)
        assert denied.status_code == 403 and "version" not in denied.json()
        assert "idempotency-replayed" not in denied.headers
        assert len(runtime.store.outbox()) == len(runtime.store._receipts) == 1

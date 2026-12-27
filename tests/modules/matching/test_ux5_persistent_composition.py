"""M03 registration and startup boundaries. No server or real identities."""
from dataclasses import replace
from multiprocessing import get_context
from uuid import UUID

from fastapi.testclient import TestClient
import pytest

from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_world import existing_world
from modules.compliance.gate import CUSTOMER_DISPLAY, MODEL_SIGNAL_SUBSCRIPTION
from modules.kyc_suitability import plugin
from modules.matching.domain import Inputs
from qa.test_ux_v4_matching import CompanyAuthorityFixture, REVIEWER, auth, authority, scenario

CUSTOMER = str(UUID(int=501))
STAFF = f"/api/v1/customers/{CUSTOMER}/portfolio-matching"


def _synthetic_probe(pipe):
    """Fixed external projection, actual M03 registration, routes and repository."""
    authority = CompanyAuthorityFixture()
    authority.approve(MODEL_SIGNAL_SUBSCRIPTION, CUSTOMER_DISPLAY)
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"), discover_modules=False,
                                        company_approvals=authority)
    plugin.register(runtime)
    world = existing_world(runtime)
    service = world.service("M03", "matching")
    service.sources.read = lambda tenant, customer: Inputs(customer == CUSTOMER, None, None, None)
    with TestClient(create_app(runtime)) as client:
        history = client.get(STAFF + "?evaluation_version=1", headers=auth(REVIEWER))
        response = client.post(STAFF + "/evaluations", json={"action": "evaluate"},
                               headers=auth(REVIEWER) | {"If-Match": '"1"', "Idempotency-Key": "original-1"})
        assert response.status_code == 200, response.text
        workspace = service.repository.snapshot().matching_workspaces[world.tenant_id, CUSTOMER]
        pipe.send((history.status_code, response.headers["Idempotency-Replayed"], len(workspace.runs),
                   len(workspace.receipts), response.json()["evaluated_at"]))


def test_explicit_synthetic_world_is_process_local():
    ctx = get_context("spawn")
    observations = []
    for _ in range(2):
        receive, send = ctx.Pipe(duplex=False)
        process = ctx.Process(target=_synthetic_probe, args=(send,))
        process.start()
        send.close()
        process.join(30)
        assert process.exitcode == 0
        observations.append(receive.recv())
        receive.close()
    first, second = observations
    print("synthetic restart", first, second)
    assert first[:4] == second[:4] == (404, "false", 1, 1)
    assert first[-1] != second[-1]


@pytest.mark.parametrize("env", ["test", "development", "production"])
def test_non_synthetic_registration_requires_host(env):
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test", synthetic_providers=False),
                                        discover_modules=False)
    runtime.config = replace(runtime.config, environment=env, allow_missing_modules=False)
    with pytest.raises(RuntimeError, match="M03.*host"):
        plugin.register(runtime)
    assert not runtime.routers and existing_world(runtime) is None


@pytest.mark.parametrize("mode", [True, "true", None, False])
def test_mixed_or_invalid_host_never_mounts(mode):
    from types import SimpleNamespace

    runtime = SimpleNamespace(config=SimpleNamespace(environment="test", synthetic_providers=mode),
                              m03_host=object(), routers=[])
    with pytest.raises(RuntimeError, match="M03.*host"):
        plugin.register(runtime)
    assert not runtime.routers and existing_world(runtime) is None


def test_missing_store_or_protection_fails_closed(tmp_path):
    from modules.kyc_suitability.postgres_repository import PostgresRepository
    from modules.kyc_suitability.repository import InMemoryRepository

    class Ports:
        is_fake = False

        def seal(self, *args):
            pytest.fail("no data should reach protection on startup")

        unseal = seal

    ports = Ports()
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test", synthetic_providers=False),
                                        discover_modules=False)
    runtime.m03_host = plugin.M03Host(InMemoryRepository(), ports, ports, ports, ports)
    with pytest.raises(RuntimeError, match="PostgreSQL"):
        plugin.register(runtime)
    assert not runtime.routers and existing_world(runtime) is None
    missing = f"host={tmp_path} user=fixture_m03 dbname=missing"
    for dsn, protection in (("", ports), (missing, None), (missing, ports)):
        with pytest.raises(RuntimeError, match="PostgreSQL") as error:
            PostgresRepository(dsn, protection)
        assert "fixture_m03" not in str(error.value)


def test_closed_codec_round_trip_and_rejections(scenario):
    import json
    from dataclasses import fields
    from datetime import datetime, timezone

    from longhao_platform.types import PlatformError
    from modules.kyc_suitability import domain
    from modules.kyc_suitability.postgres_repository import _COLLECTIONS, _encode, _pack, _unpack, _validate
    from modules.kyc_suitability.repository import StoreState
    from qa.test_ux_v4_matching import MEMBER, catalog, command, ready_profile, staff_path

    client, world, summary = scenario
    customer = summary["customers"][0]
    ready_profile(client, world, customer)
    inputs = world.service("M03", "matching_inputs")
    inputs.set_catalog(*catalog(summary, datetime.now(timezone.utc)))
    path = staff_path(customer)
    view = client.get(path, headers=auth(REVIEWER))
    evaluation = command(client, path + "/evaluations", REVIEWER, view, {"action": "evaluate"})
    assert evaluation.status_code == 200
    view = client.get(MEMBER, headers=auth("member-a"))
    selection = command(client, MEMBER + "/selection", "member-a", view,
                        {"action": "select", "portfolio_refs": ["model-a"]})
    assert selection.status_code == 200
    state = world.modules["M03"].repository.snapshot()
    assert set(_COLLECTIONS) == {field.name for field in fields(StoreState)}
    for name in _COLLECTIONS:
        rows = getattr(state, name)
        items = [((event.tenant_id, event.id), event) for event in rows] if name == "audit_events" else rows.items()
        for key, row in items:
            raw = _encode(key, row)
            restored = _unpack(json.loads(raw))
            assert restored == (key, row)
            _validate(world.tenant_id, name, *restored)
            assert _encode(*restored) == raw

    assert _unpack(_pack({"time": "literal", "tuple": {"x": True}})) == {"time": "literal", "tuple": {"x": True}}
    error = _unpack(_pack(domain.ConflictError("conflict", code="duplicate", current_version=7)))
    assert isinstance(error, domain.ConflictError) and error.code == "duplicate" and error.current_version == 7
    for invalid in ({"unregistered": {}}, {"Run": {}}, {"time": "2026-01-01"}, {"pairs": [["a", 1], ["a", 2]]}):
        with pytest.raises(PlatformError):
            _unpack(invalid)
    with pytest.raises(PlatformError):
        _pack(object())


def test_revisions_saved_before_the_new_fields_still_load_and_keep_their_bytes():
    import json
    from datetime import datetime, timedelta, timezone

    from longhao_platform.types import PlatformError
    from modules.kyc_suitability.postgres_repository import _ADDED, _encode, _unpack, _validate
    from modules.matching.domain import Inputs, Profile
    from modules.matching.rules import evaluate
    from modules.matching.service import Judgement, Run, Workspace
    from qa.test_ux_v4_matching import catalog

    now = datetime(2026, 12, 25, tzinfo=timezone.utc)
    key = (CUSTOMER, CUSTOMER)
    listings, offers = catalog({"configuration": {"package_id": CUSTOMER}}, now)
    profile = Profile("assessment", "1", "suitable", now + timedelta(days=9), frozenset({"low", "moderate"}),
                      frozenset(), frozenset(), frozenset({"RESEARCH_ACCESS"}))
    workspace = Workspace(runs=[Run(1, evaluate(Inputs(True, profile, listings, offers), now), now)])
    old = _encode(key, workspace)
    # Drop what the new code adds, which gives the exact bytes the earlier code wrote.
    raw = json.loads(old)
    del raw["tuple"][1]["Workspace"]["runs"][0]["Run"]["decision"]["Decision"]["profile"]
    old = json.dumps(raw, ensure_ascii=False, separators=(",", ":")).encode()
    assert not any(f'"{name}"'.encode() in old for names in _ADDED.values() for name in names)
    restored = _unpack(json.loads(old))
    assert restored == (key, workspace) and _encode(*restored) == old
    assert restored[1].runs[0].decision.profile is None
    # A new revision keeps the exact Profile. Equality ignores it, so compare it directly.
    restored = _unpack(json.loads(_encode(key, workspace)))
    assert restored[1].runs[0].decision.profile == profile

    workspace.judgements.append(Judgement(1, "explain", "合成理由", CUSTOMER, now))
    raw = _encode(key, workspace)
    restored = _unpack(json.loads(raw))
    assert restored == (key, workspace) and _encode(*restored) == raw
    _validate(CUSTOMER, "matching_workspaces", *restored)
    workspace.judgements.append(Judgement(2, "explain", "沒有這次評估", CUSTOMER, now))
    with pytest.raises(PlatformError):
        _validate(CUSTOMER, "matching_workspaces", key, workspace)
    # Only the listed additions may be absent. Anything else missing or unknown is still rejected.
    for change in (lambda row: row.pop("receipts"), lambda row: row.update(unexpected=None)):
        broken = json.loads(old)
        change(broken["tuple"][1]["Workspace"])
        with pytest.raises(PlatformError):
            _unpack(broken)


def test_original_kyc_upload_requires_current_customer_binding():
    from modules.kyc_suitability import domain
    from modules.kyc_suitability.ports import FakeApplicationGateway, FakeCustomerGateway
    from modules.kyc_suitability.repository import InMemoryRepository
    from modules.kyc_suitability.service import KycSuitabilityService

    actor = domain.ActorContext(str(UUID(int=1)), str(UUID(int=2)), frozenset({"member"}),
                                principal_type="customer", customer_id=CUSTOMER)
    app, signature = str(UUID(int=3)), str(UUID(int=4))
    applications = FakeApplicationGateway()
    applications.register(actor.tenant_id, app, CUSTOMER, signature, domain.utc_now())
    service = KycSuitabilityService(InMemoryRepository(), applications, FakeCustomerGateway())
    created = service.create_kyc_submission(
        actor, app, {"form_version": "m03-kyc-form-v1", "customer_signature_id": signature},
        expected_version=1, idempotency_key="create-kyc",
    )

    def upload(context):
        return service.request_kyc_upload(
            context, created.data["id"], {"document_type": "identity_front", "filename_extension": "pdf",
                                          "media_type": "application/pdf", "size_bytes": 128, "sha256": "a" * 64},
            expected_version=1, idempotency_key="upload-kyc",
        )

    first = upload(actor)
    with pytest.raises(domain.NotFoundError):
        upload(replace(actor, customer_id=str(UUID(int=5))))
    with pytest.raises(domain.ForbiddenError):
        upload(replace(actor, principal_type="staff", customer_id=None, roles=frozenset({"sales"})))
    assert upload(actor).data == first.data
    assert len(service.repository.snapshot().documents) == 1


def test_non_synthetic_host_rejects_fake_overdue_notice_provider(tmp_path):
    from modules.kyc_suitability.postgres_repository import PostgresRepository
    from modules.matching.overdue_notice import FakeOverdueNoticeProvider

    class TrustedPorts:
        is_fake = False

        def seal(self, *args):
            raise AssertionError("unexpected seal")

        unseal = seal

        def get_signed_application(self, *args):
            raise AssertionError("unexpected read")

        get_customer_version = customer_for = read = subscribed_portfolios = get_signed_application

    class TrustedAuthenticator:
        is_fake = False

        def authenticate(self, *args):
            raise AssertionError("unexpected auth")

    ports = TrustedPorts()
    runtime = PlatformRuntime.bootstrap(
        PlatformConfig(environment="test", synthetic_providers=False),
        authenticator=TrustedAuthenticator(),
        discover_modules=False,
    )
    repo = object.__new__(PostgresRepository)
    repo.protection = ports
    runtime.m03_host = plugin.M03Host(
        repo, ports, ports, ports, ports, overdue_notice_provider=FakeOverdueNoticeProvider(),
    )
    with pytest.raises(RuntimeError, match="trusted adapters"):
        plugin.register(runtime)
    assert not runtime.routers and getattr(runtime, "m03_overdue_notice_worker", None) is None

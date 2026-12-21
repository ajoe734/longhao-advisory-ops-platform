"""Exercise the actual DecisionHost through the unmodified create_router. No synthetic world."""
from __future__ import annotations

from contextlib import closing
from dataclasses import replace
import hashlib
import hmac
import json
from pathlib import Path
import sys
from time import time
from types import SimpleNamespace
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from fastapi.testclient import TestClient
from psycopg import sql
import pytest

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT / "apps/api/src") not in sys.path:
    sys.path.insert(0, str(ROOT / "apps/api/src"))
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from longhao_platform.app import PlatformRuntime  # noqa: E402
from longhao_platform.contracts import PlatformConfig  # noqa: E402
from longhao_platform.http import create_app  # noqa: E402
from longhao_platform.types import Principal  # noqa: E402
from modules.decision.composition import DecisionHost, require_trusted  # noqa: E402
from modules.decision.intake import DecisionIntake, PortfolioSource  # noqa: E402
from modules.decision.postgres_repository import PostgresDecisionRepository  # noqa: E402
from modules.decision.repository import InMemoryDecisionRepository, SQLiteDecisionRepository  # noqa: E402
from modules.decision.synthetic import SyntheticMemberPortfolioLookup, SyntheticSourceAuthority  # noqa: E402
from modules.pantheon_intake.domain import canonical_hash  # noqa: E402
from modules.pantheon_intake.ports import FakeWebhookSignatureVerifier  # noqa: E402
from modules.pantheon_intake.plugin import SYNTHETIC_PANTHEON_KEY_ID, SYNTHETIC_PANTHEON_SECRET  # noqa: E402
from test_ux5_postgres_recovery import ANALYST, OTHER, TENANT, _NullAuthority, cluster, pg  # noqa: E402,F401

CASES = "/api/v1/decision-cases"
EVENTS = "/api/v1/decision-events"
PANTHEON_ACTOR = str(uuid5(NAMESPACE_URL, f"longhao:pantheon-adapter:{SYNTHETIC_PANTHEON_KEY_ID}"))


class _TrustedVerifier(FakeWebhookSignatureVerifier):
    """Same HMAC-SHA256 verify() algorithm as the existing FakeWebhookSignatureVerifier
    (no crypto reimplemented) -- only the trust declaration differs, so DecisionHost's
    is_fake check has something real to exercise without a production KMS-backed port."""

    is_fake = False


def _register_actor(pg, actor_id: str, actor_type: str) -> None:
    pg.db.execute(
        "INSERT INTO core.actor(tenant_id, id, subject_ref, actor_type, display_label) VALUES (%s, %s, %s, %s, 'synthetic') "
        "ON CONFLICT DO NOTHING",
        (pg.tenant, actor_id, actor_id, actor_type),
    )


def _model_source(tenant: str) -> PortfolioSource:
    return PortfolioSource(
        tenant, PANTHEON_ACTOR, "model", "MODEL-COMP-01", "AGENT-COMP-01", "OWNER-COMP-01", "POOL-COMP-01",
        frozenset({ANALYST}),
    )


class _FixturePorts(_NullAuthority):
    """Declare the host contract for positive tests. No real provider is connected."""

    is_fake = False

    def lookup(self, *args):
        return None

    def evidence_exists(self, source, ref):
        return True

    def find_research(self, case, now):
        return []

    def eligible_analysts(self, case):
        return []

    def handoff(self, case, correlation_id):
        raise AssertionError("unexpected handoff")

    def assign(self, case, principal, analyst_id, key, correlation_id):
        raise AssertionError("unexpected assignment")


def _intake(tenant: str) -> DecisionIntake:
    source = _model_source(tenant)
    ports = _FixturePorts()
    return DecisionIntake(
        [source], ports.evidence_exists, ports,
        "00000000-0000-0000-0000-00000000dead", {}, source_authority=ports,
    )


def _host(pg, *, repository=None, verifier=None, tenant_id=None):
    ports = _FixturePorts()
    return DecisionHost(
        repository=repository if repository is not None else PostgresDecisionRepository(pg.dsn, pg.tenant),
        intake=_intake(pg.tenant), find_research=ports.find_research,
        handoff=ports.handoff, eligible_analysts=ports.eligible_analysts, assign=ports.assign,
        verifier=verifier if verifier is not None else _TrustedVerifier({SYNTHETIC_PANTHEON_KEY_ID: SYNTHETIC_PANTHEON_SECRET}),
        tenant_id=tenant_id if tenant_id is not None else pg.tenant,
    )


class _Authenticator:
    def __init__(self, principal: Principal) -> None:
        self.principal = principal

    def authenticate(self, request) -> Principal:
        return self.principal


def _runtime(authenticator) -> PlatformRuntime:
    config = PlatformConfig(environment="production", synthetic_providers=False, allow_missing_modules=False)
    return PlatformRuntime.bootstrap(config, authenticator=authenticator, discover_modules=False)


def _signed_event(event: dict) -> tuple[bytes, dict[str, str]]:
    raw = json.dumps(event, ensure_ascii=False).encode("utf-8")
    timestamp, nonce = str(int(time())), uuid4().hex
    material = f"{timestamp}\n{nonce}\nPOST\n{EVENTS}\n{hashlib.sha256(raw).hexdigest()}".encode()
    signature = hmac.new(SYNTHETIC_PANTHEON_SECRET, material, hashlib.sha256).hexdigest()
    headers = {
        "Content-Type": "application/json", "Idempotency-Key": f"event:{uuid4()}",
        "X-Integration-Key-Id": SYNTHETIC_PANTHEON_KEY_ID, "X-Webhook-Timestamp": timestamp,
        "X-Webhook-Nonce": nonce, "X-Webhook-Signature": signature,
    }
    return raw, headers


def _event_body() -> dict:
    from datetime import timedelta

    from longhao_platform.types import utc_now
    from modules.pantheon_intake.domain import wire_time

    now = utc_now()
    instrument = {"market": "TWSE", "instrument_code": "2330"}
    body = {
        "schema_version": "1.0", "event_id": str(uuid4()), "event_version": 1,
        "portfolio": _model_source(TENANT).reference(), "instrument": instrument, "decision_type": "entry",
        "rationale": "UX5-DECISION-DEV-5 宿主裝配測試用決策理由。", "data_at": wire_time(now - timedelta(hours=2)),
        "decided_at": wire_time(now - timedelta(hours=1)), "executed_at": wire_time(now - timedelta(minutes=30)),
        "research_at": None, "before": [], "after": [{"instrument": instrument, "weight_pct": "8"}],
        "evidence": [{"asset_id": str(uuid4()), "sha256": "a" * 64}],
    }
    body["payload_sha256"] = canonical_hash(body)
    return body


def test_validate_rejects_untrusted_or_mismatched_dependencies(pg):
    _register_actor(pg, PANTHEON_ACTOR, "service")
    host = _host(pg)
    host._validate()  # the trusted configuration itself must pass
    with pytest.raises(RuntimeError, match="PostgreSQL"):
        replace(host, repository=InMemoryDecisionRepository())._validate()
    with closing(SQLiteDecisionRepository(":memory:")) as sqlite:
        with pytest.raises(RuntimeError, match="PostgreSQL"):
            replace(host, repository=sqlite).inbox()
    mismatched = PostgresDecisionRepository(pg.dsn, OTHER)
    with pytest.raises(RuntimeError, match="tenant"):
        replace(host, repository=mismatched)._validate()
    with pytest.raises(RuntimeError):
        replace(host, verifier=FakeWebhookSignatureVerifier({SYNTHETIC_PANTHEON_KEY_ID: SYNTHETIC_PANTHEON_SECRET}))._validate()
    with pytest.raises(RuntimeError):
        replace(host, intake=object())._validate()
    with pytest.raises(RuntimeError):
        replace(host, find_research=None)._validate()
    with pytest.raises(RuntimeError, match="trusted"):
        replace(host, handoff=lambda *args: None).inbox()
    host.intake._member_lookup = SyntheticMemberPortfolioLookup(())
    with pytest.raises(RuntimeError, match="trusted"):
        host.inbox()
    with pytest.raises(RuntimeError):
        require_trusted(SimpleNamespace(is_fake=False), "missing_method")


def test_host_rejects_undeclared_webhook_trust(pg):
    unknown = SimpleNamespace(verify=lambda **kwargs: None)
    with pytest.raises(RuntimeError, match="trusted"):
        _host(pg, verifier=unknown).inbox()


def test_host_rejects_synthetic_source_authority(pg):
    host = _host(pg)
    host.intake.source_authority = SyntheticSourceAuthority()
    with pytest.raises(RuntimeError, match="trusted"):
        host.inbox()


def test_bad_dsn_raises_before_any_host_or_router_exists(pg):
    with pytest.raises(RuntimeError):
        PostgresDecisionRepository("postgresql://nobody@127.0.0.1:1/absent", pg.tenant)


def test_mounted_host_serves_real_http_backed_by_postgres(pg, tmp_path, monkeypatch):
    sqlite = tmp_path / "forbidden.sqlite"
    monkeypatch.setenv("LONGHAO_DECISION_SQLITE_PATH", str(sqlite))
    _register_actor(pg, PANTHEON_ACTOR, "service")
    principal = Principal(UUID(ANALYST), UUID(pg.tenant), "analyst", frozenset({"analyst"}))
    authenticator = _Authenticator(principal)
    runtime = _runtime(authenticator)
    host = _host(pg)
    runtime.include_router(host.router(runtime))
    assert len(runtime.routers) == 1

    event = _event_body()
    raw, headers = _signed_event(event)
    with TestClient(create_app(runtime)) as client:
        ingested = client.post(EVENTS, content=raw, headers=headers)
        assert ingested.status_code == 202 and ingested.json()["status"] == "accepted"
        case_id = ingested.json()["decision_case_id"]

        listing = client.get(CASES, headers={})
        assert listing.status_code == 200
        assert any(row["id"] == case_id for row in listing.json()["items"])

        record = client.get(f"{CASES}/{case_id}", headers={})
        assert record.status_code == 200 and record.headers["etag"] == '"1"'

        endpoint = f"{CASES}/{case_id}/actions"
        command = {"action": "take", "reason": "宿主裝配測試接手"}
        key = {"If-Match": '"1"', "Idempotency-Key": f"action:{uuid4()}"}
        action = client.post(endpoint, headers=key, json=command)
        assert action.status_code == 200 and action.headers["etag"] == '"2"'
        replay = client.post(endpoint, headers=key, json=command)
        assert replay.headers["Idempotency-Replayed"] == "true" and replay.json() == action.json()

        # A different authenticated identity in another tenant must not see it.
        authenticator.principal = replace(principal, tenant_id=UUID(OTHER))
        assert client.get(f"{CASES}/{case_id}", headers={}).status_code == 404
        assert client.post(endpoint, headers=key, json=command).status_code == 404
        authenticator.principal = principal

        # Deny new connections after mounting, including an exact replay.
        name = sql.Identifier(pg.db.info.dbname)
        pg.db.execute(sql.SQL("ALTER DATABASE {} ALLOW_CONNECTIONS false").format(name))
        try:
            assert client.get(CASES).status_code == 503
            assert client.post(endpoint, headers=key, json=command).status_code == 503
        finally:
            pg.db.execute(sql.SQL("ALTER DATABASE {} ALLOW_CONNECTIONS true").format(name))
        assert client.get(f"{CASES}/{case_id}").headers["etag"] == '"2"'
        assert not sqlite.exists()

    # A second, wholly independent repository/host instance (same dsn/tenant,
    # a fresh connection) must read back the exact same persisted state --
    # proving the HTTP round trip above was genuinely backed by PostgreSQL,
    # not any synthetic/in-memory world.
    second_repository = PostgresDecisionRepository(pg.dsn, pg.tenant)
    case = second_repository.snapshot().cases[case_id]
    assert case.version == 2 and case.state == "opened" and case.owner_actor_id == ANALYST


def test_unauthenticated_webhook_is_rejected_without_mutating_anything(pg):
    _register_actor(pg, PANTHEON_ACTOR, "service")
    runtime = _runtime(_Authenticator(Principal(UUID(ANALYST), UUID(pg.tenant), "analyst", frozenset({"analyst"}))))
    host = _host(pg)
    runtime.include_router(host.router(runtime))
    event = _event_body()
    raw, headers = _signed_event(event)
    headers["X-Webhook-Signature"] = "0" * 64
    with TestClient(create_app(runtime)) as client:
        response = client.post(EVENTS, content=raw, headers=headers)
        assert response.status_code == 401
    repository = PostgresDecisionRepository(pg.dsn, pg.tenant)
    assert repository.snapshot().cases == {}

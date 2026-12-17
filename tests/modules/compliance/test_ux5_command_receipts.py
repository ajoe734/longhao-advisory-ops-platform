"""Red-phase reproduction and full verification of UX5 compliance read-only receipt lookup."""
from __future__ import annotations

from uuid import uuid4, uuid5

from fastapi.testclient import TestClient

from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.types import Command
from modules.compliance.http import SyntheticEvidencePort, _MATERIAL_NAMESPACE
from modules.compliance.service import CREATE, MATERIAL, ComplianceService
from qa.test_ux_v4_compliance import MARKETING, TestAuthenticator, draft, write


def test_compliance_receipt_lookup_reproduces_read_only_gap():
    runtime = PlatformRuntime.bootstrap(
        PlatformConfig(environment="test"),
        authenticator=TestAuthenticator(),
    )
    with TestClient(create_app(runtime)) as client:
        actor = runtime.authenticator.authenticate(
            type("Req", (), {"method": "GET", "path": "/api/v1/compliance/materials", "headers": {"authorization": f"Bearer synthetic-{MARKETING}"}})()
        )
        payload = draft(client, "合成失聯重現初稿")
        committed_key = f"ux5-red:{uuid4()}"
        created = write(client, "/materials", payload, MARKETING, key=committed_key)
        assert created.status_code == 201
        material_id = uuid5(_MATERIAL_NAMESPACE, f"{actor.tenant_id}:{actor.actor_id}:{committed_key}")
        assert created.json()["id"] == str(material_id)

        # Current state read cannot verify which idempotency key or expected_version succeeded,
        # and probing via CommandBus.execute mutates store state on a miss.
        assert hasattr(runtime.store, "receipt"), "InMemoryAtomicStore lacks read-only receipt() lookup"
        service = ComplianceService(runtime, SyntheticEvidencePort(None), register_handlers=False)
        found = service.lookup_command_receipt(
            actor,
            operation=CREATE,
            aggregate_id=material_id,
            expected_version=0,
            idempotency_key=committed_key,
            payload=payload,
        )
        assert found["kind"] == "accepted"

        # Probing a never-committed key must stay unknown without touching store.
        missed_key = f"ux5-red-miss:{uuid4()}"
        missed = service.lookup_command_receipt(
            actor,
            operation=CREATE,
            aggregate_id=uuid5(_MATERIAL_NAMESPACE, f"{actor.tenant_id}:{actor.actor_id}:{missed_key}"),
            expected_version=0,
            idempotency_key=missed_key,
            payload=payload,
        )
        assert missed == {"kind": "unknown"}
        # Confirm probing via execute would have mutated state if used as lookup.
        assert len(runtime.store._receipts) == 1
        assert len(runtime.store.audits()) == 1
        assert len(runtime.store.outbox()) == 1
        probe_cmd = Command(
            name=f"m14.{CREATE}",
            aggregate_type=MATERIAL,
            aggregate_id=uuid5(_MATERIAL_NAMESPACE, f"{actor.tenant_id}:{actor.actor_id}:{missed_key}"),
            expected_version=0,
            idempotency_key=missed_key,
            payload=payload,
        )
        assert runtime.store.receipt(probe_cmd, actor) is None

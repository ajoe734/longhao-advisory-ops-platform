"""M14 HTTP receipt for one synthetic refund application, before approval or payout."""
import json
import sys
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient

# An editable API installation can point at a different worktree.
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "apps/api/src"))

from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from longhao_platform.synthetic_seed import Seeder, onboard_customer, seed_configuration
from longhao_platform.synthetic_world import existing_world
from qa.test_ux_v4_finance import refund_body


def test_request_refund_replays_original_and_rejects_changed_body():
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test", synthetic_providers=True))
    with TestClient(create_app(runtime)) as client:
        demo = Seeder(client, existing_world(runtime))
        repo = demo.world.modules["M14"].repository
        provider = demo.service("M14", "refund_provider")
        assert repo.is_fake and provider.is_fake
        entry = onboard_customer(demo, seed_configuration(demo), "member-a", "合成退款會員", "+886900000191")
        draft = refund_body(demo, entry, 100, unearned=100)
        baseline = repo.snapshot()
        platform_outbox = runtime.store.outbox()
        assert not baseline.refunds and not provider.submit_calls

        preview = demo.call("finance-operator", "POST", "/finance/refunds/preview", draft, expect=(200,))
        body = {**draft, "preview_sha256": preview.body["preview_sha256"]}
        original = json.dumps(body).encode()
        key = f"request_refund:{uuid4()}"
        headers = {
            "Authorization": PERSONAS_BY_KEY["finance-operator"].authorization,
            "Content-Type": "application/json",
            "Idempotency-Key": key,
        }

        def submit(content):
            response = client.post("/api/v1/finance/refunds", headers=headers, content=content)
            state = repo.snapshot()
            assert len(state.refunds) == 1
            assert not provider.submit_calls
            assert state.outbox == baseline.outbox
            assert runtime.store.outbox() == platform_outbox
            assert state.journals == baseline.journals
            return response, state.refunds

        first, saved = submit(original)
        assert first.status_code == 201
        assert first.headers["Idempotency-Replayed"] == "false"
        assert first.json()["state"] == "approval_pending"
        refund = saved[demo.world.tenant_id, first.json()["id"]]
        assert refund.idempotency_key == key
        assert refund.original_payment_id == entry["payment_id"]
        assert refund.status == "approval_pending" and refund.requested_amount == 100

        replay, after_replay = submit(original)
        assert replay.status_code == 201
        assert replay.headers["Idempotency-Replayed"] == "true"
        assert replay.json() == first.json()
        assert after_replay == saved

        changed = json.dumps({**body, "reason_code": "synthetic_corrected"}).encode()
        conflict, after_conflict = submit(changed)
        assert conflict.status_code == 409
        assert conflict.json()["code"] == "idempotency_conflict"
        assert after_conflict == saved

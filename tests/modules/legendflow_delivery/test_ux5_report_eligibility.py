"""UC-08-D / W01: shared reports and the private recommendation feed."""
from fastapi.testclient import TestClient

from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from longhao_platform.synthetic_seed import (
    SERVICE_CODE, Seeder, onboard_customer, publish_research, seed_configuration,
)
from longhao_platform.synthetic_world import existing_world


def _auth(member):
    return {"Authorization": PERSONAS_BY_KEY[member].authorization}


def test_member_joining_after_publication_can_read_shared_report_without_delivery(monkeypatch):
    monkeypatch.setenv("LONGHAO_DECISION_SQLITE_PATH", ":memory:")
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"))
    with TestClient(create_app(runtime)) as client:
        world = existing_world(runtime)
        seed = Seeder(client, world)
        config = seed_configuration(seed)
        first = onboard_customer(seed, config, "member-a", "合成會員甲", "+886900008601")
        research = publish_research(seed)
        assert research["stage"] == "published"
        later = onboard_customer(seed, config, "member-b", "合成會員乙", "+886900008602")
        entitlement, = seed.call(
            "contract-operator", "GET", f"/customers/{later['customer_id']}/entitlements",
        ).body["items"]
        assert (entitlement["state"], entitlement["service_code"]) == ("active", SERVICE_CODE)
        publication = seed.call("analyst", "GET", f"/publications/{research['publication_id']}").body
        assert (publication["state"], publication["audience"]["kind"]) == ("published", "research")
        deliveries = seed.call("delivery-operator", "GET", "/deliveries").body["items"]
        assert [row["customer_id"] for row in deliveries] == [first["customer_id"]]
        assert seed.call("member-b", "GET", "/member/feed").body["items"] == []

        path = f"/api/v1/member/reports/{research['report_version_id']}/access"
        response = client.get(path, headers=_auth("member-b"))
        assert response.status_code == 200, response.json().get("code")
        assert response.json()["report_version_id"] == research["report_version_id"]
        assert seed.call("member-b", "GET", "/member/feed").body["items"] == []

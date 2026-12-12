"""UC04/13 contract and application entry points with synthetic providers."""
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from longhao_platform import synthetic_seed
from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import PlatformConfig
from longhao_platform.synthetic_world import existing_world
from longhao_platform.http import create_app

PLANS = "/subscriptions/plans"
APPLICATIONS = "/subscriptions/applications"


@pytest.fixture
def platform():
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"))
    with TestClient(create_app(runtime)) as client:
        demo = synthetic_seed.Seeder(client, existing_world(runtime))
        configuration = synthetic_seed.seed_configuration(demo)
        active = synthetic_seed.onboard_customer(demo, configuration, "member-a", "合成原契約會員", "+886900008601")
        yield demo, runtime, configuration, active


def test_fixed_catalog_and_checkout_use_actual_m01(platform):
    demo, _, configuration, active = platform
    catalog = demo.call("member-a", "GET", PLANS).body["items"]
    assert len(catalog) == 3 and all(row["policy_status"] == "TBD" for row in catalog)
    standard = next(row for row in catalog if row["plan_id"] == "standard_member")
    assert standard["available"] and standard["fixed_price"]["amount"] == "36000.00"
    assert standard["shared_model_ref"] == "synthetic-shared-model"
    assert all(row["fixed_price"] is None and row["title"] is None for row in catalog if row is not standard)
    demo.call("member-a", "POST", APPLICATIONS, {"plan_id": "model_signal", "handoff_id": str(uuid4())}, expect=(409,))
    demo.call("sales", "POST", APPLICATIONS, {"plan_id": "standard_member"}, expect=(403,))
    demo.call("member-a", "POST", APPLICATIONS, {"plan_id": "standard_member", "quoted_price": "1"}, expect=(422,))
    demo.call("member-a", "POST", APPLICATIONS, {"plan_id": "standard_member", "investment_return": "100000"}, expect=(422,))

    request = {"plan_id": "standard_member", "preceding_contract_id": active["contract_id"]}
    initial = demo.call("member-a", "POST", APPLICATIONS, request, headers={"Idempotency-Key": "standard-checkout-replay"}).body
    path = f"{APPLICATIONS}/{initial['application_id']}"
    replay = demo.call("member-a", "POST", APPLICATIONS, request, headers={"Idempotency-Key": "standard-checkout-replay"}).body
    assert replay["application_id"] == initial["application_id"]
    assert demo.call("member-a", "GET", f"/applications/{initial['application_id']}").body["package_version_id"] == configuration["package_id"]
    assert initial["entitlement"]["state"] == "locked" and initial["legendflow"]["state"] == "pending"
    demo.call("sales", "GET", path, expect=(403,))

    other = synthetic_seed.onboard_customer(demo, configuration, "member-b", "合成無權會員", "+886900008602", stop_after="signed")
    demo.call("member-b", "GET", path, expect=(404,))
    assert other["customer_id"] != active["customer_id"]
    before = demo.call("contract-operator", "GET", f"/customers/{active['customer_id']}/entitlements").body["items"]
    demo.call("member-a", "POST", f"/applications/{initial['application_id']}/withdrawal",
              {"reason_code": "decline_subscription_upgrade"}, etag=f'"{initial["application_version"]}"')
    assert demo.call("member-a", "GET", path).body["state"] == "withdrawn"
    after = demo.call("contract-operator", "GET", f"/customers/{active['customer_id']}/entitlements").body["items"]
    assert after == before and all(row["state"] == "active" for row in after)

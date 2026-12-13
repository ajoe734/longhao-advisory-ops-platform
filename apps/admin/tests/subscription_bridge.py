"""In-process React test transport. No listener or external service."""
import json
import sys

from fastapi.testclient import TestClient

from longhao_platform.app import PlatformRuntime
from longhao_platform.http import create_app
from longhao_platform.synthetic_seed import onboard_customer, seed_configuration
from longhao_platform.synthetic_world import existing_world
from qa.test_ux_v4_compliance import CompanyAuthorityFixture
from qa.test_ux_v4_subscriptions import SubscriptionSeeder, prepare_catalog

authority = CompanyAuthorityFixture()
runtime = PlatformRuntime.bootstrap(company_approvals=authority)
with TestClient(create_app(runtime)) as client:
    demo = SubscriptionSeeder(client, existing_world(runtime))
    config = seed_configuration(demo)
    active = onboard_customer(demo, config, "member-a", "合成會員", "+886900008601")
    prepare_catalog((demo, authority, config, active))
    for line in sys.stdin:
        request = json.loads(line)
        response = client.request(request["method"], request["path"], headers=request["headers"],
                                  content=request.get("body"))
        print(json.dumps({"status": response.status_code, "body": response.json(),
                          "etag": response.headers.get("ETag")}), flush=True)

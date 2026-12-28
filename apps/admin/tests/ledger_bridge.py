"""In-process transport for the S15.2 and S15.3 DOM tests. No listener, bank or external service."""
import json
import sys

from fastapi.testclient import TestClient

from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_seed import Seeder, spending_inbox
from longhao_platform.synthetic_world import existing_world
from modules.finance.ports import PaymentResult
from modules.finance_control import plugin
from tests.modules.ux5_ledger.test_ux5_subflow_behavior import EXPORTS, JAN, TAX_MAPPING_VERSION, Desk, ok

for line in sys.stdin:
    message = json.loads(line)
    if "start" in message:
        runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"), discover_modules=False)
        plugin.register(runtime)
        client = TestClient(create_app(runtime))
        world = existing_world(runtime)
        reply = {"vouchers": spending_inbox(Seeder(client, world))}
    elif "posted" in message:
        desk = Desk(client, runtime)
        desk.settled(desk.paid())
        reply = {"journals": desk.posted()["journal_ids"], "tax": TAX_MAPPING_VERSION}
    elif "accept_export" in message:
        desk = Desk(client, runtime)
        batch = desk.get(f"{EXPORTS}/{message['accept_export']}")
        reply = ok(desk.acknowledge(batch, "accepted", message["journals"])[1], 202)
    elif "closed" in message:
        desk = Desk(client, runtime)
        desk.settled(desk.paid())
        desk.closed(desk.posted())
        late = desk.paid()
        desk.settled(late)
        reply = {"invoice": late.invoice["id"]}
    elif "receipt" in message:
        # A January receivable of 1050 and what the provider reported for it.
        desk = Desk(client, runtime)
        deal = desk.bill(JAN)
        payer = {"payer_ref": "synthetic-other-payer"} if message.get("payer") else {}
        reply = {"payment": deal.intent, "invoice": deal.invoice["id"],
                 "answer": desk.notify(desk.callback(deal, message["receipt"], **payer)).json()}
        if "ended" in message:
            desk.terminated(deal, message["ended"])
    elif "decide" in message:
        desk = Desk(client, runtime)
        [item] = desk.items()
        reply = desk.resolve(item, message["decide"], reason="competing_review").json()
    elif "rail" in message:
        services = world.modules["M14"].services
        rail = services["payment_rail"]
        services["spending"].journal.lookup_only = message.get("lookup_only", False)
        # The rail forgets what it never executed, so remember which suppliers this script is about.
        instructed = world.__dict__.setdefault("instructed", set())
        instructed.update(rail.received.values())
        for supplier in instructed:
            rail.outcomes[supplier] = PaymentResult.model_validate_json(json.dumps(message["rail"]))
        reply = {"submissions": rail.submissions}
    else:
        answer = client.request(message["method"], message["path"], headers=message["headers"], content=message.get("body"))
        reply = {"status": answer.status_code, "body": answer.json(), "headers": dict(answer.headers)}
    print(json.dumps(reply), flush=True)

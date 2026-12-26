"""Commands captured from the S05.2 form, answered by the contract and by the composed application.

ux5-source-repair-screen.test.mjs writes the request bodies to stdin. Each one gets a case of its own.
No listener or external service.
"""
import json
import sys
from uuid import uuid4

from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator, FormatChecker
import yaml

from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import ROOT, PlatformConfig
from longhao_platform.http import create_app
from qa.test_ux_v4_decision import CASES, event_from, identity, post_event
from tests.modules.decision.test_ux5_subflow_behavior import SUPERVISOR, read

ACTORS = {"request_evidence": "analyst", "set_deadline": SUPERVISOR}


def main():
    schemas = yaml.safe_load((ROOT / "api/openapi.yaml").read_text(encoding="utf-8"))["components"]["schemas"]
    contract = Draft202012Validator(
        {"$ref": "#/components/schemas/DecisionInboxAction", "components": {"schemas": schemas}}, format_checker=FormatChecker(),
    )

    def send(client, record, name, actor, body):
        return client.post(f"{CASES}/{record.json()['id']}/actions", json=body, headers={
            **identity(actor), "If-Match": record.headers["etag"], "Idempotency-Key": f"{name}:{record.json()['id']}",
        })

    answers = []
    with TestClient(create_app(PlatformRuntime.bootstrap(PlatformConfig(environment="test")))) as client:
        event = event_from(client, "model")
        for body in json.load(sys.stdin):
            accepted = post_event(client, {**event, "event_id": str(uuid4())}).json()
            taken = send(client, read(client, accepted["decision_case_id"]), "take", "analyst", {"action": "take", "reason": "接手（合成）"})
            assert taken.status_code == 200, taken.text
            reply = send(client, taken, "screen", ACTORS[body["action"]], body)
            saved = reply.json()
            deadline = saved.get("deadline") if body["action"] == "set_deadline" else (saved.get("evidence_requests") or [None])[-1]
            answers.append({
                "action": body["action"], "status": reply.status_code, "code": saved.get("code"),
                "contract": sorted(".".join(map(str, error.absolute_path)) for error in contract.iter_errors(body)),
                "due_at": deadline and deadline["due_at"],
            })
    print(json.dumps(answers))


if __name__ == "__main__":
    main()

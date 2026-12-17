"""UC-15-G diagnostic. The admin App owns every command, including draft creation."""
from __future__ import annotations

import json
import os
import sys
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from uuid import UUID

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "apps/api/src")]

if __name__ == "__main__" and sys.argv[1:] != ["--bridge"]:
    ui = str(Path(__file__).with_suffix(".mjs"))
    try:
        os.execvpe("node", ["node", ui, *sys.argv[1:]], {**os.environ, "PYTHON": sys.executable})
    except FileNotFoundError:
        print("Missing dependency: node", file=sys.stderr)
        sys.exit(2)

try:
    import yaml
    from fastapi.testclient import TestClient
    from jsonschema import Draft202012Validator, FormatChecker

    from longhao_platform.app import PlatformRuntime
    from longhao_platform.contracts import PlatformConfig
    from longhao_platform.http import create_app
    from longhao_platform.synthetic_world import existing_world
    from modules.commissions.ports import CohortFact, ConversionFact, RecognitionFact
except (ImportError, RuntimeError) as error:
    print("Cannot load diagnostic dependencies:", error, file=sys.stderr)
    sys.exit(2)

POLICY = "/api/v1/commissions/policies"
PREVIEW = "/api/v1/commissions/previews"
READS = {"/health/ready", "/internal/platform/dev-identities", "/api/v1/work-items"}
FORMAL = ("runs", "entries", "adjustments", "payout_batches", "payout_lines", "jobs", "outbox")


def uid(n):
    return str(UUID(int=n, version=4))


class Probe:
    def __init__(self, world):
        self.world = world
        self.tenant = world.tenant_id
        self.repository = world.modules["M12"].repository
        self.revenue = world.service("M12", "revenue")
        self.ownership = world.service("M12", "ownership")
        self.conversions = world.service("M12", "conversions")
        schema = yaml.safe_load((ROOT / "api/openapi.yaml").read_text(encoding="utf-8"))
        self.validator = Draft202012Validator(schema, format_checker=FormatChecker())
        self.reads = {}
        # Observe only the synthetic ports. Forward every call including failures.
        self.observe(self.revenue, "eligible_recognitions")
        self.observe(self.ownership, "cohort")
        self.observe(self.conversions, "assisted_conversion")

    def observe(self, port, method):
        original = getattr(port, method)

        def traced(*args, **kwargs):
            record = {}
            self.reads.setdefault(method, []).append(record)
            if method == "eligible_recognitions":
                record["filters"] = kwargs
            elif method == "cohort":
                record["as_of"] = args[2]
            elif method == "assisted_conversion":
                record["recognition_id"] = args[1]
            result = original(*args, **kwargs)
            if method == "eligible_recognitions":
                record["rows"] = [vars(row) for row in result]
            else:
                record["value"] = vars(result) if result else None
            return result

        setattr(port, method, traced)

    def inject(self, change):
        # Both recognitions occurred before the fixed cutoff. R2 becomes known later.
        self.revenue.failure_mode = "timeout" if change == "timeout" else None
        if change in {"seed", "add-revenue"}:
            n = 1 if change == "seed" else 2
            self.revenue.add_recognition(self.tenant, RecognitionFact(
                uid(n), uid(10 + n), uid(20), datetime(2026, 1, 14 + n, tzinfo=timezone.utc),
                Decimal("10000" if n == 1 else "2000"), "TWD",
            ))
        if change in {"seed", "reattribute", "restore"}:
            revision = int(change == "reattribute")
            self.ownership.set(self.tenant, CohortFact(
                uid(20), 2, True, uid(30 + revision), uid(40 + revision),
            ))
            # Approved conversion evidence is distinct from maintenance ownership.
            self.conversions.set(self.tenant, uid(1), ConversionFact(
                uid(50 + revision), uid(60 + revision), True,
            ))

    def event_count(self):
        return sum(e["event_type"].startswith("commission.") for e in self.world.events)

    def check_schema(self, name, body):
        schema = self.validator.evolve(schema={"$ref": f"#/components/schemas/{name}"})
        if not schema.is_valid(body):
            raise ValueError(f"Unexpected {name} wire format")

    def request(self, client, message):
        method, path = message["method"], message["path"]
        if method == "POST" and path in {POLICY, PREVIEW}:
            body = json.loads(message["body"])
            self.check_schema("CommissionRunRequest" if path == PREVIEW else "CommissionPolicyCreate", body)
        elif method != "GET" or path not in READS:
            raise ValueError("Unexpected App request")
        if path == PREVIEW:
            self.inject(message["change"])
            self.reads = {}
            before = self.repository.snapshot()
            relayed = self.event_count()
        response = client.request(method, path, headers=message["headers"], content=message.get("body"))
        data = response.json()
        wire = {"status": response.status_code, "headers": dict(response.headers), "body": data}
        if method == "GET":
            return {"wire": wire}
        after = self.repository.snapshot()
        if response.status_code == 201:
            self.check_schema("CommissionPreview" if path == PREVIEW else "CommissionPolicy", data)
        policy_id = body["policy_id"] if path == PREVIEW else data.get("id")
        policy = after.policies.get((self.tenant, policy_id))
        evidence = {}
        if policy:
            evidence["policy"] = {
                "policy_version": policy.policy_version, "resource_version": policy.version,
                "state": policy.state, "mode": policy.allocation_interpretation,
                "policy_sha256": policy.content_hash(),
            }
        if path == PREVIEW:
            delta = {key: len(getattr(after, key)) - len(getattr(before, key)) for key in FORMAL}
            delta["relayed_commission_events"] = self.event_count() - relayed
            delta["paid_batches"] = sum(b.paid_at is not None for b in after.payout_batches.values()) - sum(
                b.paid_at is not None for b in before.payout_batches.values()
            )
            evidence.update(
                provider_reads=self.reads, formal_delta=delta,
                audit=[(e.action, e.result) for e in after.audit_events[len(before.audit_events):]],
                receipts=len(after.idempotency) - len(before.idempotency),
            )
        return {"wire": wire, "evidence": evidence}


def encode(value):
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    raise TypeError(f"Unexpected observation type {type(value).__name__}")


def bridge():
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test", synthetic_providers=True))
    if any(m.error_code == "MODULE_DEPENDENCY_MISSING" for m in runtime.module_statuses):
        print("Missing platform module dependency", file=sys.stderr)
        return 2
    # fd 3 is private to the child and its caller. Never log raw identity or HTTP data.
    with os.fdopen(3, "w") as channel, TestClient(create_app(runtime)) as client:
        probe = Probe(existing_world(runtime))
        for line in sys.stdin:
            reply = probe.request(client, json.loads(line))
            print(json.dumps(reply, default=encode), file=channel, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(bridge())

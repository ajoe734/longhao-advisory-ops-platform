"""UC-11-D / UXG-08. Exercise the composed HTTP app without opening a socket."""

from contextlib import contextmanager
from datetime import datetime, timedelta
from itertools import count
import os
from pathlib import Path
import sys
from unittest.mock import patch
from uuid import NAMESPACE_URL, uuid5

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "apps/api/src"), str(ROOT)]

from fastapi.testclient import TestClient

from longhao_platform import synthetic_seed as seed
from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_world import existing_world
from modules.crm.synthetic_sources import OFFERS


SALES = "sales-supervisor"
SERVICE = "service-supervisor"
SOURCES = ("S05", "S06")
STANDARD = OFFERS["standard"]


def fixture_ids(module):
    # Stabilize only upstream fixture UUIDs, never command/decision/assignment IDs.
    sequence = count()
    return lambda: uuid5(NAMESPACE_URL, f"https://synthetic.invalid/ux5/{module}/{next(sequence)}")


@contextmanager
def scenario():
    with patch.dict(os.environ, LONGHAO_M10_STATE_PATH="", LONGHAO_DECISION_SQLITE_PATH=":memory:"):
        runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test", allow_missing_modules=False))
        with TestClient(create_app(runtime)) as client:
            s = seed.Seeder(client, existing_world(runtime))
            with (
                patch.object(seed, "SERVICE_CODE", STANDARD.service_code),
                patch("modules.customer_identity_application.domain.uuid4", fixture_ids("customer")),
                patch("modules.contracts_entitlements.domain.uuid4", fixture_ids("contract")),
            ):
                original = seed.onboard_customer(
                    s, seed.seed_configuration(s), "member-a", "合成標準會員", "0900000002",
                    annual_fee=STANDARD.amount,
                )
            customer = original["customer_id"]
            contract = s.call("contract-operator", "GET", f"/contracts/{original['contract_id']}").body
            entitlement, = s.call("contract-operator", "GET", f"/customers/{customer}/entitlements").body["items"]
            if not (
                contract["state"] == "effective" and entitlement["state"] == "active"
                and entitlement["customer_id"] == customer and entitlement["contract_id"] == original["contract_id"]
                and entitlement["service_code"] == STANDARD.service_code
            ):
                raise ValueError("Expected one active standard entitlement on the effective contract")
            # Both signals are due. Moving the clock between sources would confound order with eligibility.
            now = datetime.fromisoformat(entitlement["valid_until"]) - timedelta(days=20)
            s.service("M10", "service")._clock = lambda: now
            yield s, {
                "customer_id": customer, "contract_id": original["contract_id"],
                "contract_service_id": original["contract_service_id"], "entitlement_id": entitlement["id"],
                "entitlement_version": entitlement["version"], "valid_until": entitlement["valid_until"],
                "as_of": seed.iso(now),
            }


def select(row, *fields):
    return {field: row[field] for field in fields}


def readback(s, subject):
    s.world.tick()
    if s.world.failures or s.world.status()["pending_retries"]:
        raise RuntimeError("Synthetic relay failed or has pending retries")

    def page(actor, path):
        separator = "&" if "?" in path else "?"
        result = s.call(actor, "GET", f"{path}{separator}as_of={subject['as_of']}").body
        if result["next_cursor"] or result["total_estimate"] != len(result["items"]):
            raise ValueError(f"Incomplete readback: {path}")
        return result["items"]

    decisions = {}
    assignments = {}
    for source in SOURCES:
        path = f"/crm/sources/{source}"
        decisions[source] = s.call(SALES, "GET", path).body["decisions"]
        cohorts = s.call(SALES, "GET", path + "/cohorts").body["cohorts"]
        assignments[source] = {
            "assigned": sum(row["assigned"] for row in cohorts),
            "opportunity_ids": [oid for row in cohorts for oid in row["opportunity_ids"]],
            "successes": sum(row["successes"] for row in cohorts),
        }

    opportunities = []
    for item in page(SALES, "/crm/opportunities"):
        detail = s.call(SALES, "GET", f"/crm/opportunities/{item['id']}/source-case").body
        opportunities.append({
            **select(item, "id", "customer_id", "contract_id", "version", "type", "state", "owner_id", "converted_at"),
            **select(detail, "source", "rule_number", "current_contract_id", "current_entitlement_id",
                     "conversion", "conversion_progress", "facilitator_id", "commission_recipient_id"),
        })

    annual = []
    for case in page(SERVICE, "/service-cases?queue=advisory"):
        if case["service_origin"] == "annual_review":
            annual.append({
                **select(case, "id", "version", "customer_id", "linked_contract_id", "contract_service_id",
                         "service_origin", "work_queue", "state", "assignee_id"),
                "fulfillments": len(page(SERVICE, f"/service-cases/{case['id']}/fulfillments")),
            })

    # Supplement the HTTP views with effects that have no list API, including unlinked conversions.
    crm = s.service("M10", "service").repository.snapshot()
    commissions = s.world.modules["M12"].repository.snapshot()
    service = s.world.modules["M13"].repository.snapshot()
    finance = s.world.modules["M14"].repository.snapshot()
    counts = {
        "opportunities": len(opportunities), "annual_reviews": len(annual),
        "S05_assigned": assignments["S05"]["assigned"], "S06_assigned": assignments["S06"]["assigned"],
        "assignments": len(crm.source_assignments), "generations": len(crm.source_generations),
        "receipts": len(crm.source_signal_receipts), "crm_outbox": len(crm.outbox),
        "service_cases": len(service.cases), "service_outbox": len(service.outbox),
        "conversions": len(crm.conversions),
        "conversion_events": sum(e.event_type == "crm.conversion_decided" for e in crm.outbox.values()),
        "commission_entries": len(page("commission-operator", "/commissions/entries")),
        "commission_runs": len(commissions.runs), "payouts": len(commissions.payout_batches),
        "dispatches": len(service.response_dispatches), "payments": len(finance.payments),
        "refunds": len(finance.refunds),
    }
    return {"counts": counts, "decisions": decisions, "cohorts": assignments,
            "opportunities": opportunities, "annual_reviews": annual}

"""UC-11-D / UXG-08. Exercise the composed HTTP app without opening a socket."""

import argparse
from contextlib import contextmanager
from datetime import datetime, timedelta
from hashlib import sha256
from itertools import count
import json
import os
from pathlib import Path
import subprocess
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
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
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
            crm = s.service("M10", "service")
            crm._clock = lambda: now
            signals = {}
            for source in SOURCES:
                signal, = crm.source_inputs.signals(s.world.tenant_id, source)
                if (signal.customer_id != customer or signal.current_contract_id != original["contract_id"]
                        or signal.current_entitlement_id != entitlement["id"] or signal.occurred_at > now):
                    raise ValueError(f"{source}: expected a due signal on the same contract and entitlement")
                signals[source] = {"id": signal.id, "occurred_at": seed.iso(signal.occurred_at)}
            yield s, {
                "customer_id": customer, "contract_id": original["contract_id"],
                "contract_service_id": original["contract_service_id"], "entitlement_id": entitlement["id"],
                "entitlement_version": entitlement["version"], "valid_until": entitlement["valid_until"],
                "as_of": seed.iso(now), "signals": signals,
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
        "commission_runs": len(commissions.runs), "commission_outbox": len(commissions.outbox),
        "payouts": len(commissions.payout_batches),
        "dispatches": len(service.response_dispatches), "payments": len(finance.payments),
        "refunds": len(finance.refunds),
    }
    return {"counts": counts, "decisions": decisions, "cohorts": assignments,
            "opportunities": opportunities, "annual_reviews": annual}


def command(s, subject, source, key):
    """Freeze the request once, including the rule revision, for byte-identical replay."""
    if source == "M13":
        # Positive control only. Never supply the missing service case in the S06 test.
        actor, path, version = "service-agent", "/service-cases", {}
        body = {
            **select(subject, "customer_id", "contract_id", "contract_service_id"),
            "service_origin": "annual_review", "intake_channel": "web", "category": "contract",
            "subject": "合成年度回顧", "description": "合成履約對照", "priority": "normal",
        }
    else:
        actor = SALES
        path = f"/crm/sources/{source}"
        data = s.call(actor, "GET", path).body
        rule = next(row for row in data["rules"] if row["number"] == data["active_rule"])
        preview, = data["preview"]
        if (data["configuration"] != "synthetic" or preview["customer_id"] != subject["customer_id"]
                or preview["signal_id"] != subject["signals"][source]["id"]):
            raise ValueError(f"{source}: unexpected source or customer")
        version = {
            "rule": select(rule, "number", "revision", "condition", "consent_purpose"),
            "signal_id": preview["signal_id"], "preview": preview["reason"],
            "if_match": f'"{rule["revision"]}"',
        }
        path += "/generations"
        body = {"number": rule["number"]}
    raw = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
    return {
        "actor": actor, "source": source, "path": "/api/v1" + path, "key": key,
        **version, "body": body, "body_sha256": sha256(raw).hexdigest(),
    }, raw


def check_effects(request, response, before, after, delta):
    issues = []
    source = request["source"]
    for field in ("conversions", "conversion_events", "commission_entries", "commission_runs",
                  "commission_outbox", "payouts", "dispatches", "payments", "refunds"):
        if delta[field]:
            issues.append(f"unexpected {field} delta {delta[field]:+d}")
    for opp in after["opportunities"]:
        if (opp["converted_at"] or opp["conversion"] or opp["facilitator_id"] or opp["commission_recipient_id"]
                or opp["state"] == "converted" or any(opp["conversion_progress"].values())):
            issues.append(f"conversion or commission on {opp['id']}")
    if any(group["successes"] for group in after["cohorts"].values()):
        issues.append("assignment counted as a conversion")
    rows = after["decisions"].get(source, [])
    reasons = [row["reason"] for row in rows]
    if source in SOURCES and (
        len(rows) != 1 or response.get("decisions") != rows or rows[0]["signal_id"] != request["signal_id"]
        or rows[0]["source"] != source or rows[0]["rule_number"] != request["rule"]["number"]
        or rows[0]["outcome"] == "converted" or delta["generations"] != 1 or delta["receipts"] != 1
    ):
        issues.append("expected one persisted source decision and receipt matching the submitted signal")
    for other in SOURCES:
        if other != source and before["decisions"][other] != after["decisions"][other]:
            issues.append(f"changed {other} decision while handling {source}")
    if source == "S05":
        if (reasons != ["assigned"] or delta["opportunities"] != 1 or delta["S05_assigned"] != 1
                or delta["assignments"] != 1 or len(after["opportunities"]) != 1):
            issues.append(f"S05 missing independent renewal assignment: {reasons}, "
                          f"opportunities {delta['opportunities']:+d}, S05 assigned {delta['S05_assigned']:+d}")
        else:
            opp, = after["opportunities"]
            decision, = rows
            if (opp["source"] != "S05" or opp["type"] != "renewal" or opp["state"] != "open"
                    or opp["id"] != decision["opportunity_id"] or not decision["owner_id"]
                    or opp["owner_id"] != decision["owner_id"]
                    or after["cohorts"]["S05"]["opportunity_ids"] != [opp["id"]]):
                issues.append("S05 renewal, owner and assignment cohort disagree")
        if after["annual_reviews"] != before["annual_reviews"] or delta["S06_assigned"]:
            issues.append("S05 changed the annual review or S06 assignment")
    else:
        if delta["annual_reviews"] != 1 or len(after["annual_reviews"]) != 1:
            issues.append(f"expected one independent annual_review, got {delta['annual_reviews']:+d}")
        if (after["opportunities"] != before["opportunities"] or after["cohorts"] != before["cohorts"]
                or delta["assignments"]):
            kinds = [item["type"] for item in after["opportunities"]]
            issues.append(f"annual review changed sales work: {kinds}, assignments {delta['assignments']:+d}")
        if source == "M13" and [case["id"] for case in after["annual_reviews"]] != [response.get("id")]:
            issues.append("M13 control case not found in the advisory queue")
        if source == "S06" and any(
            row["opportunity_id"] or row["owner_id"] or row["reason"] in {"assigned", "duplicate_open_opportunity"}
            for row in rows
        ):
            issues.append(f"S06 treated as a sales opportunity: {reasons}")
    return issues


def check_subject(subject, after):
    issues = []
    for opp in after["opportunities"]:
        if (opp["customer_id"] != subject["customer_id"] or opp["contract_id"] != subject["contract_id"]
                or opp["current_contract_id"] != subject["contract_id"]
                or opp["current_entitlement_id"] != subject["entitlement_id"]):
            issues.append("opportunity linked to a different customer, contract or entitlement")
    for case in after["annual_reviews"]:
        if (case["customer_id"] != subject["customer_id"] or case["linked_contract_id"] != subject["contract_id"]
                or case["contract_service_id"] not in (None, subject["contract_service_id"])
                or case["work_queue"] != "advisory" or case["state"] in {"resolved", "closed"}
                or case["fulfillments"]):
            issues.append("annual review has the wrong subject, queue or completion state")
    return issues


def run(order):
    steps = []
    with scenario() as (s, subject):
        baseline = before = readback(s, subject)
        if any(value for name, value in baseline["counts"].items() if name != "payments"):
            raise ValueError("Nonempty baseline before source generation")
        for source in order:
            request, raw = command(s, subject, source, f"ux5-{order[0]}-{order[1]}-{source}")
            headers = {"Authorization": PERSONAS_BY_KEY[request["actor"]].authorization,
                       "Idempotency-Key": request["key"], "Content-Type": "application/json"}
            if source in SOURCES:
                headers["If-Match"] = request["if_match"]
            for replay in (False, True):
                result = s.client.post(request["path"], content=raw, headers=headers)
                after = readback(s, subject)
                delta = {k: v - before["counts"][k] for k, v in after["counts"].items()}
                response = result.json()
                receipt = {"status": result.status_code, "etag": result.headers.get("ETag"),
                           "response_sha256": sha256(result.content).hexdigest()}
                marker = result.headers.get("Idempotency-Replayed")
                issues = check_subject(subject, after)
                if result.status_code != 201 or marker != str(replay).lower():
                    issues.append(f"unexpected HTTP {result.status_code} or replay marker {marker}")
                # M10 returns the rule revision on both calls. M13's create replay has no aggregate version.
                if source in SOURCES and receipt["etag"] != request["if_match"]:
                    issues.append("generation ETag differs from the submitted rule revision")
                if replay:
                    if receipt["response_sha256"] != steps[-1]["receipt"]["response_sha256"] or after != before:
                        issues.append("original-key replay changed the receipt or persisted state")
                else:
                    issues.extend(check_effects(request, response, before, after, delta))
                steps.append({"request": request, "replay": replay, "idempotency_replayed": marker,
                              "receipt": receipt, "delta": delta, "readback": after, "issues": issues})
                before = after
        return {"order": order, "subject": subject, "baseline": baseline, "steps": steps}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--control", action="store_true", help="S05 plus a direct M13 annual case, without S06")
    args = parser.parse_args()
    orders = [("S05", "M13")] if args.control else [SOURCES, SOURCES[::-1]]
    report = {"mode": "control" if args.control else "UC-11-D",
              "git_head": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
              "runs": [], "errors": []}
    for order in orders:
        try:
            report["runs"].append(run(order))
        except Exception as exc:
            report["errors"].append(f"{order}: {type(exc).__name__}: {exc}")
    identities = {tuple(run["subject"][k] for k in ("customer_id", "contract_id", "entitlement_id"))
                  for run in report["runs"]}
    if len(identities) > 1:
        report["errors"].append("Fixture identity differed across orders")
    steps = [step for run in report["runs"] for step in run["steps"]]
    report["post_count"] = len(steps)
    report["failed_steps"] = sum(bool(step["issues"]) for step in steps)
    report["exit_code"] = 2 if report["errors"] else int(bool(report["failed_steps"]))
    print(json.dumps(report, ensure_ascii=False, indent=2))
    for step in steps:
        for issue in step["issues"]:
            print(f"FAIL {step['request']['key']} replay={step['replay']} {issue}", file=sys.stderr)
    for error in report["errors"]:
        print(f"ERROR {error}", file=sys.stderr)
    return report["exit_code"]


if __name__ == "__main__":
    sys.exit(main())

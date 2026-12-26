"""UX5-ATTRIBUTION-DEV-15: M11 lifecycle tests for G03(b), G21, G22, G23, G24, and G25 regression.

Uses only synthetic identities, fake ports, fixed clocks, and InMemoryRepository
(no PostgreSQL connection). Seven-day lapse threshold is the existing synthetic
test configuration, NOT an approved production policy.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
from threading import Barrier
from uuid import uuid4

from jsonschema import Draft202012Validator, FormatChecker
import pytest
import yaml

from modules.ownership_pool.domain import (
    ActorContext,
    ConflictError,
    DependencyUnavailableError,
    ForbiddenError,
    NotFoundError,
    PreconditionRequiredError,
    StaleVersionError,
    ValidationError,
    wire_time,
)
from modules.ownership_pool.http import M11Controller
from modules.ownership_pool.ports import FakeRestrictionPort, evaluate_restriction

from conftest import (
    HR_EVIDENCE,
    NOW,
    OTHER_TENANT,
    SALES_A,
    SALES_B,
    SUPERVISOR,
    SUPERVISOR_B,
    TENANT,
    contract_effective_envelope,
    current_version,
    seed_customer_with_contract,
    seed_policy,
)

ROOT = Path(__file__).resolve().parents[3]
TAIPEI = timezone(timedelta(hours=8))
SENSITIVE_WORDS = ("aml", "complaint", "refund", "申訴", "客訴", "退款")


def _taipei(dt: datetime) -> str:
    return dt.astimezone(TAIPEI).isoformat(timespec="microseconds")


def _assign(service, supervisor, customer, salesperson, effective_from, expected_version=1, key=None):
    return service.assign_maintenance_owner(
        supervisor,
        customer,
        {"salesperson_id": salesperson, "effective_from": wire_time(effective_from), "reason_code": "assignment"},
        expected_version=expected_version,
        idempotency_key=key or f"assign-{uuid4()}",
    )


def _eval_body(as_of: str, policy_version: str, *, dry_run: bool, customer_ids: list[str] | None = None) -> dict:
    body: dict = {"as_of": as_of, "policy_version": policy_version, "dry_run": dry_run}
    if customer_ids is not None:
        body["customer_ids"] = customer_ids
    return body


def _proposed_evaluation_schema() -> dict:
    """Local contract double matching database/proposals/ux-v5/attribution/pool-evaluation-contract.md."""
    ts = {
        "type": "string",
        "format": "date-time",
        "pattern": r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z$",
    }
    return {
        "type": "object",
        "additionalProperties": False,
        "required": [
            "evaluation_id",
            "policy_version",
            "dry_run",
            "rule_status",
            "evaluated_count",
            "eligible_count",
            "blocked_count",
            "evidence_export_asset_id",
        ],
        "properties": {
            "evaluation_id": {"type": "string", "format": "uuid"},
            "policy_version": {"type": "string", "maxLength": 80},
            "dry_run": {"type": "boolean"},
            "rule_status": {"type": "string", "enum": ["proposed", "approved"]},
            "evaluated_count": {"type": "integer", "minimum": 0},
            "eligible_count": {"type": "integer", "minimum": 0},
            "blocked_count": {"type": "integer", "minimum": 0},
            "evidence_export_asset_id": {"type": "string", "format": "uuid"},
            "candidates": {
                "type": "array",
                "maxItems": 1000,
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": [
                        "customer_id",
                        "outcome",
                        "reason",
                        "all_paid_services_lapsed",
                        "lapse_started_at",
                    ],
                    "properties": {
                        "customer_id": {"type": "string", "format": "uuid"},
                        "outcome": {
                            "type": "string",
                            "enum": ["eligible", "ineligible", "blocked", "not_applicable"],
                        },
                        "reason": {
                            "type": "string",
                            "enum": [
                                "all_paid_services_lapsed",
                                "active_paid_service_present",
                                "lapse_window_not_elapsed",
                                "compliance_hold",
                                "restriction_status_unknown",
                                "no_known_paid_service",
                                "unknown",
                            ],
                        },
                        "all_paid_services_lapsed": {"anyOf": [{"type": "boolean"}, {"type": "null"}]},
                        "lapse_started_at": {"anyOf": [ts, {"type": "null"}]},
                    },
                },
            },
        },
    }


def _assert_neutral(payload) -> None:
    text = json.dumps(payload, ensure_ascii=False).lower()
    for word in SENSITIVE_WORDS:
        assert word not in text, f"unexpected sensitive word {word!r} leaked in {text}"


# ============================================================ G03(b): retroactive departure


def test_g03b_late_departure_closes_active_assignments_preserves_history_and_revokes(
    m11, supervisor, hr_operator, sales_a, sales_b
):
    service, clock = m11["service"], m11["clock"]
    seed_policy(service, supervisor)
    c1, c2 = str(uuid4()), str(uuid4())
    seed_customer_with_contract(m11["consumer"], c1, str(uuid4()), starts_at=NOW - timedelta(days=40), ends_at=NOW - timedelta(days=10))
    seed_customer_with_contract(m11["consumer"], c2, str(uuid4()), starts_at=NOW, ends_at=NOW + timedelta(days=365))
    a1 = _assign(service, supervisor, c1, SALES_A, NOW, current_version(m11, c1))
    a2 = _assign(service, supervisor, c2, SALES_A, NOW, current_version(m11, c2))

    # Departure effective_at is 1 hour BEFORE valid_from (submitted using equivalent Taipei +08:00 timestamp).
    effective_at = NOW - timedelta(hours=1)
    departure_body = {
        "employee_id": SALES_A,
        "effective_at": _taipei(effective_at),
        "hr_evidence_asset_id": HR_EVIDENCE,
        "reason_code": "resignation",
    }
    key = "dep-retro-001"
    receipt = service.record_employee_departure(hr_operator, departure_body, idempotency_key=key)
    assert receipt.status == 202
    assert receipt.data["assignments_closed"] == 2
    assert receipt.data["pool_entries_created"] == 2
    assert receipt.data["effective_at"] == wire_time(effective_at)

    # Same-key replay returns exact original receipt with zero additional side effects.
    before_replay = m11["repository"].snapshot()
    replay = service.record_employee_departure(hr_operator, departure_body, idempotency_key=key)
    assert replay.idempotency_replayed is True
    assert replay.data == receipt.data
    after_replay = m11["repository"].snapshot()
    assert len(after_replay.outbox) == len(before_replay.outbox)
    assert len(after_replay.pool_entries) == len(before_replay.pool_entries)

    # Same-key different payload conflicts (409).
    with pytest.raises(ConflictError) as conflict:
        service.record_employee_departure(
            hr_operator, {**departure_body, "reason_code": "termination"}, idempotency_key=key
        )
    assert conflict.value.code == "idempotency_conflict"

    # Historical valid_from preserved; intervals closed at max(now, valid_from) without inversion.
    snap = after_replay
    for aid, cid in ((a1.data["id"], c1), (a2.data["id"], c2)):
        closed = snap.assignments[(TENANT, aid)]
        assert closed.valid_from == NOW
        assert closed.valid_until == NOW
        assert closed.end_state == "departure"
        current_id = snap.current_assignment[(TENANT, cid)]
        assert snap.assignments[(TENANT, current_id)].owner_type == "company_pool"
        entry = next(e for e in snap.pool_entries.values() if e.assignment_id == current_id)
        assert entry.evaluation_snapshot["departure_effective_at"] == wire_time(effective_at)
        assert entry.entered_at == NOW

    # Outbox carries authoritative HR effective_at on ownership.employee_departed.
    dep_event = next(e for e in snap.outbox.values() if e.event_id == receipt.data["access_revocation_event_id"])
    assert dep_event.event_type == "ownership.employee_departed"
    assert dep_event.payload["effective_at"] == wire_time(effective_at)

    # Departed actor is immediately revoked (403 actor_departed) and cannot receive new assignments (422).
    entry_c1 = next(e for e in snap.pool_entries.values() if e.customer_id == c1 and e.entry_reason == "employee_departure")
    with pytest.raises(ForbiddenError) as claim_err:
        service.claim_pool_customer(
            sales_a,
            entry_c1.id,
            {"salesperson_id": SALES_A, "first_contact_due_at": wire_time(NOW + timedelta(days=1)), "reason_code": "pool_claim"},
            expected_version=entry_c1.version,
            idempotency_key="dep-revoked-claim-001",
        )
    assert claim_err.value.code == "actor_departed"

    with pytest.raises(ValidationError) as assign_err:
        _assign(service, supervisor, c1, SALES_A, NOW, current_version(m11, c1), key="dep-revoked-assign-001")
    assert assign_err.value.code == "salesperson_departed"

    # Active colleague can still claim safely; exactly one active owner.
    claimed = service.claim_pool_customer(
        sales_b,
        entry_c1.id,
        {"salesperson_id": SALES_B, "first_contact_due_at": wire_time(NOW + timedelta(days=1)), "reason_code": "pool_claim"},
        expected_version=entry_c1.version,
        idempotency_key="dep-colleague-claim-001",
    )
    assert claimed.status == 201
    assert claimed.data["salesperson_id"] == SALES_B
    assert claimed.data["commission_entitlement_granted"] is False
    # Verify clock still consistent.
    assert clock() == NOW


def test_g03b_departure_time_boundary_before_at_after(m11, supervisor, hr_operator, sales_a):
    service, clock = m11["service"], m11["clock"]
    seed_policy(service, supervisor)
    customer = str(uuid4())
    seed_customer_with_contract(m11["consumer"], customer, str(uuid4()), starts_at=NOW, ends_at=NOW + timedelta(days=30))
    entry_id = next(e.id for e in m11["repository"].snapshot().pool_entries.values() if e.customer_id == customer)

    future_effective = NOW + timedelta(hours=2)
    service.record_employee_departure(
        hr_operator,
        {"employee_id": SALES_A, "effective_at": wire_time(future_effective), "hr_evidence_asset_id": HR_EVIDENCE, "reason_code": "resignation"},
        idempotency_key="dep-boundary-001",
    )

    # 1 microsecond before effective_at: still allowed to assign.
    clock.value = future_effective - timedelta(microseconds=1)
    assigned = _assign(service, supervisor, customer, SALES_A, clock(), current_version(m11, customer))
    assert assigned.status == 201

    # Exactly at effective_at: revoked immediately.
    clock.value = future_effective
    with pytest.raises(ValidationError) as err_at:
        _assign(service, supervisor, customer, SALES_A, clock(), assigned.data["version"])
    assert err_at.value.code == "salesperson_departed"

    # After effective_at: revoked.
    clock.value = future_effective + timedelta(seconds=1)
    with pytest.raises(ForbiddenError) as err_after:
        service.claim_pool_customer(
            sales_a,
            entry_id,
            {"salesperson_id": SALES_A, "first_contact_due_at": wire_time(clock() + timedelta(days=1)), "reason_code": "pool_claim"},
            expected_version=1,
            idempotency_key="dep-boundary-claim-001",
        )
    assert err_after.value.code == "actor_departed"


# ============================================================ G21: live future time gate & multi-contract union


@pytest.mark.parametrize(
    "offset_fn,use_taipei",
    [
        (lambda: timedelta(microseconds=1), False),
        (lambda: timedelta(days=400), False),
        (lambda: timedelta(seconds=5), True),
    ],
    ids=["plus-1us", "plus-400d", "taipei-future"],
)
def test_g21_live_evaluation_rejects_future_as_of_and_preserves_active_contract(
    m11, supervisor, ownership_service, offset_fn, use_taipei
):
    service = m11["service"]
    policy_ver = seed_policy(service, supervisor)
    customer = str(uuid4())
    seed_customer_with_contract(m11["consumer"], customer, str(uuid4()), starts_at=NOW - timedelta(days=30), ends_at=NOW + timedelta(days=365))
    assigned = _assign(service, supervisor, customer, SALES_A, NOW, current_version(m11, customer))

    before = m11["repository"].snapshot()
    future_as_of = NOW + offset_fn()
    as_of_str = _taipei(future_as_of) if use_taipei else wire_time(future_as_of)
    key = f"g21-future-{uuid4()}"

    with pytest.raises(ValidationError) as exc:
        service.evaluate_company_pool(
            ownership_service, _eval_body(as_of_str, policy_ver, dry_run=False, customer_ids=[customer]), idempotency_key=key
        )
    assert exc.value.code == "future_as_of_not_allowed"
    assert exc.value.field_name == "as_of"

    after = m11["repository"].snapshot()
    assert after.assignments == before.assignments
    assert after.pool_entries == before.pool_entries
    assert after.outbox == before.outbox
    assert after.idempotency == before.idempotency
    assert after.assignments[(TENANT, assigned.data["id"])].wire_state == "active"

    # Rejection audit recorded.
    last_audit = after.audit_events[-1]
    assert (last_audit.action, last_audit.result, last_audit.reason_code) == (
        "m11.evaluate_company_pool",
        "rejected",
        "future_as_of_not_allowed",
    )

    # Simulation (dry_run=True) IS allowed for future time and creates zero transfers or commission.
    sim = service.evaluate_company_pool(
        ownership_service, _eval_body(as_of_str, policy_ver, dry_run=True, customer_ids=[customer]), idempotency_key=f"sim-{key}"
    )
    assert sim.status == 202
    assert sim.data["dry_run"] is True
    after_sim = m11["repository"].snapshot()
    assert after_sim.assignments == before.assignments
    assert after_sim.pool_entries == before.pool_entries


def test_g21_exact_168h_boundary_timezone_equivalence_and_multi_contract_union(m11, supervisor, ownership_service):
    service, clock = m11["service"], m11["clock"]
    policy_ver = seed_policy(service, supervisor)
    customer = str(uuid4())
    # Monthly expired 10 days ago, annual ends at NOW + 1 day.
    monthly_end = NOW - timedelta(days=10)
    annual_end = NOW + timedelta(days=1)
    seed_customer_with_contract(m11["consumer"], customer, str(uuid4()), starts_at=NOW - timedelta(days=40), ends_at=monthly_end)
    seed_customer_with_contract(m11["consumer"], customer, str(uuid4()), starts_at=NOW - timedelta(days=100), ends_at=annual_end)
    _assign(service, supervisor, customer, SALES_A, NOW, current_version(m11, customer))

    # While annual is active, live eval at exact now (via Taipei +08:00) keeps assignment active.
    res_active = service.evaluate_company_pool(
        ownership_service, _eval_body(_taipei(NOW), policy_ver, dry_run=False, customer_ids=[customer]), idempotency_key="g21-active-now"
    )
    assert res_active.data["eligible_count"] == 0
    assert service.get_pool_evaluation(supervisor, res_active.data["evaluation_id"]).data["candidates"][0]["reason"] == "active_paid_service_present"

    # Advance to 167h59m59s after annual ends: still ineligible.
    clock.value = annual_end + timedelta(hours=168) - timedelta(seconds=1)
    res_before = service.evaluate_company_pool(
        ownership_service, _eval_body(wire_time(clock()), policy_ver, dry_run=False, customer_ids=[customer]), idempotency_key="g21-167-59-59"
    )
    assert res_before.data["eligible_count"] == 0
    assert service.get_pool_evaluation(supervisor, res_before.data["evaluation_id"]).data["candidates"][0]["reason"] == "lapse_window_not_elapsed"

    # Advance to exactly 168h00m00s after annual ends (Taipei equivalent): eligible and released.
    clock.value = annual_end + timedelta(hours=168)
    res_at = service.evaluate_company_pool(
        ownership_service, _eval_body(_taipei(clock()), policy_ver, dry_run=False, customer_ids=[customer]), idempotency_key="g21-168-00-00"
    )
    assert res_at.data["eligible_count"] == 1
    assert service.get_pool_evaluation(supervisor, res_at.data["evaluation_id"]).data["candidates"][0]["reason"] == "all_paid_services_lapsed"
    entry = next(e for e in m11["repository"].snapshot().pool_entries.values() if e.customer_id == customer and e.entry_reason == "paid_service_lapse")
    assert entry.all_paid_services_ended_at == annual_end


# ============================================================ G22: unified approved/effective policy selection


def test_g22_all_entries_select_effective_approved_policy_and_keep_history(
    m11, supervisor, supervisor_b, hr_operator, ownership_service
):
    service, clock, consumer = m11["service"], m11["clock"], m11["consumer"]

    # T0: only draft v1 exists -> consumer skips baseline, release & departure reject, live eval rejects.
    v1_draft = service.propose_policy_version(supervisor, lapse_days=7)
    c_draft = str(uuid4())
    seed_customer_with_contract(consumer, c_draft, str(uuid4()), starts_at=NOW, ends_at=NOW + timedelta(days=30))
    assert not any(e.customer_id == c_draft for e in m11["repository"].snapshot().pool_entries.values())

    assigned_draft = _assign(service, supervisor, c_draft, SALES_A, NOW, 1, key="g22-draft-assign")
    with pytest.raises(ValidationError) as rel_err:
        service.release_maintenance_owner(
            supervisor, assigned_draft.data["id"], {"reason_code": "handoff"}, expected_version=1, idempotency_key="g22-draft-rel"
        )
    assert rel_err.value.code == "pool_policy_not_approved"

    with pytest.raises(ValidationError) as dep_err:
        service.record_employee_departure(
            hr_operator,
            {"employee_id": SALES_A, "effective_at": wire_time(NOW), "hr_evidence_asset_id": HR_EVIDENCE, "reason_code": "resignation"},
            idempotency_key="g22-draft-dep",
        )
    assert dep_err.value.code == "pool_policy_not_approved"

    # T1: approve v1.
    t1 = NOW + timedelta(minutes=10)
    clock.value = t1
    service.approve_policy_version(supervisor_b, v1_draft.data["id"], expected_version=1)

    # T2: propose draft v2 (unapproved). Every entry must still pick v1!
    t2 = t1 + timedelta(minutes=10)
    clock.value = t2
    v2_draft = service.propose_policy_version(supervisor, lapse_days=30)
    assert v2_draft.data["policy_version"] == "company_pool_lapse:2"

    assert service.get_current_company_pool_policy(supervisor).data["policy_version"] == "company_pool_lapse:1"

    released = service.release_maintenance_owner(
        supervisor, assigned_draft.data["id"], {"reason_code": "handoff"}, expected_version=1, idempotency_key="g22-v1-rel"
    )
    assert released.data["policy_version"] == "company_pool_lapse:1"

    c_web = str(uuid4())
    seed_customer_with_contract(consumer, c_web, str(uuid4()), starts_at=t2, ends_at=t2 + timedelta(days=30))
    web_entry = next(e for e in m11["repository"].snapshot().pool_entries.values() if e.customer_id == c_web)
    assert web_entry.policy_version == "company_pool_lapse:1"

    c_dep = str(uuid4())
    seed_customer_with_contract(consumer, c_dep, str(uuid4()), starts_at=t2, ends_at=t2 + timedelta(days=30))
    _assign(service, supervisor, c_dep, SALES_A, t2, current_version(m11, c_dep), key="g22-dep-assign")
    service.record_employee_departure(
        hr_operator,
        {"employee_id": SALES_A, "effective_at": wire_time(t2), "hr_evidence_asset_id": HR_EVIDENCE, "reason_code": "resignation"},
        idempotency_key="g22-v1-dep",
    )
    dep_entry = next(e for e in m11["repository"].snapshot().pool_entries.values() if e.customer_id == c_dep and e.entry_reason == "employee_departure")
    assert dep_entry.policy_version == "company_pool_lapse:1"

    # T3: approve v2 at a future time relative to T2.
    t3 = t2 + timedelta(hours=1)
    clock.value = t3
    service.approve_policy_version(supervisor_b, v2_draft.data["id"], expected_version=1)

    # At T2 (before v2 approved_at), v2 is NOT effective: get_current returns v1, live eval with v2 rejects.
    clock.value = t2 + timedelta(minutes=30)
    assert service.get_current_company_pool_policy(supervisor).data["policy_version"] == "company_pool_lapse:1"
    with pytest.raises(ValidationError) as future_pol_err:
        service.evaluate_company_pool(
            ownership_service,
            _eval_body(wire_time(clock()), "company_pool_lapse:2", dry_run=False, customer_ids=[c_web]),
            idempotency_key="g22-v2-not-effective",
        )
    assert future_pol_err.value.code == "policy_not_approved"

    # At T3 (v2 effective): new baseline cites v2, historical entries still cite v1.
    clock.value = t3
    assert service.get_current_company_pool_policy(supervisor).data["policy_version"] == "company_pool_lapse:2"
    c_new = str(uuid4())
    seed_customer_with_contract(consumer, c_new, str(uuid4()), starts_at=t3, ends_at=t3 + timedelta(days=30))
    snap = m11["repository"].snapshot()
    assert next(e for e in snap.pool_entries.values() if e.customer_id == c_new).policy_version == "company_pool_lapse:2"
    assert snap.pool_entries[(TENANT, released.data["id"])].policy_version == "company_pool_lapse:1"
    assert snap.pool_entries[(TENANT, web_entry.id)].policy_version == "company_pool_lapse:1"
    assert snap.pool_entries[(TENANT, dep_entry.id)].policy_version == "company_pool_lapse:1"


# ============================================================ G23: simulation candidates & contract double


def test_g23_simulation_candidates_and_contract_compatibility(
    m11, supervisor, sales_a, other_tenant_supervisor, ownership_service
):
    service, restriction = m11["service"], m11["restriction"]
    draft_ver = seed_policy(service, supervisor, approve=False)
    c_elig, c_active, c_short, c_hold, c_unknown, c_none = (str(uuid4()) for _ in range(6))

    seed_customer_with_contract(m11["consumer"], c_elig, str(uuid4()), starts_at=NOW - timedelta(days=40), ends_at=NOW - timedelta(days=10))
    seed_customer_with_contract(m11["consumer"], c_active, str(uuid4()), starts_at=NOW - timedelta(days=40), ends_at=NOW + timedelta(days=30))
    seed_customer_with_contract(m11["consumer"], c_short, str(uuid4()), starts_at=NOW - timedelta(days=40), ends_at=NOW - timedelta(days=2))
    seed_customer_with_contract(m11["consumer"], c_hold, str(uuid4()), starts_at=NOW - timedelta(days=40), ends_at=NOW - timedelta(days=10))
    seed_customer_with_contract(m11["consumer"], c_unknown, str(uuid4()), starts_at=NOW - timedelta(days=40), ends_at=NOW - timedelta(days=10))

    restriction.restrict(TENANT, c_hold, source="complaint")
    restriction.fail_for(TENANT, c_unknown, TimeoutError("downstream timeout"))

    controller = M11Controller(service)
    before = m11["repository"].snapshot()
    http_res = controller.handle(
        "evaluate_company_pool",
        ownership_service,
        body=_eval_body(
            wire_time(NOW),
            draft_ver,
            dry_run=True,
            customer_ids=[c_elig, c_active, c_short, c_hold, c_unknown, c_none],
        ),
        headers={"Idempotency-Key": "g23-sim-001"},
    )
    assert http_res.status == 202
    assert http_res.body["rule_status"] == "proposed"
    assert http_res.body["dry_run"] is True
    assert "candidates" not in http_res.body

    # 1) Published POST wire response stays 100% compliant with api/openapi.yaml (additionalProperties: false).
    spec = yaml.safe_load((ROOT / "api" / "openapi.yaml").read_text(encoding="utf-8"))
    published_validator = Draft202012Validator(
        {"$ref": "#/components/schemas/PoolEvaluationResult", "components": spec["components"]},
        format_checker=FormatChecker(),
    )
    assert list(published_validator.iter_errors(http_res.body)) == []

    # 2) Proposed contract double validates get_pool_evaluation output with candidates & neutral reasons.
    detail = service.get_pool_evaluation(supervisor, http_res.body["evaluation_id"])
    assert detail.status == 200
    proposed_validator = Draft202012Validator(_proposed_evaluation_schema(), format_checker=FormatChecker())
    assert list(proposed_validator.iter_errors(detail.data)) == []
    _assert_neutral(detail.data)

    by_customer = {row["customer_id"]: (row["outcome"], row["reason"]) for row in detail.data["candidates"]}
    assert by_customer == {
        c_elig: ("eligible", "all_paid_services_lapsed"),
        c_active: ("ineligible", "active_paid_service_present"),
        c_short: ("ineligible", "lapse_window_not_elapsed"),
        c_hold: ("blocked", "compliance_hold"),
        c_unknown: ("blocked", "restriction_status_unknown"),
        c_none: ("not_applicable", "no_known_paid_service"),
    }

    # Zero ownership transfers or pool entries created by simulation.
    after = m11["repository"].snapshot()
    assert after.assignments == before.assignments
    assert after.pool_entries == before.pool_entries

    # 3) Authorization & cross-tenant isolation on get_pool_evaluation.
    with pytest.raises(ForbiddenError):
        service.get_pool_evaluation(sales_a, http_res.body["evaluation_id"])
    with pytest.raises(NotFoundError):
        service.get_pool_evaluation(other_tenant_supervisor, http_res.body["evaluation_id"])


# ============================================================ G24: neutral restriction port, fail-closed & recovery


def test_g24_multi_source_holds_fail_closed_and_recovery(
    m11, supervisor, sales_a, sales_b, ownership_service
):
    service, restriction, consumer = m11["service"], m11["restriction"], m11["consumer"]
    policy_ver = seed_policy(service, supervisor)
    customer = str(uuid4())

    # Restricted BEFORE baseline event arrives: created as suppressed neutrally.
    restriction.restrict(TENANT, customer, source="complaint")
    restriction.restrict(TENANT, customer, source="refund")
    seed_customer_with_contract(consumer, customer, str(uuid4()), starts_at=NOW - timedelta(days=40), ends_at=NOW - timedelta(days=10))

    snap = m11["repository"].snapshot()
    entry = next(e for e in snap.pool_entries.values() if e.customer_id == customer)
    assert (entry.state, entry.suppressed_reason) == ("suppressed", "compliance_hold")

    # Clearing only one hold keeps customer restricted.
    restriction.clear(TENANT, customer, source="complaint")
    shown = next(r for r in service.list_company_pool(sales_a).data["items"] if r["id"] == entry.id)
    assert (shown["state"], shown["allowed_actions"]) == ("suppressed", [])
    _assert_neutral(shown)

    # Provider failure -> fail-closed across evaluate, list, claim (503 retryable), and lookup_claim_receipt (unknown).
    restriction.fail_for(TENANT, customer, RuntimeError("complaint source down"))
    assert evaluate_restriction(restriction, TENANT, customer) == "unknown"

    eval_fail = service.evaluate_company_pool(
        ownership_service, _eval_body(wire_time(NOW), policy_ver, dry_run=True, customer_ids=[customer]), idempotency_key="g24-eval-fail"
    )
    assert eval_fail.data["blocked_count"] == 1
    assert service.get_pool_evaluation(supervisor, eval_fail.data["evaluation_id"]).data["candidates"][0]["reason"] == "restriction_status_unknown"

    listed_fail = next(r for r in service.list_company_pool(sales_a).data["items"] if r["id"] == entry.id)
    assert (listed_fail["state"], listed_fail["allowed_actions"]) == ("suppressed", [])

    before_claim = m11["repository"].snapshot()
    with pytest.raises(DependencyUnavailableError) as claim_503:
        service.claim_pool_customer(
            sales_a,
            entry.id,
            {"salesperson_id": SALES_A, "first_contact_due_at": wire_time(NOW + timedelta(days=1)), "reason_code": "pool_claim"},
            expected_version=entry.version,
            idempotency_key="g24-claim-503",
        )
    assert claim_503.value.status == 503
    assert claim_503.value.code == "restriction_unavailable"
    assert claim_503.value.retryable is True
    assert m11["repository"].snapshot().assignments == before_claim.assignments

    # Invalid non-boolean return also fails closed.
    restriction.clear_failure(TENANT, customer)
    restriction.return_invalid(TENANT, customer, None)
    assert evaluate_restriction(restriction, TENANT, customer) == "unknown"
    with pytest.raises(DependencyUnavailableError) as claim_none:
        service.claim_pool_customer(
            sales_a,
            entry.id,
            {"salesperson_id": SALES_A, "first_contact_due_at": wire_time(NOW + timedelta(days=1)), "reason_code": "pool_claim"},
            expected_version=entry.version,
            idempotency_key="g24-claim-none",
        )
    assert claim_none.value.code == "restriction_unavailable"

    # Still restricted after outage clears (refund hold remains).
    restriction.clear_failure(TENANT, customer)
    with pytest.raises(ConflictError) as still_held:
        service.claim_pool_customer(
            sales_a,
            entry.id,
            {"salesperson_id": SALES_A, "first_contact_due_at": wire_time(NOW + timedelta(days=1)), "reason_code": "pool_claim"},
            expected_version=entry.version,
            idempotency_key="g24-claim-held",
        )
    assert still_held.value.code == "pool_entry_not_available"
    _assert_neutral(still_held.value.detail)

    # Clear all holds -> entry recovers to available and can be claimed once (no stale suppressed_reason).
    restriction.clear(TENANT, customer)
    recovered = next(r for r in service.list_company_pool(sales_a).data["items"] if r["id"] == entry.id)
    assert (recovered["state"], recovered["allowed_actions"]) == ("available", ["claim_pool_customer"])

    raw = json.dumps({
        "salesperson_id": SALES_A,
        "first_contact_due_at": wire_time(NOW + timedelta(days=1)),
        "reason_code": "pool_claim",
    }).encode("utf-8")
    claimed = service.claim_pool_customer(
        sales_a,
        entry.id,
        json.loads(raw),
        expected_version=entry.version,
        idempotency_key="g24-claim-recover",
        raw_body=raw,
    )
    assert claimed.status == 201
    assert m11["repository"].snapshot().pool_entries[(TENANT, entry.id)].suppressed_reason is None

    # lookup_claim_receipt fails closed to "unknown" during restriction outage.
    restriction.fail_for(TENANT, customer, RuntimeError("down"))
    receipt_unknown = service.lookup_claim_receipt(
        sales_a,
        entry.id,
        customer_id=customer,
        idempotency_key="g24-claim-recover",
        expected_version=entry.version,
        raw_body_sha256=sha256(raw).hexdigest(),
    )
    assert receipt_unknown.data == {"kind": "unknown"}

    # Competing colleague after recovery gets stale_version (412) and never creates a second active owner.
    restriction.clear_failure(TENANT, customer)
    with pytest.raises(StaleVersionError):
        service.claim_pool_customer(
            sales_b,
            entry.id,
            {"salesperson_id": SALES_B, "first_contact_due_at": wire_time(NOW + timedelta(days=1)), "reason_code": "pool_claim"},
            expected_version=entry.version,
            idempotency_key="g24-claim-loser",
        )


def test_g24_concurrent_claim_race_and_cross_tenant_isolation(
    m11, supervisor, sales_a, sales_b, other_tenant_sales
):
    service = m11["service"]
    seed_policy(service, supervisor)
    customer = str(uuid4())
    seed_customer_with_contract(m11["consumer"], customer, str(uuid4()), starts_at=NOW, ends_at=NOW + timedelta(days=30))
    entry = next(e for e in m11["repository"].snapshot().pool_entries.values() if e.customer_id == customer)

    # Cross-tenant isolation & missing If-Match precondition check.
    with pytest.raises(NotFoundError):
        service.claim_pool_customer(
            other_tenant_sales,
            entry.id,
            {"salesperson_id": other_tenant_sales.actor_id, "first_contact_due_at": wire_time(NOW + timedelta(days=1)), "reason_code": "pool_claim"},
            expected_version=entry.version,
            idempotency_key="xtenant-claim-001",
        )
    with pytest.raises(PreconditionRequiredError):
        service.claim_pool_customer(
            sales_a,
            entry.id,
            {"salesperson_id": SALES_A, "first_contact_due_at": wire_time(NOW + timedelta(days=1)), "reason_code": "pool_claim"},
            expected_version=None,
            idempotency_key="missing-etag-001",
        )

    # Concurrent claim race: exactly one wins, one gets 412, single active assignment.
    barrier = Barrier(2)

    def attempt(actor):
        barrier.wait()
        try:
            return service.claim_pool_customer(
                actor,
                entry.id,
                {"salesperson_id": actor.actor_id, "first_contact_due_at": wire_time(NOW + timedelta(days=1)), "reason_code": "pool_claim"},
                expected_version=entry.version,
                idempotency_key=f"race-{actor.actor_id}",
            )
        except Exception as exc:
            return exc

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(attempt, (sales_a, sales_b)))
    winners = [r for r in results if not isinstance(r, Exception)]
    losers = [r for r in results if isinstance(r, Exception)]
    assert len(winners) == 1 and winners[0].status == 201
    assert len(losers) == 1 and isinstance(losers[0], StaleVersionError)
    active = [a for a in m11["repository"].snapshot().assignments.values() if a.customer_id == customer and a.valid_until is None]
    assert len(active) == 1
    assert active[0].owner_actor_id == winners[0].data["salesperson_id"]


# ============================================================ G25 regression: resumed service + restriction clear


def test_g25_regression_clearing_restriction_never_reopens_lapse_entry_with_active_service(
    m11, supervisor, sales_a, ownership_service
):
    service, restriction, clock = m11["service"], m11["restriction"], m11["clock"]
    policy_ver = seed_policy(service, supervisor)
    customer = str(uuid4())
    seed_customer_with_contract(m11["consumer"], customer, str(uuid4()), starts_at=NOW - timedelta(days=40), ends_at=NOW - timedelta(days=10))
    _assign(service, supervisor, customer, SALES_A, NOW, current_version(m11, customer))

    # Formally release into pool via paid_service_lapse.
    eval_res = service.evaluate_company_pool(
        ownership_service, _eval_body(wire_time(NOW), policy_ver, dry_run=False, customer_ids=[customer]), idempotency_key="g25-reg-eval"
    )
    assert eval_res.data["eligible_count"] == 1
    entry = next(e for e in m11["repository"].snapshot().pool_entries.values() if e.customer_id == customer and e.entry_reason == "paid_service_lapse")

    # Service resumes AND customer is temporarily restricted.
    resumed_end = NOW + timedelta(days=60)
    seed_customer_with_contract(m11["consumer"], customer, str(uuid4()), starts_at=NOW, ends_at=resumed_end)
    restriction.restrict(TENANT, customer)
    assert next(r for r in service.list_company_pool(sales_a).data["items"] if r["id"] == entry.id)["state"] == "suppressed"

    # Clearing the restriction does NOT reopen claim while paid service is active.
    restriction.clear(TENANT, customer)
    shown = next(r for r in service.list_company_pool(sales_a).data["items"] if r["id"] == entry.id)
    assert (shown["state"], shown["allowed_actions"]) == ("suppressed", [])
    with pytest.raises(ConflictError) as err:
        service.claim_pool_customer(
            sales_a,
            entry.id,
            {"salesperson_id": SALES_A, "first_contact_due_at": wire_time(NOW + timedelta(days=1)), "reason_code": "pool_claim"},
            expected_version=entry.version,
            idempotency_key="g25-reg-claim-active",
        )
    assert err.value.code == "pool_entry_not_available"

    # Once resumed service ends, the entry becomes claimable again.
    clock.value = resumed_end
    shown_after = next(r for r in service.list_company_pool(sales_a).data["items"] if r["id"] == entry.id)
    assert (shown_after["state"], shown_after["allowed_actions"]) == ("available", ["claim_pool_customer"])

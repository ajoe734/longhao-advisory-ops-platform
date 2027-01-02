"""REQ-M12-010: synthetic finance inputs through the preview and worker paths."""
from dataclasses import replace
from decimal import Decimal
from itertools import product
from uuid import uuid4

import pytest

from conftest import (
    SALES_A, TENANT, approve_policy, create_policy, entries_for_run, policy_body,
    run_jobs, run_request, seed_cohort, seed_conversion, seed_recognition,
)
from modules.commissions.calculation import compute_split
from modules.commissions.domain import ValidationError
from modules.commissions.http import M12Controller
from modules.commissions.ports import CohortFact, ConversionFact, RecognitionFact


def _recognition(m12, amount, *, assisted=True, year=1):
    customer, recognition = str(uuid4()), str(uuid4())
    seed_recognition(m12, recognition_id=recognition, contract_id=str(uuid4()),
                     customer_id=customer, amount=amount)
    seed_cohort(m12, customer_id=customer, customer_year=year)
    if assisted:
        seed_conversion(m12, recognition_id=recognition, conversion_id=str(uuid4()), salesperson_id=SALES_A)
    return recognition


@pytest.mark.parametrize("mode", ["ROUND_HALF_UP", "ROUND_HALF_EVEN"])
@pytest.mark.parametrize("decay", ["marketing_decay_only", "whole_pool_decay"])
@pytest.mark.parametrize("basis, rate, scale, expected", [
    ("563", "0.15", 2, ("84.45", "25.34", "59.11")),
    ("100.50", "0.10", 2, ("10.05", "3.02", "7.03")),
    ("50", "0.10", 0, ("5", "2", "3")),
])
def test_rounding_preview_and_run_agree_on_each_line(m12, operator, approver, mode, decay, basis, rate, scale, expected):
    service = m12["service"]
    controller = M12Controller(service)
    body = policy_body(base_pool_rate=rate, allocation_interpretation=decay)
    body.update(rounding_mode=mode, rounding_scale=scale)
    draft = service.create_commission_policy(operator, body, idempotency_key="rounding-draft").data
    policy = approve_policy(service, approver, draft, "rounding-approve", approved_base_pool_rate=rate)
    affected = _recognition(m12, basis)
    organic = _recognition(m12, "200", assisted=False, year=2)
    normal = _recognition(m12, "200")
    request = run_request(policy["id"], [affected, organic, normal])

    def post(operation, key):
        return controller.handle(operation, operator, body=request, headers={"Idempotency-Key": key})

    preview = post("preview_commissions", "rounding-preview")
    assert preview.status == 201, preview.body
    assert preview.body["live_payable"] is False
    assert preview.body["unapproved_assumptions"] == ["rounding_remainder:taken_from_sales"]
    assert post("preview_commissions", "rounding-preview").body == preview.body
    assert post("preview_commissions", "rounding-recompute").body["lines"] == preview.body["lines"]
    before = m12["repository"].snapshot()
    assert not any((before.runs, before.entries, before.jobs, before.outbox, before.payout_batches, before.payout_lines))
    lines = {line["recognition_id"]: line for line in preview.body["lines"]}
    assert set(lines) == {affected, organic, normal}
    assert tuple(lines[affected][field]["amount"] for field in ("base_pool", "marketing_award", "sales_award")) == expected
    assert lines[affected]["company_retained"]["amount"] == "0"
    assert lines[organic]["sales_award"]["amount"] == "0"
    assert Decimal(lines[organic]["company_retained"]["amount"]) == Decimal("100") * Decimal(rate)
    assert Decimal(lines[normal]["sales_award"]["amount"]) == Decimal("140") * Decimal(rate)
    for rid, line in lines.items():
        amounts = [Decimal(line[k]["amount"]) for k in ("marketing_award", "sales_award", "company_retained")]
        assert min(amounts) >= 0 and sum(amounts) == Decimal(line["base_pool"]["amount"])
        assert ("rounding:fallback_sales_remainder" in line["rule_trace_codes"]) == (rid == affected)

    created = post("create_commission_run", "rounding-run")
    assert created.status == 202
    run_jobs(m12)
    run_id = created.body["id"]
    result = service.get_commission_run(approver, run_id).data
    assert result["state"] == "calculated" and result["entry_count"] == 9
    assert result["exception_count"] == 1
    assert result["pool_total"] == preview.body["control_total"]
    with pytest.raises(ValidationError) as blocked:
        service.approve_commission_run(
            approver, run_id, {"decision": "approve", "reason_code": "checked"},
            expected_version=result["version"], idempotency_key="mixed-approval",
        )
    assert blocked.value.code == "policy_not_approved"
    entries = entries_for_run(m12, run_id)
    assert len(entries) == 9
    field = {"marketing": "marketing_award", "sales": "sales_award", "company_retained": "company_retained"}
    for entry in entries:
        line = lines[entry["calculation"]["recognition_id"]]
        assert entry["calculation"] == line
        assert entry["amount"] == line[field[entry["recipient_type"]]]
    assert post("create_commission_run", "rounding-run").body == created.body
    assert service.run_calculation_job(TENANT, run_id) == "already_processed"
    assert entries_for_run(m12, run_id) == entries
    after = m12["repository"].snapshot()
    assert len(after.runs) == len(after.outbox) == 1
    assert not after.payout_batches and not after.payout_lines


def test_only_the_run_with_an_unapproved_remainder_blocks_approval_and_payout(
    m12, operator, approver, payroll_operator,
):
    service = m12["service"]
    controller = M12Controller(service)
    policy = approve_policy(service, approver, create_policy(service, operator, "draft-policy"), "approve-policy")

    def calculate(amount):
        request = run_request(policy["id"], [_recognition(m12, amount)])
        run = service.create_commission_run(operator, request, idempotency_key=f"create-run-{amount}").data
        run_jobs(m12)
        return service.get_commission_run(approver, run["id"]).data

    def decide(run, decision):
        return controller.handle(
            "approve_commission_run", approver, path={"run_id": run["id"]},
            body={"decision": decision, "reason_code": "reviewed"},
            headers={"Idempotency-Key": f'{decision}-{run["id"]}', "If-Match": f'"{run["version"]}"'},
        )

    affected = calculate("100.50")
    blocked = decide(affected, "approve")
    assert blocked.status == 422 and blocked.body["code"] == "policy_not_approved"
    assert service.get_commission_run(approver, affected["id"]).data == affected
    payout = controller.handle(
        "create_commission_payout_batch", payroll_operator,
        body={"approved_run_ids": [affected["id"]], "payout_period": "2026-01", "payroll_mapping_version": "v1"},
        headers={"Idempotency-Key": "blocked-payout"},
    )
    assert payout.status == 422 and payout.body["code"] == "run_not_approved"
    state = m12["repository"].snapshot()
    assert len(state.outbox) == 1 and not state.payout_batches and not state.payout_lines
    assert decide(calculate("100"), "approve").body["state"] == "approved"
    assert decide(affected, "reject").body["state"] == "rejected"


def test_comparison_flags_only_the_affected_policy(m12, operator):
    service = m12["service"]
    a = create_policy(service, operator, "policy-original")
    b = create_policy(service, operator, "policy-alternative", base_pool_rate="0.15")
    body = dict(run_request(a["id"], [_recognition(m12, "563")]), compare_policy_id=b["id"])
    response = M12Controller(service).handle(
        "preview_commissions", operator, body=body, headers={"Idempotency-Key": "compare-rounding"},
    )
    assert response.status == 201
    result = response.body
    assert result["live_payable"] is False
    assert result["a"]["unapproved_assumptions"] == []
    assert result["b"]["unapproved_assumptions"] == ["rounding_remainder:taken_from_sales"]
    assert result["b"]["lines"][0]["sales_award"]["amount"] == "59.11"
    assert result["delta"] == {"amount": "28.15", "currency": "TWD"}
    state = m12["repository"].snapshot()
    assert not any((state.runs, state.entries, state.outbox, state.payout_batches))


@pytest.mark.parametrize("share", ["0.70001", "0.8"])
def test_do_not_mask_a_real_overallocation(m12, operator, share):
    draft = create_policy(m12["service"], operator, "invalid-split", base_pool_rate="0.15")
    stored = m12["repository"].snapshot().policies[TENANT, draft["id"]]
    invalid = replace(stored, assisted_sales_share=Decimal(share))
    fact = RecognitionFact("recognition", "contract", "customer", m12["clock"](), Decimal("563"), "TWD")
    cohort = CohortFact("customer", 1, False, None, None)
    with pytest.raises(ValidationError) as error:
        compute_split(fact, cohort, ConversionFact("conversion", SALES_A, True), invalid)
    assert error.value.code == "commission_conservation_violated"


@pytest.mark.parametrize("path", ["preview", "settlement"])
def test_563_at_fifteen_percent(m12, operator, approver, path):
    service = m12["service"]
    draft = create_policy(service, operator, "policy-563", base_pool_rate="0.15")
    policy = approve_policy(service, approver, draft, "approve-563", approved_base_pool_rate="0.15")
    body = run_request(policy["id"], [_recognition(m12, "563")])
    if path == "preview":
        result = service.preview_commissions(operator, body, idempotency_key="preview-563").data
        line = result["lines"][0]
        fields = ("base_pool", "marketing_award", "sales_award", "company_retained")
    else:
        run = service.create_commission_run(operator, body, idempotency_key="settlement-563").data
        assert service.run_calculation_job(TENANT, run["id"]) == "calculated"
        line = service.get_commission_run(approver, run["id"]).data
        fields = ("pool_total", "marketing_total", "sales_total", "company_retained_total")
        assert line["exception_count"] == 1
    assert [line[key]["amount"] for key in fields] == ["84.45", "25.34", "59.11", "0"]


def test_whole_unit_revenue_sweep_matches_ledger_reproduction(m12, operator):
    """Repeat the 48,000 synthetic #589 cases with independently rounded control amounts."""
    draft = create_policy(m12["service"], operator, "ledger-sweep")
    template = m12["repository"].snapshot().policies[TENANT, draft["id"]]
    cohort = CohortFact("customer", 1, False, None, None)
    conversion = ConversionFact("conversion", SALES_A, True)
    adjusted = 0
    for rate, mode, scale, decay in product(
        (Decimal("0.10"), Decimal("0.15")), ("ROUND_HALF_UP", "ROUND_HALF_EVEN"),
        (0, 2), ("marketing_decay_only", "whole_pool_decay"),
    ):
        selected = replace(template, base_pool_rate=rate, rounding_mode=mode, rounding_scale=scale,
                           allocation_interpretation=decay)
        unit = Decimal(1).scaleb(-scale)
        for amount in range(3000):
            fact = RecognitionFact("recognition", "contract", "customer", m12["clock"](), Decimal(amount), "TWD")
            result = compute_split(fact, cohort, conversion, selected)
            pool = (rate * amount).quantize(unit, rounding=mode)
            marketing = (rate * amount * Decimal("0.30")).quantize(unit, rounding=mode)
            sales = (rate * amount * Decimal("0.70")).quantize(unit, rounding=mode)
            excess = max(Decimal(0), marketing + sales - pool)
            assert excess in (0, unit)
            assert result.base_pool == pool and result.marketing_award == marketing
            assert result.sales_award == sales - excess
            shares = result.marketing_award, result.sales_award, result.company_retained
            assert min(shares) >= 0 and sum(shares) == pool
            assert ("rounding:fallback_sales_remainder" in result.trace_codes) == (excess > 0)
            adjusted += excess > 0
    assert adjusted == 7544

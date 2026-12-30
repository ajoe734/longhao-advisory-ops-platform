"""UX5-PRICING-DEV-19: fixed-quote vs. M02 subscription progress term consistency tests.

Covers both formal HTTP query entrypoints:
- GET /api/v1/pricing/quotes/{quote_id}/acceptance
- GET /api/v1/pricing/quotes/{quote_id}

Both must route through QuoteCommands.application() so inconsistent fee, currency,
billing interval, contract/package binding, missing fields, or illegal types preserve
the accepted consent original while reporting pending verification (["unknown"] and
contract_impact="verify_before_action" on acceptance / withdrawn reads).
"""
from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
from uuid import uuid4

import pytest

from modules.pricing.composition import subscription_progress
from modules.pricing.host import WorldApplications
from test_ux5_pricing_subflow_behavior import (
    OPS,
    QUOTES,
    QUOTE_TERMS,
    active,
    case,
    host,
    ok,
    quote_member_service,
    reading,
    untouched,
)
from test_ux5_plan_versions import LIVE, TERMS as PLAN_TERMS
from test_ux5_quote_commands import application_service


ALL_PENDING = [
    "signature",
    "kyc",
    "suitability",
    "business_clearance",
    "company",
    "payment",
    "contract",
]


_UNSET = object()


def _effective_progress(case_obj, *, contract_id: str | None | object = _UNSET, **overrides) -> dict:
    base = {
        "application_id": str(uuid4()),
        "service_selections": [application_service(QUOTE_TERMS)],
        "preceding_contract_id": case_obj.contract,
        "package_version_id": QUOTE_TERMS.package_version_id,
        "fixed_total": {"amount": "1200.00", "currency": "TWD"},
        "billing_interval": "year",
        "customer_signature": {"state": "verified"},
        "company_acceptance": "accepted",
        "checks": {
            "kyc": "passed",
            "suitability": "passed",
            "business_clearance": "passed",
        },
        "payment": {"state": "confirmed"},
        "contract_state": "effective",
        "contract_id": str(uuid4()) if contract_id is _UNSET else contract_id,
    }
    base.update(overrides)
    return base


def _acceptance(case_obj):
    return ok(case_obj.send(OPS, "GET", f"{QUOTES}/{case_obj.id}/acceptance", version=case_obj.version))


def _set_quoted_amount(case_obj, amount: str) -> None:
    quoted = replace(QUOTE_TERMS, amount=amount)
    case_obj.originals.terms["terms-1"] = quoted
    plan = case_obj.originals.service_plan = active(
        case_obj.host,
        replace(
            PLAN_TERMS,
            **{
                name: getattr(quoted, name)
                for name in (
                    "service_code",
                    "service_scope",
                    "package_version_id",
                    "tax_mapping_version",
                    "amount",
                    "relationship",
                )
            },
        ),
    )
    plan.offer(quoted, now=LIVE, availability=reading(plan))


def _delete_nested(progress: dict, path: tuple[str, ...]) -> dict:
    copy = {**progress}
    if len(path) == 1:
        copy.pop(path[0], None)
        return copy
    parent = path[0]
    inner = dict(copy[parent])
    inner.pop(path[1], None)
    copy[parent] = inner
    return copy


# ---------------------------------------------------------------------------
# 1. Real M02 Subscriptions.progress + subscription_progress binding
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("fee", ["36000", "36000.0", "36000.00", "36000.000000"])
def test_real_m02_standard_draft_accepts_legal_equivalent_fixed_fees(host, case, monkeypatch, fee):
    quote_member_service(case, relationship="next_term", amount=fee)
    ok(case.approved().receipt("accepted"))
    saved = case.stored()
    applications = WorldApplications(host.world)
    draft = ok(
        case.send(
            "member-a",
            "POST",
            "/subscriptions/applications",
            {"plan_id": "standard_member", "preceding_contract_id": case.contract},
        ),
        201,
    )
    assert draft["fixed_total"] == {"currency": "TWD", "amount": "36000.00"}
    assert draft["billing_interval"] == "year"
    assert draft["package_version_id"] == case.originals.terms["terms-1"].package_version_id
    bound = {
        (host.world.tenant_id, case.customer, case.opportunity, case.id, case.digest): draft["application_id"]
    }
    monkeypatch.setattr(host.services.quotes, "_progress", subscription_progress(lambda *a: bound.get(a), applications))
    with untouched(host):
        result = _acceptance(case)
        assert result["accepted"] is True
        assert result["application_conditions"] == ALL_PENDING
        assert result["contract_impact"] == "application_review"
        read_body = case.read()
        assert read_body["application_conditions"] == ALL_PENDING
        assert "contract_impact" not in read_body
    assert case.stored() == saved


def test_real_m02_standard_draft_marks_36000_01_mismatch_unknown(host, case, monkeypatch):
    quote_member_service(case, relationship="next_term", amount="36000.01")
    ok(case.approved().receipt("accepted"))
    saved = case.stored()
    applications = WorldApplications(host.world)
    draft = ok(
        case.send(
            "member-a",
            "POST",
            "/subscriptions/applications",
            {"plan_id": "standard_member", "preceding_contract_id": case.contract},
        ),
        201,
    )
    assert draft["fixed_total"] == {"currency": "TWD", "amount": "36000.00"}
    bound = {
        (host.world.tenant_id, case.customer, case.opportunity, case.id, case.digest): draft["application_id"]
    }
    monkeypatch.setattr(host.services.quotes, "_progress", subscription_progress(lambda *a: bound.get(a), applications))
    with untouched(host):
        result = _acceptance(case)
        assert result["accepted"] is True
        assert result["application_conditions"] == ["unknown"]
        assert result["contract_impact"] == "verify_before_action"
        read_body = case.read()
        assert read_body["application_conditions"] == ["unknown"]
        assert "contract_impact" not in read_body
    assert case.stored() == saved


def test_real_m02_progress_rejects_cross_customer_and_mismatched_digest(host, case, monkeypatch):
    quote_member_service(case, relationship="next_term", amount="36000.00")
    ok(case.approved().receipt("accepted"))
    saved = case.stored()
    applications = WorldApplications(host.world)
    draft = ok(
        case.send(
            "member-a",
            "POST",
            "/subscriptions/applications",
            {"plan_id": "standard_member", "preceding_contract_id": case.contract},
        ),
        201,
    )

    # Binding points to a different customer's lookup via M02 progress(..., customer=...)
    def wrong_customer_progress(tenant, app_id, *, customer):
        return applications.progress(tenant, app_id, customer="other-customer")

    class _Wrapped:
        progress = staticmethod(wrong_customer_progress)
        records = applications.records

    bound = {
        (host.world.tenant_id, case.customer, case.opportunity, case.id, case.digest): draft["application_id"]
    }
    monkeypatch.setattr(host.services.quotes, "_progress", subscription_progress(lambda *a: bound.get(a), _Wrapped()))
    with untouched(host):
        result = _acceptance(case)
        assert result["accepted"] is True
        assert result["application_conditions"] == ["unknown"]
        assert result["contract_impact"] == "verify_before_action"
        assert case.read()["application_conditions"] == ["unknown"]

    # Binding exists only for a different quote digest -> treated as no application yet
    other_digest_bound = {
        (host.world.tenant_id, case.customer, case.opportunity, case.id, "0" * 64): draft["application_id"]
    }
    monkeypatch.setattr(
        host.services.quotes,
        "_progress",
        subscription_progress(lambda *a: other_digest_bound.get(a), applications),
    )
    with untouched(host):
        result = _acceptance(case)
        assert result["accepted"] is True
        assert result["application_conditions"] == ["application"]
        assert result["contract_impact"] == "no_application"
        assert case.read()["application_conditions"] == ["application"]
    assert case.stored() == saved


# ---------------------------------------------------------------------------
# 2. Exhaustive HTTP counterexamples against an effective M02 progress payload
# ---------------------------------------------------------------------------


COUNTEREXAMPLES = [
    # Precision / fee mismatches
    pytest.param({"fixed_total": {"amount": "1200.000001", "currency": "TWD"}}, id="fee_plus_1e-6"),
    pytest.param({"fixed_total": {"amount": "1199.999999", "currency": "TWD"}}, id="fee_minus_1e-6"),
    pytest.param({"fixed_total": {"amount": "1200.01", "currency": "TWD"}}, id="fee_plus_0_01"),
    pytest.param({"fixed_total": {"amount": "36000.01", "currency": "TWD"}}, id="fee_36000_01"),
    # Exceeding 6-decimal contract precision
    pytest.param({"fixed_total": {"amount": "1200.0000000", "currency": "TWD"}}, id="precision_7_zeros"),
    pytest.param({"fixed_total": {"amount": "1200.0000001", "currency": "TWD"}}, id="precision_7_nonzero"),
    # Currency mismatches / invalid types
    pytest.param({"fixed_total": {"amount": "1200.00", "currency": "USD"}}, id="currency_usd"),
    pytest.param({"fixed_total": {"amount": "1200.00", "currency": "twd"}}, id="currency_lowercase"),
    pytest.param({"fixed_total": {"amount": "1200.00", "currency": ""}}, id="currency_empty"),
    pytest.param({"fixed_total": {"amount": "1200.00", "currency": None}}, id="currency_none"),
    pytest.param({"fixed_total": {"amount": "1200.00", "currency": True}}, id="currency_bool"),
    pytest.param({"fixed_total": {"amount": "1200.00", "currency": 123}}, id="currency_int"),
    # Billing interval mismatches / invalid types
    pytest.param({"billing_interval": "month"}, id="interval_month"),
    pytest.param({"billing_interval": "one_time"}, id="interval_one_time"),
    pytest.param({"billing_interval": ""}, id="interval_empty"),
    pytest.param({"billing_interval": None}, id="interval_none"),
    pytest.param({"billing_interval": True}, id="interval_bool"),
    pytest.param({"billing_interval": 123}, id="interval_int"),
    # Preceding contract / package binding mismatches / invalid types
    pytest.param({"preceding_contract_id": "other"}, id="preceding_mismatch"),
    pytest.param({"preceding_contract_id": None}, id="preceding_none"),
    pytest.param({"preceding_contract_id": True}, id="preceding_bool"),
    pytest.param({"package_version_id": "other"}, id="package_mismatch"),
    pytest.param({"package_version_id": None}, id="package_none"),
    # Redacted / missing required fields
    pytest.param({"fixed_total": None}, id="fixed_total_redacted"),
    pytest.param(("__delete__", ("fixed_total",)), id="missing_fixed_total"),
    pytest.param(("__delete__", ("fixed_total", "amount")), id="missing_amount"),
    pytest.param(("__delete__", ("fixed_total", "currency")), id="missing_currency"),
    pytest.param(("__delete__", ("billing_interval",)), id="missing_billing_interval"),
    pytest.param(("__delete__", ("preceding_contract_id",)), id="missing_preceding_contract_id"),
    pytest.param(("__delete__", ("package_version_id",)), id="missing_package_version_id"),
    # Illegal amount types
    pytest.param({"fixed_total": {"amount": True, "currency": "TWD"}}, id="amount_bool_true"),
    pytest.param({"fixed_total": {"amount": False, "currency": "TWD"}}, id="amount_bool_false"),
    pytest.param({"fixed_total": {"amount": 1200, "currency": "TWD"}}, id="amount_int"),
    pytest.param({"fixed_total": {"amount": 1200.0, "currency": "TWD"}}, id="amount_float"),
    pytest.param({"fixed_total": {"amount": Decimal("1200.00"), "currency": "TWD"}}, id="amount_decimal"),
    pytest.param({"fixed_total": {"amount": None, "currency": "TWD"}}, id="amount_none"),
    pytest.param({"fixed_total": {"amount": float("nan"), "currency": "TWD"}}, id="amount_float_nan"),
    pytest.param({"fixed_total": {"amount": float("inf"), "currency": "TWD"}}, id="amount_float_inf"),
    pytest.param({"fixed_total": {"amount": float("-inf"), "currency": "TWD"}}, id="amount_float_neginf"),
    # Non-finite / non-canonical amount strings
    pytest.param({"fixed_total": {"amount": "NaN", "currency": "TWD"}}, id="amount_str_NaN"),
    pytest.param({"fixed_total": {"amount": "nan", "currency": "TWD"}}, id="amount_str_nan"),
    pytest.param({"fixed_total": {"amount": "sNaN", "currency": "TWD"}}, id="amount_str_sNaN"),
    pytest.param({"fixed_total": {"amount": "Infinity", "currency": "TWD"}}, id="amount_str_Infinity"),
    pytest.param({"fixed_total": {"amount": "-Infinity", "currency": "TWD"}}, id="amount_str_neg_Infinity"),
    pytest.param({"fixed_total": {"amount": "inf", "currency": "TWD"}}, id="amount_str_inf"),
    pytest.param({"fixed_total": {"amount": "1.2E3", "currency": "TWD"}}, id="amount_str_exp_upper"),
    pytest.param({"fixed_total": {"amount": "1.2e3", "currency": "TWD"}}, id="amount_str_exp_lower"),
    pytest.param({"fixed_total": {"amount": "+1200.00", "currency": "TWD"}}, id="amount_str_plus"),
    pytest.param({"fixed_total": {"amount": "-1200.00", "currency": "TWD"}}, id="amount_str_minus"),
    pytest.param({"fixed_total": {"amount": "01200.00", "currency": "TWD"}}, id="amount_str_leading_zero"),
    pytest.param({"fixed_total": {"amount": "1,200.00", "currency": "TWD"}}, id="amount_str_comma"),
    pytest.param({"fixed_total": {"amount": " 1200.00", "currency": "TWD"}}, id="amount_str_leading_space"),
    pytest.param({"fixed_total": {"amount": "1200.00 ", "currency": "TWD"}}, id="amount_str_trailing_space"),
    pytest.param({"fixed_total": {"amount": "1200.00\n", "currency": "TWD"}}, id="amount_str_newline"),
    pytest.param({"fixed_total": {"amount": "1200.", "currency": "TWD"}}, id="amount_str_trailing_dot"),
    pytest.param({"fixed_total": {"amount": ".00", "currency": "TWD"}}, id="amount_str_leading_dot"),
    pytest.param({"fixed_total": {"amount": "", "currency": "TWD"}}, id="amount_str_empty"),
    pytest.param({"fixed_total": {"amount": "١٢٠٠.٠٠", "currency": "TWD"}}, id="amount_str_unicode_digits"),
    # Non-mapping structures
    pytest.param({"fixed_total": ["1200.00", "TWD"]}, id="fixed_total_list"),
    pytest.param({"fixed_total": "1200.00"}, id="fixed_total_str"),
    pytest.param(("__replace__", []), id="progress_list"),
    pytest.param(("__replace__", True), id="progress_bool"),
    # Malformed condition fields (UUID format, pairing, bounds, contract enums)
    pytest.param({"contract_id": True}, id="contract_id_bool"),
    pytest.param({"contract_id": ""}, id="contract_id_empty"),
    pytest.param({"contract_id": "   "}, id="contract_id_whitespace"),
    pytest.param({"contract_id": "contract-effective"}, id="contract_id_non_uuid_label"),
    pytest.param({"contract_id": "12345678123456781234567812345678"}, id="contract_id_hex_no_hyphens"),
    pytest.param({"contract_id": "{12345678-1234-5678-1234-567812345678}"}, id="contract_id_braces"),
    pytest.param({"contract_id": "urn:uuid:12345678-1234-5678-1234-567812345678"}, id="contract_id_urn"),
    pytest.param({"contract_id": "12345678-1234-5678-1234-567812345678\n"}, id="contract_id_trailing_newline"),
    pytest.param({"contract_id": " 12345678-1234-5678-1234-567812345678 "}, id="contract_id_padded"),
    pytest.param({"contract_id": "12345678-1234-5678-1234-56781234567g"}, id="contract_id_non_hex"),
    pytest.param({"contract_id": uuid4()}, id="contract_id_uuid_obj"),
    pytest.param({"contract_id": 123}, id="contract_id_int"),
    pytest.param({"contract_id": None}, id="contract_id_none_with_state"),
    pytest.param({"contract_state": None}, id="contract_state_none_with_id"),
    pytest.param({"contract_state": True}, id="contract_state_bool"),
    pytest.param({"contract_state": ""}, id="contract_state_empty"),
    pytest.param({"contract_state": "   "}, id="contract_state_whitespace"),
    pytest.param({"contract_state": " effective"}, id="contract_state_padded"),
    pytest.param({"contract_state": "x" * 81}, id="contract_state_too_long"),
    pytest.param({"customer_signature": {"state": True}}, id="signature_state_bool"),
    pytest.param({"customer_signature": {"state": ""}}, id="signature_state_empty"),
    pytest.param({"customer_signature": {"state": "signed"}}, id="signature_state_non_enum"),
    pytest.param({"customer_signature": {"state": "VERIFIED"}}, id="signature_state_uppercase"),
    pytest.param({"customer_signature": {"state": None}}, id="signature_state_none"),
    pytest.param(
        {"checks": {"kyc": True, "suitability": "passed", "business_clearance": "passed"}},
        id="checks_kyc_bool",
    ),
    pytest.param(
        {"checks": {"kyc": "", "suitability": "passed", "business_clearance": "passed"}},
        id="checks_kyc_empty",
    ),
    pytest.param(
        {"checks": {"kyc": "approved", "suitability": "passed", "business_clearance": "passed"}},
        id="checks_kyc_non_enum",
    ),
    pytest.param(
        {"checks": {"kyc": "passed", "suitability": "", "business_clearance": "passed"}},
        id="checks_suitability_empty",
    ),
    pytest.param(
        {"checks": {"kyc": "passed", "suitability": "suitable", "business_clearance": "passed"}},
        id="checks_suitability_non_enum",
    ),
    pytest.param(
        {"checks": {"kyc": "passed", "suitability": "passed", "business_clearance": ""}},
        id="checks_business_clearance_empty",
    ),
    pytest.param(
        {"checks": {"kyc": "passed", "suitability": "passed", "business_clearance": "approved"}},
        id="checks_business_clearance_non_enum",
    ),
    pytest.param({"company_acceptance": True}, id="company_acceptance_bool"),
    pytest.param({"company_acceptance": ""}, id="company_acceptance_empty"),
    pytest.param({"company_acceptance": "approved"}, id="company_acceptance_non_enum"),
    pytest.param({"company_acceptance": "ACCEPTED"}, id="company_acceptance_uppercase"),
    pytest.param({"company_acceptance": None}, id="company_acceptance_none"),
    pytest.param({"payment": {"state": True}}, id="payment_state_bool"),
    pytest.param({"payment": {"state": ""}}, id="payment_state_empty"),
    pytest.param({"payment": {"state": "paid"}}, id="payment_state_non_enum"),
    pytest.param({"payment": {"state": "failed"}}, id="payment_state_failed"),
    pytest.param({"payment": {"state": "CONFIRMED"}}, id="payment_state_uppercase"),
    pytest.param({"payment": {"state": None}}, id="payment_state_none"),
    # Missing nested condition keys
    pytest.param(("__delete__", ("customer_signature", "state")), id="missing_signature_state"),
    pytest.param(("__delete__", ("checks", "kyc")), id="missing_checks_kyc"),
    pytest.param(("__delete__", ("checks", "suitability")), id="missing_checks_suitability"),
    pytest.param(("__delete__", ("checks", "business_clearance")), id="missing_checks_business_clearance"),
    pytest.param(("__delete__", ("payment", "state")), id="missing_payment_state"),
    pytest.param(("__delete__", ("company_acceptance",)), id="missing_company_acceptance"),
    pytest.param(("__delete__", ("contract_id",)), id="missing_contract_id"),
    pytest.param(("__delete__", ("contract_state",)), id="missing_contract_state"),
]


@pytest.mark.parametrize("mutation", COUNTEREXAMPLES)
def test_http_counterexamples_return_unknown_and_preserve_accepted_original(host, case, mutation):
    ok(case.approved().receipt("accepted"))
    saved = case.stored()
    progress = _effective_progress(case)
    if isinstance(mutation, tuple) and mutation[0] == "__delete__":
        bad = _delete_nested(progress, mutation[1])
    elif isinstance(mutation, tuple) and mutation[0] == "__replace__":
        bad = mutation[1]
    else:
        bad = {**progress, **mutation}

    with untouched(host):
        case.originals.progress = bad
        result = _acceptance(case)
        assert result["accepted"] is True
        assert result["application_conditions"] == ["unknown"]
        assert result["contract_impact"] == "verify_before_action"
        read_body = case.read()
        assert read_body["application_conditions"] == ["unknown"]
        assert "contract_impact" not in read_body

        # Restoring valid matching progress recovers cleanly with zero DB mutation
        case.originals.progress = progress
        recovered = _acceptance(case)
        assert recovered["accepted"] is True
        assert recovered["application_conditions"] == []
        assert recovered["contract_impact"] == "contract_review"
    assert case.stored() == saved


# ---------------------------------------------------------------------------
# 3. Legal equivalent representations & zero-fee boundary
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("amount", ["1200", "1200.0", "1200.00", "1200.000000"])
def test_http_accepts_legal_equivalent_amounts(host, case, amount):
    ok(case.approved().receipt("accepted"))
    saved = case.stored()
    case.originals.progress = _effective_progress(case, fixed_total={"amount": amount, "currency": "TWD"})
    with untouched(host):
        result = _acceptance(case)
        assert result["accepted"] is True
        assert result["application_conditions"] == []
        assert result["contract_impact"] == "contract_review"
        assert case.read()["application_conditions"] == []
    assert case.stored() == saved


@pytest.mark.parametrize("amount", ["0", "0.00", "0.000000"])
def test_http_zero_fee_accepts_legal_equivalents(host, case, amount):
    _set_quoted_amount(case, "0.00")
    ok(case.approved().receipt("accepted"))
    saved = case.stored()
    price = {"amount": amount, "currency": "TWD"}
    case.originals.progress = _effective_progress(
        case, fixed_total=price, service_selections=[{**application_service(QUOTE_TERMS), "quoted_price": price}])
    with untouched(host):
        result = _acceptance(case)
        assert result["accepted"] is True
        assert result["application_conditions"] == []
        assert result["contract_impact"] == "contract_review"
        assert case.read()["application_conditions"] == []
    assert case.stored() == saved


@pytest.mark.parametrize("bad_amount", [False, 0, "-0", "-0.00"])
def test_http_zero_fee_rejects_illegal_representations(host, case, bad_amount):
    _set_quoted_amount(case, "0.00")
    ok(case.approved().receipt("accepted"))
    saved = case.stored()
    case.originals.progress = _effective_progress(case, fixed_total={"amount": bad_amount, "currency": "TWD"})
    with untouched(host):
        result = _acceptance(case)
        assert result["accepted"] is True
        assert result["application_conditions"] == ["unknown"]
        assert result["contract_impact"] == "verify_before_action"
        assert case.read()["application_conditions"] == ["unknown"]
    assert case.stored() == saved


# ---------------------------------------------------------------------------
# 4. Withdrawn accepted quote & policy enforcement
# ---------------------------------------------------------------------------


def test_withdrawn_accepted_quote_with_mismatched_progress_reports_verify_before_action(host, case):
    ok(case.approved().receipt("accepted"))
    ok(case.review("withdraw", "客戶要求核對條件"))
    saved = case.stored()
    case.originals.progress = _effective_progress(case, fixed_total={"amount": "1200.01", "currency": "TWD"})
    with untouched(host):
        read_body = case.read()
        assert read_body["application_conditions"] == ["unknown"]
        assert read_body["contract_impact"] == "verify_before_action"
        acc = _acceptance(case)
        assert acc["accepted"] is False
        assert "application_conditions" not in acc
    assert case.stored() == saved


def test_policy_check_not_bypassed_by_matching_effective_progress(host, case):
    ok(case.approved().receipt("accepted"))
    saved = case.stored()
    case.originals.progress = _effective_progress(case)
    case.originals.policy = None
    with untouched(host):
        acc = _acceptance(case)
        assert acc["accepted"] is False
        assert "application_conditions" not in acc
        assert "contract_impact" not in acc
    assert case.stored() == saved


# ---------------------------------------------------------------------------
# 5. Draft null/null contract, valid non-final enums, and withdrawn recovery
# ---------------------------------------------------------------------------


def test_http_draft_null_contract_and_valid_non_final_enums(host, case):
    ok(case.approved().receipt("accepted"))
    saved = case.stored()
    with untouched(host):
        for sig_state in ("pending", "unknown", "failed", "expired"):
            for check_state in ("pending", "failed"):
                for comp_state in ("pending", "changes_requested", "rejected"):
                    case.originals.progress = _effective_progress(
                        case,
                        customer_signature={"state": sig_state},
                        checks={
                            "kyc": check_state,
                            "suitability": check_state,
                            "business_clearance": check_state,
                        },
                        company_acceptance=comp_state,
                        payment={"state": "pending"},
                        contract_id=None,
                        contract_state=None,
                    )
                    acc = _acceptance(case)
                    assert acc["accepted"] is True
                    assert acc["application_conditions"] == ALL_PENDING
                    assert acc["contract_impact"] == "application_review"
                    read_body = case.read()
                    assert read_body["application_conditions"] == ALL_PENDING
                    assert "contract_impact" not in read_body

        for pay_state in ("pending", "received", "refund_review", "refunded"):
            case.originals.progress = _effective_progress(
                case,
                payment={"state": pay_state},
                contract_id=None,
                contract_state=None,
            )
            acc = _acceptance(case)
            assert acc["accepted"] is True
            assert acc["application_conditions"] == ["payment", "contract"]
            assert acc["contract_impact"] == "application_review"
            assert case.read()["application_conditions"] == ["payment", "contract"]

        case.originals.progress = _effective_progress(
            case,
            payment={"state": "not_required"},
            contract_id=None,
            contract_state=None,
        )
        acc = _acceptance(case)
        assert acc["accepted"] is True
        assert acc["application_conditions"] == ["contract"]
        assert acc["contract_impact"] == "application_review"
        assert case.read()["application_conditions"] == ["contract"]

        # Valid UUID + pending contract_state remains contract_review with unmet contract
        case.originals.progress = _effective_progress(case, contract_state="pending")
        acc = _acceptance(case)
        assert acc["accepted"] is True
        assert acc["application_conditions"] == ["contract"]
        assert acc["contract_impact"] == "contract_review"
        read_body = case.read()
        assert read_body["application_conditions"] == ["contract"]
        assert "contract_impact" not in read_body

        # Uppercase canonical UUID is accepted
        case.originals.progress = _effective_progress(case, contract_id=str(uuid4()).upper())
        acc = _acceptance(case)
        assert acc["accepted"] is True
        assert acc["application_conditions"] == []
        assert acc["contract_impact"] == "contract_review"
        assert case.read()["application_conditions"] == []
    assert case.stored() == saved


@pytest.mark.parametrize(
    "mutation",
    [
        pytest.param({"contract_id": "contract-effective"}, id="non_uuid_contract_id"),
        pytest.param({"customer_signature": {"state": ""}}, id="empty_signature"),
        pytest.param(
            {"checks": {"kyc": "approved", "suitability": "passed", "business_clearance": "passed"}},
            id="non_enum_kyc",
        ),
        pytest.param({"company_acceptance": "approved"}, id="non_enum_company_acceptance"),
        pytest.param({"payment": {"state": "paid"}}, id="non_enum_payment"),
    ],
)
def test_withdrawn_accepted_quote_rejects_non_uuid_and_illegal_enums_and_recovers(host, case, mutation):
    ok(case.approved().receipt("accepted"))
    ok(case.review("withdraw", "客戶要求核對條件"))
    saved = case.stored()
    valid_effective = _effective_progress(case)
    draft_progress = _effective_progress(
        case,
        customer_signature={"state": "pending"},
        checks={"kyc": "pending", "suitability": "pending", "business_clearance": "pending"},
        company_acceptance="pending",
        payment={"state": "pending"},
        contract_id=None,
        contract_state=None,
    )
    with untouched(host):
        case.originals.progress = {**valid_effective, **mutation}
        read_body = case.read()
        assert read_body["application_conditions"] == ["unknown"]
        assert read_body["contract_impact"] == "verify_before_action"
        acc = _acceptance(case)
        assert acc["accepted"] is False
        assert "application_conditions" not in acc
        assert "contract_impact" not in acc

        # Restore valid effective UUID progress
        case.originals.progress = valid_effective
        recovered = case.read()
        assert recovered["application_conditions"] == []
        assert recovered["contract_impact"] == "contract_review"

        # Restore valid draft null/null progress
        case.originals.progress = draft_progress
        draft_read = case.read()
        assert draft_read["application_conditions"] == ALL_PENDING
        assert draft_read["contract_impact"] == "application_review"
    assert case.stored() == saved

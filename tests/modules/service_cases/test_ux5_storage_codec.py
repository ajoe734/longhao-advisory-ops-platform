"""Storage codec round trips. No database is involved; this is pure encode/decode."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from modules.service_cases.annual_review import AnnualReview, AnnualReviewObligation, ReviewStep
from modules.service_cases.ports import ActivityCost, AllocationWeight, FinanceCosts, LaborRate
from modules.service_cases.storage_codec import (
    UnsupportedStorageVersion,
    decode_annual_review,
    decode_decimal,
    decode_error,
    decode_finance_costs,
    decode_time,
    encode_annual_review,
    encode_decimal,
    encode_error,
    encode_finance_costs,
    encode_time,
)
from modules.service_cases.domain import ConflictError, ValidationError
from tests.modules.service_cases.conftest import AGENT, TENANT

NOW = datetime(2026, 12, 22, 3, 4, 5, 678901, tzinfo=timezone.utc)
CONTRACT = "50000000-0000-0000-0000-000000000001"
OBLIGATION = "50000000-0000-0000-0000-000000000002"
CUSTOMER = "50000000-0000-0000-0000-000000000003"
CONTRACT_SERVICE = "50000000-0000-0000-0000-000000000004"
ENTITLEMENT = "50000000-0000-0000-0000-000000000005"
FULFILLMENT = "50000000-0000-0000-0000-000000000006"


def test_time_round_trip_preserves_microseconds_and_non_utc_offset():
    local = datetime(2026, 12, 22, 11, 4, 5, 678901, tzinfo=timezone(timedelta(hours=8)))
    encoded = encode_time(local)
    assert encoded == "2026-12-22T03:04:05.678901+00:00"
    decoded = decode_time(encoded)
    assert decoded == local and decoded.utcoffset() == timedelta(0) and decoded.microsecond == 678901


def test_time_rejects_naive_datetime():
    with pytest.raises(ValueError):
        encode_time(datetime(2026, 12, 22))


def test_time_decode_rejects_missing_timezone():
    with pytest.raises(ValueError):
        decode_time("2026-12-22T03:04:05")


def test_decimal_round_trip_is_exact_not_float():
    for text in ("0", "0.000001", "123456789012.345678", "100.01"):
        value = Decimal(text)
        encoded = encode_decimal(value)
        assert isinstance(encoded, str) and "e" not in encoded.lower()
        assert decode_decimal(encoded) == value
    assert encode_decimal(None) is None and decode_decimal(None) is None


def test_decimal_rejects_non_finite():
    with pytest.raises(ValueError):
        encode_decimal(Decimal("NaN"))


def _finance_costs() -> FinanceCosts:
    from modules.service_cases.fulfillment import FulfillmentRef

    rate = LaborRate("rate-A", 1, AGENT, NOW - timedelta(days=1), NOW, Decimal("2.25"), True)
    pool = ActivityCost(
        "activity-1", "source-1", 1, "policy-v1", Decimal("100.014999"),
        (AllocationWeight(FULFILLMENT, 1, 3),), False, True,
    )
    target = FulfillmentRef(FULFILLMENT, 1, CONTRACT_SERVICE, AGENT, NOW - timedelta(hours=1))
    return FinanceCosts(TENANT, 7, (target,), "TWD", (rate,), (pool,), True)


def test_finance_costs_round_trip_preserves_exact_amounts_and_business_keys():
    facts = _finance_costs()
    encoded = encode_finance_costs(facts)
    assert encoded["schema_version"] == "1"
    assert encoded["rates"][0]["per_minute"] == "2.25"
    assert encoded["activities"][0]["amount"] == "100.014999"
    decoded = decode_finance_costs(encoded)
    assert decoded == facts
    assert decoded.rates[0].per_minute == Decimal("2.25")
    assert decoded.activities[0].amount == Decimal("100.014999")


def test_finance_costs_decode_rejects_unsupported_schema_version():
    encoded = encode_finance_costs(_finance_costs())
    encoded["schema_version"] = "99"
    with pytest.raises(UnsupportedStorageVersion):
        decode_finance_costs(encoded)


def _annual_review() -> AnnualReview:
    original = AnnualReviewObligation(
        tenant_id=TENANT, contract_id=CONTRACT, obligation_id=OBLIGATION, cycle_id="2026",
        customer_id=CUSTOMER, contract_service_id=CONTRACT_SERVICE, entitlement_id=ENTITLEMENT,
        version=1, valid_from=NOW - timedelta(days=365), valid_until=NOW + timedelta(days=1),
        due_at=NOW - timedelta(days=1),
    )
    step = ReviewStep(
        action="appointment_booked", actor_id=AGENT, recorded_at=NOW, assignee_id=AGENT,
        appointment_at=NOW + timedelta(days=2), reason=None, notice_id=None, fulfillment_id=None,
    )
    corrected = AnnualReviewObligation(
        tenant_id=TENANT, contract_id=CONTRACT, obligation_id=OBLIGATION, cycle_id="2026",
        customer_id=CUSTOMER, contract_service_id=CONTRACT_SERVICE, entitlement_id=ENTITLEMENT,
        version=2, valid_from=original.valid_from, valid_until=original.valid_until,
        due_at=original.due_at + timedelta(days=1), correction_reason="延後一天",
    )
    return AnnualReview(original=original, event_id="evt-1", history=[step], corrections=[("evt-2", corrected)])


def test_annual_review_round_trip_preserves_history_and_corrections():
    review = _annual_review()
    encoded = encode_annual_review(review)
    assert encoded["schema_version"] == "1"
    decoded = decode_annual_review(encoded)
    assert decoded == review
    assert decoded.current == review.corrections[-1][1]
    assert encode_annual_review(None) is None and decode_annual_review(None) is None


def test_annual_review_decode_rejects_unsupported_schema_version():
    encoded = encode_annual_review(_annual_review())
    encoded["schema_version"] = "0"
    with pytest.raises(UnsupportedStorageVersion):
        decode_annual_review(encoded)


def test_error_round_trip_preserves_type_code_and_field():
    for error in (
        ConflictError("already linked", code="refund_already_linked"),
        ValidationError("bad value", field_name="case_id", current_version=3),
    ):
        encoded = encode_error(error)
        decoded = decode_error(encoded)
        assert type(decoded) is type(error)
        assert (decoded.detail, decoded.code, decoded.field_name, decoded.current_version) == (
            error.detail, error.code, error.field_name, error.current_version,
        )
    assert encode_error(None) is None and decode_error(None) is None


def test_error_decode_rejects_unknown_type():
    encoded = encode_error(ConflictError("x", code="y"))
    encoded["type"] = "SomeFutureError"
    with pytest.raises(UnsupportedStorageVersion):
        decode_error(encoded)

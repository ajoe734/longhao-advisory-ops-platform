"""UC-15-C. Only the source can attest to amounts, controls and acceptance."""
from __future__ import annotations

from decimal import Decimal
from typing import Annotated
from uuid import UUID, uuid5

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from longhao_platform.types import PlatformError
from .ports import Acceptance, Originals, TrialPolicy, Version, Voucher


AGGREGATE = "payable"
EVENT = "finance.payable_changed"
CREATE = "m14.create_payable"
VERIFY = "m14.verify_payable"
SUBMIT = "m14.submit_payable"
APPROVE = "m14.approve_payable"


def payable_id(tenant_id: UUID, voucher_id: UUID) -> UUID:
    # Neither the submitter nor a new key, attachment or document revision
    # can allocate a second aggregate for the same original.
    return uuid5(tenant_id, f"m14.payable:{voucher_id}")


class Empty(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)


class Claim(Empty):
    voucher_id: UUID = Field(strict=False)
    voucher_version: Version
    purpose: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=240)]


class Verification(Empty):
    voucher_version: Version
    acceptance_id: UUID = Field(strict=False)
    acceptance_version: Version


def similar(voucher: dict, other: dict) -> bool:
    """A different original for the same supplier, amount and expense period. The company has not approved
    a matching rule, so this only points a reviewer to the other payable and never merges anything."""
    return voucher["voucher_id"] != other["voucher_id"] and all(
        voucher[name] == other[name] for name in ("supplier_id", "period_start", "period_end")
    ) and voucher["gross"]["currency"] == other["gross"]["currency"] and (
        Decimal(voucher["gross"]["amount"]) == Decimal(other["gross"]["amount"]))


def cost_status(voucher: dict) -> str:
    return "pending" if voucher["cost_driver"] is None or voucher["allocation_version"] is None else "basis_recorded"


def check_voucher(source: Originals | None, tenant: UUID, uid: UUID, version: int) -> Voucher:
    if source is None or (source.voucher.tenant_id, source.voucher.voucher_id) != (tenant, uid):
        raise PlatformError(404, "PAYABLE_VOUCHER_NOT_FOUND")
    if source.voucher.version != version:
        raise PlatformError(412, "PAYABLE_VOUCHER_CHANGED")
    return source.voucher


def check_acceptance(voucher: Voucher, acceptance: Acceptance | None, expected: Verification) -> Acceptance:
    if acceptance is None or (acceptance.tenant_id, acceptance.acceptance_id) != (
        voucher.tenant_id, expected.acceptance_id
    ):
        raise PlatformError(404, "PAYABLE_ACCEPTANCE_NOT_FOUND")
    if acceptance.version != expected.acceptance_version:
        raise PlatformError(412, "PAYABLE_ACCEPTANCE_CHANGED")
    if (acceptance.voucher_id, acceptance.voucher_version, acceptance.supplier_id) != (
        voucher.voucher_id, voucher.version, voucher.supplier_id
    ):
        raise PlatformError(409, "PAYABLE_ACCEPTANCE_MISMATCH")
    if not acceptance.accepted:
        raise PlatformError(409, "PAYABLE_NOT_ACCEPTED")
    return acceptance


def check_policy(voucher: Voucher, policy: TrialPolicy | None) -> TrialPolicy:
    if not voucher.budget_cleared:
        raise PlatformError(409, "PAYABLE_BUDGET_BLOCKED")
    if not voucher.account_verified:
        raise PlatformError(409, "PAYABLE_ACCOUNT_UNVERIFIED")
    if policy is None or policy.tenant_id != voucher.tenant_id:
        raise PlatformError(409, "PAYABLE_POLICY_REQUIRED")
    if policy.ceiling.currency != voucher.gross.currency or Decimal(voucher.gross.amount) > Decimal(policy.ceiling.amount):
        raise PlatformError(409, "PAYABLE_OUTSIDE_AUTHORITY")
    # The trial model accepts exact tax only. No implicit rate, FX or rounding.
    if (voucher.tax_code != policy.tax_code
            or Decimal(voucher.untaxed_amount) * Decimal(policy.tax_rate) != Decimal(voucher.tax_amount)):
        raise PlatformError(409, "PAYABLE_TAX_MISMATCH")
    return policy

"""Read one consistent, current local projection. Never issue a payment."""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Annotated, Protocol, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator


Version = Annotated[int, Field(gt=0, le=2**63 - 1)]
Code = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9._:-]{1,80}$")]
Amount = Annotated[str, StringConstraints(pattern=r"^(0|[1-9][0-9]{0,13})(\.[0-9]{1,6})?$")]
Currency = Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")]


class _Snapshot(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True, revalidate_instances="always")


class Money(_Snapshot):
    amount: Amount
    currency: Currency


class Voucher(_Snapshot):
    tenant_id: UUID
    voucher_id: UUID  # canonical original, stable across corrections and re-uploads
    version: Version
    supplier_id: UUID
    supplier_version: Version
    gross: Money
    untaxed_amount: Amount
    tax_amount: Amount
    tax_code: Code
    period_start: date
    period_end: date
    expense_category: Code
    cost_center: Code
    cost_driver: Code | None = None
    allocation_version: Version | None = None
    budget_cleared: bool
    account_verified: bool

    @model_validator(mode="after")
    def reconcile(self) -> Self:
        if self.period_end < self.period_start:
            raise ValueError("invalid expense period")
        gross = Decimal(self.gross.amount)
        if gross <= 0 or gross != Decimal(self.untaxed_amount) + Decimal(self.tax_amount):
            raise ValueError("invalid voucher totals")
        return self


class Acceptance(_Snapshot):
    tenant_id: UUID
    acceptance_id: UUID
    version: Version
    voucher_id: UUID
    voucher_version: Version
    supplier_id: UUID
    accepted: bool


class TrialPolicy(_Snapshot):
    """Synthetic controls for a single tenant. Neither version grants production authority."""

    tenant_id: UUID
    approval_version: Code
    ceiling: Money
    tax_version: Code
    tax_code: Code
    tax_rate: Annotated[str, StringConstraints(pattern=r"^(0(\.[0-9]{1,6})?|1(\.0{1,6})?)$")]


class Originals(_Snapshot):
    voucher: Voucher
    acceptance: Acceptance | None = None
    policy: TrialPolicy | None = None


class PayableSource(Protocol):
    def current(self, tenant_id: UUID, voucher_id: UUID, acceptance_id: UUID | None) -> Originals | None:
        """Return latest records together, None for absent voucher, raise OSError on outage."""
        ...

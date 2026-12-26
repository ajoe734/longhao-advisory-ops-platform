"""UC-15-C and UC-15-E rules over plain state. Amounts are decimal strings, never floats.

Payment schedule, allocation basis, capitalization threshold, useful life and depreciation are company
decisions that are still open. Every record says so instead of assuming a value.
"""
from __future__ import annotations

from datetime import date
from decimal import ROUND_DOWN, Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, StringConstraints, model_validator

from longhao_platform.types import PlatformError
from modules.payables.domain import Empty
from modules.payables.ports import Amount, Code, Money

BATCH, ALLOCATION, BUDGET, ASSET, DEPOSIT = (
    "payment_batch", "cost_allocation", "finance_budget", "finance_asset", "finance_deposit")
COST_KINDS = (ALLOCATION, ASSET, DEPOSIT)
EVENTS = {kind: f"finance.{name}_changed" for kind, name in {
    BATCH: "payment_batch", ALLOCATION: "cost_allocation", BUDGET: "budget", ASSET: "asset", DEPOSIT: "deposit"}.items()}

Id = Annotated[UUID, Field(strict=False)]
Day = Annotated[date, Field(strict=False)]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=240)]
Positive = Annotated[Amount, Field(pattern=r"[1-9]")]


class Batch(Empty):
    payable_ids: Annotated[list[Id], Field(min_length=1, max_length=50)]
    planned_payment_date: Day
    # Payables the preparer compared and found to be separate originals.
    distinct_from: Annotated[list[Id], Field(max_length=50)] = []


class Verdict(Empty):
    decision: Literal["approve", "return"]
    reason_code: Code


class ChangeVerdict(Verdict):
    external_proof_id: Id | None = None


class Resend(Empty):
    payable_id: Id
    reason_code: Code
    evidence_asset_id: Id


class Share(Empty):
    target: Code
    quantity: Amount | None


class Method(Empty):
    basis_code: Code
    evidence_asset_id: Id | None
    # The accounting lead's stated stand-in when the real usage cannot be obtained.
    substitute: bool
    shares: Annotated[list[Share], Field(min_length=1, max_length=100)]

    @model_validator(mode="after")
    def distinct_targets(self):
        if len({row.target for row in self.shares}) != len(self.shares):
            raise ValueError("a target appears twice")
        return self


class Allocation(Method):
    payable_id: Id


class BudgetFields(Empty):
    amount: Positive
    reason_code: Code
    evidence_asset_id: Id


class Budget(BudgetFields):
    cost_center: Code
    expense_category: Code
    period_start: Day
    period_end: Day
    currency: Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")]

    @model_validator(mode="after")
    def ordered(self):
        if self.period_end < self.period_start:
            raise ValueError("invalid budget period")
        return self


class AssetFields(Empty):
    name: Text
    custodian_id: Id
    useful_life_months: Annotated[int, Field(gt=0, le=1200)] | None
    reason_code: Code
    evidence_asset_id: Id


class Asset(AssetFields):
    payable_id: Id


class DepositFields(Empty):
    name: Text
    custodian_id: Id
    maturity_date: Day | None
    reason_code: Code
    evidence_asset_id: Id


class Deposit(DepositFields):
    payable_id: Id


class BudgetChange(BudgetFields):
    change: Literal["adjust"]


class AssetChange(Empty):
    change: Literal["transfer", "dispose"]
    custodian_id: Id | None = None
    reason_code: Code
    evidence_asset_id: Id

    @model_validator(mode="after")
    def complete(self):
        if (self.change == "transfer") != (self.custodian_id is not None):
            raise ValueError("a transfer names the next custodian")
        return self


class DepositChange(Empty):
    change: Literal["return"]
    amount: Positive
    reason_code: Code
    evidence_asset_id: Id


# What changes hands outside the company needs the other side's proof before it counts as done.
NEEDS_PROOF = {"dispose", "return"}


def text(value: Decimal) -> str:
    return format(value, "f")


def refuse(code: str, detail: str = "", status: int = 409):
    raise PlatformError(status, code, detail)


# ---- payment batches --------------------------------------------------------

# An instruction in one of these states may still become, or already is, a payment.
HOLDING = {"pending", "submitted", "unknown", "not_executed", "confirmed"}


def batch_status(state: dict) -> str:
    """One answer for the whole batch. It is complete only when every payment is confirmed."""
    found = {row["status"] for row in state["items"]}
    if state["released_by"] is None:
        return state["status"]
    if found & {"submitted", "unknown"}:
        return "unknown"
    return "paid" if found == {"confirmed"} else "repair_required"


def payment_of(batches: list[tuple[UUID, dict]], payable_id: str) -> tuple[str, str | None]:
    """The payable's one live payment, or how its last attempt ended."""
    last = ("not_initiated", None)
    for uid, state in batches:
        for row in state["items"]:
            if row["payable_id"] != payable_id:
                continue
            if state["status"] == "returned":
                continue
            if row["status"] in HOLDING:
                return ("paid" if row["status"] == "confirmed" else "in_batch" if row["status"] == "pending"
                        else "unknown" if row["status"] == "submitted" else row["status"]), str(uid)
            last = (row["status"], str(uid))
    return last


# ---- cost allocation --------------------------------------------------------


def allocate(total: str, shares: list[dict]) -> list[str]:
    """Split a source cost by weight so that the parts add up to the source exactly."""
    whole, weights = Decimal(total), [Decimal(row["quantity"]) for row in shares]
    unit = Decimal(1).scaleb(min(-2, whole.as_tuple().exponent))
    exact = [whole * weight / sum(weights) for weight in weights]
    parts = [value.quantize(unit, ROUND_DOWN) for value in exact]
    short = int((whole - sum(parts)) / unit)
    for index in sorted(range(len(parts)), key=lambda i: (parts[i] - exact[i], i))[:short]:
        parts[index] += unit
    return [text(value) for value in parts]


def method_state(method: Method, total: dict, maker: str, version: int) -> dict:
    """One allocation version. Missing usage leaves the cost unallocated. Nothing is estimated silently."""
    shares = [{"target": row.target, "quantity": row.quantity} for row in method.shares]
    known = method.evidence_asset_id is not None and all(row["quantity"] is not None for row in shares)
    weight = sum((Decimal(row["quantity"]) for row in shares), Decimal(0)) if known else Decimal(0)
    if known and not weight:
        refuse("COST_BASIS_EMPTY", status=422)
    amounts = allocate(total["amount"], shares) if known else [None] * len(shares)
    unit = text((Decimal(total["amount"]) / weight).quantize(Decimal("0.000001"))) if known else None
    return {
        "method_version": version, "basis_code": method.basis_code, "substitute": method.substitute,
        "evidence_asset_id": str(method.evidence_asset_id) if method.evidence_asset_id else None,
        "shares": [{**row, "amount": amount} for row, amount in zip(shares, amounts)],
        "allocated": total["amount"] if known else "0", "unallocated": "0" if known else total["amount"],
        "unit_cost": unit, "unit_cost_status": ("substitute" if method.substitute else "computed") if known else "not_computable",
        "prepared_by": maker, "approved_by": None, "reason_code": None,
    }


# ---- budget position --------------------------------------------------------


def budget_position(budget: dict, spending: list[dict]) -> dict:
    """Confirmed payments, approved but unpaid commitments and requests under review are kept apart."""
    layers = {"paid": Decimal(0), "committed": Decimal(0), "forecast": Decimal(0)}
    for row in spending:
        if ((row["cost_center"], row["expense_category"], row["currency"])
                != (budget["cost_center"], budget["expense_category"], budget["currency"])
                or not budget["period_start"] <= row["period_start"] <= budget["period_end"]):
            continue
        layer = ("paid" if row["payment_status"] == "paid" else "committed" if row["status"] == "approved"
                 else "forecast" if row["status"] == "submitted" else None)
        if layer:
            layers[layer] += Decimal(row["untaxed_amount"])
    remaining = Decimal(budget["amount"]) - layers["paid"] - layers["committed"]
    return {**{name: text(value) for name, value in layers.items()}, "remaining": text(remaining),
            "over_budget": remaining < 0}


def money(amount: str, currency: str) -> dict:
    return Money(amount=amount, currency=currency).model_dump()

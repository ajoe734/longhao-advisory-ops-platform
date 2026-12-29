"""What spending control reads from outside: supplier accounts, the payment rail and evidence files."""
from __future__ import annotations

from datetime import date
from typing import Annotated, Literal, Protocol
from uuid import UUID

from pydantic import StringConstraints

from modules.payables.ports import Acceptance, Money, Originals, TrialPolicy, Version, Voucher, _Snapshot

Reference = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9._:-]{1,160}$")]


class PayeeAccount(_Snapshot):
    """The supplier master's current account. The full number never enters this module."""

    tenant_id: UUID
    supplier_id: UUID
    supplier_version: Version
    masked_account: Annotated[str, StringConstraints(pattern=r"^\*{2,}[0-9]{2,6}$")]
    verified: bool


class PaymentResult(_Snapshot):
    """``not_executed`` means the rail confirms that it never acted on this instruction."""

    status: Literal["confirmed", "failed", "not_executed", "unknown"]
    reference: Reference | None = None
    bank_line_ref: Reference | None = None
    settled_on: date | None = None


class SupplierAccounts(Protocol):
    def current(self, tenant_id: UUID, supplier_id: UUID) -> PayeeAccount | None: ...


class PaymentRail(Protocol):
    """The same key is the same payment, however often it is sent."""

    def submit(self, tenant_id: UUID, key: str, account: PayeeAccount, amount: Money) -> PaymentResult: ...

    def query(self, tenant_id: UUID, key: str) -> PaymentResult: ...


class EvidenceFiles(Protocol):
    def exists(self, tenant_id: str, asset_id: str) -> bool: ...


class FakeVouchers:
    """Synthetic original vouchers, acceptances and one trial policy per tenant."""

    is_fake = True

    def __init__(self) -> None:
        self._vouchers: dict[tuple[UUID, UUID], Voucher] = {}
        self._acceptances: dict[tuple[UUID, UUID], Acceptance] = {}
        self._policies: dict[UUID, TrialPolicy] = {}

    def put(self, *records: Voucher | Acceptance | TrialPolicy) -> None:
        for row in records:
            if isinstance(row, Voucher):
                self._vouchers[row.tenant_id, row.voucher_id] = row
            elif isinstance(row, Acceptance):
                self._acceptances[row.tenant_id, row.acceptance_id] = row
            else:
                self._policies[row.tenant_id] = row

    def current(self, tenant_id: UUID, voucher_id: UUID, acceptance_id: UUID | None) -> Originals | None:
        voucher = self._vouchers.get((tenant_id, voucher_id))
        return voucher and Originals(
            voucher=voucher, acceptance=self._acceptances.get((tenant_id, acceptance_id)) if acceptance_id else None,
            policy=self._policies.get(tenant_id))

    def received(self, tenant_id: UUID) -> list[tuple[Voucher, Acceptance | None]]:
        """Every original in the inbox with its newest acceptance, for the claimant to choose from."""
        found = {row.voucher_id: row for (tenant, _), row in self._acceptances.items() if tenant == tenant_id}
        return [(row, found.get(uid)) for (tenant, uid), row in self._vouchers.items() if tenant == tenant_id]


class FakeSupplierAccounts:
    is_fake = True

    def __init__(self) -> None:
        self._accounts: dict[tuple[UUID, UUID], PayeeAccount] = {}

    def put(self, account: PayeeAccount) -> None:
        self._accounts[account.tenant_id, account.supplier_id] = account

    def current(self, tenant_id: UUID, supplier_id: UUID) -> PayeeAccount | None:
        return self._accounts.get((tenant_id, supplier_id))


class FakePaymentRail:
    """No bank. ``outcomes`` scripts the answer for a supplier, ``unknown`` until told otherwise."""

    is_fake = True

    def __init__(self) -> None:
        self.outcomes: dict[UUID, PaymentResult | Exception] = {}
        self.received: dict[tuple[UUID, str], UUID] = {}
        self.submissions: list[str] = []

    def submit(self, tenant_id: UUID, key: str, account: PayeeAccount, amount: Money) -> PaymentResult:
        self.submissions.append(key)
        self.received[tenant_id, key] = account.supplier_id
        return self._answer(tenant_id, key)

    def query(self, tenant_id: UUID, key: str) -> PaymentResult:
        return self._answer(tenant_id, key) if (tenant_id, key) in self.received else PaymentResult(status="not_executed")

    def _answer(self, tenant_id: UUID, key: str) -> PaymentResult:
        answer = self.outcomes.get(self.received[tenant_id, key], PaymentResult(status="unknown"))
        if isinstance(answer, Exception):
            raise answer
        if answer == PaymentResult(status="not_executed"):
            # What the rail never acted on is not there to be found later either.
            del self.received[tenant_id, key]
        return answer

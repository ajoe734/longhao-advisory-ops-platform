from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any, Protocol

from .domain import ActorContext, DependencyUnavailableError

if TYPE_CHECKING:
    from .closing import OpenLedger


@dataclass(frozen=True)
class RefundEligibility:
    """Only an unlinked payment can be eligible without a dated decision."""

    tenant_id: str
    original_payment_id: str
    eligible: bool
    decided_at: datetime | None = None
    expires_at: datetime | None = None


class RefundEligibilityPort(Protocol):
    is_fake: bool

    def refund_payment_eligibility(self, context: ActorContext, original_payment_id: str) -> RefundEligibility: ...


class FakeRefundEligibility:
    """Explicit stand-in for isolated M14 tests with no linked reviews."""

    is_fake = True

    def refund_payment_eligibility(self, context: ActorContext, original_payment_id: str) -> RefundEligibility:
        return RefundEligibility(context.tenant_id, original_payment_id, True)


@dataclass(frozen=True)
class RefundProviderResult:
    status: str  # confirmed | failed | unknown | not_submitted (authoritative query only)
    provider_refund_ref: str | None
    occurred_at: datetime | None


class RefundProviderPort(Protocol):
    is_fake: bool

    def submit(self, idempotency_key: str, amount: Decimal, currency: str, reference: str) -> RefundProviderResult: ...

    def query(self, idempotency_key: str) -> RefundProviderResult | None: ...


class FakeRefundProvider:
    """Deterministic refund provider stand-in; outcomes are injected by tests.

    A missing lookup is inconclusive. Only the provider can explicitly attest
    that a previous attempt never reached it.
    """

    is_fake = True

    def __init__(self) -> None:
        self._outcomes: dict[str, RefundProviderResult | str] = {}
        self._submitted: set[str] = set()
        self._not_submitted: set[str] = set()
        self.submit_calls: list[str] = []

    def confirm_not_submitted(self, idempotency_key: str) -> None:
        assert idempotency_key not in self._submitted
        self._not_submitted.add(idempotency_key)

    def register(self, idempotency_key: str, outcome: RefundProviderResult | str) -> None:
        self._outcomes[idempotency_key] = outcome

    def submit(self, idempotency_key: str, amount: Decimal, currency: str, reference: str) -> RefundProviderResult:
        self.submit_calls.append(idempotency_key)
        if idempotency_key in self._submitted:
            raise DependencyUnavailableError(
                "refund provider idempotency key was already submitted; query before resubmitting",
                code="refund_provider_duplicate_submit",
            )
        self._submitted.add(idempotency_key)
        self._not_submitted.discard(idempotency_key)
        outcome = self._outcomes.get(idempotency_key)
        if outcome == "timeout":
            return RefundProviderResult("unknown", None, None)
        if outcome is None:
            raise DependencyUnavailableError("refund provider timed out", code="refund_provider_timeout")
        assert isinstance(outcome, RefundProviderResult)
        return outcome

    def query(self, idempotency_key: str) -> RefundProviderResult | None:
        if idempotency_key in self._not_submitted:
            return RefundProviderResult("not_submitted", None, None)
        if idempotency_key not in self._submitted:
            return None
        outcome = self._outcomes.get(idempotency_key)
        if outcome in (None, "timeout"):
            return RefundProviderResult("unknown", None, None)
        assert isinstance(outcome, RefundProviderResult)
        return outcome


@dataclass(frozen=True)
class SettlementLine:
    provider_transaction_ref: str
    gross_amount: Decimal
    fee_amount: Decimal
    net_amount: Decimal
    currency: str
    bank_line_ref: str


class SettlementStatementPort(Protocol):
    is_fake: bool

    def parse(self, tenant_id: str, asset_id: str, sha256: str) -> list[SettlementLine]: ...


class FakeSettlementStatements:
    is_fake = True

    def __init__(self) -> None:
        self._statements: dict[tuple[str, str, str], list[SettlementLine]] = {}

    def register(self, tenant_id: str, asset_id: str, sha256: str, lines: list[SettlementLine]) -> None:
        self._statements[(tenant_id, asset_id, sha256)] = lines

    def parse(self, tenant_id: str, asset_id: str, sha256: str) -> list[SettlementLine]:
        key = (tenant_id, asset_id, sha256)
        if key not in self._statements:
            raise DependencyUnavailableError("settlement statement asset is not available", code="statement_not_found")
        return list(self._statements[key])


class EvidenceAssetPort(Protocol):
    is_fake: bool

    def exists(self, tenant_id: str, asset_id: str) -> bool: ...


class FakeEvidenceAssets:
    is_fake = True

    def __init__(self) -> None:
        self._assets: set[tuple[str, str]] = set()

    def add(self, tenant_id: str, asset_id: str) -> None:
        self._assets.add((tenant_id, asset_id))

    def exists(self, tenant_id: str, asset_id: str) -> bool:
        return (tenant_id, asset_id) in self._assets


class TaxMappingPort(Protocol):
    is_fake: bool

    def approved(self, tenant_id: str, tax_code: str, tax_mapping_version: str) -> bool: ...


class FakeTaxMappings:
    is_fake = True

    def __init__(self) -> None:
        self._approved: set[tuple[str, str, str]] = set()

    def approve(self, tenant_id: str, tax_code: str, tax_mapping_version: str) -> None:
        self._approved.add((tenant_id, tax_code, tax_mapping_version))

    def approved(self, tenant_id: str, tax_code: str, tax_mapping_version: str) -> bool:
        return (tenant_id, tax_code, tax_mapping_version) in self._approved


class ExportFilePort(Protocol):
    """Writes the accounting file and registers it in ``core.object_asset``.

    The same tenant and ``export_sha256`` must return the same asset, because a
    command that failed after this call is sent again.
    """

    is_fake: bool

    def store(self, tenant_id: str, export_sha256: str, export_format: str, journals: list[dict[str, Any]]) -> str: ...


class RecognitionPolicyPort(Protocol):
    is_fake: bool

    def approved(self, tenant_id: str, policy_version: str) -> bool: ...


class FakeRecognitionPolicies:
    """The synthetic world treats its one policy as approved. That is not a company decision."""

    is_fake = True

    def __init__(self, *versions: str) -> None:
        self._approved = set(versions)

    def approved(self, tenant_id: str, policy_version: str) -> bool:
        return policy_version in self._approved


class PayerCheckPort(Protocol):
    """Answers only whether the restricted check on this payment ended with clearance, never why."""

    is_fake: bool

    def cleared(self, tenant_id: str, payment_id: str) -> bool: ...


class LedgerSourcePort(Protocol):
    """Open items of the sub-ledgers other modules own, such as payables and commission payouts."""

    is_fake: bool

    def open_items(self, tenant_id: str, period_start: date, period_end: date) -> list[OpenLedger]: ...

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from threading import RLock
from typing import Protocol

from .domain import DependencyUnavailableError, FilingDocument, FilingIntent, FilingReceipt


@dataclass(frozen=True)
class ScreeningAcceptance:
    provider: str
    provider_ref: str
    provider_request_id: str


class ScreeningProviderPort(Protocol):
    is_fake: bool

    def start(self, tenant_id: str, request_sha256: str, scope: list[str]) -> ScreeningAcceptance: ...


class FilingProviderPort(Protocol):
    """Only verified evidence of the original submission may yield a receipt.

    Unknown results return None. Transport failures may also raise OSError
    or DependencyUnavailableError. Lookup must never issue a submission.
    """

    is_fake: bool
    name: str

    def submit(self, intent: FilingIntent, document: FilingDocument) -> FilingReceipt | None: ...

    def lookup(self, tenant_id: str, submission_id: str) -> FilingReceipt | None: ...


class EvidencePort(Protocol):
    is_fake: bool

    def exists(self, tenant_id: str, asset_id: str) -> bool: ...

    def restricted_preview(self, tenant_id: str, asset_id: str) -> str | None: ...

    def restricted_sha256(self, tenant_id: str, asset_id: str) -> str | None: ...


class ApplicationAccessPort(Protocol):
    is_fake: bool

    def customer_for(self, tenant_id: str, application_id: str) -> str | None: ...


    def application_ids(self, tenant_id: str) -> tuple[str, ...]: ...


@dataclass(frozen=True)
class OriginalPayment:
    application_id: str
    customer_id: str


class OriginalPaymentPort(Protocol):
    is_fake: bool

    def confirmed_payment(self, tenant_id: str, payment_id: str) -> OriginalPayment | None: ...


class FakeScreeningProvider:
    """Synthetic list-screening adapter. No real sanctions/PEP list is queried."""

    is_fake = True

    def __init__(self, provider_name: str = "synthetic-watchlist") -> None:
        self.provider_name = provider_name
        self._next = 0
        self.failure_mode: str | None = None

    def start(self, tenant_id: str, request_sha256: str, scope: list[str]) -> ScreeningAcceptance:
        if self.failure_mode == "timeout":
            raise DependencyUnavailableError(
                "screening provider timed out", code="screening_provider_timeout"
            )
        self._next += 1
        provider_request_id = f"{tenant_id[:8]}-{request_sha256[:12]}-{self._next}"
        return ScreeningAcceptance(
            provider=self.provider_name,
            provider_ref=f"{self.provider_name}:{'+'.join(sorted(scope))}",
            provider_request_id=provider_request_id,
        )


class FakeEvidenceStore:
    is_fake = True

    def __init__(self) -> None:
        self._assets: dict[tuple[str, str], str | None] = {}
        self._digests: dict[tuple[str, str], str] = {}

    def add(self, tenant_id: str, asset_id: str, *, restricted_preview: str | None = None) -> None:
        self._assets[(tenant_id, asset_id)] = restricted_preview[:4000] if restricted_preview is not None else None
        # Synthetic restricted assets supply their full text before preview truncation.
        if restricted_preview:
            self._digests[(tenant_id, asset_id)] = sha256(restricted_preview.encode("utf-8")).hexdigest()
        else:
            self._digests.pop((tenant_id, asset_id), None)

    def restricted_sha256(self, tenant_id: str, asset_id: str) -> str | None:
        return self._digests.get((tenant_id, asset_id))

    def exists(self, tenant_id: str, asset_id: str) -> bool:
        return (tenant_id, asset_id) in self._assets

    def restricted_preview(self, tenant_id: str, asset_id: str) -> str | None:
        return self._assets.get((tenant_id, asset_id))


class FakeApplicationAccess:
    is_fake = True

    def __init__(self) -> None:
        self._owners: dict[tuple[str, str], str] = {}
        self._lock = RLock()

    def register(self, tenant_id: str, application_id: str, customer_id: str) -> None:
        with self._lock:
            self._owners[(tenant_id, application_id)] = customer_id

    def customer_for(self, tenant_id: str, application_id: str) -> str | None:
        with self._lock:
            return self._owners.get((tenant_id, application_id))

    def application_ids(self, tenant_id: str) -> tuple[str, ...]:
        with self._lock:
            return tuple(application_id for tenant, application_id in self._owners if tenant == tenant_id)


class FakeOriginalPayments:
    is_fake = True

    def __init__(self) -> None:
        self._payments: dict[tuple[str, str], OriginalPayment] = {}
        self._lock = RLock()
        self.failure_mode: str | None = None

    def register(self, tenant_id: str, payment_id: str, application_id: str, customer_id: str) -> None:
        with self._lock:
            self._payments[(tenant_id, payment_id)] = OriginalPayment(
                application_id=application_id,
                customer_id=customer_id,
            )

    def confirmed_payment(self, tenant_id: str, payment_id: str) -> OriginalPayment | None:
        if self.failure_mode is not None:
            raise DependencyUnavailableError(
                "original payment lookup unavailable",
                code="original_payment_lookup_failed",
            )
        with self._lock:
            return self._payments.get((tenant_id, payment_id))

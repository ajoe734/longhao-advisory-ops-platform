from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Any, Callable, Protocol

from .domain import (
    ApplicationSnapshot,
    ClearanceStatus,
    DependencyUnavailableError,
    KycStatus,
    NotFoundError,
    SuitabilityStatus,
    UnauthorizedError,
    new_id,
    utc_now,
)


class ApplicationSourcePort(Protocol):
    """Read-only mirror of ``customer.application`` (M01-owned; M02 has SELECT only)."""

    is_fake: bool

    def get(self, tenant_id: str, application_id: str) -> ApplicationSnapshot: ...


class KycPort(Protocol):
    """Read-only mirror of ``kyc.submission`` (M03-owned)."""

    is_fake: bool

    def current(self, tenant_id: str, application_id: str) -> KycStatus | None: ...


class SuitabilityPort(Protocol):
    """Read-only mirror of ``kyc.suitability_assessment`` (M03-owned)."""

    is_fake: bool

    def current(self, tenant_id: str, application_id: str) -> SuitabilityStatus | None: ...


class ClearancePort(Protocol):
    """Read-only mirror of ``aml.business_clearance`` safe projection (M04-owned)."""

    is_fake: bool

    def current(self, tenant_id: str, application_id: str) -> ClearanceStatus | None: ...


class PaymentPort(Protocol):
    """Read-only mirror of ``finance.payment`` (M14-owned)."""

    is_fake: bool

    def condition_ref(self, tenant_id: str, application_id: str) -> str | None: ...

    def period_ref(self, tenant_id: str, contract_service_id: str) -> str | None:
        """Confirmed payment for one renewed period; the first period uses ``condition_ref``."""

    def received_refs(self, tenant_id: str, application_id: str) -> tuple[str, ...]:
        """Every confirmed payment that names this application, whether or not it meets a contract condition."""

    def required(self, tenant_id: str, payment_condition_version: str) -> bool:
        """Whether the approved condition makes payment a precondition. Unknown versions must return True."""


@dataclass(frozen=True)
class RegistrationItems:
    """Item code to display name, never an answer. Only a person whose website had sent nothing has no items."""

    names: dict[str, str]
    # Every customer record M01 has merged with the applicant, including the applicant.
    customer_ids: frozenset[str]


class RegistrationItemsPort(Protocol):
    """The website items a ``customer_data`` return may ask the customer to correct. M01 owns the codes and names."""

    is_fake: bool

    def at(self, tenant_id: str, application_id: str, as_of: datetime) -> RegistrationItems | None:
        """None means M01 gave no answer, not that there are no items."""


class CompanyReturnPort(Protocol):
    """M01's record of a ``customer_data`` return. M01 asks the customer and keeps the question open."""

    is_fake: bool

    def find(self, tenant_id: str, decision_id: str) -> dict[str, Any] | None:
        """What M01 already recorded for the decision, or None when it recorded nothing."""

    def record(self, tenant_id: str, application_id: str, command: dict[str, Any]) -> dict[str, Any]:
        """Raises ``DomainError`` when M01 refuses. Any other failure leaves the result unknown."""


class EvidencePort(Protocol):
    is_fake: bool

    def exists(self, tenant_id: str, asset_id: str) -> bool: ...

    def confirms(self, tenant_id: str, asset_id: str, customer_id: str, document_sha256: str) -> bool: ...


@dataclass(frozen=True)
class SignatureSessionDraft:
    provider_session_ref: str
    redirect_url: str
    expires_at: datetime


class SignatureProviderPort(Protocol):
    """Creates the customer-facing e-signing redirect session. NOT_CONNECTED to a real provider."""

    is_fake: bool

    def create_session(self, tenant_id: str, application_id: str, package_version_id: str) -> SignatureSessionDraft: ...

    def lookup(self, provider_session_ref: str) -> str | None:
        """Provider's own state for a session: pending, signed, failed or expired. None means no answer."""


class WebhookVerifierPort(Protocol):
    """Verifies ``X-Webhook-Signature`` HMAC per the published integrationSignature scheme.

    ``X-Integration-Key-Id`` identifies which tenant's provisioned signing key is
    in play; the webhook body never carries a trusted ``tenant_id`` itself.
    """

    is_fake: bool

    def resolve_tenant(self, key_id: str) -> str: ...

    def verify(self, *, timestamp: str, nonce: str, method: str, path: str, raw_body: bytes, signature: str, key_id: str) -> bool: ...


# ---- fakes: synthetic adapters only; production must reject them ----


class FakeApplicationSource:
    is_fake = True

    def __init__(self, current: Callable[[str, str], ApplicationSnapshot | None] | None = None) -> None:
        self._current = current
        self._rows: dict[tuple[str, str], ApplicationSnapshot] = {}

    def register(self, snapshot: ApplicationSnapshot) -> None:
        self._rows[(snapshot.tenant_id, snapshot.id)] = snapshot

    def set_version(self, tenant_id: str, application_id: str, version: int) -> None:
        self._change(tenant_id, application_id, version=version)

    def set_state(self, tenant_id: str, application_id: str, state: str) -> None:
        self._change(tenant_id, application_id, state=state)

    def set_signature(self, tenant_id: str, application_id: str, signature_id: str) -> None:
        self._change(tenant_id, application_id, customer_signature_id=signature_id)

    def _change(self, tenant_id: str, application_id: str, **values: Any) -> None:
        self._rows[(tenant_id, application_id)] = replace(self._rows[(tenant_id, application_id)], **values)

    def get(self, tenant_id: str, application_id: str) -> ApplicationSnapshot:
        row = self._rows.get((tenant_id, application_id))
        if row is not None and self._current is not None:
            row = self._current(tenant_id, application_id)
        if row is None:
            raise NotFoundError("application was not found")
        return row


class FakeGateDirectory:
    """Single fake backing KYC, suitability and business-clearance read ports."""

    is_fake = True

    def __init__(self) -> None:
        self._kyc: dict[tuple[str, str], KycStatus] = {}
        self._suitability: dict[tuple[str, str], SuitabilityStatus] = {}
        self._clearance: dict[tuple[str, str], ClearanceStatus] = {}

    def set_kyc(self, tenant_id: str, application_id: str, status: KycStatus) -> None:
        self._kyc[(tenant_id, application_id)] = status

    def set_suitability(self, tenant_id: str, application_id: str, status: SuitabilityStatus) -> None:
        self._suitability[(tenant_id, application_id)] = status

    def clear_suitability(self, tenant_id: str, application_id: str) -> None:
        self._suitability.pop((tenant_id, application_id), None)

    def set_clearance(self, tenant_id: str, application_id: str, status: ClearanceStatus) -> None:
        self._clearance[(tenant_id, application_id)] = status

    def current(self, tenant_id: str, application_id: str) -> KycStatus | None:
        return self._kyc.get((tenant_id, application_id))

    # Protocol-shaped dispatch: instances are handed out per-port but share state.
    class _KycView:
        is_fake = True

        def __init__(self, parent: "FakeGateDirectory") -> None:
            self._parent = parent

        def current(self, tenant_id: str, application_id: str) -> KycStatus | None:
            return self._parent._kyc.get((tenant_id, application_id))

    class _SuitabilityView:
        is_fake = True

        def __init__(self, parent: "FakeGateDirectory") -> None:
            self._parent = parent

        def current(self, tenant_id: str, application_id: str) -> SuitabilityStatus | None:
            return self._parent._suitability.get((tenant_id, application_id))

    class _ClearanceView:
        is_fake = True

        def __init__(self, parent: "FakeGateDirectory") -> None:
            self._parent = parent

        def current(self, tenant_id: str, application_id: str) -> ClearanceStatus | None:
            return self._parent._clearance.get((tenant_id, application_id))

    def kyc_port(self) -> "FakeGateDirectory._KycView":
        return self._KycView(self)

    def suitability_port(self) -> "FakeGateDirectory._SuitabilityView":
        return self._SuitabilityView(self)

    def clearance_port(self) -> "FakeGateDirectory._ClearanceView":
        return self._ClearanceView(self)


class FakeRegistrationItems:
    is_fake = True

    def __init__(self) -> None:
        self._rows: dict[tuple[str, str], RegistrationItems] = {}

    def set(self, tenant_id: str, application_id: str, items: RegistrationItems) -> None:
        self._rows[(tenant_id, application_id)] = items

    def at(self, tenant_id: str, application_id: str, as_of: datetime) -> RegistrationItems | None:
        return self._rows.get((tenant_id, application_id))


class FakePaymentDirectory:
    is_fake = True

    def __init__(self) -> None:
        self._conditions: dict[tuple[str, str], str] = {}
        self._periods: dict[tuple[str, str], str] = {}
        self._received: dict[tuple[str, str], tuple[str, ...]] = {}
        # Synthetic condition versions without a payment precondition. Formal contract policies remain TBD.
        self.not_required: set[tuple[str, str]] = set()

    def record_received(self, tenant_id: str, application_id: str, payment_id: str) -> None:
        refs = self._received.get((tenant_id, application_id), ())
        if payment_id not in refs:
            self._received[(tenant_id, application_id)] = (*refs, payment_id)

    def received_refs(self, tenant_id: str, application_id: str) -> tuple[str, ...]:
        return self._received.get((tenant_id, application_id), ())

    def set_period(self, tenant_id: str, contract_service_id: str, payment_id: str) -> None:
        self._periods[(tenant_id, contract_service_id)] = payment_id

    def period_ref(self, tenant_id: str, contract_service_id: str) -> str | None:
        return self._periods.get((tenant_id, contract_service_id))

    def clear_periods(self, tenant_id: str, payment_id: str) -> None:
        self._periods = {key: ref for key, ref in self._periods.items() if key[0] != tenant_id or ref != payment_id}

    def required(self, tenant_id: str, payment_condition_version: str) -> bool:
        return (tenant_id, payment_condition_version) not in self.not_required

    def set_condition(self, tenant_id: str, application_id: str, condition_ref: str) -> None:
        self._conditions[(tenant_id, application_id)] = condition_ref

    def condition_ref(self, tenant_id: str, application_id: str) -> str | None:
        return self._conditions.get((tenant_id, application_id))


class FakeSignatureProvider:
    is_fake = True

    def __init__(self) -> None:
        self.sessions: dict[str, tuple[str, str, str]] = {}
        self.expires: dict[str, datetime] = {}
        self.results: dict[str, str | None] = {}

    def create_session(self, tenant_id: str, application_id: str, package_version_id: str) -> SignatureSessionDraft:
        ref = f"synthetic-session-{new_id()}"
        self.sessions[ref] = (tenant_id, application_id, package_version_id)
        self.expires[ref] = utc_now() + timedelta(hours=1)
        return SignatureSessionDraft(ref, f"https://signing.example.invalid/sessions/{ref}", self.expires[ref])

    def lookup(self, provider_session_ref: str) -> str | None:
        if provider_session_ref in self.results:
            return self.results[provider_session_ref]
        expires_at = self.expires.get(provider_session_ref)
        if expires_at is None:
            return None
        return "expired" if expires_at <= utc_now() else "pending"


class FakeWebhookVerifier:
    is_fake = True

    def __init__(self) -> None:
        self.accept = True
        self.tenant_by_key: dict[str, str] = {}

    def register_key(self, key_id: str, tenant_id: str) -> None:
        self.tenant_by_key[key_id] = tenant_id

    def resolve_tenant(self, key_id: str) -> str:
        tenant_id = self.tenant_by_key.get(key_id)
        if tenant_id is None:
            raise UnauthorizedError("integration key is not provisioned", code="webhook_signature_invalid")
        return tenant_id

    def verify(self, *, timestamp: str, nonce: str, method: str, path: str, raw_body: bytes, signature: str, key_id: str) -> bool:
        if signature == "timeout":
            raise DependencyUnavailableError("signature verifier timed out", code="signature_verifier_timeout")
        return self.accept and signature == "valid"


class FakeEvidenceStore:
    is_fake = True

    def __init__(self) -> None:
        self._assets: dict[tuple[str, str], tuple[str | None, str | None]] = {}

    def add(self, tenant_id: str, asset_id: str, *, customer_id: str | None = None, document_sha256: str | None = None) -> None:
        self._assets[tenant_id, asset_id] = (customer_id, document_sha256)

    def confirms(self, tenant_id: str, asset_id: str, customer_id: str, document_sha256: str) -> bool:
        # Synthetic assets have no independent purpose field. The expected document
        # includes the purpose and grant, never inferred from a label or UUID.
        return self._assets.get((tenant_id, asset_id)) == (customer_id, document_sha256)

    def exists(self, tenant_id: str, asset_id: str) -> bool:
        return (tenant_id, asset_id) in self._assets

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from .domain import new_id


class ObjectAssetPort(Protocol):
    is_fake: bool

    def exists(self, tenant_id: str, asset_id: str) -> bool: ...

    def store(self, tenant_id: str, content: str) -> str: ...


class KnowledgeBasePort(Protocol):
    is_fake: bool

    def approved(self, tenant_id: str, knowledge_version: str, source_ref: str) -> bool: ...


class ChannelBindingPort(Protocol):
    is_fake: bool

    def verified(self, tenant_id: str, customer_id: str, channel_binding_id: str, channel: str) -> bool: ...


class SuppressionRequestPort(Protocol):
    is_fake: bool

    def request(self, tenant_id: str, customer_id: str, scope: str, reason_code: str) -> str: ...


class IntegrationKeyPort(Protocol):
    """Resolves the shared secret bound to an inbound X-Integration-Key-Id.

    Used to verify the X-Webhook-Signature HMAC on receive_service_response_receipt;
    never stores or returns the secret in any API response.
    """

    is_fake: bool

    def secret(self, tenant_id: str, key_id: str) -> bytes | None: ...


class FakeObjectAssetStore:
    """Synthetic object asset registry. No production evidence is accepted."""

    is_fake = True

    def __init__(self) -> None:
        self._assets: dict[tuple[str, str], str] = {}

    def add(self, tenant_id: str, asset_id: str, content: str = "") -> None:
        self._assets[(tenant_id, asset_id)] = content

    def exists(self, tenant_id: str, asset_id: str) -> bool:
        return (tenant_id, asset_id) in self._assets

    def store(self, tenant_id: str, content: str) -> str:
        asset_id = new_id()
        self._assets[(tenant_id, asset_id)] = content
        return asset_id

    def read(self, tenant_id: str, asset_id: str) -> str | None:
        return self._assets.get((tenant_id, asset_id))


class FakeKnowledgeBase:
    is_fake = True

    def __init__(self) -> None:
        self._approved: set[tuple[str, str, str]] = set()

    def approve(self, tenant_id: str, knowledge_version: str, source_ref: str) -> None:
        self._approved.add((tenant_id, knowledge_version, source_ref))

    def approved(self, tenant_id: str, knowledge_version: str, source_ref: str) -> bool:
        return (tenant_id, knowledge_version, source_ref) in self._approved


class FakeChannelBindings:
    is_fake = True

    def __init__(self) -> None:
        self._bindings: dict[tuple[str, str], tuple[str, str]] = {}

    def add(self, tenant_id: str, binding_id: str, customer_id: str, channel: str) -> None:
        self._bindings[(tenant_id, binding_id)] = (customer_id, channel)

    def verified(self, tenant_id: str, customer_id: str, channel_binding_id: str, channel: str) -> bool:
        return self._bindings.get((tenant_id, channel_binding_id)) == (customer_id, channel)


@dataclass
class SuppressionRequestRecord:
    tenant_id: str
    customer_id: str
    scope: str
    reason_code: str
    suppression_id: str


class FakeSuppressionRequests:
    """Local stand-in for the M10 suppression intake; marked NOT_CONNECTED upstream."""

    is_fake = True

    def __init__(self) -> None:
        self.requests: list[SuppressionRequestRecord] = []

    def request(self, tenant_id: str, customer_id: str, scope: str, reason_code: str) -> str:
        suppression_id = new_id()
        self.requests.append(SuppressionRequestRecord(tenant_id, customer_id, scope, reason_code, suppression_id))
        return suppression_id


class RefundOutcomePort(Protocol):
    """Read-only query of a finance_control refund's settlement outcome.

    service_cases never submits, approves or executes a refund (that stays
    with finance_control / UC-16); this port only answers whether a refund
    already linked to a case has reached a final, known result so that
    resolve_service_case can tell "still pending" apart from "known" without
    reading or writing finance_control state directly.
    """

    is_fake: bool

    def status(self, tenant_id: str, refund_id: str) -> str | None: ...

    def owner(self, tenant_id: str, refund_id: str) -> tuple[str, str, str] | None:
        """The refund's own ``(customer_id, contract_id, original_payment_id)``, if known.

        Lets resolve_service_case refuse to link a case's first refund
        result to a refund that actually belongs to a different customer,
        contract or originating payment -- the same ownership test
        workers/tasks/service_cases/consumer.py's finance.refund_confirmed
        handler already applies (by contract/payment; the inbound event has
        no customer_id) before linking a refund automatically. ``None``
        means the port has no ownership information for this refund_id
        (e.g. not yet synced); callers must not treat that as a match.
        """
        ...


class FakeRefundOutcomes:
    """Synthetic read-only refund status feed; never connects to finance_control.

    Tests register the outcome a given refund_id should report; production
    wiring of a real finance_control-backed adapter is out of this module's
    scope.
    """

    is_fake = True

    def __init__(self) -> None:
        self._statuses: dict[tuple[str, str], str] = {}
        self._owners: dict[tuple[str, str], tuple[str, str, str]] = {}

    def set_status(self, tenant_id: str, refund_id: str, status: str) -> None:
        self._statuses[(tenant_id, refund_id)] = status

    def status(self, tenant_id: str, refund_id: str) -> str | None:
        return self._statuses.get((tenant_id, refund_id))

    def link(self, tenant_id: str, refund_id: str, customer_id: str, contract_id: str, payment_id: str) -> None:
        """Registers this refund's own customer/contract/payment ownership for tests."""
        self._owners[(tenant_id, refund_id)] = (customer_id, contract_id, payment_id)

    def owner(self, tenant_id: str, refund_id: str) -> tuple[str, str, str] | None:
        return self._owners.get((tenant_id, refund_id))


class FakeIntegrationKeys:
    is_fake = True

    def __init__(self) -> None:
        self._secrets: dict[tuple[str, str], bytes] = {}

    def add(self, tenant_id: str, key_id: str, secret: bytes) -> None:
        self._secrets[(tenant_id, key_id)] = secret

    def secret(self, tenant_id: str, key_id: str) -> bytes | None:
        return self._secrets.get((tenant_id, key_id))

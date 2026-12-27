from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import json
from typing import Protocol

from .domain import DependencyUnavailableError, UnauthorizedError


@dataclass(frozen=True)
class VerifiedIdentity:
    provider: str
    subject: str
    issuer: str
    audience: str
    verified_at: datetime
    expires_at: datetime
    assurance_level: str
    display_name: str
    email: str | None = None
    phone: str | None = None
    nonce_validated: bool = True


class IdentityProviderPort(Protocol):
    is_fake: bool

    def verify(self, proof_ref: str) -> VerifiedIdentity: ...

    def is_account_proof(self, tenant_id: str, asset_id: str) -> bool:
        """Local provenance lookup, including renewed and expired assertions. No network I/O."""


class EvidencePort(Protocol):
    is_fake: bool

    def exists(self, tenant_id: str, asset_id: str) -> bool: ...

    def customer_authored(self, tenant_id: str, asset_id: str, customer_id: str) -> bool: ...

    def merge_allowed(self, tenant_id: str, customer_ids: tuple[str, str]) -> bool: ...

    def content_sha256(self, tenant_id: str, asset_id: str) -> str | None: ...

    def content_size(self, tenant_id: str, asset_id: str) -> int | None: ...

    def answers(self, tenant_id: str, asset_id: str) -> list[dict] | None:
        """The questions of a stored original, or None when it has no published structure."""


@dataclass(frozen=True)
class SourceSnapshot:
    source: str
    status: str
    last_success_at: datetime | None
    items: list[dict] | None
    error_code: str | None = None


class CustomerSourcePort(Protocol):
    is_fake: bool

    def snapshots(self, tenant_id: str, customer_id: str) -> list[SourceSnapshot]: ...


class FakeIdentityProvider:
    """Synthetic proof lookup. No token or real customer data is accepted."""

    is_fake = True

    def __init__(self, expected_issuers: set[str], expected_audience: str) -> None:
        self.expected_issuers = expected_issuers
        self.expected_audience = expected_audience
        self._proofs: dict[str, VerifiedIdentity | str] = {}

    def register(self, proof_ref: str, identity: VerifiedIdentity) -> None:
        self._proofs[proof_ref] = identity

    def fail(self, proof_ref: str, mode: str) -> None:
        if mode not in {"timeout", "forged"}:
            raise ValueError("unsupported synthetic failure mode")
        self._proofs[proof_ref] = mode

    def is_account_proof(self, tenant_id: str, asset_id: str) -> bool:
        return asset_id in self._proofs

    def verify(self, proof_ref: str) -> VerifiedIdentity:
        value = self._proofs.get(proof_ref)
        if value == "timeout":
            raise DependencyUnavailableError("identity provider timed out", code="identity_provider_timeout")
        if value == "forged" or value is None:
            raise UnauthorizedError("identity proof is invalid", code="identity_proof_invalid")
        assert isinstance(value, VerifiedIdentity)
        if (
            value.issuer not in self.expected_issuers
            or value.audience != self.expected_audience
            or not value.nonce_validated
        ):
            raise UnauthorizedError("identity proof issuer, audience or nonce is invalid", code="identity_proof_invalid")
        return value


class FakeEvidenceStore:
    is_fake = True

    def __init__(self) -> None:
        self._assets: set[tuple[str, str]] = set()
        self._customer_authors: dict[tuple[str, str], str] = {}
        self._content_sha256: dict[tuple[str, str], str] = {}
        self._content: dict[tuple[str, str], str] = {}
        self.blocked_merges: set[tuple[str, str, str]] = set()

    def add(
        self,
        tenant_id: str,
        asset_id: str,
        customer_id: str | None = None,
        *,
        sha256: str | None = None,
        content: str | None = None,
    ) -> None:
        self._assets.add((tenant_id, asset_id))
        if customer_id:
            self._customer_authors[(tenant_id, asset_id)] = customer_id
        if sha256:
            self._content_sha256[(tenant_id, asset_id)] = sha256
        if content is not None:
            self._content[(tenant_id, asset_id)] = content

    def exists(self, tenant_id: str, asset_id: str) -> bool:
        return (tenant_id, asset_id) in self._assets

    def customer_authored(self, tenant_id: str, asset_id: str, customer_id: str) -> bool:
        return self._customer_authors.get((tenant_id, asset_id)) == customer_id

    def merge_allowed(self, tenant_id: str, customer_ids: tuple[str, str]) -> bool:
        return (tenant_id, *customer_ids) not in self.blocked_merges

    def content_sha256(self, tenant_id: str, asset_id: str) -> str | None:
        return self._content_sha256.get((tenant_id, asset_id))

    def content_size(self, tenant_id: str, asset_id: str) -> int | None:
        content = self._content.get((tenant_id, asset_id))
        return None if content is None else len(content.encode("utf-8"))

    def answers(self, tenant_id: str, asset_id: str) -> list[dict] | None:
        """Reads the published QuestionAnswer items of a synthetic original."""
        try:
            rows = json.loads(self._content.get((tenant_id, asset_id), ""))["answers"]
            if all(isinstance(row["question_id"], str) and row["question_id"] for row in rows):
                return rows
        except (ValueError, KeyError, TypeError):
            pass
        return None


class FakeCustomerSources:
    is_fake = True

    def __init__(self) -> None:
        self._snapshots: dict[tuple[str, str], list[SourceSnapshot]] = {}

    def set(self, tenant_id: str, customer_id: str, snapshots: list[SourceSnapshot]) -> None:
        self._snapshots[(tenant_id, customer_id)] = snapshots

    def snapshots(self, tenant_id: str, customer_id: str) -> list[SourceSnapshot]:
        return list(self._snapshots.get((tenant_id, customer_id), []))

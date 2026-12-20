"""Development/test synthetic filing adapter for M04 restricted filings.

This adapter implements :class:`modules.aml_cft.ports.FilingProviderPort` in
memory for ``development`` and ``test`` environments only. No external
authority, regulator gateway, or production credential is contacted.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import re
from threading import RLock
from typing import Any

from .domain import (
    DependencyUnavailableError,
    FilingDocument,
    FilingIntent,
    FilingReceipt,
)

ALLOWED_ENVIRONMENTS = frozenset({"development", "test"})
ALLOWED_OUTCOMES = frozenset({"accepted", "correction_required"})
_FAILURE_MODES = frozenset({None, "lost_response", "unavailable", "lookup_unknown"})
_DIGEST_RE = re.compile(r"^[a-f0-9]{64}$")


@dataclass(frozen=True)
class _StoredSubmission:
    intent: FilingIntent
    document: FilingDocument = field(repr=False)
    receipt: FilingReceipt = field(repr=False)


class SyntheticFilingProvider:
    """Thread-safe synthetic M04 filing channel for development and test."""

    def __init__(
        self,
        *,
        environment: str = "test",
        name: str = "synthetic-aml-filing",
        default_outcome: str = "accepted",
    ) -> None:
        if not isinstance(environment, str) or environment not in ALLOWED_ENVIRONMENTS:
            raise RuntimeError("synthetic M04 filing adapter is only allowed in development or test")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("synthetic filing provider name must be non-empty")
        if default_outcome not in ALLOWED_OUTCOMES:
            raise ValueError("default_outcome must be 'accepted' or 'correction_required'")

        self._environment = environment
        self._name = name.strip()
        self._lock = RLock()
        self._next_seq = 0
        self._records: dict[tuple[str, str], _StoredSubmission] = {}
        self._submissions: list[tuple[FilingIntent, FilingDocument]] = []
        self._lookups: list[tuple[str, str]] = []
        self.outcome: str = default_outcome
        self.failure_mode: str | None = None

    @property
    def is_fake(self) -> bool:
        return True

    @property
    def name(self) -> str:
        return self._name

    @property
    def environment(self) -> str:
        return self._environment

    @property
    def submissions(self) -> tuple[tuple[FilingIntent, FilingDocument], ...]:
        with self._lock:
            return tuple(self._submissions)

    @property
    def lookups(self) -> tuple[tuple[str, str], ...]:
        with self._lock:
            return tuple(self._lookups)

    def __repr__(self) -> str:
        return f"SyntheticFilingProvider(name={self._name!r}, environment={self._environment!r})"

    def receipt_for(self, tenant_id: str, submission_id: str) -> FilingReceipt | None:
        """Inspect a recorded receipt without issuing or logging a provider lookup."""
        with self._lock:
            stored = self._records.get((tenant_id, submission_id))
            return None if stored is None else stored.receipt

    def submit(self, intent: FilingIntent, document: FilingDocument) -> FilingReceipt | None:
        """Accept a filing intent once per (tenant_id, submission_id)."""
        if not isinstance(intent, FilingIntent) or not isinstance(document, FilingDocument):
            raise ValueError("intent and document must match FilingIntent/FilingDocument contracts")
        if intent.provider != self._name:
            raise ValueError("intent provider does not match this synthetic filing adapter")
        if not isinstance(intent.tenant_id, str) or not intent.tenant_id.strip():
            raise ValueError("intent tenant_id must be non-empty")
        if not isinstance(intent.submission_id, str) or not intent.submission_id.strip():
            raise ValueError("intent submission_id must be non-empty")
        if not isinstance(intent.approval_sha256, str) or not _DIGEST_RE.fullmatch(intent.approval_sha256):
            raise ValueError("intent approval_sha256 must be a 64-char hex digest")
        if document.tenant_id != intent.tenant_id:
            raise ValueError("document tenant_id must match intent tenant_id")
        if self.outcome not in ALLOWED_OUTCOMES:
            raise ValueError("synthetic filing outcome must be 'accepted' or 'correction_required'")
        if self.failure_mode not in _FAILURE_MODES:
            raise ValueError("invalid synthetic filing failure_mode")

        with self._lock:
            if self.failure_mode == "unavailable":
                raise DependencyUnavailableError(
                    "synthetic filing channel unavailable",
                    code="filing_provider_unavailable",
                )

            key = (intent.tenant_id, intent.submission_id)
            existing = self._records.get(key)
            if existing is not None:
                if existing.intent != intent or existing.document != document:
                    raise ValueError("conflicting filing submission for existing submission_id")
                if self.failure_mode == "lost_response":
                    raise DependencyUnavailableError(
                        "synthetic filing response lost after acceptance",
                        code="filing_response_lost",
                    )
                return existing.receipt

            self._next_seq += 1
            receipt = FilingReceipt(
                tenant_id=intent.tenant_id,
                submission_id=intent.submission_id,
                provider=self._name,
                approval_sha256=intent.approval_sha256,
                receipt_id=f"synthetic-filing-{self._next_seq:06d}",
                outcome=self.outcome,
            )
            self._records[key] = _StoredSubmission(intent=intent, document=document, receipt=receipt)
            self._submissions.append((intent, document))

            if self.failure_mode == "lost_response":
                raise DependencyUnavailableError(
                    "synthetic filing response lost after acceptance",
                    code="filing_response_lost",
                )
            return receipt

    def lookup(self, tenant_id: str, submission_id: str) -> FilingReceipt | None:
        """Query an existing submission receipt without ever issuing a new submission."""
        if self.failure_mode not in _FAILURE_MODES:
            raise ValueError("invalid synthetic filing failure_mode")
        if (
            not isinstance(tenant_id, str)
            or not tenant_id.strip()
            or not isinstance(submission_id, str)
            or not submission_id.strip()
        ):
            return None

        with self._lock:
            self._lookups.append((tenant_id, submission_id))
            if self.failure_mode == "unavailable":
                raise DependencyUnavailableError(
                    "synthetic filing channel unavailable",
                    code="filing_provider_unavailable",
                )
            if self.failure_mode == "lookup_unknown":
                return None

            stored = self._records.get((tenant_id, submission_id))
            if stored is None:
                return None

            receipt = stored.receipt
            if (
                receipt.tenant_id != tenant_id
                or receipt.submission_id != submission_id
                or receipt.provider != self._name
                or receipt.approval_sha256 != stored.intent.approval_sha256
                or receipt.outcome not in ALLOWED_OUTCOMES
                or not isinstance(receipt.receipt_id, str)
                or not receipt.receipt_id.strip()
            ):
                return None
            return receipt


def synthetic_filing_for(config: Any) -> SyntheticFilingProvider | None:
    """Build the synthetic filing adapter only when synthetic providers are enabled."""
    if config is None or getattr(config, "synthetic_providers", False) is not True:
        return None
    return SyntheticFilingProvider(environment=getattr(config, "environment", None))

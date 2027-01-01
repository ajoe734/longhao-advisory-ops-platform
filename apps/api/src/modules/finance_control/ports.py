from __future__ import annotations

from contextlib import closing, contextmanager, nullcontext
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
import os
from pathlib import Path
import sqlite3
from threading import Lock
from typing import TYPE_CHECKING, Any, Protocol

from .domain import ActorContext, ConflictError, DependencyUnavailableError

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

    def query(self, idempotency_key: str) -> RefundProviderResult | None:
        """A ``None`` lookup result is inconclusive and does not prove non-submission."""
        ...


@dataclass(frozen=True)
class RefundDispatchRecord:
    tenant_id: str
    refund_id: str
    terms_sha256: str
    provider_key: str | None
    sent: bool
    held: bool
    provider_refund_ref: str | None = None


class RefundDispatchJournal:
    """Durable refund dispatch ledger kept outside the business database.

    A database restore can roll back a refund to ``approved`` with an empty
    ``provider_idempotency_key`` after an attempt already reached the provider.
    This journal records approved refund terms, binds the first submitted
    provider key, and holds unproven histories so callers cannot swap keys and
    trigger a second payout.
    """

    def __init__(self, *, path: Path | None = None, synthetic: bool = False, lookup_only: bool | None = None) -> None:
        self.is_fake = synthetic
        self._lookup_only = lookup_only
        self._memory = sqlite3.connect(":memory:", check_same_thread=False) if synthetic else None
        self._lock = Lock()
        root = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
        self.path = path if path is not None else root / "longhao" / "refund-dispatch.sqlite3"

    @property
    def lookup_only(self) -> bool:
        if self._lookup_only is not None:
            return self._lookup_only
        return os.environ.get("LONGHAO_REFUND_LOOKUP_ONLY", "0") != "0"

    @contextmanager
    def _transaction(self):
        try:
            if self._memory is None:
                self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with self._lock:
                cm = nullcontext(self._memory) if self._memory is not None else closing(
                    sqlite3.connect(self.path, timeout=10, isolation_level=None)
                )
                with cm as db:
                    if self._memory is None:
                        db.execute("PRAGMA synchronous=FULL")
                    db.execute("BEGIN IMMEDIATE")
                    try:
                        db.execute(
                            """
                            CREATE TABLE IF NOT EXISTS refund_dispatch (
                                tenant_id TEXT NOT NULL,
                                refund_id TEXT NOT NULL,
                                terms_sha256 TEXT NOT NULL,
                                provider_key TEXT,
                                sent INTEGER NOT NULL DEFAULT 0,
                                held INTEGER NOT NULL DEFAULT 0,
                                provider_refund_ref TEXT,
                                PRIMARY KEY (tenant_id, refund_id)
                            )
                            """
                        )
                        db.execute(
                            """
                            CREATE UNIQUE INDEX IF NOT EXISTS ux_refund_dispatch_provider_key
                                ON refund_dispatch (tenant_id, provider_key)
                                WHERE provider_key IS NOT NULL
                            """
                        )
                        yield db
                        db.execute("COMMIT")
                    except BaseException:
                        try:
                            db.execute("ROLLBACK")
                        except sqlite3.Error:
                            pass
                        raise
        except (ConflictError, DependencyUnavailableError):
            raise
        except (sqlite3.Error, OSError):
            raise DependencyUnavailableError(
                "refund dispatch journal unavailable",
                code="refund_journal_unavailable",
            ) from None

    @staticmethod
    def _load(db: sqlite3.Connection, tenant_id: str, refund_id: str) -> RefundDispatchRecord | None:
        row = db.execute(
            """
            SELECT tenant_id, refund_id, terms_sha256, provider_key, sent, held, provider_refund_ref
            FROM refund_dispatch
            WHERE tenant_id = ? AND refund_id = ?
            """,
            (tenant_id, refund_id),
        ).fetchone()
        if row is None:
            return None
        return RefundDispatchRecord(
            tenant_id=row[0],
            refund_id=row[1],
            terms_sha256=row[2],
            provider_key=row[3],
            sent=bool(row[4]),
            held=bool(row[5]),
            provider_refund_ref=row[6],
        )

    @staticmethod
    def _owner_of_key(db: sqlite3.Connection, tenant_id: str, provider_key: str) -> str | None:
        row = db.execute(
            "SELECT refund_id FROM refund_dispatch WHERE tenant_id = ? AND provider_key = ?",
            (tenant_id, provider_key),
        ).fetchone()
        return row[0] if row is not None else None

    def reserve(self, tenant_id: str, refund_id: str, terms_sha256: str) -> None:
        held = 1 if self.lookup_only else 0
        with self._transaction() as db:
            db.execute(
                """
                INSERT INTO refund_dispatch (
                    tenant_id, refund_id, terms_sha256, provider_key, sent, held, provider_refund_ref
                ) VALUES (?, ?, ?, NULL, 0, ?, NULL)
                ON CONFLICT(tenant_id, refund_id) DO NOTHING
                """,
                (tenant_id, refund_id, terms_sha256, held),
            )

    def inspect(self, tenant_id: str, refund_id: str) -> RefundDispatchRecord | None:
        with self._transaction() as db:
            return self._load(db, tenant_id, refund_id)

    def owner_of_key(self, tenant_id: str, provider_key: str) -> str | None:
        with self._transaction() as db:
            return self._owner_of_key(db, tenant_id, provider_key)

    def hold_unproven(self, tenant_id: str, refund_id: str, terms_sha256: str) -> None:
        with self._transaction() as db:
            db.execute(
                """
                INSERT INTO refund_dispatch (
                    tenant_id, refund_id, terms_sha256, provider_key, sent, held, provider_refund_ref
                ) VALUES (?, ?, ?, NULL, 0, 1, NULL)
                ON CONFLICT(tenant_id, refund_id) DO UPDATE SET held = 1
                """,
                (tenant_id, refund_id, terms_sha256),
            )

    def claim_for_submit(
        self,
        tenant_id: str,
        refund_id: str,
        terms_sha256: str,
        provider_key: str,
        *,
        allow_retry_same_key: bool = False,
    ) -> None:
        reason: str | None = None
        code = "refund_reconciliation_required"
        with self._transaction() as db:
            if self.lookup_only:
                db.execute(
                    """
                    INSERT INTO refund_dispatch (
                        tenant_id, refund_id, terms_sha256, provider_key, sent, held, provider_refund_ref
                    ) VALUES (?, ?, ?, NULL, 0, 1, NULL)
                    ON CONFLICT(tenant_id, refund_id) DO UPDATE SET held = 1
                    """,
                    (tenant_id, refund_id, terms_sha256),
                )
                reason = "refund execution history is unproven; query the original provider key for reconciliation"
            else:
                owner = self._owner_of_key(db, tenant_id, provider_key)
                if owner is not None and owner != refund_id:
                    raise ConflictError("provider key already in use", code="provider_idempotency_key_mismatch")
                row = self._load(db, tenant_id, refund_id)
                if row is None:
                    db.execute(
                        """
                        INSERT INTO refund_dispatch (
                            tenant_id, refund_id, terms_sha256, provider_key, sent, held, provider_refund_ref
                        ) VALUES (?, ?, ?, NULL, 0, 1, NULL)
                        """,
                        (tenant_id, refund_id, terms_sha256),
                    )
                    reason = "refund execution history is unproven; query the original provider key for reconciliation"
                elif row.held:
                    reason = "refund execution history is unproven; query the original provider key for reconciliation"
                elif row.terms_sha256 != terms_sha256:
                    db.execute(
                        "UPDATE refund_dispatch SET held = 1 WHERE tenant_id = ? AND refund_id = ?",
                        (tenant_id, refund_id),
                    )
                    reason = "refund execution history is unproven; query the original provider key for reconciliation"
                elif row.provider_key is not None:
                    if row.provider_key != provider_key:
                        raise ConflictError(
                            "provider_idempotency_key must stay constant across retries",
                            code="provider_idempotency_key_mismatch",
                        )
                    if not allow_retry_same_key:
                        reason = "refund execution history is unproven; query the original provider key for reconciliation"
                    else:
                        db.execute(
                            "UPDATE refund_dispatch SET sent = 1 WHERE tenant_id = ? AND refund_id = ?",
                            (tenant_id, refund_id),
                        )
                else:
                    try:
                        cursor = db.execute(
                            """
                            UPDATE refund_dispatch
                            SET provider_key = ?, sent = 1
                            WHERE tenant_id = ? AND refund_id = ?
                              AND provider_key IS NULL AND sent = 0 AND held = 0
                            """,
                            (provider_key, tenant_id, refund_id),
                        )
                    except sqlite3.IntegrityError:
                        raise ConflictError("provider key already in use", code="provider_idempotency_key_mismatch") from None
                    if cursor.rowcount != 1:
                        reason = "refund execution history is unproven; query the original provider key for reconciliation"
        if reason is not None:
            raise ConflictError(reason, code=code)

    def record_known(
        self,
        tenant_id: str,
        refund_id: str,
        terms_sha256: str,
        provider_key: str,
        *,
        provider_refund_ref: str | None = None,
        hold: bool = True,
    ) -> None:
        hold_int = 1 if hold else 0
        with self._transaction() as db:
            owner = self._owner_of_key(db, tenant_id, provider_key)
            if owner is not None and owner != refund_id:
                raise ConflictError("provider key already in use", code="provider_idempotency_key_mismatch")
            row = self._load(db, tenant_id, refund_id)
            try:
                if row is None:
                    db.execute(
                        """
                        INSERT INTO refund_dispatch (
                            tenant_id, refund_id, terms_sha256, provider_key, sent, held, provider_refund_ref
                        ) VALUES (?, ?, ?, ?, 1, ?, ?)
                        """,
                        (tenant_id, refund_id, terms_sha256, provider_key, hold_int, provider_refund_ref),
                    )
                else:
                    if row.provider_key is not None and row.provider_key != provider_key:
                        raise ConflictError(
                            "provider_idempotency_key must stay constant across retries",
                            code="provider_idempotency_key_mismatch",
                        )
                    db.execute(
                        """
                        UPDATE refund_dispatch
                        SET provider_key = COALESCE(provider_key, ?),
                            sent = 1,
                            held = CASE WHEN held > ? THEN held ELSE ? END,
                            provider_refund_ref = COALESCE(provider_refund_ref, ?)
                        WHERE tenant_id = ? AND refund_id = ?
                        """,
                        (provider_key, hold_int, hold_int, provider_refund_ref, tenant_id, refund_id),
                    )
            except sqlite3.IntegrityError:
                raise ConflictError("provider key already in use", code="provider_idempotency_key_mismatch") from None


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
        self.query_calls: list[str] = []
        self.submitted_transfers: list[tuple[str, Decimal, str, str]] = []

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
        self.submitted_transfers.append((idempotency_key, amount, currency, reference))
        outcome = self._outcomes.get(idempotency_key)
        if outcome == "timeout":
            return RefundProviderResult("unknown", None, None)
        if outcome is None:
            raise DependencyUnavailableError("refund provider timed out", code="refund_provider_timeout")
        assert isinstance(outcome, RefundProviderResult)
        return outcome

    def query(self, idempotency_key: str) -> RefundProviderResult | None:
        self.query_calls.append(idempotency_key)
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

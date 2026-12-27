"""Mount payables and what follows them on one runtime. Synthetic composition only."""
from __future__ import annotations

from typing import TYPE_CHECKING

from longhao_platform.app import PlatformRuntime
from modules.payables.composition import compose_payables
from modules.payables.ports import PayableSource

from .http import create_router
from .journal import PaymentJournal, shared_path
from .ports import EvidenceFiles, PaymentRail, SupplierAccounts
from .service import Spending

if TYPE_CHECKING:
    from modules.payables.postgres_repository import PostgresConfig


def compose_spending(runtime: PlatformRuntime, *, source: PayableSource, accounts: SupplierAccounts, rail: PaymentRail,
                     evidence: EvidenceFiles, persistence: PostgresConfig | None = None) -> Spending:
    """With ``persistence`` payables, batches and cost records share one PostgreSQL store, never half of them.

    The payment journal then lies on disk outside that database, one file for every process.
    """
    repository = None
    if persistence is not None:
        from .postgres_repository import SpendingRepository as repository

    payables = compose_payables(runtime, source=source, persistence=persistence, repository=repository)
    service = Spending(runtime, payables, accounts, rail, evidence,
                       PaymentJournal(shared_path() if persistence is not None else None))
    runtime.include_router(create_router(service, runtime.authenticator))
    return service

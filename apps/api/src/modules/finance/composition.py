"""Mount payables and what follows them on one runtime. Synthetic composition only."""
from __future__ import annotations

from longhao_platform.app import PlatformRuntime
from modules.payables.composition import compose_payables
from modules.payables.ports import PayableSource

from .http import create_router
from .ports import EvidenceFiles, PaymentRail, SupplierAccounts
from .service import Spending


def compose_spending(runtime: PlatformRuntime, *, source: PayableSource, accounts: SupplierAccounts, rail: PaymentRail,
                     evidence: EvidenceFiles) -> Spending:
    """Payables stored in PostgreSQL are not accepted here yet: batches and cost records have no tables."""
    service = Spending(runtime, compose_payables(runtime, source=source), accounts, rail, evidence)
    runtime.include_router(create_router(service, runtime.authenticator))
    return service

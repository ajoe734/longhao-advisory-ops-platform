"""Local UC-02 providers. No network calls or production credentials."""
from __future__ import annotations

from datetime import datetime
from threading import RLock
from typing import Literal

from modules.pantheon_intake.domain import ForbiddenError

from .domain import utc_now
from .external_sync import CatalogSyncReceipt, CatalogSyncRequest


class SyntheticCatalogSync:
    """Simulate a separate catalogue. A read never delivers or acknowledges a decision."""

    is_fake = True

    def __init__(self, tenant_id: str, *, clock=utc_now):
        self.tenant_id = tenant_id
        self.clock = clock
        self._lock = RLock()
        self._receipts: dict[tuple[str, str, str], tuple[str, datetime]] = {}

    def acknowledge(self, record_id: str, sync_key: str, *, target: str = "published",
                    result: Literal["accepted", "rejected"] = "accepted") -> None:
        with self._lock:
            self._receipts[record_id, sync_key, target] = (result, self.clock())

    def read(self, request: CatalogSyncRequest) -> CatalogSyncReceipt | None:
        if request.context.tenant_id != self.tenant_id or request.context.principal_type != "staff":
            raise ForbiddenError("catalogue receipt outside caller scope")
        with self._lock:
            receipt = self._receipts.get((request.record_id, request.sync_key, request.target))
        if receipt is None:
            return None
        result, recorded_at = receipt
        return CatalogSyncReceipt(request, result, f"synthetic://catalog-receipt/{request.sync_key}", recorded_at)

"""S02.2 step 5: approval here and receipt by the external catalogue are separate facts.

The port only looks up what LegendFlow recorded for one listing decision. It
never publishes, so asking again cannot create a second approved revision.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol

from modules.pantheon_intake.domain import ActorContext


SYNC_ACTIONS = {"accepted": "external_sync_accepted", "rejected": "external_sync_rejected"}
SYNC_RESULTS = {action: result for result, action in SYNC_ACTIONS.items()}


@dataclass(frozen=True)
class CatalogSyncRequest:
    context: ActorContext
    record_id: str
    portfolio_ref: str
    listing_version: int
    description_revision: int
    source_snapshot_sha256: str
    target: Literal["published", "withdrawn"]
    #: ID of the listing decision being delivered. It is stable across every lookup.
    sync_key: str


@dataclass(frozen=True)
class CatalogSyncReceipt:
    request: CatalogSyncRequest
    result: Literal["accepted", "rejected"]
    receipt_ref: str
    recorded_at: datetime


class CatalogSyncPort(Protocol):
    def read(self, request: CatalogSyncRequest) -> CatalogSyncReceipt | None:
        """Return the recorded outcome of ``sync_key``, or None while it is not known.

        Raise ForbiddenError on denial. An unreachable provider is not a refusal.
        """
        ...


def usable_receipt(
    request: CatalogSyncRequest, receipt: CatalogSyncReceipt | None, decided_at: datetime, now: datetime,
) -> str | None:
    """None when the receipt proves an outcome, otherwise why it does not."""
    if receipt is None:
        return "no_receipt"
    if (
        not isinstance(receipt, CatalogSyncReceipt) or receipt.request != request or receipt.result not in SYNC_ACTIONS
        or not isinstance(receipt.receipt_ref, str) or not 0 < len(receipt.receipt_ref.strip()) <= 500
        or not isinstance(receipt.recorded_at, datetime) or receipt.recorded_at.utcoffset() is None
        or not decided_at <= receipt.recorded_at <= now
    ):
        return "unverified"
    return None

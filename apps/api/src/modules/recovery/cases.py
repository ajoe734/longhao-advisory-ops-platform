"""Inventory reads and the wire time format shared by the UC-21 workbenches."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable, Iterable
from uuid import UUID

from longhao_platform.types import PlatformError


def wire(value: datetime) -> str:
    """The published API format. Every stored and returned time uses it."""
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def recorded(store: Any, tenant: UUID, aggregate: str) -> set[UUID]:
    """Every case of this type with a committed version."""
    reader = getattr(store, "cases", None)
    if reader is not None:
        return set(reader(tenant, aggregate))
    return {event.aggregate_id for event in store.outbox(tenant) if event.aggregate_type == aggregate}


def inventory(source: object, method: str, tenant: UUID) -> tuple[UUID, ...]:
    """The owner's case numbers. A source that cannot list never looks like an empty queue."""
    reader = getattr(source, method, None)
    if reader is None:
        raise PlatformError(503, "GOVERNANCE_LIST_UNAVAILABLE", "來源尚未提供案件清單，請以案號查詢。", retryable=True)
    return tuple(dict.fromkeys(reader(tenant)))


def visible(uids: Iterable[UUID], read: Callable[[UUID], dict], denied: str) -> dict:
    """Rows this person may read now. A row that cannot be shown is counted, never dropped silently."""
    uids, items, unreadable, refused = tuple(uids), [], 0, 0
    for uid in uids:
        try:
            items.append(read(uid))
        except PlatformError as exc:
            if exc.status in (403, 404):
                refused += 1
            elif exc.status in (409, 412, 503):
                unreadable += 1
            else:
                raise
    if uids and refused == len(uids):
        raise PlatformError(403, denied)
    return {"items": items, "unreadable": unreadable}

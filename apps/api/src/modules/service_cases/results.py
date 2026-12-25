"""What a M13 command or query returns to its caller."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from .domain import DomainError


@dataclass(frozen=True)
class Notice:
    asset_id: str
    state: str
    occurred_at: datetime


@dataclass(frozen=True)
class ServiceResponse:
    data: dict[str, Any]
    status: int = 200
    etag: str | None = None
    idempotency_replayed: bool = False
    closure_block: str | None = None
    notice: Notice | None = None


@dataclass
class Outcome:
    value: dict[str, Any]
    status: int
    aggregate_type: str
    aggregate_id: str | None
    aggregate_version: int | None
    error: DomainError | None = None

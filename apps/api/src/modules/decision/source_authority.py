"""Read-only decision event authority. No provider endpoint is connected yet."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol


@dataclass(frozen=True)
class EventKey:
    tenant_id: str
    kind: str
    portfolio_ref: str
    owner_ref: str
    agent_ref: str
    pool_ref: str | None
    event_id: str
    event_version: int
    agent_ref_version: str | None = None


@dataclass(frozen=True)
class AuthorityEvent:
    key: EventKey
    payload_sha256: str
    source_time: datetime


@dataclass(frozen=True)
class SourceCondition:
    key: EventKey
    state: Literal["expired", "withdrawn"]
    version: int
    source_time: datetime


class SourceAuthority(Protocol):
    def condition(self, key: EventKey) -> SourceCondition | None:
        """An explicit source notice for this event, independent of active bindings."""
        ...


    def lookup(self, key: EventKey) -> AuthorityEvent | None:
        """None is an explicit negative answer. Raise on indeterminate results."""
        ...


@dataclass(frozen=True)
class Verification:
    state: str
    reason: str
    authority: AuthorityEvent | None = None

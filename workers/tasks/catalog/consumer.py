"""Consume the catalogue stream separately from research candidate intake."""
from __future__ import annotations

from dataclasses import dataclass
from threading import RLock

from longhao_platform.types import PlatformError
from modules.catalog.domain import canonical_hash


@dataclass(frozen=True)
class Result:
    status: str
    result_code: str


class CatalogConsumer:
    """In-process inbox for one registered target. Other aggregates keep their own consumers."""

    def __init__(self, registry, tenant_id, target, other, apply):
        self.registry = registry
        self.tenant_id = tenant_id
        self.target = target
        self.other = other
        self.apply = apply
        self._lock = RLock()
        self._inbox = {}

    def consume(self, envelope):
        if envelope.get("aggregate_type") != "portfolio_catalog":
            return self.other.consume(envelope)
        definition = self.registry.require(
            envelope["event_type"], producer="M05", aggregate_type="portfolio_catalog",
        )
        if self.target not in definition.consumers or envelope.get("tenant_id") != self.tenant_id:
            raise PlatformError(403, "CATALOG_EVENT_OUTSIDE_SCOPE")
        self.registry.validate(envelope)
        payload = envelope["payload"]
        if (payload["portfolio_catalog_id"] != envelope["aggregate_id"]
                or canonical_hash(payload) != envelope["payload_sha256"]):
            raise PlatformError(409, "CATALOG_EVENT_BINDING_MISMATCH")
        key = envelope["event_id"]
        digest = canonical_hash(envelope)
        with self._lock:
            existing = self._inbox.get(key)
            if existing:
                if existing[0] != digest:
                    raise PlatformError(409, "CATALOG_EVENT_REPLAY_MISMATCH")
                return Result("duplicate", existing[1])
            code = self.apply(envelope)
            if code is None:
                return Result("retry", "catalog_source_unavailable")
            self._inbox[key] = (digest, code)
            return Result("applied", code)

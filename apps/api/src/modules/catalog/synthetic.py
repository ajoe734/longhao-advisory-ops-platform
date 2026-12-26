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
        self._latest = {}

    def receive(self, envelope):
        """Track delivered revisions. Transport alone never proves external acceptance."""
        record_id = envelope["aggregate_id"]
        with self._lock:
            previous = self._latest.get(record_id)
            if previous and previous[0] >= envelope["sequence_no"]:
                return "stale_sequence_ignored"
            self._latest[record_id] = (envelope["sequence_no"], envelope["event_type"], envelope["event_id"])
            return "catalog_revision_received"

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


class SyntheticServiceLinks:
    """Authoritative synthetic link snapshots per model, updated by the fixture provider."""

    is_fake = True

    def __init__(self, tenant_id, people, scopes_for, *, clock=utc_now):
        self.tenant_id = tenant_id
        self.people = people
        self.scopes_for = scopes_for
        self.clock = clock
        self._lock = RLock()
        self._rows = {}

    def replace(self, portfolio_ref, links):
        """One complete provider revision. Missing and confirmed empty are distinct."""
        with self._lock:
            previous = self._rows.get(portfolio_ref)
            revision = previous[0] + 1 if previous else 1
            self._rows[portfolio_ref] = (revision, self.clock(), tuple(links))

    def read(self, request):
        from datetime import timedelta

        from .identity import IMPACT_SCOPE, STAFF_ROLES
        from .service_impact import ServiceLinkSnapshot

        actor = request.context
        identity = self.people.identities.get((actor.tenant_id, actor.actor_id))
        if (actor.tenant_id != self.tenant_id or actor.principal_type != "staff" or actor.purpose != "operations"
                or not isinstance(actor.scopes, frozenset) or IMPACT_SCOPE not in actor.scopes
                or actor.roles.isdisjoint(STAFF_ROLES) or identity is None or not request.portfolio_ref):
            raise ForbiddenError("service links outside caller scope")
        current = self.people.access_principal(identity.principal)
        if (not current.enabled or current.roles != actor.roles
                or IMPACT_SCOPE not in self.scopes_for(current)):
            raise ForbiddenError("service links grant revoked")
        with self._lock:
            snapshot = self._rows.get(request.portfolio_ref)
        if snapshot is None:
            return None
        revision, observed_at, links = snapshot
        return ServiceLinkSnapshot(request, revision, observed_at, observed_at + timedelta(hours=1), True, links)

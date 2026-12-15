"""Offline UX5-OPS drill. Only this run's synthetic M10 data may be restored."""
from __future__ import annotations

from contextlib import closing
from dataclasses import asdict, replace
from datetime import timedelta
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import shutil
import sqlite3
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    sys.path[:0] = [str(root / "apps/api/src"), str(root)]

from longhao_platform.app import SyntheticAuthenticator
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from longhao_platform.synthetic_world import AssetRecord, SyntheticWorld
from longhao_platform.types import Request
from modules.crm.domain import ActorContext, DomainError, canonical_hash, new_id, utc_now, wire_time
from modules.crm.ports import FakeEvidencePort
from modules.crm.repository import SqliteRepository
from modules.crm.synthetic_sources import SyntheticSourceInputs
from modules.crm.ux_sources import SourceCrmService
from workers.tasks.crm.consumer import M10EventConsumer
from workers.tasks.crm.tasks import LocalEventBus, OutboxPublisher

DATABASE = "crm.sqlite3"
EVIDENCE = "activity.json"
FORMAT_VERSION = 1
FAULTS = ("corrupt-db", "missing-db", "missing-evidence", "corrupt-evidence", "incompatible-version")


class DrillError(Exception):
    """Safe to report without including local paths or record contents."""


def _require(condition, code):
    if not condition:
        raise DrillError(code)


class DrillBus(LocalEventBus):
    """Count attempts before LocalEventBus deduplicates by event ID."""

    def __init__(self):
        super().__init__()
        self.calls = 0
        self.sealed = False

    def publish(self, envelope):
        self.calls += 1
        _require(not self.sealed, "publish_during_recovery")
        return super().publish(envelope)


def _actor(key: str) -> ActorContext:
    principal = SyntheticAuthenticator().authenticate(
        Request("POST", "/crm", {"authorization": PERSONAS_BY_KEY[key].authorization})
    )
    return ActorContext(str(principal.tenant_id), str(principal.actor_id), principal.roles)


def _service(directory: Path, world: SyntheticWorld) -> SourceCrmService:
    evidence = FakeEvidencePort()
    for asset in world.assets.values():
        evidence.register(world.tenant_id, asset.asset_id)
    return SourceCrmService(
        SqliteRepository(directory / DATABASE), evidence,
        source_inputs=SyntheticSourceInputs(world, utc_now()),
    )


def _generate(service):
    return service.generate_source(
        _actor("sales-supervisor"), "S07", {"number": 1},
        expected_version=1, key="drill-source", correlation_id=new_id(),
    )


def _recommend(service, actor, opportunity_id, *, key="drill-offer", body=None):
    return service.change_source_case(
        actor, opportunity_id, body or {"action": "recommend"}, expected_version=2, key=key, correlation_id=new_id(),
    )


def _seed(source: Path, bus: DrillBus):
    world = SyntheticWorld()
    service = _service(source, world)
    batch = _generate(service)
    owner = _actor("sales")
    decision = next(row for row in batch.data["decisions"] if row["owner_id"] == owner.actor_id)
    opportunity_id = decision["opportunity_id"]
    asset = world.register_asset(
        "UX5-OPS synthetic follow-up", classification="customer_confidential",
        customer_id=decision["customer_id"], content="Synthetic request for an advisory plan.",
    )
    service.evidence.register(owner.tenant_id, asset.asset_id)
    (source / EVIDENCE).write_text(json.dumps(asdict(asset)), encoding="utf-8")
    now = utc_now()
    service.record_sales_activity(
        owner, opportunity_id, {
            "activity_type": "follow_up", "occurred_at": wire_time(now),
            "activity_evidence_asset_id": asset.asset_id, "needs_summary": "Synthetic plan inquiry",
            "next_action": "review", "next_action_due_at": wire_time(now + timedelta(days=1)),
            "outcome": "follow_up",
        }, expected_version=1, idempotency_key="drill-activity",
    )
    offer = _recommend(service, owner, opportunity_id)
    repo = service.repository
    published = OutboxPublisher(repo, bus).run_once("drill-seed")
    _require(published.processed == bus.calls == len(bus.envelopes) > 0, "publish_incomplete")
    bus.sealed = True
    consumer = M10EventConsumer(repo, service)
    for envelope in bus.envelopes.values():
        _require(consumer.consume(envelope).status == "applied", "inbox_incomplete")
    return _measure(repo.snapshot(), asset, bus), batch, offer


def _measure(state, asset: AssetRecord, bus: DrillBus) -> dict:
    activities = list(state.activities.values())
    _require(len(activities) == 1, "activity_count")
    activity = activities[0]
    _require(
        activity.evidence_asset_id == asset.asset_id and activity.customer_id == asset.customer_id
        and any(item.evidence_refs == (asset.asset_id,) and item.tenant_id == activity.tenant_id
                and item.opportunity_id == activity.opportunity_id for item in state.work_items.values())
        and sha256(asset.content.encode()).hexdigest() == asset.sha256,
        "evidence_mismatch",
    )
    events = {row.event_id: row.envelope() for row in state.outbox.values() if row.status == "published"}
    _require(events == bus.envelopes and len(events) == len(state.outbox), "outbox_mismatch")
    for event in events.values():
        receipt = state.inbox.get((event["tenant_id"], "M10", event["producer"], event["event_id"]))
        _require(receipt and receipt.status == "applied" and receipt.payload_sha256 == event["payload_sha256"],
                 "inbox_mismatch")

    # Include composite keys in the logical hashes, independently of SQLite page layout.
    rows = {key: sorted(value.items()) if isinstance(value, dict) else value
            for key, value in asdict(state).items() if value}
    offers = [row.offer for row in state.source_assignments.values()]
    _require(offers and all(row.currency == "TWD" for row in offers), "unexpected_offer_currency")
    return {
        "counts": {key: len(value) for key, value in rows.items()},
        "sha256": {key: canonical_hash(value) for key, value in rows.items()},
        "asset_sha256": asset.sha256,
        "assigned_offer_twd": str(sum(Decimal(row.amount) for row in offers)),
        "published": len(events),
        "fake_publish_calls": bus.calls,
    }

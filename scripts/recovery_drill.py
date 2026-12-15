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


def _backup(source: Path, backup: Path) -> dict:
    # SqliteRepository uses WAL. A filesystem copy of the main live file could miss commits.
    with closing(sqlite3.connect((source / DATABASE).as_uri() + "?mode=ro", uri=True)) as live, \
            closing(sqlite3.connect(backup / DATABASE)) as image:
        live.backup(image)
    shutil.copyfile(source / EVIDENCE, backup / EVIDENCE)
    hashes = {name: sha256((backup / name).read_bytes()).hexdigest() for name in (DATABASE, EVIDENCE)}
    manifest = {"format_version": FORMAT_VERSION, "sha256": hashes}
    (backup / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return manifest


def _damage(backup: Path, fault: str) -> None:
    if fault == "incompatible-version":
        path = backup / "manifest.json"
        manifest = json.loads(path.read_text(encoding="utf-8"))
        manifest["format_version"] += 1
        path.write_text(json.dumps(manifest), encoding="utf-8")
    else:
        path = backup / (DATABASE if fault.endswith("-db") else EVIDENCE)
        if fault.startswith("missing-"):
            path.unlink()
        else:
            path.write_bytes(b"damaged")


def _restore(backup: Path, target: Path, trusted: dict):
    try:
        manifest = json.loads((backup / "manifest.json").read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError) as error:
        raise DrillError("missing_or_invalid_manifest") from error
    # JSON true and 1.0 compare equal to 1 in Python but are not format IDs.
    version = manifest.get("format_version") if isinstance(manifest, dict) else None
    _require(type(version) is int and version == FORMAT_VERSION, "incompatible_version")
    _require(manifest == trusted, "manifest_mismatch")
    # M10 decodes pickle. Only open a fresh copy pinned to THIS run, even if
    # a damaged backup supplies a new, internally consistent manifest.
    for name in (DATABASE, EVIDENCE):
        path = target / name
        try:
            shutil.copyfile(backup / name, path)
        except FileNotFoundError as error:
            raise DrillError(f"missing:{name}") from error
        _require(sha256(path.read_bytes()).hexdigest() == trusted["sha256"][name], f"corrupt:{name}")
    with closing(sqlite3.connect((target / DATABASE).as_uri() + "?mode=ro", uri=True)) as db:
        _require(db.execute("PRAGMA integrity_check").fetchall() == [("ok",)], "sqlite_integrity")
    world = SyntheticWorld()
    record = json.loads((target / EVIDENCE).read_text(encoding="utf-8"))
    digest = record.pop("sha256")
    asset = world.register_asset(**record)
    _require(asset.sha256 == digest, "asset_digest")
    return _service(target, world), asset


def _replay(service, bus, batch, offer):
    repo = service.repository
    opportunity_id = offer.data["opportunity"]["id"]
    actor = _actor("sales")
    case = service.get_source_case(actor, opportunity_id, correlation_id=new_id())
    _require(case == offer, "owner_readback")
    _require(_generate(service) == replace(batch, idempotency_replayed=True), "source_receipt")
    _require(_recommend(service, actor, opportunity_id) == replace(offer, idempotency_replayed=True),
             "offer_receipt")
    consumer = M10EventConsumer(repo, service)
    duplicates = 0
    for event in repo.snapshot().outbox.values():
        _require(consumer.consume(event.envelope()).status == "duplicate", "inbox_reapplied")
        duplicates += 1
    result = OutboxPublisher(repo, bus).run_once("drill-replay")
    _require(not any(asdict(result).values()), "outbox_reprocessed")
    return duplicates


def _isolation(service, opportunity_id: str) -> dict:
    owner = _actor("sales")
    other = _actor("sales-2")
    foreign = replace(owner, tenant_id=new_id())
    revoked = replace(owner, roles=frozenset())
    probes = {
        "wrong_owner": (403, lambda: _recommend(service, other, opportunity_id)),
        "wrong_tenant": (404, lambda: _recommend(service, foreign, opportunity_id)),
        "revoked_role": (403, lambda: _recommend(service, revoked, opportunity_id)),
        "changed_body": (409, lambda: _recommend(service, owner, opportunity_id,
                                                body={"action": "close_failed", "outcome": "declined"})),
        "stale_version": (412, lambda: _recommend(service, owner, opportunity_id, key="drill-new-offer")),
    }
    state = service.repository.snapshot()
    rejected = {}
    for name, (status, command) in probes.items():
        try:
            command()
        except DomainError as error:
            _require(error.status == status, f"unexpected_rejection:{name}")
            rejected[name] = error.status
        else:
            raise DrillError(f"unexpected_success:{name}")
    after = service.repository.snapshot()
    # Rejected commands append security audit records. Nothing else may change.
    added = after.audit_events[len(state.audit_events):]
    _require(len(added) == len(probes) and all(row.result == "rejected" for row in added), "rejection_audit")
    _require(replace(after, audit_events=after.audit_events[:-len(added)]) == state, "rejection_mutated_state")
    return rejected


def _elapsed_ms(start: float) -> float:
    return round((perf_counter() - start) * 1000, 3)


def run_drill(fault: str | None = None) -> dict:
    """No environment-configured database, import directory or external provider."""
    _require(fault is None or fault in FAULTS, "invalid_fault")
    bus = DrillBus()
    with TemporaryDirectory(prefix="ux5-backup-") as archive:
        backup = Path(archive)
        with TemporaryDirectory(prefix="ux5-source-") as source:
            before, batch, offer = _seed(Path(source), bus)
            point = wire_time(utc_now())
            start = perf_counter()
            trusted = _backup(Path(source), backup)
            backup_ms = _elapsed_ms(start)
        # The live directory has been removed. Never seed the destination.
        if fault:
            _damage(backup, fault)
        start = perf_counter()
        with TemporaryDirectory(prefix="ux5-restore-") as fresh:
            service, asset = _restore(backup, Path(fresh), trusted)
            restored = _measure(service.repository.snapshot(), asset, bus)
            _require(restored == before, "restored_state_mismatch")
            restore_ms = _elapsed_ms(start)
            duplicates = _replay(service, bus, batch, offer)
            replayed = _measure(service.repository.snapshot(), asset, bus)
            _require(replayed == before, "replay_changed_state")
            rejected = _isolation(service, offer.data["opportunity"]["id"])
            _require(bus.calls == before["fake_publish_calls"], "extra_publish")
    return {
        "scope": "synthetic M10 SQLite + LocalEventBus", "recovery_point_utc": point,
        "backup_ms": backup_ms, "restore_and_verify_ms": restore_ms, "backup": trusted,
        "before": before, "restored": restored, "after_replay": replayed,
        "duplicate_inbox": duplicates, "rejections": rejected,
    }


def main(args: list[str]) -> int:
    usage = "python3 scripts/recovery_drill.py [--fault " + "|".join(FAULTS) + "]"
    if args == ["--help"]:
        print(usage)
        return 0
    if args and not (len(args) == 2 and args[0] == "--fault" and args[1] in FAULTS):
        print(usage, file=sys.stderr)
        return 2
    start = perf_counter()
    report = {"started_utc": wire_time(utc_now()), "fault": args[1] if args else None}
    try:
        report.update(run_drill(report["fault"]), status="passed")
    except DrillError as error:
        report.update(status="failed", reason=str(error))
    except (OSError, ValueError, sqlite3.Error, DomainError) as error:
        report.update(status="failed", reason=type(error).__name__)
    print(json.dumps({**report, "elapsed_ms": _elapsed_ms(start)}, sort_keys=True))
    return int(report["status"] != "passed")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

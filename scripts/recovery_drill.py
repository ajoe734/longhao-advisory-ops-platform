"""Isolated UX5-OPS drill. Only this run's synthetic data may be restored."""
from __future__ import annotations

from contextlib import closing
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta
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
    # The PostgreSQL helper shares this module's DrillError and manifest checks.
    from scripts.recovery_drill import main
    sys.exit(main(sys.argv[1:]))

from longhao_platform.app import SyntheticAuthenticator
from longhao_platform.synthetic_identities import PERSONAS, PERSONAS_BY_KEY
from longhao_platform.synthetic_world import AssetRecord, SyntheticWorld
from longhao_platform.types import PlatformError, Principal, Request
from modules.crm.domain import ActorContext, DomainError, canonical_hash, new_id, utc_now, wire_time
from modules.crm.ports import FakeEvidencePort
from modules.crm.repository import SqliteRepository
from modules.crm.synthetic_sources import SyntheticSourceInputs
from modules.crm.ux_sources import SourceCrmService
from modules.people.policy import CLASSIFICATION, PURPOSE, SIGNING_ROLE, ResearchWork, StaffIdentity
from modules.people.repository import SQLitePeopleRepository
from modules.people.service import PeopleService
from workers.tasks.crm.consumer import M10EventConsumer
from workers.tasks.crm.tasks import LocalEventBus, OutboxPublisher

DATABASE = "crm.sqlite3"
EVIDENCE = "activity.json"
PEOPLE_DATABASE = "people.sqlite3"
PEOPLE_EVIDENCE = "governance.json"
SOURCES = {
    "m10": (DATABASE, EVIDENCE), "people": (PEOPLE_DATABASE, PEOPLE_EVIDENCE),
    "governance": ("governance.dump", "controls.json"),
    "finance": ("finance.dump", "balances.json"),
}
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


def _principal(key: str, method: str = "GET", path: str = "/api/v1/people/staff") -> Principal:
    return SyntheticAuthenticator().authenticate(
        Request(method, path, {"authorization": PERSONAS_BY_KEY[key].authorization})
    )


def _actor(key: str) -> ActorContext:
    principal = _principal(key, "POST", "/crm")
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


@dataclass(frozen=True)
class DrillResearchQueue:
    """One synthetic report reference, with no M07 runtime or provider."""

    tenant: str
    report: ResearchWork

    def list_for_tenant(self, tenant: str) -> list[ResearchWork]:
        return [self.report] if tenant == self.tenant else []


def _people_service(directory: Path, world: SyntheticWorld, asset: AssetRecord) -> PeopleService:
    record = json.loads(asset.content)
    report = ResearchWork(record["version_id"], "Synthetic report", (), "ready_to_sign",
                          datetime.fromisoformat(record["valid_until"]))
    return PeopleService(
        [StaffIdentity(persona.principal(), persona.label) for persona in PERSONAS if persona.actor_type == "human"],
        DrillResearchQueue(world.tenant_id, report),
        lambda tenant, ref: tenant == world.tenant_id and ref in world.assets,
        repository=SQLitePeopleRepository(directory / PEOPLE_DATABASE),
    )


def _authority(service: PeopleService, asset: AssetRecord) -> dict:
    issued = _principal("analyst-signer")
    current = service.access_principal(issued)
    record = json.loads(asset.content)
    version = record["version_id"]
    staff = service.get_staff(_principal("hr-supervisor"), str(issued.actor_id)).body["staff"]
    _require(staff["roles"] == sorted(current.roles), "people_roles_mismatch")
    access = service.recovery_access(issued)
    _require(access.signer_resources == ({version} if SIGNING_ROLE in current.roles else set()),
             "people_signature_scope")
    return {
        "employment": staff["employment"], "enabled": current.enabled, "roles": sorted(current.roles),
        "can_recover_signature": access.covers_signature(version),
        "signing_denial": service.signing_denial(
            str(issued.tenant_id), str(issued.actor_id), version, (), record["credential_id"],
            PURPOSE, CLASSIFICATION, service.clock(),
        ),
        "visible_work": len(service.list_work(current).body["items"]),
    }


def _seed_people(source: Path):
    world = SyntheticWorld()
    now = utc_now()
    until = wire_time(now + timedelta(days=1))
    version, credential = new_id(), new_id()
    asset = world.register_asset("UX5-OPS synthetic governance", content=json.dumps({
        "version_id": version, "credential_id": credential, "valid_until": until,
    }))
    (source / PEOPLE_EVIDENCE).write_text(json.dumps(asdict(asset)), encoding="utf-8")
    service = _people_service(source, world, asset)
    maker, checker = _principal("hr-operator"), _principal("hr-supervisor")
    staff_id = str(_principal("analyst-signer").actor_id)

    def approve(kind: str, details: dict):
        proposal = service.request_change(maker, staff_id, {
            "kind": kind, "details": details, "reason": "Synthetic " + kind,
            "effective_at": wire_time(now), "evidence_id": asset.asset_id,
        }, service.get_staff(maker, staff_id).revision, "drill-request-" + kind)
        decision = service.decide_change(checker, proposal.body["id"], {
            "decision": "approve", "reason": "Synthetic independent review",
        }, proposal.revision, "drill-approve-" + kind)
        _require(not proposal.replayed and not decision.replayed and decision.body["state"] == "approved",
                 "people_approval")

    approve("qualification", {"credential_id": credential, "valid_until": until})
    approve("training", {"course_code": PURPOSE, "valid_until": until})
    approve("review", {"review_due_at": until})
    approve("grant", {"role": SIGNING_ROLE, "purpose": PURPOSE, "classification": CLASSIFICATION,
                      "resource_id": version, "valid_until": until})
    supervisor = _principal("research-supervisor")
    work, = service.list_work(supervisor).body["items"]
    service.change_work(supervisor, version, {
        "action": "assign", "assignee_id": staff_id, "reason": "Synthetic assignment", "evidence_id": asset.asset_id,
    }, work["revision"], "drill-assign")
    active = _authority(service, asset)
    _require(active["enabled"] and SIGNING_ROLE in active["roles"] and active["can_recover_signature"]
             and active["signing_denial"] is None and active["visible_work"] == 1, "people_grant_inactive")
    approve("revoke", {"role": SIGNING_ROLE})
    return _measure_people(service, asset), active


def _people_records(db: sqlite3.Connection) -> dict:
    cursor = db.cursor()
    cursor.row_factory = sqlite3.Row
    return {
        "staff_work_projection": [dict(row) for row in cursor.execute("SELECT * FROM staff_work_projection ORDER BY tenant")],
        "people_command": [dict(row) for row in cursor.execute("SELECT * FROM people_command ORDER BY sequence")],
    }


def _measure_people(service: PeopleService, asset: AssetRecord) -> dict:
    repo = service.repository
    issued = _principal("analyst-signer")
    tenant, staff_id = str(issued.tenant_id), str(issued.actor_id)
    projection = repo.read(tenant)
    detail = service.get_staff(_principal("hr-supervisor"), staff_id)
    work, = service.list_work(_principal("research-supervisor")).body["items"]
    authority = _authority(service, asset)
    _require(authority["enabled"] and authority["employment"] == "active" and authority["roles"] == ["analyst"]
             and not authority["can_recover_signature"] and authority["signing_denial"] == "PEOPLE_ROLE_OUT_OF_SCOPE"
             and not authority["visible_work"], "people_revocation_lost")

    # The command ledger is the immutable audit and receipt store. Reconstruct
    # the published histories from it without running any command on the copy.
    with closing(sqlite3.connect(repo.path.as_uri() + "?mode=ro", uri=True)) as db:
        records = _people_records(db)
    stored, commands = records["staff_work_projection"], records["people_command"]
    _require(len(stored) == 1 and stored[0]["tenant"] == tenant
             and all(row["tenant"] == tenant for row in commands), "people_tenant_mismatch")
    history = [json.loads(row["body"]) for row in commands if row["event_type"] == "people.change_approved"]
    assignments = [json.loads(row["body"]) for row in commands if row["event_type"] == "people.work_assign"]
    _require([row["kind"] for row in history] == ["qualification", "training", "review", "grant", "revoke"]
             and history == detail.body["history"] and detail.revision == 11
             and all(row["evidence_id"] == asset.asset_id and row["maker_id"] != row["checker_id"] for row in history)
             and len(commands) == 11 and len(assignments) == 1, "people_history_mismatch")
    assignment = assignments[0]
    _require(assignment["report_version_id"] == work["report_version_id"]
             and assignment["assignee_id"] == work["assignee_id"] == staff_id
             and assignment["history"] == work["history"] and work["history"][0]["evidence_id"] == asset.asset_id,
             "people_work_mismatch")
    rows = asdict(projection)
    for item in rows["work"].values():
        item["recusals"] = sorted(item["recusals"])
    rows.update({
        **records, "history": history, "work_history": work["history"], "authority": {staff_id: authority},
    })
    return {
        "counts": {key: len(value) for key, value in rows.items()},
        "sha256": {key: canonical_hash(value) for key, value in rows.items()},
        "asset_sha256": asset.sha256, "authority": authority,
    }


def _schema_digest(db: sqlite3.Connection) -> str:
    # Include indexes and immutability triggers. The repository constructor
    # creates missing objects, which could otherwise hide an incomplete image.
    return canonical_hash(db.execute(
        "SELECT type, name, tbl_name, sql FROM sqlite_schema ORDER BY type, name"
    ).fetchall())


def _backup(source: Path, backup: Path, *, dataset: str = "m10") -> dict:
    database, evidence = SOURCES[dataset]
    manifest = {"format_version": FORMAT_VERSION}
    # SqliteRepository uses WAL. A filesystem copy of the main live file could miss commits.
    with closing(sqlite3.connect((source / database).as_uri() + "?mode=ro", uri=True)) as live, \
            closing(sqlite3.connect(backup / database)) as image:
        if dataset == "people":
            manifest["schema_sha256"] = _schema_digest(live)
            manifest["records_sha256"] = canonical_hash(_people_records(live))
        live.backup(image)
    # Evidence is a byte-for-byte copy. Pin the original before copying it.
    manifest["sha256"] = {
        database: sha256((backup / database).read_bytes()).hexdigest(),
        evidence: sha256((source / evidence).read_bytes()).hexdigest(),
    }
    shutil.copyfile(source / evidence, backup / evidence)
    (backup / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return manifest


def _damage(backup: Path, fault: str, *, dataset: str = "m10") -> None:
    if fault == "incompatible-version":
        path = backup / "manifest.json"
        manifest = json.loads(path.read_text(encoding="utf-8"))
        manifest["format_version"] += 1
        path.write_text(json.dumps(manifest), encoding="utf-8")
    else:
        database, evidence = SOURCES[dataset]
        path = backup / (database if fault.endswith("-db") else evidence)
        if fault.startswith("missing-"):
            path.unlink()
        else:
            path.write_bytes(b"damaged")


def _verify_manifest(backup: Path, trusted: dict, dataset: str):
    database, evidence = SOURCES[dataset]
    try:
        manifest = json.loads((backup / "manifest.json").read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError) as error:
        raise DrillError("missing_or_invalid_manifest") from error
    # JSON true and 1.0 compare equal to 1 in Python but are not format IDs.
    version = manifest.get("format_version") if isinstance(manifest, dict) else None
    _require(type(version) is int and version == FORMAT_VERSION, "incompatible_version")
    _require(manifest == trusted and set(manifest["sha256"]) == {database, evidence}, "manifest_mismatch")


def _restore(backup: Path, target: Path, trusted: dict, *, dataset: str = "m10"):
    database, evidence = SOURCES[dataset]
    _verify_manifest(backup, trusted, dataset)
    # M10 decodes pickle. Only open a fresh copy pinned to THIS run, even if
    # a damaged backup supplies a new, internally consistent manifest.
    for name in (database, evidence):
        path = target / name
        try:
            shutil.copyfile(backup / name, path)
        except FileNotFoundError as error:
            raise DrillError(f"missing:{name}") from error
        _require(sha256(path.read_bytes()).hexdigest() == trusted["sha256"][name], f"corrupt:{name}")
    with closing(sqlite3.connect((target / database).as_uri() + "?mode=ro", uri=True)) as db:
        _require(db.execute("PRAGMA integrity_check").fetchall() == [("ok",)], "sqlite_integrity")
        if dataset == "people":
            _require(_schema_digest(db) == trusted.get("schema_sha256"), "incompatible_people_schema")
            _require(canonical_hash(_people_records(db)) == trusted.get("records_sha256"), "people_records_mismatch")
    world = SyntheticWorld()
    record = json.loads((target / evidence).read_text(encoding="utf-8"))
    digest = record.pop("sha256")
    asset = world.register_asset(**record)
    _require(asset.sha256 == digest, "asset_digest")
    if dataset == "people":
        return _people_service(target, world, asset), asset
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


def run_drill(fault: str | None = None, *, source: str = "m10") -> dict:
    """No environment-configured database, import directory or external provider."""
    _require(source in SOURCES, "invalid_source")
    _require(fault is None or fault in FAULTS or (source in ("governance", "finance") and fault == "restore-failed"),
             "invalid_fault")
    if source == "finance":
        from scripts.recovery_finance_drill import run_finance
        return run_finance(fault)
    if source == "governance":
        from scripts.recovery_governance_drill import run_governance
        return run_governance(fault)
    with TemporaryDirectory(prefix="ux5-backup-") as archive:
        backup = Path(archive)
        with TemporaryDirectory(prefix="ux5-source-") as live:
            if source == "people":
                before, active = _seed_people(Path(live))
            else:
                bus = DrillBus()
                before, batch, offer = _seed(Path(live), bus)
            point = wire_time(utc_now())
            start = perf_counter()
            trusted = _backup(Path(live), backup, dataset=source)
            backup_ms = _elapsed_ms(start)
        # The live directory has been removed. Never seed the destination.
        if fault:
            _damage(backup, fault, dataset=source)
        start = perf_counter()
        with TemporaryDirectory(prefix="ux5-restore-") as fresh:
            service, asset = _restore(backup, Path(fresh), trusted, dataset=source)
            if source == "people":
                restored = _measure_people(service, asset)
            else:
                restored = _measure(service.repository.snapshot(), asset, bus)
            _require(restored == before, "restored_state_mismatch")
            restore_ms = _elapsed_ms(start)
            if source == "people":
                extra = {"scope": "synthetic People SQLite", "before_revoke": active,
                         "commands_added": restored["counts"]["people_command"] - before["counts"]["people_command"]}
            else:
                duplicates = _replay(service, bus, batch, offer)
                replayed = _measure(service.repository.snapshot(), asset, bus)
                _require(replayed == before, "replay_changed_state")
                rejected = _isolation(service, offer.data["opportunity"]["id"])
                _require(bus.calls == before["fake_publish_calls"], "extra_publish")
                extra = {"scope": "synthetic M10 SQLite + LocalEventBus", "after_replay": replayed,
                         "duplicate_inbox": duplicates, "rejections": rejected}
    return {
        "source": source, "recovery_point_utc": point,
        "backup_ms": backup_ms, "restore_and_verify_ms": restore_ms, "backup": trusted,
        "before": before, "restored": restored, **extra,
    }


def main(args: list[str]) -> int:
    usage = (f"python3 scripts/recovery_drill.py [--source {'|'.join(SOURCES)}] [--fault {'|'.join(FAULTS)}]"
             "\n--fault restore-failed also supported for governance (hosted only) and finance")
    if args == ["--help"]:
        print(usage)
        return 0
    options = dict(zip(args[::2], args[1::2]))
    faults = (*FAULTS, "restore-failed") if options.get("--source") in ("governance", "finance") else FAULTS
    choices = {"--source": SOURCES, "--fault": faults}
    if len(options) * 2 != len(args) or any(value not in choices.get(key, ()) for key, value in options.items()):
        print(usage, file=sys.stderr)
        return 2
    start = perf_counter()
    report = {"started_utc": wire_time(utc_now()), "source": options.get("--source", "m10"),
              "fault": options.get("--fault")}
    try:
        report.update(run_drill(report["fault"], source=report["source"]), status="passed")
    except DrillError as error:
        report.update(status="failed", reason=str(error))
    except (OSError, ValueError, sqlite3.Error, DomainError, PlatformError) as error:
        report.update(status="failed", reason=type(error).__name__)
    print(json.dumps({**report, "elapsed_ms": _elapsed_ms(start)}, sort_keys=True))
    return int(report["status"] != "passed")

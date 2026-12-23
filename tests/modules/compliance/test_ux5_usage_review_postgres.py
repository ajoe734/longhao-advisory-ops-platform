"""S18.2 usage reviews on a disposable PostgreSQL 16+: restart, competition, rollback and replay.

0006 stores one outbox event with every command, and events/registry.json has none for a
deviation. The `proposed` registry adds the event described in persistence-contract.md through
the host's own `event_registry_path` setting. Service, repository, schema and role are unchanged.
"""
import json
import multiprocessing
import os
import subprocess
import time
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID, uuid4

import psycopg
import pytest
from psycopg import sql

from longhao_platform.contracts import ROOT
from longhao_platform.synthetic_identities import SYNTHETIC_TENANT_ID as TENANT
from longhao_platform.types import Command, PlatformError
from modules.compliance.http import SyntheticEvidencePort
from modules.compliance.service import DECIDE, MATERIAL, USE, ComplianceService
from modules.compliance.usage_review import CLOSE, RECHECK, STATE_FIELDS, TAKEDOWN
from tests.modules.audit.verify_population_schema import binaries
from tests.modules.compliance.test_ux5_postgres_recovery import (
    APP, SCHEMA, config, counts, install_identities_and_faults,
)
from tests.modules.compliance.test_ux5_usage_review import (
    AUDITOR, CHANNEL_OWNER, EXECUTOR, MAKER, OUTSIDER, RECORDER, REVIEWER, REWRITTEN, Desk, case, ids, page, person,
    refused, stopped,
)

REGISTRY = ROOT / "events/registry.json"
PUBLISHED, PROPOSED = "compliance.material_changed", "compliance.usage_review_changed"
SECOND_REVIEWER = person(1409, "compliance_reviewer")
STAFF = (MAKER, RECORDER, REVIEWER, EXECUTOR, CHANNEL_OWNER, AUDITOR, SECOND_REVIEWER, OUTSIDER)
TABLES = ("core.audit_event", "core.outbox", "core.idempotency_record", "compliance.command_revision")


@pytest.fixture(scope="module")
def cluster():
    """A private Unix socket and temporary data only. A missing toolchain fails, it never skips."""
    pg = binaries()
    if not pg:
        pytest.fail("NOT RUN: PostgreSQL 16+ executables are required")
    env = {key: value for key, value in os.environ.items() if not key.startswith("PG")}
    env["LC_ALL"] = "C"
    with TemporaryDirectory(prefix="uc18-") as root:
        data = Path(root) / "data"
        ctl = [pg / "pg_ctl", "-D", data, "-w"]
        subprocess.run([pg / "initdb", "-D", data, "-A", "trust", "-U", "postgres", "-E", "UTF8", "--no-locale"],
                       env=env, capture_output=True, check=True)
        subprocess.run([*ctl, "start", "-l", Path(root) / "log", "-o", f"-h '' -k {root}"],
                       env=env, stdout=subprocess.DEVNULL, check=True)
        try:
            with psycopg.connect(host=root, user="postgres", dbname="postgres", autocommit=True) as admin:
                for path in SCHEMA:
                    admin.execute(path.read_text())
                install_identities_and_faults(admin)
                admin.execute("INSERT INTO core.tenant(id,code) VALUES (%s,'outsider')", (OUTSIDER.tenant_id,))
                for actor in STAFF:
                    admin.execute("""INSERT INTO core.actor(tenant_id,id,subject_ref,actor_type,display_label)
                                     VALUES (%s,%s,%s,'human','synthetic')""",
                                  (actor.tenant_id, actor.actor_id, actor.subject))
                yield root, admin
        finally:
            subprocess.run([*ctl, "-m", "fast", "stop"], env=env, stdout=subprocess.DEVNULL, check=True)


@pytest.fixture(scope="module")
def proposed(tmp_path_factory):
    folder = tmp_path_factory.mktemp("proposed-events")
    rows = json.loads(REGISTRY.read_text(encoding="utf-8"))
    assert PROPOSED not in {row["event_type"] for row in rows}, "use the published registry once it is approved"
    for row in rows:
        row["schema"] = str(REGISTRY.parent / row["schema"])
    published = next(row for row in rows if row["event_type"] == PUBLISHED)
    schema = json.loads(Path(published["schema"]).read_text(encoding="utf-8"))
    schema["properties"]["event_type"]["const"] = PROPOSED
    uid = {"type": "string", "format": "uuid"}
    fields = {
        "compliance_material_id": uid, "case_id": uid,
        "target_id": {"anyOf": [uid, {"type": "null"}]}, "request_id": {"anyOf": [uid, {"type": "null"}]},
        "action": {"enum": ["deviation_opened", "takedown_requested", "takedown_checked", "deviation_closed"]},
    }
    schema["properties"]["payload"] = {
        "type": "object", "additionalProperties": False, "properties": fields, "required": list(fields)}
    (folder / "schema.json").write_text(json.dumps(schema), encoding="utf-8")
    rows.append({**published, "event_type": PROPOSED, "schema": str(folder / "schema.json")})
    (folder / "registry.json").write_text(json.dumps(rows), encoding="utf-8")
    return folder / "registry.json"


def durable(root, registry=REGISTRY):
    return Desk(replace(config(root), event_registry_path=registry))


def fresh(action, *args):
    """Run in a new process that exits before this returns."""
    with ProcessPoolExecutor(1, mp_context=multiprocessing.get_context("spawn")) as pool:
        pid, value, error = pool.submit(_report, action, *args).result(timeout=180)
    assert pid != os.getpid()
    if error is not None:
        raise PlatformError(*error)
    return value


def _report(action, *args):
    try:
        return os.getpid(), action(*args), None
    except PlatformError as exc:  # Its constructor does not survive pickling.
        return os.getpid(), None, (exc.status, exc.code)


def command(name, view, payload, *, key=None):
    return Command(f"m14.{name}", MATERIAL, UUID(view["id"]), view["version"], key or str(uuid4()), payload)


def revisions(db, material_id):
    """Each version with its own audit, event and completed receipt from the same transaction."""
    return db.execute("""
        SELECT v.version,a.action,o.event_type,o.payload->>'action',v.state,v.projection
        FROM compliance.command_revision v
        JOIN core.audit_event a ON (a.tenant_id,a.id)=(v.tenant_id,v.audit_id) AND a.xmin=v.xmin
        JOIN core.outbox o ON (o.tenant_id,o.event_id)=(v.tenant_id,v.event_id) AND o.xmin=v.xmin
        JOIN core.idempotency_record r ON (r.tenant_id,r.id)=(v.tenant_id,v.receipt_id) AND r.xmin=v.xmin
        WHERE v.aggregate_id=%s AND a.outcome='success' AND a.action=r.operation AND a.actor_id=r.actor_id
          AND o.sequence_no=v.version AND r.completed_at IS NOT NULL ORDER BY v.version
    """, (material_id,)).fetchall()


def denials(db):
    return db.execute("SELECT count(*) FROM core.audit_event WHERE outcome='denied'").fetchone()[0]


def _replay(root, registry, steps):
    """A new service has neither the original attachments nor the channel source."""
    desk = durable(root, registry)
    current = desk.usage({"id": str(steps[-1][0].aggregate_id)})
    replays = []
    for original, actor, _ in steps:
        replays.append(desk.service.execute(original, actor))
        changed = {**original.payload, "placement_ref": "changed"} if original.name == f"m14.{USE}" else {
            **original.payload, "case_id": str(uuid4())}
        refused("IDEMPOTENCY_PAYLOAD_CONFLICT", 409, desk.service.execute, replace(original, payload=changed), actor)
    assert desk.source.reads == desk.source.lookups == []
    return current, replays


def _matched(root):
    desk = durable(root)
    view = desk.approved()
    desk.publish(view, page())
    original = command(USE, view, desk.use_body(view))
    return original, RECORDER, desk.service.execute(original, RECORDER)


def test_matched_use_is_stored_and_read_back_by_a_new_process(cluster):
    root, db = cluster
    original, actor, result = fresh(_matched, root)
    view = result.response
    [use] = view["usage_review"]["uses"]
    assert use["content_status"] == "matched" and use["match"]["observations"][0]["differences"] == []

    before = counts(db)
    recovered, [again] = fresh(_replay, root, REGISTRY, [(original, actor, result)])
    assert recovered == view["usage_review"]
    assert again.replayed and replace(again, replayed=False) == result
    assert counts(db) == before

    desk = durable(root)
    found = ComplianceService(desk.runtime, SyntheticEvidencePort(None), register_handlers=False).lookup_command_receipt(
        actor, operation=USE, aggregate_id=original.aggregate_id, expected_version=original.expected_version,
        idempotency_key=original.idempotency_key, payload=original.payload)
    assert found["kind"] == "accepted" and found["receipt"]["event_ids"] == [str(result.event_ids[0])]
    # The read-back stays internal, and later commands on the same material keep it.
    row = {key: view["versions"][0][key] for key in ("revision", "revision_sha256")}
    withdrawn = desk.run(DECIDE, view, {**row, "decision": "withdraw", "reason": "合成撤回",
                                        "evidence_asset_id": desk.asset()}, EXECUTOR).response
    published = desk.service.material(MAKER, UUID(view["id"]))
    for shown in (view, withdrawn, published):
        assert STATE_FIELDS.isdisjoint(shown)
    assert published["version"] == view["version"] + 1 and "usage_review" not in published
    assert desk.usage(view)["uses"] == view["usage_review"]["uses"]
    rows = revisions(db, original.aggregate_id)
    assert [item[0] for item in rows] == list(range(1, published["version"] + 1))
    assert [item[3] for item in rows] == ["create", "submit", "approve", "use", "withdraw"]
    assert all(STATE_FIELDS.isdisjoint(item[5]) for item in rows)


def test_deviations_stay_refused_while_no_event_is_published(cluster):
    root, db = cluster
    desk = durable(root)
    view = desk.approved()
    before = counts(db)
    desk.publish(view, page(content=REWRITTEN))
    refused("COMPLIANCE_USAGE_REVIEW_PERSISTENCE_UNAVAILABLE", 503,
            desk.run, USE, view, desk.use_body(view), RECORDER)
    body = {"case_id": str(uuid4()), "target_id": str(uuid4())}
    for name, payload in ((TAKEDOWN, {**body, "reason": "合成原因"}), (RECHECK, body),
                          (CLOSE, {"case_id": body["case_id"], "reason": "合成原因", "evidence_asset_id": desk.asset()})):
        refused("COMPLIANCE_USAGE_REVIEW_PERSISTENCE_UNAVAILABLE", 503, desk.run, name, view, payload, REVIEWER)
    assert counts(db) == before
    assert desk.usage(view)["deviations"] == [] and desk.usage(view)["version"] == view["version"]


def _open(root, registry):
    desk = durable(root, registry)
    view = desk.approved()
    desk.publish(view, page(), page("social", "synthetic-post", content=REWRITTEN),
                 page("email", "synthetic-mail", audience="public"))
    original = command(USE, view, desk.use_body(view))
    return [(original, RECORDER, desk.service.execute(original, RECORDER))]


def _stop(root, registry, material_id):
    desk = durable(root, registry)
    recovered = desk.usage({"id": material_id})
    view = {"id": material_id, "version": recovered["version"], "usage_review": recovered}
    desk.source.results["synthetic-post"] = stopped(executed_by=CHANNEL_OWNER.actor_id)
    desk.source.results["synthetic-mail"] = stopped(outcome="unknown", stopped_at=None)
    steps = []
    for target in case(view)["targets"]:
        for name, payload in ((TAKEDOWN, {**ids(view, target), "reason": "合成止用原因"}), (RECHECK, ids(view, target))):
            original = command(name, view, payload)
            steps.append((original, EXECUTOR, desk.service.execute(original, EXECUTOR)))
            view = steps[-1][2].response
    return recovered, steps


def _finish(root, registry, material_id):
    desk = durable(root, registry)
    recovered = desk.usage({"id": material_id})
    view = {"id": material_id, "version": recovered["version"], "usage_review": recovered}
    refused("COMPLIANCE_TAKEDOWN_INCOMPLETE", 409, desk.close, view)
    [target] = [item for item in case(view)["targets"] if item["status"] == "unknown"]
    desk.source.results["synthetic-mail"] = stopped()
    recheck = command(RECHECK, view, ids(view, target))
    steps = [(recheck, EXECUTOR, desk.service.execute(recheck, EXECUTOR))]
    assert {item["request_id"] for item in desk.source.lookups} == {target["takedown"]["request_id"]}
    view = steps[0][2].response
    close = command(CLOSE, view, {"case_id": case(view)["id"], "reason": "合成複驗結論",
                                  "evidence_asset_id": desk.asset()})
    return recovered, [*steps, (close, REVIEWER, desk.service.execute(close, REVIEWER))]


def test_review_continues_across_processes_and_replays_original_results(cluster, proposed):
    root, db = cluster
    before = counts(db)
    steps = fresh(_open, root, proposed)
    opened = steps[0][2].response
    material_id = opened["id"]
    assert opened["uses"] == opened["metrics_by_source"] == [] and opened["version"] == 4

    recovered, stops = fresh(_stop, root, proposed, material_id)
    assert recovered == opened["usage_review"]
    steps += stops
    halfway = steps[-1][2].response
    assert {key: len(value) for key, value in case(halfway)["takedown_summary"].items()} == {
        "pending": 0, "stopped": 1, "unknown": 1}

    recovered, last = fresh(_finish, root, proposed, material_id)
    assert recovered == halfway["usage_review"]
    steps += last
    closed = steps[-1][2].response
    assert closed["version"] == 10 and case(closed)["state"] == "closed"
    for key in ("id", "use", "approval", "observations", "readback_reference", "opened_at"):
        assert case(closed)[key] == case(opened)[key]
    assert case(closed)["closure"]["actor_id"] == str(REVIEWER.actor_id)

    stored = counts(db)
    assert stored == tuple(count + 10 for count in before)
    recovered, replays = fresh(_replay, root, proposed, steps)
    assert recovered == closed["usage_review"]
    assert all(item.replayed for item in replays)
    assert [replace(item, replayed=False) for item in replays] == [result for _, _, result in steps]
    assert counts(db) == stored
    rows = revisions(db, UUID(material_id))
    assert [item[0] for item in rows] == list(range(1, 11))
    assert [item[2:4] for item in rows] == [
        *((PUBLISHED, action) for action in ("create", "submit", "approve")),
        *((PROPOSED, action) for action in (
            "deviation_opened", "takedown_requested", "takedown_checked", "takedown_requested", "takedown_checked",
            "takedown_checked", "deviation_closed"))]
    # Neither the published content nor an attachment leaves through the outbox.
    assert REWRITTEN not in json.dumps(db.execute(
        "SELECT payload FROM core.outbox WHERE aggregate_id=%s", (material_id,)).fetchall(), ensure_ascii=False)


def test_each_command_rolls_back_whole_at_every_write(cluster, proposed):
    root, db = cluster
    desk = durable(root, proposed)

    def step(original, actor):
        before, usage = counts(db), desk.usage({"id": str(original.aggregate_id)})
        for table in (*TABLES, "commit"):
            name = sql.Identifier(*(TABLES[-1] if table == "commit" else table).split("."))
            db.execute(sql.SQL(
                "CREATE CONSTRAINT TRIGGER fault AFTER INSERT ON {} DEFERRABLE INITIALLY DEFERRED FOR EACH ROW "
                "EXECUTE FUNCTION core.synthetic_fault()" if table == "commit" else
                "CREATE TRIGGER fault BEFORE INSERT ON {} FOR EACH ROW EXECUTE FUNCTION core.synthetic_fault()"
            ).format(name))
            try:
                refused("COMPLIANCE_PERSISTENCE_UNAVAILABLE", 503, desk.service.execute, original, actor)
            finally:
                db.execute(sql.SQL("DROP TRIGGER fault ON {}").format(name))
            assert counts(db) == before
            assert desk.usage({"id": str(original.aggregate_id)}) == usage
        # No receipt was left behind, so the original key still runs once.
        result = desk.service.execute(original, actor)
        assert not result.replayed and counts(db) == tuple(count + 1 for count in before)
        return result.response

    view = desk.approved()
    desk.publish(view, page())
    view = step(command(USE, view, desk.use_body(view)), RECORDER)
    desk.publish(view, page(content=REWRITTEN))
    view = step(command(USE, view, desk.use_body(view)), RECORDER)
    [target] = case(view)["targets"]
    view = step(command(TAKEDOWN, view, {**ids(view, target), "reason": "合成止用原因"}), EXECUTOR)
    desk.source.results["home-banner"] = stopped()
    view = step(command(RECHECK, view, ids(view, target)), EXECUTOR)
    view = step(command(CLOSE, view, {"case_id": case(view)["id"], "reason": "合成複驗結論",
                                      "evidence_asset_id": desk.asset()}), REVIEWER)
    assert case(view)["state"] == "closed" and len(view["uses"]) == 1


def _contend(root, registry, barrier, name, view, payload, key, actor, observed_at):
    desk = durable(root, registry)
    desk.publish(view, replace(page(content=REWRITTEN), observed_at=observed_at))
    desk.source.results["home-banner"] = stopped()
    if "evidence_asset_id" in payload:
        payload = {**payload, "evidence_asset_id": desk.asset()}
    original = command(name, view, payload, key=key)
    barrier.wait(60)
    try:
        return os.getpid(), original, desk.service.execute(original, actor)
    except PlatformError as exc:
        return os.getpid(), original, (exc.status, exc.code)


def test_two_processes_on_one_case_have_a_single_winner(cluster, proposed):
    root, db = cluster
    context = multiprocessing.get_context("spawn")
    desk = durable(root, proposed)
    with context.Manager() as manager, ProcessPoolExecutor(2, mp_context=context) as pool:

        def race(name, view, payload, *entrants):
            barrier = manager.Barrier(2)
            before = counts(db)
            with psycopg.connect(host=root, dbname="postgres", user="postgres") as blocker:
                blocker.execute("LOCK TABLE compliance.command_revision IN ACCESS EXCLUSIVE MODE")
                futures = [pool.submit(_contend, root, proposed, barrier, name, view, payload, key, actor,
                                       datetime.now(timezone.utc)) for key, actor in entrants]
                end = time.monotonic() + 60
                while db.execute("""SELECT count(DISTINCT pid) FROM pg_stat_activity
                                    WHERE usename=%s AND wait_event_type='Lock'""", (APP,)).fetchone()[0] < 2:
                    assert time.monotonic() < end, "did not observe two blocked PostgreSQL backends"
                    time.sleep(.02)
            outcomes = [future.result(timeout=60) for future in futures]
            assert len({pid for pid, _, _ in outcomes}) == 2
            # One command was stored, whichever process won.
            assert counts(db) == tuple(count + 1 for count in before)
            return [result for _, _, result in outcomes]

        def single_winner(name, view, payload, *actors):
            results = race(name, view, payload, *((str(uuid4()), actor) for actor in actors))
            assert (412, "STALE_AGGREGATE_VERSION") in results
            [winner] = [item for item in results if not isinstance(item, tuple)]
            assert winner.version == view["version"] + 1
            return winner.response

        view = desk.approved()
        view = single_winner(USE, view, desk.use_body(view), RECORDER, MAKER)
        assert len(view["usage_review"]["deviations"]) == 1
        [target] = case(view)["targets"]
        shared = str(uuid4())
        first, second = race(TAKEDOWN, view, {**ids(view, target), "reason": "合成止用原因"},
                             (shared, EXECUTOR), (shared, EXECUTOR))
        assert {first.replayed, second.replayed} == {True, False}
        assert replace(first, replayed=False) == replace(second, replayed=False)
        view = single_winner(RECHECK, first.response, ids(view, target), EXECUTOR, CHANNEL_OWNER)
        assert len(case(view)["targets"][0]["takedown"]["lookups"]) == 1
        view = single_winner(CLOSE, view, {"case_id": case(view)["id"], "reason": "合成複驗結論",
                                           "evidence_asset_id": ""}, REVIEWER, SECOND_REVIEWER)
    assert case(view)["state"] == "closed" and desk.usage(view) == view["usage_review"]


def test_missing_receipts_self_review_and_other_tenants_are_refused(cluster, proposed):
    root, db = cluster
    desk = durable(root, proposed)
    view = desk.deviate()
    [target] = case(view)["targets"]
    refused("COMPLIANCE_TAKEDOWN_INCOMPLETE", 409, desk.close, view)
    view = desk.takedown(view, target).response
    refused("COMPLIANCE_TAKEDOWN_INCOMPLETE", 409, desk.close, view)
    view = desk.recheck(view, target).response
    refused("COMPLIANCE_TAKEDOWN_INCOMPLETE", 409, desk.close, view)
    desk.source.pages.clear()
    refused("COMPLIANCE_USAGE_DEVIATION_OPEN", 409, desk.run, USE, view, desk.use_body(view), RECORDER)
    desk.source.results["home-banner"] = stopped(executed_by=CHANNEL_OWNER.actor_id)
    view = desk.recheck(view, target).response

    before, denied = counts(db), denials(db)
    involved = (replace(MAKER, roles=MAKER.roles | REVIEWER.roles),
                replace(RECORDER, roles=RECORDER.roles | REVIEWER.roles), EXECUTOR, CHANNEL_OWNER)
    for actor in involved:
        refused("COMPLIANCE_INDEPENDENT_REVIEW_REQUIRED", 403, desk.close, view, actor)
    assert counts(db) == before and denials(db) == denied + len(involved)
    refused("STALE_AGGREGATE_VERSION", 412, desk.close, view, version=view["version"] - 1)

    refused("COMPLIANCE_MATERIAL_NOT_FOUND", 404, desk.usage, view, OUTSIDER)
    refused("COMPLIANCE_MATERIAL_NOT_FOUND", 404, desk.close, view, OUTSIDER)
    refused("COMPLIANCE_MATERIAL_NOT_FOUND", 404, desk.takedown, view, target, OUTSIDER)
    assert counts(db) == before
    for tenant, visible in ((TENANT, view["version"]), (OUTSIDER.tenant_id, 0)):
        with psycopg.connect(config(root).compliance_storage.dsn) as reader:
            reader.execute("SET LOCAL ROLE longhao_m14")
            reader.execute("SELECT set_config('app.tenant_id',%s,true)", (str(tenant),))
            assert reader.execute("SELECT count(*) FROM compliance.command_revision WHERE aggregate_id=%s",
                                  (view["id"],)).fetchone() == (visible,)
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                reader.execute("UPDATE compliance.command_revision SET state='{}'")
    assert case(desk.close(view).response)["state"] == "closed"

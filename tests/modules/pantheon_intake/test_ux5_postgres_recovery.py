"""M05 candidate persistence on real migrations plus proposals. No environment DSNs."""
from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
import multiprocessing
import os
from pathlib import Path
import sys
from threading import Barrier
from types import SimpleNamespace
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
import pytest

from . import conftest
from .conftest import (
    ADAPTER_ACTOR, ANALYST, REVIEWER, SERVICE_ACTOR, TENANT, FixedClock, candidate_body, ingest,
)

ROOT = Path(__file__).resolve().parents[3]
for entry in (ROOT, ROOT / "tests/modules/decision"):
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))

from longhao_platform.http import create_app  # noqa: E402
from modules.pantheon_intake import plugin  # noqa: E402
from modules.pantheon_intake.adapter import PantheonAdapter, UnsupportedSchemaVersion  # noqa: E402
from modules.pantheon_intake.automation import CandidateTriageAutomationService, LocalTriageAssistant  # noqa: E402
from modules.pantheon_intake.domain import (  # noqa: E402
    ActorContext, ConflictError, ForbiddenError, NotFoundError, ValidationError,
)
from modules.pantheon_intake.postgres_repository import (  # noqa: E402
    PantheonPersistenceUnavailable, PantheonStateNotStorable, PostgresPantheonRepository, _receipt_values,
)
from modules.pantheon_intake.repository import InMemoryRepository  # noqa: E402
from modules.pantheon_intake.service import PantheonIntakeService  # noqa: E402
from workers.tasks.pantheon_intake.consumer import PantheonIntakeEventConsumer  # noqa: E402
from workers.tasks.pantheon_intake.tasks import LocalEventBus, OutboxPublisher, TaskRunner  # noqa: E402

# The disposable cluster and trusted-host assembly of the Decision suite.
from test_ux5_host_registration import _configured, _post_signed  # noqa: E402
from test_ux5_persistent_composition import PANTHEON_ACTOR  # noqa: E402
from test_ux5_postgres_recovery import ANALYST as HOST_ANALYST, _cluster  # noqa: E402

# Existing M05 behaviour, collected again here against PostgreSQL through the
# ``m05`` fixture below. The report lists the cases left out and why.
from .test_contract_worker_http import (  # noqa: E402,F401
    test_controller_returns_etag_problem_and_replay_headers,
    test_outbox_worker_resolves_unknown_result_via_lookup_before_retrying,
    test_outbox_worker_uses_lease_bounded_retry_and_no_duplicate_publish,
)
from .test_security_automation import (  # noqa: E402,F401
    test_cross_tenant_staff_cannot_read_candidate,
    test_minimized_triage_automation_is_untrusted_and_has_no_validate_authority,
    test_terminal_candidate_rejects_further_mutation_without_losing_history,
)
from .test_uat import *  # noqa: E402,F401,F403

DB = ROOT / "database"
PROPOSAL = DB / "proposals/ux-v5/decision/pantheon-intake-persistence.sql"
OTHER = "10000000-0000-0000-0000-000000000002"
CONSUMER_ACTOR = "00000000-0000-0000-0000-000000000001"
ASSET = "30000000-0000-0000-0000-000000000001"
ASSETS = (ASSET, "30000000-0000-0000-0000-000000000099")
CANDIDATES = "/api/v1/research-candidates"
NEW_TABLES = {
    "candidate_source_event", "candidate_command_response", "intake_job", "candidate_automation_run",
    "intake_safety_receipt",
}
ADAPTER = ActorContext(TENANT, ADAPTER_ACTOR, frozenset({"pantheon_adapter"}), principal_type="integration")
STAFF = ActorContext(TENANT, ANALYST, frozenset({"analyst"}), principal_type="staff")
SUPERVISOR = ActorContext(TENANT, REVIEWER, frozenset({"analyst_reviewer"}), principal_type="staff")
VERIFIER = ActorContext(TENANT, SERVICE_ACTOR, frozenset({"research_intake_service"}), principal_type="service")
VALIDATION = {
    "observed_content_sha256": "a" * 64, "evidence_access_confirmed": True, "license_scope_confirmed": True,
    "source_snapshot_asset_id": ASSETS[1],
}


@pytest.fixture(scope="module")
def cluster():
    with _cluster() as uri:
        with psycopg.connect(uri, autocommit=True) as db:
            assert db.info.server_version >= 160000
            for path in (
                *sorted((DB / "migrations").glob("*.sql")), DB / "proposals/ux-v5/decision/persistence.sql",
                DB / "proposals/M05/001_pantheon_intake.sql", PROPOSAL,
            ):
                db.execute(path.read_text())
            db.execute("CREATE ROLE fixture_m05 LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE longhao_m05")
            db.execute("CREATE ROLE wrong_module LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE longhao_m10")
            for tenant in (TENANT, OTHER):
                db.execute("INSERT INTO core.tenant(id,code) VALUES (%s,%s)", (tenant, tenant))
                for actor in (ADAPTER_ACTOR, ANALYST, REVIEWER, SERVICE_ACTOR, CONSUMER_ACTOR, PANTHEON_ACTOR,
                              HOST_ANALYST):
                    db.execute(
                        "INSERT INTO core.actor(tenant_id, id, subject_ref, actor_type, display_label) "
                        "VALUES (%s, %s, %s, %s, 'synthetic')",
                        (tenant, actor, actor, "human" if actor in (ANALYST, REVIEWER, HOST_ANALYST) else "service"),
                    )
                policy = db.execute(
                    "INSERT INTO core.retention_policy(tenant_id, policy_code, policy_version, trigger_event) "
                    "VALUES (%s, 'synthetic', 1, 'synthetic') RETURNING id", (tenant,),
                ).fetchone()[0]
                for asset in ASSETS:
                    db.execute(
                        "INSERT INTO core.object_asset(tenant_id, id, storage_key, object_version, sha256, byte_length, "
                        "media_type, classification, key_ref, retention_policy_id) "
                        "VALUES (%s, %s, %s, '1', %s, 1, 'application/json', 'internal', 'synthetic', %s)",
                        (tenant, asset, asset, "a" * 64, policy),
                    )
            template = db.info.dbname
        yield uri, template


@pytest.fixture
def pg(cluster):
    uri, template = cluster
    name = "m05c_" + uuid4().hex
    with psycopg.connect(uri, dbname="template1", autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(sql.Identifier(name), sql.Identifier(template)))
    with psycopg.connect(uri, dbname=name, autocommit=True) as db:
        yield SimpleNamespace(db=db, dsn=make_conninfo(uri, user="fixture_m05", dbname=name), tenant=TENANT)


def _repository(dsn, tenant=TENANT):
    return PostgresPantheonRepository(dsn, tenant, receipt_retention=timedelta(days=7))


@pytest.fixture
def _postgres_backed(pg, monkeypatch):
    monkeypatch.setattr(conftest, "InMemoryRepository", lambda: _repository(pg.dsn))


@pytest.fixture
def m05(_postgres_backed, m05):
    """The shared M05 fixture, unchanged except for its repository."""
    assert type(m05["repository"]) is PostgresPantheonRepository
    return m05


def _service(dsn, tenant=TENANT):
    repository = _repository(dsn, tenant)
    return PantheonIntakeService(repository, clock=FixedClock(), environment="production"), repository


def _counts(pg):
    # Audit is INSERT-only for M05. Observe committed rows via the fixture admin.
    return dict(zip(
        ("candidate", "evidence", "event", "receipt", "response", "audit", "outbox"),
        pg.db.execute("""
            SELECT (SELECT count(*) FROM research.candidate), (SELECT count(*) FROM research.candidate_evidence),
                   (SELECT count(*) FROM research.candidate_source_event), (SELECT count(*) FROM core.idempotency_record),
                   (SELECT count(*) FROM research.candidate_command_response), (SELECT count(*) FROM core.audit_event),
                   (SELECT count(*) FROM core.outbox)
        """).fetchone(), strict=True,
    ))


def _comparable(state):
    # DomainError has no value equality. Compare its fields instead.
    return {**vars(state), "idempotency": {key: _receipt_values(value) for key, value in state.idempotency.items()}}


def _spawn(function, *args):
    with ProcessPoolExecutor(1, mp_context=multiprocessing.get_context("spawn"), max_tasks_per_child=1) as pool:
        return pool.submit(function, *args).result()


# ---- schema, roles and tenant isolation -----------------------------------


def test_new_tables_force_rls_and_only_jobs_are_updatable(pg):
    rows = pg.db.execute(
        "SELECT relname, relrowsecurity AND relforcerowsecurity, "
        "has_table_privilege('longhao_m05', oid, 'UPDATE'), has_table_privilege('longhao_m05', oid, 'DELETE'), "
        "has_table_privilege('longhao_m06', oid, 'SELECT') "
        "FROM pg_class WHERE relnamespace='research'::regnamespace AND relname = ANY(%s)", (list(NEW_TABLES),),
    ).fetchall()
    assert {row[0] for row in rows} == NEW_TABLES and all(row[1] for row in rows)
    assert {row[0] for row in rows if row[2]} == {"intake_job"}
    assert not any(row[3] or row[4] for row in rows)


def test_proposal_refuses_a_database_without_the_m05_baseline_columns(pg):
    pg.db.execute("ALTER TABLE research.candidate DROP COLUMN external_event_id CASCADE")
    with pytest.raises(psycopg.errors.ObjectNotInPrerequisiteState):
        pg.db.execute(PROPOSAL.read_text())
    pg.db.execute("ROLLBACK")


def test_constructor_rejects_wrong_role_connection_and_arguments(pg):
    assert PostgresPantheonRepository.is_fake is False
    for dsn in (make_conninfo(pg.dsn, user="wrong_module"), pg.db.info.dsn,
                "postgresql://nobody@127.0.0.1:1/does-not-exist", " "):
        with pytest.raises(RuntimeError):
            _repository(dsn)
    for tenant in ("not-a-uuid", str(uuid4())):
        with pytest.raises(RuntimeError):
            _repository(pg.dsn, tenant)
    with pytest.raises(RuntimeError):
        PostgresPantheonRepository(pg.dsn, TENANT, receipt_retention=timedelta())


@pytest.mark.parametrize("damage,repair", [
    ("REVOKE longhao_m05 FROM fixture_m05", "GRANT longhao_m05 TO fixture_m05"),
    ("REVOKE UPDATE ON research.candidate FROM longhao_m05", None),
    ("REVOKE INSERT ON research.candidate_source_event FROM longhao_m05", None),
    ("ALTER TABLE research.candidate NO FORCE ROW LEVEL SECURITY", None),
    ("ALTER TABLE research.candidate RENAME COLUMN last_active_state TO renamed", None),
    ("DROP TABLE research.candidate_command_response", None),
])
def test_role_or_schema_damage_fails_closed_on_a_live_repository(pg, damage, repair):
    service, repository = _service(pg.dsn)
    pg.db.execute(damage)
    try:
        with pytest.raises(RuntimeError):
            _repository(pg.dsn)
        with pytest.raises(PantheonPersistenceUnavailable) as caught:
            repository.snapshot()
        assert caught.value.status == 503 and "fixture_m05" not in caught.value.detail
        with pytest.raises(PantheonPersistenceUnavailable):
            ingest(service, ADAPTER, "ingest:damaged", external_event_id=str(uuid4()))
        assert pg.db.execute("SELECT (SELECT count(*) FROM research.candidate), "
                             "(SELECT count(*) FROM core.audit_event)").fetchone() == (0, 0)
    finally:
        if repair:  # Role membership is cluster wide. The rest is local to this database.
            pg.db.execute(repair)


def test_candidate_written_before_the_proposal_is_refused_not_guessed(pg):
    repository = _repository(pg.dsn)
    for (name,) in pg.db.execute(
        "SELECT conname FROM pg_constraint WHERE conrelid='research.candidate'::regclass AND conname LIKE 'm05%' "
        "AND contype='c'"
    ).fetchall():
        pg.db.execute(sql.SQL("ALTER TABLE research.candidate DROP CONSTRAINT {}").format(sql.Identifier(name)))
    pg.db.execute(
        "INSERT INTO research.candidate(tenant_id, producer, external_candidate_id, external_version, origin, "
        "artifact_ref, content_sha256, snapshot_asset_id, source_occurred_at, received_at, lineage) "
        "VALUES (%s, 'pantheon', 'legacy', 1, 'persona_autonomous', 'synthetic://legacy', %s, %s, now(), now(), '{}')",
        (TENANT, "a" * 64, ASSET),
    )
    with pytest.raises(PantheonPersistenceUnavailable):
        repository.snapshot()


def test_cross_tenant_reads_and_writes_are_refused(pg):
    service, repository = _service(pg.dsn)
    other_service, other_repository = _service(pg.dsn, OTHER)
    foreign_adapter, foreign_staff = replace(ADAPTER, tenant_id=OTHER), replace(STAFF, tenant_id=OTHER)
    own = ingest(service, ADAPTER, "ingest:shared", external_event_id=str(uuid4()))
    before = _counts(pg)
    with pytest.raises(ForbiddenError) as caught:
        ingest(service, foreign_adapter, "ingest:foreign", external_event_id=str(uuid4()))
    assert caught.value.code == "tenant_mismatch"
    with pytest.raises(ForbiddenError):
        service.list_research_candidates(foreign_staff)
    with pytest.raises(NotFoundError):
        service.get_research_candidate(foreign_staff, own.data["id"])
    with pytest.raises(NotFoundError):
        other_service.get_research_candidate(foreign_staff, own.data["id"])
    assert _counts(pg) == before and not other_repository.snapshot().candidates

    # The same event and key are independent in the other tenant.
    event_id = repository.snapshot().candidates[(TENANT, own.data["id"])].external_event_id
    twin = ingest(other_service, foreign_adapter, "ingest:shared", external_event_id=event_id)
    assert twin.data["id"] != own.data["id"] and not twin.idempotency_replayed

    # No tenant filter here. Exercise the policies independently of Python.
    with psycopg.connect(pg.dsn) as db:
        db.execute("SET LOCAL ROLE longhao_m05")
        for tenant, candidate_id in ((TENANT, own.data["id"]), (OTHER, twin.data["id"])):
            db.execute("SELECT set_config('app.tenant_id', %s, true)", (tenant,))
            assert db.execute("SELECT id FROM research.candidate").fetchall() == [(UUID(candidate_id),)]
            for table in ("candidate_source_event", "candidate_command_response"):
                assert db.execute(sql.SQL("SELECT tenant_id FROM research.{}").format(sql.Identifier(table))
                                  ).fetchall() == [(UUID(tenant),)]
        with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
            db.execute("INSERT INTO research.intake_safety_receipt(tenant_id, id, reason_code) VALUES (%s, %s, 'x')",
                       (TENANT, str(uuid4())))


def test_denial_of_an_unregistered_actor_is_audited_not_turned_into_an_outage(pg):
    service, _ = _service(pg.dsn)
    member = ActorContext(TENANT, str(uuid4()), frozenset({"member"}), principal_type="customer")
    with pytest.raises(ForbiddenError):
        service.list_research_candidates(member)
    actor, outcome, changes = pg.db.execute("SELECT actor_id, outcome, redacted_changes FROM core.audit_event").fetchone()
    assert actor is None and outcome == "denied" and changes["unregistered_actor_id"] == member.actor_id
    # A successful action still requires a registered actor.
    with pytest.raises(PantheonPersistenceUnavailable):
        ingest(service, replace(ADAPTER, actor_id=str(uuid4())), "ingest:unregistered", external_event_id=str(uuid4()))
    assert _counts(pg)["candidate"] == _counts(pg)["receipt"] == 0


# ---- restart, resend and conflict -----------------------------------------


COMMITTED = "2026-11-20T00:00:00.123456Z"


def _first_process(dsn, event_ids):
    """Populate every StoreState collection, then return what this process saw."""
    service, repository = _service(dsn)
    first = ingest(service, ADAPTER, "ingest:first", external_event_id=event_ids[0], source_committed_at=COMMITTED)
    # A new event ID for identical content resolves to the same candidate.
    alias = ingest(service, ADAPTER, "ingest:alias", external_event_id=event_ids[1], source_committed_at=COMMITTED)
    assert alias.data["id"] == first.data["id"]
    service.validate_research_candidate(VERIFIER, first.data["id"], VALIDATION, expected_version=1,
                                        idempotency_key="validate:first")
    with pytest.raises(ConflictError):
        ingest(service, ADAPTER, "ingest:conflict", external_event_id=event_ids[2], content_sha256="c" * 64)
    second = ingest(service, ADAPTER, "ingest:second", external_event_id=event_ids[3], version="2")
    service.reject_research_candidate(
        SUPERVISOR, second.data["id"], {"reason_code": "license", "note": "合成退回", "evidence_asset_ids": [ASSET]},
        expected_version=1, idempotency_key="reject:second")
    received = next(event for event in repository.snapshot().outbox.values()
                    if event.event_type == "research.candidate_received")
    PantheonIntakeEventConsumer(repository).consume(received.envelope())
    TaskRunner(repository).lease("worker-one")
    with pytest.raises(UnsupportedSchemaVersion):
        PantheonAdapter(repository).translate(TENANT, {"schema_version": "9", "candidate": {}})
    CandidateTriageAutomationService(repository, LocalTriageAssistant()).suggest(STAFF, [
        {"candidate_id": first.data["id"], "validation_failure_codes": ["evidence_incomplete"], "evidence_refs": ["r"]},
    ])
    return os.getpid(), first, second.data["id"], _comparable(repository.snapshot())


def _second_process(dsn, event_ids):
    service, repository = _service(dsn)
    before = _comparable(repository.snapshot())
    replayed = ingest(service, ADAPTER, "ingest:first", external_event_id=event_ids[0], source_committed_at=COMMITTED)
    with pytest.raises(ConflictError) as caught:
        ingest(service, ADAPTER, "ingest:conflict", external_event_id=event_ids[2], content_sha256="c" * 64)
    return os.getpid(), before, replayed, dict(vars(caught.value)), _comparable(repository.snapshot())


def test_every_collection_survives_a_restart_in_a_separate_process(pg):
    event_ids = [str(uuid4()) for _ in range(4)]
    writer, first, second_id, written = _spawn(_first_process, pg.dsn, event_ids)
    stored = _counts(pg)
    reader, before, replayed, error, after = _spawn(_second_process, pg.dsn, event_ids)
    assert len({writer, reader, os.getpid()}) == 3
    assert before == written == after and _counts(pg) == stored
    assert all(written[name] for name in written if name != "audit_events")
    assert replayed.idempotency_replayed and replayed.data == first.data and replayed.etag == first.etag == '"1"'
    assert (error["code"], error["current_version"]) == ("artifact_hash_conflict", 3)

    old, new = written["candidates"][(TENANT, first.data["id"])], written["candidates"][(TENANT, second_id)]
    assert (old.status, old.last_active_state, old.version) == ("superseded", "quarantined", 4)
    assert old.superseded_by_candidate_id == new.id and new.supersedes_candidate_id == old.id
    assert old.raw_evidence_refs[0]["external_id"] == "evidence-1" and old.artifact_ref["kind"] == "report"
    assert old.updated_at == FixedClock().value and old.source_committed_at.microsecond == 123456
    assert (new.status, new.rejection_reason_code, new.rejection_note, new.rejection_evidence_asset_ids) == (
        "rejected", "license", "合成退回", [ASSET])
    assert written["candidate_lineage_head"] == {(TENANT, "pantheon", "artifact-1"): new.id}
    assert written["candidates_by_event"] == {
        (TENANT, "pantheon", event_ids[0]): old.id, (TENANT, "pantheon", event_ids[1]): old.id,
        (TENANT, "pantheon", event_ids[3]): new.id,
    }
    assert written["candidate_event_fingerprints"].keys() == written["candidates_by_event"].keys()
    # The shared ledger holds a locator only. Research content stays in M05.
    ledger = dict(pg.db.execute("SELECT idempotency_key, redacted_response FROM core.idempotency_record").fetchall())
    assert ledger["ingest:first"] == {"candidate_id": old.id, "version": 1}
    assert ledger["ingest:conflict"] == {"error_code": "artifact_hash_conflict"}


def test_resend_adds_no_rows_and_a_changed_payload_still_conflicts(pg):
    event_id = str(uuid4())
    first = ingest(_service(pg.dsn)[0], ADAPTER, "ingest:original", external_event_id=event_id)
    once = _counts(pg)
    assert set(once.values()) == {1}
    service, repository = _service(pg.dsn)
    assert ingest(service, ADAPTER, "ingest:original", external_event_id=event_id).idempotency_replayed
    assert _counts(pg) == once
    # A new key is a new command: one receipt and audit row, no business rows.
    resent = ingest(service, ADAPTER, "ingest:resent", external_event_id=event_id)
    assert resent.data == first.data and not resent.idempotency_replayed
    after = {**once, "receipt": 2, "response": 2, "audit": 2}
    assert _counts(pg) == after
    before = repository.snapshot().candidates
    with pytest.raises(ConflictError) as caught:
        ingest(service, ADAPTER, "ingest:changed", external_event_id=event_id, content_sha256="c" * 64)
    assert caught.value.code == "event_payload_conflict"
    with pytest.raises(ConflictError) as caught:
        ingest(service, ADAPTER, "ingest:original", external_event_id=event_id, content_sha256="c" * 64)
    assert caught.value.code == "idempotency_conflict"
    assert repository.snapshot().candidates == before
    assert _counts(pg) == {**after, "receipt": 3, "response": 3, "audit": 4}
    assert pg.db.execute("SELECT outcome, count(*) FROM core.audit_event GROUP BY 1 ORDER BY 1").fetchall() == [
        ("denied", 2), ("success", 2)]


def test_same_key_from_another_actor_is_refused_instead_of_colliding_in_the_outbox(pg):
    service, repository = _service(pg.dsn)
    ids = [ingest(service, ADAPTER, f"ingest:{n}-key", external_event_id=str(uuid4()), external_id=f"artifact-{n}").data["id"]
           for n in range(2)]
    service.reject_research_candidate(
        SUPERVISOR, ids[0], {"reason_code": "x"}, expected_version=1, idempotency_key="reject:same")
    with pytest.raises(ConflictError) as caught:
        service.reject_research_candidate(
            replace(SUPERVISOR, actor_id=ANALYST), ids[1], {"reason_code": "x"}, expected_version=1,
            idempotency_key="reject:same")
    assert caught.value.code == "idempotency_conflict" and caught.value.status == 409
    assert repository.snapshot().candidates[(TENANT, ids[1])].status == "received"


def test_concurrent_first_ingest_creates_one_candidate(pg):
    event_id, barrier = str(uuid4()), Barrier(2)

    def attempt(number):
        service, _ = _service(pg.dsn)
        barrier.wait(timeout=10)
        return ingest(service, ADAPTER, f"ingest:race-{number}", external_event_id=event_id)

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(attempt, range(2)))
    assert len({result.data["id"] for result in results}) == 1
    assert _counts(pg) == {
        "candidate": 1, "evidence": 1, "event": 1, "receipt": 2, "response": 2, "audit": 2, "outbox": 1}


def test_snapshot_does_not_mix_commits_between_tables(pg, monkeypatch):
    service, repository = _service(pg.dsn)
    candidate_id = ingest(service, ADAPTER, "ingest:snapshot", external_event_id=str(uuid4())).data["id"]
    writer, _ = _service(pg.dsn)
    load, committed = repository._source_events, []

    def interleave(db, state, **kwargs):
        # The candidate and outbox tables are already read. Receipts follow.
        committed.append(writer.validate_research_candidate(
            VERIFIER, candidate_id, VALIDATION, expected_version=1, idempotency_key="validate:snapshot"))
        return load(db, state, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(repository, "_source_events", interleave)
        before = repository.snapshot()
    after = repository.snapshot()
    key = (TENANT, candidate_id)
    assert len(committed) == 1
    assert (before.candidates[key].version, len(before.outbox), len(before.idempotency)) == (1, 1, 1)
    assert (after.candidates[key].version, len(after.outbox), len(after.idempotency)) == (2, 2, 2)


# ---- atomicity and explicit refusal ---------------------------------------


@pytest.mark.parametrize("table,timing", [
    ("core.outbox", "DEFERRABLE INITIALLY DEFERRED"), ("core.audit_event", "NOT DEFERRABLE"),
    ("research.candidate_command_response", "NOT DEFERRABLE"),
])
def test_fault_rolls_back_business_audit_and_outbox_then_allows_retry(pg, table, timing):
    service, repository = _service(pg.dsn)
    event_ids = [str(uuid4()), str(uuid4())]
    # Sequence advances survive a rollback and prove that the fault was reached.
    pg.db.execute("""
        CREATE SEQUENCE research.fault_reached;
        GRANT USAGE ON SEQUENCE research.fault_reached TO longhao_m05;
        CREATE FUNCTION research.fail_write() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            PERFORM nextval('research.fault_reached');
            RAISE EXCEPTION 'injected failure';
        END $$;
    """)

    def reached():
        return pg.db.execute("SELECT last_value, is_called FROM research.fault_reached").fetchone()

    def fails(command):
        before = reached()
        pg.db.execute(f"CREATE CONSTRAINT TRIGGER fault AFTER INSERT ON {table} {timing} "
                      "FOR EACH ROW EXECUTE FUNCTION research.fail_write()")
        with pytest.raises(PantheonPersistenceUnavailable) as caught:
            command()
        pg.db.execute(f"DROP TRIGGER fault ON {table}")
        assert "injected" not in str(caught.value) and reached() != before

    def committed():
        # The service audits a failed command in a second transaction, which
        # succeeds unless core.audit_event itself is the injected fault.
        errors = pg.db.execute("SELECT count(*) FROM core.audit_event WHERE outcome='error'").fetchone()[0]
        counts = _counts(pg)
        return {**counts, "audit": counts["audit"] - errors}

    def first():
        return ingest(service, ADAPTER, "ingest:fault", external_event_id=event_ids[0])

    def replacement():
        return ingest(service, ADAPTER, "ingest:replace", external_event_id=event_ids[1], version="2")

    fails(first)
    assert set(committed().values()) == {0}
    accepted = first()
    assert not accepted.idempotency_replayed
    stored, before = committed(), _comparable(repository.snapshot())
    # Superseding updates one candidate and inserts another in one transaction.
    fails(replacement)
    assert committed() == stored and _comparable(repository.snapshot()) == before
    replaced = replacement()
    old = repository.snapshot().candidates[(TENANT, accepted.data["id"])]
    assert old.superseded_by_candidate_id == replaced.data["id"]
    assert committed() == {
        "candidate": 2, "evidence": 2, "event": 2, "receipt": 2, "response": 2, "audit": 2, "outbox": 3}


def test_callback_exception_leaves_nothing_behind(pg):
    service, repository = _service(pg.dsn)
    ingest(service, ADAPTER, "ingest:callback", external_event_id=str(uuid4()))
    counts, before = _counts(pg), _comparable(repository.snapshot())

    def broken(state):
        _candidate(state).status = "ready"
        state.outbox.clear()
        raise LookupError("callback failed")

    with pytest.raises(LookupError):
        repository.atomic(broken)
    assert _counts(pg) == counts and _comparable(repository.snapshot()) == before


def _candidate(state):
    return next(iter(state.candidates.values()))


def _edit(**changes):
    return lambda state: [setattr(_candidate(state), name, value) for name, value in changes.items()] and None


@pytest.mark.parametrize("change", [
    pytest.param(_edit(unmapped_field="lost"), id="record-attribute-without-column"),
    pytest.param(lambda state: setattr(state, "extra_collection", {}), id="state-attribute-without-table"),
    pytest.param(_edit(status="ready"), id="version-not-advanced"),
    pytest.param(_edit(status="ready", version=5), id="version-skipped"),
    pytest.param(_edit(ticket_ref={}, version=2), id="fixed-source-fact"),
    pytest.param(_edit(validation_failure_codes=("tuple",), version=2), id="json-type-changes"),
    pytest.param(_edit(rejection_note="NUL\x00", version=2), id="nul-character"),
    pytest.param(lambda state: state.evidence.clear(), id="deleted-evidence"),
    pytest.param(lambda state: state.idempotency.clear(), id="deleted-receipt"),
    pytest.param(lambda state: state.candidates_by_event.clear(), id="deleted-event"),
    pytest.param(lambda state: state.candidate_event_fingerprints.clear(), id="deleted-fingerprint"),
    pytest.param(lambda state: state.candidate_lineage_head.clear(), id="lineage-head-differs"),
    pytest.param(lambda state: state.candidates.update({(TENANT, "other"): _candidate(state)}), id="key-differs"),
])
def test_state_the_schema_cannot_hold_is_refused(pg, change):
    service, repository = _service(pg.dsn)
    ingest(service, ADAPTER, "ingest:refusal", external_event_id=str(uuid4()))
    counts, before = _counts(pg), _comparable(repository.snapshot())
    with pytest.raises(PantheonStateNotStorable) as caught:
        repository.atomic(change)
    assert caught.value.status == 422 and not caught.value.retryable
    assert _counts(pg) == counts and _comparable(repository.snapshot()) == before


def test_input_the_schema_cannot_hold_is_refused_through_the_service(pg):
    service, repository = _service(pg.dsn)
    with pytest.raises(PantheonStateNotStorable):
        ingest(service, ADAPTER, "ingest:overflow", external_event_id=str(uuid4()), version=str(2 ** 31))
    with pytest.raises(ValidationError) as caught:
        ingest(service, ADAPTER, "ingest:no-asset", external_event_id=str(uuid4()),
               provenance_snapshot_asset_id=str(uuid4()))
    assert (caught.value.code, caught.value.field_name) == ("snapshot_asset_not_found", "provenance_snapshot_asset_id")
    assert not repository.snapshot().candidates and not repository.snapshot().idempotency
    assert _counts(pg)["audit"] == 2


def test_consumer_refuses_an_event_missing_from_its_own_outbox(pg):
    service, repository = _service(pg.dsn)
    ingest(service, ADAPTER, "ingest:consume", external_event_id=str(uuid4()))
    envelope = next(iter(repository.snapshot().outbox.values())).envelope()
    consumer = PantheonIntakeEventConsumer(repository)
    with pytest.raises(PantheonStateNotStorable):
        consumer.consume({**envelope, "event_id": str(uuid4())})
    assert not repository.snapshot().inbox and not repository.snapshot().jobs
    assert consumer.consume(envelope).status == "applied"
    assert PantheonIntakeEventConsumer(_repository(pg.dsn)).consume(envelope).status == "duplicate"
    row = pg.db.execute("SELECT schema_version, aggregate_type, aggregate_version FROM core.inbox").fetchall()
    assert row == [("1.0.0", "research_candidate", 1)] and len(repository.snapshot().jobs) == 1


def test_worker_leases_and_retry_state_survive_a_new_repository(pg):
    service, repository = _service(pg.dsn)
    ingest(service, ADAPTER, "ingest:worker", external_event_id=str(uuid4()))
    bus = LocalEventBus()
    bus.failure_mode = "timeout"
    assert OutboxPublisher(repository, bus).run_once("worker-one").retried == 1
    event = next(iter(_repository(pg.dsn).snapshot().outbox.values()))
    assert (event.status, event.attempt_count, event.last_error_code) == ("retry", 1, "local_bus_timeout")
    assert event.next_attempt_at is not None and event.lease_owner is None
    PantheonIntakeEventConsumer(repository).consume(event.envelope())
    (job,) = TaskRunner(repository).lease("worker-one")
    restarted = TaskRunner(_repository(pg.dsn))
    assert restarted.lease("worker-two") == []
    assert not restarted.fail(TENANT, job.id, "worker-one", "pantheon_source_unavailable")
    stored = repository.snapshot().jobs[(TENANT, job.id)]
    assert (stored.status, stored.attempt_count, stored.lease_owner) == ("retry", 1, None)


# ---- production entry through DecisionHost --------------------------------


def _host_runtime(dsn):
    runtime = _configured(SimpleNamespace(dsn=dsn, tenant=TENANT))
    runtime.pantheon_repository = _repository(dsn)
    plugin.register(runtime)
    return runtime


def _host_read(dsn, candidate_id):
    with TestClient(create_app(_host_runtime(dsn))) as client:
        listing, detail = client.get(CANDIDATES), client.get(f"{CANDIDATES}/{candidate_id}")
        return os.getpid(), listing.json()["items"], detail.json(), detail.headers["ETag"]


def test_decision_host_serves_candidates_from_postgres_across_outage_and_restart(pg, cluster, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("configured M05 must not construct an in-memory repository")

    monkeypatch.setattr(plugin, "InMemoryRepository", forbidden)
    runtime = _host_runtime(pg.dsn)
    assert runtime.config.synthetic_providers is False and runtime.config.environment == "production"
    body = candidate_body(external_event_id=str(uuid4()))
    with TestClient(create_app(runtime)) as client:
        denied = _post_signed(client, CANDIDATES, body, secret=plugin.SYNTHETIC_PANTHEON_SECRET)
        assert denied.status_code == 401 and _counts(pg)["candidate"] == 0
        accepted = _post_signed(client, CANDIDATES, body, key="ingest:http")
        assert accepted.status_code == 202, accepted.text
        candidate_id = accepted.json()["id"]
        name, counts = sql.Identifier(pg.db.info.dbname), _counts(pg)
        with psycopg.connect(cluster[0], dbname="template1", autocommit=True) as admin:
            admin.execute(sql.SQL("ALTER DATABASE {} ALLOW_CONNECTIONS false").format(name))
            try:
                for response in (client.get(CANDIDATES), _post_signed(client, CANDIDATES, body, key="ingest:http")):
                    assert response.status_code == 503 and response.json()["code"] == "persistence_unavailable"
                    assert response.json()["retryable"] is True and pg.db.info.dbname not in response.text
            finally:
                admin.execute(sql.SQL("ALTER DATABASE {} ALLOW_CONNECTIONS true").format(name))
        assert _counts(pg) == counts
        replayed = _post_signed(client, CANDIDATES, body, key="ingest:http")
        assert replayed.headers["Idempotency-Replayed"] == "true" and replayed.json() == accepted.json()
        conflict = _post_signed(client, CANDIDATES, {**body, "artifact_content_sha256": "c" * 64}, key="ingest:other")
        assert conflict.status_code == 409 and conflict.json()["code"] == "event_payload_conflict"
    pid, items, detail, etag = _spawn(_host_read, pg.dsn, candidate_id)
    assert pid != os.getpid() and items == [detail] and etag == '"1"'
    assert detail == accepted.json()


def test_synthetic_mode_still_refuses_an_injected_repository(pg):
    runtime = _configured(pg)
    runtime.config = replace(runtime.config, environment="test", synthetic_providers=True)
    runtime.decision_host = runtime.catalog_repository = None
    runtime.pantheon_repository = _repository(pg.dsn)
    with pytest.raises(RuntimeError):
        plugin.register(runtime)
    assert not runtime.routers
    with pytest.raises(RuntimeError):
        PantheonIntakeService(InMemoryRepository(), environment="production")

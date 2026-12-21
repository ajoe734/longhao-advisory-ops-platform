"""M04 formal upgrades and recovery, only on fresh synthetic Unix-socket clusters."""
from functools import partial
import json
from time import monotonic

import psycopg
from psycopg.conninfo import make_conninfo
from psycopg.rows import dict_row
import pytest

from modules.aml_cft.automation import CaseSummaryAutomationService, LocalCaseSummaryAssistant
from modules.aml_cft.domain import DependencyUnavailableError, canonical_hash
from modules.aml_cft.repository import Scope
from test_ux5_persistence_recovery import (
    APP, DB, DRAFT, HIT, OFFICER, OTHER, REASON, REVIEWER, T, _cluster, _command,
    _open, _screen, _service, pg,
)


def test_upgrade_interrupted_then_retry(tmp_path):
    with _cluster() as uri, psycopg.connect(uri, autocommit=True) as db:
        for migration in sorted((DB / "migrations").glob("000[1-4]_*.sql")):
            db.execute(migration.read_text())
        db.execute((DB / "seeds/001_synthetic.sql").read_text())
        case, version, changed = db.execute("""
            UPDATE aml.case_file SET risk_level='undetermined',restricted_notes_ciphertext='old'
            RETURNING id,version,updated_at
        """).fetchone()
        db.execute("""INSERT INTO aml.case_action(tenant_id,case_id,actor_id,action_code,occurred_at)
                      SELECT tenant_id,id,owner_actor_id,'record_filing_reference',now() FROM aml.case_file""")
        migration = (DB / "migrations/0005_aml_cft.sql").read_text()
        with psycopg.connect(uri) as reader:
            reader.execute("SELECT * FROM aml.business_clearance")
            with pytest.raises(psycopg.errors.LockNotAvailable):
                db.execute(migration)
            db.execute("ROLLBACK")
            assert db.execute("SELECT risk_level,version FROM aml.case_file").fetchone() == ("undetermined", version)
            assert db.execute("SELECT to_regclass('aml.filing_receipt')").fetchone() == (None,)
        start = monotonic()
        db.execute(migration)
        print(f"0005 synthetic upgrade {monotonic()-start:.3f}s")
        assert db.execute("""SELECT application_id::text,version,updated_at,legacy_risk_level,risk_level,
                             restricted_notes_ciphertext FROM aml.case_file""").fetchone() == (
                                 APP, version, changed, "undetermined", "standard", b"old")
        assert set(db.execute("SELECT reason FROM aml.history_gap").fetchall()) == {
            ("missing_screening_context",), ("missing_action_original",), ("missing_receipt_original",)}
        assert db.execute("SELECT count(*) FROM aml.filing_receipt").fetchone() == (0,)
        db.execute("CREATE ROLE upgraded LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE longhao_m04")
        db.execute("""INSERT INTO core.actor(tenant_id,id,subject_ref,actor_type,display_label)
                      VALUES (%s,%s,'fixture-upgrade-officer','human','synthetic')""", (T, OFFICER.actor_id))
        service = _service(make_conninfo(uri, user="upgraded"), tmp_path)
        with pytest.raises(DependencyUnavailableError):
            service.get_aml_case(OFFICER, str(case))
        # A legacy reference alone is not a filing revision. Audit writes must work
        # so missing actor FKs cannot masquerade as a missing-original rejection.
        assert service.get_aml_filing(OFFICER, str(case)).data["revisions"] == []
        assert db.execute("SELECT count(*) FROM aml.audit_link").fetchone() == (2,)
        assert db.execute("SELECT count(*) FROM aml.case_action").fetchone() == (1,)
        # Same migration may not silently overlay an already upgraded database.
        with pytest.raises(psycopg.errors.ObjectNotInPrerequisiteState, match="clean 0004"):
            db.execute(migration)
        db.execute("ROLLBACK")
        assert db.execute("SELECT count(*) FROM aml.history_gap").fetchone() == (3,)


@pytest.mark.parametrize("age,decision", [(1, "approved"), (181, "expired")])
def test_clearance_history_and_checkpoint(pg, age, decision):
    screening = _screen(pg, "clear", age)
    row = pg.db.execute("""SELECT s.policy_version,s.provider_ref,s.restricted_identity_asset_id::text,
                           s.expires_at=c.valid_until,c.valid_until<=c.decided_at,c.decision,s.manual_required
                           FROM aml.screening s JOIN aml.business_clearance c USING (tenant_id)
                           WHERE s.id=%s ORDER BY c.version DESC LIMIT 1""", (screening,)).fetchone()
    assert row == ("test-v1", "test", HIT, True, age == 181, decision, age == 181)
    rows = pg.db.execute("SELECT version,decision FROM aml.business_clearance ORDER BY version").fetchall()
    assert rows[0] == (1, "approved") and rows[-1] == (len(rows), decision)
    item = pg.service().repository.read(lambda state: state.screenings[T, screening], scope=Scope(T))
    assert item.expires_at and item.manual_required == (age == 181)
    pg.db.execute("UPDATE aml.screening SET provider_ref='mismatch' WHERE id=%s", (screening,))
    with pytest.raises(DependencyUnavailableError):
        pg.service().repository.read(lambda state: state.screenings, scope=Scope(T))


def test_return_replay_and_chain(pg):
    case = _open(pg)
    draft = _command(pg.service(), case, DRAFT, 1, "draft-01")
    body = dict(action="return", revision=1, document_sha256=draft.data["document_sha256"], reason=REASON)
    returned = _command(pg.service(), case, body, 2, "return-01", REVIEWER)
    assert returned.data["state"] == "returned"
    assert _command(pg.service(), case, body, 2, "return-01", REVIEWER).idempotency_replayed
    _command(pg.service(), case, dict(DRAFT, content="合成修訂"), 3, "draft-02")
    first, second = pg.service().get_aml_filing(OFFICER, case).data["revisions"]
    assert first["decision"]["reason"] == REASON and second["revision"] == 2
    assert not (pg.folder / "calls").exists()
    with pg.db.cursor(row_factory=dict_row) as cur:
        rows = cur.execute("""SELECT l.position,l.event_hash AS link,e.event_hash,e.prior_hash,e.tenant_id,
                              e.id,e.actor_id,e.action,e.resource_type,e.resource_id,e.correlation_id,
                              e.outcome,e.classification,e.occurred_at,e.redacted_changes
                              FROM core.audit_event e LEFT JOIN aml.audit_link l USING(tenant_id,id)
                              WHERE e.tenant_id=%s ORDER BY l.position""", (T,)).fetchall()
    prior = None
    assert len(rows) >= 5
    for i, row in enumerate(rows, 1):
        assert row.pop("position") == i and row["prior_hash"] == prior
        prior = row.pop("event_hash")
        assert row.pop("link") == prior == canonical_hash(row)


def test_scoped_summary_storage_and_catalog(pg):
    case = _open(pg)
    scope = Scope(T, "automation", case)
    # Existing assistant calls atomic without a scope. Bind the trusted scope at the test boundary.
    class Scoped:
        atomic = staticmethod(partial(pg.service().repository.atomic, scope=scope))

    run = CaseSummaryAutomationService(Scoped(), LocalCaseSummaryAssistant()).summarize(OFFICER, case)
    assert pg.service().repository.read(lambda s: s.automation_runs[T, run.id], scope=scope) == run
    assert not pg.service().repository.read(lambda s: s.automation_runs, scope=Scope(OTHER, "automation", case))
    assert pg.db.execute("SELECT status FROM aml.automation_run").fetchone() == ("untrusted_draft",)
    catalog = json.loads((DB / "catalog.json").read_text())
    expected = {(t["name"], c["name"], c["sql_type"], c["required"])
                for t in catalog["tables"] if t["module"] == "M04" for c in t["columns"]}
    actual = pg.db.execute("""SELECT 'aml.'||table_name,column_name,
                              CASE data_type WHEN 'timestamp with time zone' THEN 'timestamptz'
                                WHEN 'character' THEN 'char('||character_maximum_length||')'
                                ELSE data_type END, is_nullable='NO'
                              FROM information_schema.columns WHERE table_schema='aml' AND table_name<>'history_gap'""").fetchall()
    assert set(actual) == expected

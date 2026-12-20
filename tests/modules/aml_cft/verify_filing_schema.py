"""Run only against a new temporary Unix-socket cluster. No external DSN."""
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from tempfile import mkdtemp
from uuid import uuid4

import psycopg
from psycopg import sql

DB = Path(__file__).resolve().parents[3] / "database"
TABLES = "revision evidence decision intent receipt".split()
NOW = datetime.now(timezone.utc)


def install(conn):
    for number in range(1, 5):
        path, = (DB / "migrations").glob(f"{number:04}_*.sql")
        conn.execute(path.read_text())
    with conn.transaction():
        for path in ("M04/001_aml_cft.sql", "M04/002_ux4_payment_referrals.sql",
                     "ux-v5/aml/filing-lifecycle.sql"):
            conn.execute((DB / "proposals" / path).read_text())
        for name in TABLES:
            table = f"aml.filing_{name}"
            flags = conn.execute("SELECT relrowsecurity,relforcerowsecurity FROM pg_class "
                                 "WHERE oid = %s::regclass", (table,)).fetchone()
            assert flags == (True, True)
            for role in ("longhao_audit", "longhao_aml_audit", "longhao_m10", "longhao_m14"):
                assert not conn.execute("SELECT has_table_privilege(%s,%s,'SELECT,INSERT')",
                                        (role, table)).fetchone()[0]
            # Synthetic cluster only. Include mutation rights to exercise triggers.
            conn.execute(f"GRANT SELECT,INSERT,UPDATE,DELETE ON {table} TO longhao_m04")
            conn.execute(f"GRANT SELECT ON {table} TO longhao_audit")
        conn.execute("GRANT USAGE ON SCHEMA aml TO longhao_audit")


def probe(conn):
    def insert(table, **values):
        statement = sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
            sql.Identifier(*table.split(".")),
            sql.SQL(",").join(map(sql.Identifier, values)),
            sql.SQL(",").join([sql.Placeholder()] * len(values)))
        conn.execute(statement, tuple(values.values()))

    @contextmanager
    def reject(label, state):
        try:
            with conn.transaction():
                yield
        except psycopg.Error as exc:
            if exc.sqlstate != state:
                raise
            print("PASS", label, state)
        else:
            raise AssertionError(label)

    def visible(counts):
        actual = [conn.execute(f"SELECT count(*) FROM aml.filing_{name}").fetchone()[0]
                  for name in TABLES]
        assert actual == counts, actual

    def tenant(value):
        conn.execute("SELECT set_config('app.tenant_id', %s, true)", (str(value),))

    t, other, maker, reviewer, outsider, customer, case, second, policy = [uuid4() for _ in range(9)]
    content, first, last, reason, qualification, raw, ordinary = [uuid4() for _ in range(7)]
    for org, actors in ((t, [maker, reviewer]), (other, [outsider])):
        insert("core.tenant", id=org, code=str(org))
        for actor in actors:
            insert("core.actor", tenant_id=org, id=actor, subject_ref=str(actor),
                   actor_type="human", display_label="test")
    insert("customer.customer", tenant_id=t, id=customer)
    for ident in (case, second):
        insert("aml.case_file", tenant_id=t, id=ident, customer_id=customer, risk_level="high")
    insert("core.retention_policy", tenant_id=t, id=policy, policy_code="test",
           policy_version=1, trigger_event="fixture")
    for asset in (content, first, last, reason, qualification, raw, ordinary):
        insert("core.object_asset", tenant_id=t, id=asset, storage_key=str(asset),
               object_version="v1", sha256="a"*64, byte_length=1, media_type="text/plain",
               classification="internal" if asset == ordinary else "restricted_aml",
               key_ref="fixture", retention_policy_id=policy)
    for asset in (first, last):
        insert("aml.case_evidence_link", tenant_id=t, case_id=case, evidence_asset_id=asset, added_by=maker)

    conn.execute("SET LOCAL ROLE longhao_m04")
    tenant(t)
    draft = dict(tenant_id=t, case_id=case, revision=1, case_version=2, maker_id=maker,
                 created_at=NOW, content_asset_id=content, document_sha256="b"*64, evidence_count=2)
    evidence = dict(tenant_id=t, case_id=case, revision=1, position=1, evidence_count=2,
                    asset_id=first, object_version="v1", sha256="a"*64)
    decision = dict(tenant_id=t, case_id=case, revision=1, maker_id=maker, reviewer_id=reviewer,
                    document_sha256="b"*64, qualification_asset_id=qualification, reason_asset_id=reason,
                    decision="approve", decided_at=NOW, case_version=3, decision_sha256="c"*64)
    intent = dict(tenant_id=t, case_id=case, revision=1, submission_id=uuid4(), provider="fake",
                  submitted_by=maker, submitted_at=NOW, approval_sha256="c"*64, original_case_version=3,
                  case_version=4, key_sha256="d"*64, request_sha256="e"*64)
    receipt = dict(tenant_id=t, case_id=case, revision=1, submission_id=intent["submission_id"],
                   provider="fake", approval_sha256="c"*64, receipt_id="fake-1",
                   outcome="correction_required", received_at=NOW, case_version=5, receipt_asset_id=raw)

    with reject("foreign tenant actor", "23503"):
        insert("aml.filing_revision", **(draft | dict(maker_id=outsider)))
    with reject("unrestricted content", "23514"):
        insert("aml.filing_revision", **(draft | dict(content_asset_id=ordinary)))
    with reject("missing evidence", "23503"):
        insert("aml.filing_revision", **draft)
        conn.execute("SET CONSTRAINTS ALL IMMEDIATE")
    visible([0]*5)
    insert("aml.filing_revision", **draft)
    with reject("gap", "23503"):
        insert("aml.filing_evidence", **(evidence | dict(position=2)))
    for patch, code in [({"asset_id": reason}, "23503"), ({"object_version": "v2"}, "23514"),
                        ({"sha256": "f"*64}, "23514"), ({"position": 3}, "23514")]:
        with reject(next(iter(patch)), code):
            insert("aml.filing_evidence", **(evidence | patch))
    insert("aml.filing_evidence", **evidence)
    with reject("repeat asset", "23505"):
        insert("aml.filing_evidence", **(evidence | dict(position=2)))
    tail = evidence | dict(position=2, asset_id=last)
    insert("aml.filing_evidence", **tail)
    conn.execute("SET CONSTRAINTS ALL IMMEDIATE")
    with reject("self approval", "23514"):
        insert("aml.filing_decision", **(decision | dict(reviewer_id=maker)))
    with reject("wrong digest", "23503"):
        insert("aml.filing_decision", **(decision | dict(document_sha256="f"*64)))
    insert("aml.filing_decision", **decision)
    with reject("repeat decision", "23505"):
        insert("aml.filing_decision", **decision)
    insert("aml.filing_intent", **intent)
    with reject("resubmission", "23505"):
        insert("aml.filing_intent", **(intent | dict(submission_id=uuid4(), key_sha256="f"*64)))
    for patch in (dict(revision=2), dict(provider="different"), dict(approval_sha256="f"*64)):
        with reject("receipt " + next(iter(patch)), "23503"):
            insert("aml.filing_receipt", **(receipt | patch))
    with reject("unknown", "23514"):
        insert("aml.filing_receipt", **(receipt | dict(outcome="unknown")))
    with conn.transaction(force_rollback=True):
        insert("aml.filing_receipt", **receipt)
    visible([1, 2, 1, 1, 0])
    insert("aml.filing_receipt", **receipt)
    with reject("second receipt", "23505"):
        insert("aml.filing_receipt", **(receipt | dict(receipt_id="fake-2")))

    conn.execute("SET CONSTRAINTS ALL DEFERRED")
    correction = draft | dict(revision=2, correction_of=1, original_receipt_id="fake-1", case_version=6)
    with reject("other case correction", "23503"):
        insert("aml.filing_revision", **(correction | dict(case_id=second)))
    with reject("unpaired correction", "23514"):
        insert("aml.filing_revision", **(correction | dict(correction_of=None)))
    insert("aml.filing_revision", **correction)
    for row in (evidence, tail):
        insert("aml.filing_evidence", **(row | dict(revision=2)))
    conn.execute("SET CONSTRAINTS ALL IMMEDIATE")
    retry = intent | dict(revision=2, submission_id=uuid4(), original_case_version=7, case_version=8)
    with conn.transaction(force_rollback=True):
        insert("aml.filing_decision", **(decision | dict(revision=2, case_version=7, decision="return")))
        with reject("returned draft", "23503"):
            insert("aml.filing_intent", **(retry | dict(key_sha256="f"*64)))
    insert("aml.filing_decision", **(decision | dict(revision=2, case_version=7)))
    with reject("command key reuse", "23505"):
        insert("aml.filing_intent", **retry)
    insert("aml.filing_intent", **(retry | dict(key_sha256="f"*64)))
    with reject("provider receipt reuse", "23505"):
        insert("aml.filing_receipt", **(receipt | dict(revision=2, submission_id=retry["submission_id"])))
    visible([2, 4, 2, 2, 1])
    for name in TABLES:
        for command in ("UPDATE aml.filing_{} SET tenant_id=tenant_id", "DELETE FROM aml.filing_{}"):
            with reject(command.format(name), "23514"):
                conn.execute(command.format(name))
    tenant(other)
    visible([0]*5)
    with reject("tenant write", "42501"):
        insert("aml.filing_intent", **intent)
    tenant(t)
    conn.execute("SET LOCAL ROLE longhao_audit")
    visible([0]*5)
    conn.execute("SET LOCAL ROLE longhao_m04")
    visible([2, 4, 2, 2, 1])


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions required")
    from pgserver import get_server

    with get_server(mkdtemp(prefix="aml-"), cleanup_mode="delete") as server:
        with psycopg.connect(server.get_uri(), autocommit=True) as connection:
            print("PostgreSQL", connection.info.server_version)
            install(connection)
            with connection.transaction(force_rollback=True):
                probe(connection)
            assert connection.execute("SELECT count(*) FROM core.tenant").fetchone() == (0,)
            print("PASS synthetic chain, RLS, receipt rollback and fixture rollback")

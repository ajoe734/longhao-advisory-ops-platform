"""UX5-AUDIT W01/W04. Exercise the proposal on top of the real UX4 and core DDL."""
import json
import os
from uuid import UUID

import pytest
from pglast import ast, parse_sql
from psycopg import sql

from modules.audit.population import digest
from tests.modules.audit.test_ux5_population_lock import Plan, ORIGINALS
from tests.modules.audit.verify_population_schema import PROPOSAL, UX4, binaries, execute

TABLES = ("population", "selection", "sample_capture", "sample_lock")


def test_postgresql_proposal_reuses_ux4_tables_and_tenant_keys():
    def tables(path):
        return {stmt.stmt.relation.relname: stmt.stmt for stmt in parse_sql(path.read_text())
                if isinstance(stmt.stmt, ast.CreateStmt)}

    new = tables(PROPOSAL)
    assert set(new) == set(TABLES)
    targets = set()
    for table in new.values():
        assert table.relation.schemaname == "internal_audit"
        for fk in table.tableElts:
            if isinstance(fk, ast.Constraint) and fk.pktable:
                assert fk.fk_attrs[0].sval == fk.pk_attrs[0].sval == "tenant_id"
                if fk.pktable.schemaname == "internal_audit":
                    targets.add(fk.pktable.relname)
                    assert fk.fk_attrs[1].sval == "plan_id"
                    assert fk.pk_attrs[1].sval == ("id" if fk.pktable.relname == "plan" else "plan_id")
    assert targets & tables(UX4).keys() == {"plan", "sample", "record"}


def test_offline_constraints():
    pg = binaries()
    if not pg:
        pytest.skip("no PostgreSQL 16+ engine, DDL and constraints NOT RUN")
    execute(pg, cases(rls=False), standalone=True)


def test_hosted_forced_rls():
    if os.environ.get("GITHUB_ACTIONS") != "true":
        pytest.skip("runtime RLS requires a normal PostgreSQL backend on an authorized runner")
    pg = binaries()
    if not pg:
        pytest.skip("no PostgreSQL 16+ binaries on hosted runner, RLS NOT RUN")
    execute(pg, cases(rls=True), standalone=False)


def literal(value):
    return sql.Literal(value).as_string()


def insert(table, row, **changes):
    fields = row | changes
    return f"INSERT INTO {table} ({', '.join(fields)}) VALUES ({', '.join(map(literal, fields.values()))});"


def verify(label, condition):
    return f"SELECT pg_temp.verify({literal(label)}, ({condition}));"


def reject(label, command, state="23514", message=""):
    return f"SELECT pg_temp.reject({literal(label)}, {literal(command)}, '{state}', {literal(message)});"


ASSERTIONS = """
CREATE FUNCTION pg_temp.verify(label text, ok boolean) RETURNS void LANGUAGE plpgsql AS $$
BEGIN
  IF ok IS NOT TRUE THEN RAISE EXCEPTION 'failed: %', label; END IF;
  RAISE NOTICE 'AUDIT-PASS: %', label;
END $$;
CREATE FUNCTION pg_temp.reject(label text, command text, expected text, part text) RETURNS void LANGUAGE plpgsql AS $$
BEGIN
  BEGIN
    EXECUTE command;
    SET CONSTRAINTS ALL IMMEDIATE;
  EXCEPTION WHEN OTHERS THEN
    IF SQLSTATE <> expected OR strpos(SQLERRM, part) = 0 THEN
      RAISE EXCEPTION '% expected % [%], got % [%]', label, expected, part, SQLSTATE, SQLERRM;
    END IF;
    RAISE NOTICE 'AUDIT-PASS: % rejected (%)', label, SQLSTATE;
    RETURN;
  END;
  RAISE EXCEPTION 'unexpected success: %', label;
END $$;
"""


def sealed_plan():
    # Real CommandBus, handlers, selection and pack digests. Only M14 is a fixture.
    plan = Plan()
    plan.sample(ORIGINALS[2]["id"], 2)
    plan.sample(ORIGINALS[0]["id"], 3)
    plan.seal()
    return plan.state()


def fixture_rows(plan):
    population, basis = plan["population"], plan["sampling"]
    policy, counts = basis["policy"], population["outcome_counts"]
    pack, approval = plan["evidence_pack"], plan["approval"]
    parent = dict(tenant_id=plan["tenant_id"], plan_id=plan["id"])
    version = dict(**parent, selection_version=basis["selection_version"])
    population_row = dict(
        **version, approval_record_id=UUID(int=801), as_of=approval["at"],
        scope_json=json.dumps(population["scope"], sort_keys=True, separators=(",", ":"), ensure_ascii=False),
        scope_sha256=population["scope_sha256"], source_version=population["source_version"],
        complete=population["complete"], outcomes=population["outcomes"], population_count=population["count"],
        denied_count=counts["denied"], failed_count=counts["failed"], success_count=counts["success"],
        manifest_asset_id=UUID(int=802), manifest_sha256=population["manifest_sha256"],
        population_sha256=basis["population_sha256"], method=policy["method"], seed=policy["seed"],
        sample_size=policy["size"],
    )
    winners = []
    manifest = {item["id"]: item for item in population["manifest"]}
    for rank, event in enumerate(basis["source_ids"], 1):
        winners.append(dict(**version, selection_rank=rank, source_event_id=event,
                            event_version=manifest[event]["version"], source_sha256=manifest[event]["source_sha256"],
                            sample_size=policy["size"]))
    samples, captures = [], []
    for i, original in enumerate(plan["samples"], 1):
        source = original["source"]
        identity = dict(source_event_id=source["id"], source_sha256=original["source_sha256"])
        samples.append(dict(**parent, **identity, id=original["id"], source_type=source["aggregate_type"],
                            subject_id=source["aggregate_id"], snapshot_asset_id=UUID(int=810 + i),
                            collector_id=original["captured_by"], collected_at=original["captured_at"],
                            collection_minutes=original["collection_minutes"]))
        captures.append(dict(**version, **identity, sample_id=original["id"], capture_position=i,
                             selection_reason=original["selection_reason"]))
    lock = dict(**version, lock_version=plan["sample_lock"]["lock_version"], sample_size=policy["size"],
                population_sha256=plan["sample_lock"]["population_sha256"], seal_record_id=UUID(int=803),
                locked_by=pack["prepared_by"], locked_at=pack["ready_at"], pack_sha256=pack["sha256"])
    return population_row, winners, samples, captures, lock

"""UX5-AUDIT W01/W04. Exercise the numbered audit schema and its runtime grants."""
import json
import os
from uuid import UUID

import pytest
from pglast import ast, parse_sql
from psycopg import sql

from database.tools.verify_database import numbered_migrations
from modules.audit.population import digest
from tests.modules.audit.test_ux5_population_lock import Plan, ORIGINALS
from tests.modules.audit.verify_population_schema import binaries, execute

TABLES = ("population", "selection", "sample_capture", "sample_lock")
HISTORY = ("scope", "sample", "record", *TABLES)


def test_numbered_audit_tables_and_tenant_keys():
    tables = {}
    for path in numbered_migrations():
        for raw in parse_sql(path.read_text(encoding="utf-8")):
            stmt = raw.stmt
            if isinstance(stmt, ast.CreateStmt) and stmt.relation.schemaname == "internal_audit":
                assert stmt.relation.relname not in tables
                tables[stmt.relation.relname] = stmt
    assert set(tables) == {"plan", *HISTORY}
    targets = set()
    for name, table in tables.items():
        for fk in table.tableElts:
            if isinstance(fk, ast.Constraint) and fk.pktable:
                assert fk.fk_attrs[0].sval == fk.pk_attrs[0].sval == "tenant_id"
                if fk.pktable.schemaname == "internal_audit":
                    assert fk.pktable.relname in tables
                    if name in TABLES:
                        targets.add(fk.pktable.relname)
                    assert fk.fk_attrs[1].sval == "plan_id"
                    assert fk.pk_attrs[1].sval == ("id" if fk.pktable.relname == "plan" else "plan_id")
    assert targets == {"plan", "sample", "record", "population", "selection", "sample_capture"}


def test_offline_constraints():
    pg = binaries()
    if not pg:
        pytest.skip("no PostgreSQL 16+ engine, DDL and constraints NOT RUN")
    execute(pg, cases(rls=False), standalone=True)


def test_hosted_script_parses():
    # Parse the role-switching cases even on workers without a normal backend.
    parse_sql(cases(rls=True))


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
    first = plan.sample(ORIGINALS[2]["id"], 2)
    second = plan.sample(ORIGINALS[0]["id"], 3)
    plan.seal()
    return plan.state(), (first.version, second.version)


def fixture_rows(plan, capture_versions):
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
                             capture_version=capture_versions[i - 1],
                             selection_reason=original["selection_reason"]))
    lock = dict(**version, lock_version=plan["sample_lock"]["lock_version"], sample_size=policy["size"],
                population_sha256=plan["sample_lock"]["population_sha256"], seal_record_id=UUID(int=803),
                locked_by=pack["prepared_by"], locked_at=pack["ready_at"], pack_sha256=pack["sha256"])
    return population_row, winners, samples, captures, lock


OTHER_TENANT = UUID(int=900)
OTHER_PLAN = UUID(int=901)
OTHER_SAMPLE = UUID(int=902)
FOREIGN_ASSET = UUID(int=903)
FOREIGN_ACTOR = UUID(int=904)
NON_INTERNAL_ASSET = UUID(int=905)


def seed(plan, population, samples, lock):
    tenant = plan["tenant_id"]
    retention = UUID(int=804)
    for tid, actors in [(tenant, [plan["lead_id"], plan["reviewer_id"]]), (OTHER_TENANT, [FOREIGN_ACTOR])]:
        yield insert("core.tenant", dict(id=tid, code=str(tid)))
        for actor in actors:
            yield insert("core.actor", dict(tenant_id=tid, id=actor, subject_ref=str(actor),
                                             actor_type="human", display_label="synthetic"))
        yield insert("core.retention_policy", dict(tenant_id=tid, id=retention, policy_code="synthetic-audit",
                                                   policy_version=1, trigger_event="synthetic"))
    approval_hash = digest(plan["approval"])
    approval_asset, seal_asset = UUID(int=805), UUID(int=806)
    for asset, checksum in [
        (population["manifest_asset_id"], population["manifest_sha256"]),
        (FOREIGN_ASSET, population["manifest_sha256"]),
        (NON_INTERNAL_ASSET, population["manifest_sha256"]),
        (approval_asset, approval_hash), (seal_asset, lock["pack_sha256"]),
        *((s["snapshot_asset_id"], s["source_sha256"]) for s in samples),
    ]:
        yield insert("core.object_asset", dict(
            tenant_id=OTHER_TENANT if asset == FOREIGN_ASSET else tenant, id=asset,
            storage_key=f"synthetic/{asset}", object_version="1", sha256=checksum, byte_length=1,
            media_type="application/json", classification="personal" if asset == NON_INTERNAL_ASSET else "internal",
            key_ref="synthetic", retention_policy_id=retention,
        ))
    for pid in [plan["id"], OTHER_PLAN]:
        yield insert("internal_audit.plan", dict(
            tenant_id=tenant, id=pid, version=2, plan_kind=plan["kind"], status="fieldwork",
            lead_id=plan["lead_id"], reviewer_id=plan["reviewer_id"], period_start=plan["period_start"],
            period_end=plan["period_end"], scope_sha256=plan["scope_sha256"],
        ))
        for item in plan["scopes"]:
            yield insert("internal_audit.scope", dict(tenant_id=tenant, plan_id=pid,
                                                      source_type=item["aggregate_type"], subject_id=item["aggregate_id"]))
        yield insert("internal_audit.record", dict(
            tenant_id=tenant, plan_id=pid, id=population["approval_record_id"] if pid == plan["id"] else UUID(int=907),
            kind="approval", actor_id=plan["reviewer_id"], recorded_at=plan["approval"]["at"],
            document_asset_id=approval_asset, document_sha256=approval_hash,
        ))
    # Same source and hash under a different plan. A legacy original has no selection.
    yield insert("internal_audit.sample", samples[0], plan_id=OTHER_PLAN, id=OTHER_SAMPLE)


def cases(*, rls):
    plan, capture_versions = sealed_plan()
    population, winners, samples, captures, lock = fixture_rows(plan, capture_versions)
    tenant = literal(plan["tenant_id"])
    pid = literal(plan["id"])
    begin = f"BEGIN; SET LOCAL app.tenant_id = {tenant};"
    pop = insert("internal_audit.population", population)
    first, second = [insert("internal_audit.selection", row) for row in winners]
    original, next_original = [insert("internal_audit.sample", row) for row in samples]
    capture, next_capture = [insert("internal_audit.sample_capture", row) for row in captures]
    seal = insert("internal_audit.record", dict(
        tenant_id=plan["tenant_id"], plan_id=plan["id"], id=lock["seal_record_id"], kind="seal",
        actor_id=lock["locked_by"], recorded_at=lock["locked_at"], document_asset_id=UUID(int=806),
        document_sha256=lock["pack_sha256"],
    ))
    locked = insert("internal_audit.sample_lock", lock)

    def advance(version, status="fieldwork"):
        return (f"UPDATE internal_audit.plan SET status='{status}' "
                f"WHERE tenant_id={tenant} AND id={pid} AND version={version};")

    statements = [ASSERTIONS, *seed(plan, population, samples, lock), "SET ROLE longhao_m14;", begin, advance(2)]
    for label, change, code in [
        ("foreign manifest asset", dict(manifest_asset_id=FOREIGN_ASSET), "23503"),
        ("non-internal manifest", dict(manifest_asset_id=NON_INTERNAL_ASSET), "23514"),
        ("other plan approval", dict(approval_record_id=UUID(int=907)), "23503"),
        ("stale selection version", dict(selection_version=2), "23514"),
        ("wrong as-of", dict(as_of="2000-01-01T00:00:00Z"), "23514"),
        ("altered scope", dict(scope_json="{}"), "23514"),
        ("altered manifest digest", dict(manifest_sha256="f" * 64), "23514"),
        ("unverified declaration", dict(complete=False), "23514"),
        ("blank source version", dict(source_version=" "), "23514"),
        ("missing outcome", dict(outcomes=["failed", "success"]), "23514"),
        ("missing failures", dict(failed_count=0, success_count=2), "23514"),
        ("missing successes", dict(success_count=0, failed_count=2), "23514"),
        ("wrong total", dict(population_count=4), "23514"),
        ("invalid digest", dict(population_sha256="x" * 64), "23514"),
        ("sample too large", dict(sample_size=4), "23514"),
        ("invalid method", dict(method="manual"), "23514"),
        ("blank seed", dict(seed=" "), "23514"),
    ]:
        statements.append(reject(label, insert("internal_audit.population", population, **change), code))

    extra_scope = dict(tenant_id=plan["tenant_id"], plan_id=plan["id"], source_type="invoice", subject_id=UUID(int=999))
    changed_original = insert("internal_audit.sample", samples[1], source_type="invoice", subject_id=UUID(int=999))
    statements += [
        reject("retroactive proof", insert("internal_audit.population", population, plan_id=OTHER_PLAN,
                                          approval_record_id=UUID(int=907), selection_version=2),
               message="pre-existing sample"),
        reject("missing rank at commit", pop + second + original + capture, message="incomplete initial selection"),
        reject("missing first original at commit", pop + first + second, message="incomplete initial selection"),
        pop,
        reject("duplicate basis", pop, "23505"),
        reject("replacement basis", insert("internal_audit.population", population, selection_version=4), "23505"),
        reject("other plan selection", insert("internal_audit.selection", winners[0], plan_id=OTHER_PLAN), "23503"),
        reject("wrong basis version", insert("internal_audit.selection", winners[0], selection_version=4), "23503"),
        reject("wrong policy size", insert("internal_audit.selection", winners[0], sample_size=3), "23503"),
        reject("rank outside sample", insert("internal_audit.selection", winners[0], selection_rank=3),
               message="violates check constraint"),
        reject("zero event version", insert("internal_audit.selection", winners[0], event_version=0),
               message="violates check constraint"),
        first,
        reject("duplicate rank", insert("internal_audit.selection", winners[1], selection_rank=1), "23505"),
        reject("duplicate source", insert("internal_audit.selection", winners[0], selection_rank=2,
                                          source_sha256="b" * 64), "23505"),
        second, original,
        reject("other plan sample", insert("internal_audit.sample_capture", captures[0], sample_id=OTHER_SAMPLE), "23503"),
        reject("incorrect event for sample", insert("internal_audit.sample_capture", captures[1],
                                                   capture_position=1, capture_version=3, sample_id=samples[0]["id"]), "23503"),
        reject("incorrect capture version", insert("internal_audit.sample_capture", captures[0],
                                                  selection_version=4, capture_version=4), "23503"),
        reject("incorrect capture hash", insert("internal_audit.sample_capture", captures[0],
                                               source_sha256="b" * 64), "23503"),
        capture, "COMMIT;", begin,
        verify("first capture committed independently", "SELECT count(*) = 1 FROM internal_audit.sample_capture"),
        reject("premature lock", advance(3, "evidence_ready") + seal +
               insert("internal_audit.sample_lock", lock, lock_version=4), "23503"),
        reject("two originals on one version", next_original + next_capture, message="capture order"),
        advance(3),
        reject("scope extended after approval", insert("internal_audit.scope", extra_scope) + changed_original +
               next_capture, message="invalid original"),
        reject("original missing its binding", next_original, message="unbound original"),
        next_original,
        reject("capture order gap", insert("internal_audit.sample_capture", captures[1], capture_position=3),
               message="capture order"),
        next_capture, "COMMIT;", begin, advance(4, "evidence_ready"),
        reject("seal without matching lock", seal, message="unbound seal"), seal,
    ]
    for label, change, code in [
        ("foreign actor", dict(locked_by=FOREIGN_ACTOR), "23503"),
        ("other plan seal", dict(seal_record_id=UUID(int=907)), "23503"),
        ("approval used as seal", dict(seal_record_id=population["approval_record_id"]), "23514"),
        ("reviewer used as lead", dict(locked_by=plan["reviewer_id"]), "23514"),
        ("wrong selection at lock", dict(selection_version=4), "23503"),
        ("wrong population at lock", dict(population_sha256="f" * 64), "23503"),
        ("partial lock", dict(sample_size=1), "23503"),
        ("lock before basis", dict(lock_version=2), "23514"),
        ("wrong CAS at lock", dict(lock_version=6), "23514"),
        ("altered pack digest", dict(pack_sha256="f" * 64), "23514"),
    ]:
        statements.append(reject(label, insert("internal_audit.sample_lock", lock, **change), code))
    statements += [
        locked, reject("duplicate lock", locked, "23505"),
        reject("relock same selection", insert("internal_audit.sample_lock", lock, lock_version=6), "23505"),
        "COMMIT;", begin,
        reject("unselected original after seal", insert("internal_audit.sample", samples[0], id=UUID(int=909),
                                                       source_event_id=ORIGINALS[1]["id"]), message="unbound original"),
        advance(5, "reported"),
        verify("plan advanced", f"SELECT version = 6 FROM internal_audit.plan WHERE tenant_id={tenant} AND id={pid}"),
    ]
    statements.extend(readback(plan, capture_versions))
    for name, row in zip(TABLES, (population, winners[0], captures[0], lock), strict=True):
        table = f"internal_audit.{name}"
        statements += [
            verify(f"{name} forced RLS flags",
                   f"SELECT relrowsecurity AND relforcerowsecurity FROM pg_class WHERE oid='{table}'::regclass"),
            f"SET LOCAL app.tenant_id = {literal(str(OTHER_TENANT))};",
            reject(f"{name} references another tenant", insert(table, row, tenant_id=OTHER_TENANT), "23503"),
        ]
        if rls:
            statements += [
                verify(f"{name} active RLS", f"row_security_active('{table}')"),
                verify(f"{name} cross-tenant read", f"NOT EXISTS (SELECT FROM {table})"),
                reject(f"{name} cross-tenant write", insert(table, row), "42501", "row-level security"),
                "SET LOCAL app.tenant_id = '';",
                verify(f"{name} no tenant", f"NOT EXISTS (SELECT FROM {table})"),
            ]
        statements.append(f"SET LOCAL app.tenant_id = {tenant};")
    # The runtime role must fail before the trigger. Repeat as the cluster
    # owner on the committed rows to exercise the trigger itself.
    statements.extend(mutation_checks("longhao_m14", "42501", "permission denied"))
    statements.extend(["COMMIT; RESET ROLE;", begin])
    statements.extend(mutation_checks("postgres", "23514", "append-only evidence"))
    return "\n".join([*statements, "COMMIT;"])


def mutation_checks(role, state, reason):
    yield verify(f"mutations as {role}", f"current_user = {literal(role)}")
    for name in HISTORY:
        table = f"internal_audit.{name}"
        yield reject(f"{role} {name} update", f"UPDATE {table} SET plan_id=plan_id", state, reason)
        yield reject(f"{role} {name} delete", f"DELETE FROM {table}", state, reason)
        yield reject(f"{role} {name} truncate", f"TRUNCATE {table} CASCADE", state, reason)


def readback(plan, capture_versions):
    proof, lock, pack = plan["population"], plan["sample_lock"], plan["evidence_pack"]
    yield verify("committed population and manifest object", f"""
        SELECT p.scope_json::jsonb = {literal(json.dumps(proof["scope"]))}::jsonb
          AND p.tenant_id = {literal(proof["tenant_id"])} AND p.plan_id = {literal(plan["id"])}
          AND p.as_of = {literal(proof["as_of"])} AND p.scope_sha256 = {literal(proof["scope_sha256"])}
          AND p.source_version = {literal(proof["source_version"])} AND p.complete
          AND p.outcomes = {literal(proof["outcomes"])}::text[] AND p.population_count = {proof["count"]}
          AND (p.denied_count, p.failed_count, p.success_count) = (1, 1, 1)
          AND p.manifest_sha256 = {literal(digest(proof["manifest"]))} AND a.sha256 = p.manifest_sha256
        FROM internal_audit.population p JOIN core.object_asset a
          ON (a.tenant_id,a.id) = (p.tenant_id,p.manifest_asset_id)""")
    yield verify("frozen policy and ranked event versions", f"""
        SELECT jsonb_build_object(
          'lock_version', l.lock_version, 'selection_version', l.selection_version,
          'population_sha256', l.population_sha256, 'source_ids', array_agg(s.source_event_id ORDER BY s.selection_rank),
          'policy', jsonb_build_object('method', p.method, 'seed', p.seed, 'size', p.sample_size)
        ) = {literal(json.dumps(lock))}::jsonb AND bool_and(s.event_version = 1)
        FROM internal_audit.sample_lock l JOIN internal_audit.population p USING (tenant_id, plan_id, selection_version)
          JOIN internal_audit.selection s USING (tenant_id, plan_id, selection_version)
        GROUP BY l.tenant_id,l.plan_id,l.lock_version,p.tenant_id,p.plan_id,p.selection_version""")
    yield verify("sealed originals in capture order after plan advanced", f"""
        SELECT l.lock_version = {lock["lock_version"]} AND l.pack_sha256 = {literal(pack["sha256"])}
          AND l.locked_by = {literal(pack["prepared_by"])} AND l.locked_at = {literal(pack["ready_at"])}
          AND array_agg(s.id ORDER BY c.capture_position) = {literal(pack["sample_ids"])}::uuid[]
          AND array_agg(c.capture_version ORDER BY c.capture_position) = {literal(list(capture_versions))}::integer[]
          AND array_agg(a.sha256::text ORDER BY c.capture_position)
              = {literal([s["source_sha256"] for s in plan["samples"]])}::text[]
          AND bool_and(a.object_version = '1' AND a.sha256 = s.source_sha256)
          AND sum(s.collection_minutes) = {pack["collection_minutes"]}
          AND array_agg(c.selection_reason ORDER BY c.capture_position)
              = {literal([s["selection_reason"] for s in plan["samples"]])}::text[]
        FROM internal_audit.sample_lock l
          JOIN internal_audit.sample_capture c USING (tenant_id, plan_id, selection_version)
          JOIN internal_audit.sample s ON (s.tenant_id,s.plan_id,s.id) = (c.tenant_id,c.plan_id,c.sample_id)
          JOIN core.object_asset a ON (a.tenant_id,a.id) = (s.tenant_id,s.snapshot_asset_id)
        GROUP BY l.tenant_id,l.plan_id,l.lock_version""")

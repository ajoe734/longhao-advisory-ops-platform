#!/usr/bin/env python3
"""Apply all schema files and synthetic SQL assertions to an EMPTY disposable DB.

--dsn-env: normal server (CI), includes RLS/role tests.
--ephemeral: optional pgserver normal local instance, includes RLS/role tests.
--standalone: bundled PostgreSQL single-user engine without sockets; explicitly
              SKIPS runtime RLS/privilege tests because that mode is privileged.

This is a test runner, not a production migration orchestrator.
"""
import argparse,hashlib,json,os,re,subprocess,tempfile
from pathlib import Path
from datetime import datetime,timezone

ROOT=Path(__file__).resolve().parents[1]

def numbered_migrations():
    return sorted((ROOT/'migrations').glob('[0-9][0-9][0-9][0-9]_*.sql'))

# Catalog checks only. The hosted module suite connects as actual application
# logins to test tenant reads, writes, recovery and competing transactions.
COMPLIANCE_SCHEMA_SQL = """
DO $$
DECLARE ledger regclass := 'compliance.command_revision'::regclass;
BEGIN
    IF NOT EXISTS (SELECT FROM pg_class WHERE oid=ledger AND relrowsecurity AND relforcerowsecurity)
       OR NOT EXISTS (SELECT FROM pg_policy WHERE polrelid=ledger AND polname='tenant_isolation'
                      AND polqual IS NOT NULL AND polwithcheck IS NOT NULL) THEN
        RAISE EXCEPTION 'missing UC-18 tenant isolation';
    END IF;
    IF (SELECT count(*) FROM pg_constraint WHERE conrelid=ledger AND contype='f' AND convalidated) <> 4
       OR (SELECT count(*) FROM pg_constraint WHERE conrelid=ledger AND contype='u') <> 3
       OR NOT EXISTS (SELECT FROM pg_trigger WHERE tgrelid=ledger AND tgenabled='O'
                      AND tgfoid='core.reject_evidence_mutation()'::regprocedure) THEN
        RAISE EXCEPTION 'missing UC-18 evidence constraints';
    END IF;
    IF NOT has_schema_privilege('longhao_m14','compliance','USAGE')
       OR has_schema_privilege('longhao_m14','compliance','CREATE')
       OR NOT has_table_privilege('longhao_m14',ledger,'SELECT')
       OR NOT has_table_privilege('longhao_m14',ledger,'INSERT')
       OR has_table_privilege('longhao_m14',ledger,'UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
       OR has_table_privilege('longhao_m14','core.audit_event','SELECT')
       OR EXISTS (SELECT FROM pg_roles WHERE rolname ~ '^longhao_m[0-9]{2}$' AND rolname <> 'longhao_m14'
                  AND (has_schema_privilege(oid,'compliance','USAGE,CREATE')
                       OR has_table_privilege(oid,ledger,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER'))) THEN
        RAISE EXCEPTION 'unexpected UC-18 module grants';
    END IF;
END $$;
"""

AUDIT_SCHEMA_SQL = """
DO $$
DECLARE
    relation regclass;
    expected_fks integer;
    mutable boolean;
    binding record;
    -- regprocedure and pg_get_expr use the same search path for qualification.
    tenant_filter CONSTANT text := format('(tenant_id = %s)', 'core.current_tenant_id()'::regprocedure);
BEGIN
    IF NOT has_schema_privilege('longhao_m14','internal_audit','USAGE')
       OR has_schema_privilege('longhao_m14','internal_audit','CREATE')
       OR has_any_column_privilege('longhao_m14','core.audit_event','SELECT') THEN
        RAISE EXCEPTION 'unexpected UC-20 schema or audit chain access';
    END IF;
    FOR relation, expected_fks IN
        SELECT ('internal_audit.' || tab)::regclass, n FROM (VALUES
            ('plan',3), ('scope',1), ('sample',3), ('record',4),
            ('population',3), ('selection',1), ('sample_capture',2), ('sample_lock',4)
        ) AS expected(tab,n)
    LOOP
        mutable := relation = 'internal_audit.plan'::regclass;
        IF NOT EXISTS (SELECT FROM pg_class WHERE oid=relation AND relrowsecurity AND relforcerowsecurity)
           OR (SELECT count(*) FROM pg_policy WHERE polrelid=relation) <> 1
           OR NOT EXISTS (SELECT FROM pg_policy WHERE polrelid=relation AND polname='tenant_isolation'
                          AND polcmd='*' AND polpermissive AND polroles=ARRAY[0::oid]
                          AND pg_get_expr(polqual,polrelid)=tenant_filter
                          AND pg_get_expr(polwithcheck,polrelid)=tenant_filter) THEN
            RAISE EXCEPTION 'missing UC-20 tenant isolation on %', relation;
        END IF;
        IF (SELECT count(*) FROM pg_constraint WHERE conrelid=relation AND contype='f' AND convalidated)
              <> expected_fks
           OR (mutable AND NOT EXISTS (SELECT FROM pg_trigger WHERE tgrelid=relation AND tgenabled='O'
                                       AND tgfoid='core.touch_version()'::regprocedure))
           OR (NOT mutable AND (SELECT count(*) FROM pg_trigger WHERE tgrelid=relation AND tgenabled='O'
                                AND tgname IN ('immutable_evidence','no_truncate')
                                AND tgfoid='core.reject_evidence_mutation()'::regprocedure) <> 2) THEN
            RAISE EXCEPTION 'missing UC-20 evidence constraints on %', relation;
        END IF;
        IF NOT has_table_privilege('longhao_m14',relation,'SELECT')
           OR NOT has_table_privilege('longhao_m14',relation,'INSERT')
           OR has_table_privilege('longhao_m14',relation,'UPDATE') <> mutable
           OR has_any_column_privilege('longhao_m14',relation,'UPDATE') <> mutable
           OR has_any_column_privilege('longhao_m14',relation,'REFERENCES')
           OR has_table_privilege('longhao_m14',relation,'DELETE,TRUNCATE,TRIGGER')
           OR EXISTS (SELECT FROM pg_roles
                      WHERE rolname ~ '^longhao_(m[0-9]{2}|tenant_access|audit|aml_audit)$'
                        AND rolname <> 'longhao_m14'
                        AND (has_schema_privilege(oid,'internal_audit','USAGE,CREATE')
                             OR has_any_column_privilege(oid,relation,'SELECT,INSERT,UPDATE,REFERENCES')
                             OR has_table_privilege(oid,relation,'DELETE,TRUNCATE,TRIGGER'))) THEN
            RAISE EXCEPTION 'unexpected UC-20 grants on %', relation;
        END IF;
    END LOOP;
    -- FKs alone do not enforce complete selections, capture order or matched seals.
    FOR binding IN SELECT * FROM (VALUES
        ('population', 'verified_population', 'guard_population', false),
        ('population', 'initial_selection', 'require_initial_selection', true),
        ('sample', 'bound_original', 'require_capture', true),
        ('sample_capture', 'verified_capture', 'guard_capture', false),
        ('sample_lock', 'verified_sample_lock', 'guard_sample_lock', false),
        ('record', 'bound_seal', 'require_sample_lock', true)
    ) AS expected(tab, name, procedure_name, at_commit)
    LOOP
        relation := ('internal_audit.' || binding.tab)::regclass;
        -- pg_trigger.tgtype = ROW (1) | INSERT (4), with AFTER timing.
        IF NOT EXISTS (SELECT FROM pg_trigger
                       WHERE tgrelid=relation AND tgname=binding.name AND tgenabled='O' AND tgtype=5
                         AND tgfoid=('internal_audit.' || binding.procedure_name || '()')::regprocedure
                         AND tgdeferrable=binding.at_commit AND tginitdeferred=binding.at_commit) THEN
            RAISE EXCEPTION 'missing UC-20 binding % on %', binding.name, relation;
        END IF;
    END LOOP;
END $$;
"""

PAYABLES_SCHEMA_SQL = """
DO $$
DECLARE
    head regclass := 'finance.payable'::regclass; hist regclass := 'finance.payable_history'::regclass;
    -- regprocedure and pg_get_expr use the same search path for qualification.
    tenant_filter CONSTANT text := format('(tenant_id = %s)', 'core.current_tenant_id()'::regprocedure);
BEGIN
    -- Checking policy existence/expressions alone would miss the policy being
    -- re-scoped to the wrong role (ALTER POLICY ... TO longhao_m12) or a second
    -- policy being added alongside it; pin polcmd/polpermissive/polroles and the
    -- exact policy count on each table too.
    IF NOT EXISTS (SELECT FROM pg_class WHERE oid=head AND relrowsecurity AND relforcerowsecurity)
       OR NOT EXISTS (SELECT FROM pg_class WHERE oid=hist AND relrowsecurity AND relforcerowsecurity)
       OR (SELECT count(*) FROM pg_policy WHERE polrelid=head) <> 1
       OR (SELECT count(*) FROM pg_policy WHERE polrelid=hist) <> 1
       OR NOT EXISTS (SELECT FROM pg_policy WHERE polrelid=head AND polname='tenant_isolation'
                      AND polcmd='*' AND polpermissive AND polroles=ARRAY['longhao_m14'::regrole]::oid[]
                      AND pg_get_expr(polqual,polrelid)=tenant_filter AND pg_get_expr(polwithcheck,polrelid)=tenant_filter)
       OR NOT EXISTS (SELECT FROM pg_policy WHERE polrelid=hist AND polname='tenant_isolation'
                      AND polcmd='*' AND polpermissive AND polroles=ARRAY['longhao_m14'::regrole]::oid[]
                      AND pg_get_expr(polqual,polrelid)=tenant_filter AND pg_get_expr(polwithcheck,polrelid)=tenant_filter) THEN
        RAISE EXCEPTION 'missing payable tenant isolation';
    END IF;
    IF (SELECT count(*) FROM pg_constraint WHERE conrelid=head AND contype='f' AND convalidated) <> 3
       OR (SELECT count(*) FROM pg_constraint WHERE conrelid=head AND contype='u') <> 1
       OR (SELECT count(*) FROM pg_constraint WHERE conrelid=hist AND contype='f' AND convalidated) <> 3
       OR NOT EXISTS (SELECT FROM pg_trigger WHERE tgrelid=head AND tgname='fixed_original' AND tgenabled='O'
                      AND tgfoid='core.guard_fixed_record()'::regprocedure)
       OR NOT EXISTS (SELECT FROM pg_trigger WHERE tgrelid=head AND tgname='guard_row' AND tgenabled='O'
                      AND tgfoid='core.touch_version()'::regprocedure)
       OR NOT EXISTS (SELECT FROM pg_trigger WHERE tgrelid=hist AND tgname='guard_row' AND tgenabled='O'
                      AND tgfoid='core.reject_evidence_mutation()'::regprocedure)
       OR NOT EXISTS (SELECT FROM pg_trigger WHERE tgrelid=hist AND tgname='check_revision' AND tgenabled='O'
                      AND tgfoid='finance.guard_payable_revision()'::regprocedure) THEN
        RAISE EXCEPTION 'missing payable evidence constraints';
    END IF;
    -- has_any_column_privilege alone would miss a single column being revoked (e.g.
    -- INSERT on "purpose") as long as any other granted column survives; count the
    -- exact privileged column set on each side instead of merely "at least one".
    -- has_table_privilege alone would miss a column-only grant (e.g. GRANT SELECT
    -- (purpose) ... TO <other module>, or GRANT UPDATE (status) ... TO longhao_m14
    -- on the append-only history) because a column grant does not imply the
    -- whole-table privilege; has_any_column_privilege must cover both the M14
    -- column drift (UPDATE/REFERENCES beyond the named columns) and the other
    -- modules' forbidden access.
    IF NOT has_table_privilege('longhao_m14',head,'SELECT')
       OR (SELECT count(*) FROM pg_attribute WHERE attrelid=head AND attnum>0 AND NOT attisdropped
                  AND has_column_privilege('longhao_m14',head,attname,'INSERT')) <> 6
       OR NOT (has_column_privilege('longhao_m14',head,'tenant_id','INSERT')
           AND has_column_privilege('longhao_m14',head,'id','INSERT')
           AND has_column_privilege('longhao_m14',head,'voucher_id','INSERT')
           AND has_column_privilege('longhao_m14',head,'supplier_id','INSERT')
           AND has_column_privilege('longhao_m14',head,'created_by','INSERT')
           AND has_column_privilege('longhao_m14',head,'purpose','INSERT'))
       OR (SELECT count(*) FROM pg_attribute WHERE attrelid=head AND attnum>0 AND NOT attisdropped
                  AND has_column_privilege('longhao_m14',head,attname,'UPDATE')) <> 1
       OR NOT has_column_privilege('longhao_m14',head,'updated_at','UPDATE')
       OR has_any_column_privilege('longhao_m14',head,'REFERENCES')
       OR has_table_privilege('longhao_m14',head,'DELETE,TRUNCATE,REFERENCES,TRIGGER')
       OR NOT has_table_privilege('longhao_m14',hist,'SELECT')
       OR (SELECT count(*) FROM pg_attribute WHERE attrelid=hist AND attnum>0 AND NOT attisdropped
                  AND has_column_privilege('longhao_m14',hist,attname,'INSERT')) <> 9
       OR NOT (has_column_privilege('longhao_m14',hist,'tenant_id','INSERT')
           AND has_column_privilege('longhao_m14',hist,'payable_id','INSERT')
           AND has_column_privilege('longhao_m14',hist,'version','INSERT')
           AND has_column_privilege('longhao_m14',hist,'status','INSERT')
           AND has_column_privilege('longhao_m14',hist,'voucher','INSERT')
           AND has_column_privilege('longhao_m14',hist,'acceptance','INSERT')
           AND has_column_privilege('longhao_m14',hist,'policy','INSERT')
           AND has_column_privilege('longhao_m14',hist,'submitted_by','INSERT')
           AND has_column_privilege('longhao_m14',hist,'approved_by','INSERT'))
       OR has_any_column_privilege('longhao_m14',hist,'UPDATE')
       OR has_any_column_privilege('longhao_m14',hist,'REFERENCES')
       OR has_table_privilege('longhao_m14',hist,'UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
       OR EXISTS (SELECT FROM pg_roles WHERE rolname ~ '^longhao_m[0-9]{2}$' AND rolname <> 'longhao_m14'
                  AND (has_table_privilege(oid,head,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
                       OR has_any_column_privilege(oid,head,'SELECT,INSERT,UPDATE,REFERENCES')
                       OR has_table_privilege(oid,hist,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
                       OR has_any_column_privilege(oid,hist,'SELECT,INSERT,UPDATE,REFERENCES'))) THEN
        RAISE EXCEPTION 'unexpected payable module grants';
    END IF;
END $$;
"""

GOVERNANCE_SCHEMA_SQL = """
DO $$
DECLARE
    ledger CONSTANT regclass := 'recovery.governance_revision'::regclass;
    writer CONSTANT regrole := 'longhao_m14'::regrole;
    tenant_filter CONSTANT text := format('(tenant_id = %s)', 'core.current_tenant_id()'::regprocedure);
    readable CONSTANT text[] := ARRAY['tenant_id','aggregate_type','aggregate_id','version',
                                      'state','response','receipt_id','event_id'];
    writable CONSTANT text[] := ARRAY['tenant_id','aggregate_type','aggregate_id','version',
                                      'state','response','receipt_id','audit_id','event_id'];
BEGIN
    IF NOT EXISTS (SELECT FROM pg_class WHERE oid=ledger AND relrowsecurity AND relforcerowsecurity)
       OR (SELECT count(*) FROM pg_policy WHERE polrelid=ledger) <> 1
       OR NOT EXISTS (SELECT FROM pg_policy WHERE polrelid=ledger AND polname='tenant_isolation'
                      AND polcmd='*' AND polpermissive AND polroles=ARRAY[writer::oid]
                      AND pg_get_expr(polqual,polrelid)=tenant_filter
                      AND pg_get_expr(polwithcheck,polrelid)=tenant_filter) THEN
        RAISE EXCEPTION 'invalid UC-21 tenant isolation';
    END IF;

    -- Check the exact key bindings, not just the number of foreign keys.
    IF EXISTS (
        SELECT * FROM (VALUES
            ('PRIMARY KEY (tenant_id, aggregate_type, aggregate_id, version)'),
            ('UNIQUE (tenant_id, receipt_id)'), ('UNIQUE (tenant_id, audit_id)'), ('UNIQUE (tenant_id, event_id)'),
            ('FOREIGN KEY (tenant_id) REFERENCES core.tenant(id)'),
            ('FOREIGN KEY (tenant_id, receipt_id) REFERENCES core.idempotency_record(tenant_id, id)'),
            ('FOREIGN KEY (tenant_id, audit_id) REFERENCES core.audit_event(tenant_id, id)'),
            ('FOREIGN KEY (tenant_id, event_id) REFERENCES core.outbox(tenant_id, event_id)')
        ) AS required(binding)
        EXCEPT SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conrelid=ledger AND convalidated
    -- BEFORE ROW UPDATE/DELETE = 27, BEFORE STATEMENT TRUNCATE = 34.
    ) OR (SELECT count(*) FROM pg_trigger WHERE tgrelid=ledger AND tgenabled='O'
          AND tgfoid='core.reject_evidence_mutation()'::regprocedure AND tgqual IS NULL
          AND tgattr=''::int2vector AND ((tgname='guard_revision' AND tgtype=27)
                                   OR (tgname='no_truncate' AND tgtype=34))) <> 2 THEN
        RAISE EXCEPTION 'invalid UC-21 evidence constraints';
    END IF;

    -- Reject table-wide grants and compare both effective column sets, including
    -- the one write-only link and the database-owned timestamp.
    IF NOT has_schema_privilege(writer,'recovery','USAGE')
       OR has_schema_privilege(writer,'recovery','CREATE,USAGE WITH GRANT OPTION')
       OR has_table_privilege(writer,ledger,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
       OR has_any_column_privilege(writer,ledger,'UPDATE,REFERENCES,SELECT WITH GRANT OPTION,INSERT WITH GRANT OPTION')
       OR has_any_column_privilege(writer,'core.audit_event','SELECT')
       OR ARRAY(SELECT attname::text FROM pg_attribute WHERE attrelid=ledger AND attnum>0 AND NOT attisdropped
                AND has_column_privilege(writer,ledger,attnum,'SELECT') ORDER BY attnum) <> readable
       OR ARRAY(SELECT attname::text FROM pg_attribute WHERE attrelid=ledger AND attnum>0 AND NOT attisdropped
                AND has_column_privilege(writer,ledger,attnum,'INSERT') ORDER BY attnum) <> writable
       -- Also reject direct grants to PUBLIC or logins outside the module role set.
       OR EXISTS (SELECT FROM (
                      SELECT nspowner AS owner_id,nspacl AS acl FROM pg_namespace WHERE nspname='recovery'
                      UNION ALL SELECT relowner,relacl FROM pg_class WHERE oid=ledger
                      UNION ALL SELECT relowner,attacl FROM pg_class JOIN pg_attribute ON attrelid=oid
                                WHERE oid=ledger AND attnum>0 AND NOT attisdropped
                  ) AS grants CROSS JOIN LATERAL aclexplode(acl) AS rights
                  WHERE grantee<>owner_id AND (grantee<>writer OR is_grantable))
       OR EXISTS (SELECT FROM pg_roles
                  WHERE rolname ~ '^longhao_(m[0-9]{2}|tenant_access|audit|aml_audit)$' AND oid <> writer
                    AND (has_schema_privilege(oid,'recovery','USAGE,CREATE')
                         OR has_any_column_privilege(oid,ledger,'SELECT,INSERT,UPDATE,REFERENCES')
                         OR has_table_privilege(oid,ledger,'DELETE,TRUNCATE,TRIGGER'))) THEN
        RAISE EXCEPTION 'unexpected UC-21 grants';
    END IF;
END $$;
"""

WIRE_SQL="""SELECT jsonb_build_object(
 'event_id',event_id,'event_type',event_type,'schema_version',schema_version,
 'tenant_id',tenant_id,'producer',producer,'aggregate_type',aggregate_type,
 'aggregate_id',aggregate_id,'aggregate_version',aggregate_version,'sequence_no',sequence_no,
 'occurred_at',to_char(occurred_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"'),
 'emitted_at',to_char(emitted_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"'),
 'correlation_id',correlation_id,'causation_id',causation_id,'idempotency_key',idempotency_key,
 'classification',classification,'payload_sha256',trim(payload_sha256),'payload',payload
) AS envelope FROM core.outbox WHERE event_type='report.signature_verified'"""

def validate_persisted_event(envelope,result):
    from jsonschema import Draft202012Validator,FormatChecker
    schema=json.loads((ROOT.parent/'events/schemas/report.signature_verified.v1.schema.json').read_text())
    Draft202012Validator(schema,format_checker=FormatChecker()).validate(envelope)
    canonical=json.dumps(envelope['payload'],ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()
    if hashlib.sha256(canonical).hexdigest()!=envelope['payload_sha256']:
        raise RuntimeError('persisted outbox payload SHA-256 mismatch')
    if envelope['aggregate_id']!=envelope['payload']['report_version_id']:
        raise RuntimeError('persisted signature event aggregate/report mismatch')
    result['persisted_outbox_wire_schema']='passed'
    result['persisted_outbox_payload_sha256']='passed'
    result['persisted_outbox_rows_checked']=1
    print('PASS persisted outbox row -> canonical event schema + payload hash')

def main():
    p=argparse.ArgumentParser(description=__doc__)
    mode=p.add_mutually_exclusive_group(required=True)
    mode.add_argument('--dsn-env',metavar='ENV_NAME')
    mode.add_argument('--ephemeral',action='store_true')
    mode.add_argument('--standalone',action='store_true')
    p.add_argument('--report',type=Path,help='Optional machine-readable verification report')
    a=p.parse_args()
    files=numbered_migrations()+[ROOT/'seeds/001_synthetic.sql',ROOT/'tests/001_invariants.sql']
    if not a.standalone:files.extend([ROOT/'tests/002_rls_roles.sql',ROOT/'tests/003_aml_cft.sql'])
    result={'verified_at':datetime.now(timezone.utc).isoformat(),'mode':'standalone' if a.standalone else 'normal-server',
            'files':[],'rls_execution':'not_run_standalone_is_privileged' if a.standalone else 'required',
            'concurrency_execution':'not_run_requires_application_integration_tests','status':'running'}
    temp=tempfile.TemporaryDirectory(prefix='longhao-db-test-')
    try:
        if a.standalone:
            import pgserver
            bindir=Path(pgserver.__file__).parent/'pginstall/bin'
            data=Path(temp.name)/'pgdata'
            init=subprocess.run([str(bindir/'initdb'),'-D',str(data),'-A','trust','-U','postgres','--no-locale','--encoding=UTF8'],capture_output=True,text=True)
            if init.returncode:raise RuntimeError('disposable initdb failed: '+init.stderr[-2000:])
            def execute(text):
                # Known checked-in SQL uses full-line comments. Flattening allows
                # standalone's newline-command input without splitting PL/pgSQL.
                if any('--' in line for line in text.splitlines() if not line.lstrip().startswith('--')):
                    raise RuntimeError('standalone adapter disallows inline SQL comments; use normal server')
                flattened=' '.join(line for line in text.splitlines() if not line.lstrip().startswith('--'))+'\n'
                cmd=[str(bindir/'postgres'),'--single','-D',str(data),'-c','shared_memory_type=mmap','-c','dynamic_shared_memory_type=mmap','-c','log_min_messages=notice','postgres']
                r=subprocess.run(cmd,input=flattened,text=True,capture_output=True)
                errors=[line for line in r.stderr.splitlines() if re.search(r'\b(ERROR|FATAL|PANIC):',line)]
                if r.returncode or errors:raise RuntimeError('\n'.join(errors) or r.stderr[-2000:])
                return r.stdout+'\n'+r.stderr
            v=execute('SELECT version();')
            match=re.search(r'PostgreSQL \d[^"\n]+',v)
            result['database_version']=match.group(0) if match else 'unknown'
            for file in files:
                text=file.read_text();out=execute(text)
                expected=len(re.findall(r'SELECT pg_temp\.(assert_true|expect_error)\(',text))
                passed=len(re.findall(r'NOTICE:\s+ASSERT-PASS:',out))
                if expected and passed!=expected:raise RuntimeError(f'{file.name}: expected {expected} assertions, observed {passed}')
                result['files'].append({'path':str(file.relative_to(ROOT.parent)),'sha256':hashlib.sha256(text.encode()).hexdigest(),'assertions':passed,'status':'passed'})
                print(f'PASS {file.relative_to(ROOT.parent)} ({passed} assertions)')
            execute(COMPLIANCE_SCHEMA_SQL)
            execute(AUDIT_SCHEMA_SQL)
            execute(PAYABLES_SCHEMA_SQL)
            execute(GOVERNANCE_SCHEMA_SQL)
            wire_out=execute("SELECT encode(convert_to(envelope::text,'UTF8'),'hex') AS wire_hex FROM ("+WIRE_SQL+") q;")
            wire_match=re.search(r'wire_hex = "([0-9a-f]+)"',wire_out)
            if not wire_match:raise RuntimeError('persisted outbox wire row missing')
            validate_persisted_event(json.loads(bytes.fromhex(wire_match.group(1))),result)
        else:
            import psycopg
            if a.ephemeral:
                import pgserver
                server=pgserver.get_server(Path(temp.name)/'pgdata',cleanup_mode='delete')
                dsn=server.get_uri()
            else:
                dsn=os.environ.get(a.dsn_env,'')
                if not dsn:raise RuntimeError('specified test database environment variable is empty')
            with psycopg.connect(dsn,autocommit=True) as conn:
                result['database_version']=conn.execute('SELECT version()').fetchone()[0]
                if conn.execute("SELECT to_regclass('core.tenant') IS NOT NULL").fetchone()[0]:
                    raise RuntimeError('Refusing nonempty target: core.tenant already exists; use EMPTY disposable database')
                notices=[]
                conn.add_notice_handler(lambda n:notices.append(n.message_primary))
                for file in files:
                    notices.clear();text=file.read_text();conn.execute(text)
                    expected=len(re.findall(r'SELECT pg_temp\.(assert_true|expect_error)\(',text))
                    passed=sum(n.startswith('ASSERT-PASS:') for n in notices)
                    if expected and passed!=expected:raise RuntimeError(f'{file.name}: expected {expected} assertions, observed {passed}')
                    result['files'].append({'path':str(file.relative_to(ROOT.parent)),'sha256':hashlib.sha256(text.encode()).hexdigest(),'assertions':passed,'status':'passed'})
                    print(f'PASS {file.relative_to(ROOT.parent)} ({passed} assertions)')
                conn.execute(COMPLIANCE_SCHEMA_SQL)
                conn.execute(AUDIT_SCHEMA_SQL)
                conn.execute(PAYABLES_SCHEMA_SQL)
                conn.execute(GOVERNANCE_SCHEMA_SQL)
                with conn.transaction():
                    conn.execute("SET LOCAL ROLE longhao_m14")
                    if not conn.execute("SELECT row_security_active('recovery.governance_revision')").fetchone()[0]:
                        raise RuntimeError('UC-21 RLS inactive for M14')
                    if not conn.execute("SELECT row_security_active('compliance.command_revision')").fetchone()[0]:
                        raise RuntimeError('UC-18 RLS inactive for M14')
                    if not conn.execute("""
                        SELECT count(*) = 8 AND bool_and(row_security_active(oid))
                        FROM pg_class WHERE relnamespace='internal_audit'::regnamespace AND relkind='r'
                    """).fetchone()[0]:
                        raise RuntimeError('UC-20 RLS inactive for M14')
                    if not conn.execute("""
                        SELECT bool_and(row_security_active(oid))
                        FROM pg_class WHERE oid IN ('finance.payable'::regclass,'finance.payable_history'::regclass)
                    """).fetchone()[0]:
                        raise RuntimeError('payables RLS inactive for M14')
                result['compliance_m14_rls_active']='passed'
                result['audit_m14_rls_active']='passed'
                result['payables_m14_rls_active']='passed'
                result['governance_m14_rls_active']='passed'
                stored=conn.execute(WIRE_SQL).fetchone()
                if not stored:raise RuntimeError('persisted outbox row missing')
                validate_persisted_event(stored[0],result)
            result['rls_execution']='passed'
        result['compliance_schema_metadata']='passed'
        result['audit_schema_metadata']='passed'
        result['payables_schema_metadata']='passed'
        result['governance_schema_metadata']='passed'
        result['status']='passed'
        result['assertions_passed']=sum(f['assertions'] for f in result['files'])
        if a.report:
            a.report.parent.mkdir(parents=True,exist_ok=True)
            a.report.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
        print(json.dumps({k:v for k,v in result.items() if k!='files'},ensure_ascii=False,indent=2))
    finally:
        temp.cleanup()

if __name__=='__main__':main()

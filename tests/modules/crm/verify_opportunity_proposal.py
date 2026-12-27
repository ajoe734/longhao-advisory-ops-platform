"""Apply the M10 proposal in PostgreSQL single-user mode, without a listener.

This exercises the DDL and constraints, not the CRM repository or RLS.
"""
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

import pgserver

DB = Path(__file__).resolve().parents[3] / "database"
BIN = Path(pgserver.__file__).parent / "pginstall/bin"
PROBE = """
DO $probe$
DECLARE
  deal crm.opportunity%ROWTYPE;
  rule uuid := gen_random_uuid();
BEGIN
  SELECT * INTO STRICT deal FROM crm.opportunity WHERE kind = 'renewal';
  INSERT INTO crm.source_rule_version
    (tenant_id,id,source_code,rule_number,lifecycle_state,effective_from,settings,maker_id)
  VALUES (deal.tenant_id,rule,'S05',1,'sample_failed',now(),'{}',deal.owner_actor_id);
  BEGIN
    UPDATE crm.source_rule_version SET checker_id=maker_id WHERE id=rule;
    RAISE EXCEPTION 'self approval accepted';
  EXCEPTION WHEN check_violation THEN NULL;
  END;
  BEGIN
    UPDATE crm.source_rule_version SET data_fields='{}' WHERE id=rule;
    RAISE EXCEPTION 'non-array data_fields accepted';
  EXCEPTION WHEN check_violation THEN NULL;
  END;
  INSERT INTO crm.source_contact
    (tenant_id,opportunity_id,actor_id,recorded_at,outcome,next_step,contacted_at,channel,need_summary)
  VALUES (deal.tenant_id,deal.id,deal.owner_actor_id,now(),'interested','確認續約',now(),'phone','合成續約需求');
  BEGIN
    INSERT INTO crm.source_contact (tenant_id,opportunity_id,actor_id,recorded_at,outcome,next_step)
    VALUES (deal.tenant_id,deal.id,deal.owner_actor_id,now(),'deferred','待回覆');
    RAISE EXCEPTION 'deferral without due date accepted';
  EXCEPTION WHEN check_violation THEN NULL;
  END;
  BEGIN
    UPDATE crm.source_contact SET contacted_at=recorded_at + interval '1 day' WHERE opportunity_id=deal.id;
    RAISE EXCEPTION 'future contact accepted';
  EXCEPTION WHEN check_violation THEN NULL;
  END;
  RAISE NOTICE 'OPPORTUNITY-PASS';
END $probe$;
"""


def main():
    files = [*sorted((DB / "migrations").glob("*.sql")), DB / "seeds/001_synthetic.sql",
             DB / "proposals/M10/001_crm.sql", DB / "proposals/M10/002_source_policy_recovery.sql",
             DB / "proposals/ux-v5/opportunity/source-case-facts.sql"]
    with TemporaryDirectory() as root:
        data = Path(root) / "data"
        subprocess.run([BIN / "initdb", "-D", data, "-U", "postgres", "--no-locale", "--encoding=UTF8"],
                       check=True, stdout=subprocess.DEVNULL)
        command = [BIN / "postgres", "--single", "-D", data, "-c", "log_min_messages=notice", "postgres"]
        for name, sql in [(str(path.relative_to(DB)), path.read_text()) for path in files] + [("probe", PROBE)]:
            lines = [line for line in sql.splitlines() if not line.lstrip().startswith("--")]
            if any("--" in line for line in lines):
                raise ValueError(f"Cannot flatten inline comments in {name}")
            result = subprocess.run(command, input=" ".join(lines) + "\n", capture_output=True, text=True)
            errors = [line for line in result.stderr.splitlines() if re.search(r"\b(ERROR|FATAL|PANIC):", line)]
            if result.returncode or errors or (name == "probe" and "OPPORTUNITY-PASS" not in result.stderr):
                raise RuntimeError(name, errors or result.stderr[-1500:])
            print("PASS", name)


if __name__ == "__main__":
    main()

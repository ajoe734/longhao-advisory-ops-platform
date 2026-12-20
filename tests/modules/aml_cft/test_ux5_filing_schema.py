"""Proposal structure only. Run verify_filing_schema.py separately for PostgreSQL."""
import re
from pathlib import Path

import pytest
from pglast import parse_sql
from pglast.stream import RawStream

SQL = (Path(__file__).resolve().parents[3] / "database/proposals/ux-v5/aml/filing-lifecycle.sql").read_text()
TABLES = ("revision", "evidence", "decision", "intent", "receipt")


def check_structure(sql):
    statements = [RawStream()(item.stmt).strip() for item in parse_sql(sql)]
    assert len(statements) == 32
    for name in TABLES:
        table = "aml.filing_" + name
        create, = [s for s in statements if s.startswith(f"CREATE TABLE {table} ")]
        assert "tenant_id uuid NOT NULL" in create
        key = "submission_id" if name in ("intent", "receipt") else "case_id, revision"
        if name == "evidence":
            key += ", position"
        assert f"PRIMARY KEY (tenant_id, {key})" in create
        for mode in ("ENABLE", "FORCE"):
            assert f"ALTER TABLE {table} {mode} ROW LEVEL SECURITY" in statements
        assert (f"CREATE POLICY filing_m04 ON {table} AS PERMISSIVE FOR all TO longhao_m04 "
                "USING (tenant_id = core.current_tenant_id()) WITH CHECK (tenant_id = core.current_tenant_id())") in statements
        assert (f"CREATE TRIGGER guard_row BEFORE DELETE OR UPDATE ON {table} "
                "FOR EACH ROW EXECUTE PROCEDURE core.reject_evidence_mutation()") in statements
    ddl = "\n".join(statements)
    assert ddl.count("FOREIGN KEY (") == ddl.count("FOREIGN KEY (tenant_id,") == 17
    targets = re.findall(r"REFERENCES [^ ]+ [(]([^,)]*)", ddl)
    assert targets == ["tenant_id"] * 17
    for clause in (
        "CHECK (reviewer_id <> maker_id)", "CHECK (decision = 'approve')",
        "UNIQUE (tenant_id, case_id, revision, asset_id)",
        "UNIQUE (tenant_id, submitted_by, operation, key_sha256)",
        "UNIQUE (tenant_id, case_id, revision)", "UNIQUE (tenant_id, provider, receipt_id)",
        "REFERENCES aml.filing_receipt (tenant_id, case_id, revision, receipt_id)",
        "REFERENCES aml.filing_intent (tenant_id, submission_id, case_id, revision, provider, approval_sha256)",
        "REFERENCES aml.filing_revision (tenant_id, case_id, revision, maker_id, document_sha256)",
        "REFERENCES aml.filing_decision (tenant_id, case_id, revision, decision, decision_sha256, case_version)",
        "REFERENCES aml.case_evidence_link (tenant_id, case_id, evidence_asset_id)",
        "CHECK (position BETWEEN 1 AND evidence_count)", "DEFERRABLE INITIALLY DEFERRED",
    ):
        assert clause in ddl


def test_proposal():
    check_structure(SQL)


@pytest.mark.parametrize("old,new", [
    ("FOREIGN KEY (tenant_id, maker_id)", "FOREIGN KEY (maker_id)"),
    ("reviewer_id <> maker_id", "reviewer_id = maker_id"),
    ("FORCE ROW", "NO FORCE ROW"),
    ("TO longhao_m04", "TO PUBLIC"),
    ("UPDATE OR DELETE", "UPDATE"),
    ("INITIALLY DEFERRED", "INITIALLY IMMEDIATE"),
    ("UNIQUE (tenant_id, case_id, revision),", ""),
    ("UNIQUE (tenant_id, provider, receipt_id),", ""),
    ("CHECK (decision = 'approve')", "CHECK (decision = 'return')"),
    ("REFERENCES aml.filing_intent", "REFERENCES aml.filing_revision"),
])
def test_weakened_proposal(old, new):
    with pytest.raises(AssertionError):
        check_structure(SQL.replace(old, new, 1))
